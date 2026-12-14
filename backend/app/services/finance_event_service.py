"""Buchungen und Termine (1.16): Termin-Auswahl, Termin-Hinweis an Buchungen, Abrechnung je Termin.

Sichtregel für Termine an einer Stelle (``visible_events``): Termine des eigenen Mandanten, nur mit
``meetings.read`` und nur bis zur Stufe, die die Person sieht (``event_visibility.EventReadScope``).
Sobald K6 eine eigene Sichtregel für Termine bringt, wird sie hier eingesetzt; Auswahl, Hinweis an
der Buchung und Abrechnung folgen dann automatisch.

Zukunft (Projekt-Konzept 2026-12-11): Die Abrechnung rechnet über eine Menge von Terminen
(``settlement_for_events``). Eine Projekt-Abrechnung ist dieselbe Rechnung über die Termine des
Projekts - ohne Umbau der Buchungen, die nur ``event_id`` tragen.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import false, func, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models.entities import Event, FinanceAccount, FinanceTransaction
from app.services import public_id_service
from app.services.event_visibility import event_read_scope

# Höchstens so viele Treffer liefert die Termin-Auswahl je Suche
EVENT_OPTION_LIMIT = 30


def visible_events(user: CurrentUser):
    """SQL-Bedingung: Termin darf in der Buchung gezeigt bzw. gewählt werden."""
    if not user.can(P.MEETINGS_READ):
        return false()
    # Eine Regel für Termine (K6, event_visibility.EventReadScope): Mandant und Stufe
    return event_read_scope(user).clause()


def visible_event(db: Session, user: CurrentUser, public_id: uuid.UUID) -> Event | None:
    """Termin per public_id, nur wenn sichtbar; sonst None (Route: 404 wie unbekannt)."""
    return db.scalar(select(Event).where(Event.public_id == public_id, visible_events(user)))


def resolve_event_for_booking(
    db: Session, user: CurrentUser, public_id: uuid.UUID | None, *, current_id: int | None = None
) -> tuple[bool, int | None]:
    """Termin aus dem Body einer Buchung auflösen: (gefunden, interne ID). ``None`` = ohne Termin.
    Der bisherige Termin bleibt wählbar, auch wenn die Person ihn nicht (mehr) sieht - sonst
    liesse sich eine Buchung mit fremdem Termin nicht mehr speichern."""
    if public_id is None:
        return True, None
    if current_id is not None and public_id_service.resolve_public_id(db, Event, current_id) == public_id:
        return True, current_id
    event = visible_event(db, user, public_id)
    return (event is not None, event.id if event is not None else None)


@dataclass(frozen=True)
class EventLabel:
    public_id: uuid.UUID
    title: str
    event_date: date
    event_end_date: date | None
    is_cancelled: bool


def event_options(db: Session, user: CurrentUser, query: str | None, *, limit: int = EVENT_OPTION_LIMIT) -> list[EventLabel]:
    """Termin-Auswahl: sichtbare Termine, mit Suchbegriff im Titel; zuerst die nächsten bzw.
    jüngsten (nach Abstand zu heute), damit das laufende Lager oben steht."""
    from app.services.event_service import swiss_today

    statement = select(Event).where(Event.tenant_id == user.current_tenant_id, visible_events(user))
    text = (query or "").strip()
    if text:
        escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        statement = statement.where(Event.title.ilike(f"%{escaped}%", escape="\\"))
    today = swiss_today()
    distance = func.abs(Event.event_date - today)
    rows = db.scalars(statement.order_by(distance.asc(), Event.event_date.desc(), Event.id.desc()).limit(limit)).all()
    return [_label(event) for event in rows]


def _label(event: Event) -> EventLabel:
    return EventLabel(
        public_id=event.public_id, title=event.title, event_date=event.event_date,
        event_end_date=event.event_end_date, is_cancelled=bool(event.is_cancelled),
    )


def event_labels(db: Session, user: CurrentUser, internal_ids: set[int]) -> dict[int, EventLabel]:
    """Titel/Datum der sichtbaren Termine (gesammelt, eine Abfrage)."""
    if not internal_ids:
        return {}
    rows = db.scalars(select(Event).where(Event.id.in_(internal_ids), visible_events(user))).all()
    return {event.id: _label(event) for event in rows}


def label_transactions(db: Session, user: CurrentUser, items: list) -> list:
    """Termin-Titel und -Datum an Buchungen (``FinanceTransactionRead``) ergänzen - nur für Termine,
    die die Person sieht. Unsichtbare behalten nur die ID (Oberfläche: «Termin nicht sichtbar»)."""
    public_ids = {item.event_id for item in items if item.event_id is not None}
    if not public_ids:
        return items
    rows = db.scalars(select(Event).where(Event.public_id.in_(public_ids), visible_events(user))).all()
    labels = {event.public_id: _label(event) for event in rows}
    result = []
    for item in items:
        label = labels.get(item.event_id) if item.event_id is not None else None
        if label is None:
            result.append(item)
            continue
        result.append(item.model_copy(update={"event_title": label.title, "event_date": label.event_date}))
    return result


@dataclass
class AccountTotals:
    account: FinanceAccount
    income: Decimal
    expenses: Decimal
    transaction_ids: list[int]


def settlement_for_events(db: Session, tenant_id: int, event_ids: list[int]) -> list[AccountTotals]:
    """Einnahmen/Ausgaben je Konto über die Buchungen der Termine, Konten nach Name. Mandant über
    das Konto gebunden (die Buchung hat keine eigene tenant_id)."""
    if not event_ids:
        return []
    rows = db.execute(
        select(FinanceTransaction.id, FinanceTransaction.amount, FinanceAccount)
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .where(FinanceAccount.tenant_id == tenant_id, FinanceTransaction.event_id.in_(event_ids))
        .order_by(FinanceAccount.name.asc(), FinanceAccount.id.asc(), FinanceTransaction.transaction_date.asc(), FinanceTransaction.id.asc())
    ).all()
    totals: dict[int, AccountTotals] = {}
    for tx_id, amount, account in rows:
        entry = totals.setdefault(account.id, AccountTotals(account=account, income=Decimal(0), expenses=Decimal(0), transaction_ids=[]))
        value = Decimal(amount)
        if value > 0:
            entry.income += value
        else:
            entry.expenses += value
        entry.transaction_ids.append(tx_id)
    return list(totals.values())
