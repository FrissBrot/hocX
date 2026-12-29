"""Deploy-naher Migrationstest für 1040_fines_switch.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (0850_font_license_confirm),
Daten in ALLEN von der Migration berührten Tabellen (feature, plan_feature, tenant_feature, tenant und
die gelesenen Bussen-Tabellen), dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und
erneut Upgrade.

Prüft: Feature ``fines`` für jeden Plan und Mandanten mit ``finance`` (gleicher Zugang und gleiche
Quelle), Schalter ``tenant.fines_enabled`` an genau für Organisationen mit Bussen, Tarifen oder Regeln,
aus für alle anderen und für neue Organisationen; Bussen-Daten unverändert.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "0850_font_license_confirm"
REVISION = "1040_fines_switch"

# Fall -> Schalter nach dem Update
EXPECTED_SWITCH = {
    "attendance_fine": True,
    "todo_fine": True,
    "tariff_group": True,
    "rule": True,
    "tariff_amount": True,
    "template_override": True,
    "fine_list_block": True,
    "attendance_block": True,
    "tariff_zero": False,
    "attendance_block_off": False,
    "plain": False,
    "no_finance": False,
}


def _seed(engine) -> dict:
    with engine.begin() as conn:
        q = lambda sql, **params: conn.execute(text(sql), params)  # noqa: E731
        q("INSERT INTO plan (code, name) VALUES ('m1040_fin', 'Mit Finanzen'), ('m1040_bare', 'Ohne Finanzen') ON CONFLICT DO NOTHING")
        q("INSERT INTO plan_feature (plan_code, feature_code) VALUES ('m1040_fin', 'finance') ON CONFLICT DO NOTHING")
        tenants: dict[str, int] = {}
        accounts: dict[str, int] = {}
        for key in EXPECTED_SWITCH:
            tenant = q("INSERT INTO tenant (name) VALUES (:n) RETURNING id", n=f"m1040 {key}").scalar_one()
            tenants[key] = tenant
            if key != "no_finance":
                # Zugang/Quelle variieren: fines übernimmt beides von finance
                access = "read_only" if key == "plain" else "full"
                source = "plan" if key == "attendance_fine" else "addon"
                q("INSERT INTO tenant_feature (tenant_id, feature_code, access, source) VALUES (:t, 'finance', :a, :s)",
                  t=tenant, a=access, s=source)
            accounts[key] = q("INSERT INTO finance_account (tenant_id, name) VALUES (:t, 'Kasse') RETURNING id", t=tenant).scalar_one()

        t = tenants
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Sitzung') RETURNING id", t=t["attendance_fine"]).scalar_one()
        protocol = q(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date) "
            "VALUES (:t, :tpl, 1, 'P-1', (now() AT TIME ZONE 'Europe/Zurich')::date) RETURNING id", t=t["attendance_fine"], tpl=template,
        ).scalar_one()
        fine = q(
            "INSERT INTO attendance_fine (protocol_id, participant_name_snapshot, fine_type, amount, account_id) "
            "VALUES (:p, 'Anna', 'late', 5, :a) RETURNING id", p=protocol, a=accounts["attendance_fine"],
        ).scalar_one()

        q("INSERT INTO todo_fine (tenant_id, participant_name_snapshot, task_snapshot, due_date, completed_on, days_late, amount) "
          "VALUES (:t, 'Ben', 'Bericht', (now() AT TIME ZONE 'Europe/Zurich')::date - 3, (now() AT TIME ZONE 'Europe/Zurich')::date, 3, 3)", t=t["todo_fine"])

        q("INSERT INTO fine_tariff_group (tenant_id, name) VALUES (:t, 'Lernende')", t=t["tariff_group"])
        q("INSERT INTO todo_fine_rule (tenant_id, name, account_id) VALUES (:t, 'Zu spät', :a)", t=t["rule"], a=accounts["rule"])
        q("INSERT INTO fine_tariff (tenant_id, amount_late) VALUES (:t, 2)", t=t["tariff_amount"])
        q("INSERT INTO fine_tariff (tenant_id) VALUES (:t)", t=t["tariff_zero"])
        q("INSERT INTO template (tenant_id, name, fine_tariff_override, fine_amount_late) VALUES (:t, 'Eigen', true, 4)",
          t=t["template_override"])
        for key, type_id, render, config in (
            ("fine_list_block", 14, 5, "{}"),
            ("attendance_block", 9, 5, '{"fines_enabled": true}'),
            ("attendance_block_off", 9, 5, '{"fines_enabled": false}'),
        ):
            q("INSERT INTO element_definition (tenant_id, element_type_id, render_type_id, title, configuration_json) "
              "VALUES (:t, :ty, :r, 'Block', CAST(:c AS jsonb))", t=t[key], ty=type_id, r=render, c=config)
    return {"tenants": tenants, "fine": fine}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        q = lambda sql, **params: conn.execute(text(sql), params)  # noqa: E731
        assert q("SELECT count(*) FROM feature WHERE code = 'fines'").scalar_one() == 1
        plans = set(q("SELECT plan_code FROM plan_feature WHERE feature_code = 'fines'").scalars())
        assert "m1040_fin" in plans and "m1040_bare" not in plans
        for key, tenant in ids["tenants"].items():
            switch = q("SELECT fines_enabled FROM tenant WHERE id = :t", t=tenant).scalar_one()
            assert switch is EXPECTED_SWITCH[key], key
            finance = q("SELECT access, source FROM tenant_feature WHERE tenant_id = :t AND feature_code = 'finance'", t=tenant).one_or_none()
            fines = q("SELECT access, source FROM tenant_feature WHERE tenant_id = :t AND feature_code = 'fines'", t=tenant).one_or_none()
            assert (None if fines is None else tuple(fines)) == (None if finance is None else tuple(finance)), key
        # Daten unverändert
        assert q("SELECT amount FROM attendance_fine WHERE id = :i", i=ids["fine"]).scalar_one() == 5
        # Neue Organisation nach dem Update: Bussen aus
        fresh = q("INSERT INTO tenant (name) VALUES ('Neu nach 1040') RETURNING id").scalar_one()
        assert q("SELECT fines_enabled FROM tenant WHERE id = :t", t=fresh).scalar_one() is False
        q("DELETE FROM tenant WHERE id = :t", t=fresh)


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1040") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM tenant_feature WHERE feature_code = 'fines'")).scalar_one() == 0
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
