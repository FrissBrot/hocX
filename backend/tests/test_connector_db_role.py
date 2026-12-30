"""Eigene Datenbankrolle hocx_connector für den Claude-Connector (Migration 0371, hocX 1.9.1).

Zwei Seiten: (1) die Rolle darf wenig - nur lesen, was die Werkzeuge brauchen, schreiben nur in ihre
eigenen Tabellen, keine Plattform-/Sicherheitstabellen, kein BYPASSRLS, keine Default-Rechte; (2) die
Pfade des Connectors (Token-Austausch, Rotation, Widerruf, jedes Werkzeug) funktionieren unter der
Rolle. Fällt (2) nach einer neuen Abfrage im Connector, braucht die Rolle in einer neuen Migration
ein zusätzliches Recht - nicht einfach mehr Rechte «auf Vorrat»."""
from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.claude_access import executor
from tests.test_claude_access_areas import areas  # noqa: F401 - Fixture (Schritt 2)
from tests.test_claude_access import (  # noqa: F401  Fixtures club, oauth, jpeg, connector_settings
    BASE,
    CLIENT_ID,
    REDIRECT,
    TOOL_CASES,
    _approve,
    _args,
    _connection,
    _pkce,
    _token,
    club,
    connector_settings,
    jpeg,
    oauth,
)

pytestmark = pytest.mark.owner_setup(reason="wechselt per SET ROLE auf hocx_connector (nur als Eigentümerin möglich)")

ROLE = "hocx_connector"


@contextmanager
def as_connector(db):
    """Abschnitt unter der Rolle des Connectors (wie dessen eigene Verbindung)."""
    db.flush()
    db.execute(text(f"SET ROLE {ROLE}"))  # sql-ok: fester Rollenname
    try:
        yield
    finally:
        db.execute(text("RESET ROLE"))


def _denied(db, statement: str, params: dict | None = None) -> None:
    with pytest.raises(DBAPIError):
        nested = db.begin_nested()
        try:
            db.execute(text(statement), params or {})
        finally:
            nested.rollback()


def _call(db, token, tool, args=None):
    from app.core.tenant_scope import bind_tenant_scope

    with as_connector(db):
        try:
            return executor.execute(db, token, tool, args or {})
        finally:
            bind_tenant_scope(db, None)


def test_role_is_restricted():
    from app.core.db import engine

    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolinherit FROM pg_roles WHERE rolname = :r"), {"r": ROLE}
        ).one()
        assert not any(row)
        has = lambda table, privilege: connection.execute(  # noqa: E731
            text("SELECT has_table_privilege(:r, :t, :p)"), {"r": ROLE, "t": table, "p": privilege}
        ).scalar()
        # Lesen, was die Werkzeuge brauchen
        for table in ("protocol", "stored_file", "claude_connection_token", "app_user"):
            assert has(table, "SELECT"), table
        # Fremde Daten nicht ändern
        for table in ("protocol", "app_user", "tenant", "stored_file", "tenant_role", "user_role", "audit_log"):
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert not has(table, privilege), (table, privilege)
        # Plattform- und Sicherheitstabellen gar nicht lesen
        for table in ("platform_admin", "auth_event", "audit_log", "security_incident", "storage_profile", "app_session"):
            exists = connection.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{table}"}).scalar()
            if exists:
                assert not has(table, "SELECT"), table
        col = lambda table, column, privilege: connection.execute(  # noqa: E731
            text("SELECT has_column_privilege(:r, :t, :c, :p)"), {"r": ROLE, "t": table, "c": column, "p": privilege}
        ).scalar()
        # Zweiter Faktor: nur «gibt es einen», nie die Geheimnisse
        assert col("user_mfa_factor", "user_id", "SELECT") and not col("user_mfa_factor", "secret_encrypted", "SELECT")
        # Passkey-Pflicht (1.15, 1080): Typ und Sperre ja, öffentlicher Schlüssel/Zähler nicht nötig
        assert col("user_mfa_factor", "factor_type", "SELECT") and col("user_mfa_factor", "locked_at", "SELECT")
        assert not col("user_mfa_factor", "webauthn_public_key_pem", "SELECT")
        assert not has("user_mfa_factor", "SELECT")
        # Verbindung: Status/Nutzung ja, Mandant/Person/Bereiche nie
        assert col("claude_connection", "status", "UPDATE") and col("claude_connection", "last_used_at", "UPDATE")
        for column in ("tenant_id", "user_id", "config", "expires_at"):
            assert not col("claude_connection", column, "UPDATE"), column
        # Eigene Tabellen: nur das Nötige
        assert has("claude_access_log", "INSERT") and not has("claude_access_log", "DELETE")
        assert has("erasure_journal", "INSERT") and not has("erasure_journal", "DELETE")
        assert has("claude_connection_token", "DELETE") and not has("claude_connection", "DELETE")
        # Keine Default-Rechte: neue Tabellen bleiben für den Connector zu
        defaults = connection.execute(
            text("SELECT count(*) FROM pg_default_acl d, aclexplode(d.defaclacl) a JOIN pg_roles r ON r.oid = a.grantee WHERE r.rolname = :r"),
            {"r": ROLE},
        ).scalar()
        assert defaults == 0


def test_every_policy_for_the_app_role_also_names_the_connector():
    """Policies mit Rollenliste gelten nur für die genannten Rollen. Fehlt hocx_connector, sähe der
    Connector dort nichts (offene Policies) bzw. zu viel (einschränkende wie der Papierkorb)."""
    from app.core.db import engine

    with engine.connect() as connection:
        missing = connection.execute(
            text(
                "SELECT c.relname || '.' || p.polname FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid "
                "WHERE (SELECT oid FROM pg_roles WHERE rolname = 'hocx_app') = ANY(p.polroles) "
                "AND NOT (SELECT oid FROM pg_roles WHERE rolname = :r) = ANY(p.polroles)"
            ),
            {"r": ROLE},
        ).scalars().all()
    assert missing == []


def test_connector_cannot_write_outside_its_tables(db, club):
    with as_connector(db):
        for statement in (
            "UPDATE protocol SET title = title WHERE id = :id",
            "DELETE FROM protocol WHERE id = :id",
        ):
            _denied(db, statement, {"id": club["final"].id})
        _denied(db, "SELECT count(*) FROM platform_admin")


@pytest.mark.parametrize(("tool", "args", "config"), TOOL_CASES)
def test_tools_work_under_the_connector_role(db, club, jpeg, tool, args, config):  # noqa: F811
    _row, access, _ = _connection(db, club["anna"], config)
    result = _call(db, access, tool, _args(club, tool, args))
    assert not result.is_error, result.text
    assert not _call(db, access, "hocx_overview").is_error


def test_photo_search_with_album_and_partner_share_under_the_connector_role(db, club, jpeg):  # noqa: F811
    _row, access, _ = _connection(db, club["anna"], {"photos": {}})
    album = str(club["album"].id)
    for args in ({}, {"album_id": album}, {"tags": ["Lager"]}):
        result = _call(db, access, "photos_search", args)
        assert not result.is_error, (args, result.text)


def test_oauth_exchange_rotation_and_revoke_under_the_connector_role(db, club, oauth):  # noqa: F811
    from tests.test_claude_access import _create, _user

    _create(db, _user(db, club["anna"]), {"protocols": {}})
    verifier, challenge = _pkce()
    code = _approve(db, oauth, club["anna"], challenge)
    with as_connector(db):
        response = _token(oauth, grant_type="authorization_code", code=code, client_id=CLIENT_ID, redirect_uri=REDIRECT,
                          code_verifier=verifier, resource=f"{BASE}/mcp")
        assert response.status_code == 200, response.text
        body = response.json()
        rotated = _token(oauth, grant_type="refresh_token", refresh_token=body["refresh_token"], client_id=CLIENT_ID)
        assert rotated.status_code == 200, rotated.text
        # Wiederverwendung widerruft die Verbindung (UPDATE claude_connection, Löschjournal)
        reuse = _token(oauth, grant_type="refresh_token", refresh_token=body["refresh_token"], client_id=CLIENT_ID)
        assert reuse.json() == {"error": "invalid_grant"}
    # Widerruf durch den Client (RFC 7009)
    _create(db, _user(db, club["admin"]), {"protocols": {}})
    verifier, challenge = _pkce()
    code = _approve(db, oauth, club["admin"], challenge)
    with as_connector(db):
        issued = _token(oauth, grant_type="authorization_code", code=code, client_id=CLIENT_ID, redirect_uri=REDIRECT,
                        code_verifier=verifier, resource=f"{BASE}/mcp").json()
        revoked = oauth.post("/oauth/revoke", data={"token": issued["refresh_token"], "client_id": CLIENT_ID})
        assert revoked.status_code == 200
    status = db.execute(text("SELECT status FROM claude_connection WHERE user_id = :u"), {"u": club["admin"].id}).scalar()
    assert status == "revoked"


def test_error_log_and_storage_config_under_the_connector_role(db):
    from app.core.error_log import record_system_error

    with as_connector(db):
        record_system_error(db, exc=RuntimeError("connector-rolle-test"))
        db.execute(text("SELECT * FROM storage_active_config('photo-worker')")).all()
    assert db.execute(text("SELECT count(*) FROM system_error_log WHERE error_message LIKE '%connector-rolle-test%'")).scalar() >= 1


def test_connector_gets_only_the_read_only_storage_key():
    # session_user lässt sich per SET ROLE nicht wechseln: die Sperre in storage_active_config
    # (0381) wird am Funktionstext geprüft, die Auswahl des Dienstes am Prozess.
    from app.core import storage
    from app.core.config import settings
    from app.core.db import engine

    with engine.connect() as conn:
        source = conn.execute(text("SELECT prosrc FROM pg_proc WHERE proname = 'storage_active_config'")).scalar()
    assert "session_user = 'hocx_connector' AND p_service <> 'photo-worker'" in source
    original = settings.process_kind
    try:
        for kind, service in (("claude-connector", "photo-worker"), ("backend", "backend")):
            settings.process_kind = kind
            storage.get_object_store.cache_clear()
            assert storage.get_object_store().service == service
    finally:
        settings.process_kind = original
        storage.get_object_store.cache_clear()


def test_connector_may_append_security_events(db):
    # Erkennung (access_watch, 1.9.1) schreibt bei 42501 im Connector ein auth_event.
    with as_connector(db):
        db.execute(text(
            "INSERT INTO auth_event (event_type, outcome, actor_kind) VALUES ('access.rls_violation', 'failure', 'system')"
        ))
        _denied(db, "DELETE FROM auth_event")
        _denied(db, "UPDATE auth_event SET outcome = 'success'")

# ── Claude-Zugriff Schritt 2 (1.10): Pendenzen, Termine, Dateien, Abgaben unter der Rolle ──────
# Migration 0490_connector_step2_grants gibt genau die Tabellen frei, die diese Werkzeuge lesen.

STEP2_CASES = [
    ("todos_list", {"limit": 50}, {"todos": {"only_open": False, "mask_names": False}}),
    ("todos_list", {}, {"todos": {"only_mine": True}}),
    # 1.17 (KI-Evaluation): Textsuche (hocx_search_fold) und Personenfilter
    ("todos_list", {"query": "zelt", "assignee": "Anna Muster"}, {"todos": {"only_open": False, "mask_names": False}}),
    ("events_list", {"date_from": "2020-01-01"}, {"events": {"mask_names": False}}),
    ("events_list", {"date_from": "2026-01-01"}, {"events": {}}),
    # 1.16 (Paket W): Zahlen, Termin-Filter und Sichtbarkeit lesen keine neuen Tabellen
    ("todo_stats", {"per_day_days": 30}, {"todos": {"only_open": False, "mask_names": False}}),
    ("events_list", {"date_from": "2020-01-01", "query": "lager", "category": "holiday", "exclude_cancelled": True}, {"events": {"mask_names": False}}),
    ("hocx_whoami", {}, {"todos": {}}),
    ("files_search", {}, {"files": {"mask_names": False, "sources": ["gallery_upload", "protocol_image", "submission_upload"]}}),
    ("files_search", {"query": "bericht"}, {"files": {}}),
    ("file_get_text", "document", {"files": {}}),
    ("submissions_list", {}, "submissions"),
    ("submission_get", "assignment", "submissions"),
    ("submission_file_get", "upload_file", "submissions"),
    # 1.17 (Paket W, Migration 1610): Suchindex der Protokolle und Rückmeldungen je Termin
    ("protocol_search", {"query": "lager"}, {"protocols": {"mask_names": False}}),
    ("protocol_search", {"query": "lager"}, {"protocols": {}}),
    ("file_text_search", {"query": "lager"}, {"files": {"mask_names": False}}),
    ("attendance_stats", {"date_from": "2020-01-01"}, {"events": {}}),
    ("stats_overview", {"year": 2026}, {"protocols": {}}),
]


def _step2_args(areas, tool, args):
    if args == "document":
        return {"file_id": str(areas["document"].public_id)}
    if args == "assignment":
        return {"assignment_id": str(areas["assignment"].public_id)}
    if args == "upload_file":
        return {"file_id": str(areas["upload_file"].public_id)}
    return args


@pytest.mark.parametrize(("tool", "args", "config"), STEP2_CASES)
def test_step2_tools_work_under_the_connector_role(db, areas, tool, args, config):
    if config == "submissions":
        config = {"submissions": {"assignment_ids": [str(areas["assignment"].public_id)]}}
    _row, access, _ = _connection(db, areas["anna"], config)
    result = _call(db, access, tool, _step2_args(areas, tool, args))
    assert not result.is_error, result.text
    overview = _call(db, access, "hocx_overview")
    assert not overview.is_error, overview.text


def test_step2_grants_stay_read_only():
    """Die neuen Freigaben sind nur SELECT - Pendenzen, Termine, Dateien und Abgaben bleiben für den
    Connector unveränderbar, Import- und Teilnehmerdaten ohne Schreibrecht."""
    from app.core.db import engine

    with engine.connect() as connection:
        has = lambda table, privilege: connection.execute(  # noqa: E731
            text("SELECT has_table_privilege(:r, :t, :p)"), {"r": ROLE, "t": table, "p": privilege}
        ).scalar()
        for table in ("protocol_todo", "event", "stored_file", "submission_upload", "document_extraction", "app_user"):
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                assert not has(table, privilege), (table, privilege)


def test_connector_role_never_reads_a_confidential_file(db):
    """RLS-Härtung K8 (Migration 1240): auch ohne App-Filter liest hocx_connector keine Datei,
    deren eigene Stufe über «intern» liegt."""
    from app.core.tenant_scope import bind_tenant_scope
    from app.models.entities import StoredFile
    from tests.factories import make_tenant

    tenant = make_tenant(db, "Connector K8")
    internal = StoredFile(tenant_id=tenant.id, original_name="intern.pdf", storage_path="k8/intern.pdf")
    secret = StoredFile(tenant_id=tenant.id, original_name="geheim.pdf", storage_path="k8/geheim.pdf", classification=2)
    db.add_all([internal, secret])
    db.flush()
    with as_connector(db):
        bind_tenant_scope(db, tenant.id)
        try:
            seen = set(db.execute(
                text("SELECT id FROM stored_file WHERE id IN (:a, :b)"), {"a": internal.id, "b": secret.id}
            ).scalars())
        finally:
            bind_tenant_scope(db, None)
    assert seen == {internal.id}


def test_connector_role_never_reads_the_text_of_a_confidential_file(db):
    """RLS-Härtung K8-O1 (Migration 1660): der extrahierte Text (document_extraction) folgt der Stufe
    der Originaldatei - auch ohne App-Filter liest hocx_connector keinen Text einer Datei über «intern»."""
    from app.core.tenant_scope import bind_tenant_scope
    from app.models.document_entities import Document, DocumentExtraction, DocumentFile, DocumentVersion
    from app.models.entities import StoredFile
    from tests.factories import make_tenant

    tenant = make_tenant(db, "Connector K8-O1")
    extractions = {}
    for key, level in (("internal", 1), ("secret", 2)):
        stored = StoredFile(tenant_id=tenant.id, original_name=f"{key}.pdf", storage_path=f"k8o1/{key}.pdf", classification=level)
        db.add(stored)
        db.flush()
        document = Document(tenant_id=tenant.id, source_kind="upload", display_name=f"{key}.pdf")
        db.add(document)
        db.flush()
        version = DocumentVersion(document_id=document.id, version_number=1)
        db.add(version)
        db.flush()
        db.add(DocumentFile(document_version_id=version.id, stored_file_id=stored.id, role="original"))
        extraction = DocumentExtraction(document_version_id=version.id, status="ready", plain_text=f"Inhalt {key}")
        db.add(extraction)
        db.flush()
        extractions[key] = extraction.id

    with as_connector(db):
        bind_tenant_scope(db, tenant.id)
        try:
            seen = set(db.execute(
                text("SELECT id FROM document_extraction WHERE id IN (:a, :b)"),
                {"a": extractions["internal"], "b": extractions["secret"]},
            ).scalars())
        finally:
            bind_tenant_scope(db, None)
    assert seen == {extractions["internal"]}


def test_connector_has_no_finance_access(db):
    """Finanzen bleiben für den Connector tabu (Paket FK, 1.18): weder die Aggregat-Sichten des
    Assistenten noch die Buchhaltungstabellen (1.18) sind für ``hocx_connector`` lesbar. (``finance_account``
    – Kontoname für Bussen-/Finanzblöcke – liest der Connector seit 1.9 bewusst, das bleibt.)"""
    with as_connector(db):
        for name in ("v_assistant_finance_year", "v_assistant_finance_open", "v_assistant_finance_vat", "v_assistant_finance_payables",
                     "v_assistant_finance_vat_settled", "v_assistant_finance_month", "v_assistant_finance_dunning",
                     "v_assistant_supplier_invoice", "v_assistant_supplier_invoice_payment", "v_assistant_finance_input_vat",
                     "v_assistant_business_partner", "v_assistant_partner_payer_link", "v_assistant_partner_receivable",
                     "supplier_invoice", "supplier_invoice_line", "supplier_invoice_payment", "invoice", "invoice_payment",
                     "ledger_line", "ledger_entry", "finance_book", "fiscal_year", "dues_run",
                     "bank_statement_line", "bank_statement_import",
                     "v_assistant_finance_archive", "finance_archive_batch", "finance_archive_entry",
                     "v_assistant_expense_claim", "expense_claim", "expense_claim_line", "expense_claim_file",
                     "approval_request", "approval_request_entry", "domain_event", "domain_event_delivery"):
            _denied(db, f"SELECT count(*) FROM public.{name}")  # noqa: S608 - fester Name
