"""Eigene Datenbankrolle ``hocx_assistant`` für die Werkzeug-Phase des KI-Assistenten (hocX 1.17,
Migration 1620; vorher 1590 mit ``hocx_connector``).

Geprüft: ``hocx_app`` darf in die Rolle wechseln, erbt aber weder Rechte noch Policies; die App sieht
vertrauliche Termine weiter, die Werkzeug-Rolle nur bis «intern» - «vertraulich» nur, wenn die Session
``hocx.assistant_level = 2`` setzt (bestätigte Frage), nie darüber. Die Rolle schreibt nichts ausser
ins Fehlerprotokoll und hat dieselben Leserechte wie der Connector (ohne dessen eigene Tabellen)."""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.test_event_classification import _org

ROLE = "hocx_assistant"


def test_app_role_is_member_without_inherit_and_without_admin(db):
    rows = db.execute(text(
        "SELECT m.inherit_option, m.set_option, m.admin_option FROM pg_auth_members m "
        "JOIN pg_roles r ON r.oid = m.roleid JOIN pg_roles u ON u.oid = m.member "
        "WHERE r.rolname = :role AND u.rolname = 'hocx_app'"
    ), {"role": ROLE}).all()
    assert rows, "hocx_app ist nicht Mitglied von hocx_assistant (Migration 1620)"
    for row in rows:
        assert row.inherit_option is False and row.set_option is True and row.admin_option is False
    assert db.execute(text("SELECT pg_has_role('hocx_app', :role, 'USAGE')"), {"role": ROLE}).scalar() is False
    # Die Connector-Rolle braucht die App nicht mehr (1590 zurückgenommen)
    assert db.execute(text("SELECT pg_has_role('hocx_app', 'hocx_connector', 'MEMBER')")).scalar() is False


def test_role_is_read_only_and_nologin(db):
    row = db.execute(text(
        "SELECT rolcanlogin, rolbypassrls, rolsuper, rolinherit FROM pg_roles WHERE rolname = :role"), {"role": ROLE}).one()
    assert row.rolcanlogin is False and row.rolbypassrls is False and row.rolsuper is False and row.rolinherit is False
    writes = db.execute(text(
        "SELECT c.relname, a.privilege_type FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a "
        "WHERE n.nspname = 'public' AND a.grantee = CAST(:role AS regrole) AND a.privilege_type <> 'SELECT'"
    ), {"role": ROLE}).all()
    # INSERT ins Fehlerprotokoll braucht die Sequenz der ID
    assert {(row.relname, row.privilege_type) for row in writes} <= {("system_error_log", "INSERT"), ("system_error_log_id_seq", "USAGE")}


def test_read_grants_match_the_connector(db):
    """Liest der Connector eine neue Tabelle, braucht der Assistent sie in derselben Migration (oder
    begründet nicht): Tabellen-SELECT von hocx_connector ⊆ hocx_assistant (ohne claude_*)."""
    sql = text(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a "
        "WHERE n.nspname = 'public' AND a.grantee = CAST(:role AS regrole) AND a.privilege_type = 'SELECT'"
    )
    connector = {name for name in db.execute(sql, {"role": "hocx_connector"}).scalars() if not name.startswith("claude_")}
    assistant = set(db.execute(sql, {"role": ROLE}).scalars())
    assert connector <= assistant, sorted(connector - assistant)
    assert not {name for name in assistant if name.startswith("claude_")}


def test_policies_naming_the_connector_name_the_assistant(db):
    rows = db.execute(text(
        "SELECT tablename, policyname, roles::text[] AS roles, permissive FROM pg_policies WHERE schemaname = 'public' "
        "AND 'hocx_connector' = ANY(roles)"
    )).all()
    for row in rows:
        if row.permissive == "RESTRICTIVE":
            continue  # Stufen-Policies des Connectors: der Assistent hat eigene (unten)
        assert ROLE in row.roles, (row.tablename, row.policyname)
    own = db.execute(text(
        "SELECT tablename, qual FROM pg_policies WHERE schemaname = 'public' AND permissive = 'RESTRICTIVE' "
        "AND cmd = 'SELECT' AND :role = ANY(roles)"), {"role": ROLE}).all()
    assert {row.tablename for row in own} == {
        "protocol", "event", "stored_file", "protocol_search_doc", "event_attendance",
        # document_extraction ab 1.17 (K8-O1, Migration 1660): der extrahierte Text folgt der Stufe der Originaldatei
        "document_extraction",
        # 1.18, P5 (Migration 1540): Listen über ihre Stufe
        "list_definition", "list_entry", "list_column", "list_assignment",
        # 1.19 (P9, Migration 2190): Projekte über ihre Stufe
        "project",
    }
    for row in own:
        assert "hocx_assistant_max_level" in row.qual, row.tablename


def _visible_events(db, tenant_id: int, ids: tuple[int, int], *, tool_role: bool, level: str | None = None) -> set[int]:
    connection = db.connection()
    connection.execute(text("SAVEPOINT a2_probe"))
    try:
        connection.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_app"))
        connection.execute(text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant_id)})
        if level is not None:
            connection.execute(text("SELECT set_config('hocx.assistant_level', :level, true)"), {"level": level})
        if tool_role:
            connection.execute(text(f"SET LOCAL ROLE {ROLE}"))  # sql-ok: fester Rollenname
            assert connection.execute(text("SELECT current_user")).scalar() == ROLE
            assert connection.execute(text("SELECT session_user")).scalar() == "hocx_app"
        return set(connection.execute(
            text("SELECT id FROM public.event WHERE id IN (:a, :b)"), {"a": ids[0], "b": ids[1]},
        ).scalars())
    except DBAPIError as exc:  # pragma: no cover - Fehlerdiagnose
        raise AssertionError(str(exc.orig)) from exc
    finally:
        connection.execute(text("ROLLBACK TO SAVEPOINT a2_probe"))


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf hocx_app und von dort per SET ROLE auf hocx_assistant")
def test_app_keeps_confidential_tool_role_only_after_confirmation(db):
    tenant, internal, secret = _org(db)
    db.flush()
    ids = (internal.id, secret.id)
    assert _visible_events(db, tenant.id, ids, tool_role=False) == {internal.id, secret.id}
    assert _visible_events(db, tenant.id, ids, tool_role=True) == {internal.id}
    # Andere Werte als «2» gelten als «intern» (nie darüber)
    assert _visible_events(db, tenant.id, ids, tool_role=True, level="3") == {internal.id}
    assert _visible_events(db, tenant.id, ids, tool_role=True, level="2") == {internal.id, secret.id}


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf hocx_app und von dort per SET ROLE auf hocx_assistant")
def test_tool_role_cannot_write_app_tables(db):
    tenant, internal, _secret = _org(db)
    db.flush()
    connection = db.connection()
    connection.execute(text("SAVEPOINT a2_write"))
    try:
        connection.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_app"))
        connection.execute(text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant.id)})
        connection.execute(text(f"SET LOCAL ROLE {ROLE}"))  # sql-ok: fester Rollenname
        for statement in ("UPDATE public.event SET title = 'x' WHERE id = :id", "DELETE FROM public.event WHERE id = :id",
                          "UPDATE public.app_user SET first_name = 'x' WHERE id = :id",
                          "SELECT count(*) FROM public.claude_connection WHERE id = :id",
                          "SELECT count(*) FROM public.person_contact WHERE id = :id"):
            connection.execute(text("SAVEPOINT a2_stmt"))
            with pytest.raises(DBAPIError):
                connection.execute(text(statement), {"id": internal.id})
            connection.execute(text("ROLLBACK TO SAVEPOINT a2_stmt"))
    finally:
        connection.execute(text("ROLLBACK TO SAVEPOINT a2_write"))


# ── Finanzzahlen (1.18, Paket FK, Migration 1780) ──────────────────────────

# Die Werkzeug-Rolle liest NUR die beiden Aggregat-Sichten, nie die Finanz-Basistabellen.
_FINANCE_VIEWS = ("v_assistant_finance_year", "v_assistant_finance_open", "v_assistant_finance_vat", "v_assistant_finance_payables",
                  # 1.19 (Migration 2160): Lieferantenrechnungen einzeln, Zahlungen, Vorsteuer
                  "v_assistant_supplier_invoice", "v_assistant_supplier_invoice_payment", "v_assistant_finance_input_vat",
                  # 1.19 (Migration 2170): Geschäftspartner, Zahler, offene Forderungen je Partner
                  "v_assistant_business_partner", "v_assistant_partner_payer_link", "v_assistant_partner_receivable",
                  # 1.19 (Migration 2190, P9): Kostenstelle eines Projekts
                  "v_assistant_project_finance", "v_assistant_project_cost_target",
                  # 1.19 (Migration 2390, P8): Verrechnung je Projekt
                  "v_assistant_project_billing",
                  # 1.19 (Migration 2420): eigene Zeiterfassung
                  "v_assistant_time_entry",
                  # 1.19 (Migration 2430): Regeln der Zeiterfassung (Rundung, Text ist Pflicht, Wochen-Erinnerung)
                  "v_assistant_time_settings",
                  # 1.19 (Migration 2230): «MWST abgerechnet bis» je Buch
                  "v_assistant_finance_vat_settled",
                  # 1.19 (Migration 2280): Erfolgsrechnung je Buch und Monat (konsolidierte ER)
                  "v_assistant_finance_month",
                  # 1.19 (Migration 2300): Mahnwesen
                  "v_assistant_finance_dunning",
                  # 1.19 B0 (Migration finance_archive): Finanz-Archiv je Jahr und Kategorie
                  "v_assistant_finance_archive")
# Die neuen Buchhaltungstabellen (1.18) sind für externe Rollen gesperrt. NICHT dabei: ``finance_account``
# (Kontoname/Währung) - das liest der Connector seit 1.9 für Bussen-/Finanzblöcke beim Protokoll-Rendering
# (0371), und der Assistent erbte es 1620; die Werkzeug-Phase nutzt es dort aber nicht.
_FINANCE_BASE_TABLES = ("invoice", "invoice_payment", "ledger_line", "ledger_entry", "ledger_account",
                        "finance_book", "fiscal_year", "dues_run", "dues_run_item",
                        "bank_statement_line", "bank_statement_import",
                        "supplier_invoice", "supplier_invoice_line", "supplier_invoice_payment",
                        "business_partner", "business_partner_role", "partner_payer_link",
                        "finance_archive_batch", "finance_archive_entry")


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf hocx_app und von dort per SET ROLE auf hocx_assistant")
def test_tool_role_reads_only_finance_views_not_base_tables(db):
    tenant, _internal, _secret = _org(db)
    db.flush()
    connection = db.connection()
    connection.execute(text("SAVEPOINT fk_probe"))
    try:
        connection.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_app"))
        connection.execute(text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant.id)})
        connection.execute(text(f"SET LOCAL ROLE {ROLE}"))  # sql-ok: fester Rollenname
        assert connection.execute(text("SELECT current_user")).scalar() == ROLE
        # Sichten: selektierbar (leer, mandantengebunden)
        for view in _FINANCE_VIEWS:
            connection.execute(text("SAVEPOINT fk_view"))
            count = connection.execute(text(f"SELECT count(*) FROM public.{view}")).scalar()  # noqa: S608 - fester Name
            assert count == 0
            connection.execute(text("RELEASE SAVEPOINT fk_view"))
        # Basistabellen: kein Leserecht (auch nicht count(*))
        for table in _FINANCE_BASE_TABLES:
            connection.execute(text("SAVEPOINT fk_base"))
            with pytest.raises(DBAPIError):
                connection.execute(text(f"SELECT count(*) FROM public.{table}"))  # noqa: S608 - fester Name
            connection.execute(text("ROLLBACK TO SAVEPOINT fk_base"))
    finally:
        connection.execute(text("ROLLBACK TO SAVEPOINT fk_probe"))


def test_finance_views_grant_assistant_not_connector(db):
    for view in _FINANCE_VIEWS:
        grantees = set(db.execute(text(
            "SELECT a.grantee::regrole::text AS grantee FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, "
            "aclexplode(c.relacl) a WHERE n.nspname = 'public' AND c.relname = :v AND a.privilege_type = 'SELECT'"),
            {"v": view}).scalars())
        assert ROLE in grantees, view
        assert "hocx_connector" not in grantees, view


def test_tool_role_reads_only_allowed_project_columns(db):
    """Projekte (2190): Spaltenrechte nur für Sicht und Anzeige - nie Budget-Felder oder Begründungen; Connector nichts."""
    def columns(role: str, table: str) -> set[str]:
        return set(db.execute(text(
            "SELECT column_name FROM information_schema.column_privileges WHERE table_schema = 'public' AND table_name = :t "
            "AND grantee = :r AND privilege_type = 'SELECT'"), {"t": table, "r": role}).scalars())

    granted = columns(ROLE, "project")
    assert {"title", "status", "circle_id", "leader_user_id", "classification", "classification_min"} <= granted
    assert not granted & {"budget_rappen", "budget_minutes", "billing_mode", "closed_reason", "reopened_reason", "created_by"}
    assert {"system_key", "name"} <= columns(ROLE, "project_type")
    assert not columns("hocx_connector", "project") and not columns("hocx_connector", "project_type")
