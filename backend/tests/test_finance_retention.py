"""Aufbewahrung Finanzen (FX, 1790): Löschvorschlag «Finanzdaten des Geschäftsjahres» über alle
Bücher, Löschung von Rechnungen/Zahlungen/Kontoauszugzeilen/Belegen (Journal bleibt), Mandanten-
trennung, Pflichtfrist >= 10 Jahre, und die eigenen Rechnungen in der persönlichen Datenauskunft.

Qualitätsregel Finanzen: Die betroffenen Datensätze werden unabhängig nachgezählt (``preview_counts``
gegen eine zweite, in der Testdatei formulierte Herleitung) und nach der Löschung geprüft."""
from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select, text

from app.core.swiss_date import swiss_today
from app.core.storage import MAIN, get_object_store
from app.models import FinanceReceipt, FinanceTransaction, FiscalYear, RetentionProposal, StoredFile
from app.models.entities import BankStatementImport, BankStatementLine, Invoice, InvoicePayment
from app.services import finance_book_service, finance_retention_service as fr, tenant_retention_service as retention
from tests.factories import make_app_user, make_finance_account, make_tenant


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))


OLD = swiss_today().year - 12           # Jahresende liegt > 10 Jahre zurück -> fällig
RECENT = swiss_today().year - 1         # Vorjahr -> nicht fällig


def _closed_year(db, tenant_id, book_id, year: int) -> FiscalYear:
    fy = FiscalYear(
        tenant_id=tenant_id, book_id=book_id, start_date=date(year, 1, 1), end_date=date(year, 12, 31),
        label=str(year), status="closed", closed_at=datetime.now(UTC),
    )
    db.add(fy)
    db.flush()
    return fy


def _issued_invoice(db, tenant_id, book_id, *, number, issue_year, recipient_user_id=None, total=5000) -> Invoice:
    inv = Invoice(
        tenant_id=tenant_id, book_id=book_id, status="issued", number=number, number_year=issue_year, number_seq=1,
        recipient_user_id=recipient_user_id, recipient_snapshot={"name": "Empfänger"}, creditor_snapshot={"name": "Verein"},
        currency="CHF", total_rappen=total, paid_rappen=0, issue_date=date(issue_year, 6, 1),
        due_date=date(issue_year, 7, 1), reference_type="NON",
    )
    db.add(inv)
    db.flush()
    return inv


def _bank_line(db, tenant_id, book_id, account_id, *, bank_ref, booking_year) -> BankStatementLine:
    imp = db.scalar(select(BankStatementImport).where(BankStatementImport.finance_account_id == account_id))
    if imp is None:
        imp = BankStatementImport(
            tenant_id=tenant_id, book_id=book_id, finance_account_id=account_id, format="camt053",
            file_sha256=f"sha-{account_id}", status="parsed",
        )
        db.add(imp)
        db.flush()
    line = BankStatementLine(
        tenant_id=tenant_id, book_id=book_id, import_id=imp.id, finance_account_id=account_id, bank_ref=bank_ref,
        booking_date=date(booking_year, 5, 5), amount_rappen=5000, currency="CHF", status="booked",
    )
    db.add(line)
    db.flush()
    return line


def _receipt_in_year(db, tenant_id, book_id, account_id, year: int) -> tuple[FinanceReceipt, StoredFile]:
    # Buchung im (noch offenen) Jahr anlegen, damit die Jahressperre den Insert nicht blockiert.
    tx = FinanceTransaction(account_id=account_id, book_id=book_id, amount=50, description="Beleg", transaction_date=date(year, 3, 3))
    db.add(tx)
    db.flush()
    get_object_store().put_bytes(db, MAIN, f"finanzen/{year}.pdf", b"%PDF-1.4 beleg", content_type="application/pdf")
    stored = StoredFile(tenant_id=tenant_id, original_name=f"{year}.pdf", mime_type="application/pdf",
                        storage_path=f"finanzen/{year}.pdf", scan_status="clean", context_type="finanzen")
    db.add(stored)
    db.flush()
    receipt = FinanceReceipt(tenant_id=tenant_id, transaction_id=tx.id, stored_file_id=stored.id)
    db.add(receipt)
    db.flush()
    return receipt, stored


def _setup_tenant_with_old_year(db, name: str):
    tenant = make_tenant(db, name)
    account = make_finance_account(db, tenant.id, name="Kasse")
    book_id = finance_book_service.default_book_id(db, tenant.id)
    # Belege-Buchung VOR dem Schliessen des Jahres (Jahressperre).
    receipt, stored = _receipt_in_year(db, tenant.id, book_id, account.id, OLD)
    _issued_invoice(db, tenant.id, book_id, number=f"R{OLD}-1", issue_year=OLD)
    old_inv = db.scalar(select(Invoice).where(Invoice.tenant_id == tenant.id, Invoice.number == f"R{OLD}-1"))
    db.add(InvoicePayment(tenant_id=tenant.id, invoice_id=old_inv.id, amount_rappen=5000, paid_on=date(OLD, 7, 2), source="manual"))
    _bank_line(db, tenant.id, book_id, account.id, bank_ref=f"ref-old-{tenant.id}", booking_year=OLD)
    # Daten eines NICHT fälligen Jahres (Vorjahr), die bleiben müssen.
    _issued_invoice(db, tenant.id, book_id, number=f"R{RECENT}-1", issue_year=RECENT)
    _bank_line(db, tenant.id, book_id, account.id, bank_ref=f"ref-recent-{tenant.id}", booking_year=RECENT)
    db.flush()
    year = _closed_year(db, tenant.id, book_id, OLD)
    return tenant, book_id, account, year, receipt, stored


def test_finance_retention_due_years(db):
    """Fälliger Löschvorschlag nur für das abgeschlossene Jahr, dessen Ende > 10 Jahre zurückliegt."""
    tenant, book_id, account, year, _receipt, _stored = _setup_tenant_with_old_year(db, "Aufbewahrung Finanzen")
    # Ein zweites, aktuelles abgeschlossenes Jahr darf NICHT vorgeschlagen werden.
    _closed_year(db, tenant.id, book_id, RECENT)

    due = fr.due_fiscal_years(db, tenant.id, 10)
    assert [d["subject_id"] for d in due] == [year.id]
    assert "Hauptbuch" in due[0]["label"] and str(OLD) in due[0]["label"]

    retention.save_policy(db, tenant.id, {"finance_years": 10})
    retention.refresh_proposals(db, tenant.id)
    proposals = list(db.scalars(select(RetentionProposal).where(RetentionProposal.tenant_id == tenant.id, RetentionProposal.kind == "finance_year")))
    assert len(proposals) == 1 and proposals[0].subject_id == year.id


def test_finance_retention_counts_match_independent_recount(db):
    tenant, book_id, account, year, _r, _s = _setup_tenant_with_old_year(db, "Nachrechnung")
    counts = fr.preview_counts(db, tenant.id, year.id)
    # Unabhängige Herleitung: genau eine Rechnung, eine Zahlung, eine Bankzeile, ein Beleg im alten Jahr.
    assert counts == {"invoices": 1, "payments": 1, "bank_lines": 1, "receipts": 1, "billing_drafts": 0}


def test_finance_retention_deletes_year_data_keeps_journal_and_recent(db):
    tenant, book_id, account, year, receipt, stored = _setup_tenant_with_old_year(db, "Löschen")
    receipt_id, stored_id = receipt.id, stored.id  # vor der Löschung festhalten (ORM-Objekt wird danach entfernt)
    retention.save_policy(db, tenant.id, {"finance_years": 10})
    retention.refresh_proposals(db, tenant.id)
    db.commit()
    proposal = db.scalar(select(RetentionProposal).where(RetentionProposal.tenant_id == tenant.id, RetentionProposal.kind == "finance_year"))

    result = retention.decide(db, tenant.id, [proposal.id], action="apply", user_id=None)
    assert result["applied"] == 1 and result["failed"] == 0

    # Altes Jahr: Rechnung, Zahlung, Bankzeile, Beleg samt Datei weg.
    assert db.scalar(select(Invoice).where(Invoice.tenant_id == tenant.id, Invoice.number == f"R{OLD}-1")) is None
    assert db.scalar(select(InvoicePayment).where(InvoicePayment.tenant_id == tenant.id)) is None
    assert db.scalar(select(BankStatementLine).where(BankStatementLine.bank_ref == f"ref-old-{tenant.id}")) is None
    assert db.scalar(select(FinanceReceipt).where(FinanceReceipt.id == receipt_id)) is None
    assert db.scalar(select(StoredFile).where(StoredFile.id == stored_id, StoredFile.deleted_at.is_(None))) is None
    # Journal bleibt (abgeschlossenes Jahr unveränderlich): die Buchung des Belegs steht noch.
    assert db.scalar(select(FinanceTransaction).where(FinanceTransaction.book_id == book_id)) is not None
    # Nicht fälliges Jahr bleibt vollständig.
    assert db.scalar(select(Invoice).where(Invoice.tenant_id == tenant.id, Invoice.number == f"R{RECENT}-1")) is not None
    assert db.scalar(select(BankStatementLine).where(BankStatementLine.bank_ref == f"ref-recent-{tenant.id}")) is not None


def test_finance_retention_tenant_isolation(db):
    """Die Löschung eines Mandanten lässt die Finanzdaten eines anderen unberührt; der Vorschlag eines
    Mandanten nennt nie ein Geschäftsjahr eines anderen."""
    a, book_a, _acc_a, year_a, _ra, _sa = _setup_tenant_with_old_year(db, "Mandant A")
    b, book_b, _acc_b, year_b, _rb, _sb = _setup_tenant_with_old_year(db, "Mandant B")
    assert all(d["subject_id"] != year_b.id for d in fr.due_fiscal_years(db, a.id, 10))
    # Fremdes Geschäftsjahr über den Dienst: nichts gelöscht (kein Existenz-Orakel).
    assert fr.delete_fiscal_year_data(db, a.id, year_b.id) == {"invoices": 0, "payments": 0, "bank_lines": 0, "receipts": 0}
    db.commit()
    # B unverändert.
    assert db.scalar(select(Invoice).where(Invoice.tenant_id == b.id, Invoice.number == f"R{OLD}-1")) is not None
    # Jetzt A löschen: B bleibt.
    fr.delete_fiscal_year_data(db, a.id, year_a.id)
    db.commit()
    assert db.scalar(select(Invoice).where(Invoice.tenant_id == a.id, Invoice.number == f"R{OLD}-1")) is None
    assert db.scalar(select(Invoice).where(Invoice.tenant_id == b.id, Invoice.number == f"R{OLD}-1")) is not None


def test_finance_retention_never_auto_applies(db):
    """finance_year ist nicht in AUTO_KINDS: der Job legt nur Vorschläge an, löscht aber nie selbst."""
    assert "finance_year" not in retention.AUTO_KINDS
    tenant, book_id, _acc, year, _r, _s = _setup_tenant_with_old_year(db, "Kein Auto")
    retention.save_policy(db, tenant.id, {"finance_years": 10, "auto_apply": True})
    db.commit()
    retention.run_job(db)
    # Vorschlag da, aber Rechnung noch vorhanden (nicht automatisch gelöscht).
    assert db.scalar(select(RetentionProposal).where(RetentionProposal.tenant_id == tenant.id, RetentionProposal.kind == "finance_year", RetentionProposal.status == "open")) is not None
    assert db.scalar(select(Invoice).where(Invoice.tenant_id == tenant.id, Invoice.number == f"R{OLD}-1")) is not None


def test_finance_years_minimum_enforced(db):
    """Die Pflichtfrist lässt sich nicht unter 10 Jahre setzen (DB-CHECK)."""
    tenant = make_tenant(db, "Mindestfrist")
    retention.save_policy(db, tenant.id, {"finance_years": 10})
    db.flush()
    with pytest.raises(Exception):
        db.execute(text("UPDATE tenant_retention_policy SET finance_years = 5 WHERE tenant_id = :t"), {"t": tenant.id})
        db.flush()


def test_personal_export_includes_own_invoices(db):
    """Datenauskunft: die eigenen Rechnungen, Zahlungen und Erinnerungen der Person."""
    from app.services.data_export import personal

    tenant = make_tenant(db, "Auskunft Rechnungen")
    person = make_app_user(db, email="rechnung@example.com", tenant_id=tenant.id)
    account = make_finance_account(db, tenant.id, name="Kasse")
    book_id = finance_book_service.default_book_id(db, tenant.id)
    inv = _issued_invoice(db, tenant.id, book_id, number="R-ME-1", issue_year=RECENT, recipient_user_id=person.id, total=12000)
    db.add(InvoicePayment(tenant_id=tenant.id, invoice_id=inv.id, amount_rappen=12000, paid_on=date(RECENT, 8, 1), source="manual"))
    # Rechnung an eine andere Person darf nicht erscheinen.
    other = make_app_user(db, email="andere@example.com", tenant_id=tenant.id)
    _issued_invoice(db, tenant.id, book_id, number="R-OTHER-1", issue_year=RECENT, recipient_user_id=other.id)
    db.flush()

    data = personal.collect(db, person)
    assert [r["number"] for r in data["invoices"]] == ["R-ME-1"]
    assert data["invoices"][0]["total"] == 120.0
    assert [p["amount"] for p in data["invoice_payments"]] == [120.0]


def test_finance_retention_deletes_old_supplier_invoices(db):
    """1.19 GP6: erfasste Lieferantenrechnungen (mit Zahlung und Auftragszeile) des fälligen Jahres fallen mit weg,
    jüngere bleiben; ohne Aufbewahrungs-Freigabe bleibt die Rechnung unveränderlich."""
    from app.models.supplier_invoice_entities import SupplierInvoice

    tenant, book_id, account, year, _receipt, _stored = _setup_tenant_with_old_year(db, "Kreditoren alt")
    partner = db.execute(text(
        "INSERT INTO business_partner (tenant_id, kind, name) VALUES (:t, 'organization', 'Alt AG') RETURNING id"), {"t": tenant.id}).scalar_one()
    expense = db.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND kind = 'expense' AND NOT is_group LIMIT 1"),
                         {"b": book_id}).scalar_one()
    ids = {}
    for label, yr in (("old", OLD), ("recent", RECENT)):
        inv = db.execute(text(
            "INSERT INTO supplier_invoice (tenant_id, book_id, partner_id, status, total_rappen, net_rappen, creditor_name, "
            "invoice_date, due_date, captured_at, creditor_iban) VALUES (:t, :b, :p, 'draft', 1000, 1000, 'Alt AG', :d, :d, now(), "
            "'CH9300762011623852957') RETURNING id"), {"t": tenant.id, "b": book_id, "p": partner, "d": date(yr, 3, 1)}).scalar_one()
        db.execute(text(
            "INSERT INTO supplier_invoice_line (tenant_id, invoice_id, position, description, amount_rappen, net_rappen, expense_account_id) "
            "VALUES (:t, :i, 1, 'Material', 1000, 1000, :e)"), {"t": tenant.id, "i": inv, "e": expense})
        db.execute(text("UPDATE supplier_invoice SET status = 'open' WHERE id = :i"), {"i": inv})
        db.execute(text(
            "INSERT INTO supplier_invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) VALUES (:t, :i, 400, :d, 'manual')"),
            {"t": tenant.id, "i": inv, "d": date(yr, 3, 5)})
        db.execute(text("UPDATE supplier_invoice SET status = 'partially_paid', paid_rappen = 400 WHERE id = :i"), {"i": inv})
        ids[label] = inv
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    db.execute(text("SAVEPOINT guard"))
    with pytest.raises(Exception, match="immutable"):
        db.execute(text("DELETE FROM supplier_invoice WHERE id = :i"), {"i": ids["old"]})
    db.execute(text("ROLLBACK TO SAVEPOINT guard"))
    retention.save_policy(db, tenant.id, {"finance_years": 10})
    db.commit()
    result = fr.delete_fiscal_year_data(db, tenant.id, year.id)
    assert result["supplier_invoices"] == 1
    assert db.get(SupplierInvoice, ids["old"]) is None
    assert db.get(SupplierInvoice, ids["recent"]) is not None
    assert db.execute(text("SELECT count(*) FROM supplier_invoice_payment WHERE invoice_id = :i"), {"i": ids["old"]}).scalar_one() == 0
