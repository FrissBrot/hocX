"""RLS fail-closed (Migration 0900_rls_fail_closed, Security-Audit A-03/M15 Etappe c, hocX 1.14).

Kein Kontext = keine Zeilen: eine Session ohne Mandant und ohne Systemkontext sieht unter der
Laufzeitrolle nichts und kann nicht schreiben. Den Systemkontext dürfen sich nur hocx_app und
hocx_connector geben (``session_user``); der Schalter ``rls_enforcement`` (nur Eigentümer) stellt im
Notfall das alte Verhalten her.

Die Tests laufen in beiden Modi der Suite: als Eigentümerin wechseln sie per
``SET LOCAL SESSION AUTHORIZATION`` (ändert ``session_user`` wie eine echte Anmeldung), im
RLS-Testmodus ist die Fixture bereits hocx_app (Tests mit anderen Rollen werden dort übersprungen).
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.security import create_session_token, get_optional_current_user
from app.core.tenant_scope import (
    _restore,
    bind_system_scope,
    bind_tenant_scope,
    bound_tenant_id,
    system_scope_reason,
    tenant_scope_suspended,
)
from app.models.entities import ShareLink, StoredFile
from tests.factories import make_app_user, make_protocol, make_template, make_tenant

NO_TENANT = -1
# Ohne Kontext bewusst weiter lesbar (0132/0134): Systemvorlagen (tenant_id NULL) und deren
# Revisionen - globale Vorlagen, keine Mandantendaten. Alles andere: keine einzige Zeile.
SYSTEM_TEMPLATE_ROWS = {
    "document_template": "tenant_id IS NOT NULL",
    "document_template_revision": "template_id NOT IN (SELECT id FROM document_template WHERE tenant_id IS NULL)",
}


def _session_user(db) -> str:
    return db.scalar(text("SELECT session_user"))


def _is_superuser(db) -> bool:
    return bool(db.scalar(text("SELECT rolsuper FROM pg_roles WHERE rolname = session_user")))


@contextmanager
def as_login(db, role: str):
    """Block mit ``session_user = role`` (wie die Verbindung des Dienstes)."""
    db.flush()
    db.expire_all()
    if _session_user(db) == role:
        yield
        return
    if not _is_superuser(db):
        pytest.skip("braucht die Eigentümerrolle (SET SESSION AUTHORIZATION), im RLS-Testmodus nicht möglich")
    db.execute(text(f"SET LOCAL SESSION AUTHORIZATION {role}"))  # sql-ok: feste Rollennamen aus dem Test
    try:
        yield
    finally:
        db.execute(text("SET LOCAL SESSION AUTHORIZATION DEFAULT"))
        db.expire_all()


@contextmanager
def no_context(db):
    """Weder Mandant noch Systemkontext (wie eine Session, die ihren Kontext vergessen hat)."""
    tenant, reason = bound_tenant_id(db), system_scope_reason(db)
    bind_tenant_scope(db, None)
    bind_system_scope(db, None)
    try:
        yield
    finally:
        _restore(db, tenant, reason)


@contextmanager
def savepoint(db):
    nested = db.begin_nested()
    try:
        yield
    finally:
        nested.rollback()


def _set_mode(db, mode: str) -> None:
    if not _is_superuser(db):
        pytest.skip("Schalter nur als Eigentümerin änderbar")
    db.execute(text("UPDATE rls_enforcement SET mode = :mode, changed_by = 'test'"), {"mode": mode})


def _two_tenants(db):
    tenants = []
    for name in ("RLS fail-closed A", "RLS fail-closed B"):
        tenant = make_tenant(db, name)
        template = make_template(db, tenant.id)
        make_protocol(db, tenant.id, template.id)
        make_app_user(db, email=f"{uuid.uuid4().hex[:10]}@rls-closed.test", tenant_id=tenant.id)
        tenants.append(tenant)
    db.flush()
    return tenants


def _rls_tables(db) -> list[tuple[str, bool]]:
    """(Tabelle, hat tenant_id) für alle Tabellen mit RLS, die hocx_app lesen darf."""
    rows = db.execute(
        text(
            """
            SELECT c.relname,
                   EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'tenant_id' AND NOT a.attisdropped)
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relrowsecurity
               AND has_table_privilege('hocx_app', c.oid, 'SELECT')
             ORDER BY c.relname
            """
        )
    ).all()
    return [(row[0], bool(row[1])) for row in rows]


def test_enforce_is_the_default_after_the_migration(db):
    assert db.scalar(text("SELECT mode FROM rls_enforcement")) == "enforce"


def test_without_context_the_runtime_role_sees_no_tenant_rows(db):
    _two_tenants(db)
    tables = _rls_tables(db)
    assert len(tables) > 50, "RLS-Tabellen nicht gefunden"
    leaks: dict[str, int] = {}
    errors: dict[str, str] = {}
    with as_login(db, "hocx_app"), no_context(db):
        assert db.scalar(text("SELECT public.hocx_rls_tenant()")) == NO_TENANT
        for table, _has_tenant_id in tables:
            condition = SYSTEM_TEMPLATE_ROWS.get(table)
            where = f" WHERE {condition}" if condition else ""
            try:
                with savepoint(db):
                    count = db.scalar(text(f'SELECT count(*) FROM public."{table}"{where}'))  # sql-ok: Name aus pg_class
            except DBAPIError as exc:
                errors[table] = str(exc.orig).splitlines()[0]
                continue
            if count:
                leaks[table] = count
    assert not leaks, f"ohne Kontext sichtbar: {leaks}"
    assert not errors, f"ohne Kontext nicht abfragbar: {errors}"
    # Gegenprobe: mit Systemkontext sieht hocx_app beide Mandanten
    with as_login(db, "hocx_app"):
        assert db.scalar(text("SELECT count(*) FROM protocol")) >= 2


def test_without_context_writes_are_rejected_and_nothing_hidden_changes(db):
    tenant_a, _tenant_b = _two_tenants(db)
    fresh = make_tenant(db, "RLS fail-closed ohne Features", features=())
    feature = db.scalar(text("SELECT code FROM feature ORDER BY code LIMIT 1"))
    protocols_before = db.scalar(text("SELECT count(*) FROM protocol WHERE tenant_id = :t"), {"t": tenant_a.id})
    with as_login(db, "hocx_app"), no_context(db):
        with pytest.raises(DBAPIError) as exc_info, savepoint(db):
            db.execute(
                text("INSERT INTO tenant_feature (tenant_id, feature_code) VALUES (:t, :f)"), {"t": fresh.id, "f": feature}
            )
        assert getattr(exc_info.value.orig, "sqlstate", None) == "42501"
        with savepoint(db):
            assert db.execute(text("UPDATE protocol SET status = status WHERE tenant_id = :t"), {"t": tenant_a.id}).rowcount == 0
            assert db.execute(text("DELETE FROM protocol WHERE tenant_id = :t"), {"t": tenant_a.id}).rowcount == 0
    assert db.scalar(text("SELECT count(*) FROM protocol WHERE tenant_id = :t"), {"t": tenant_a.id}) == protocols_before


def test_bound_tenant_sees_only_its_rows_under_enforce(db):
    tenant_a, tenant_b = _two_tenants(db)
    with as_login(db, "hocx_app"), no_context(db):
        bind_tenant_scope(db, tenant_a.id)
        try:
            ids = set(db.scalars(text("SELECT DISTINCT tenant_id FROM protocol")))
        finally:
            bind_tenant_scope(db, None)
    assert ids == {tenant_a.id} and tenant_b.id not in ids


def test_open_mode_restores_the_previous_behaviour(db):
    _two_tenants(db)
    _set_mode(db, "open")
    with as_login(db, "hocx_app"), no_context(db):
        assert db.scalar(text("SELECT public.hocx_rls_tenant()")) is None
        assert db.scalar(text("SELECT count(DISTINCT tenant_id) FROM protocol")) >= 2


@pytest.mark.parametrize("role", ["hocx_app", "hocx_connector"])
def test_app_and_connector_may_declare_a_system_context(db, role):
    with as_login(db, role), no_context(db):
        bind_system_scope(db, "job:rls_test")
        assert db.scalar(text("SELECT public.hocx_rls_tenant()")) is None


@pytest.mark.parametrize("role", ["hocx_photo_worker", "hocx_abgabebox"])
def test_other_runtime_roles_cannot_declare_themselves_system(db, role):
    _two_tenants(db)
    with as_login(db, role), no_context(db):
        db.execute(text("SELECT set_config('app.rls_system', 'job:pretend', true)"))
        assert db.scalar(text("SELECT public.hocx_rls_tenant()")) == NO_TENANT
        if role == "hocx_abgabebox":
            # Abgabebox ohne Link-Kontext: weder über die eigene noch über die Mandanten-Policy Zeilen
            assert db.scalar(text("SELECT count(*) FROM event")) == 0
            assert db.scalar(text("SELECT count(*) FROM list_definition")) == 0


def test_only_the_owner_can_change_the_switch(db):
    with as_login(db, "hocx_app"), no_context(db):
        bind_system_scope(db, "job:rls_test")
        assert db.scalar(text("SELECT mode FROM rls_enforcement")) == "enforce"
        for statement in (
            "UPDATE rls_enforcement SET mode = 'open'",
            "INSERT INTO rls_enforcement (id, mode, changed_by) VALUES (true, 'open', 'x') ON CONFLICT DO NOTHING",
            "DELETE FROM rls_enforcement",
        ):
            with pytest.raises(DBAPIError) as exc_info, savepoint(db):
                db.execute(text(statement))
            assert getattr(exc_info.value.orig, "sqlstate", None) == "42501", statement


def test_runtime_roles_cannot_touch_the_switch(db):
    for role in ("hocx_app", "hocx_connector", "hocx_photo_worker", "hocx_abgabebox"):
        for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            assert not db.scalar(
                text("SELECT has_table_privilege(:r, 'public.rls_enforcement', :p)"), {"r": role, "p": privilege}
            ), (role, privilege)


def test_admin_cli_switch_is_audited(db, monkeypatch, capsys):
    """admin_cli rls-mode: als Eigentümerin umschalten schreibt Schalter und Audit-Eintrag."""
    if not _is_superuser(db):
        pytest.skip("Schalter nur als Eigentümerin änderbar")
    from contextlib import nullcontext

    from app import admin_cli

    db.close = lambda: None  # type: ignore[method-assign]
    monkeypatch.setattr(admin_cli, "SessionLocal", lambda: nullcontext(db))
    assert admin_cli.main(["rls-mode", "--set", "open"]) == 2  # Grund fehlt
    assert admin_cli.main(["rls-mode", "--set", "open", "--reason", "Test Rückfall"]) == 0
    assert db.scalar(text("SELECT mode FROM rls_enforcement")) == "open"
    details = db.scalar(text("SELECT details_json FROM audit_log WHERE action = 'platform.rls_mode_changed' ORDER BY id DESC LIMIT 1"))
    assert details["from"] == "enforce" and details["to"] == "open" and "Test Rückfall" in details["changed_by"]
    assert admin_cli.main(["rls-mode"]) == 0
    assert "open" in capsys.readouterr().out


def test_admin_cli_switch_is_refused_for_the_runtime_role(db, monkeypatch, capsys):
    from contextlib import nullcontext

    from app import admin_cli

    db.close = lambda: None  # type: ignore[method-assign]
    monkeypatch.setattr(admin_cli, "SessionLocal", lambda: nullcontext(db))
    with as_login(db, "hocx_app"):
        # Der Befehl rollt nach der Ablehnung selbst zurück (die Test-Session bleibt benutzbar)
        assert admin_cli.rls_mode("open", "Versuch") == 1
    assert "Eigentümerrolle" in capsys.readouterr().err


def test_photo_worker_works_without_any_context(db):
    """Die Anweisungen aus photo-analysis-worker/app/db.py unter der echten Rolle: Auftragsliste ohne
    Kontext (eigene Policies, 0900), Dateien nur nach Bindung an den Mandanten des Auftrags."""
    tenant = make_tenant(db, "RLS Foto-Worker")
    tenant_id = tenant.id
    stored_file = StoredFile(tenant_id=tenant_id, original_name="foto.jpg", mime_type="image/jpeg", storage_path="uploads/rls-closed-foto.jpg")
    db.add(stored_file)
    db.flush()
    file_id = stored_file.id
    job_id = db.scalar(
        text("INSERT INTO photo_analysis_job (tenant_id, stored_file_ids, status) VALUES (:t, CAST(:ids AS jsonb), 'queued') RETURNING id"),
        {"t": tenant.id, "ids": f"[{file_id}]"},
    )
    with as_login(db, "hocx_photo_worker"), no_context(db):
        assert db.execute(text("SELECT id FROM photo_analysis_job WHERE id = :id FOR UPDATE SKIP LOCKED"), {"id": job_id}).scalar() == job_id
        assert db.execute(text("UPDATE photo_analysis_job SET status = 'running', started_at = NOW() WHERE id = :id"), {"id": job_id}).rowcount == 1
        # Dateien nur im Mandanten des Auftrags (app.tenant_id, photo-analysis-worker/app/db.py)
        db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})
        rows = db.execute(
            text("SELECT f.id, f.storage_path FROM stored_file f WHERE f.id = ANY(:ids) AND f.tenant_id = :t"),
            {"ids": [file_id], "t": tenant_id},
        ).all()
        assert [row.id for row in rows] == [file_id]
        assert db.execute(
            text("UPDATE stored_file SET face_quality_score = 0.5, face_analyzed_at = NOW() WHERE id = :id"), {"id": file_id}
        ).rowcount == 1


def test_auth_function_returns_only_the_tenant_and_only_for_the_app(db):
    tenant = make_tenant(db, "RLS Anmeldung")
    user = make_app_user(db, email="auth-fn@rls-closed.test", tenant_id=tenant.id)
    db.flush()
    assert db.scalar(text("SELECT public.hocx_auth_account_tenant(:u)"), {"u": user.id}) == tenant.id
    assert db.scalar(text("SELECT public.hocx_auth_account_tenant(-5)")) is None
    db.execute(text("UPDATE app_user SET is_active = false WHERE id = :u"), {"u": user.id})
    assert db.scalar(text("SELECT public.hocx_auth_account_tenant(:u)"), {"u": user.id}) is None
    for role, allowed in (("hocx_app", True), ("hocx_connector", False), ("hocx_photo_worker", False), ("hocx_abgabebox", False)):
        assert db.scalar(
            text("SELECT has_function_privilege(:r, 'public.hocx_auth_account_tenant(bigint)', 'EXECUTE')"), {"r": role}
        ) is allowed, role
    definition = db.scalar(text("SELECT pg_get_functiondef('public.hocx_auth_account_tenant(bigint)'::regprocedure)"))
    assert "SECURITY DEFINER" in definition and "search_path" in definition


def test_rls_function_is_a_definer_with_fixed_search_path(db):
    definition = db.scalar(text("SELECT pg_get_functiondef('public.hocx_rls_tenant()'::regprocedure)"))
    assert "SECURITY DEFINER" in definition and "search_path" in definition and "session_user" in definition


def test_login_session_resolves_under_enforce_without_prior_context(db):
    user = make_app_user(db, email="login-closed@rls-closed.test", role_code="reader")
    token, user_id, tenant_id = create_session_token(user.id), user.id, user.tenant_id
    with as_login(db, "hocx_app"), no_context(db):
        current = get_optional_current_user(SimpleNamespace(cookies={}), db, token)
        try:
            assert current is not None and current.user_id == user_id
            assert bound_tenant_id(db) == tenant_id
            assert db.scalar(text("SELECT current_setting('app.tenant_id', true)")) == str(tenant_id)
        finally:
            bind_tenant_scope(db, None)


def test_invalid_session_leaves_no_binding(db):
    user = make_app_user(db, email="login-invalid@rls-closed.test", role_code="reader")
    db.execute(text("UPDATE app_user SET login_enabled = false WHERE id = :u"), {"u": user.id})
    token = create_session_token(user.id)
    with as_login(db, "hocx_app"), no_context(db):
        assert get_optional_current_user(SimpleNamespace(cookies={}), db, token) is None
        assert bound_tenant_id(db) is None
        assert db.scalar(text("SELECT current_setting('app.tenant_id', true)")) in (None, "")


def test_websocket_authentication_works_under_enforce(db):
    from app.api.routes import collaboration_ws

    user = make_app_user(db, email="ws-closed@rls-closed.test", role_code="reader")
    token, tenant_id = create_session_token(user.id), user.tenant_id
    with as_login(db, "hocx_app"), no_context(db):
        try:
            current = collaboration_ws._authenticate_in(db, token)
            assert current is not None and current.current_tenant_id == tenant_id
        finally:
            bind_tenant_scope(db, None)


def test_public_share_link_binds_the_tenant_of_the_link(db):
    from app.api.routes import public_share

    tenant_a, tenant_b = _two_tenants(db)
    token = "rls-closed-" + uuid.uuid4().hex
    db.add(ShareLink(tenant_id=tenant_a.id, name="Lager", token=token))
    db.flush()
    with as_login(db, "hocx_app"), no_context(db):
        bind_system_scope(db, "public_link:share")  # Router-Abhängigkeit (nur die Token-Suche)
        link = public_share._resolve_link_or_404(db, token)
        try:
            assert link.tenant_id == tenant_a.id and bound_tenant_id(db) == tenant_a.id
            # Falscher Mandant sieht nichts: Daten von B sind ab hier unsichtbar
            assert db.scalar(text("SELECT count(*) FROM protocol WHERE tenant_id = :t"), {"t": tenant_b.id}) == 0
            assert db.scalar(text("SELECT count(*) FROM protocol WHERE tenant_id = :t"), {"t": tenant_a.id}) >= 1
        finally:
            bind_tenant_scope(db, None)


def test_scope_suspension_works_for_anonymous_requests(db):
    """tenant_scope_suspended ohne vorherige Bindung (anonyme Anfrage, z. B. Logo) läuft seit 1.14
    ebenfalls im Systemkontext - ohne Kontext sähe die Prüfung nichts."""
    _two_tenants(db)
    with as_login(db, "hocx_app"), no_context(db):
        with tenant_scope_suspended(db):
            assert system_scope_reason(db) == "tenant_scope_suspended"
            assert db.scalar(text("SELECT count(DISTINCT tenant_id) FROM protocol")) >= 2
        assert system_scope_reason(db) is None and bound_tenant_id(db) is None


def test_gps_place_is_set_immediately_even_without_context(db):
    """Upload mit GPS aus einer Session ohne Mandanten-/Systemkontext (Abgabebox): der Trigger setzt
    den Ort sofort im Mandanten der Datei (hocx_photo_location_refresh_rows, 0900), nicht erst der
    Job photo_places_resolve. Die enge Funktion ist von keiner Laufzeitrolle direkt aufrufbar."""
    if not _is_superuser(db):
        pytest.skip("Anlegen ohne Kontext nur als Eigentümerin (die Abgabebox schreibt über ihren Link-Kontext)")
    tenant = make_tenant(db, "RLS Foto-Ort")
    with no_context(db):
        assert db.scalar(text("SELECT public.hocx_rls_tenant()")) == NO_TENANT
        stored_file = StoredFile(
            tenant_id=tenant.id, original_name="ort.jpg", mime_type="image/jpeg", storage_path="uploads/rls-closed-ort.jpg",
            gps_latitude=46.948, gps_longitude=7.4474,
        )
        db.add(stored_file)
        db.flush()
        row = db.execute(
            text("SELECT tenant_id, source FROM photo_location WHERE stored_file_id = :id"), {"id": stored_file.id}
        ).one_or_none()
    assert row is not None and row.tenant_id == tenant.id and row.source == "gps"
    for role in ("hocx_app", "hocx_connector", "hocx_photo_worker", "hocx_abgabebox"):
        assert not db.scalar(
            text("SELECT has_function_privilege(:r, 'public.hocx_photo_location_refresh_rows(bigint[])', 'EXECUTE')"), {"r": role}
        ), role
    definition = db.scalar(text("SELECT pg_get_functiondef('public.hocx_photo_location_refresh_rows(bigint[])'::regprocedure)"))
    assert "SECURITY DEFINER" in definition and "search_path" in definition and "hocx_rls_tenant" not in definition



# --- Security-Review 1.14 ------------------------------------------------------------------


def _trust(db, a_id: int, b_id: int) -> None:
    low, high = sorted((a_id, b_id))
    db.execute(text("INSERT INTO tenant_trust (tenant_low_id, tenant_high_id) VALUES (:l, :h)"), {"l": low, "h": high})


def test_foreign_tenant_rows_and_their_notes_stay_invisible(db):
    """Punkt 1: die Mandantenzeile (Vertrags-, Abrechnungs-, Prüfnotizen) ist nur für den eigenen
    Mandanten, Systempfade und Organisationen mit Beziehung lesbar - nicht für beliebige andere."""
    own, foreign, partner = make_tenant(db, "Eigen"), make_tenant(db, "Fremd"), make_tenant(db, "Partner")
    own_id, foreign_id, partner_id = own.id, foreign.id, partner.id
    db.execute(text("UPDATE tenant SET billing_note = 'Rabatt intern', identity_verification_note = 'geprüft' WHERE id = :t"), {"t": foreign_id})
    _trust(db, own_id, partner_id)
    with as_login(db, "hocx_app"), no_context(db):
        bind_tenant_scope(db, own_id)
        try:
            visible = set(db.scalars(text("SELECT id FROM tenant WHERE id IN (:a, :b, :c)"), {"a": own_id, "b": foreign_id, "c": partner_id}))
            notes = db.scalar(text("SELECT count(*) FROM tenant WHERE billing_note = 'Rabatt intern' OR identity_verification_note = 'geprüft'"))
            card = db.execute(text("SELECT * FROM public.hocx_tenant_card((SELECT public_id FROM tenant WHERE id = :t))"), {"t": own_id}).one()
        finally:
            bind_tenant_scope(db, None)
    assert visible == {own_id, partner_id}
    assert notes == 0
    assert set(card._mapping) == {"id", "public_id", "name", "profile_image_path", "verify_show_identity"}


def test_tenant_card_serves_invitation_lookup_and_logo_for_any_tenant(db):
    from app.services.tenant_service import tenant_card

    own, foreign = make_tenant(db, "Eigen Karte"), make_tenant(db, "Fremd Karte")
    own_id, foreign_id, foreign_public = own.id, foreign.id, foreign.public_id
    with as_login(db, "hocx_app"), no_context(db):
        bind_tenant_scope(db, own_id)
        try:
            card = tenant_card(db, foreign_public)
        finally:
            bind_tenant_scope(db, None)
        anonymous = tenant_card(db, foreign_public)  # Logo ohne Anmeldung: ohne jeden Kontext
    assert card.id == foreign_id and card.name == "Fremd Karte"
    assert anonymous is not None and anonymous.id == foreign_id
    for role, allowed in (("hocx_app", True), ("hocx_connector", True), ("hocx_photo_worker", False), ("hocx_abgabebox", False)):
        for function in ("public.hocx_tenant_card(uuid)", "public.hocx_rls_related_tenants()"):
            assert db.scalar(text("SELECT has_function_privilege(:r, :f, 'EXECUTE')"), {"r": role, "f": function}) is allowed, (role, function)


@pytest.mark.parametrize("role", ["hocx_abgabebox", "hocx_geo"])
def test_tenant_id_of_other_roles_is_not_believed(db, role):
    """Punkt 3: app.tenant_id gilt nur für hocx_app, hocx_connector und hocx_photo_worker."""
    tenant = make_tenant(db, "Gesetzt")
    tenant_id = tenant.id
    if not db.scalar(text("SELECT has_function_privilege(:r, 'public.hocx_rls_tenant()', 'EXECUTE')"), {"r": role}):
        pytest.skip(f"{role} ruft hocx_rls_tenant() nicht auf")
    with as_login(db, role), no_context(db):
        db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})
        assert db.scalar(text("SELECT public.hocx_rls_tenant()")) == NO_TENANT
        if role == "hocx_abgabebox":
            assert db.scalar(text("SELECT count(*) FROM event")) == 0
            assert db.scalar(text("SELECT count(id) FROM tenant")) == 0


def test_photo_worker_sees_files_only_in_the_tenant_of_its_job(db):
    """Punkt 4: Dateien nur im gebundenen Mandanten des Auftrags; ohne Bindung keine."""
    own, other = make_tenant(db, "Foto eigen"), make_tenant(db, "Foto fremd")
    own_id, other_id = own.id, other.id
    files = []
    for tenant_id in (own_id, other_id):
        stored_file = StoredFile(tenant_id=tenant_id, original_name="f.jpg", mime_type="image/jpeg", storage_path=f"uploads/rls-pw-{tenant_id}.jpg")
        db.add(stored_file)
        db.flush()
        files.append(stored_file.id)
    with as_login(db, "hocx_photo_worker"), no_context(db):
        ids = {"ids": files}
        assert db.scalar(text("SELECT count(id) FROM stored_file WHERE id = ANY(:ids)"), ids) == 0
        db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(own_id)})
        assert db.scalar(text("SELECT public.hocx_rls_tenant()")) == own_id
        assert list(db.scalars(text("SELECT id FROM stored_file WHERE id = ANY(:ids)"), ids)) == [files[0]]
        assert db.execute(text("UPDATE stored_file SET face_quality_score = 1 WHERE id = ANY(:ids)"), ids).rowcount == 1


def test_switch_changes_are_audited_even_directly_in_sql(db):
    """Punkt 2: Trigger auf rls_enforcement - jede Änderung im Audit-Log, auch ohne admin_cli."""
    _set_mode(db, "open")
    _set_mode(db, "enforce")
    rows = db.execute(text(
        "SELECT details_json FROM audit_log WHERE action = 'platform.rls_mode_changed' ORDER BY id DESC LIMIT 2"
    )).scalars().all()
    assert [(row["from"], row["to"]) for row in rows] == [("open", "enforce"), ("enforce", "open")]
    assert all(row["session_user"] for row in rows)


def test_open_mode_is_a_warning_on_the_system_page(db, monkeypatch):
    from app.core.config import settings
    from app.services import system_health_service

    monkeypatch.setattr(settings, "rls_unscoped_monitor", True)
    assert system_health_service._check_rls_unscoped(db).status == "ok"
    _set_mode(db, "open")
    check = system_health_service._check_rls_unscoped(db)
    assert check.status == "warning" and check.params["mode"] == "open"
