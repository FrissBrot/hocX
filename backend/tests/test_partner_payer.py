"""Zahler-Zuordnung + Beitragslauf-Routing (1.19 GP4).

Qualitätsregel Finanzen: Der Zahler darf **nur** den Empfänger ändern. Jeder Lauf wird hier gegen eine
zweite, unabhängig geschriebene Referenz (``_reference``) nachgerechnet - direkt aus den Testdaten
(Mitglieder, Beträge, Zuordnungen), nicht über den Produktcode: Anzahl und Summe der Rechnungen,
Empfänger je Mitglied, Summe je Zahler, offene Debitoren aus den Rohbuchungen. Eigenschaftstest mit
Hypothesis: zufällige Mitglieder, Geschwister mit gemeinsamem Zahler, Beträge, Ausschlüsse, beendete und
künftige Zuordnungen. Golden: QR-Zahlteil einer umgeleiteten Rechnung (Zahlungspflichtiger = Zahler).

Entscheide 22.12.2026: E1 (Rückfall «Eltern von <Kind>»), E3 (Kind sieht nur offen/bezahlt), E4 (je Kind
eine Rechnung), Fristen (12-Monats-Regel). Nur erfundene Testdaten.

Mutationstest (gezielte Mutanten, 22.12.2026, je Mutant Lauf dieser Datei): 29 Mutanten in
``resolve_payers`` (Status, Gültigkeit, Partner aktiv), Vorschau-Hash, ``refresh_payers``/``request_issue``,
``_issue_item`` (Zahler, «betrifft», Position), ``member_status``, «Meine Rechnungen»/PDF,
``addressed_to_person``, Auskunft, Zustellweg, ``assign`` (Ersetzen, Lücke), Archiv-/Löschsperre,
12-Monats-Regel (Austritt, Rechnung, Rolle, Monatsrechnung, Frist) und 10-Jahres-Regel - alle getötet.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.swiss_date import swiss_today
from app.api.routes import finance_dues as dues_routes
from app.api.routes import finance_invoices as invoice_routes
from app.api.routes import finance_payers as payer_routes
from app.documents import invoice_pdf
from app.models import AppUser, PersonContact
from app.models.entities import DuesRun, DuesRunItem, Invoice, InvoiceDelivery, LedgerAccount, LedgerLine
from app.models.partner_entities import BusinessPartner, PartnerPayerLink
from app.schemas import business_partner as partner_sch
from app.schemas import finance_dues as dues_sch
from app.services import business_partner_service as partners
from app.services import dues_service, invoice_service, partner_payer_service, tenant_retention_service
from app.services.data_export import personal
from app.services.participant_service import ParticipantService
from tests.factories import make_current_user, make_tenant
from tests.test_dues_service import FEATURES as DUES_FEATURES
from tests.test_dues_service import _make_role_type, _member, _open_fiscal_year, _setup

pytestmark = pytest.mark.serial

FEATURES = DUES_FEATURES | {"business_partners"}
TODAY = swiss_today()
CRLF = "\r\n"


# ── Hilfen ───────────────────────────────────────────────────────────────


def _org(db, name: str):
    tenant, book, admin = _setup(db, name)
    db.execute(
        text("INSERT INTO tenant_feature (tenant_id, feature_code, access) VALUES (:t, 'business_partners', 'full') ON CONFLICT DO NOTHING"),
        {"t": tenant.id},
    )
    admin.current_tenant_features = FEATURES
    admin.mfa_verified = True
    return tenant, book, admin


def _parent(db, tenant_id: int, last: str = "Rutschmann", *, email: str | None = "eltern@example.org", address: bool = True) -> BusinessPartner:
    values = {"first_name": "Pia", "last_name": last, "language": "de"}
    if address:
        values.update(street="Grosse Marktgasse", building_number="28", postal_code="9400", town="Rorschach", country="CH")
    if email:
        values["email"] = email
    return partners.create(db, tenant_id=tenant_id, kind="person", values=values, roles={"debtor"}, actor=None)


def _assign(db, tenant_id: int, member, partner, **kw) -> PartnerPayerLink:
    return partner_payer_service.assign(db, tenant_id=tenant_id, member_user_id=member.id, partner=partner, actor=None, **kw)


def _run(db, tenant, book, admin, dues_type, *, title="Beitrag", is_followup=False) -> DuesRun:
    fy = db.scalar(text("SELECT id FROM fiscal_year WHERE book_id = :b AND status = 'open' ORDER BY id LIMIT 1"), {"b": book.id})
    from app.models.entities import FiscalYear

    fy_row = db.get(FiscalYear, fy) if fy else _open_fiscal_year(db, tenant.id, book.id)
    return dues_service.create_run(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title=title,
        fiscal_year_public_id=fy_row.public_id, dues_type_public_ids=[dues_type.public_id], is_followup=is_followup,
        issue_date=None, due_date=None,
    )


def _issue(db, run: DuesRun, admin) -> DuesRun:
    dues_service.request_issue(db, run, actor_user_id=admin.user_id, preview_hash=run.preview_hash)
    db.commit()
    dues_service.run_issue_job(db)
    return db.get(DuesRun, run.id)


def _invoices(db, tenant_id: int) -> list[Invoice]:
    return list(db.scalars(select(Invoice).where(Invoice.tenant_id == tenant_id).order_by(Invoice.id)))


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


@contextmanager
def _rejected(db, code: str | None = None):
    db.execute(text("SAVEPOINT rejected"))
    with pytest.raises((DBAPIError, IntegrityError)) as caught:
        yield
    db.execute(text("ROLLBACK TO SAVEPOINT rejected"))
    if code:
        assert code in str(caught.value)


def _backdate(db, statement: str, **params) -> None:
    """Zeitstempel in die Vergangenheit legen (Trigger set_updated_at/Guard kurz aus, nur im Test)."""
    db.execute(text("SET LOCAL session_replication_role = replica"))
    db.execute(text(statement), params)
    db.execute(text("SET LOCAL session_replication_role = origin"))
    db.expire_all()


def _audit_count(db, tenant_id: int, action: str) -> int:
    return db.scalar(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = :a"), {"t": tenant_id, "a": action})


def _raw_receivables(db, book_id: int) -> int:
    account_id = db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == "receivables"))
    rows = db.execute(select(LedgerLine.debit_rappen, LedgerLine.credit_rappen).where(LedgerLine.ledger_account_id == account_id)).all()
    return sum(int(d) - int(c) for d, c in rows)


# ── unabhängige Referenz ─────────────────────────────────────────────────


def _reference(members: dict[int, int], excluded: set[int], links: list[tuple[int, int, str, date]], on: date):
    """Zweite, unabhängige Nachrechnung aus den Rohdaten: ``links`` = (Mitglied, Partner, Status, gültig ab).
    Ergebnis: (Anzahl, Summe, Empfänger je Mitglied {member: partner|None}, Summe je Empfänger)."""
    payer: dict[int, int | None] = {}
    for member in members:
        candidates = [p for m, p, status, start in links if m == member and status == "confirmed" and start <= on]
        assert len(candidates) <= 1
        payer[member] = candidates[0] if candidates else None
    billed = {m: a for m, a in members.items() if m not in excluded}
    per_recipient: dict[tuple[str, int], int] = {}
    for member, amount in billed.items():
        key = ("partner", payer[member]) if payer[member] is not None else ("member", member)
        per_recipient[key] = per_recipient.get(key, 0) + amount
    return len(billed), sum(billed.values()), {m: payer[m] for m in billed}, per_recipient


# ── Datenbank-Invarianten ────────────────────────────────────────────────


def test_db_invariants_on_payer_links(db):
    tenant, _book, _admin = _org(db, "GP4 Invarianten")
    child = _member(db, tenant.id, "Mia", email="mia@example.com")
    mother, father = _parent(db, tenant.id, "Mutter"), _parent(db, tenant.id, "Vater")
    link = _assign(db, tenant.id, child, mother)
    _immediate(db)
    # höchstens ein bestätigter Link je Mitglied (Teil-Unique)
    with _rejected(db, "uq_partner_payer_link_confirmed"):
        db.execute(text(
            "INSERT INTO partner_payer_link (tenant_id, member_user_id, partner_id, status, confirmed_at) "
            "VALUES (:t, :m, :p, 'confirmed', now())"), {"t": tenant.id, "m": child.id, "p": father.id})
    # Endzustand bleibt; Partner/Mandant unveränderlich
    with _rejected(db, "partner_payer_link_immutable"):
        db.execute(text("UPDATE partner_payer_link SET partner_id = :p WHERE id = :i"), {"p": father.id, "i": link.id})
    db.execute(text("UPDATE partner_payer_link SET status = 'ended', valid_to = valid_from WHERE id = :i"), {"i": link.id})
    with _rejected(db, "partner_payer_link_transition"):
        db.execute(text("UPDATE partner_payer_link SET status = 'confirmed' WHERE id = :i"), {"i": link.id})
    # nicht an einen archivierten Partner, nicht an den eigenen Mitglieds-Partner
    partners.archive(db, father, actor=None)
    with _rejected(db, "partner_payer_partner_unusable"):
        db.execute(text(
            "INSERT INTO partner_payer_link (tenant_id, member_user_id, partner_id, status, confirmed_at) "
            "VALUES (:t, :m, :p, 'confirmed', now())"), {"t": tenant.id, "m": child.id, "p": father.id})
    own = partners.create(db, tenant_id=tenant.id, kind="person", values={}, roles={"debtor"}, actor=None, member_user_id=child.id)
    with _rejected(db, "partner_payer_self"):
        db.execute(text(
            "INSERT INTO partner_payer_link (tenant_id, member_user_id, partner_id, status, confirmed_at) "
            "VALUES (:t, :m, :p, 'confirmed', now())"), {"t": tenant.id, "m": child.id, "p": own.id})
    # Pflichtfelder je Status (CHECK)
    with _rejected(db, "ck_partner_payer_link_confirmed"):
        db.execute(text(
            "INSERT INTO partner_payer_link (tenant_id, member_user_id, partner_id, status) VALUES (:t, :m, :p, 'confirmed')"
        ), {"t": tenant.id, "m": child.id, "p": mother.id})
    with _rejected(db, "ck_partner_payer_link_member"):
        db.execute(text(
            "INSERT INTO partner_payer_link (tenant_id, member_user_id, partner_id, status) VALUES (:t, NULL, :p, 'suggested')"
        ), {"t": tenant.id, "p": mother.id})


def test_cross_tenant_links_are_impossible_and_invisible(db):
    tenant, _book, admin = _org(db, "GP4 Mandant A")
    other, _b2, other_admin = _org(db, "GP4 Mandant B")
    child = _member(db, tenant.id, "Mia", email="mia-a@example.com")
    foreign_parent = _parent(db, other.id, "Fremd")
    foreign_child = _member(db, other.id, "Leo", email="leo-b@example.com")
    # FK mandantengleich: Kind aus A, Partner aus B
    with _rejected(db):
        db.execute(text(
            "INSERT INTO partner_payer_link (tenant_id, member_user_id, partner_id, status) VALUES (:t, :m, :p, 'suggested')"
        ), {"t": tenant.id, "m": child.id, "p": foreign_parent.id})
    # Route: fremde IDs -> 404 (ohne Orakel)
    for payload in (
        partner_sch.PayerAssign(member_id=child.public_id, partner_id=foreign_parent.public_id),
        partner_sch.PayerAssign(member_id=foreign_child.public_id, partner_id=_parent(db, tenant.id, "Eigen").public_id),
    ):
        with pytest.raises(HTTPException) as exc:
            payer_routes.assign_payer(payload, db=db, user=admin)
        assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        payer_routes.list_payer_links(member_id=foreign_child.public_id, partner_id=None, db=db, user=admin)
    assert exc.value.status_code == 404
    # fremder Link per ID -> 404
    foreign_link = _assign(db, other.id, foreign_child, foreign_parent)
    with pytest.raises(HTTPException) as exc:
        payer_routes.end_payer(foreign_link.public_id, partner_sch.PayerDecision(), db=db, user=admin)
    assert exc.value.status_code == 404
    # Auflösung ist mandantenscharf
    assert partner_payer_service.resolve_payers(db, tenant.id, {foreign_child.id}, TODAY) == {}
    assert other_admin  # zweiter Mandant bleibt unberührt


@pytest.mark.parametrize("role", ["hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker"])
def test_service_roles_cannot_read_payer_links(db, role):
    assert db.scalar(text("SELECT has_table_privilege(:r, 'public.partner_payer_link', 'SELECT')"), {"r": role}) is False


def test_new_functions_not_executable_by_public(db):
    for name in ("hocx_partner_payer_link_guard", "hocx_partner_payer_member_deleted", "hocx_partner_payer_partner_closed"):
        public = db.scalar(text(
            "SELECT EXISTS (SELECT 1 FROM pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
            "WHERE p.proname = :n AND a.grantee = 0 AND a.privilege_type = 'EXECUTE')"), {"n": name})
        assert public is False, name


def test_routes_need_rights_and_features(db):
    tenant, _book, _admin = _org(db, "GP4 Rechte")
    child = _member(db, tenant.id, "Mia", email="mia-r@example.com")
    parent = _parent(db, tenant.id)
    payload = partner_sch.PayerAssign(member_id=child.public_id, partner_id=parent.public_id)
    reader = make_current_user(tenant.id, role="reader", features=FEATURES)
    with pytest.raises(HTTPException) as exc:
        payer_routes.assign_payer(payload, db=db, user=reader)
    assert exc.value.status_code == 403
    no_feature = make_current_user(tenant.id, role="admin", features=DUES_FEATURES)
    with pytest.raises(HTTPException) as exc:
        payer_routes.assign_payer(payload, db=db, user=no_feature)
    assert exc.value.status_code == 403
    # Rückfall «Eltern von» verlangt Kontaktdaten-Recht mit zweitem Faktor
    no_mfa = make_current_user(tenant.id, role="admin", features=FEATURES)
    no_mfa.mfa_verified = False
    with pytest.raises(HTTPException) as exc:
        payer_routes.assign_payer(partner_sch.PayerAssign(member_id=child.public_id, parent_fallback=True), db=db, user=no_mfa)
    assert exc.value.status_code == 403


# ── Auflösung ────────────────────────────────────────────────────────────


def test_resolution_only_confirmed_valid_and_usable(db):
    tenant, _book, _admin = _org(db, "GP4 Aufloesung")
    a, b, c, d = (_member(db, tenant.id, n, email=f"{n}@ex.example") for n in ("A", "B", "C", "D"))
    p = _parent(db, tenant.id)
    _assign(db, tenant.id, a, p)
    partner_payer_service.suggest(db, tenant_id=tenant.id, member_user_id=b.id, partner=p, actor=None, source="hitobito")
    _assign(db, tenant.id, c, p, valid_from=TODAY + timedelta(days=30))
    ended = _assign(db, tenant.id, d, p)
    partner_payer_service.end(db, ended, actor=None)
    resolved = partner_payer_service.resolve_payers(db, tenant.id, {a.id, b.id, c.id, d.id}, TODAY)
    assert {k: v.id for k, v in resolved.items()} == {a.id: p.id}
    # künftige Zuordnung gilt ab ihrem Datum
    assert c.id in partner_payer_service.resolve_payers(db, tenant.id, {c.id}, TODAY + timedelta(days=30))
    # abgelehnte Paarung kommt nicht wieder
    suggestion = db.scalar(select(PartnerPayerLink).where(PartnerPayerLink.member_user_id == b.id))
    partner_payer_service.reject(db, suggestion, actor=None)
    assert partner_payer_service.suggest(db, tenant_id=tenant.id, member_user_id=b.id, partner=p, actor=None) is None


def test_assign_replace_and_conflicts(db):
    tenant, _book, _admin = _org(db, "GP4 Wechsel")
    child = _member(db, tenant.id, "Mia", email="mia-w@example.com")
    mother, father = _parent(db, tenant.id, "Mutter"), _parent(db, tenant.id, "Vater")
    first = _assign(db, tenant.id, child, mother)
    with pytest.raises(partner_payer_service.PayerError) as exc:
        _assign(db, tenant.id, child, father)
    assert exc.value.code == "other_assigned"
    with pytest.raises(partner_payer_service.PayerError) as exc:
        _assign(db, tenant.id, child, mother)
    assert exc.value.code == "already_assigned"
    second = _assign(db, tenant.id, child, father, replace=True)
    db.refresh(first)
    assert first.status == "ended" and first.valid_to == TODAY and second.status == "confirmed"
    assert _audit_count(db, tenant.id, "partner_payer.ended") == 1 and _audit_count(db, tenant.id, "partner_payer.confirmed") == 2
    # Audit nur IDs, keine Namen
    details = db.scalars(text("SELECT details_json::text FROM audit_log WHERE tenant_id = :t AND action LIKE 'partner_payer.%'"), {"t": tenant.id}).all()
    assert all("Mutter" not in d and "Vater" not in d and "Mia" not in d for d in details)


# ── Beitragslauf: Routing, Geld unverändert ──────────────────────────────


def test_run_routes_siblings_to_parent_one_invoice_each_money_unchanged(db):
    tenant, book, admin = _org(db, "GP4 Lauf")
    kids = [_member(db, tenant.id, n, email=None, role="president", address=False) for n in ("Mia", "Leo")]
    self_payer = _member(db, tenant.id, "Ada", email="ada@example.com", role="president")
    parent = _parent(db, tenant.id)
    for kid in kids:
        _assign(db, tenant.id, kid, parent)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=8000)
    run = _run(db, tenant, book, admin, dues_type)
    items = {i.user_id: i for i in db.scalars(select(DuesRunItem).where(DuesRunItem.run_id == run.id))}
    # Zustellweg vom Zahler: Kinder ohne E-Mail, Eltern mit E-Mail -> E-Mail
    assert all(items[k.id].payer_partner_id == parent.id and items[k.id].delivery == "email" for k in kids)
    assert items[self_payer.id].payer_partner_id is None
    assert run.preview_snapshot["payer_routed"] == 2 and run.preview_snapshot["without_address_email"] == 0

    run = _issue(db, run, admin)
    assert run.status == "issued"
    count, total, payer_of, per_recipient = _reference(
        {k.id: 8000 for k in (*kids, self_payer)}, set(), [(k.id, parent.id, "confirmed", TODAY) for k in kids], TODAY)
    invoices = _invoices(db, tenant.id)
    assert len(invoices) == count == 3  # E4: je Kind eine Rechnung, keine Sammelrechnung
    assert sum(i.total_rappen for i in invoices) == total == 24000
    _immediate(db)
    assert _raw_receivables(db, book.id) == total  # Debitoren unverändert, unabhängig aus den Rohbuchungen
    actual: dict[tuple[str, int], int] = {}
    for invoice in invoices:
        subject = invoice.subject_user_id if invoice.partner_id is not None else invoice.recipient_user_id
        expected_payer = payer_of[subject]
        if expected_payer is None:
            assert invoice.recipient_user_id == subject and invoice.partner_id is None and invoice.subject_user_id is None
            actual[("member", subject)] = actual.get(("member", subject), 0) + invoice.total_rappen
        else:
            assert invoice.partner_id == expected_payer and invoice.recipient_user_id is None
            assert invoice.recipient_snapshot["name"] == "Pia Rutschmann" and invoice.recipient_snapshot["email"] == "eltern@example.org"
            actual[("partner", expected_payer)] = actual.get(("partner", expected_payer), 0) + invoice.total_rappen
        assert invoice.dues_run_id == run.id
    assert actual == per_recipient
    # Position nennt das Kind (Eltern mehrerer Kinder unterscheiden die Rechnungen)
    descriptions = set(db.scalars(text(
        "SELECT l.description FROM invoice_line l JOIN invoice i ON i.id = l.invoice_id WHERE i.tenant_id = :t AND i.partner_id IS NOT NULL"
    ), {"t": tenant.id}).all())
    assert descriptions == {f"{dues_type.name} – {k.display_name}" for k in kids}
    # E-Mail-Versand an den Zahler
    deliveries = set(db.scalars(select(InvoiceDelivery.to_address).where(InvoiceDelivery.tenant_id == tenant.id)).all())
    assert deliveries == {"eltern@example.org", "ada@example.com"}
    assert _audit_count(db, tenant.id, "finance_dues.run_payer_routed") == 0  # Service-Pfad; Route-Audit siehe unten


def test_routed_invoice_qr_has_payer_as_debtor_golden(db):
    tenant, book, admin = _org(db, "GP4 QR")
    kid = _member(db, tenant.id, "Mia", email="mia-q@example.com", role="president")
    parent = _parent(db, tenant.id)
    _assign(db, tenant.id, kid, parent)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=194975)
    _issue(db, _run(db, tenant, book, admin, dues_type), admin)
    invoice = _invoices(db, tenant.id)[0]
    payload = invoice_pdf.build_payload(invoice).split(CRLF)
    # Golden (SIX IG 2.x, Typ S): Betrag und Zahlungspflichtiger = Zahler-Adresse, nie die des Kindes
    assert payload[18] == "1949.75" and payload[19] == "CHF"
    assert payload[20:27] == ["S", "Pia Rutschmann", "Grosse Marktgasse", "28", "9400", "Rorschach", "CH"]
    assert "St. Gallen" not in payload  # Kindsadresse


def test_hash_contains_payer_and_change_before_issue_is_stale(db):
    tenant, book, admin = _org(db, "GP4 Hash")
    kid = _member(db, tenant.id, "Mia", email="mia-h@example.com", role="president")
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    run = _run(db, tenant, book, admin, dues_type)
    before = run.preview_hash
    item = db.scalar(select(DuesRunItem).where(DuesRunItem.run_id == run.id))
    # Hash ohne Zahler = Format 1.18 (bestehende Vorschauen bleiben gültig)
    import hashlib
    import json

    legacy = {"book_id": run.book_id, "fiscal_year_id": run.fiscal_year_id, "is_followup": run.is_followup,
              "issue_date": run.issue_date.isoformat(), "due_date": run.due_date.isoformat(),
              "items": [[kid.id, dues_type.id, 5000, False, "email"]]}
    assert before == hashlib.sha256(json.dumps(legacy, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    # Zahler zwischen Vorschau und Ausstellen festgelegt -> 409, Zeile nachgeführt, Hash neu
    parent = _parent(db, tenant.id)
    _assign(db, tenant.id, kid, parent)
    with pytest.raises(HTTPException) as exc:
        dues_routes.issue_dues_run(run.public_id, dues_sch.DuesIssueRequest(preview_hash=before), db=db, user=admin)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "preview_stale"
    db.refresh(item)
    run = db.get(DuesRun, run.id)
    assert item.payer_partner_id == parent.id and run.preview_hash != before and run.status in ("draft", "ready")
    # alter Hash bleibt ungültig, neuer gilt
    with pytest.raises(HTTPException):
        dues_routes.issue_dues_run(run.public_id, dues_sch.DuesIssueRequest(preview_hash=before), db=db, user=admin)
    read = dues_routes.issue_dues_run(run.public_id, dues_sch.DuesIssueRequest(preview_hash=run.preview_hash), db=db, user=admin)
    assert read.status == "issuing"
    assert _audit_count(db, tenant.id, "finance_dues.run_payer_routed") == 1
    # Vorschau zeigt «Rechnung an» = Zahler (Name, keine Adresse)
    row = read.items[0]
    assert row.bill_to_payer is True and row.bill_to_name == "Pia Rutschmann" and row.member_name == kid.display_name
    assert "Rorschach" not in row.model_dump_json()


def test_payer_frozen_after_issue(db):
    tenant, book, admin = _org(db, "GP4 Eingefroren")
    kid = _member(db, tenant.id, "Mia", email="mia-f@example.com", role="president")
    parent, other = _parent(db, tenant.id), _parent(db, tenant.id, "Anders")
    _assign(db, tenant.id, kid, parent)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    run = _issue(db, _run(db, tenant, book, admin, dues_type), admin)
    item = db.scalar(select(DuesRunItem).where(DuesRunItem.run_id == run.id))
    with _rejected(db, "dues_run_item_invoice_frozen"):
        db.execute(text("UPDATE dues_run_item SET payer_partner_id = :p WHERE id = :i"), {"p": other.id, "i": item.id})
    invoice = db.get(Invoice, item.invoice_id)
    with _rejected(db, "invoice_immutable"):
        db.execute(text("UPDATE invoice SET subject_user_id = NULL WHERE id = :i"), {"i": invoice.id})


def test_payer_change_between_runs_never_double_bills(db):
    tenant, book, admin = _org(db, "GP4 Doppel")
    kid = _member(db, tenant.id, "Mia", email="mia-d@example.com", role="president")
    mother, father = _parent(db, tenant.id, "Mutter"), _parent(db, tenant.id, "Vater")
    _assign(db, tenant.id, kid, mother)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    _issue(db, _run(db, tenant, book, admin, dues_type, title="Lauf 1"), admin)
    _assign(db, tenant.id, kid, father, replace=True)
    run2 = _run(db, tenant, book, admin, dues_type, title="Lauf 2")
    item = db.scalar(select(DuesRunItem).where(DuesRunItem.run_id == run2.id))
    assert item.excluded and item.exclude_reason == "already_invoiced"  # Schutz am Mitglied, nicht am Zahler
    assert db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == tenant.id)) == 1


def test_payer_closed_after_request_fails_visibly_not_to_child(db):
    tenant, book, admin = _org(db, "GP4 Zahler weg")
    kid = _member(db, tenant.id, "Mia", email="mia-z@example.com", role="president")
    parent = _parent(db, tenant.id)
    _assign(db, tenant.id, kid, parent)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    run = _run(db, tenant, book, admin, dues_type)
    dues_service.request_issue(db, run, actor_user_id=admin.user_id, preview_hash=run.preview_hash)
    partners.anonymize(db, parent, actor=None, reason="test")  # endet die Zuordnung (Trigger)
    db.commit()
    dues_service.run_issue_job(db)
    item = db.scalar(select(DuesRunItem).where(DuesRunItem.run_id == run.id))
    assert item.invoice_id is None and item.excluded and item.exclude_reason == "issue_failed"
    assert db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == tenant.id, Invoice.status != "draft")) == 0
    link = db.scalar(select(PartnerPayerLink).where(PartnerPayerLink.member_user_id == kid.id))
    assert link.status == "ended" and link.valid_to == TODAY


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(
    # Beträge auf 5 Rappen (1.19 MW3: Zahlbetrag wird gerundet; die Rundung prüfen eigene Tests)
    amounts=st.lists(st.integers(min_value=1, max_value=100_000).map(lambda x: x * 5), min_size=1, max_size=6),
    payer_choice=st.lists(st.integers(min_value=-1, max_value=2), min_size=6, max_size=6),
    state=st.lists(st.sampled_from(["confirmed", "ended", "future", "suggested"]), min_size=6, max_size=6),
    excluded=st.lists(st.booleans(), min_size=6, max_size=6),
)
def test_payer_routing_never_changes_money(db, amounts, payer_choice, state, excluded):
    """Zufällige Mitglieder, Zahler (Geschwister teilen einen), Status/Gültigkeit und Ausschlüsse: Anzahl,
    Summe, Empfänger je Mitglied und Summe je Empfänger stimmen mit der unabhängigen Referenz; die
    Debitoren aus den Rohbuchungen = Summe; je Mitglied genau eine Rechnung."""
    _counter["n"] += 1
    tenant, book, admin = _org(db, f"GP4 Prop {_counter['n']}")
    payers = [_parent(db, tenant.id, f"Zahler{i}", email=None if i == 1 else f"z{i}-{_counter['n']}@example.org") for i in range(3)]
    members, links = {}, []
    for index, amount in enumerate(amounts):
        member = _member(db, tenant.id, f"M{index}", email=f"m{index}-{_counter['n']}@example.com", role="president")
        members[member.id] = (member, amount)
        if payer_choice[index] >= 0:
            partner = payers[payer_choice[index]]
            kind = state[index]
            if kind == "suggested":
                partner_payer_service.suggest(db, tenant_id=tenant.id, member_user_id=member.id, partner=partner, actor=None)
                links.append((member.id, partner.id, "suggested", TODAY))
            else:
                start = TODAY + timedelta(days=10) if kind == "future" else TODAY
                link = _assign(db, tenant.id, member, partner, valid_from=start)
                if kind == "ended":
                    partner_payer_service.end(db, link, actor=None)
                links.append((member.id, partner.id, "ended" if kind == "ended" else "confirmed", start))
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=1)
    run = _run(db, tenant, book, admin, dues_type)
    skip: set[int] = set()
    for index, item in enumerate(db.scalars(select(DuesRunItem).where(DuesRunItem.run_id == run.id).order_by(DuesRunItem.user_id))):
        dues_service.set_item(db, run, item.public_id, actor_user_id=admin.user_id, amount_rappen=members[item.user_id][1],
                              excluded=excluded[index])
        if excluded[index]:
            skip.add(item.user_id)
    if len(skip) == len(members):
        return
    run = _issue(db, run, admin)
    count, total, payer_of, per_recipient = _reference({m: a for m, (_u, a) in members.items()}, skip, links, TODAY)
    invoices = [i for i in _invoices(db, tenant.id) if i.status != "draft"]
    assert len(invoices) == count and sum(i.total_rappen for i in invoices) == total
    _immediate(db)
    assert _raw_receivables(db, book.id) == total
    seen: dict[int, int] = {}
    actual: dict[tuple[str, int], int] = {}
    for invoice in invoices:
        subject = invoice.subject_user_id if invoice.partner_id is not None else invoice.recipient_user_id
        seen[subject] = seen.get(subject, 0) + 1
        assert invoice.partner_id == payer_of[subject]
        key = ("partner", invoice.partner_id) if invoice.partner_id is not None else ("member", subject)
        actual[key] = actual.get(key, 0) + invoice.total_rappen
    assert all(n == 1 for n in seen.values()) and set(seen) == set(payer_of)
    assert actual == per_recipient
    # Beitragsstatus je Mitglied zählt die Rechnung des Mitglieds, egal wer sie erhält
    status = dues_service.member_status(db, tenant.id, list(payer_of))
    assert set(status) == set(payer_of)


_counter = {"n": 0}


# ── «betrifft»: Beitragsstatus, Meine Rechnungen, Löschsperre, Auskunft ───


def test_member_status_counts_subject_not_payer(db):
    tenant, book, admin = _org(db, "GP4 Status")
    kid = _member(db, tenant.id, "Mia", email="mia-s@example.com", role="president")
    parent_member = _member(db, tenant.id, "Paul", email="paul@example.com", role="reader")
    parent = partners.create(db, tenant_id=tenant.id, kind="person", values={}, roles={"debtor"}, actor=None, member_user_id=parent_member.id)
    _assign(db, tenant.id, kid, parent)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    _issue(db, _run(db, tenant, book, admin, dues_type), admin)
    status = dues_service.member_status(db, tenant.id, [kid.id, parent_member.id])
    assert status == {kid.id: "open"}  # der zahlende Elternteil hat selbst keinen Beitrag offen


def test_my_invoices_child_sees_only_state_parent_member_sees_invoice(db):
    tenant, book, admin = _org(db, "GP4 Meine")
    kid = _member(db, tenant.id, "Mia", email="mia-m@example.com", role="president")
    parent_member = _member(db, tenant.id, "Paul", email="paul-m@example.com", role="reader")
    parent = partners.create(db, tenant_id=tenant.id, kind="person", values={}, roles={"debtor"}, actor=None, member_user_id=parent_member.id)
    _assign(db, tenant.id, kid, parent)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    _issue(db, _run(db, tenant, book, admin, dues_type), admin)
    invoice = _invoices(db, tenant.id)[0]

    kid_user = make_current_user(tenant.id, role="reader", user_id=kid.id, features=FEATURES)
    rows = invoice_routes.my_invoices(db=db, user=kid_user)
    assert len(rows) == 1
    row = rows[0]
    assert row.concerns_only and row.status == "issued" and row.number is None and row.total_rappen is None and row.open_rappen is None
    assert "Paul" not in row.model_dump_json()
    # Bezeichnung (Mockup 57): Titel des Beitragslaufs, für Kind und zahlenden Elternteil gleich
    run_title = db.scalar(text("SELECT r.title FROM dues_run r JOIN invoice i ON i.dues_run_id = r.id WHERE i.id = :i"), {"i": invoice.id})
    assert run_title and row.label == run_title
    with pytest.raises(HTTPException) as exc:
        invoice_routes.my_invoice_pdf(invoice.public_id, db=db, user=kid_user)
    assert exc.value.status_code == 404

    parent_user = make_current_user(tenant.id, role="reader", user_id=parent_member.id, features=FEATURES)
    rows = invoice_routes.my_invoices(db=db, user=parent_user)
    assert len(rows) == 1 and not rows[0].concerns_only and rows[0].number == invoice.number and rows[0].total_rappen == 5000
    assert rows[0].label == run_title
    response = invoice_routes.my_invoice_pdf(invoice.public_id, db=db, user=parent_user)
    assert response.media_type == "application/pdf"
    # bezahlt -> Kind sieht «bezahlt», storniert -> nichts
    db.execute(text("UPDATE invoice SET status = 'paid', paid_rappen = total_rappen WHERE id = :i"), {"i": invoice.id})
    db.expire_all()
    assert invoice_routes.my_invoices(db=db, user=kid_user)[0].status == "paid"
    db.execute(text("UPDATE invoice SET status = 'cancelled' WHERE id = :i"), {"i": invoice.id})
    db.expire_all()
    assert invoice_routes.my_invoices(db=db, user=kid_user) == []


def test_delete_child_with_open_routed_invoice_is_blocked_then_link_ends(db):
    tenant, book, admin = _org(db, "GP4 Loeschen")
    kid = _member(db, tenant.id, "Mia", email="mia-l@example.com", role="president")
    parent = _parent(db, tenant.id)
    _assign(db, tenant.id, kid, parent)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    _issue(db, _run(db, tenant, book, admin, dues_type), admin)
    with pytest.raises(HTTPException) as exc:
        ParticipantService().delete_participant(db, kid.id, tenant_id=tenant.id)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "participant_open_invoices"
    invoice = _invoices(db, tenant.id)[0]
    db.execute(text("UPDATE invoice SET status = 'paid', paid_rappen = total_rappen WHERE id = :i"), {"i": invoice.id})
    assert ParticipantService().delete_participant(db, kid.id, tenant_id=tenant.id)
    link = db.scalar(select(PartnerPayerLink).where(PartnerPayerLink.partner_id == parent.id))
    assert link.member_user_id is None and link.status == "ended" and link.valid_to == TODAY
    db.refresh(invoice)
    assert invoice.subject_user_id is None and invoice.recipient_snapshot["name"] == "Pia Rutschmann"
    assert _audit_count(db, tenant.id, "partner_payer.ended") >= 1


def test_partner_archive_needs_ended_link_and_delete_is_blocked(db):
    tenant, _book, _admin = _org(db, "GP4 Archiv")
    kid = _member(db, tenant.id, "Mia", email="mia-a2@example.com")
    parent = _parent(db, tenant.id)
    link = _assign(db, tenant.id, kid, parent)
    with pytest.raises(partners.PartnerError) as exc:
        partners.archive(db, parent, actor=None)
    assert exc.value.code == "payer_links_active"
    with pytest.raises(partners.PartnerError) as exc:
        partners.delete_partner(db, parent, actor=None)
    assert exc.value.code == "referenced"
    partner_payer_service.end(db, link, actor=None)
    partners.archive(db, parent, actor=None)
    # Vorschläge entfallen beim Archivieren (Trigger), Bestätigen danach unmöglich
    other = _parent(db, tenant.id, "Zwei")
    suggestion = partner_payer_service.suggest(db, tenant_id=tenant.id, member_user_id=kid.id, partner=other, actor=None)
    partners.archive(db, other, actor=None)
    db.refresh(suggestion)
    assert suggestion.status == "rejected"


def test_member_disclosure_and_partner_disclosure_contain_links(db):
    tenant, _book, _admin = _org(db, "GP4 Auskunft")
    kid = _member(db, tenant.id, "Mia", email="mia-x@example.com")
    parent = _parent(db, tenant.id)
    _assign(db, tenant.id, kid, parent)
    data = personal.collect(db, kid)
    assert data["payer_links"] == [{"direction": "paid_by", "other": f"#{parent.number}", "status": "confirmed", "source": "manual",
                                    "valid_from": TODAY, "valid_to": None}]
    assert "payer_links" in personal._SECTIONS
    rows = partners.disclosure(db, parent)["payer_links"]
    assert rows[0]["direction"] == "pays_for" and rows[0]["other"] == kid.display_name


# ── Rückfall «Eltern von», 12-Monats-Regel ───────────────────────────────


def test_parent_fallback_copies_child_address(db):
    tenant, _book, admin = _org(db, "GP4 Rueckfall")
    kid = _member(db, tenant.id, "Mia", email="mia-e@example.com")
    read = payer_routes.assign_payer(partner_sch.PayerAssign(member_id=kid.public_id, parent_fallback=True), db=db, user=admin)
    assert read.status == "confirmed" and read.partner_name == f"Eltern von {kid.first_name} {kid.last_name}"
    partner = partners.get(db, tenant.id, read.partner_id)
    assert (partner.street, partner.postal_code, partner.town) == ("Weg 1", "9000", "St. Gallen") and partner.email is None
    assert partner.kind == "person" and partner.member_user_id is None


def test_parent_retention_twelve_months_after_child_left(db):
    tenant, _book, _admin = _org(db, "GP4 Frist")
    left_old = _member(db, tenant.id, "Alt", email="alt@example.com")
    left_new = _member(db, tenant.id, "Neu", email="neu@example.com")
    staying = _member(db, tenant.id, "Bleibt", email="bleibt@example.com")
    p_old, p_new, p_stay, p_mixed = (_parent(db, tenant.id, n) for n in ("Alt", "Neu", "Bleibt", "Gemischt"))
    _assign(db, tenant.id, left_old, p_old)
    _assign(db, tenant.id, left_new, p_new)
    _assign(db, tenant.id, staying, p_stay)
    partner_payer_service.suggest(db, tenant_id=tenant.id, member_user_id=left_old.id, partner=p_mixed, actor=None)
    partner_payer_service.suggest(db, tenant_id=tenant.id, member_user_id=staying.id, partner=p_mixed, actor=None)
    left_old.left_at = TODAY - timedelta(days=400)
    left_new.left_at = TODAY - timedelta(days=200)
    db.flush()
    _backdate(db, "UPDATE business_partner SET updated_at = now() - interval '2 years' WHERE tenant_id = :t", t=tenant.id)
    due = partner_payer_service.parent_partners_due(db, tenant.id, today=TODAY)
    assert due == [p_old.id]  # 13 Monate: weg; 7 Monate, noch Mitglied, gemischt: bleiben
    # im Tageslauf automatisch (keine Knöpfe)
    result = tenant_retention_service.run_job(db)
    assert result["parent_partners_deleted"] >= 1
    assert db.scalar(select(BusinessPartner.id).where(BusinessPartner.id == p_old.id)) is None
    assert db.scalar(select(func.count()).select_from(PartnerPayerLink).where(PartnerPayerLink.partner_id == p_old.id)) == 0
    assert _audit_count(db, tenant.id, "business_partner.deleted") >= 1


def test_parent_retention_keeps_partner_with_invoice_and_counts_deleted_child(db):
    tenant, book, admin = _org(db, "GP4 Frist Rechnung")
    kid = _member(db, tenant.id, "Mia", email="mia-fr@example.com", role="president")
    gone = _member(db, tenant.id, "Weg", email="weg@example.com")
    billed, orphan = _parent(db, tenant.id, "Mit Rechnung"), _parent(db, tenant.id, "Verwaist")
    _assign(db, tenant.id, kid, billed)
    _assign(db, tenant.id, gone, orphan)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    _issue(db, _run(db, tenant, book, admin, dues_type), admin)
    ParticipantService().delete_participant(db, gone.id, tenant_id=tenant.id)
    kid.left_at = TODAY - timedelta(days=800)
    db.flush()
    _backdate(db, "UPDATE partner_payer_link SET valid_from = (now() AT TIME ZONE 'Europe/Zurich')::date - 500, valid_to = (now() AT TIME ZONE 'Europe/Zurich')::date - 400 WHERE partner_id = :p", p=orphan.id)
    _backdate(db, "UPDATE business_partner SET updated_at = now() - interval '2 years' WHERE tenant_id = :t", t=tenant.id)
    # mit Rechnung: 10-Jahres-Regel (anonymisieren), nicht löschen; Kind gelöscht vor 13 Monaten: löschen
    assert partner_payer_service.parent_partners_due(db, tenant.id, today=TODAY) == [orphan.id]


# ── Export/Import/Klon ───────────────────────────────────────────────────


def test_export_import_and_clone_carry_payer_links(db):
    tenant, _book, _admin = _org(db, "GP4 Export")
    kid = _member(db, tenant.id, "Mia", email="mia-ex@example.com")
    parent = _parent(db, tenant.id)
    link = _assign(db, tenant.id, kid, parent)
    from app.models import Tenant
    from app.services.tenant_clone_service import TenantCloneService
    from app.services.tenant_export_service import FORMAT_VERSION, TenantExportService
    from app.services.tenant_import_service import SUPPORTED_FORMAT_VERSIONS

    assert FORMAT_VERSION >= 22 and 22 in SUPPORTED_FORMAT_VERSIONS
    exporter = TenantExportService()

    class _Cache:
        def reference_for(self, user_id):
            return f"u{user_id}" if user_id else None

    exporter._user_cache = _Cache()
    tables: dict = {}
    exporter._export_payer_links(db, tenant.id, tables)
    assert tables["partner_payer_link"] == [{
        "member_user_id": f"u{kid.id}", "partner_number": parent.number, "status": "confirmed", "source": "manual",
        "valid_from": TODAY.isoformat(), "valid_to": None, "confirmed_at": link.confirmed_at.isoformat(), "confirmed_by": None,
        "created_at": link.created_at.isoformat(),
    }]
    new_tenant = Tenant(name="GP4 Klon")
    db.add(new_tenant)
    db.flush()
    clone_kid = _member(db, new_tenant.id, "Mia", email="mia-klon@example.com")
    TenantCloneService()._clone_business_partners(db, tenant.id, new_tenant.id, participant_map={kid.id: clone_kid.id})
    cloned = db.scalar(select(PartnerPayerLink).where(PartnerPayerLink.tenant_id == new_tenant.id))
    assert cloned.member_user_id == clone_kid.id and cloned.status == "confirmed"
    cloned_partner = db.scalar(select(BusinessPartner).where(BusinessPartner.id == cloned.partner_id))
    assert cloned_partner.tenant_id == new_tenant.id and cloned_partner.number == parent.number


# ── Funde der unabhängigen Prüfungen (Finanz + Security, 22.12.2026) ──────


def test_months_before_exact_calendar_boundaries():
    m = partner_payer_service._months_before
    assert m(date(2026, 12, 5), 12) == date(2025, 12, 5)
    assert m(date(2027, 3, 31), 13) == date(2026, 2, 28)
    assert m(date(2028, 2, 29), 12) == date(2027, 2, 28)
    assert m(date(2027, 1, 15), 12) == date(2026, 1, 15)
    assert m(date(2027, 1, 31), 12) == date(2026, 1, 31)
    assert m(date(2027, 5, 31), 13) == date(2026, 4, 30)


def test_parent_retention_boundary_day_exact(db):
    tenant, _book, _admin = _org(db, "GP4 Grenze")
    today = date(2026, 12, 5)
    on_cutoff = _member(db, tenant.id, "Stichtag", email="stichtag@example.com")
    day_before = _member(db, tenant.id, "Vortag", email="vortag@example.com")
    p_cut, p_before, p_customer = _parent(db, tenant.id, "Stichtag"), _parent(db, tenant.id, "Vortag"), _parent(db, tenant.id, "Kunde")
    _assign(db, tenant.id, on_cutoff, p_cut)
    _assign(db, tenant.id, day_before, p_before)
    _assign(db, tenant.id, day_before, p_customer, replace=True)
    partners.set_roles(db, p_customer, {"debtor", "customer"}, actor=None)
    on_cutoff.left_at = date(2025, 12, 5)   # genau 12 Monate: bleibt
    day_before.left_at = date(2025, 12, 4)  # einen Tag mehr: fällig
    db.flush()
    _backdate(db, "UPDATE business_partner SET updated_at = '2024-01-01' WHERE tenant_id = :t", t=tenant.id)
    assert partner_payer_service.parent_partners_due(db, tenant.id, today=today) == [p_before.id]  # Kunde bleibt (andere Rolle)


def test_hash_changes_with_payer_alone(db):
    tenant, book, admin = _org(db, "GP4 Hash allein")
    kid = _member(db, tenant.id, "Mia", email="mia-ha@example.com", role="president")
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    run = _run(db, tenant, book, admin, dues_type)
    before = dues_service.compute_hash(db, run)
    parent = _parent(db, tenant.id)
    db.execute(text("UPDATE dues_run_item SET payer_partner_id = :p WHERE run_id = :r"), {"p": parent.id, "r": run.id})
    db.expire_all()
    assert dues_service.compute_hash(db, run) != before


def test_payer_contact_change_after_preview_is_stale(db):
    tenant, book, admin = _org(db, "GP4 Weg")
    kid = _member(db, tenant.id, "Mia", email="mia-we@example.com", role="president")
    parent = _parent(db, tenant.id)
    _assign(db, tenant.id, kid, parent)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    run = _run(db, tenant, book, admin, dues_type)
    item = db.scalar(select(DuesRunItem).where(DuesRunItem.run_id == run.id))
    assert item.delivery == "email"
    partners.update(db, parent, values={"email": None}, kind=None, lock_version=None, actor=None)
    with pytest.raises(dues_service.DuesError) as exc:
        dues_service.request_issue(db, run, actor_user_id=admin.user_id, preview_hash=run.preview_hash)
    assert exc.value.code == "preview_stale"
    db.refresh(item)
    assert item.delivery == "print"


def test_replace_with_future_start_is_refused(db):
    tenant, _book, _admin = _org(db, "GP4 Luecke")
    kid = _member(db, tenant.id, "Mia", email="mia-lu@example.com")
    mother, father = _parent(db, tenant.id, "Mutter"), _parent(db, tenant.id, "Vater")
    _assign(db, tenant.id, kid, mother)
    with pytest.raises(partner_payer_service.PayerError) as exc:
        _assign(db, tenant.id, kid, father, replace=True, valid_from=TODAY + timedelta(days=10))
    assert exc.value.code == "replace_future"


def test_backdated_run_uses_payer_confirmed_today(db):
    tenant, book, admin = _org(db, "GP4 Rueckdatiert")
    kid = _member(db, tenant.id, "Mia", email="mia-rd@example.com", role="president")
    parent = _parent(db, tenant.id)
    _assign(db, tenant.id, kid, parent)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    fy = _open_fiscal_year(db, tenant.id, book.id)
    run = dues_service.create_run(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title="Rückdatiert",
        fiscal_year_public_id=fy.public_id, dues_type_public_ids=[dues_type.public_id], is_followup=False,
        issue_date=TODAY - timedelta(days=5), due_date=None,
    )
    assert db.scalar(select(DuesRunItem.payer_partner_id).where(DuesRunItem.run_id == run.id)) == parent.id


def test_partner_in_run_cannot_be_deleted(db):
    tenant, book, admin = _org(db, "GP4 Lauf-Verweis")
    kid = _member(db, tenant.id, "Mia", email="mia-lv@example.com", role="president")
    parent = _parent(db, tenant.id)
    link = _assign(db, tenant.id, kid, parent)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    _run(db, tenant, book, admin, dues_type)
    partner_payer_service.end(db, link, actor=None)
    assert partners.references(db, parent)["dues_run_items"] == 1
    with pytest.raises(partners.PartnerError):
        partners.delete_partner(db, parent, actor=None)
    with _rejected(db, "fk_dues_run_item_payer"):
        db.execute(text("DELETE FROM business_partner WHERE id = :p"), {"p": parent.id})


def test_tenant_deletion_with_confirmed_link_works(db):
    tenant, _book, _admin = _org(db, "GP4 Mandant weg")
    kid = _member(db, tenant.id, "Mia", email="mia-mw@example.com")
    _assign(db, tenant.id, kid, _parent(db, tenant.id))
    db.flush()
    db.execute(text("SAVEPOINT tenant_delete"))
    # Audit-Zeilen (append-only, eigener Löschweg der Plattform) aus dem Weg, damit nur die Kaskade geprüft wird
    _backdate(db, "DELETE FROM audit_log WHERE tenant_id = :t OR actor_user_id IN (SELECT id FROM app_user WHERE tenant_id = :t)", t=tenant.id)
    db.execute(text("DELETE FROM tenant WHERE id = :t"), {"t": tenant.id})
    _immediate(db)
    assert db.scalar(text("SELECT count(*) FROM partner_payer_link WHERE tenant_id = :t"), {"t": tenant.id}) == 0
    db.execute(text("ROLLBACK TO SAVEPOINT tenant_delete"))


def test_terminal_link_dates_are_frozen(db):
    tenant, _book, _admin = _org(db, "GP4 Endzustand")
    kid = _member(db, tenant.id, "Mia", email="mia-ez@example.com")
    link = _assign(db, tenant.id, kid, _parent(db, tenant.id))
    partner_payer_service.end(db, link, actor=None)
    with _rejected(db, "partner_payer_link_immutable"):
        db.execute(text("UPDATE partner_payer_link SET valid_to = valid_to + 30 WHERE id = :i"), {"i": link.id})


def test_ten_year_rule_keeps_partner_with_open_link(db):
    tenant, _book, _admin = _org(db, "GP4 Zehn Jahre")
    kid = _member(db, tenant.id, "Mia", email="mia-zj@example.com")
    parent = _parent(db, tenant.id)
    _assign(db, tenant.id, kid, parent)
    _backdate(db, "UPDATE business_partner SET created_at = '2010-01-01', updated_at = '2010-01-01' WHERE id = :p", p=parent.id)
    assert parent.id not in partners.due_for_retention(db, tenant.id, years=10)


def test_disclosures_hide_foreign_children_and_routed_details(db):
    tenant, book, admin = _org(db, "GP4 Auskunft Review")
    kid = _member(db, tenant.id, "Mia", email="mia-ar@example.com", role="president")
    stranger = _member(db, tenant.id, "Fremd", email="fremd@example.com")
    parent = _parent(db, tenant.id)
    _assign(db, tenant.id, kid, parent)
    suggestion = partner_payer_service.suggest(db, tenant_id=tenant.id, member_user_id=stranger.id, partner=parent, actor=None)
    partner_payer_service.reject(db, suggestion, actor=None)
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    _issue(db, _run(db, tenant, book, admin, dues_type), admin)
    rows = {r["status"]: r for r in partners.disclosure(db, parent)["payer_links"]}
    assert rows["confirmed"]["other"] == kid.display_name and rows["rejected"]["other"] == ""
    data = personal.collect(db, kid)
    assert data["invoices"] == [{"number": None, "issue_date": TODAY, "due_date": None, "total": None, "paid": None,
                                 "fees": None, "fees_paid": None, "currency": "CHF", "status": "issued", "reference": None}]
    assert data["invoice_payments"] == [] and data["invoice_reminders"] == []


def test_bill_to_name_needs_partner_right(db):
    tenant, book, admin = _org(db, "GP4 Name")
    kid = _member(db, tenant.id, "Mia", email="mia-na@example.com", role="president")
    _assign(db, tenant.id, kid, _parent(db, tenant.id))
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    run = _run(db, tenant, book, admin, dues_type)
    from app.core.permissions import P

    reader = make_current_user(tenant.id, permissions=frozenset({P.FINANCES_READ.value}), features=FEATURES)
    row = dues_routes.get_dues_run(run.public_id, db=db, user=reader).items[0]
    assert row.bill_to_payer is True and row.bill_to_name == ""
    assert dues_routes.get_dues_run(run.public_id, db=db, user=admin).items[0].bill_to_name == "Pia Rutschmann"


def test_resolution_ignores_inactive_partner_even_if_link_survived(db):
    """Verteidigung in der Tiefe: auch wenn ein bestätigter Link an einem archivierten Partner hängen bliebe
    (der Trigger verhindert es), löst die Auflösung ihn nicht auf - die Vorschau zeigt dann das Mitglied."""
    tenant, _book, _admin = _org(db, "GP4 Tiefe")
    kid = _member(db, tenant.id, "Mia", email="mia-ti@example.com")
    parent = _parent(db, tenant.id)
    _assign(db, tenant.id, kid, parent)
    _backdate(db, "UPDATE business_partner SET status = 'archived', archived_at = now() WHERE id = :p", p=parent.id)
    assert db.scalar(select(PartnerPayerLink.status).where(PartnerPayerLink.partner_id == parent.id)) == "confirmed"
    assert partner_payer_service.resolve_payers(db, tenant.id, {kid.id}, TODAY) == {}


def test_member_invoices_lists_what_concerns_the_member_with_payer_name_only_with_right(db):
    """Personenseite «Beiträge und Rechnungen» (1.19, Mockup Nr. 96): auch Rechnungen an den Zahler zählen;
    Name des Zahlers nur mit partners.read; fremde Mandanten 404; ohne Finanzrecht 403."""
    tenant, book, admin = _org(db, "GP4 Personenseite")
    kid = _member(db, tenant.id, "Lena", email="lena-ps@example.com", role="president")
    parent = partners.create(db, tenant_id=tenant.id, kind="person", values={"first_name": "Familie", "last_name": "Beispiel"},
                             roles={"debtor"}, actor=None)
    _assign(db, tenant.id, kid, parent)
    # Zweites Mitglied derselben Organisation mit eigener Rechnung: erscheint nicht auf Lenas Seite
    sibling = _member(db, tenant.id, "Mara", email="mara-ps@example.com", role="president")
    dues_type = _make_role_type(db, tenant, book, admin, role="president", amount=8000)
    _issue(db, _run(db, tenant, book, admin, dues_type, title="Mitgliederbeitrag 2027"), admin)
    kid_row = db.get(AppUser, kid.id)
    reader = make_current_user(tenant.id, permissions=frozenset({"finances.read"}), features=FEATURES)
    listed = invoice_routes.member_invoices(kid_row.public_id, db=db, user=reader)
    assert len(listed.items) == 1 and listed.open_rappen == 8000
    row = listed.items[0]
    assert row.to_payer and row.payer_name is None and row.label == "Mitgliederbeitrag 2027" and row.open_rappen == 8000
    with_partners = make_current_user(tenant.id, permissions=frozenset({"finances.read", "partners.read"}), features=FEATURES)
    assert invoice_routes.member_invoices(kid_row.public_id, db=db, user=with_partners).items[0].payer_name == "Familie Beispiel"
    other, _book2, _admin2 = _org(db, "GP4 Personenseite fremd")
    intruder = make_current_user(other.id, permissions=frozenset({"finances.read"}), features=FEATURES)
    with pytest.raises(HTTPException) as foreign:
        invoice_routes.member_invoices(kid_row.public_id, db=db, user=intruder)
    assert foreign.value.status_code == 404
    with pytest.raises(HTTPException) as denied:
        invoice_routes.member_invoices(kid_row.public_id, db=db, user=make_current_user(tenant.id, permissions=frozenset(), features=FEATURES))
    assert denied.value.status_code == 403
    sibling_list = invoice_routes.member_invoices(db.get(AppUser, sibling.id).public_id, db=db, user=reader)
    assert len(sibling_list.items) == 1 and sibling_list.items[0].id != row.id
    with pytest.raises(HTTPException) as unknown:
        invoice_routes.member_invoices(uuid.uuid4(), db=db, user=reader)
    assert unknown.value.status_code == 404
    with pytest.raises(HTTPException) as no_feature:
        invoice_routes.member_invoices(kid_row.public_id, db=db, user=make_current_user(tenant.id, permissions=frozenset({"finances.read"}), features=frozenset()))
    assert no_feature.value.status_code == 403
