"""Ertragskonto je Tätigkeit und Nachkalkulation nach Aufbewahrungs-Löschung (1.19 Reste, Entscheide E9/E13 vom
28.12.2026) - Qualitätsregel Finanzen.

* Ertragskonto: Auswahlregeln (nur Ertrags-/Durchlaufkonto des Mandanten, keine Gruppe/Archiv/Rundung/Mahngebühren,
  Datenbank-Guard HX006), Recht (Leserecht Finanzen), Wirkung in der Verrechnung von Hand nachgerechnet
  (Rechnungszeilen und Journal je Konto), Konto eines anderen Buchs = Konto der Verrechnung, archiviertes Konto im
  selben Buch lehnt ab, Vorschau veraltet bei Kontowechsel.
* E13: nach dem Löschen ausgestellter Rechnungen durch die Aufbewahrung bleibt «verrechnet» in Franken sichtbar
  (aus ``billing_item``), Rechnung «nicht mehr vorhanden»; App, Sicht des Assistenten und unabhängige Nachrechnung
  (``Fraction``) stimmen auf den Rappen; der Prüflauf bleibt ohne Abweichung.
* Hypothesis: zufällige Minuten, Sätze, Konten - Summe je Konto = Fraction-Nachrechnung, nach Löschung unverändert.

Nur erfundene Testdaten. Läuft in der äusseren Testtransaktion (conftest.db).
"""
from __future__ import annotations

import uuid
from fractions import Fraction

import pytest
from fastapi import HTTPException
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import select, text

from app.api.routes import project_billing as routes
from app.api.routes import time_tracking as time_routes
from app.core.permissions import P
from app.models.billing_entities import BillingItem
from app.models.entities import Invoice, InvoiceLine, LedgerAccount
from app.models.time_entities import ActivityType
from app.schemas import project_billing as sch
from app.schemas import time_tracking as time_sch
from app.services import finance_book_service, invoice_service, invoice_vat_service, ledger_service, project_billing_service as svc
from tests.test_invoice_service import _income_pid, _ledger_balance
from tests.test_project_billing import ALL, _charge, _draft, _entry, _immediate, _issue, _org, _preview, _request, _user

pytestmark = pytest.mark.serial


def _set_account(db, org, activity: str, key: str | None, *, user=None):
    activity_id = org[activity].id
    current = db.scalar(select(ActivityType).where(ActivityType.public_id == activity_id))
    account = _income_pid(db, org["book"].id, key) if key else None
    return time_routes.update_activity(activity_id, time_sch.ActivityUpdate(income_account_id=account, lock_version=current.lock_version),
                                       db=db, user=user or org["user"])


def _account_id(db, book_id: int, key: str) -> int:
    return db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key))


def _retention_delete(db, invoice: Invoice) -> None:
    """Wie ``finance_retention_service.delete_fiscal_year_data``: mandantenscharfe Freigabe der Unveränderlichkeit,
    dann die Rechnung löschen (Kaskade Zeilen/Zahlungen; ``billing_item.invoice_id`` fällt auf NULL)."""
    db.execute(text("SELECT set_config('app.finance_retention_tenant', CAST(:t AS text), true)"), {"t": invoice.tenant_id})
    db.execute(text("DELETE FROM invoice WHERE id = :i"), {"i": invoice.id})
    db.flush()
    _immediate(db)
    db.expire_all()


def _view(db, project_id: int):
    """Sicht des Assistenten - gebunden an den Mandanten des Projekts (``hocx_rls_tenant()``), danach zurück."""
    from app.core.tenant_scope import bind_tenant_scope

    tenant_id = db.scalar(text("SELECT tenant_id FROM project WHERE id = :p"), {"p": project_id})
    bind_tenant_scope(db, tenant_id)
    try:
        row = db.execute(text("SELECT billed_rappen, billed_retained_rappen FROM v_assistant_project_billing WHERE project_id = :p"),
                         {"p": project_id}).first()
    finally:
        bind_tenant_scope(db, None)
    assert row is not None
    return row


def _project_id(db, org) -> int:
    from app.models.project_entities import Project

    return db.scalar(select(Project.id).where(Project.public_id == org["project"].id))


# ── Ertragskonto: Auswahl und Rechte ─────────────────────────────────────


def test_activity_account_rules_and_rights(db):
    org = _org(db, "Konto Regeln")
    saved = _set_account(db, org, "montage", "donations")
    donations = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == org["book"].id, LedgerAccount.template_key == "donations"))
    assert saved.income_account is not None and saved.income_account.number == donations.number
    listed = {row.id: row for row in time_routes.list_activities(include_archived=False, db=db, user=org["user"])}
    assert listed[org["montage"].id].income_account.id == _income_pid(db, org["book"].id, "donations")
    assert listed[org["planung"].id].income_account is None  # Vorgabe: Konto der Verrechnung
    # Gruppe, Mahngebühren-/Rundungskonto und Aufwandkonto sind keine Ertragskonten für Zeilen
    for key in ("group_income", "group_expense"):
        with pytest.raises(HTTPException) as bad:
            _set_account(db, org, "montage", key)
        assert bad.value.status_code == 422 and bad.value.detail["code"] == "time_income_account_invalid", key
    # Fremdes Konto: dieselbe 404 wie unbekannt
    other = _org(db, "Konto Fremd")
    current = db.scalar(select(ActivityType).where(ActivityType.public_id == org["montage"].id))
    for foreign in (_income_pid(db, other["book"].id, "donations"), uuid.uuid4()):
        with pytest.raises(HTTPException) as missing:
            time_routes.update_activity(org["montage"].id, time_sch.ActivityUpdate(income_account_id=foreign, lock_version=current.lock_version),
                                        db=db, user=org["user"])
        assert missing.value.status_code == 404
    # Ohne Leserecht Finanzen: kein Konto wählen (Satz/Name ändern bleibt möglich)
    no_finance = _user(org["tenant"].id, org["lead"].id, ALL - {P.FINANCES_READ.value, P.FINANCES_MANAGE.value})
    with pytest.raises(HTTPException) as denied:
        _set_account(db, org, "planung", "donations", user=no_finance)
    assert denied.value.status_code == 403
    # Zurück auf die Vorgabe
    assert _set_account(db, org, "montage", None).income_account is None


def test_database_guard_rejects_invalid_account(db):
    org = _org(db, "Konto Guard")
    activity = db.scalar(select(ActivityType).where(ActivityType.public_id == org["montage"].id))
    for key in ("group_income", "group_expense"):
        db.execute(text("SAVEPOINT acc_guard"))
        with pytest.raises(Exception) as exc:
            db.execute(text("UPDATE activity_type SET income_account_id = :a WHERE id = :i"),
                       {"a": _account_id(db, org["book"].id, key), "i": activity.id})
        db.execute(text("ROLLBACK TO SAVEPOINT acc_guard"))
        assert "activity_income_account_invalid" in str(exc.value), key
    other = _org(db, "Konto Guard Fremd")
    db.execute(text("SAVEPOINT acc_guard"))
    with pytest.raises(Exception) as exc:
        db.execute(text("UPDATE activity_type SET income_account_id = :a WHERE id = :i"),
                   {"a": _account_id(db, other["book"].id, "donations"), "i": activity.id})
    db.execute(text("ROLLBACK TO SAVEPOINT acc_guard"))
    assert "fk_activity_type_income_account" in str(exc.value) or "activity_income_account_invalid" in str(exc.value)


# ── Ertragskonto: Wirkung, von Hand nachgerechnet ────────────────────────


def test_lines_and_journal_book_to_activity_account_by_hand(db):
    """Montage 120.00/h auf «Spenden», Planung 140.00/h ohne eigenes Konto, Position 2 × 15.00:
    Montage 53 Min. → 1.00 h (kaufmännisch auf die Viertelstunde) → 120.00 auf Spenden; Planung 20 Min. → 0.25 h → 35.00 und Position 30.00 auf das
    Konto der Verrechnung «Mitgliederbeiträge». Journal: Spenden Haben 120.00, Mitgliederbeiträge Haben 65.00."""
    org = _org(db, "Konto Hand")
    _set_account(db, org, "montage", "donations")
    a = _entry(db, org, 53)
    b = _entry(db, org, 20, activity="planung")
    c = _charge(db, org, 200, 1500)
    preview = _preview(db, org, [a, b], [c])
    by_text = {line.description: line for line in preview.lines}
    assert by_text["Montage"].income_account_id == _income_pid(db, org["book"].id, "donations")
    assert by_text["Montage"].income_account_source == "activity"
    assert by_text["Planung"].income_account_source == "billing"
    assert by_text["Befestigungsmaterial"].income_account_source == "billing"
    assert [(l.description, l.amount_rappen) for l in preview.lines] == [("Montage", 12000), ("Planung", 3500), ("Befestigungsmaterial", 3000)]
    invoice = _draft(db, org, [a, b], [c])
    accounts = {line.description: line.income_account_id for line in db.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == invoice.id))}
    assert accounts == {"Montage": _account_id(db, org["book"].id, "donations"), "Planung": _account_id(db, org["book"].id, "member_fees"),
                        "Befestigungsmaterial": _account_id(db, org["book"].id, "member_fees")}
    before_donations = _ledger_balance(db, org["book"].id, "donations")
    before_fees = _ledger_balance(db, org["book"].id, "member_fees")
    issued = _issue(db, org, invoice)
    assert issued.total_rappen == 18500
    # Ertrag im Haben: Saldo (Soll - Haben) sinkt um den Zeilenbetrag
    assert before_donations - _ledger_balance(db, org["book"].id, "donations") == 12000
    assert before_fees - _ledger_balance(db, org["book"].id, "member_fees") == 6500
    assert svc.check_tenant(db, org["tenant"].id) == 0


def test_preview_stale_when_activity_account_changes(db):
    org = _org(db, "Konto Veraltet")
    a = _entry(db, org, 60)
    preview = _preview(db, org, [a])
    _set_account(db, org, "montage", "donations")
    payload = sch.DraftCreate(**_request(db, org, [a]).model_dump(), preview_hash=preview.preview_hash)
    with pytest.raises(HTTPException) as stale:
        routes.billing_create_draft(org["project"].id, payload, db=db, user=org["user"])
    assert stale.value.status_code == 409


def test_account_of_other_book_uses_billing_account(db):
    org = _org(db, "Konto Zweites Buch")
    second = finance_book_service.create_book(db, org["tenant"].id, name="Lagerkasse", method="cashbook", chart=None, currency="CHF",
                                              actor_user_id=None)
    ledger_service.ensure_chart(db, second.id)
    other_account = _income_pid(db, second.id, "donations")
    current = db.scalar(select(ActivityType).where(ActivityType.public_id == org["montage"].id))
    time_routes.update_activity(org["montage"].id, time_sch.ActivityUpdate(income_account_id=other_account, lock_version=current.lock_version),
                                db=db, user=org["user"])
    a = _entry(db, org, 60)
    preview = _preview(db, org, [a])  # Verrechnung im Standard-Buch
    (line,) = preview.lines
    assert line.income_account_source == "billing" and line.income_account_id == _income_pid(db, org["book"].id, "member_fees")
    assert line.amount_rappen == 12000


def test_archived_activity_account_in_same_book_is_rejected_not_replaced(db):
    org = _org(db, "Konto Archiviert")
    _set_account(db, org, "montage", "donations")
    db.execute(text("UPDATE ledger_account SET is_archived = true WHERE id = :a"), {"a": _account_id(db, org["book"].id, "donations")})
    db.flush()
    a = _entry(db, org, 60)
    with pytest.raises(HTTPException) as rejected:
        _preview(db, org, [a])
    assert rejected.value.status_code in (409, 422) and "income_account" in str(rejected.value.detail)


# ── E13: Nachkalkulation nach Aufbewahrungs-Löschung ─────────────────────


def test_summary_keeps_billed_amount_after_retention_delete_by_hand(db):
    """Montage 53 Min. → 1.00 h × 120.00 = 120.00; Planung 40 Min. → 0.75 h × 140.00 = 105.00; Position
    3 × 12.35 = 37.05. Verrechnet 262.05 - nach dem Löschen der Rechnung unverändert, ganz «aus gelöschten
    Rechnungen»; die Stunden (1.75 h) bleiben verrechnet."""
    org = _org(db, "E13 Hand")
    a = _entry(db, org, 53)
    b = _entry(db, org, 40, activity="planung")
    c = _charge(db, org, 300, 1235)
    issued = _issue(db, org, _draft(db, org, [a, b], [c]))
    from app.models.project_entities import Project

    project_row = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    before = svc.summary(db, project_row)
    assert (before.billed_rappen, before.billed_retained_rappen, before.retained_lines) == (26205, 0, 0)
    assert before.minutes_billed == 105
    issued_id = issued.id
    _retention_delete(db, issued)
    assert db.scalar(select(Invoice.id).where(Invoice.id == issued_id)) is None
    items = list(db.scalars(select(BillingItem).where(BillingItem.tenant_id == org["tenant"].id)))
    assert items and all(item.invoice_id is None and item.released_at is None for item in items)
    after = svc.summary(db, project_row)
    assert (after.billed_rappen, after.billed_retained_rappen, after.retained_lines) == (26205, 26205, 3)
    assert after.minutes_billed == 105 and after.minutes_open == 0
    assert [i.id for i in after.invoices] == []  # Rechnung «nicht mehr vorhanden»
    # Sicht des Assistenten rechnet gleich
    assert tuple(_view(db, project_row.id)) == (26205, 26205)
    # Route: Felder für die Oberfläche
    read = routes.billing_summary(org["project"].id, db=db, user=org["user"])
    assert (read.billed_rappen, read.billed_retained_rappen, read.retained_lines) == (26205, 26205, 3)
    # Leistungen bleiben verrechnet, ohne Rechnungsnummer; der Prüflauf findet keine Abweichung
    candidates = svc.candidates(db, org["user"], project_row, None)
    assert {row.reason for row in candidates.entries} == {"billed"}
    assert all(state.invoice_number is None for state in candidates.states.values())
    assert svc.check_tenant(db, org["tenant"].id) == 0


def test_retained_mixed_with_existing_and_cancelled_invoices(db):
    """Eine Rechnung gelöscht (Montage 60 Min. = 120.00), eine bleibt (Planung 30 Min. = 70.00), eine storniert
    und gelöscht (zählt nicht): verrechnet 190.00, davon 120.00 aus gelöschten Rechnungen."""
    from app.api.routes import finance_invoices as invoice_routes
    from app.models.project_entities import Project
    from app.schemas import finance_invoice as invoice_sch

    org = _org(db, "E13 Gemischt")
    deleted = _issue(db, org, _draft(db, org, [_entry(db, org, 60)]))
    kept = _issue(db, org, _draft(db, org, [_entry(db, org, 30, activity="planung")]))
    cancelled = _issue(db, org, _draft(db, org, [_entry(db, org, 45)]))
    invoice_routes.cancel_invoice(cancelled.public_id, invoice_sch.CancelRequest(reason="Doppelt"), db=db, user=org["user"])
    _immediate(db)
    for invoice in (deleted, db.get(Invoice, cancelled.id)):
        _retention_delete(db, invoice)
    project_row = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    result = svc.summary(db, project_row)
    assert (result.billed_rappen, result.billed_retained_rappen, result.retained_lines) == (19000, 12000, 1)
    assert [i.id for i in result.invoices] == [kept.id]
    assert tuple(_view(db, project_row.id)) == (19000, 12000)
    assert svc.check_tenant(db, org["tenant"].id) == 0


def test_retained_amount_formula_matches_fraction():
    lines = [(uuid.uuid4(), "time", 175, 14000), (uuid.uuid4(), "charge", 333, 1235), (uuid.uuid4(), "time", 25, 9950)]
    expected = sum(int((Fraction(q, 100) * unit + Fraction(1, 2)) // 1) for _k, _s, q, unit in lines)
    assert svc.retained_amount_rappen(lines) == expected


# ── Eigenschaft: Konten und Beträge, vor und nach der Löschung ───────────


@settings(max_examples=10, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(montage=st.lists(st.integers(8, 480), min_size=1, max_size=4), planung=st.lists(st.integers(8, 480), max_size=4),
       montage_rate=st.integers(100, 50000), planung_rate=st.integers(100, 50000),
       montage_account=st.sampled_from([None, "donations", "member_fees"]), planung_account=st.sampled_from([None, "donations"]))
def test_property_account_totals_and_retention(db, montage, planung, montage_rate, planung_rate, montage_account, planung_account):
    from app.models.project_entities import Project

    org = _org(db, f"P8 Konto {uuid.uuid4().hex[:6]}")
    for name, rate, key in (("montage", montage_rate, montage_account), ("planung", planung_rate, planung_account)):
        current = db.scalar(select(ActivityType).where(ActivityType.public_id == org[name].id))
        time_routes.update_activity(org[name].id, time_sch.ActivityUpdate(
            rate_rappen=rate, income_account_id=_income_pid(db, org["book"].id, key) if key else None, lock_version=current.lock_version),
            db=db, user=org["user"])
    entries = [_entry(db, org, m) for m in montage] + [_entry(db, org, m, activity="planung") for m in planung]
    db.expire_all()
    entries = [db.get(type(e), e.id) for e in entries]
    issued = _issue(db, org, _draft(db, org, entries))
    # Unabhängige Nachrechnung: je Tätigkeit Summe gerundete Minuten × Satz / 60, kaufmännisch (Fraction)
    rates = {"montage": montage_rate, "planung": planung_rate}
    accounts = {"montage": montage_account or "member_fees", "planung": planung_account or "member_fees"}
    expected_by_account: dict[str, int] = {}
    total = 0
    for name in ("montage", "planung"):
        activity_id = db.scalar(select(ActivityType.id).where(ActivityType.public_id == org[name].id))
        minutes = sum(int(e.rounded_minutes) for e in entries if e.activity_type_id == activity_id)
        if not minutes:
            continue
        amount = int((Fraction(minutes * rates[name], 60) + Fraction(1, 2)) // 1)
        expected_by_account[accounts[name]] = expected_by_account.get(accounts[name], 0) + amount
        total += amount
    actual: dict[str, int] = {}
    keys = {row.id: row.template_key for row in db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == org["book"].id))}
    for line in db.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == issued.id)):
        actual[keys[line.income_account_id]] = actual.get(keys[line.income_account_id], 0) + int(line.amount_rappen)
    assert actual == expected_by_account
    project_row = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    assert svc.summary(db, project_row).billed_rappen == total
    _retention_delete(db, issued)
    after = svc.summary(db, project_row)
    assert (after.billed_rappen, after.billed_retained_rappen) == (total, total)
    assert tuple(_view(db, project_row.id)) == (total, total)
    assert svc.check_tenant(db, org["tenant"].id) == 0


# ── Nachträge der Finanz-Prüfung ─────────────────────────────────────────


@pytest.mark.parametrize("case", ["expense", "archived", "rounding", "fees"])
def test_invalid_account_kinds_rejected_by_service_and_database(db, case):
    """Kein Aufwandkonto, kein archiviertes Konto, nicht «Rundungsdifferenzen»/«Mahngebühren» (Dienst 422, Datenbank HX006)."""
    from app.models.entities import FinanceBook

    org = _org(db, f"Konto Fall {case}")
    book = db.get(FinanceBook, org["book"].id)
    if case == "expense":
        account = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.kind == "expense",
                                                        LedgerAccount.is_group.is_(False)).order_by(LedgerAccount.id))
    elif case == "archived":
        account = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == "donations"))
        account.is_archived = True
        db.flush()
    elif case == "rounding":
        account = invoice_vat_service.ensure_rounding_account(db, book)
    else:
        account = invoice_service.ensure_fee_account(db, book)
    current = db.scalar(select(ActivityType).where(ActivityType.public_id == org["montage"].id))
    with pytest.raises(HTTPException) as bad:
        time_routes.update_activity(org["montage"].id, time_sch.ActivityUpdate(income_account_id=account.public_id, lock_version=current.lock_version),
                                    db=db, user=org["user"])
    assert bad.value.status_code == 422 and bad.value.detail["code"] == "time_income_account_invalid"
    db.execute(text("SAVEPOINT acc_case"))
    with pytest.raises(Exception) as exc:
        db.execute(text("UPDATE activity_type SET income_account_id = :a WHERE id = :i"), {"a": account.id, "i": current.id})
    db.execute(text("ROLLBACK TO SAVEPOINT acc_case"))
    assert "activity_income_account_invalid" in str(exc.value)


def test_archived_account_does_not_block_editing_the_activity(db):
    org = _org(db, "Konto Archiv Bearbeiten")
    saved = _set_account(db, org, "montage", "donations")
    db.execute(text("UPDATE ledger_account SET is_archived = true WHERE id = :a"), {"a": _account_id(db, org["book"].id, "donations")})
    db.flush()
    updated = time_routes.update_activity(org["montage"].id, time_sch.ActivityUpdate(
        name="Montage neu", income_account_id=saved.income_account.id, lock_version=saved.lock_version), db=db, user=org["user"])
    assert updated.name == "Montage neu" and updated.income_account.id == saved.income_account.id


def test_account_details_only_with_finance_read(db):
    org = _org(db, "Konto Sicht")
    _set_account(db, org, "montage", "donations")
    manage_only = _user(org["tenant"].id, org["lead"].id, ALL - {P.FINANCES_READ.value, P.FINANCES_MANAGE.value})
    rows = {row.id: row for row in time_routes.list_activities(include_archived=False, db=db, user=manage_only)}
    assert rows[org["montage"].id].income_account is None and rows[org["montage"].id].has_income_account is True
    assert rows[org["planung"].id].has_income_account is False


def test_retained_lines_round_each_line_on_its_own_six_minutes(db):
    """6-Minuten-Einheit, Satz 123.45/h: je Rechnung 6 Min. = 0.10 h → 12.345 → 12.35 (je Zeile kaufmännisch).
    Zwei Rechnungen gelöscht: 24.70 (gemeinsam gerundet wären es 24.69)."""
    from app.models.project_entities import Project

    org = _org(db, "E13 Sechs", unit=6)
    current = db.scalar(select(ActivityType).where(ActivityType.public_id == org["montage"].id))
    time_routes.update_activity(org["montage"].id, time_sch.ActivityUpdate(rate_rappen=12345, lock_version=current.lock_version), db=db, user=org["user"])
    first = _issue(db, org, _draft(db, org, [_entry(db, org, 6)]))
    second = _issue(db, org, _draft(db, org, [_entry(db, org, 6)]))
    assert first.total_rappen == 1235 or first.net_rappen == 1235
    project_row = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    assert svc.summary(db, project_row).billed_rappen == 2470
    _retention_delete(db, first)
    _retention_delete(db, db.get(Invoice, second.id))
    result = svc.summary(db, project_row)
    assert (result.billed_rappen, result.billed_retained_rappen, result.retained_lines) == (2470, 2470, 2)
    assert tuple(_view(db, project_row.id)) == (2470, 2470)


def test_credited_then_deleted_invoice_stays_billed(db):
    """Gutschrift gibt nichts frei: nach dem Löschen zählt der Betrag weiter als verrechnet (aus der Verrechnung)."""
    from app.api.routes import finance_invoices as invoice_routes
    from app.models.project_entities import Project
    from app.schemas import finance_invoice as invoice_sch

    org = _org(db, "E13 Gutschrift")
    issued = _issue(db, org, _draft(db, org, [_entry(db, org, 60)]))
    invoice_routes.credit_invoice(issued.public_id, invoice_sch.CreditRequest(amount_rappen=12000, reason="Kulanz"), db=db, user=org["user"])
    _immediate(db)
    _retention_delete(db, db.get(Invoice, issued.id))
    project_row = db.scalar(select(Project).where(Project.public_id == org["project"].id))
    result = svc.summary(db, project_row)
    assert (result.billed_rappen, result.billed_retained_rappen) == (12000, 12000)


def test_assistant_shows_retained_amount_masked(db):
    import re

    from tests.test_assistant_projects import _ok, _principal
    from tests.test_claude_access import _payload
    from tests.factories import make_current_user
    from tests.test_project_billing import FEATURES

    org = _org(db, "E13 Assistent")
    issued = _issue(db, org, _draft(db, org, [_entry(db, org, 60)]))
    _retention_delete(db, issued)
    user = make_current_user(org["tenant"].id, user_id=org["lead"].id, features=FEATURES,
                             permissions=frozenset({P.PROJECTS_READ.value, P.FINANCES_READ.value}))
    user.mfa_verified = True
    principal = _principal(db, user, areas=frozenset({"projects", "finance"}))
    result = _ok(db, principal, "project_billing", {"project_id": str(org["project"].id)})
    assert "120.00" not in result.text and "12000" not in result.text
    amounts = _payload(result)["betraege"]
    for field in ("verrechnet", "davon_aus_geloeschten_rechnungen"):
        assert re.fullmatch(r"\[Betrag \d+\]", amounts[field]), field
        assert principal.unmask(amounts[field]).replace("’", "'").endswith("120.00"), field
    assert "Aufbewahrungsfrist" in amounts["hinweis_geloescht"]


def test_clone_drops_and_import_maps_activity_account(db):
    from app.models import Tenant
    from app.services import tenant_clone_service as clone
    from app.services.tenant_import_service import TenantImportService

    org = _org(db, "Konto Klon")
    _set_account(db, org, "montage", "donations")
    new_tenant = Tenant(name="Konto Klon Ziel")
    db.add(new_tenant)
    db.flush()
    token = clone._PROJECT_MAP.set({})
    try:
        clone.TenantCloneService()._clone_time(db, org["tenant"].id, new_tenant.id, participant_map=None)
    finally:
        clone._PROJECT_MAP.reset(token)
    cloned = db.scalar(select(ActivityType).where(ActivityType.tenant_id == new_tenant.id, ActivityType.name == "Montage"))
    assert cloned is not None and cloned.income_account_id is None  # Kontenplan wird nicht geklont
    # Import: Konto des Archivs → Konto dieses Imports (Kontenplan-Zuordnung); ohne Gegenstück leer mit Warnung
    target = _org(db, "Konto Import Ziel")
    activity = db.scalar(select(ActivityType).where(ActivityType.public_id == target["planung"].id))
    importer = TenantImportService.__new__(TenantImportService)
    importer.db = db
    importer.warnings = []
    old_donations = _account_id(db, org["book"].id, "donations")
    importer._ledger_category_map = {old_donations: _account_id(db, target["book"].id, "donations")}
    importer._activity_account_rows = [(activity.id, old_donations), (activity.id, 987654321)]
    importer._import_activity_accounts()
    db.expire_all()
    assert db.get(ActivityType, activity.id).income_account_id == _account_id(db, target["book"].id, "donations")
    assert any("Ertragskonto nicht übernommen" in warning for warning in importer.warnings)
