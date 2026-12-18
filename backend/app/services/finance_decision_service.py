"""Finanzbeschluss → Budget → Ausgaben (hocX 1.18, Finanz-Grossausbau Paket 2).

Ein **Finanzbeschluss** (``finance_decision``) gehört zu genau einem Protokoll-Element (Element-Typ
``finance_decision``) und **schafft ein Budget**: er budgetiert ein Ertrags-/Aufwandkonto oder eine
-Gruppe im Buch und Geschäftsjahr mit einem Betrag in Rappen. Beim Speichern legt dieser Dienst die
Budgetzeile mit Rückverweis ``decision_id`` an bzw. gleicht sie ab (``budget_service.set_decision_line``);
die Budget-/Berichtsansicht zeigt dann das Ist gegen den beschlossenen Betrag.

Lebenszyklus: solange das Protokoll offen ist, ist der Beschluss ein Entwurf (``draft``) und
änderbar. Mit dem Abschluss des Protokolls friert ``freeze_for_protocol`` den Beschluss ein
(``decided`` + ``decided_at``), wie andere Protokoll-Blöcke; danach ist er unveränderlich.

Qualitätsregel Finanzen: Beträge nur als Ganzzahl in Rappen; keine Personendaten in den Aggregaten.
Das Ist rechnet ``budget_service`` unabhängig aus den Hauptbuch-Zeilen des Kontos, nie aus dem
Beschluss-Tag an der Buchung. Mandanten- und Buch-Isolation über RLS und die Guards der Migration 1860.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import (
    FinanceBook,
    FinanceDecision,
    FiscalYear,
    LedgerAccount,
    Protocol,
    ProtocolElement,
)
from app.services import budget_math, budget_service, public_id_service


class DecisionError(ValueError):
    """Erwartete, kuratierte Ablehnung (Route: 409/422 mit ``code``; Oberfläche übersetzt
    ``finances.decision.errors.<code>``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


MAX_TITLE = 200
MAX_NOTE = 2000


# ── Auflösung / Validierung ────────────────────────────────────────────────────


def _clean_title(title: str) -> str:
    cleaned = (title or "").strip()
    if not cleaned:
        raise DecisionError("Titel darf nicht leer sein.", code="title_required")
    if len(cleaned) > MAX_TITLE:
        raise DecisionError("Titel ist zu lang.", code="title_too_long")
    return cleaned


def _clean_note(note: str | None) -> str | None:
    cleaned = (note or "").strip() or None
    if cleaned is not None and len(cleaned) > MAX_NOTE:
        raise DecisionError("Notiz ist zu lang.", code="note_too_long")
    return cleaned


def _check_amount(amount_rappen: int) -> int:
    if type(amount_rappen) is not int or isinstance(amount_rappen, bool) or amount_rappen < 0:
        raise DecisionError("Betrag nur als Ganzzahl in Rappen, nicht negativ.", code="invalid_amount")
    return amount_rappen


def _budgetable_account(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID) -> LedgerAccount:
    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.book_id != book_id:
        raise DecisionError("Konto nicht gefunden.", code="account_not_found")
    if account.is_archived:
        raise DecisionError("Konto ist archiviert.", code="account_archived")
    if account.kind not in budget_math.BUDGET_KINDS:
        raise DecisionError("Finanzbeschluss nur auf Ertrags- und Aufwandkonten.", code="account_kind")
    return account


def get_decision(db: Session, tenant_id: int, public_id: uuid.UUID) -> FinanceDecision | None:
    return public_id_service.get_by_public_id(db, FinanceDecision, public_id, tenant_id=tenant_id)


def decision_for_element(db: Session, tenant_id: int, element: ProtocolElement) -> FinanceDecision | None:
    return db.scalar(
        select(FinanceDecision).where(
            FinanceDecision.protocol_element_id == element.id, FinanceDecision.tenant_id == tenant_id
        )
    )


def list_for_protocol(db: Session, tenant_id: int, protocol_id: int) -> list[FinanceDecision]:
    return list(
        db.scalars(
            select(FinanceDecision)
            .join(ProtocolElement, ProtocolElement.id == FinanceDecision.protocol_element_id)
            .where(ProtocolElement.protocol_id == protocol_id, FinanceDecision.tenant_id == tenant_id)
            .order_by(FinanceDecision.id)
        ).all()
    )


# ── Anlegen / Ändern / Löschen ─────────────────────────────────────────────────


def _sync_budget_line(db: Session, decision: FinanceDecision, account: LedgerAccount, *, actor_user_id: int | None) -> None:
    """Budget je Buch/Jahr sicherstellen und die Budgetzeile des Beschlusses abgleichen. Ablehnungen aus
    dem Budget-Dienst (z. B. Konto hat bereits ein manuelles Budget) als ``DecisionError`` weiterreichen,
    damit die Route sie als 409/422 statt als 500 beantwortet."""
    budget = budget_service.ensure_budget(
        db, decision.tenant_id, decision.book_id, decision.fiscal_year_id, actor_user_id=actor_user_id
    )
    try:
        budget_service.set_decision_line(
            db, budget, account, amount_rappen=decision.amount_rappen, decision_id=decision.id,
            note=None, actor_user_id=actor_user_id,
        )
    except budget_service.BudgetError as exc:
        raise DecisionError(str(exc), code=exc.code) from exc


def create_decision(
    db: Session, tenant_id: int, element: ProtocolElement, book: FinanceBook, year: FiscalYear, *,
    account_public_id: uuid.UUID, title: str, amount_rappen: int, note: str | None, actor_user_id: int | None,
) -> FinanceDecision:
    """Finanzbeschluss für ein Protokoll-Element anlegen (genau einer je Element) und das Budget schaffen."""
    if year.book_id != book.id:
        raise DecisionError("Geschäftsjahr gehört zu einem anderen Buch.", code="year_book_mismatch")
    if decision_for_element(db, tenant_id, element) is not None:
        raise DecisionError("Für dieses Element besteht bereits ein Finanzbeschluss.", code="decision_exists")
    account = _budgetable_account(db, tenant_id, book.id, account_public_id)
    decision = FinanceDecision(
        tenant_id=tenant_id, book_id=book.id, fiscal_year_id=year.id, protocol_element_id=element.id,
        ledger_account_id=account.id, title=_clean_title(title), amount_rappen=_check_amount(amount_rappen),
        status="draft", note=_clean_note(note), created_by=actor_user_id, updated_by=actor_user_id,
    )
    db.add(decision)
    db.flush()
    _sync_budget_line(db, decision, account, actor_user_id=actor_user_id)
    return decision


def _ensure_editable(decision: FinanceDecision) -> None:
    if decision.status != "draft":
        # Mit dem Abschluss des Protokolls eingefroren (wie andere Blöcke).
        raise DecisionError("Der Finanzbeschluss ist mit dem Protokoll abgeschlossen.", code="decided_frozen")


def update_decision(
    db: Session, decision: FinanceDecision, *, account_public_id: uuid.UUID | None = None, title: str | None = None,
    amount_rappen: int | None = None, note: str | None = None, note_set: bool = False,
    expected_lock_version: int | None = None, actor_user_id: int | None,
) -> FinanceDecision:
    """Entwurf ändern (Titel, Betrag, Konto, Notiz) und die Budgetzeile abgleichen."""
    _ensure_editable(decision)
    if expected_lock_version is not None and expected_lock_version != decision.lock_version:
        raise DecisionError("Der Finanzbeschluss wurde inzwischen geändert.", code="stale_version")
    account: LedgerAccount | None = None
    if account_public_id is not None:
        account = _budgetable_account(db, decision.tenant_id, decision.book_id, account_public_id)
        if account.id != decision.ledger_account_id:
            # Konto gewechselt: alte Budgetzeile des Beschlusses lösen, neue setzen.
            budget_service.remove_decision_line(db, _budget_id(db, decision), decision.id)
            decision.ledger_account_id = account.id
    if title is not None:
        decision.title = _clean_title(title)
    if amount_rappen is not None:
        decision.amount_rappen = _check_amount(amount_rappen)
    if note_set:
        decision.note = _clean_note(note)
    decision.updated_by = actor_user_id
    decision.lock_version += 1
    db.flush()
    resolved = account or db.get(LedgerAccount, decision.ledger_account_id)
    _sync_budget_line(db, decision, resolved, actor_user_id=actor_user_id)
    return decision


def _budget_id(db: Session, decision: FinanceDecision) -> int:
    budget = budget_service.get_budget(db, decision.book_id, decision.fiscal_year_id)
    return budget.id if budget is not None else 0


def delete_decision(db: Session, decision: FinanceDecision, *, actor_user_id: int | None) -> None:
    """Entwurf löschen und die abgeleitete Budgetzeile entfernen (abgeschlossene bleiben)."""
    _ensure_editable(decision)
    budget = budget_service.get_budget(db, decision.book_id, decision.fiscal_year_id)
    if budget is not None:
        budget_service.remove_decision_line(db, budget.id, decision.id)
    db.delete(decision)
    db.flush()


def freeze_for_protocol(db: Session, protocol: Protocol) -> int:
    """Alle Entwurfs-Beschlüsse dieses Protokolls einfrieren (mit dem Abschluss, wie andere Blöcke).
    Gibt die Anzahl eingefrorener Beschlüsse zurück. Idempotent (bereits ``decided`` bleibt unberührt)."""
    decisions = db.scalars(
        select(FinanceDecision)
        .join(ProtocolElement, ProtocolElement.id == FinanceDecision.protocol_element_id)
        .where(
            ProtocolElement.protocol_id == protocol.id,
            FinanceDecision.tenant_id == protocol.tenant_id,
            FinanceDecision.status == "draft",
        )
    ).all()
    now = datetime.now(timezone.utc)
    for decision in decisions:
        decision.status = "decided"
        decision.decided_at = now
        decision.lock_version += 1
    if decisions:
        db.flush()
    return len(decisions)


# ── Abgleich Budget ↔ Beschluss ↔ Ist ──────────────────────────────────────────


@dataclass
class DecisionComparison:
    decision: FinanceDecision
    account_public_id: uuid.UUID
    account_number: str | None
    account_name: str | None
    account_kind: str
    account_is_group: bool
    currency: str
    fiscal_year_label: str | None
    fiscal_year_closed: bool
    budget_rappen: int
    actual_rappen: int
    remaining_rappen: int
    over_budget: bool
    usage_permille: int | None


def comparison(db: Session, decision: FinanceDecision) -> DecisionComparison:
    """Beschlossener Betrag gegen das Ist des budgetierten Kontos im Geschäftsjahr. Das Ist kommt aus
    ``budget_service.account_actuals`` (unabhängig aus den Hauptbuch-Zeilen), dieselbe Quelle wie die
    Erfolgsrechnung und die Budget-Ansicht - so stimmen Beschluss, Budget und Bericht überein."""
    book = db.get(FinanceBook, decision.book_id)
    year = db.get(FiscalYear, decision.fiscal_year_id)
    account = db.get(LedgerAccount, decision.ledger_account_id)
    actual = int(budget_service.account_actuals(db, book, year).get(account.id, 0))
    budget_rappen = int(decision.amount_rappen)
    return DecisionComparison(
        decision=decision, account_public_id=account.public_id, account_number=account.number,
        account_name=account.name, account_kind=account.kind, account_is_group=account.is_group,
        currency=book.currency, fiscal_year_label=year.label, fiscal_year_closed=year.status == "closed",
        budget_rappen=budget_rappen, actual_rappen=actual,
        remaining_rappen=budget_math.remaining_rappen(budget_rappen, actual),
        over_budget=budget_math.is_over_budget(account.kind, budget_rappen, actual),
        usage_permille=budget_math.usage_permille(budget_rappen, actual),
    )
