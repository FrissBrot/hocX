"""Deploy-naher Migrationstest für 0900_rls_fail_closed.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (0850_font_license_confirm),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "0850_font_license_confirm"
REVISION = "0900_rls_fail_closed"


def _seed(engine) -> dict:
    """Daten auf dem Stand v1.13.1 in den berührten Tabellen: Mandantendaten (Demo-Daten der Test-DB,
    dazu ein Protokoll-Zähler) und ein Auftrag des Foto-Workers (photo_analysis_job, stored_file)."""
    with engine.begin() as conn:
        tenant_id = conn.execute(text("SELECT id FROM tenant ORDER BY id LIMIT 1")).scalar()
        assert tenant_id is not None, "Test-DB ohne Mandanten (alembic -x seed_demo=true upgrade head)"
        job_id = conn.execute(
            text("INSERT INTO photo_analysis_job (tenant_id, stored_file_ids, status) VALUES (:t, '[]', 'queued') RETURNING id"),
            {"t": tenant_id},
        ).scalar()
        counts = {
            table: conn.execute(text(f"SELECT count(*) FROM {table}")).scalar()  # sql-ok: feste Tabellennamen
            for table in ("tenant", "app_user", "tenant_feature", "photo_analysis_job")
        }
        # Vor 0900: ohne Kontext sieht hocx_app noch alles (fail-open)
        conn.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_app"))
        assert conn.execute(text("SELECT count(*) FROM app_user")).scalar() == counts["app_user"]
    return {"tenant_id": tenant_id, "job_id": job_id, "counts": counts}


def _as_app_without_context(conn, statement: str):
    conn.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_app"))
    try:
        return conn.execute(text(statement)).scalar()
    finally:
        conn.execute(text("SET LOCAL SESSION AUTHORIZATION DEFAULT"))


def _assert_upgraded(engine, ids: dict) -> None:
    """enforce ist Standard, ohne Kontext sieht hocx_app keine Mandantenzeilen, mit Systemkontext
    alles; Daten unverändert; Foto-Worker-Policies und Anmelde-Funktion vorhanden."""
    with engine.begin() as conn:
        assert conn.execute(text("SELECT mode FROM rls_enforcement")).scalar() == "enforce"
        for table, count in ids["counts"].items():
            # 1030_fines_switch (1.15) ergänzt je Mandant mit finance die Zeile «fines» - nicht mitzählen
            where = " WHERE feature_code <> 'fines'" if table == "tenant_feature" else ""
            assert conn.execute(text(f"SELECT count(*) FROM {table}{where}")).scalar() == count, table  # sql-ok: feste Namen
        assert _as_app_without_context(conn, "SELECT count(*) FROM app_user") == 0
        assert _as_app_without_context(conn, "SELECT count(*) FROM tenant_feature") == 0
        assert _as_app_without_context(conn, "SELECT count(*) FROM photo_analysis_job") == 0
        assert _as_app_without_context(conn, "SELECT public.hocx_rls_tenant()") == -1
        conn.execute(text("SELECT set_config('app.rls_system', 'job:migration_test', true)"))
        assert _as_app_without_context(conn, "SELECT count(*) FROM app_user") == ids["counts"]["app_user"]
        conn.execute(text("SELECT set_config('app.rls_system', '', true)"))
        policies = set(conn.execute(text(
            "SELECT tablename || ':' || policyname FROM pg_policies WHERE policyname LIKE 'photo_worker_%'"
        )).scalars())
        assert {"photo_analysis_job:photo_worker_select", "photo_analysis_job:photo_worker_update"} <= policies
        assert not {"stored_file:photo_worker_select", "stored_file:photo_worker_update"} & policies
        # Security-Review 1.14: Mandantenzeile nicht mehr für alle lesbar, audit_log nur eigener/kein Mandant,
        # Schalter auditiert
        definitions = dict(conn.execute(text(
            "SELECT policyname, coalesce(qual, '') || ' ' || coalesce(with_check, '') FROM pg_policies "
            "WHERE (tablename, policyname) IN (('tenant', 'tenant_read'), ('audit_log', 'audit_insert'))"
        )).all())
        assert "hocx_rls_related_tenants" in definitions["tenant_read"]
        assert "hocx_rls_tenant" in definitions["audit_insert"]
        conn.execute(text("UPDATE rls_enforcement SET mode = 'open', changed_by = 'migrationstest'"))
        assert conn.execute(text("SELECT count(*) FROM audit_log WHERE action = 'platform.rls_mode_changed' AND details_json->>'to' = 'open'")).scalar() >= 1
        conn.execute(text("UPDATE rls_enforcement SET mode = 'enforce', changed_by = 'migrationstest'"))
        touch = conn.execute(text("SELECT pg_get_functiondef('public.hocx_photo_location_touch_stored_file()'::regprocedure)")).scalar()
        assert "hocx_photo_location_refresh_rows(" in touch
        assert conn.execute(
            text("SELECT public.hocx_auth_account_tenant((SELECT id FROM app_user WHERE tenant_id = :t AND is_active AND login_enabled LIMIT 1))"),
            {"t": ids["tenant_id"]},
        ).scalar() in (ids["tenant_id"], None)


def _assert_downgraded(engine, ids: dict) -> None:
    """Rückbau: alte Funktion (fail-open), kein Schalter, keine neuen Policies/Funktionen."""
    with engine.begin() as conn:
        assert conn.execute(text("SELECT to_regclass('public.rls_enforcement')")).scalar() is None
        assert conn.execute(text("SELECT to_regprocedure('public.hocx_auth_account_tenant(bigint)')")).scalar() is None
        assert conn.execute(text("SELECT to_regprocedure('public.hocx_photo_location_refresh_rows(bigint[])')")).scalar() is None
        touch = conn.execute(text("SELECT pg_get_functiondef('public.hocx_photo_location_touch_stored_file()'::regprocedure)")).scalar()
        assert "hocx_photo_location_refresh_rows(" not in touch and "hocx_photo_location_refresh(" in touch
        assert not conn.execute(text("SELECT count(*) FROM pg_policies WHERE policyname LIKE 'photo_worker_s%' OR policyname = 'photo_worker_update'")).scalar()
        assert conn.execute(text("SELECT qual FROM pg_policies WHERE tablename = 'tenant' AND policyname = 'tenant_read'")).scalar() == "true"
        assert conn.execute(text("SELECT with_check FROM pg_policies WHERE tablename = 'audit_log' AND policyname = 'audit_insert'")).scalar() == "true"
        assert conn.execute(text("SELECT to_regprocedure('public.hocx_tenant_card(uuid)')")).scalar() is None
        assert _as_app_without_context(conn, "SELECT count(*) FROM app_user") == ids["counts"]["app_user"]


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m0900") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        _assert_downgraded(engine, ids)
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
