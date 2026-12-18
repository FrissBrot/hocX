"""Finanzbeschluss → Budget → Ausgaben (hocX 1.18, Finanz-Grossausbau Paket 2).

Ein **Finanzbeschluss** (``finance_decision``) gehört zu genau einem Protokoll-Element (Element-Typ
``finance_decision``) und **schafft bzw. erhöht ein Budget**: er budgetiert ein Ertrags-/Aufwandkonto
oder eine -Gruppe im Buch und Geschäftsjahr mit einem Betrag in Rappen.

Nachtragskredit (Paket 2b, 1870): Je Konto/Jahr sind **mehrere** Beschlüsse erlaubt; das beschlossene
Budget des Kontos ist die **Summe aller seiner Beschlüsse**. Die eine Budgetzeile je Konto trägt diese
Summe als Projektion - gepflegt vom DB-Trigger ``trg_finance_decision_budget_sync``, nicht von diesem
Dienst (ein Schreibweg, keine doppelte Quelle). Dieser Dienst stellt nur das Budget sicher
(``budget_service.ensure_budget``) und schreibt die ``finance_decision``-Zeilen; die Summenzeile
entsteht/vergeht über den Trigger (auch über das Protokoll-Element oder beim Löschen des Protokolls).
Legt der **erste** Beschluss ein bestehendes **manuelles** Budget desselben Kontos auf
``source = decision`` um, hält ``replaced_manual_budget`` das für die Oberfläche fest (deutlicher
Hinweis, keine stille Datenänderung).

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

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entities import (
    Budget,
    BudgetLine,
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


def _has_manual_budget_line(db: Session, budget: Budget, account_id: int) -> bool:
    """Besteht für dieses Konto bereits eine **manuelle** Budgetzeile (``decision_id IS NULL``)? Dann
    übernimmt der erste Beschluss sie (``source = decision``) und wir vermerken das als Hinweis."""
    return db.scalar(
        select(BudgetLine.id).where(
            BudgetLine.budget_id == budget.id,
            BudgetLine.ledger_account_id == account_id,
            BudgetLine.decision_id.is_(None),
        )
    ) is not None


def create_decision(
    db: Session, tenant_id: int, element: ProtocolElement, book: FinanceBook, year: FiscalYear, *,
    account_public_id: uuid.UUID, title: str, amount_rappen: int, note: str | None, actor_user_id: int | None,
) -> FinanceDecision:
    """Finanzbeschluss für ein Protokoll-Element anlegen (genau einer je Element) und das Budget
    schaffen/erhöhen. Die summierte Budgetzeile pflegt der DB-Trigger; hier nur Budget sicherstellen,
    den Hinweis «manuelles Budget übernommen» festhalten und die Beschluss-Zeile schreiben."""
    if year.book_id != book.id:
        raise DecisionError("Geschäftsjahr gehört zu einem anderen Buch.", code="year_book_mismatch")
    if decision_for_element(db, tenant_id, element) is not None:
        raise DecisionError("Für dieses Element besteht bereits ein Finanzbeschluss.", code="decision_exists")
    account = _budgetable_account(db, tenant_id, book.id, account_public_id)
    budget = budget_service.ensure_budget(db, tenant_id, book.id, year.id, actor_user_id=actor_user_id)
    # Übernimmt dieser Beschluss ein bestehendes manuelles Budget? Vor dem Einfügen prüfen (danach hat
    # der Trigger die Zeile bereits auf ``source = decision`` umgestellt).
    replaced_manual = _has_manual_budget_line(db, budget, account.id)
    decision = FinanceDecision(
        tenant_id=tenant_id, book_id=book.id, fiscal_year_id=year.id, protocol_element_id=element.id,
        ledger_account_id=account.id, title=_clean_title(title), amount_rappen=_check_amount(amount_rappen),
        status="draft", note=_clean_note(note), replaced_manual_budget=replaced_manual,
        created_by=actor_user_id, updated_by=actor_user_id,
    )
    db.add(decision)
    db.flush()  # Trigger trg_finance_decision_budget_sync: Summenzeile anlegen/umstellen.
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
    if account_public_id is not None:
        account = _budgetable_account(db, decision.tenant_id, decision.book_id, account_public_id)
        if account.id != decision.ledger_account_id:
            # Konto gewechselt: der Trigger rechnet beim Flush altes und neues Konto neu (Summe je Konto).
            # Übernimmt der Beschluss auf dem neuen Konto ein manuelles Budget, den Hinweis setzen - sonst
            # löschen (keine stille Datenänderung, aber auch kein falscher Hinweis auf dem neuen Konto).
            budget = budget_service.get_budget(db, decision.book_id, decision.fiscal_year_id)
            decision.replaced_manual_budget = budget is not None and _has_manual_budget_line(db, budget, account.id)
            decision.ledger_account_id = account.id
    if title is not None:
        decision.title = _clean_title(title)
    if amount_rappen is not None:
        decision.amount_rappen = _check_amount(amount_rappen)
    if note_set:
        decision.note = _clean_note(note)
    decision.updated_by = actor_user_id
    decision.lock_version += 1
    db.flush()  # Trigger gleicht die Summenzeile(n) ab.
    return decision


def delete_decision(db: Session, decision: FinanceDecision, *, actor_user_id: int | None) -> None:
    """Entwurf löschen; der Trigger rechnet die summierte Budgetzeile neu bzw. entfernt sie beim letzten
    Beschluss des Kontos (abgeschlossene bleiben)."""
    _ensure_editable(decision)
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
class DecisionSupplement:
    """Ein einzelner Beschluss in der Nachtrags-Liste eines Kontos (Verlauf)."""

    public_id: uuid.UUID
    title: str
    amount_rappen: int
    status: str
    decided_at: datetime | None
    created_at: datetime | None
    is_current: bool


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
    # Eigener Betrag dieses Beschlusses und die beschlossene Gesamtsumme des Kontos (Nachtragskredit).
    decision_amount_rappen: int
    budget_rappen: int
    actual_rappen: int
    remaining_rappen: int
    over_budget: bool
    usage_permille: int | None
    replaced_manual_budget: bool
    supplements: list[DecisionSupplement]


def _supplements(db: Session, decision: FinanceDecision) -> list[DecisionSupplement]:
    """Alle Beschlüsse desselben Kontos im selben Buch/Jahr (Nachträge), in Anlagereihenfolge. Rein
    lesend, auf den Mandanten des Beschlusses gescoped (RLS trägt zusätzlich)."""
    rows = db.scalars(
        select(FinanceDecision)
        .where(
            FinanceDecision.tenant_id == decision.tenant_id,
            FinanceDecision.book_id == decision.book_id,
            FinanceDecision.fiscal_year_id == decision.fiscal_year_id,
            FinanceDecision.ledger_account_id == decision.ledger_account_id,
        )
        .order_by(FinanceDecision.id)
    ).all()
    return [
        DecisionSupplement(
            public_id=row.public_id, title=row.title, amount_rappen=int(row.amount_rappen),
            status=row.status, decided_at=row.decided_at, created_at=row.created_at,
            is_current=row.id == decision.id,
        )
        for row in rows
    ]


def comparison(db: Session, decision: FinanceDecision) -> DecisionComparison:
    """Beschlossenes Budget gegen das Ist des budgetierten Kontos im Geschäftsjahr. Das beschlossene
    Budget ist die **Summe aller Beschlüsse** des Kontos (Nachtragskredit), unabhängig hier aus den
    ``finance_decision``-Zeilen aufsummiert (dieselbe Summe, die der Trigger in die Budgetzeile schreibt).
    Das Ist kommt aus ``budget_service.account_actuals`` (unabhängig aus den Hauptbuch-Zeilen), dieselbe
    Quelle wie die Erfolgsrechnung und die Budget-Ansicht - so stimmen Beschluss, Budget und Bericht
    überein."""
    book = db.get(FinanceBook, decision.book_id)
    year = db.get(FiscalYear, decision.fiscal_year_id)
    account = db.get(LedgerAccount, decision.ledger_account_id)
    actual = int(budget_service.account_actuals(db, book, year).get(account.id, 0))
    budget_rappen = int(db.scalar(
        select(func.coalesce(func.sum(FinanceDecision.amount_rappen), 0)).where(
            FinanceDecision.book_id == decision.book_id,
            FinanceDecision.fiscal_year_id == decision.fiscal_year_id,
            FinanceDecision.ledger_account_id == account.id,
        )
    ) or 0)
    return DecisionComparison(
        decision=decision, account_public_id=account.public_id, account_number=account.number,
        account_name=account.name, account_kind=account.kind, account_is_group=account.is_group,
        currency=book.currency, fiscal_year_label=year.label, fiscal_year_closed=year.status == "closed",
        decision_amount_rappen=int(decision.amount_rappen), budget_rappen=budget_rappen, actual_rappen=actual,
        remaining_rappen=budget_math.remaining_rappen(budget_rappen, actual),
        over_budget=budget_math.is_over_budget(account.kind, budget_rappen, actual),
        usage_permille=budget_math.usage_permille(budget_rappen, actual),
        replaced_manual_budget=bool(decision.replaced_manual_budget),
        supplements=_supplements(db, decision),
    )
