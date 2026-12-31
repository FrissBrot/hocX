"""Zahlungserinnerungen (F6): Stufenlogik, keine Gebühr, Unterdrückung nach frischer Zahlung bzw.
offenem Kontoauszugsposten, suggest vs. auto. Keine Erinnerung vor 06:00 Ortszeit."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models.entities import BankStatementImport, BankStatementLine, InvoiceDelivery, InvoicePayment, InvoiceReminder
from app.services import invoice_reminder_service as rem
from app.services.invoice_reminder_service import TZ
from tests.bank_setup import make_open_invoice, setup_book

pytestmark = pytest.mark.serial


def _at(hour: int = 8) -> datetime:
    return datetime.now(TZ).replace(hour=hour, minute=0, second=0, microsecond=0)


def _reminders(db, invoice_id: int):
    return list(db.scalars(select(InvoiceReminder).where(InvoiceReminder.invoice_id == invoice_id).order_by(InvoiceReminder.level)))


def test_stage_one_after_first_threshold(db):
    tenant, bank, book, admin = setup_book(db, "Rem A")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)  # > 10
    rem.scan(db, now=_at())
    rs = _reminders(db, inv.id)
    assert len(rs) == 1 and rs[0].level == 1 and rs[0].status == "proposed" and rs[0].mode == "manual"


def test_no_reminder_before_threshold(db):
    tenant, bank, book, admin = setup_book(db, "Rem B")
    inv = make_open_invoice(db, book, admin, overdue_days=3)  # < 10
    rem.scan(db, now=_at())
    assert _reminders(db, inv.id) == []


def test_stage_two_after_second_threshold(db):
    tenant, bank, book, admin = setup_book(db, "Rem C")
    inv = make_open_invoice(db, book, admin, overdue_days=35)  # > 30
    rem.scan(db, now=_at())            # legt Stufe 1 an
    assert [r.level for r in _reminders(db, inv.id)] == [1]
    # Stufe 1 als versendet markieren (Frist abgelaufen, 1.19 M-a), dann erneut -> Stufe 2.
    first = _reminders(db, inv.id)[0]
    first.status, first.due_on = "sent", _at().date() - timedelta(days=1)
    db.flush()
    rem.scan(db, now=_at())
    assert [r.level for r in _reminders(db, inv.id)] == [1, 2]


def test_second_stage_disabled_with_single_threshold(db):
    tenant, bank, book, admin = setup_book(db, "Rem D")
    book.reminder_after_days = [10]   # zweite Stufe abgeschaltet
    db.flush()
    inv = make_open_invoice(db, book, admin, overdue_days=90)
    rem.scan(db, now=_at())
    _reminders(db, inv.id)[0].status = "sent"
    db.flush()
    rem.scan(db, now=_at())
    assert [r.level for r in _reminders(db, inv.id)] == [1]  # nie Stufe 2


def test_no_fee_field(db):
    # Qualitätsregel: keine Gebühren. Das Modell hat kein Gebührenfeld, der Rechnungsbetrag ändert sich nie.
    tenant, bank, book, admin = setup_book(db, "Rem E")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)
    before = inv.total_rappen
    rem.scan(db, now=_at())
    db.refresh(inv)
    assert inv.total_rappen == before
    assert not hasattr(InvoiceReminder, "fee_rappen")


def test_suppressed_after_fresh_bank_payment(db):
    tenant, bank, book, admin = setup_book(db, "Rem F")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)
    db.add(InvoicePayment(tenant_id=tenant.id, invoice_id=inv.id, amount_rappen=1000, paid_on=inv.due_date,
                          source="bank", created_at=datetime.now(TZ)))
    db.flush()
    rem.scan(db, now=_at())
    assert _reminders(db, inv.id) == []   # frische Bank-Zahlung -> keine Erinnerung


def test_suppressed_by_open_bank_line(db):
    tenant, bank, book, admin = setup_book(db, "Rem G")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)
    imp = BankStatementImport(tenant_id=tenant.id, book_id=book.id, finance_account_id=bank.id,
                              format="camt053", file_sha256="sha-open-line", status="matched")
    db.add(imp)
    db.flush()
    db.add(BankStatementLine(tenant_id=tenant.id, book_id=book.id, import_id=imp.id, finance_account_id=bank.id,
                             bank_ref="open-ref", amount_rappen=4995, currency="CHF", reference=inv.reference,
                             status="suggested", suggestion={"confidence": "unclear"}))
    db.flush()
    rem.scan(db, now=_at())
    assert _reminders(db, inv.id) == []   # offener unklarer Posten zur Referenz -> keine Erinnerung


def test_auto_mode_enqueues_delivery(db):
    tenant, bank, book, admin = setup_book(db, "Rem H")
    book.reminder_mode = "auto"
    db.flush()
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)
    rem.scan(db, now=_at())
    rs = _reminders(db, inv.id)
    assert len(rs) == 1 and rs[0].mode == "auto" and rs[0].status == "sent" and rs[0].delivery_id is not None
    queued = db.scalar(select(func.count()).select_from(InvoiceDelivery).where(InvoiceDelivery.invoice_id == inv.id, InvoiceDelivery.status == "queued"))
    assert queued == 1


def test_no_run_before_six(db):
    tenant, bank, book, admin = setup_book(db, "Rem I")
    inv = make_open_invoice(db, book, admin, overdue_days=12)
    counts = rem.scan(db, now=_at(hour=5))
    assert counts == {"proposed": 0, "auto_sent": 0, "suppressed": 0}
    assert _reminders(db, inv.id) == []


def test_manual_send_marks_sent(db):
    tenant, bank, book, admin = setup_book(db, "Rem J")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)
    rem.scan(db, now=_at())
    reminder = _reminders(db, inv.id)[0]
    result = rem.send_proposed(db, tenant_id=tenant.id, reminder_public_ids=[reminder.public_id], actor_user_id=admin.user_id)
    db.flush(); db.refresh(reminder)
    assert result["sent"] == 1 and reminder.status == "sent" and reminder.delivery_id is not None



# ── 1.19 M-a: drei Stufen, neue Frist, Mahnsperre (Entscheide M1/M3/M6) ──────────────────────────────

def _send(db, reminder, *, due_in_days: int):
    reminder.status, reminder.due_on = "sent", _at().date() + timedelta(days=due_in_days)
    db.flush()


def test_next_stage_waits_for_deadline_of_previous(db):
    tenant, bank, book, admin = setup_book(db, "Rem M3")
    inv = make_open_invoice(db, book, admin, overdue_days=40)
    rem.scan(db, now=_at())
    _send(db, _reminders(db, inv.id)[0], due_in_days=3)   # Frist läuft noch
    rem.scan(db, now=_at())
    assert [r.level for r in _reminders(db, inv.id)] == [1]
    _reminders(db, inv.id)[0].due_on = _at().date()       # bis und mit heute: noch nicht
    db.flush()
    rem.scan(db, now=_at())
    assert [r.level for r in _reminders(db, inv.id)] == [1]
    _reminders(db, inv.id)[0].due_on = _at().date() - timedelta(days=1)
    db.flush()
    rem.scan(db, now=_at())
    assert [r.level for r in _reminders(db, inv.id)] == [1, 2]


def test_three_stages_and_kinds(db):
    tenant, bank, book, admin = setup_book(db, "Rem M1")
    book.reminder_after_days = [10, 30, 60]
    db.flush()
    inv = make_open_invoice(db, book, admin, overdue_days=70)
    for level in (1, 2, 3):
        rem.scan(db, now=_at())
        current = _reminders(db, inv.id)[-1]
        assert current.level == level
        _send(db, current, due_in_days=-1)
    rem.scan(db, now=_at())
    assert [r.level for r in _reminders(db, inv.id)] == [1, 2, 3]  # nie mehr als drei
    assert [rem.stage_kind(level, 3) for level in (1, 2, 3)] == ["reminder", "dunning_first", "dunning_last"]
    assert [rem.stage_kind(level, 2) for level in (1, 2)] == ["reminder", "dunning_last"]
    assert rem.stage_kind(1, 1) == "reminder"


def test_send_sets_new_deadline_from_book(db):
    tenant, bank, book, admin = setup_book(db, "Rem Frist")
    book.reminder_deadline_days = 14
    db.flush()
    inv = make_open_invoice(db, book, admin, overdue_days=12)
    rem.scan(db, now=_at())
    reminder = _reminders(db, inv.id)[0]
    result = rem.send_proposed(db, tenant_id=tenant.id, reminder_public_ids=[reminder.public_id], actor_user_id=admin.user_id)
    db.refresh(reminder)
    assert result["sent"] == 1 and reminder.due_on == datetime.now(TZ).date() + timedelta(days=14)


def test_invoice_block_suppresses_proposal_and_send_until_date(db):
    tenant, bank, book, admin = setup_book(db, "Rem Sperre")
    inv = make_open_invoice(db, book, admin, overdue_days=12)
    inv.reminder_block_reason, inv.reminder_block_until = "Ratenzahlung", _at().date()
    db.flush()
    rem.scan(db, now=_at())
    assert _reminders(db, inv.id) == []  # bis und mit heute gesperrt
    inv.reminder_block_until = _at().date() - timedelta(days=1)  # Sperre abgelaufen
    db.flush()
    rem.scan(db, now=_at())
    assert len(_reminders(db, inv.id)) == 1
    # Vorschlag schon da, danach unbefristet gesperrt: Versand wird übersprungen
    inv.reminder_block_until = None
    db.flush()
    result = rem.send_proposed(db, tenant_id=tenant.id, reminder_public_ids=[_reminders(db, inv.id)[0].public_id],
                               actor_user_id=admin.user_id)
    assert (result["sent"], result["skipped"]) == (0, 1) and _reminders(db, inv.id)[0].status == "proposed"
    # 1.19 Design Nr. 111: der Reiter nennt Empfänger und Grund («Übersprungen: … (Mahnsperre)»)
    assert result["skipped_items"] == [{"invoice_number": inv.number,
                                        "recipient_name": (inv.recipient_snapshot or {}).get("name") or "",
                                        "reason": "blocked"}]
    assert rem.block_reason(db, inv, _at().date()) == inv.reminder_block_reason


def test_send_skips_recipient_without_email_with_reason(db):
    """Ohne E-Mail im Snapshot geht nichts per Mail: übersprungen mit Grund «no_email» (Brief per Post)."""
    tenant, bank, book, admin = setup_book(db, "Rem NoMail")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12, email=None)
    rem.scan(db, now=_at())
    reminder = _reminders(db, inv.id)[0]
    assert rem.has_email(inv) is False
    result = rem.send_proposed(db, tenant_id=tenant.id, reminder_public_ids=[reminder.public_id], actor_user_id=admin.user_id)
    assert (result["sent"], result["skipped"]) == (0, 1)
    assert [item["reason"] for item in result["skipped_items"]] == ["no_email"]
    db.refresh(reminder)
    assert reminder.status == "proposed"  # bleibt für «Per Post versendet» bzw. «Briefe drucken»


def test_partner_block_applies_to_all_invoices_of_payer(db):
    from app.services import business_partner_service

    tenant, bank, book, admin = setup_book(db, "Rem Partner")
    partner = business_partner_service.create(
        db, tenant_id=tenant.id, kind="organization",
        values={"name": "Eltern Muster", "street": "Weg", "building_number": "1", "postal_code": "8000", "town": "Zürich",
                "country": "CH"}, roles={"debtor"}, actor=None,
    )
    from datetime import date as _date

    from app.services import invoice_service
    from tests.bank_setup import income_pid

    inv = invoice_service.create_draft(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party=None, recipient_partner_public_id=partner.public_id, currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": "Beitrag", "quantity": 1, "unit_rappen": 5_000, "income_account_id": income_pid(db, book.id)}],
    )
    invoice_service.issue_invoice(db, inv, actor_user_id=admin.user_id,
                                  issue_date=_date.today() - timedelta(days=12 + int(book.payment_terms_days or 30)))
    db.flush()
    partner.reminder_block_reason = "Härtefall"
    db.flush()
    assert rem.blocked(db, inv, _at().date())
    rem.scan(db, now=_at())
    assert _reminders(db, inv.id) == []
    partner.reminder_block_reason = None
    db.flush()
    rem.scan(db, now=_at())
    assert len(_reminders(db, inv.id)) == 1


def test_block_and_settings_routes_scoped_and_validated(db):
    import pydantic
    from fastapi import HTTPException

    from app.api.routes import finance_bank as routes
    from app.schemas.finance_bank import BankSettingsWrite, ReminderBlockWrite

    tenant, bank, book, admin = setup_book(db, "Rem Routen")
    inv = make_open_invoice(db, book, admin, overdue_days=12)
    read = routes.set_invoice_reminder_block(inv.public_id, ReminderBlockWrite(reason=" Ratenzahlung "), db=db, user=admin)
    assert read.reason == "Ratenzahlung" and read.until is None
    other_tenant, _b, _book, other_admin = setup_book(db, "Rem Fremd")
    with pytest.raises(HTTPException) as exc:
        routes.set_invoice_reminder_block(inv.public_id, ReminderBlockWrite(reason="x"), db=db, user=other_admin)
    assert exc.value.status_code == 404
    routes.clear_invoice_reminder_block(inv.public_id, db=db, user=admin)
    db.refresh(inv)
    assert inv.reminder_block_reason is None
    with pytest.raises(pydantic.ValidationError):
        ReminderBlockWrite(reason="")
    settings = routes.put_settings(BankSettingsWrite(bank_match_mode="suggest", reminder_mode="suggest",
                                                     reminder_after_days=[10, 30, 60], reminder_deadline_days=14),
                                   book=book.public_id, db=db, user=admin)
    assert settings.reminder_after_days == [10, 30, 60] and settings.reminder_deadline_days == 14
    with pytest.raises(pydantic.ValidationError):
        BankSettingsWrite(bank_match_mode="suggest", reminder_mode="suggest", reminder_after_days=[1, 2, 3, 4])
    with pytest.raises(pydantic.ValidationError):
        BankSettingsWrite(bank_match_mode="suggest", reminder_mode="suggest", reminder_after_days=[10], reminder_deadline_days=2)


def test_assistant_dunning_view_and_tool(db):
    """Assistent-Zugang (1.19 M-a): Sicht v_assistant_finance_dunning zählt Vorschläge und laufende Mahnungen je Stufe
    sowie gesperrte Rechnungen; das Werkzeug gibt Beträge nur als Platzhalter aus."""
    import re

    from sqlalchemy import text

    from app.claude_access.anon import load_known_entities
    from app.claude_access.assistant_context import build_assistant_principal
    from app.core.tenant_scope import bind_tenant_scope
    from tests.test_claude_access_anon import _payload
    from tests.test_claude_access_tool_context import _run

    tenant, bank, book, admin = setup_book(db, "Rem Assistent")
    inv = make_open_invoice(db, book, admin, amount_rappen=12_345, overdue_days=12)
    blocked_inv = make_open_invoice(db, book, admin, amount_rappen=6_780, name="Gesperrt", overdue_days=12)
    blocked_inv.reminder_block_reason = "Ratenzahlung"
    db.flush()
    rem.scan(db, now=_at())
    bind_tenant_scope(db, tenant.id)
    try:
        rows = {(r.metric, r.level): (r.item_count, r.sum_rappen) for r in db.execute(text(
            "SELECT metric, level, item_count, sum_rappen FROM public.v_assistant_finance_dunning")).all()}
    finally:
        bind_tenant_scope(db, None)
    assert rows == {("reminders_proposed", 1): (1, 12_345), ("blocked", None): (1, 6_780)}
    principal = build_assistant_principal(admin, areas=frozenset({"finance"}), known=load_known_entities(db, tenant.id))
    result = _run(db, principal, "finance_numbers", {})
    assert result.outcome == "ok", (result.reason, result.text)
    assert "123.45" not in result.text and "67.80" not in result.text
    book_entry = _payload(result)["buecher"][0]
    assert book_entry["zahlen"]["mahnungen_vorgeschlagen_stufe_1"] == 1 and book_entry["zahlen"]["mahnsperre"] == 1
    assert "67.80" in principal.unmask(book_entry["mahnwesen"]["gesperrt_summe"]).replace("'", "")
    assert re.search(r"\[Betrag \d+\]", book_entry["mahnwesen"]["vorgeschlagen"][0]["offen"])


def test_legacy_sent_reminder_without_due_on_still_escalates(db):
    """Bestand vor 2300 (due_on leer): Frist = Versandtag + Frist des Buchs, die nächste Stufe kommt danach."""
    tenant, bank, book, admin = setup_book(db, "Rem Bestand")
    inv = make_open_invoice(db, book, admin, overdue_days=40)
    rem.scan(db, now=_at())
    first = _reminders(db, inv.id)[0]
    first.status, first.sent_at, first.due_on = "sent", _at() - timedelta(days=11), None
    db.flush()
    rem.scan(db, now=_at())
    assert [r.level for r in _reminders(db, inv.id)] == [1, 2]


def test_mark_sent_by_post_sets_deadline_and_refuses_blocked(db):
    from fastapi import HTTPException

    from app.api.routes import finance_bank as routes

    tenant, bank, book, admin = setup_book(db, "Rem Post")
    inv = make_open_invoice(db, book, admin, overdue_days=12)
    rem.scan(db, now=_at())
    reminder = _reminders(db, inv.id)[0]
    routes.mark_reminder_sent_by_post(reminder.public_id, db=db, user=admin)
    db.refresh(reminder)
    assert reminder.status == "sent" and reminder.due_on == datetime.now(TZ).date() + timedelta(days=10)
    with pytest.raises(HTTPException) as exc:
        routes.mark_reminder_sent_by_post(reminder.public_id, db=db, user=admin)  # schon versendet
    assert exc.value.status_code == 404
    other = make_open_invoice(db, book, admin, name="Gesperrt", overdue_days=12)
    rem.scan(db, now=_at())
    other.reminder_block_reason = "Ratenzahlung"
    db.flush()
    with pytest.raises(HTTPException) as exc:
        routes.mark_reminder_sent_by_post(_reminders(db, other.id)[0].public_id, db=db, user=admin)
    assert exc.value.status_code == 409


def test_block_validation_and_partner_rights(db):
    from fastapi import HTTPException

    from app.api.routes import finance_bank as routes
    from app.schemas.finance_bank import BankSettingsWrite, ReminderBlockWrite
    from app.services import business_partner_service
    from tests.factories import make_current_user

    tenant, bank, book, admin = setup_book(db, "Rem Valid")
    inv = make_open_invoice(db, book, admin, overdue_days=12)
    with pytest.raises(HTTPException) as exc:
        routes.set_invoice_reminder_block(inv.public_id, ReminderBlockWrite(reason="x", until=_at().date() - timedelta(days=1)),
                                          db=db, user=admin)
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        routes.put_settings(BankSettingsWrite(bank_match_mode="suggest", reminder_mode="suggest", reminder_after_days=[10, 10, 30]),
                            book=book.public_id, db=db, user=admin)
    assert exc.value.status_code == 422
    partner = business_partner_service.create(
        db, tenant_id=tenant.id, kind="organization",
        values={"name": "Zahler AG", "street": "Weg", "building_number": "1", "postal_code": "8000", "town": "Zürich",
                "country": "CH"}, roles={"debtor"}, actor=None,
    )
    cashier = make_current_user(tenant.id, role="kassier", permissions=frozenset({"finances.read", "finances.manage"}),
                                features=frozenset({"finance", "accounting", "invoicing", "business_partners"}))
    with pytest.raises(HTTPException) as exc:
        routes.set_partner_reminder_block(partner.public_id, ReminderBlockWrite(reason="x"), db=db, user=cashier)
    assert exc.value.status_code == 403  # ohne Recht «Geschäftspartner verwalten»


# ── 1.19 M-b: Mahnschreiben (offener Rest, QR, Frist), Versand, Sammel-PDF ──────────────────────────────

def test_reminder_letter_shows_open_rest_and_qr_amount_by_hand(db):
    """Rechnung 120.00, bezahlt 45.50 -> offener Rest 74.50 im Brief und im QR-Zahlteil (Betrag im SPC-Payload)."""
    from app.documents import reminder_pdf
    from app.services import invoice_service

    tenant, bank, book, admin = setup_book(db, "Rem Brief")
    inv = make_open_invoice(db, book, admin, amount_rappen=12_000, overdue_days=12)
    invoice_service.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=4_550, paid_on=_at().date(),
                                finance_account_public_id=bank.public_id)
    rem.scan(db, now=_at())
    reminder = _reminders(db, inv.id)[0]
    rem.send_proposed(db, tenant_id=tenant.id, reminder_public_ids=[reminder.public_id], actor_user_id=admin.user_id)
    db.refresh(reminder)
    data = reminder_pdf.build_data(db, reminder, inv)
    assert data["letter"]["title"] == "Zahlungserinnerung"
    assert data["letter"]["total"] == "74.50" and data["amount"] == "74.50"
    payload_lines = [x.strip() for x in data["qr_payload"].splitlines()]
    assert "74.50" in payload_lines and "120.00" not in payload_lines
    assert reminder.due_on.strftime("%d.%m.%Y") in data["letter"]["dates_line"]
    pdf, _sha = reminder_pdf.render(db, reminder, inv)
    assert pdf.startswith(b"%PDF")
    both = reminder_pdf.render_many(db, [(reminder, inv)])
    from io import BytesIO

    from pypdf import PdfReader

    assert len(PdfReader(BytesIO(both)).pages) >= 2  # Brief + Originalrechnung
    # beglichen -> kein Mahnschreiben
    invoice_service.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=7_450, paid_on=_at().date(),
                                finance_account_public_id=bank.public_id)
    with pytest.raises(reminder_pdf.ReminderPdfError):
        reminder_pdf.build_data(db, reminder, inv)


def test_dispatch_sends_reminder_letter_and_original(db, monkeypatch):
    from app.notifications import email_transport, invoice_dispatch

    tenant, bank, book, admin = setup_book(db, "Rem Versand")
    inv = make_open_invoice(db, book, admin, amount_rappen=4_995, overdue_days=12)
    rem.scan(db, now=_at())
    reminder = _reminders(db, inv.id)[0]
    rem.send_proposed(db, tenant_id=tenant.id, reminder_public_ids=[reminder.public_id], actor_user_id=admin.user_id)
    db.refresh(reminder)
    delivery = db.get(InvoiceDelivery, reminder.delivery_id)
    sent = []
    monkeypatch.setattr(email_transport, "send", lambda config, email: sent.append(email))
    config = email_transport.EmailConfig(host="localhost", port=25, security="none", username=None, password=None,
                                         from_address="noreply@example.org", from_name="hocX", link_base_url=None)
    assert invoice_dispatch._send_one(db, config, delivery) == "sent"
    email = sent[0]
    assert email.subject.startswith("Zahlungserinnerung") and "49.95" in email.text
    assert reminder.due_on.strftime("%d.%m.%Y") in email.text
    assert len(email.attachments) == 2 and email.attachments[0].filename.startswith("Zahlungserinnerung")


def test_letter_for_proposed_reminder_has_deadline_today_credit_line_and_refuses_cancelled(db):
    """Vorschlag (noch nicht versendet): Frist ab heute, Datum heute; Gutschrift getrennt von Zahlung (von Hand:
    100.00 - bezahlt 30.00 - Gutschrift 20.00 = offen 50.00)."""
    from app.documents import reminder_pdf
    from app.services import invoice_service

    tenant, bank, book, admin = setup_book(db, "Rem Vorschlag")
    inv = make_open_invoice(db, book, admin, amount_rappen=10_000, overdue_days=12)
    invoice_service.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=3_000, paid_on=_at().date(),
                                finance_account_public_id=bank.public_id)
    invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=2_000, reason="Rabatt", credit_date=_at().date())
    rem.scan(db, now=_at())
    reminder = _reminders(db, inv.id)[0]
    assert reminder.status == "proposed" and reminder.due_on is None
    data = reminder_pdf.build_data(db, reminder, inv)
    today = datetime.now(TZ).date()
    deadline = today + timedelta(days=10)
    assert deadline.strftime("%d.%m.%Y") in data["letter"]["dates_line"] and today.strftime("%d.%m.%Y") in data["letter"]["place_date"]
    assert [ln["description"] for ln in data["letter"]["lines"]][1:] == ["Bereits bezahlt", "Gutschrift"]
    assert data["letter"]["total"] == "50.00"


def test_post_print_marks_sent_skips_blocked_and_email(db):
    from fastapi import HTTPException

    from app.api.routes import finance_invoices as routes
    from app.schemas.finance_invoice import ReminderPrintRequest

    tenant, bank, book, admin = setup_book(db, "Rem Druck")
    admin.mfa_verified = True
    from datetime import date as _date

    from app.services import invoice_service
    from tests.bank_setup import income_pid

    inv = invoice_service.create_draft(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Ohne Mail", "postal_code": "9400", "town": "Rorschach", "country": "CH"}, currency="CHF",
        message=None, event_public_id=None,
        line_inputs=[{"description": "Beitrag", "quantity": 1, "unit_rappen": 4_000, "income_account_id": income_pid(db, book.id)}],
    )
    invoice_service.issue_invoice(db, inv, actor_user_id=admin.user_id,
                                  issue_date=_date.today() - timedelta(days=12 + int(book.payment_terms_days or 30)))
    db.flush()
    rem.scan(db, now=_at())
    reminder = _reminders(db, inv.id)[0]
    response = routes.print_reminders_for_post(ReminderPrintRequest(ids=[reminder.public_id]), db=db, user=admin)
    assert response.body.startswith(b"%PDF")
    db.refresh(reminder)
    assert reminder.status == "sent" and reminder.due_on is not None
    with_email = make_open_invoice(db, book, admin, amount_rappen=4_000, name="Mit Mail", overdue_days=12)
    rem.scan(db, now=_at())
    with pytest.raises(HTTPException) as exc:
        routes.print_reminders_for_post(ReminderPrintRequest(ids=[_reminders(db, with_email.id)[0].public_id]), db=db, user=admin)
    assert exc.value.status_code == 422  # per E-Mail zugestellt -> kein Brief


def test_list_exposes_block_reason_and_email_and_send_names_skips(db):
    """1.19 Design Nr. 111: Liste mit Sperrgrund (Tooltip) und «ohne E-Mail»; Versand nennt Übersprungene mit Grund."""
    from app.api.routes import finance_bank as routes
    from app.schemas.finance_bank import SendRemindersRequest

    tenant, bank, book, admin = setup_book(db, "Rem Liste")
    mail = make_open_invoice(db, book, admin, name="Mit Mail", overdue_days=12)
    make_open_invoice(db, book, admin, name="Ohne Mail", overdue_days=12, email=None)
    locked = make_open_invoice(db, book, admin, name="Gesperrt", overdue_days=12)
    db.flush()
    rem.scan(db, now=_at())
    locked.reminder_block_reason = "Ratenzahlung vereinbart"
    db.flush()
    rows = {r.recipient_name: r for r in routes.list_reminders(book=book.public_id, db=db, user=admin).reminders}
    assert rows["Mit Mail"].has_email and not rows["Mit Mail"].blocked and rows["Mit Mail"].block_reason is None
    assert rows["Ohne Mail"].has_email is False
    assert rows["Gesperrt"].blocked and rows["Gesperrt"].block_reason == "Ratenzahlung vereinbart"
    result = routes.send_reminders(SendRemindersRequest(ids=[r.id for r in rows.values()]), db=db, user=admin)
    assert result.sent == 1 and result.skipped == 2
    assert sorted((i.recipient_name, i.reason) for i in result.skipped_items) == [("Gesperrt", "blocked"), ("Ohne Mail", "no_email")]
    assert mail.id  # Rechnung mit Mail ging hinaus


def test_stage_fees_stay_with_their_stage(db):
    """Produktentscheid 30.12.: Gebühren stehen je Stufe; Speichern ordnet Tage nie still um (Gebühr bliebe sonst bei
    der falschen Stufe). Absteigende Tage lehnt der Server ab, aufsteigende behalten die Gebühr je Stufe."""
    from fastapi import HTTPException

    from app.api.routes import finance_bank as routes
    from app.schemas.finance_bank import BankSettingsWrite

    tenant, bank, book, admin = setup_book(db, "Rem Gebuehr Stufe")
    saved = routes.put_settings(BankSettingsWrite(bank_match_mode="suggest", reminder_mode="suggest", reminder_after_days=[30, 45, 60],
                                                  reminder_fees_rappen=[0, 1000, 2000]), book=book.public_id, db=db, user=admin)
    assert saved.reminder_after_days == [30, 45, 60] and saved.reminder_fees_rappen == [0, 1000, 2000]
    assert [rem.stage_fee(book, level) for level in (1, 2, 3)] == [0, 1000, 2000]
    with pytest.raises(HTTPException) as exc:
        routes.put_settings(BankSettingsWrite(bank_match_mode="suggest", reminder_mode="suggest", reminder_after_days=[30, 20, 60],
                                              reminder_fees_rappen=[0, 1000, 2000]), book=book.public_id, db=db, user=admin)
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "stage_days_not_ascending"
    db.refresh(book)
    assert list(book.reminder_fees_rappen) == [0, 1000, 2000]


def _rp(text: str) -> int:
    """Betrag aus dem Brief («−50.00», «1’234.50») unabhängig von invoice_pdf in Rappen zurückrechnen."""
    clean = text.replace("’", "").replace("'", "").replace("−", "-").replace(" ", "")
    negative = clean.startswith("-")
    francs, _, cents = clean.lstrip("+-").partition(".")
    value = int(francs) * 100 + int((cents or "0").ljust(2, "0")[:2])
    return -value if negative else value


def test_letter_lines_add_up_to_open_amount_with_fee_and_partial_payment(db):
    """1.19 Design Nr. 114 (Null-Fehler-Regel): Rechnung 120.00, bezahlt 50.00, Gebühr 10.00 -> offen 80.00. Die Zeilen
    stehen in der Reihenfolge Rechnung, bereits bezahlt, Mahngebühren und ergeben (von Hand nachgerechnet) das Total, das
    auch der QR-Zahlteil trägt. Kopf: Datum, Rechnung, neue Frist; Text der Teilzahlung."""
    from app.documents import reminder_pdf
    from app.services import invoice_service

    tenant, bank, book, admin = setup_book(db, "Rem Summe")
    book.reminder_fees_rappen = [1_000]
    db.flush()
    inv = make_open_invoice(db, book, admin, amount_rappen=12_000, overdue_days=12)
    invoice_service.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=5_000, paid_on=_at().date(),
                                finance_account_public_id=bank.public_id)
    rem.scan(db, now=_at())
    reminder = _reminders(db, inv.id)[0]
    data = reminder_pdf.build_data(db, reminder, inv)
    lines = data["letter"]["lines"]
    assert [ln["description"] for ln in lines][1:] == ["Bereits bezahlt", "Mahngebühren"]
    assert sum(_rp(ln["amount"]) for ln in lines) == 12_000 - 5_000 + 1_000 == 8_000
    assert _rp(data["letter"]["total"]) == 8_000 and _rp(data["amount"]) == 8_000
    assert "80.00" in [x.strip() for x in data["qr_payload"].splitlines()]
    assert data["letter"]["dates_line"].startswith("Datum: ") and f"Rechnung: {inv.number}" in data["letter"]["dates_line"]
    assert "Neue Frist: " in data["letter"]["dates_line"]
    assert data["letter"]["message"].startswith("Vielleicht ist diese Rechnung untergegangen.")


def test_letter_message_per_stage_is_neutral_and_offers_instalments():
    from app.documents import reminder_pdf

    for lang, texts in reminder_pdf._TEXTS.items():
        for kind in ("reminder", "dunning_first", "dunning_last"):
            text = reminder_pdf.letter_message(texts, kind, deadline_text="20.04.2027", partially_paid=False)
            assert "20.04.2027" in text and texts["closing"] in text, (lang, kind)
        assert reminder_pdf.letter_message(texts, "dunning_first", deadline_text="x", partially_paid=True).startswith(texts["partial"][:20])
    de = reminder_pdf._TEXTS["de"]
    assert "Ratenzahlung" in reminder_pdf.letter_message(de, "dunning_last", deadline_text="20.05.2027", partially_paid=True)
