"""hocX Nonprofit (1.13): Antrag, Genehmigung (atomar mit der Verifizierung), Ablehnung, Entzug,
Tarifberechtigung auf allen Buchungswegen, Rollen/Fremd-Mandant, öffentlicher Katalog,
Katalog-Import/Export und Nicht-Verlängerung nach Entzug (Auftrag Abschnitt 5)."""
from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import admin as admin_routes
from app.api.routes import admin_actions
from app.api.routes import admin_nonprofit as np_admin
from app.api.routes import nonprofit as np_routes
from app.core.admin_security import CurrentAdmin
from app.models import NonprofitApplication, Plan, Tenant, TenantCharge
from app.models.entities import PlatformAdmin
from app.schemas.admin import AdminPlanWrite, AdminTenantCreate, AdminTenantSubscriptionUpdate
from app.schemas.admin_actions import BulkSubscriptionRequest
from app.services import cashflow_service, nonprofit_service
from app.services.admin_tenant_service import AdminTenantService
from app.services.catalog_config_service import CatalogConfigService
from tests.factories import make_current_user, make_tenant

SERVICE = AdminTenantService()


def _application(**overrides) -> np_routes.NonprofitApplicationWrite:
    data = {
        "legal_form": "association",
        "purpose": "Turnen für Kinder und Jugendliche im Dorf",
        "contribution": "Wöchentliche Trainings, offen für alle",
        "areas": ["youth", "sport"],
        "website_url": "https://example.org",
        "evidence": "J+S-Organisation 123",
        "contact_name": "Anna Beispiel",
        "contact_role": "Präsidentin",
        "confirms_no_profit": True,
        "confirms_volunteer_led": True,
    }
    data.update(overrides)
    return np_routes.NonprofitApplicationWrite(**data)


@pytest.fixture
def setup(db, monkeypatch):
    # Pläne aus dem Katalog (Preise nur Testwerte); Kennzeichnung über nonprofit_only, nie über Namen
    SERVICE.upsert_plan(db, "np_test_starter", AdminPlanWrite(name="Starter Test", price_monthly_rp=0, price_yearly_rp=0, included_user_limit=5))
    SERVICE.upsert_plan(db, "np_test_team", AdminPlanWrite(name="Team Test", price_monthly_rp=2900, price_yearly_rp=29000))
    SERVICE.upsert_plan(
        db, "np_test_np", AdminPlanWrite(name="Gemeinnützig A", price_monthly_rp=500, price_yearly_rp=6000, included_user_limit=15, nonprofit_only=True)
    )
    SERVICE.upsert_plan(
        db, "np_test_np_plus", AdminPlanWrite(name="Gemeinnützig B", price_monthly_rp=1000, price_yearly_rp=12000, included_user_limit=50, nonprofit_only=True)
    )
    tenant = make_tenant(db, "Turnverein Beispiel")
    other = make_tenant(db, "Andere Organisation")
    for row in (tenant, other):
        row.plan_code = "np_test_starter"
    db.flush()
    admin_row = PlatformAdmin(email="ops@hocx.example", display_name="Ops", password_hash="x", role="owner")
    db.add(admin_row)
    db.flush()
    monkeypatch.setattr(db, "rollback", lambda: None)
    admin = CurrentAdmin(admin_id=admin_row.id, admin_public_id=admin_row.public_id, email=admin_row.email, display_name="Ops")
    return tenant, other, make_current_user(tenant.id, role="admin"), admin


def _book(db, tenant: Tenant, plan_code: str, admin: CurrentAdmin):
    payload = AdminTenantSubscriptionUpdate(plan_code=plan_code, billing_cycle=tenant.billing_cycle)
    return admin_routes.update_tenant_subscription(tenant.public_id, payload, db=db, current_admin=admin)


def _approve(db, tenant: Tenant, admin: CurrentAdmin, note: str | None = "Statuten geprüft"):
    return np_admin.approve_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note=note, expected_name=tenant.name), db=db, admin=admin)


def _audit_actions(db) -> set[str]:
    return set(db.scalars(text("SELECT action FROM audit_log")).all())


# ── Antrag ────────────────────────────────────────────────────────────────────────────────────


def test_unverified_starter_tenant_can_apply_but_not_book(db, setup):
    tenant, _, user, admin = setup
    state = np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    assert state.status == "pending" and state.eligible is False
    assert {plan.code for plan in state.plans} == {"np_test_np", "np_test_np_plus"}
    db.refresh(tenant)
    # Antrag ändert weder Verifizierung noch Abo noch Berechtigung
    assert tenant.identity_verified_at is None and tenant.nonprofit_approved_at is None and tenant.plan_code == "np_test_starter"
    with pytest.raises(HTTPException) as exc:
        _book(db, tenant, "np_test_np", admin)
    assert exc.value.status_code == 400 and exc.value.detail == "nonprofit_plan_not_allowed"
    assert "nonprofit.requested" in _audit_actions(db)


def test_no_parallel_open_applications_and_withdraw(db, setup):
    _, _, user, _ = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    with pytest.raises(HTTPException) as exc:
        np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    assert exc.value.status_code == 409
    state = np_routes.withdraw_nonprofit_application(db=db, user=user)
    assert state.status == "none" and state.applications[0].status == "withdrawn"
    with pytest.raises(HTTPException):
        np_routes.withdraw_nonprofit_application(db=db, user=user)
    assert np_routes.submit_nonprofit_application(_application(), db=db, user=user).status == "pending"


def test_application_validation(db, setup):
    _, _, user, _ = setup
    with pytest.raises(HTTPException):
        np_routes.submit_nonprofit_application(_application(legal_form="company"), db=db, user=user)
    with pytest.raises(HTTPException):
        np_routes.submit_nonprofit_application(_application(areas=["politics"]), db=db, user=user)
    with pytest.raises(HTTPException):
        np_routes.submit_nonprofit_application(_application(confirms_no_profit=False), db=db, user=user)
    with pytest.raises(HTTPException):
        np_routes.submit_nonprofit_application(_application(purpose="   "), db=db, user=user)
    with pytest.raises(ValueError):
        _application(website_url="javascript:alert(1)")
    assert db.scalar(select(NonprofitApplication.id)) is None


def test_only_settings_managers_see_or_apply(db, setup):
    tenant, _, _, _ = setup
    for role in ("writer", "reader", "kassier"):
        member = make_current_user(tenant.id, role=role)
        with pytest.raises(HTTPException) as exc:
            np_routes.submit_nonprofit_application(_application(), db=db, user=member)
        assert exc.value.status_code == 403
        with pytest.raises(HTTPException):
            np_routes.get_nonprofit_status(db=db, user=member)
        with pytest.raises(HTTPException):
            np_routes.withdraw_nonprofit_application(db=db, user=member)


def test_other_tenant_neither_sees_nor_changes_the_application(db, setup):
    tenant, other, user, _ = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    other_admin = make_current_user(other.id, role="admin", user_id=2)
    assert np_routes.get_nonprofit_status(db=db, user=other_admin).applications == []
    with pytest.raises(HTTPException):
        np_routes.withdraw_nonprofit_application(db=db, user=other_admin)
    assert nonprofit_service.pending_application(db, tenant.id) is not None


# ── Prüfung im Adminportal ────────────────────────────────────────────────────────────────────


def test_approval_of_unverified_tenant_sets_both_atomically_and_keeps_subscription(db, setup):
    tenant, _, user, admin = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    listed = np_admin.list_nonprofit_applications(status="pending", db=db, admin=admin)
    assert [row.tenant_id for row in listed] == [tenant.public_id]
    assert listed[0].tenant_verified_at is None and listed[0].purpose.startswith("Turnen")
    state = _approve(db, tenant, admin)
    db.refresh(tenant)
    assert tenant.nonprofit_approved_at is not None and tenant.identity_verified_at is not None
    assert tenant.nonprofit_approved_at == tenant.identity_verified_at  # ein Zeitpunkt, eine Transaktion
    assert tenant.identity_verified_by_admin_id == admin.admin_id
    assert state.eligible and state.applications[0].status == "approved"
    # Keine automatische Buchung
    assert tenant.plan_code == "np_test_starter"
    assert {"admin.nonprofit_approved", "admin.identity_verification_approved"} <= _audit_actions(db)
    row = db.execute(text("SELECT actor_email, created_at FROM audit_log WHERE action = 'admin.nonprofit_approved'")).one()
    assert row.actor_email == "ops@hocx.example" and row.created_at is not None
    # 1.12-Regel: verifizierter Name nur über den Support
    assert np_routes.get_nonprofit_status(db=db, user=user).status == "approved"


def test_approval_keeps_existing_verification(db, setup):
    tenant, _, user, admin = setup
    verified_at = datetime(2026, 1, 5, tzinfo=UTC)
    tenant.identity_verified_at = verified_at
    tenant.identity_verification_note = "Handelsregister"
    db.flush()
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    _approve(db, tenant, admin)
    db.refresh(tenant)
    assert tenant.identity_verified_at == verified_at and tenant.identity_verification_note == "Handelsregister"
    assert tenant.nonprofit_approved_at is not None


def test_failed_verification_rolls_back_the_approval(db, setup, monkeypatch):
    """Scheitert die Verifizierung, bleibt auch die Zulassung aus (beides oder nichts)."""
    tenant, _, user, admin = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    savepoint = db.begin_nested()
    with pytest.raises(nonprofit_service.NonprofitStateError):
        nonprofit_service.approve(db, tenant, admin_id=admin.admin_id, admin_email=admin.email, note=None, expected_name="Falscher Name")
    savepoint.rollback()
    db.refresh(tenant)
    assert tenant.nonprofit_approved_at is None and tenant.identity_verified_at is None

    def broken(*_args, **_kwargs):
        raise nonprofit_service.verification.VerificationStateError("apiError.verificationNameChanged")

    monkeypatch.setattr(nonprofit_service.verification, "approve", broken)
    savepoint = db.begin_nested()
    with pytest.raises(nonprofit_service.NonprofitStateError):
        nonprofit_service.approve(db, tenant, admin_id=admin.admin_id, admin_email=admin.email, note=None, expected_name=tenant.name)
    savepoint.rollback()
    db.refresh(tenant)
    assert tenant.nonprofit_approved_at is None and tenant.identity_verified_at is None
    assert nonprofit_service.pending_application(db, tenant.id) is not None


def test_rejection_grants_nothing_and_keeps_verification(db, setup):
    tenant, _, user, admin = setup
    verified_at = datetime(2026, 2, 1, tzinfo=UTC)
    tenant.identity_verified_at = verified_at
    db.flush()
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    with pytest.raises(HTTPException):
        np_admin.reject_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note=" "), db=db, admin=admin)
    np_admin.reject_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note="Überwiegend bezahlte Geschäftsführung"), db=db, admin=admin)
    db.refresh(tenant)
    assert tenant.nonprofit_approved_at is None and tenant.identity_verified_at == verified_at
    state = np_routes.get_nonprofit_status(db=db, user=user)
    assert state.status == "rejected" and state.applications[0].decision_note == "Überwiegend bezahlte Geschäftsführung"
    # Verifiziert, aber nicht zugelassen: kein Nonprofit-Tarif
    with pytest.raises(HTTPException):
        _book(db, tenant, "np_test_np", admin)
    assert "admin.nonprofit_rejected" in _audit_actions(db)


def test_rejection_of_unverified_tenant_does_not_verify(db, setup):
    tenant, _, user, admin = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    np_admin.reject_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note="Kein Nachweis"), db=db, admin=admin)
    db.refresh(tenant)
    assert tenant.identity_verified_at is None and tenant.nonprofit_approved_at is None


def test_support_admin_cannot_decide(db, setup):
    support = CurrentAdmin(admin_id=1, admin_public_id=setup[3].admin_public_id, email="s@hocx.example", display_name="S", role="support")
    from tests.platform_admin_support import check_route

    with pytest.raises(HTTPException) as exc:
        check_route(support, "POST /api/admin/tenants/{tenant_id}/nonprofit/approve")
    assert exc.value.status_code == 403
    tenant, _, user, _ = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    # support liest, sieht aber keine E-Mail des Antragstellers
    assert np_admin.list_nonprofit_applications(status="pending", db=db, admin=support)[0].requested_by_email is None


def test_approve_requires_name_and_pending_application(db, setup):
    tenant, _, user, admin = setup
    with pytest.raises(HTTPException) as exc:
        _approve(db, tenant, admin)
    assert exc.value.status_code == 409
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    with pytest.raises(HTTPException) as exc:
        np_admin.approve_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(), db=db, admin=admin)
    assert exc.value.status_code == 422


# ── Buchung ───────────────────────────────────────────────────────────────────────────────────


def test_verified_tenant_without_approval_cannot_book(db, setup):
    tenant, _, _, admin = setup
    tenant.identity_verified_at = datetime.now(UTC)
    db.flush()
    for code in ("np_test_np", "np_test_np_plus"):
        with pytest.raises(HTTPException):
            _book(db, tenant, code, admin)
    db.refresh(tenant)
    assert tenant.plan_code == "np_test_starter"


def test_approved_verified_tenant_can_book_both_nonprofit_plans(db, setup):
    tenant, _, user, admin = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    _approve(db, tenant, admin)
    assert _book(db, tenant, "np_test_np", admin).plan_code == "np_test_np"
    assert _book(db, tenant, "np_test_np_plus", admin).plan_code == "np_test_np_plus"
    # Zurück auf einen kommerziellen Plan geht immer
    assert _book(db, tenant, "np_test_team", admin).plan_code == "np_test_team"


def test_bulk_and_create_paths_enforce_eligibility(db, setup):
    tenant, other, user, admin = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    _approve(db, tenant, admin)
    result = admin_actions.apply_bulk_subscription(
        BulkSubscriptionRequest(tenant_ids=[tenant.public_id, other.public_id], plan_code="np_test_np"), db=db, current_admin=admin
    )
    outcomes = {item.id: item.outcome for item in result.items}
    assert outcomes[tenant.public_id] == "ok" and outcomes[other.public_id] == "error"
    db.refresh(other)
    assert other.plan_code == "np_test_starter"
    before = db.scalar(select(text("count(*)")).select_from(Tenant))
    with pytest.raises(HTTPException) as exc:
        admin_routes.create_tenant(AdminTenantCreate(name="Neu", plan_code="np_test_np"), db=db, current_admin=admin)
    assert exc.value.status_code == 409
    assert db.scalar(select(text("count(*)")).select_from(Tenant)) == before


def test_no_tenant_route_books_or_sets_nonprofit_status(db, setup):
    """Mandanten haben keinen Buchungsweg; Abo und Nonprofit-Status ändern nur Plattform-Admin-Routen."""
    from app.main import app

    for route in app.routes:
        methods = getattr(route, "methods", set()) or set()
        path = getattr(route, "path", "")
        if methods & {"POST", "PUT", "PATCH", "DELETE"} and any(word in path for word in ("subscription", "/plans", "nonprofit/approve")):
            assert path.startswith("/api/admin/"), path
    from app.schemas.user import TenantUpdate

    assert "nonprofit_approved_at" not in TenantUpdate.model_fields and "plan_code" not in TenantUpdate.model_fields
    assert "status" not in np_routes.NonprofitApplicationWrite.model_fields
    with pytest.raises(ValueError):
        np_routes.NonprofitApplicationWrite.model_validate({**_application().model_dump(), "status": "approved"})


def test_existing_commercial_subscriptions_unchanged(db, setup):
    tenant, _, _, admin = setup
    assert _book(db, tenant, "np_test_team", admin).plan_code == "np_test_team"
    payload = AdminTenantSubscriptionUpdate(plan_code="np_test_team", billing_cycle="yearly", discount_percent=10)
    assert admin_routes.update_tenant_subscription(tenant.public_id, payload, db=db, current_admin=admin).billing_cycle == "yearly"


# ── Entzug ────────────────────────────────────────────────────────────────────────────────────


def _booked_nonprofit(db, setup):
    tenant, _, user, admin = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    _approve(db, tenant, admin)
    _book(db, tenant, "np_test_np", admin)
    tenant.billing_cycle = "yearly"
    tenant.billing_start_date = date(2026, 1, 1)
    db.flush()
    return tenant, admin


def test_revocation_keeps_plan_until_period_end_without_renewal(db, setup):
    tenant, admin = _booked_nonprofit(db, setup)
    cashflow_service.sync_charges(db, today=date(2026, 3, 1))
    charges = db.scalars(select(TenantCharge).where(TenantCharge.tenant_id == tenant.id)).all()
    assert [(c.period_start, c.amount_rp) for c in charges] == [(date(2026, 1, 1), 6000)]

    state = np_admin.revoke_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note="Statuten geändert"), db=db, admin=admin)
    assert state.needs_rebooking and not state.eligible and state.revoked_note == "Statuten geändert"
    db.refresh(tenant)
    # Keine Umbuchung, Verifizierung bleibt
    assert tenant.plan_code == "np_test_np" and tenant.identity_verified_at is not None
    # Nach Periodenende keine neue Forderung
    cashflow_service.sync_charges(db, today=date(2027, 2, 1))
    assert len(db.scalars(select(TenantCharge).where(TenantCharge.tenant_id == tenant.id)).all()) == 1
    # Meldung im Adminportal (Umbuchen-Liste und Zähler)
    page = SERVICE.list_tenants(db, needs_rebooking=True)
    assert tenant.public_id in {item.id for item in page.items}
    assert np_admin.count_nonprofit_applications(db=db, _=admin)["needs_rebooking"] == 1
    # Neue Nonprofit-Buchung nicht mehr möglich, Pflege des bestehenden Abos schon
    with pytest.raises(HTTPException):
        _book(db, tenant, "np_test_np_plus", admin)
    payload = AdminTenantSubscriptionUpdate(plan_code="np_test_np", billing_cycle="yearly", billing_start_date=date(2026, 1, 1), discount_percent=5)
    admin_routes.update_tenant_subscription(tenant.public_id, payload, db=db, current_admin=admin)
    assert "admin.nonprofit_revoked" in _audit_actions(db)


def test_verification_revocation_blocks_new_nonprofit_booking(db, setup):
    tenant, admin = _booked_nonprofit(db, setup)
    nonprofit_service.verification.revoke(db, tenant, admin_email=admin.email, reason="admin")
    db.flush()
    # Seit 4.12.2026: der Entzug der Verifizierung entzieht auch die Zulassung (test_nonprofit_lifecycle.py)
    assert not nonprofit_service.is_eligible(tenant) and tenant.nonprofit_approved_at is None
    with pytest.raises(HTTPException):
        _book(db, tenant, "np_test_np_plus", admin)
    assert np_admin.get_tenant_nonprofit(tenant.public_id, db=db, admin=admin).needs_rebooking


# ── Katalog: Website, Import/Export ───────────────────────────────────────────────────────────


def test_public_catalog_marks_nonprofit_plans_with_catalog_prices(db, setup):
    plans = {plan.code: plan for plan in SERVICE.list_public_plans(db)}
    assert plans["np_test_np"].nonprofit_only is True and plans["np_test_np"].price_yearly_rp == 6000
    assert plans["np_test_np_plus"].included_user_limit == 50
    assert plans["np_test_team"].nonprofit_only is False
    comparison = SERVICE.public_plan_comparison(db)
    assert {plan.code for plan in comparison.plans if plan.nonprofit_only} == {"np_test_np", "np_test_np_plus"}


def test_catalog_export_import_keeps_flag_and_old_files_stay_compatible(db, setup):
    service = CatalogConfigService()
    exported = service.export_config(db)
    entry = next(plan for plan in exported["plans"] if plan["code"] == "np_test_np")
    assert entry["nonprofit_only"] is True
    assert next(plan for plan in exported["plans"] if plan["code"] == "np_test_team")["nonprofit_only"] is False
    # Unverändert reimportiert: keine Änderungen
    assert service.preview(db, exported, overwrite=False).changes == []
    # Alte Datei ohne Feld (Zusammenführen): Kennzeichnung bleibt
    old_style = {"schema_version": 1, "plans": [{"code": "np_test_np", "name": "Gemeinnützig A neu"}]}
    service.apply(db, old_style, overwrite=False)
    db.refresh(db.get(Plan, "np_test_np"))
    assert db.get(Plan, "np_test_np").nonprofit_only is True
    # Neuer Plan aus alter Datei: false
    service.apply(db, {"schema_version": 1, "plans": [{"code": "np_test_new", "name": "Neu"}]}, overwrite=False)
    assert db.get(Plan, "np_test_new").nonprofit_only is False
    # Flag per Import setzen
    service.apply(db, {"schema_version": 1, "plans": [{"code": "np_test_new", "nonprofit_only": True}]}, overwrite=False)
    assert db.get(Plan, "np_test_new").nonprofit_only is True


def test_import_and_clone_never_carry_approval(db, setup):
    from app.services.tenant_transfer_common import FORCED_SECURE_DEFAULTS

    for column in ("nonprofit_approved_at", "nonprofit_approved_by_admin_id", "nonprofit_revoked_at", "nonprofit_revoked_note"):
        assert column in FORCED_SECURE_DEFAULTS and FORCED_SECURE_DEFAULTS[column] is None


def test_catalog_overwrite_with_old_file_keeps_flag(db, setup):
    service = CatalogConfigService()
    exported = service.export_config(db)
    for plan in exported["plans"]:
        plan.pop("nonprofit_only", None)
    service.apply(db, exported, overwrite=True)
    assert db.get(Plan, "np_test_np").nonprofit_only is True


def test_support_admin_does_not_see_contact_person(db, setup):
    tenant, _, user, admin = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    support = CurrentAdmin(admin_id=admin.admin_id, admin_public_id=admin.admin_public_id, email="s@hocx.example", display_name="S", role="support")
    row = np_admin.list_nonprofit_applications(status="pending", db=db, admin=support)[0]
    assert row.contact_name is None and row.contact_role is None
    assert np_admin.list_nonprofit_applications(status="pending", db=db, admin=admin)[0].contact_name == "Anna Beispiel"


def test_retention_keeps_only_the_application_of_the_active_approval(db, setup):
    from app.services import retention_service

    tenant, _, user, admin = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    np_admin.reject_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note="unklar"), db=db, admin=admin)
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    _approve(db, tenant, admin)
    db.execute(text("UPDATE nonprofit_application SET decided_at = decided_at - interval '10 years'"))
    db.execute(text("UPDATE tenant SET nonprofit_approved_at = nonprofit_approved_at - interval '10 years' WHERE id = :id"), {"id": tenant.id})
    rule = next(r for r in retention_service.RULES if r.table == "nonprofit_application")
    remaining = lambda: db.scalars(  # noqa: E731
        text(f"SELECT status FROM nonprofit_application WHERE NOT ({rule.condition}) ORDER BY id")  # sql-ok: feste Regel aus dem Code
    ).all()
    assert remaining() == ["approved"]
    np_admin.revoke_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note="Entzug"), db=db, admin=admin)
    assert remaining() == []


# ── Entwurf (0930) ────────────────────────────────────────────────────────────────────────────


def _draft(**overrides) -> np_routes.NonprofitDraftWrite:
    return np_routes.NonprofitDraftWrite(**overrides)


def test_draft_is_saved_without_required_fields_and_read_back(db, setup):
    tenant, _, user, _ = setup
    assert np_routes.get_nonprofit_status(db=db, user=user).draft is None
    status = np_routes.save_nonprofit_draft(_draft(purpose="Nur ein Anfang", areas=["sport", "youth"]), db=db, user=user)
    assert status.draft is not None
    assert status.draft.purpose == "Nur ein Anfang" and status.draft.contact_name == ""
    assert status.draft.areas == ["youth", "sport"]
    assert status.draft.updated_at is not None
    # Kein Antrag entsteht aus dem Entwurf
    assert status.status == "none" and status.applications == []
    again = np_routes.save_nonprofit_draft(_draft(contact_name="Anna", legal_form="association"), db=db, user=user)
    assert again.draft.contact_name == "Anna" and again.draft.purpose == ""
    assert db.scalar(text("SELECT count(*) FROM nonprofit_draft WHERE tenant_id = :t"), {"t": tenant.id}) == 1


def test_draft_validates_enums_and_sizes(db, setup):
    _, _, user, _ = setup
    with pytest.raises(HTTPException) as exc:
        np_routes.save_nonprofit_draft(_draft(legal_form="company"), db=db, user=user)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException):
        np_routes.save_nonprofit_draft(_draft(areas=["unknown"]), db=db, user=user)
    with pytest.raises(ValueError):
        _draft(purpose="x" * 4001)
    with pytest.raises(ValueError):
        _draft(website_url="javascript:alert(1)")
    with pytest.raises(ValueError):
        np_routes.NonprofitDraftWrite(confirms_no_profit=True)  # Bestätigungen werden nicht gespeichert


def test_draft_needs_settings_permission(db, setup):
    tenant, _, user, _ = setup
    np_routes.save_nonprofit_draft(_draft(purpose="x"), db=db, user=user)
    for role in ("writer", "reader", "kassier"):
        member = make_current_user(tenant.id, role=role)
        with pytest.raises(HTTPException) as exc:
            np_routes.save_nonprofit_draft(_draft(), db=db, user=member)
        assert exc.value.status_code == 403
        with pytest.raises(HTTPException) as exc:
            np_routes.discard_nonprofit_draft(db=db, user=member)
        assert exc.value.status_code == 403
        with pytest.raises(HTTPException):
            np_routes.get_nonprofit_status(db=db, user=member)


def test_draft_is_tenant_scoped(db, setup):
    tenant, other, user, _ = setup
    np_routes.save_nonprofit_draft(_draft(purpose="geheim"), db=db, user=user)
    other_admin = make_current_user(other.id, role="admin", user_id=2)
    assert np_routes.get_nonprofit_status(db=db, user=other_admin).draft is None
    np_routes.save_nonprofit_draft(_draft(purpose="fremd"), db=db, user=other_admin)
    assert np_routes.get_nonprofit_status(db=db, user=user).draft.purpose == "geheim"
    # Verwerfen trifft nur den eigenen Mandanten
    np_routes.discard_nonprofit_draft(db=db, user=other_admin)
    assert np_routes.get_nonprofit_status(db=db, user=other_admin).draft is None
    assert np_routes.get_nonprofit_status(db=db, user=user).draft.purpose == "geheim"


def test_draft_is_discarded_and_removed_on_submit(db, setup):
    tenant, _, user, _ = setup
    np_routes.save_nonprofit_draft(_draft(purpose="x"), db=db, user=user)
    assert np_routes.discard_nonprofit_draft(db=db, user=user).draft is None
    np_routes.save_nonprofit_draft(_draft(purpose="y"), db=db, user=user)
    status = np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    assert status.draft is None and status.status == "pending"


def test_platform_admin_does_not_see_the_draft(db, setup):
    tenant, _, user, admin = setup
    np_routes.save_nonprofit_draft(_draft(purpose="nur für die Organisation"), db=db, user=user)
    detail = np_admin.get_tenant_nonprofit(tenant.public_id, db=db, admin=admin)
    assert "nur für die Organisation" not in detail.model_dump_json()
    assert "draft" not in detail.model_dump()
