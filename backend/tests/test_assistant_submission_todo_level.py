"""KI-Assistent: Pendenzen aus einem vertraulichen Abgabe-Auftrag erben dessen Stufe.

Pendenzen ohne Protokoll erben die Stufe ihres Abgabe-Auftrags (``notification_classification.todo_levels``).
Der Kanal ``assistant`` liefert ohne Bestätigung höchstens «intern» (K4) - eine Pendenz «<Abgabe>: <Anlass>» eines
vertraulichen Auftrags (und das Feld ``abgabe`` mit dessen Titel, QW10) darf nicht an den Anbieter gehen.
"""
from __future__ import annotations

import json
from datetime import date

from app.assistant import service
from app.models.entities import SubmissionAssignment
from tests.factories import make_list_definition, make_list_entry, make_protocol_todo
from tests.test_assistant_a2 import ROUTER_DATA, _final, _ready, _sent, _tool_text, _user, fake_provider, tool_phase_in_test_session  # noqa: F401
from tests.test_claude_access import club, connector_settings  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import areas  # noqa: F401 - Fixture

SECRET = "Geheimverfahren Kassenrevision"


def _confidential_submission_todo(db, areas):
    tenant, anna = areas["tenant"], areas["anna"]
    definition = make_list_definition(db, tenant.id, name="Revision", first_title="Posten")
    make_list_entry(db, definition.id, values={definition.columns[0].key: {"text_value": "Unterlagen"}})
    assignment = SubmissionAssignment(tenant_id=tenant.id, title=SECRET, public_slug="vertraulich-auftrag", source_type="list",
                                      list_definition_id=definition.id, deadline=date(2027, 1, 31), access_mode="internal",
                                      classification=2)
    db.add(assignment)
    db.flush()
    todo = make_protocol_todo(db, None, task=f"{SECRET}: Unterlagen", tenant_id=tenant.id)
    todo.submission_assignment_id, todo.element_ref = assignment.id, "list-0"
    todo.assigned_participant_id, todo.due_date = anna.id, date(2027, 1, 31)
    plain = make_protocol_todo(db, None, task="Zelte flicken", tenant_id=tenant.id)
    plain.assigned_participant_id = anna.id
    db.flush()
    return todo


def test_todos_list_withholds_todos_of_confidential_submission(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    _confidential_submission_todo(db, areas)
    seen = {}

    def answer(request):
        seen["text"] = _tool_text(request)
        return _final("Du hast offene Pendenzen.", found=True)

    fake_provider.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "todos", "search_de": "Pendenzen"})]}
    fake_provider.tool_replies = [[("todos_list", {"only_mine": True, "status": "open"})], answer]
    service.ask(db, _user(db, anna), question="Welche Pendenzen habe ich offen?", area="todos", locale="de")
    assert "Zelte flicken" in seen["text"]
    assert "Geheimverfahren" not in _sent(fake_provider)
