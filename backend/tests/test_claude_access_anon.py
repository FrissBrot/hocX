"""ANON - zentrale Pseudonymisierung des KI-Assistenten (hocX 1.17, Paket ANON).

- Testset (``tests/anon_testset.py``): Treffer- und Fehlalarmquote mit Schwellen, Rückersetzung.
- Kollisionssicher: wörtliche Platzhalter und Token-Zeichen in Daten, fremde Zufallskennung, nur
  gesendete Platzhalter werden zurückersetzt, Werte escaped.
- Inventar: jedes Werkzeugergebnis des Kanals ``assistant`` läuft durch ANON - ein einziger Weg
  ``spec.handler`` -> ``policy.emit`` (AST), ``emit`` pseudonymisiert für den Kanal zentral und
  verweigert ohne Pseudonymisierer (fail closed), jedes Werkzeug des Kanals liefert ``Output``.
- Mit Datenbank: Kennnummern, Beträge, Kontaktangaben in einem Protokoll kommen über alle
  Protokollwerkzeuge nicht beim Anbieter an; ``load_known_entities`` liest Kontaktdaten, Übernamen
  und Organisation.
"""
from __future__ import annotations

import ast
import inspect
import json
import re
import uuid
from datetime import date
from pathlib import Path

import pytest

from app.claude_access import policy
from app.claude_access.anon import KINDS, KnownEntities, Pseudonymizer, load_known_entities
from app.claude_access.assistant_context import ASSISTANT_AREAS, AssistantPrincipal, build_assistant_principal
from app.claude_access.policy import Output, ToolDenied, emit
from app.claude_access.tools.registry import load_all
from app.core.permissions import P
from tests.anon_testset import CASES, IMPORT_CASES, KNOWN, KNOWN_LIMITS, MAX_FALSE_ALARM, MIN_RECALL
from tests.factories import make_current_user

PACKAGE = Path(__file__).resolve().parents[1] / "app" / "claude_access"


def _fresh() -> Pseudonymizer:
    return Pseudonymizer(known=KNOWN)


# ── Testset: Treffer- und Fehlalarmquote ─────────────────────────────────


def measure() -> dict:
    hits = total = false_alarms = keeps = 0
    misses: list[str] = []
    alarms: list[str] = []
    for text, secrets, kept in CASES:
        sent = _fresh().outgoing(text)
        for secret in secrets:
            total += 1
            if secret in sent:
                misses.append(f"{secret!r} in {sent!r}")
            else:
                hits += 1
        for keep in kept:
            keeps += 1
            if keep not in sent:
                false_alarms += 1
                alarms.append(f"{keep!r} in {sent!r}")
    limits_kept = sum(1 for text, rest in KNOWN_LIMITS if rest in _fresh().outgoing(text))
    return {"recall": hits / total, "false_alarm": false_alarms / keeps, "cases": total, "keeps": keeps,
            "misses": misses, "alarms": alarms, "known_limits_unchanged": limits_kept}


def test_testset_recall_and_false_alarm_rate(capsys):
    result = measure()
    with capsys.disabled():
        print(f"\nANON-Testset: Trefferquote {result['recall']:.1%} ({result['cases']} Angaben), "
              f"Fehlalarmquote {result['false_alarm']:.1%} ({result['keeps']} Stellen), "
              f"bekannte Grenzen {result['known_limits_unchanged']}/{len(KNOWN_LIMITS)}")
    assert result["recall"] >= MIN_RECALL, result["misses"]
    assert result["false_alarm"] <= MAX_FALSE_ALARM, result["alarms"]


@pytest.mark.parametrize("case", CASES, ids=[case[0][:40] for case in CASES])
def test_round_trip_restores_every_value(case):
    text, secrets, _keeps = case
    anon = _fresh()
    sent = anon.outgoing(text)
    back = anon.unmask(sent)
    assert "\ue000" not in sent and "\ue001" not in sent
    # Kein vergebener Platzhalter bleibt stehen (ausser den wörtlichen aus den Daten, entschärft)
    assert not re.search(r"\[(?:" + "|".join(re.escape(label) for label in KINDS.values()) + r") \d+\]", back), back
    # Jeder Wert kommt zurück; Personen mit ganzem Namen («Bach» -> «Martin Bach»), Gross/klein wie erfasst
    for secret in secrets:
        assert secret.casefold() in back.casefold() or secret.split()[-1].casefold() in back.casefold(), (secret, back)


def test_typed_placeholders_same_value_same_number_and_new_per_question():
    anon = _fresh()
    first = anon.outgoing("Anna Muster zahlt CHF 50.–, Anna zahlt nochmals CHF 50.–; Tel. 079 123 45 67 = +41 79 123 45 67.")
    assert first == "[Person 1] zahlt [Betrag 1], [Person 1] zahlt nochmals [Betrag 1]; Tel. [Telefon 1] = [Telefon 1]."
    # Übername teilt die Nummer der Person, setzt aber den Übernamen wieder ein
    assert anon.outgoing("Gisi ist Martin Bach.") == "[Übername 2] ist [Person 2]."
    assert anon.unmask("[Übername 2] und [Person 2]") == "Gisi und Martin Bach"
    # Neue Frage: neue Nummern, neue Zufallskennung
    other = _fresh()
    assert other.outgoing("Martin Bach") == "[Person 1]"
    assert other._nonce != anon._nonce
    assert set(KINDS.values()) >= {"Person", "Übername", "Organisation", "Partnerorganisation", "E-Mail", "Telefon",
                                   "Adresse", "Ort", "Betrag", "Konto", "Kennnummer", "AHV-Nr.", "Geburtsdatum", "Projekt"}


def test_calendar_dates_and_numbers_stay_birthdates_never_go_out():
    anon = _fresh()
    sent = anon.outgoing("GV am 14.03.2027, Traktandum 3; Anna geb. 14.03.1990; Liste 1990-03-14; 24 offen.")
    assert "14.03.2027" in sent and "Traktandum 3" in sent and "24 offen" in sent
    assert "1990" not in sent and "[Geburtsdatum 1]" in sent


# ── Kollisionssicher ─────────────────────────────────────────────────────


def test_literal_placeholders_in_data_are_never_replaced():
    anon = _fresh()
    sent = anon.outgoing("Im Protokoll steht wörtlich [Person 1], [Betrag 1] und Person 1. Anna Muster ist da.")
    assert sent == "Im Protokoll steht wörtlich (Person 1), (Betrag 1) und Person 1. [Person 1] ist da."
    # Die Antwort enthält nur den echten Platzhalter als solchen
    assert anon.unmask("(Person 1) bzw. Person 1 und [Person 1]") == "(Person 1) bzw. Person 1 und Anna Muster"


def test_forged_tokens_and_foreign_nonce_are_stripped():
    anon = _fresh()
    other = _fresh()
    forged = other.mask("Anna Muster")  # internes Token einer anderen Frage
    sent = anon.outgoing(f"Daten: {forged} und  Rest")
    assert "" not in sent and "" not in sent
    assert "Anna" not in anon.unmask(sent)


def test_only_delivered_placeholders_are_restored():
    anon = _fresh()
    # Vergeben, aber nie gesendet (z. B. Werkzeugaufruf danach abgelehnt)
    anon.mask("Lea Wald")
    assert anon.unmask("[Person 1] und [Person 99]") == "[Person 1] und [Person 99]"
    assert anon.person_for_label("[Person 1]") is None
    anon.deliver(anon.render(anon.mask("Lea Wald")))
    assert anon.unmask("[Person 1]") == "Lea Wald"
    assert anon.person_for_label("[Person 1]") == 3 and anon.person_for_label("Person 1") == 3


def test_unmask_escapes_inserted_values_only():
    known = KnownEntities(people=((1, "Anna", "Muster", "Anna *Muster*", None),))
    anon = Pseudonymizer(known=known)
    sent = anon.outgoing("Anna *Muster* kommt")
    assert anon.unmask(sent + " **fett**", escape=lambda value: value.replace("*", "\\*")) == "Anna \\*Muster\\* kommt **fett**"


def test_truncated_tokens_leave_no_fragments():
    anon = _fresh()
    internal = anon.mask("Anna Muster und Lea Wald")
    for cut in (internal[: internal.index("\ue001") - 1], internal[internal.index("\ue000") + 3:]):
        rendered = anon.render(cut)
        assert "\ue000" not in rendered and "\ue001" not in rendered and anon._nonce not in rendered, rendered


def test_structured_data_keeps_ids_paths_and_numbers():
    anon = _fresh()
    public_id = str(uuid.uuid4())
    data = anon.mask_data({"id": public_id, "titel": "Lager mit Anna Muster", "zahlen": {"offen": 3},
                           "quelle": {"titel": "Anna Muster", "datum": "2026-03-01", "pfad": f"/protocols/{public_id}"},
                           "werte": {public_id: "Tel. 079 123 45 67"}, "liste": ["CHF 30", 4]})
    rendered = json.loads(anon.render(json.dumps(data, ensure_ascii=False)))
    assert rendered["id"] == public_id and rendered["quelle"]["pfad"] == f"/protocols/{public_id}"
    assert rendered["quelle"]["datum"] == "2026-03-01" and rendered["zahlen"] == {"offen": 3}
    assert rendered["titel"] == "Lager mit [Person 1]" and rendered["werte"][public_id] == "Tel. [Telefon 1]"
    assert rendered["liste"] == ["[Betrag 1]", 4]


def test_search_query_check_allows_placeholders_and_rejects_names():
    from app.claude_access.search_text import resolve_query

    class Ctx:
        channel = "connector"

        def __init__(self, anon):
            self.anon = anon

        def mask_names_for(self, area):
            return True

        def masker(self, db):
            return self.anon

    anon = _fresh()
    ctx = Ctx(anon)
    ctx.channel = "assistant"
    label = anon.outgoing("Anna Muster")
    assert resolve_query(None, ctx, "protocols", f"{label} Zelt") == "Anna Muster Zelt"
    # Kein Orakel: ein Klarname (geraten oder bekannt) führt still zu «keine Treffer», nie zu einer Ablehnung
    for query in ("Anna", "Must", "079 123 45 67", "Wolfsberg", "Hans Meier"):
        assert re.fullmatch(r"[0-9a-f]{24}", resolve_query(None, ctx, "protocols", query)), query
    assert resolve_query(None, ctx, "protocols", "Zelt Material") == "Zelt Material"
    # Connector (Mensch am anderen Ende): Ablehnung wie bisher
    with pytest.raises(ToolDenied):
        resolve_query(None, Ctx(anon), "protocols", "Anna")


def test_review_findings_birthdates_unicode_uid_and_keys():
    anon = _fresh()
    data = anon.mask_data({"wert": "1990-03-14", "datum": date(2011, 7, 2), "termin": "2026-05-01",
                           "Anna Muster": 1, "typ": "application/pdf", "pfad": "/Anna_Muster.pdf"})
    rendered = anon.render(json.dumps(data, ensure_ascii=False))
    for secret in ("1990", "2011", "Anna", "Muster"):
        assert secret not in rendered, secret
    assert "2026-05-01" in rendered and "application/pdf" in rendered
    sent = anon.outgoing("Ａｎｎａ Ｍｕｓｔｅｒ, Mus\u00adter, Bär\u200btschi, UID CHE-123.456.789 MWST, Mus-\nter")
    for secret in ("Ａｎｎａ", "Mus\u00adter", "Bär", "123.456.789", "Mus-"):
        assert secret not in sent, (secret, sent)


def test_patterns_stay_linear_on_hostile_text():
    import time

    anon = _fresh()
    hostile = "A-" * 20_000 + " " + "ımelda " * 300 + "Strasse " * 2000
    started = time.monotonic()
    anon.mask(hostile)
    assert time.monotonic() - started < 5


# ── Inventar: jedes Werkzeugergebnis des Assistenten läuft durch ANON ─────


def _function(path: Path, name: str) -> ast.FunctionDef:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name)


def test_only_run_tool_calls_tool_handlers_and_always_through_emit():
    callers = []
    # Werkzeuge (ToolSpec.handler) gibt es nur im Paket claude_access; der Assistent ruft sie nie direkt
    for path in [*PACKAGE.rglob("*.py"), *(PACKAGE.parent / "assistant").rglob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "handler":
                callers.append(path.relative_to(PACKAGE.parent).as_posix())
    # 1.20 (S1): «Suche über alles» ruft die Werkzeuge der Bereiche innerhalb ihres eigenen Aufrufs - das Ergebnis geht
    # als Ganzes durch emit (ANON, Nachprüfung jedes Objekts je Bereich), die Teilwerkzeuge nie einzeln hinaus
    assert callers == ["claude_access/executor.py", "claude_access/tools/search.py"], callers
    run_tool = _function(PACKAGE / "executor.py", "run_tool")
    source = ast.unparse(run_tool)
    assert "output = spec.handler(db, ctx, args)" in source and "emitted = policy.emit(db, ctx, output)" in source
    # Erfolg gibt nur den Text aus emit zurück
    returns = [ast.unparse(node.value) for node in ast.walk(run_tool) if isinstance(node, ast.Return) and node.value is not None]
    assert "ToolCallResult(text=emitted.text, images=emitted.images)" in returns
    emit_source = ast.unparse(_function(PACKAGE / "policy.py", "emit"))
    assert "outgoing_anonymizer(db, principal)" in emit_source and "anon.deliver(text)" in emit_source


def test_every_assistant_tool_returns_output():
    assistant_tools = [spec for spec in load_all().values() if spec.offered_to("assistant")]
    assert assistant_tools
    for spec in assistant_tools:
        annotation = inspect.signature(spec.handler).return_annotation
        assert annotation in (Output, "Output"), spec.name


class _Stub:
    """Minimaler ToolContext für ``emit`` ohne Datenbank (keine Objekte zum Nachprüfen)."""

    def __init__(self, channel: str, anon=None):
        self.channel = channel
        self.anon = anon
        from app.claude_access.assistant_context import ASSISTANT_BUDGET

        self.budget = ASSISTANT_BUDGET
        self.limit_key = "test"

    def masker(self, db):
        if self.anon is None:
            raise RuntimeError("ohne")
        return self.anon


@pytest.fixture
def no_limits(monkeypatch):
    from app.claude_access import limits

    monkeypatch.setattr(limits, "consume", lambda *args, **kwargs: None)


def test_emit_pseudonymizes_every_assistant_result(no_limits):
    anon = _fresh()
    output = Output(data={"titel": "Zelt von Anna Muster", "kontakt": "anna@example.com, IBAN CH93 0076 2011 6238 5295 7",
                          "betrag": "CHF 120", "notiz": "Wörtlich [Person 1]"},
                    content_markdown="# Protokoll\nGisi wohnt Bahnhofstrasse 12, 8001 Zürich, Tel. +41 79 765 43 21.")
    text = emit(None, _Stub("assistant", anon), output).text
    for secret in ("Anna", "anna@example.com", "CH93", "CHF 120", "Gisi", "Bahnhofstrasse", "Zürich", "765 43 21"):
        assert secret not in text, secret
    assert "(Person 1)" in text and "[Person 1]" in text
    assert anon.unmask("[Person 1] und [Übername 2]") == "Anna Muster und Gisi"


def test_emit_refuses_assistant_results_without_anon_or_with_images(no_limits):
    with pytest.raises(ToolDenied) as missing:
        emit(None, _Stub("assistant"), Output(data={"x": "Anna"}))
    assert missing.value.reason == "anon_missing"
    with pytest.raises(ToolDenied) as images:
        emit(None, _Stub("assistant", _fresh()), Output(data={}, images=[(b"x", "image/png")]))
    assert images.value.reason == "anon_images"
    # Connector: unverändert (maskiert nach Verbindung, kein ANON)
    assert "Anna" in emit(None, _Stub("connector"), Output(data={"x": "Anna"})).text


def test_assistant_principal_requires_known_entities():
    user = make_current_user(1, role="admin")
    with pytest.raises(TypeError):
        build_assistant_principal(user, areas=ASSISTANT_AREAS)  # type: ignore[call-arg]
    principal = AssistantPrincipal(user=user, areas=frozenset(ASSISTANT_AREAS))
    with pytest.raises(RuntimeError):
        principal.masker(None)
    built = build_assistant_principal(user, areas=ASSISTANT_AREAS, known=KNOWN)
    assert built.mask(None, "Lea Wald ruft an") == "[Person 1] ruft an"
    assert built.unmask("[Person 1] ruft an") == "Lea Wald ruft an"


# ── Mit Datenbank ────────────────────────────────────────────────────────

from tests.test_claude_access import _payload, _user, club, connector_settings  # noqa: E402,F401 - Fixtures
from tests.test_claude_access_tool_context import _run  # noqa: E402


def test_known_entities_from_the_database(db, club):  # noqa: F811
    from app.models.entities import PersonContact

    anna = club["anna"]
    anna.nickname = "Flamme"
    db.add(PersonContact(user_id=anna.id, tenant_id=anna.tenant_id, street="Lagerweg 4", zip="3700", town="Spiez",
                         birthdate=date(2001, 2, 3), phone_mobile="+41791112233"))
    db.flush()
    known = load_known_entities(db, anna.tenant_id)
    assert club["tenant"].name in known.organisations
    assert "Lagerweg 4" in known.addresses and ("3700", "Spiez") in known.places and date(2001, 2, 3) in known.birthdates
    anon = Pseudonymizer(known=known)
    sent = anon.outgoing(f"Flamme ({club['tenant'].name}) wohnt Lagerweg 4, 3700 Spiez, 3.2.2001, 079 111 22 33")
    for secret in ("Flamme", club["tenant"].name, "Lagerweg", "Spiez", "2001", "111 22 33"):
        assert secret not in sent, (secret, sent)


def test_protocol_tools_send_no_contact_amount_or_id(db, club):  # noqa: F811
    from tests.factories import make_protocol_element, make_protocol_element_block, make_protocol_text

    element = make_protocol_element(db, club["final"].id, sort_index=5, section_name="Finanzen")
    block = make_protocol_element_block(db, element.id, {}, element_type_code="text")
    make_protocol_text(db, block.id, "Anna Muster überweist CHF 480.– auf IBAN CH93 0076 2011 6238 5295 7, "
                                     "Mitglieder-Nr. 4711, Tel. 079 765 43 21, anna@example.com. Lager im Wald.")
    db.flush()
    principal = build_assistant_principal(_user(db, club["anna"]), areas=ASSISTANT_AREAS,
                                          known=load_known_entities(db, club["anna"].tenant_id))
    results = [
        _run(db, principal, "protocol_get", {"protocol_id": str(club["final"].public_id)}),
        _run(db, principal, "protocol_search", {"query": "wald"}),
        _run(db, principal, "protocols_list", {}),
    ]
    for result in results:
        assert result.outcome == "ok", (result.reason, result.text)
        # IDs (UUIDs) können Ziffernfolgen wie «480» zufällig enthalten: vor dem Vergleich entfernen
        text_without_ids = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "", result.text)
        for secret in ("Anna", "Muster", "480", "CH93", "4711", "765 43 21", "anna@example.com"):
            assert secret not in text_without_ids, secret
    full = results[0].text
    assert "[Betrag " in full and "[Konto " in full and "[Kennnummer " in full and "im Wald" in full
    amount = re.search(r"\[Betrag \d+\]", full).group(0)
    assert principal.unmask(f"Es sind {amount}.") == "Es sind CHF 480.–."
    assert _payload(results[2])["protokolle"]


# ── Finanzzahlen (1.18, Paket FK): Werkzeug finance_numbers ────────────────

def test_finance_numbers_offered_only_with_area_and_finance_read():
    """Werkzeug nur, wenn der Bereich «finance» freigegeben ist (Org-Schalter) UND die Person
    Leserecht Finanzen hat; sonst nie angeboten (unabhängig von den anderen Bereichen)."""
    from app.assistant.data_service import offered_tools

    with_read = frozenset({P.FINANCES_READ.value, P.MEETINGS_READ.value})
    user = make_current_user(1, role="kassier", permissions=with_read)
    # Bereich finance + Leserecht Finanzen -> angeboten
    on = build_assistant_principal(user, areas=frozenset({"protocols", "finance"}), known=KNOWN)
    assert "finance_numbers" in offered_tools(on, None)
    # Schalter aus (kein Bereich finance) -> nicht angeboten
    off = build_assistant_principal(user, areas=frozenset({"protocols"}), known=KNOWN)
    assert "finance_numbers" not in offered_tools(off, None)
    # Bereich finance, aber ohne Leserecht Finanzen -> nicht angeboten
    no_read = make_current_user(2, role="president", permissions=frozenset({P.MEETINGS_READ.value}))
    missing = build_assistant_principal(no_read, areas=frozenset({"finance"}), known=KNOWN)
    assert "finance_numbers" not in offered_tools(missing, None)


def test_finance_numbers_sends_no_amount_or_iban(db):  # noqa: F811
    """Die Ausgabe an das Modell enthält keine Ziffernfolge mit Währungsbezug und keine IBAN; Beträge
    kommen als [Betrag n] (Rückersetzung zeigt den echten Wert), Anzahlen bleiben Klartext."""
    from app.core.permissions import P as _P  # noqa: N811
    from tests import bank_setup

    tenant, _bank, book, admin = bank_setup.setup_book(db, "FK Anon")
    bank_setup.make_open_invoice(db, book, admin, amount_rappen=4995, name="Pia Muster", overdue_days=40)
    db.flush()
    assert admin.can(_P.FINANCES_READ)
    principal = build_assistant_principal(admin, areas=frozenset({"finance"}),
                                          known=load_known_entities(db, tenant.id))
    result = _run(db, principal, "finance_numbers", {})
    assert result.outcome == "ok", (result.reason, result.text)

    text_without_ids = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "", result.text)
    for secret in ("CHF 49", "49.95", "4995", bank_setup.QR_IBAN, "CH4431999"):
        assert secret not in text_without_ids, secret
    # Keine Ziffernfolge unmittelbar an einer Währung (CHF/EUR/Fr./€)
    assert re.search(r"(?:CHF|EUR|Fr\.?|€)\s*\d", text_without_ids) is None, text_without_ids
    # Beträge als Platzhalter vorhanden, Rückersetzung liefert den echten Betrag mit Währung
    assert "[Betrag " in result.text
    amount = re.search(r"\[Betrag \d+\]", result.text).group(0)
    assert "CHF" in principal.unmask(f"Offen: {amount}.")
    # Anzahlen bleiben (Zählung), stehen im Block zahlen
    payload = _payload(result)
    assert payload["zahlen"]["offene_rechnungen_total"] >= 1
    assert payload["zahlen"]["ueberfaellig_total"] >= 1


# ── MWST je Satz (1.19 MW2): Werkzeug finance_vat ──────────────────────────

def test_finance_vat_sends_no_amount_and_reads_view(db):  # noqa: F811
    """Das Werkzeug liest nur die Sicht v_assistant_finance_vat (Werkzeug-Rolle) und gibt jeden Betrag als
    Platzhalter aus; die Rückersetzung zeigt die von hocX gerechneten Werte (Netto, Steuer, Total je Satz)."""
    from datetime import date as _date

    from app.assistant.data_service import offered_tools
    from app.services import invoice_service
    from tests.test_invoice_vat_service import _draft, _immediate, _line, _setup

    tenant, _bank, book, admin = _setup(db, "MW2 Anon")
    invoice = _draft(db, admin, [_line(db, book, 12_000, "normal"), _line(db, book, 4_990, "reduced", key="camp_income")])
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id, issue_date=_date(2026, 2, 10))
    _immediate(db)
    principal = build_assistant_principal(admin, areas=frozenset({"finance"}), known=load_known_entities(db, tenant.id))
    assert "finance_vat" in offered_tools(principal, None)
    result = _run(db, principal, "finance_vat", {"month_from": "2026-01", "month_to": "2026-03"})
    assert result.outcome == "ok", (result.reason, result.text)
    text_without_ids = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "", result.text)
    for secret in ("120.00", "9.72", "49.90", "1.30", "180.90", "169.90", "11.02", "12000", "972"):
        assert secret not in text_without_ids, secret
    assert re.search(r"(?:CHF|EUR|Fr\.?|€)\s*\d", text_without_ids) is None, text_without_ids
    payload = _payload(result)
    assert payload["zeitraum"] == {"von": "2026-01-01", "bis": "2026-03-31"}
    saetze = payload["buecher"][0]["saetze"]
    assert [s["satz"] for s in saetze] == ["8.1 %", "2.6 %"]
    shown = {s["satz"]: principal.unmask(f"{s['umsatz_netto']}|{s['steuer']}") for s in saetze}
    assert "120.00" in shown["8.1 %"] and "9.72" in shown["8.1 %"]
    assert "49.90" in shown["2.6 %"] and "1.30" in shown["2.6 %"]
    # Anderer Zeitraum: nichts
    empty = _payload(_run(db, principal, "finance_vat", {"month_from": "2026-04", "month_to": "2026-06"}))
    assert empty["buecher"] == []


# ── Konsolidierte Erfolgsrechnung (1.19 Finanz-Reste C1): Werkzeug finance_consolidated ──

def test_finance_consolidated_sends_no_amount_and_matches_report(db):  # noqa: F811
    """Nur die Sicht v_assistant_finance_month: jeder Betrag als Platzhalter, Rückersetzung = Produkt-Bericht; ohne
    Abo-Funktion Buchhaltung nicht angeboten (wie der Bericht der App)."""
    from app.assistant.data_service import offered_tools
    from tests.test_assistant_finance_views import MONTH, _cat, _flush, _org, _transfer, _tx

    tenant, admin, main, lager, _bar, _old = _org(db, "C1 Anon")
    _tx(db, main[1], 123_455, _cat(db, main[0].id, "member_fees"))
    _tx(db, lager[1], -45_670, _cat(db, lager[0].id, "pfila_food"))
    _flush(db)
    _transfer(db, tenant, admin, main, lager, 31_415)
    _flush(db)
    principal = build_assistant_principal(admin, areas=frozenset({"finance"}), known=load_known_entities(db, tenant.id))
    assert "finance_consolidated" in offered_tools(principal, None)
    month = MONTH.strftime("%Y-%m")
    result = _run(db, principal, "finance_consolidated", {"month_from": month, "month_to": month})
    assert result.outcome == "ok", (result.reason, result.text)
    text_without_ids = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "", result.text)
    for secret in ("1234.55", "1'234.55", "456.70", "777.85", "314.15", "123455", "45670", "31415"):
        assert secret not in text_without_ids, secret
    assert re.search(r"(?:CHF|EUR|Fr\.?|€)\s*\d", text_without_ids) is None, text_without_ids
    chf = _payload(result)["waehrungen"][0]
    shown = principal.unmask(f"{chf['ertrag']}|{chf['aufwand']}|{chf['ergebnis']}|{chf['innentransfers']}")
    for value in ("1’234.55", "456.70", "777.85", "314.15"):
        assert value.replace("’", "") in shown.replace("’", "").replace("'", ""), (value, shown)
    per_book = {principal.unmask(b["buch"]): principal.unmask(b["ergebnis"]).replace("’", "").replace("'", "")
                for b in chf["buecher"]}
    assert "1234.55" in per_book["Hauptbuch"] and "-456.70" in per_book["Lagerkasse"].replace("−", "-"), per_book
    # nur Bücher mit Bewegungen im Zeitraum (die leere Barkasse fehlt)
    assert {k: v for k, v in chf["zahlen"].items() if k != "kennung"} == {"buecher": 2, "kassenbuecher": 0}

    no_accounting = make_current_user(tenant.id, role="admin", features=frozenset({"finance"}))
    off = build_assistant_principal(no_accounting, areas=frozenset({"finance"}), known=load_known_entities(db, tenant.id))
    assert "finance_consolidated" not in offered_tools(off, None)


# ── Lieferantenrechnungen (1.19 GP6): Werkzeug finance_payables ────────────

def test_finance_payables_sends_no_amount_name_or_iban(db):  # noqa: F811
    """Nur Aggregate aus der Sicht v_assistant_finance_payables: Beträge als Platzhalter, nie Lieferant, Nummer, IBAN."""
    from datetime import timedelta

    from sqlalchemy import select

    from app.assistant.data_service import offered_tools
    from app.models.entities import LedgerAccount
    from app.services import business_partner_service, supplier_invoice_service as svc
    from tests.test_invoice_service import _immediate, _setup

    tenant, _bank, book, admin = _setup(db, "GP6 Anon")
    partner = business_partner_service.create(db, tenant_id=tenant.id, kind="organization",
                                              values={"name": "Geheim Druck AG", "postal_code": "8000", "town": "Zürich",
                                                      "iban": "CH9300762011623852957"}, roles={"supplier"}, actor=None)
    account = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == "material"))
    today = date.today()
    inv = svc.create_draft(db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, data=svc.DraftInput(
        partner_public_id=partner.public_id, supplier_reference="GEHEIM-77", invoice_date=today - timedelta(days=40),
        due_date=today - timedelta(days=10), iban="CH9300762011623852957",
        lines=[{"description": "Druck", "amount_rappen": 48_015, "expense_account_id": account.public_id}]))
    svc.capture(db, inv, actor_user_id=admin.user_id)
    _immediate(db)
    import dataclasses

    admin = dataclasses.replace(admin, current_tenant_features=frozenset(admin.current_tenant_features | {"business_partners"}))
    principal = build_assistant_principal(admin, areas=frozenset({"finance"}), known=load_known_entities(db, tenant.id))
    assert "finance_payables" in offered_tools(principal, None)
    result = _run(db, principal, "finance_payables", {})
    assert result.outcome == "ok", (result.reason, result.text)
    text_without_ids = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "", result.text)
    for secret in ("480.15", "48015", "Geheim", "GEHEIM-77", "CH93", "LR"):
        assert secret not in text_without_ids, secret
    payload = _payload(result)
    book_row = payload["buecher"][0]
    assert book_row["zahlen"]["offen"] == 1 and book_row["zahlen"]["ueberfaellig"] == 1
    assert "480.15" in principal.unmask(book_row["ueberfaellig_summe"])


def test_import_text_recall_and_false_alarm():
    """1.19 I5: Text aus Importdateien (``mask_file_text``) - dieselben Schwellen, dazu unbekannte Namen nach einer
    Rollenangabe; Termin-Angaben (Datum, Zeit, Titel, Ort) bleiben."""
    total = found = keeps = alarms = 0
    misses: list[str] = []
    for text, secrets, kept in IMPORT_CASES:
        anon = _fresh()
        sent = anon.deliver(anon.render(anon.mask_file_text(text)))
        for secret in secrets:
            total += 1
            if secret in sent:
                misses.append(secret)
            else:
                found += 1
        for value in kept:
            keeps += 1
            if value not in sent:
                alarms += 1
                misses.append(f"verloren: {value}")
        restored = anon.unmask(sent)
        assert all(secret in restored for secret in secrets), restored
    assert found / total >= MIN_RECALL, misses
    assert alarms / keeps <= MAX_FALSE_ALARM, misses
