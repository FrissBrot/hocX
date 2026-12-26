"""Deploy-naher Migrationstest für 2220_submission_arrival_notify.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2220_submission_arrival_notify"


def _seed(engine) -> dict:
    """Bestehende Abgabe mit einer eingereichten Datei (beide berührten Tabellen)."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 2220') RETURNING id")
        assignment = q(
            "INSERT INTO submission_assignment (tenant_id, title, public_slug, source_type, owner_access) "
            "VALUES (:t, 'Lageranmeldung', 'm2220-lager', 'manual', 'off') RETURNING id", t=tenant,
        )
        upload = q("INSERT INTO submission_upload (assignment_id, status, submitted_at) VALUES (:a, 'submitted', now()) RETURNING id", a=assignment)
        stored = q("INSERT INTO stored_file (tenant_id, original_name, storage_path) VALUES (:t, 'anmeldung.pdf', 'm2220/a.pdf') RETURNING id", t=tenant)
        upload_file = q("INSERT INTO submission_upload_file (upload_id, stored_file_id) VALUES (:u, :f) RETURNING id", u=upload, f=stored)
    return {"tenant": tenant, "assignment": assignment, "upload_file": upload_file}


def _assert_upgraded(engine, ids: dict) -> None:
    """Bestehende Abgaben bleiben «aus» (R14), keine Empfänger, kein Cursor; Dateien ungemeldet."""
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT notify_mode, notify_recipient_ids, notify_cursor_at FROM submission_assignment WHERE id = :id"), {"id": ids["assignment"]},
        ).one()
        assert row.notify_mode == "off" and row.notify_recipient_ids == [] and row.notify_cursor_at is None
        notified = conn.execute(
            text("SELECT arrival_notified_at FROM submission_upload_file WHERE id = :id"), {"id": ids["upload_file"]},
        ).scalar()
        assert notified is None


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2220") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
