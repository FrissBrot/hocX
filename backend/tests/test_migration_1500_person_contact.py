"""Deploy-naher Migrationstest für 1500_person_contact und 1510_contact_details_permission (Kontaktdaten, 1.17 P1).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1100_protocol_classification),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.15.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1100_protocol_classification"
REVISION = "1500_person_contact"


def _seed(engine) -> dict:
    """Organisation mit Person und Aufbewahrungsregel auf dem Stand des letzten Release-Tags."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1500') RETURNING id")).scalar_one()
        person = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Mitglied 1500', FALSE) RETURNING id"), {"t": tenant}
        ).scalar_one()
        conn.execute(text("INSERT INTO tenant_retention_policy (tenant_id, submissions_months) VALUES (:t, 6)"), {"t": tenant})
    return {"tenant": tenant, "person": person}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        user_columns = set(conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'app_user'")).scalars())
        assert "nickname" in user_columns
        policy = conn.execute(
            text("SELECT submissions_months, contact_history_months FROM tenant_retention_policy WHERE tenant_id = :t"), {"t": ids["tenant"]}
        ).one()
        assert tuple(policy) == (6, None)  # ab Werk unbegrenzt, Bestand unverändert
        for table in ("person_contact", "person_contact_change"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :t"), {"t": table}).scalar() is True
            for role in ("hocx_connector", "hocx_abgabebox", "hocx_photo_worker"):
                exists = conn.execute(text("SELECT count(*) FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar()
                if exists:
                    assert conn.execute(text("SELECT has_table_privilege(:r, CAST(:t AS regclass), 'SELECT')"),
                                        {"r": role, "t": f"public.{table}"}).scalar() is False
        assert conn.execute(text("SELECT count(*) FROM permission WHERE key = 'participants.contact_details'")).scalar() == 1
        # Kontaktdaten schreiben, Person löschen: alles fällt mit (CASCADE)
        conn.execute(text("UPDATE app_user SET nickname = 'Flamme' WHERE id = :p"), {"p": ids["person"]})
        conn.execute(text("INSERT INTO person_contact (tenant_id, user_id, town, phone_mobile) VALUES (:t, :p, 'Bern', '+41791234567')"),
                     {"t": ids["tenant"], "p": ids["person"]})
        conn.execute(text("INSERT INTO person_contact_change (tenant_id, user_id, field, new_value, source) VALUES (:t, :p, 'town', 'Bern', 'manual')"),
                     {"t": ids["tenant"], "p": ids["person"]})
        failed = False
        try:
            with conn.begin_nested():
                conn.execute(text("UPDATE person_contact SET phone_mobile = '079 123' WHERE user_id = :p"), {"p": ids["person"]})
        except Exception:  # noqa: BLE001 - erwartet: ck_person_contact_phone_mobile
            failed = True
        assert failed
        temp = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Wegwerf 1500', FALSE) RETURNING id"), {"t": ids["tenant"]}
        ).scalar_one()
        conn.execute(text("INSERT INTO person_contact (tenant_id, user_id, town) VALUES (:t, :p, 'Thun')"), {"t": ids["tenant"], "p": temp})
        conn.execute(text("INSERT INTO person_contact_change (tenant_id, user_id, field, new_value, source) VALUES (:t, :p, 'town', 'Thun', 'self')"),
                     {"t": ids["tenant"], "p": temp})
        conn.execute(text("DELETE FROM app_user WHERE id = :p"), {"p": temp})
        assert conn.execute(text("SELECT count(*) FROM person_contact WHERE user_id = :p"), {"p": temp}).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM person_contact_change WHERE user_id = :p"), {"p": temp}).scalar() == 0
        # Für den zweiten Durchlauf (nach Rückbau) wieder leeren
        conn.execute(text("DELETE FROM person_contact WHERE tenant_id = :t"), {"t": ids["tenant"]})
        conn.execute(text("DELETE FROM person_contact_change WHERE tenant_id = :t"), {"t": ids["tenant"]})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1500") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
