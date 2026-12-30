"""«MWST abgerechnet bis» je Buch (1.19, Migration 2230, Entscheid Nutzer 25.12.2026).

Qualitätsregel Finanzen: jede Zahl von Hand nachgerechnet (Kommentare, ganze Rappen) und gegen die MWST-Auswertung der App
(``invoice_vat_service.vat_report``, ``supplier_invoice_service.input_vat_report``) geprüft. Kernaussage: nach dem Setzen
ändert sich die Auswertung des abgerechneten Zeitraums nie mehr - neue Belege mit Datum ≤ Sperre werden klar abgelehnt
(Dienst, dahinter der Trigger ``hocx_vat_settled_guard``, HX015), Storno und Rückbuchungen landen am ersten Tag danach.
Eigenschaftstest (Hypothesis) über zufällige Folgen von Ausstellen, Gutschrift, Storno, Erfassen, Skonto, Rückbuchung.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance_invoices as routes
from app.core.swiss_date import swiss_today
from app.models.entities import FinanceAccount, FinanceBook, LedgerEntry, LedgerLine
from app.schemas import finance_invoice as sch
from app.services import fiscal_year_service, invoice_service, invoice_vat_service, supplier_invoice_integrity
from app.services import supplier_invoice_service as svc
from tests.bank_setup import income_pid
from tests.test_assistant_supplier_invoices import _book, _invoice, _partner, _principal
from tests.test_claude_access import _payload
from tests.test_claude_access_tool_context import _run

pytestmark = pytest.mark.serial

TODAY = swiss_today()
LOCK = TODAY - timedelta(days=10)  # «MWST abgerechnet bis» der Tests (Vergangenheit)
EARLY = LOCK - timedelta(days=20)  # Datum der Belege vor dem Setzen der Sperre
RATES = [sch.VatRateWrite(code="normal", label="Normalsatz", rate_bp=810, valid_from=date(2024, 1, 1)),
         sch.VatRateWrite(code="reduced", label="Reduziert", rate_bp=260, valid_from=date(2024, 1, 1))]
_RUN = [0]


def _name(prefix: str) -> str:
    _RUN[0] += 1
    return f"MWST-Sperre {prefix} {_RUN[0]}"


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _settings(admin, settled, *, send=True):
    vat = {"enabled": True, "vat_number": "CHE-116.281.710 MWST", "rounding_rappen": 1, "rates": RATES}
    if send:
        vat["settled_until"] = settled
    return sch.InvoiceSettingsWrite(qr_iban="CH4431999123000889012", vat=sch.VatSettingsWrite(**vat))


def _settle(db, admin, settled):
    return routes.put_invoice_settings(_settings(admin, settled), book=None, db=db, user=admin)


def _customer(db, book, admin, lines, *, issue_date):
    """Kundenrechnung mit Positionen [(Netto in Rappen, Satz-Code|None)], ausgestellt am ``issue_date``."""
    inv = invoice_service.create_draft(
        db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Pia Muster", "postal_code": "9400", "town": "Rorschach", "country": "CH"},
        currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": f"P{i}", "quantity": 1, "unit_rappen": amount, "vat_code": code,
                      "income_account_id": income_pid(db, book.id, "member_fees")} for i, (amount, code) in enumerate(lines)],
    )
    return invoice_service.issue_invoice(db, inv, actor_user_id=admin.user_id, issue_date=issue_date)


def _report(db, book, start, end) -> dict:
    """Ausgangs- und Vorsteuer laut Auswertung der App im Zeitraum (Rappen je Satz)."""
    book = db.get(FinanceBook, book.id)
    out = {r.rate_bp: (r.net_rappen, r.vat_rappen) for r in invoice_vat_service.vat_report(db, book, start, end).rows}
    inp = {rate: v["captured"] - v["reduced"] for rate, v in svc.input_vat_report(db, book, start, end).items()}
    return {"out": out, "in": inp}


@contextmanager
def _rejected(code: str, error=invoice_service.InvoiceError):
    with pytest.raises(error) as exc:
        yield
    assert exc.value.code == code


# --- Einstellung: setzen, Audit, Lockerung nur mit frischer Bestätigung ----------------------------------------------


def test_settings_set_audit_and_lowering_needs_fresh_confirmation(db):
    tenant, _bank, book, admin = _book(db, _name("Einstellung"))
    read = _settle(db, admin, LOCK)
    assert read.vat.settled_until == LOCK and db.get(FinanceBook, book.id).vat_settled_until == LOCK
    # Ohne das Feld (ältere Clients): unverändert
    routes.put_invoice_settings(_settings(admin, None, send=False), book=None, db=db, user=admin)
    assert db.get(FinanceBook, book.id).vat_settled_until == LOCK
    # Später setzen: ohne frische Bestätigung erlaubt (verschärft nur)
    stale = replace(admin, auth_time=datetime.now(UTC) - timedelta(hours=2))
    routes.put_invoice_settings(_settings(stale, LOCK + timedelta(days=1)), book=None, db=db, user=stale)
    assert db.get(FinanceBook, book.id).vat_settled_until == LOCK + timedelta(days=1)
    # Früher setzen oder aufheben lockert: 403 step_up_required, nichts geändert
    for lowered in (LOCK, None):
        with pytest.raises(HTTPException) as exc:
            routes.put_invoice_settings(_settings(stale, lowered), book=None, db=db, user=stale)
        assert exc.value.status_code == 403 and exc.value.detail["code"] == "step_up_required"
        db.expire_all()
        assert db.get(FinanceBook, book.id).vat_settled_until == LOCK + timedelta(days=1)
    # Mit frischer Anmeldung: aufheben geht
    routes.put_invoice_settings(_settings(admin, None), book=None, db=db, user=admin)
    assert db.get(FinanceBook, book.id).vat_settled_until is None
    rows = db.execute(text(
        "SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'finance_invoice.vat_settled_changed' ORDER BY id"
    ), {"t": tenant.id}).scalars().all()
    assert [(r["before"], r["after"], r["lowered"]) for r in rows] == [
        (None, LOCK.isoformat(), False),
        (LOCK.isoformat(), (LOCK + timedelta(days=1)).isoformat(), False),
        ((LOCK + timedelta(days=1)).isoformat(), None, True),
    ]
    # Zukunft abgelehnt (Route rollt zurück - deshalb zuletzt)
    with pytest.raises(HTTPException) as exc:
        _settle(db, admin, TODAY + timedelta(days=1))
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "vat_settled_future"


def test_settings_only_for_books_with_vat(db):
    _tenant, _bank, book, admin = _book(db, _name("Ohne MWST"), vat=False)
    with pytest.raises(HTTPException) as exc:
        routes.put_invoice_settings(
            sch.InvoiceSettingsWrite(qr_iban="CH4431999123000889012", vat=sch.VatSettingsWrite(enabled=False, settled_until=LOCK)),
            book=None, db=db, user=admin,
        )
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "vat_settled_requires_vat"


# --- Handbeispiele Kundenrechnungen ------------------------------------------------------------------------------------


def test_customer_hand_example_rejects_and_shifts(db):
    """Netto 200.00 zum Normalsatz 8.1 % = 16.20 MWST, Total 216.20, ausgestellt EARLY (vor der Sperre). Dann Sperre LOCK.
    * Ausstellen mit Rechnungsdatum LOCK: abgelehnt; LOCK+1: geht (Netto 100.00, MWST 8.10).
    * Gutschrift 10.81 (= 10.00 + 0.81) mit Datum LOCK: abgelehnt; LOCK+1: geht.
    * Storno der EARLY-Rechnung mit Stornodatum EARLY+1 (in der Sperre): Stornodatum und Gegenbuchung LOCK+1.
    Auswertung EARLY..LOCK bleibt 200.00 / 16.20; LOCK+1..heute: 100.00 − 10.00 − 200.00 = −110.00, 8.10 − 0.81 − 16.20 = −8.91."""
    _tenant, _bank, book, admin = _book(db, _name("Kunden"))
    early = _customer(db, book, admin, [(20_000, "normal")], issue_date=EARLY)
    assert int(early.total_rappen) == 21_620
    _settle(db, admin, LOCK)
    before = _report(db, book, EARLY, LOCK)
    assert before["out"] == {810: (20_000, 1_620)}
    with _rejected("vat_period_settled"):
        _customer(db, book, admin, [(10_000, "normal")], issue_date=LOCK)
    late = _customer(db, book, admin, [(10_000, "normal")], issue_date=LOCK + timedelta(days=1))
    assert int(late.total_rappen) == 10_810
    with _rejected("vat_period_settled"):
        invoice_service.credit_invoice(db, late, actor_user_id=admin.user_id, amount_rappen=1_081, reason="Rabatt", credit_date=LOCK)
    invoice_service.credit_invoice(db, late, actor_user_id=admin.user_id, amount_rappen=1_081, reason="Rabatt",
                                   credit_date=LOCK + timedelta(days=1))
    cancelled = invoice_service.cancel_invoice(db, early, actor_user_id=admin.user_id, reason="doppelt", cancel_date=EARLY + timedelta(days=1))
    assert cancelled.cancelled_on == LOCK + timedelta(days=1)
    assert db.get(LedgerEntry, cancelled.cancel_entry_id).entry_date == LOCK + timedelta(days=1)
    _immediate(db)
    assert _report(db, book, EARLY, LOCK) == before  # abgerechneter Zeitraum unverändert
    after = _report(db, book, LOCK + timedelta(days=1), TODAY)["out"]
    assert after == {810: (10_000 - 1_000 - 20_000, 810 - 81 - 1_620)} == {810: (-11_000, -891)}
    assert invoice_vat_service.check_tenant(db, book.tenant_id) == 0  # MWST-Prüflauf


def test_db_guard_is_the_backstop(db):
    """Umgeht jemand die Dienste (rohes SQL), lehnt die Datenbank ab (HX015) - für alle Belegarten; ein Datum nach der
    Sperre geht durch. Entwürfe und Zahlungen sind frei."""
    tenant, bank, book, admin = _book(db, _name("Trigger"))
    firm = _partner(db, tenant.id, name="Seilerei Sperrhof AG")
    draft = invoice_service.create_draft(
        db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Pia Muster", "postal_code": "9400", "town": "Rorschach", "country": "CH"},
        currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": "P", "quantity": 1, "unit_rappen": 5_000, "income_account_id": income_pid(db, book.id, "member_fees")}],
    )
    early = _customer(db, book, admin, [(5_000, None)], issue_date=EARLY)
    sup_draft = _invoice(db, book, admin, firm, [(5_000, None)], ref="T-1", inv_date=EARLY, due=TODAY + timedelta(days=30), capture=False)
    sup = _invoice(db, book, admin, firm, [(10_810, "normal")], ref="T-2", inv_date=EARLY, due=TODAY + timedelta(days=30))
    _settle(db, admin, LOCK)
    credit = invoice_service.credit_invoice(db, early, actor_user_id=admin.user_id, amount_rappen=200, reason="r",
                                            credit_date=LOCK + timedelta(days=1))
    db.flush()
    conn = db.connection()
    ids = {"t": tenant.id, "draft": draft.id, "early": early.id, "sdraft": sup_draft.id, "sup": sup.id, "d": LOCK,
           "ok": LOCK + timedelta(days=1), "credit": credit.id}
    cases = [
        "UPDATE invoice SET status = 'issued', issue_date = :d WHERE id = :draft",
        "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) VALUES (:t, :early, 100, :d, 'credit')",
        "UPDATE invoice SET status = 'cancelled', cancelled_on = :d, cancel_reason = 'x' WHERE id = :early",
        "UPDATE supplier_invoice SET status = 'open', invoice_date = :d WHERE id = :sdraft",
        "INSERT INTO supplier_invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, kind, source) "
        "VALUES (:t, :sup, 100, :d, 'discount', 'manual')",
        "UPDATE supplier_invoice SET status = 'cancelled', cancelled_on = :d, cancel_reason = 'x' WHERE id = :sup",
        # Gutschrift nachträglich in die Sperre verschieben
        "UPDATE invoice_payment SET paid_on = :d WHERE id = :credit",
    ]
    for sql in cases:
        conn.execute(text("SAVEPOINT guard"))
        with pytest.raises(DBAPIError, match="vat_period_settled") as exc:
            conn.execute(text(sql), ids)
            pytest.fail(f"nicht abgelehnt: {sql}")
        conn.execute(text("ROLLBACK TO SAVEPOINT guard"))
        assert "vat_period_settled" in str(exc.value), sql
    # MWST-Datum einer erfassten Lieferantenrechnung ist unveränderlich (2260, HX006)
    conn.execute(text("SAVEPOINT guard"))
    with pytest.raises(DBAPIError, match="supplier_invoice_immutable"):
        conn.execute(text("UPDATE supplier_invoice SET vat_date = vat_date + 1 WHERE id = :sup"), ids)
    conn.execute(text("ROLLBACK TO SAVEPOINT guard"))
    # Gegenprobe: am Tag nach der Sperre nimmt der Trigger die Gutschrift an (sonstige Prüfungen unverändert)
    conn.execute(text("SAVEPOINT guard"))
    conn.execute(text("INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) "
                      "VALUES (:t, :early, 100, :ok, 'credit')"), ids)
    conn.execute(text("ROLLBACK TO SAVEPOINT guard"))
    # Zahlungen sind keine MWST-Belege: auch in der Sperre erlaubt (Trigger)
    conn.execute(text("SAVEPOINT guard"))
    conn.execute(text("INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) "
                      "VALUES (:t, :early, 100, :d, 'manual')"), ids)
    conn.execute(text("ROLLBACK TO SAVEPOINT guard"))


# --- Handbeispiele Lieferantenrechnungen ------------------------------------------------------------------------------


def test_supplier_hand_example_shifts_vat_date(db):
    """Lieferantenrechnung brutto 108.10 zum Normalsatz: Vorsteuer 108.10 × 8.1/108.1 = 8.10, erfasst EARLY, Skonto 2.16
    (Vorsteuer-Anteil 2.16 × 8.1/108.1 = 0.1619 → 0.16) am EARLY, zweite Rechnung 54.05 (Vorsteuer 4.05). Dann Sperre LOCK.
    Auswertung EARLY..LOCK = 8.10 − 0.16 + 4.05 = 11.99 und bleibt so (Entscheid 26.12.2026, MWST-Datum):
    * Verspätete Rechnung 50.00 brutto (Vorsteuer 5000 × 81/1081 = 374.65 → 3.75) mit Rechnungsdatum LOCK wird erfasst;
      Rechnungsdatum bleibt LOCK, MWST-Datum und Buchung LOCK+1; Vorsteuer 3.75 zählt am LOCK+1.
    * Skonto 1.00 mit Datum LOCK: am LOCK+1 gebucht. Vorsteuer-Minderung kumuliert über alle Minderungen der Rechnung:
      (2.16 + 1.00) × 8.1/108.1 = 0.2368 → 0.24, davon schon 0.16 → diese Minderung 0.08.
    * Sperre bis heute: Rückbuchung des ersten Skontos und Storno der zweiten Rechnung am Tag nach heute; ein Skonto mit
      Datum heute lässt sich erst morgen buchen (abgelehnt)."""
    tenant, bank, book, admin = _book(db, _name("Lieferant"))
    firm = _partner(db, tenant.id, name="Holzbau Sperrwald AG")
    sup = _invoice(db, book, admin, firm, [(10_810, "normal")], ref="L-1", inv_date=EARLY, due=TODAY + timedelta(days=30))
    assert sup.vat_date == EARLY and not svc.vat_shifted(sup)
    discount = svc.add_reduction(db, sup, kind="discount", actor_user_id=admin.user_id, amount_rappen=216, on=EARLY)
    second = _invoice(db, book, admin, firm, [(5_405, "normal")], ref="L-2", inv_date=EARLY, due=TODAY + timedelta(days=30))
    _settle(db, admin, LOCK)
    before = _report(db, book, EARLY, LOCK)
    assert before["in"] == {810: 810 - 16 + 405} == {810: 1_199}
    late = _invoice(db, book, admin, firm, [(5_000, "normal")], ref="L-3", inv_date=LOCK, due=TODAY + timedelta(days=30))
    after = LOCK + timedelta(days=1)
    assert late.invoice_date == LOCK and late.vat_date == after and svc.vat_shifted(late) and int(late.vat_rappen) == 375
    assert db.get(LedgerEntry, late.ledger_entry_id).entry_date == after
    small = svc.add_reduction(db, sup, kind="discount", actor_user_id=admin.user_id, amount_rappen=100, on=LOCK)
    assert small.paid_on == after
    _immediate(db)
    assert _report(db, book, EARLY, LOCK) == before
    assert _report(db, book, after, after)["in"] == {810: 375 - 8}
    _settle(db, admin, TODAY)
    reversal = svc.reverse_payment(db, discount, actor_user_id=admin.user_id, today=TODAY, note="x")
    assert reversal.paid_on == TODAY + timedelta(days=1)
    gone = svc.cancel(db, second, actor_user_id=admin.user_id, reason="doppelt", today=TODAY)
    assert gone.cancelled_on == TODAY + timedelta(days=1)
    with _rejected("vat_period_settled", svc.SupplierInvoiceError):
        svc.add_reduction(db, late, kind="discount", actor_user_id=admin.user_id, amount_rappen=100, on=TODAY)
    _immediate(db)
    assert _report(db, book, EARLY, LOCK) == before
    # Tag danach: Skonto 2.16 zurück - kumuliert bleiben 1.00 gemindert (Vorsteuer 100 × 81/1081 = 7.49 → 0.07), also
    # 0.24 − 0.07 = +0.17 zurück; Storno −4.05 → +17 − 405 = −3.88
    assert _report(db, book, TODAY + timedelta(days=1), TODAY + timedelta(days=1))["in"] == {810: 17 - 405} == {810: -388}
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def test_reduction_and_cancel_never_before_vat_date_after_lowering(db):
    """Prüf-Agent M1: Rechnung mit Rechnungsdatum LOCK → MWST-Datum LOCK+1; danach Sperre aufgehoben. Ein Skonto mit Datum
    LOCK (zwischen Rechnungs- und MWST-Datum) und ein Storno einer zweiten verschobenen Rechnung landen nie vor deren
    MWST-Datum (sonst Minderung vor der Vorsteuer)."""
    tenant, _bank, book, admin = _book(db, _name("Lockerung"))
    firm = _partner(db, tenant.id, name="Gerberei Rückfeld AG")
    _settle(db, admin, LOCK)
    a = _invoice(db, book, admin, firm, [(10_810, "normal")], ref="M-1", inv_date=LOCK, due=TODAY + timedelta(days=30))
    b = _invoice(db, book, admin, firm, [(5_405, "normal")], ref="M-2", inv_date=LOCK, due=TODAY + timedelta(days=30))
    after = LOCK + timedelta(days=1)
    assert a.vat_date == after == b.vat_date
    _settle(db, admin, None)  # aufheben (frische Anmeldung)
    row = svc.add_reduction(db, a, kind="discount", actor_user_id=admin.user_id, amount_rappen=216, on=LOCK)
    assert row.paid_on == after
    gone = svc.cancel(db, b, actor_user_id=admin.user_id, reason="x", today=LOCK)
    assert gone.cancelled_on == after
    _immediate(db)
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def test_raw_capture_without_vat_date_takes_invoice_date(db):
    """Erfassen ausserhalb des Dienstes (rohes SQL, z. B. ältere Wege): der Trigger setzt MWST-Datum = Rechnungsdatum;
    liegt das in der Sperre, lehnt er ab (HX015)."""
    tenant, _bank, book, admin = _book(db, _name("Roh"))
    firm = _partner(db, tenant.id, name="Rohweg AG")
    ok_draft = _invoice(db, book, admin, firm, [(5_000, None)], ref="R-1", inv_date=EARLY, due=TODAY + timedelta(days=30),
                        capture=False)
    locked_draft = _invoice(db, book, admin, firm, [(5_000, None)], ref="R-2", inv_date=LOCK, due=TODAY + timedelta(days=30),
                            capture=False)
    _settle(db, admin, LOCK - timedelta(days=1))  # EARLY gesperrt, LOCK offen
    conn = db.connection()
    conn.execute(text("SAVEPOINT raw"))
    with pytest.raises(DBAPIError, match="vat_period_settled"):
        conn.execute(text("UPDATE supplier_invoice SET status = 'open', number = 'LRX1', captured_at = now() WHERE id = :i"),
                     {"i": ok_draft.id})
    conn.execute(text("ROLLBACK TO SAVEPOINT raw"))
    conn.execute(text("UPDATE supplier_invoice SET status = 'open', number = 'LRX2', captured_at = now() WHERE id = :i"),
                 {"i": locked_draft.id})
    assert conn.execute(text("SELECT vat_date FROM supplier_invoice WHERE id = :i"), {"i": locked_draft.id}).scalar() == LOCK


def test_supplier_closed_year_invoice_is_captured_with_vat_date(db):
    """Abgeschlossenes Vorjahr (ohne MWST-Sperre): Rechnung 80.00 ohne MWST vom 20.12. des Vorjahres wird erfasst (früher
    abgelehnt), Aufwand 80.00 und Kreditoren −80.00 am ersten Tag des laufenden Jahres; Rechnungsdatum bleibt."""
    from app.models.entities import FiscalYear

    tenant, bank, book, admin = _book(db, _name("Vorjahr"))
    firm = _partner(db, tenant.id, name="Malerei Altjahr AG")
    prior = date(TODAY.year - 1, 12, 20)
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=TODAY, since=prior, today=TODAY)
    for year in db.scalars(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= prior)
                           .order_by(FiscalYear.start_date)):
        fiscal_year_service.close_year(db, book.tenant_id, book.id, year.public_id, actor_user_id=admin.user_id, today=TODAY)
    until = fiscal_year_service.closed_until(db, book.id)
    inv = _invoice(db, book, admin, firm, [(8_000, None)], ref="V-1", inv_date=prior, due=TODAY + timedelta(days=30))
    assert inv.invoice_date == prior and inv.vat_date == until + timedelta(days=1)
    assert db.get(LedgerEntry, inv.ledger_entry_id).entry_date == until + timedelta(days=1)
    _immediate(db)
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def test_supplier_payment_reversal_not_shifted(db):
    """Zahlungen und ihre Rückbuchung ändern die Vorsteuer nicht: Rückbuchung einer Zahlung bleibt am Tag der Ausführung."""
    tenant, bank, book, admin = _book(db, _name("Zahlung"))
    firm = _partner(db, tenant.id, name="Papeterie Sperrbach AG")
    sup = _invoice(db, book, admin, firm, [(5_000, None)], ref="Z-1", inv_date=EARLY, due=TODAY + timedelta(days=30))
    pay, _ = svc.add_payment(db, sup, actor_user_id=admin.user_id, amount_rappen=2_000, paid_on=TODAY,
                             finance_account=db.get(FinanceAccount, bank.id))
    _settle(db, admin, TODAY)
    reversal = svc.reverse_payment(db, pay, actor_user_id=admin.user_id, today=TODAY, note="x")
    assert reversal.paid_on == TODAY


def test_bank_discount_date_and_dues_run_check(db):
    """Bank-Skonto (Prüf-Agent): Valuta in der Sperre → erster Tag danach; Sperre bis heute → noch nicht buchbar (Zeile
    bleibt Vorschlag). Beitragslauf mit Rechnungsdatum in der Sperre: einmal klar abgelehnt."""
    from types import SimpleNamespace

    from app.services import bank_statement_service, dues_service

    tenant, _bank, book, admin = _book(db, _name("Bank"))
    firm = _partner(db, tenant.id, name="Druckerei Sperrtal AG")
    sup = _invoice(db, book, admin, firm, [(10_810, "normal")], ref="B-1", inv_date=EARLY, due=TODAY + timedelta(days=30))
    line = SimpleNamespace(value_date=LOCK, booking_date=None)
    assert bank_statement_service._discount_date(db, line, sup) == LOCK  # ohne Sperre: Valuta
    _settle(db, admin, LOCK)
    assert bank_statement_service._discount_date(db, line, sup) == LOCK + timedelta(days=1)
    assert bank_statement_service._discount_date(db, SimpleNamespace(value_date=TODAY, booking_date=None), sup) == TODAY
    with pytest.raises(dues_service.DuesError) as exc:
        dues_service._require_vat_open(db, book.id, LOCK)
    assert exc.value.code == "vat_period_settled"
    dues_service._require_vat_open(db, book.id, LOCK + timedelta(days=1))
    _settle(db, admin, TODAY)
    assert bank_statement_service._discount_date(db, SimpleNamespace(value_date=TODAY, booking_date=None), sup) is None


# --- Kassenbuch: Ausgabe mit Vorsteuer in abgerechneter Periode (Produktentscheid 30.12.2026) -----------------------


def _cashbook_scenario(db, prefix, lines):
    tenant, bank, book, admin = _book(db, _name(prefix), method="cashbook")
    firm = _partner(db, tenant.id, name=f"Kassenbuch {prefix} AG")
    sup = _invoice(db, book, admin, firm, lines, ref=f"K-{_RUN[0]}", inv_date=EARLY, due=TODAY + timedelta(days=30))
    _settle(db, admin, LOCK)
    return tenant, bank, book, admin, sup


def _counts(db, sup):
    from app.models.entities import FinanceTransaction
    from app.models.supplier_invoice_entities import SupplierInvoicePayment

    payments = db.scalar(select(func.count()).select_from(SupplierInvoicePayment).where(SupplierInvoicePayment.invoice_id == sup.id))
    txs = db.scalar(select(func.count()).select_from(FinanceTransaction).where(FinanceTransaction.book_id == sup.book_id))
    return payments, txs


def test_cashbook_payment_with_input_vat_in_settled_period_is_rejected(db):
    """Kassenbuch, Rechnung brutto 108.10 zum Normalsatz: Vorsteuer 108.10 × 8.1/108.1 = 8.10. Zahlung mit Datum in der
    abgerechneten Periode (≤ LOCK) bucht Vorsteuer -> abgelehnt mit ``cashbook_vat_period_settled`` und Sperrdatum, nichts
    geschrieben. Am Tag nach der Sperre geht sie durch; gebucht werden Aufwand 100.00 und Vorsteuer 8.10 (von Hand)."""
    tenant, bank, book, admin, sup = _cashbook_scenario(db, "Vorsteuer", [(10_810, "normal")])
    account = db.get(FinanceAccount, bank.id)
    before = _counts(db, sup)
    with _rejected("cashbook_vat_period_settled", svc.SupplierInvoiceError):
        svc.add_payment(db, sup, actor_user_id=admin.user_id, amount_rappen=10_810, paid_on=LOCK, finance_account=account)
    assert _counts(db, sup) == before
    try:
        svc.add_payment(db, sup, actor_user_id=admin.user_id, amount_rappen=5_000, paid_on=EARLY, finance_account=account)
    except svc.SupplierInvoiceError as exc:
        assert exc.code == "cashbook_vat_period_settled"
        assert exc.params == {"date": LOCK.isoformat(), "next": (LOCK + timedelta(days=1)).isoformat()}
    else:
        raise AssertionError("Zahlung in der abgerechneten Periode wurde gebucht")
    after = LOCK + timedelta(days=1)
    payment, tx_ids = svc.add_payment(db, sup, actor_user_id=admin.user_id, amount_rappen=10_810, paid_on=after, finance_account=account)
    assert payment.paid_on == after and len(tx_ids) == 2
    parts, vat = svc.booked_split(db, sup)
    assert (sum(parts), vat) == (10_810 - 810, 810)
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def test_cashbook_payment_without_input_vat_and_double_entry_stay_allowed(db):
    """Ohne Vorsteuer (Position ohne Satz) bucht die Zahlung keine MWST und bleibt in der Sperre erlaubt; doppelte
    Buchhaltung bucht bei der Zahlung nie Vorsteuer (die zählt am MWST-Datum der Erfassung)."""
    tenant, bank, book, admin, sup = _cashbook_scenario(db, "OhneSatz", [(5_000, None)])
    payment, _tx = svc.add_payment(db, sup, actor_user_id=admin.user_id, amount_rappen=5_000, paid_on=LOCK,
                                   finance_account=db.get(FinanceAccount, bank.id))
    assert payment.paid_on == LOCK and svc.booked_split(db, sup)[1] == 0
    tenant2, bank2, book2, admin2 = _book(db, _name("Doppelt"))
    firm = _partner(db, tenant2.id, name="Doppelt Sperre AG")
    double = _invoice(db, book2, admin2, firm, [(10_810, "normal")], ref="D-1", inv_date=EARLY, due=TODAY + timedelta(days=30))
    _settle(db, admin2, LOCK)
    paid, _tx = svc.add_payment(db, double, actor_user_id=admin2.user_id, amount_rappen=10_810, paid_on=LOCK,
                                finance_account=db.get(FinanceAccount, bank2.id))
    assert paid.paid_on == LOCK


def test_cashbook_vat_lock_on_all_payment_paths(db):
    """Alle Wege, über die eine Kassenbuch-Zahlung entsteht: Route «Zahlung erfassen» (422 mit Code und Sperrdatum),
    Kontoauszug (Code ``supplier_cashbook_vat_period_settled`` samt Sperrdatum). Storno/Minderung verschieben weiterhin
    auf den Tag nach der Sperre (eigene Tests oben)."""
    from types import SimpleNamespace

    from app.api.routes import finance_supplier_invoices as sup_routes
    from app.schemas import supplier_invoice as sup_sch
    from app.services import bank_statement_service

    tenant, bank, book, admin, sup = _cashbook_scenario(db, "Wege", [(10_810, "normal")])
    account = db.get(FinanceAccount, bank.id)
    line = SimpleNamespace(amount_rappen=-10_810, currency="CHF", book_id=book.id, finance_account_id=account.id,
                           value_date=LOCK, booking_date=LOCK)
    with pytest.raises(bank_statement_service.BankStatementError) as bank_exc:
        bank_statement_service._book_supplier_payment(db, line, sup, auto=False, actor_user_id=admin.user_id)
    assert bank_exc.value.code == "supplier_cashbook_vat_period_settled"
    assert bank_exc.value.params["date"] == LOCK.isoformat()
    assert int(sup.paid_rappen) == 0
    # Route zuletzt: sie rollt bei einem Fehler die Sitzung zurück
    with pytest.raises(HTTPException) as exc:
        sup_routes.add_supplier_payment(sup.public_id, sup_sch.SupplierInvoicePaymentWrite(
            amount_rappen=10_810, paid_on=LOCK, finance_account_id=account.public_id), db=db, user=admin)
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "cashbook_vat_period_settled"
    assert exc.value.detail["params"]["next"] == (LOCK + timedelta(days=1)).isoformat()


def test_cashbook_vat_predicate_for_auto_match_and_reversal_shift(db):
    """Auto-Abgleich prüft vorab (Zeile bleibt Vorschlag statt Import-Abbruch); die Rückbuchung einer Kassenbuch-Zahlung
    mit Vorsteuer bucht am ersten offenen Tag nach der Sperre, bei Sperre bis heute erst ab morgen."""
    tenant, bank, book, admin, sup = _cashbook_scenario(db, "Praedikat", [(10_810, "normal")])
    account = db.get(FinanceAccount, bank.id)
    assert svc.cashbook_vat_blocked(db, sup, amount_rappen=10_810, on=LOCK) == LOCK
    assert svc.cashbook_vat_blocked(db, sup, amount_rappen=10_810, on=LOCK + timedelta(days=1)) is None
    payment, _tx = svc.add_payment(db, sup, actor_user_id=admin.user_id, amount_rappen=10_810, paid_on=LOCK + timedelta(days=1),
                                   finance_account=account)
    _settle(db, admin, LOCK + timedelta(days=2))
    reversal = svc.reverse_payment(db, payment, actor_user_id=admin.user_id, today=TODAY, note="x")
    assert reversal.paid_on == (TODAY if TODAY > LOCK + timedelta(days=2) else LOCK + timedelta(days=3))
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    second = _invoice(db, book, admin, _partner(db, tenant.id, name="Praedikat Zwei AG"), [(10_810, "normal")], ref="K-P2",
                      inv_date=EARLY, due=TODAY + timedelta(days=30))
    paid, _tx = svc.add_payment(db, second, actor_user_id=admin.user_id, amount_rappen=10_810, paid_on=TODAY, finance_account=account)
    _settle(db, admin, TODAY)
    with _rejected("vat_period_settled", svc.SupplierInvoiceError):
        svc.reverse_payment(db, paid, actor_user_id=admin.user_id, today=TODAY, note="x")


def test_vat_report_shows_input_vat_and_hides_it_without_partners(db):
    """MWST-Auswertung (1.19 Design Nr. 126): Vorsteuer im Zeitraum = 108.10 × 8.1/108.1 = 8.10 + 54.05 × 8.1/108.1 = 4.05
    = 12.15 (von Hand); ohne Feature Geschäftspartner kein Wert (keine Lieferantenrechnungen)."""
    tenant, bank, book, admin = _book(db, _name("Auswertung"))
    firm = _partner(db, tenant.id, name="Auswertung Vorsteuer AG")
    _invoice(db, book, admin, firm, [(10_810, "normal")], ref="A-1", inv_date=EARLY, due=TODAY + timedelta(days=30))
    _invoice(db, book, admin, firm, [(5_405, "normal")], ref="A-2", inv_date=EARLY, due=TODAY + timedelta(days=30))
    read = routes.get_vat_report(date_from=EARLY - timedelta(days=1), date_to=EARLY + timedelta(days=1), book=None, db=db, user=admin)
    assert read.input_vat_rappen == 810 + 405 == 1_215
    without = replace(admin, current_tenant_features=frozenset(admin.current_tenant_features - {"business_partners"}),
                      current_tenant_read_only_features=frozenset())
    assert routes.get_vat_report(date_from=EARLY, date_to=EARLY, book=None, db=db, user=without).input_vat_rappen is None


# --- Eröffnung (Regel aus PR #697) mit MWST-Sperre ---------------------------------------------------------------------


def test_opening_respects_vat_lock(db):
    """Kassenbuch-Rechnung netto 100.00 + 8.10 vom EARLY, MWST abgerechnet bis LOCK, dann Umstellung: Eröffnung am
    Umstelltag (heute), Steuer 8.10 im offenen Zeitraum; vor der Sperre steht im Steuerkonto nichts."""
    from tests.test_finance_open_items import _switch

    _tenant, _bank, book, admin = _book(db, _name("Eröffnung"), method="cashbook")
    inv = _customer(db, book, admin, [(10_000, "normal")], issue_date=EARLY)
    _settle(db, admin, LOCK)
    assert fiscal_year_service.locked_until(db, book.id) == LOCK
    assert fiscal_year_service.opening_date(db, book.tenant_id, book.id, EARLY, TODAY) == TODAY
    assert fiscal_year_service.opening_date(db, book.tenant_id, book.id, LOCK + timedelta(days=1), TODAY) == LOCK + timedelta(days=1)
    _switch(db, admin)
    db.refresh(inv)
    entry = db.get(LedgerEntry, inv.ledger_entry_id)
    assert entry.entry_date == TODAY
    vat_account = db.get(FinanceBook, book.id).vat_account_id
    lines = {int(l.ledger_account_id): int(l.credit_rappen) - int(l.debit_rappen)
             for l in db.scalars(select(LedgerLine).where(LedgerLine.entry_id == entry.id))}
    assert lines[vat_account] == 810


# --- Eigenschaftstest: der abgerechnete Zeitraum ändert sich nie mehr ------------------------------------------------


_OPS = st.lists(st.tuples(st.sampled_from(["issue", "credit", "cancel", "capture", "discount", "reverse", "sup_cancel"]),
                          st.integers(-25, 9)), min_size=1, max_size=6)


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(_OPS, st.integers(0, 15))
def test_property_settled_period_is_frozen(db, ops, lock_back):
    """Zufällige Belege mit Datum relativ zur Sperre (−25..+9 Tage): Datum ≤ Sperre → neuer Beleg abgelehnt
    (``vat_period_settled``), Storno/Rückbuchung → nie ≤ Sperre. Nach jedem Schritt ist die Auswertung des Zeitraums bis zur
    Sperre gleich wie beim Setzen, und jede MWST-Zahl danach stimmt mit dem Prüflauf überein."""
    lock = TODAY - timedelta(days=lock_back)
    tenant, bank, book, admin = _book(db, _name("Zufall"))
    firm = _partner(db, tenant.id, name="Zufall Sperre AG")
    start = lock - timedelta(days=40)
    customers = [_customer(db, book, admin, [(12_340, "normal"), (5_000, "reduced")], issue_date=start + timedelta(days=5))]
    suppliers = [_invoice(db, book, admin, firm, [(10_810, "normal")], ref=f"P-{_RUN[0]}-0", inv_date=start + timedelta(days=5),
                          due=TODAY + timedelta(days=30))]
    reductions: list = []
    _settle(db, admin, lock)
    frozen = _report(db, book, start, lock)
    for index, (op, offset) in enumerate(ops):
        on = min(lock + timedelta(days=offset), TODAY)
        db.execute(text("SAVEPOINT op"))
        try:
            if op == "issue":
                customers.append(_customer(db, book, admin, [(4_990, "normal")], issue_date=on))
            elif op == "credit" and customers[-1].status in ("issued", "partially_paid"):
                invoice_service.credit_invoice(db, customers[-1], actor_user_id=admin.user_id, amount_rappen=500, reason="r",
                                               credit_date=max(on, customers[-1].issue_date))
            elif op == "cancel" and customers[0].status == "issued" and int(customers[0].paid_rappen) == 0:
                done = invoice_service.cancel_invoice(db, customers[0], actor_user_id=admin.user_id, reason="x", cancel_date=on)
                assert done.cancelled_on == (on if on > lock else lock + timedelta(days=1))  # nur verschoben, wenn gesperrt
            elif op == "capture":
                captured = _invoice(db, book, admin, firm, [(5_405, "normal")], ref=f"P-{_RUN[0]}-{index + 1}", inv_date=on,
                                    due=TODAY + timedelta(days=30))
                # MWST-Datum: Rechnungsdatum, ausser gesperrt -> Tag nach der Sperre (Rechnungsdatum bleibt)
                assert captured.invoice_date == on and captured.vat_date == (on if on > lock else lock + timedelta(days=1))
                suppliers.append(captured)
            elif op == "discount" and suppliers[-1].status in ("open", "partially_paid") and on >= suppliers[-1].invoice_date:
                row = svc.add_reduction(db, suppliers[-1], kind="discount", actor_user_id=admin.user_id, amount_rappen=50, on=on)
                assert row.paid_on == (on if on > lock else lock + timedelta(days=1))
                reductions.append(row)
            elif op == "reverse" and reductions:
                row = svc.reverse_payment(db, reductions.pop(), actor_user_id=admin.user_id, today=TODAY, note="x")
                assert row.paid_on == (TODAY if TODAY > lock else lock + timedelta(days=1))
            elif op == "sup_cancel" and suppliers[0].status == "open" and int(suppliers[0].paid_rappen) == 0:
                done = svc.cancel(db, suppliers[0], actor_user_id=admin.user_id, reason="x", today=TODAY)
                assert done.cancelled_on == (TODAY if TODAY > lock else lock + timedelta(days=1))
            else:
                db.execute(text("RELEASE SAVEPOINT op"))
                continue
            assert on > lock or op in ("cancel", "reverse", "sup_cancel", "credit", "capture", "discount"), \
                f"{op} am {on} trotz Sperre {lock} gebucht"
            _immediate(db)
            db.execute(text("RELEASE SAVEPOINT op"))
        except (invoice_service.InvoiceError, svc.SupplierInvoiceError) as exc:
            db.execute(text("ROLLBACK TO SAVEPOINT op"))
            db.expire_all()
            if exc.code == "vat_period_settled":
                # Kunden: Datum in der Sperre; Lieferanten-Minderung nur, wenn der Tag nach der Sperre noch Zukunft ist
                assert (op in ("issue", "credit") and (on <= lock or max(on, customers[-1].issue_date) <= lock)) \
                    or (op == "discount" and lock >= TODAY), f"{op} am {on}: unerwartet abgelehnt (Sperre {lock})"
            elif exc.code not in ("discount_invalid", "date_before_invoice", "not_cancellable", "credit_too_large",
                                  "amount_exceeds_open", "discount_not_rest"):
                raise
        assert _report(db, book, start, lock) == frozen
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    # Erhaltung: über den ganzen Zeitraum zählt jede erfasste Vorsteuer genau einmal (nichts geht durch das Verschieben
    # verloren): erfasst − gemindert − storniert, unabhängig aus den Rohdaten der Rechnungen und Minderungen
    from app.models.supplier_invoice_entities import SupplierInvoice, SupplierInvoicePayment

    raw = 0
    for inv in db.scalars(select(SupplierInvoice).where(SupplierInvoice.book_id == book.id, SupplierInvoice.status != "draft")):
        raw += int(inv.vat_rappen) - (int(inv.vat_rappen) if inv.status == "cancelled" else 0)
        if inv.status != "draft":
            assert inv.vat_date is not None and inv.vat_date >= inv.invoice_date and (inv.vat_date > lock or inv.vat_date == inv.invoice_date)
    for row in db.scalars(select(SupplierInvoicePayment).join(SupplierInvoice, SupplierInvoice.id == SupplierInvoicePayment.invoice_id)
                          .where(SupplierInvoice.book_id == book.id, SupplierInvoicePayment.kind != "payment")):
        raw -= sum(int(g["vat_rappen"]) for g in (row.vat_breakdown or []) if g.get("rate_bp") is not None)
    total = _report(db, book, start - timedelta(days=60), TODAY + timedelta(days=2))["in"]
    assert sum(total.values()) == raw


# --- Assistent ------------------------------------------------------------------------------------------------------


def test_assistant_finance_vat_shows_settled_date(db):
    """Werkzeug finance_vat: «abgerechnet_bis» je Buch, auch ohne Umsatz im gefragten Monat; ohne Sperre fehlt es."""
    tenant, _bank, book, admin = _book(db, _name("Assistent"))
    principal = _principal(db, tenant, admin)
    month = TODAY.strftime("%Y-%m")
    payload = _payload(_run(db, principal, "finance_vat", {"month_from": month, "month_to": month}))
    assert all("abgerechnet_bis" not in entry for entry in payload["buecher"])
    _settle(db, admin, LOCK)
    payload = _payload(_run(db, principal, "finance_vat", {"month_from": month, "month_to": month}))
    assert [entry.get("abgerechnet_bis") for entry in payload["buecher"]] == [LOCK.isoformat()]


def test_assistant_supplier_vat_date_and_input_vat(db):
    """Assistent (2260): finance_supplier_invoices nennt mwst_datum nur bei Verschiebung; die Vorsteuer in finance_vat zählt
    nach MWST-Datum wie der Bericht der App (Rechnung 108.10 mit Rechnungsdatum LOCK → Vorsteuer 8.10 am LOCK+1)."""
    tenant, _bank, book, admin = _book(db, _name("KI MWST-Datum"))
    firm = _partner(db, tenant.id, name="Seilerei Spätfeld AG")
    normal = _invoice(db, book, admin, firm, [(5_000, None)], ref="K-1", inv_date=EARLY, due=TODAY + timedelta(days=30))
    _settle(db, admin, LOCK)
    late = _invoice(db, book, admin, firm, [(10_810, "normal")], ref="K-2", inv_date=LOCK, due=TODAY + timedelta(days=30))
    after = LOCK + timedelta(days=1)
    principal = _principal(db, tenant, admin)
    rows = {r["kennung"]: r for r in _payload(_run(db, principal, "finance_supplier_invoices", {"filter": "all"}))["rechnungen"]}
    assert rows[str(late.public_id)]["rechnungsdatum"] == LOCK.isoformat()
    assert rows[str(late.public_id)]["mwst_datum"] == after.isoformat()
    assert rows[str(normal.public_id)]["mwst_datum"] is None
    month = after.strftime("%Y-%m")
    first = after.replace(day=1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    vat = _payload(_run(db, principal, "finance_vat", {"month_from": month, "month_to": month}))
    report = svc.input_vat_report(db, db.get(FinanceBook, book.id), first, last)
    expected = sum(v["captured"] - v["reduced"] for v in report.values())
    assert expected == 810  # nur die verschobene Rechnung (die andere ist ohne MWST)
    entry = next(e for e in vat["buecher"] if "vorsteuer" in e)
    assert re.search(r"(?<![0-9])8\.10(?![0-9])", principal.unmask(entry["vorsteuer"]))
