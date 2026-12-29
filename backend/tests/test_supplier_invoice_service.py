"""Lieferantenrechnungen (1.19 GP6): Buchungslogik mit unabhängiger Nachrechnung, Unveränderlichkeit, Dubletten,
Vier-Augen, Zahlungsauftrag-Übernahme, Mandantentrennung (RLS).

Qualitätsregel Finanzen 2/3: Invarianten direkt auf den Rohbuchungen (Soll = Haben, Kreditoren-Saldo = offener Betrag,
Kassenbuch-Saldo = Hauptbuch-Saldo je Geldkonto, Aufwand + Vorsteuer = Bezahltes) mit konkreten Rappen-Werten.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.swiss_date import swiss_today
from app.core.tenant_scope import bind_tenant_scope
from app.models.entities import FinanceAccount, FinanceTransaction, LedgerAccount, LedgerLine, PaymentOrderLine
from app.models.supplier_invoice_entities import SupplierInvoice, SupplierInvoicePayment
from app.schemas.payment_order import PaymentOrderCreate
from app.services import business_partner_service, invoice_vat_service, payment_order_service
from app.services import supplier_invoice_service as svc
from tests.bank_setup import setup_book
from tests.factories import make_app_user

pytestmark = pytest.mark.serial

IBAN = "CH9300762011623852957"
QR_IBAN = "CH4431999123000889012"
QRR = "210000000003139471430009017"
TODAY = swiss_today()  # wie der Dienst (Schweizer Datum, nicht UTC)


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


@contextmanager
def _rejected(db, marker: str | None = None):
    db.execute(text("SAVEPOINT rejected"))
    with pytest.raises(DBAPIError) as exc:
        yield
        db.flush()
        _immediate(db)
    db.execute(text("ROLLBACK TO SAVEPOINT rejected"))
    if marker:
        assert marker in str(exc.value)


def _supplier(db, tenant_id, *, kind="organization", iban=IBAN, name="Beispiel Druck GmbH"):
    values = {"street": "Industriestrasse", "building_number": "5", "postal_code": "8000", "town": "Zürich", "country": "CH", "iban": iban}
    if kind == "organization":
        values["name"] = name
    else:
        values.update(first_name="Pia", last_name="Lieferant")
    return business_partner_service.create(db, tenant_id=tenant_id, kind=kind, values=values, roles={"supplier"}, actor=None)


def _account(db, book_id, key):
    return db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key))


def _draft(db, book, admin, partner, lines, *, ref="2027-118", iban=IBAN, ref_type="NON", reference=None, inv_date=None):
    inv_date = inv_date or TODAY  # erst beim Aufruf: TODAY folgt einem Lauf über Mitternacht (tests/_swiss_day.py)
    data = svc.DraftInput(
        partner_public_id=partner.public_id, supplier_reference=ref, invoice_date=inv_date, due_date=inv_date + timedelta(days=30),
        iban=iban, reference_type=ref_type, reference=reference, message=None,
        lines=[{"description": d, "amount_rappen": a, "expense_account_id": _account(db, book.id, k).public_id, "vat_code": c}
               for d, a, k, c in lines],
    )
    return svc.create_draft(db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, data=data)


def _ledger(db, book_id):
    rows = db.execute(
        select(LedgerAccount.template_key, func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen))
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(LedgerLine.book_id == book_id).group_by(LedgerAccount.template_key)
    ).all()
    return {k: int(v) for k, v in rows}


def _balanced(db, book_id):
    rows = db.execute(
        select(LedgerLine.entry_id, func.sum(LedgerLine.debit_rappen), func.sum(LedgerLine.credit_rappen))
        .where(LedgerLine.book_id == book_id).group_by(LedgerLine.entry_id)
    ).all()
    assert all(int(d) == int(c) for _e, d, c in rows)


def _cash(db, account_id):
    return int(db.scalar(select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0))
                         .where(FinanceTransaction.account_id == account_id)) or 0)


def _money_ledger(db, account_id):
    la = db.scalar(select(LedgerAccount.id).where(LedgerAccount.finance_account_id == account_id))
    return int(db.scalar(select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0))
                         .where(LedgerLine.ledger_account_id == la)) or 0)


def _bank(db, bank):
    return db.get(FinanceAccount, bank.id)


# --- doppelte Buchhaltung ---------------------------------------------------------------------------


def test_double_capture_pay_and_reconcile(db):
    tenant, bank, book, admin = setup_book(db, "GP6 Doppisch")
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, [("Flyer", 30_000, "material", None), ("Druck Lager", 18_000, "camp_house", None)])
    assert inv.status == "draft" and inv.total_rappen == 48_000 and inv.number is None
    svc.capture(db, inv, actor_user_id=admin.user_id)
    _immediate(db)
    assert inv.status == "open" and inv.number.startswith(f"LR{TODAY.year}-") and inv.approved_at is not None
    assert inv.creditor_town == "Zürich" and inv.creditor_iban == IBAN and not inv.address_protected
    ledger = _ledger(db, book.id)
    assert ledger["payables"] == -48_000 and ledger["material"] == 30_000 and ledger["camp_house"] == 18_000
    _balanced(db, book.id)
    # Teilzahlung, dann Rest
    p1, tx1 = svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=20_000, paid_on=TODAY, finance_account=_bank(db, bank))
    assert inv.status == "partially_paid" and inv.paid_rappen == 20_000 and len(tx1) == 1
    svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=28_000, paid_on=TODAY, finance_account=_bank(db, bank))
    _immediate(db)
    assert inv.status == "paid"
    ledger = _ledger(db, book.id)
    assert ledger["payables"] == 0  # Kreditoren-Saldo = offener Betrag
    assert _cash(db, bank.id) == -48_000 == _money_ledger(db, bank.id)
    _balanced(db, book.id)
    # Rückgängig der ersten Zahlung -> wieder teilbezahlt, Kreditoren = −20'000
    svc.reverse_payment(db, p1, actor_user_id=admin.user_id, today=TODAY, note="Rückbuchung")
    _immediate(db)
    assert inv.status == "partially_paid" and inv.paid_rappen == 28_000
    assert _ledger(db, book.id)["payables"] == -20_000
    assert _cash(db, bank.id) == -28_000 == _money_ledger(db, bank.id)
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.reverse_payment(db, p1, actor_user_id=admin.user_id, today=TODAY, note="nochmals")
    assert exc.value.code == "already_reversed"


def test_double_with_input_vat(db):
    tenant, bank, book, admin = setup_book(db, "GP6 MWST")
    invoice_vat_service.save_settings(
        db, book, enabled=True, vat_number="CHE-116.281.710 MWST", vat_account_public_id=None, rounding_rappen=1,
        rates=[{"code": "normal", "label": "Normalsatz", "rate_bp": 810, "valid_from": date(2024, 1, 1)},
               {"code": "reduced", "label": "Reduziert", "rate_bp": 260, "valid_from": date(2024, 1, 1)}],
        actor_user_id=admin.user_id,
    )
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, [("Material", 30_000, "material", "normal"), ("Lager", 18_000, "camp_house", "normal"),
                                            ("Lebensmittel", 5_130, "material", "reduced")])
    svc.capture(db, inv, actor_user_id=admin.user_id)
    _immediate(db)
    # unabhängig: 480.00 × 8.1/108.1 = 35.97; 51.30 × 2.6/102.6 = 1.30
    assert inv.vat_rappen == 3_597 + 130 and inv.net_rappen == 53_130 - 3_727
    ledger = _ledger(db, book.id)
    assert ledger["vat_input"] == 3_727 and ledger["payables"] == -53_130
    assert ledger["material"] + ledger["camp_house"] == 53_130 - 3_727
    # Vorsteuer-Zeile ohne Kostenstelle
    vat_acc = _account(db, book.id, "vat_input")
    assert db.scalar(select(func.count()).select_from(LedgerLine).where(
        LedgerLine.ledger_account_id == vat_acc.id, (LedgerLine.project_id.is_not(None)) | (LedgerLine.event_id.is_not(None)))) == 0
    _balanced(db, book.id)


# --- Kassenbuch ------------------------------------------------------------------------------------


def test_cashbook_running_split_with_vat(db):
    tenant, bank, book, admin = setup_book(db, "GP6 Kasse", method="cashbook")
    invoice_vat_service.save_settings(
        db, book, enabled=True, vat_number="CHE-116.281.710 MWST", vat_account_public_id=None, rounding_rappen=1,
        rates=[{"code": "normal", "label": "Normalsatz", "rate_bp": 810, "valid_from": date(2024, 1, 1)}], actor_user_id=admin.user_id,
    )
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, [("A", 10_001, "material", "normal"), ("B", 3_333, "material", None)])
    svc.capture(db, inv, actor_user_id=admin.user_id)
    _immediate(db)
    assert inv.ledger_entry_id is None  # Kassenbuch: Erfassen bucht nichts
    total = inv.total_rappen
    acc = _bank(db, bank)
    pays = []
    for cut in (1, 4_000, 3_333, total - 7_334):
        pays.append(svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=cut, paid_on=TODAY, finance_account=acc)[0])
    _immediate(db)
    assert inv.status == "paid"
    # voll bezahlt: Aufwand = Netto, Vorsteuer = Steuer (unabhängig: 100.01 × 810/10810 = 7.4940 -> 7.49)
    assert inv.vat_rappen == 749
    ledger = _ledger(db, book.id)
    assert ledger["vat_input"] == 749 and ledger["material"] == total - 749
    assert _cash(db, bank.id) == -total == _money_ledger(db, bank.id)
    # Rückgängig einer mittleren Zahlung: Neuaufteilung, gebucht = Sollwert des Restes
    svc.reverse_payment(db, pays[1], actor_user_id=admin.user_id, today=TODAY, note="Storno")
    _immediate(db)
    parts, vat = svc.booked_split(db, inv)
    target = svc.cashbook_target(db, inv, inv.paid_rappen)
    assert (parts, vat) == target
    ledger = _ledger(db, book.id)
    assert ledger["vat_input"] + ledger["material"] == inv.paid_rappen == total - 4_000


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(st.lists(st.integers(1, 9_000), min_size=1, max_size=5), st.lists(st.integers(1, 40), min_size=1, max_size=6),
       st.integers(0, 5))
def test_property_cashbook_payments_and_reversals(db, gross_lines, cut_weights, reverse_index):
    """Zufällige Zeilen, Teilzahlungen und ein Rückgängig: Kassenbuch-Saldo = −bezahlt, Aufteilung = Sollwert."""
    from app.services.invoice_math import allocate_rappen

    db.execute(text("SAVEPOINT prop"))
    try:
        tenant, bank, book, admin = setup_book(db, f"GP6 Prop {len(gross_lines)}-{len(cut_weights)}-{reverse_index}", method="cashbook")
        invoice_vat_service.save_settings(
            db, book, enabled=True, vat_number="CHE-116.281.710 MWST", vat_account_public_id=None, rounding_rappen=1,
            rates=[{"code": "normal", "label": "N", "rate_bp": 810, "valid_from": date(2024, 1, 1)}], actor_user_id=admin.user_id,
        )
        partner = _supplier(db, tenant.id)
        inv = _draft(db, book, admin, partner, [(f"L{i}", g, "material", "normal" if i % 2 == 0 else None) for i, g in enumerate(gross_lines)])
        svc.capture(db, inv, actor_user_id=admin.user_id)
        acc = _bank(db, bank)
        payments = []
        for cut in allocate_rappen(inv.total_rappen, cut_weights):
            if cut:
                payments.append(svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=cut, paid_on=TODAY, finance_account=acc)[0])
        if reverse_index < len(payments):
            svc.reverse_payment(db, payments[reverse_index], actor_user_id=admin.user_id, today=TODAY, note="x")
        _immediate(db)
        assert _cash(db, bank.id) == -inv.paid_rappen == _money_ledger(db, bank.id)
        assert svc.booked_split(db, inv) == svc.cashbook_target(db, inv, inv.paid_rappen)
        from app.services import supplier_invoice_integrity

        assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    finally:
        db.execute(text("ROLLBACK TO SAVEPOINT prop"))


# --- Regeln -----------------------------------------------------------------------------------------


def test_duplicate_blocked_and_after_cancel_allowed(db):
    tenant, bank, book, admin = setup_book(db, "GP6 Dublette")
    partner = _supplier(db, tenant.id)
    first = _draft(db, book, admin, partner, [("X", 1_000, "material", None)], ref="2027-118")
    svc.capture(db, first, actor_user_id=admin.user_id)
    second = _draft(db, book, admin, partner, [("X", 1_000, "material", None)], ref="2027 118")
    assert svc.find_duplicate(db, second).id == first.id
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.capture(db, second, actor_user_id=admin.user_id)
    assert exc.value.code == "duplicate" and exc.value.params["number"] == first.number
    # DB-Schutz zusätzlich (Teil-Unique-Index)
    with _rejected(db, "uq_supplier_invoice_duplicate"):
        db.execute(text("UPDATE supplier_invoice SET status='open', number='LRX', captured_at=now(), creditor_name='X' WHERE id=:i"),
                   {"i": second.id})
    svc.cancel(db, first, actor_user_id=admin.user_id, reason="falscher Betrag", today=TODAY)
    _immediate(db)
    assert _ledger(db, book.id)["payables"] == 0
    svc.capture(db, second, actor_user_id=admin.user_id)
    _immediate(db)
    assert second.status == "open"


def test_immutable_after_capture(db):
    tenant, bank, book, admin = setup_book(db, "GP6 Frei")
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, [("X", 1_000, "material", None)])
    svc.capture(db, inv, actor_user_id=admin.user_id)
    _immediate(db)
    for sql in ("UPDATE supplier_invoice SET total_rappen = 900, net_rappen = 900 WHERE id = :i",
                "UPDATE supplier_invoice SET creditor_iban = 'CH5604835012345678009' WHERE id = :i",
                "UPDATE supplier_invoice SET status = 'draft' WHERE id = :i",
                "DELETE FROM supplier_invoice WHERE id = :i",
                "UPDATE supplier_invoice_line SET amount_rappen = 900, net_rappen = 900 WHERE invoice_id = :i"):
        with _rejected(db, "immutable"):
            db.execute(text(sql), {"i": inv.id})
    # Status/bezahlt nur passend (CHECK + Summe der Zahlungen)
    with _rejected(db):
        db.execute(text("UPDATE supplier_invoice SET status='paid', paid_rappen=1000 WHERE id=:i"), {"i": inv.id})
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.update_draft(db, inv, actor_user_id=admin.user_id, data=svc.DraftInput(partner_public_id=partner.public_id), lock_version=None)
    assert exc.value.code == "not_draft"


def test_overpayment_and_validation(db):
    tenant, bank, book, admin = setup_book(db, "GP6 Regeln")
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, [("X", 1_000, "material", None)])
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=10, paid_on=TODAY, finance_account=_bank(db, bank))
    assert exc.value.code == "not_payable"
    svc.capture(db, inv, actor_user_id=admin.user_id)
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=1_001, paid_on=TODAY, finance_account=_bank(db, bank))
    assert exc.value.code == "amount_exceeds_open"
    # QRR nur mit QR-IBAN; Referenz ohne IBAN abgelehnt
    with pytest.raises(svc.SupplierInvoiceError):
        _draft(db, book, admin, partner, [("X", 1_000, "material", None)], ref="Q1", iban=IBAN, ref_type="QRR", reference=QRR)
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        _draft(db, book, admin, partner, [("X", 1_000, "material", None)], ref="Q2", iban=None, ref_type="QRR", reference=QRR)
    assert exc.value.code == "reference_needs_iban"
    ok = _draft(db, book, admin, partner, [("X", 1_000, "material", None)], ref="Q3", iban=QR_IBAN, ref_type="QRR", reference=QRR)
    assert ok.reference_type == "QRR" and ok.reference == QRR
    # Ertrags-/Kreditorenkonto ist kein Aufwandkonto einer Zeile
    for key in ("member_fees", "payables"):
        with pytest.raises(svc.SupplierInvoiceError):
            _draft(db, book, admin, partner, [("X", 1_000, key, None)], ref=f"K-{key}")
    # Partner ohne Lieferanten-Rolle
    debtor = business_partner_service.create(db, tenant_id=tenant.id, kind="organization", values={"name": "Kunde AG"}, roles={"debtor"}, actor=None)
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        _draft(db, book, admin, debtor, [("X", 1_000, "material", None)], ref="D1", iban=None)
    assert exc.value.code == "partner_not_supplier"


def test_four_eyes_and_payment_order_takeover(db):
    tenant, bank, book, admin = setup_book(db, "GP6 Vier")
    book.supplier_four_eyes = True
    db.flush()
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, [("X", 12_345, "material", None)])
    svc.capture(db, inv, actor_user_id=admin.user_id)
    assert inv.approved_at is None
    order = payment_order_service.create_order(
        db, tenant.id, book.id, PaymentOrderCreate(title="Dez", debtor_name="Verein", debtor_iban=IBAN, lines=[]), actor_user_id=admin.user_id)
    assert svc.payment_issues(db, inv, four_eyes=True, can_see_private=True) == ["not_approved"]
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.take_into_order(db, order, [inv], can_see_private=True)
    assert exc.value.code == "issue_not_approved"
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.approve(db, inv, actor_user_id=admin.user_id)
    assert exc.value.code == "four_eyes_self"
    other = make_app_user(db, email="zweite-gp6@example.com", tenant_id=tenant.id, role_code="admin")
    svc.approve(db, inv, actor_user_id=other.id)
    lines = svc.take_into_order(db, order, [inv], can_see_private=True)
    _immediate(db)
    line = lines[0]
    assert line.amount_rappen == 12_345 and line.creditor_iban == IBAN and line.supplier_invoice_id == inv.id
    assert line.message == "Rechnung 2027-118"
    # gesperrt: Zeile nicht änderbar (Dienst + DB), Rechnung nicht in zweiten Auftrag, nicht stornierbar
    with _rejected(db, "payment_order_line_supplier_locked"):
        db.execute(text("UPDATE payment_order_line SET amount_rappen = 1 WHERE id = :i"), {"i": line.id})
    assert svc.payment_issues(db, inv, four_eyes=True, can_see_private=True) == ["in_order"]
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.cancel(db, inv, actor_user_id=admin.user_id, reason="x", today=TODAY)
    assert exc.value.code == "in_payment_order"
    # Stammsatz-IBAN ändern ändert weder Rechnung noch Auftragszeile (Schnappschuss)
    partner.iban = "CH5604835012345678009"
    db.flush()
    db.refresh(inv)
    assert inv.creditor_iban == IBAN and db.get(PaymentOrderLine, line.id).creditor_iban == IBAN
    # Export ok; nach Zahlung von Hand ist die Zeile veraltet -> Export verweigert
    assert svc.stale_order_lines(db, order) == []
    svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=100, paid_on=TODAY, finance_account=_bank(db, bank))
    assert svc.stale_order_lines(db, order) == [inv.number]
    with pytest.raises(payment_order_service.PaymentOrderError) as exc:
        payment_order_service.build_export(db, order)
    assert exc.value.code == "supplier_line_stale"
    # Auftrag löschen -> Rechnung wieder frei
    payment_order_service.delete_order(db, order)
    assert "in_order" not in svc.payment_issues(db, inv, four_eyes=True, can_see_private=True)


def test_private_supplier_protected_and_po_trigger_checks(db):
    tenant, bank, book, admin = setup_book(db, "GP6 Privat")
    person = _supplier(db, tenant.id, kind="person")
    inv = _draft(db, book, admin, person, [("Reinigung", 5_000, "material", None)], ref="P-1")
    svc.capture(db, inv, actor_user_id=admin.user_id)
    assert inv.address_protected and inv.creditor_name == "Pia Lieferant"
    assert "contact_details_required" in svc.payment_issues(db, inv, four_eyes=False, can_see_private=False)
    order = payment_order_service.create_order(
        db, tenant.id, book.id, PaymentOrderCreate(title="Dez", debtor_name="Verein", debtor_iban=IBAN, lines=[]), actor_user_id=admin.user_id)
    # DB: falsche IBAN oder zu hoher Betrag für eine Lieferanten-Zeile abgelehnt
    for iban, amount in ((QR_IBAN, 5_000), (IBAN, 5_001)):
        with _rejected(db, "payment_order_line_supplier_invalid"):
            db.execute(text(
                "INSERT INTO payment_order_line (tenant_id, order_id, position, creditor_name, creditor_postal_code, creditor_town, "
                "creditor_iban, amount_rappen, supplier_invoice_id) VALUES (:t, :o, 9, 'X', '1', 'Y', :iban, :a, :s)"),
                {"t": tenant.id, "o": order.id, "iban": iban, "a": amount, "s": inv.id})


def test_tenant_isolation_rls(db):
    tenant_a, bank_a, book_a, admin_a = setup_book(db, "GP6 RLS A")
    tenant_b, _bank_b, _book_b, _admin_b = setup_book(db, "GP6 RLS B")
    partner = _supplier(db, tenant_a.id)
    inv = _draft(db, book_a, admin_a, partner, [("X", 1_000, "material", None)])
    svc.capture(db, inv, actor_user_id=admin_a.user_id)
    assert svc.get(db, tenant_b.id, inv.public_id) is None
    db.flush()
    db.expire_all()
    db.execute(text("SET LOCAL ROLE hocx_app"))
    bind_tenant_scope(db, tenant_b.id)
    try:
        assert db.scalar(select(func.count()).select_from(SupplierInvoice)) == 0
        assert db.scalar(select(func.count()).select_from(SupplierInvoicePayment)) == 0
        assert db.execute(text("SELECT count(*) FROM supplier_invoice_line")).scalar_one() == 0
    finally:
        bind_tenant_scope(db, None)
        db.execute(text("RESET ROLE"))
        db.expire_all()
    # Partner eines anderen Mandanten ist nicht wählbar
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        _draft(db, _book_b, _admin_b, partner, [("X", 1_000, "material", None)])
    assert exc.value.code in ("partner_not_found", "expense_account_not_found")


# --- Unabhängige Handrechnung: drei Zeilen auf drei Konten (Prüf-Agent, Qualitätsregel 3) ---------------------------


def _by_key(db, book_id):
    return {k: v for k, v in _ledger(db, book_id).items()}


def test_cashbook_hand_computed_three_accounts(db):
    """Handwerte (nicht aus dem Dienst): 100.00 Material + 50.00 Anlässe zu 8.1 %, 30.00 Verwaltung ohne Satz. Vorsteuer
    150.00 × 810/10810 = 11.2396 -> 11.24, verteilt 7.49 / 3.75; Netto 92.51 / 46.25 / 30.00.
    Zahlung 30.00: Steuer round(30 × 11.24/180) = 1.87, Rest 28.13 -> 15.42 / 7.71 / 5.00.
    Bis 100.00: Steuer 6.24, Netto 51.40 / 25.69 / 16.67. Rückgängig der ersten (Rest 70.00): Steuer 4.37,
    Netto 35.98 / 17.98 / 11.67. Rest 110.00: genau 92.51 / 46.25 / 30.00 / 11.24."""
    tenant, bank, book, admin = setup_book(db, "GP6 Hand", method="cashbook")
    invoice_vat_service.save_settings(
        db, book, enabled=True, vat_number="CHE-116.281.710 MWST", vat_account_public_id=None, rounding_rappen=1,
        rates=[{"code": "normal", "label": "Normalsatz", "rate_bp": 810, "valid_from": date(2024, 1, 1)}], actor_user_id=admin.user_id,
    )
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, [("Material", 10_000, "material", "normal"), ("Anlass", 5_000, "events_expense", "normal"),
                                            ("Verwaltung", 3_000, "admin_expense", None)])
    svc.capture(db, inv, actor_user_id=admin.user_id)
    _immediate(db)
    lines = svc.lines_of(db, inv.id)
    assert [(ln.net_rappen, ln.vat_rappen) for ln in lines] == [(9_251, 749), (4_625, 375), (3_000, 0)]
    acc = _bank(db, bank)

    def expense():
        led = _by_key(db, book.id)
        return [led.get("material", 0), led.get("events_expense", 0), led.get("admin_expense", 0), led.get("vat_input", 0)]

    first, _ = svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=3_000, paid_on=TODAY, finance_account=acc)
    _immediate(db)
    assert expense() == [1_542, 771, 500, 187]
    svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=7_000, paid_on=TODAY, finance_account=acc)
    _immediate(db)
    assert expense() == [5_140, 2_569, 1_667, 624]
    svc.reverse_payment(db, first, actor_user_id=admin.user_id, today=TODAY, note="Storno")
    _immediate(db)
    assert expense() == [3_598, 1_798, 1_167, 437]
    svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=11_000, paid_on=TODAY, finance_account=acc)
    _immediate(db)
    assert expense() == [9_251, 4_625, 3_000, 1_124] and inv.status == "paid"
    assert _cash(db, bank.id) == -18_000 == _money_ledger(db, bank.id)
    from app.services import supplier_invoice_integrity

    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    # Manipulierte Buchung: der Tageslauf meldet sie (nie still korrigiert)
    tx_id = svc.payments_of(db, inv.id)[-1].transaction_ids[0]
    db.execute(text("UPDATE finance_transaction SET amount = amount - 0.01 WHERE id = :i"), {"i": tx_id})
    db.expire_all()
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 1


def test_payment_bookings_locked_in_cashbook_and_line_cannot_move(db):
    """Prüf-Agent B1/S1: Buchungen einer Lieferantenzahlung sind im Kassenbuch gesperrt; eine Zeile wechselt nie die Rechnung."""
    from app.repositories.finance_repository import FinanceConflictError, FinanceRepository

    tenant, bank, book, admin = setup_book(db, "GP6 Sperre")
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, [("X", 1_000, "material", None)], ref="S-1")
    svc.capture(db, inv, actor_user_id=admin.user_id)
    _payment, tx_ids = svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=1_000, paid_on=TODAY, finance_account=_bank(db, bank))
    repo = FinanceRepository()
    tx = db.get(FinanceTransaction, tx_ids[0])
    with pytest.raises(FinanceConflictError) as exc:
        repo._ensure_editable(db, tx)
    assert exc.value.code == "supplier_invoice_payment"
    with pytest.raises(FinanceConflictError) as exc:
        repo.reverse_transaction(db, tx.id, tenant.id, reason="x", today=TODAY)
    assert exc.value.code == "supplier_invoice_payment"
    draft = _draft(db, book, admin, partner, [("Y", 500, "material", None)], ref="S-2")
    with _rejected(db, "immutable"):
        db.execute(text("UPDATE supplier_invoice_line SET invoice_id = :d, position = 99 WHERE invoice_id = :i"),
                   {"d": draft.id, "i": inv.id})


# --- 1.19 GP6b: Skonto, Abschreibung, Vorsteuer laut Beleg (Handwerte, beide Methoden) -------------------------------

_HAND = [("Material", 10_000, "material", "normal"), ("Anlass", 5_000, "events_expense", "normal"),
         ("Verwaltung", 3_000, "admin_expense", None)]


def _vat_book(db, name, method):
    tenant, bank, book, admin = setup_book(db, name, method=method)
    invoice_vat_service.save_settings(
        db, book, enabled=True, vat_number="CHE-116.281.710 MWST", vat_account_public_id=None, rounding_rappen=1,
        rates=[{"code": "normal", "label": "Normalsatz", "rate_bp": 810, "valid_from": date(2024, 1, 1)}], actor_user_id=admin.user_id,
    )
    return tenant, bank, book, admin


_DOUBLE_KEYS = {"events_expense": "camp_house", "admin_expense": "pfila_misc"}


def _hand(method):
    return [(d, a, _DOUBLE_KEYS.get(k, k) if method == "double" else k, c) for d, a, k, c in _HAND]


def _expenses(db, book_id, method):
    led = _ledger(db, book_id)
    keys = [_DOUBLE_KEYS.get(k, k) if method == "double" else k for k in ("material", "events_expense", "admin_expense")] + ["vat_input"]
    return [led.get(k, 0) for k in keys], led.get("payables", 0)


@pytest.mark.parametrize("method", ["cashbook", "double"])
def test_skonto_hand_computed_both_methods(db, method):
    """Skonto 2 % von 180.00 = 3.60; Anteil von Hand: Vorsteuer 3.60 × 11.24/180 = 0.2248 -> 0.22, Rest 3.38 nach Netto
    92.51/46.25/30.00 -> 1.85/0.93/0.60. Danach Aufwand 90.66/45.32/29.40, Vorsteuer 11.02, Geld −176.40 - in beiden Methoden."""
    tenant, bank, book, admin = _vat_book(db, f"GP6b Skonto {method}", method)
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, _hand(method))
    svc.capture(db, inv, actor_user_id=admin.user_id)
    acc = _bank(db, bank)
    svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=8_000, paid_on=TODAY, finance_account=acc)
    svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=9_640, paid_on=TODAY, finance_account=acc)
    discount = svc.add_reduction(db, inv, kind="discount", actor_user_id=admin.user_id, amount_rappen=360, on=TODAY)
    _immediate(db)
    assert inv.status == "paid" and discount.vat_breakdown[0]["vat_rappen"] == 22
    expenses, payables = _expenses(db, book.id, method)
    assert expenses == [9_066, 4_532, 2_940, 1_102] and payables == 0
    assert _cash(db, bank.id) == -17_640 == _money_ledger(db, bank.id)
    _balanced(db, book.id)
    from app.services import supplier_invoice_integrity

    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    # Skonto rückgängig -> wieder 3.60 offen, Aufwand/Vorsteuer wie ohne Skonto im Verhältnis des Bezahlten
    svc.reverse_payment(db, discount, actor_user_id=admin.user_id, today=TODAY, note="kein Skonto")
    _immediate(db)
    assert inv.status == "partially_paid" and svc.open_rappen(inv) == 360
    expenses, payables = _expenses(db, book.id, method)
    assert sum(expenses) == (18_000 if method == "double" else 17_640)
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    # Rest abschreiben -> beglichen; Aufwand + Vorsteuer = Bezahltes
    svc.add_reduction(db, inv, kind="write_off", actor_user_id=admin.user_id, amount_rappen=360, on=TODAY, note="Differenz")
    _immediate(db)
    expenses, payables = _expenses(db, book.id, method)
    assert inv.status == "paid" and sum(expenses) == 17_640 and payables == 0
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    report = svc.input_vat_report(db, book, TODAY.replace(month=1, day=1), TODAY.replace(month=12, day=31))
    assert report == {810: {"captured": 1_124, "reduced": 22}}  # Skonto 22 (Storno des Skontos -22) + Abschreibung 22


def test_write_off_rules_and_declared_vat(db):
    tenant, bank, book, admin = _vat_book(db, "GP6b Beleg", "double")
    partner = _supplier(db, tenant.id)
    hand = _hand("double")
    data = svc.DraftInput(partner_public_id=partner.public_id, supplier_reference="B-1", invoice_date=TODAY,
                          due_date=TODAY + timedelta(days=30), iban=IBAN,
                          lines=[{"description": d, "amount_rappen": a, "expense_account_id": _account(db, book.id, k).public_id, "vat_code": c}
                                 for d, a, k, c in hand],
                          vat_declared=[{"vat_code": "normal", "vat_rappen": 1_130}])
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.create_draft(db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, data=data)
    assert exc.value.code == "vat_declared_out_of_range"
    data.vat_declared = [{"vat_code": "normal", "vat_rappen": 1_126}]
    inv = svc.create_draft(db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, data=data)
    svc.capture(db, inv, actor_user_id=admin.user_id)
    _immediate(db)
    assert inv.vat_rappen == 1_126 and _ledger(db, book.id)["vat_input"] == 1_126
    from app.services import supplier_invoice_integrity

    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.add_reduction(db, inv, kind="write_off", actor_user_id=admin.user_id, amount_rappen=100, on=TODAY, note="x")
    assert exc.value.code == "write_off_not_rest"
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.add_reduction(db, inv, kind="write_off", actor_user_id=admin.user_id, amount_rappen=18_000, on=TODAY, note="")
    assert exc.value.code == "reason_required"
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.add_reduction(db, inv, kind="discount", actor_user_id=admin.user_id, amount_rappen=3_601, on=TODAY)
    assert exc.value.code == "discount_invalid"


def test_skonto_in_payment_order_and_bank(db):
    """Skonto-Bedingung 2 % bis in 10 Tagen: Auftrag zahlt 176.40 (Skonto 3.60), die Belastung bucht Zahlung + Skonto."""
    from lxml import etree

    from app.models.entities import BankStatementImport, BankStatementLine
    from app.services import bank_match, bank_statement_service

    tenant, bank, book, admin = setup_book(db, "GP6b PO")
    partner = _supplier(db, tenant.id)
    data = svc.DraftInput(partner_public_id=partner.public_id, supplier_reference="S-9", invoice_date=TODAY,
                          due_date=TODAY + timedelta(days=30), iban=IBAN, discount_bp=200, discount_until=TODAY + timedelta(days=10),
                          lines=[{"description": "X", "amount_rappen": 18_000, "expense_account_id": _account(db, book.id, "material").public_id}])
    inv = svc.create_draft(db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, data=data)
    svc.capture(db, inv, actor_user_id=admin.user_id)
    order = payment_order_service.create_order(
        db, tenant.id, book.id, PaymentOrderCreate(title="Dez", debtor_name="V", debtor_iban=IBAN, execution_date=TODAY, lines=[]),
        actor_user_id=admin.user_id)
    line = svc.take_into_order(db, order, [inv], can_see_private=True)[0]
    assert line.amount_rappen == 17_640 and line.supplier_discount_rappen == 360
    _n, xml = payment_order_service.build_export(db, order)
    assert etree.fromstring(xml).findtext(".//{*}InstdAmt") == "176.40"
    record = BankStatementImport(tenant_id=tenant.id, book_id=book.id, finance_account_id=bank.id, format="camt053",
                                 file_sha256="gp6b", line_count=0, status="parsed")
    db.add(record)
    db.flush()
    bl = BankStatementLine(tenant_id=tenant.id, book_id=book.id, import_id=record.id, finance_account_id=bank.id, bank_ref="b1",
                           amount_rappen=-17_640, currency="CHF", value_date=TODAY, status="new", end_to_end_id=f"PO{order.id}L1")
    db.add(bl)
    db.flush()
    bl.suggestion = bank_match.match_line(db, bl, has_invoicing=True)
    bl.status = "suggested"
    assert bl.suggestion["confidence"] == "exact" and bl.suggestion["discount_rappen"] == 360
    bank_statement_service.confirm_line(db, bl, actor_user_id=admin.user_id, has_invoicing=True)
    _immediate(db)
    db.refresh(inv)
    assert inv.status == "paid" and _ledger(db, book.id)["payables"] == 0 and _ledger(db, book.id)["material"] == 17_640
    from app.services import supplier_invoice_integrity

    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    bank_statement_service.undo_line(db, bl, actor_user_id=admin.user_id, today=TODAY)
    _immediate(db)
    db.refresh(inv)
    assert inv.status == "open" and _ledger(db, book.id)["payables"] == -18_000 and _cash(db, bank.id) == 0
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


@pytest.mark.parametrize("method", ["cashbook", "double"])
def test_reduction_path_independent_reviewer_case(db, method):
    """Prüf-Agent S1 (Handrechnung): 10.00 zu 8.1 % (Vorsteuer 0.75). Zahlung 9.00 + Skonto 1.00, Zahlung rückgängig,
    Rest 9.00 abschreiben, Skonto rückgängig, 1.00 zahlen -> wie direkt (1.00 zahlen + 9.00 abschreiben):
    wegunabhängig gemindert = Sollwert(9.00) = 9.00 × 75/1000 = 6.75 -> 0.68 (Hälfte auf), bleibt Vorsteuer 0.07, Aufwand 0.93."""
    tenant, bank, book, admin = _vat_book(db, f"GP6b Weg {method}", method)
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, [("X", 1_000, "material", "normal")], ref=f"W-{method}")
    svc.capture(db, inv, actor_user_id=admin.user_id)
    acc = _bank(db, bank)
    pay, _ = svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=900, paid_on=TODAY, finance_account=acc)
    disc = svc.add_reduction(db, inv, kind="discount", actor_user_id=admin.user_id, amount_rappen=100, on=TODAY)
    svc.reverse_payment(db, pay, actor_user_id=admin.user_id, today=TODAY, note="x")
    svc.add_reduction(db, inv, kind="write_off", actor_user_id=admin.user_id, amount_rappen=900, on=TODAY, note="Rest")
    svc.reverse_payment(db, disc, actor_user_id=admin.user_id, today=TODAY, note="x")
    svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=100, paid_on=TODAY, finance_account=acc)
    _immediate(db)
    led = _ledger(db, book.id)
    assert inv.status == "paid" and (led.get("vat_input", 0), led.get("material", 0)) == (7, 93)
    from app.services import supplier_invoice_integrity

    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    # Manipulation: Art einer Minderung geändert -> Tageslauf meldet es
    last_red = [p for p in svc.payments_of(db, inv.id) if p.kind == "write_off"][0]
    db.execute(text("ALTER TABLE supplier_invoice_payment DISABLE TRIGGER trg_supplier_invoice_payment_guard"))
    db.execute(text("UPDATE supplier_invoice_payment SET kind = 'discount' WHERE id = :i"), {"i": last_red.id})
    db.execute(text("ALTER TABLE supplier_invoice_payment ENABLE TRIGGER trg_supplier_invoice_payment_guard"))
    db.expire_all()
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 1


_PROP_RUN = [0]


@settings(max_examples=10, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(st.lists(st.integers(1, 4_000), min_size=1, max_size=3), st.lists(st.sampled_from(["pay", "disc", "rev"]), min_size=1, max_size=7))
def test_property_reductions_any_order_same_result_both_methods(db, grosses, ops):
    """Zufällige Folge (Zahlung, Skonto, Rückgängig der jüngsten Zeile), dann Rest bezahlen: doppisch und Kassenbuch landen
    auf demselben Aufwand je Konto und derselben Vorsteuer; der Tageslauf findet nichts."""
    # Kein Savepoint: das Einschalten der Buchhaltung (doppisch) committet; eindeutige Namen je Beispiel
    _PROP_RUN[0] += 1
    results = []
    for method in ("cashbook", "double"):
        tenant, bank, book, admin = _vat_book(db, f"GP6b P{_PROP_RUN[0]} {method}", method)
        partner = _supplier(db, tenant.id)
        inv = _draft(db, book, admin, partner, [(f"L{i}", g, "material", "normal" if i % 2 == 0 else None) for i, g in enumerate(grosses)])
        svc.capture(db, inv, actor_user_id=admin.user_id)
        acc = _bank(db, bank)
        rows = []
        for op in ops:
            rest = svc.open_rappen(inv)
            if op == "pay" and rest > 1:
                rows.append(svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=rest // 2, paid_on=TODAY, finance_account=acc)[0])
            elif op == "disc" and rest > 1 and svc.math.discount_rappen(inv.total_rappen, 2_000) > 0:
                # Skonto-Obergrenze 20 % kann bei Kleinstbeträgen 0 sein (z. B. Total 0.02): dann kein Skonto möglich
                rows.append(svc.add_reduction(db, inv, kind="discount", actor_user_id=admin.user_id,
                                              amount_rappen=min(rest // 3 or 1, svc.math.discount_rappen(inv.total_rappen, 2_000)), on=TODAY))
            elif op == "rev" and rows:
                svc.reverse_payment(db, rows.pop(), actor_user_id=admin.user_id, today=TODAY, note="x")
        rest = svc.open_rappen(inv)
        if rest:
            svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=rest, paid_on=TODAY, finance_account=acc)
        _immediate(db)
        from app.services import supplier_invoice_integrity

        assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
        led = _ledger(db, book.id)
        results.append((led.get("material", 0), led.get("vat_input", 0)))
    assert results[0] == results[1]


def test_skonto_line_stale_after_execution_date_moves(db):
    """Prüf-Agent S2: Skonto im Auftrag gilt nur bis zum letzten Skonto-Tag; ein späteres Ausführungsdatum sperrt den Export."""
    tenant, bank, book, admin = setup_book(db, "GP6b Frist")
    partner = _supplier(db, tenant.id)
    data = svc.DraftInput(partner_public_id=partner.public_id, supplier_reference="F-1", invoice_date=TODAY,
                          due_date=TODAY + timedelta(days=30), iban=IBAN, discount_bp=200, discount_until=TODAY + timedelta(days=2),
                          lines=[{"description": "X", "amount_rappen": 18_000, "expense_account_id": _account(db, book.id, "material").public_id}])
    inv = svc.create_draft(db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, data=data)
    svc.capture(db, inv, actor_user_id=admin.user_id)
    order = payment_order_service.create_order(
        db, tenant.id, book.id, PaymentOrderCreate(title="F", debtor_name="V", debtor_iban=IBAN, execution_date=TODAY, lines=[]),
        actor_user_id=admin.user_id)
    svc.take_into_order(db, order, [inv], can_see_private=True)
    assert svc.stale_order_lines(db, order) == []
    order.execution_date = TODAY + timedelta(days=20)
    db.flush()
    assert svc.stale_order_lines(db, order) == [inv.number]
    with pytest.raises(payment_order_service.PaymentOrderError):
        payment_order_service.build_export(db, order)
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.add_reduction(db, inv, kind="discount", actor_user_id=admin.user_id, amount_rappen=100, on=TODAY - timedelta(days=1))
    assert exc.value.code == "date_before_invoice"
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.add_reduction(db, inv, kind="discount", actor_user_id=admin.user_id, amount_rappen=100, on=TODAY + timedelta(days=1))
    assert exc.value.code == "date_in_future"
