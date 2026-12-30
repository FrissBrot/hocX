"""hocX Nonprofit, Nachträge 4.12.2026 (Migration 0721): Entzug der Verifizierung entzieht die
Zulassung, Re-Verifizierung stellt sie nicht wieder her, «nur lesen» nach Entzug und Periodenende
(Job nonprofit_lifecycle, idempotent, Meldungen), Erinnerung 30 Tage vor Ablauf, Bestätigung durch
die Organisation, Ablauf ohne Sperre, Verlängern/Kenntnisnahme im Adminportal, Rechte/Fremd-Mandant."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import admin_identity_verification as verification_routes
from app.api.routes import admin_nonprofit as np_admin
from app.api.routes import nonprofit as np_routes
from app.models import Notification, NonprofitConfirmation, PlanFeature, TenantCharge, TenantFeature
from app.notifications import dispatch, email_transport
from app.services import cashflow_service, identity_verification_service, nonprofit_lifecycle_service, nonprofit_service
from app.services.notification_settings_service import NotificationSettingsService
from tests.factories import make_app_user, make_current_user
from tests.test_nonprofit import SERVICE, _application, _approve, _audit_actions, _book, setup  # noqa: F401 - Fixture

from app.api.routes import admin as admin_routes
from app.schemas.admin import AdminTenantSubscriptionUpdate


@pytest.fixture
def sent():
    mails: list = []
    email_transport.override_transport(lambda config, email: mails.append(email))
    yield mails
    email_transport.override_transport(None)


def _enable_email(db):
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = True
    row.smtp_host = "smtp.example.com"
    row.email_from_address = "noreply@example.com"
    row.email_link_base_url = "https://app.example.com"
    row.admin_url = "https://admin.example.com"
    db.flush()


def _due_now(db):
    # Die Test-Transaktion hat ein festes now(): Versandzeitpunkt davor legen (wie test_notifications)
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))


def _approved(db, setup):
    tenant, _, user, admin = setup
    np_routes.submit_nonprofit_application(_application(), db=db, user=user)
    _approve(db, tenant, admin)
    db.refresh(tenant)
    return tenant, user, admin


def _booked_with_features(db, setup):
    tenant, user, admin = _approved(db, setup)
    # Plan mit einem «nur lesen»-Feature (finance) und einem Dienst (custom_domain, blocked)
    for code in ("finance", "custom_domain"):
        db.add(PlanFeature(plan_code="np_test_np", feature_code=code))
    db.flush()
    _book(db, tenant, "np_test_np", admin)
    tenant.billing_cycle = "yearly"
    tenant.billing_start_date = date(2026, 1, 1)
    db.flush()
    cashflow_service.sync_charges(db, today=date(2026, 3, 1))
    return tenant, user, admin


def _access(db, tenant_id: int) -> dict[str, str]:
    """Zugriff auf die beiden Features des Test-Plans (andere Features des Mandanten: Bestandsschutz)."""
    return dict(db.execute(
        select(TenantFeature.feature_code, TenantFeature.access)
        .where(TenantFeature.tenant_id == tenant_id, TenantFeature.feature_code.in_(("finance", "custom_domain")))
    ).all())


def _revoke_verification(db, tenant, admin, note="Statuten nicht mehr gültig"):
    return verification_routes.revoke_identity_verification(
        tenant.public_id, verification_routes.AdminVerificationDecision(note=note), db=db, admin=admin,
    )


# ── Entscheid 2: Verifizierung entzogen → Zulassung entzogen ────────────────────────────────


def test_verification_revocation_revokes_approval_in_same_transaction(db, setup):
    tenant, user, admin = _approved(db, setup)
    _revoke_verification(db, tenant, admin)
    db.refresh(tenant)
    assert tenant.identity_verified_at is None
    assert tenant.nonprofit_approved_at is None and tenant.nonprofit_revoked_reason == "verification_revoked"
    assert tenant.nonprofit_expires_at is None
    assert {"admin.identity_verification_revoked", "admin.nonprofit_revoked"} <= _audit_actions(db)
    reason = db.scalar(text("SELECT details_json->>'reason' FROM audit_log WHERE action = 'admin.nonprofit_revoked'"))
    assert reason == "verification_revoked"
    state = np_admin.get_tenant_nonprofit(tenant.public_id, db=db, admin=admin)
    assert state.revoked_reason == "verification_revoked" and not state.eligible
    # Mandantensicht: kein Antrag mehr aktiv, neuer Antrag möglich
    assert np_routes.get_nonprofit_status(db=db, user=user).status == "none"


def test_reverification_does_not_restore_approval(db, setup):
    tenant, user, admin = _approved(db, setup)
    _revoke_verification(db, tenant, admin)
    verification_routes.approve_identity_verification(
        tenant.public_id, verification_routes.AdminVerificationDecision(note="ok", expected_name=tenant.name), db=db, admin=admin,
    )
    db.refresh(tenant)
    assert tenant.identity_verified_at is not None
    assert tenant.nonprofit_approved_at is None and not nonprofit_service.is_eligible(tenant)
    with pytest.raises(HTTPException):
        _book(db, tenant, "np_test_np_plus", admin)
    # Neuer Antrag nötig - und möglich
    assert np_routes.submit_nonprofit_application(_application(), db=db, user=user).status == "pending"


def test_verification_revocation_without_approval_leaves_nonprofit_untouched(db, setup):
    tenant, _, _, admin = setup
    identity_verification_service.approve(db, tenant, admin_id=admin.admin_id, admin_email=admin.email, note=None, commit=False)
    _revoke_verification(db, tenant, admin)
    db.refresh(tenant)
    assert tenant.nonprofit_revoked_at is None and tenant.nonprofit_revoked_reason is None
    assert "admin.nonprofit_revoked" not in _audit_actions(db)


# ── Entscheid 3: «nur lesen» nach Periodenende ─────────────────────────────────────────────


def test_read_only_after_paid_period_idempotent_with_notifications(db, setup, sent):
    tenant, _, admin = _booked_with_features(db, setup)
    manager = make_app_user(db, "praesidium@example.org", tenant_id=tenant.id, role_code="admin")
    _enable_email(db)
    assert _access(db, tenant.id) == {"finance": "full", "custom_domain": "full"}
    np_admin.revoke_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note="Zweck geändert"), db=db, admin=admin)
    db.refresh(tenant)
    assert nonprofit_lifecycle_service.paid_until(db, tenant) == date(2027, 1, 1)

    # Während der bezahlten Periode: nichts
    result = nonprofit_lifecycle_service.run_job(db, now=datetime(2026, 12, 31, 12, tzinfo=UTC))
    assert result["lapsed"] == 0 and _access(db, tenant.id)["finance"] == "full"

    # Danach: nur lesen (Dienst «blocked» bleibt), einmal gemeldet
    result = nonprofit_lifecycle_service.run_job(db, now=datetime(2027, 1, 2, 6, tzinfo=UTC))
    assert result["lapsed"] == 1
    db.refresh(tenant)
    assert tenant.nonprofit_lapsed_at is not None and tenant.plan_code == "np_test_np"
    assert _access(db, tenant.id) == {"finance": "read_only", "custom_domain": "full"}
    rows = db.scalars(select(Notification).where(Notification.kind == "platform.nonprofit_lapsed")).all()
    assert [row.recipient_id for row in rows] == [manager.id]
    # Owner-Mail (Plattform-Mail) mit dem Organisationsnamen, ohne Personendaten
    owner_mails = [mail for mail in sent if mail.to == "ops@hocx.example"]
    assert len(owner_mails) == 1 and tenant.name in owner_mails[0].text and "praesidium" not in owner_mails[0].text
    assert "nonprofit.lapsed_read_only" in _audit_actions(db)
    # Mail an die Organisations-Admins über den Versand-Loop
    _due_now(db)
    dispatch.run(db)
    org_mails = [mail for mail in sent if mail.to == "praesidium@example.org"]
    assert len(org_mails) == 1 and "/tenant-settings/abo?tab=nonprofit" in org_mails[0].text

    # Idempotent: zweiter Lauf meldet nichts Neues, wendet aber erneut an (z. B. nach Abo-Pflege)
    db.execute(text("UPDATE tenant_feature SET access = 'full' WHERE tenant_id = :id"), {"id": tenant.id})
    result = nonprofit_lifecycle_service.run_job(db, now=datetime(2027, 1, 3, 6, tzinfo=UTC))
    assert result == {"lapsed": 0, "reapplied": 1, "cleared": 0, "reminded": 0, "expired": 0}
    assert _access(db, tenant.id)["finance"] == "read_only"
    assert len(db.scalars(select(Notification).where(Notification.kind == "platform.nonprofit_lapsed")).all()) == 1
    assert len([mail for mail in sent if mail.to == "ops@hocx.example"]) == 1
    # Daten/Abo unverändert, keine neue Forderung
    assert len(db.scalars(select(TenantCharge).where(TenantCharge.tenant_id == tenant.id)).all()) == 1
    # Admin-Zähler
    counts = np_admin.count_nonprofit_applications(db=db, _=admin)
    assert counts["read_only"] == 1
    followup = np_admin.list_nonprofit_followup(db=db, admin=admin)
    assert [item.tenant_id for item in followup.read_only] == [tenant.public_id]


def test_subscription_maintenance_keeps_read_only_and_new_plan_ends_it(db, setup):
    tenant, _, admin = _booked_with_features(db, setup)
    np_admin.revoke_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note="Zweck geändert"), db=db, admin=admin)
    nonprofit_lifecycle_service.run_job(db, now=datetime(2027, 1, 2, tzinfo=UTC), notify_owners=False)
    db.refresh(tenant)
    assert tenant.nonprofit_lapsed_at is not None
    # Pflege des bestehenden (Nonprofit-)Abos durch den Betreiber: bleibt «nur lesen»
    payload = AdminTenantSubscriptionUpdate(plan_code="np_test_np", billing_cycle="yearly", billing_start_date=date(2026, 1, 1), discount_percent=5)
    admin_routes.update_tenant_subscription(tenant.public_id, payload, db=db, current_admin=admin)
    assert _access(db, tenant.id)["finance"] == "read_only"
    # Neues (reguläres) Abo: Zustand vorbei
    _book(db, tenant, "np_test_team", admin)
    db.refresh(tenant)
    assert tenant.nonprofit_lapsed_at is None
    assert nonprofit_lifecycle_service.run_job(db, now=datetime(2027, 1, 5, tzinfo=UTC), notify_owners=False)["lapsed"] == 0


def test_verification_revocation_also_leads_to_read_only(db, setup):
    tenant, _, admin = _booked_with_features(db, setup)
    _revoke_verification(db, tenant, admin)
    result = nonprofit_lifecycle_service.run_job(db, now=datetime(2027, 1, 2, tzinfo=UTC), notify_owners=False)
    assert result["lapsed"] == 1 and _access(db, tenant.id)["finance"] == "read_only"


def test_eligible_nonprofit_tenant_is_never_read_only(db, setup):
    tenant, _, _ = _booked_with_features(db, setup)
    result = nonprofit_lifecycle_service.run_job(db, now=datetime(2027, 6, 1, tzinfo=UTC), notify_owners=False)
    assert result["lapsed"] == 0 and _access(db, tenant.id)["finance"] == "full"


# ── Entscheid 4: Bestätigung alle 2 Jahre ─────────────────────────────────────────────────


def test_approval_expires_after_24_months(db, setup):
    tenant, user, _ = _approved(db, setup)
    assert tenant.nonprofit_expires_at == nonprofit_service.add_months(tenant.nonprofit_approved_at, 24)
    state = np_routes.get_nonprofit_status(db=db, user=user)
    assert state.expires_at == tenant.nonprofit_expires_at and not state.confirm_due and not state.expired
    assert state.details is not None and state.details.purpose.startswith("Turnen")


def test_reminder_30_days_before_expiry_once(db, setup, sent):
    tenant, user, _ = _approved(db, setup)
    manager = make_app_user(db, "kassier@example.org", tenant_id=tenant.id, role_code="admin")
    other_member = make_app_user(db, "mitglied@example.org", tenant_id=tenant.id, role_code="reader")
    _enable_email(db)
    now = datetime.now(UTC)
    tenant.nonprofit_expires_at = now + timedelta(days=40)
    db.flush()
    assert nonprofit_lifecycle_service.run_job(db, now=now, notify_owners=False)["reminded"] == 0
    tenant.nonprofit_expires_at = now + timedelta(days=29)
    db.flush()
    assert nonprofit_lifecycle_service.run_job(db, now=now, notify_owners=False)["reminded"] == 1
    assert nonprofit_lifecycle_service.run_job(db, now=now + timedelta(days=1), notify_owners=False)["reminded"] == 0
    rows = db.scalars(select(Notification).where(Notification.kind == "platform.nonprofit_expiring")).all()
    assert [row.recipient_id for row in rows] == [manager.id] and other_member.id not in {row.recipient_id for row in rows}
    _due_now(db)
    dispatch.run(db)
    mails = [mail for mail in sent if mail.to == "kassier@example.org"]
    assert len(mails) == 1 and "tab=nonprofit" in mails[0].text
    # In der App: Eintrag mit Ablaufdatum
    item = db.execute(text("SELECT subject_type, params FROM inbox_item WHERE kind = 'platform.nonprofit_expiring'")).one()
    assert item.subject_type == "nonprofit" and item.params.get("due")
    assert np_routes.get_nonprofit_status(db=db, user=user).confirm_due


def test_confirmation_extends_and_goes_to_admin_for_acknowledgement(db, setup):
    tenant, user, admin = _approved(db, setup)
    assert not np_routes.get_nonprofit_status(db=db, user=user).confirm_due  # noch nicht fällig
    old_expiry = datetime.now(UTC) + timedelta(days=10)
    tenant.nonprofit_expires_at = old_expiry
    tenant.nonprofit_reminder_sent_at = datetime.now(UTC)
    db.flush()
    # Unverändert bestätigt -> changed False
    state = np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application().model_dump()), db=db, user=user)
    db.refresh(tenant)
    assert state.reconfirmed_at is not None and tenant.nonprofit_reminder_sent_at is None
    assert tenant.nonprofit_expires_at > old_expiry + timedelta(days=600)
    row = db.scalar(select(NonprofitConfirmation).where(NonprofitConfirmation.tenant_id == tenant.id))
    assert row.changed is False and row.acknowledged_at is None
    assert "nonprofit.confirmed" in _audit_actions(db)
    # Adminportal: zur Kenntnis
    counts = np_admin.count_nonprofit_applications(db=db, _=admin)
    assert counts["confirmations_open"] == 1
    followup = np_admin.list_nonprofit_followup(db=db, admin=admin)
    assert [item.id for item in followup.confirmations] == [row.public_id]
    acknowledged = np_admin.acknowledge_nonprofit_confirmation(row.public_id, db=db, admin=admin)
    assert acknowledged.acknowledged_at is not None
    assert np_admin.count_nonprofit_applications(db=db, _=admin)["confirmations_open"] == 0
    # Zweite Bestätigung mit geänderten Angaben (Fenster künstlich offen)
    tenant.nonprofit_expires_at = datetime.now(UTC) + timedelta(days=5)
    db.flush()
    np_routes.confirm_nonprofit(
        np_routes.NonprofitConfirmationWrite(**_application(contact_name="Ben Neu").model_dump()), db=db, user=user,
    )
    latest = nonprofit_service.latest_details(db, tenant.id)
    assert latest.contact_name == "Ben Neu" and latest.changed is True


def test_confirmation_validation_and_rights(db, setup):
    tenant, user, _ = _approved(db, setup)
    tenant.nonprofit_expires_at = datetime.now(UTC) + timedelta(days=5)
    db.flush()
    with pytest.raises(HTTPException):
        np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application(confirms_no_profit=False).model_dump()), db=db, user=user)
    for role in ("writer", "reader", "kassier"):
        with pytest.raises(HTTPException) as exc:
            np_routes.confirm_nonprofit(
                np_routes.NonprofitConfirmationWrite(**_application().model_dump()), db=db, user=make_current_user(tenant.id, role=role),
            )
        assert exc.value.status_code == 403
    assert db.scalar(select(NonprofitConfirmation.id)) is None


def test_other_tenant_cannot_confirm_or_see(db, setup):
    _, other, _, _ = setup
    tenant = _approved(db, setup)[0]
    tenant.nonprofit_expires_at = datetime.now(UTC) + timedelta(days=5)
    db.flush()
    other_admin = make_current_user(other.id, role="admin")
    # Fremder Mandant: eigener Stand (nicht zugelassen), Bestätigung abgelehnt, nichts am fremden Mandanten
    assert np_routes.get_nonprofit_status(db=db, user=other_admin).status == "none"
    with pytest.raises(HTTPException) as exc:
        np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application().model_dump()), db=db, user=other_admin)
    assert exc.value.status_code == 409
    db.refresh(tenant)
    assert tenant.nonprofit_reconfirmed_at is None


def test_expiry_without_confirmation_reports_but_never_blocks(db, setup, sent):
    tenant, _, admin = _booked_with_features(db, setup)
    _enable_email(db)
    tenant.nonprofit_expires_at = datetime.now(UTC) - timedelta(days=1)
    db.flush()
    result = nonprofit_lifecycle_service.run_job(db)
    assert result["expired"] == 1 and result["lapsed"] == 0
    db.refresh(tenant)
    # Keine Sperre: weiterhin zugelassen, berechtigt, Features voll
    assert tenant.nonprofit_approved_at is not None and nonprofit_service.is_eligible(tenant)
    assert _access(db, tenant.id)["finance"] == "full"
    assert len([mail for mail in sent if mail.to == "ops@hocx.example"]) == 1
    assert nonprofit_lifecycle_service.run_job(db)["expired"] == 0  # einmal gemeldet
    assert np_admin.count_nonprofit_applications(db=db, _=admin)["expired"] == 1
    # Plattform-Admin verlängert
    state = np_admin.extend_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note="telefonisch bestätigt"), db=db, admin=admin)
    assert not state.expired and state.expires_at > datetime.now(UTC) + timedelta(days=700)
    assert "admin.nonprofit_extended" in _audit_actions(db)


def test_support_admin_cannot_extend_or_acknowledge_and_sees_no_contact(db, setup):
    from app.core.admin_security import CurrentAdmin, require_admin_write

    tenant, user, owner = _approved(db, setup)
    tenant.nonprofit_expires_at = datetime.now(UTC) + timedelta(days=5)
    db.flush()
    np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application().model_dump()), db=db, user=user)
    support = CurrentAdmin(admin_id=1, admin_public_id=owner.admin_public_id, email="s@hocx.example", display_name="S", role="support")
    from tests.platform_admin_support import check_route

    with pytest.raises(HTTPException) as exc:
        check_route(support, "POST /api/admin/tenants/{tenant_id}/nonprofit/extend")
    assert exc.value.status_code == 403
    # Schreibrouten hängen an require_admin_write
    import inspect

    for route in (np_admin.extend_nonprofit, np_admin.acknowledge_nonprofit_confirmation):
        assert inspect.signature(route).parameters["admin"].default.dependency is require_admin_write
    # support liest, aber ohne Personendaten
    item = np_admin.list_nonprofit_followup(db=db, admin=support).confirmations[0]
    assert item.contact_name is None and item.confirmed_by_email is None


def test_repeated_confirmation_updates_the_open_one(db, setup):
    """Security-Review: eine weitere Bestätigung vor der Kenntnisnahme füllt die Liste nicht."""
    tenant, user, admin = _approved(db, setup)
    for name in ("Anna Beispiel", "Ben Neu", "Cora Drei"):
        np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application(contact_name=name).model_dump()), db=db, user=user)
    rows = db.scalars(select(NonprofitConfirmation).where(NonprofitConfirmation.tenant_id == tenant.id)).all()
    assert len(rows) == 1 and rows[0].contact_name == "Cora Drei" and rows[0].changed is True
    assert np_admin.count_nonprofit_applications(db=db, _=admin)["confirmations_open"] == 1


def test_never_approved_tenant_on_flagged_plan_is_not_made_read_only(db, setup):
    """Ein Plan wird nachträglich als Nonprofit gekennzeichnet: kein automatisches «nur lesen»."""
    tenant, _, _, _ = setup
    db.execute(text("UPDATE tenant SET plan_code = 'np_test_np' WHERE id = :id"), {"id": tenant.id})
    db.flush()
    db.refresh(tenant)
    result = nonprofit_lifecycle_service.run_job(db, now=datetime(2030, 1, 1, tzinfo=UTC), notify_owners=False)
    assert result["lapsed"] == 0


# ── Nutzer-Entscheid 5.12.2026 (Migration 0722): Bestätigung nach Ablauf = Antrag auf Verlängerung ──


def _expire(db, tenant):
    tenant.nonprofit_expires_at = datetime.now(UTC) - timedelta(days=3)
    tenant.nonprofit_reminder_sent_at = datetime.now(UTC) - timedelta(days=33)
    db.flush()
    return tenant.nonprofit_expires_at


def test_confirmation_before_expiry_still_extends_immediately(db, setup):
    tenant, user, admin = _approved(db, setup)
    tenant.nonprofit_expires_at = datetime.now(UTC) + timedelta(days=2)
    db.flush()
    state = np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application().model_dump()), db=db, user=user)
    db.refresh(tenant)
    assert tenant.nonprofit_expires_at > datetime.now(UTC) + timedelta(days=700)
    assert state.renewal_requested_at is None and state.reconfirmed_at is not None
    row = db.scalar(select(NonprofitConfirmation).where(NonprofitConfirmation.tenant_id == tenant.id))
    assert row.renewal_requested is False
    assert np_admin.count_nonprofit_applications(db=db, _=admin)["renewals_open"] == 0


def test_confirmation_after_expiry_is_renewal_request_admin_extends(db, setup):
    tenant, user, admin = _approved(db, setup)
    old_expiry = _expire(db, tenant)
    state = np_routes.confirm_nonprofit(
        np_routes.NonprofitConfirmationWrite(**_application(contact_name="Ben Neu").model_dump()), db=db, user=user,
    )
    db.refresh(tenant)
    # Keine automatische Verlängerung: weiterhin abgelaufen, aber nichts gesperrt
    assert tenant.nonprofit_expires_at == old_expiry and tenant.nonprofit_reconfirmed_at is None
    assert state.expired and state.renewal_requested_at is not None
    assert nonprofit_service.is_approved(tenant) and nonprofit_service.is_eligible(tenant)
    row = db.scalar(select(NonprofitConfirmation).where(NonprofitConfirmation.tenant_id == tenant.id))
    assert row.renewal_requested is True and row.acknowledged_at is None and row.previous_expires_at == old_expiry
    assert "nonprofit.renewal_requested" in _audit_actions(db) and "nonprofit.confirmed" not in _audit_actions(db)
    # Erneut senden aktualisiert denselben Antrag
    np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application(contact_name="Cora Drei").model_dump()), db=db, user=user)
    rows = db.scalars(select(NonprofitConfirmation).where(NonprofitConfirmation.tenant_id == tenant.id)).all()
    assert len(rows) == 1 and rows[0].contact_name == "Cora Drei" and rows[0].renewal_requested
    db.refresh(tenant)
    assert tenant.nonprofit_expires_at == old_expiry
    # Adminportal: als Antrag unter «Zur Kenntnis», nicht doppelt als «abgelaufen»
    counts = np_admin.count_nonprofit_applications(db=db, _=admin)
    assert counts["renewals_open"] == 1 and counts["confirmations_open"] == 1 and counts["expired"] == 0
    followup = np_admin.list_nonprofit_followup(db=db, admin=admin)
    assert [item.id for item in followup.confirmations] == [row.public_id] and followup.confirmations[0].renewal_requested
    assert followup.expired == []
    # Navigationszähler (admin_overview_service, «nonprofit_followup»): Antrag einmal, nicht doppelt
    nav = db.execute(text(
        "SELECT (SELECT count(*) FROM nonprofit_confirmation WHERE acknowledged_at IS NULL) "
        "+ (SELECT count(*) FROM tenant t WHERE t.nonprofit_approved_at IS NOT NULL AND t.nonprofit_expires_at <= now() "
        "AND NOT EXISTS (SELECT 1 FROM nonprofit_confirmation c WHERE c.tenant_id = t.id AND c.renewal_requested "
        "AND c.acknowledged_at IS NULL))"
    )).scalar()
    assert nav == 1
    # Kenntnisnahme allein genügt nicht: es braucht eine Entscheidung
    with pytest.raises(HTTPException) as exc:
        np_admin.acknowledge_nonprofit_confirmation(row.public_id, db=db, admin=admin)
    assert exc.value.status_code == 409 and exc.value.detail == "apiError.nonprofitRenewalNeedsDecision"
    # Verlängern erledigt den Antrag
    admin_state = np_admin.extend_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note="Angaben geprüft"), db=db, admin=admin)
    assert not admin_state.expired and admin_state.expires_at > datetime.now(UTC) + timedelta(days=700)
    db.refresh(row)
    db.refresh(tenant)
    assert row.acknowledged_at is not None and row.acknowledged_by_admin_id == admin.admin_id
    assert tenant.nonprofit_reconfirmed_at == row.confirmed_at
    assert np_routes.get_nonprofit_status(db=db, user=user).renewal_requested_at is None
    counts = np_admin.count_nonprofit_applications(db=db, _=admin)
    assert counts["renewals_open"] == 0 and counts["confirmations_open"] == 0
    # Die nächste Bestätigung vor Ablauf verlängert wieder sofort
    tenant.nonprofit_expires_at = datetime.now(UTC) + timedelta(days=5)
    db.flush()
    np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application().model_dump()), db=db, user=user)
    db.refresh(tenant)
    assert tenant.nonprofit_expires_at > datetime.now(UTC) + timedelta(days=700)


def test_renewal_request_admin_revokes(db, setup):
    tenant, user, admin = _approved(db, setup)
    _expire(db, tenant)
    np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application().model_dump()), db=db, user=user)
    row = db.scalar(select(NonprofitConfirmation).where(NonprofitConfirmation.tenant_id == tenant.id))
    np_admin.revoke_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note="Zweck nicht mehr gemeinnützig"), db=db, admin=admin)
    db.refresh(row)
    db.refresh(tenant)
    assert row.acknowledged_at is not None and tenant.nonprofit_approved_at is None
    assert np_admin.count_nonprofit_applications(db=db, _=admin)["renewals_open"] == 0
    state = np_routes.get_nonprofit_status(db=db, user=user)
    assert state.status != "approved" and state.renewal_requested_at is None
    # Nach dem Entzug keine Bestätigung mehr
    with pytest.raises(HTTPException) as exc:
        np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application().model_dump()), db=db, user=user)
    assert exc.value.status_code == 409


def test_older_open_confirmation_becomes_renewal_request_after_expiry(db, setup):
    """Eine noch nicht zur Kenntnis genommene Bestätigung (vor Ablauf) wird nach Ablauf beim erneuten
    Senden zum Antrag für die abgelaufene Frist - ohne Verlängerung."""
    tenant, user, admin = _approved(db, setup)
    np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application().model_dump()), db=db, user=user)
    old_expiry = _expire(db, tenant)
    np_routes.confirm_nonprofit(np_routes.NonprofitConfirmationWrite(**_application().model_dump()), db=db, user=user)
    rows = db.scalars(select(NonprofitConfirmation).where(NonprofitConfirmation.tenant_id == tenant.id)).all()
    assert len(rows) == 1 and rows[0].renewal_requested and rows[0].previous_expires_at == old_expiry
    db.refresh(tenant)
    assert tenant.nonprofit_expires_at == old_expiry


def test_read_only_keeps_domains_and_claude_access(db, setup):
    """Bestätigter Entscheid: bei «nur lesen» laufen Domains und Claude-Zugriff (downgrade blocked) weiter."""
    tenant, _, admin = _approved(db, setup)
    for code in ("finance", "custom_domain", "claude_access"):
        db.add(PlanFeature(plan_code="np_test_np", feature_code=code))
    db.flush()
    _book(db, tenant, "np_test_np", admin)
    tenant.billing_cycle = "yearly"
    tenant.billing_start_date = date(2026, 1, 1)
    db.flush()
    cashflow_service.sync_charges(db, today=date(2026, 3, 1))
    np_admin.revoke_nonprofit(tenant.public_id, np_admin.AdminNonprofitDecision(note="Zweck geändert"), db=db, admin=admin)
    result = nonprofit_lifecycle_service.run_job(db, now=datetime(2027, 1, 2, 6, tzinfo=UTC), notify_owners=False)
    assert result["lapsed"] == 1
    access = dict(db.execute(
        select(TenantFeature.feature_code, TenantFeature.access)
        .where(TenantFeature.tenant_id == tenant.id, TenantFeature.feature_code.in_(("finance", "custom_domain", "claude_access")))
    ).all())
    assert access == {"finance": "read_only", "custom_domain": "full", "claude_access": "full"}


def test_never_approved_tenant_on_flagged_plan_is_only_reported(db, setup):
    """Bestätigter Entscheid: nie zugelassene Organisation auf einem Nonprofit-Plan wird nur gemeldet
    (Umbuchen-Liste), nie automatisch eingeschränkt."""
    tenant, _, _, admin = setup
    db.execute(text("UPDATE tenant SET plan_code = 'np_test_np' WHERE id = :id"), {"id": tenant.id})
    db.flush()
    db.refresh(tenant)
    before = dict(db.execute(select(TenantFeature.feature_code, TenantFeature.access).where(TenantFeature.tenant_id == tenant.id)).all())
    result = nonprofit_lifecycle_service.run_job(db, now=datetime(2030, 1, 1, tzinfo=UTC), notify_owners=False)
    assert result["lapsed"] == 0 and result["reapplied"] == 0
    db.refresh(tenant)
    assert tenant.nonprofit_lapsed_at is None
    after = dict(db.execute(select(TenantFeature.feature_code, TenantFeature.access).where(TenantFeature.tenant_id == tenant.id)).all())
    assert after == before
    assert np_admin.count_nonprofit_applications(db=db, _=admin)["needs_rebooking"] == 1


def test_tenant_scheduled_for_deletion_gets_no_reminder_or_changes(db, setup, sent):
    """Security-Review Integration 1.13 (N1): zur Löschung vorgemerkte Organisation (0810) ist
    gesperrt - der Job erinnert, meldet und ändert dort nichts."""
    tenant, _, admin = _approved(db, setup)
    tenant.nonprofit_expires_at = datetime.now(UTC) + timedelta(days=10)
    tenant.deletion_scheduled_at = datetime.now(UTC)
    tenant.deletion_due_at = datetime.now(UTC) + timedelta(days=7)
    db.flush()
    result = nonprofit_lifecycle_service.run_job(db, notify_owners=False)
    assert result["reminded"] == 0
    tenant.nonprofit_expires_at = datetime.now(UTC) - timedelta(days=1)
    db.flush()
    assert nonprofit_lifecycle_service.run_job(db, notify_owners=False)["expired"] == 0
    db.refresh(tenant)
    assert tenant.nonprofit_reminder_sent_at is None and tenant.nonprofit_expiry_reported_at is None
