"""Kontenrahmen-Import (F3, 1.18): eine Tabelle (CSV/XLSX) als Kontenplan übernehmen, Anfangssaldi als
Eröffnungssatz buchen. Lesen der Datei läuft über ``tabular_import`` (Sandbox-Kindprozess für XLSX,
Datei nie gespeichert). Kein neues Schema: der Import schreibt in den bestehenden Kontenplan
(``ledger_account``) und — für die Anfangssaldi — einen Eröffnungssatz (``journal_service``,
``source='opening'``). Das Protokoll läuft über den ``audit_log`` (``finance.chart_imported``).

Beträge nur als Ganzzahl in Rappen (Qualitätsregel Finanzen). Der Eröffnungssatz ist immer
ausgeglichen (Soll = Haben), der Rest geht gegen das Eröffnungskonto (``template_key='opening'``)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import FinanceBook, LedgerAccount
from app.services import accounting_service, journal_service, ledger_service
from app.services.ledger_service import LedgerError
from app.services.ledger_templates import ACCOUNT_KINDS
from app.services.tabular_import import TabularData
from app.core.swiss_date import swiss_today

# Deutsche (und englische) Spaltenwörter → Kontoart. Mehrdeutiges wird unten je Zeile geprüft.
KIND_WORDS: dict[str, str] = {
    "aktiven": "asset", "aktiva": "asset", "umlaufvermögen": "asset", "anlagevermögen": "asset", "asset": "asset",
    "passiven": "liability", "passiva": "liability", "fremdkapital": "liability", "verbindlichkeiten": "liability",
    "liability": "liability",
    "eigenkapital": "equity", "equity": "equity",
    "ertrag": "income", "erträge": "income", "einnahmen": "income", "income": "income", "revenue": "income",
    "aufwand": "expense", "aufwände": "expense", "ausgaben": "expense", "expense": "expense",
    "umbuchung": "clearing", "umbuchungen": "clearing", "clearing": "clearing",
}

# Spaltenüberschriften raten (Kleinschreibung, Teiltreffer)
_HEADER_HINTS = {
    "number": ("nummer", "konto-nr", "kontonr", "konto nr", "number", "no", "nr", "konto"),
    "name": ("bezeichnung", "name", "kontoname", "beschreibung", "title"),
    "kind": ("art", "typ", "kategorie", "kind", "type", "class"),
    "group": ("gruppe", "group", "obergruppe", "parent", "hauptgruppe"),
    "opening": ("anfangssaldo", "eröffnung", "eroeffnung", "saldo", "opening", "balance", "anfang"),
}


def guess_mapping(headers: list[str]) -> dict[str, str | None]:
    lowered = [(h, (h or "").strip().lower()) for h in headers]
    out: dict[str, str | None] = {role: None for role in _HEADER_HINTS}
    for role, hints in _HEADER_HINTS.items():
        for original, low in lowered:
            if low and any(hint == low or hint in low for hint in hints):
                out[role] = original
                break
    return out


def parse_amount_rappen(raw: str | None) -> int | None:
    """Schweizer Betragstext → Rappen (Ganzzahl). Leeres Feld → None. Trennt Tausender (' . ,),
    erkennt das Dezimalzeichen als letztes ``.``/``,`` mit 1-2 Nachkommastellen."""
    text = (raw or "").strip()
    if not text:
        return None
    text = text.replace("'", "").replace("’", "").replace(" ", "").replace(" ", "")
    negative = text.startswith("-") or (text.startswith("(") and text.endswith(")"))
    text = text.lstrip("+-").strip("()")
    # Dezimaltrenner = letztes . oder , mit ≤2 Nachkommastellen; alle anderen sind Tausendertrenner
    last_dot, last_comma = text.rfind("."), text.rfind(",")
    sep = max(last_dot, last_comma)
    if sep != -1 and len(text) - sep - 1 <= 2 and not text[sep + 1 :].strip("0123456789") == text[sep + 1 :]:
        integer = text[:sep].replace(".", "").replace(",", "")
        fraction = text[sep + 1 :]
    else:
        integer, fraction = text.replace(".", "").replace(",", ""), ""
    integer = integer or "0"
    if not integer.isdigit() or (fraction and not fraction.isdigit()):
        raise ValueError("Betrag nicht lesbar")
    try:
        rappen = int(integer) * 100 + int((fraction + "00")[:2] or "0")
    except (ValueError, InvalidOperation) as exc:
        raise ValueError("Betrag nicht lesbar") from exc
    return -rappen if negative else rappen


def _cell(row: dict[str, str], column: str | None) -> str:
    if not column:
        return ""
    return (row.get(column) or "").strip()


@dataclass
class ImportRow:
    number: str | None
    name: str
    kind: str | None
    group: str | None
    opening_rappen: int | None
    error: str | None = None


@dataclass
class ImportPreview:
    columns: list[str]
    suggested: dict[str, str | None]
    rows: list[ImportRow]
    valid_count: int
    error_count: int
    opening_balance_rappen: int


def _parse_rows(table: TabularData, mapping: dict[str, str | None]) -> list[ImportRow]:
    rows: list[ImportRow] = []
    for raw in table.as_dicts():
        name = _cell(raw, mapping.get("name"))
        number_text = _cell(raw, mapping.get("number"))
        kind_text = _cell(raw, mapping.get("kind")).lower()
        group = _cell(raw, mapping.get("group")) or None
        opening_text = _cell(raw, mapping.get("opening"))
        if not name and not number_text and not opening_text:
            continue  # ganz leere Zeile
        error: str | None = None
        number: str | None = None
        try:
            number = ledger_service.validate_number(number_text or None)
        except LedgerError:
            error = "invalid_number"
        kind = KIND_WORDS.get(kind_text) if kind_text else None
        if kind_text and kind is None and kind_text in ACCOUNT_KINDS:
            kind = kind_text
        opening_rappen: int | None = None
        if opening_text:
            try:
                opening_rappen = parse_amount_rappen(opening_text)
            except ValueError:
                error = error or "invalid_amount"
        if not name:
            error = error or "name_required"
        elif kind is None:
            error = error or "kind_required"
        rows.append(ImportRow(number, name, kind, group, opening_rappen, error))
    return rows


def preview(table: TabularData, mapping: dict[str, str | None] | None) -> ImportPreview:
    suggested = guess_mapping(table.headers)
    effective = {**suggested, **{k: v for k, v in (mapping or {}).items() if v}} if mapping else suggested
    rows = _parse_rows(table, effective)
    valid = [r for r in rows if r.error is None]
    # Gegenbuchung aufs Eröffnungskonto = Soll-Überhang der Konten (genau wie ``apply``): Aktiven/Aufwand
    # mit +, alle übrigen Arten (inkl. Umbuchung) mit − (sonst liefe Vorschau ≠ gebuchter Eröffnungssatz).
    opening = sum(r.opening_rappen or 0 for r in valid if r.kind in ("asset", "expense")) - sum(
        r.opening_rappen or 0 for r in valid if r.kind not in ("asset", "expense")
    )
    return ImportPreview(
        columns=list(table.headers), suggested=suggested, rows=rows,
        valid_count=len(valid), error_count=len(rows) - len(valid), opening_balance_rappen=opening,
    )


@dataclass
class ImportResult:
    accounts_created: int = 0
    opening_entry: bool = False
    opening_balance_rappen: int = 0
    skipped: int = 0


def _opening_account(db: Session, book_id: int) -> LedgerAccount | None:
    return db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.book_id == book_id, LedgerAccount.template_key == "opening",
            LedgerAccount.is_group.is_(False),
        ).limit(1)
    )


def _ensure_group(
    db: Session, tenant_id: int, book_id: int, *, label: str, kind: str, cache: dict[str, LedgerAccount]
) -> int | None:
    key = label.strip().lower()
    if not key:
        return None
    if key in cache:
        return cache[key].id
    existing = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.book_id == book_id, LedgerAccount.is_group.is_(True),
        ).where((LedgerAccount.name == label) | (LedgerAccount.number == label))
    )
    if existing is None:
        existing = accounting_service.create_account(
            db, tenant_id, book_id, kind=kind, name=label, number=None, parent_id=None, is_group=True, description=None,
        )
    cache[key] = existing
    return existing.id


def apply(
    db: Session, tenant_id: int, book: FinanceBook, table: TabularData, mapping: dict[str, str | None],
    *, book_opening: bool, opening_date: date | None, actor_user_id: int,
) -> ImportResult:
    """Übernimmt die gültigen Zeilen als Konten und bucht die Anfangssaldi als Eröffnungssatz. Prüft
    erst (ungültige Zeilen und Nummernkonflikte brechen vor jeder Änderung ab)."""
    rows = _parse_rows(table, mapping)
    valid = [r for r in rows if r.error is None]
    if not valid:
        raise LedgerError("Keine gültigen Zeilen zum Übernehmen.", code="no_valid_rows")
    ledger_service.ensure_chart(db, book.id)
    result = ImportResult(skipped=len(rows) - len(valid))
    group_cache: dict[str, LedgerAccount] = {}
    created: list[tuple[LedgerAccount, int | None]] = []
    for row in valid:
        parent_id = None
        if row.group:
            group = db.get(LedgerAccount, _ensure_group(db, tenant_id, book.id, label=row.group, kind=row.kind, cache=group_cache))
            parent_id = group.public_id if group else None
        account = accounting_service.create_account(
            db, tenant_id, book.id, kind=row.kind, name=row.name, number=row.number,
            parent_id=parent_id, is_group=False, description=None,
        )
        result.accounts_created += 1
        created.append((account, row.opening_rappen))

    openings = [(account, amount) for account, amount in created if amount]
    if book_opening and openings:
        opening_account = _opening_account(db, book.id)
        if opening_account is None:
            raise LedgerError("Kein Eröffnungskonto im Kontenrahmen.", code="no_opening_account")
        lines = []
        running = 0  # Soll − Haben der Konten-Zeilen; das Eröffnungskonto gleicht aus
        for account, amount in openings:
            if account.kind in ("asset", "expense"):
                debit, credit = (amount, 0) if amount > 0 else (0, -amount)
            else:
                debit, credit = (0, amount) if amount > 0 else (-amount, 0)
            running += debit - credit
            lines.append(SimpleNamespace(account_id=account.public_id, debit_rappen=debit, credit_rappen=credit, text=None, event_id=None))
        # Gegenbuchung aufs Eröffnungskonto: Soll = Haben
        if running > 0:
            lines.append(SimpleNamespace(account_id=opening_account.public_id, debit_rappen=0, credit_rappen=running, text=None, event_id=None))
        elif running < 0:
            lines.append(SimpleNamespace(account_id=opening_account.public_id, debit_rappen=-running, credit_rappen=0, text=None, event_id=None))
        if len(lines) >= 2:
            journal_service.create_journal(
                db, tenant_id, book.id, actor_user_id=actor_user_id,
                entry_date=opening_date or swiss_today(), description="Eröffnungsbilanz (Import)",
                source="opening", lines=lines,
            )
            result.opening_entry = True
            # Betrag der Gegenbuchung aufs Eröffnungskonto (vorzeichenbehaftet) - dieselbe Kennzahl wie
            # in der Vorschau (``ImportPreview.opening_balance_rappen``), damit beide übereinstimmen.
            result.opening_balance_rappen = running
    db.flush()
    return result
