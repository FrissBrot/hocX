"""Migration 1590 (hocX 1.17, Paket T0): ``hocx_app`` darf in die Rolle ``hocx_connector`` wechseln,
erbt aber weder Rechte noch Policies (zweite Linie für die Werkzeuge des Assistenten).

Keine Datenänderung - darum kein Deploy-Test mit Daten (``migration_deploy``), sondern Prüfung der
Mitgliedschaft und des Verhaltens: als ``hocx_app`` sieht die App vertrauliche Termine weiter, nach
``SET LOCAL ROLE hocx_connector`` nicht mehr (RESTRICTIVE-Policy aus 1220)."""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.test_event_classification import _org


def test_app_role_is_member_without_inherit_and_without_admin(db):
    rows = db.execute(text(
        "SELECT m.inherit_option, m.set_option, m.admin_option FROM pg_auth_members m "
        "JOIN pg_roles r ON r.oid = m.roleid JOIN pg_roles u ON u.oid = m.member "
        "WHERE r.rolname = 'hocx_connector' AND u.rolname = 'hocx_app'"
    )).all()
    assert rows, "hocx_app ist nicht Mitglied von hocx_connector (Migration 1590)"
    # Jede Zeile (auch von anderen Grantoren): nie INHERIT - sonst gälten die RESTRICTIVE-Policies der
    # Rolle für die ganze App - und nie ADMIN
    for row in rows:
        assert row.inherit_option is False and row.set_option is True and row.admin_option is False
    # Ebenso nie indirekt geerbt
    assert db.execute(text("SELECT pg_has_role('hocx_app', 'hocx_connector', 'USAGE')")).scalar() is False


def test_restrictive_policies_of_the_tool_role_stay_internal(db):
    """Kopplung (tool_db_role): lockert ein Opt-in des Connectors diese Policies, verliert der
    Assistent seine zweite Linie - dann vorher eine eigene Rolle anlegen."""
    for table in ("event", "stored_file"):
        row = db.execute(text(
            "SELECT qual FROM pg_policies WHERE schemaname = 'public' AND tablename = :t "
            "AND permissive = 'RESTRICTIVE' AND cmd = 'SELECT' AND 'hocx_connector' = ANY(roles)"
        ), {"t": table}).first()
        assert row is not None and "<= 1" in row.qual, table


def _visible_events(db, tenant_id: int, ids: tuple[int, int], *, tool_role: bool) -> set[int]:
    connection = db.connection()
    connection.execute(text("SAVEPOINT t0_probe"))
    try:
        # Sitzung als Laufzeitrolle der App (wie das Backend), nicht als Eigentümerin
        connection.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_app"))
        connection.execute(text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant_id)})
        if tool_role:
            connection.execute(text("SET LOCAL ROLE hocx_connector"))
            assert connection.execute(text("SELECT current_user")).scalar() == "hocx_connector"
            assert connection.execute(text("SELECT session_user")).scalar() == "hocx_app"
        return set(connection.execute(
            text("SELECT id FROM public.event WHERE id IN (:a, :b)"), {"a": ids[0], "b": ids[1]},
        ).scalars())
    except DBAPIError as exc:  # pragma: no cover - Fehlerdiagnose
        raise AssertionError(str(exc.orig)) from exc
    finally:
        connection.execute(text("ROLLBACK TO SAVEPOINT t0_probe"))


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf hocx_app und von dort per SET ROLE auf hocx_connector")
def test_app_keeps_confidential_but_tool_role_does_not(db):
    tenant, internal, secret = _org(db)
    db.flush()
    ids = (internal.id, secret.id)
    # INHERIT FALSE: die RESTRICTIVE-Policy des Connectors gilt NICHT für die App
    assert _visible_events(db, tenant.id, ids, tool_role=False) == {internal.id, secret.id}
    # Werkzeug-Phase unter der Connector-Rolle: höchstens «intern»
    assert _visible_events(db, tenant.id, ids, tool_role=True) == {internal.id}


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf hocx_app und von dort per SET ROLE auf hocx_connector")
def test_tool_role_cannot_write_app_tables(db):
    tenant, internal, _secret = _org(db)
    db.flush()
    connection = db.connection()
    connection.execute(text("SAVEPOINT t0_write"))
    try:
        connection.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_app"))
        connection.execute(text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant.id)})
        connection.execute(text("SET LOCAL ROLE hocx_connector"))
        for statement in ("UPDATE public.event SET title = 'x' WHERE id = :id", "DELETE FROM public.event WHERE id = :id",
                          "UPDATE public.app_user SET first_name = 'x' WHERE id = :id",
                          "UPDATE public.claude_connection SET tenant_id = tenant_id WHERE id = :id"):
            connection.execute(text("SAVEPOINT t0_stmt"))
            with pytest.raises(DBAPIError):
                connection.execute(text(statement), {"id": internal.id})
            connection.execute(text("ROLLBACK TO SAVEPOINT t0_stmt"))
    finally:
        connection.execute(text("ROLLBACK TO SAVEPOINT t0_write"))
