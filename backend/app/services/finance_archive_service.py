"""Finanz-Archiv (1.19 B0): Stapel lesen, prüfen, ablegen, ersetzen, löschen und auswerten.

Strikt getrennt von der Buchhaltung: dieses Modul schreibt nur ``finance_archive_batch``/``finance_archive_entry`` und
liest ``finance_book``, ``fiscal_year``, ``ledger_account`` (Kontovorschlag) sowie - nur zur Information «für dieses
Jahr gibt es schon Buchungen» - die Zahl der Hauptbuch-Buchungen. Es ruft nie ``journal_service``/``ledger_service``
und legt keine Geschäftsjahre an (ein angelegtes Altjahr würde den Abschluss der echten Jahre blockieren).

Geschäftsjahr je Datum (``year_bounds``): ein vorhandenes Geschäftsjahr des Buchs, das den Tag enthält, sonst der Zyklus
mit dem heutigen Stichtag der Organisation (dieselbe Regel und Beschriftung wie ``fiscal_year_service.ensure_years``;
ein abweichendes Geschäftsjahr wie 01.08.–31.07. ergibt «2019/2020»).

Mandantentrennung: jede Abfrage filtert ``tenant_id`` (RLS zusätzlich); Stapel werden über ``public_id`` UND Mandant
aufgelöst, Konten nur aus dem gewählten Buch angenommen (der Trigger prüft es noch einmal).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import delete, func, select, text as sql
from sqlalchemy.orm import Session

from app.core.cycle_utils import cycle_bounds, get_cycle_year
from app.models.entities import FinanceBook, FiscalYear, LedgerAccount
from app.models.finance_archive_entities import FinanceArchiveBatch, FinanceArchiveEntry
from app.services import fiscal_year_service
from app.services import finance_archive_import as parser
from app.services.bank_import import csv_statement
from app.services.tabular_import import detect_format

KIND_RETENTION = "finance_archive"
MAX_FILENAME = 255


class ArchiveError(ValueError):
    """Erwartete Ablehnung (Route: 409/422 mit ``code``; Frontend ``finances.archive.errors.<code>``)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# ── Geschäftsjahr ────────────────────────────────────────────────────────────────────────


def year_bounds(db: Session, tenant_id: int, book: FinanceBook) -> parser.YearOf:
    """Funktion Datum -> (Beginn, Ende, Bezeichnung) des Geschäftsjahrs dieses Buchs, ohne etwas anzulegen."""
    years = list(db.scalars(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.tenant_id == tenant_id)
                            .order_by(FiscalYear.start_date)))
    cfg = fiscal_year_service.primary_cycle(db, tenant_id)
    reset_month, reset_day = fiscal_year_service._reset_of(cfg)
    cache: dict[date, tuple[date, date, str]] = {}

    def of(day: date) -> tuple[date, date, str]:
        if day in cache:
            return cache[day]
        found = next(((y.start_date, y.end_date, y.label) for y in years if y.start_date <= day <= y.end_date), None)
        if found is None:
            start, end = cycle_bounds(get_cycle_year(day, reset_month, reset_day), reset_month, reset_day)
            # Wie ensure_years: nie in ein bestehendes Geschäftsjahr hineinragen (Übergangsjahr nach Stichtag-Wechsel)
            before = [y.start_date for y in years if y.start_date > day]
            after = [y.end_date for y in years if y.end_date < day]
            if before and end >= min(before):
                end = min(before) - timedelta(days=1)
            if after and start <= max(after):
                start = max(after) + timedelta(days=1)
            found = (start, end, fiscal_year_service._label(cfg, start, end))
        cache[day] = found
        return found

    return of


# ── Lesen ────────────────────────────────────────────────────────────────────────────────


def read_table(db: Session, tenant_id: int, book: FinanceBook, data: bytes, filename: str | None, column_map: dict | None, *,
               date_format: str | None, decimal: str | None, forced_year: date | None,
               undated_year: date | None = None) -> parser.ArchiveTable:
    """Datei lesen und nach Zuordnung auswerten. ``forced_year`` = Beginn eines Geschäftsjahrs (alle Zeilen dorthin,
    nur noch für API-Aufrufer; die Oberfläche legt jede Zeile ins Jahr ihres Datums). ``undated_year`` = Beginn des
    Geschäftsjahrs für Daten ohne Jahr (``finance_archive_import._resolve_partials``)."""
    source_format = detect_format(data, filename)
    headers, body, header_row = csv_statement.read_table(data, filename)
    year_of = year_bounds(db, tenant_id, book)

    def exact(start: date | None) -> tuple[date, date, str] | None:
        if start is None:
            return None
        bounds = year_of(start)
        if bounds[0] != start:
            raise ArchiveError("year_invalid", "Das gewählte Geschäftsjahr passt nicht zum Buch.")
        return bounds

    return parser.build(headers, body, header_row, column_map, year_of=year_of, source_format=source_format,
                        date_format=date_format, decimal=decimal, forced_year=exact(forced_year),
                        undated_year=exact(undated_year))


# Wahl «Geschäftsjahr für Daten ohne Jahr»: vom nächsten Jahr bis so weit zurück (alte Kassenbücher)
UNDATED_CHOICE_YEARS = 40


def undated_year_options(db: Session, tenant_id: int, book: FinanceBook, today: date) -> list[tuple[date, date, str]]:
    """Geschäftsjahre zur Wahl für Daten ohne Jahr, neuestes zuerst (je Kalenderjahr das Jahr, das den 1. Januar
    enthält; so kommt bei abweichendem Vereinsjahr jedes Geschäftsjahr genau einmal vor)."""
    year_of = year_bounds(db, tenant_id, book)
    seen: dict[date, tuple[date, date, str]] = {}
    for year in range(today.year + 1, max(parser.MIN_YEAR, today.year - UNDATED_CHOICE_YEARS) - 1, -1):
        bounds = year_of(date(year, 1, 1))
        seen.setdefault(bounds[0], bounds)
    return sorted(seen.values(), key=lambda b: b[0], reverse=True)


# ── Kontovorschlag ───────────────────────────────────────────────────────────────────────


def accounts(db: Session, tenant_id: int, book_id: int) -> list[LedgerAccount]:
    """Ertrags-/Aufwandskonten des heutigen Kontenplans (Blattkonten, nicht archiviert) - Ziel des Vorschlags."""
    return list(db.scalars(
        select(LedgerAccount).where(
            LedgerAccount.tenant_id == tenant_id, LedgerAccount.book_id == book_id, LedgerAccount.kind.in_(("income", "expense")),
            LedgerAccount.is_group.is_(False), LedgerAccount.is_archived.is_(False),
        ).order_by(LedgerAccount.kind, LedgerAccount.number.nulls_last(), LedgerAccount.name)
    ))


def _tokens(value: str) -> set[str]:
    return {word for word in parser.fold(value).split() if len(word) >= 3}


def account_words(account: LedgerAccount) -> str:
    """Name eines Kontos für den Vergleich: eigener Name, sonst der Vorlagen-Schlüssel (Vorlagenkonten haben keinen
    Namen in der DB, die Oberfläche übersetzt ``template_key``; sie schlägt mit den übersetzten Namen zusätzlich vor)."""
    return account.name or (account.template_key or "").replace("_", " ")


@dataclass(frozen=True)
class AccountKey:
    """Vorberechnete Vergleichsform eines Kontos (einmal je Vorschau, nicht je Kategorie)."""

    account: LedgerAccount
    folded: str
    number: str
    words: frozenset[str]


def account_keys(options: list[LedgerAccount]) -> list[AccountKey]:
    return [AccountKey(a, parser.fold(account_words(a)), parser.fold(a.number or ""), frozenset(_tokens(account_words(a))))
            for a in options]


def suggest_account(category: str, income: int, expense: int, options: list[LedgerAccount] | list[AccountKey]) -> LedgerAccount | None:
    """Vorschlag für eine Kategorie (nur Vorschlag, die Person bestätigt oder lässt leer): gleicher Name (gefaltet) oder
    gleiche Kontonummer; sonst das Konto mit den meisten gemeinsamen Wörtern (mind. eines, Wörter ab 3 Zeichen), bei
    Gleichstand die Art passend zur Richtung (mehr Ausgaben -> Aufwand). Kein Treffer -> leer."""
    key = parser.fold(category)
    if not key:
        return None
    preferred = "expense" if expense > income else "income"
    keys = options if options and isinstance(options[0], AccountKey) else account_keys(list(options))  # type: ignore[arg-type]
    exact = [k.account for k in keys if k.folded == key or (k.number and k.number == key)]
    if exact:
        return sorted(exact, key=lambda a: a.kind != preferred)[0]
    words = _tokens(category)
    best: tuple[int, bool, LedgerAccount] | None = None
    for k in keys:
        shared = len(words & k.words)
        if shared == 0:
            continue
        score = (shared, k.account.kind == preferred)
        if best is None or score > best[:2]:
            best = (*score, k.account)
    return best[2] if best else None


# ── Bestand ──────────────────────────────────────────────────────────────────────────────


def existing_batches(db: Session, tenant_id: int, book_id: int) -> dict[date, FinanceArchiveBatch]:
    return {b.year_start: b for b in db.scalars(select(FinanceArchiveBatch).where(
        FinanceArchiveBatch.tenant_id == tenant_id, FinanceArchiveBatch.book_id == book_id))}


def row_counts(db: Session, tenant_id: int, batch_ids: list[int]) -> dict[int, tuple[int, int]]:
    """Je Stapel (Zeilen, davon auffällig)."""
    if not batch_ids:
        return {}
    rows = db.execute(
        select(FinanceArchiveEntry.batch_id, func.count(),
               func.count().filter(func.cardinality(func.array_remove(func.array_remove(
                   FinanceArchiveEntry.warnings, "sum_row"), "carry_forward")) > 0))
        .where(FinanceArchiveEntry.tenant_id == tenant_id, FinanceArchiveEntry.batch_id.in_(batch_ids))
        .group_by(FinanceArchiveEntry.batch_id)
    ).all()
    return {batch_id: (int(total), int(warned)) for batch_id, total, warned in rows}


def live_booking_years(db: Session, tenant_id: int, book_id: int, years: list[tuple[date, date]]) -> set[date]:
    """Jahre (Beginn), in denen das Buch schon echte Buchungen hat - nur als Hinweis, das Archiv wird nie verschmolzen."""
    found: set[date] = set()
    for start, end in years:
        exists = db.scalar(sql(
            "SELECT EXISTS (SELECT 1 FROM ledger_entry WHERE tenant_id = :t AND book_id = :b AND entry_date BETWEEN :s AND :e)"
        ), {"t": tenant_id, "b": book_id, "s": start, "e": end})
        if exists:
            found.add(start)
    return found


# ── Ablegen ──────────────────────────────────────────────────────────────────────────────


@dataclass
class SavedBatch:
    batch: FinanceArchiveBatch
    rows: int
    warnings: int
    replaced_imported_at: object | None  # datetime des ersetzten Stapels


def save(db: Session, tenant_id: int, book: FinanceBook, table: parser.ArchiveTable, *, filename: str,
         category_accounts: dict[str, uuid.UUID | None], replace: bool, actor_user_id: int | None) -> list[SavedBatch]:
    """Legt je Geschäftsjahr einen Stapel an. Ein vorhandener Stapel desselben Jahres wird nur mit ``replace`` ersetzt
    (gelöscht und neu angelegt, idempotent: gleiche Datei = gleicher Inhalt). Kategorie -> Konto gilt für alle Zeilen
    dieser Kategorie; nur Ertrags-/Aufwandskonten dieses Buchs. Flush, kein Commit."""
    parser.require_complete(table)
    # Sperre je Buch: zwei gleichzeitige Importe desselben Jahres laufen nacheinander (dann greift «ersetzen»)
    db.execute(select(FinanceBook.id).where(FinanceBook.id == book.id, FinanceBook.tenant_id == tenant_id).with_for_update())
    allowed = {a.public_id: a.id for a in accounts(db, tenant_id, book.id)}
    by_key: dict[str, int | None] = {}
    for category, public_id in category_accounts.items():
        if public_id is None:
            continue
        if public_id not in allowed:
            raise ArchiveError("account_invalid", "Das Konto gehört nicht zu diesem Buch.")
        by_key[parser.fold(category)] = allowed[public_id]
    existing = existing_batches(db, tenant_id, book.id)
    for group in table.years:
        # Überlappung mit einem anders abgegrenzten Archivjahr (Stichtag geändert): nie zwei Stapel für dieselben Tage
        if any(b.year_start != group.start and b.year_start <= group.end and group.start <= b.year_end for b in existing.values()):
            raise ArchiveError("year_overlap", "Ein bestehender Import überschneidet sich mit diesem Geschäftsjahr.")
    clash = [g for g in table.years if g.start in existing]
    if clash and not replace:
        raise ArchiveError("replace_required", "Für dieses Geschäftsjahr gibt es schon einen Import.")
    name = (filename or "import").strip()[:MAX_FILENAME] or "import"
    saved: list[SavedBatch] = []
    for group in table.years:
        replaced_at = None
        old = existing.get(group.start)
        if old is not None:
            replaced_at = old.imported_at
            db.execute(delete(FinanceArchiveBatch).where(FinanceArchiveBatch.id == old.id, FinanceArchiveBatch.tenant_id == tenant_id))
            db.flush()
        batch = FinanceArchiveBatch(
            tenant_id=tenant_id, book_id=book.id, year_label=group.label[:60], year_start=group.start, year_end=group.end,
            source_filename=name, source_format=table.source_format, column_map=dict(table.column_map),
            options={"date_format": table.options.date_format, "decimal": table.options.decimal},
            imported_by=actor_user_id,
        )
        db.add(batch)
        db.flush()
        db.add_all([
            FinanceArchiveEntry(
                tenant_id=tenant_id, book_id=book.id, batch_id=batch.id, row_number=row.row_number,
                entry_date=row.entry_date, date_raw=row.date_raw, description=row.text, category=row.category,
                account_id=by_key.get(parser.fold(row.category)) if row.category else None,
                amount_rappen=row.amount_rappen, amount_raw=row.amount_raw, balance_rappen=row.balance_rappen,
                balance_raw=row.balance_raw, receipt=row.receipt, kind=row.kind, warnings=list(row.warnings),
            )
            for row in group.rows
        ])
        db.flush()
        saved.append(SavedBatch(batch=batch, rows=len(group.rows), warnings=group.warning_count, replaced_imported_at=replaced_at))
    return saved


def get_batch(db: Session, tenant_id: int, public_id: uuid.UUID) -> FinanceArchiveBatch | None:
    return db.scalar(select(FinanceArchiveBatch).where(FinanceArchiveBatch.public_id == public_id,
                                                       FinanceArchiveBatch.tenant_id == tenant_id))


def delete_batch(db: Session, tenant_id: int, batch_id: int) -> int:
    """Löscht einen Stapel samt Zeilen (FK-Kaskade). Gibt die Zahl der gelöschten Zeilen zurück; fremd/unbekannt -> 0."""
    count = db.scalar(select(func.count()).select_from(FinanceArchiveEntry).where(
        FinanceArchiveEntry.batch_id == batch_id, FinanceArchiveEntry.tenant_id == tenant_id)) or 0
    db.execute(delete(FinanceArchiveBatch).where(FinanceArchiveBatch.id == batch_id, FinanceArchiveBatch.tenant_id == tenant_id))
    db.flush()
    return int(count)


# ── Auswerten ────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class BatchSummary:
    batch: FinanceArchiveBatch
    rows: int
    warnings: int
    income_rappen: int
    expense_rappen: int
    imported_by_name: str | None


def summaries(db: Session, tenant_id: int, book_id: int | None = None) -> list[BatchSummary]:
    """Stapel mit Zeilen, Auffälligen und Summen (nur Zeilen der Art «entry» mit lesbarem Betrag)."""
    query = sql("""
        SELECT b.id,
               COUNT(e.id) AS row_count,
               COUNT(e.id) FILTER (WHERE cardinality(array_remove(array_remove(e.warnings, 'sum_row'), 'carry_forward')) > 0) AS warning_count,
               COALESCE(SUM(e.amount_rappen) FILTER (WHERE e.kind = 'entry' AND e.amount_rappen > 0), 0) AS income,
               COALESCE(-SUM(e.amount_rappen) FILTER (WHERE e.kind = 'entry' AND e.amount_rappen < 0), 0) AS expense,
               u.display_name
          FROM finance_archive_batch b
          LEFT JOIN finance_archive_entry e ON e.batch_id = b.id AND e.tenant_id = b.tenant_id
          LEFT JOIN app_user u ON u.id = b.imported_by AND u.tenant_id = b.tenant_id
         WHERE b.tenant_id = :t AND (CAST(:b AS bigint) IS NULL OR b.book_id = :b)
         GROUP BY b.id, u.display_name
    """)
    stats = {row.id: row for row in db.execute(query, {"t": tenant_id, "b": book_id})}
    stmt = select(FinanceArchiveBatch).where(FinanceArchiveBatch.tenant_id == tenant_id)
    if book_id is not None:
        stmt = stmt.where(FinanceArchiveBatch.book_id == book_id)
    batches = db.scalars(stmt.order_by(FinanceArchiveBatch.year_start.desc(), FinanceArchiveBatch.id))
    out = []
    for batch in batches:
        row = stats.get(batch.id)
        out.append(BatchSummary(
            batch=batch, rows=int(row.row_count) if row else 0, warnings=int(row.warning_count) if row else 0,
            income_rappen=int(row.income) if row else 0, expense_rappen=int(row.expense) if row else 0,
            imported_by_name=row.display_name if row else None,
        ))
    return out


def entries(db: Session, tenant_id: int, batch_id: int) -> list[FinanceArchiveEntry]:
    return list(db.scalars(select(FinanceArchiveEntry).where(
        FinanceArchiveEntry.batch_id == batch_id, FinanceArchiveEntry.tenant_id == tenant_id
    ).order_by(FinanceArchiveEntry.row_number, FinanceArchiveEntry.id)))


def category_totals(rows: list[FinanceArchiveEntry]) -> list[dict]:
    """Einnahmen/Ausgaben je Kategorie (Text) - unabhängig vom Parser aus den gespeicherten Zeilen gerechnet."""
    out: dict[str, dict] = {}
    for row in rows:
        key = parser.fold(row.category)
        entry = out.setdefault(key, {"category": row.category, "account_id": row.account_id, "rows": 0,
                                     "income_rappen": 0, "expense_rappen": 0})
        entry["rows"] += 1
        if row.kind == "entry" and row.amount_rappen is not None:
            if row.amount_rappen > 0:
                entry["income_rappen"] += row.amount_rappen
            else:
                entry["expense_rappen"] -= row.amount_rappen
    return sorted(out.values(), key=lambda e: (e["category"] == "", parser.fold(e["category"])))


@dataclass(frozen=True)
class ArchiveYear:
    label: str
    start: date
    end: date
    income_rappen: int
    expense_rappen: int


def archive_years(db: Session, tenant_id: int, book_id: int) -> list[ArchiveYear]:
    """Einnahmen/Ausgaben je Archivjahr eines Buchs (für den markierten Statistik-Pfad, nie für Berichte)."""
    return [
        ArchiveYear(label=s.batch.year_label, start=s.batch.year_start, end=s.batch.year_end,
                    income_rappen=s.income_rappen, expense_rappen=s.expense_rappen)
        for s in sorted(summaries(db, tenant_id, book_id), key=lambda s: s.batch.year_start)
    ]


# ── Aufbewahrung ─────────────────────────────────────────────────────────────────────────


def due_batches(db: Session, tenant_id: int, finance_years: int, *, only: int | None = None, today: date | None = None) -> list[dict]:
    """Archivstapel, deren Jahresende mindestens ``finance_years`` Jahre zurückliegt (Vorschlag, nie automatisch)."""
    rows = db.execute(sql("""
        SELECT b.id, b.year_label, b.year_end, fb.name AS book_name
          FROM finance_archive_batch b
          JOIN finance_book fb ON fb.id = b.book_id AND fb.tenant_id = b.tenant_id
         WHERE b.tenant_id = :t
           AND b.year_end < (CAST(COALESCE(:today, now()) AS date) - make_interval(years => :years))
           AND (CAST(:only AS bigint) IS NULL OR b.id = :only)
         ORDER BY b.year_end, b.id
    """), {"t": tenant_id, "years": finance_years, "only": only, "today": today}).mappings().all()
    return [{"kind": KIND_RETENTION, "subject_id": r["id"], "label": " – ".join(p for p in (r["book_name"], r["year_label"]) if p),
             "reference_date": r["year_end"]} for r in rows]
