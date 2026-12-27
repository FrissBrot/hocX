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
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select, text as sql
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.lock_ids import FINANCE_ARCHIVE_LOCK_NAMESPACE
from app.core.secret_crypto import decrypt_secret, encrypt_secret
from app.core.storage import MAIN, get_object_store, key_from_legacy_path, storage_work_dir
from app.documents.strings import normalize_language
from app.models import FinanceArchiveExport, FinanceBook, FiscalYear
from app.models.entities import Invoice
from app.services import accounting_export, accounting_reports
from app.services.data_export import workbook
from app.services.data_export.archive import EncryptedZip, safe_name, validate_password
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
               i.total_rappen, i.paid_rappen, i.fees_rappen, i.fees_paid_rappen, i.currency, i.status, i.reference,
               b.name AS book
        FROM invoice i JOIN finance_book b ON b.id = i.book_id AND b.tenant_id = i.tenant_id
        WHERE i.tenant_id = :t AND i.status <> 'draft'
        ORDER BY i.issue_date NULLS LAST, i.id
    """, {"t": tenant_id})
    headers = [
        _t(lang, "col.book"), _t(lang, "col.number"), _t(lang, "col.issue_date"), _t(lang, "col.due_date"),
        _t(lang, "finance.recipient"), _t(lang, "col.total"), _t(lang, "col.paid"), _t(lang, "col.fees"),
        _t(lang, "col.fees_paid"), _t(lang, "col.currency"), _t(lang, "col.status"), _t(lang, "col.reference"),
    ]
    return workbook.Sheet(
        title=safe_name(_t(lang, "finance.invoices"), "Rechnungen", max_length=31),
        headers=headers,
        rows=[
            [r["book"], r["number"], _fmt_date(r["issue_date"]), _fmt_date(r["due_date"]), r["recipient"],
             _franken(r["total_rappen"]), _franken(r["paid_rappen"]), _franken(r["fees_rappen"]), _franken(r["fees_paid_rappen"]),
             r["currency"], r["status"], r["reference"]]
            for r in rows
        ],
    )


def _supplier_invoice_sheet(db: Session, tenant_id: int, lang: str) -> workbook.Sheet:
    """Lieferantenrechnungen (1.19 GP6): erfasste Rechnungen samt Stornos (Aufbewahrung), ohne Entwürfe."""
    rows = _rows(db, """
        SELECT i.number, i.supplier_reference, i.invoice_date, i.due_date, i.vat_date, i.creditor_name,
               i.total_rappen, i.paid_rappen, i.currency, i.status, i.reference, b.name AS book
        FROM supplier_invoice i JOIN finance_book b ON b.id = i.book_id AND b.tenant_id = i.tenant_id
        WHERE i.tenant_id = :t AND i.status <> 'draft'
        ORDER BY i.invoice_date NULLS LAST, i.id
    """, {"t": tenant_id})
    headers = [
        _t(lang, "col.book"), _t(lang, "col.number"), _t(lang, "col.reference"), _t(lang, "col.issue_date"), _t(lang, "col.due_date"),
        _t(lang, "col.vat_date"), _t(lang, "finance.supplier"), _t(lang, "col.total"), _t(lang, "col.paid"), _t(lang, "col.currency"), _t(lang, "col.status"),
    ]
    return workbook.Sheet(
        title=safe_name(_t(lang, "finance.supplierInvoices"), "Lieferantenrechnungen", max_length=31),
        headers=headers,
        rows=[
            [r["book"], r["number"], r["supplier_reference"], _fmt_date(r["invoice_date"]), _fmt_date(r["due_date"]),
             _fmt_date(r["vat_date"]), r["creditor_name"],
             _franken(r["total_rappen"]), _franken(r["paid_rappen"]), r["currency"], r["status"]]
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

    # Lieferantenrechnungen (1.19 GP6): Liste und ihre Belege (Original bleibt erhalten, Aufbewahrung).
    supplier_folder = _t(lang, "finance.folderSupplierInvoices")
    archive.add_bytes(f"{supplier_folder}/{_t(lang, 'finance.supplierInvoices')}.xlsx",
                      workbook.build([_supplier_invoice_sheet(db, tenant_id, lang)]))
    supplier_receipts = _rows(db, """
        SELECT i.number, s.original_name, s.storage_path
        FROM finance_receipt r
        JOIN supplier_invoice i ON i.id = r.supplier_invoice_id AND i.tenant_id = r.tenant_id
        JOIN stored_file s ON s.id = r.stored_file_id
        WHERE r.tenant_id = :t AND i.status <> 'draft' AND s.scan_status = 'clean' AND s.deleted_at IS NULL
        ORDER BY i.number, r.id
    """, {"t": tenant_id})
    for row in supplier_receipts:
        member = f"{supplier_folder}/{safe_name((row['number'] or '') + ' - ' + (row['original_name'] or ''), 'Beleg', max_length=120)}"
        if not _add_object(archive, MAIN, row["storage_path"], member, work):
            stats["receipts_missing"] += 1

    # Finanz-Archiv (1.19 B0): importierte Altjahre, gekennzeichnet «Import/Archiv (ungeprüft)»
    from app.services.data_export.tenant import archive_sheet

    archive_rows = archive_sheet(db, tenant_id, lang)
    if archive_rows.rows:
        archive.add_bytes(f"{_t(lang, 'finance.archiveFile')}.xlsx", workbook.build([archive_rows]))

    readme = _t(lang, "finance.readme", tenant=tenant_name, date=_fmt_date(_today())).replace("\\n", "\n")
    archive.add_bytes(f"{_t(lang, 'file.readme')}.txt", readme.encode("utf-8"))
    return stats


def _today():
    from app.services.todo_fine_service import today

    return today()


# ── Asynchroner Auftrag (1.18, Paket 7) ────────────────────────────────────────────────────────
#
# Vorher baute die Admin-Route das Archiv synchron (konnte Minuten dauern und blockierte den
# Löschdialog). Jetzt stösst der Plattform-Admin den Bau an, der Hintergrundjob
# ``finance_archive_export`` baut das AES-ZIP und legt es im Objektspeicher ab; die Datei ist danach
# ``FINANCE_ARCHIVE_TTL`` abrufbar und wird dann vom selben Job gelöscht. Rechte und Verschlüsselung
# bleiben unverändert (Plattform-Admin + Step-up «tenant-delete», AES-ZIP §4.4).

FINANCE_ARCHIVE_TTL = timedelta(days=7)
# Ein Bau, der so lange "running" bleibt, ist mit dem Prozess gestorben (Neustart, OOM).
STALE_RUNNING = timedelta(hours=6)
ACTIVE_STATUSES = ("queued", "running")


class ArchiveInProgress(Exception):
    """Für den Mandanten entsteht bereits ein Finanzarchiv."""


def _object_key(archive: FinanceArchiveExport) -> str:
    return key_from_legacy_path(str(Path(settings.export_root) / "finance-archive" / f"{archive.id}.zip"))


def request_archive(db: Session, *, tenant_id: int, admin_id: int | None, password: str, language: str | None) -> FinanceArchiveExport:
    """Legt einen Finanzarchiv-Auftrag an (Passwort verschlüsselt bis zum Bau). Prüfen und Anlegen
    unter einer Sperre je Mandant, damit nie zwei Archive gleichzeitig entstehen (kein Doppelarchiv)."""
    secret = validate_password(password)
    db.execute(sql("SELECT pg_advisory_xact_lock(:ns, :tenant_id)"), {"ns": FINANCE_ARCHIVE_LOCK_NAMESPACE, "tenant_id": tenant_id})
    active = db.scalar(
        select(FinanceArchiveExport.id).where(
            FinanceArchiveExport.tenant_id == tenant_id, FinanceArchiveExport.status.in_(ACTIVE_STATUSES)
        )
    )
    if active is not None:
        raise ArchiveInProgress()
    job = FinanceArchiveExport(
        tenant_id=tenant_id, requested_by_admin=admin_id,
        language=normalize_language(language), password_encrypted=encrypt_secret(secret),
    )
    db.add(job)
    db.flush()
    return job


def list_archives(db: Session, tenant_id: int, limit: int = 10) -> list[FinanceArchiveExport]:
    return list(db.scalars(
        select(FinanceArchiveExport).where(FinanceArchiveExport.tenant_id == tenant_id)
        .order_by(FinanceArchiveExport.created_at.desc()).limit(limit)
    ))


def process_pending(db: Session) -> dict[str, int]:
    """Job finance_archive_export: abgelaufene Dateien löschen, hängende Läufe beenden, dann höchstens
    einen wartenden Auftrag bauen (ein grosses Archiv soll den Takt nicht für alle blockieren)."""
    result = {"expired": _expire(db), "stale": _fail_stale(db), "built": 0, "failed": 0}
    job = db.scalar(
        select(FinanceArchiveExport).where(FinanceArchiveExport.status == "queued")
        .order_by(FinanceArchiveExport.created_at).limit(1).with_for_update(skip_locked=True)
    )
    if job is None:
        return result
    job.status, job.started_at = "running", datetime.now(UTC)
    db.commit()
    try:
        _build(db, job)
        result["built"] += 1
    except Exception as exc:  # noqa: BLE001 - Auftrag als fehlgeschlagen markieren, Fehler ins Fehlerprotokoll
        from app.core.error_log import record_system_error

        db.rollback()
        _logger.exception("Finanzarchiv %s fehlgeschlagen", job.id)
        record_system_error(db, exc=exc, tenant_id=job.tenant_id)
        job = db.get(FinanceArchiveExport, job.id)
        if job is not None:
            job.status, job.finished_at, job.password_encrypted = "failed", datetime.now(UTC), None
            job.error = type(exc).__name__
            db.commit()
        result["failed"] += 1
    return result


def _expire(db: Session) -> int:
    now = datetime.now(UTC)
    jobs = list(db.scalars(
        select(FinanceArchiveExport).where(FinanceArchiveExport.status == "done", FinanceArchiveExport.expires_at < now)
    ))
    store = get_object_store()
    for job in jobs:
        if job.object_key:
            store.delete(db, MAIN, job.object_key)
        job.status, job.object_key = "expired", None
    if jobs:
        db.commit()
    return len(jobs)


def _fail_stale(db: Session) -> int:
    cutoff = datetime.now(UTC) - STALE_RUNNING
    jobs = list(db.scalars(
        select(FinanceArchiveExport).where(FinanceArchiveExport.status == "running", FinanceArchiveExport.started_at < cutoff)
    ))
    for job in jobs:
        job.status, job.finished_at, job.password_encrypted, job.error = "failed", datetime.now(UTC), None, "timeout"
    if jobs:
        db.commit()
    return len(jobs)


def _build(db: Session, job: FinanceArchiveExport) -> None:
    from app.models import Tenant

    password = decrypt_secret(job.password_encrypted or "")
    lang = normalize_language(job.language)
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == job.tenant_id)) or ""
    work = storage_work_dir("finance-archive")
    archive = EncryptedZip(password, directory=work)
    try:
        stats = _write_contents(db, archive, job.tenant_id, tenant_name, lang, work)
        archive.close()
        key = _object_key(job)
        info = get_object_store().put_file(db, MAIN, key, archive.path, content_type="application/zip")
    except Exception:
        archive.discard()
        raise
    archive.path.unlink(missing_ok=True)
    try:
        now = datetime.now(UTC)
        job.status, job.finished_at, job.expires_at = "done", now, now + FINANCE_ARCHIVE_TTL
        job.object_key, job.size_bytes, job.password_encrypted = key, info.size, None
        job.books, job.years, job.invoices = stats["books"], stats["years"], stats["invoices"]
        job.receipts_missing = stats["receipts_missing"]
        job.filename = f"Finanzarchiv-{safe_name(tenant_name, 'Organisation')}-{now:%Y%m%d}.zip"
        db.commit()
    except Exception:
        # Ohne gespeicherte Zeile fände der Ablauf-Job das Archiv nie mehr (z. B. wenn der Verein
        # während des Baus gelöscht wurde): eigenes Objekt wieder weg (vgl. tenant_data_export).
        db.rollback()
        try:
            get_object_store().delete(db, MAIN, key)
            db.commit()
        except Exception:  # noqa: BLE001 - Aufräumen best effort, der ursprüngliche Fehler zählt
            db.rollback()
            _logger.exception("Finanzarchiv %s: Archiv nach Fehlschlag nicht gelöscht", key)
        raise
