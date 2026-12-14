"""Deploy-naher Migrationstest für 1250_classification_publish.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1100_protocol_classification),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.15.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1100_protocol_classification"
REVISION = "1250_classification_publish"


def _seed(engine) -> dict:
    """Je eine Zeile in allen fünf Tabellen, die published_* bekommen."""
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 1250') RETURNING id")
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id", t=tenant)
        ids = {
            "tenant": tenant,
            "protocol": q(
                "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, title, protocol_date, status) "
                "VALUES (:t, :tpl, 1, 'M-1', 'Jahresversammlung', DATE '2026-03-01', 'abgeschlossen') RETURNING id",
                t=tenant, tpl=template,
            ),
            "stored_file": q("INSERT INTO stored_file (tenant_id, original_name, storage_path) VALUES (:t, 'plakat.jpg', 'm1250/p.jpg') RETURNING id", t=tenant),
            "event": q("INSERT INTO event (tenant_id, title, event_date, event_category_id) VALUES (:t, 'Fest', DATE '2026-06-01', 1) RETURNING id", t=tenant),
            "photo_album": str(q("INSERT INTO photo_album (id, tenant_id, name) VALUES (gen_random_uuid(), :t, 'Fest') RETURNING id", t=tenant)),
            "submission_assignment": q(
                "INSERT INTO submission_assignment (tenant_id, title, public_slug, source_type, owner_access) "
                "VALUES (:t, 'Fotos', 'm1250-fotos', 'manual', 'off') RETURNING id", t=tenant,
            ),
        }
    return ids


TABLES = ("protocol", "stored_file", "event", "photo_album", "submission_assignment")


def _assert_upgraded(engine, ids: dict) -> None:
    """Nichts veröffentlicht; veröffentlichen nur bei Stufe 0, Hochstufen zieht zurück."""
    with engine.begin() as conn:
        for table in TABLES:
            row = conn.execute(text(f"SELECT published_at, published_by FROM {table} WHERE id::text = :id"), {"id": str(ids[table])}).one()  # sql-ok: feste Tabellennamen
            assert row.published_at is None and row.published_by is None, table
    with engine.connect() as conn:
        transaction = conn.begin()
        for table in TABLES:
            # Stufe intern (Bestand): published_at wird sofort wieder geleert
            conn.execute(text(f"UPDATE {table} SET published_at = now() WHERE id::text = :id"), {"id": str(ids[table])})  # sql-ok: feste Tabellennamen
            assert conn.execute(text(f"SELECT published_at FROM {table} WHERE id::text = :id"), {"id": str(ids[table])}).scalar() is None, table  # sql-ok: feste Tabellennamen
            conn.execute(text(f"UPDATE {table} SET classification = 0, published_at = now() WHERE id::text = :id"), {"id": str(ids[table])})  # sql-ok: feste Tabellennamen
            assert conn.execute(text(f"SELECT published_at FROM {table} WHERE id::text = :id"), {"id": str(ids[table])}).scalar() is not None, table  # sql-ok: feste Tabellennamen
            conn.execute(text(f"UPDATE {table} SET classification_min = 1 WHERE id::text = :id"), {"id": str(ids[table])})  # sql-ok: feste Tabellennamen
            assert conn.execute(text(f"SELECT published_at FROM {table} WHERE id::text = :id"), {"id": str(ids[table])}).scalar() is None, table  # sql-ok: feste Tabellennamen
        transaction.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1250") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
