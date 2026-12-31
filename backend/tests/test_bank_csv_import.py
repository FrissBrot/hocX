"""CSV-/Excel-Kontoauszug mit Spaltenzuordnung (1.19 Finanz-Reste C4).

Qualitätsregel Finanzen: Beträge als Rappen-Ganzzahl (nie float), von Hand nachgerechnete Beispiele je Schreibweise,
Hypothesis-Rundreise Betrag -> Text -> Rappen in beiden Dezimalformaten, Saldo-Kontrolle (Anfang + Bewegungen = Ende,
auf- und absteigend), Idempotenz (erneuter/überlappender Import legt keine Zeile doppelt an, zwei gleiche echte
Buchungen bleiben zwei), danach derselbe Abgleich wie camt (Referenz -> Rechnung) inkl. Rückgängig.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select

from app.models.entities import BankStatementLine, FinanceAccount
from app.services import bank_statement_service as svc
from app.services.bank_import import csv_statement as cs
from tests.bank_setup import make_open_invoice, setup_book

pytestmark = pytest.mark.serial


# ── Beträge und Daten (reine Funktionen) ─────────────────────────────────────────────────────────

@pytest.mark.parametrize(("text", "decimal", "rappen"), [
    ("1'234.50", ".", 123_450), ("1’234.50", ".", 123_450), ("-1'234.50", ".", -123_450), ("1234.5", ".", 123_450),
    ("CHF 49.95", ".", 4_995), ("49.95-", ".", -4_995), ("(12.00)", ".", -1_200), ("+0.05", ".", 5),
    ("1.234,50", ",", 123_450), ("-1 234,50", ",", -123_450), ("12,3", ",", 1_230), ("1,234.50", ".", 123_450),
    ("7", ".", 700), ("− 3.20", ".", -320), ("Fr. 12.50", ".", 1_250), ("12.50 CHF", ".", 1_250), ("3.20−", ".", -320),
    ("1 234 567.05", ".", 123_456_705), ("1.234.567,05", ",", 123_456_705),
])
def test_parse_amount_by_hand(text, decimal, rappen):
    assert cs.parse_amount(text, decimal) == rappen


@pytest.mark.parametrize(("text", "decimal"), [
    ("1.234", "."), ("12.345", "."), ("abc", "."), ("1.2.3", "."), ("4.995", "."), ("--5", "."),
    # Review C4: Tausendertrenner nur in gültigen Dreiergruppen, nie still entfernt
    ("1,5", "."), ("1,23", "."), ("1,2,3", "."), ("1.2.3", ","), ("12.5.0", ","), ("12.30", ","), ("1234.5", ","),
    ("1,234", ","), ("12'34.50", "."),
    # nur ASCII-Ziffern
    ("١٢", "."), ("１２", "."),
    # widersprüchliche Vorzeichen
    ("-12.50-", "."), ("(-12)", "."), ("(12.00-)", "."), ("+12-", "."),
    # nur Währung bzw. leere Klammern (vorher Absturz)
    ("CHF", "."), ("€", "."), ("()", "."), ("-", "."),
])
def test_parse_amount_rejects_ambiguous_grouping_signs_and_digits(text, decimal):
    with pytest.raises(ValueError):
        cs.parse_amount(text, decimal)


def test_parse_amount_empty_and_limit():
    assert cs.parse_amount("", ".") is None
    with pytest.raises(ValueError):
        cs.parse_amount("200000000000.00", ".")


@settings(max_examples=200, deadline=None)
@given(rappen=st.integers(min_value=-10**12, max_value=10**12), comma=st.booleans(), grouped=st.booleans())
def test_amount_roundtrip_property(rappen, comma, grouped):
    whole, cents = divmod(abs(rappen), 100)
    whole_text = f"{whole:,}".replace(",", "'") if grouped else str(whole)
    text = f"{'-' if rappen < 0 else ''}{whole_text}{',' if comma else '.'}{cents:02d}"
    assert cs.parse_amount(text, "," if comma else ".") == rappen


@pytest.mark.parametrize(("value", "fmt", "iso"), [
    ("31.12.2026", "dd.mm.yyyy", "2026-12-31"), ("2026-02-28", "yyyy-mm-dd", "2026-02-28"), ("05.03.26", "dd.mm.yy", "2026-03-05"),
    ("12/31/2026", "mm/dd/yyyy", "2026-12-31"), ("31/12/2026", "dd/mm/yyyy", "2026-12-31"),
])
def test_parse_date(value, fmt, iso):
    assert cs.parse_date(value, fmt).isoformat() == iso


def test_parse_date_rejects_impossible_and_two_digit_year_in_long_format():
    assert cs.parse_date("31.02.2026", "dd.mm.yyyy") is None
    assert cs.parse_date("05.03.26", "dd.mm.yyyy") is None
    assert cs.parse_date("05.01.126", "dd.mm.yyyy") is None  # Jahr ausserhalb 1990-2100
    assert cs.parse_date("05.01.2026 extra", "dd.mm.yyyy") is None
    assert cs.parse_date("05.01.2026 00:00:00", "dd.mm.yyyy").isoformat() == "2026-01-05"


def test_detect_date_format_scans_all_values():
    assert cs.detect_options(["05/01/2026", "07/02/2026", "03/25/2026"], []).date_format == "mm/dd/yyyy"
    assert cs.detect_options(["05/01/2026", "25/02/2026"], []).date_format == "dd/mm/yyyy"
    # Dezimalzeichen über alle Werte (nicht nur die ersten)
    assert cs.detect_options([], ["100", "200"] + ["12,50"] * 3).decimal == ","


def test_suggest_map_word_boundaries_and_combined_column():
    m = cs.suggest_map(["Datum", "Credit/Debit Amount", "Sollzins", "Saldovortrag"])
    assert m.get("amount") == "Credit/Debit Amount" and "debit" not in m and "credit" not in m
    assert "balance" not in m  # «Saldovortrag» ist kein Saldo (Wortgrenze)
    only_credit = cs.suggest_map(["Datum", "Gutschrift", "Text"])
    assert "credit" not in only_credit and "debit" not in only_credit  # eine Spalte allein wäre falsch


# ── Tabelle -> Zeilen ─────────────────────────────────────────────────────────────────────────────

_POSTFINANCE_LIKE = (
    "Konto:;CH00 0000 0000 0000 0000 0\n"
    "Zeitraum:;01.11.2026 - 30.11.2026\n"
    "\n"
    "Buchungsdatum;Avisierungstext;Gutschrift in CHF;Lastschrift in CHF;Valuta;Saldo in CHF\n"
    "02.11.2026;Mitgliederbeitrag Muster;49.95;;02.11.2026;1'049.95\n"
    "05.11.2026;Bankspesen;;5.00;05.11.2026;1'044.95\n"
    "05.11.2026;Bankspesen;;5.00;05.11.2026;1'039.95\n"
).encode("cp1252")


def test_read_table_skips_preamble_detects_columns_and_options():
    headers, body, header_row = cs.read_table(_POSTFINANCE_LIKE, "auszug.csv")
    assert headers[0] == "Buchungsdatum" and header_row == 4
    statement = cs.build(headers, body, header_row, None)
    m = statement.column_map
    assert m["booking_date"] == "Buchungsdatum" and m["credit"] == "Gutschrift in CHF" and m["debit"] == "Lastschrift in CHF"
    assert m["value_date"] == "Valuta" and m["balance"] == "Saldo in CHF" and "amount" not in m
    assert statement.options == cs.CsvOptions("dd.mm.yyyy", ".")
    assert [r.amount_rappen for r in statement.rows] == [4_995, -500, -500]
    # Von Hand: Anfang 1'000.00 + 49.95 - 5.00 - 5.00 = 1'039.95
    assert statement.balance_check == "ok" and statement.opening_rappen == 100_000 and statement.closing_rappen == 103_995
    assert all(not r.errors for r in statement.rows)


def test_balance_check_descending_and_mismatch():
    text = "Datum;Betrag;Saldo\n03.11.2026;-10.00;90.00\n02.11.2026;100.00;100.00\n".encode()
    headers, body, row = cs.read_table(text, "x.csv")
    st_ok = cs.build(headers, body, row, None)
    assert st_ok.balance_check == "ok" and st_ok.opening_rappen == 0 and st_ok.closing_rappen == 9_000
    bad = "Datum;Betrag;Saldo\n02.11.2026;100.00;100.00\n03.11.2026;-10.00;95.00\n".encode()
    headers, body, row = cs.read_table(bad, "x.csv")
    assert cs.build(headers, body, row, None).balance_check == "mismatch"
    # Fehlerhafte erste Zeile: die übrigen gehen auf, die Kontrolle ist aber unvollständig (nie «ok»)
    first_bad = "Datum;Betrag;Saldo\n32.11.2026;5.00;105.00\n03.11.2026;-10.00;95.00\n".encode()
    headers, body, row = cs.read_table(first_bad, "x.csv")
    assert cs.build(headers, body, row, None).balance_check == "incomplete"


def test_credit_debit_signs():
    text = "Datum;Gutschrift;Belastung\n01.11.2026;10.00;\n02.11.2026;;-4.00\n03.11.2026;;4.00\n04.11.2026;-3.00;\n".encode()
    headers, body, row = cs.read_table(text, "x.csv")
    statement = cs.build(headers, body, row, None)
    assert [r.amount_rappen for r in statement.rows[:3]] == [1_000, -400, -400]
    assert statement.rows[3].errors == ["credit_negative"]


def test_row_errors_are_reported_not_rounded():
    text = "Datum;Betrag;Text\n32.11.2026;1.00;a\n01.11.2026;4.995;b\n01.11.2026;;c\n01.11.2026;0.00;d\n".encode()
    headers, body, row = cs.read_table(text, "x.csv")
    statement = cs.build(headers, body, row, None)
    assert [r.errors for r in statement.rows] == [["date_invalid"], ["amount_invalid"], ["amount_missing"], ["amount_zero"]]
    with pytest.raises(cs.CsvStatementError) as exc:
        cs.require_complete(statement)
    assert exc.value.code == "no_valid_rows"


def test_require_complete_needs_date_and_amount():
    headers, body, row = cs.read_table("Datum;Text\n01.11.2026;a\n".encode(), "x.csv")
    with pytest.raises(cs.CsvStatementError) as exc:
        cs.require_complete(cs.build(headers, body, row, None))
    assert exc.value.code == "amount_required"


# ── Import, Idempotenz und Abgleich ────────────────────────────────────────────────────────────

def _import(db, tenant, bank, admin, data: bytes):
    headers, body, row = cs.read_table(data, "auszug.csv")
    statement = cs.build(headers, body, row, None)
    return svc.import_csv(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id, data=data,
                          statement=statement, has_invoicing=True)


def test_import_csv_matches_invoice_by_reference_and_is_idempotent(db):
    tenant, bank, book, admin = setup_book(db, "C4 Import")
    invoice = make_open_invoice(db, book, admin, amount_rappen=4_995)
    data = (f"Buchungsdatum;Text;Betrag;Referenz\n02.11.2026;Zahlung Pia;49.95;{invoice.reference}\n"
            "05.11.2026;Bankspesen;-5.00;\n05.11.2026;Bankspesen;-5.00;\n").encode()
    record = _import(db, tenant, bank, admin, data)
    db.flush()
    lines = list(db.scalars(select(BankStatementLine).where(BankStatementLine.import_id == record.id).order_by(BankStatementLine.id)))
    assert record.format == "csv" and record.line_count == 3  # zwei gleiche Spesen bleiben zwei Zeilen
    assert [line.amount_rappen for line in lines] == [4_995, -500, -500]
    assert lines[0].suggestion["type"] == "invoice_payment" and lines[0].suggestion["confidence"] == "exact"
    with pytest.raises(svc.BankStatementError) as exc:
        _import(db, tenant, bank, admin, data)  # dieselbe Datei
    assert exc.value.code == "duplicate_import"
    # Überlappender Auszug (andere Datei, gleiche erste Zeilen + eine neue): nur die neue Zeile entsteht
    overlap = data + "06.11.2026;Spende;20.00;\n".encode()
    second = _import(db, tenant, bank, admin, overlap)
    db.flush()
    assert second.line_count == 1
    assert svc.known_line_count(db, bank.id, cs.to_lines(cs.build(*cs.read_table(overlap, "a.csv"), None), "CHF")) == 4
    # Bestätigen und Rückgängig wie bei camt
    svc.confirm_line(db, lines[0], actor_user_id=admin.user_id, has_invoicing=True)
    db.flush()
    db.refresh(invoice)
    assert invoice.status == "paid"
    svc.undo_line(db, lines[0], actor_user_id=admin.user_id)
    db.flush()
    db.refresh(invoice)
    assert invoice.paid_rappen == 0


def test_routes_preview_import_remember_map_and_tenant_scope(db):
    """Route-Ebene: Vorschau speichert nichts, Import merkt die Zuordnung je Konto, fremdes Konto = 404."""
    import asyncio
    import io

    from fastapi import HTTPException, UploadFile

    from app.api.routes import finance_bank as routes

    tenant, bank, book, admin = setup_book(db, "C4 Route")
    raw = "Datum;Mitteilung;Betrag CHF\n02.11.2026;Spende;20.00\n".encode()

    def upload():
        return UploadFile(file=io.BytesIO(raw), filename="a.csv")

    async def run(coro_fn, **kw):
        return await coro_fn(**kw)

    preview = asyncio.run(run(routes._csv_preview_impl, file=upload(), account_id=bank.public_id, column_map=None,
                              date_format=None, decimal=None, db=db, user=admin))
    assert preview.valid_count == 1 and preview.credits_rappen == 2_000 and not preview.remembered
    assert db.scalar(select(func.count()).select_from(BankStatementLine).where(BankStatementLine.finance_account_id == bank.id)) == 0
    detail = asyncio.run(run(routes._csv_import_impl, file=upload(), account_id=bank.public_id, column_map=None,
                             date_format=None, decimal=None, remember=True, db=db, user=admin))
    assert detail.import_.line_count == 1 and detail.import_.format == "csv"
    saved = db.get(FinanceAccount, bank.id).bank_csv_map
    assert saved["columns"]["booking_date"] == "Datum" and saved["columns"]["amount"] == "Betrag CHF"
    again = asyncio.run(run(routes._csv_preview_impl, file=upload(), account_id=bank.public_id, column_map=None,
                            date_format=None, decimal=None, db=db, user=admin))
    assert again.remembered and again.known_count == 1
    other_tenant, other_bank, _b, other_admin = setup_book(db, "C4 Fremd")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(run(routes._csv_preview_impl, file=upload(), account_id=bank.public_id, column_map=None,
                        date_format=None, decimal=None, db=db, user=other_admin))
    assert exc.value.status_code == 404


def test_amount_is_decimal_exact_not_float():
    # 0.1 + 0.2 als float wäre 0.30000000000000004 - die Rappen-Rechnung bleibt exakt
    rows = [cs.parse_amount(v, ".") for v in ("0.10", "0.20")]
    assert sum(rows) == 30 and Decimal(sum(rows)) / 100 == Decimal("0.30")


def test_reimport_with_changed_mapping_or_text_creates_no_duplicates_and_flags_camt_overlap(db):
    tenant, bank, book, admin = setup_book(db, "C4 Mapping")
    first = "Datum;Text;Betrag\n02.11.2026;Spende A;20.00\n".encode()
    _import(db, tenant, bank, admin, first)
    db.flush()
    changed = "Datum;Buchungstext;Betrag;Referenz\n02.11.2026;Spende A (Twint);20.00;X1\n".encode()
    second = _import(db, tenant, bank, admin, changed)
    db.flush()
    assert second.line_count == 0  # gleiche Buchung trotz anderem Text/anderer Zuordnung
    # Zeile aus einer anderen Quelle (camt-Kennung) mit gleichem Datum und Betrag: als mögliches Duplikat gezählt
    from app.models.entities import BankStatementImport

    record = BankStatementImport(tenant_id=tenant.id, book_id=book.id, finance_account_id=bank.id, format="camt053",
                                 file_sha256="camt-x", status="matched", imported_by=None)
    db.add(record)
    db.flush()
    db.add(BankStatementLine(tenant_id=tenant.id, book_id=book.id, import_id=record.id, finance_account_id=bank.id,
                             bank_ref="REF-CAMT-1", booking_date=__import__("datetime").date(2026, 11, 5), amount_rappen=-500,
                             currency="CHF", status="new"))
    db.flush()
    lines = cs.to_lines(cs.build(*cs.read_table("Datum;Betrag\n05.11.2026;-5.00\n".encode(), "c.csv"), None), "CHF")
    assert svc.similar_line_count(db, bank.id, lines) == 1


def test_currency_only_cell_is_a_row_error_not_a_crash():
    statement = cs.build(["Datum", "Betrag", "Text"], [["01.11.2026", "CHF", "a"]], 1, None)
    assert statement.rows[0].errors == ["amount_invalid"]


def test_exact_amount_only_beats_credit_debit_pair():
    m = cs.suggest_map(["Datum", "Betrag Fremdwährung", "Gutschrift", "Belastung", "Saldo"])
    assert m.get("credit") == "Gutschrift" and m.get("debit") == "Belastung" and "amount" not in m
    assert cs.suggest_map(["Datum", "Betrag CHF", "Text"]).get("amount") == "Betrag CHF"


def test_partly_known_group_of_equal_bookings_is_flagged(db):
    """A und B (je 50.00 am selben Tag) schon eingelesen; neuer Auszug mit A, B, C in anderer Reihenfolge: welche Zeile
    neu ist, ist unsicher -> Hinweis (Gate), nie still eine falsche Referenz."""
    tenant, bank, book, admin = setup_book(db, "C4 Gruppe")
    first = "Datum;Text;Betrag;Referenz\n02.11.2026;A;50.00;RA\n02.11.2026;B;50.00;RB\n".encode()
    _import(db, tenant, bank, admin, first)
    db.flush()
    later = "Datum;Text;Betrag;Referenz\n02.11.2026;C;50.00;RC\n02.11.2026;B;50.00;RB\n02.11.2026;A;50.00;RA\n".encode()
    lines = cs.to_lines(cs.build(*cs.read_table(later, "b.csv"), None), "CHF")
    assert svc.partial_group_count(db, bank.id, lines) == 1
    # Reihenfolge der Datei ändert die Kennungen nicht
    same_again = cs.to_lines(cs.build(*cs.read_table("Datum;Text;Betrag;Referenz\n02.11.2026;B;50.00;RB\n02.11.2026;A;50.00;RA\n".encode(), "c.csv"), None), "CHF")
    assert svc.known_line_count(db, bank.id, same_again) == 2 and svc.partial_group_count(db, bank.id, same_again) == 0


def test_routes_dates_without_year_ask_then_import(db):
    """Entscheid 30.12.2026: Datum ohne Jahr ohne eindeutigen Wochentag - Vorschau fragt (Jahre zur Wahl), der Import
    ist ohne Wahl gesperrt (nie still ausgelassen oder ins Vorjahr gelegt), mit Wahl liegt die Zeile im gewählten Jahr."""
    import asyncio
    import io

    from fastapi import HTTPException, UploadFile

    from app.api.routes import finance_bank as routes

    tenant, bank, book, admin = setup_book(db, "C4 ohne Jahr")
    raw = "Datum;Mitteilung;Betrag CHF\n4.1.;Spende;20.00\n".encode()

    def call(fn, **kw):
        async def run():
            return await fn(file=UploadFile(file=io.BytesIO(raw), filename="a.csv"), account_id=bank.public_id,
                            column_map=None, date_format=None, decimal=None, db=db, user=admin, **kw)
        return asyncio.run(run())

    preview = call(routes._csv_preview_impl)
    assert preview.undated_rows == 1 and len(preview.undated_options) == 3 and preview.valid_count == 0
    assert preview.rows[0].errors == ["year_missing"]
    with pytest.raises(HTTPException) as exc:
        call(routes._csv_import_impl, remember=False)  # Zeile ohne Jahr ist ein Hinweis: nie still ausgelassen
    assert exc.value.detail["code"] == "issues_unconfirmed"
    year = preview.undated_options[1]
    chosen = call(routes._csv_preview_impl, undated_year=year)
    assert chosen.valid_count == 1 and chosen.rows[0].booking_date == f"{year}-01-04" and chosen.undated_rows == 1
    detail = call(routes._csv_import_impl, remember=False, undated_year=year)
    assert detail.import_.line_count == 1
