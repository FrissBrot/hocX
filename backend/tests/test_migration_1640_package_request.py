"""Deploy-naher Migrationstest für 1640_package_request.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1350_document_language_merge),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Prüft RLS, Teilindex «eine offene Anfrage je Art»,
CHECKs und dass Speicherpakete unverändert bleiben.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.16.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1350_document_language_merge"
REVISION = "1640_package_request"


def _seed(engine) -> dict:
    """Bestehende Organisation mit Abo, Person, Speicherpaket und Zuweisung (Stand des Releases)."""
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO plan (code, name) VALUES ('mig1640', 'Migration 1640')"))
        tenant = conn.execute(text("INSERT INTO tenant (name, plan_code) VALUES ('Migration Org 1640', 'mig1640') RETURNING id")).scalar_one()
        user = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Admin 1640', FALSE) RETURNING id"
        ), {"t": tenant}).scalar_one()
        conn.execute(text("INSERT INTO storage_package (code, name, bytes) VALUES ('mig1640_s', '10 GB', 10737418240)"))
        conn.execute(text("INSERT INTO tenant_storage_package (tenant_id, package_code, quantity) VALUES (:t, 'mig1640_s', 2)"),
                     {"t": tenant})
    return {"tenant": tenant, "user": user}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        # Bestand unverändert
        assert conn.execute(text("SELECT quantity FROM tenant_storage_package WHERE tenant_id = :t"), {"t": ids["tenant"]}).scalar() == 2
        for table in ("package_request", "tenant_assistant_credit_package"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :n"), {"n": table}).scalar() is True
            assert conn.execute(text("SELECT count(*) FROM pg_policies WHERE tablename = :n"), {"n": table}).scalar() == 1
        conn.execute(text("INSERT INTO assistant_credit_package (code, name, credits, price_monthly_rp) VALUES ('mig1640_a', '100', 100, 900)"))
        conn.execute(text("INSERT INTO tenant_assistant_credit_package (tenant_id, package_code, quantity) VALUES (:t, 'mig1640_a', 1)"),
                     {"t": ids["tenant"]})
        conn.execute(text(
            "INSERT INTO package_request (tenant_id, kind, package_code, package_name, quantity, requested_by_user_id) "
            "VALUES (:t, 'storage', 'mig1640_s', '10 GB', 1, :u)"
        ), {"t": ids["tenant"], "u": ids["user"]})
        # Höchstens eine offene Anfrage je Art
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("INSERT INTO package_request (tenant_id, kind, package_code, package_name) "
                                  "VALUES (:t, 'storage', 'mig1640_s', '10 GB')"), {"t": ids["tenant"]})
        # Ungültige Art, Menge und Status ohne Entscheid werden abgelehnt
        for statement in (
            "INSERT INTO package_request (tenant_id, kind, package_code, package_name) VALUES (:t, 'video', 'x', 'x')",
            "INSERT INTO package_request (tenant_id, kind, package_code, package_name, quantity) VALUES (:t, 'assistant', 'x', 'x', 99)",
            "INSERT INTO package_request (tenant_id, kind, package_code, package_name, status) VALUES (:t, 'assistant', 'x', 'x', 'booked')",
        ):
            with pytest.raises(Exception):
                with conn.begin_nested():
                    conn.execute(text(statement), {"t": ids["tenant"]})
        # Person gelöscht: Anfrage bleibt ohne Personenbezug
        conn.execute(text("UPDATE package_request SET requested_by_user_id = NULL WHERE tenant_id = :t"), {"t": ids["tenant"]})
        conn.execute(text("INSERT INTO assistant_check (kind) VALUES ('models')"))
        assert conn.execute(text("SELECT status FROM assistant_check WHERE kind = 'models'")).scalar() == "not_configured"
        # Aufräumen für Rückbau und erneutes Upgrade
        conn.execute(text("DELETE FROM assistant_check"))
        conn.execute(text("DELETE FROM package_request WHERE tenant_id = :t"), {"t": ids["tenant"]})
        conn.execute(text("DELETE FROM tenant_assistant_credit_package WHERE tenant_id = :t"), {"t": ids["tenant"]})
        conn.execute(text("DELETE FROM assistant_credit_package WHERE code = 'mig1640_a'"))


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1640") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
