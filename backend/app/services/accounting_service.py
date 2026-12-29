"""Buchhaltung F1 (hocX 1.18): Kontenrahmen mit Gruppen und Buchhaltungs-Schalter.

Grundlage ist das Hauptbuch aus 1.13 (``ledger_service``): Kategorien des Kassenbuchs sind Ertrags-,
Aufwand- und Umbuchungskonten, Geldkonten (Kasse/Bank) Aktivkonten mit ``finance_account_id``. Der
Kontenrahmen ergänzt Bilanzkonten (Aktiven, Passiven, Eigenkapital) und Gruppen (``is_group``,
``parent_id``, Migration 1700). Gruppen tragen keine Buchungen; Tiefe, Zyklen, Mandant und Kontoart-
Familie sichert zusätzlich der Trigger ``trg_ledger_account_guard`` (HX003/HX005).

Alle Funktionen prüfen erst und ändern dann (kein halber Stand bei einer Ablehnung); Ablehnungen sind
``ledger_service.LedgerError`` mit ``code`` (Route: 409/422).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.entities import FinanceAccount, FinanceTransaction, LedgerAccount, LedgerLine, TenantFinanceSettings
from app.services import accounting_math, ledger_service, public_id_service
from app.services.ledger_service import LedgerError
from app.services.ledger_templates import (
    ACCOUNT_KINDS,
    ACCOUNTING_CHARTS,
    GROUP_FOR_KIND,
    MONEY_NUMBER_START,
    SYSTEM_KEYS,
    TEMPLATES,
)

MAX_DEPTH = 2  # Gruppen-Ebenen über einem Konto
MONEY_NUMBER_LIMIT = 200  # Vorschläge für Geldkonten nur unter den Passiven (111 … 199)


def family(kind: str) -> str:
    """Kontoart-Familie: Gruppe und Unterkonto gehören zusammen (Eigenkapital unter den Passiven)."""
    return "liability" if kind == "equity" else kind


validate_number = ledger_service.validate_number


# ── Einstellungen / Schalter ──────────────────────────────────────────────────


def get_settings(db: Session, tenant_id: int, *, lock: bool = False) -> TenantFinanceSettings | None:
    query = select(TenantFinanceSettings).where(TenantFinanceSettings.tenant_id == tenant_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return db.scalar(query)


@dataclass
class MoneySuggestion:
    account: LedgerAccount
    finance_account_name: str
    suggested_number: str | None


def ensure_money_accounts(db: Session, book_id: int) -> None:
    """Hauptbuchkonto je Geldkonto des Buchs anlegen, falls es fehlt (Konto ohne Buchung; Schreibweg)."""
    for finance_id in db.scalars(select(FinanceAccount.id).where(FinanceAccount.book_id == book_id).order_by(FinanceAccount.id)):
        ledger_service.money_account_id(db, finance_id, book_id)


def money_accounts(db: Session, book_id: int) -> list[tuple[LedgerAccount, str]]:
    """Geldkonten (Kasse/Bank) mit ihrem Hauptbuchkonto, in der Reihenfolge des Kassenbuchs (nur
    lesend: Geldkonten ohne Hauptbuchkonto fehlen, bis ``ensure_money_accounts`` lief)."""
    rows = db.execute(
        select(LedgerAccount, FinanceAccount.name)
        .join(FinanceAccount, FinanceAccount.id == LedgerAccount.finance_account_id)
        .where(LedgerAccount.book_id == book_id)
        .order_by(FinanceAccount.id)
    ).all()
    return [(row.LedgerAccount, row.name) for row in rows]


def money_suggestions(db: Session, book_id: int, chart: str | None) -> list[MoneySuggestion]:
    """Vorschläge 111 ff. für Geldkonten ohne Nummer; übersprungen werden vergebene Nummern und die
    Nummern der gewählten Vorlage (114 Debitoren …)."""
    reserved = {item.number for item in TEMPLATES.get(chart or "", ())}
    taken = set(
        db.scalars(
            select(LedgerAccount.number).where(
                LedgerAccount.book_id == book_id, LedgerAccount.number.is_not(None), LedgerAccount.is_archived.is_(False)
            )
        )
    )
    accounts = money_accounts(db, book_id)
    missing = [account for account, _name in accounts if not account.number]
    proposals = iter(accounting_math.suggest_numbers(
        len(missing), start=MONEY_NUMBER_START, taken=taken, reserved=reserved, limit=MONEY_NUMBER_LIMIT,
    ))
    return [
        MoneySuggestion(account, name, None if account.number else next(proposals))
        for account, name in accounts
    ]


def _assign_unparented(db: Session, book_id: int) -> int:
    """Konten ohne Gruppe in die Hauptgruppe ihrer Art (nur Konten, keine Gruppen; Umbuchungen bleiben)."""
    groups = {
        key: account_id
        for key, account_id in db.execute(
            select(LedgerAccount.template_key, LedgerAccount.id).where(
                LedgerAccount.book_id == book_id, LedgerAccount.is_group.is_(True),
                LedgerAccount.template_key.in_(set(GROUP_FOR_KIND.values())),
            )
        )
    }
    moved = 0
    for account in db.scalars(
        select(LedgerAccount).where(
            LedgerAccount.book_id == book_id, LedgerAccount.parent_id.is_(None), LedgerAccount.is_group.is_(False)
        )
    ):
        target = groups.get(GROUP_FOR_KIND.get(account.kind, ""))
        if target is not None:
            account.parent_id = target
            moved += 1
    db.flush()
    return moved


@dataclass
class EnableResult:
    added: int = 0
    grouped: int = 0
    numbered: int = 0
    changed: bool = False
    # Vorlagen-Konten mit neuer Nummer (template_key, alt, neu) und Nummern-Konflikte (template_key, Nummer)
    renumbered: list[tuple[str, str | None, str | None]] = field(default_factory=list)
    conflicts: list[tuple[str, str]] = field(default_factory=list)
    # 1.19 (Altfehler): beim Wechsel Kassenbuch → doppelt eröffnete offene Posten (finance_open_items.OpeningResult)
    opened: dict | None = None


def update_settings(
    db: Session, tenant_id: int, book_id: int, *, actor_user_id: int, enabled: bool, chart: str | None,
    money_numbers: dict[uuid.UUID, str] | None,
) -> tuple[TenantFinanceSettings, EnableResult]:
    """Buchhaltung ein-/ausschalten bzw. Vorlage wechseln (FB/1730: für das Buch ``book_id``, i. d. R.
    das Standard-Buch). Einschalten wendet die Vorlage an (fehlende Konten ergänzen), ordnet Konten ohne
    Gruppe der Hauptgruppe zu, vergibt die bestätigten Nummern der Geldkonten und setzt die Methode des
    Buchs auf ``double``. Ausschalten ändert keine Daten (das Kassenbuch läuft unverändert weiter);
    ``tenant_finance_settings`` bleibt der mandantenweite Schalter/Gate (Rückwärtskompat)."""
    from app.models.entities import FinanceBook

    settings = get_settings(db, tenant_id, lock=True)
    book = db.get(FinanceBook, book_id)
    result = EnableResult()
    if not enabled and settings is not None and settings.accounting_enabled:
        # Sicherer Weg (1.19): Ausschalten nur, wenn kein Buch mehr doppelt geführt wird. Vorher lief ein doppisches Buch
        # unsichtbar weiter (Rechnungen buchten Debitoren, Journal/Berichte gesperrt). Rückweg je Buch:
        # finance_method_back_service (Prüfliste, Jahresbeginn).
        # Bücher sperren (FOR SHARE): ein gleichzeitiges Umstellen auf doppelt kann nicht durchrutschen
        double = len(db.scalars(select(FinanceBook.id).where(
            FinanceBook.tenant_id == tenant_id, FinanceBook.method == "double", FinanceBook.is_archived.is_(False)
        ).with_for_update(read=True)).all())
        if double:
            raise LedgerError("Zuerst jedes Buch auf das Kassenbuch umstellen.", code="books_double")
    if enabled:
        chart = chart or (book.chart if book else None) or (settings.accounting_chart if settings else None)
        if book is not None:
            result = switch_book_to_double(db, book, chart=chart, money_numbers=money_numbers, actor_user_id=actor_user_id)
        elif chart not in ACCOUNTING_CHARTS:
            raise LedgerError("Vorlage fehlt", code="chart_required")
    if settings is None:
        settings = TenantFinanceSettings(tenant_id=tenant_id)
        db.add(settings)
    result.changed = bool(settings.accounting_enabled) != enabled or (enabled and settings.accounting_chart != chart)
    settings.accounting_enabled = enabled
    if enabled:
        settings.accounting_chart = chart
        if settings.accounting_enabled_at is None or result.changed:
            settings.accounting_enabled_at = datetime.now(timezone.utc)
    settings.updated_at = datetime.now(timezone.utc)
    settings.updated_by = actor_user_id
    db.flush()
    return settings, result


def switch_book_to_double(
    db: Session, book, *, chart: str | None, money_numbers: dict[uuid.UUID, str] | None, actor_user_id: int | None,
) -> EnableResult:
    """Ein Buch auf doppelte Buchhaltung umstellen (Standard-Buch über ``update_settings``, weitere Bücher über
    ``finance_method_service``, 1.19 C3): Vorlage anwenden (fehlende Konten ergänzen, Konten ohne Gruppe in die Hauptgruppe
    ihrer Art), bestätigte Nummern der Geldkonten vergeben, Methode/Kontenrahmen setzen und beim Wechsel die offenen
    Kunden- und Lieferantenrechnungen als Debitoren/Kreditoren eröffnen (``finance_open_items.open_book``). Alles vorab
    geprüft; widersprüchliche Rohdaten lehnen den ganzen Wechsel ab (``LedgerError``)."""
    result = EnableResult()
    book_id = book.id
    if chart not in ACCOUNTING_CHARTS:
        raise LedgerError("Vorlage fehlt", code="chart_required")
    # Nummern der Geldkonten zuerst prüfen (kein halber Stand)
    ensure_money_accounts(db, book_id)
    numbers: dict[int, str] = {}
    if money_numbers:
        money = {account.public_id: account for account, _name in money_accounts(db, book_id)}
        seen: set[str] = set()
        for public_id, raw in money_numbers.items():
            account = money.get(public_id)
            if account is None:
                raise LedgerError("Geldkonto nicht gefunden", code="account_not_found")
            number = validate_number(raw)
            if number is None:
                continue
            if number in seen:
                raise LedgerError("Diese Nummer ist schon vergeben.", code="number_taken")
            seen.add(number)
            ledger_service.ensure_number_free(db, book_id, number, exclude_id=account.id)
            numbers[account.id] = number
        reserved = {item.number for item in TEMPLATES[chart]}
        # Eine bestätigte Nummer darf keine Nummer der Vorlage belegen, die noch fehlt
        missing_template_numbers = reserved - set(
            db.scalars(select(LedgerAccount.number).where(LedgerAccount.book_id == book_id, LedgerAccount.number.is_not(None)))
        )
        if seen & missing_template_numbers:
            raise LedgerError("Diese Nummer ist für die Vorlage vorgesehen.", code="number_reserved")
    ledger_service.ensure_chart(db, book_id)  # Kategorien ab Werk zuerst, damit der Plan sie umnummeriert
    plan = ledger_service.template_plan(db, book_id, chart)
    result.renumbered = [(account.template_key or "", old, new) for account, old, new in plan.renumber]
    result.conflicts = list(plan.conflicts)
    result.added = ledger_service.apply_template(db, book_id, chart, plan=plan)
    result.grouped = _assign_unparented(db, book_id)
    for account_id, number in numbers.items():
        account = db.get(LedgerAccount, account_id)
        if account is not None and account.number != number:
            account.number = number
            result.numbered += 1
    # Methode/Kontenrahmen des Buchs ist ab FB die Wahrheit.
    switching = book.method != "double" or book.opening_due
    book.method = "double"
    # Wieder doppelt (nach einem Rückweg, 1.19): die Kassenbuch-Marke entfällt (Journal wieder erlaubt)
    book.cashbook_since = None
    book.chart = chart
    book.updated_by = actor_user_id
    db.flush()
    if switching:
        # Offene Kunden- und Lieferantenrechnungen als Debitoren/Kreditoren eröffnen (nur der offene Teil,
        # 1.19 Altfehler: früher nie aufgerufen). Widersprüchliche Rohdaten: ganzer Wechsel abgelehnt.
        from app.services import finance_open_items
        from app.services.invoice_ledger import LedgerSyncError

        try:
            opened = finance_open_items.open_book(db, book, actor_user_id=actor_user_id)
        except LedgerSyncError as exc:
            raise LedgerError("Offene Posten widersprüchlich", code="open_items_inconsistent") from exc
        result.opened = opened.details()
    db.flush()
    return result


# ── Kontenplan ────────────────────────────────────────────────────────────────


@dataclass
class AccountBalance:
    currency: str
    debit_rappen: int = 0
    credit_rappen: int = 0
    balance_rappen: int = 0


@dataclass
class AccountNode:
    account: LedgerAccount
    finance_account_name: str | None
    parent_public_id: uuid.UUID | None
    usage_count: int
    balances: list[AccountBalance] = field(default_factory=list)


def chart(db: Session, book_id: int, *, start: date | None, end: date | None, include_archived: bool) -> list[AccountNode]:
    """Alle Konten eines Buchs (alle Arten) mit Gruppe, Anzahl Bewegungen und Saldo im Zeitraum.

    Bilanzkonten (Aktiven, Passiven, Eigenkapital, Umbuchung) zeigen den Bestand am Ende des Zeitraums
    (Anfangsbestand + Bewegung), Ertrag/Aufwand nur die Bewegung im Zeitraum. Gruppen summieren ihre
    Unterkonten je Währung (keine Umrechnung)."""
    rows = ledger_service.balances(db, book_id, start=start, end=end)
    usage = dict(
        db.execute(
            select(LedgerLine.ledger_account_id, func.count())
            .where(LedgerLine.book_id == book_id)
            .group_by(LedgerLine.ledger_account_id)
        ).all()
    )
    public_ids = dict(db.execute(select(LedgerAccount.id, LedgerAccount.public_id).where(LedgerAccount.book_id == book_id)).all())
    nodes: dict[int, AccountNode] = {}
    for row in rows:
        account = row.account
        node = nodes.get(account.id)
        if node is None:
            node = AccountNode(
                account=account, finance_account_name=row.finance_account_name,
                parent_public_id=public_ids.get(account.parent_id) if account.parent_id else None,
                usage_count=int(usage.get(account.id, 0)),
            )
            nodes[account.id] = node
        if not row.currency or account.is_group:
            continue
        debit, credit = accounting_math.with_opening(account.kind, row.debit_rappen, row.credit_rappen, row.opening_rappen)
        if not (debit or credit):
            continue  # keine Einträge «0» (Jahre ohne Bewegung, F1-Review T2)
        node.balances.append(AccountBalance(row.currency, debit, credit, accounting_math.signed_balance(account.kind, debit, credit)))
    # Gruppen-Summen über alle Ebenen (Rechenkern accounting_math.roll_up)
    totals = accounting_math.roll_up(
        {account_id: node.account.parent_id for account_id, node in nodes.items()},
        {
            account_id: {item.currency: (item.debit_rappen, item.credit_rappen) for item in node.balances}
            for account_id, node in nodes.items() if node.balances and not node.account.is_group
        },
    )
    for group_id, by_currency in totals.items():
        group = nodes.get(group_id)
        if group is None:
            continue
        group.balances = [
            AccountBalance(currency, debit, credit, accounting_math.signed_balance(group.account.kind, debit, credit))
            for currency, (debit, credit) in sorted(by_currency.items())
        ]
    # Archivierte Konten mit Bewegung im Zeitraum bleiben sichtbar (Kennzeichen is_archived), damit die
    # sichtbaren Konten immer ihre Gruppensumme ergeben (F1-Review M1)
    result = [
        node for node in nodes.values()
        if include_archived or not node.account.is_archived or node.balances
    ]

    def sort_key(node: AccountNode):
        account = node.account
        return (account.number is None, account.number or "", account.sort_index, account.id)

    return sorted(result, key=sort_key)


def has_balance(db: Session, account_id: int) -> bool:
    """Saldo ≠ 0 über alle Jahre (je Währung)."""
    return db.scalar(
        select(LedgerLine.currency)
        .where(LedgerLine.ledger_account_id == account_id)
        .group_by(LedgerLine.currency)
        .having(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen) != 0)
        .limit(1)
    ) is not None


@dataclass
class NumberHint:
    account: LedgerAccount
    lost_number: str


def number_hints(db: Session, tenant_id: int) -> list[NumberHint]:
    """Konten, die beim Update auf 1.18 ihre doppelte Nummer verloren haben und noch keine neue tragen
    (Audit ``finance.account_numbers_deduplicated``, Migration 1700) - Hinweis im Kontenplan."""
    rows = db.execute(
        text(
            "SELECT (item->>'account_id')::bigint AS account_id, item->>'number' AS number "
            "FROM audit_log a, jsonb_array_elements(a.details_json->'accounts') AS item "
            "WHERE a.tenant_id = :tenant AND a.action = 'finance.account_numbers_deduplicated'"
        ),
        {"tenant": tenant_id},
    ).all()
    if not rows:
        return []
    lost = {row.account_id: row.number for row in rows}
    accounts = db.scalars(
        select(LedgerAccount).where(LedgerAccount.tenant_id == tenant_id, LedgerAccount.id.in_(lost), LedgerAccount.number.is_(None))
    ).all()
    return [NumberHint(account, lost[account.id]) for account in sorted(accounts, key=lambda item: item.id)]


def get_account(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID) -> LedgerAccount | None:
    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.book_id != book_id:
        return None
    return account


def _resolve_parent(
    db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID | None, *, kind: str, account_id: int | None, is_group: bool = False,
) -> int | None:
    if public_id is None:
        return None
    parent = get_account(db, tenant_id, book_id, public_id)
    if parent is None:
        raise LedgerError("Gruppe nicht gefunden", code="parent_not_found")
    if not parent.is_group:
        raise LedgerError("Das übergeordnete Konto ist keine Gruppe.", code="parent_not_group")
    if family(parent.kind) != family(kind):
        raise LedgerError("Die Gruppe gehört zu einer anderen Kontoart.", code="parent_kind_mismatch")
    if parent.is_archived:
        raise LedgerError("Die Gruppe ist archiviert.", code="parent_archived")
    # Tiefe/Zyklus (der Trigger prüft dasselbe als Rückfall)
    depth, cursor = 0, parent
    while cursor is not None:
        depth += 1
        if cursor.id == account_id or depth > MAX_DEPTH:
            raise LedgerError("Höchstens zwei Gruppen-Ebenen.", code="group_depth")
        cursor = db.get(LedgerAccount, cursor.parent_id) if cursor.parent_id else None
    # Eine Gruppe braucht unter sich Platz für mindestens eine Ebene Konten (F1-Review T1)
    below = _height(db, account_id) if account_id is not None else 0
    if is_group:
        below = max(below, 1)
    if below:
        if depth + below > MAX_DEPTH:
            raise LedgerError("Höchstens zwei Gruppen-Ebenen.", code="group_depth")
    return parent.id


def _height(db: Session, account_id: int) -> int:
    children = list(db.scalars(select(LedgerAccount.id).where(LedgerAccount.parent_id == account_id)))
    if not children:
        return 0
    has_grandchildren = db.scalar(select(LedgerAccount.id).where(LedgerAccount.parent_id.in_(children)).limit(1)) is not None
    return 2 if has_grandchildren else 1


def create_account(
    db: Session, tenant_id: int, book_id: int, *, kind: str, name: str, number: str | None, parent_id: uuid.UUID | None,
    is_group: bool, description: str | None,
) -> LedgerAccount:
    if kind not in ACCOUNT_KINDS:
        raise LedgerError("Ungültige Art", code="invalid_kind")
    if not name:
        raise LedgerError("Name fehlt", code="name_required")
    number = validate_number(number)
    ledger_service.ensure_chart(db, book_id)
    ledger_service.ensure_number_free(db, book_id, number)
    parent = _resolve_parent(db, tenant_id, book_id, parent_id, kind=kind, account_id=None, is_group=is_group)
    max_sort = db.scalar(
        select(func.max(LedgerAccount.sort_index)).where(LedgerAccount.book_id == book_id, LedgerAccount.kind == kind)
    ) or 0
    account = LedgerAccount(
        tenant_id=tenant_id, book_id=book_id, kind=kind, name=name, number=number, parent_id=parent, is_group=is_group,
        description=description or None, sort_index=int(max_sort) + 1,
    )
    db.add(account)
    db.flush()
    return account


def _is_system(account: LedgerAccount) -> bool:
    return bool(account.is_system or account.template_key in SYSTEM_KEYS)


def _is_vat_account(db: Session, account: LedgerAccount, *, include_invoices: bool) -> bool:
    """Steuerkonto eines MWST-pflichtigen Buchs (1.19 MW) bzw. auf einer Rechnung eingefroren."""
    from app.models.entities import FinanceBook, Invoice

    if db.scalar(select(FinanceBook.id).where(FinanceBook.vat_account_id == account.id, FinanceBook.vat_enabled.is_(True)).limit(1)):
        return True
    if include_invoices:
        in_book = db.scalar(select(FinanceBook.id).where(FinanceBook.vat_account_id == account.id).limit(1))
        on_invoice = db.scalar(select(Invoice.id).where(Invoice.vat_account_id == account.id).limit(1))
        return in_book is not None or on_invoice is not None
    return False


def update_account(
    db: Session, account: LedgerAccount, *, fields: set[str], name: str | None, number: str | None,
    parent_id: uuid.UUID | None, description: str | None, is_archived: bool | None,
) -> LedgerAccount:
    """Name, Nummer, Gruppe, Beschreibung, Archiv. Art und «Gruppe ja/nein» bleiben fest (neu anlegen);
    Geldkonten heissen wie im Kassenbuch (Name dort ändern)."""
    tenant_id = account.tenant_id
    book_id = account.book_id
    if "name" in fields:
        if account.finance_account_id is not None:
            raise LedgerError("Geldkonten heissen wie im Kassenbuch.", code="money_account_name")
        if not name and account.template_key is None:
            raise LedgerError("Name fehlt", code="name_required")
    if "number" in fields:
        number = validate_number(number)
        if number != account.number:
            ledger_service.ensure_number_free(db, book_id, number, exclude_id=account.id)
    new_parent = account.parent_id
    if "parent_id" in fields:
        new_parent = _resolve_parent(db, tenant_id, book_id, parent_id, kind=account.kind, account_id=account.id, is_group=account.is_group)
    if "is_archived" in fields and is_archived is not None and is_archived != account.is_archived:
        if is_archived:
            if _is_system(account):
                raise LedgerError("Systemkonten lassen sich nicht archivieren.", code="system_account")
            if account.finance_account_id is not None:
                raise LedgerError("Geldkonten werden im Kassenbuch verwaltet.", code="money_account")
            if _is_vat_account(db, account, include_invoices=False):
                raise LedgerError("Das Konto ist das Steuerkonto der MWST.", code="vat_account_in_use")
            ledger_service.ensure_not_activity_account(db, account)
            if account.is_group and db.scalar(
                select(LedgerAccount.id).where(LedgerAccount.parent_id == account.id, LedgerAccount.is_archived.is_(False)).limit(1)
            ) is not None:
                raise LedgerError("Die Gruppe enthält aktive Konten.", code="group_not_empty")
            if account.kind not in accounting_math.PERIOD_KINDS and has_balance(db, account.id):
                # Bestandskonto mit Saldo: archiviert fiele der Bestand aus Bilanz und Gruppe (F1-Review M1)
                raise LedgerError("Das Konto hat einen Saldo; erst ausgleichen, dann archivieren.", code="account_has_balance")
        else:
            ledger_service.ensure_number_free(
                db, book_id, number if "number" in fields else account.number, exclude_id=account.id
            )
    if "name" in fields:
        account.name = name or None
    if "number" in fields:
        account.number = number
    if "parent_id" in fields:
        account.parent_id = new_parent
    if "description" in fields:
        account.description = description or None
    if "is_archived" in fields and is_archived is not None:
        account.is_archived = is_archived
    db.flush()
    return account


def delete_account(db: Session, account: LedgerAccount) -> None:
    """Löschen nur ohne Buchungen, ohne Unterkonten und nie für System- und Geldkonten (sonst archivieren)."""
    if _is_system(account):
        raise LedgerError("Systemkonten lassen sich nicht löschen.", code="system_account")
    if account.finance_account_id is not None:
        raise LedgerError("Geldkonten werden im Kassenbuch verwaltet.", code="money_account")
    if db.scalar(select(LedgerAccount.id).where(LedgerAccount.parent_id == account.id).limit(1)) is not None:
        raise LedgerError("Die Gruppe enthält Konten.", code="group_not_empty")
    used = db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.category_id == account.id).limit(1))
    used = used or db.scalar(select(LedgerLine.id).where(LedgerLine.ledger_account_id == account.id).limit(1))
    if used is not None:
        raise LedgerError("Das Konto hat Buchungen; archivieren statt löschen.", code="account_in_use")
    if _is_vat_account(db, account, include_invoices=True):
        raise LedgerError("Das Konto ist das Steuerkonto der MWST.", code="vat_account_in_use")
    ledger_service.ensure_not_activity_account(db, account)
    db.delete(account)
    db.flush()
