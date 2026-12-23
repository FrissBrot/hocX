"""Datenzugriff fuer den restricted DB-User. Nur SQLAlchemy-Core select()/insert(),
KEIN db.add()/db.refresh() - siehe Kommentar in app/models.py.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from sqlalchemy import func, insert, select, text
from sqlalchemy.orm import Session

from app.link_scope import bind_link_scope
from app.models import (
    cycle_config_table,
    event_cycle_table,
    event_table,
    list_definition_table,
    list_column_table,
    list_entry_table,
    participant_table,
    stored_file_table,
    submission_assignment_link_table,
    submission_assignment_table,
    submission_link_table,
    submission_manual_element_table,
    submission_upload_file_table,
    submission_upload_log_table,
    submission_upload_table,
    system_error_log_table,
    tenant_feature_table,
)


# Schlüssel der Einreichungen eines Elements: (event_id, list_entry_id, manual_element_id). Das
# Standard-Element einer Einzelabgabe hat kein Ziel (alle drei NULL), wie vor Migration 0198.
ElementKey = tuple[int | None, int | None, int | None]


def element_key(element: dict) -> ElementKey:
    return element.get("event_id"), element.get("list_entry_id"), element.get("manual_element_id")


def _key_filter(key: ElementKey) -> list:
    columns = (
        submission_upload_table.c.event_id,
        submission_upload_table.c.list_entry_id,
        submission_upload_table.c.manual_element_id,
    )
    return [column == value if value is not None else column.is_(None) for column, value in zip(columns, key)]


def get_link_by_token(db: Session, *, token: str) -> dict | None:
    """The one and only entry point into the public Abgabebox: a valid link token. Everything
    else (tenant, reachable Abgaben) is derived from the returned link and nothing is reachable
    without one.

    Bindet die Session zuerst an diesen Link: ab dann sieht die Rolle hocx_abgabebox per
    Row-Level-Security nur noch Daten dieses Mandanten (app/link_scope.py) - auch die Link-Zeile
    selbst ist nur mit passendem Token sichtbar."""
    bind_link_scope(db, token)
    row = db.execute(select(submission_link_table).where(submission_link_table.c.token == token)).mappings().first()
    if row is None:
        return None
    # Organisation zur Löschung vorgemerkt (1.13, Migration 0810): gesperrt, Link wie unbekannt.
    # SECURITY-DEFINER-Funktion - die Rolle hat keine Rechte auf tenant.
    if db.scalar(text("SELECT public.abgabebox_tenant_locked()")):
        return None
    return dict(row)


def get_privacy_notice(db: Session) -> dict | None:
    """Name und Datenschutz-Link des Vereins hinter dem gebundenen Upload-Link (Migration 0147:
    SECURITY-DEFINER-Funktion, keine Spaltenrechte auf tenant)."""
    row = db.execute(text("SELECT tenant_name, privacy_notice_url FROM abgabebox_privacy_notice()")).mappings().first()
    return dict(row) if row else None


def is_feature_enabled(db: Session, *, tenant_id: int, feature_code: str) -> bool:
    """Feature-Gating (0085_plan_pricing): tenant_feature bleibt die alleinige Quelle der
    Wahrheit, auch hier im Public-Service - kein Cross-Service-Call in den Haupt-Backend noetig,
    beide teilen sich dieselbe Postgres-DB (settings.database_url identisch)."""
    row = db.execute(
        select(tenant_feature_table.c.tenant_id).where(
            tenant_feature_table.c.tenant_id == tenant_id,
            tenant_feature_table.c.feature_code == feature_code,
            # Nach einem Downgrade (nur lesen) keine neuen Uploads mehr
            tenant_feature_table.c.access == "full",
        )
    ).first()
    return row is not None


def get_tenant_storage_quota_bytes(db: Session, *, tenant_id: int) -> int | None:
    """Effektives Speicherkontingent des Mandanten (Plan + Pakete bzw. manuelle Ueberschreibung,
    siehe AdminTenantService.recompute_effective_storage_quota im Haupt-Backend) - None bedeutet
    dort wie hier "kein Limit". Fuer den Upload-Quota-Check in routes/public.py, damit der
    oeffentliche Kanal dasselbe Kontingent durchsetzt wie das Haupt-Backend, statt nur der
    globalen ABGABEBOX_TENANT_STORAGE_QUOTA_MB-Konstante.

    Gelesen über abgabebox_storage_quota() (Migration 0183, SECURITY DEFINER): die Funktion liefert
    nur das Kontingent des Mandanten hinter dem gebundenen Link, die Rolle hat kein Recht mehr auf
    tenant. tenant_id ist der Mandant dieses Links (aus _get_tenant_or_404)."""
    del tenant_id
    return db.scalar(text("SELECT public.abgabebox_storage_quota()"))


# Klassifizierung (K5): höchste Stufe, die ein Abgabebox-Link zeigt («intern», Kanal share im
# Katalog permissions/catalog.json). Vertrauliche Aufträge sind über den Link nicht erreichbar; die
# Datenbank-Policy abgabebox_classification (Haupt-Backend, Migration 1180) erzwingt dasselbe.
SHAREABLE_LEVEL = 1


def _shareable():
    return func.greatest(
        func.coalesce(submission_assignment_table.c.classification, 1), func.coalesce(submission_assignment_table.c.classification_min, 0)
    ) <= SHAREABLE_LEVEL


def _event_shareable():
    """Termine bis «intern» (K7): ein vertraulicher Termin erscheint weder als Element noch als
    Bezeichnung eines Listeneintrags. Die RESTRICTIVE-Policy ``event_classification_abgabebox``
    (Haupt-Backend, Migration 1220) erzwingt dasselbe in der Datenbank; hier die zweite Sperre."""
    # Ohne Wert fail-closed (im Haupt-Backend NOT NULL)
    return func.greatest(func.coalesce(event_table.c.classification, 2), func.coalesce(event_table.c.classification_min, 2)) <= SHAREABLE_LEVEL


def _linked_to(link_id: int):
    return submission_assignment_table.c.id.in_(
        select(submission_assignment_link_table.c.assignment_id).where(submission_assignment_link_table.c.link_id == link_id)
    )


def list_active_assignments(db: Session, *, tenant_id: int, link_id: int) -> list[dict]:
    rows = db.execute(
        select(submission_assignment_table).where(
            submission_assignment_table.c.tenant_id == tenant_id,
            submission_assignment_table.c.is_active.is_(True),
            _linked_to(link_id),
            _shareable(),
        )
        # Wie SubmissionRepository.list_assignments im Hauptbackend (Titel, dann id)
        .order_by(submission_assignment_table.c.title.asc(), submission_assignment_table.c.id.asc())
    ).mappings()
    return [dict(row) for row in rows]


def get_assignment_by_slug(db: Session, *, tenant_id: int, link_id: int, public_slug: str) -> dict | None:
    row = db.execute(
        select(submission_assignment_table).where(
            submission_assignment_table.c.tenant_id == tenant_id,
            submission_assignment_table.c.public_slug == public_slug,
            submission_assignment_table.c.is_active.is_(True),
            _linked_to(link_id),
            _shareable(),
        )
    ).mappings().first()
    return dict(row) if row else None


def get_cycle_config(db: Session, *, cycle_config_id: int) -> dict | None:
    row = db.execute(select(cycle_config_table).where(cycle_config_table.c.id == cycle_config_id)).mappings().first()
    return dict(row) if row else None


def list_events_by_tag(
    db: Session,
    *,
    tenant_id: int,
    tag: str,
    cycle_config_id: int | None = None,
    cycle_years: set[int] | None = None,
) -> list[dict]:
    statement = select(event_table).where(event_table.c.tenant_id == tenant_id, event_table.c.tag == tag, _event_shareable())
    if cycle_config_id is not None:
        statement = statement.where(
            event_table.c.id.in_(
                select(event_cycle_table.c.event_id).where(
                    event_cycle_table.c.cycle_config_id == cycle_config_id,
                    event_cycle_table.c.cycle_year.in_(cycle_years or set()),
                )
            )
        )
    # Grundreihenfolge wie SubmissionRepository.list_events_by_tag im Hauptbackend: die sort_order
    # der Abgabe sortiert danach stabil, Gleichstände (gleicher Titel, gleicher Abstand) bleiben so
    # in derselben Reihenfolge wie in der Verwaltung statt in Heap-Reihenfolge.
    rows = db.execute(statement.order_by(event_table.c.event_date.asc(), event_table.c.id.asc())).mappings()
    return [dict(row) for row in rows]


def get_list_definition(db: Session, *, list_definition_id: int) -> dict | None:
    row = db.execute(
        select(list_definition_table).where(list_definition_table.c.id == list_definition_id)
    ).mappings().first()
    return dict(row) if row else None


def get_label_column(db: Session, *, definition: dict) -> dict | None:
    """Spalte, die einen Listeneintrag benennt - gleiche Regel wie das Backend
    (app/services/list_columns.py::label_column): Rolle der Liste, sonst die erste Text- oder
    Termin-Spalte, sonst die erste Spalte."""
    rows = [
        dict(row)
        for row in db.execute(
            select(list_column_table)
            .where(list_column_table.c.list_definition_id == definition["id"])
            .order_by(list_column_table.c.sort_index.asc(), list_column_table.c.id.asc())
        ).mappings()
    ]
    role = next((row for row in rows if row["id"] == definition.get("label_column_id")), None)
    if role is not None:
        return role
    return next((row for row in rows if row["value_type"] in ("text", "event")), rows[0] if rows else None)


def list_list_entries(db: Session, *, list_definition_id: int) -> list[dict]:
    rows = db.execute(
        select(list_entry_table)
        .where(list_entry_table.c.list_definition_id == list_definition_id)
        .order_by(list_entry_table.c.sort_index.asc(), list_entry_table.c.id.asc())
    ).mappings()
    return [dict(row) for row in rows]


def list_manual_elements(db: Session, *, assignment_id: int) -> list[dict]:
    """Elemente einer Einzelabgabe in der Reihenfolge aus dem Formular (RLS: nur der Mandant des Links)."""
    rows = db.execute(
        select(submission_manual_element_table)
        .where(submission_manual_element_table.c.assignment_id == assignment_id)
        .order_by(submission_manual_element_table.c.sort_index.asc(), submission_manual_element_table.c.id.asc())
    ).mappings()
    return [dict(row) for row in rows]


def get_participants(db: Session, *, participant_ids: list[int]) -> dict[int, dict]:
    if not participant_ids:
        return {}
    rows = db.execute(
        select(participant_table).where(participant_table.c.id.in_(participant_ids))
    ).mappings()
    return {row["id"]: dict(row) for row in rows}


def get_events(db: Session, *, tenant_id: int, event_ids: list[int]) -> dict[int, dict]:
    if not event_ids:
        return {}
    rows = db.execute(
        select(event_table).where(event_table.c.tenant_id == tenant_id, event_table.c.id.in_(event_ids), _event_shareable())
    ).mappings()
    return {row["id"]: dict(row) for row in rows}


def latest_status_by_element(db: Session, *, assignment_id: int) -> dict[ElementKey, str]:
    """Letzter Status je (event_id, list_entry_id, manual_element_id), berechnet aus der append-only
    Log-Tabelle.

    Bewusst ohne submitted_at (nicht gegrantet) - nur (id, Ziel, status).
    """
    rows = db.execute(
        select(
            submission_upload_table.c.id,
            submission_upload_table.c.event_id,
            submission_upload_table.c.list_entry_id,
            submission_upload_table.c.manual_element_id,
            submission_upload_table.c.status,
        )
        .where(submission_upload_table.c.assignment_id == assignment_id)
        .order_by(submission_upload_table.c.id.asc())
    )
    latest: dict[ElementKey, str] = {}
    for row in rows:
        latest[(row.event_id, row.list_entry_id, row.manual_element_id)] = row.status
    return latest


def list_checksums_for_element(
    db: Session, *, assignment_id: int, event_id: int | None, list_entry_id: int | None, manual_element_id: int | None = None
) -> set[str]:
    """SHA-256-Checksums aller bereits fuer dieses Abgabe-Element hochgeladenen Dateien -
    fuer die Exakt-Duplikat-Pruefung in routes/public.py (verhindert, dass dieselbe Datei
    zweimal fuers gleiche Element eingereicht wird). Element-Scope statt mandantenweit,
    damit ein zufaelliger Hash-Treffer zwischen zwei verschiedenen Personen keine legitime
    Abgabe blockiert."""
    rows = db.execute(
        # source_checksum_sha256: schreibt hocX ein korrigiertes Aufnahmedatum in die Datei
        # (Backend-Migration 0203), ändert sich checksum_sha256 - die ursprünglich abgegebene
        # Datei bleibt trotzdem ein Duplikat (Spaltenrecht ebenfalls aus 0203).
        select(stored_file_table.c.checksum_sha256, stored_file_table.c.source_checksum_sha256)
        .select_from(
            submission_upload_file_table.join(
                submission_upload_table,
                submission_upload_table.c.id == submission_upload_file_table.c.upload_id,
            ).join(
                stored_file_table,
                stored_file_table.c.id == submission_upload_file_table.c.stored_file_id,
            )
        )
        .where(
            submission_upload_table.c.assignment_id == assignment_id,
            *_key_filter((event_id, list_entry_id, manual_element_id)),
            submission_upload_file_table.c.withdrawn_at.is_(None),
            stored_file_table.c.checksum_sha256.is_not(None),
            # Nur Dateien, die angekommen sind oder noch geprüft werden: eine Datei mit
            # gescheitertem Nachscan (error, in der Verwaltung gesperrt) oder Schadware-Befund ist
            # keine Abgabe - dieselbe Datei erneut abzugeben darf nicht still «erfolgreich» sein,
            # ohne dass etwas gespeichert wird (Spaltenrecht: Migration 0201).
            func.coalesce(stored_file_table.c.scan_status, "clean").not_in(("error", "infected")),
        )
    )
    return {value for row in rows for value in row if value}


def list_assignment_image_hashes(db: Session, *, assignment_id: int) -> list[tuple[int, str]]:
    """(id, perceptual_hash) aller bereits gehashten Bilder, die in diese Abgabe eingereicht
    wurden - fuer die Bild-Aehnlichkeitswarnung. Bewusst nicht mehr mandantenweit
    (Security-Audit SEC-011): sonst konnte ein anonymer Link-Inhaber pruefen, ob ein bestimmtes
    Foto irgendwo im Verein (Galerie, Protokoll) vorhanden ist."""
    rows = db.execute(
        select(stored_file_table.c.id, stored_file_table.c.perceptual_hash)
        .select_from(
            submission_upload_file_table.join(
                submission_upload_table,
                submission_upload_table.c.id == submission_upload_file_table.c.upload_id,
            ).join(
                stored_file_table,
                stored_file_table.c.id == submission_upload_file_table.c.stored_file_id,
            )
        )
        .where(
            submission_upload_table.c.assignment_id == assignment_id,
            stored_file_table.c.perceptual_hash.is_not(None),
        )
    )
    return [(row[0], row[1]) for row in rows]


def count_files_by_element(db: Session, *, assignment_id: int) -> dict[ElementKey, int]:
    """Anzahl bereits hochgeladener Dateien je (event_id, list_entry_id, manual_element_id), ueber alle
    kumulativen Upload-Vorgaenge eines Elements hinweg - fuer die "bereits hochgeladen"-Anzeige
    in der Abgabebox. Zaehlt nur Zeilenanzahl (submission_upload_file), liest nie original_name/
    storage_path aus stored_file - die restricted Rolle darf hier keine Dateinamen/-pfade
    preisgeben (siehe Kommentar am submission_upload_table-Grant in Migration 0020_abgabebox).
    """
    rows = db.execute(
        select(
            submission_upload_table.c.event_id,
            submission_upload_table.c.list_entry_id,
            submission_upload_table.c.manual_element_id,
            func.count(submission_upload_file_table.c.id).label("file_count"),
        )
        .select_from(
            submission_upload_file_table.join(
                submission_upload_table,
                submission_upload_table.c.id == submission_upload_file_table.c.upload_id,
            )
        )
        .where(submission_upload_table.c.assignment_id == assignment_id, submission_upload_file_table.c.withdrawn_at.is_(None))
        .group_by(
            submission_upload_table.c.event_id, submission_upload_table.c.list_entry_id, submission_upload_table.c.manual_element_id
        )
    )
    counts: dict[ElementKey, int] = {(row.event_id, row.list_entry_id, row.manual_element_id): row.file_count for row in rows}
    # In der App direkt verknüpfte Dateien zählen wie im Backend (submission_upload_rules) mit; die
    # Rolle darf gallery_image nicht lesen, die Funktion liefert nur Zahlen (Migration 0175)
    for row in db.execute(
        text("SELECT event_id, list_entry_id, manual_element_id, file_count FROM public.submission_linked_file_counts(:assignment_id)"),
        {"assignment_id": assignment_id},
    ):
        key = (row.event_id, row.list_entry_id, row.manual_element_id)
        counts[key] = counts.get(key, 0) + row.file_count
    return counts


def withdrawn_elements(db: Session, *, assignment_id: int) -> set[ElementKey]:
    """Elemente mit zurückgezogenen Dateien (Migration 0182/0198, SECURITY DEFINER, nur im Mandanten
    des gesetzten Links)."""
    rows = db.execute(
        text("SELECT event_id, list_entry_id, manual_element_id FROM public.submission_withdrawn_elements(:assignment_id)"),
        {"assignment_id": assignment_id},
    ).all()
    return {(row[0], row[1], row[2]) for row in rows}


def insert_upload_log(
    db: Session,
    *,
    assignment_id: int,
    element_ref: str,
    status: str,
    error_message: str | None = None,
) -> None:
    db.execute(
        insert(submission_upload_log_table).values(
            assignment_id=assignment_id,
            element_ref=_without_nul(element_ref),
            status=status,
            # Dateiname aus dem Upload (z. B. «Datei zu gross: …») kann ein NUL tragen.
            error_message=_without_nul(error_message),
        )
    )
    db.commit()


# Upload-Verlauf: höchstens so viele Datei-Zeilen je Anfrage (öffentlicher Endpunkt, Mengenbremse)
MAX_FILE_LOG_ROWS = 10
# Steuer- und Bidi-Zeichen (Security-Review N-2) - wie upload_pipeline.safe_entry_name im Backend
_UNSAFE_NAME_CHARS = re.compile("[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def safe_log_name(name: str | None) -> str | None:
    """Nur der Dateiname ohne Pfad und ohne Steuerzeichen, höchstens 255 Zeichen."""
    if not name:
        return None
    base = _UNSAFE_NAME_CHARS.sub("", str(name)).replace("\\", "/").rsplit("/", 1)[-1].strip()
    return base[:255] or None
# Statuswerte der Datei-Zeilen - das Backend blendet sie im Abgabe-Protokoll aus (nur Upload-Verlauf)
FILE_LOG_STATUSES = ("file_rejected", "file_duplicate")


def insert_file_logs(
    db: Session,
    *,
    assignment_id: int,
    element_ref: str,
    request_ref,
    upload_id: int | None,
    files: list[tuple[str, str | None, int | None]],
) -> None:
    """Je abgelehnter (Grund) bzw. doppelter (duplicate_exact) Datei eine Zeile in
    submission_upload_log; der Trigger aus Backend-Migration 0254 legt daraus Zeilen im
    Upload-Vorgang an. files: (Grund, Dateiname, Grösse). Committet."""
    rows = [
        {
            "assignment_id": assignment_id,
            "element_ref": element_ref,
            "status": "file_duplicate" if reason == "duplicate_exact" else "file_rejected",
            "error_message": None,
            "request_ref": request_ref,
            "upload_id": upload_id,
            "reason_code": reason,
            "file_name": safe_log_name(name),
            "file_size": size,
        }
        for reason, name, size in files[:MAX_FILE_LOG_ROWS]
    ]
    if not rows:
        return
    db.execute(insert(submission_upload_log_table), rows)
    db.commit()


# Gemeinsam mit backend/app/services/submission_service.py (SUBMISSION_ELEMENT_LOCK_NAMESPACE)
SUBMISSION_ELEMENT_LOCK_NAMESPACE = 909100002


class ElementClosedError(Exception):
    """Das Element wurde geschlossen, während der Upload lief."""


class TooManyFilesError(Exception):
    """Das Dateilimit des Elements wurde durch einen parallelen Upload erreicht (max_files_per_element)."""

    def __init__(self, already: int, max_files: int):
        super().__init__(f"{already} von {max_files} Dateien bereits vorhanden")
        self.already = already
        self.max_files = max_files


class UploadDiscardedError(ElementClosedError):
    """Abgabe deaktiviert oder vom Link genommen, während der Upload lief (Entscheid E8)."""


def _assignment_reachable(db: Session, *, assignment_id: int, link_id: int) -> bool:
    """Ist die Abgabe noch aktiv und über diesen Link erreichbar (wie get_assignment_by_slug)?"""
    row = db.execute(
        select(submission_assignment_table.c.id).where(
            submission_assignment_table.c.id == assignment_id,
            submission_assignment_table.c.is_active.is_(True),
            _linked_to(link_id),
            _shareable(),
        )
    ).first()
    return row is not None


def _upload_target_exists(db: Session, *, assignment_id: int, key: ElementKey) -> bool:
    """Unter dem Element-Lock: gibt es die Abgabe und (bei Einzelabgaben) das Element noch? Das
    Backend löscht beides unter demselben Lock (deletion_service.delete_assignment,
    SubmissionService._delete_manual_element); ein Upload, der währenddessen lief, darf danach
    nichts mehr speichern. Das Standard-Element hat kein Ziel in der Einreichung (kein
    Fremdschlüssel) - ohne diese Prüfung entstünde eine Einreichung an einem entfernten Element.
    Termin und Listeneintrag sichert der Fremdschlüssel (Backend sperrt die Zeile beim Löschen)."""
    exists = db.execute(
        select(submission_assignment_table.c.id).where(submission_assignment_table.c.id == assignment_id)
    ).first()
    if exists is None:
        return False
    event_id, list_entry_id, manual_element_id = key
    if event_id is not None or list_entry_id is not None:
        return True
    elements = list_manual_elements(db, assignment_id=assignment_id)
    if manual_element_id is not None:
        return any(element["id"] == manual_element_id for element in elements)
    # Ohne Elemente (Altbestand, Listen-/Terminabgabe ohne Ziel gibt es nicht): die Abgabe selbst
    return not elements or any(element["is_default"] for element in elements)


def insert_full_upload(
    db: Session,
    *,
    assignment_id: int,
    event_id: int | None,
    list_entry_id: int | None,
    files: list[dict],
    close_after: bool = False,
    manual_element_id: int | None = None,
    link_id: int | None = None,
    max_files: int | None = None,
) -> int:
    """Insert submission_upload + all stored_files + upload_files in one transaction.

    close_after: zusaetzlich eine status='closed'-Zeile hinter der Abgabe einfuegen (automatisches
    Schliessen, siehe submission_assignment.auto_close) - in derselben Transaktion, damit das
    Element nie mit der Abgabe, aber ohne die Schliessung sichtbar wird.

    Unter dem Element-Lock der Abgabe (gemeinsam mit backend submission_service.close_element):
    wurde das Element inzwischen von Hand geschlossen, wird nichts gespeichert (ElementClosedError).
    link_id: zusätzlich prüfen, ob die Abgabe noch aktiv und über diesen Link erreichbar ist
    (UploadDiscardedError, Entscheid E8).
    max_files: Dateilimit des Elements; unter dem Element-Lock neu gezählt, weil der Mandanten-Lock
    des Uploads schon vor dem Einfügen freigegeben ist und ein paralleler Upload inzwischen
    eingefügt haben kann (TooManyFilesError).
    """
    db.execute(
        text("SELECT pg_advisory_xact_lock(:ns, :assignment_id)"),
        {"ns": SUBMISSION_ELEMENT_LOCK_NAMESPACE, "assignment_id": assignment_id},
    )
    if latest_status_by_element(db, assignment_id=assignment_id).get((event_id, list_entry_id, manual_element_id)) == "closed":
        db.rollback()
        raise ElementClosedError()
    if not _upload_target_exists(db, assignment_id=assignment_id, key=(event_id, list_entry_id, manual_element_id)):
        db.rollback()
        raise ElementClosedError()
    if link_id is not None and not _assignment_reachable(db, assignment_id=assignment_id, link_id=link_id):
        db.rollback()
        raise UploadDiscardedError()
    if max_files is not None:
        already = count_files_by_element(db, assignment_id=assignment_id).get((event_id, list_entry_id, manual_element_id), 0)
        if already + len(files) > max_files:
            db.rollback()
            raise TooManyFilesError(already, max_files)
    upload_result = db.execute(
        insert(submission_upload_table)
        .values(
            assignment_id=assignment_id,
            event_id=event_id,
            list_entry_id=list_entry_id,
            manual_element_id=manual_element_id,
            status="submitted",
            submitted_at=datetime.now(UTC),
        )
        .returning(submission_upload_table.c.id)
    )
    upload_id = upload_result.scalar_one()

    for sort_index, f in enumerate(files):
        file_result = db.execute(
            insert(stored_file_table)
            .values(
                tenant_id=f["tenant_id"],
                original_name=f["original_name"],
                mime_type=f["mime_type"],
                storage_path=f["storage_path"],
                file_size_bytes=f["file_size_bytes"],
                checksum_sha256=f["checksum_sha256"],
                perceptual_hash=f.get("perceptual_hash"),
                # Per-file, no longer a single status applied to the whole batch (audit
                # finding, 2026-08-25) - see routes/public.py's upload().
                scan_status=f["scan_status"],
                # Aufnahmedatum/GPS/Kamera, serverseitig gelesen (app/image_metadata.py).
                **f.get("image_metadata", {}),
            )
            .returning(stored_file_table.c.id)
        )
        stored_file_id = file_result.scalar_one()
        db.execute(
            insert(submission_upload_file_table).values(
                upload_id=upload_id,
                stored_file_id=stored_file_id,
                sort_index=sort_index,
            )
        )
        if f.get("video") is not None:
            register_video(db, stored_file_id=stored_file_id, video=f["video"])

    if close_after:
        db.execute(
            insert(submission_upload_table).values(
                assignment_id=assignment_id,
                event_id=event_id,
                list_entry_id=list_entry_id,
                manual_element_id=manual_element_id,
                status="closed",
                submitted_at=None,
            )
        )

    db.commit()
    return upload_id


def register_video(db: Session, *, stored_file_id: int, video: dict) -> None:
    """Video an die Verarbeitung übergeben (video_asset: Abspielkopie, Standbild, Vorschau durch den
    media-worker, Backend-Migration 0410). Über die SECURITY-DEFINER-Funktion abgabebox_register_video:
    die Rolle hat keine Rechte auf video_asset und tenant; die Funktion prüft, dass die Datei zum
    Mandanten des gebundenen Links gehört und in einer seiner Abgaben eingereicht wurde. Läuft in
    der Transaktion von insert_full_upload - ohne Zeile kein Video."""
    db.execute(
        text(
            "SELECT public.abgabebox_register_video(:stored_file_id, :duration_ms, :rotation, :width, :height, "
            ":has_telemetry, CAST(:meta_regions AS jsonb))"
        ),
        {
            "stored_file_id": stored_file_id,
            "duration_ms": video.get("duration_ms"),
            "rotation": video.get("rotation"),
            "width": video.get("width"),
            "height": video.get("height"),
            "has_telemetry": bool(video.get("has_telemetry")),
            "meta_regions": json.dumps(video.get("meta_regions") or {}),
        },
    )


# Personendaten aus Fehlertexten entfernen (Datenschutz-Audit PRIV-002), gleiche Regeln wie
# backend/app/core/error_log.redact - bewusst kopiert, dieser Dienst importiert nichts aus dem Backend.
_REDACTIONS = (
    (re.compile(r"(Key \([^)]*\)=\().*?(\) (?:already exists|is not present|is still referenced|conflicts))"), r"\1<redacted>\2"),
    (re.compile(r"(Failing row contains \().*(\)\.?)$", re.M), r"\1<redacted>\2"),
    (re.compile(r"\[parameters: .*?\](?=\n|$)", re.S | re.M), "[parameters: <redacted>]"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<email>"),
)


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


# Der Abgabebox-Link trägt sein Zugangsgeheimnis im Pfad (/api/public/{link_token}/…). Ohne
# Maskierung stünde es bei jedem 500 im Fehlerprotokoll bzw. Log - wer es liest, könnte danach
# selbst hochladen (SECURITY-RULES 5.1, wie backend/app/core/error_log.redact_path). Ausgenommen
# sind die festen öffentlichen Pfade ohne Geheimnis.
_PATH_SECRET = re.compile(r"^/api/public/(?!(?:verify|maintenance-status)(?:/|$))[^/]+")


def redact_path(path: str | None) -> str | None:
    if path is None:
        return None
    return _PATH_SECRET.sub("/api/public/<token>", path, count=1)


def _without_nul(value: str | None) -> str | None:
    """Postgres-Textfelder können kein NUL enthalten (psycopg: DataError). Pfad (dekodiert, %00)
    und Fehlertexte können eines tragen - der Eintrag scheiterte dann, und _record_error
    verschluckt das: der Fehler verschwand ganz aus dem Fehlerprotokoll."""
    return value.replace("\x00", "\\x00") if value is not None else None


def insert_error_log(
    db: Session,
    *,
    tenant_id: int | None,
    request_method: str | None,
    request_path: str | None,
    status_code: int | None,
    error_type: str,
    error_message: str,
    traceback: str | None,
) -> None:
    db.execute(
        insert(system_error_log_table).values(
            source="abgabebox-backend",
            tenant_id=tenant_id,
            actor_email=None,
            request_method=_without_nul(request_method),
            request_path=_without_nul(redact_path(request_path)),
            status_code=status_code,
            error_type=_without_nul(error_type),
            error_message=_without_nul(redact(error_message)[:4000]),
            traceback=_without_nul(redact(traceback or "")[:20000]) or None,
        )
    )
    db.commit()


def get_tenant_storage_usage_bytes(db: Session, *, tenant_id: int) -> int:
    return int(db.scalar(text("SELECT public.upload_storage_usage(:tenant_id)"), {"tenant_id": tenant_id}) or 0)


def upload_path_referenced(db: Session, path: str) -> bool:
    return bool(db.scalar(text("SELECT public.upload_path_referenced(:path)"), {"path": path}))


def verify_document(db: Session, *, sha256: str) -> dict | None:
    """Öffentliche Prüfung eines PDFs über seinen SHA-256 (Prüfseite /verify).

    Die restricted Rolle darf weder das Dokumentenregister noch die View lesen, nur die
    SECURITY-DEFINER-Funktion verify_document() aufrufen (Migration 0117): sie liefert höchstens
    eine Zeile für einen bekannten Hash, und was angezeigt werden darf (Name, Logo, Abzeichen,
    Hinweis auf neuere Version), entscheidet allein die View dahinter."""
    row = db.execute(text("SELECT * FROM verify_document(:sha256)"), {"sha256": sha256}).mappings().first()
    return dict(row) if row else None


def verify_document_pages(db: Session, *, document_id: str, fingerprints: list[str]) -> dict | None:
    """Veränderte Datei über die Dokument-ID zuordnen und Seiten vergleichen (SECURITY-DEFINER-
    Funktion verify_document_pages, Migration 0185). Liefert nur «stimmt / stimmt nicht» je Seite,
    nie gespeicherte Fingerabdrücke oder den Hash."""
    row = db.execute(
        text("SELECT * FROM verify_document_pages(CAST(:document_id AS uuid), CAST(:fingerprints AS text[]))"),
        {"document_id": document_id, "fingerprints": fingerprints},
    ).mappings().first()
    return dict(row) if row else None


def verify_site(db: Session, *, domain: str) -> dict | None:
    """Mandant hinter einer Prüf-Domain (SECURITY-DEFINER-Funktion verify_site, Migration 0126).
    Liefert nur etwas für eine aktive Prüf-Domain mit gebuchtem Feature und freigegebener Anzeige."""
    row = db.execute(text("SELECT * FROM verify_site(:domain)"), {"domain": domain}).mappings().first()
    return dict(row) if row else None
