"""Löschjournal: Löschungen nach einem Restore erneut anwenden (Datenschutz-Audit PRIV-010).

``record`` schreibt bei jeder endgültigen Löschung Art und public_id in die Tabelle erasure_journal
(Migration 0144), in der Transaktion der Löschung - wird sie zurückgerollt, verschwindet auch der
Eintrag. ``apply`` führt Einträge auf einer (wiederhergestellten) Datenbank erneut aus. Der
Backup-Worker liest dafür vor dem Umschalten die Einträge der laufenden Datenbank, die neuer sind
als der Sicherungspunkt (app/backup/run_restore.py).

Bewusst nur Arten mit einem eigenen, vollständigen Löschpfad; was davon abhängt (Dateien eines
Protokolls, Konten eines Mandanten) erledigt dieser Pfad selbst. Eine einzeln gelöschte Datei wird
samt der Verweise nachgespielt, die im wiederhergestellten Stand wieder da sind (_erase_stored_file).
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session
from app.core.trash_scope import include_trashed

_logger = logging.getLogger(__name__)

KINDS = ("tenant", "app_user", "protocol", "event", "submission_assignment", "submission_upload", "stored_file",
         # Widerruf einer Claude-Verbindung (Migration 0338): ein Backup von vor dem Widerruf brächte
         # sie sonst zurück. Nachgespielt wird der Widerruf (Tokens weg), nicht eine Löschung.
         "claude_connection",
         # Widerruf einer CalDAV-Verbindung (Migration 0350): das App-Passwort käme sonst zurück.
         "caldav_connection",
         # hocX 1.9.1 (Migration 0380): neues CalDAV-Passwort bzw. neue Kalender-Abo-URL und
         # gelöschtes Kalender-Abo. Ein Backup von davor brächte das alte Passwort bzw. die alte
         # URL zurück. Nachgespielt wird die Ungültigkeit des alten Geheimnisses (neues, niemandem
         # bekanntes Passwort bzw. neue URL), beim gelöschten Abo die Löschung.
         "caldav_secret", "calendar_feed_token", "calendar_feed")


@dataclass(frozen=True)
class ErasureEntry:
    kind: str
    subject_public_id: uuid.UUID
    tenant_public_id: uuid.UUID | None
    created_at: datetime
    # «Verzichtet»: ein Restore hat diesen Eintrag bewusst NICHT angewendet (Replay abgeschaltet, mit
    # Begründung) und das Objekt damit wieder in Kraft gesetzt. Kein späteres Replay wendet ihn an.
    waived_at: datetime | None = None
    waived_reason: str | None = None


def record(db: Session, kind: str, subject_public_id: uuid.UUID, *, tenant_id: int | None = None, tenant_public_id: uuid.UUID | None = None) -> None:
    """In der Transaktion des Aufrufers; committet nicht."""
    if kind not in KINDS:
        raise ValueError(f"Unbekannte Art im Löschjournal: {kind}")
    if tenant_public_id is None and tenant_id is not None:
        from app.models import Tenant

        tenant_public_id = db.scalar(select(Tenant.public_id).where(Tenant.id == tenant_id))
    db.execute(
        text("INSERT INTO erasure_journal (kind, subject_public_id, tenant_public_id) VALUES (:kind, :subject, :tenant)"),
        {"kind": kind, "subject": subject_public_id, "tenant": tenant_public_id},
    )


# Welche Einträge ein Restore nachspielt (Security-Review 1.7, M2)
#
# Ein Eintrag trägt den BEGINN seiner Transaktion (DEFAULT now()), nicht den Commit. Der Zeitpunkt
# allein entscheidet darum nicht, ob eine Löschung im Sicherungsstand schon enthalten ist. Genau
# entscheidet es das Journal des Sicherungsstands selbst: der Dump enthält exakt die Einträge, deren
# Löschung vor dem Punkt committet war. Nachgespielt wird deshalb, was
#   1. NICHT im Journal der wiederhergestellten Datenbank steht (pending) - eine Löschung, die vor
#      dem Punkt begann und erst danach committete, fehlt dort und wird nachgespielt; ein Objekt, das
#      vor dem Punkt gelöscht und vor dem Punkt (Mandanten-Kopie mit gleicher public_id) legitim
#      wieder angelegt wurde, hat seinen Eintrag dort und bleibt stehen;
#   2. nicht als «verzichtet» gekennzeichnet ist (waived_at): hat ein Restore das Replay bewusst
#      abgeschaltet, sind die damit wieder in Kraft gesetzten Objekte von jedem späteren Replay
#      ausgenommen - sonst löschte der Restore eines späteren Punkts sie erneut (bei Art tenant den
#      ganzen Mandanten).
# REPLAY_OVERLAP ist nur noch die untere Grenze der Suche (Löschungen, die den Punkt überspannten),
# kein Kriterium mehr.
REPLAY_OVERLAP = timedelta(hours=24)


def replay_since(snapshot_at: datetime) -> datetime:
    """Untere Grenze der Einträge, die für einen Restore des Punkts ``snapshot_at`` in Frage kommen."""
    return snapshot_at - REPLAY_OVERLAP


def entry_key(entry: ErasureEntry) -> tuple[str, str, datetime]:
    return entry.kind, str(entry.subject_public_id), entry.created_at.astimezone(UTC)


def entries_since(db: Session, since: datetime) -> list[ErasureEntry]:
    """Alle Einträge nach ``since``, auch verzichtete (für Export und Übernahme); was nachgespielt
    wird, wählt ``pending`` bzw. ``not_waived``."""
    rows = db.execute(
        text("SELECT kind, subject_public_id, tenant_public_id, created_at, waived_at, waived_reason "
             "FROM erasure_journal WHERE created_at > :since ORDER BY id"),
        {"since": since},
    ).all()
    return [ErasureEntry(row.kind, row.subject_public_id, row.tenant_public_id, row.created_at, row.waived_at, row.waived_reason) for row in rows]


def not_waived(entries: list[ErasureEntry]) -> list[ErasureEntry]:
    return [entry for entry in entries if entry.waived_at is None]


def pending(target: Session, entries: list[ErasureEntry]) -> list[ErasureEntry]:
    """Einträge, die auf ``target`` (wiederhergestellte Datenbank) nachzuspielen sind: nicht
    verzichtet und nicht schon im Journal von ``target`` enthalten (siehe Kommentar oben)."""
    candidates = not_waived(entries)
    if not candidates:
        return []
    known = {
        (row.kind, str(row.subject_public_id), row.created_at.astimezone(UTC))
        for row in target.execute(
            text("SELECT kind, subject_public_id, created_at FROM erasure_journal WHERE created_at >= :since"),
            {"since": min(entry.created_at for entry in candidates)},
        )
    }
    return [entry for entry in candidates if entry_key(entry) not in known]


def copy_entries(db: Session, entries: list[ErasureEntry]) -> int:
    """Einträge in eine andere (wiederhergestellte) Datenbank übernehmen, damit ein späterer Restore
    sie ebenfalls kennt - samt Kennzeichen «verzichtet». Idempotent (ein fortgesetzter Restore legt
    nichts doppelt an; ein Verzicht wird nie zurückgenommen). Committet nicht."""
    copied = 0
    for entry in entries:
        params = {"kind": entry.kind, "subject": entry.subject_public_id, "tenant": entry.tenant_public_id, "created_at": entry.created_at,
                  "waived_at": entry.waived_at, "waived_reason": (entry.waived_reason or "")[:500] or None}
        copied += db.execute(
            text(
                "INSERT INTO erasure_journal (kind, subject_public_id, tenant_public_id, created_at, waived_at, waived_reason) "
                "SELECT :kind, :subject, :tenant, :created_at, :waived_at, :waived_reason WHERE NOT EXISTS ("
                "SELECT 1 FROM erasure_journal WHERE kind = :kind AND subject_public_id = :subject AND created_at = :created_at)"
            ),
            params,
        ).rowcount or 0
        if entry.waived_at is not None:
            db.execute(
                text("UPDATE erasure_journal SET waived_at = :waived_at, waived_reason = :waived_reason "
                     "WHERE kind = :kind AND subject_public_id = :subject AND created_at = :created_at AND waived_at IS NULL"),
                params,
            )
    return copied


def waive_existing(target: Session, entries: list[ErasureEntry], *, reason: str, tenant_id: int | None = None,
                   now: datetime | None = None) -> list[ErasureEntry]:
    """Für einen Restore OHNE Replay: liefert ``entries`` zurück, wobei jene als «verzichtet»
    gekennzeichnet sind, deren Objekt in ``target`` vorhanden ist - genau diese setzt der Verzicht
    wieder in Kraft. Einträge ohne Objekt im wiederhergestellten Stand bleiben unverändert: sie
    müssen bei einem späteren Restore eines noch älteren Punkts weiterhin greifen."""
    stamp = now or datetime.now(UTC)
    result = []
    with include_trashed(target):
        for entry in entries:
            if entry.waived_at is None and _find(target, entry, tenant_id) is not None:
                entry = replace(entry, waived_at=stamp, waived_reason=reason[:500])
            result.append(entry)
    return result


# Reserve über das Alter des ältesten Sicherungspunkts hinaus: entfernte Punkte liegen bis zum
# nächsten «compact» noch physisch im Repository.
RETENTION_MARGIN_DAYS = 30


def retention_days(db: Session, *, now: datetime | None = None) -> int:
    """Wie lange Einträge bleiben (Tabelle und Kopie im Borg-Repository): das Maximum aus der
    konfigurierten Frist (mindestens 400 Tage) und dem Alter des ältesten noch vorhandenen
    Sicherungspunkts samt Reserve (Datenschutz-Audit DEL-02). Ein fester Wert genügt nicht - die
    Aufbewahrung der Sicherungen lässt sich bis 3650 Tage einstellen, und ein Restore eines älteren
    Punkts fände seine Löschungen sonst nicht mehr im Journal."""
    from datetime import UTC

    from app.core.config import settings

    configured = int(settings.erasure_journal_retention_days)
    oldest = db.scalar(text("SELECT min(snapshot_at) FROM backup_set WHERE state IN ('completed', 'partial')"))
    if oldest is None:
        return configured
    age_days = ((now or datetime.now(UTC)) - oldest).days + 1
    return max(configured, age_days + RETENTION_MARGIN_DAYS)


def purge(db: Session, *, retention_days: int) -> int:
    deleted = db.scalar(text("SELECT erasure_journal_purge(:days)"), {"days": retention_days})
    db.commit()
    return int(deleted or 0)


# Höchstens so viele Einzelnachweise im Ergebnis (Ereignis/Bericht des Restores); die Zähler bleiben exakt.
DETAIL_LIMIT = 200


class StillLinked(Exception):
    """Die Datei wurde NACH der ursprünglichen Löschung neu verknüpft (siehe _erase_stored_file)."""

    def __init__(self, tables: list[str]) -> None:
        super().__init__("neu verknüpft: " + ", ".join(tables))
        self.tables = tables


def apply(db: Session, entries: list[ErasureEntry], *, tenant_id: int | None = None, skip_kinds: tuple[str, ...] = (),
          resolved: list[ErasureEntry] | None = None) -> dict[str, Any]:
    """Führt die Löschungen erneut aus. ``tenant_id``: nur innerhalb dieses Mandanten (Mandanten-Kopie).
    Nicht mehr vorhandene Objekte zählen als erledigt; ein Fehler bei einem Eintrag bricht nicht ab,
    sondern wird gezählt und einzeln ausgewiesen (``failures``: Art, ID, Grund - der Restore meldet
    sie). ``relinked``: Dateien, die bewusst stehen bleiben, weil sie nach der Löschung neu verknüpft
    wurden. Eine im Sicherungsstand noch im Papierkorb liegende Datei wird ebenfalls gefunden und
    endgültig gelöscht. Verzichtete Einträge (waived_at) werden nie angewendet. ``resolved``: nimmt
    die erledigten Einträge auf (gelöscht oder bereits weg) - nur diese gehören ins Journal der
    Zieldatenbank, damit ein erneuter Lauf Fehlgeschlagenes wieder versucht."""
    with include_trashed(db):
        return _apply(db, entries, tenant_id=tenant_id, skip_kinds=skip_kinds, resolved=resolved)


def _detail(entry: ErasureEntry, reason: str) -> dict[str, str]:
    return {"kind": entry.kind, "id": str(entry.subject_public_id), "reason": reason}


def describe(details: list[dict[str, str]], *, limit: int = 10) -> str:
    """Einzelnachweise als Text für Meldungen: «stored_file <id> (Grund), …»."""
    parts = [f"{item['kind']} {item['id']} ({item['reason']})" for item in details[:limit]]
    if len(details) > limit:
        parts.append(f"… und {len(details) - limit} weitere")
    return ", ".join(parts)


def _models() -> dict[str, Any]:
    from app.models import AppUser, CalDavConnection, ClaudeConnection, Event, Protocol, StoredFile, SubmissionAssignment, SubmissionUpload, Tenant
    from app.models.entities import CalendarFeed

    return {
        "tenant": Tenant, "app_user": AppUser, "protocol": Protocol, "event": Event,
        "submission_assignment": SubmissionAssignment, "submission_upload": SubmissionUpload, "stored_file": StoredFile,
        "claude_connection": ClaudeConnection,
        "caldav_connection": CalDavConnection,
        "caldav_secret": CalDavConnection,
        "calendar_feed_token": CalendarFeed,
        "calendar_feed": CalendarFeed,
    }


def _find(db: Session, entry: ErasureEntry, tenant_id: int | None):
    """Das Objekt eines Eintrags in ``db`` - None, wenn es fehlt oder (Mandanten-Kopie) einem anderen
    Mandanten gehört."""
    model = _models()[entry.kind]
    target = db.scalar(select(model).where(model.public_id == entry.subject_public_id))
    if target is None or (tenant_id is not None and _tenant_of(db, entry.kind, target) != tenant_id):
        return None
    return target


def _apply(db: Session, entries: list[ErasureEntry], *, tenant_id: int | None, skip_kinds: tuple[str, ...],
           resolved: list[ErasureEntry] | None = None) -> dict[str, Any]:
    from app.core.error_log import record_system_error

    failures: list[dict[str, str]] = []
    relinked: list[dict[str, str]] = []
    result: dict[str, Any] = {"applied": 0, "missing": 0, "failed": 0, "skipped": 0, "relinked": 0}
    for entry in entries:
        if entry.kind in skip_kinds or entry.waived_at is not None:
            result["skipped"] += 1
            continue
        target = _find(db, entry, tenant_id)
        if target is None:
            result["missing"] += 1
            if resolved is not None:
                resolved.append(entry)
            continue
        try:
            _erase(db, entry, target)
            result["applied"] += 1
            if resolved is not None:
                resolved.append(entry)
        except StillLinked as exc:
            # Kein Rollback: die Prüfung kommt vor jeder Änderung, es gibt nichts zurückzunehmen.
            result["relinked"] += 1
            if len(relinked) < DETAIL_LIMIT:
                relinked.append(_detail(entry, str(exc)))
        except Exception as exc:  # noqa: BLE001 - einzelner Eintrag, Restore läuft weiter und weist ihn einzeln aus
            db.rollback()
            _logger.exception("Löschjournal: %s %s konnte nicht erneut gelöscht werden", entry.kind, entry.subject_public_id)
            record_system_error(db, exc=exc)
            result["failed"] += 1
            if len(failures) < DETAIL_LIMIT:
                # Nur die Fehlerklasse: Meldungstexte (SQL, Pfade) stehen im Fehlerprotokoll.
                failures.append(_detail(entry, type(exc).__name__))
    result["failures"] = failures
    result["relinked_items"] = relinked
    return result


def _tenant_of(db: Session, kind: str, target) -> int | None:
    from app.models import SubmissionAssignment

    if kind == "tenant":
        return target.id
    if kind == "submission_upload":
        return db.scalar(select(SubmissionAssignment.tenant_id).where(SubmissionAssignment.id == target.assignment_id))
    return target.tenant_id


def _erase(db: Session, entry: ErasureEntry, target) -> None:
    from app.services import deletion_service
    from app.services.file_service import FileService

    kind = entry.kind
    if kind == "tenant":
        from app.services.admin_tenant_service import AdminTenantService

        AdminTenantService().delete_tenant(db, target.id)
    elif kind == "app_user":
        from app.services.participant_service import ParticipantService

        ParticipantService().delete_participant(db, target.id, tenant_id=target.tenant_id)
    elif kind == "protocol":
        deletion_service.delete_protocol(db, target, delete_file_ids=None, actor_user_id=None, file_service=FileService())
    elif kind == "event":
        from app.services.event_service import EventService

        EventService().delete_event(db, target.id)
    elif kind == "submission_assignment":
        deletion_service.delete_assignment(db, target, delete_file_ids=None, actor_user_id=None, file_service=FileService())
    elif kind == "submission_upload":
        from app.models import StoredFile, SubmissionUploadFile

        rows = db.execute(
            select(SubmissionUploadFile, StoredFile)
            .join(StoredFile, StoredFile.id == SubmissionUploadFile.stored_file_id)
            .where(SubmissionUploadFile.upload_id == target.id)
        ).all()
        if rows:
            deletion_service.delete_submission_files(db, [(row[0], row[1]) for row in rows], file_service=FileService())
        else:
            db.delete(target)
            db.commit()
    elif kind == "stored_file":
        _erase_stored_file(db, entry, target)
    elif kind == "claude_connection":
        from app.claude_access import connections

        connections.revoke_replayed(db, target)
    elif kind == "caldav_connection":
        from app.services.caldav import connections as caldav_connections

        caldav_connections.revoke_replayed(db, target)
    elif kind == "caldav_secret":
        from app.services.caldav import connections as caldav_connections

        caldav_connections.invalidate_secret_replayed(db, target)
    elif kind == "calendar_feed_token":
        from app.services import calendar_feed_service

        calendar_feed_service.rotate_token_replayed(db, target)
    elif kind == "calendar_feed":
        from app.services import calendar_feed_service

        calendar_feed_service.delete_replayed(db, target)


def invalidate_claude_tokens(db: Session, *, tenant_id: int | None = None) -> int:
    """Nach jedem Restore: alle Tokens des Claude-Zugriffs ungültig (Plan Abschnitt 3, «Restore»).
    Ein Sicherungsstand enthält Token-Hashes, die längst rotiert oder widerrufen waren - lieber
    verbindet die Person neu. ``tenant_id``: nur dieser Mandant (Mandanten-Kopie). Committet nicht."""
    if tenant_id is None:
        result = db.execute(text("DELETE FROM claude_connection_token"))
    else:
        result = db.execute(text("DELETE FROM claude_connection_token WHERE tenant_id = :tenant_id"), {"tenant_id": tenant_id})
    # 1.11: offene Download-Links für Originaldateien ebenso (Hashes aus dem Sicherungsstand; ältere
    # Stände vor Migration 0555 haben die Tabelle noch nicht)
    if db.execute(text("SELECT to_regclass('public.claude_original_link') IS NOT NULL")).scalar():
        if tenant_id is None:
            db.execute(text("DELETE FROM claude_original_link"))
        else:
            db.execute(text("DELETE FROM claude_original_link WHERE tenant_id = :tenant_id"), {"tenant_id": tenant_id})
    return int(result.rowcount or 0)


def erase_gallery_file(db: Session, stored_file) -> None:
    """Eine Galerie-Datei endgültig löschen (Aufbewahrungsregel «Fotos», tenant_retention_service):
    Galerie- und Protokollbild-Verweise lösen, dann FileEraser (journalisiert). Hängt die Datei noch
    anderswo (Einreichung, Word-Import, Pendenz, Export), bleibt sie - das ist KEIN Replay: hier gibt
    es keinen Journal-Eintrag, der belegt, dass diese Verweise schon einmal gelöscht wurden.
    Committet wie die übrigen Löschwege."""
    from sqlalchemy import delete

    from app.models import GalleryImage, ProtocolImage
    from app.services.file_eraser import FileEraser, is_referenced
    from app.services.file_service import FileService

    if is_referenced(db, stored_file.id):
        db.execute(delete(GalleryImage).where(GalleryImage.stored_file_id == stored_file.id))
        db.execute(delete(ProtocolImage).where(ProtocolImage.stored_file_id == stored_file.id))
        db.flush()
        if is_referenced(db, stored_file.id):
            raise RuntimeError("Datei wird noch verwendet")
    eraser = FileEraser(FileService())
    eraser.erase(db, stored_file)
    db.commit()
    eraser.after_commit(db)


def _erase_stored_file(db: Session, entry: ErasureEntry, target) -> None:
    """Dateilöschung nachspielen - samt der Verweise, die im wiederhergestellten Stand wieder da sind.

    Als die Datei ursprünglich gelöscht wurde, zeigte nichts mehr auf sie (FileEraser löscht nur
    Unverknüpftes bzw. der Löschweg entfernte den Verweis im selben Zug: Einreichungsdatei,
    Word-Import-Zeile, Galerie-Eintrag). Jeder Verweis, der ÄLTER ist als der Journal-Eintrag, wurde
    also vor oder mit der Löschung entfernt und gehört im wiederhergestellten Stand ebenfalls weg -
    sonst käme die gelöschte Datei über genau diesen Verweis zurück (Datenschutz-Audit DEL-03:
    bisher scheiterte der Eintrag daran und blockierte den ganzen Restore).

    Abwägung «legitim neu verknüpft»: Ein Verweis, der JÜNGER ist als der Eintrag, kann nicht aus dem
    Sicherungsstand stammen. Er entsteht nur, wenn nach einem Restore ohne Replay weitergearbeitet
    und das Journal erst später angewendet wird (Handgriff nach Katastrophen-Restore, RUNBOOK Abschnitt 15).
    Dann hat jemand die Datei bewusst neu verwendet; sie bleibt stehen und wird einzeln ausgewiesen
    (``relinked``), statt still zu verschwinden oder den Lauf scheitern zu lassen. Im Voll-Restore
    über die Oberfläche (Replay vor dem Umschalten) kommt das nicht vor."""
    from sqlalchemy import delete, update

    from app.core.storage import ABGABEBOX
    from app.models import DocumentExport, FinanceReceipt, GalleryImage, ProtocolImage, ProtocolTodoFile, StoredFile, SubmissionUploadFile, WordImportDocument
    from app.services import deletion_service
    from app.services.file_eraser import FileEraser
    from app.services.file_service import FileService
    from app.services.stored_file_location import namespace_for_stored_file

    references = (
        (ProtocolImage, ProtocolImage.stored_file_id), (GalleryImage, GalleryImage.stored_file_id),
        (GalleryImage, GalleryImage.live_video_stored_file_id), (WordImportDocument, WordImportDocument.stored_file_id),
        (SubmissionUploadFile, SubmissionUploadFile.stored_file_id), (ProtocolTodoFile, ProtocolTodoFile.stored_file_id),
        (DocumentExport, DocumentExport.stored_file_id), (FinanceReceipt, FinanceReceipt.stored_file_id),
    )
    newer = sorted({
        model.__tablename__ for model, column in references
        if db.scalar(select(column).where(column == target.id, model.created_at > entry.created_at).limit(1)) is not None
    })
    if newer:
        raise StillLinked(newer)

    file_id = target.id
    # Namespace (Abgabebox oder Hauptspeicher) hängt an den Einreichungszeilen - vor deren Löschung bestimmen.
    namespace = namespace_for_stored_file(db, target)
    upload_rows = list(db.scalars(select(SubmissionUploadFile).where(SubmissionUploadFile.stored_file_id == file_id)))
    db.execute(delete(GalleryImage).where(GalleryImage.stored_file_id == file_id))
    db.execute(update(GalleryImage).where(GalleryImage.live_video_stored_file_id == file_id).values(live_video_stored_file_id=None))
    db.execute(delete(ProtocolImage).where(ProtocolImage.stored_file_id == file_id))
    db.execute(delete(WordImportDocument).where(WordImportDocument.stored_file_id == file_id))
    db.execute(delete(ProtocolTodoFile).where(ProtocolTodoFile.stored_file_id == file_id))
    db.execute(delete(FinanceReceipt).where(FinanceReceipt.stored_file_id == file_id))
    # Wie beim Original (ON DELETE SET NULL): der Export-Datensatz bleibt als Nachweis ohne Datei.
    db.execute(update(DocumentExport).where(DocumentExport.stored_file_id == file_id).values(stored_file_id=None))
    db.flush()
    eraser = FileEraser(FileService())
    erased = 0
    if upload_rows:
        # Bestehender Löschweg: räumt Album-/Linkeinträge unter der ID der Einreichungsdatei mit ab
        # und entfernt eine dadurch leer gewordene Einreichung (samt eigenem Journal-Eintrag).
        erased = deletion_service.delete_submission_files(db, [(row, target) for row in upload_rows], eraser=eraser)
    if not erased and db.scalar(select(StoredFile.id).where(StoredFile.id == file_id)) is not None:
        eraser.erase(db, target, namespace=namespace if not upload_rows else ABGABEBOX)
    db.commit()
    eraser.after_commit(db)
