"""Kleine belegte Fixes aus den Verdachten des Nachtlaufs 2026-12-03 (Folgeauftrag 1.12).

- «Aktive Sitzungen» (Sicherheit & Anmeldungen) zählt nur Sitzungen innerhalb der Inaktivitätsgrenze.
- Entfernen einer Vereins-Domain beendet die Sitzungen, die über sie liefen.
- Markdown-Export mit zwei Pendenzen-Bausteinen nennt jede Pendenz einmal.
- Kennzahl «Sitzungen» respektiert die Vorlagen-Einschränkung eingeschränkter Leser.
"""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

from app.auth_security import read_service
from app.auth_security import sessions as session_register
from app.core.config import settings
from app.models import AuthSession
from tests.factories import make_app_user, make_current_user, make_protocol, make_template, make_tenant, make_tenant_domain


def _login_user(db, tenant, email: str):
    return make_app_user(db, email=email, tenant_id=tenant.id, role_code="reader")


def test_active_sessions_ignore_sessions_past_the_idle_limit(db):
    tenant = make_tenant(db, "Sitzungen zählen")
    person = _login_user(db, tenant, f"aktiv-{uuid.uuid4().hex[:6]}@example.com")
    session_register.create(db, user_id=person.id, tenant_id=tenant.id, mfa=False, amr=["pwd"])
    idle = session_register.create(db, user_id=person.id, tenant_id=tenant.id, mfa=False, amr=["pwd"])
    idle.last_seen_at = datetime.now(UTC) - timedelta(minutes=settings.auth_session_idle_minutes + 1)
    db.flush()

    rows = {row["user_id"]: row for row in read_service.tenant_accounts(db, tenant.id)}
    assert rows[person.public_id]["active_sessions"] == 1


def test_removing_an_org_domain_ends_the_sessions_issued_on_it(db):
    from app.services.admin_domain_service import AdminDomainService

    tenant = make_tenant(db, "Domain entfernen")
    person = _login_user(db, tenant, f"domain-{uuid.uuid4().hex[:6]}@example.com")
    domain = make_tenant_domain(db, tenant.id, domain=f"verein-{uuid.uuid4().hex[:6]}.example.org", status="pending")
    parent = session_register.create(db, user_id=person.id, tenant_id=tenant.id, mfa=False, amr=["pwd"], host="app.example.test")
    child = session_register.create(
        db, user_id=person.id, tenant_id=tenant.id, mfa=False, amr=["pwd"], parent_id=parent.id, host=domain.domain.upper(),
    )
    db.commit()

    AdminDomainService().delete_domain(db, domain.id)

    db.expire_all()
    assert db.get(AuthSession, child.id).revoked_at is not None
    # Die Anmeldung auf der Hauptdomain bleibt
    assert db.get(AuthSession, parent.id).revoked_at is None


def test_removing_an_org_domain_via_settings_ends_its_sessions(db):
    from app.services.tenant_service import TenantService

    tenant = make_tenant(db, "Domain entfernen Einstellungen")
    person = _login_user(db, tenant, f"domain-self-{uuid.uuid4().hex[:6]}@example.com")
    domain = make_tenant_domain(db, tenant.id, domain=f"lager-{uuid.uuid4().hex[:6]}.example.org", status="pending")
    child = session_register.create(db, user_id=person.id, tenant_id=tenant.id, mfa=False, amr=["pwd"], host=f"{domain.domain}:443")
    db.commit()

    actor = make_current_user(tenant.id, role="admin")
    TenantService().delete_domain(db, tenant.id, actor, domain.id)

    db.expire_all()
    assert db.get(AuthSession, child.id).revoked_at is not None


def test_markdown_export_lists_each_todo_once_with_overlapping_blocks(monkeypatch):
    from app.documents import catalog, exports
    from app.documents.providers import todos

    rows = [SimpleNamespace(ProtocolTodo=SimpleNamespace(id=1)), SimpleNamespace(ProtocolTodo=SimpleNamespace(id=2))]
    captured: dict = {}
    params = SimpleNamespace(group_by=None, status="open", show_fines=False)
    monkeypatch.setattr(exports, "component_specs", lambda *args: ["a", "b"])
    monkeypatch.setattr(catalog, "validate_spec", lambda spec: params)
    monkeypatch.setattr(todos, "list_tenant_todo_rows", lambda ctx: rows)
    monkeypatch.setattr(todos, "filter_rows", lambda ctx, all_rows, p: list(all_rows))

    def markdown(found, **kwargs):
        captured["rows"] = found
        return "text"

    monkeypatch.setattr(todos, "markdown", markdown)
    monkeypatch.setattr(exports, "restriction_notice", lambda prepared: [])
    prepared = SimpleNamespace(
        ctx=SimpleNamespace(today=date(2026, 12, 3), used_access=set(), tenant_wide_access=False), content=None, params={},
        compiled=SimpleNamespace(data={"strings": {}}), meta=SimpleNamespace(title="Pendenzen"),
    )

    exports.markdown_content(prepared)

    assert [row.ProtocolTodo.id for row in captured["rows"]] == [1, 2]


def test_kpi_sessions_respects_the_template_restriction(db, monkeypatch):
    from app.documents.catalog import BlockSpec, KpiTilesParams
    from app.documents.context import BuildContext
    from app.documents.providers import statistics as statistics_provider

    tenant = make_tenant(db, "Sitzungen eingeschränkt")
    own = make_template(db, tenant.id, "Vorstand")
    other = make_template(db, tenant.id, "Leitung")
    from app.services.access_service import ProtocolReadScope

    assigned = make_protocol(db, tenant.id, own.id, "P-1", date(2026, 3, 1), status="abgeschlossen")
    make_protocol(db, tenant.id, other.id, "P-2", date(2026, 3, 2), status="abgeschlossen")
    make_protocol(db, tenant.id, other.id, "P-3", date(2026, 3, 3), status="abgeschlossen")
    # Seit 1.12.2 (B-3) zählt die Sitzungszahl nach zugeordneten Protokollen (protocol_read_scope),
    # nicht mehr nach Vorlagen.
    monkeypatch.setattr(
        statistics_provider, "_protocol_scope",
        lambda ctx: ProtocolReadScope(tenant_id=tenant.id, mode="assigned", protocol_ids=frozenset({assigned.id})),
    )
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", today=date(2026, 9, 1))

    block = statistics_provider.provide_kpis(ctx, BlockSpec(type="kpi_tiles"), KpiTilesParams(relative="current_year", tiles=["sessions"]))[0]

    assert block.tiles[0].value == "1"
