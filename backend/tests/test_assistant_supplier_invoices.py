"""KI-Assistent: Lieferantenrechnungen einzeln, offene Posten und Vorsteuer (1.19, «KI-Werkzeuge für 1.19-Neuheiten»).

Qualitätsregel Finanzen: jeder Betrag ist von Hand nachgerechnet (Kommentare) und zusätzlich gegen die Rechenwege der
App geprüft (``supplier_invoice_service.summary``, ``.skonto_for``, ``.input_vat_report``). Die Werkzeuge laufen unter der
Werkzeug-Rolle ``hocx_assistant`` (nur die Sichten aus Migration 2160) und geben nur über ``policy.emit`` (ANON) aus.
"""
from __future__ import annotations

import dataclasses
import random
import re
from datetime import date, timedelta

from sqlalchemy import select

from app.assistant.data_service import offered_tools
from app.claude_access.anon import KnownEntities, Pseudonymizer, _fold, load_known_entities
from app.claude_access.assistant_context import build_assistant_principal
from app.core.swiss_date import swiss_today
from app.models.entities import FinanceAccount, LedgerAccount
from app.services import business_partner_service, invoice_vat_service
from app.services import supplier_invoice_service as svc
from tests.bank_setup import setup_book
from tests.test_claude_access import _payload
from tests.test_claude_access_tool_context import _run
from tests.test_supplier_invoice_service import _immediate

IBAN = "CH9300762011623852957"
TODAY = swiss_today()
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _book(db, name: str, *, vat: bool = True, method: str = "double"):
    tenant, bank, book, admin = setup_book(db, name, method=method)
    if vat:
        invoice_vat_service.save_settings(
            db, book, enabled=True, vat_number="CHE-116.281.710 MWST", vat_account_public_id=None, rounding_rappen=1,
            rates=[{"code": "normal", "label": "Normalsatz", "rate_bp": 810, "valid_from": date(2024, 1, 1)},
                   {"code": "reduced", "label": "Reduziert", "rate_bp": 260, "valid_from": date(2024, 1, 1)}],
            actor_user_id=admin.user_id,
        )
    admin = dataclasses.replace(admin, current_tenant_features=frozenset(admin.current_tenant_features | {"business_partners"}))
    return tenant, bank, book, admin


def _partner(db, tenant_id, *, name=None, person=None):
    values = {"street": "Geheimgasse", "building_number": "7", "postal_code": "3800", "town": "Interlaken", "country": "CH", "iban": IBAN}
    if person:
        values.update(first_name=person[0], last_name=person[1])
    else:
        values["name"] = name
    return business_partner_service.create(db, tenant_id=tenant_id, kind="person" if person else "organization", values=values,
                                           roles={"supplier"}, actor=None)


def _account(db, book_id, key="material"):
    return db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key)).public_id


def _invoice(db, book, admin, partner, lines, *, ref, inv_date, due, discount=None, capture=True):
    data = svc.DraftInput(
        partner_public_id=partner.public_id, supplier_reference=ref, invoice_date=inv_date, due_date=due, iban=IBAN,
        discount_bp=discount[0] if discount else None, discount_until=discount[1] if discount else None,
        lines=[{"description": "Position", "amount_rappen": amount, "expense_account_id": _account(db, book.id), "vat_code": code}
               for amount, code in lines],
    )
    invoice = svc.create_draft(db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, data=data)
    if capture:
        svc.capture(db, invoice, actor_user_id=admin.user_id)
    return invoice


def _principal(db, tenant, admin):
    return build_assistant_principal(admin, areas=frozenset({"finance"}), known=load_known_entities(db, tenant.id))


def _clean(text: str) -> str:
    return _UUID.sub("", text)


def _scenario(db, name):
    """A: 180.00 (Normalsatz, Vorsteuer 13.49 = 180 × 8.1/108.1), 35 Tage alt, 5 Tage überfällig, 80.00 bezahlt -> offen 100.00.
    B: 100.00 ohne MWST, fällig in 3 Tagen, Skonto 2 % bis übermorgen -> Skonto 2.00, Zahlbetrag 98.00.
    C: Privatperson, 50.00, voll bezahlt. D: Entwurf 40.00. E: 30.00 storniert."""
    tenant, bank, book, admin = _book(db, name)
    firm = _partner(db, tenant.id, name="Druckerei Geheimfels AG")
    private = _partner(db, tenant.id, person=("Pia", "Schattenhofer"))
    acc = db.get(FinanceAccount, bank.id)
    a = _invoice(db, book, admin, firm, [(18_000, "normal")], ref="GEHEIM-A1", inv_date=TODAY - timedelta(days=35),
                 due=TODAY - timedelta(days=5))
    svc.add_payment(db, a, actor_user_id=admin.user_id, amount_rappen=8_000, paid_on=TODAY - timedelta(days=2), finance_account=acc)
    b = _invoice(db, book, admin, firm, [(10_000, None)], ref="GEHEIM-B2", inv_date=TODAY, due=TODAY + timedelta(days=3),
                 discount=(200, TODAY + timedelta(days=2)))
    c = _invoice(db, book, admin, private, [(5_000, None)], ref="GEHEIM-C3", inv_date=TODAY - timedelta(days=10),
                 due=TODAY + timedelta(days=20))
    svc.add_payment(db, c, actor_user_id=admin.user_id, amount_rappen=5_000, paid_on=TODAY - timedelta(days=1), finance_account=acc)
    d = _invoice(db, book, admin, firm, [(4_000, None)], ref="GEHEIM-D4", inv_date=TODAY, due=TODAY + timedelta(days=30), capture=False)
    e = _invoice(db, book, admin, firm, [(3_000, None)], ref="GEHEIM-E5", inv_date=TODAY, due=TODAY + timedelta(days=30))
    svc.cancel(db, e, actor_user_id=admin.user_id, reason="doppelt", today=TODAY)
    _immediate(db)
    return tenant, book, admin, {"a": a, "b": b, "c": c, "d": d, "e": e, "firm": firm, "private": private}


def _ids(payload) -> list[str]:
    return [row["kennung"] for row in payload["rechnungen"]]


def test_supplier_invoices_filters_amounts_and_anon(db):
    tenant, book, admin, x = _scenario(db, "KI Kreditoren")
    principal = _principal(db, tenant, admin)
    assert "finance_supplier_invoices" in offered_tools(principal, None)

    result = _run(db, principal, "finance_supplier_invoices", {})
    assert result.outcome == "ok", (result.reason, result.text)
    text = _clean(result.text)
    # Nie Namen, Adresse, IBAN, Referenz des Lieferanten oder die interne Nummer
    for secret in ("Geheimfels", "Druckerei", "Pia", "Schattenhofer", "Geheimgasse", "Interlaken", "3800", "CH93", "GEHEIM-",
                   "LR20", "180.00", "100.00", "18000", "doppelt"):
        assert secret not in text, secret
    assert re.search(r"(?:CHF|EUR|Fr\.?|€)\s*\d", text) is None, text
    payload = _payload(result)
    # Offen = A und B (nach Fälligkeit: A zuerst), hocX zählt
    assert _ids(payload) == [str(x["a"].public_id), str(x["b"].public_id)]
    assert payload["zahlen"]["treffer"] == 2
    row_a, row_b = payload["rechnungen"]
    assert row_a["lieferant"] == row_b["lieferant"] and row_a["lieferant"].startswith("[Partnerorganisation ")
    assert principal.unmask(row_a["lieferant"]) == "Druckerei Geheimfels AG"
    assert row_a["status"] == "teilweise bezahlt" and row_a["faelligkeit"] == "überfällig" and row_a["freigegeben"] is True
    shown = {key: principal.unmask(row_a[key]) for key in ("betrag", "bezahlt", "offen", "vorsteuer")}
    # Von Hand: 180.00; Vorsteuer 180 × 81/1081 = 13.4875 -> 13.49; bezahlt 80.00; offen 100.00
    assert "180.00" in shown["betrag"] and "80.00" in shown["bezahlt"] and "100.00" in shown["offen"] and "13.49" in shown["vorsteuer"]
    assert row_a.get("skonto") is None and row_a["zuletzt_bezahlt_am"] == (TODAY - timedelta(days=2)).isoformat()
    # B: Skonto 2 % von 100.00 = 2.00 (heute noch), Zahlbetrag 98.00 - wie supplier_invoice_service.skonto_for
    assert row_b["faelligkeit"] == "in den nächsten 7 Tagen fällig" and row_b["skonto"]["heute_moeglich"] is True
    assert row_b["skonto"]["satz"] == "2 %" and row_b["skonto"]["bis"] == (TODAY + timedelta(days=2)).isoformat()
    assert "2.00" in principal.unmask(row_b["skonto"]["betrag"]) and svc.skonto_for(x["b"], TODAY) == 200
    assert "98.00" in principal.unmask(row_b["skonto"]["zahlbetrag_mit_skonto"])
    # Summen über alle Treffer: offen 100.00 + 100.00 = 200.00, Skonto möglich 2.00
    summe = payload["summen"][0]
    assert "200.00" in principal.unmask(summe["offen"]) and "280.00" in principal.unmask(summe["betrag"])
    assert "2.00" in principal.unmask(summe["skonto_heute_moeglich"])

    def ids(**args):
        return _ids(_payload(_run(db, principal, "finance_supplier_invoices", args)))

    assert ids(filter="overdue") == [str(x["a"].public_id)]
    assert ids(filter="due_week") == [str(x["b"].public_id)]
    assert ids(filter="discount") == [str(x["b"].public_id)]
    assert ids(filter="to_approve") == []
    assert ids(filter="paid") == [str(x["c"].public_id)]
    assert ids(filter="draft") == [str(x["d"].public_id)]
    assert ids(filter="cancelled") == [str(x["e"].public_id)]
    assert len(ids(filter="all")) == 5
    assert ids(filter="all", partner=str(x["private"].public_id)) == [str(x["c"].public_id)]

    # Privatperson: Platzhalter Person, Name nur nach der Rückersetzung
    paid = _payload(_run(db, principal, "finance_supplier_invoices", {"filter": "paid"}))["rechnungen"][0]
    assert paid["lieferant"].startswith("[Person ") and principal.unmask(paid["lieferant"]) == "Pia Schattenhofer"
    assert paid["status"] == "bezahlt" and paid["faelligkeit"] is None and "0.00" in principal.unmask(paid["offen"])
    # Storno: offen 0, Stornodatum
    cancelled = _payload(_run(db, principal, "finance_supplier_invoices", {"filter": "cancelled"}))["rechnungen"][0]
    assert cancelled["storniert_am"] == TODAY.isoformat() and "0.00" in principal.unmask(cancelled["offen"])

    # Einzelne Rechnung mit Zahlungen
    detail = _run(db, principal, "finance_supplier_invoices", {"invoice": str(x["a"].public_id)})
    assert "GEHEIM" not in detail.text and "Geheimfels" not in detail.text
    row = _payload(detail)["rechnungen"][0]
    assert [(p["datum"], p["art"]) for p in row["zahlungen"]] == [((TODAY - timedelta(days=2)).isoformat(), "Zahlung")]
    assert "80.00" in principal.unmask(row["zahlungen"][0]["betrag"])


def test_payables_and_list_match_app_tiles(db):
    """finance_payables und die Liste rechnen wie die Kacheln der App (supplier_invoice_service.summary)."""
    tenant, book, admin, _x = _scenario(db, "KI Kreditoren Kacheln")
    principal = _principal(db, tenant, admin)
    payload = _payload(_run(db, principal, "finance_payables", {}))
    entry = payload["buecher"][0]
    entry["zahlen"].pop("kennung", None)  # Kennung des Zahlenblocks (z1 …) für die Zahlen-Karte
    tiles = svc.summary(db, tenant.id, book.id, TODAY)
    assert entry["zahlen"] == {"offen": tiles.open_count, "ueberfaellig": tiles.overdue_count,
                               "diese_woche_faellig": tiles.due_week_count, "zur_freigabe": tiles.to_approve_count}
    # Von Hand: offen 2 (200.00), überfällig 1 (A, 100.00), diese Woche 1 (B, 100.00), zur Freigabe 0
    assert entry["zahlen"] == {"offen": 2, "ueberfaellig": 1, "diese_woche_faellig": 1, "zur_freigabe": 0}
    assert "200.00" in principal.unmask(entry["offen_summe"]) and tiles.open_rappen == 20_000
    assert "100.00" in principal.unmask(entry["ueberfaellig_summe"]) and tiles.overdue_rappen == 10_000
    assert "100.00" in principal.unmask(entry["diese_woche_faellig_summe"]) and tiles.due_week_rappen == 10_000


def test_four_eyes_to_approve(db):
    tenant, book, admin, _x = _scenario(db, "KI Kreditoren Freigabe")
    book.supplier_four_eyes = True
    firm = _partner(db, tenant.id, name="Zeltverleih Nebelmoos GmbH")
    pending = _invoice(db, book, admin, firm, [(2_500, None)], ref="Z-1", inv_date=TODAY, due=TODAY + timedelta(days=30))
    _immediate(db)
    principal = _principal(db, tenant, admin)
    payload = _payload(_run(db, principal, "finance_supplier_invoices", {"filter": "to_approve"}))
    assert _ids(payload) == [str(pending.public_id)] and payload["rechnungen"][0]["freigegeben"] is False
    assert _payload(_run(db, principal, "finance_payables", {}))["buecher"][0]["zahlen"]["zur_freigabe"] == 1
    assert svc.summary(db, tenant.id, book.id, TODAY).to_approve_count == 1


def test_supplier_tools_need_feature_and_finance_right(db):
    tenant, book, admin, x = _scenario(db, "KI Kreditoren Recht")
    without = dataclasses.replace(admin, current_tenant_features=frozenset(admin.current_tenant_features - {"business_partners"}))
    principal = _principal(db, tenant, without)
    offered = offered_tools(principal, None)
    assert "finance_supplier_invoices" not in offered and "finance_payables" not in offered
    denied = _run(db, principal, "finance_supplier_invoices", {})
    assert denied.outcome == "denied" and denied.reason == "feature_missing"
    # MWST ohne Geschäftspartner: keine Vorsteuer
    vat = _payload(_run(db, principal, "finance_vat", {"month_from": TODAY.strftime("%Y-%m"), "month_to": TODAY.strftime("%Y-%m")}))
    assert all("vorsteuer" not in entry for entry in vat["buecher"])
    # Ohne Bereich finance (kein Finanzrecht/Schalter): nicht angeboten
    off = build_assistant_principal(admin, areas=frozenset({"protocols"}), known=KnownEntities())
    assert "finance_supplier_invoices" not in offered_tools(off, None)


def test_foreign_tenant_invoice_invisible(db):
    tenant, book, admin, _x = _scenario(db, "KI Kreditoren Eigen")
    other_tenant, other_book, other_admin, other = _scenario(db, "KI Kreditoren Fremd")
    principal = _principal(db, tenant, admin)
    payload = _payload(_run(db, principal, "finance_supplier_invoices", {"invoice": str(other["a"].public_id)}))
    assert payload["rechnungen"] == [] and payload["zahlen"]["treffer"] == 0
    assert _payload(_run(db, principal, "finance_supplier_invoices", {"partner": str(other["firm"].public_id), "filter": "all"}))["rechnungen"] == []


def test_input_vat_hand_computed_and_equal_to_report(db):
    """Vorsteuer wie test_skonto_hand_computed_both_methods: 180.00 in drei Zeilen (Normalsatz 150.00, ohne MWST 30.00),
    Vorsteuer 150 × 81/1081 = 11.2396 -> 11.24; Skonto 3.60 mindert 0.22, Skonto rückgängig +0.22, Abschreibung 3.60 -0.22
    -> Vorsteuer 11.24 - 0.22 = 11.02. Dazu eine stornierte Rechnung im Vormonat (zählt in beiden Monaten gegenläufig)."""
    tenant, bank, book, admin = _book(db, "KI Vorsteuer")
    firm = _partner(db, tenant.id, name="Lagerbedarf Rauchmatt AG")
    acc = db.get(FinanceAccount, bank.id)
    inv = _invoice(db, book, admin, firm, [(10_000, "normal"), (5_000, "normal"), (3_000, None)], ref="V-1", inv_date=TODAY,
                   due=TODAY + timedelta(days=30))
    svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=17_640, paid_on=TODAY, finance_account=acc)
    discount = svc.add_reduction(db, inv, kind="discount", actor_user_id=admin.user_id, amount_rappen=360, on=TODAY)
    svc.reverse_payment(db, discount, actor_user_id=admin.user_id, today=TODAY, note="kein Skonto")
    svc.add_reduction(db, inv, kind="write_off", actor_user_id=admin.user_id, amount_rappen=360, on=TODAY, note="Differenz")
    _immediate(db)
    month = TODAY.strftime("%Y-%m")
    first = TODAY.replace(day=1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    principal = _principal(db, tenant, admin)
    vat = _payload(_run(db, principal, "finance_vat", {"month_from": month, "month_to": month}))
    entry = vat["buecher"][0]
    assert [row["satz"] for row in entry["vorsteuer_saetze"]] == ["8.1 %"]
    assert "11.02" in principal.unmask(entry["vorsteuer"])
    report = svc.input_vat_report(db, book, first, last)
    assert {rate: v["captured"] - v["reduced"] for rate, v in report.items()} == {810: 1_102}


def test_input_vat_property_matches_report(db):
    """Zufällige, reproduzierbare Abläufe über mehrere Monate (Zahlung, Skonto, Abschreibung, Rückbuchung, Storno, zwei
    Sätze): je Monat und für den ganzen Zeitraum ist die Vorsteuer des Werkzeugs gleich dem Bericht der App."""
    tenant, bank, book, admin = _book(db, "KI Vorsteuer Zufall", method="cashbook")
    firm = _partner(db, tenant.id, name="Seilerei Wolkenstein AG")
    acc = db.get(FinanceAccount, bank.id)
    rng = random.Random(1119)
    base = (TODAY.replace(day=1) - timedelta(days=95)).replace(day=1)
    for index in range(14):
        inv_date = base + timedelta(days=rng.randint(0, 80))
        lines = [(rng.randint(500, 40_000), rng.choice(["normal", "reduced", None])) for _ in range(rng.randint(1, 3))]
        inv = _invoice(db, book, admin, firm, lines, ref=f"R-{index}", inv_date=inv_date, due=inv_date + timedelta(days=30))
        total = int(inv.total_rappen)
        action = rng.choice(["none", "pay_discount", "write_off", "reverse", "cancel"])
        on = min(inv_date + timedelta(days=rng.randint(0, 20)), TODAY)
        if action == "cancel":
            svc.cancel(db, inv, actor_user_id=admin.user_id, reason="Test", today=on)
        elif action != "none":
            discount = max(1, total // 50)
            svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=total - discount, paid_on=on, finance_account=acc)
            red = svc.add_reduction(db, inv, kind="discount", actor_user_id=admin.user_id, amount_rappen=discount, on=on)
            if action in ("write_off", "reverse"):
                svc.reverse_payment(db, red, actor_user_id=admin.user_id, today=on, note="x")
            if action == "write_off":
                svc.add_reduction(db, inv, kind="write_off", actor_user_id=admin.user_id, amount_rappen=discount, on=on, note="Rest")
    _immediate(db)
    principal = _principal(db, tenant, admin)
    month = base
    while month <= TODAY:
        nxt = (month + timedelta(days=32)).replace(day=1)
        tool = _payload(_run(db, principal, "finance_vat", {"month_from": month.strftime("%Y-%m"), "month_to": month.strftime("%Y-%m")}))
        report = svc.input_vat_report(db, book, month, nxt - timedelta(days=1))
        expected = {rate: v["captured"] - v["reduced"] for rate, v in report.items()}
        got = {}
        for entry in tool["buecher"]:
            for row in entry.get("vorsteuer_saetze", []):
                rate_bp = round(float(row["satz"].rstrip(" %")) * 100)
                got[rate_bp] = int(round(float(re.sub(r"[^\d.\-]", "", principal.unmask(row["vorsteuer"]).replace("'", ""))) * 100))
        assert got == expected, (month, got, expected)
        month = nxt


def test_pseudonymizer_partner_matches_text_detection():
    """Platzhalter aus dem strukturierten Feld = derselbe wie für den Namen im Text (Firma, Person, Mitglied)."""
    known = KnownEntities(
        people=((7, "Anna", "Muster", "Anna Muster", None), (("bp", 3), "Pia", "Schattenhofer", None, None)),
        partners=("Druckerei Geheimfels AG",),
        partner_refs=((1, "R", _fold("Druckerei Geheimfels AG"), "Druckerei Geheimfels AG"), (3, "P", ("bp", 3), "Pia Schattenhofer"),
                      (9, "P", 7, "Anna Muster")),
    )
    anon = Pseudonymizer(known=known)
    firm, person, member = anon.partner(1), anon.partner(3), anon.partner(9)
    text = anon.render(anon.mask("Druckerei Geheimfels AG, Pia Schattenhofer und Anna Muster"))
    assert anon.render(firm) in text and anon.render(person) in text and anon.render(member) in text
    assert anon.partner(42) is None and anon.partner(None) is None
