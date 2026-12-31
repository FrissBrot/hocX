"""Verrechnung und Nachkalkulation (1.19 P8): Hand-Nachrechnung (Viertelstunde und 6 Minuten, Satz × Stunden, MWST,
Teilfreigabe, Storno-Rückgabe), Entwurf über den GP3-Weg, gesperrte Leistungs-Zeilen im Editor, Zeile entfernen,
Entwurf löschen, Storno gibt frei, Gutschrift nicht, Datenbank-Invarianten (doppelte Verrechnung, Summen, Status),
Vorschau = Entwurf, Vorschau veraltet, Rechte/Feature/Mandant, Nachkalkulation = Sicht des Assistenten, Stundennachweis.

Qualitätsregel Finanzen: Jede Zahl wird unabhängig von Hand bzw. über ``Fraction`` nachgerechnet; Hypothesis-Tests:
``tests/test_project_billing_properties.py``. Nur erfundene Testdaten. Läuft in der äusseren Testtransaktion
(conftest.db); die zurückgestellten Invarianten prüft ``SET CONSTRAINTS ALL IMMEDIATE``.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import timedelta
from fractions import Fraction

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance_invoices as invoice_routes
from app.api.routes import project_billing as routes
from app.api.routes import projects as project_routes
from app.api.routes import time_tracking as time_routes
from app.core.permissions import SYSTEM_ROLE_PERMISSIONS, P
from app.core.swiss_date import swiss_today
from app.models.billing_entities import BillingItem, ProjectCharge
from app.models.entities import Invoice, InvoiceLine
from app.models.project_entities import Project, ProjectType
from app.models.time_entities import TimeEntry, TimeSettings
from app.schemas import finance_invoice as invoice_sch
from app.schemas import project as project_sch
from app.schemas import project_billing as sch
from app.schemas import time_tracking as time_sch
from app.services import business_partner_service as partners
from app.services import invoice_service, project_billing_service as svc, time_service
from tests.factories import make_app_user, make_current_user
from tests.test_invoice_service import FEATURES as INVOICE_FEATURES, _bank_public, _income_pid, _setup

pytestmark = pytest.mark.serial

FEATURES = INVOICE_FEATURES | {"business_partners", "projects", "time_tracking", "project_billing"}
ALL = frozenset({
    P.PROJECTS_READ.value, P.PROJECTS_MANAGE.value, P.TIME_TRACK.value, P.TIME_APPROVE.value, P.TIME_READ_ALL.value,
    P.TIME_MANAGE.value, P.BILLING_MANAGE.value, P.FINANCES_READ.value, P.FINANCES_MANAGE.value, P.PARTNERS_READ.value,
    P.PARTNERS_MANAGE.value,
})
YESTERDAY = swiss_today() - timedelta(days=1)


def _user(tenant_id: int, user_id: int, permissions=ALL, features=FEATURES):
    user = make_current_user(tenant_id, user_id=user_id, permissions=frozenset(permissions), features=frozenset(features))
    user.mfa_verified = True
    return user


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


@contextmanager
def _db_rejects(db, code: str | None = None):
    db.execute(text("SAVEPOINT p8_reject"))
    with pytest.raises(DBAPIError) as exc:
        yield
        db.flush()
        _immediate(db)
    db.execute(text("ROLLBACK TO SAVEPOINT p8_reject"))
    if code:
        assert code in str(exc.value), str(exc.value)


def _type(db, tenant_id: int, key: str = "customer_order") -> ProjectType:
    return db.scalar(select(ProjectType).where(ProjectType.tenant_id == tenant_id, ProjectType.system_key == key))


def _org(db, name: str = "P8 Holzbau", *, method: str = "double", unit: int = 15):
    tenant, bank, book, _admin = _setup(db, name, method=method)
    for code in ("business_partners", "projects", "time_tracking", "project_billing"):
        db.execute(text("INSERT INTO tenant_feature (tenant_id, feature_code, access) VALUES (:t, :c, 'full') ON CONFLICT DO NOTHING"),
                   {"t": tenant.id, "c": code})
    lead = make_app_user(db, email=f"p8-lead-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    worker = make_app_user(db, email=f"p8-worker-{tenant.id}@example.com", tenant_id=tenant.id, role_code="writer", first_name="Werner")
    user = _user(tenant.id, lead.id)
    if unit != 15:
        db.add(TimeSettings(tenant_id=tenant.id, rounding_unit=unit))
        db.flush()
    partner = partners.create(db, tenant_id=tenant.id, kind="organization", values={
        "name": "Muster Holzbau AG", "street": "Industriestrasse", "building_number": "5", "postal_code": "8000",
        "town": "Zürich", "country": "CH", "email": "info@holzbau.example"}, roles={"debtor", "customer"}, actor=None)
    project = project_routes.create_project(project_sch.ProjectCreate(
        title="Umbau Musterstrasse 12", type_id=_type(db, tenant.id).public_id, leader_id=lead.public_id,
        partner_id=partner.public_id, billing_mode="effort"), db=db, user=user)
    montage = time_routes.create_activity(time_sch.ActivityCreate(name="Montage", rate_rappen=12000), db=db, user=user)
    planung = time_routes.create_activity(time_sch.ActivityCreate(name="Planung", rate_rappen=14000), db=db, user=user)
    return {"tenant": tenant, "bank": bank, "book": book, "user": user, "lead": lead, "worker": worker, "partner": partner,
            "project": project, "montage": montage, "planung": planung,
            "worker_user": _user(tenant.id, worker.id, {P.PROJECTS_READ.value, P.TIME_TRACK.value})}


def _entry(db, org, minutes: int, *, activity="montage", approve=True, billable=True, description="Arbeit", worker=False, work_date=None):
    user = org["worker_user"] if worker else org["user"]
    read = time_routes.create_entry(time_sch.EntryCreate(
        project_id=org["project"].id, activity_id=org[activity].id, work_date=work_date or YESTERDAY, minutes=minutes,
        billable=billable, description=description), db=db, user=user)
    if approve:
        time_routes.submit_entries(time_sch.BatchRequest(entry_ids=[read.id]), db=db, user=user)
    return db.scalar(select(TimeEntry).where(TimeEntry.public_id == read.id))


def _charge(db, org, quantity_hundredths: int, unit_rappen: int, **values):
    payload = sch.ChargeWrite(kind=values.pop("kind", "material"), charge_date=YESTERDAY, description=values.pop("description", "Befestigungsmaterial"),
                              quantity_hundredths=quantity_hundredths, unit=values.pop("unit", "piece"), unit_rappen=unit_rappen, **values)
    read = routes.create_charge(org["project"].id, payload, db=db, user=org["user"])
    return db.scalar(select(ProjectCharge).where(ProjectCharge.public_id == read.id))


def _request(db, org, entries=(), charges=(), **values) -> sch.BillingRequestWrite:
    return sch.BillingRequestWrite(entry_ids=[e.public_id for e in entries], charge_ids=[c.public_id for c in charges],
                                   income_account_id=_income_pid(db, org["book"].id, values.pop("income", "member_fees")), **values)


def _preview(db, org, entries=(), charges=(), **values) -> sch.PreviewRead:
    return routes.billing_preview(org["project"].id, _request(db, org, entries, charges, **values), db=db, user=org["user"])


def _draft(db, org, entries=(), charges=(), **values) -> Invoice:
    preview = _preview(db, org, entries, charges, **values)
    payload = sch.DraftCreate(**_request(db, org, entries, charges, **values).model_dump(), preview_hash=preview.preview_hash)
    created = routes.billing_create_draft(org["project"].id, payload, db=db, user=org["user"])
    return db.scalar(select(Invoice).where(Invoice.public_id == created.invoice_id))


def _lines(db, invoice: Invoice) -> list[InvoiceLine]:
    db.expire_all()
    return invoice_service.lines_of(db, invoice.id)


def _state(db, entry: TimeEntry) -> str:
    db.expire_all()
    return db.scalar(select(TimeEntry.status).where(TimeEntry.id == entry.id))


def _issue(db, org, invoice: Invoice) -> Invoice:
    invoice_routes.issue_invoice(invoice.public_id, invoice_sch.IssueRequest(), db=db, user=org["user"])
    db.expire_all()
    return db.get(Invoice, invoice.id)


# ── Rechte, Feature, Standardrollen ──────────────────────────────────────


def test_standard_roles_get_billing_right():
    assert P.BILLING_MANAGE in SYSTEM_ROLE_PERMISSIONS["president"]
    assert P.BILLING_MANAGE in SYSTEM_ROLE_PERMISSIONS["kassier"]
    for role in ("writer", "reader"):
        assert P.BILLING_MANAGE not in SYSTEM_ROLE_PERMISSIONS[role], role


# ── Hand-Nachrechnung ────────────────────────────────────────────────────


def test_quarter_hour_rounding_rate_times_hours_by_hand(db):
    """Viertelstunde je Eintrag (kaufmännisch, P6): 50 → 45, 20 → 15, 53 → 60; 7 → 0 (nicht verrechenbar).
    Montage CHF 120.00/h: 45 + 15 + 60 = 120 min = 2.00 h → CHF 240.00. Planung CHF 140.00/h: 20 → 15 min = 0.25 h → CHF 35.00."""
    org = _org(db)
    entries = [_entry(db, org, 50), _entry(db, org, 20), _entry(db, org, 53)]
    assert [e.rounded_minutes for e in entries] == [45, 15, 60]
    tiny = _entry(db, org, 7)
    assert tiny.rounded_minutes == 0
    plan = _entry(db, org, 20, activity="planung")
    preview = _preview(db, org, [*entries, plan])
    assert [(l.description, l.quantity_hundredths, l.unit_rappen, l.amount_rappen) for l in preview.lines] == [
        ("Montage", 200, 12000, 24000), ("Planung", 25, 14000, 3500)]
    assert preview.total_rappen == 27500
    assert preview.minutes_recorded == 50 + 20 + 53 + 20 and preview.minutes_billed == 120 + 15
    # 0 gerundete Minuten: nicht wählbar
    with pytest.raises(HTTPException) as exc:
        _preview(db, org, [tiny])
    assert exc.value.detail["code"] == "billing_selection_not_billable"


def test_six_minute_rounding_and_odd_amounts_by_hand(db):
    """6 Minuten (Zehntelstunde): 20 → 18 (0.30 h), 13 → 12 (0.20 h), 2 → 0. Satz CHF 133.33/h:
    30 min = 0.50 h → 0.5 × 133.33 = 66.665 → CHF 66.67 (kaufmännisch, einmal je Zeile)."""
    org = _org(db, "P8 Sechs", unit=6)
    org["beratung"] = time_routes.create_activity(time_sch.ActivityCreate(name="Beratung", rate_rappen=13333), db=db, user=org["user"])
    a = _entry(db, org, 20, activity="beratung")
    b = _entry(db, org, 13, activity="beratung")
    assert (a.rounded_minutes, b.rounded_minutes, a.rounding_unit) == (18, 12, 6)
    preview = _preview(db, org, [a, b])
    (line,) = preview.lines
    assert (line.quantity_hundredths, line.unit_rappen) == (50, 13333)
    assert line.amount_rappen == int((Fraction(30, 60) * 13333 + Fraction(1, 2)) // 1) == 6667
    # Je Eintrag gerundet summiert wäre 3333 + 2667 = 6000 + ... - die Zeile rundet nur einmal
    assert preview.total_rappen == 6665  # Zahlbetrag auf 5 Rappen (MW3): 66.67 → 66.65
    assert preview.rounding_rappen == -2


def test_vat_on_billing_draft_by_hand(db):
    """MWST 8.1 % exklusive: Netto 240.00 + 84.00 = 324.00; Steuer 26.244 → 26.24; Total 350.24 → Zahlbetrag 350.25."""
    org = _org(db, "P8 MWST")
    from tests.test_invoice_vat_service import _save_vat

    _save_vat(db, org["book"], org["user"])
    db.flush()
    entries = [_entry(db, org, 60), _entry(db, org, 60)]
    charge = _charge(db, org, 2400, 350, vat_code="normal")
    preview = _preview(db, org, entries, [charge], vat_code="normal")
    assert [l.amount_rappen for l in preview.lines] == [24000, 8400]
    assert preview.net_rappen == 32400
    assert preview.vat_rappen == 2624
    assert preview.total_rappen == 35025


def test_partial_selection_leaves_rest_open_and_draft_equals_preview(db):
    org = _org(db, "P8 Teil")
    a, b, c = _entry(db, org, 60), _entry(db, org, 30), _entry(db, org, 90)
    preview = _preview(db, org, [a, b])
    invoice = _draft(db, org, [a, b])
    lines = _lines(db, invoice)
    assert [(int(l.quantity * 100), l.unit_rappen, l.amount_rappen) for l in lines] == [
        (p.quantity_hundredths, p.unit_rappen, p.amount_rappen) for p in preview.lines]
    assert invoice.total_rappen == preview.total_rappen == 18000
    assert invoice.partner_id == org["partner"].id and invoice.project_id == db.scalar(select(Project.id).where(Project.public_id == org["project"].id))
    assert all(l.billing_source == "time" and l.billing_key is not None for l in lines)
    assert _state(db, a) == _state(db, b) == "billed" and _state(db, c) == "approved"
    _immediate(db)
    summary = routes.billing_summary(org["project"].id, db=db, user=org["user"])
    assert (summary.minutes_in_draft, summary.minutes_open, summary.open_time_rappen, summary.in_draft_rappen) == (90, 90, 18000, 18000)


def test_selecting_the_same_entry_twice_is_rejected(db):
    org = _org(db, "P8 Doppelt")
    a = _entry(db, org, 60)
    _draft(db, org, [a])
    with pytest.raises(HTTPException) as exc:
        _preview(db, org, [a])
    assert exc.value.detail["code"] == "billing_selection_taken"


def test_preview_stale_when_rate_changes(db):
    org = _org(db, "P8 Veraltet")
    a = _entry(db, org, 60, approve=False)
    time_routes.submit_entries(time_sch.BatchRequest(entry_ids=[a.public_id]), db=db, user=org["user"])
    preview = _preview(db, org, [a])
    charge = _charge(db, org, 100, 1000)
    payload = sch.DraftCreate(**_request(db, org, [a], [charge]).model_dump(), preview_hash=preview.preview_hash)
    with pytest.raises(HTTPException) as exc:
        routes.billing_create_draft(org["project"].id, payload, db=db, user=org["user"])
    assert exc.value.detail["code"] == "billing_preview_stale"


def test_waiting_and_not_billable_are_not_selectable_and_counted(db):
    org = _org(db, "P8 Gründe")
    _entry(db, org, 60, approve=False)
    _entry(db, org, 30, billable=False)
    ok = _entry(db, org, 45)
    found = routes.billing_candidates(org["project"].id, until=None, db=db, user=org["user"])
    reasons = {b.reason: (b.entries, b.minutes) for b in found.blocked}
    assert reasons == {"waiting": (1, 60), "not_billable": (1, 30)}
    (group,) = found.groups
    assert group.entry_ids == [ok.public_id] and group.amount_rappen == 9000


# ── Editor: gesperrte Zeilen, entfernen, löschen ─────────────────────────


def test_locked_lines_survive_save_and_client_cannot_change_numbers(db):
    org = _org(db, "P8 Editor")
    a, b = _entry(db, org, 60), _entry(db, org, 60, activity="planung")
    invoice = _draft(db, org, [a, b])
    lines = _lines(db, invoice)
    income = _income_pid(db, org["book"].id)
    payload = invoice_sch.InvoiceUpdate(lines=[
        invoice_sch.InvoiceLineWrite(description="Montage März", quantity=99, unit_rappen=1, income_account_id=income,
                                     billing_key=lines[0].billing_key),
        invoice_sch.InvoiceLineWrite(description="Planung", quantity=1, unit_rappen=1, income_account_id=income,
                                     billing_key=lines[1].billing_key),
        invoice_sch.InvoiceLineWrite(description="Zuschlag", quantity=1, unit_rappen=5000, income_account_id=income),
    ])
    invoice_routes.update_invoice(invoice.public_id, payload, db=db, user=org["user"])
    lines = _lines(db, invoice)
    assert [(l.description, int(l.quantity * 100), l.unit_rappen, l.amount_rappen) for l in lines] == [
        ("Montage März", 100, 12000, 12000), ("Planung", 100, 14000, 14000), ("Zuschlag", 100, 5000, 5000)]
    _immediate(db)
    # Leistungs-Zeile weglassen = Fehler (entfernen nur ausdrücklich)
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service.update_draft(db, db.get(Invoice, invoice.id), actor_user_id=org["user"].user_id, line_inputs=[
            {"description": "Zuschlag", "quantity": 1, "unit_rappen": 5000, "income_account_id": income}])
    assert exc.value.code == "billing_line_missing"
    # erfundener Schlüssel beim Anlegen = Fehler
    with pytest.raises(HTTPException):
        invoice_routes.create_invoice(invoice_sch.InvoiceCreate(recipient_partner_id=org["partner"].public_id, lines=[
            invoice_sch.InvoiceLineWrite(description="X", quantity=1, unit_rappen=1, income_account_id=income, billing_key=uuid.uuid4())]),
            book=None, db=db, user=org["user"])


def test_remove_line_releases_entries_and_keeps_others(db):
    org = _org(db, "P8 Entfernen")
    a, b = _entry(db, org, 60), _entry(db, org, 30, activity="planung")
    invoice = _draft(db, org, [a, b])
    key = _lines(db, invoice)[0].billing_key
    result = routes.remove_billing_line(invoice.public_id, key, db=db, user=org["user"])
    assert result.released == 1
    assert _state(db, a) == "approved" and _state(db, b) == "billed"
    lines = _lines(db, invoice)
    assert [(l.description, l.amount_rappen, l.position) for l in lines] == [("Planung", 7000, 1)]
    db.expire_all()
    assert db.get(Invoice, invoice.id).total_rappen == 7000
    _immediate(db)
    # letzte Zeile: nicht entfernen, sondern Entwurf löschen
    with pytest.raises(HTTPException) as exc:
        routes.remove_billing_line(invoice.public_id, lines[0].billing_key, db=db, user=org["user"])
    assert exc.value.detail["code"] == "billing_last_line"
    # Entwurf löschen gibt frei
    deleted = invoice_routes.delete_invoice_draft(invoice.public_id, db=db, user=org["user"])
    assert deleted.released == 1
    assert _state(db, b) == "approved"
    assert db.scalar(select(Invoice).where(Invoice.id == invoice.id)) is None
    _immediate(db)
    # wieder verrechenbar
    again = _draft(db, org, [a, b])
    assert again.total_rappen == 12000 + 7000
    _immediate(db)


def test_cancel_releases_credit_does_not(db):
    org = _org(db, "P8 Storno")
    a, b = _entry(db, org, 60), _entry(db, org, 60)
    charge = _charge(db, org, 100, 2500)
    first = _issue(db, org, _draft(db, org, [a], [charge]))
    assert first.status == "issued"
    _immediate(db)
    invoice_routes.cancel_invoice(first.public_id, invoice_sch.CancelRequest(reason="Falscher Kunde"), db=db, user=org["user"])
    _immediate(db)
    assert _state(db, a) == "approved"
    db.expire_all()
    assert db.get(ProjectCharge, charge.id).billed_at is None
    items = db.scalars(select(BillingItem).where(BillingItem.invoice_id == first.id)).all()
    assert items and all(i.released_at is not None and i.released_reason == "cancelled" for i in items)
    # erneut verrechenbar, Storno-Spur bleibt
    second = _issue(db, org, _draft(db, org, [a, b], [charge]))
    _immediate(db)
    invoice_routes.credit_invoice(second.public_id, invoice_sch.CreditRequest(amount_rappen=second.total_rappen, reason="Kulanz"),
                                  db=db, user=org["user"])
    _immediate(db)
    assert _state(db, a) == _state(db, b) == "billed"
    summary = routes.billing_summary(org["project"].id, db=db, user=org["user"])
    assert summary.minutes_billed == 120 and summary.billed_rappen == 24000 + 2500 and summary.minutes_open == 0


# ── Datenbank-Invarianten ────────────────────────────────────────────────


def test_database_rejects_double_billing_and_inconsistent_lines(db):
    org = _org(db, "P8 Invarianten")
    a, b = _entry(db, org, 60), _entry(db, org, 60)
    invoice = _draft(db, org, [a])
    _immediate(db)
    item = db.scalar(select(BillingItem).where(BillingItem.invoice_id == invoice.id))
    line = _lines(db, invoice)[0]
    params = {"t": item.tenant_id, "i": invoice.id, "p": item.project_id, "k": item.line_key, "e": a.id, "a": item.activity_type_id}
    # zweite aktive Leistung derselben Quelle
    with _db_rejects(db, "uq_billing_item_time_active"):
        db.execute(text("INSERT INTO billing_item (tenant_id, invoice_id, project_id, line_key, source, time_entry_id, activity_type_id, "
                        "minutes, quantity_hundredths, unit_rappen) VALUES (:t, :i, :p, :k, 'time', :e, :a, 60, 100, 12000)"), params)
    # Zeilenbetrag manipuliert
    with _db_rejects(db, "billing_inconsistent"):
        db.execute(text("UPDATE invoice_line SET amount_rappen = amount_rappen + 1 WHERE id = :l"), {"l": line.id})
    # Zeitquelle zurück auf freigegeben, Leistung bleibt aktiv
    with _db_rejects(db, "billing_inconsistent"):
        db.execute(text("UPDATE time_entry SET status = 'approved', billed_at = NULL WHERE id = :e"), {"e": a.id})
    # verrechnet ohne Leistung
    with _db_rejects(db, "billing_inconsistent"):
        db.execute(text("UPDATE time_entry SET status = 'billed', billed_at = now() WHERE id = :e"), {"e": b.id})
    # Entwurf mit Leistungen am Dienst vorbei löschen
    with _db_rejects(db, "billing_items_present"):
        db.execute(text("DELETE FROM invoice WHERE id = :i"), {"i": invoice.id})
    # Snapshot einer Leistung ändern
    with _db_rejects(db, "billing_item_immutable"):
        db.execute(text("UPDATE billing_item SET unit_rappen = 1 WHERE id = :b"), {"b": item.id})
    # Position verrechnet: Inhalt fest
    charge = _charge(db, org, 100, 1000)
    _draft(db, org, [], [charge])
    _immediate(db)
    with _db_rejects(db, "project_charge_billed"):
        db.execute(text("UPDATE project_charge SET unit_rappen = 2 WHERE id = :c"), {"c": charge.id})
    with _db_rejects(db, "project_charge_billed"):
        db.execute(text("DELETE FROM project_charge WHERE id = :c"), {"c": charge.id})
    # ausgestellt: Leistung nicht löschbar
    issued = _issue(db, org, invoice)
    _immediate(db)
    with _db_rejects(db, "billing_item_immutable"):
        db.execute(text("DELETE FROM billing_item WHERE invoice_id = :i"), {"i": issued.id})
    assert svc.check_tenant(db, org["tenant"].id) == 0


def test_charge_amount_and_states(db):
    org = _org(db, "P8 Position")
    charge = _charge(db, org, 2400, 350)  # 24 × 3.50 = 84.00
    assert charge.amount_rappen == 8400
    odd = _charge(db, org, 333, 333)  # 3.33 × 3.33 = 11.0889 → 11.09
    assert odd.amount_rappen == 1109
    _draft(db, org, [], [charge])
    listed = {c.id: c for c in routes.list_charges(org["project"].id, db=db, user=org["user"])}
    assert listed[charge.public_id].state == "draft" and listed[odd.public_id].state == "open"
    with pytest.raises(HTTPException) as exc:
        routes.delete_charge(org["project"].id, charge.public_id, db=db, user=org["user"])
    assert exc.value.detail["code"] == "billing_charge_billed"


# ── Rechte, Mandant, Sicht ───────────────────────────────────────────────


def test_rights_feature_and_foreign_tenant(db):
    org = _org(db, "P8 Rechte A")
    other = _org(db, "P8 Rechte B")
    a = _entry(db, org, 60)
    foreign = _entry(db, other, 60)
    reader = _user(org["tenant"].id, org["lead"].id, {P.PROJECTS_READ.value, P.FINANCES_READ.value})
    with pytest.raises(HTTPException) as exc:
        routes.billing_preview(org["project"].id, _request(db, org, [a]), db=db, user=reader)
    assert exc.value.status_code == 403
    no_feature = _user(org["tenant"].id, org["lead"].id, ALL, FEATURES - {"project_billing"})
    with pytest.raises(HTTPException) as exc:
        routes.billing_summary(org["project"].id, db=db, user=no_feature)
    assert exc.value.status_code == 403
    # fremdes Projekt und fremder Eintrag: 404 wie unbekannt
    with pytest.raises(HTTPException) as exc:
        routes.billing_summary(other["project"].id, db=db, user=org["user"])
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        _preview(db, org, [foreign])
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        routes.billing_summary(uuid.uuid4(), db=db, user=org["user"])
    assert exc.value.status_code == 404


def test_foreign_tenant_charge_and_invoice_ids_give_404(db):
    org = _org(db, "P8 Fremd A")
    other = _org(db, "P8 Fremd B")
    charge = _charge(db, other, 100, 1000)
    invoice = _draft(db, other, [_entry(db, other, 60)])
    _immediate(db)
    payload = sch.ChargeUpdate(kind="material", charge_date=YESTERDAY, description="x", quantity_hundredths=100, unit="piece", unit_rappen=1)
    for call in (
        lambda: routes.update_charge(org["project"].id, charge.public_id, payload, db=db, user=org["user"]),
        lambda: routes.delete_charge(org["project"].id, charge.public_id, db=db, user=org["user"]),
        lambda: routes.invoice_billing(invoice.public_id, db=db, user=org["user"]),
        lambda: routes.remove_billing_line(invoice.public_id, uuid.uuid4(), db=db, user=org["user"]),
        lambda: routes.timesheet_pdf(invoice.public_id, persons=None, db=db, user=org["user"]),
        lambda: routes.set_timesheet_mode(invoice.public_id, sch.TimesheetModeWrite(timesheet_mode=None), db=db, user=org["user"]),
        lambda: invoice_routes.delete_invoice_draft(invoice.public_id, db=db, user=org["user"]),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404
    # Position eines anderen Projekts desselben Mandanten: ebenfalls 404
    second = project_routes.create_project(project_sch.ProjectCreate(title="Zweites", type_id=_type(db, org["tenant"].id).public_id,
                                                                     billing_mode="effort"), db=db, user=org["user"])
    own = _charge(db, org, 100, 1000)
    with pytest.raises(HTTPException) as exc:
        routes.delete_charge(second.id, own.public_id, db=db, user=org["user"])
    assert exc.value.status_code == 404


def test_names_and_texts_of_invoice_services_only_with_right(db):
    """Security-Review P8 H1/M1: «Finanzen ansehen» allein zeigt weder Person noch Text fremder Einträge; die Kasse nur bei
    gewählter Beilage mit Personen und sichtbarem Projekt; Freigebende immer."""
    org = _org(db, "P8 Namen")
    entry = _entry(db, org, 60, worker=True, approve=False, description="Interner Text")
    time_routes.submit_entries(time_sch.BatchRequest(entry_ids=[entry.public_id]), db=db, user=org["worker_user"])
    invoice = _draft(db, org, [entry])
    _immediate(db)
    reader = _user(org["tenant"].id, org["worker"].id, {P.FINANCES_READ.value, P.PROJECTS_READ.value})
    read = routes.invoice_billing(invoice.public_id, db=db, user=reader)
    assert all(e.person_name is None and e.description is None for line in read.lines for e in line.entries)
    _project, visible, names = routes._invoice_view(db, reader, db.get(Invoice, invoice.id))
    assert visible and not names
    kasse = _user(org["tenant"].id, org["worker"].id, {P.FINANCES_READ.value, P.FINANCES_MANAGE.value, P.PROJECTS_READ.value})
    assert routes._invoice_view(db, kasse, db.get(Invoice, invoice.id))[2] is False  # Standard «ohne Personen»
    routes.set_timesheet_mode(invoice.public_id, sch.TimesheetModeWrite(timesheet_mode="full"), db=db, user=org["user"])
    db.expire_all()
    assert routes._invoice_view(db, kasse, db.get(Invoice, invoice.id))[2] is True
    assert routes._invoice_view(db, reader, db.get(Invoice, invoice.id))[2] is False
    lead = routes.invoice_billing(invoice.public_id, db=db, user=org["user"])
    assert lead.lines[0].entries[0].description == "Interner Text"
    from app.documents import timesheet_pdf

    data = timesheet_pdf.build_data(db, db.get(Invoice, invoice.id), show_persons=False, show_texts=False, show_project=False)
    assert "Interner Text" not in str(data) and "Musterstrasse" not in str(data)


def test_details_only_for_approvers_or_read_all(db):
    org = _org(db, "P8 Sicht")
    _entry(db, org, 60, worker=True, approve=False, description="Geheimer Text")
    entry = db.scalar(select(TimeEntry).where(TimeEntry.tenant_id == org["tenant"].id))
    time_routes.submit_entries(time_sch.BatchRequest(entry_ids=[entry.public_id]), db=db, user=org["worker_user"])
    kasse = _user(org["tenant"].id, org["worker"].id + 0, {P.BILLING_MANAGE.value, P.PROJECTS_READ.value, P.FINANCES_READ.value,
                                                           P.PARTNERS_READ.value})
    kasse.user_id = 999999
    found = routes.billing_candidates(org["project"].id, until=None, db=db, user=kasse)
    assert not found.details_visible
    assert all(e.person_name is None and e.description is None for e in found.entries)
    lead = routes.billing_candidates(org["project"].id, until=None, db=db, user=org["user"])
    assert lead.details_visible and lead.entries[0].description == "Geheimer Text"


def test_project_without_partner_or_not_effort(db):
    org = _org(db, "P8 Ohne Kunde")
    a = _entry(db, org, 60)
    project = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    project.billing_mode = "none"
    db.flush()
    with pytest.raises(HTTPException) as exc:
        _preview(db, org, [a])
    assert exc.value.detail["code"] == "billing_project_not_billable"
    project.billing_mode = "effort"
    project.partner_id = None
    db.flush()
    with pytest.raises(HTTPException) as exc:
        _preview(db, org, [a])
    assert exc.value.detail["code"] == "billing_project_without_partner"


# ── Nachkalkulation, Sicht des Assistenten, Stundennachweis ──────────────


def test_summary_matches_assistant_view_and_timesheet(db):
    org = _org(db, "P8 Nachkalkulation")
    project = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    project.budget_minutes = 600
    a, b = _entry(db, org, 60), _entry(db, org, 50, activity="planung")
    _entry(db, org, 40, approve=False)
    _entry(db, org, 30, billable=False)
    _charge(db, org, 100, 4000)
    invoice = _draft(db, org, [a])
    _immediate(db)
    s = routes.billing_summary(org["project"].id, db=db, user=org["user"])
    assert (s.budget_minutes, s.minutes_recorded, s.minutes_waiting, s.minutes_open, s.minutes_in_draft, s.minutes_not_billable) == (
        600, 60 + 50 + 40 + 30, 45, 45, 60, 30)
    assert s.open_time_rappen == 45 * 14000 // 60 == 10500
    assert (s.charges_open, s.charges_open_rappen, s.in_draft_rappen, s.billed_rappen) == (1, 4000, 12000, 0)
    from app.core.tenant_scope import bind_tenant_scope

    bind_tenant_scope(db, org["tenant"].id)
    view = db.execute(text(
        "SELECT minutes_recorded, minutes_waiting, minutes_open, minutes_in_draft, minutes_billed, minutes_not_billable, "
        "open_time_rappen, charges_open, charges_open_rappen, in_draft_rappen, billed_rappen FROM v_assistant_project_billing "
        "WHERE project_id = :p"), {"p": project.id}).first()
    assert view is not None
    assert tuple(view) == (s.minutes_recorded, s.minutes_waiting, s.minutes_open, s.minutes_in_draft, s.minutes_billed,
                           s.minutes_not_billable, s.open_time_rappen, s.charges_open, s.charges_open_rappen, s.in_draft_rappen,
                           s.billed_rappen)
    from app.documents import timesheet_pdf

    data = timesheet_pdf.build_data(db, db.get(Invoice, invoice.id), show_persons=False)
    assert data["total_hours"] == "1.00" and data["groups"][0]["hours"] == "1.00"
    assert all(row["person"] == "" for row in data["groups"][0]["rows"])
    # Mockup «Rechnungs-PDF mit Stundennachweis»: Titel mit Nummer, Kopf Projekt / Kunde / Zeitraum, Gesamt, erfasst/verrechnet
    assert (data["title"], data["subtitle"]) == ("Stundennachweis", "Beilage zur Rechnung · Entwurf") and data["texts"]["total"] == "Gesamt"
    assert [m["label"] for m in data["meta"]] == ["Projekt", "Kunde", "Zeitraum"]
    assert data["rounding_note"].endswith("Erfasst 1 h 0 min, verrechnet 1.00 h.")
    hidden = timesheet_pdf.build_data(db, db.get(Invoice, invoice.id), show_persons=False, show_project=False)
    assert [m["label"] for m in hidden["meta"]] == ["Kunde", "Zeitraum"]
    response = routes.timesheet_pdf(invoice.public_id, persons=None, db=db, user=org["user"])
    assert response.body[:4] == b"%PDF"
    del b


def test_cashbook_book_billing_payment_books_income_on_project(db):
    org = _org(db, "P8 Kassenbuch", method="cashbook")
    a = _entry(db, org, 90)
    issued = _issue(db, org, _draft(db, org, [a]))
    assert issued.total_rappen == 18000
    invoice_routes.add_payment(issued.public_id, invoice_sch.PaymentCreate(
        amount_rappen=18000, paid_on=swiss_today(), finance_account_id=_bank_public(db, org["bank"].id)), db=db, user=org["user"])
    _immediate(db)
    db.expire_all()
    assert db.get(Invoice, issued.id).status == "paid"
    assert _state(db, a) == "billed"
    assert svc.check_tenant(db, org["tenant"].id) == 0


# ── Eigenschaft: Summe Rechnungszeilen = Summe verrechneter Leistungen, nie doppelt ──

from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(minutes=st.lists(st.integers(1, 600), min_size=2, max_size=8), picks=st.lists(st.booleans(), min_size=8, max_size=8),
       planung=st.lists(st.booleans(), min_size=8, max_size=8), action=st.sampled_from(["keep", "remove", "delete", "cancel"]))
def test_property_lines_equal_services_never_double(db, minutes, picks, planung, action):
    nested = db.begin_nested()
    try:
        org = _org(db, f"P8 Eigenschaft {uuid.uuid4().hex[:6]}")
        entries = [_entry(db, org, m, activity="planung" if planung[i] else "montage") for i, m in enumerate(minutes)]
        chosen = [e for i, e in enumerate(entries) if picks[i] and e.rounded_minutes > 0]
        if not chosen:
            return
        invoice = _draft(db, org, chosen)
        _immediate(db)
        lines = _lines(db, invoice)
        # unabhängig: je (Tätigkeit, Satz) Minuten × Satz / 60 mit Fraction, einmal gerundet
        groups: dict[tuple, int] = {}
        for e in chosen:
            groups[(e.activity_type_id, e.rate_rappen)] = groups.get((e.activity_type_id, e.rate_rappen), 0) + e.rounded_minutes
        expected = sum(int((Fraction(m, 60) * rate + Fraction(1, 2)) // 1) for (_a, rate), m in groups.items())
        assert sum(l.amount_rappen for l in lines) == expected
        # zweiter Entwurf mit denselben Leistungen: abgelehnt
        with pytest.raises(HTTPException):
            _preview(db, org, chosen[:1])
        if action == "remove" and len(lines) > 1:
            routes.remove_billing_line(invoice.public_id, lines[0].billing_key, db=db, user=org["user"])
        elif action == "delete":
            invoice_routes.delete_invoice_draft(invoice.public_id, db=db, user=org["user"])
        elif action == "cancel":
            invoice = _issue(db, org, invoice)
            _immediate(db)
            invoice_routes.cancel_invoice(invoice.public_id, invoice_sch.CancelRequest(reason="Test"), db=db, user=org["user"])
        _immediate(db)
        assert svc.check_tenant(db, org["tenant"].id) == 0
        # jede Leistung ist entweder offen oder genau einmal aktiv verrechnet
        db.expire_all()
        for e in entries:
            active = db.scalar(select(func.count()).select_from(BillingItem).where(
                BillingItem.time_entry_id == e.id, BillingItem.released_at.is_(None)))
            assert active in (0, 1)
            assert (_state(db, e) == "billed") == (active == 1)
        s = routes.billing_summary(org["project"].id, db=db, user=org["user"])
        assert s.minutes_open + s.minutes_in_draft + s.minutes_billed == sum(e.rounded_minutes for e in entries)
    finally:
        if nested.is_active:
            nested.rollback()
        db.expire_all()


# ── Nachträge Finanz-Review P8 ───────────────────────────────────────────


def test_vat_rate_change_inside_selection_rejected_and_service_date_set(db):
    """Art. 115 MWSTG: Leistungsdatum = spätestes Datum der Leistungen; ein Satzwechsel zwischen frühester und spätester
    Leistung wird abgelehnt (je Satzperiode verrechnen). Position «ohne MWST» bleibt ohne Steuer."""
    from datetime import date

    from tests.test_invoice_service import _setup  # noqa: F401  (Buch aus _org)
    from tests.test_invoice_vat_service import _save_vat
    from app.schemas.finance_invoice import VatRateWrite

    org = _org(db, "P8 Satzwechsel")
    switch = YESTERDAY
    _save_vat(db, org["book"], org["user"], rates=[
        VatRateWrite(code="normal", label="Normalsatz", rate_bp=770, valid_from=date(2020, 1, 1)).model_dump(),
        VatRateWrite(code="normal", label="Normalsatz", rate_bp=810, valid_from=switch).model_dump(),
    ])
    early = _entry(db, org, 60, work_date=switch - timedelta(days=3))
    late = _entry(db, org, 60)
    with pytest.raises(HTTPException) as exc:
        _preview(db, org, [early, late], vat_code="normal")
    assert exc.value.detail["code"] == "billing_vat_rate_change_in_selection"
    # nur die alte Periode: alter Satz 7.7 % (Leistungsdatum = Arbeitsdatum, nicht heute)
    old = _preview(db, org, [db.get(TimeEntry, early.id)], vat_code="normal")
    assert old.vat_rappen == 924  # 120.00 × 7.7 % = 9.24
    free = _charge(db, org, 100, 10000, vat_code="none")
    mixed = _preview(db, org, [late], [free], vat_code="normal")
    assert [l.vat_code for l in mixed.lines] == ["normal", None]
    assert mixed.vat_rappen == 972  # nur auf 120.00 (8.1 %), nicht auf die Position


def test_charge_with_cancelled_history_cannot_be_deleted_and_timesheet_blocked(db):
    org = _org(db, "P8 Spur")
    entry = _entry(db, org, 60)
    charge = _charge(db, org, 100, 1000)
    issued = _issue(db, org, _draft(db, org, [entry], [charge]))
    _immediate(db)
    invoice_routes.cancel_invoice(issued.public_id, invoice_sch.CancelRequest(reason="Test"), db=db, user=org["user"])
    _immediate(db)
    with pytest.raises(HTTPException) as exc:
        routes.delete_charge(org["project"].id, charge.public_id, db=db, user=org["user"])
    assert exc.value.detail["code"] == "billing_charge_has_history"
    with pytest.raises(HTTPException) as exc:
        routes.timesheet_pdf(issued.public_id, persons=None, db=db, user=org["user"])
    assert exc.value.detail["code"] == "billing_no_timesheet"
