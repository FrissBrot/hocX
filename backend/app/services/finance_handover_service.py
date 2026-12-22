"""Kassenübergabe-Assistent / Kassenprüfung (Paket 6, hocX 1.18).

Beim Wechsel des Kassiers (oder zur Prüfung durch den Revisor) hält dieser Dienst den **Stand je
Geldkonto zum Stichtag** fest und lässt ihn von **beiden Seiten** (übergebend/übernehmend) bestätigen.

Der Saldo je Geldkonto wird **unabhängig** aus den einfachen Buchungen (``finance_transaction``,
Rappen-Ganzzahlen) gerechnet: Summe ``round(amount * 100)`` über alle Buchungen des Kontos mit
``transaction_date <= Stichtag`` (inklusive Stornos). Das ist dieselbe Grösse, die
``ledger_service.verify`` als Geldkonto-Saldo prüft, und gilt für **beide** Buchmethoden (Kassenbuch
UND doppisches Buch: eine Journal-Geldzeile erzeugt ebenfalls eine einfache Buchung). Der Snapshot
wird bei der Anlage berechnet und in ``cash_handover_line`` **eingefroren**; nach der Bestätigung ist
die ganze Übergabe unveränderlich (Trigger ``hocx_cash_handover_frozen_guard``), damit der bestätigte
Stand nicht nachträglich driftet.

Fälschungssicher: den bestätigenden Akteur (``*_confirmed_by``) setzt die Route aus der angemeldeten
Sitzung (``actor_user_id``), nie der Client; die Bestätigung verlangt zusätzlich eine frische starke
Anmeldung (Step-up, Route ``finance.handover_confirm``).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.documents.locking import lock_row
from app.models.entities import (
    CashHandover,
    CashHandoverLine,
    FinanceAccount,
    FinanceTransaction,
    Participant,
)
from app.services import finance_book_service, public_id_service

NAME_MAX = 200
NOTE_MAX = 2000
VALID_SIDES = ("outgoing", "incoming")


class HandoverError(ValueError):
    """Erwartete, kuratierte Ablehnung (Route: 404/409/422 mit ``code``, Oberfläche übersetzt
    ``finances.handover.errors.<code>``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class AccountBalance:
    account_id: int
    public_id: uuid.UUID
    name: str
    currency: str
    balance_rappen: int


# ── Unabhängige Saldo-Berechnung je Geldkonto ───────────────────────────────────

def money_account_balances(db: Session, book_id: int, as_of: date) -> dict[int, int]:
    """Saldo je Geldkonto (``finance_account.id`` → Rappen) zum Stichtag, gerechnet aus den einfachen
    Buchungen des Buchs (Summe ``round(amount*100)`` mit ``transaction_date <= as_of``, inkl. Stornos).
    ``book_id`` ist an ``finance_transaction`` denormalisiert (Trigger HX003), darum reicht der Filter
    je Buch; das Ergebnis ist dieselbe Grösse wie der Geldkonto-Saldo in ``ledger_service.verify``."""
    rows = db.execute(
        select(
            FinanceTransaction.account_id,
            func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0),
        )
        .where(FinanceTransaction.book_id == book_id, FinanceTransaction.transaction_date <= as_of)
        .group_by(FinanceTransaction.account_id)
    ).all()
    return {int(account_id): int(total) for account_id, total in rows}


def _accounts(db: Session, book_id: int) -> list[FinanceAccount]:
    return list(
        db.scalars(
            select(FinanceAccount).where(FinanceAccount.book_id == book_id).order_by(FinanceAccount.name, FinanceAccount.id)
        )
    )


def account_snapshot(db: Session, book_id: int, as_of: date) -> list[AccountBalance]:
    """Alle Geldkonten des Buchs mit ihrem Saldo zum Stichtag (auch Konten ohne Bewegung mit 0)."""
    balances = money_account_balances(db, book_id, as_of)
    return [
        AccountBalance(acc.id, acc.public_id, acc.name, acc.currency_label or "CHF", balances.get(acc.id, 0))
        for acc in _accounts(db, book_id)
    ]


# ── Hilfen ───────────────────────────────────────────────────────────────────────

def _clean_note(note: str | None) -> str | None:
    if note is None:
        return None
    cleaned = note.strip()
    if not cleaned:
        return None
    if len(cleaned) > NOTE_MAX:
        raise HandoverError("Die Bemerkung ist zu lang.", code="note_too_long")
    return cleaned


def _resolve_person(db: Session, tenant_id: int, public_id: uuid.UUID | None) -> Participant | None:
    if public_id is None:
        return None
    person = public_id_service.get_by_public_id(db, Participant, public_id, tenant_id=tenant_id)
    if person is None:
        raise HandoverError("Person nicht gefunden", code="person_not_found")
    return person


def _party_name(person: Participant | None, free_name: str | None) -> str | None:
    """Eingefrorener Anzeigename: Name der Person, sonst der freie Text (bleibt, wenn die Person später
    gelöscht wird)."""
    if person is not None:
        return (person.name or "").strip()[:NAME_MAX] or None
    if free_name is None:
        return None
    cleaned = free_name.strip()
    return cleaned[:NAME_MAX] or None


def _write_lines(db: Session, handover: CashHandover) -> None:
    for bal in account_snapshot(db, handover.book_id, handover.as_of_date):
        db.add(
            CashHandoverLine(
                tenant_id=handover.tenant_id,
                book_id=handover.book_id,
                handover_id=handover.id,
                finance_account_id=bal.account_id,
                balance_rappen=bal.balance_rappen,
                account_name=bal.name,
                currency=bal.currency,
            )
        )


# ── Verwaltung ─────────────────────────────────────────────────────────────────

def create_handover(
    db: Session,
    tenant_id: int,
    *,
    actor_user_id: int,
    book_public_id: uuid.UUID | None,
    as_of: date,
    outgoing_person_id: uuid.UUID | None,
    incoming_person_id: uuid.UUID | None,
    outgoing_name: str | None,
    incoming_name: str | None,
    note: str | None,
) -> CashHandover:
    """Übergabe anlegen und den Snapshot je Geldkonto zum Stichtag einfrieren (Status offen)."""
    try:
        book = finance_book_service.resolve_book(db, tenant_id, book_public_id)
    except finance_book_service.BookError as exc:
        raise HandoverError("Buch nicht gefunden.", code="book_not_found") from exc
    if book is None:
        raise HandoverError("Es gibt noch kein Finanzbuch.", code="book_missing")

    out_person = _resolve_person(db, tenant_id, outgoing_person_id)
    in_person = _resolve_person(db, tenant_id, incoming_person_id)
    handover = CashHandover(
        tenant_id=tenant_id,
        book_id=book.id,
        as_of_date=as_of,
        status="open",
        outgoing_person_id=out_person.id if out_person else None,
        incoming_person_id=in_person.id if in_person else None,
        outgoing_name=_party_name(out_person, outgoing_name),
        incoming_name=_party_name(in_person, incoming_name),
        note=_clean_note(note),
        created_by=actor_user_id,
        updated_by=actor_user_id,
    )
    db.add(handover)
    db.flush()
    _write_lines(db, handover)
    db.flush()
    return handover


def refresh_snapshot(db: Session, handover: CashHandover, *, actor_user_id: int) -> CashHandover:
    """Snapshot einer noch offenen Übergabe neu berechnen (z. B. nach einer rückdatierten Buchung).
    Setzt beide Bestätigungen zurück, damit niemand veraltete Zahlen bestätigt."""
    handover = lock_row(db, handover)  # Wettlauf mit Bestätigen/Abbrechen: frischen Stand prüfen
    if handover.status != "open":
        raise HandoverError("Nur eine offene Übergabe lässt sich neu berechnen.", code="not_open")
    db.execute(delete(CashHandoverLine).where(CashHandoverLine.handover_id == handover.id))
    handover.outgoing_confirmed_at = None
    handover.outgoing_confirmed_by = None
    handover.incoming_confirmed_at = None
    handover.incoming_confirmed_by = None
    handover.confirmed_at = None
    handover.updated_by = actor_user_id
    db.flush()
    _write_lines(db, handover)
    db.flush()
    return handover


def update_note(db: Session, handover: CashHandover, *, note: str | None, actor_user_id: int) -> CashHandover:
    handover = lock_row(db, handover)
    if handover.status != "open":
        raise HandoverError("Diese Übergabe ist nicht mehr offen.", code="not_open")
    handover.note = _clean_note(note)
    handover.updated_by = actor_user_id
    db.flush()
    return handover


def confirm(
    db: Session, handover: CashHandover, *, side: str, actor_user_id: int, now: datetime | None = None
) -> CashHandover:
    """Eine Seite bestätigen; den Akteur setzt der Aufrufer aus der Sitzung (nie der Client). Sobald
    beide Seiten bestätigt sind, wird die Übergabe eingefroren (Status 'confirmed')."""
    if side not in VALID_SIDES:
        raise HandoverError("Unbekannte Seite.", code="side_invalid")
    handover = lock_row(db, handover)
    if handover.status != "open":
        raise HandoverError("Diese Übergabe ist nicht mehr offen.", code="not_open")
    moment = now or datetime.now(timezone.utc)
    if side == "outgoing":
        if handover.outgoing_confirmed_at is not None:
            raise HandoverError("Diese Seite ist bereits bestätigt.", code="already_confirmed")
        handover.outgoing_confirmed_at = moment
        handover.outgoing_confirmed_by = actor_user_id
    else:
        if handover.incoming_confirmed_at is not None:
            raise HandoverError("Diese Seite ist bereits bestätigt.", code="already_confirmed")
        handover.incoming_confirmed_at = moment
        handover.incoming_confirmed_by = actor_user_id
    if handover.outgoing_confirmed_at is not None and handover.incoming_confirmed_at is not None:
        handover.status = "confirmed"
        handover.confirmed_at = moment
    handover.updated_by = actor_user_id
    db.flush()
    return handover


def cancel(db: Session, handover: CashHandover, *, actor_user_id: int) -> CashHandover:
    handover = lock_row(db, handover)
    if handover.status != "open":
        raise HandoverError("Diese Übergabe ist nicht mehr offen.", code="not_open")
    handover.status = "cancelled"
    handover.updated_by = actor_user_id
    db.flush()
    return handover


# ── Lesen ──────────────────────────────────────────────────────────────────────

def list_handovers(db: Session, tenant_id: int, book_id: int) -> list[CashHandover]:
    if book_id == 0:
        return []
    return list(
        db.scalars(
            select(CashHandover)
            .where(CashHandover.tenant_id == tenant_id, CashHandover.book_id == book_id)
            .order_by(CashHandover.as_of_date.desc(), CashHandover.id.desc())
        )
    )


def get_handover(db: Session, tenant_id: int, public_id: uuid.UUID) -> CashHandover | None:
    return public_id_service.get_by_public_id(db, CashHandover, public_id, tenant_id=tenant_id)


def account_counts(db: Session, handover_ids: list[int]) -> dict[int, int]:
    """Anzahl Snapshot-Zeilen je Übergabe (``cash_handover.id`` → Anzahl) in einem Zug, für die Liste."""
    if not handover_ids:
        return {}
    rows = db.execute(
        select(CashHandoverLine.handover_id, func.count())
        .where(CashHandoverLine.handover_id.in_(handover_ids))
        .group_by(CashHandoverLine.handover_id)
    ).all()
    return {int(hid): int(count) for hid, count in rows}


def lines(db: Session, handover: CashHandover) -> list[CashHandoverLine]:
    return list(
        db.scalars(
            select(CashHandoverLine)
            .where(CashHandoverLine.handover_id == handover.id)
            .order_by(CashHandoverLine.account_name, CashHandoverLine.id)
        )
    )


def person_name(db: Session, tenant_id: int, person_id: int | None) -> str | None:
    """Aktueller Name eines bestätigenden Akteurs (für die Anzeige); None, wenn unbekannt."""
    if person_id is None:
        return None
    person = db.scalar(select(Participant).where(Participant.id == person_id, Participant.tenant_id == tenant_id))
    return (person.name or "").strip() or None if person is not None else None
