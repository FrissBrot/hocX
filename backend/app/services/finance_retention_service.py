"""Aufbewahrung Finanzen (FX, 1790): Löschvorschlag und Löschpfad für die Finanzdaten eines
abgeschlossenen Geschäftsjahres, über ALLE Bücher eines Mandanten.

Die gesetzliche Aufbewahrungspflicht (OR Art. 958f, 10 Jahre) lebt im bestehenden
``tenant_retention_service``-Mechanismus weiter: die Art ``finance_year`` liefert je abgeschlossenem
Geschäftsjahr (je Buch) einen Vorschlag, sobald das Jahresende ``finance_years`` Jahre zurückliegt.
Der Vorschlag wird **nie** automatisch umgesetzt (nicht in ``AUTO_KINDS``); erst wenn der
Mandanten-Admin ihn bestätigt, löscht ``delete_fiscal_year_data`` die Finanzdaten dieses Buchjahres:

* **Rechnungen** (``invoice`` mit ``issue_date`` im Jahr, dieses Buch) samt Positionen, Zahlungen,
  Versand, Erinnerungen (FK-Kaskade).
  Entwürfe mit Leistungen aus der Projekt-Verrechnung werden vorher wie «Entwurf löschen» freigegeben.
* **Kontoauszugzeilen** (``bank_statement_line`` mit Buchungs-/Valutadatum im Jahr, dieses Buch).
* **Belege** (``finance_receipt`` an Buchungen/Journalbuchungen im Jahr, dieses Buch) samt Datei.

Das **Journal/Hauptbuch selbst bleibt** (abgeschlossene Jahre sind unveränderlich, HX001): der
Jahresabschluss/Schnappschuss ist der dauerhafte Nachweis; gelöscht werden die Quelldokumente, deren
Frist abgelaufen ist. Jede Abfrage ist mandantengebunden (``tenant_id``) und zusätzlich buchscharf.

Die Unveränderlichkeit ausgestellter Rechnungen (``hocx_invoice_guard``, HX006) wird für genau diesen
Lauf durch die session-lokale, mandanten-scharfe Einstellung ``app.finance_retention_tenant``
freigegeben (Migration 1790) und am Ende der Transaktion wieder entwertet.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

from sqlalchemy import select, text as sql
from sqlalchemy.orm import Session

from app.models import FiscalYear, StoredFile

_logger = logging.getLogger(__name__)

KIND = "finance_year"


def due_fiscal_years(
    db: Session, tenant_id: int, finance_years: int, *, only: int | None = None, today: date | None = None
) -> list[dict[str, Any]]:
    """Abgeschlossene Geschäftsjahre aller Bücher des Mandanten, deren Jahresende mindestens
    ``finance_years`` Jahre zurückliegt. ``only`` prüft genau ein Geschäftsjahr (vor dem Umsetzen)."""
    rows = db.execute(
        sql(
            """
            SELECT fy.id, fy.label, fy.end_date, fb.name AS book_name
            FROM fiscal_year fy
            JOIN finance_book fb ON fb.id = fy.book_id AND fb.tenant_id = fy.tenant_id
            WHERE fy.tenant_id = :t
              AND fy.status = 'closed'
              AND fy.end_date < (CAST(COALESCE(:today, now()) AS date) - make_interval(years => :years))
              AND (CAST(:only AS bigint) IS NULL OR fy.id = :only)
            ORDER BY fy.end_date, fy.id
            """
        ),
        {"t": tenant_id, "years": finance_years, "only": only, "today": today},
    ).mappings().all()
    return [
        {
            "kind": KIND,
            "subject_id": row["id"],
            "label": " – ".join(part for part in (row["book_name"], row["label"]) if part),
            "reference_date": row["end_date"],
        }
        for row in rows
    ]


def _counts(db: Session, tenant_id: int, book_id: int, start: date, end: date) -> dict[str, int]:
    """Unabhängige Nachzählung der betroffenen Datensätze (Qualitätsregel Finanzen): dieselbe
    Herleitung wie die Löschung, getrennt formuliert, zur Prüfung in Tests und Berichten."""
    params = {"t": tenant_id, "b": book_id, "s": start, "e": end}
    invoices = db.scalar(
        sql("SELECT count(*) FROM invoice WHERE tenant_id = :t AND book_id = :b AND issue_date BETWEEN :s AND :e"), params
    )
    payments = db.scalar(
        sql(
            "SELECT count(*) FROM invoice_payment p JOIN invoice i ON i.id = p.invoice_id "
            "WHERE i.tenant_id = :t AND i.book_id = :b AND i.issue_date BETWEEN :s AND :e"
        ),
        params,
    )
    bank_lines = db.scalar(
        sql(
            "SELECT count(*) FROM bank_statement_line WHERE tenant_id = :t AND book_id = :b "
            "AND COALESCE(booking_date, value_date) BETWEEN :s AND :e"
        ),
        params,
    )
    receipts = db.scalar(sql(_RECEIPT_IDS_SQL.replace("r.id, r.stored_file_id", "count(*)")), params)
    # Entwürfe mit aktiven Leistungen der Projekt-Verrechnung: werden freigegeben (Leistungen wieder offen), dann gelöscht
    billing_drafts = db.scalar(
        sql(
            "SELECT count(DISTINCT b.invoice_id) FROM billing_item b JOIN invoice i ON i.id = b.invoice_id "
            "WHERE b.tenant_id = :t AND b.released_at IS NULL AND i.tenant_id = :t AND i.book_id = :b "
            "AND i.status = 'draft' AND i.issue_date BETWEEN :s AND :e"
        ),
        params,
    )
    return {
        "invoices": int(invoices or 0),
        "payments": int(payments or 0),
        "bank_lines": int(bank_lines or 0),
        "receipts": int(receipts or 0),
        "billing_drafts": int(billing_drafts or 0),
    }


_RECEIPT_IDS_SQL = """
    SELECT r.id, r.stored_file_id
    FROM finance_receipt r
    LEFT JOIN finance_transaction t ON t.id = r.transaction_id
    LEFT JOIN ledger_entry e ON e.id = r.ledger_entry_id
    WHERE r.tenant_id = :t
      AND (
            (t.book_id = :b AND t.transaction_date BETWEEN :s AND :e)
         OR (e.book_id = :b AND e.entry_date BETWEEN :s AND :e)
      )
"""


def _release_billing_drafts(db: Session, params: dict[str, Any]) -> int:
    """Entwürfe des Jahres mit aktiven Leistungen freigeben (``project_billing_service.release_for_delete``, mit Spur
    im Audit); Rückgabe: Anzahl solcher Entwürfe. Die Rechnung selbst löscht danach der gemeinsame DELETE."""
    from app.models.entities import Invoice
    from app.services import project_billing_service

    ids = list(db.execute(sql(
        "SELECT i.id FROM invoice i WHERE i.tenant_id = :t AND i.book_id = :b AND i.issue_date BETWEEN :s AND :e "
        "AND i.status = 'draft' AND EXISTS (SELECT 1 FROM billing_item bi WHERE bi.tenant_id = i.tenant_id "
        "AND bi.invoice_id = i.id AND bi.released_at IS NULL) ORDER BY i.id FOR UPDATE OF i"
    ), params).scalars())
    released = 0
    for invoice_id in ids:
        invoice = db.scalar(select(Invoice).where(Invoice.id == invoice_id, Invoice.tenant_id == params["t"]))
        if invoice is not None and project_billing_service.release_for_delete(db, invoice, reason="retention"):
            released += 1
    return released


def preview_counts(db: Session, tenant_id: int, fiscal_year_id: int) -> dict[str, int] | None:
    year = db.scalar(select(FiscalYear).where(FiscalYear.id == fiscal_year_id, FiscalYear.tenant_id == tenant_id))
    if year is None:
        return None
    return _counts(db, tenant_id, year.book_id, year.start_date, year.end_date)


def delete_fiscal_year_data(db: Session, tenant_id: int, fiscal_year_id: int) -> dict[str, int]:
    """Löscht Rechnungen, Zahlungen, Kontoauszugzeilen und Belege des Geschäftsjahres (dieses Buch).
    Mandanten- und buchscharf; idempotent (ein zweiter Lauf findet nichts mehr). Das Journal bleibt."""
    from app.services.file_eraser import FileEraser
    from app.services.file_service import FileService

    year = db.scalar(select(FiscalYear).where(FiscalYear.id == fiscal_year_id, FiscalYear.tenant_id == tenant_id))
    if year is None:
        # Fremdes/gelöschtes Jahr: nichts tun (kein Existenz-Orakel, Aufrufer behandelt es als erledigt).
        return {"invoices": 0, "payments": 0, "bank_lines": 0, "receipts": 0}
    # Verteidigung in der Tiefe: Diese Funktion schaltet die Rechnungs-Unveränderlichkeit (HX006) für
    # den Mandanten frei - sie löscht deshalb NUR, wenn das Jahr abgeschlossen und die Pflichtfrist
    # (>= 10 Jahre) abgelaufen ist. So kann die Freigabe auch über einen künftigen Aufrufer nie ein
    # nicht fälliges/offenes Jahr treffen (unabhängig von der Prüfung in decide()).
    from app.models import TenantRetentionPolicy

    policy = db.get(TenantRetentionPolicy, tenant_id)
    finance_years = policy.finance_years if policy is not None and policy.finance_years is not None else 10
    if not due_fiscal_years(db, tenant_id, finance_years, only=fiscal_year_id):
        return {"invoices": 0, "payments": 0, "bank_lines": 0, "receipts": 0}
    book_id, start, end = year.book_id, year.start_date, year.end_date
    params = {"t": tenant_id, "b": book_id, "s": start, "e": end}

    before = _counts(db, tenant_id, book_id, start, end)

    # Unveränderlichkeit ausgestellter Rechnungen (HX006) nur für diesen Mandanten und diese
    # Transaktion aufheben (Migration 1790). set_config(..., true) gilt bis zum nächsten Commit.
    db.execute(sql("SELECT set_config('app.finance_retention_tenant', CAST(:t AS text), true)"), {"t": tenant_id})

    # Belege zuerst sammeln (Dateien erst nach dem Commit endgültig entfernen).
    receipt_rows = db.execute(sql(_RECEIPT_IDS_SQL), params).mappings().all()
    receipt_ids = [row["id"] for row in receipt_rows]
    stored_file_ids = [row["stored_file_id"] for row in receipt_rows]

    # Lieferantenrechnungen (1.19 GP6) nach Rechnungsdatum: Belege sammeln, alte Zahlungsauftrag-Zeilen lösen, dann löschen
    # (Kaskade: Zeilen, Zahlungen, Beleg-Verknüpfungen). Schnappschüsse mit Adresse/IBAN fallen so nach der Frist weg.
    supplier_where = (
        "tenant_id = :t AND book_id = :b AND COALESCE(invoice_date, CAST(created_at AS date)) BETWEEN :s AND :e"
    )
    supplier_files = list(db.execute(sql(
        "SELECT r.stored_file_id FROM finance_receipt r JOIN supplier_invoice i ON i.id = r.supplier_invoice_id "
        "WHERE r.tenant_id = :t AND i.tenant_id = :t AND i.book_id = :b "
        "AND COALESCE(i.invoice_date, CAST(i.created_at AS date)) BETWEEN :s AND :e"
    ), params).scalars())
    stored_file_ids += supplier_files
    db.execute(sql(
        "DELETE FROM payment_order_line WHERE tenant_id = :t AND supplier_invoice_id IN "
        "(SELECT id FROM supplier_invoice WHERE " + supplier_where + ")"  # sql-ok: feste Bedingung aus dieser Funktion
    ), params)
    supplier_deleted = db.execute(sql("DELETE FROM supplier_invoice WHERE " + supplier_where), params).rowcount  # sql-ok: feste Bedingung

    # Entwürfe mit Leistungen aus der Verrechnung (Rechnungsdatum im Jahr, z. B. Altbestand/Import): wie «Entwurf
    # löschen» erst die Leistungen freigeben (Zeit wieder «freigegeben», Position wieder offen), sonst bricht der
    # Trigger hocx_invoice_billing_delete (HX006) die ganze Löschung ab (Finanz-Review K8). Ein Entwurf ist nie
    # verrechnet - die Leistungen gelten danach wieder als offen, ausgestellte Rechnungen behalten ihre (E13).
    drafts_released = _release_billing_drafts(db, params)

    # Rechnungen (Kaskade: Positionen, Zahlungen, Versand, Erinnerungen).
    invoices_deleted = db.execute(
        sql("DELETE FROM invoice WHERE tenant_id = :t AND book_id = :b AND issue_date BETWEEN :s AND :e"), params
    ).rowcount
    # Kontoauszugzeilen (Beleg bleibt sonst zehn Jahre, danach löschbar).
    bank_deleted = db.execute(
        sql(
            "DELETE FROM bank_statement_line WHERE tenant_id = :t AND book_id = :b "
            "AND COALESCE(booking_date, value_date) BETWEEN :s AND :e"
        ),
        params,
    ).rowcount
    # Belege: erst die Verknüpfung, dann die Datei (FileEraser, journalisiert).
    if receipt_ids:
        db.execute(
            sql("DELETE FROM finance_receipt WHERE tenant_id = :t AND id = ANY(:ids)"),
            {"t": tenant_id, "ids": receipt_ids},
        )
    db.flush()

    eraser = FileEraser(FileService())
    erased = 0
    for sf_id in stored_file_ids:
        stored = db.scalar(select(StoredFile).where(StoredFile.id == sf_id, StoredFile.tenant_id == tenant_id))
        if stored is not None:
            eraser.erase(db, stored)
            erased += 1
    db.commit()
    eraser.after_commit(db)

    result = {
        "invoices": int(invoices_deleted or 0),
        "payments": before["payments"],
        "bank_lines": int(bank_deleted or 0),
        "receipts": erased,
        "supplier_invoices": int(supplier_deleted or 0),
        "drafts_released": drafts_released,
    }
    _logger.info(
        "Finanz-Aufbewahrung: Mandant %s, Geschäftsjahr %s (Buch %s) gelöscht: %s",
        tenant_id, fiscal_year_id, book_id, result,
    )
    return result
