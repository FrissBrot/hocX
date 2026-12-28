"""Loop domain_event_dispatch (job-worker, 1.20 K12 FU1): Zustellungen der Ereignis-Outbox verarbeiten.

Ablauf je Tick (Bau-Prüfung ``fundament-BAU-PRUEFUNG.md`` §2.3):

1. **Beanspruchen** in einer kurzen Transaktion (Systemkontext des Loops): fällige, nicht verliehene Zeilen mit
   ``FOR UPDATE SKIP LOCKED``, höchstens ``PER_TENANT`` je Mandant (faire Quote) und ``BATCH`` insgesamt. Jede Zeile
   bekommt einen Lease (``locked_until``), ein neues ``lease_id`` und einen Versuch mehr. Commit.
2. **Ausführen** je Zeile in eigener Transaktion im Mandantenkontext des Ereignisses: Handler aufrufen und die Zeile
   im selben Commit auf ``done`` setzen - nur, solange das ``lease_id`` noch stimmt (Fencing: ein nach Lease-
   Ablauf neu beanspruchter Lauf gewinnt, der alte ändert nichts mehr).
3. **Fehler:** Rollback, Fehlerprotokoll, neuer Versuch nach ``RETRY_MINUTES``; nach ``MAX_ATTEMPTS`` ``failed``.
   Ein Absturz mitten im Lauf heilt sich über den abgelaufenen Lease; wer dabei schon alle Versuche verbraucht hat,
   endet als ``failed`` (``lease_expired``) statt endlos neu zu starten.
4. **Aufräumen:** Ereignisse ohne offene Zustellung nach ``RETENTION`` löschen, mit fehlgeschlagener nach
   ``FAILED_RETENTION`` (Zustellzeilen per CASCADE). Offene (``pending``) bleiben immer.
"""
from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.error_log import record_system_error
from app.core.tenant_scope import tenant_scope
from app.events import idempotency_key
from app.events import consumers as consumer_registry
from app.models import DomainEvent, DomainEventDelivery

_logger = logging.getLogger(__name__)

BATCH = 100
PER_TENANT = 20
LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 5
RETRY_MINUTES = (1, 5, 30, 120)
RETENTION = timedelta(days=90)
FAILED_RETENTION = timedelta(days=180)
PURGE_BATCH = 5000


@dataclass(frozen=True)
class Claim:
    delivery_id: int
    tenant_id: int
    event_id: int
    consumer: str
    token: uuid.UUID
    attempts: int


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _available(now: datetime):
    D = DomainEventDelivery
    return and_(D.status == "pending", D.next_attempt_at <= now, or_(D.locked_until.is_(None), D.locked_until < now))


def claim(db: Session, *, now: datetime | None = None) -> list[Claim]:
    """Beansprucht fällige Zustellungen (commit). Verbrauchte Zeilen mit abgelaufenem Lease enden als ``failed``."""
    now = now or _now()
    D = DomainEventDelivery
    ranked = (
        select(D.id, func.row_number().over(partition_by=D.tenant_id, order_by=(D.next_attempt_at, D.id)).label("rn"))
        .where(_available(now))
        .subquery()
    )
    rows = list(db.scalars(
        select(D)
        .where(D.id.in_(select(ranked.c.id).where(ranked.c.rn <= PER_TENANT)), _available(now))
        .order_by(D.next_attempt_at, D.id)
        .limit(BATCH)
        .with_for_update(skip_locked=True)
    ).all())
    claims: list[Claim] = []
    for row in rows:
        if row.attempts >= MAX_ATTEMPTS:
            # Lief schon MAX_ATTEMPTS-mal an und kam nie zurück (Absturz während des Laufs): nicht endlos neu starten
            row.status = "failed"
            row.last_error = "lease_expired"
            row.locked_until = None
            row.lease_id = None
            continue
        row.attempts += 1
        row.locked_until = now + LEASE
        row.lease_id = uuid.uuid4()
        claims.append(Claim(row.id, row.tenant_id, row.event_id, row.consumer, row.lease_id, row.attempts))
    db.commit()
    return claims


def _fenced(db: Session, item: Claim) -> DomainEventDelivery | None:
    D = DomainEventDelivery
    return db.scalars(
        select(D).where(D.id == item.delivery_id, D.lease_id == item.token, D.status == "pending").with_for_update()
    ).first()


def _execute(db: Session, item: Claim, now: datetime) -> str:
    with tenant_scope(db, item.tenant_id):
        delivery = _fenced(db, item)
        if delivery is None:
            db.commit()  # nichts geändert; schliesst nur die Transaktion
            return "stale"
        event = db.get(DomainEvent, item.event_id)
        consumer = consumer_registry.get(item.consumer)
        if consumer is None or event is None or event.event_type not in consumer.event_types:
            # Empfänger aus dem Code entfernt bzw. umgestellt: sichtbar als failed statt still verworfen
            delivery.status = "failed"
            delivery.last_error = "consumer_unknown"
            delivery.locked_until = None
            delivery.lease_id = None
            db.commit()
            return "failed"
        consumer.handler(db, event, idempotency_key(event, consumer.name))
        delivery.status = "done"
        delivery.done_at = now
        delivery.locked_until = None
        delivery.lease_id = None
        delivery.last_error = None
        db.commit()
        return "done"


def _record_failure(db: Session, item: Claim, exc: Exception, now: datetime) -> str:
    final = item.attempts >= MAX_ATTEMPTS
    values = {"locked_until": None, "lease_id": None, "last_error": type(exc).__name__[:500]}
    if final:
        values["status"] = "failed"
    else:
        values["next_attempt_at"] = now + timedelta(minutes=RETRY_MINUTES[min(item.attempts, len(RETRY_MINUTES)) - 1])
    D = DomainEventDelivery
    with tenant_scope(db, item.tenant_id):
        db.execute(update(D).where(D.id == item.delivery_id, D.lease_id == item.token).values(**values))
        db.commit()
    return "failed" if final else "retry"


def purge(db: Session, *, now: datetime | None = None) -> int:
    """Löscht verarbeitete Ereignisse nach den Aufbewahrungsfristen (commit). Offene Zustellungen schützen ihr Ereignis."""
    now = now or _now()
    E, D = DomainEvent, DomainEventDelivery
    blocking_done = exists().where(D.event_id == E.id, D.status.in_(("pending", "failed")))
    blocking_failed = exists().where(D.event_id == E.id, D.status == "pending")
    ids = select(E.id).where(
        or_(and_(E.occurred_at < now - RETENTION, ~blocking_done), and_(E.occurred_at < now - FAILED_RETENTION, ~blocking_failed))
    ).limit(PURGE_BATCH)
    deleted = db.execute(delete(E).where(E.id.in_(ids))).rowcount or 0
    db.commit()
    return int(deleted)


def run(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Ein Tick des Loops (läuft im Systemkontext ``job:domain_event_dispatch``)."""
    now = now or _now()
    counts: dict[str, int] = defaultdict(int)
    for item in claim(db, now=now):
        try:
            counts[_execute(db, item, now)] += 1
        except Exception as exc:  # Fehler im Empfänger: diese Zustellung später erneut, der Rest läuft weiter
            db.rollback()
            _logger.exception("Ereignis-Empfänger %s fehlgeschlagen", item.consumer)
            record_system_error(db, exc=exc, tenant_id=item.tenant_id)
            try:
                counts[_record_failure(db, item, exc, now)] += 1
            except Exception as inner:  # noqa: BLE001 - DB weg: der Lease läuft ab, der nächste Tick versucht es erneut
                db.rollback()
                _logger.exception("Fehlversuch für Zustellung %s nicht gezählt", item.delivery_id)
                record_system_error(db, exc=inner, tenant_id=item.tenant_id)
            counts["error"] += 1
    try:
        counts["purged"] = purge(db, now=now)
    except Exception as exc:
        db.rollback()
        _logger.exception("Aufräumen der Ereignis-Outbox fehlgeschlagen")
        record_system_error(db, exc=exc)
        counts["error"] += 1
    return dict(counts)
