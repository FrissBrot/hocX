"""Finanzarchiv vor der Organisations-Löschung (FX, 1.18).

Vor dem endgültigen Löschen eines Vereins muss die Kasse die Finanzdaten für die gesetzliche
Aufbewahrungsfrist (OR Art. 958f, 10 Jahre) herausziehen können. Da nach dem Vormerken zur Löschung
kein Login mehr möglich ist, erzeugt der **Plattform-Admin** dieses Archiv im Löschdialog.

Inhalt (über **alle** Bücher des Mandanten, auch archivierte), als AES-ZIP (pyzipper, §4.4):

* je Buch und Geschäftsjahr das **Journal** als CSV (Banana-Format, ``accounting_export``),
* je Buch und abgeschlossenem Geschäftsjahr die **Jahresrechnung** (Bilanz + Erfolgsrechnung) als
  XLSX, soweit das Buch doppelt geführt wird (``accounting_reports``),
* alle **Rechnungen** als XLSX-Liste und als PDF je Rechnung (``invoice_pdf``),
* alle **Belege** (Dateien an Buchungen).

Mandantengebunden: jede Abfrage filtert ``tenant_id``; das Archiv enthält nie Daten eines anderen
Vereins. Das Passwort kennt nur, wer das Archiv erzeugt.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.storage import MAIN, storage_work_dir
from app.models import FinanceBook, FiscalYear
from app.models.entities import Invoice
from app.services import accounting_export, accounting_reports
from app.services.data_export import workbook
from app.services.data_export.archive import EncryptedZip, safe_name
from app.services.data_export.tenant import _add_object, _fmt_date, _receipts, _rows, _t

_logger = logging.getLogger(__name__)


def _franken(rappen: int | None) -> float | None:
    return float(Decimal(rappen) / Decimal(100)) if rappen is not None else None


def _report_rows(section: accounting_reports.ReportSection, currency: str) -> list[list[object]]:
    out: list[list[object]] = []
    for row in section.rows:
        out.append([row.number or "", ("  " if row.parent_id else "") + row.name, currency, _franken(row.amount_rappen)])
    return out


def _annual_sheets(db: Session, book: FinanceBook, year: FiscalYear, lang: str) -> list[workbook.Sheet]:
    """Bilanz + Erfolgsrechnung eines abgeschlossenen Jahres (nur doppelte Buchhaltung)."""
    headers = [_t(lang, "col.number"), _t(lang, "col.description"), _t(lang, "col.currency"), _t(lang, "col.amount")]
    balance = accounting_reports.balance_sheet(db, book, as_of=year.end_date, currency=book.currency)
    income = accounting_reports.income_statement(db, book, year=year, currency=book.currency)
    assets = _report_rows(balance.assets, book.currency) + [["", _t(lang, "finance.total"), book.currency, _franken(balance.assets_total_rappen)]]
    liabilities = _report_rows(balance.liabilities, book.currency) + [["", _t(lang, "finance.total"), book.currency, _franken(balance.liabilities_total_rappen)]]
    income_rows = _report_rows(income.income, book.currency)
    expense_rows = _report_rows(income.expense, book.currency)
    result = [["", _t(lang, "finance.result"), book.currency, _franken(income.result_rappen)]]
    return [
        workbook.Sheet(title=safe_name(_t(lang, "finance.balanceSheet"), "Bilanz", max_length=31), headers=headers, rows=assets + liabilities),
        workbook.Sheet(title=safe_name(_t(lang, "finance.incomeStatement"), "ER", max_length=31), headers=headers, rows=income_rows + expense_rows + result),
    ]


def _invoice_sheet(db: Session, tenant_id: int, lang: str) -> workbook.Sheet:
    rows = _rows(db, """
        SELECT i.number, i.issue_date, i.due_date, i.recipient_snapshot ->> 'name' AS recipient,
               i.total_rappen, i.paid_rappen, i.currency, i.status, i.reference, b.name AS book
        FROM invoice i JOIN finance_book b ON b.id = i.book_id AND b.tenant_id = i.tenant_id
        WHERE i.tenant_id = :t AND i.status <> 'draft'
        ORDER BY i.issue_date NULLS LAST, i.id
    """, {"t": tenant_id})
    headers = [
        _t(lang, "col.book"), _t(lang, "col.number"), _t(lang, "col.issue_date"), _t(lang, "col.due_date"),
        _t(lang, "finance.recipient"), _t(lang, "col.total"), _t(lang, "col.paid"), _t(lang, "col.currency"),
        _t(lang, "col.status"), _t(lang, "col.reference"),
    ]
    return workbook.Sheet(
        title=safe_name(_t(lang, "finance.invoices"), "Rechnungen", max_length=31),
        headers=headers,
        rows=[
            [r["book"], r["number"], _fmt_date(r["issue_date"]), _fmt_date(r["due_date"]), r["recipient"],
             _franken(r["total_rappen"]), _franken(r["paid_rappen"]), r["currency"], r["status"], r["reference"]]
            for r in rows
        ],
    )


def _write_contents(db: Session, archive: EncryptedZip, tenant_id: int, tenant_name: str, lang: str, work: Path) -> dict[str, int]:
    """Baut den Inhalt; gibt Zähler (Bücher, Jahre, Rechnungen, fehlende Dateien) zurück."""
    stats = {"books": 0, "years": 0, "invoices": 0, "receipts_missing": 0, "annual_failed": 0}
    journal_folder = _t(lang, "finance.folderJournal")
    annual_folder = _t(lang, "finance.folderAnnual")

    books = list(db.scalars(select(FinanceBook).where(FinanceBook.tenant_id == tenant_id).order_by(FinanceBook.sort_index, FinanceBook.id)))
    for book in books:
        stats["books"] += 1
        book_folder = safe_name(book.name, "Buch")
        years = list(db.scalars(
            select(FiscalYear).where(FiscalYear.tenant_id == tenant_id, FiscalYear.book_id == book.id).order_by(FiscalYear.start_date, FiscalYear.id)
        ))
        for year in years:
            stats["years"] += 1
            label = safe_name(year.label, "Jahr")
            csv_text = accounting_export.banana_csv(db, book, year)
            archive.add_bytes(f"{book_folder}/{journal_folder}/{label}.csv", csv_text.encode("utf-8-sig"))
            if book.method == "double" and year.status == "closed":
                try:
                    sheets = _annual_sheets(db, book, year, lang)
                    archive.add_bytes(f"{book_folder}/{annual_folder}/{label}.xlsx", workbook.build(sheets))
                except Exception:  # noqa: BLE001 - eine unberechenbare Jahresrechnung darf das Archiv nicht scheitern lassen
                    stats["annual_failed"] += 1
                    _logger.exception("Finanzarchiv: Jahresrechnung Buch %s, Jahr %s nicht erzeugt", book.id, year.id)

    # Rechnungen: Liste + je Rechnung ein PDF (über alle Bücher).
    rechnungen_folder = _t(lang, "finance.folderInvoices")
    archive.add_bytes(f"{rechnungen_folder}/{_t(lang, 'finance.invoices')}.xlsx", workbook.build([_invoice_sheet(db, tenant_id, lang)]))
    from app.documents import invoice_pdf

    invoices = list(db.scalars(
        select(Invoice).where(Invoice.tenant_id == tenant_id, Invoice.status != "draft").order_by(Invoice.issue_date, Invoice.id)
    ))
    for invoice in invoices:
        try:
            pdf, _sha = invoice_pdf.render_invoice_pdf(db, invoice)
        except Exception:  # noqa: BLE001 - ein nicht renderbares PDF (fehlende Vorlage) überspringen
            _logger.exception("Finanzarchiv: Rechnung %s nicht gerendert", invoice.id)
            continue
        name = safe_name(invoice.number or str(invoice.public_id), "Rechnung")
        archive.add_bytes(f"{rechnungen_folder}/{name}.pdf", pdf)
        stats["invoices"] += 1

    # Belege (Dateien an Buchungen) aus dem bestehenden Vereinsexport-Weg (an finance_transaction) ...
    for namespace, key, member in _receipts(db, tenant_id, lang):
        if not _add_object(archive, namespace, key, member, work):
            stats["receipts_missing"] += 1
    # ... und zusätzlich die an Journalbuchungen (ledger_entry) hängenden Belege (F2), die der
    # Vereinsexport nicht abdeckt - für die Aufbewahrung müssen alle Belege ins Archiv.
    receipts_folder = _t(lang, "tenant.folder.receipts")
    ledger_receipts = _rows(db, """
        SELECT e.entry_date, e.description, s.original_name, s.storage_path, b.name AS book
        FROM finance_receipt r
        JOIN ledger_entry e ON e.id = r.ledger_entry_id AND e.tenant_id = r.tenant_id
        JOIN finance_book b ON b.id = e.book_id AND b.tenant_id = e.tenant_id
        JOIN stored_file s ON s.id = r.stored_file_id
        WHERE r.tenant_id = :t AND r.ledger_entry_id IS NOT NULL AND s.scan_status = 'clean' AND s.deleted_at IS NULL
        ORDER BY b.name, e.entry_date, e.id, r.id
    """, {"t": tenant_id})
    for row in ledger_receipts:
        member = (f"{receipts_folder}/{safe_name(row['book'], 'Buch')}/"
                  f"{safe_name(_fmt_date(row['entry_date']) + ' ' + (row['description'] or '')[:40] + ' - ' + (row['original_name'] or ''), 'Beleg', max_length=120)}")
        if not _add_object(archive, MAIN, row["storage_path"], member, work):
            stats["receipts_missing"] += 1

    readme = _t(lang, "finance.readme", tenant=tenant_name, date=_fmt_date(_today())).replace("\\n", "\n")
    archive.add_bytes(f"{_t(lang, 'file.readme')}.txt", readme.encode("utf-8"))
    return stats


def _today():
    from app.services.todo_fine_service import today

    return today()


def build_now(db: Session, tenant_id: int, tenant_name: str, *, password: str, language: str) -> tuple[Path, dict[str, int]]:
    """Erzeugt das Finanzarchiv synchron (Plattform-Admin, einmaliger Vorgang) und gibt den Pfad der
    fertigen, verschlüsselten ZIP-Datei samt Zählern zurück. Der Aufrufer liefert die Datei aus und
    löscht sie danach."""
    from app.documents.strings import normalize_language

    lang = normalize_language(language)
    work = storage_work_dir("finance-archive")
    archive = EncryptedZip(password, directory=work)
    try:
        stats = _write_contents(db, archive, tenant_id, tenant_name, lang, work)
        archive.close()
    except Exception:
        archive.discard()
        raise
    return archive.path, stats
