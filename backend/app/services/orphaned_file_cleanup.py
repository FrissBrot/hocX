"""Verwaiste Dateien aufräumen (Job ``orphaned_file_cleanup``, Datenschutz-Audit PRIV-003/004).

Verwaist ist eine Datei (``stored_file``), auf die nichts mehr zeigt: sie ist in keiner Ansicht
erreichbar, liegt aber weiter im Speicher und in Backups. Solche Dateien entstanden über Löschpfade,
die ``file_eraser.FileEraser`` umgingen (z. B. das Löschen eines Termins mit
Abgabebox-Einreichungen). Der Systemstatus meldet sie nach 24 h (``_check_orphaned_files``); dieser
Job löscht sie nach ``ORPHAN_CLEANUP_MIN_AGE`` endgültig über denselben ``FileEraser`` wie jede
andere Löschung (Speicherobjekt, Vorschaubild, Album-/Freigabe-Einträge, Löschjournal).

Gelöscht wird erst, wenn zwei Bedingungen erfüllt sind:

1. die Datei ist älter als ``ORPHAN_CLEANUP_MIN_AGE`` (``created_at``), und
2. der Job hat sie vor mindestens ``ORPHAN_CONFIRM_AGE`` schon einmal als verwaist gesehen und sie
   war es seither bei jedem Lauf («zweimal gesehen», Security-Review 1.6.2 M1).

Die zweite Bedingung hängt nicht an Zeitstempeln der Datei: Mandanten-Import, Wiederherstellung
aus dem Backup und Klon übernehmen ``created_at`` aus der Quelle und committen die
``stored_file``-Zeilen, bevor die Verweise (Galerie, Protokollbilder, Dokumente …) entstehen. Ohne
sie hätte ein Lauf mitten im Import Dateien gelöscht, die nur noch nicht verknüpft waren. Den
Zeitpunkt der ersten Feststellung hält ein Redis-Hash (``FIRST_SEEN_KEY``, Feld = Datei-ID). Ist
Redis nicht erreichbar oder leer (Neustart ohne Snapshot), wird nichts gelöscht bzw. die Frist
beginnt neu - der Fehlerfall verzögert nur, er löscht nie zu früh. Einen verlässlichen Zustand
«für diesen Mandanten läuft ein Import» gibt es nicht (der Import über das Adminportal läuft in der
Anfrage, ohne Auftragszeile); deshalb gibt es keine zusätzliche Mandantensperre.

Die Frist ist bewusst länger als die Warnschwelle: ein neuer Löschpfad mit Fehler fällt so zuerst
im Systemstatus auf, bevor etwas endgültig gelöscht ist. Dateien im Papierkorb gelten nie als
verwaist (sie hängen weiter an ihrem Galerie-Eintrag und der ORM-Filter blendet sie hier aus).
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.storage import ABGABEBOX, MAIN, get_object_store
from app.models.entities import StoredFile
from app.services.audit_service import AuditService
from app.services.file_eraser import FileEraser, _lock_current, unreferenced_conditions

_logger = logging.getLogger(__name__)
_audit = AuditService()

ORPHAN_CLEANUP_MIN_AGE = timedelta(days=7)
# Mindestabstand zwischen der ersten Feststellung «verwaist» und dem Löschen (siehe oben)
ORPHAN_CONFIRM_AGE = timedelta(hours=24)
CLEANUP_BATCH = 200
# So viele Kandidaten merkt sich ein Lauf höchstens (gelöscht werden je Lauf CLEANUP_BATCH)
MARK_BATCH = 5000
FIRST_SEEN_KEY = "hocx:orphaned-file-cleanup:first-seen"
# Der Hash verfällt, wenn der Job lange nicht läuft - danach beginnt die Frist neu.
FIRST_SEEN_TTL = timedelta(days=30)


class RedisFirstSeen:
    """Zeitpunkt der ersten Feststellung je Datei-ID in einem Redis-Hash (job-worker: Netz
    ``cache``, wie der Cloud-Import)."""

    def load(self) -> dict[int, float]:
        from app.core.redis_client import get_redis_sync

        seen: dict[int, float] = {}
        for field, value in get_redis_sync().hgetall(FIRST_SEEN_KEY).items():
            try:
                seen[int(field)] = float(value)
            except (TypeError, ValueError):
                continue  # unlesbarer Eintrag: gilt als nie gesehen
        return seen

    def mark(self, stored_file_ids: list[int], at: float) -> None:
        from app.core.redis_client import get_redis_sync

        client = get_redis_sync()
        pipeline = client.pipeline()
        for stored_file_id in stored_file_ids:
            pipeline.hsetnx(FIRST_SEEN_KEY, str(stored_file_id), repr(at))
        pipeline.expire(FIRST_SEEN_KEY, int(FIRST_SEEN_TTL.total_seconds()))
        pipeline.execute()

    def forget(self, stored_file_ids: list[int]) -> None:
        from app.core.redis_client import get_redis_sync

        if stored_file_ids:
            get_redis_sync().hdel(FIRST_SEEN_KEY, *[str(stored_file_id) for stored_file_id in stored_file_ids])


def _first_seen_store() -> RedisFirstSeen:
    return RedisFirstSeen()


def confirmed_orphans(store, candidate_ids: list[int], now: datetime) -> set[int]:
    """Gleicht die Kandidaten dieses Laufs mit den gemerkten ab und gibt die zurück, die schon vor
    mindestens ORPHAN_CONFIRM_AGE als verwaist gesehen wurden. Neue Kandidaten werden gemerkt;
    Einträge, die kein Kandidat mehr sind (inzwischen verknüpft oder gelöscht), entfernt - wird
    eine Datei später wieder verwaist, beginnt ihre Frist neu. Wirft bei einem Speicherfehler."""
    timestamp = now.timestamp()
    seen = store.load()
    candidates = set(candidate_ids)
    store.forget(sorted(set(seen) - candidates))
    # Ein Zeitpunkt in der Zukunft (Uhr verstellt) oder ein unsinniger Wert gilt als «jetzt zum
    # ersten Mal gesehen»: nie früher löschen, aber auch nicht für immer hängen bleiben.
    invalid = {stored_file_id for stored_file_id in candidates & set(seen) if not 0 <= seen[stored_file_id] <= timestamp}
    confirmed = {
        stored_file_id for stored_file_id in candidates - invalid
        if stored_file_id in seen and seen[stored_file_id] <= timestamp - ORPHAN_CONFIRM_AGE.total_seconds()
    }
    store.forget(sorted(invalid))
    store.mark(sorted((candidates - set(seen)) | invalid), timestamp)
    return confirmed


def _namespace(storage_key: str) -> str:
    """Eine verwaiste Abgabebox-Datei hat ihre Einreichungszeile verloren - und damit den einzigen
    Hinweis auf ihren Namespace. Darum im Speicher nachsehen, statt «main» anzunehmen: sonst bliebe
    das Objekt im Abgabebox-Bucket für immer liegen."""
    # Ein Speicherfehler bricht diese Datei ab (zählt als Fehlschlag, nächster Lauf versucht es
    # erneut) - «main» zu raten hinterliesse das Objekt im falschen Bucket.
    return ABGABEBOX if get_object_store().exists(ABGABEBOX, storage_key) else MAIN


def cleanup(db: Session, *, now: datetime | None = None, limit: int = CLEANUP_BATCH) -> dict[str, int]:
    """Löscht verwaiste Dateien, die älter als die Frist sind und schon vor ORPHAN_CONFIRM_AGE als
    verwaist gesehen wurden. Jede Datei einzeln committet; ein Fehler landet im Fehlerprotokoll und
    hält den Rest nicht auf. ``deferred``: Kandidaten, die (noch) nicht gelöscht wurden."""
    from app.core.error_log import record_system_error
    from app.services.file_service import FileService

    now = now or datetime.now(UTC)
    cutoff = now - ORPHAN_CLEANUP_MIN_AGE
    result = {"removed": 0, "failed": 0, "deferred": 0}
    found = list(
        db.execute(
            select(StoredFile.id, StoredFile.tenant_id)
            .where(StoredFile.created_at < cutoff, *unreferenced_conditions())
            .order_by(StoredFile.id)
            .limit(MARK_BATCH)
        ).all()
    )
    db.commit()
    store = _first_seen_store()
    try:
        confirmed = confirmed_orphans(store, [stored_file_id for stored_file_id, _tenant_id in found], now)
    except Exception:  # noqa: BLE001 - Redis nicht erreichbar/voll: nichts löschen, nächster Lauf versucht es erneut
        # Kein Eintrag im Fehlerprotokoll: den Ausfall meldet der Systemcheck «redis»; hier geht
        # nichts verloren, das Löschen verschiebt sich nur.
        _logger.warning("Verwaiste Dateien: Merkliste (Redis) nicht erreichbar - in diesem Lauf wird nichts gelöscht", exc_info=True)
        result["deferred"] = len(found)
        return result
    candidates = [(stored_file_id, tenant_id) for stored_file_id, tenant_id in found if stored_file_id in confirmed][:limit]
    result["deferred"] = len(found) - len(candidates)
    removed_ids: list[int] = []
    for stored_file_id, tenant_id in candidates:
        eraser = FileEraser(FileService())
        try:
            stored_file = db.get(StoredFile, stored_file_id, populate_existing=True)
            # Erst sperren, dann erneut prüfen: ein gleichzeitig angelegter Verweis hält eine
            # Schlüsselsperre auf die Zeile und ist danach sichtbar (wie erase_if_unreferenced).
            if stored_file is None or not _lock_current(db, stored_file):
                db.commit()
                continue
            still_orphaned = db.scalar(
                select(StoredFile.id).where(StoredFile.id == stored_file_id, StoredFile.created_at < cutoff, *unreferenced_conditions())
            )
            if still_orphaned is None:
                db.commit()  # Sperre freigeben
                continue
            name, size = stored_file.original_name, stored_file.file_size_bytes
            if not eraser.erase(db, stored_file, namespace=_namespace(stored_file.storage_path)):
                db.commit()
                continue
            _audit.log(
                db, action="file.orphan_removed", tenant_id=tenant_id, entity_type="stored_file", entity_id=stored_file_id,
                details={"name": name, "size_bytes": size, "automatic": True}, commit=False,
            )
            db.commit()
        except Exception as exc:  # noqa: BLE001 - einzelne Datei; Fehlerprotokoll, Rest läuft weiter
            db.rollback()
            _logger.exception("Verwaiste Datei %s konnte nicht gelöscht werden", stored_file_id)
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            result["failed"] += 1
            continue
        result["removed"] += 1
        removed_ids.append(stored_file_id)
        # Die Löschung ist committet: ein Fehler beim Nacharbeiten (Vorschaubild) wird nur protokolliert.
        try:
            eraser.after_commit(db)
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            _logger.exception("Verwaiste Datei %s: Nacharbeiten fehlgeschlagen", stored_file_id)
            record_system_error(db, exc=exc, tenant_id=tenant_id)
    try:
        store.forget(removed_ids)
    except Exception:  # noqa: BLE001 - harmlos: der nächste Lauf entfernt Einträge ohne Kandidat
        _logger.warning("Verwaiste Dateien: Merkliste nicht bereinigt", exc_info=True)
    return result
