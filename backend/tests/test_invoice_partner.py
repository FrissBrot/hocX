"""Rechnung an Geschäftspartner (1.19 GP3): dritter Empfängerweg, Snapshot, Adress-Recht (GP-02),
Unveränderlichkeit, Mandantentrennung, Löschen/Anonymisieren, Aufbewahrung, Auskunft.

Qualitätsregel Finanzen: Der Empfängerweg darf **nur** den Empfänger ändern. Jede Buchung wird hier
unabhängig aus den Rohbuchungen (``ledger_line``/``finance_transaction``) nachgerechnet und mit einer
gleichen Rechnung an eine Dritt-Adresse verglichen (Soll = Haben, Debitoren = offener Betrag,
Kassenbuch = Hauptbuch). Der QR-Zahlteil mit Partneradresse ist gegen das SIX-Beispiel «Robert
Schneider AG» -> «Pia-Maria Rutschmann-Schnyder» festgehalten (Golden). Eigenschaftstest mit
Hypothesis: zufällige Positionen, Empfängerwege, Buchhaltungsart und Zahlungen.

Mutationstest (gezielte Mutanten, 22.12.2026, je Mutant Lauf dieser Datei): 16 Mutanten in
``concerns_person``, ``address_protected``/``recipient_kind``, Partner-Snapshot (``has_address``, Art),
Neu-Snapshot beim Ausstellen, «nur aktive Partner», ``due_for_retention`` (offene/junge Rechnungen, Firmen,
Mitglieds-Partner) und ``references``. Alle getötet ausser einem gleichwertigen: ``COALESCE(subject,
recipient)`` → ``COALESCE(recipient, subject)`` - die CHECKs ``ck_invoice_one_recipient`` und
``ck_invoice_subject_with_partner`` verhindern, dass beide zugleich gesetzt sind.

Nur erfundene Testdaten (SIX-Beispielnamen). Läuft in der äusseren Testtransaktion (conftest.db).
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.swiss_date import swiss_today
from app.api.routes import business_partners as partner_routes
from app.api.routes import finance_invoices as routes
from app.core.permissions import P
from app.documents import invoice_pdf
from app.models import PersonContact
from app.models.entities import FinanceTransaction, Invoice, LedgerAccount, LedgerLine
from app.models.partner_entities import BusinessPartner
from app.schemas import finance_invoice as sch
from app.services import business_partner_service as partners
from app.services import invoice_service, tenant_retention_service
from app.services.data_export import personal
from app.services.participant_service import ParticipantService
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_invoice_service import (
    FEATURES as INVOICE_FEATURES,
    _bank_public,
    _income_pid,
    _setup,
)

pytestmark = pytest.mark.serial

FEATURES = INVOICE_FEATURES | {"business_partners"}
CRLF = "\r\n"
KASSE = frozenset({P.FINANCES_READ.value, P.FINANCES_MANAGE.value, P.PARTNERS_READ.value, P.PARTNERS_MANAGE.value})
KASSE_CONTACT = KASSE | {P.PARTICIPANTS_CONTACT_DETAILS.value}
TODAY = swiss_today()


# ── Hilfen ───────────────────────────────────────────────────────────────


def _org(db, name: str, *, method: str = "double"):
    tenant, bank, book, admin = _setup(db, name, method=method)
    db.execute(
        text("INSERT INTO tenant_feature (tenant_id, feature_code, access) VALUES (:t, 'business_partners', 'full') ON CONFLICT DO NOTHING"),
        {"t": tenant.id},
    )
    admin.current_tenant_features = FEATURES
    return tenant, bank, book, admin


def _kasse(db, tenant_id: int, *, contact: bool = False, mfa: bool = True, email: str | None = None):
    account = make_app_user(db, email=email or f"kasse-{tenant_id}-{contact}-{mfa}@example.com", tenant_id=tenant_id, role_code="kassier")
    user = make_current_user(tenant_id, user_id=account.id, permissions=KASSE_CONTACT if contact else KASSE, features=FEATURES)
    user.mfa_verified = mfa
    return user


def _person_partner(db, tenant_id: int, **values) -> BusinessPartner:
    base = {"first_name": "Pia-Maria", "last_name": "Rutschmann-Schnyder", "street": "Grosse Marktgasse",
            "building_number": "28", "postal_code": "9400", "town": "Rorschach", "country": "CH",
            "email": "pia@example.org", "language": "de"}
    base.update(values)
    return partners.create(db, tenant_id=tenant_id, kind="person", values=base, roles={"debtor"}, actor=None)


def _org_partner(db, tenant_id: int, **values) -> BusinessPartner:
    base = {"name": "Holzbau Muster AG", "street": "Industriestrasse", "building_number": "5", "postal_code": "8000",
            "town": "Zürich", "country": "CH", "email": "info@holzbau.example"}
    base.update(values)
    return partners.create(db, tenant_id=tenant_id, kind="organization", values=base, roles={"debtor", "customer"}, actor=None)


def _lines(db, book, amounts=(194975,)):
    income = _income_pid(db, book.id)
    return [sch.InvoiceLineWrite(description=f"Position {i}", quantity=1, unit_rappen=a, income_account_id=income)
            for i, a in enumerate(amounts, start=1)]


def _partner_draft(db, book, user, partner, *, amounts=(194975,), message="Instruction of 15.09.2019"):
    payload = sch.InvoiceCreate(recipient_partner_id=partner.public_id, currency="CHF", message=message, lines=_lines(db, book, amounts))
    return routes.create_invoice(payload, book=None, db=db, user=user)


def _service_partner_draft(db, book, user, partner):
    """Erwartete Fehler über den Dienst prüfen: die Route rollt bei Fehlern zurück (verwirft das Test-Setup)."""
    return invoice_service.create_draft(
        db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=user.user_id, recipient_user_public_id=None,
        third_party=None, currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": "Beitrag", "quantity": 1, "unit_rappen": 1000, "income_account_id": _income_pid(db, book.id)}],
        recipient_partner_public_id=partner.public_id,
    )


def _dues_run(db, tenant_id: int, book_id: int, title: str) -> int:
    from app.models.entities import FiscalYear

    year = TODAY.year
    fy = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book_id, FiscalYear.start_date == date(year, 1, 1)))
    if fy is None:
        fy = FiscalYear(tenant_id=tenant_id, book_id=book_id, start_date=date(year, 1, 1), end_date=date(year, 12, 31), label=str(year), status="open")
        db.add(fy)
        db.flush()
    return db.execute(text(
        "INSERT INTO dues_run (tenant_id, book_id, fiscal_year_id, title, status) VALUES (:t, :b, :f, :title, 'draft') RETURNING id"
    ), {"t": tenant_id, "b": book_id, "f": fy.id, "title": title}).scalar()


def _third_draft(db, book, user, *, amounts=(194975,)):
    payload = sch.InvoiceCreate(
        third_party=sch.ThirdPartyRecipient(name="Pia-Maria Rutschmann-Schnyder", street="Grosse Marktgasse", building_number="28",
                                            postal_code="9400", town="Rorschach", country="CH"),
        currency="CHF", message="Instruction of 15.09.2019", lines=_lines(db, book, amounts),
    )
    return routes.create_invoice(payload, book=None, db=db, user=user)


def _inv(db, read) -> Invoice:
    return db.scalar(select(Invoice).where(Invoice.public_id == read.id))


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


@contextmanager
def _rejected(db, code: str | None = None):
    db.execute(text("SAVEPOINT rejected"))
    with pytest.raises(DBAPIError) as caught:
        yield
    db.execute(text("ROLLBACK TO SAVEPOINT rejected"))
    if code:
        assert code in str(caught.value)


def _audit_count(db, tenant_id: int, action: str) -> int:
    return db.scalar(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = :a"), {"t": tenant_id, "a": action})


# Unabhängige Nachrechnung direkt auf den Rohbuchungen (nicht über ledger_service).
def _raw_balance(db, book_id: int, template_key: str) -> int:
    account_id = db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == template_key))
    rows = db.execute(select(LedgerLine.debit_rappen, LedgerLine.credit_rappen).where(LedgerLine.ledger_account_id == account_id)).all()
    return sum(int(d) - int(c) for d, c in rows)


def _raw_entries_balanced(db, book_id: int) -> bool:
    sums: dict[int, int] = {}
    for entry_id, debit, credit in db.execute(select(LedgerLine.entry_id, LedgerLine.debit_rappen, LedgerLine.credit_rappen).where(LedgerLine.book_id == book_id)):
        sums[entry_id] = sums.get(entry_id, 0) + int(debit) - int(credit)
    return all(value == 0 for value in sums.values())


def _raw_cashbook(db, account_id: int) -> int:
    return sum(int(round(amount * 100)) for (amount,) in db.execute(select(FinanceTransaction.amount).where(FinanceTransaction.account_id == account_id)))


# ── Snapshot, Buchung, QR (Finanz-Kern) ──────────────────────────────────


def test_partner_invoice_books_exactly_like_third_party_and_qr_matches_six(db):
    """Gleiche Rechnung einmal an einen Partner, einmal an eine Dritt-Adresse: Buchungen, Beträge,
    offene Posten identisch; der QR-Zahlteil entspricht dem SIX-Beispiel (nur die Referenz ist
    serverseitig erzeugt)."""
    tenant, bank, book, admin = _org(db, "Robert Schneider AG")
    partner = _person_partner(db, tenant.id, address_extra="c/o Familie Muster")
    via_partner = _inv(db, _partner_draft(db, book, admin, partner))
    assert via_partner.partner_id == partner.id and via_partner.recipient_user_id is None
    invoice_service.issue_invoice(db, via_partner, actor_user_id=admin.user_id)
    _immediate(db)
    after_partner = _raw_balance(db, book.id, "receivables")
    assert after_partner == 194975

    snapshot = via_partner.recipient_snapshot
    assert snapshot["kind"] == "partner_person" and snapshot["partner_number"] == partner.number
    assert (snapshot["name"], snapshot["street"], snapshot["building_number"], snapshot["postal_code"], snapshot["town"]) == (
        "Pia-Maria Rutschmann-Schnyder", "Grosse Marktgasse", "28", "9400", "Rorschach")
    assert snapshot["address_extra"] == "c/o Familie Muster" and snapshot["has_address"] is True
    assert snapshot["email"] == "pia@example.org"

    expected = CRLF.join([
        "SPC", "0200", "1", "CH4431999123000889012",
        "S", "Robert Schneider AG", "Rue du Lac", "1268/2/22", "2501", "Biel", "CH",
        "", "", "", "", "", "", "",
        "1949.75", "CHF",
        "S", "Pia-Maria Rutschmann-Schnyder", "Grosse Marktgasse", "28", "9400", "Rorschach", "CH",
        "QRR", via_partner.reference,
        "Instruction of 15.09.2019", "EPD",
    ])
    assert invoice_pdf.build_payload(via_partner) == expected
    # QRR-Referenz unabhängig geprüft: 27 Ziffern, rekursive Mod-10-Prüfziffer (SIX IG, Anhang)
    table = (0, 9, 4, 6, 8, 2, 7, 1, 3, 5)
    carry = 0
    for digit in via_partner.reference[:26]:
        carry = table[(carry + int(digit)) % 10]
    assert len(via_partner.reference) == 27 and int(via_partner.reference[26]) == (10 - carry) % 10
    # Adresszusatz nur im Brief, nie im QR-Zahlteil (Typ S kennt ihn nicht)
    letter = invoice_pdf._build_data(db, via_partner)["letter"]
    assert letter["recipient_lines"] == ["c/o Familie Muster", "Grosse Marktgasse 28", "9400 Rorschach"]

    via_third = _inv(db, _third_draft(db, book, admin))
    invoice_service.issue_invoice(db, via_third, actor_user_id=admin.user_id)
    _immediate(db)
    assert _raw_balance(db, book.id, "receivables") == 2 * 194975
    assert _raw_balance(db, book.id, "member_fees") == -2 * 194975
    assert _raw_entries_balanced(db, book.id)
    for invoice in (via_partner, via_third):
        invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=94975, paid_on=TODAY,
                                    finance_account_public_id=_bank_public(db, bank.id))
    _immediate(db)
    assert via_partner.status == via_third.status == "partially_paid"
    assert via_partner.paid_rappen == via_third.paid_rappen == 94975
    assert _raw_balance(db, book.id, "receivables") == 2 * (194975 - 94975)
    assert _raw_cashbook(db, bank.id) == 2 * 94975
    assert _raw_entries_balanced(db, book.id)


def test_organization_partner_and_member_partner_snapshots(db):
    tenant, bank, book, admin = _org(db, "Pfadi Snap")
    org = _org_partner(db, tenant.id)
    read = _partner_draft(db, book, admin, org)
    assert read.recipient_kind == "partner_organization"
    assert read.recipient.name == "Holzbau Muster AG" and read.recipient_partner_id == org.public_id

    member = make_app_user(db, email="snap-member@example.com", tenant_id=tenant.id, role_code="reader")
    db.add(PersonContact(tenant_id=tenant.id, user_id=member.id, street="Bahnhofstrasse 1", zip="6000", town="Luzern",
                         address_extra="Postfach 12"))
    db.flush()
    member_partner = partners.create(db, tenant_id=tenant.id, kind="person", values={}, roles={"debtor"}, actor=None, member_user_id=member.id)
    invoice = _inv(db, _partner_draft(db, book, admin, member_partner))
    snap = invoice.recipient_snapshot
    assert snap["kind"] == "partner_person"
    assert (snap["street"], snap["postal_code"], snap["town"], snap["address_extra"]) == ("Bahnhofstrasse 1", "6000", "Luzern", "Postfach 12")
    assert snap["name"] == (member.display_name or f"{member.first_name} {member.last_name}").strip()
    assert invoice.recipient_user_id is None and invoice.partner_id == member_partner.id


def test_incomplete_partner_address_prints_no_half_debtor(db):
    tenant, bank, book, admin = _org(db, "Pfadi Halb")
    partner = _person_partner(db, tenant.id, street=None, building_number=None)
    invoice = _inv(db, _partner_draft(db, book, admin, partner))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    assert invoice.recipient_snapshot["has_address"] is False
    payload = invoice_pdf.build_payload(invoice).split(CRLF)
    assert payload[20:27] == ["", "", "", "", "", "", ""]  # kein Zahlungspflichtiger statt halber Adresse
    no_zip = _person_partner(db, tenant.id, first_name="Ohne", postal_code=None)
    assert _inv(db, _partner_draft(db, book, admin, no_zip)).recipient_snapshot["has_address"] is False
    no_town = _person_partner(db, tenant.id, first_name="Ortlos", town=None)
    assert _inv(db, _partner_draft(db, book, admin, no_town)).recipient_snapshot["has_address"] is False


def test_partner_name_too_long_for_qr_rejected(db):
    tenant, bank, book, admin = _org(db, "Pfadi Lang")
    partner = _person_partner(db, tenant.id, first_name="A" * 40, last_name="B" * 40)
    with pytest.raises(invoice_service.InvoiceError) as caught:
        _service_partner_draft(db, book, admin, partner)
    assert caught.value.code == "recipient_name_too_long"


def test_snapshot_taken_at_issue_and_frozen_after(db):
    tenant, bank, book, admin = _org(db, "Pfadi Frisch")
    partner = _person_partner(db, tenant.id)
    invoice = _inv(db, _partner_draft(db, book, admin, partner))
    partners.update(db, partner, values={"street": "Neue Gasse", "building_number": "7"}, kind=None, lock_version=None, actor=None)
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    assert (invoice.recipient_snapshot["street"], invoice.recipient_snapshot["building_number"]) == ("Neue Gasse", "7")
    _immediate(db)
    partners.update(db, partner, values={"street": "Spätere Gasse"}, kind=None, lock_version=None, actor=None)
    db.flush()
    db.refresh(invoice)
    assert invoice.recipient_snapshot["street"] == "Neue Gasse"  # ausgestellt = eingefroren
    other = _org_partner(db, tenant.id)
    with _rejected(db, "invoice_immutable"):
        db.execute(text("UPDATE invoice SET partner_id = :p WHERE id = :i"), {"p": other.id, "i": invoice.id})


def test_recipient_ways_are_exclusive(db):
    tenant, bank, book, admin = _org(db, "Pfadi Weg")
    partner = _person_partner(db, tenant.id)
    member = make_app_user(db, email="weg-member@example.com", tenant_id=tenant.id, role_code="reader")
    with pytest.raises(ValueError):
        sch.InvoiceCreate(recipient_partner_id=partner.public_id, recipient_user_id=member.public_id, lines=_lines(db, book))
    with pytest.raises(ValueError):
        sch.InvoiceUpdate(recipient_partner_id=partner.public_id, third_party=sch.ThirdPartyRecipient(name="X", postal_code="1", town="Y"))
    invoice = _inv(db, routes.create_invoice(
        sch.InvoiceCreate(recipient_user_id=member.public_id, lines=_lines(db, book)), book=None, db=db, user=admin))
    routes.update_invoice(invoice.public_id, sch.InvoiceUpdate(recipient_partner_id=partner.public_id), db=db, user=admin)
    db.refresh(invoice)
    assert invoice.partner_id == partner.id and invoice.recipient_user_id is None
    assert _audit_count(db, tenant.id, "finance_invoice.recipient_partner_set") == 1
    with _rejected(db, "ck_invoice_one_recipient"):
        db.execute(text("UPDATE invoice SET recipient_user_id = :u WHERE id = :i"), {"u": member.id, "i": invoice.id})
    with _rejected(db, "ck_invoice_subject_with_partner"):
        db.execute(text("UPDATE invoice SET partner_id = NULL, subject_user_id = :u WHERE id = :i"), {"u": member.id, "i": invoice.id})
    routes.update_invoice(invoice.public_id, sch.InvoiceUpdate(
        third_party=sch.ThirdPartyRecipient(name="Pia Muster", postal_code="9400", town="Rorschach")), db=db, user=admin)
    db.refresh(invoice)
    assert invoice.partner_id is None and invoice.recipient_user_id is None
    assert invoice.recipient_snapshot["kind"] == "third_party"


def test_archived_or_anonymized_partner_cannot_receive_invoice(db):
    tenant, bank, book, admin = _org(db, "Pfadi Archiv")
    partner = _person_partner(db, tenant.id)
    partners.archive(db, partner, actor=None)
    with pytest.raises(invoice_service.InvoiceError) as caught:
        _service_partner_draft(db, book, admin, partner)
    assert caught.value.code == "partner_inactive"
    active = _person_partner(db, tenant.id, first_name="Ruth")
    invoice = _inv(db, _partner_draft(db, book, admin, active))
    partners.archive(db, active, actor=None)
    with pytest.raises(invoice_service.InvoiceError) as at_issue:
        invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    assert at_issue.value.code == "partner_inactive"
    gone = _person_partner(db, tenant.id, first_name="Vreni")
    partners.anonymize(db, gone, actor=None)
    db.flush()
    with _rejected(db, "invoice_partner_anonymized"):
        db.execute(text("UPDATE invoice SET partner_id = :p WHERE id = :i"), {"p": gone.id, "i": invoice.id})


# ── Mandantentrennung ────────────────────────────────────────────────────


def test_foreign_partner_rejected_in_service_and_database(db):
    tenant, bank, book, admin = _org(db, "Pfadi Eigen")
    other_tenant, _, _, _ = _org(db, "Pfadi Fremd")
    foreign = _person_partner(db, other_tenant.id)
    with pytest.raises(invoice_service.InvoiceError) as caught:
        _service_partner_draft(db, book, admin, foreign)
    assert caught.value.code == "partner_not_found"
    own = _inv(db, _third_draft(db, book, admin))
    with _rejected(db, "fk_invoice_partner"):
        db.execute(text("UPDATE invoice SET partner_id = :p WHERE id = :i"), {"p": foreign.id, "i": own.id})
    foreign_member = make_app_user(db, email="fremd-sub@example.com", tenant_id=other_tenant.id, role_code="reader")
    own_partner = _person_partner(db, tenant.id)
    with _rejected(db, "fk_invoice_subject_user"):
        db.execute(text("UPDATE invoice SET partner_id = :p, subject_user_id = :u WHERE id = :i"),
                   {"p": own_partner.id, "u": foreign_member.id, "i": own.id})
    other_book_id = db.scalar(text("SELECT id FROM finance_book WHERE tenant_id = :t LIMIT 1"), {"t": other_tenant.id})
    foreign_run = _dues_run(db, other_tenant.id, other_book_id, "Fremd")
    with _rejected(db, "fk_invoice_dues_run"):
        db.execute(text("UPDATE invoice SET dues_run_id = :r WHERE id = :i"), {"r": foreign_run, "i": own.id})


def test_partner_route_needs_partner_right_and_feature(db):
    tenant, bank, book, admin = _org(db, "Pfadi Recht")
    partner = _org_partner(db, tenant.id)
    finance_only = make_current_user(tenant.id, user_id=admin.user_id, features=FEATURES,
                                     permissions=frozenset({P.FINANCES_READ.value, P.FINANCES_MANAGE.value}))
    with pytest.raises(HTTPException) as no_right:
        _partner_draft(db, book, finance_only, partner)
    assert no_right.value.status_code == 403
    no_feature = make_current_user(tenant.id, user_id=admin.user_id, features=INVOICE_FEATURES, permissions=KASSE)
    with pytest.raises(HTTPException) as caught:
        _partner_draft(db, book, no_feature, partner)
    assert caught.value.status_code == 403


# ── Adress-Recht (GP-02, E2 b), Lese-Audit ───────────────────────────────


def test_address_right_private_vs_organization(db):
    tenant, bank, book, admin = _org(db, "Pfadi Adresse")
    person = _person_partner(db, tenant.id)
    org = _org_partner(db, tenant.id)
    person_invoice = _inv(db, _partner_draft(db, book, admin, person))
    org_invoice = _inv(db, _partner_draft(db, book, admin, org))
    third_invoice = _inv(db, _third_draft(db, book, admin))
    for invoice in (person_invoice, org_invoice, third_invoice):
        invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    db.flush()

    kasse = _kasse(db, tenant.id)  # ohne Kontaktdaten-Recht
    hidden = routes.get_invoice(person_invoice.public_id, db=db, user=kasse)
    assert hidden.recipient_address_visible is False and hidden.recipient.street == ""
    assert hidden.recipient.name == "Pia-Maria Rutschmann-Schnyder"
    assert routes.get_invoice(third_invoice.public_id, db=db, user=kasse).recipient_address_visible is False
    shown_org = routes.get_invoice(org_invoice.public_id, db=db, user=kasse)
    assert shown_org.recipient_address_visible is True and shown_org.recipient.street == "Industriestrasse"
    for invoice in (person_invoice, third_invoice):
        with pytest.raises(HTTPException) as denied:
            routes.invoice_pdf_route(invoice.public_id, db=db, user=kasse)
        assert denied.value.status_code == 403
    assert routes.invoice_pdf_route(org_invoice.public_id, db=db, user=kasse).media_type == "application/pdf"

    no_mfa = _kasse(db, tenant.id, contact=True, mfa=False)
    assert routes.get_invoice(person_invoice.public_id, db=db, user=no_mfa).recipient_address_visible is False
    with pytest.raises(HTTPException) as mfa_denied:
        routes.invoice_pdf_route(person_invoice.public_id, db=db, user=no_mfa)
    assert mfa_denied.value.status_code == 403

    with_right = _kasse(db, tenant.id, contact=True)
    before = _audit_count(db, tenant.id, "business_partner.address_viewed")
    shown = routes.get_invoice(person_invoice.public_id, db=db, user=with_right)
    assert shown.recipient_address_visible is True and shown.recipient.street == "Grosse Marktgasse"
    assert _audit_count(db, tenant.id, "business_partner.address_viewed") == before + 1
    routes.get_invoice(person_invoice.public_id, db=db, user=with_right)  # gedrosselt
    assert _audit_count(db, tenant.id, "business_partner.address_viewed") == before + 1
    before_third = _audit_count(db, tenant.id, "finance_invoice.address_viewed")
    routes.get_invoice(third_invoice.public_id, db=db, user=with_right)
    assert _audit_count(db, tenant.id, "finance_invoice.address_viewed") == before_third + 1
    before_org = _audit_count(db, tenant.id, "business_partner.address_viewed")
    routes.get_invoice(org_invoice.public_id, db=db, user=with_right)
    assert _audit_count(db, tenant.id, "business_partner.address_viewed") == before_org  # Firmen ohne Audit


def test_print_needs_contact_right_for_private_partner(db):
    tenant, bank, book, admin = _org(db, "Pfadi Druck")
    person_invoice = _inv(db, _partner_draft(db, book, admin, _person_partner(db, tenant.id)))
    org_invoice = _inv(db, _partner_draft(db, book, admin, _org_partner(db, tenant.id)))
    for invoice in (person_invoice, org_invoice):
        invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    db.flush()
    kasse = _kasse(db, tenant.id)
    with pytest.raises(HTTPException) as denied:
        routes.print_invoices(sch.PrintRequest(invoice_ids=[person_invoice.public_id, org_invoice.public_id]), book=None, db=db, user=kasse)
    assert denied.value.status_code == 403
    ok = routes.print_invoices(sch.PrintRequest(invoice_ids=[org_invoice.public_id]), book=None, db=db, user=kasse)
    assert ok.media_type == "application/pdf"


def test_address_protected_rule_including_legacy_snapshots():
    from types import SimpleNamespace

    def inv(snapshot, *, user=None, partner=None):
        return SimpleNamespace(recipient_snapshot=snapshot, recipient_user_id=user, partner_id=partner)

    assert invoice_service.address_protected(inv({"name": "A"}, user=1)) is True  # Altbestand Mitglied
    assert invoice_service.address_protected(inv({"name": "A"})) is True  # Altbestand Dritt-Adresse
    assert invoice_service.address_protected(inv({"name": "A"}, partner=5)) is True  # ohne Art = Privat
    assert invoice_service.address_protected(inv({"kind": "partner_person"}, partner=5)) is True
    assert invoice_service.address_protected(inv({"kind": "partner_organization"}, partner=5)) is False
    assert invoice_service.address_protected(inv({"kind": "bogus"}, partner=5)) is True
    assert invoice_service.recipient_kind(inv({"name": "A"}, user=1)) == "member"
    assert invoice_service.recipient_kind(inv({"name": "A"})) == "third_party"
    assert invoice_service.recipient_kind(inv({"kind": "partner_organization"}, partner=2)) == "partner_organization"


# ── Löschen, Anonymisieren, Verweise ─────────────────────────────────────


def test_member_partner_with_invoice_anonymized_on_member_delete(db):
    tenant, bank, book, admin = _org(db, "Pfadi Löschen")
    payer = make_app_user(db, email="loesch-payer@example.com", tenant_id=tenant.id, role_code="reader")
    plain = make_app_user(db, email="loesch-plain@example.com", tenant_id=tenant.id, role_code="reader")
    with_invoice = partners.create(db, tenant_id=tenant.id, kind="person", values={}, roles={"debtor"}, actor=None, member_user_id=payer.id)
    without_invoice = partners.create(db, tenant_id=tenant.id, kind="person", values={}, roles={"debtor"}, actor=None, member_user_id=plain.id)
    invoice = _inv(db, _partner_draft(db, book, admin, with_invoice, amounts=(8000,)))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    draft = _inv(db, _partner_draft(db, book, admin, with_invoice, amounts=(100,)))
    plain_draft = _inv(db, _partner_draft(db, book, admin, without_invoice, amounts=(100,)))
    _immediate(db)
    # Offene Rechnung (auch als Partner) sperrt das Löschen mit klarer Antwort
    with pytest.raises(HTTPException) as blocked:
        ParticipantService().delete_participant(db, payer.id, tenant_id=tenant.id)
    assert blocked.value.status_code == 409 and blocked.value.detail["code"] == "participant_open_invoices"
    invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=8000, paid_on=TODAY,
                                finance_account_public_id=_bank_public(db, bank.id))
    _immediate(db)
    snapshot_before = dict(invoice.recipient_snapshot)
    total_before = invoice.total_rappen
    kept_id, gone_id, invoice_id, draft_ids = with_invoice.id, without_invoice.id, invoice.id, (draft.id, plain_draft.id)
    audits_before = _audit_count(db, tenant.id, "business_partner.anonymized")

    ParticipantService().delete_participant(db, payer.id, tenant_id=tenant.id)
    ParticipantService().delete_participant(db, plain.id, tenant_id=tenant.id)
    db.expire_all()
    kept = db.get(BusinessPartner, kept_id)
    assert kept is not None and kept.anonymized_at is not None and kept.member_user_id is None and kept.status == "archived"
    assert db.get(BusinessPartner, gone_id) is None  # ohne Rechnung: Kaskade wie bisher
    assert db.scalar(text("SELECT count(*) FROM business_partner_external_link WHERE partner_id = :p"), {"p": kept_id}) == 0
    invoice = db.get(Invoice, invoice_id)
    assert invoice.partner_id == kept.id and invoice.recipient_snapshot == snapshot_before and invoice.total_rappen == total_before
    assert invoice.status == "paid" and invoice.paid_rappen == 8000
    # Entwürfe (nur Personendaten) gehen mit; der Partner ohne ausgestellte Rechnung fällt per Kaskade
    assert db.scalar(text("SELECT count(*) FROM invoice WHERE id = ANY(:ids)"), {"ids": list(draft_ids)}) == 0
    assert _audit_count(db, tenant.id, "business_partner.anonymized") == audits_before + 1


def test_member_with_issued_invoice_can_be_deleted_snapshot_stays(db):
    """Bisher scheiterte das Löschen eines Mitglieds mit ausgestellter Rechnung am Guard (FK SET NULL
    auf recipient_user_id). Jetzt fällt nur der Verweis weg; Snapshot, Beträge, Nummer bleiben."""
    tenant, bank, book, admin = _org(db, "Pfadi Austritt")
    member = make_app_user(db, email="austritt@example.com", tenant_id=tenant.id, role_code="reader")
    invoice = _inv(db, routes.create_invoice(sch.InvoiceCreate(recipient_user_id=member.public_id, lines=_lines(db, book)),
                                             book=None, db=db, user=admin))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    with _rejected(db, "invoice_immutable"):  # offene Rechnung: auch am Dienst vorbei sperrt die Datenbank
        db.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": member.id})
    invoice_service.credit_invoice(db, invoice, actor_user_id=admin.user_id, amount_rappen=invoice.total_rappen, reason="Erlass")
    _immediate(db)
    frozen = (dict(invoice.recipient_snapshot), invoice.number, invoice.total_rappen, invoice.reference)
    with _rejected(db, "invoice_immutable"):  # solange die Person existiert: unveränderlich
        db.execute(text("UPDATE invoice SET recipient_user_id = NULL WHERE id = :i"), {"i": invoice.id})
    ParticipantService().delete_participant(db, member.id, tenant_id=tenant.id)
    db.expire_all()
    invoice = db.get(Invoice, invoice.id)
    assert invoice.recipient_user_id is None
    assert (invoice.recipient_snapshot, invoice.number, invoice.total_rappen, invoice.reference) == frozen
    assert invoice.status == "credited"
    assert _raw_balance(db, book.id, "receivables") == 0  # Ausstellung und Gutschrift heben sich auf


def test_references_block_partner_delete(db):
    tenant, bank, book, admin = _org(db, "Pfadi Verweis")
    partner = _org_partner(db, tenant.id)
    assert partners.references(db, partner) == {"invoices": 0, "projects": 0, "payer_links": 0, "dues_run_items": 0, "supplier_invoices": 0}
    _partner_draft(db, book, admin, partner)  # auch ein Entwurf sperrt
    assert partners.references(db, partner) == {"invoices": 1, "projects": 0, "payer_links": 0, "dues_run_items": 0, "supplier_invoices": 0}
    with pytest.raises(partners.PartnerError) as caught:
        partners.delete_partner(db, partner, actor=None)
    assert caught.value.status == 409
    with pytest.raises(HTTPException) as route_denied:
        partner_routes.delete_business_partner(partner.public_id, db=db, user=_kasse(db, tenant.id, contact=True))
    assert route_denied.value.status_code == 409
    with _rejected(db, "fk_invoice_partner"):
        db.execute(text("DELETE FROM business_partner WHERE id = :p"), {"p": partner.id})


# ── Aufbewahrung (10 Jahre, automatisch) ─────────────────────────────────


def _age(db, partner: BusinessPartner, years: int):
    """Partner künstlich altern lassen (nur Testdaten; das Rechnungsdatum setzt der Test beim Ausstellen)."""
    old = datetime.now(UTC) - timedelta(days=365 * years + 5)
    db.execute(text("ALTER TABLE business_partner DISABLE TRIGGER trg_business_partner_updated_at"))
    db.execute(text("UPDATE business_partner SET created_at = :d, updated_at = :d WHERE id = :p"), {"d": old, "p": partner.id})
    db.execute(text("ALTER TABLE business_partner ENABLE TRIGGER trg_business_partner_updated_at"))


def test_retention_anonymizes_private_partners_after_ten_years(db):
    tenant, bank, book, admin = _org(db, "Pfadi Frist")
    old_paid = _person_partner(db, tenant.id, first_name="Alt")
    recent = _person_partner(db, tenant.id, first_name="Jung")
    open_old = _person_partner(db, tenant.id, first_name="Offen")
    company = _org_partner(db, tenant.id)
    never = _person_partner(db, tenant.id, first_name="Nie")
    eleven_years = date(TODAY.year - 11, 3, 1)
    paid = _inv(db, _partner_draft(db, book, admin, old_paid, amounts=(5000,)))
    invoice_service.issue_invoice(db, paid, actor_user_id=admin.user_id, issue_date=eleven_years)
    invoice_service.add_payment(db, paid, actor_user_id=admin.user_id, amount_rappen=5000, paid_on=eleven_years,
                                finance_account_public_id=_bank_public(db, bank.id))
    open_invoice = _inv(db, _partner_draft(db, book, admin, open_old, amounts=(5000,)))
    invoice_service.issue_invoice(db, open_invoice, actor_user_id=admin.user_id, issue_date=eleven_years)
    young = _inv(db, _partner_draft(db, book, admin, recent, amounts=(5000,)))
    invoice_service.issue_invoice(db, young, actor_user_id=admin.user_id)
    company_invoice = _inv(db, _partner_draft(db, book, admin, company, amounts=(5000,)))
    invoice_service.issue_invoice(db, company_invoice, actor_user_id=admin.user_id, issue_date=eleven_years)
    member = make_app_user(db, email="frist-member@example.com", tenant_id=tenant.id, role_code="reader")
    member_partner = partners.create(db, tenant_id=tenant.id, kind="person", values={}, roles={"debtor"}, actor=None, member_user_id=member.id)
    member_invoice = _inv(db, _partner_draft(db, book, admin, member_partner, amounts=(5000,)))
    invoice_service.issue_invoice(db, member_invoice, actor_user_id=admin.user_id, issue_date=eleven_years)
    # Alle ausser «Offen» bezahlt: so zählt nur die jeweils geprüfte Regel (Art, junge Rechnung, Mitglied)
    for settled, on in ((young, TODAY), (company_invoice, eleven_years), (member_invoice, eleven_years)):
        invoice_service.add_payment(db, settled, actor_user_id=admin.user_id, amount_rappen=5000, paid_on=on,
                                    finance_account_public_id=_bank_public(db, bank.id))
    _immediate(db)
    for partner in (old_paid, recent, open_old, company, never, member_partner):
        _age(db, partner, 11)
    db.expire_all()

    due = set(partners.due_for_retention(db, tenant.id, years=10))
    assert due == {old_paid.id, never.id}
    snapshot_before = dict(db.get(Invoice, paid.id).recipient_snapshot)
    result = tenant_retention_service.run_job(db)
    assert result["partners_anonymized"] >= 2
    db.expire_all()
    assert db.get(BusinessPartner, old_paid.id).anonymized_at is not None
    assert db.get(BusinessPartner, never.id).anonymized_at is not None
    for kept in (recent, open_old, company, member_partner):
        assert db.get(BusinessPartner, kept.id).anonymized_at is None
    assert db.get(Invoice, paid.id).recipient_snapshot == snapshot_before  # Rechnung unverändert
    assert set(partners.due_for_retention(db, tenant.id, years=10)) == set()  # idempotent
    # Grenze: genau an der Frist noch nicht fällig (strikt älter)
    assert partners._years_before(date(2036, 2, 29), 10) == date(2026, 2, 28)


# ── Auskunft, Löschsperre, «gehört zur Person» ───────────────────────────


def test_disclosure_and_personal_export_contain_partner_invoices(db):
    tenant, bank, book, admin = _org(db, "Pfadi Auskunft")
    partner = _person_partner(db, tenant.id)
    invoice = _inv(db, _partner_draft(db, book, admin, partner, amounts=(12345,)))
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=345, paid_on=TODAY,
                                finance_account_public_id=_bank_public(db, bank.id))
    _partner_draft(db, book, admin, partner)  # Entwurf nicht in der Auskunft
    data = partners.disclosure(db, partner)
    assert [(r["number"], r["total"], r["paid"]) for r in data["invoices"]] == [(invoice.number, 123.45, 3.45)]
    assert [r["amount"] for r in data["invoice_payments"]] == [3.45]

    member = make_app_user(db, email="auskunft-member@example.com", tenant_id=tenant.id, role_code="reader")
    member_partner = partners.create(db, tenant_id=tenant.id, kind="person", values={}, roles={"debtor"}, actor=None, member_user_id=member.id)
    paid_as_partner = _inv(db, _partner_draft(db, book, admin, member_partner, amounts=(777,)))
    invoice_service.issue_invoice(db, paid_as_partner, actor_user_id=admin.user_id)
    db.flush()
    assert invoice_service.has_open_invoices(db, tenant.id, member.id) is True
    collected = personal.collect(db, member)
    assert [r["number"] for r in collected["invoices"]] == [paid_as_partner.number]
    nobody = make_app_user(db, email="auskunft-leer@example.com", tenant_id=tenant.id, role_code="reader")
    empty = personal.collect(db, nobody)  # leere ID-Liste (ANY('{}')) darf nicht scheitern
    assert empty["invoices"] == [] and empty["invoice_payments"] == [] and empty["invoice_reminders"] == []


def test_concerns_person_rule(db):
    tenant, bank, book, admin = _org(db, "Pfadi Regel")
    other_tenant, _, other_book, other_admin = _org(db, "Pfadi Regel Fremd")
    child = make_app_user(db, email="regel-kind@example.com", tenant_id=tenant.id, role_code="reader")
    stranger = make_app_user(db, email="regel-fremd@example.com", tenant_id=tenant.id, role_code="reader")
    parent = _person_partner(db, tenant.id)
    about_child = _inv(db, _partner_draft(db, book, admin, parent, amounts=(100,)))
    db.execute(text("UPDATE invoice SET subject_user_id = :u WHERE id = :i"), {"u": child.id, "i": about_child.id})
    to_child = _inv(db, routes.create_invoice(sch.InvoiceCreate(recipient_user_id=child.public_id, lines=_lines(db, book, (200,))),
                                              book=None, db=db, user=admin))
    unrelated = _inv(db, _third_draft(db, book, admin, amounts=(300,)))
    db.flush()

    def ids(user_id: int, tenant_id: int) -> set[int]:
        return set(db.scalars(select(Invoice.id).where(invoice_service.concerns_person(tenant_id, user_id))))

    assert ids(child.id, tenant.id) == {about_child.id, to_child.id}
    assert ids(stranger.id, tenant.id) == set()
    assert ids(child.id, other_tenant.id) == set()  # mandantenscharf
    assert unrelated.id not in ids(child.id, tenant.id)


def test_dues_run_id_is_internal_and_frozen(db):
    tenant, bank, book, admin = _org(db, "Pfadi Lauf")
    run_id = _dues_run(db, tenant.id, book.id, "Lauf 2027")
    invoice = invoice_service.create_draft(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Pia Muster", "postal_code": "9400", "town": "Rorschach"}, currency="CHF", message=None,
        event_public_id=None, line_inputs=[{"description": "Beitrag", "quantity": 1, "unit_rappen": 4000,
                                            "income_account_id": _income_pid(db, book.id)}], dues_run_id=run_id,
    )
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    _immediate(db)
    read = routes.get_invoice(invoice.public_id, db=db, user=admin)
    assert read.dues_run_id is not None
    with _rejected(db, "invoice_immutable"):
        db.execute(text("UPDATE invoice SET dues_run_id = NULL WHERE id = :i"), {"i": invoice.id})
    with _rejected(db, "invoice_immutable"):
        db.execute(text("UPDATE invoice SET project_id = 1 WHERE id = :i"), {"i": invoice.id})
    with _rejected(db, "invoice_immutable"):
        db.execute(text("UPDATE invoice_line SET project_id = 1 WHERE invoice_id = :i"), {"i": invoice.id})


# ── Eigenschaftstest (Hypothesis) ────────────────────────────────────────


_counter = {"n": 0}


INCOME_KEYS = ("member_fees", "donations", "events_income")


def _independent_split(total: int, weights: list[int]) -> list[int]:
    """Grösster-Rest-Verteilung unabhängig vom Produktcode (Brüche statt Ganzzahl-Tricks)."""
    from fractions import Fraction

    weight_sum = sum(weights)
    exact = [Fraction(total * w, weight_sum) for w in weights]
    base = [int(x) for x in exact]
    order = sorted(range(len(weights)), key=lambda i: (-(exact[i] - base[i]), i))
    for i in order[: total - sum(base)]:
        base[i] += 1
    return base


def _qr_amount(rappen: int) -> str:
    return f"{rappen // 100}.{rappen % 100:02d}"


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(
    way=st.sampled_from(["partner_person", "partner_org", "member", "third"]),
    method=st.sampled_from(["double", "cashbook"]),
    lines=st.lists(st.tuples(st.integers(min_value=1, max_value=500), st.integers(min_value=0, max_value=250_000),
                             st.sampled_from(INCOME_KEYS)), min_size=1, max_size=4),
    pay_parts=st.lists(st.integers(min_value=1, max_value=100), min_size=0, max_size=3),
)
def test_recipient_way_never_changes_money(db, way, method, lines, pay_parts):
    """Für jeden Empfängerweg: Total = unabhängig nachgerechnete Summe (Menge in Hundertsteln ×
    Einzelpreis, kaufmännisch auf Rappen), QR-Betrag = Total, Zahlungspflichtiger im QR nur mit voller
    Adresse, Soll = Haben je Buchung, Debitoren = offener Betrag (doppelt), im Kassenbuch je Ertragskonto
    genau die unabhängig berechnete Grösster-Rest-Aufteilung jeder Zahlung; nie Überzahlung."""
    amounts = [(q * u + 50) // 100 for q, u, _ in lines]
    lines_total = sum(amounts)
    # Zahlbetrag auf 5 Rappen (1.19 MW3, alle Rechnungen): unabhängig, Hälfte kann nicht vorkommen
    expected_total = (lines_total + 2) // 5 * 5
    expected_rounding = expected_total - lines_total
    if expected_total <= 0:
        return
    _counter["n"] += 1
    tenant, bank, book, admin = _org(db, f"Prop {_counter['n']} {uuid.uuid4().hex[:8]}", method=method)
    line_writes = [sch.InvoiceLineWrite(description=f"P{i}", quantity=q / 100, unit_rappen=u, income_account_id=_income_pid(db, book.id, key))
                   for i, (q, u, key) in enumerate(lines)]
    recipient: dict = {}
    if way == "partner_person":
        recipient["recipient_partner_id"] = _person_partner(db, tenant.id).public_id
    elif way == "partner_org":
        recipient["recipient_partner_id"] = _org_partner(db, tenant.id).public_id
    elif way == "member":
        recipient["recipient_user_id"] = make_app_user(db, email=f"prop-{_counter['n']}-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="reader").public_id
    else:
        recipient["third_party"] = sch.ThirdPartyRecipient(name="Pia Muster", street="Grosse Marktgasse", building_number="28",
                                                           postal_code="9400", town="Rorschach")
    invoice = _inv(db, routes.create_invoice(sch.InvoiceCreate(lines=line_writes, **recipient), book=None, db=db, user=admin))
    assert invoice.total_rappen == expected_total
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id)
    payload = invoice_pdf.build_payload(invoice).split(CRLF)
    assert payload[18] == _qr_amount(expected_total)
    has_debtor = way != "member"  # das Testmitglied hat keine Adresse
    assert (payload[20] == "S") is has_debtor and (payload[21] != "") is has_debtor

    # Ertragskonten in der Reihenfolge des ersten Auftretens (Gewicht = Summe der Positionsbeträge)
    weights: dict[str, int] = {}
    for (_, _, key), amount in zip(lines, amounts):
        weights[key] = weights.get(key, 0) + amount
    expected_per_account = {key: 0 for key in weights}
    paid = 0
    for part in pay_parts:
        amount = max(1, (expected_total - paid) * part // 100)
        if paid + amount > expected_total:
            break
        invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=amount, paid_on=TODAY,
                                    finance_account_public_id=_bank_public(db, bank.id))
        paid += amount
    if method == "cashbook":
        # Fortlaufende Aufteilung (1.19 MW3): Rundungsanteil = kaufmännisch(bezahlt × Rundung / Total), der Rest
        # kumuliert über die Ertragskonten (unabhängige Grösster-Rest-Aufteilung des Gesamtbetrags)
        magnitude = (2 * paid * abs(expected_rounding) + expected_total) // (2 * expected_total)
        expected_rounding_share = magnitude if expected_rounding >= 0 else -magnitude
        keys = list(weights)
        for key, share in zip(keys, _independent_split(paid - expected_rounding_share, [weights[k] for k in keys])):
            expected_per_account[key] += share
    _immediate(db)
    assert invoice.paid_rappen == paid
    assert invoice.status == ("paid" if paid == expected_total else "partially_paid" if paid else "issued")
    assert _raw_cashbook(db, bank.id) == paid
    assert _raw_entries_balanced(db, book.id)
    if method == "double":
        assert _raw_balance(db, book.id, "receivables") == expected_total - paid
    else:
        for key, expected in expected_per_account.items():
            category = db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == key))
            booked = sum(int(round(a * 100)) for (a,) in db.execute(
                select(FinanceTransaction.amount).where(FinanceTransaction.account_id == bank.id, FinanceTransaction.category_id == category)))
            assert booked == expected, key
        if invoice.rounding_account_id is not None:
            booked_rounding = sum(int(round(a * 100)) for (a,) in db.execute(
                select(FinanceTransaction.amount).where(FinanceTransaction.category_id == invoice.rounding_account_id)))
            assert booked_rounding == expected_rounding_share
    assert db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == tenant.id)) == 1


def test_subject_member_only_for_confirmed_payer(db):
    """«Betrifft Mitglied» von Hand im Editor (1.19 Design Nr. 54): nur zu einem Partner, der bestätigt für das Mitglied
    zahlt; Lesemodell nennt das Mitglied; Aufheben mit ``set_subject``; fremdes Mitglied = 422 wie unbekannt."""
    from app.services import partner_payer_service

    tenant, bank, book, admin = _org(db, "GP Betrifft")
    user = _kasse(db, tenant.id)
    family = _person_partner(db, tenant.id, first_name="Familie", last_name="Beispiel")
    child = make_app_user(db, email=f"lena-{tenant.id}@example.com", tenant_id=tenant.id, first_name="Lena", last_name="Beispiel")
    other = make_app_user(db, email=f"noah-{tenant.id}@example.com", tenant_id=tenant.id, first_name="Noah", last_name="Muster")
    partner_payer_service.assign(db, tenant_id=tenant.id, member_user_id=child.id, partner=family, actor=None)
    db.flush()
    payload = sch.InvoiceCreate(recipient_partner_id=family.public_id, subject_user_id=child.public_id, currency="CHF",
                                lines=_lines(db, book, (24_000,)))
    read = routes.create_invoice(payload, book=None, db=db, user=user)
    assert read.subject_user_id == child.public_id and read.subject_name == child.display_name
    assert db.get(Invoice, db.scalar(select(Invoice.id).where(Invoice.public_id == read.id))).subject_user_id == child.id
    # Partner zahlt nicht für Noah -> abgelehnt, Stand bleibt
    with pytest.raises(HTTPException) as exc:
        routes.update_invoice(read.id, sch.InvoiceUpdate(set_subject=True, subject_user_id=other.public_id), db=db, user=user)
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "subject_not_payer"


def test_subject_cleared_and_foreign_member_rejected(db):
    from app.services import partner_payer_service

    tenant, bank, book, admin = _org(db, "GP Betrifft Zwei")
    user = _kasse(db, tenant.id)
    family = _person_partner(db, tenant.id, first_name="Familie", last_name="Muster")
    child = make_app_user(db, email=f"kind-{tenant.id}@example.com", tenant_id=tenant.id, first_name="Kind", last_name="Muster")
    partner_payer_service.assign(db, tenant_id=tenant.id, member_user_id=child.id, partner=family, actor=None)
    db.flush()
    read = routes.create_invoice(sch.InvoiceCreate(recipient_partner_id=family.public_id, subject_user_id=child.public_id,
                                                   currency="CHF", lines=_lines(db, book, (5_000,))), book=None, db=db, user=user)
    # Empfänger neu gesendet (Autosave) und «Betrifft» mitgesendet: bleibt; danach aufgehoben
    again = routes.update_invoice(read.id, sch.InvoiceUpdate(recipient_partner_id=family.public_id, set_subject=True,
                                                             subject_user_id=child.public_id), db=db, user=user)
    assert again.subject_name == child.display_name
    cleared = routes.update_invoice(read.id, sch.InvoiceUpdate(set_subject=True, subject_user_id=None), db=db, user=user)
    assert cleared.subject_user_id is None and cleared.subject_name is None
    stranger_tenant, *_ = _org(db, "GP Betrifft Fremd")
    stranger = make_app_user(db, email=f"fremd-{stranger_tenant.id}@example.com", tenant_id=stranger_tenant.id)
    with pytest.raises(HTTPException) as exc:
        routes.update_invoice(read.id, sch.InvoiceUpdate(set_subject=True, subject_user_id=stranger.public_id), db=db, user=user)
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "subject_not_found"
