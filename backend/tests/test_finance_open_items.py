"""Finanz-Altfehler 1.19: Eröffnung offener Posten nach Kassenbuch → doppelt, Sperrgrund Kundenzahlungen, Prüfläufe.

Qualitätsregel Finanzen: jede Zahl unabhängig nachgerechnet, direkt auf den Rohbuchungen (``ledger_line`` je Konto,
``finance_transaction`` je Geldkonto) gegen eine Referenz in ganzen Rappen aus den Rechnungsdaten des Tests (offen =
Total − Zahlungen − Gutschriften, Ertrag = Total − Gutschriften, ohne Gutschrift genau Netto je Konto). Eigenschaftstest
(Hypothesis) über beliebige Folgen von Teilzahlung, Gutschrift, Rückgängig vor und nach der Umstellung, mit zweitem Buch.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text

from app.api.routes import finance_accounting as accounting_routes
from app.api.routes import finance_invoices as invoice_routes
from app.core.swiss_date import swiss_today
from app.models.entities import (
    FinanceAccount,
    FinanceBook,
    FinanceTransaction,
    FiscalYear,
    Invoice,
    InvoicePayment,
    LedgerAccount,
    LedgerEntry,
    LedgerLine,
)
from app.models.supplier_invoice_entities import SupplierInvoice
from app.repositories.finance_repository import LOCK_INVOICE_PAYMENT, FinanceConflictError, FinanceRepository
from app.schemas import finance_invoice as invoice_schemas
from app.schemas.accounting import AccountingSettingsWrite
from app.services import (
    business_partner_service,
    finance_book_service,
    finance_open_items,
    fiscal_year_service,
    invoice_integrity,
    invoice_ledger,
    invoice_service,
    invoice_vat_service,
    supplier_invoice_integrity,
    supplier_invoice_ledger,
)
from app.services import supplier_invoice_service as ssvc
from tests.bank_setup import income_pid, setup_book
from tests.factories import make_finance_account

pytestmark = pytest.mark.serial

TODAY = swiss_today()
YEAR_START = date(TODAY.year, 1, 1)
IBAN = "CH9300762011623852957"
_RUN = [0]


def _name(prefix: str) -> str:
    _RUN[0] += 1
    return f"ALT {prefix} {_RUN[0]}"


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _switch(db, admin):
    """Buchhaltung einschalten wie in Einstellungen › Finanzen (Kassenbuch → doppelt); committet."""
    numbers = {
        item.account_id: item.suggested_number
        for item in accounting_routes.get_accounting_settings(chart="jugendverein", db=db, user=admin).money_accounts
    }
    accounting_routes.put_accounting_settings(
        AccountingSettingsWrite(enabled=True, chart="jugendverein", money_account_numbers=numbers), db=db, user=admin
    )


def _recent(days: int) -> date:
    """Vor ``days`` Tagen, aber im laufenden Jahr (Tests mit abgeschlossenem Vorjahr laufen auch am 1.-5. Januar)."""
    return max(TODAY - timedelta(days=days), YEAR_START)


def _key_id(db, book_id, key):
    return db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key))


def _ledger(db, book_id, key) -> int:
    """Soll − Haben eines Kontos direkt aus ledger_line (Kassenbuch-Buchungen erscheinen dort über den Trigger)."""
    account = _key_id(db, book_id, key)
    return int(db.scalar(select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0))
                         .where(LedgerLine.ledger_account_id == account)) or 0)


def _income_total(db, book_id) -> int:
    return int(db.scalar(
        select(func.coalesce(func.sum(LedgerLine.credit_rappen - LedgerLine.debit_rappen), 0))
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(LedgerLine.book_id == book_id, LedgerAccount.kind == "income")
    ) or 0)


def _balanced(db, book_id):
    rows = db.execute(select(LedgerLine.entry_id, func.sum(LedgerLine.debit_rappen), func.sum(LedgerLine.credit_rappen))
                      .where(LedgerLine.book_id == book_id).group_by(LedgerLine.entry_id)).all()
    assert all(int(d) == int(c) for _e, d, c in rows)


def _cash(db, account_id) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0))
                         .where(FinanceTransaction.account_id == account_id)) or 0)


def _invoice(db, book, admin, lines: list[tuple[str, int]], *, issue_date: date | None = None) -> Invoice:
    inv = invoice_service.create_draft(
        db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Pia Muster", "postal_code": "9400", "town": "Rorschach", "country": "CH"},
        currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": f"P{i}", "quantity": 1, "unit_rappen": amount, "income_account_id": income_pid(db, book.id, key)}
                     for i, (key, amount) in enumerate(lines)],
    )
    invoice_service.issue_invoice(db, inv, actor_user_id=admin.user_id, issue_date=issue_date or _recent(5))
    db.flush()
    return inv


def _pay(db, inv, bank, admin, amount):
    return invoice_service.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=amount, paid_on=TODAY,
                                       finance_account_public_id=db.get(FinanceAccount, bank.id).public_id)


def _undo(db, payment, inv, admin):
    """Wie der Bankabgleich: alle Buchungen der Zahlung spiegeln, dann die Gegen-Zahlung."""
    mirrors = []
    for tx_id in payment.booking_ids:
        tx = db.get(FinanceTransaction, tx_id)
        mirror = FinanceTransaction(account_id=tx.account_id, book_id=tx.book_id, amount=-tx.amount, description=tx.description,
                                    transaction_date=TODAY, category_id=tx.category_id, event_id=tx.event_id,
                                    project_id=tx.project_id, reversal_of_id=tx.id, reversal_reason="Storno Bankabgleich")
        db.add(mirror)
        db.flush()
        mirrors.append(mirror.id)
    own = set(payment.transaction_ids or [])
    return invoice_service.reverse_payment(
        db, payment, inv, reverse_on=TODAY, actor_user_id=admin.user_id, note="Storno",
        reversal_tx_ids=[m for m, t in zip(mirrors, payment.booking_ids) if t in own], mirror_tx_ids=mirrors,
    )


def _open(inv) -> int:
    return int(inv.total_rappen) - int(inv.paid_rappen)


PRIOR = date(TODAY.year - 1, 12, 20)  # Rechnungsdatum im Vorjahr (wird je Test abgeschlossen)


def _close_year_of(db, book, admin, on: date) -> FiscalYear:
    """Geschäftsjahre bis heute anlegen und das Jahr von ``on`` (samt allen früheren) abschliessen wie in der App."""
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=TODAY, since=on, today=TODAY)
    years = list(db.scalars(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= on)
                            .order_by(FiscalYear.start_date)))
    for year in years:
        fiscal_year_service.close_year(db, book.tenant_id, book.id, year.public_id, actor_user_id=admin.user_id, today=TODAY)
    db.flush()
    return years[-1]


def _entry_date(db, entry_id) -> date:
    return db.get(LedgerEntry, entry_id).entry_date


def _opening_first(db, inv) -> None:
    """Datumsreihenfolge: die Eröffnung (bzw. Ausstellungsbuchung) liegt nie nach einer späteren Buchung der Rechnung
    (Zahlung, Gutschrift, Storno im Hauptbuch) - sonst stünden Debitoren/Kreditoren dazwischen negativ."""
    opening = inv.ledger_entry_id or inv.opening_entry_id
    if opening is None:
        return
    first = _entry_date(db, opening)
    later = [d for (d,) in db.execute(select(LedgerEntry.entry_date).where(
        LedgerEntry.book_id == inv.book_id, LedgerEntry.id > opening, LedgerEntry.description.contains(inv.number)))]
    assert all(first <= d for d in later), (first, later)


def _ledger_between(db, book_id, key, start: date, end: date) -> int:
    """Soll − Haben eines Kontos aus ledger_line, nur Buchungen mit Datum in [start, end] (Periode/Jahr)."""
    account = _key_id(db, book_id, key)
    return int(db.scalar(
        select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0))
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .where(LedgerLine.ledger_account_id == account, LedgerEntry.entry_date >= start, LedgerEntry.entry_date <= end)
    ) or 0)


# --- Altfehler 1: Debitoren-Eröffnung beim Umstellen -----------------------------------------------------------------


def test_switch_opens_unpaid_and_partially_paid_invoices(db):
    tenant, bank, book, admin = setup_book(db, _name("Debitoren"), method="cashbook")
    unpaid = _invoice(db, book, admin, [("member_fees", 12_000)])
    partial = _invoice(db, book, admin, [("member_fees", 6_000), ("donations", 4_000)])
    _pay(db, partial, bank, admin, 3_335)
    paid = _invoice(db, book, admin, [("member_fees", 2_000)])
    _pay(db, paid, bank, admin, 2_000)
    _immediate(db)
    assert _income_total(db, book.id) == 3_335 + 2_000  # Kassenprinzip vor der Umstellung
    _switch(db, admin)
    for inv in (unpaid, partial, paid):
        db.refresh(inv)
    # Ohne Zahlung: normale Ausstellungsbuchung; mit Teilzahlung: Eröffnung des offenen Teils; bezahlt: nichts
    assert unpaid.ledger_entry_id is not None and unpaid.opening_entry_id is None
    assert partial.ledger_entry_id is None and partial.opening_entry_id is not None
    assert paid.ledger_entry_id is None and paid.opening_entry_id is None
    _immediate(db)
    # Referenz: Debitoren = Summe offen; Ertrag = Total aller Rechnungen; je Konto genau Netto
    assert _ledger(db, book.id, "receivables") == 12_000 + (10_000 - 3_335) == _open(unpaid) + _open(partial)
    assert _income_total(db, book.id) == 12_000 + 10_000 + 2_000
    assert _ledger(db, book.id, "member_fees") == -(12_000 + 6_000 + 2_000)
    assert _ledger(db, book.id, "donations") == -4_000
    _balanced(db, book.id)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    # Rest doppisch bezahlen: Debitoren 0, Ertrag unverändert, Kasse = alle Zahlungen
    _pay(db, partial, bank, admin, _open(partial))
    _pay(db, unpaid, bank, admin, 12_000)
    _immediate(db)
    assert partial.status == "paid" and _ledger(db, book.id, "receivables") == 0
    assert _income_total(db, book.id) == 24_000 and _cash(db, bank.id) == 24_000
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    audit = db.execute(text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'finance_accounting.switched'"),
                       {"t": tenant.id}).scalar()
    assert audit["opened"]["receivables"] == 2 and audit["opened"]["receivables_rappen"] == 12_000 + 6_665


def test_cashbook_credit_then_switch_then_credit_again(db):
    """Gutschrift vor und nach der Umstellung: Ertrag = Total − Gutschriften, Debitoren = offen (je Konto Soll-Stand)."""
    tenant, bank, book, admin = setup_book(db, _name("Gutschrift"), method="cashbook")
    inv = _invoice(db, book, admin, [("member_fees", 7_000), ("donations", 3_000)])
    _pay(db, inv, bank, admin, 2_000)
    invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=1_000, reason="Rabatt")
    _switch(db, admin)
    db.refresh(inv)
    _immediate(db)
    assert inv.opening_entry_id is not None
    assert _ledger(db, book.id, "receivables") == 10_000 - 2_000 - 1_000
    assert _income_total(db, book.id) == 10_000 - 1_000
    invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=500, reason="Rabatt 2")
    _pay(db, inv, bank, admin, _open(inv))
    _immediate(db)
    assert inv.status == "credited" and _ledger(db, book.id, "receivables") == 0
    assert _income_total(db, book.id) == 10_000 - 1_500
    assert invoice_integrity.check_tenant(db, tenant.id) == 0


def test_undo_cashbook_payment_after_switch_reopens_and_cancel_clears(db):
    tenant, bank, book, admin = setup_book(db, _name("Wiedereröffnung"), method="cashbook")
    inv = _invoice(db, book, admin, [("member_fees", 5_000), ("donations", 2_500)])
    payment, _ids = _pay(db, inv, bank, admin, 7_500)
    _switch(db, admin)
    db.refresh(inv)
    assert inv.status == "paid" and not invoice_ledger.has_booking(inv)
    reversal = _undo(db, payment, inv, admin)
    _immediate(db)
    # Geld zurück, Rechnung wieder offen: Debitoren = 7'500, Ertrag bleibt 7'500 (Wiedereröffnung «Debitoren an Ertrag»)
    assert inv.status == "issued" and reversal.ledger_entry_id is not None and inv.opening_entry_id == reversal.ledger_entry_id
    assert _ledger(db, book.id, "receivables") == 7_500 and _income_total(db, book.id) == 7_500 and _cash(db, bank.id) == 0
    assert sorted(reversal.booking_ids) == sorted(t.id for t in db.scalars(
        select(FinanceTransaction).where(FinanceTransaction.reversal_of_id.in_(payment.booking_ids))))
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    invoice_service.cancel_invoice(db, inv, actor_user_id=admin.user_id, reason="falsch")
    _immediate(db)
    assert inv.cancel_entry_id is not None
    assert _ledger(db, book.id, "receivables") == 0 and _income_total(db, book.id) == 0
    _balanced(db, book.id)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0


def test_bestand_paid_in_double_without_opening_is_repaired_by_backfill_job(db, monkeypatch):
    """Bestand vor 1.19: Umstellung ohne Eröffnung, danach «Bank an Debitoren» → Debitoren negativ, Ertrag fehlt. Der
    Einmal-Job bringt alles auf den Soll-Stand und setzt die Markierung zurück; ein zweiter Lauf bucht nichts."""
    tenant, bank, book, admin = setup_book(db, _name("Bestand"), method="cashbook")
    inv = _invoice(db, book, admin, [("member_fees", 9_000)])
    other = _invoice(db, book, admin, [("donations", 4_000)])
    _pay(db, other, bank, admin, 1_000)
    with monkeypatch.context() as m:
        m.setattr(finance_open_items, "open_book", lambda db, book, actor_user_id: finance_open_items.OpeningResult())
        m.setattr(invoice_service, "_ensure_opened", lambda *a, **k: None)
        _switch(db, admin)
        _pay(db, inv, bank, admin, 4_000)  # alter Weg: Bank an Debitoren ohne Gegenstück
        _immediate(db)
    assert _ledger(db, book.id, "receivables") == -4_000 and _income_total(db, book.id) == 1_000
    assert invoice_integrity.check_tenant(db, tenant.id) == 2  # Prüflauf erkennt beide
    db.execute(text("UPDATE finance_book SET opening_due = true WHERE id = :b"), {"b": book.id})
    db.expire_all()
    result = finance_open_items.backfill_book(db, book.id)
    assert result.receivables == 2 and result.receivables_rappen == (5_000 + 4_000) + 3_000  # gebuchter Debitoren-Ausgleich
    assert db.get(FinanceBook, book.id).opening_due is False
    assert finance_open_items.backfill_book(db, book.id) is None  # erledigt
    assert _ledger(db, book.id, "receivables") == (9_000 - 4_000) + (4_000 - 1_000)
    assert _income_total(db, book.id) == 13_000
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    db.execute(text("UPDATE finance_book SET opening_due = true WHERE id = :b"), {"b": book.id})
    db.expire_all()
    assert finance_open_items.backfill_book(db, book.id).receivables == 0  # idempotent: nichts doppelt
    assert invoice_integrity.check_tenant(db, tenant.id) == 0


def test_second_book_untouched_by_switch(db):
    tenant, bank, book, admin = setup_book(db, _name("Zwei Bücher"), method="cashbook")
    leader = finance_book_service.create_book(db, tenant.id, name="Leiterkasse", method="cashbook", chart=None, currency=None,
                                              actor_user_id=admin.user_id)
    from app.services import ledger_service

    ledger_service.ensure_chart(db, leader.id)
    cash2 = make_finance_account(db, tenant.id, "Leiter", book_id=leader.id)
    ledger_service.money_account_id(db, cash2.id, leader.id)
    leader.qr_iban = book.qr_iban
    db.flush()
    inv_main = _invoice(db, book, admin, [("member_fees", 3_000)])
    inv_leader = _invoice(db, leader, admin, [("member_fees", 1_500)])
    _switch(db, admin)
    db.refresh(inv_main)
    db.refresh(inv_leader)
    assert inv_main.ledger_entry_id is not None and inv_leader.ledger_entry_id is None
    from app.models.entities import LedgerEntry

    assert db.scalar(select(func.count()).select_from(LedgerEntry).where(LedgerEntry.book_id == leader.id)) == 0
    assert db.get(FinanceBook, leader.id).method == "cashbook"
    assert invoice_integrity.check_tenant(db, tenant.id) == 0


# --- Altfehler 2: Sperrgrund Kundenzahlung ---------------------------------------------------------------------------


def test_payment_bookings_are_locked_in_cashbook(db):
    tenant, bank, book, admin = setup_book(db, _name("Sperre"), method="cashbook")
    inv = _invoice(db, book, admin, [("member_fees", 3_000), ("donations", 1_000)])
    payment, tx_ids = _pay(db, inv, bank, admin, 2_000)
    assert len(tx_ids) == 2 and sorted(payment.booking_ids) == sorted(tx_ids)
    _immediate(db)
    repo = FinanceRepository()
    txs = [db.get(FinanceTransaction, t) for t in tx_ids]
    locks = repo._lock_reasons(db, txs)
    assert {locks[t][0] for t in tx_ids} == {LOCK_INVOICE_PAYMENT} and locks[tx_ids[0]][1] == inv.number
    with pytest.raises(FinanceConflictError) as exc:
        repo.delete_transaction(db, tx_ids[1], tenant.id)
    assert exc.value.code == LOCK_INVOICE_PAYMENT
    with pytest.raises(FinanceConflictError) as exc:
        repo.reverse_transaction(db, tx_ids[0], tenant.id, reason="x", today=TODAY)
    assert exc.value.code == LOCK_INVOICE_PAYMENT
    # Gegenbuchungen einer Rückbuchung sind ebenfalls gesperrt (nicht löschbar wie ein gewöhnliches Storno)
    reversal = _undo(db, payment, inv, admin)
    mirror = reversal.booking_ids[0]
    assert repo._lock_reasons(db, [db.get(FinanceTransaction, mirror)])[mirror][0] == LOCK_INVOICE_PAYMENT


def test_integrity_detects_manipulated_payment_booking(db):
    tenant, bank, book, admin = setup_book(db, _name("Manipulation"), method="double")
    inv = _invoice(db, book, admin, [("member_fees", 5_000)])
    _payment, tx_ids = _pay(db, inv, bank, admin, 2_000)
    _immediate(db)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    db.execute(text("SAVEPOINT manip"))
    db.execute(text("UPDATE finance_transaction SET amount = 15.00 WHERE id = :t"), {"t": tx_ids[0]})
    assert invoice_integrity.check_tenant(db, tenant.id) == 1
    db.execute(text("ROLLBACK TO SAVEPOINT manip"))
    db.execute(text("SAVEPOINT manip2"))
    db.execute(text("UPDATE ledger_line SET debit_rappen = debit_rappen + 5 WHERE entry_id = :e AND debit_rappen > 0"),
               {"e": inv.ledger_entry_id})
    assert invoice_integrity.check_tenant(db, tenant.id) == 1
    db.execute(text("ROLLBACK TO SAVEPOINT manip2"))
    assert invoice_integrity.check_tenant(db, tenant.id) == 0


# --- Altfehler 3: Kreditoren-Eröffnung ---------------------------------------------------------------------------------


def _supplier_invoice(db, book, admin, tenant, lines, *, invoice_date: date | None = None):
    partner = business_partner_service.create(
        db, tenant_id=tenant.id, kind="organization",
        values={"name": "Druck AG", "street": "Weg", "building_number": "1", "postal_code": "8000", "town": "Zürich",
                "country": "CH", "iban": IBAN},
        roles={"supplier"}, actor=None,
    )
    data = ssvc.DraftInput(
        partner_public_id=partner.public_id, supplier_reference=f"R-{_RUN[0]}", invoice_date=invoice_date or _recent(3),
        due_date=TODAY + timedelta(days=30), iban=IBAN, reference_type="NON", reference=None, message=None,
        lines=[{"description": f"Z{i}", "amount_rappen": a,
                "expense_account_id": db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.book_id == book.id,
                                                                                     LedgerAccount.template_key == k)),
                "vat_code": None} for i, (k, a) in enumerate(lines)],
    )
    inv = ssvc.create_draft(db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, data=data)
    ssvc.capture(db, inv, actor_user_id=admin.user_id)
    return inv


def test_switch_opens_supplier_invoices_and_reopens_after_undo(db):
    tenant, bank, book, admin = setup_book(db, _name("Kreditoren"), method="cashbook")
    open_inv = _supplier_invoice(db, book, admin, tenant, [("material", 8_000)])
    part = _supplier_invoice(db, book, admin, tenant, [("material", 6_000), ("events_expense", 4_000)])
    acc = db.get(FinanceAccount, bank.id)
    p1, _ = ssvc.add_payment(db, part, actor_user_id=admin.user_id, amount_rappen=2_500, paid_on=TODAY, finance_account=acc)
    _immediate(db)
    _switch(db, admin)
    db.refresh(open_inv)
    db.refresh(part)
    _immediate(db)
    assert open_inv.ledger_entry_id is not None and part.opening_entry_id is not None
    assert _ledger(db, book.id, "payables") == -(8_000 + 7_500)
    assert _ledger(db, book.id, "material") == 8_000 + 6_000 and _ledger(db, book.id, "events_expense") == 4_000
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    # Rückgängig der Kassenbuch-Zahlung: Geld zurück, Kreditoren wieder voll, Aufwand bleibt
    ssvc.reverse_payment(db, p1, actor_user_id=admin.user_id, today=TODAY, note="Rückbuchung")
    _immediate(db)
    assert _ledger(db, book.id, "payables") == -(8_000 + 10_000) and _cash(db, bank.id) == 0
    assert _ledger(db, book.id, "material") == 14_000 and _ledger(db, book.id, "events_expense") == 4_000
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    # Doppisch bezahlen und stornieren
    ssvc.add_payment(db, part, actor_user_id=admin.user_id, amount_rappen=10_000, paid_on=TODAY, finance_account=acc)
    ssvc.cancel(db, open_inv, actor_user_id=admin.user_id, reason="doppelt", today=TODAY)
    _immediate(db)
    assert _ledger(db, book.id, "payables") == 0 and _ledger(db, book.id, "material") == 6_000
    _balanced(db, book.id)
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def test_cancel_opened_supplier_invoice_after_all_reversed(db):
    tenant, bank, book, admin = setup_book(db, _name("Kred Storno"), method="cashbook")
    inv = _supplier_invoice(db, book, admin, tenant, [("material", 3_000)])
    acc = db.get(FinanceAccount, bank.id)
    p1, _ = ssvc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=1_000, paid_on=TODAY, finance_account=acc)
    _switch(db, admin)
    db.refresh(inv)
    ssvc.reverse_payment(db, p1, actor_user_id=admin.user_id, today=TODAY, note="x")
    ssvc.cancel(db, inv, actor_user_id=admin.user_id, reason="falsch", today=TODAY)
    _immediate(db)
    assert inv.cancel_entry_id is not None
    assert _ledger(db, book.id, "payables") == 0 and _ledger(db, book.id, "material") == 0 and _cash(db, bank.id) == 0
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def test_supplier_paid_in_cashbook_then_undo_after_switch_is_opened(db):
    """Prüf-Agent M1: voll bezahlt im Kassenbuch, Umstellung, Rückgängig → sofort als Kreditor eröffnet (100.00)."""
    tenant, bank, book, admin = setup_book(db, _name("Kred bezahlt"), method="cashbook")
    inv = _supplier_invoice(db, book, admin, tenant, [("material", 6_000), ("events_expense", 4_000)])
    acc = db.get(FinanceAccount, bank.id)
    p1, _ = ssvc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=10_000, paid_on=TODAY, finance_account=acc)
    _switch(db, admin)
    db.refresh(inv)
    assert inv.status == "paid" and not supplier_invoice_ledger.is_double(inv)
    ssvc.reverse_payment(db, p1, actor_user_id=admin.user_id, today=TODAY, note="x")
    _immediate(db)
    assert supplier_invoice_ledger.is_double(inv) and inv.status == "open"
    assert _ledger(db, book.id, "payables") == -10_000 and _cash(db, bank.id) == 0
    assert _ledger(db, book.id, "material") == 6_000 and _ledger(db, book.id, "events_expense") == 4_000
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def test_unresolvable_legacy_payment_does_not_block_switch(db):
    """Prüf-Agent M2: Altzahlung ohne zuordenbare Buchung (Buchung gelöscht) - Umstellung geht, Rechnung wird gemeldet."""
    tenant, bank, book, admin = setup_book(db, _name("Unzuordenbar"), method="cashbook")
    broken = _invoice(db, book, admin, [("member_fees", 5_000)])
    payment, tx_ids = _pay(db, broken, bank, admin, 5_000)
    fine = _invoice(db, book, admin, [("member_fees", 3_000)])
    # Altbestand nachbilden (1.18: keine Aufteilung gespeichert, Kassenbuch-Buchung gelöscht → finance_transaction_id NULL)
    db.execute(text("ALTER TABLE invoice_payment DISABLE TRIGGER trg_invoice_payment_split_check"))
    db.execute(text("UPDATE invoice_payment SET booking_ids = NULL, booked_split = NULL, transaction_ids = NULL WHERE id = :p"),
               {"p": payment.id})
    db.execute(text("ALTER TABLE invoice_payment ENABLE TRIGGER trg_invoice_payment_split_check"))
    db.execute(text("DELETE FROM finance_transaction WHERE id = ANY(:t)"), {"t": tx_ids})
    db.expire_all()
    _switch(db, admin)
    db.refresh(fine)
    assert fine.ledger_entry_id is not None
    audit = db.execute(text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'finance_accounting.switched'"),
                       {"t": tenant.id}).scalar()
    assert audit["opened"]["skipped"] == [broken.number] and audit["opened"]["receivables"] == 1
    assert invoice_integrity.check_tenant(db, tenant.id) == 1  # gemeldet, nicht still übergangen


# --- Eröffnungsdatum (Entscheid Nutzer 25.12.2026) -----------------------------------------------------------------------
# Regel (fiscal_year_service.opening_date): Rechnungsdatum, solange Geschäftsjahr offen und MWST-Periode nicht abgerechnet
# (hocX kennt keine MWST-Abrechnung: massgebend ist der Jahresabschluss), sonst der Umstelltag (Einmal-Job/Nachholen: der
# Tag der Ausführung); ist auch der gesperrt (vorzeitiger Abschluss), der erste offene Tag danach.


def test_opening_date_rule_by_hand(db):
    """Handbeispiele direkt auf der Regel, mit festen Daten (unabhängig vom heutigen Datum)."""
    _tenant, _bank, book, admin = setup_book(db, _name("Datum Regel"), method="cashbook")
    open_doc, switch = date(TODAY.year, 1, 1), TODAY
    # kein Jahr abgeschlossen: Rechnungsdatum, auch weit zurück
    assert fiscal_year_service.opening_date(db, book.tenant_id, book.id, open_doc, switch) == open_doc
    assert fiscal_year_service.opening_date(db, book.tenant_id, book.id, PRIOR, switch) == PRIOR
    # Vorjahr abgeschlossen: Rechnung im Vorjahr → Umstelltag; Rechnung im laufenden Jahr → Rechnungsdatum
    prior_year = _close_year_of(db, book, admin, PRIOR)
    assert fiscal_year_service.locked_until(db, book.id) == prior_year.end_date
    assert fiscal_year_service.opening_date(db, book.tenant_id, book.id, PRIOR, switch) == switch
    assert fiscal_year_service.opening_date(db, book.tenant_id, book.id, prior_year.end_date, switch) == switch
    assert fiscal_year_service.opening_date(db, book.tenant_id, book.id, prior_year.end_date + timedelta(days=1), switch) \
        == prior_year.end_date + timedelta(days=1)
    assert fiscal_year_service.opening_date(db, book.tenant_id, book.id, None, switch) == switch
    # Umstelltag explizit (z. B. Einmal-Job an einem anderen Tag): genau dieser Tag
    other = TODAY - timedelta(days=1) if TODAY - timedelta(days=1) > prior_year.end_date else TODAY
    assert fiscal_year_service.opening_date(db, book.tenant_id, book.id, PRIOR, other) == other
    # laufendes Jahr vorzeitig abgeschlossen: auch der Umstelltag ist gesperrt → erster offener Tag danach
    current = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= TODAY,
                                                 FiscalYear.end_date >= TODAY))
    fiscal_year_service.close_year(db, book.tenant_id, book.id, current.public_id, actor_user_id=admin.user_id, today=TODAY)
    db.flush()
    assert fiscal_year_service.opening_date(db, book.tenant_id, book.id, PRIOR, switch) == current.end_date + timedelta(days=1)
    assert fiscal_year_service.opening_date(db, book.tenant_id, book.id, TODAY, switch) == current.end_date + timedelta(days=1)


def test_switch_open_year_keeps_invoice_date(db):
    """Handbeispiel 1: Rechnung 120.00 vom TODAY−5 im offenen Jahr → Eröffnung mit dem Rechnungsdatum; Teilzahlung im
    Kassenbuch 33.35 → Eröffnung des offenen Teils 66.65 ebenfalls mit dem Rechnungsdatum."""
    tenant, bank, book, admin = setup_book(db, _name("Datum offen"), method="cashbook")
    unpaid = _invoice(db, book, admin, [("member_fees", 12_000)])
    partial = _invoice(db, book, admin, [("member_fees", 10_000)])
    _pay(db, partial, bank, admin, 3_335)
    supplier = _supplier_invoice(db, book, admin, tenant, [("material", 8_000)])
    _switch(db, admin)
    for inv in (unpaid, partial, supplier):
        db.refresh(inv)
    assert _entry_date(db, unpaid.ledger_entry_id) == _recent(5) == unpaid.issue_date
    assert _entry_date(db, partial.opening_entry_id) == _recent(5)
    assert _entry_date(db, supplier.ledger_entry_id) == _recent(3) == supplier.invoice_date
    _immediate(db)
    assert _ledger(db, book.id, "receivables") == 12_000 + 6_665
    assert invoice_integrity.check_tenant(db, tenant.id) == 0 and supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def _vat_on(db, admin):
    invoice_routes.put_invoice_settings(
        invoice_schemas.InvoiceSettingsWrite(qr_iban="CH4431999123000889012", vat=invoice_schemas.VatSettingsWrite(
            enabled=True, vat_number="CHE-123.456.788 MWST", rounding_rappen=1,
            rates=[invoice_schemas.VatRateWrite(code="normal", label="Normalsatz", rate_bp=810, valid_from=date(2024, 1, 1))],
        )), book=None, db=db, user=admin,
    )


def test_switch_closed_year_books_on_switch_day_with_vat_in_current_period(db):
    """Handbeispiel 2/3: MWST-Rechnung im Vorjahr (Netto 100.00 + 8.1 % = 8.10, Total 108.10) und Lieferantenrechnung
    80.00 vom Vorjahr; das Vorjahr ist abgeschlossen (und damit seine MWST-Perioden). Umstellung heute → beide Eröffnungen
    tragen den Umstelltag; Ertrag 100.00, Steuer 8.10 und Aufwand 80.00 stehen im laufenden Jahr, im Vorjahr nichts.
    Die MWST-Auswertung (nach Rechnungsdatum) bleibt unverändert im Vorjahr."""
    tenant, bank, book, admin = setup_book(db, _name("Datum zu"), method="cashbook")
    _vat_on(db, admin)
    vat_inv = invoice_service.create_draft(
        db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Pia Muster", "postal_code": "9400", "town": "Rorschach", "country": "CH"},
        currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": "Kurs", "quantity": 1, "unit_rappen": 10_000,
                      "income_account_id": income_pid(db, book.id, "member_fees"), "vat_code": "normal"}],
    )
    invoice_service.issue_invoice(db, vat_inv, actor_user_id=admin.user_id, issue_date=PRIOR)
    assert int(vat_inv.total_rappen) == 10_810
    supplier = _supplier_invoice(db, book, admin, tenant, [("material", 8_000)], invoice_date=PRIOR)
    prior_year = _close_year_of(db, book, admin, PRIOR)
    _switch(db, admin)
    db.refresh(vat_inv)
    db.refresh(supplier)
    assert _entry_date(db, vat_inv.ledger_entry_id) == TODAY
    assert _entry_date(db, supplier.ledger_entry_id) == TODAY
    _immediate(db)
    start, end = prior_year.start_date, prior_year.end_date
    for key in ("receivables", "member_fees", "vat_payable", "payables", "material"):
        assert _ledger_between(db, book.id, key, start, end) == 0  # nichts in der abgeschlossenen Vorperiode
    year_start = end + timedelta(days=1)
    assert _ledger_between(db, book.id, "member_fees", year_start, TODAY) == -10_000
    assert _ledger_between(db, book.id, "vat_payable", TODAY, TODAY) == -810  # Steuer in der aktuellen Periode
    assert _ledger_between(db, book.id, "receivables", TODAY, TODAY) == 10_810
    assert _ledger_between(db, book.id, "material", TODAY, TODAY) == 8_000
    assert _ledger_between(db, book.id, "payables", TODAY, TODAY) == -8_000
    # Auswertung nach Rechnungsdatum unverändert: die Rechnung zählt im Vorjahr
    report = invoice_vat_service.vat_report(db, db.get(FinanceBook, book.id), start, end)
    assert report.vat_rappen == 810 and report.net_rappen == 10_000 and report.invoice_count == 1
    _balanced(db, book.id)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0 and supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def test_backfill_job_and_lazy_path_use_execution_day_for_closed_year(db, monkeypatch):
    """Einmal-Job und Nachholen vor einer Zahlung (Lazy-Pfad): Rechnung im abgeschlossenen Vorjahr → Tag der Ausführung;
    Rechnung im offenen Jahr → Rechnungsdatum. Zahlen: 90.00 offen (Job), 50.00 davon 20.00 bezahlt (Lazy, 30.00 offen)."""
    tenant, bank, book, admin = setup_book(db, _name("Datum Job"), method="cashbook")
    job_old = _invoice(db, book, admin, [("member_fees", 9_000)], issue_date=PRIOR)
    lazy_old = _invoice(db, book, admin, [("donations", 5_000)], issue_date=PRIOR)
    job_new = _invoice(db, book, admin, [("member_fees", 4_000)])
    _close_year_of(db, book, admin, PRIOR)
    with monkeypatch.context() as m:  # Bestand: umgestellt ohne Eröffnung (vor 1.19)
        m.setattr(finance_open_items, "open_book", lambda db, book, actor_user_id: finance_open_items.OpeningResult())
        _switch(db, admin)
    for inv in (job_old, lazy_old, job_new):
        db.refresh(inv)
        assert not invoice_ledger.has_booking(inv)
    _pay(db, lazy_old, bank, admin, 2_000)  # Lazy-Pfad: zuerst eröffnen, dann doppisch zahlen
    db.refresh(lazy_old)
    assert _entry_date(db, lazy_old.ledger_entry_id) == TODAY
    db.execute(text("UPDATE finance_book SET opening_due = true WHERE id = :b"), {"b": book.id})
    db.expire_all()
    result = finance_open_items.backfill_book(db, book.id)
    assert result.receivables == 2 and result.receivables_rappen == 9_000 + 4_000
    job_old, job_new = db.get(Invoice, job_old.id), db.get(Invoice, job_new.id)
    assert _entry_date(db, job_old.ledger_entry_id) == TODAY
    assert _entry_date(db, job_new.ledger_entry_id) == job_new.issue_date == _recent(5)
    _immediate(db)
    assert _ledger(db, book.id, "receivables") == 9_000 + 3_000 + 4_000
    assert _income_total(db, book.id) == 9_000 + 5_000 + 4_000
    _balanced(db, book.id)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0


def test_supplier_lazy_path_closed_year_uses_today(db, monkeypatch):
    """Lieferantenrechnung 60.00 vom abgeschlossenen Vorjahr, Umstellung ohne Eröffnung (Bestand), Zahlung 25.00 heute:
    Eröffnung am Tag der Zahlung (heute), Kreditoren danach −35.00, Aufwand 60.00."""
    tenant, bank, book, admin = setup_book(db, _name("Datum Kred"), method="cashbook")
    inv = _supplier_invoice(db, book, admin, tenant, [("material", 6_000)], invoice_date=PRIOR)
    _close_year_of(db, book, admin, PRIOR)
    with monkeypatch.context() as m:
        m.setattr(finance_open_items, "open_book", lambda db, book, actor_user_id: finance_open_items.OpeningResult())
        _switch(db, admin)
    db.refresh(inv)
    assert not supplier_invoice_ledger.is_double(inv)
    ssvc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=2_500, paid_on=TODAY,
                     finance_account=db.get(FinanceAccount, bank.id))
    db.refresh(inv)
    assert _entry_date(db, inv.ledger_entry_id) == TODAY
    _immediate(db)
    assert _ledger(db, book.id, "payables") == -3_500 and _ledger(db, book.id, "material") == 6_000
    _balanced(db, book.id)
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def test_lazy_path_backdated_payment_or_credit_opens_no_later_than_it(db, monkeypatch):
    """Prüf-Agent: Nachholen vor einer rückdatierten Zahlung/Gutschrift (Rechnung im abgeschlossenen Vorjahr) eröffnet am
    Datum dieser Buchung, nie danach (sonst Debitoren dazwischen negativ, Gutschrift-MWST vor der Steuer). Zahlen: Kunde
    70.00, Zahlung 30.00 → offen 40.00; Kunde 50.00, Gutschrift 10.00 → offen 40.00, Ertrag 40.00; Kreditor 45.00,
    Zahlung 15.00 → Kreditoren −30.00."""
    tenant, bank, book, admin = setup_book(db, _name("Datum rück"), method="cashbook")
    paid = _invoice(db, book, admin, [("member_fees", 7_000)], issue_date=PRIOR)
    credited = _invoice(db, book, admin, [("donations", 5_000)], issue_date=PRIOR)
    supplier = _supplier_invoice(db, book, admin, tenant, [("material", 4_500)], invoice_date=PRIOR)
    _close_year_of(db, book, admin, PRIOR)
    with monkeypatch.context() as m:
        m.setattr(finance_open_items, "open_book", lambda db, book, actor_user_id: finance_open_items.OpeningResult())
        _switch(db, admin)
    pay_on, credit_on = _recent(2), _recent(4)
    invoice_service.add_payment(db, paid, actor_user_id=admin.user_id, amount_rappen=3_000, paid_on=pay_on,
                                finance_account_public_id=db.get(FinanceAccount, bank.id).public_id)
    invoice_service.credit_invoice(db, credited, actor_user_id=admin.user_id, amount_rappen=1_000, reason="r",
                                   credit_date=credit_on)
    ssvc.add_payment(db, supplier, actor_user_id=admin.user_id, amount_rappen=1_500, paid_on=pay_on,
                     finance_account=db.get(FinanceAccount, bank.id))
    for inv in (paid, credited, supplier):
        db.refresh(inv)
    assert _entry_date(db, paid.ledger_entry_id) == pay_on
    assert _entry_date(db, credited.ledger_entry_id) == credit_on
    assert _entry_date(db, supplier.ledger_entry_id) == pay_on
    _immediate(db)
    for inv in (paid, credited):
        _opening_first(db, inv)
    assert _ledger(db, book.id, "receivables") == 4_000 + 4_000
    assert _ledger(db, book.id, "member_fees") == -7_000 and _ledger(db, book.id, "donations") == -4_000
    assert _ledger(db, book.id, "payables") == -3_000 and _ledger(db, book.id, "material") == 4_500
    _balanced(db, book.id)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0 and supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


# --- Eigenschaftstest: beliebige Folgen vor und nach der Umstellung ----------------------------------------------------


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(
    st.lists(st.integers(1, 400).map(lambda x: x * 5), min_size=1, max_size=3),
    st.lists(st.sampled_from(["pay", "credit", "undo"]), max_size=4),
    st.lists(st.sampled_from(["pay", "credit", "undo", "cancel"]), max_size=4),
    st.sampled_from(["open", "prior_open", "prior_closed"]),
)
def test_property_any_order_before_and_after_switch(db, amounts, before_ops, after_ops, period):
    """Kundenrechnung mit 1-3 Positionen, zufällige Folge vor und nach der Umstellung: nach jedem Schritt Debitoren =
    offen (Referenz aus den Zeilen des Tests), Ertrag = Total − Gutschriften, Kasse = Zahlungen, Prüflauf findet nichts.
    Rechnungsdatum im offenen Jahr, im offenen Vorjahr oder im abgeschlossenen Vorjahr: die Eröffnung trägt das
    Rechnungsdatum bzw. (abgeschlossen) den Umstelltag, und nie ein Datum in einem abgeschlossenen Jahr."""
    keys = ["member_fees", "donations", "events_income"]
    tenant, bank, book, admin = setup_book(db, _name("Prop"), method="cashbook")
    issue = _recent(5) if period == "open" else PRIOR
    inv = _invoice(db, book, admin, [(keys[i], a) for i, a in enumerate(amounts)], issue_date=issue)
    if period == "prior_closed":
        _close_year_of(db, book, admin, PRIOR)
    total = int(inv.total_rappen)
    state = {"paid": 0, "credited": 0, "payments": [], "cancelled": False}

    def run(op):
        open_now = total - state["paid"] - state["credited"]
        if state["cancelled"]:
            return
        if op == "pay" and open_now > 0:
            amount = max(open_now // 2, 1)
            payment, _ = _pay(db, inv, bank, admin, amount)
            state["payments"].append(payment)
            state["paid"] += amount
        elif op == "credit" and open_now > 0:
            amount = max(open_now // 3, 1)
            invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=amount, reason="r")
            state["credited"] += amount
        elif op == "undo" and state["payments"]:
            payment = state["payments"].pop()
            _undo(db, payment, inv, admin)
            state["paid"] -= int(payment.amount_rappen)
        elif op == "cancel" and state["paid"] == 0 and state["credited"] == 0:
            invoice_service.cancel_invoice(db, inv, actor_user_id=admin.user_id, reason="x")
            state["cancelled"] = True

    for op in before_ops:
        run(op)
    _switch(db, admin)
    db.refresh(inv)
    opening = inv.ledger_entry_id or inv.opening_entry_id
    if opening is not None:
        assert _entry_date(db, opening) == (TODAY if period == "prior_closed" else issue)

    def check():
        _immediate(db)
        _opening_first(db, inv)
        expected_open = 0 if state["cancelled"] else total - state["paid"] - state["credited"]
        assert _open(inv) == (total if state["cancelled"] else expected_open)
        assert _ledger(db, book.id, "receivables") == expected_open
        assert _cash(db, bank.id) == state["paid"]
        if invoice_ledger.has_booking(inv) or expected_open or state["cancelled"]:
            assert _income_total(db, book.id) == (0 if state["cancelled"] else total - state["credited"])
        _balanced(db, book.id)
        assert invoice_integrity.check_tenant(db, tenant.id) == 0

    check()
    for op in after_ops:
        run(op)
        check()


@settings(max_examples=10, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(
    st.lists(st.integers(1, 3_000), min_size=1, max_size=3),
    st.lists(st.sampled_from(["pay", "disc", "rev"]), max_size=4),
    st.lists(st.sampled_from(["pay", "disc", "rev"]), max_size=4),
    st.sampled_from(["open", "prior_open", "prior_closed"]),
)
def test_property_supplier_any_order_before_and_after_switch(db, grosses, before_ops, after_ops, period):
    """Lieferantenrechnung: zufällige Zahlung/Skonto/Rückgängig vor und nach der Umstellung. Nach jedem Schritt Kreditoren
    = −offen, Kasse = −Zahlungen, Aufwand gesamt = Total − Minderungen (Referenz aus dem Test), Prüflauf findet nichts."""
    keys = ["material", "events_expense", "admin_expense"]
    tenant, bank, book, admin = setup_book(db, _name("KProp"), method="cashbook")
    invoice_date = _recent(3) if period == "open" else PRIOR
    inv = _supplier_invoice(db, book, admin, tenant, [(keys[i], g) for i, g in enumerate(grosses)], invoice_date=invoice_date)
    if period == "prior_closed":
        _close_year_of(db, book, admin, PRIOR)
    acc = db.get(FinanceAccount, bank.id)
    total = int(inv.total_rappen)
    state = {"money": 0, "reduced": 0, "rows": []}

    def run(op):
        rest = total - state["money"] - state["reduced"]
        if op == "pay" and rest > 1:
            row = ssvc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=rest // 2, paid_on=TODAY, finance_account=acc)[0]
            state["rows"].append(row)
            state["money"] += rest // 2
        elif op == "disc" and rest > 1:
            amount = min(rest // 3 or 1, ssvc.math.discount_rappen(total, 2_000) - state["reduced"])
            if amount > 0:
                row = ssvc.add_reduction(db, inv, kind="discount", actor_user_id=admin.user_id, amount_rappen=amount, on=TODAY)
                state["rows"].append(row)
                state["reduced"] += amount
        elif op == "rev" and state["rows"]:
            row = state["rows"].pop()
            ssvc.reverse_payment(db, row, actor_user_id=admin.user_id, today=TODAY, note="x")
            state["money" if row.kind == "payment" else "reduced"] -= int(row.amount_rappen)

    def check(after: bool):
        _immediate(db)
        assert _cash(db, bank.id) == -state["money"]
        if after and supplier_invoice_ledger.is_double(inv):
            assert _ledger(db, book.id, "payables") == -(total - state["money"] - state["reduced"])
            expense = sum(_ledger(db, book.id, k) for k in keys)
            assert expense == total - state["reduced"]  # ohne MWST: Aufwand = Total − Minderungen
        _balanced(db, book.id)
        assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0

    for op in before_ops:
        run(op)
    check(False)
    _switch(db, admin)
    db.refresh(inv)
    opening = inv.ledger_entry_id or inv.opening_entry_id
    if opening is not None:
        assert _entry_date(db, opening) == (TODAY if period == "prior_closed" else invoice_date)
    check(True)
    for op in after_ops:
        run(op)
        check(True)


# --- Kleinigkeit: Zahlbetrag 0.00 ----------------------------------------------------------------------------------------


def test_zero_total_invoice_rejected_with_clear_code(db):
    tenant, bank, book, admin = setup_book(db, _name("Null"), method="cashbook")
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service.create_draft(
            db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
            third_party={"name": "Pia", "postal_code": "9400", "town": "Rorschach", "country": "CH"}, currency="CHF",
            message=None, event_public_id=None,
            line_inputs=[{"description": "Gratis", "quantity": 1, "unit_rappen": 2, "income_account_id": income_pid(db, book.id)}],
        )
    assert exc.value.code == "total_not_positive"


def test_supplier_ledger_helpers_on_cashbook_invoice_are_noop(db):
    tenant, bank, book, admin = setup_book(db, _name("Kred KB"), method="cashbook")
    inv = _supplier_invoice(db, book, admin, tenant, [("material", 1_000)])
    assert supplier_invoice_ledger.open_invoice(db, inv, actor_user_id=admin.user_id) is None
    assert not supplier_invoice_ledger.is_double(inv)
    assert db.scalar(select(SupplierInvoice.opening_entry_id).where(SupplierInvoice.id == inv.id)) is None
    assert db.scalar(select(func.count()).select_from(InvoicePayment)) is not None
