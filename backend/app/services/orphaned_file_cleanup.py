"""Verwaiste Dateien aufräumen (Job ``orphaned_file_cleanup``, Datenschutz-Audit PRIV-003/004).

Verwaist ist eine Datei (``stored_file``), auf die nichts mehr zeigt: sie ist in keiner Ansicht
erreichbar, liegt aber weiter im Speicher und in Backups. Solche Dateien entstanden über Löschpfade,
die ``file_eraser.FileEraser`` umgingen (z. B. das Löschen eines Termins mit
Abgabebox-Einreichungen). Der Systemstatus meldet sie nach 24 h (``_check_orphaned_files``); dieser
Job löscht sie nach ``ORPHAN_CLEANUP_MIN_AGE`` endgültig über denselben ``FileEraser`` wie jede
andere Löschung (Speicherobjekt, Vorschaubild, Album-/Freigabe-Einträge, Löschjournal).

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
CLEANUP_BATCH = 200


def _namespace(storage_key: str) -> str:
    """Eine verwaiste Abgabebox-Datei hat ihre Einreichungszeile verloren - und damit den einzigen
    Hinweis auf ihren Namespace. Darum im Speicher nachsehen, statt «main» anzunehmen: sonst bliebe
    das Objekt im Abgabebox-Bucket für immer liegen."""
    # Ein Speicherfehler bricht diese Datei ab (zählt als Fehlschlag, nächster Lauf versucht es
    # erneut) - «main» zu raten hinterliesse das Objekt im falschen Bucket.
    return ABGABEBOX if get_object_store().exists(ABGABEBOX, storage_key) else MAIN


def cleanup(db: Session, *, now: datetime | None = None, limit: int = CLEANUP_BATCH) -> dict[str, int]:
    """Löscht verwaiste Dateien, die älter als die Frist sind. Jede Datei einzeln committet; ein
    Fehler landet im Fehlerprotokoll und hält den Rest nicht auf."""
    from app.core.error_log import record_system_error
    from app.services.file_service import FileService

    cutoff = (now or datetime.now(UTC)) - ORPHAN_CLEANUP_MIN_AGE
    result = {"removed": 0, "failed": 0}
    candidates = list(
        db.execute(
            select(StoredFile.id, StoredFile.tenant_id)
            .where(StoredFile.created_at < cutoff, *unreferenced_conditions())
            .order_by(StoredFile.id)
            .limit(limit)
        ).all()
    )
    db.commit()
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
        # Die Löschung ist committet: ein Fehler beim Nacharbeiten (Vorschaubild) wird nur protokolliert.
        try:
            eraser.after_commit(db)
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            _logger.exception("Verwaiste Datei %s: Nacharbeiten fehlgeschlagen", stored_file_id)
            record_system_error(db, exc=exc, tenant_id=tenant_id)
    return result
