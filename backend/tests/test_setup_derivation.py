"""Einrichtung 1.11: Ableitungsregeln (Plan §2) gegen die Datenbank - jeder Schritt wird aus den
Daten seines eigenen Mandanten erledigt, nie aus denen eines anderen."""
from __future__ import annotations

import uuid

from app.models import (
    AccountToken,
    CalDavConnection,
    ClaudeAccessTenant,
    NotificationPreference,
    TaskPackage,
    Tenant,
    TenantRole,
)
from app.services.setup import derive
from tests.factories import (
    make_app_user,
    make_cycle_config,
    make_event,
    make_finance_account,
    make_mfa_enrolled_user,
    make_participant,
    make_template,
    make_tenant,
    make_tenant_domain,
)


def _done(db, tenant: Tenant, viewer_id: int) -> set[str]:
    facts = derive.tenant_facts(db, tenant, viewer_id)
    keys = ("profil", "brand", "avv", "members", "roles", "invite", "cycle", "template", "events", "packages",
            "files", "photos", "finance", "abgabebox", "domain", "claude")
    return {key for key in keys if derive.tenant_step_done(key, facts)[0]}


def test_new_tenant_has_nothing_derived(db):
    tenant = make_tenant(db, "Leer")
    admin = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id, role_code="admin")
    assert _done(db, tenant, admin.id) == set()


def test_each_tenant_rule_uses_only_its_own_data(db):
    tenant = make_tenant(db, "Verein")
    other = make_tenant(db, "Anderer")
    admin = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id, role_code="admin")
    other_admin = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=other.id, role_code="admin")

    tenant.profile_image_path = "tenants/logo.png"
    tenant.default_language = "fr"
    make_participant(db, tenant.id, "Anna")
    make_participant(db, tenant.id, "Ben")
    db.add(TenantRole(tenant_id=tenant.id, name="Leitung"))
    second = make_participant(db, tenant.id, "Cleo")
    db.add(AccountToken(tenant_id=tenant.id, user_id=second.id, purpose="invite"))
    make_cycle_config(db, tenant.id)
    make_template(db, tenant.id)
    make_event(db, tenant.id)
    db.add(TaskPackage(tenant_id=tenant.id, name="Lager"))
    tenant.tag_config_json = {"Lager": {"color": "#112233"}}
    make_finance_account(db, tenant.id)
    make_tenant_domain(db, tenant.id, domain=f"{uuid.uuid4().hex[:8]}.example.org", status="pending")
    db.add(ClaudeAccessTenant(tenant_id=tenant.id))
    db.flush()

    assert _done(db, tenant, admin.id) == {
        "profil", "members", "roles", "invite", "cycle", "template", "events", "packages", "files", "finance", "domain", "claude",
    }
    assert _done(db, other, other_admin.id) == set()


def test_members_need_two_people_besides_the_viewer(db):
    tenant = make_tenant(db)
    admin = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id, role_code="admin")
    make_participant(db, tenant.id, "Anna")
    facts = derive.tenant_facts(db, tenant, admin.id)
    assert derive.tenant_step_done("members", facts) == (False, {"count": 1})
    make_participant(db, tenant.id, "Ben")
    assert derive.tenant_step_done("members", derive.tenant_facts(db, tenant, admin.id)) == (True, {"count": 2})


def test_profile_needs_logo_and_language(db):
    # Der Kanton der Organisation ist seit 1.12 entfernt: Logo und Sprache genügen
    tenant = make_tenant(db)
    admin = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id, role_code="admin")
    tenant.profile_image_path = "tenants/logo.png"
    db.flush()
    assert "profil" not in _done(db, tenant, admin.id)
    tenant.default_language = "de"
    db.flush()
    assert "profil" in _done(db, tenant, admin.id)


def test_brand_counts_only_after_a_change(db):
    from app.documents import brand_service
    from app.models import DocumentBrand

    tenant = make_tenant(db)
    admin = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id, role_code="admin")
    brand_service.ensure_default_brand(db, tenant.id)
    db.flush()
    assert "brand" not in _done(db, tenant, admin.id)  # Standard-Brand neuer Vereine zählt nicht
    brand = db.query(DocumentBrand).filter(DocumentBrand.tenant_id == tenant.id).one()
    brand.current_revision = 2
    db.flush()
    assert "brand" in _done(db, tenant, admin.id)


def test_person_rules(db):
    tenant = make_tenant(db)
    plain = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id)
    secured, _secret = make_mfa_enrolled_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id)
    db.add(CalDavConnection(tenant_id=tenant.id, user_id=plain.id, name="iPhone", list_name="hocX",
                            username=uuid.uuid4().hex, secret_hash=uuid.uuid4().hex * 2))
    db.add(NotificationPreference(tenant_id=tenant.id, user_id=plain.id, category="fines", enabled=False))
    db.flush()

    facts = derive.person_facts(db, tenant.id, [plain.id, secured.id])
    assert not derive.person_step_done("security", facts[plain.id])
    assert derive.person_step_done("security", facts[secured.id])
    assert derive.person_step_done("mobile", facts[plain.id]) and not derive.person_step_done("mobile", facts[secured.id])
    assert derive.person_step_done("notify", facts[plain.id]) and not derive.person_step_done("notify", facts[secured.id])
    assert not derive.person_step_done("mprofile", facts[plain.id])  # nur von Hand


def test_missing_tables_count_as_open(db, monkeypatch):
    """Fakten aus Tabellen, die (noch) fehlen, gelten als offen statt die Abfrage zu sprengen."""
    tenant = make_tenant(db)
    admin = make_app_user(db, f"{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant.id, role_code="admin")
    make_cycle_config(db, tenant.id)
    monkeypatch.setattr(derive, "_TENANT_FACTS", (*derive._TENANT_FACTS, derive.Fact("ghost", "SELECT count(*) FROM gibt_es_nicht", ("gibt_es_nicht",))))
    facts = derive.tenant_facts(db, tenant, admin.id)
    assert "ghost" not in facts and facts["cycle_configs"] == 1
