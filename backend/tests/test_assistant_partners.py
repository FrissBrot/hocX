"""KI-Assistent: Geschäftspartner, Zahler und offene Posten je Partner (1.19, «KI-Werkzeuge für 1.19-Neuheiten»).

Werkzeug ``finance_partners`` unter der Werkzeug-Rolle (nur Sichten aus Migration 2170, 2160): Partner und Mitglieder nur als
ANON-Platzhalter, Beträge als [Betrag n], von Hand nachgerechnet (Qualitätsregel Finanzen).
"""
from __future__ import annotations

import dataclasses
import re
from datetime import timedelta

from app.assistant.data_service import offered_tools
from app.claude_access.anon import load_known_entities
from app.claude_access.assistant_context import build_assistant_principal
from app.core.permissions import P
from app.core.swiss_date import swiss_today
from app.services import invoice_service, partner_payer_service
from tests.factories import make_app_user
from tests.test_claude_access import _payload
from tests.test_claude_access_tool_context import _run
from tests.test_invoice_partner import _immediate, _inv, _org, _org_partner, _partner_draft, _person_partner

TODAY = swiss_today()
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _world(db, name):
    """Eltern-Partner (Person) zahlt für das Mitglied «Lino Gutknecht»; Firma hat zwei offene Rechnungen: 120.00 überfällig
    (vor 40 Tagen gestellt, Frist 30 Tage) und 45.50 nicht fällig -> offen 165.50, überfällig 120.00."""
    tenant, bank, book, admin = _org(db, name)
    parent = _person_partner(db, tenant.id, first_name="Regula", last_name="Gutknecht-Imfeld")
    firm = _org_partner(db, tenant.id, name="Schreinerei Tannenhof AG")
    child = make_app_user(db, email=f"lino-{tenant.id}@example.com", tenant_id=tenant.id, first_name="Lino", last_name="Gutknecht")
    partner_payer_service.assign(db, tenant_id=tenant.id, member_user_id=child.id, partner=parent, actor=None)
    old = _inv(db, _partner_draft(db, book, admin, firm, amounts=(12_000,)))
    invoice_service.issue_invoice(db, old, actor_user_id=admin.user_id, issue_date=TODAY - timedelta(days=40))
    new = _inv(db, _partner_draft(db, book, admin, firm, amounts=(4_550,)))
    invoice_service.issue_invoice(db, new, actor_user_id=admin.user_id, issue_date=TODAY)
    _immediate(db)
    return tenant, admin, {"parent": parent, "firm": firm, "child": child, "old": old, "new": new}


def _principal(db, tenant, user):
    return build_assistant_principal(user, areas=frozenset({"finance"}), known=load_known_entities(db, tenant.id))


def test_partner_receivables_and_payers_anonymised(db):
    tenant, admin, x = _world(db, "KI Partner")
    assert admin.can(P.PARTNERS_READ)
    principal = _principal(db, tenant, admin)
    assert "finance_partners" in offered_tools(principal, None)
    result = _run(db, principal, "finance_partners", {"only_open": True})
    assert result.outcome == "ok", (result.reason, result.text)
    text = _UUID.sub("", result.text)
    for secret in ("Tannenhof", "Schreinerei", "Regula", "Gutknecht", "Imfeld", "Lino", "Marktgasse", "Rorschach", "9400",
                   "120.00", "45.50", "165.50", "pia@example"):
        assert secret not in text, secret
    rows = _payload(result)["partner"]
    assert [principal.unmask(row["partner"]) for row in rows] == ["Schreinerei Tannenhof AG"]
    firm = rows[0]
    assert firm["partner"].startswith("[Partnerorganisation ") and firm["art"] == "Firma/Organisation"
    assert set(firm["rollen"]) == {"Debitor", "Kunde"}
    owed = firm["forderungen"]
    assert {k: v for k, v in owed["zahlen"].items() if k != "kennung"} == {"offen": 2, "ueberfaellig": 1}
    assert "165.50" in principal.unmask(owed["summen"][0]["offen"]) and "120.00" in principal.unmask(owed["summen"][0]["ueberfaellig"])

    # Wer zahlt für das Kind? Platzhalter des Mitglieds aus der Unterhaltung
    all_rows = _payload(_run(db, principal, "finance_partners", {}))["partner"]
    parent = next(row for row in all_rows if principal.unmask(row["partner"]) == "Regula Gutknecht-Imfeld")
    assert parent["partner"].startswith("[Person ") and parent["zahlt_fuer"][0]["status"] == "bestätigt"
    child_label = parent["zahlt_fuer"][0]["wer"]
    assert principal.unmask(child_label).startswith("Lino")
    payers = _payload(_run(db, principal, "finance_partners", {"member": child_label}))
    assert payers["selbstzahler"] is False and [principal.unmask(p["wer"]) for p in payers["zahler"]] == ["Regula Gutknecht-Imfeld"]
    # Partner per Platzhalter
    one = _payload(_run(db, principal, "finance_partners", {"partner": firm["partner"]}))
    assert [row["kennung"] for row in one["partner"]] == [str(x["firm"].public_id)]


def test_partner_tool_rights_and_unknown(db):
    tenant, admin, x = _world(db, "KI Partner Recht")
    # Ohne partners.read (Lesenachweis der vollen Rolle): nicht angeboten, abgelehnt
    no_partners = dataclasses.replace(admin, permissions=frozenset(admin.permissions - {P.PARTNERS_READ.value}))
    principal = _principal(db, tenant, no_partners)
    assert "finance_partners" not in offered_tools(principal, None)
    assert _run(db, principal, "finance_partners", {}).outcome == "denied"
    # Ohne Funktion Geschäftspartner
    no_feature = dataclasses.replace(admin, current_tenant_features=frozenset(admin.current_tenant_features - {"business_partners"}))
    assert "finance_partners" not in offered_tools(_principal(db, tenant, no_feature), None)
    # Unbekannter/erfundener Platzhalter und fremde Kennung: dieselbe leere Antwort (kein Orakel)
    principal = _principal(db, tenant, admin)
    other_tenant, _other_admin, other = _world(db, "KI Partner Fremd")
    for value in ("[Partnerorganisation 99]", str(other["firm"].public_id), "Schreinerei Tannenhof AG"):
        payload = _payload(_run(db, principal, "finance_partners", {"partner": value}))
        assert payload["partner"] == [] and payload["zahlen"]["treffer"] == 0, value
    assert _payload(_run(db, principal, "finance_partners", {"member": "[Person 42]"}))["zahler"] == []
