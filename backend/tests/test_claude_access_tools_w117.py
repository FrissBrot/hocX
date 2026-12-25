"""Werkzeuge für den Assistenten (hocX 1.17, Paket W): Protokoll-Volltextsuche (Index
``protocol_search_doc``, Migration 1610), Volltext in Dateitexten, Anwesenheits-Zahlen, Statistik
aus Protokollen und Listen - je mit Connector (``ConnectionPrincipal``) und Assistent
(``AssistantPrincipal`` unter der Werkzeug-Rolle ``hocx_connector``).

Geprüft: Index folgt dem Speichern (Trigger, nie auf Lese-Wegen), Leseregeln über das Protokoll
(Entwurf, Stufe, fremder Mandant), Namensmaskierung (kein Klarname im Suchtext, Platzhalter werden
aufgelöst, Auszug maskiert), Stufe je Datei, Zahlen von hocX gerechnet, Listen nur mit Lesenachweis
und ohne Kontakt-/vertrauliche Spalten, strukturierte Felder für die spätere Pseudonymisierung."""
from __future__ import annotations

from datetime import date

from sqlalchemy import select, text

from app.claude_access.anon import load_known_entities
from app.claude_access.assistant_context import ASSISTANT_AREAS, build_assistant_principal
from app.models import EventAttendance, ProtocolSearchDoc, ProtocolText
from tests.factories import make_event, make_list_definition, make_list_entry, make_protocol, make_protocol_element, make_protocol_element_block, make_protocol_text
from tests.test_claude_access import _call, _connection, _payload, _user, club, connector_settings, jpeg  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import areas  # noqa: F401 - Fixture
from tests.test_claude_access_tool_context import _run

CONFIDENTIAL = 2


def _token(db, person, config):
    _row, token, _ = _connection(db, person, config)
    return token


def _assistant(db, person):
    return build_assistant_principal(_user(db, person), areas=ASSISTANT_AREAS, known=load_known_entities(db, person.tenant_id))


def _docs(db, protocol_id: int) -> list[ProtocolSearchDoc]:
    return list(db.scalars(select(ProtocolSearchDoc).where(ProtocolSearchDoc.protocol_id == protocol_id)))


# ── Index ────────────────────────────────────────────────────────────────


def test_index_follows_saving_and_visibility(db, club):  # noqa: F811
    docs = _docs(db, club["final"].id)
    assert len(docs) == 1 and "berichtet über das Lager" in docs[0].body and docs[0].element_title == "Bericht"
    assert docs[0].tenant_id == club["tenant"].id
    # Speichern ändert den Index (Trigger auf protocol_text)
    row = db.scalar(select(ProtocolText).where(ProtocolText.protocol_element_block_id == docs[0].protocol_element_block_id))
    row.content = "Neu: Budget 2027 beschlossen"
    db.flush()
    db.expire_all()
    assert _docs(db, club["final"].id)[0].body == "Neu: Budget 2027 beschlossen"
    # Ausgeblendetes Traktandum fällt heraus (Trigger auf protocol_element)
    db.execute(text("UPDATE protocol_element SET is_visible_snapshot = false WHERE id = :e"), {"e": docs[0].protocol_element_id})
    db.expire_all()
    assert _docs(db, club["final"].id) == []


def test_bullet_list_and_non_text_blocks(db, club):  # noqa: F811
    element = make_protocol_element(db, club["final"].id, sort_index=7, section_name="Material")
    make_protocol_element_block(db, element.id, {"bullet_items": ["Zelt", "Kocher"]}, element_type_code="bullet_list")
    make_protocol_element_block(db, element.id, {"attendance_entries": [{"participant_name": "Anna Muster"}]}, sort_index=1,
                                element_type_code="attendance")
    bodies = {doc.body for doc in _docs(db, club["final"].id)}
    assert "Zelt\nKocher" in bodies and not any("Anna Muster" in body and "Zelt" not in body and "berichtet" not in body for body in bodies)


# ── protocol_search ──────────────────────────────────────────────────────


def test_protocol_search_finds_location_with_fundstelle(db, club):  # noqa: F811
    token = _token(db, club["anna"], {"protocols": {"mask_names": False}})
    data = _payload(_call(db, token, "protocol_search", {"query": "lager bericht"}))
    assert len(data["treffer"]) == 1
    hit = data["treffer"][0]
    assert hit["protokoll"]["nummer"] == "V-1/2026" and hit["traktandum"]["titel"] == "Bericht"
    assert "Lager" in hit["auszug"] and hit["quelle"]["pfad"].startswith("/protocols/")
    # Akzente und Gross/klein egal
    assert _payload(_call(db, token, "protocol_search", {"query": "UBER"}))["treffer"]


def test_protocol_search_never_finds_drafts_confidential_or_foreign(db, club):  # noqa: F811
    foreign_element = make_protocol_element(db, club["foreign"].id, section_name="Fremd")
    foreign_block = make_protocol_element_block(db, foreign_element.id, {}, element_type_code="text")
    make_protocol_text(db, foreign_block.id, "FREMDER-INHALT")
    secret = make_protocol(db, club["tenant"].id, club["template"].id, "V-9/2026", date(2026, 5, 1), status="abgeschlossen")
    secret.classification = CONFIDENTIAL
    secret_element = make_protocol_element(db, secret.id, section_name="Geheim")
    make_protocol_text(db, make_protocol_element_block(db, secret_element.id, {}, element_type_code="text").id, "VERTRAULICH-INHALT")
    db.flush()
    assert _docs(db, secret.id)  # im Index, nur die Leseregel blendet es aus
    token = _token(db, club["admin"], {"protocols": {"mask_names": False}})
    principal = _assistant(db, club["admin"])
    for query in ("ENTWURF-INHALT", "FREMDER-INHALT", "VERTRAULICH-INHALT"):
        assert _payload(_call(db, token, "protocol_search", {"query": query}))["treffer"] == [], query
        result = _run(db, principal, "protocol_search", {"query": query})
        assert result.outcome == "ok" and _payload(result)["treffer"] == [], query
    # Unter der Werkzeug-Rolle hält die RESTRICTIVE-Policy vertrauliche Zeilen zusätzlich fern
    from app.core.tenant_scope import bind_tenant_scope
    from tests.test_claude_access_tool_context import _tool_role

    # IDs vorher lesen: unter der Werkzeug-Rolle ist das vertrauliche Protokoll selbst unsichtbar
    # (RESTRICTIVE-Policy auf protocol, 1620) - ein Nachladen des ORM-Objekts fände es nicht
    secret_id, final_id = secret.id, club["final"].id
    bind_tenant_scope(db, club["tenant"].id)
    try:
        with _tool_role(db):
            seen = db.scalar(text("SELECT count(*) FROM protocol_search_doc WHERE protocol_id = :p"), {"p": secret_id})
            visible = db.scalar(text("SELECT count(*) FROM protocol_search_doc WHERE protocol_id = :p"), {"p": final_id})
            hidden = db.scalar(text("SELECT count(*) FROM protocol WHERE id = :p"), {"p": secret_id})
    finally:
        bind_tenant_scope(db, None)
    assert seen == 0 and visible == 1 and hidden == 0


def test_protocol_search_respects_template_filter_of_the_connection(db, club):  # noqa: F811
    token = _token(db, club["anna"], {"protocols": {"template_ids": [str(club["template_b"].public_id)], "mask_names": False}})
    assert _payload(_call(db, token, "protocol_search", {"query": "lager"}))["treffer"] == []


def test_protocol_search_with_masking_rejects_names_and_resolves_placeholders(db, club):  # noqa: F811
    token = _token(db, club["anna"], {"protocols": {}})
    refused = _call(db, token, "protocol_search", {"query": "Anna"})
    assert refused.outcome == "denied" and refused.reason == "query_names"
    principal = _assistant(db, club["anna"])
    hit = _payload(_run(db, principal, "protocol_search", {"query": "lager"}))["treffer"][0]
    assert "Anna" not in hit["auszug"] and "Muster" not in hit["auszug"] and "[Person " in hit["auszug"]
    # Gesendeter Platzhalter derselben Frage (ANON, sichtbar «[Person n]») löst hocX zum Namen auf
    label = principal.mask(db, "Anna Muster")
    assert label.startswith("[Person ")
    found = _payload(_run(db, principal, "protocol_search", {"query": label}))["treffer"]
    assert found and label in found[0]["auszug"]
    # Auch ohne Klammern (Werkzeugargument)
    assert _payload(_run(db, principal, "protocol_search", {"query": label.strip("[]")}))["treffer"]
    assert principal.unmask(found[0]["auszug"]).startswith("Anna Muster")


def test_protocol_search_parity_and_paging(db, club):  # noqa: F811
    token = _token(db, club["anna"], {"protocols": {}})
    connector = {hit["protokoll"]["id"] for hit in _payload(_call(db, token, "protocol_search", {"query": "lager"}))["treffer"]}
    assistant = {hit["protokoll"]["id"] for hit in _payload(_run(db, _assistant(db, club["anna"]), "protocol_search", {"query": "lager"}))["treffer"]}
    assert connector == assistant == {str(club["final"].public_id)}
    page = _payload(_call(db, token, "protocol_search", {"query": "lager", "limit": 1}))
    assert page["next_cursor"] == "1"


# ── Pendenzen: Textsuche und Personenfilter (KI-Evaluation 1.17) ───────────


def test_todos_list_query_and_assignee_without_masking(db, areas):  # noqa: F811
    token = _token(db, areas["anna"], {"todos": {"only_open": False, "mask_names": False}})
    final, free = str(areas["todo_final"].public_id), str(areas["todo_free"].public_id)
    # Aufgabe, Beschreibung und Tags; Gross/klein und Akzente egal; nie Entwurf oder fremder Mandant
    data = _payload(_call(db, token, "todos_list", {"query": "ZELT"}))
    assert [item["id"] for item in data["pendenzen"]] == [final] and data["zahlen"]["insgesamt"] == 1
    assert [item["id"] for item in _payload(_call(db, token, "todos_list", {"query": "lager"}))["pendenzen"]] == [final]
    assert [item["id"] for item in _payload(_call(db, token, "todos_list", {"query": "kasse prufen"}))["pendenzen"]] == [free]
    areas["todo_free"].notes = "Belege im Ordner Rechnungswesen"
    db.flush()
    hit = _payload(_call(db, token, "todos_list", {"query": "rechnungswesen"}))["pendenzen"]
    assert [item["id"] for item in hit] == [free] and "Rechnungswesen" in hit[0]["beschreibung"]
    for query in ("ENTWURF-AUFGABE", "FREMDE-AUFGABE"):
        assert _payload(_call(db, token, "todos_list", {"query": query}))["pendenzen"] == []
    # Personenfilter ohne Maskierung: Name einer Person des Mandanten
    assert [item["id"] for item in _payload(_call(db, token, "todos_list", {"assignee": "Anna Muster"}))["pendenzen"]] == [final]
    unknown = _payload(_call(db, token, "todos_list", {"assignee": "Niemand Unbekannt"}))
    assert unknown["pendenzen"] == [] and unknown["zahlen"]["insgesamt"] == 0 and "hinweis" in unknown
    # Zähler von hocX über die Seite hinaus
    page = _payload(_call(db, token, "todos_list", {"limit": 1}))
    assert len(page["pendenzen"]) == 1 and page["zahlen"]["insgesamt"] == 3


def test_todos_list_assignee_only_as_placeholder_with_masking(db, areas):  # noqa: F811
    token = _token(db, areas["anna"], {"todos": {"only_open": False}})
    refused = _call(db, token, "todos_list", {"query": "Anna"})
    assert refused.outcome == "denied" and refused.reason == "query_names"
    principal = _assistant(db, areas["anna"])
    # Klarname im Filter: keine Treffer, keine Ablehnung (kein Orakel gegenüber dem Anbieter)
    by_name = _run(db, principal, "todos_list", {"assignee": "Anna Muster"})
    assert _payload(by_name)["pendenzen"] == [] and "Anna" not in by_name.text
    assert _payload(_run(db, principal, "todos_list", {"query": "Anna"}))["pendenzen"] == []
    # Gesendeter Platzhalter der Frage: hocX löst ihn auf
    label = principal.mask(db, "Anna Muster")
    for value in (label, label.strip("[]")):
        result = _run(db, principal, "todos_list", {"assignee": value})
        data = _payload(result)
        assert [item["id"] for item in data["pendenzen"]] == [str(areas["todo_final"].public_id)]
        assert data["pendenzen"][0]["zustaendig"] == [label] and "Anna" not in result.text
    # Nie gesendeter Platzhalter: nichts
    assert _payload(_run(db, principal, "todos_list", {"assignee": "[Person 99]"}))["pendenzen"] == []
    # Textsuche mit Platzhalter (Aufgabe «Anna Muster bestellt das Zelt»)
    found = _payload(_run(db, principal, "todos_list", {"query": f"{label} zelt"}))["pendenzen"]
    assert [item["id"] for item in found] == [str(areas["todo_final"].public_id)]


# ── Dateitexte ───────────────────────────────────────────────────────────


def test_file_text_search_uses_file_rules(db, areas):  # noqa: F811
    token = _token(db, areas["anna"], {"files": {"mask_names": False}})
    hits = _payload(_call(db, token, "file_text_search", {"query": "lager"}))["treffer"]
    assert [hit["datei"]["id"] for hit in hits] == [str(areas["document"].public_id)]
    assert "Lager" in hits[0]["auszug"]
    # Cloud-Import (standardmässig gesperrt) und fremder Mandant nie
    for query in ("AUS-GOOGLE", "FREMD"):
        assert _payload(_call(db, token, "file_text_search", {"query": query}))["treffer"] == []
    # Stufe je Datei: vertraulich nie
    areas["document"].classification = CONFIDENTIAL
    db.flush()
    assert _payload(_call(db, token, "file_text_search", {"query": "lager"}))["treffer"] == []
    assert _payload(_run(db, _assistant(db, areas["anna"]), "file_text_search", {"query": "lager"}))["treffer"] == []


def test_file_text_search_pages_visible_hits_past_many_hidden_ones(db, areas):  # noqa: F811
    """EN-03 (1.19): die Rechte gelten in der Abfrage, erst danach offset/limit - viele nicht sichtbare
    Treffer (vertraulich, fremder Mandant) verdrängen keine sichtbaren, die Seiten sind lückenlos."""
    from tests.test_claude_access_areas import _document

    tenant_id, other_id = areas["document"].tenant_id, areas["foreign_document"].tenant_id
    visible = []
    for number in range(5):
        visible.append(str(_document(db, tenant_id, f"reglement-{number}.pdf", f"Hüttenreglement Teil {number}").public_id))
        for hidden in range(15):
            _document(db, tenant_id, f"geheim-{number}-{hidden}.pdf", "Hüttenreglement Vorstand").classification = CONFIDENTIAL
            _document(db, other_id, f"fremd-{number}-{hidden}.pdf", "Hüttenreglement fremd")
    db.flush()
    token = _token(db, areas["anna"], {"files": {"mask_names": False}})
    seen, cursor = [], None
    for _page in range(5):
        data = _payload(_call(db, token, "file_text_search", {"query": "Hüttenreglement", "limit": 2, **({"cursor": cursor} if cursor else {})}))
        seen += [hit["datei"]["id"] for hit in data["treffer"]]
        cursor = data["next_cursor"]
        if not cursor:
            break
    assert sorted(seen) == sorted(visible) and len(seen) == len(set(seen))
    # Teilwort (Trigramm-Index): «reglement» mitten im Wort
    hits = _payload(_call(db, token, "file_text_search", {"query": "reglement", "limit": 10}))["treffer"]
    assert sorted(hit["datei"]["id"] for hit in hits) == sorted(visible)


def test_file_text_search_assistant_masks_excerpt(db, areas):  # noqa: F811
    hit = _payload(_run(db, _assistant(db, areas["anna"]), "file_text_search", {"query": "lager"}))["treffer"][0]
    assert "Anna" not in hit["auszug"] and "Anna" not in hit["datei"]["name"]


def test_file_get_text_chunk_fits_the_assistant_budget(db, areas):  # noqa: F811
    from app.claude_access.sources import files as file_source

    long_text = "Lager " * 3000
    original = file_source.text_of
    file_source.text_of = lambda db, principal, stored_file: file_source.FileText(status="ok", text=long_text, total_chars=len(long_text))
    try:
        result = _run(db, _assistant(db, areas["anna"]), "file_get_text", {"file_id": str(areas["document"].public_id)})
    finally:
        file_source.text_of = original
    data = _payload(result)
    assert result.outcome == "ok" and data["next_offset"] is not None and data["next_offset"] <= 6_000
    assert "[… gekürzt" not in result.text


# ── Anwesenheit und Statistik ────────────────────────────────────────────


def _attendance(db, event, person, *, rsvp=None, status=None):
    db.add(EventAttendance(tenant_id=event.tenant_id, event_id=event.id, participant_id=person.id if person else None,
                           participant_name_snapshot=person.first_name if person else "Gast", rsvp=rsvp, status=status))
    db.flush()


def test_attendance_stats_counts_only_visible_events(db, areas):  # noqa: F811
    camp = areas["camp"]
    camp.attendance_enabled = True
    _attendance(db, camp, areas["anna"], rsvp="accepted", status="present")
    _attendance(db, camp, areas["admin"], rsvp="declined", status="excused")
    _attendance(db, camp, areas["reader"])
    secret = make_event(db, areas["tenant"].id, title="Geheimes Treffen", event_date=date(2026, 7, 12))
    secret.attendance_enabled = True
    secret.classification = CONFIDENTIAL
    _attendance(db, secret, areas["anna"], rsvp="accepted")
    db.flush()
    token = _token(db, areas["anna"], {"events": {}})
    for result in (_call(db, token, "attendance_stats", {"date_from": "2026-01-01"}),
                   _run(db, _assistant(db, areas["anna"]), "attendance_stats", {"date_from": "2026-01-01"})):
        data = _payload(result)
        assert data["zahlen"]["termine"] == 1
        assert {k: data["zahlen"][k] for k in ("eingeladen", "zugesagt", "abgemeldet", "offen", "anwesend", "entschuldigt")} == {
            "eingeladen": 3, "zugesagt": 1, "abgemeldet": 1, "offen": 1, "anwesend": 1, "entschuldigt": 1}
        assert data["zahlen"]["quote_zugesagt_prozent"] == 33.3
        assert [event["id"] for event in data["termine"]] == [str(camp.public_id)]
        # Je Monat ein eigener Block; der vertrauliche Termin zählt nie
        assert [(month["monat"], month["zahlen"]["eingeladen"]) for month in data["je_monat"]] == [("2026-07", 3)]
        assert "Geheimes" not in result.text and "Anna" not in result.text


def test_stats_overview_counts_protocol_attendance_own_row_only(db, club):  # noqa: F811
    element = make_protocol_element(db, club["final"].id, sort_index=3, section_name="Anwesenheit")
    entries = [{"participant_id": club["anna"].id, "participant_name": "Anna Muster", "status": "present"},
               {"participant_id": club["admin"].id, "participant_name": "Vera Vorstand", "status": "excused"},
               {"participant_name": "Gast Gustav", "status": "late"}]
    make_protocol_element_block(db, element.id, {"attendance_entries": entries}, element_type_code="attendance")
    token = _token(db, club["anna"], {"protocols": {}})
    for result in (_call(db, token, "stats_overview", {"year": 2026}), _run(db, _assistant(db, club["anna"]), "stats_overview", {"year": 2026})):
        data = _payload(result)
        assert data["zahlen"]["protokolle"] == 2  # V-1 und L-1 (abgeschlossen), nie der Entwurf
        assert data["zahlen"]["anwesenheit"] == {"anwesend": 1, "verspaetet": 1, "entschuldigt": 1, "abwesend": 0, "total": 3,
                                                 "quote_anwesend_prozent": 66.7}
        assert data["je_monat"][0]["monat"] == "2026-03"
        # Ohne reports.personal nur die eigene Zeile, als Platzhalter
        assert data["je_person_sichtbar"] == "nur_eigene" and len(data["je_person"]) == 1
        # Connector «Person 1», Assistent (ANON) «[Person 1]»
        assert data["je_person"][0]["person"].lstrip("[").startswith("Person")
        # Zahlen der fragenden Person («ich») im Zahlenblock, je Person und je Monat je ein eigener Block
        assert data["zahlen"]["ich"] == {"anwesend": 1, "verspaetet": 0, "entschuldigt": 0, "abwesend": 0, "total": 1,
                                         "quote_anwesend_prozent": 100.0}
        assert data["je_person"][0]["ich"] is True and data["je_person"][0]["zahlen"]["anwesend"] == 1
        assert data["je_monat"][0]["zahlen"]["total"] == 3
        for name in ("Anna", "Vera", "Gustav"):
            assert name not in result.text


# ── Listen ───────────────────────────────────────────────────────────────


def _material_list(db, club):  # noqa: F811
    definition = make_list_definition(db, club["tenant"].id, name="Material", first_title="Gegenstand", second_title="E-Mail",
                                      extra_columns=[("Verantwortlich", "participant"), ("Preis", "number"), ("Geburtsdatum", "date")])
    columns = {column.title: column for column in definition.columns}
    columns["Preis"].config_json = {"unit": "CHF"}
    db.flush()
    make_list_entry(db, definition.id, values={
        columns["Gegenstand"].key: {"text_value": "Zelt von Anna Muster"},
        columns["E-Mail"].key: {"text_value": "anna@example.com"},
        columns["Verantwortlich"].key: {"participant_id": club["anna"].id},
        columns["Preis"].key: {"number_value": 120},
        columns["Geburtsdatum"].key: {"date_value": "2001-02-03"},
    })
    return definition


def test_lists_only_for_the_assistant_with_read_proof(db, club):  # noqa: F811
    definition = _material_list(db, club)
    writer = _assistant(db, club["anna"])
    assert "meetings.edit" in writer.read_proofs and "meetings.edit" not in writer.user.permissions
    found = _payload(_run(db, writer, "lists_search", {"query": "mate"}))["listen"]
    assert found == [{"id": str(definition.public_id), "name": "Material", "eintraege": 1,
                      "quelle": {"titel": "Material", "datum": None, "pfad": f"/lists?open={definition.public_id}", "kennung": "q1"}}]
    result = _run(db, writer, "list_get", {"list_id": str(definition.public_id)})
    data = _payload(result)
    assert [column["titel"] for column in data["spalten"]] == ["Gegenstand", "Verantwortlich", "Preis"]
    assert data["spalten_ausgelassen"] == 2 and data["eintraege_gesamt"] == 1
    cells = list(data["eintraege"][0]["werte"].values())
    # ANON: Geldbetrag geht nur als Platzhalter hinaus, hocX setzt ihn in der Antwort wieder ein
    assert {"typ": "zahl", "wert": "[Betrag 1]", "einheit": None, "betrag": True} in cells
    assert writer.unmask("Kosten: [Betrag 1]") == "Kosten: CHF 120"
    person = next(cell for cell in cells if cell["typ"] == "person")
    assert person["wert"].startswith("[Person ")
    for secret in ("Anna", "anna@example.com", "2001-02-03"):
        assert secret not in result.text
    # Leser ohne meetings.edit: wie die App kein Zugriff
    reader = _run(db, _assistant(db, club["reader"]), "list_get", {"list_id": str(definition.public_id)})
    assert reader.outcome == "denied" and reader.reason == "permission_missing"
    # Connector: Werkzeug gibt es dort nicht
    token = _token(db, club["anna"], {"protocols": {}})
    assert _call(db, token, "lists_search", {}).reason == "unknown_tool"


def test_list_get_foreign_list_is_not_found(db, club):  # noqa: F811
    foreign = make_list_definition(db, club["other"].id, name="Fremd")
    result = _run(db, _assistant(db, club["anna"]), "list_get", {"list_id": str(foreign.public_id)})
    assert result.outcome == "denied" and result.reason == "not_found"


# ── Nachträge Security-Review ────────────────────────────────────────────


def test_session_notes_section_is_not_indexed(db, club):  # noqa: F811
    element = make_protocol_element(db, club["final"].id, sort_index=9, section_name="Sitzungsnotizen")
    make_protocol_text(db, make_protocol_element_block(db, element.id, {}, element_type_code="text").id, "NOTIZ-NUR-INTERN")
    token = _token(db, club["anna"], {"protocols": {"mask_names": False}})
    assert _payload(_call(db, token, "protocol_search", {"query": "NOTIZ-NUR-INTERN"}))["treffer"] == []


def test_masked_search_rejects_name_fragments(db, club):  # noqa: F811
    token = _token(db, club["anna"], {"protocols": {}})
    for query in ("Mus", "uster", "vorst"):
        result = _call(db, token, "protocol_search", {"query": query})
        assert result.outcome == "denied" and result.reason == "query_names", query
    # Ohne Maskierung frei
    open_token = _token(db, club["anna"], {"protocols": {"mask_names": False}})
    assert _payload(_call(db, open_token, "protocol_search", {"query": "Mus"}))["treffer"]


def test_list_event_titles_follow_event_visibility(db, club):  # noqa: F811
    open_event = make_event(db, club["tenant"].id, title="Offenes Lager", event_date=date(2026, 8, 1))
    secret = make_event(db, club["tenant"].id, title="Geheimer Anlass", event_date=date(2026, 8, 2))
    secret.classification = CONFIDENTIAL
    definition = make_list_definition(db, club["tenant"].id, name="Anlässe", first_title="Anlass", first_type="event", second_title=None)
    key = definition.columns[0].key
    make_list_entry(db, definition.id, values={key: {"event_id": open_event.id}})
    make_list_entry(db, definition.id, sort_index=1, values={key: {"event_id": secret.id}})
    result = _run(db, _assistant(db, club["anna"]), "list_get", {"list_id": str(definition.public_id)})
    values = [list(entry["werte"].values())[0]["wert"] for entry in _payload(result)["eintraege"]]
    assert values == ["Offenes Lager", None] and "Geheimer" not in result.text


def test_connector_role_reads_only_count_columns_of_attendance(db):
    has = lambda column: db.execute(text("SELECT has_column_privilege('hocx_connector', 'event_attendance', :c, 'SELECT')"),  # noqa: E731
                                    {"c": column}).scalar()
    assert has("rsvp") and has("status")
    assert not has("participant_name_snapshot") and not has("rsvp_by") and not has("status_by")
    assert not db.execute(text("SELECT has_table_privilege('hocx_connector', 'event_attendance_reason', 'SELECT')")).scalar()
    assert not db.execute(text("SELECT has_table_privilege('hocx_app', 'protocol_search_doc', 'INSERT')")).scalar()


# ── 1.18: Sortierrichtung Protokolle und Textsuche Pendenzen ────────────────


def test_protocols_list_order_newest_or_oldest(db, club):  # noqa: F811
    """order=oldest dreht die Reihenfolge nach Sitzungsdatum um - «ältestes Protokoll» ist dann der
    erste Treffer (Mangel aus dem echten Betrieb)."""
    token = _token(db, club["admin"], {"protocols": {}})
    newest = [row["datum"] for row in _payload(_call(db, token, "protocols_list"))["protokolle"]]
    oldest = [row["datum"] for row in _payload(_call(db, token, "protocols_list", {"order": "oldest"}))["protokolle"]]
    assert len(newest) >= 2 and sorted(set(newest)) == sorted(set(oldest))
    assert newest == sorted(newest, reverse=True) and oldest == sorted(oldest)
    assert oldest[0] == newest[-1] and oldest[-1] == newest[0]
    # Ungültige Richtung wird abgewiesen (Literal)
    assert _call(db, token, "protocols_list", {"order": "egal"}).reason == "invalid_arguments"


def test_todos_list_query_filters_task_text(db, areas):  # noqa: F811
    """query sucht im Aufgabentext (Mangel «nichts gefunden»/«wurde X reserviert»)."""
    # Anna sieht ihre Protokoll- und freien Pendenzen; ohne Maskierung steht der Klartext im Aufgabentext
    _row, plain, _ = _connection(db, areas["anna"], {"todos": {"only_open": False, "mask_names": False}})
    tasks = lambda result: {item["aufgabe"] for item in _payload(result)["pendenzen"]}  # noqa: E731
    assert tasks(_call(db, plain, "todos_list", {"query": "Zelt"})) == {"Anna Muster bestellt das Zelt"}
    assert tasks(_call(db, plain, "todos_list", {"query": "Kasse"})) == {"Kasse prüfen"}
    assert _payload(_call(db, plain, "todos_list", {"query": "gibtsnicht"}))["pendenzen"] == []


def test_todos_query_resolves_placeholders_blocks_names_under_masking(db, areas):  # noqa: F811
    """Wie protocol_search: bei Namensmaskierung ist ein Themenwort erlaubt, ein geratener Klarname aber
    nicht (resolve_query, kein Orakel über die Treffer)."""
    _row, masked, _ = _connection(db, areas["anna"], {"todos": {"only_open": False}})
    # Themenwort trifft, der Aufgabentext der Antwort ist maskiert (kein Klarname)
    hits = _payload(_call(db, masked, "todos_list", {"query": "Zelt"}))["pendenzen"]
    assert len(hits) == 1 and "Zelt" in hits[0]["aufgabe"] and "Anna" not in hits[0]["aufgabe"]
    # Klarname im Suchtext: der Connector lehnt ab (query_names), nie ein Treffer über einen geratenen Namen
    assert _call(db, masked, "todos_list", {"query": "Anna"}).reason == "query_names"


def test_list_get_query_searches_only_shown_text_columns(db, club):  # noqa: F811
    """1.19: list_get mit query liefert nur passende Einträge; ausgeblendete Spalten (E-Mail) durchsucht hocX nie
    (sonst ein Orakel über Kontaktangaben)."""
    definition = _material_list(db, club)
    writer = _assistant(db, club["anna"])
    hit = _payload(_run(db, writer, "list_get", {"list_id": str(definition.public_id), "query": "Zelte"}))
    assert hit["treffer_suche"] == 1 and len(hit["eintraege"]) == 1 and hit["eintraege_gesamt"] == 1
    none = _payload(_run(db, writer, "list_get", {"list_id": str(definition.public_id), "query": "example"}))
    assert none["treffer_suche"] == 0 and none["eintraege"] == [] and "hinweis" in none
