"""Hauptbuch im Hintergrund (hocX 1.13, Migration 0860): Kategorien und Auswertung.

Gebucht wird nicht hier: jede einfache Buchung (``finance_transaction``) spiegelt der Trigger
``hocx_finance_tx_ledger`` als Soll/Haben ins Hauptbuch (Geldkonto gegen Kategorie). Dieser Dienst
verwaltet die Kategorien (Ertrags-/Aufwandkonten, Vorlagen in ``ledger_templates``), rechnet Salden
in Rappen und prüft die Invarianten (für Tests und ``maintenance_cli ledger-backfill``).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import and_, case, func, literal, select, text
from sqlalchemy.orm import Session

from app.models.entities import FinanceAccount, FinanceTransaction, LedgerAccount, LedgerEntry, LedgerLine
from app.services import public_id_service
from app.services.ledger_templates import CATEGORY_KINDS, GROUP_FOR_KIND, SYSTEM_KEYS, TEMPLATES


class LedgerError(ValueError):
    """Erwartete, kuratierte Ablehnung (Route: 409/422 mit ``code``, Oberfläche übersetzt
    ``finances.categories.errors.<code>``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def ensure_chart(db: Session, tenant_id: int) -> None:
    db.execute(text("SELECT public.hocx_ledger_ensure_chart(:tenant_id)"), {"tenant_id": tenant_id})


def money_account_id(db: Session, finance_account_id: int, tenant_id: int) -> int:
    """Hauptbuchkonto eines Geldkontos (legt es bei Bedarf an, Datenbankfunktion aus 0860)."""
    return int(db.scalar(
        text("SELECT public.hocx_ledger_money_account(:finance_account, :tenant)"),
        {"finance_account": finance_account_id, "tenant": tenant_id},
    ))


def number_taken(db: Session, tenant_id: int, number: str | None, *, exclude_id: int | None = None) -> bool:
    """Kontonummer schon an ein anderes, nicht archiviertes Konto vergeben (Teilindex
    ``uq_ledger_account_number``, 1700)? Leere Nummer: nie vergeben."""
    if not number:
        return False
    query = select(LedgerAccount.id).where(
        LedgerAccount.tenant_id == tenant_id, LedgerAccount.number == number, LedgerAccount.is_archived.is_(False)
    )
    if exclude_id is not None:
        query = query.where(LedgerAccount.id != exclude_id)
    return db.scalar(query.limit(1)) is not None


def ensure_number_free(db: Session, tenant_id: int, number: str | None, *, exclude_id: int | None = None) -> None:
    if number_taken(db, tenant_id, number, exclude_id=exclude_id):
        raise LedgerError("Diese Nummer ist schon vergeben.", code="number_taken")


def template_group_id(db: Session, tenant_id: int, kind: str) -> int | None:
    """Hauptgruppe des Kontenrahmens für eine Kontoart (nur wenn die Organisation sie hat)."""
    key = GROUP_FOR_KIND.get(kind)
    if key is None:
        return None
    return db.scalar(
        select(LedgerAccount.id).where(
            LedgerAccount.tenant_id == tenant_id, LedgerAccount.template_key == key, LedgerAccount.is_group.is_(True)
        )
    )


# ── Kategorien ────────────────────────────────────────────────────────────────


@dataclass
class CategoryRow:
    account: LedgerAccount
    usage_count: int


def list_categories(db: Session, tenant_id: int) -> list[CategoryRow]:
    usage = (
        select(FinanceTransaction.category_id.label("category_id"), func.count().label("count"))
        .where(FinanceTransaction.category_id.is_not(None))
        .group_by(FinanceTransaction.category_id)
        .subquery()
    )
    rows = db.execute(
        select(LedgerAccount, func.coalesce(usage.c.count, 0).label("usage"))
        .outerjoin(usage, usage.c.category_id == LedgerAccount.id)
        # Gruppen des Kontenrahmens (1700) sind keine Kategorien: sie tragen keine Buchungen
        .where(LedgerAccount.tenant_id == tenant_id, LedgerAccount.kind.in_(CATEGORY_KINDS), LedgerAccount.is_group.is_(False))
        .order_by(LedgerAccount.kind, LedgerAccount.sort_index, LedgerAccount.number, LedgerAccount.id)
    ).all()
    return [CategoryRow(row.LedgerAccount, int(row.usage)) for row in rows]


def get_category(db: Session, tenant_id: int, public_id: uuid.UUID) -> LedgerAccount | None:
    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.kind not in CATEGORY_KINDS or account.is_group:
        return None
    return account


def resolve_category_id(db: Session, tenant_id: int, public_id: uuid.UUID | None, *, current_id: int | None = None) -> int | None:
    """Kategorie einer Buchung (public_id → interne ID). Unbekannt/fremd = LedgerError
    ``category_not_found``; archiviert nur, wenn die Buchung sie schon hat."""
    if public_id is None:
        return None
    account = get_category(db, tenant_id, public_id)
    if account is None:
        raise LedgerError("Kategorie nicht gefunden", code="category_not_found")
    if account.is_archived and account.id != current_id:
        raise LedgerError("Diese Kategorie ist archiviert.", code="category_archived")
    return account.id


def create_category(db: Session, tenant_id: int, *, name: str, kind: str, number: str | None) -> LedgerAccount:
    if kind not in ("income", "expense"):
        raise LedgerError("Ungültige Art", code="invalid_kind")
    ensure_chart(db, tenant_id)
    ensure_number_free(db, tenant_id, number)
    max_sort = db.scalar(
        select(func.max(LedgerAccount.sort_index)).where(LedgerAccount.tenant_id == tenant_id, LedgerAccount.kind == kind)
    ) or 0
    # Mit Kontenrahmen (Buchhaltung, 1.18): neue Kategorie gleich in die Hauptgruppe ihrer Art
    account = LedgerAccount(
        tenant_id=tenant_id, kind=kind, name=name, number=number or None, sort_index=int(max_sort) + 1,
        parent_id=template_group_id(db, tenant_id, kind),
    )
    db.add(account)
    db.flush()
    return account


def update_category(
    db: Session, account: LedgerAccount, *, fields: set[str], name: str | None, number: str | None, is_archived: bool | None
) -> LedgerAccount:
    # Erst alles prüfen, dann ändern (kein halber Stand bei einer Ablehnung)
    if "name" in fields and not name and account.template_key is None:
        # Leerer Name: nur Vorlagen-Konten fallen auf den übersetzten Vorlagennamen zurück
        raise LedgerError("Name fehlt", code="name_required")
    if "is_archived" in fields and is_archived and (account.is_system or account.template_key in SYSTEM_KEYS):
        raise LedgerError("Systemkategorien lassen sich nicht archivieren.", code="system_category")
    if "number" in fields and number and number != account.number:
        ensure_number_free(db, account.tenant_id, number, exclude_id=account.id)
    if "is_archived" in fields and is_archived is False and account.is_archived:
        # Wiederherstellen: die Nummer könnte inzwischen ein anderes Konto tragen
        ensure_number_free(db, account.tenant_id, number if "number" in fields else account.number, exclude_id=account.id)
    if "name" in fields:
        account.name = name or None
    if "number" in fields:
        account.number = number or None
    if "is_archived" in fields and is_archived is not None:
        account.is_archived = is_archived
    db.flush()
    return account


def delete_category(db: Session, account: LedgerAccount) -> None:
    if account.is_system or account.template_key in SYSTEM_KEYS:
        raise LedgerError("Systemkategorien lassen sich nicht löschen.", code="system_category")
    used = db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.category_id == account.id).limit(1))
    used = used or db.scalar(select(LedgerLine.id).where(LedgerLine.ledger_account_id == account.id).limit(1))
    if used is not None:
        raise LedgerError("Die Kategorie hat Buchungen; archivieren statt löschen.", code="category_in_use")
    db.delete(account)
    db.flush()


def apply_template(db: Session, tenant_id: int, template: str) -> int:
    """Ergänzt die Konten einer Vorlage, die noch fehlen (idempotent). Gibt die Zahl neuer zurück.

    Nie umnummerieren (1700): trägt ein anderes Konto die Nummer schon, bekommt das neue keine.
    Gruppen stehen in der Vorlage vor ihren Konten; ein Konto kommt in seine Gruppe, sofern es sie gibt."""
    accounts = TEMPLATES.get(template)
    if accounts is None:
        raise LedgerError("Unbekannte Vorlage", code="unknown_template")
    ensure_chart(db, tenant_id)
    by_key = {
        row.template_key: (row.id, row.is_group)
        for row in db.execute(
            select(LedgerAccount.template_key, LedgerAccount.id, LedgerAccount.is_group).where(
                LedgerAccount.tenant_id == tenant_id, LedgerAccount.template_key.is_not(None)
            )
        )
    }
    added = 0
    for item in accounts:
        if item.key in by_key:
            continue
        parent = by_key.get(item.group) if item.group else None
        account = LedgerAccount(
            tenant_id=tenant_id, kind=item.kind, template_key=item.key, sort_index=item.sort_index, is_system=item.is_system,
            number=None if number_taken(db, tenant_id, item.number) else item.number,
            is_group=item.is_group, parent_id=parent[0] if parent and parent[1] else None,
        )
        db.add(account)
        db.flush()
        by_key[item.key] = (account.id, account.is_group)
        added += 1
    return added


def category_map_for_copy(db: Session, source_tenant_id: int, target_tenant_id: int) -> dict[int, int]:
    """Kategorien einer Organisation in eine andere übernehmen (Klonen): Vorlagen-Konten über ihren
    ``template_key``, eigene als Kopie. Liefert alte → neue ID."""
    ensure_chart(db, target_tenant_id)
    target_by_key = {
        row.template_key: row.id
        for row in db.execute(
            select(LedgerAccount.template_key, LedgerAccount.id).where(
                LedgerAccount.tenant_id == target_tenant_id, LedgerAccount.template_key.is_not(None)
            )
        )
    }
    mapping: dict[int, int] = {}
    for source in db.scalars(
        select(LedgerAccount).where(
            LedgerAccount.tenant_id == source_tenant_id, LedgerAccount.kind.in_(CATEGORY_KINDS), LedgerAccount.is_group.is_(False)
        ).order_by(LedgerAccount.id)
    ):
        mapping[source.id] = copy_category(db, target_tenant_id, target_by_key, {
            "kind": source.kind, "number": source.number, "name": source.name, "template_key": source.template_key,
            "is_system": source.is_system, "is_archived": source.is_archived, "sort_index": source.sort_index,
        })
    return mapping


def copy_category(db: Session, tenant_id: int, target_by_key: dict[str, int], values: dict) -> int:
    """Eine Kategorie (Werte aus Klon oder Archiv) in ``tenant_id`` anlegen bzw. die vorhandene
    Vorlage gleichen Schlüssels übernehmen (Name/Archiv-Status wie in der Quelle)."""
    key = values.get("template_key")
    if key and key in target_by_key:
        target = db.get(LedgerAccount, target_by_key[key])
        if target is not None:
            target.name = values.get("name")
            number = values.get("number")
            if number and not number_taken(db, tenant_id, number, exclude_id=target.id):
                target.number = number
            target.is_archived = bool(values.get("is_archived")) and not target.is_system
            db.flush()
            return target.id
    kind = values.get("kind") if values.get("kind") in CATEGORY_KINDS else "expense"
    number = values.get("number")
    account = LedgerAccount(
        tenant_id=tenant_id, kind=kind, number=None if number_taken(db, tenant_id, number) else number,
        name=values.get("name") or (None if key else "?"),
        template_key=key, is_system=bool(values.get("is_system")), is_archived=bool(values.get("is_archived")),
        sort_index=int(values.get("sort_index") or 0),
    )
    db.add(account)
    db.flush()
    if key:
        target_by_key[key] = account.id
    return account.id


# ── Auswertung ────────────────────────────────────────────────────────────────


@dataclass
class BalanceRow:
    account: LedgerAccount
    finance_account_name: str | None
    debit_rappen: int
    credit_rappen: int
    opening_rappen: int
    # Währung der Zeilen (0880): eine Kategorie kann Zeilen in mehreren Währungen haben (je eine Zeile)
    currency: str = ""

    @property
    def balance_rappen(self) -> int:
        """Saldo im Zeitraum aus Sicht der Kontoart: Aktiven/Aufwand Soll - Haben, sonst Haben - Soll."""
        if self.account.kind in ("asset", "expense"):
            return self.debit_rappen - self.credit_rappen
        return self.credit_rappen - self.debit_rappen


def balances(db: Session, tenant_id: int, *, start: date | None, end: date | None) -> list[BalanceRow]:
    """Soll/Haben je Konto und Währung im Zeitraum (Buchungsdatum), dazu der Anfangsbestand der
    Geldkonten. Geldkonten ohne Bewegung erscheinen mit ihrer Kontowährung."""
    in_range = [LedgerEntry.tenant_id == tenant_id]
    if start is not None:
        in_range.append(LedgerEntry.entry_date >= start)
    if end is not None:
        in_range.append(LedgerEntry.entry_date <= end)
    before = and_(LedgerEntry.tenant_id == tenant_id, LedgerEntry.entry_date < start) if start is not None else None
    sums = db.execute(
        select(
            LedgerLine.ledger_account_id,
            LedgerLine.currency,
            func.coalesce(func.sum(case((and_(*in_range), LedgerLine.debit_rappen), else_=0)), 0),
            func.coalesce(func.sum(case((and_(*in_range), LedgerLine.credit_rappen), else_=0)), 0),
            (
                func.coalesce(func.sum(case((before, LedgerLine.debit_rappen - LedgerLine.credit_rappen), else_=0)), 0)
                if before is not None
                else literal(0)
            ),
        )
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .where(LedgerLine.tenant_id == tenant_id)
        .group_by(LedgerLine.ledger_account_id, LedgerLine.currency)
        .order_by(LedgerLine.currency)
    ).all()
    by_account: dict[int, list[tuple[str, int, int, int]]] = {}
    for account_id, currency, debit, credit, opening in sums:
        by_account.setdefault(account_id, []).append((currency, int(debit or 0), int(credit or 0), int(opening or 0)))
    rows = db.execute(
        select(LedgerAccount, FinanceAccount.name, FinanceAccount.currency_label)
        .outerjoin(FinanceAccount, FinanceAccount.id == LedgerAccount.finance_account_id)
        .where(LedgerAccount.tenant_id == tenant_id)
        .order_by(LedgerAccount.kind, LedgerAccount.sort_index, LedgerAccount.number, LedgerAccount.id)
    ).all()
    result: list[BalanceRow] = []
    for account, finance_name, finance_currency in rows:
        amounts = by_account.get(account.id)
        if not amounts:
            amounts = [(finance_currency, 0, 0, 0)] if account.finance_account_id is not None else [("", 0, 0, 0)]
        for currency, debit, credit, opening in amounts:
            result.append(BalanceRow(account, finance_name, debit, credit, opening, currency or ""))
    return result


@dataclass
class VerifyResult:
    transactions: int
    entries: int
    missing_entries: int
    unbalanced_entries: int
    mismatched_accounts: int

    @property
    def ok(self) -> bool:
        return not (self.missing_entries or self.unbalanced_entries or self.mismatched_accounts)


def verify(db: Session, tenant_id: int) -> VerifyResult:
    """Invarianten des Hauptbuchs einer Organisation: jede Buchung gespiegelt, Soll = Haben je
    Buchung und Währung, Saldo je Geldkonto = Summe der einfachen Buchungen (in Rappen)."""
    tx_ids = select(FinanceTransaction.id).join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id).where(
        FinanceAccount.tenant_id == tenant_id
    )
    transactions = db.scalar(select(func.count()).select_from(tx_ids.subquery())) or 0
    entries = db.scalar(select(func.count()).select_from(LedgerEntry).where(LedgerEntry.tenant_id == tenant_id)) or 0
    missing = db.scalar(
        select(func.count()).select_from(
            tx_ids.where(~select(LedgerEntry.id).where(LedgerEntry.finance_transaction_id == FinanceTransaction.id).exists()).subquery()
        )
    ) or 0
    unbalanced = db.scalar(
        select(func.count()).select_from(
            select(LedgerLine.entry_id)
            .where(LedgerLine.tenant_id == tenant_id)
            .group_by(LedgerLine.entry_id, LedgerLine.currency)
            .having(func.sum(LedgerLine.debit_rappen) != func.sum(LedgerLine.credit_rappen))
            .subquery()
        )
    ) or 0
    mismatched = 0
    for account_id, ledger_id in db.execute(
        select(FinanceAccount.id, LedgerAccount.id)
        .outerjoin(LedgerAccount, LedgerAccount.finance_account_id == FinanceAccount.id)
        .where(FinanceAccount.tenant_id == tenant_id)
    ):
        expected = db.scalar(
            select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0)).where(FinanceTransaction.account_id == account_id)
        ) or 0
        actual = 0
        if ledger_id is not None:
            actual = db.scalar(
                select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0)).where(LedgerLine.ledger_account_id == ledger_id)
            ) or 0
        if int(expected) != int(actual):
            mismatched += 1
    return VerifyResult(int(transactions), int(entries), int(missing), int(unbalanced), mismatched)


def backfill(db: Session, tenant_id: int) -> int:
    """Bucht noch nicht gespiegelte Buchungen einer Organisation ins Hauptbuch (idempotent, wie die
    Übernahme in Migration 0860). Gibt die Zahl neu gespiegelter Buchungen zurück."""
    ensure_chart(db, tenant_id)
    ids = list(
        db.scalars(
            select(FinanceTransaction.id)
            .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
            .where(
                FinanceAccount.tenant_id == tenant_id,
                ~select(LedgerEntry.id).where(LedgerEntry.finance_transaction_id == FinanceTransaction.id).exists(),
            )
            .order_by(FinanceTransaction.id)
        )
    )
    for tx_id in ids:
        db.execute(text("SELECT public.hocx_ledger_post_transaction(:tx)"), {"tx": tx_id})
    return len(ids)
