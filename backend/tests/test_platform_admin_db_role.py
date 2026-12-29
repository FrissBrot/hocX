"""Eigene Datenbankrolle der Plattform-Konsole (hocX 1.20, RBAC Phase 1 Paket RB4, Register A-10).

Belegt (Akzeptanz laut Gap-Analyse: Entscheid in SECURITY-RULES §2.4 + Rechte-Test):
- ``hocx_platform_admin`` hat auf jedem Objekt mindestens die Rechte von ``hocx_app`` (gleiche Mandanten-
  arbeit, gleiche RLS) und jede Policy, die ``hocx_app`` nennt, nennt auch sie;
- ``hocx_app`` kann Admin-Konten nicht anlegen, ändern (ausser der Vormerkung des Nachtjobs) oder löschen
  und den Passwort-Hash nicht lesen; Rollen nur lesen; Vier-Augen-Anträge nur lesen und den Status setzen
  (eine gültige Freigabe kann sie so nicht erzeugen);
- die Admin-Rolle kann all das;
- ``/api/admin/*`` nutzt den Pool der Admin-Rolle, alle anderen Pfade den der App.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.owner_setup(reason="wechselt per SET ROLE auf hocx_app/hocx_platform_admin (nur als Eigentümerin möglich)")

ROLE = "hocx_platform_admin"
APP = "hocx_app"
ADMIN_TABLES = ("platform_admin", "platform_admin_role_assignment", "platform_admin_approval")


@contextmanager
def as_role(db, role: str):
    db.flush()
    db.execute(text(f"SET ROLE {role}"))  # sql-ok: feste Rollennamen aus diesem Modul
    try:
        yield
    finally:
        db.execute(text("RESET ROLE"))


def _denied(db, statement: str, params: dict | None = None) -> None:
    """Abgelehnt wegen fehlender Rechte (SQLSTATE 42501), nicht aus anderem Grund."""
    with pytest.raises(DBAPIError) as caught:
        nested = db.begin_nested()
        try:
            db.execute(text(statement), params or {})
        finally:
            nested.rollback()
    assert getattr(caught.value.orig, "sqlstate", None) == "42501", caught.value


def _allowed(db, statement: str, params: dict | None = None):
    nested = db.begin_nested()
    try:
        return db.execute(text(statement), params or {})
    finally:
        nested.rollback()


def test_role_exists_without_dangerous_attributes(db):
    row = db.execute(text("SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolinherit FROM pg_roles WHERE rolname = :r"), {"r": ROLE}).one()
    assert not any(row)


def test_every_policy_for_the_app_role_also_names_the_admin_role(db):
    missing = db.execute(
        text(
            "SELECT c.relname || '.' || p.polname FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid "
            "WHERE (SELECT oid FROM pg_roles WHERE rolname = :app) = ANY(p.polroles) "
            "AND NOT (SELECT oid FROM pg_roles WHERE rolname = :r) = ANY(p.polroles)"
        ),
        {"app": APP, "r": ROLE},
    ).scalars().all()
    assert missing == []


def test_admin_role_has_at_least_the_app_privileges_everywhere(db):
    """Gleiche Arbeit an Mandantendaten (Konsole liest/ändert Organisationen): eine Migration, die hocx_app
    ein Recht gibt, muss es auch der Admin-Rolle geben (Default-Privilegien decken neue Tabellen)."""
    missing = db.execute(
        text(
            """
            SELECT c.relname || ':' || p.priv
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
              CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE']) AS p(priv)
             WHERE c.relkind IN ('r', 'p', 'v', 'm')
               AND has_table_privilege(:app, c.oid, p.priv) AND NOT has_table_privilege(:r, c.oid, p.priv)
             ORDER BY 1
            """
        ),
        {"app": APP, "r": ROLE},
    ).scalars().all()
    assert missing == []
    functions = db.execute(
        text(
            "SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace AND n.nspname = 'public' "
            "WHERE has_function_privilege(:app, p.oid, 'EXECUTE') AND NOT has_function_privilege(:r, p.oid, 'EXECUTE')"
        ),
        {"app": APP, "r": ROLE},
    ).scalars().all()
    assert functions == []


def test_rls_recognises_the_admin_system_scope(db):
    from tests.factories import make_tenant

    tenants = [make_tenant(db, f"A10 Org {uuid.uuid4().hex[:6]}") for _ in range(2)]
    db.flush()
    with as_role(db, ROLE):
        db.execute(text("SELECT set_config('app.tenant_id', '', true), set_config('app.rls_system', 'platform_admin', true)"))
        seen = db.execute(text("SELECT count(*) FROM tenant WHERE id = ANY(:ids)"), {"ids": [t.id for t in tenants]}).scalar()
    assert seen == 2


def test_app_role_cannot_touch_admin_accounts(db):
    admin_id = db.execute(text(
        "INSERT INTO platform_admin (email, password_hash, display_name, role) VALUES (:e, 'x', 'A10', 'owner') RETURNING id"),
        {"e": f"a10-{uuid.uuid4().hex[:6]}@example.com"}).scalar_one()
    with as_role(db, APP):
        _denied(db, "SELECT password_hash FROM platform_admin WHERE id = :id", {"id": admin_id})
        _denied(db, "UPDATE platform_admin SET role = 'owner', is_active = true WHERE id = :id", {"id": admin_id})
        _denied(db, "UPDATE platform_admin SET password_hash = 'y' WHERE id = :id", {"id": admin_id})
        _denied(db, "INSERT INTO platform_admin (email, password_hash, display_name) VALUES ('x@example.com', 'x', 'X')")
        _denied(db, "DELETE FROM platform_admin WHERE id = :id", {"id": admin_id})
        _denied(db, "INSERT INTO platform_admin_role_assignment (platform_admin_id, role_code) VALUES (:id, 'owner')", {"id": admin_id})
        _denied(db, "DELETE FROM platform_admin_role_assignment WHERE platform_admin_id = :id", {"id": admin_id})
        _denied(db, "UPDATE platform_admin_approval SET decided_via = 'cli' WHERE requested_by_admin_id = :id", {"id": admin_id})
        _denied(db, "INSERT INTO platform_admin_approval (code, group_code, route_key, binding, requested_by_admin_id, expires_at) "
                    "VALUES ('ABCDEFGH', 'tenant_delete', 'x', 'x', :id, now())", {"id": admin_id})
        # erlaubt: Alarm-Empfänger und Nachtjob
        assert _allowed(db, "SELECT email, display_name, role, is_active FROM platform_admin WHERE id = :id", {"id": admin_id}).one()
        _allowed(db, "UPDATE platform_admin SET breach_check_due_at = now() WHERE id = :id", {"id": admin_id})
        assert _allowed(db, "SELECT role_code FROM platform_admin_role_assignment WHERE platform_admin_id = :id", {"id": admin_id}).all()
        _allowed(db, "UPDATE platform_admin_approval SET status = 'expired' WHERE requested_by_admin_id = :id", {"id": admin_id})


def test_admin_role_manages_admin_accounts(db):
    with as_role(db, ROLE):
        db.execute(text("SELECT set_config('app.rls_system', 'platform_admin', true)"))
        admin_id = _allowed(db, "INSERT INTO platform_admin (email, password_hash, display_name, role) VALUES (:e, 'x', 'A10', 'support') RETURNING id",
                            {"e": f"a10b-{uuid.uuid4().hex[:6]}@example.com"}).scalar_one()
        assert admin_id
        assert _allowed(db, "SELECT password_hash FROM platform_admin LIMIT 1").all() is not None


def test_orm_loads_admin_accounts_without_the_hash_for_jobs(db):
    """Jobs (hocx_app) laden PlatformAdmin-Objekte (Alarm-Empfänger): der Hash ist deferred."""
    from sqlalchemy import select

    from app.models import PlatformAdmin

    statement = str(select(PlatformAdmin).compile())
    assert "password_hash" not in statement


def test_admin_paths_use_the_admin_pool():
    from app.core import db as db_module

    assert db_module.is_admin_path("/api/admin/tenants") and db_module.is_admin_path("/api/admin")
    assert not db_module.is_admin_path("/api/administration") and not db_module.is_admin_path("/api/tenants")
    sessions = []
    original_admin, original_app = db_module.AdminSessionLocal, db_module.SessionLocal
    try:
        db_module.AdminSessionLocal = lambda: sessions.append("admin") or SimpleNamespace(close=lambda: None)
        db_module.SessionLocal = lambda: sessions.append("app") or SimpleNamespace(close=lambda: None)
        for path in ("/api/admin/tenants", "/api/protocols"):
            generator = db_module.get_db(SimpleNamespace(url=SimpleNamespace(path=path)))
            next(generator)
            generator.close()
    finally:
        db_module.AdminSessionLocal, db_module.SessionLocal = original_admin, original_app
    assert sessions == ["admin", "app"]


# ── Security-Review RB4 ─────────────────────────────────────────────────────────────────


def test_app_role_cannot_touch_admin_passkeys(db):
    admin_id = db.execute(text(
        "INSERT INTO platform_admin (email, password_hash, display_name, role) VALUES (:e, 'x', 'A10', 'owner') RETURNING id"),
        {"e": f"a10m-{uuid.uuid4().hex[:6]}@example.com"}).scalar_one()
    factor_id = db.execute(text(
        "INSERT INTO user_mfa_factor (platform_admin_id, factor_type, label, webauthn_credential_id) VALUES (:a, 'webauthn', 'K', :c) RETURNING id"),
        {"a": admin_id, "c": uuid.uuid4().hex}).scalar_one()
    with as_role(db, APP):
        db.execute(text("SELECT set_config('app.rls_system', 'test', true)"))
        _denied(db, "INSERT INTO user_mfa_factor (platform_admin_id, factor_type, label, webauthn_credential_id) "
                    "VALUES (:a, 'webauthn', 'X', :c)", {"a": admin_id, "c": uuid.uuid4().hex})
        _denied(db, "UPDATE user_mfa_factor SET locked_at = NULL WHERE id = :id", {"id": factor_id})
        _denied(db, "DELETE FROM user_mfa_factor WHERE id = :id", {"id": factor_id})
    with as_role(db, ROLE):
        db.execute(text("SELECT set_config('app.rls_system', 'test', true)"))
        _allowed(db, "UPDATE user_mfa_factor SET label = 'neu' WHERE id = :id", {"id": factor_id})


def test_app_role_can_only_expire_approvals(db):
    admin_id = db.execute(text(
        "INSERT INTO platform_admin (email, password_hash, display_name, role) VALUES (:e, 'x', 'A10', 'owner') RETURNING id"),
        {"e": f"a10e-{uuid.uuid4().hex[:6]}@example.com"}).scalar_one()
    row_id = db.execute(text(
        "INSERT INTO platform_admin_approval (code, group_code, route_key, binding, requested_by_admin_id, expires_at, status, "
        "decided_via, decided_at, approved_until, executed_at) VALUES ('EXECUTE2', 'tenant_delete', 'x', 'x', :a, now() + interval '1 day', "
        "'executed', 'cli', now(), now() + interval '1 hour', now()) RETURNING id"), {"a": admin_id}).scalar_one()
    with as_role(db, APP):
        _denied(db, "UPDATE platform_admin_approval SET status = 'approved' WHERE id = :id", {"id": row_id})
        _denied(db, "UPDATE platform_admin_approval SET status = 'expired' WHERE id = :id", {"id": row_id})


def test_role_checks_in_function_bodies_name_the_admin_role_too(db):
    """Rollen-Abfragen wie 0370 (Vorfall-Zeitstempel) gelten sonst nicht für die Konsole."""
    intended = {"hocx_admin_factor_guard", "hocx_approval_app_guard"}  # sperren bewusst nur hocx_app
    missing = db.execute(text(
        "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace AND n.nspname = 'public' "
        "WHERE p.prosrc LIKE '%hocx_app%' AND p.prosrc NOT LIKE '%hocx_platform_admin%'")).scalars().all()
    assert set(missing) - intended == set()


def test_platform_admin_tables_are_not_writable_for_the_app_role(db):
    """Inventar: jede Tabelle der Admin-Konsole (platform_admin*) schreibt nur die Admin-Rolle; Ausnahmen
    sind einzelne Spalten für Jobs (breach_check_due_at, status)."""
    rows = db.execute(text(
        "SELECT c.relname, p.priv FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public' "
        "CROSS JOIN unnest(ARRAY['INSERT', 'UPDATE', 'DELETE']) AS p(priv) "
        "WHERE c.relkind = 'r' AND c.relname LIKE 'platform\\_admin%' AND has_table_privilege(:app, c.oid, p.priv)"),
        {"app": APP}).all()
    assert rows == []
