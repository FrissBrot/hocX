"""KI-Assistent: «Meine Aufgaben/Abgaben» (hocX 1.19, QW10) und Firmen-/Sponsorennamen als Platzhalter (A14).

- ``todos_list`` gibt Pendenzen aus Abgaben mit dem Feld ``abgabe`` aus (Titel, Anlass, Art, Frist), Filter
  ``only_submissions``.
- Bezeichnungen der Einträge von Listen, aus denen Abgaben entstehen, kennt ANON
  (``load_known_entities``): sie gehen als ``[Eintrag n]`` an den Anbieter - im Pendenzentitel wie in der Liste -
  und kommen in der Antwort wieder zurück.
"""
from __future__ import annotations

import json
from datetime import date

from app.assistant import service
from app.claude_access.anon import load_known_entities
from app.models.entities import SubmissionAssignment
from tests.factories import make_list_definition, make_list_entry, make_protocol_todo
from tests.test_assistant_a2 import ROUTER_DATA, _final, _ready, _sent, _tool_text, _user, fake_provider, tool_phase_in_test_session  # noqa: F401
from tests.test_claude_access import club, connector_settings  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import areas  # noqa: F401 - Fixture

SPONSORS = ("Bäckerei Hubacher", "Garage Zollinger")


def _data(text: str):
    from tests.assistant_eval.harness import tool_json

    data = tool_json(text)
    assert data is not None, text[:500]
    return data


def _sponsoring(db, areas, *, deadline=date(2027, 1, 31)):
    tenant, anna = areas["tenant"], areas["anna"]
    definition = make_list_definition(db, tenant.id, name="Sponsoring", first_title="Firma")
    column = definition.columns[0]
    for name in SPONSORS:
        make_list_entry(db, definition.id, values={column.key: {"text_value": name}})
    assignment = SubmissionAssignment(tenant_id=tenant.id, title="Inserat", public_slug="inserat-qw10", source_type="list",
                                      list_definition_id=definition.id, deadline=deadline, access_mode="internal")
    db.add(assignment)
    db.flush()
    todos = []
    for index, name in enumerate(SPONSORS):
        todo = make_protocol_todo(db, None, task=f"Inserat: {name}", tenant_id=tenant.id)
        todo.submission_assignment_id, todo.element_ref = assignment.id, f"list-{index}"
        todo.assigned_participant_id, todo.due_date = anna.id, deadline
        todos.append(todo)
    other = make_protocol_todo(db, None, task="Zelte flicken", tenant_id=tenant.id)
    other.assigned_participant_id = anna.id
    db.flush()
    return definition, todos


def test_known_entities_hold_list_entries_with_submissions(db, areas):  # noqa: F811
    _sponsoring(db, areas)
    material = make_list_definition(db, areas["tenant"].id, name="Material", first_title="Gegenstand",
                                    extra_columns=[("Verantwortlich", "participant")])
    make_list_entry(db, material.id, values={material.columns[0].key: {"text_value": "Grosses Zelt"}})
    entries = load_known_entities(db, areas["tenant"].id).entries
    assert set(SPONSORS) <= set(entries)
    # Liste ohne Abgabe (auch mit Verantwortlichen-Spalte): bleibt lesbar und durchsuchbar (Entscheid A14 b, nicht c)
    assert "Grosses Zelt" not in entries


def test_my_submissions_with_fields_and_sponsors_as_placeholders(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    _sponsoring(db, areas)
    seen = {}

    def answer(request):
        data = _data(_tool_text(request))
        seen["data"] = data
        rows = data["pendenzen"]
        sponsors = ", ".join(row["abgabe"]["anlass"] for row in rows)
        return _final(f"Du musst {sponsors} anfragen, Inserat bis 31.01.2027.", sources=[rows[0]["quelle"]["kennung"]])

    fake_provider.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "todos", "search_de": "Sponsoren Inserat"})]}
    fake_provider.tool_replies = [[("todos_list", {"only_mine": True, "status": "open", "only_submissions": True})], answer]
    result = service.ask(db, _user(db, anna), question="Welche Sponsoren muss ich anfragen und bis wann muss ich das Inserat abgeben?",
                         area="todos", locale="de")
    assert result.kind == "data_answer", result
    rows = seen["data"]["pendenzen"]
    assert len(rows) == 2 and all(row["abgabe"]["titel"] == "Inserat" and row["abgabe"]["art"] == "Listeneintrag" for row in rows)
    assert all(row["abgabe"]["frist"] == "2027-01-31" and row["abgabe"]["anlass"].startswith("[Eintrag ") for row in rows)
    assert "Zelte flicken" not in json.dumps(seen["data"])  # only_submissions
    sent = _sent(fake_provider)
    for name in SPONSORS + ("Hubacher", "Zollinger"):
        assert name not in sent, name
    # hocX setzt die Namen in der Antwort wieder ein
    assert all(name in result.text for name in SPONSORS), result.text


def test_list_get_masks_entries_of_lists_with_submissions(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    definition, _todos = _sponsoring(db, areas)
    seen = {}

    def answer(request):
        seen["text"] = _tool_text(request)
        return _final("", found=False)

    fake_provider.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "lists", "search_de": "Sponsoring"})]}
    fake_provider.tool_replies = [[("list_get", {"list_id": str(definition.public_id)})], answer]
    service.ask(db, _user(db, anna), question="Wer steht auf der Liste Sponsoring?", area="lists", locale="de")
    assert "[Eintrag " in seen["text"] and not any(name in seen["text"] for name in SPONSORS)


def test_known_entries_survive_deactivation_and_renaming(db, areas):  # noqa: F811
    """Review: erledigte Pendenzen bleiben als Verlauf - ihr Anlass bleibt maskiert, auch wenn die Liste
    deaktiviert oder der Eintrag umbenannt wurde; Personen behalten bei gleichem Namen ihren Personen-Platzhalter."""
    from app.claude_access.anon import Pseudonymizer

    definition, todos = _sponsoring(db, areas)
    definition.is_active = False
    todos[0].task = "Inserat: Metzgerei Altname"
    db.flush()
    known = load_known_entities(db, areas["tenant"].id)
    assert "Metzgerei Altname" in known.entries and "Bäckerei Hubacher" in known.entries
    anon = Pseudonymizer(known=known)
    sent = anon.outgoing("Metzgerei Altname und Anna Muster, Muster und Zeltvermietung")
    assert "Altname" not in sent and "Anna" not in sent and "[Person" in sent and "Zeltvermietung" in sent
    assert not anon.is_name_fragment("Zelt") and anon.is_name_fragment("Hubacher")
