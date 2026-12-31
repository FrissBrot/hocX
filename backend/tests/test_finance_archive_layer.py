"""Finanz-Archiv (1.19 B0): Ablage, Ersetzen, Rechte, Mandantentrennung, Unveränderlichkeit, Statistik-Pfad,
Assistent und Aufbewahrung - und der Nachweis, dass die Buchhaltung (Journal, Salden, Berichte) unverändert bleibt."""
from __future__ import annotations

import asyncio
import io
import json
import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance_archive as routes
from app.core.tenant_scope import bind_tenant_scope
from app.models.entities import FiscalYear, LedgerAccount
from app.models.finance_archive_entities import FinanceArchiveBatch, FinanceArchiveEntry
from app.services import accounting_reports, finance_archive_service as svc, finance_charts, fiscal_year_service
from app.services.event_service import swiss_today
from tests.bank_setup import FEATURES, setup_book
from tests.factories import make_current_user

CSV = (
    "Kasse Jungwacht 2019\n"
    "Datum;Text;Kategorie;Einnahmen;Ausgaben;Saldo\n"
    ";Saldovortrag;;;;1'000.00\n"
    "05.01.2019;Mitgliederbeiträge;Beiträge;1’200.00;;2'200.00\n"
    "12.03.2019;Seile;Material;;80.50;2'119.50\n"
    "13.03.2019;Zelt;Material;;300.00;1'900.00\n"
    "31.02.2019;Lagerhaus;;;abc;\n"
    ";Total;;1'200.00;380.50;\n"
    "15.01.2020;Spende;Spenden;50.00;;1'869.50\n"
).encode()


def _upload(raw: bytes = CSV, name: str = "Kasse 2019.csv") -> UploadFile:
    return UploadFile(file=io.BytesIO(raw), filename=name)


def _call(fn, **kwargs):
    return asyncio.run(fn(**kwargs))


def _preview(db, user, book, raw: bytes = CSV, **kw):
    return _call(routes._preview_impl, file=_upload(raw), column_map=kw.get("column_map"), date_format=None, decimal=None,
                 year=kw.get("year"), undated_year=kw.get("undated_year"), db=db, user=user, book=book.public_id)


def _import(db, user, book, raw: bytes = CSV, *, replace: bool = False, accounts: dict | None = None, **kw):
    from app.schemas.finance_archive import ArchiveImportPayload

    extra = ArchiveImportPayload(category_accounts=accounts or {}, replace=replace)
    return _call(routes._import_impl, extra=extra, file=_upload(raw), column_map=kw.get("column_map"), date_format=None,
                 decimal=None, year=kw.get("year"), undated_year=kw.get("undated_year"), db=db, user=user,
                 book=book.public_id)


def _fingerprint(db, tenant_id: int, book) -> tuple:
    """Alles, was die Buchhaltung ausmacht: Buchungen, Journal, Zeilen, Geschäftsjahre, Berichte, Diagramme."""
    p = {"t": tenant_id}
    counts = tuple(db.execute(text(
        "SELECT (SELECT count(*) FROM finance_transaction ft JOIN finance_account fa ON fa.id = ft.account_id WHERE fa.tenant_id = :t),"
        " (SELECT count(*) FROM ledger_entry WHERE tenant_id = :t), (SELECT count(*) FROM ledger_line WHERE tenant_id = :t),"
        " (SELECT coalesce(sum(debit_rappen), 0) FROM ledger_line WHERE tenant_id = :t),"
        " (SELECT coalesce(sum(credit_rappen), 0) FROM ledger_line WHERE tenant_id = :t),"
        " (SELECT count(*) FROM fiscal_year WHERE tenant_id = :t), (SELECT count(*) FROM ledger_account WHERE tenant_id = :t)"
    ), p).one())
    today = swiss_today()
    years = db.scalars(select(FiscalYear).where(FiscalYear.book_id == book.id).order_by(FiscalYear.start_date)).all()
    fiscal = tuple((y.start_date, y.end_date, y.label, y.status, y.assumed) for y in years)
    income = tuple((y.label, accounting_reports.income_statement(db, book, year=y).result_rappen) for y in years)
    accounts = tuple(db.execute(text(
        "SELECT ledger_account_id, sum(debit_rappen - credit_rappen) FROM ledger_line WHERE tenant_id = :t "
        "GROUP BY ledger_account_id ORDER BY ledger_account_id"), p).all())
    balance = accounting_reports.balance_sheet(db, book, as_of=today)
    charts = finance_charts.compute(db, tenant_id, books=[book], consolidated=False, all_books=[book], currency=book.currency, today=today)
    ledger_years = tuple(finance_charts.ledger_years(db, book, currency=book.currency, today=today))
    return counts, fiscal, accounts, income, (balance.assets_total_rappen, balance.liabilities_total_rappen), repr(charts), ledger_years


def _live_booking(db, book, bank, rappen: int, key: str = "member_fees"):
    from tests.test_assistant_finance_views import _flush, _tx

    category = db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == key))
    _tx(db, bank, rappen, category)
    _flush(db)
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=swiss_today())


def test_preview_saves_nothing_and_import_creates_one_batch_per_year(db):
    tenant, bank, book, admin = setup_book(db, "B0 Ablage", method="cashbook")
    preview = _preview(db, admin, book)
    assert db.scalar(select(func.count()).select_from(FinanceArchiveBatch).where(FinanceArchiveBatch.tenant_id == tenant.id)) == 0
    assert preview.resolved_map == {"date": "Datum", "text": "Text", "category": "Kategorie", "income": "Einnahmen",
                                    "expense": "Ausgaben", "balance": "Saldo"}
    assert preview.row_count == 7 and [y.label for y in preview.years] == ["2019", "2020"]
    y2019 = preview.years[0]
    # Hand-Nachrechnung: Einnahmen 1'200.00; Ausgaben 80.50 + 300.00; Vortrag, Total und unlesbare Zeile zählen nicht
    assert (y2019.income_rappen, y2019.expense_rappen) == (120_000, 38_050)
    assert y2019.existing_imported_at is None and not y2019.has_live_bookings
    by_text = {r.text: r for r in preview.rows}
    assert by_text["Zelt"].warnings == ["balance_mismatch"]  # 2'119.50 - 300.00 = 1'819.50, nicht 1'900.00
    assert by_text["Lagerhaus"].amount_raw == "abc" and "amount_invalid" in by_text["Lagerhaus"].warnings
    material = next(c for c in preview.categories if c.category == "Material")
    material_account = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == "material"))
    assert material_account is not None and material.suggested_account_id == material_account.public_id

    result = _import(db, admin, book, accounts={"Material": material_account.public_id})
    assert [(b.year_label, b.rows, b.replaced) for b in result.batches] == [("2019", 6, False), ("2020", 1, False)]
    entries = db.scalars(select(FinanceArchiveEntry).where(FinanceArchiveEntry.tenant_id == tenant.id)).all()
    assert len(entries) == 7 and all(e.source == "import" for e in entries)
    assert {e.account_id for e in entries if e.category == "Material"} == {material_account.id}
    audit = db.execute(text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'finance.archive_imported'"),
                       {"t": tenant.id}).scalars().all()
    assert len(audit) == 2 and all("Kasse" not in json.dumps(d) for d in audit)  # nur Jahr und Anzahlen, kein Dateiname

    listing = routes.list_archive(book=None, db=db, user=admin)
    first = next(b for b in listing if b.year_label == "2019")
    # auffällig: Zelt (Saldo), Lagerhaus (Datum/Betrag/Kategorie); Vortrag und Total sind nur Information
    assert (first.rows, first.warning_count, first.income_rappen, first.expense_rappen) == (6, 2, 120_000, 38_050)
    detail = routes.get_archive(batch_id=first.id, db=db, user=admin)
    totals = {c.category: c for c in detail.categories}
    assert totals["Material"].expense_rappen == 38_050 and totals["Material"].account_template_key == "material"


def test_reimport_requires_replace_and_is_idempotent(db):
    tenant, _bank, book, admin = setup_book(db, "B0 Ersetzen", method="cashbook")
    _import(db, admin, book)
    with pytest.raises(HTTPException) as exc:
        _import(db, admin, book)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "replace_required"
    preview = _preview(db, admin, book)
    assert preview.years[0].existing_imported_at is not None and preview.years[0].existing_rows == 6

    def snapshot():
        return sorted(db.execute(text(
            "SELECT b.year_label, e.row_number, e.amount_rappen, e.description, e.warnings FROM finance_archive_entry e "
            "JOIN finance_archive_batch b ON b.id = e.batch_id WHERE e.tenant_id = :t"), {"t": tenant.id}).all())

    before = snapshot()
    again = _import(db, admin, book, replace=True)
    assert all(b.replaced for b in again.batches) and snapshot() == before
    assert db.scalar(select(func.count()).select_from(FinanceArchiveBatch).where(FinanceArchiveBatch.tenant_id == tenant.id)) == 2


def test_ledger_balances_and_reports_unchanged(db):
    """Qualitätsregel Finanzen 10: Import, Ersetzen und Löschen ändern an der Buchhaltung nichts."""
    tenant, bank, book, admin = setup_book(db, "B0 Ledger")
    _live_booking(db, book, bank, 12_345)
    _live_booking(db, book, bank, -4_560, "material")
    current = str(swiss_today().year)
    raw = CSV.replace(b"2019", current.encode()).replace(b"2020", str(int(current) + 1).encode())
    before = _fingerprint(db, tenant.id, book)
    preview = _preview(db, admin, book, raw)
    assert preview.years[0].has_live_bookings  # gleiches Jahr wie echte Buchungen: nur Hinweis
    result = _import(db, admin, book, raw)
    assert _fingerprint(db, tenant.id, book) == before
    # Statistik: ohne Schalter nur die Buchhaltung, mit Schalter dazu getrennte Archivpunkte
    plain = routes.finance_years(book=None, archive=False, db=db, user=admin)
    marked = routes.finance_years(book=None, archive=True, db=db, user=admin)
    assert all(p.source == "ledger" for p in plain.years) and marked.has_archive
    assert [p for p in marked.years if p.source == "ledger"] == plain.years
    archive_points = [p for p in marked.years if p.source == "archive"]
    assert [p.label for p in archive_points] == [current, str(int(current) + 1)]
    live = next(p for p in plain.years if p.label == current)
    assert (live.income_rappen, live.expense_rappen) == (12_345, 4_560)  # unberührt vom Archiv desselben Jahres
    _import(db, admin, book, raw, replace=True)
    first = routes.list_archive(book=None, db=db, user=admin)[-1]
    routes.delete_archive(batch_id=first.id, db=db, user=admin)
    assert result.batches
    assert _fingerprint(db, tenant.id, book) == before
    assert db.scalar(select(func.count()).select_from(FinanceArchiveBatch).where(FinanceArchiveBatch.tenant_id == tenant.id)) == 1


def test_ledger_years_match_income_statement(db):
    """Unabhängige Nachrechnung: der Jahresvergleich der Statistik = Erfolgsrechnung je Jahr."""
    tenant, bank, book, _admin = setup_book(db, "B0 Jahre")
    _live_booking(db, book, bank, 50_000)
    _live_booking(db, book, bank, -12_005, "material")
    years = {y.label: y for y in db.scalars(select(FiscalYear).where(FiscalYear.book_id == book.id))}
    points = finance_charts.ledger_years(db, book, currency=book.currency, today=swiss_today())
    assert points and any(p.income_rappen for p in points)
    for point in finance_charts.ledger_years(db, book, currency=book.currency, today=swiss_today()):
        report = accounting_reports.income_statement(db, book, year=years[point.label])
        assert point.income_rappen - point.expense_rappen == report.result_rappen
        assert point.income_rappen == report.income.total_rappen and point.expense_rappen == report.expense.total_rappen


def test_rights_tenant_scope_and_foreign_account(db):
    tenant, _bank, book, admin = setup_book(db, "B0 Rechte", method="cashbook")
    result = _import(db, admin, book)
    batch_id = result.batches[0].id
    reader = make_current_user(tenant.id, role="reader", user_id=admin.user_id, features=FEATURES,
                               permissions=frozenset({"finances.read"}))
    assert routes.list_archive(book=None, db=db, user=reader)  # Revisor/Leser sieht das Archiv
    assert routes.get_archive(batch_id=batch_id, db=db, user=reader).entries
    for call in (lambda: routes.delete_archive(batch_id=batch_id, db=db, user=reader),
                 lambda: _call(routes.preview_archive, file=_upload(), column_map=None, date_format=None, decimal=None,
                               year=None, book=None, db=db, user=reader)):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 403
    nobody = make_current_user(tenant.id, role="reader", user_id=admin.user_id, features=FEATURES, permissions=frozenset())
    with pytest.raises(HTTPException):
        routes.list_archive(book=None, db=db, user=nobody)
    no_feature = make_current_user(tenant.id, role="admin", user_id=admin.user_id, features=frozenset(), permissions=admin.permissions)
    with pytest.raises(HTTPException):
        routes.list_archive(book=None, db=db, user=no_feature)

    other, _ob, other_book, other_admin = setup_book(db, "B0 Fremd", method="cashbook")
    for call in (lambda: routes.get_archive(batch_id=batch_id, db=db, user=other_admin),
                 lambda: routes.delete_archive(batch_id=batch_id, db=db, user=other_admin),
                 lambda: routes.list_archive(book=book.public_id, db=db, user=other_admin),
                 lambda: routes._book(db, other.id, book.public_id)):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404
    assert routes.list_archive(book=None, db=db, user=other_admin) == []
    # Konto aus fremdem Buch/Mandant: abgelehnt
    foreign = db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.book_id == other_book.id, LedgerAccount.kind == "expense",
                                                              LedgerAccount.is_group.is_(False)).limit(1))
    with pytest.raises(HTTPException) as exc:
        _import(db, admin, book, replace=True, accounts={"Material": foreign})
    assert exc.value.detail["code"] == "account_invalid"


def test_rows_immutable_and_account_delete_sets_null(db):
    tenant, _bank, book, admin = setup_book(db, "B0 Fest", method="cashbook")
    from app.services import accounting_service

    custom = accounting_service.create_account(db, tenant.id, book.id, kind="expense", name="Archiv-Testkonto", number=None,
                                               parent_id=None, is_group=False, description=None)
    db.flush()
    _import(db, admin, book, accounts={"Material": custom.public_id})
    entry = db.scalar(select(FinanceArchiveEntry).where(FinanceArchiveEntry.tenant_id == tenant.id, FinanceArchiveEntry.category == "Material").limit(1))
    for statement in ("UPDATE finance_archive_entry SET amount_rappen = 1 WHERE id = :i",
                      "UPDATE finance_archive_batch SET year_label = 'x' WHERE id = (SELECT batch_id FROM finance_archive_entry WHERE id = :i)"):
        nested = db.begin_nested()
        with pytest.raises(DBAPIError):
            db.execute(text(statement), {"i": entry.id})
        nested.rollback()
    db.execute(text("DELETE FROM ledger_account WHERE id = :a"), {"a": custom.id})
    db.expire_all()
    assert db.get(FinanceArchiveEntry, entry.id).account_id is None
    # Mandant/Buch müssen zum Stapel passen
    other, _b, other_book, _a = setup_book(db, "B0 Fest Fremd", method="cashbook")
    nested = db.begin_nested()
    with pytest.raises(DBAPIError):
        db.execute(text("INSERT INTO finance_archive_entry (tenant_id, book_id, batch_id, row_number) VALUES (:t, :b, :batch, 1)"),
                   {"t": other.id, "b": other_book.id, "batch": entry.batch_id})
    nested.rollback()


def test_forced_year_and_existing_fiscal_year_label(db):
    tenant, bank, book, admin = setup_book(db, "B0 Jahr", method="cashbook")
    _live_booking(db, book, bank, 1_000)
    current = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book.id).order_by(FiscalYear.start_date.desc()).limit(1))
    raw = f"Datum;Betrag\n{current.start_date:%d.%m.%Y};5.00\n01.01.1999;3.00\n".encode()
    preview = _preview(db, admin, book, raw, year=current.start_date)
    assert [y.label for y in preview.years] == [current.label]
    assert preview.rows[1].warnings == ["date_outside_year"]
    with pytest.raises(HTTPException) as exc:
        _preview(db, admin, book, raw, year=current.start_date + timedelta(days=1))
    assert exc.value.detail["code"] == "year_invalid"
    # kein Geschäftsjahr angelegt für 1999 (das Archiv legt nie Jahre an)
    count = db.scalar(select(func.count()).select_from(FiscalYear).where(FiscalYear.book_id == book.id))
    _preview(db, admin, book, raw)
    assert db.scalar(select(func.count()).select_from(FiscalYear).where(FiscalYear.book_id == book.id)) == count


def test_xlsx_through_sandbox(db):
    from openpyxl import Workbook

    tenant, _bank, book, admin = setup_book(db, "B0 Excel", method="cashbook")
    wb = Workbook()
    ws = wb.active
    ws.append(["Datum", "Text", "Betrag"])
    ws.append([date(2018, 3, 1), "Beiträge", 0.1 + 0.2])
    ws.append([date(2018, 3, 2), "Seile", -12.3])
    ws.append([date(2018, 3, 3), "=HYPERLINK(\"x\")", 1.234])
    buf = io.BytesIO()
    wb.save(buf)
    preview = _preview(db, admin, book, buf.getvalue())
    assert preview.source_format == "xlsx"
    assert [r.amount_rappen for r in preview.rows] == [30, -1_230, None]
    assert preview.rows[2].warnings == ["amount_invalid"] and preview.rows[2].amount_raw == "1.234"


def test_retention_proposes_and_deletes_old_archive(db):
    from app.services import tenant_retention_service as retention

    tenant, _bank, book, admin = setup_book(db, "B0 Frist", method="cashbook")
    old = CSV.replace(b"2019", b"2001").replace(b"2020", b"2002")
    _import(db, admin, book, old)
    due = svc.due_batches(db, tenant.id, 10)
    assert [d["label"].split(" – ")[-1] for d in due] == ["2001", "2002"]
    batch_id = due[0]["subject_id"]
    retention._apply(db, tenant.id, svc.KIND_RETENTION, batch_id)
    assert db.get(FinanceArchiveBatch, batch_id) is None
    assert svc.due_batches(db, tenant.id, 10, only=batch_id) == []


# ── Assistent ────────────────────────────────────────────────────────────────────

def test_assistant_finance_archive_tool_anon_and_sums(db):
    from app.assistant.data_service import offered_tools, with_archive_note
    from app.claude_access.anon import load_known_entities
    from app.claude_access.assistant_context import build_assistant_principal
    from tests.test_claude_access import _payload
    from tests.test_claude_access_tool_context import _run

    tenant, _bank, book, admin = setup_book(db, "B0 Assistent", method="cashbook")
    _import(db, admin, book)
    principal = build_assistant_principal(admin, areas=frozenset({"finance"}), known=load_known_entities(db, tenant.id))
    assert "finance_archive" in offered_tools(principal, None)
    result = _run(db, principal, "finance_archive", {"year": 2019, "category": "material"})
    assert result.outcome == "ok", (result.reason, result.text)
    plain = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "", result.text)
    for secret in ("380.50", "38050", "380,50", "1'200", "1200.00", "120000", "Seile", "Zelt", "abc"):
        assert secret not in plain, secret
    payload = _payload(result)
    assert "ungeprüft" in payload["hinweis"] and payload["zahlen"]["archivjahre"] == 1
    (total,) = payload["treffer_summe"]
    assert "380.50" in principal.unmask(total["ausgaben"]).replace("’", "").replace("'", "")
    everything = _payload(_run(db, principal, "finance_archive", {}))
    assert everything["verfuegbare_jahre"] == ["2019", "2020"]
    # Zwei Archivjahre: keine zusammengezählte Summe (Finanz-Review F4), Werte je Jahr
    assert everything["treffer_summe"] == [] and "mehrere_jahre" in everything
    # Unabhängige Nachrechnung direkt aus den Zeilen, je Jahr
    for year in everything["jahre"]:
        rows = db.execute(text(
            "SELECT e.amount_rappen FROM finance_archive_entry e JOIN finance_archive_batch b ON b.id = e.batch_id "
            "WHERE e.tenant_id = :t AND e.kind = 'entry' AND e.amount_rappen IS NOT NULL AND b.year_label = :y"),
            {"t": tenant.id, "y": year["jahr"]}).scalars().all()
        expected_in = sum(r for r in rows if r > 0)
        shown = principal.unmask(year["einnahmen"]).replace("’", "").replace("'", "")
        assert f"{Decimal(expected_in) / 100:.2f}" in shown, (year["jahr"], shown)
    # Ohne Finanzrecht nicht angeboten
    reader = make_current_user(tenant.id, role="reader", user_id=admin.user_id, features=FEATURES, permissions=frozenset())
    off = build_assistant_principal(reader, areas=frozenset({"finance"}), known=load_known_entities(db, tenant.id))
    assert "finance_archive" not in offered_tools(off, None)
    # Antwort ohne Hinweis bekommt ihn angehängt (alle Sprachen), mit Hinweis bleibt sie
    assert "ungeprüft" in with_archive_note("Ausgaben [Betrag 1].", "de")
    assert with_archive_note("Ausgaben [Betrag 1] (Archiv, ungeprüft).", "de") == "Ausgaben [Betrag 1] (Archiv, ungeprüft)."
    assert "unverified" in with_archive_note("Spent [Betrag 1].", "en")


def test_assistant_view_scoped_and_aggregate_only(db):
    tenant, _bank, book, admin = setup_book(db, "B0 Sicht", method="cashbook")
    _import(db, admin, book)
    other, _b, other_book, other_admin = setup_book(db, "B0 Sicht Fremd", method="cashbook")
    _import(db, other_admin, other_book)
    bind_tenant_scope(db, tenant.id)
    try:
        rows = db.execute(text("SELECT * FROM v_assistant_finance_archive")).mappings().all()
    finally:
        bind_tenant_scope(db, None)
    assert rows and {r["book_public_id"] for r in rows} == {book.public_id}
    assert not {"description", "receipt", "amount_raw", "date_raw"} & set(rows[0].keys())


def test_exports_contain_marked_archive_and_formulas_stay_text(db):
    """Vereinsexport/Finanzarchiv: Blatt «Finanz-Archiv (ungeprüft)» mit Kennzeichnung; ein Text «=…» wird nie Formel."""
    from openpyxl import load_workbook

    from app.services.data_export import workbook
    from app.services.data_export.personal import _SECTIONS
    from app.services.data_export.tenant import archive_sheet

    tenant, _bank, book, admin = setup_book(db, "B0 Export", method="cashbook")
    raw = CSV + "16.01.2020;=HYPERLINK(\"http://x\");@SUM(A1);1.00;;\n".encode()
    _import(db, admin, book, raw)
    sheet = archive_sheet(db, tenant.id, "de")
    assert sheet.title == "Finanz-Archiv (ungeprüft)" and len(sheet.rows) == 8
    assert {row[0] for row in sheet.rows} == {"Import/Archiv (ungeprüft)"}
    lager = next(row for row in sheet.rows if row[6] == "Lagerhaus")
    assert lager[11] == "abc" and lager[15] == "Buchung" and "Betrag nicht lesbar" in lager[16]
    book_bytes = workbook.build([sheet])
    ws = load_workbook(io.BytesIO(book_bytes)).active
    texts = [cell for row in ws.iter_rows() for cell in row if isinstance(cell.value, str) and cell.value.startswith(("=", "@"))]
    assert texts and all(cell.data_type == "s" for cell in texts)
    other, *_ = setup_book(db, "B0 Export Fremd", method="cashbook")
    assert archive_sheet(db, other.id, "de").rows == []
    assert "finance_archive_imports" in _SECTIONS


def test_importer_can_be_deleted_batch_stays(db):
    """Security-Review H1: die Person, die importiert hat, lässt sich löschen (imported_by -> NULL), das Archiv bleibt."""
    from tests.factories import make_app_user

    tenant, _bank, book, admin = setup_book(db, "B0 Person", method="cashbook")
    person = make_app_user(db, email="kasse-b0@example.com", tenant_id=tenant.id, role_code="kassier")
    db.flush()
    kasse = make_current_user(tenant.id, role="admin", user_id=person.id, features=FEATURES, permissions=admin.permissions)
    _import(db, kasse, book)
    db.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": person.id})
    db.expire_all()
    batches = db.scalars(select(FinanceArchiveBatch).where(FinanceArchiveBatch.tenant_id == tenant.id)).all()
    assert len(batches) == 2 and all(b.imported_by is None for b in batches)



def test_year_bounds_clip_to_existing_years_and_overlap_rejected(db):
    """Finanz-Review F6: ein Archivjahr ragt nie in ein bestehendes Geschäftsjahr; überlappende Stapel abgelehnt."""
    from app.models.entities import CycleConfig

    tenant, bank, book, admin = setup_book(db, "B0 Stichtag", method="cashbook")
    _live_booking(db, book, bank, 1_000)
    first = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book.id).order_by(FiscalYear.start_date).limit(1))
    of = svc.year_bounds(db, tenant.id, book)
    probe = first.start_date - timedelta(days=1)
    start, end, _label = of(probe)
    assert end == probe and start <= probe
    # Stichtag 31.07. (abweichend): das Jahr vor dem ersten echten Jahr endet trotzdem am Tag davor
    db.add(CycleConfig(tenant_id=tenant.id, name="Jahr", reset_month=7, reset_day=31, is_primary=True))
    db.flush()
    of = svc.year_bounds(db, tenant.id, book)
    assert of(probe)[1] == probe
    assert of(date(first.start_date.year - 3, 9, 1))[:2] == (date(first.start_date.year - 3, 8, 1), date(first.start_date.year - 2, 7, 31))
    _import(db, admin, book, f"Datum;Betrag\n01.09.{first.start_date.year - 3};5.00\n".encode())
    with pytest.raises(HTTPException) as exc:
        _import_overlap(db, admin, book, first.start_date.year - 3)
    assert exc.value.detail["code"] == "year_overlap"


def _import_overlap(db, admin, book, year: int):
    """Gleiche Tage, anders abgegrenzt: Kalenderjahr statt 01.08.–31.07. (Stichtag zurückgestellt)."""
    from app.models.entities import CycleConfig

    for cfg in db.scalars(select(CycleConfig).where(CycleConfig.tenant_id == book.tenant_id)):
        cfg.reset_month, cfg.reset_day = 12, 31
    db.flush()
    return _import(db, admin, book, f"Datum;Betrag\n01.12.{year};5.00\n".encode(), replace=True)


def test_dates_without_year_ask_for_fiscal_year_then_import(db):
    """Entscheid 30.12.2026: «3.1.» ohne Wochentag nie still einem Jahr zuordnen; Vorschau bietet die Geschäftsjahre an,
    nach der Wahl liegt jede Zeile im gewählten Jahr. Ohne Wahl ist nur das Übernehmen gesperrt."""
    tenant, bank, book, admin = setup_book(db, "B0 ohne Jahr", method="cashbook")
    raw = "Datum;Text;Betrag\n3.1.;Beitrag;80.00\n15.3.;Porto;-12.00\n".encode()
    preview = _preview(db, admin, book, raw)
    assert preview.undated_rows == 2 and preview.years == []
    assert all(r.warnings == ["year_missing"] for r in preview.rows)
    labels = {o.label: o.start for o in preview.undated_options}
    assert "2019" in labels and preview.undated_options[0].start > preview.undated_options[-1].start
    with pytest.raises(HTTPException) as exc:
        _import(db, admin, book, raw)
    assert exc.value.detail["code"] == "year_required"
    assert db.scalar(select(func.count()).select_from(FinanceArchiveBatch).where(FinanceArchiveBatch.book_id == book.id)) == 0
    chosen = _preview(db, admin, book, raw, undated_year=labels["2019"])
    assert [r.entry_date for r in chosen.rows] == [date(2019, 1, 3), date(2019, 3, 15)]
    assert [(y.label, y.rows, y.income_rappen, y.expense_rappen) for y in chosen.years] == [("2019", 2, 8_000, 1_200)]
    result = _import(db, admin, book, raw, undated_year=labels["2019"])
    assert [(b.year_label, b.rows) for b in result.batches] == [("2019", 2)]
    with pytest.raises(HTTPException) as exc:
        _preview(db, admin, book, raw, undated_year=labels["2019"] + timedelta(days=1))
    assert exc.value.detail["code"] == "year_invalid"
