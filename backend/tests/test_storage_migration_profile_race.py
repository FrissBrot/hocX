"""Speicher-Migration anlegen, während das Zielprofil gerade geändert wird.

``update_profile`` sperrt die Profilzeile und erhöht ``config_version`` (neue Zugangsdaten, TLS ...).
``create_migration`` las Quell- und Zielprofil ohne Zeilensperre und merkte sich die alte
``config_version``: Läuft beides gleichzeitig, committet die Migration mit der alten Version, danach
die Profiländerung - der Worker bricht die Migration beim ersten Lauf dauerhaft ab («Profil
geändert»). Erwartet: ``create_migration`` wartet auf die Profiländerung und übernimmt deren Stand.
"""

from __future__ import annotations

import threading

import pytest

from app.core.db import system_session
from app.models import StorageMigration, StorageProfile
from app.services import storage_migration_service as sms
from app.services import storage_profile_service
from tests.storage_support import committed_storage, create_test_profile, make_committed_tenant, requires_s3  # noqa: F401

pytestmark = requires_s3


def test_migration_created_during_profile_change_uses_the_new_config_version(committed_storage):
    db = committed_storage
    make_committed_tenant(db, "Profil parallel")
    target = create_test_profile(db, "Ziel parallel", "race/target", provider="garage_local")
    db.commit()
    target_id = target.id

    outcome: dict[str, object] = {}

    def create() -> None:
        with system_session("test:storage") as session:
            try:
                migration = sms.create_migration(session, target_profile_id=target_id, options={}, actor_email="admin@example.com")
                session.commit()
                outcome["migration_id"] = migration.id
            except Exception as exc:  # noqa: BLE001 - Ergebnis prüfen statt den Thread sterben zu lassen
                session.rollback()
                outcome["error"] = exc

    with system_session("test:storage") as editor:
        profile = editor.get(StorageProfile, target_id)
        storage_profile_service.update_profile(editor, profile, {"tls_verify": False}, actor_email="admin@example.com")
        thread = threading.Thread(target=create)
        thread.start()
        thread.join(timeout=3)  # nach dem Fix wartet die Anlage hier auf die Profilsperre
        editor.commit()
    thread.join(timeout=30)
    # Zulässig: die Anlage lehnt ab (Profiländerung verlangt neuen Verbindungstest) ...
    if isinstance(outcome.get("error"), sms.MigrationError):
        return
    assert "error" not in outcome, outcome.get("error")

    # ... oder sie übernimmt den Stand nach der Änderung.
    with system_session("test:storage") as check:
        migration = check.get(StorageMigration, outcome["migration_id"])
        current = check.get(StorageProfile, target_id)
        assert current.config_version == 2
        assert migration.target_config_version == current.config_version
