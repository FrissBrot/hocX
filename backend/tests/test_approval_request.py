"""Anfrage mit Entscheid (1.20 K12 FU2): Zustände, Fassung/Hash, Vier-Augen (Dienst + Datenbank), Benachrichtigung über
die Outbox, Erinnerung nach 7 Tagen, Lieferantenrechnung zur Freigabe."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app.core.permissions import P
from app.core.tenant_scope import tenant_scope
from app.events import dispatch
from app.models import ApprovalRequest, ApprovalRequestEntry, DomainEvent, DomainEventDelivery, InboxItem, Notification
from app.notifications import approvals as approval_notifications
from app.services import approval_service as svc
from tests.factories import make_app_user, make_current_user, make_tenant

KIND = "test_claim"


@pytest.fixture
def effects():
    return []


@pytest.fixture
def kind(monkeypatch, effects):
    state = {"hash": svc.subject_hash({"amount": 8430})}

    def current_hash(db, request):
        return state["hash"]

    def on_decided(db, request, status, actor):
        effects.append((status, actor))

    spec = svc.ApprovalKind(KIND, "test_subject", P.FINANCES_MANAGE, current_hash=current_hash, on_decided=on_decided)
    monkeypatch.setitem(svc.KINDS, KIND, spec)
    return state


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Freigabe Organisation")
    requester = make_app_user(db, email="antrag@example.test", tenant_id=tenant.id, role_code="reader")
    kassier = make_app_user(db, email="kasse@example.test", tenant_id=tenant.id, role_code="kassier")
    other = make_app_user(db, email="mitglied@example.test", tenant_id=tenant.id, role_code="reader")
    perms = frozenset({P.FINANCES_MANAGE.value, P.FINANCES_READ.value})
    return {
        "tenant": tenant, "requester": requester, "kassier": kassier, "other": other,
        "u_requester": make_current_user(tenant.id, role="kassier", user_id=requester.id, permissions=perms),
        "u_kassier": make_current_user(tenant.id, role="kassier", user_id=kassier.id, permissions=perms),
        "u_reader": make_current_user(tenant.id, role="reader", user_id=other.id, permissions=frozenset()),
    }


def _open(db, org, kind_state, amount=8430):
    with tenant_scope(db, org["tenant"].id):
        return svc.open_request(db, kind=KIND, tenant_id=org["tenant"].id, subject_id=4711, subject_hash_value=kind_state["hash"],
                                title="Material Sommerlager", amount_rappen=amount, requested_by=org["requester"].id)


def _code(exc) -> str:
    return exc.value.code


def test_open_writes_entry_and_event(db, org, kind):
    request = _open(db, org, kind)
    assert request.status == "open" and request.revision == 1
    entries = db.scalars(select(ApprovalRequestEntry).where(ApprovalRequestEntry.request_id == request.id)).all()
    assert [e.action for e in entries] == ["submitted"]
    event = db.scalar(select(DomainEvent).where(DomainEvent.resource_id == str(request.public_id)))
    assert event.event_type == "approval_request.opened" and event.payload == {"kind": KIND, "status": "open"}
    assert db.scalar(select(DomainEventDelivery.consumer).where(DomainEventDelivery.event_id == event.id)) == "approval.notify"


def test_four_eyes_permission_and_reason(db, org, kind, effects):
    request = _open(db, org, kind)
    with pytest.raises(svc.ApprovalError) as exc:
        svc.decide(db, org["u_requester"], request, approve=True, reason=None, expected_revision=1)
    assert _code(exc) == "self_decision"
    with pytest.raises(svc.ApprovalError) as exc:
        svc.decide(db, org["u_reader"], request, approve=True, reason=None, expected_revision=1)
    assert _code(exc) == "not_allowed"
    with pytest.raises(svc.ApprovalError) as exc:
        svc.decide(db, org["u_kassier"], request, approve=False, reason="  ", expected_revision=1)
    assert _code(exc) == "reason_required"
    assert not svc.can_decide(org["u_requester"], request) and svc.can_decide(org["u_kassier"], request)
    svc.decide(db, org["u_kassier"], request, approve=True, reason=None, expected_revision=1)
    assert request.status == "approved" and request.decided_by == org["kassier"].id
    assert effects == [("approved", org["kassier"].id)]
    with pytest.raises(svc.ApprovalError) as exc:
        svc.decide(db, org["u_kassier"], request, approve=False, reason="doch nicht", expected_revision=1)
    assert _code(exc) == "not_open"


def test_database_refuses_self_decision_and_changing_final(db, org, kind):
    request = _open(db, org, kind)
    db.flush()
    savepoint = db.begin_nested()
    with pytest.raises(DBAPIError, match="Vier-Augen"):
        db.execute(update(ApprovalRequest).where(ApprovalRequest.id == request.id).values(
            status="approved", decided_by=org["requester"].id, decided_at=datetime.now(UTC)))
    savepoint.rollback()
    svc.decide(db, org["u_kassier"], request, approve=False, reason="Beleg fehlt", expected_revision=1)
    db.flush()
    savepoint = db.begin_nested()
    with pytest.raises(DBAPIError, match="unveränderlich"):
        db.execute(update(ApprovalRequest).where(ApprovalRequest.id == request.id).values(status="open"))
    savepoint.rollback()


def test_revision_and_hash_bind_the_decision(db, org, kind):
    request = _open(db, org, kind)
    kind["hash"] = svc.subject_hash({"amount": 9999})  # Gegenstand still geändert
    with pytest.raises(svc.ApprovalError) as exc:
        svc.decide(db, org["u_kassier"], request, approve=True, reason=None, expected_revision=1)
    assert _code(exc) == "stale"
    svc.request_changes(db, org["u_kassier"], request, reason="Betrag stimmt nicht mit dem Beleg", expected_revision=1)
    assert request.status == "changes_requested"
    svc.resubmit(db, request, actor_user_id=org["requester"].id, subject_hash_value=kind["hash"], title="Material korrigiert",
                 amount_rappen=9999)
    assert request.status == "open" and request.revision == 2
    with pytest.raises(svc.ApprovalError) as exc:
        svc.decide(db, org["u_kassier"], request, approve=True, reason=None, expected_revision=1)
    assert _code(exc) == "stale"
    svc.decide(db, org["u_kassier"], request, approve=True, reason="ok", expected_revision=2)
    actions = [e.action for e in svc.history(db, request)]
    assert actions == ["submitted", "changes_requested", "resubmitted", "approved"]


def test_withdraw_only_while_undecided(db, org, kind, effects):
    request = _open(db, org, kind)
    svc.withdraw(db, request, actor_user_id=org["requester"].id)
    assert request.status == "withdrawn" and effects == [("withdrawn", org["requester"].id)]
    with pytest.raises(svc.ApprovalError):
        svc.withdraw(db, request, actor_user_id=org["requester"].id)


def test_lists_to_decide_and_mine(db, org, kind):
    request = _open(db, org, kind)
    assert [r.id for r in svc.to_decide(db, org["u_kassier"])] == [request.id]
    assert svc.to_decide(db, org["u_requester"]) == []  # eigene Anfrage nie unter «zu entscheiden»
    assert svc.to_decide(db, org["u_reader"]) == []
    assert [r.id for r in svc.mine(db, org["u_requester"])] == [request.id]


def test_deciders_exclude_requester_and_need_permission(db, org, kind):
    request = _open(db, org, kind)
    deciders = svc.deciders(db, request)
    assert org["kassier"].id in deciders and org["requester"].id not in deciders and org["other"].id not in deciders


def test_notifications_through_outbox(db, org, kind):
    request = _open(db, org, kind)
    db.commit()
    now = datetime.now(UTC) + timedelta(minutes=1)
    dispatch.run(db, now=now)
    notes = db.scalars(select(Notification).where(Notification.subject_id == request.id, Notification.kind == "approval.requested")).all()
    assert {n.recipient_id for n in notes} == {org["kassier"].id}
    inbox_open = db.scalars(select(InboxItem).where(InboxItem.subject_ref == str(request.public_id), InboxItem.resolved_at.is_(None))).all()
    assert {i.user_id for i in inbox_open} == {org["kassier"].id}
    assert inbox_open[0].params["amount_rp"] == 8430 and inbox_open[0].title == ""  # kein Freitext in der Glocke
    with tenant_scope(db, org["tenant"].id):
        svc.decide(db, org["u_kassier"], request, approve=False, reason="Kein Beleg", expected_revision=1)
    db.commit()
    dispatch.run(db, now=now + timedelta(minutes=1))
    decided = db.scalars(select(Notification).where(Notification.subject_id == request.id, Notification.kind == "approval.decided")).all()
    assert [n.recipient_id for n in decided] == [org["requester"].id] and decided[0].payload["status"] == "rejected"
    still_open = db.scalars(select(InboxItem).where(
        InboxItem.subject_ref == str(request.public_id), InboxItem.kind == "approval.requested",
        InboxItem.resolved_at.is_(None), InboxItem.read_at.is_(None))).all()
    assert still_open == []
    # Versand-Lader: Entscheid-Mitteilung gilt nur, solange der Status stimmt
    items = approval_notifications.items_for(db, decided, org["requester"].id)
    assert items[decided[0].id]["status"] == "rejected" and "title" not in items[decided[0].id]


def test_reminder_after_seven_days_then_weekly(db, org, kind):
    request = _open(db, org, kind)
    db.flush()
    db.refresh(request)
    day = (request.submitted_at + timedelta(days=8)).date()
    noon = datetime(day.year, day.month, day.day, 11, 0, tzinfo=UTC)  # 12:00 bzw. 13:00 Ortszeit
    assert approval_notifications.scan_reminders(db, now=noon - timedelta(days=2))["requests"] == 0  # erst nach 7 Tagen
    assert approval_notifications.scan_reminders(db, now=noon)["requests"] == 1
    assert approval_notifications.scan_reminders(db, now=noon + timedelta(hours=1))["requests"] == 0
    assert approval_notifications.scan_reminders(db, now=noon + timedelta(days=7, hours=1))["requests"] == 1
    night = datetime(day.year, day.month, day.day, 1, 0, tzinfo=UTC) + timedelta(days=30)
    assert approval_notifications.scan_reminders(db, now=night)["requests"] == 0
    reminders = db.scalars(select(Notification).where(Notification.subject_id == request.id, Notification.kind == "approval.reminder")).all()
    assert len(reminders) == 2 and {n.recipient_id for n in reminders} == {org["kassier"].id}
    db.refresh(request)
    assert request.status == "open" and request.reminder_count == 2  # kein Verfall


def test_supplier_invoice_four_eyes_notifies_cashiers_except_capturer(db):
    from tests.test_supplier_invoice_service import _draft, _supplier
    from tests.bank_setup import setup_book
    from app.services import supplier_invoice_service as invoices

    tenant, _bank, book, admin = setup_book(db, "K12 Vier")
    book.supplier_four_eyes = True
    second = make_app_user(db, email="zweite-k12@example.com", tenant_id=tenant.id, role_code="kassier")
    db.flush()
    invoice = _draft(db, book, admin, _supplier(db, tenant.id), [("Druck", 12_345, "material", None)])
    invoices.capture(db, invoice, actor_user_id=admin.user_id)
    db.commit()
    dispatch.run(db, now=datetime.now(UTC) + timedelta(minutes=1))
    notes = db.scalars(select(Notification).where(Notification.kind == "approval.supplier_invoice", Notification.subject_id == invoice.id)).all()
    assert second.id in {n.recipient_id for n in notes} and admin.user_id not in {n.recipient_id for n in notes}
    invoices.approve(db, invoice, actor_user_id=second.id)
    db.commit()
    dispatch.run(db, now=datetime.now(UTC) + timedelta(minutes=2))
    assert db.scalars(select(InboxItem).where(
        InboxItem.subject_ref == str(invoice.public_id), InboxItem.read_at.is_(None), InboxItem.resolved_at.is_(None))).all() == []


# ── Routen (FU3) ─────────────────────────────────────────────────────────────────────────────


def test_routes_visibility_and_decision(db, org, kind):
    from fastapi import HTTPException

    from app.api.routes import approvals as routes
    from app.schemas.approval import ApprovalChangesRequest, ApprovalDecision

    request = _open(db, org, kind)
    listed = routes.list_to_decide(db=db, user=org["u_kassier"])
    assert [item.id for item in listed.items if item.source == "approval"] == [str(request.public_id)]
    assert listed.items[0].amount_rappen == 8430 and listed.items[0].requester_name
    with pytest.raises(HTTPException) as exc:
        routes.list_to_decide(db=db, user=org["u_reader"])
    assert exc.value.status_code == 403
    for user in (org["u_reader"],):
        with pytest.raises(HTTPException) as exc:
            routes.get_approval(request.public_id, db=db, user=user)
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            routes.withdraw_approval(request.public_id, db=db, user=user)
        assert exc.value.status_code == 404
    mine = routes.get_approval(request.public_id, db=db, user=org["u_requester"])
    assert mine.is_mine and mine.can_withdraw and not mine.can_decide and [h.action for h in mine.history] == ["submitted"]
    changed = routes.request_approval_changes(request.public_id, ApprovalChangesRequest(revision=1, reason="Beleg unleserlich"),
                                              db=db, user=org["u_kassier"])
    assert changed.status == "changes_requested" and changed.reason == "Beleg unleserlich"
    assert routes.list_my_approvals(db=db, user=org["u_requester"]).items[0].status == "changes_requested"
    # zuletzt (die Route rollt bei Fehlern zurück, die Test-Fixture verträgt danach keine weiteren Schritte)
    with pytest.raises(HTTPException) as exc:
        routes.decide_approval(request.public_id, ApprovalDecision(approve=True, revision=1), db=db, user=org["u_requester"])
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "self_decision"


def test_foreign_tenant_request_is_invisible(db, org, kind):
    from fastapi import HTTPException

    from app.api.routes import approvals as routes

    request = _open(db, org, kind)
    other = make_tenant(db, "Fremde Organisation")
    stranger = make_current_user(other.id, role="kassier", user_id=org["kassier"].id,
                                 permissions=frozenset({P.FINANCES_MANAGE.value, P.FINANCES_READ.value}))
    with pytest.raises(HTTPException) as exc:
        routes.get_approval(request.public_id, db=db, user=stranger)
    assert exc.value.status_code == 404
    assert routes.list_to_decide(db=db, user=stranger).items == []


def test_only_requester_resubmits_and_hash_is_fixed_per_revision(db, org, kind):
    request = _open(db, org, kind)
    svc.request_changes(db, org["u_kassier"], request, reason="Bitte Beleg ergänzen", expected_revision=1)
    with pytest.raises(svc.ApprovalError) as exc:
        svc.resubmit(db, request, actor_user_id=org["kassier"].id, subject_hash_value=kind["hash"], title="von der Kasse", amount_rappen=1)
    assert _code(exc) == "not_requester"
    svc.resubmit(db, request, actor_user_id=org["requester"].id, subject_hash_value=kind["hash"], title="korrigiert", amount_rappen=8430)
    db.flush()
    savepoint = db.begin_nested()
    with pytest.raises(DBAPIError, match="Ungültige Änderung"):
        db.execute(update(ApprovalRequest).where(ApprovalRequest.id == request.id).values(amount_rappen=1, subject_hash="b" * 64))
    savepoint.rollback()


def test_deleted_requester_still_cannot_decide(db, org, kind):
    request = _open(db, org, kind)
    db.flush()
    savepoint = db.begin_nested()
    db.execute(update(ApprovalRequest).where(ApprovalRequest.id == request.id).values(requested_by=None))
    with pytest.raises(DBAPIError, match="Vier-Augen"):
        db.execute(update(ApprovalRequest).where(ApprovalRequest.id == request.id).values(
            status="approved", decided_by=org["requester"].id, decided_at=datetime.now(UTC)))
    savepoint.rollback()


def test_register_requires_current_hash():
    with pytest.raises(ValueError):
        svc.register(svc.ApprovalKind("ohne_hash", "x", P.FINANCES_MANAGE))


def test_mail_texts_exist_in_all_languages():
    """Die Mail-Texte kommen aus documentPdf (sync-document-i18n): kein Schlüssel darf roh in der Mail stehen."""
    from app.core.locale_config_generated import LOCALES
    from app.notifications.render import render_approvals_decided, render_approvals_requested

    item = {"type": "expense_claim", "amount_rappen": 8430, "currency": "CHF", "submitted_at": datetime(2027, 3, 1, tzinfo=UTC),
            "status": "rejected", "reminder": True}
    for lang in LOCALES:
        for render in (render_approvals_requested, render_approvals_decided):
            mail = render(lang=lang, items=[item], recipient_name="Timo", tenant_name="Organisation Muster", base_url="https://example.test",
                          can_login=True)
            assert "email.approvals" not in mail.subject and "email.approvals" not in mail.text, (lang, render.__name__)
