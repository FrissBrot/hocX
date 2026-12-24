"""Anlagegüter und ihre Abschreibungen (1.18 Paket 4, Migration 1900).

Nur in doppischen Büchern (``finance_book.method = 'double'``). Eine Anlage wird linear über die
Nutzungsdauer abgeschrieben; der Plan (Soll je Jahr, Buchwert, bereits gebucht) rechnet
``depreciation_math.plan`` – die Buchungen stehen in ``finance_asset_depreciation``.

Buchung je Jahr: eine Journalbuchung «Soll Abschreibungsaufwand / Haben Anlagekonto» über den
bestehenden Journalweg (``journal_service.create_journal``, Quelle ``journal``), damit Jahressperre
(HX001), Soll=Haben (HX004) und Gruppen-Schutz (HX005) der Datenbank automatisch greifen. Je Anlage
und Jahr höchstens eine aktive Buchung (Teilindex ``uq_finance_asset_depreciation_year``) → kein
Doppelbuchen. Korrigiert wird per Storno der Journalbuchung (``journal_service.reverse_journal``),
danach ist das Jahr wieder buchbar.

Alle Beträge sind Rappen-Ganzzahlen. Alle Funktionen prüfen erst vollständig und ändern dann;
Ablehnungen sind :class:`AssetError` mit ``code`` (Route: 404/409/422).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.swiss_date import swiss_today
from app.models.entities import FinanceAsset, FinanceAssetDepreciation, FinanceBook, LedgerAccount, LedgerEntry, LedgerLine
from app.schemas.journal import JournalLineWrite
from app.services import depreciation_math, fiscal_year_service, journal_service, public_id_service
from app.services.ledger_service import LedgerError


class AssetError(ValueError):
    """Erwartete, kuratierte Ablehnung (Route übersetzt ``finances.assets.errors.<code>``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


# ── Auflösung / Validierung ─────────────────────────────────────────────────────


def require_double_book(db: Session, tenant_id: int, book_id: int) -> FinanceBook:
    """Buch des Mandanten laden und sicherstellen, dass es doppisch ist (sonst keine Abschreibung)."""
    book = db.scalar(select(FinanceBook).where(FinanceBook.id == book_id, FinanceBook.tenant_id == tenant_id))
    if book is None:
        raise AssetError("Buch nicht gefunden", code="book_not_found")
    if book.method != "double":
        raise AssetError("Abschreibungen gibt es nur in der doppelten Buchhaltung.", code="not_double_book")
    return book


def _resolve_account(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID, *, expect: str) -> LedgerAccount:
    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.book_id != book_id:
        raise AssetError("Konto nicht gefunden", code="account_not_found")
    if account.is_group:
        raise AssetError("Gruppen tragen keine Buchungen.", code="account_is_group")
    if account.is_archived:
        raise AssetError("Das Konto ist archiviert.", code="account_archived")
    if expect == "asset":
        if account.kind != "asset" or account.finance_account_id is not None:
            raise AssetError("Das Anlagekonto muss ein Aktivkonto ohne Geldkonto sein.", code="asset_account_invalid")
    elif expect == "expense":
        if account.kind != "expense":
            raise AssetError("Das Abschreibungskonto muss ein Aufwandkonto sein.", code="depreciation_account_invalid")
    return account


# ── Lesen ─────────────────────────────────────────────────────────────────────


def list_assets(db: Session, book_id: int, *, include_archived: bool = False) -> list[FinanceAsset]:
    query = select(FinanceAsset).where(FinanceAsset.book_id == book_id)
    if not include_archived:
        query = query.where(FinanceAsset.is_archived.is_(False))
    return list(db.scalars(query.order_by(FinanceAsset.is_archived, FinanceAsset.sort_index, FinanceAsset.id)))


def get_asset(db: Session, tenant_id: int, public_id: uuid.UUID) -> FinanceAsset | None:
    return public_id_service.get_by_public_id(db, FinanceAsset, public_id, tenant_id=tenant_id)


def _active_depreciations(db: Session, asset_id: int) -> list[FinanceAssetDepreciation]:
    return list(
        db.scalars(
            select(FinanceAssetDepreciation)
            .where(FinanceAssetDepreciation.asset_id == asset_id, FinanceAssetDepreciation.reversed_at.is_(None))
            .order_by(FinanceAssetDepreciation.fiscal_period_year)
        )
    )


@dataclass
class PeriodView:
    year: int
    depreciation_rappen: int
    opening_rappen: int
    closing_rappen: int
    booked: bool
    booked_rappen: int
    booked_entry_public_id: uuid.UUID | None
    booked_entry_number: int | None
    year_closed: bool
    can_book: bool


@dataclass
class AssetSummary:
    booked_total_rappen: int
    residual_rappen: int
    fully_depreciated: bool
    next_bookable_year: int | None


def build_plan(db: Session, asset: FinanceAsset, *, today: date | None = None) -> list[PeriodView]:
    """Abschreibungsplan einer Anlage mit Soll je Jahr und tatsächlich gebuchtem Stand. ``can_book``
    ist wahr, wenn das Jahr offen ist, noch nicht gebucht, der Plan für das Jahr > 0 Rappen vorsieht,
    die Anlage nicht archiviert und das Jahr nicht in der Zukunft liegt."""
    today = today or swiss_today()
    periods = depreciation_math.plan(
        asset.acquisition_value_rappen, asset.useful_life_years, asset.acquisition_date,
        first_year_mode=asset.first_year_mode,
    )
    closed_until = fiscal_year_service.closed_until(db, asset.book_id)
    booked_by_year: dict[int, FinanceAssetDepreciation] = {d.fiscal_period_year: d for d in _active_depreciations(db, asset.id)}
    entry_numbers: dict[int, tuple[uuid.UUID, int | None]] = {}
    entry_ids = [d.ledger_entry_id for d in booked_by_year.values() if d.ledger_entry_id is not None]
    if entry_ids:
        entry_numbers = {
            row.id: (row.public_id, row.entry_number)
            for row in db.execute(select(LedgerEntry.id, LedgerEntry.public_id, LedgerEntry.entry_number).where(LedgerEntry.id.in_(entry_ids)))
        }
    views: list[PeriodView] = []
    for period in periods:
        booked = booked_by_year.get(period.year)
        year_end = date(period.year, 12, 31)
        year_closed = closed_until is not None and year_end <= closed_until
        entry_ref = entry_numbers.get(booked.ledger_entry_id) if booked and booked.ledger_entry_id else None
        can_book = (
            booked is None
            and not year_closed
            and period.depreciation_rappen > 0
            and not asset.is_archived
            and period.year <= today.year
        )
        views.append(
            PeriodView(
                year=period.year,
                depreciation_rappen=period.depreciation_rappen,
                opening_rappen=period.opening_rappen,
                closing_rappen=period.closing_rappen,
                booked=booked is not None,
                booked_rappen=booked.amount_rappen if booked else 0,
                booked_entry_public_id=entry_ref[0] if entry_ref else None,
                booked_entry_number=entry_ref[1] if entry_ref else None,
                year_closed=year_closed,
                can_book=can_book,
            )
        )
    return views


def summarize(views: list[PeriodView], acquisition_value_rappen: int) -> AssetSummary:
    booked_total = sum(v.booked_rappen for v in views)
    residual = acquisition_value_rappen - booked_total
    next_year = next((v.year for v in views if v.can_book), None)
    return AssetSummary(
        booked_total_rappen=booked_total,
        residual_rappen=residual,
        fully_depreciated=residual == 0,
        next_bookable_year=next_year,
    )


# ── Schreiben: Anlage ───────────────────────────────────────────────────────────


def create_asset(
    db: Session, tenant_id: int, book_id: int, *, actor_user_id: int,
    name: str, acquisition_value_rappen: int, acquisition_date: date, useful_life_years: int,
    asset_account_id: uuid.UUID, depreciation_account_id: uuid.UUID, first_year_mode: str, description: str | None,
) -> FinanceAsset:
    require_double_book(db, tenant_id, book_id)
    asset_account = _resolve_account(db, tenant_id, book_id, asset_account_id, expect="asset")
    depreciation_account = _resolve_account(db, tenant_id, book_id, depreciation_account_id, expect="expense")
    max_sort = db.scalar(select(func.max(FinanceAsset.sort_index)).where(FinanceAsset.book_id == book_id)) or 0
    asset = FinanceAsset(
        tenant_id=tenant_id, book_id=book_id, name=name, acquisition_value_rappen=acquisition_value_rappen,
        acquisition_date=acquisition_date, useful_life_years=useful_life_years, method="linear",
        first_year_mode=first_year_mode, asset_account_id=asset_account.id,
        depreciation_account_id=depreciation_account.id, description=description, sort_index=int(max_sort) + 1,
        created_by=actor_user_id, updated_by=actor_user_id,
    )
    db.add(asset)
    db.flush()
    return asset


def _has_bookings(db: Session, asset_id: int) -> bool:
    return db.scalar(select(FinanceAssetDepreciation.id).where(FinanceAssetDepreciation.asset_id == asset_id).limit(1)) is not None


def update_asset(
    db: Session, tenant_id: int, asset: FinanceAsset, *, fields: set[str], actor_user_id: int,
    name: str | None = None, acquisition_value_rappen: int | None = None, acquisition_date: date | None = None,
    useful_life_years: int | None = None, asset_account_id: uuid.UUID | None = None,
    depreciation_account_id: uuid.UUID | None = None, first_year_mode: str | None = None,
    description: str | None = None, is_archived: bool | None = None,
) -> FinanceAsset:
    """Anlage ändern. Name, Beschreibung und Archiv immer; die finanzrelevanten Felder nur, solange
    keine aktive Buchung besteht (sonst HX014; der Dienst lehnt vorher freundlich ab)."""
    financial = {"acquisition_value_rappen", "acquisition_date", "useful_life_years", "asset_account_id", "depreciation_account_id", "first_year_mode"}
    changes_financial = bool(fields & financial)
    if changes_financial and _active_depreciations(db, asset.id):
        raise AssetError("Für diese Anlage wurde bereits abgeschrieben.", code="asset_in_use")
    if "name" in fields and name is not None:
        asset.name = name
    if "description" in fields:
        asset.description = description
    if "is_archived" in fields and is_archived is not None:
        asset.is_archived = is_archived
    if "acquisition_value_rappen" in fields and acquisition_value_rappen is not None:
        asset.acquisition_value_rappen = acquisition_value_rappen
    if "acquisition_date" in fields and acquisition_date is not None:
        asset.acquisition_date = acquisition_date
    if "useful_life_years" in fields and useful_life_years is not None:
        asset.useful_life_years = useful_life_years
    if "first_year_mode" in fields and first_year_mode is not None:
        asset.first_year_mode = first_year_mode
    if "asset_account_id" in fields and asset_account_id is not None:
        asset.asset_account_id = _resolve_account(db, tenant_id, asset.book_id, asset_account_id, expect="asset").id
    if "depreciation_account_id" in fields and depreciation_account_id is not None:
        asset.depreciation_account_id = _resolve_account(db, tenant_id, asset.book_id, depreciation_account_id, expect="expense").id
    asset.updated_by = actor_user_id
    asset.updated_at = datetime.now(UTC)
    asset.lock_version = asset.lock_version + 1
    db.flush()
    return asset


def delete_asset(db: Session, asset: FinanceAsset) -> None:
    """Anlage löschen – nur ohne jede (auch stornierte) Buchung, sonst archivieren."""
    if _has_bookings(db, asset.id):
        raise AssetError("Für diese Anlage bestehen Buchungen; bitte archivieren.", code="asset_has_bookings")
    db.delete(asset)
    db.flush()


# ── Schreiben: Abschreibung buchen / stornieren ──────────────────────────────────


def _account_public_id(db: Session, account_id: int) -> uuid.UUID:
    return db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.id == account_id))


@dataclass
class BookResult:
    depreciation: FinanceAssetDepreciation
    entry: LedgerEntry


def book_year(
    db: Session, tenant_id: int, asset: FinanceAsset, year: int, *, actor_user_id: int, today: date | None = None
) -> BookResult:
    """Die planmässige Abschreibung eines Jahres als Journalbuchung erfassen (idempotent je Jahr)."""
    today = today or swiss_today()
    if asset.is_archived:
        raise AssetError("Die Anlage ist archiviert.", code="asset_archived")
    require_double_book(db, tenant_id, asset.book_id)
    periods = depreciation_math.plan(
        asset.acquisition_value_rappen, asset.useful_life_years, asset.acquisition_date, first_year_mode=asset.first_year_mode
    )
    period = next((p for p in periods if p.year == year), None)
    if period is None:
        raise AssetError("Für dieses Jahr sieht der Plan keine Abschreibung vor.", code="year_not_in_plan")
    if period.year > today.year:
        raise AssetError("Ein künftiges Jahr lässt sich nicht abschreiben.", code="future_year")
    if period.depreciation_rappen <= 0:
        raise AssetError("Für dieses Jahr ist nichts abzuschreiben.", code="nothing_to_book")
    if db.scalar(
        select(FinanceAssetDepreciation.id).where(
            FinanceAssetDepreciation.asset_id == asset.id,
            FinanceAssetDepreciation.fiscal_period_year == year,
            FinanceAssetDepreciation.reversed_at.is_(None),
        )
    ) is not None:
        raise AssetError("Dieses Jahr ist bereits abgeschrieben.", code="already_booked")
    amount = period.depreciation_rappen
    entry_date = date(year, 12, 31)
    # Jahressperre sauber vorab prüfen (DB-Trigger HX001 bleibt der Rückfall).
    closed_until = fiscal_year_service.closed_until(db, asset.book_id)
    if closed_until is not None and entry_date <= closed_until:
        raise AssetError("Das Geschäftsjahr ist abgeschlossen.", code="fiscal_year_closed")
    debit_account = _account_public_id(db, asset.depreciation_account_id)  # Soll Abschreibungsaufwand
    credit_account = _account_public_id(db, asset.asset_account_id)  # Haben Anlagekonto
    lines = [
        JournalLineWrite(account_id=debit_account, debit_rappen=amount, credit_rappen=0),
        JournalLineWrite(account_id=credit_account, debit_rappen=0, credit_rappen=amount),
    ]
    entry = journal_service.create_journal(
        db, tenant_id, asset.book_id, actor_user_id=actor_user_id, entry_date=entry_date,
        description=f"Abschreibung {asset.name} {year}", source="journal", lines=lines,
    )
    depreciation = FinanceAssetDepreciation(
        tenant_id=tenant_id, book_id=asset.book_id, asset_id=asset.id, fiscal_period_year=year,
        amount_rappen=amount, ledger_entry_id=entry.id, created_by=actor_user_id,
    )
    db.add(depreciation)
    db.flush()
    return BookResult(depreciation=depreciation, entry=entry)


def book_due_years(
    db: Session, tenant_id: int, asset: FinanceAsset, *, actor_user_id: int, today: date | None = None
) -> list[int]:
    """Alle bis heute fälligen, offenen und noch nicht gebuchten Jahre nachbuchen (Sammelaktion
    «Abschreibung buchen»). Geschlossene Jahre und 0-Rappen-Perioden werden übersprungen."""
    today = today or swiss_today()
    booked: list[int] = []
    for view in build_plan(db, asset, today=today):
        if view.can_book:
            book_year(db, tenant_id, asset, view.year, actor_user_id=actor_user_id, today=today)
            booked.append(view.year)
    return booked


def reverse_year(
    db: Session, tenant_id: int, asset: FinanceAsset, year: int, *, reason: str, actor_user_id: int
) -> LedgerEntry:
    """Eine gebuchte Jahres-Abschreibung stornieren: Gegenbuchung im Journal, danach ist das Jahr
    wieder buchbar. Ein Storno in einem abgeschlossenen Jahr scheitert an HX001 (Journalweg)."""
    depreciation = db.scalar(
        select(FinanceAssetDepreciation).where(
            FinanceAssetDepreciation.asset_id == asset.id,
            FinanceAssetDepreciation.fiscal_period_year == year,
            FinanceAssetDepreciation.reversed_at.is_(None),
        ).with_for_update()
    )
    if depreciation is None:
        raise AssetError("Für dieses Jahr gibt es keine aktive Abschreibung.", code="not_booked")
    if depreciation.ledger_entry_id is None:
        raise AssetError("Die Buchung fehlt.", code="entry_missing")
    entry = db.get(LedgerEntry, depreciation.ledger_entry_id)
    if entry is None:
        raise AssetError("Die Buchung fehlt.", code="entry_missing")
    closed_until = fiscal_year_service.closed_until(db, asset.book_id)
    if closed_until is not None and entry.entry_date <= closed_until:
        raise AssetError("Das Geschäftsjahr ist abgeschlossen.", code="fiscal_year_closed")
    reversal = journal_service.reverse_journal(
        db, tenant_id, asset.book_id, actor_user_id=actor_user_id, entry_public_id=entry.public_id, reason=reason
    )
    depreciation.reversal_entry_id = reversal.id
    depreciation.reversed_at = datetime.now(UTC)
    db.flush()
    return reversal


# ── Integritätsprüfung (Qualitätsregel Finanzen) ────────────────────────────────


@dataclass
class DepreciationMismatch:
    asset_id: int
    year: int
    reason: str
    booked_rappen: int
    entry_rappen: int


def depreciation_consistency(db: Session, tenant_id: int) -> list[DepreciationMismatch]:
    """Je aktiver Jahresbuchung: der gebuchte Betrag entspricht der Journalbuchung (Soll auf dem
    Abschreibungskonto = Haben auf dem Anlagekonto = ``amount_rappen``), und die Summe der aktiven
    Abschreibungen je Anlage übersteigt nie den Anschaffungswert. Eine Abweichung darf nie vorkommen
    (Integritätsprüfung; nie still korrigieren)."""
    mismatches: list[DepreciationMismatch] = []
    rows = list(
        db.scalars(
            select(FinanceAssetDepreciation).where(
                FinanceAssetDepreciation.tenant_id == tenant_id, FinanceAssetDepreciation.reversed_at.is_(None)
            )
        )
    )
    assets = {a.id: a for a in db.scalars(select(FinanceAsset).where(FinanceAsset.tenant_id == tenant_id))}
    for row in rows:
        asset = assets.get(row.asset_id)
        if asset is None:
            mismatches.append(DepreciationMismatch(row.asset_id, row.fiscal_period_year, "asset_missing", row.amount_rappen, 0))
            continue
        if row.ledger_entry_id is None:
            mismatches.append(DepreciationMismatch(row.asset_id, row.fiscal_period_year, "entry_missing", row.amount_rappen, 0))
            continue
        debit = db.scalar(
            select(func.coalesce(func.sum(LedgerLine.debit_rappen), 0)).where(
                LedgerLine.entry_id == row.ledger_entry_id,
                LedgerLine.ledger_account_id == asset.depreciation_account_id,
            )
        )
        credit = db.scalar(
            select(func.coalesce(func.sum(LedgerLine.credit_rappen), 0)).where(
                LedgerLine.entry_id == row.ledger_entry_id,
                LedgerLine.ledger_account_id == asset.asset_account_id,
            )
        )
        if int(debit) != row.amount_rappen or int(credit) != row.amount_rappen:
            mismatches.append(DepreciationMismatch(row.asset_id, row.fiscal_period_year, "entry_amount", row.amount_rappen, int(debit)))
            continue
        # Wurde die Journalbuchung ausserhalb der Anlage storniert (direkt im Journal), bleibt die
        # Abschreibungs-Zeile fälschlich aktiv. Das Storno über die Anlage setzt reversed_at und fällt
        # hier gar nicht erst durch (reversed_at IS NULL). Melden, nie still korrigieren.
        if db.scalar(select(LedgerEntry.id).where(LedgerEntry.reversal_of_entry_id == row.ledger_entry_id).limit(1)) is not None:
            mismatches.append(DepreciationMismatch(row.asset_id, row.fiscal_period_year, "entry_reversed_in_journal", row.amount_rappen, 0))
    # Summe je Anlage <= Anschaffungswert
    totals: dict[int, int] = {}
    for row in rows:
        totals[row.asset_id] = totals.get(row.asset_id, 0) + row.amount_rappen
    for asset_id, total in totals.items():
        asset = assets.get(asset_id)
        if asset is not None and total > asset.acquisition_value_rappen:
            mismatches.append(DepreciationMismatch(asset_id, 0, "over_depreciated", total, asset.acquisition_value_rappen))
    return mismatches
