"""Deploy-naher Migrationstest für 2350_submission_display_date.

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
REVISION = "2350_submission_display_date"


def _seed(engine) -> dict:
    """Bestehende Termin-Abgabe mit einem eingereichten Bild (stored_file, submission_upload_file)."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 2350') RETURNING id")
        event = q(
            "INSERT INTO event (tenant_id, title, event_date, event_category_id) VALUES (:t, 'Waldtag', DATE '2026-06-14', 1) RETURNING id",
            t=tenant,
        )
        assignment = q(
            "INSERT INTO submission_assignment (tenant_id, title, public_slug, source_type, tag_filter, owner_access) "
            "VALUES (:t, 'Bilder', 'm2350-bilder', 'events', 'lager', 'off') RETURNING id", t=tenant,
        )
        upload = q(
            "INSERT INTO submission_upload (assignment_id, event_id, status, submitted_at) VALUES (:a, :e, 'submitted', now()) RETURNING id",
            a=assignment, e=event,
        )
        stored = q(
            "INSERT INTO stored_file (tenant_id, original_name, mime_type, storage_path, exif_taken_at) "
            "VALUES (:t, 'foto.jpg', 'image/jpeg', 'm2350/a.jpg', TIMESTAMPTZ '2026-06-02 10:00:00+00') RETURNING id", t=tenant,
        )
        upload_file = q(
            "INSERT INTO submission_upload_file (upload_id, stored_file_id, album_synced_at) VALUES (:u, :f, now()) RETURNING id",
            u=upload, f=stored,
        )
    return {"tenant": tenant, "stored": stored, "upload_file": upload_file}


def _assert_upgraded(engine, ids: dict) -> None:
    """Keine Datenänderung in der Migration: Anzeigedatum leer, Bestand offen für den Hintergrundlauf,
    Hinweis-Tabelle mit RLS da und leer, EXIF unverändert."""
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT display_date, exif_taken_at FROM stored_file WHERE id = :id"), {"id": ids["stored"]},
        ).one()
        assert row.display_date is None and row.exif_taken_at is not None
        checked = conn.execute(
            text("SELECT display_date_checked_at FROM submission_upload_file WHERE id = :id"), {"id": ids["upload_file"]},
        ).scalar()
        assert checked is None
        assert conn.execute(text("SELECT count(*) FROM submission_display_date_notice")).scalar() == 0
        assert conn.execute(
            text("SELECT relrowsecurity FROM pg_class WHERE relname = 'submission_display_date_notice'")
        ).scalar() is True


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2350") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
