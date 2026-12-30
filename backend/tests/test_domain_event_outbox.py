"""Ereignis-Outbox (1.20 K12 FU1): emit in derselben Transaktion, Katalog/Payload-Allowlist, Dispatcher mit Lease,
Fencing, Wiederholung, failed, Mandantenkontext im Empfänger und Aufräumen (app/events)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.core.tenant_scope import bind_system_scope, bound_tenant_id, tenant_scope
from app.events import catalog, consumers, dispatch, emit, idempotency_key
from app.models import DomainEvent, DomainEventDelivery, Notification, Tenant
from tests.factories import make_app_user, make_tenant

PROBE = "test_probe.changed"


@pytest.fixture
def calls():
    return []


@pytest.fixture
def registered(monkeypatch, calls):
    monkeypatch.setitem(catalog.EVENT_TYPES, PROBE, catalog.EventType(PROBE, "test_probe", frozenset({"state", "count"})))

    def handler(db, event, key):
        calls.append({"event": event.public_id, "key": key, "tenant": bound_tenant_id(db)})

    monkeypatch.setitem(consumers.CONSUMERS, "test.probe", consumers.Consumer("test.probe", frozenset({PROBE}), handler))
    return handler


@pytest.fixture
def real_db():
    """Echte Commits/Rollbacks (der Fehlerpfad rollt die Session zurück - das verträgt die SAVEPOINT-Fixture nicht).
    Räumt die angelegten Organisationen danach wieder weg."""
    session = Session(engine)
    bind_system_scope(session, "test:outbox")
    created: list[int] = []
    session.info["created_tenants"] = created
    try:
        yield session
    finally:
        session.rollback()
        for tenant_id in created:
            session.execute(delete(Tenant).where(Tenant.id == tenant_id))
        session.commit()
        session.close()


def _real_org(session):
    tenant = make_tenant(session, "Outbox Fehlerpfad")
    user = make_app_user(session, email="outbox-fehler@example.test", tenant_id=tenant.id)
    session.commit()
    session.info["created_tenants"].append(tenant.id)
    return tenant, user


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Outbox Organisation")
    user = make_app_user(db, email="outbox@example.test", tenant_id=tenant.id)
    return tenant, user


def _emit(db, tenant_id, **kwargs):
    with tenant_scope(db, tenant_id):
        return emit(db, event_type=PROBE, tenant_id=tenant_id, resource_id=kwargs.pop("resource_id", 1), **kwargs)


def _delivery(db, event) -> DomainEventDelivery:
    return db.scalars(select(DomainEventDelivery).where(DomainEventDelivery.event_id == event.id)).one()


def _later(minutes: float = 1) -> datetime:
    return datetime.now(UTC) + timedelta(minutes=minutes)


# ── Schreiben ────────────────────────────────────────────────────────────────────────────────


def test_unknown_type_and_foreign_payload_keys_are_refused(db, org, registered):
    tenant, _ = org
    with tenant_scope(db, tenant.id):
        with pytest.raises(ValueError, match="Unbekannter"):
            emit(db, event_type="test_probe.unknown", tenant_id=tenant.id, resource_id=1)
        with pytest.raises(ValueError, match="nicht erlaubte"):
            emit(db, event_type=PROBE, tenant_id=tenant.id, resource_id=1, payload={"email": "x@example.test"})
        with pytest.raises(ValueError, match="Text, Zahl"):
            emit(db, event_type=PROBE, tenant_id=tenant.id, resource_id=1, payload={"state": {"nested": 1}})
        with pytest.raises(ValueError, match="zu lang"):
            emit(db, event_type=PROBE, tenant_id=tenant.id, resource_id=1, payload={"state": "x" * 201})


def test_emit_for_another_tenant_than_the_bound_one_is_refused(db, org, registered):
    tenant, _ = org
    other = make_tenant(db, "Andere Organisation")
    with tenant_scope(db, tenant.id):
        with pytest.raises(ValueError, match="anderen Mandanten"):
            emit(db, event_type=PROBE, tenant_id=other.id, resource_id=1)


@pytest.mark.serial
def test_event_and_delivery_share_the_transaction_of_the_change(real_db, registered):
    db = real_db
    tenant, _ = _real_org(db)
    event = _emit(db, tenant.id, payload={"state": "open", "count": 2}, resource_revision=3)
    assert event.event_version == 1 and event.resource_type == "test_probe" and event.resource_revision == 3
    assert _delivery(db, event).status == "pending"
    event_id = event.id
    db.rollback()  # Fachänderung verworfen -> Ereignis und Zustellung ebenfalls
    assert db.get(DomainEvent, event_id) is None
    assert db.scalar(select(DomainEventDelivery).where(DomainEventDelivery.event_id == event_id)) is None


def test_event_without_consumer_is_written_without_delivery(db, org, monkeypatch):
    tenant, _ = org
    monkeypatch.setitem(catalog.EVENT_TYPES, PROBE, catalog.EventType(PROBE, "test_probe"))
    event = _emit(db, tenant.id)
    assert db.scalar(select(DomainEventDelivery).where(DomainEventDelivery.event_id == event.id)) is None


@pytest.mark.serial
def test_events_are_immutable(real_db, registered):
    db = real_db
    tenant, _ = _real_org(db)
    event = _emit(db, tenant.id)
    db.commit()
    with pytest.raises(Exception, match="unveränderlich"):
        db.execute(text("UPDATE domain_event SET resource_id = '2' WHERE id = :e"), {"e": event.id})
        db.flush()
    db.rollback()


# ── Verarbeiten ──────────────────────────────────────────────────────────────────────────────


def test_dispatch_runs_the_consumer_once_in_the_tenant_scope(db, org, registered, calls):
    tenant, _ = org
    event = _emit(db, tenant.id)
    db.commit()
    counts = dispatch.run(db, now=_later())
    assert counts.get("done") == 1
    assert calls == [{"event": event.public_id, "key": idempotency_key(event, "test.probe"), "tenant": tenant.id}]
    delivery = _delivery(db, event)
    assert delivery.status == "done" and delivery.done_at is not None and delivery.lease_id is None
    assert dispatch.run(db, now=_later(2)).get("done") is None  # erledigt bleibt erledigt
    assert len(calls) == 1


@pytest.mark.serial
def test_handler_effect_and_done_mark_are_atomic_and_failure_retries(real_db, monkeypatch):
    db = real_db
    tenant, user = _real_org(db)
    monkeypatch.setitem(catalog.EVENT_TYPES, PROBE, catalog.EventType(PROBE, "test_probe"))
    attempts = []

    def flaky(db, event, key):
        attempts.append(key)
        db.add(Notification(tenant_id=event.tenant_id, recipient_id=user.id, kind="todo.new", group_key="todo"))
        db.flush()
        if len(attempts) == 1:
            raise RuntimeError("vorübergehend")

    monkeypatch.setitem(consumers.CONSUMERS, "test.flaky", consumers.Consumer("test.flaky", frozenset({PROBE}), flaky))
    event = _emit(db, tenant.id)
    db.commit()
    before = db.scalar(select(func.count()).select_from(Notification).where(Notification.tenant_id == tenant.id))
    first = _later()
    assert dispatch.run(db, now=first).get("retry") == 1
    delivery = _delivery(db, event)
    db.refresh(delivery)
    assert delivery.status == "pending" and delivery.attempts == 1 and delivery.last_error == "RuntimeError"
    assert delivery.next_attempt_at == first + timedelta(minutes=dispatch.RETRY_MINUTES[0])
    after_fail = db.scalar(select(func.count()).select_from(Notification).where(Notification.tenant_id == tenant.id))
    assert after_fail == before  # Wirkung des gescheiterten Laufs ist zurückgerollt
    assert dispatch.run(db, now=first + timedelta(seconds=30)).get("done") is None  # noch nicht fällig
    assert dispatch.run(db, now=first + timedelta(minutes=2)).get("done") == 1
    after_ok = db.scalar(select(func.count()).select_from(Notification).where(Notification.tenant_id == tenant.id))
    assert after_ok == before + 1
    assert attempts[0] == attempts[1]  # stabiler Idempotenzschlüssel über Wiederholungen


@pytest.mark.serial
def test_after_max_attempts_the_delivery_is_failed(real_db, monkeypatch):
    db = real_db
    tenant, _ = _real_org(db)
    monkeypatch.setitem(catalog.EVENT_TYPES, PROBE, catalog.EventType(PROBE, "test_probe"))

    def broken(db, event, key):
        raise RuntimeError("kaputt")

    monkeypatch.setitem(consumers.CONSUMERS, "test.broken", consumers.Consumer("test.broken", frozenset({PROBE}), broken))
    event = _emit(db, tenant.id)
    db.commit()
    now = _later()
    for _ in range(dispatch.MAX_ATTEMPTS):
        dispatch.run(db, now=now)
        now += timedelta(hours=3)
    delivery = _delivery(db, event)
    db.refresh(delivery)
    assert delivery.status == "failed" and delivery.attempts == dispatch.MAX_ATTEMPTS
    assert dispatch.run(db, now=now).get("failed") is None


def test_expired_lease_is_reclaimed_and_the_old_claim_is_fenced(db, org, registered, calls):
    tenant, _ = org
    event = _emit(db, tenant.id)
    db.commit()
    now = _later()
    stale = dispatch.claim(db, now=now)  # Lauf «stirbt» nach dem Beanspruchen
    assert len(stale) == 1
    assert dispatch.claim(db, now=now + timedelta(minutes=1)) == []  # Lease hält
    fresh = dispatch.claim(db, now=now + dispatch.LEASE + timedelta(seconds=1))
    assert len(fresh) == 1 and fresh[0].token != stale[0].token and fresh[0].attempts == 2
    assert dispatch._execute(db, stale[0], now) == "stale"  # alter Lauf ändert nichts mehr
    assert calls == []
    assert dispatch._execute(db, fresh[0], now) == "done"
    assert len(calls) == 1
    assert _delivery(db, event).status == "done"


def test_crashing_delivery_ends_failed_instead_of_looping(db, org, registered):
    tenant, _ = org
    event = _emit(db, tenant.id)
    db.commit()
    now = _later()
    for _ in range(dispatch.MAX_ATTEMPTS):
        assert len(dispatch.claim(db, now=now)) == 1
        now += dispatch.LEASE + timedelta(seconds=1)
    assert dispatch.claim(db, now=now) == []
    delivery = _delivery(db, event)
    db.refresh(delivery)
    assert delivery.status == "failed" and delivery.last_error == "lease_expired"


def test_removed_consumer_is_visible_as_failed(db, org, registered, monkeypatch):
    tenant, _ = org
    event = _emit(db, tenant.id)
    db.commit()
    monkeypatch.delitem(consumers.CONSUMERS, "test.probe")
    assert dispatch.run(db, now=_later()).get("failed") == 1
    delivery = _delivery(db, event)
    assert delivery.status == "failed" and delivery.last_error == "consumer_unknown"


def test_fair_quota_per_tenant(db, org, registered, monkeypatch):
    tenant, _ = org
    other = make_tenant(db, "Zweite Organisation")
    monkeypatch.setattr(dispatch, "PER_TENANT", 2)
    for i in range(4):
        _emit(db, tenant.id, resource_id=i)
    _emit(db, other.id)
    db.commit()
    claims = dispatch.claim(db, now=_later())
    by_tenant = {}
    for item in claims:
        by_tenant[item.tenant_id] = by_tenant.get(item.tenant_id, 0) + 1
    assert by_tenant == {tenant.id: 2, other.id: 1}


def test_purge_keeps_open_and_recent_events(db, org, registered):
    tenant, _ = org
    done_event = _emit(db, tenant.id, resource_id="done")
    open_event = _emit(db, tenant.id, resource_id="open")
    done_id, open_id = done_event.id, open_event.id
    db.commit()
    now = _later()
    for item in dispatch.claim(db, now=now):
        if item.event_id == done_id:
            dispatch._execute(db, item, now)
        else:
            dispatch._record_failure(db, item, RuntimeError("x"), now)
    assert dispatch.purge(db, now=now + timedelta(days=30)) == 0
    assert dispatch.purge(db, now=now + dispatch.RETENTION + timedelta(days=1)) == 1
    db.expunge_all()
    assert db.get(DomainEvent, open_id) is not None  # offene Zustellung schützt ihr Ereignis
    assert db.get(DomainEvent, done_id) is None


def test_catalog_holds_only_the_decided_events():
    """Entscheid E1 a (28.12.2026): nur Anfragen, Auslagen und Lieferantenrechnung zur Freigabe; jeder Typ hat einen
    Empfänger, jeder Empfänger nur bekannte Typen."""
    consumers.ensure_loaded()
    assert all(name.split(".")[0] in {"approval_request", "supplier_invoice", "expense_claim"} for name in catalog.EVENT_TYPES)
    for consumer in consumers.CONSUMERS.values():
        assert consumer.event_types <= set(catalog.EVENT_TYPES)
    for name in catalog.EVENT_TYPES:
        assert consumers.consumers_for(name), name
