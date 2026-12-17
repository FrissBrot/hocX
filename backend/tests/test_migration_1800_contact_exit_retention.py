"""Deploy-naher Migrationstest für 1800_contact_exit_retention.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags
(1660_connector_extraction_level = v1.17.0), Daten in den berührten Tabellen (tenant_retention_policy,
retention_proposal), dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut
Upgrade. Prüft die neue Löschfrist contact_exit_months (SMALLINT NULL, CHECK 1..600, ab Werk NULL)
und die neue Vorschlagsart ``contact_exit`` (additiv zum bestehenden Satz inkl. finance_year).
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

BASE_REVISION = "1660_connector_extraction_level"
REVISION = "1800_contact_exit_retention"


def _seed(engine) -> dict:
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Austritt-Löschfrist') RETURNING id")).scalar_one()
        # Bei 1660 gibt es contact_exit_months (und finance_years) noch nicht.
        conn.execute(
            text("INSERT INTO tenant_retention_policy (tenant_id, submissions_months, auto_apply) VALUES (:t, 12, false)"),
            {"t": tenant},
        )
        # Bestehende Vorschläge der alten Arten - die Umstellung der CHECK-Bedingung darf sie nicht brechen.
        conn.execute(
            text("INSERT INTO retention_proposal (tenant_id, kind, subject_id, status) VALUES (:t, 'submission_upload', 1, 'open')"),
            {"t": tenant},
        )
        conn.execute(
            text("INSERT INTO retention_proposal (tenant_id, kind, subject_id, status) VALUES (:t, 'gallery_image', 2, 'dismissed')"),
            {"t": tenant},
        )
    return {"tenant": tenant}


def _assert_upgraded(engine, ids: dict) -> None:
    tenant = ids["tenant"]
    with engine.begin() as conn:
        # Neue Spalte ist ab Werk aus (NULL), bestehende Zeile unberührt.
        assert conn.execute(
            text("SELECT contact_exit_months FROM tenant_retention_policy WHERE tenant_id = :t"), {"t": tenant}
        ).scalar_one() is None
        # Alte Vorschläge bleiben erhalten (CHECK-Umstellung verlustfrei).
        assert conn.execute(
            text("SELECT count(*) FROM retention_proposal WHERE tenant_id = :t"), {"t": tenant}
        ).scalar_one() == 2
        # Neue Art contact_exit (subject_id = Personen-ID) und die FX-Art finance_year sind erlaubt.
        conn.execute(
            text("INSERT INTO retention_proposal (tenant_id, kind, subject_id, status) VALUES (:t, 'contact_exit', 99, 'open') "
                 "ON CONFLICT (tenant_id, kind, subject_id) DO NOTHING"),
            {"t": tenant},
        )
        conn.execute(
            text("INSERT INTO retention_proposal (tenant_id, kind, subject_id, status) VALUES (:t, 'finance_year', 42, 'open') "
                 "ON CONFLICT (tenant_id, kind, subject_id) DO NOTHING"),
            {"t": tenant},
        )
        assert conn.execute(
            text("SELECT count(*) FROM retention_proposal WHERE tenant_id = :t AND kind IN ('contact_exit', 'finance_year')"),
            {"t": tenant},
        ).scalar_one() == 2
        # Eine gültige Frist lässt sich setzen.
        conn.execute(text("UPDATE tenant_retention_policy SET contact_exit_months = 24 WHERE tenant_id = :t"), {"t": tenant})
    # CHECK 1..600 greift (eigene Transaktion, die scheitern darf).
    with pytest.raises(Exception):
        with engine.begin() as bad:
            bad.execute(text("UPDATE tenant_retention_policy SET contact_exit_months = 0 WHERE tenant_id = :t"), {"t": tenant})
    with pytest.raises(Exception):
        with engine.begin() as bad:
            bad.execute(text("UPDATE tenant_retention_policy SET contact_exit_months = 601 WHERE tenant_id = :t"), {"t": tenant})
    with pytest.raises(Exception):
        with engine.begin() as bad:
            bad.execute(text("INSERT INTO retention_proposal (tenant_id, kind, subject_id, status) VALUES (:t, 'bogus', 7, 'open')"), {"t": tenant})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1800") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
