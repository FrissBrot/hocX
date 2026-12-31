"""Hauptbuch im Hintergrund (hocX 1.13, Migration 0860): Kategorien und Auswertung.

Gebucht wird nicht hier: jede einfache Buchung (``finance_transaction``) spiegelt der Trigger
``hocx_finance_tx_ledger`` als Soll/Haben ins Hauptbuch (Geldkonto gegen Kategorie). Dieser Dienst
verwaltet die Kategorien (Ertrags-/Aufwandkonten, Vorlagen in ``ledger_templates``), rechnet Salden
in Rappen und prüft die Invarianten (für Tests und ``maintenance_cli ledger-backfill``).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import and_, case, func, literal, select, text
from sqlalchemy.orm import Session

from app.models.entities import FinanceAccount, FinanceBook, FinanceTransaction, LedgerAccount, LedgerEntry, LedgerLine
from app.services import public_id_service
from app.services.ledger_templates import ACCOUNT_KINDS, CATEGORY_KINDS, DEFAULT_NUMBERS, DISPLACED_SLOTS, GROUP_FOR_KIND, SYSTEM_KEYS, TEMPLATES


class LedgerError(ValueError):
    """Erwartete, kuratierte Ablehnung (Route: 409/422 mit ``code``, Oberfläche übersetzt
    ``finances.categories.errors.<code>``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def activity_names_for_account(db: Session, account: LedgerAccount, *, limit: int = 4) -> list[str]:
    """Tätigkeiten (auch archivierte), deren Ertragskonto ``account`` ist - höchstens ``limit`` Namen."""
    from app.models.time_entities import ActivityType

    return list(db.scalars(select(ActivityType.name).where(ActivityType.tenant_id == account.tenant_id,
                                                          ActivityType.income_account_id == account.id)
                           .order_by(ActivityType.sort_index, ActivityType.name).limit(limit)))


def _locked_activity_account(db: Session, account: LedgerAccount) -> bool:
    """Konto ``FOR UPDATE`` sperren (wie ``ensure_not_activity_account``) und melden, ob es einer Tätigkeit dient."""
    db.execute(select(LedgerAccount.id).where(LedgerAccount.id == account.id).with_for_update())
    return bool(activity_names_for_account(db, account, limit=1))


def ensure_not_activity_account(db: Session, account: LedgerAccount) -> None:
    """Ertragskonto einer Tätigkeit (Zeiterfassung, Migration 2460) weder archivieren noch löschen (Finanz-Review K6):
    archiviert lehnte die Verrechnung jede Zeile der Tätigkeit ab, gelöscht fiele die Tätigkeit still auf das Konto
    der Verrechnung zurück (``ON DELETE SET NULL``). Zuerst unter Einstellungen › Zeit ein anderes Konto wählen.

    Nebenläufigkeit (Nacharbeit K-a): die Kontozeile wird vor der Prüfung ``FOR UPDATE`` gesperrt. Wer das Konto
    gleichzeitig einer Tätigkeit zuweist, sperrt sie ``FOR SHARE`` (``time_service._resolve_account``) - so wartet
    immer einer auf den anderen und sieht danach dessen Stand: entweder ist das Konto schon zugewiesen (hier 409) oder
    schon archiviert (dort 422). Ohne Sperre konnten beide durchgehen."""
    db.execute(select(LedgerAccount.id).where(LedgerAccount.id == account.id).with_for_update())
    names = activity_names_for_account(db, account)
    if names:
        shown = ", ".join(names[:3]) + (", …" if len(names) > 3 else "")
        raise LedgerError(f"Das Konto ist Ertragskonto der Tätigkeit {shown} (Einstellungen › Zeit).", code="activity_account_in_use")


def ensure_chart(db: Session, book_id: int) -> None:
    """Minimalvorlage (Systemkonten + Grundkategorien) des Buchs sicherstellen (DB-Funktion, FB/1730
    je Buch statt je Mandant)."""
    db.execute(text("SELECT public.hocx_ledger_ensure_chart(:book_id)"), {"book_id": book_id})


def money_account_id(db: Session, finance_account_id: int, book_id: int) -> int:
    """Hauptbuchkonto eines Geldkontos (legt es bei Bedarf im Buch an, DB-Funktion aus 0860/1730)."""
    return int(db.scalar(
        text("SELECT public.hocx_ledger_money_account(:finance_account, :book)"),
        {"finance_account": finance_account_id, "book": book_id},
    ))


# Kontonummer: 1–6 Ziffern, optional Punkt und 1–2 Ziffern (z. B. 331, 1020, 331.1). Gilt für neue und
# geänderte Nummern auf allen Wegen (Kassenbuch-Kategorien und Kontenplan); der Trigger
# hocx_ledger_account_guard (1700) prüft dasselbe als Rückfall.
NUMBER_PATTERN = re.compile(r"^[0-9]{1,6}(\.[0-9]{1,2})?$")


def validate_number(number: str | None) -> str | None:
    if number is None or number == "":
        return None
    if not NUMBER_PATTERN.fullmatch(number):
        raise LedgerError("Kontonummer: 1–6 Ziffern, optional mit Punkt.", code="invalid_number")
    return number


def number_taken(db: Session, book_id: int, number: str | None, *, exclude_id: int | None = None) -> bool:
    """Kontonummer schon an ein anderes, nicht archiviertes Konto desselben Buchs vergeben (Teilindex
    ``uq_ledger_account_number`` je Buch, 1730)? Leere Nummer: nie vergeben."""
    if not number:
        return False
    query = select(LedgerAccount.id).where(
        LedgerAccount.book_id == book_id, LedgerAccount.number == number, LedgerAccount.is_archived.is_(False)
    )
    if exclude_id is not None:
        query = query.where(LedgerAccount.id != exclude_id)
    return db.scalar(query.limit(1)) is not None


def ensure_number_free(db: Session, book_id: int, number: str | None, *, exclude_id: int | None = None) -> None:
    if number_taken(db, book_id, number, exclude_id=exclude_id):
        raise LedgerError("Diese Nummer ist schon vergeben.", code="number_taken")


def template_group_id(db: Session, book_id: int, kind: str) -> int | None:
    """Hauptgruppe des Kontenrahmens für eine Kontoart (nur wenn das Buch sie hat)."""
    key = GROUP_FOR_KIND.get(kind)
    if key is None:
        return None
    return db.scalar(
        select(LedgerAccount.id).where(
            LedgerAccount.book_id == book_id, LedgerAccount.template_key == key, LedgerAccount.is_group.is_(True)
        )
    )


# ── Kategorien ────────────────────────────────────────────────────────────────


@dataclass
class CategoryRow:
    account: LedgerAccount
    usage_count: int


def list_categories(db: Session, book_id: int) -> list[CategoryRow]:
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
        .where(LedgerAccount.book_id == book_id, LedgerAccount.kind.in_(CATEGORY_KINDS), LedgerAccount.is_group.is_(False))
        .order_by(LedgerAccount.kind, LedgerAccount.sort_index, LedgerAccount.number, LedgerAccount.id)
    ).all()
    return [CategoryRow(row.LedgerAccount, int(row.usage)) for row in rows]


def get_category(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID) -> LedgerAccount | None:
    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.book_id != book_id or account.kind not in CATEGORY_KINDS or account.is_group:
        return None
    return account


def resolve_category_id(
    db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID | None, *, current_id: int | None = None
) -> int | None:
    """Kategorie einer Buchung (public_id → interne ID), muss im selben Buch liegen. Unbekannt/fremd =
    LedgerError ``category_not_found``; archiviert nur, wenn die Buchung sie schon hat."""
    if public_id is None:
        return None
    account = get_category(db, tenant_id, book_id, public_id)
    if account is None:
        raise LedgerError("Kategorie nicht gefunden", code="category_not_found")
    if account.is_archived and account.id != current_id:
        raise LedgerError("Diese Kategorie ist archiviert.", code="category_archived")
    return account.id


def create_category(db: Session, tenant_id: int, book_id: int, *, name: str, kind: str, number: str | None) -> LedgerAccount:
    if kind not in ("income", "expense"):
        raise LedgerError("Ungültige Art", code="invalid_kind")
    number = validate_number(number)
    ensure_chart(db, book_id)
    ensure_number_free(db, book_id, number)
    max_sort = db.scalar(
        select(func.max(LedgerAccount.sort_index)).where(LedgerAccount.book_id == book_id, LedgerAccount.kind == kind)
    ) or 0
    # Mit Kontenrahmen (Buchhaltung, 1.18): neue Kategorie gleich in die Hauptgruppe ihrer Art
    account = LedgerAccount(
        tenant_id=tenant_id, book_id=book_id, kind=kind, name=name, number=number or None, sort_index=int(max_sort) + 1,
        parent_id=template_group_id(db, book_id, kind),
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
    if "is_archived" in fields and is_archived and not account.is_archived:
        ensure_not_activity_account(db, account)
    if "number" in fields and number and number != account.number:
        validate_number(number)
        ensure_number_free(db, account.book_id, number, exclude_id=account.id)
    if "is_archived" in fields and is_archived is False and account.is_archived:
        # Wiederherstellen: die Nummer könnte inzwischen ein anderes Konto tragen
        ensure_number_free(db, account.book_id, number if "number" in fields else account.number, exclude_id=account.id)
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
    # Lieferantenrechnungen (1.19 GP6): Aufwandkonto einer Zeile bzw. Vorsteuerkonto (FKs sperren ebenso)
    from app.models.supplier_invoice_entities import SupplierInvoice, SupplierInvoiceLine

    used = used or db.scalar(select(SupplierInvoiceLine.id).where(SupplierInvoiceLine.expense_account_id == account.id).limit(1))
    used = used or db.scalar(select(SupplierInvoice.id).where(SupplierInvoice.input_vat_account_id == account.id).limit(1))
    if used is not None:
        raise LedgerError("Die Kategorie hat Buchungen; archivieren statt löschen.", code="category_in_use")
    ensure_not_activity_account(db, account)
    db.delete(account)
    db.flush()


@dataclass
class TemplatePlan:
    """Was «Vorlage anwenden» tun würde (Vorschau für den Einschalten-Dialog und Ablauf selbst).

    ``renumber``: Vorlagen-Konten, die noch ihre Werksnummer tragen und im Kontenrahmen eine andere
    bekommen (z. B. Material 310 → 351, weil 310 die Gruppe «Verwaltung» wird). Selbst geänderte Nummern
    und eigene Konten werden nie umnummeriert. ``conflicts``: Vorlagen-Nummern, die ein anderes Konto
    trägt - das neue Konto bzw. die Gruppe bleibt ohne Nummer, das bestehende behält seine."""

    renumber: list[tuple[LedgerAccount, str | None, str | None]] = field(default_factory=list)
    conflicts: list[tuple[str, str]] = field(default_factory=list)


def template_plan(db: Session, book_id: int, template: str) -> TemplatePlan:
    accounts = TEMPLATES.get(template)
    if accounts is None:
        raise LedgerError("Unbekannte Vorlage", code="unknown_template")
    existing = {
        account.template_key: account
        for account in db.scalars(
            select(LedgerAccount).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key.is_not(None))
        )
    }
    chart_keys = {item.key for item in accounts}
    chart_numbers = {item.number for item in accounts}

    def at_factory_number(account: LedgerAccount | None) -> bool:
        return (
            account is not None and not account.is_group and not account.is_archived and account.number is not None
            and account.number in DEFAULT_NUMBERS.get(account.template_key or "", frozenset())
        )

    plan = TemplatePlan()
    # 1. Vorlagen-Konten des Rahmens mit Werksnummer und anderer Rahmen-Nummer
    moving = [
        (existing[item.key], item.number) for item in accounts
        if at_factory_number(existing.get(item.key)) and existing[item.key].number != item.number
    ]
    # 2. Vorlagen-Konten ausserhalb des Rahmens, deren Werksnummer der Rahmen braucht
    displaced = [
        account for key, account in existing.items()
        if key not in chart_keys and at_factory_number(account) and account.number in chart_numbers
    ]
    freed = {account.number for account, _target in moving} | {account.number for account in displaced}
    taken = {
        number
        for number in db.scalars(
            select(LedgerAccount.number).where(
                LedgerAccount.book_id == book_id, LedgerAccount.number.is_not(None), LedgerAccount.is_archived.is_(False)
            )
        )
    } - freed
    # Eigene Konten mit einer Rahmen-Nummer: die Nummer bleibt beim eigenen Konto (Konflikt)
    for account, target in moving:
        if target in taken:
            plan.conflicts.append((account.template_key or "", target))
            taken.add(account.number)  # bleibt, wo es ist
            continue
        plan.renumber.append((account, account.number, target))
        taken.add(target)
    for item in accounts:
        if item.key in existing:
            continue
        if item.number in taken:
            plan.conflicts.append((item.key, item.number))
        else:
            taken.add(item.number)
    # 3. Verdrängte auf den nächsten freien Platz ihrer Art (nie auf eine Nummer des Rahmens)
    for account in sorted(displaced, key=lambda item: (item.number or "", item.id)):
        slot = next(
            (str(number) for number in DISPLACED_SLOTS.get(account.kind, ())
             if str(number) not in taken and str(number) not in chart_numbers),
            None,
        )
        # Kein freier Platz (alle belegt): das Konto gibt die Nummer an den Rahmen ab und bleibt ohne
        plan.renumber.append((account, account.number, slot))
        if slot is not None:
            taken.add(slot)
    return plan


def apply_template(db: Session, book_id: int, template: str, *, plan: TemplatePlan | None = None) -> int:
    """Ergänzt die Konten einer Vorlage, die noch fehlen (idempotent), und setzt den Kontenrahmen um:
    Vorlagen-Konten mit Werksnummer bekommen die Nummer des Rahmens (``template_plan``), Vorlagen-Konten
    ohne eigene Gruppe bzw. nur in der Hauptgruppe kommen in ihre Untergruppe. Eigene Konten und selbst
    vergebene Nummern bleiben unverändert; eine vergebene Nummer bekommt das neue Konto nicht.
    Gruppen stehen in der Vorlage vor ihren Konten. Gibt die Zahl neuer Konten zurück."""
    accounts = TEMPLATES.get(template)
    if accounts is None:
        raise LedgerError("Unbekannte Vorlage", code="unknown_template")
    tenant_id = db.scalar(select(FinanceBook.tenant_id).where(FinanceBook.id == book_id))
    ensure_chart(db, book_id)
    plan = plan or template_plan(db, book_id, template)
    # Zwei Schritte, damit sich Nummern tauschen lassen, ohne den eindeutigen Index zu verletzen
    for account, _old, _new in plan.renumber:
        account.number = None
    db.flush()
    for account, _old, new in plan.renumber:
        account.number = new
    db.flush()
    rows = db.scalars(
        select(LedgerAccount).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key.is_not(None))
    ).all()
    by_key = {row.template_key: row for row in rows}
    top_groups = {row.id for row in rows if row.is_group and row.template_key in set(GROUP_FOR_KIND.values())}
    added = 0
    for item in accounts:
        parent = by_key.get(item.group) if item.group else None
        parent_id = parent.id if parent is not None and parent.is_group else None
        account = by_key.get(item.key)
        if account is not None:
            # In die Untergruppe des Rahmens, wenn noch keine oder nur die Hauptgruppe gesetzt ist
            if (
                parent_id is not None and account.parent_id != parent_id and not account.is_group
                and (account.parent_id is None or account.parent_id in top_groups)
            ):
                account.parent_id = parent_id
                db.flush()
            continue
        account = LedgerAccount(
            tenant_id=tenant_id, book_id=book_id, kind=item.kind, template_key=item.key, sort_index=item.sort_index, is_system=item.is_system,
            number=None if number_taken(db, book_id, item.number) else item.number,
            is_group=item.is_group, parent_id=parent_id,
        )
        db.add(account)
        db.flush()
        by_key[item.key] = account
        if item.is_group and item.key in set(GROUP_FOR_KIND.values()):
            top_groups.add(account.id)
        added += 1
    return added


def category_map_for_copy(db: Session, source_book_id: int, target_book_id: int) -> dict[int, int]:
    """Kategorien eines Buchs in ein anderes übernehmen (Klonen): Vorlagen-Konten über ihren
    ``template_key``, eigene als Kopie. Liefert alte → neue ID."""
    ensure_chart(db, target_book_id)
    target_by_key = {
        row.template_key: row.id
        for row in db.execute(
            select(LedgerAccount.template_key, LedgerAccount.id).where(
                LedgerAccount.book_id == target_book_id, LedgerAccount.template_key.is_not(None)
            )
        )
    }
    mapping: dict[int, int] = {}
    for source in db.scalars(
        select(LedgerAccount).where(
            LedgerAccount.book_id == source_book_id, LedgerAccount.kind.in_(CATEGORY_KINDS), LedgerAccount.is_group.is_(False)
        ).order_by(LedgerAccount.id)
    ):
        mapping[source.id] = copy_category(db, target_book_id, target_by_key, {
            "kind": source.kind, "number": source.number, "name": source.name, "template_key": source.template_key,
            "is_system": source.is_system, "is_archived": source.is_archived, "sort_index": source.sort_index,
        })
    return mapping


def copy_category(db: Session, book_id: int, target_by_key: dict[str, int], values: dict) -> int:
    """Eine Kategorie (Werte aus Klon oder Archiv) im Buch ``book_id`` anlegen bzw. die vorhandene
    Vorlage gleichen Schlüssels übernehmen (Name/Archiv-Status wie in der Quelle)."""
    tenant_id = db.scalar(select(FinanceBook.tenant_id).where(FinanceBook.id == book_id))
    key = values.get("template_key")
    if key and key in target_by_key:
        target = db.get(LedgerAccount, target_by_key[key])
        if target is not None:
            target.name = values.get("name")
            number = values.get("number")
            if number and NUMBER_PATTERN.fullmatch(number) and not number_taken(db, book_id, number, exclude_id=target.id):
                target.number = number
            archive = bool(values.get("is_archived")) and not target.is_system
            if archive and not target.is_archived and _locked_activity_account(db, target):
                # K6 (Nacharbeit K-b): Ertragskonto einer Tätigkeit bleibt aktiv - eine Kopie bricht deswegen nicht ab
                archive = False
            target.is_archived = archive
            if values.get("description"):
                target.description = values["description"]
            db.flush()
            return target.id
    # Alle Kontoarten (Kontenrahmen 1.18: Bilanzkonten und Gruppen aus dem Archiv); Klonen gibt nur Kategorien
    kind = values.get("kind") if values.get("kind") in ACCOUNT_KINDS else "expense"
    number = values.get("number")
    if number and not NUMBER_PATTERN.fullmatch(number):
        number = None  # alte Nummer ausserhalb des Formats (Archiv, Klon): ohne Nummer übernehmen
    account = LedgerAccount(
        tenant_id=tenant_id, book_id=book_id, kind=kind, number=None if number_taken(db, book_id, number) else number,
        name=values.get("name") or (None if key else "?"),
        template_key=key, is_system=bool(values.get("is_system")), is_archived=bool(values.get("is_archived")),
        sort_index=int(values.get("sort_index") or 0), is_group=bool(values.get("is_group")),
        description=values.get("description") or None,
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


def balances(db: Session, book_id: int, *, start: date | None, end: date | None) -> list[BalanceRow]:
    """Soll/Haben je Konto und Währung im Zeitraum (Buchungsdatum) eines Buchs, dazu der
    Anfangsbestand der Geldkonten. Geldkonten ohne Bewegung erscheinen mit ihrer Kontowährung."""
    in_range = [LedgerEntry.book_id == book_id]
    if start is not None:
        in_range.append(LedgerEntry.entry_date >= start)
    if end is not None:
        in_range.append(LedgerEntry.entry_date <= end)
    before = and_(LedgerEntry.book_id == book_id, LedgerEntry.entry_date < start) if start is not None else None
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
        .where(LedgerLine.book_id == book_id)
        .group_by(LedgerLine.ledger_account_id, LedgerLine.currency)
        .order_by(LedgerLine.currency)
    ).all()
    by_account: dict[int, list[tuple[str, int, int, int]]] = {}
    for account_id, currency, debit, credit, opening in sums:
        by_account.setdefault(account_id, []).append((currency, int(debit or 0), int(credit or 0), int(opening or 0)))
    rows = db.execute(
        select(LedgerAccount, FinanceAccount.name, FinanceAccount.currency_label)
        .outerjoin(FinanceAccount, FinanceAccount.id == LedgerAccount.finance_account_id)
        .where(LedgerAccount.book_id == book_id)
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
    # Journal F2: Geldkonto-Zeilen einer Journalbuchung ≠ Summe der von ihr erzeugten einfachen Buchungen
    journal_money_mismatches: int = 0
    # Innentransfer (Paket 5): je transfer_group muss die Summe aller Beine 0 sein und genau zwei Bücher betreffen
    transfer_mismatches: int = 0

    @property
    def ok(self) -> bool:
        return not (
            self.missing_entries or self.unbalanced_entries or self.mismatched_accounts
            or self.journal_money_mismatches or self.transfer_mismatches
        )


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
            tx_ids.where(
                # Journal-Geldbuchungen (F2) haben bewusst keinen eigenen Hauptbuch-Eintrag: ihre Zeilen
                # stehen in der Journalbuchung (journal_entry_id), der Spiegel-Trigger überspringt sie.
                FinanceTransaction.journal_entry_id.is_(None),
                ~select(LedgerEntry.id).where(LedgerEntry.finance_transaction_id == FinanceTransaction.id).exists(),
            ).subquery()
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
    from app.services import finance_transfer_service, journal_service

    journal_mismatches = len(journal_service.money_consistency(db, tenant_id))
    transfer_mismatches = len(finance_transfer_service.transfer_consistency(db, tenant_id))
    return VerifyResult(
        int(transactions), int(entries), int(missing), int(unbalanced), mismatched, journal_mismatches, transfer_mismatches
    )


def backfill(db: Session, tenant_id: int) -> int:
    """Bucht noch nicht gespiegelte Buchungen einer Organisation ins Hauptbuch (idempotent, wie die
    Übernahme in Migration 0860). Buch-fähig (FB/1730): der Spiegel ``hocx_ledger_post_transaction``
    leitet das Buch aus dem Konto ab und legt den Kontenrahmen des Buchs bei Bedarf an. Gibt die Zahl
    neu gespiegelter Buchungen zurück."""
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
