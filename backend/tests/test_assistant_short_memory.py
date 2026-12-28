"""Kurzgedächtnis für Folgefragen ohne Verlauf (hocX 1.19, Entscheid A6).

- Ohne Verlauf der Organisation: Nachfrage im selben Fenster (``follow_up``) bekommt die letzten Paare als
  Kontext - pseudonymisiert (ANON), eingesetzte Werte nur als «[Angabe]».
- Nie in der Datenbank (keine Unterhaltung/Nachricht), im Redis nur verschlüsselt und mit Ablauf 30 Minuten.
- Ohne ``follow_up`` (neues Fenster) kein Kontext, das Gedächtnis wird verworfen.
- Nur die Person selbst (Mandant UND Person); vertrauliche Paare nur mit neuer Bestätigung.
"""
from __future__ import annotations

from sqlalchemy import select

from app.assistant import history
from app.models import AssistantConversation, AssistantMessage
from tests.test_assistant_a2 import _ready, _sent, _user, fake_provider, tool_phase_in_test_session  # noqa: F401
from tests.test_assistant_history import _ask_camp
from tests.test_claude_access import club, connector_settings  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import areas  # noqa: F401 - Fixture


def _ask(db, fake, user, question: str, *, follow_up: bool):
    from app.assistant import service

    original = service.ask

    def ask(db_, user_, **kwargs):
        return original(db_, user_, **kwargs, follow_up=follow_up)

    service.ask = ask
    try:
        return _ask_camp(db, fake, user, question=question)
    finally:
        service.ask = original


def test_follow_up_without_history_uses_short_memory(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    user = _user(db, anna)
    history.memory_forget(tenant.id, anna.id)
    first = _ask(db, fake_provider, user, "Was ist im Juli los?", follow_up=False)
    assert first.kind == "data_answer" and "Anna Muster" in first.text
    # Nie in der Datenbank
    assert db.scalar(select(AssistantMessage.id).where(AssistantMessage.tenant_id == tenant.id)) is None
    assert db.scalar(select(AssistantConversation.id).where(AssistantConversation.tenant_id == tenant.id)) is None
    # Im Redis nur verschlüsselt, mit Ablauf
    client = history._memory_client()
    key = history._memory_key(tenant.id, anna.id)
    raw = client.get(key)
    assert raw and "Juli" not in raw and "Anna" not in raw
    assert 0 < client.ttl(key) <= history.MEMORY_TTL_SECONDS

    fake_provider.requests.clear()
    fake_provider.tool_requests.clear()
    _ask(db, fake_provider, user, "Und wo findet es statt?", follow_up=True)
    sent = _sent(fake_provider)
    assert "BISHERIGE UNTERHALTUNG" in sent and "Was ist im Juli los?" in sent
    assert "Anna Muster" not in sent and history.INSERTED_PLACEHOLDER in sent


def test_new_window_has_no_context_and_forgets(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    user = _user(db, anna)
    history.memory_forget(tenant.id, anna.id)
    _ask(db, fake_provider, user, "Was ist im Juli los?", follow_up=False)
    fake_provider.requests.clear()
    fake_provider.tool_requests.clear()
    _ask(db, fake_provider, user, "Und wo findet es statt?", follow_up=False)
    assert "BISHERIGE UNTERHALTUNG" not in _sent(fake_provider)
    # Das Fenster begann neu: nur das letzte Paar ist gemerkt
    assert [question for question, _answer in history.memory_context(tenant.id, anna.id, include_confidential=False).pairs] == [
        "Und wo findet es statt?"]


def test_only_the_same_person_and_tenant(db, areas, fake_provider):  # noqa: F811
    tenant, anna, admin = areas["tenant"], areas["anna"], areas["admin"]
    _ready(db, tenant, anna)
    for person in (anna, admin):
        history.memory_forget(tenant.id, person.id)
    _ask(db, fake_provider, _user(db, anna), "Was ist im Juli los?", follow_up=False)
    assert history.memory_context(tenant.id, admin.id, include_confidential=False).pairs == []
    assert history.memory_context(areas["other"].id, anna.id, include_confidential=False).pairs == []
    assert len(history.memory_context(tenant.id, anna.id, include_confidential=False).pairs) == 1


def test_confidential_pairs_need_a_new_confirmation():
    tenant_id, user_id = 987654, 123456
    history.memory_forget(tenant_id, user_id)
    history.memory_remember(tenant_id, user_id, question="Geheim?", payload={"text": "Vertrauliche Antwort"}, confidential=True)
    history.memory_remember(tenant_id, user_id, question="Offen?", payload={"text": "Normale Antwort"}, confidential=False)
    plain = history.memory_context(tenant_id, user_id, include_confidential=False)
    assert plain.pairs == [("Offen?", "Normale Antwort")] and plain.withheld == 1 and plain.bind.startswith("mem:")
    confirmed = history.memory_context(tenant_id, user_id, include_confidential=True)
    assert len(confirmed.pairs) == 2
    history.memory_forget(tenant_id, user_id)


def test_at_most_three_pairs_and_inserted_values_masked():
    tenant_id, user_id = 987655, 123457
    history.memory_forget(tenant_id, user_id)
    for index in range(5):
        history.memory_remember(tenant_id, user_id, question=f"Frage {index}",
                              payload={"segments": [{"text": "Zuständig: ", "inserted": False}, {"text": "Anna Muster", "inserted": True}]},
                              confidential=False)
    pairs = history.memory_context(tenant_id, user_id, include_confidential=False).pairs
    assert [question for question, _ in pairs] == ["Frage 2", "Frage 3", "Frage 4"]
    assert all("Anna" not in answer and history.INSERTED_PLACEHOLDER in answer for _, answer in pairs)
    history.memory_forget(tenant_id, user_id)


def test_entries_bound_to_person_encrypted_and_filtered_by_area():
    """Review: Klartext im Redis wird verworfen, ein umkopierter Eintrag gilt nicht für eine andere Person,
    Paare aus einem entzogenen Bereich gehen nicht mehr mit, Einträge bleiben klein."""
    import json

    tenant_id, user_id, other = 987656, 123458, 123459
    for person in (user_id, other):
        history.memory_forget(tenant_id, person)
    client = history._memory_client()
    client.set(history._memory_key(tenant_id, user_id), json.dumps([{"q": "x", "a": "y", "t": tenant_id, "u": user_id}]), ex=60)
    assert history.memory_context(tenant_id, user_id, include_confidential=False).pairs == []
    history.memory_remember(tenant_id, user_id, question="Wann?", payload={"text": "Am Montag"}, confidential=False, areas=["events"])
    client.set(history._memory_key(tenant_id, other), client.get(history._memory_key(tenant_id, user_id)), ex=60)
    assert history.memory_context(tenant_id, other, include_confidential=False).pairs == []
    assert history.memory_context(tenant_id, user_id, include_confidential=False, areas=frozenset({"events"})).pairs
    assert history.memory_context(tenant_id, user_id, include_confidential=False, areas=frozenset({"todos"})).pairs == []
    history.memory_remember(tenant_id, user_id, question="ä" * 5000, payload={"text": "ö" * 5000}, confidential=False)
    assert len(client.get(history._memory_key(tenant_id, user_id))) <= history.MEMORY_MAX_BYTES
    for person in (user_id, other):
        history.memory_forget(tenant_id, person)


def test_pair_from_tool_without_objects_drops_when_area_is_withdrawn(db, areas, fake_provider):  # noqa: F811
    """Werkzeuge ohne Objekte (Zahlen wie todo_stats, Finanzen, Personen) - das Paar hängt an den
    Bereichen der benutzten Werkzeuge (wie ``still_visible`` im Verlauf); nach Entzug des Bereichs geht es nicht mehr mit."""
    import json
    import re

    from app.assistant import service, settings_service
    from tests.test_assistant_a2 import ROUTER_DATA, _final, _tool_text

    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    user = _user(db, anna)
    history.memory_forget(tenant.id, anna.id)

    def answer(request):
        card = re.search(r'"zahlen": \{"kennung": "(z\d+)"', _tool_text(request))
        return _final(f"Offen sind {{{card.group(1)}.offen}} Pendenzen.", card=card.group(1))

    fake_provider.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "todos"})]}
    fake_provider.tool_replies = [[("todo_stats", {})], answer]
    first = service.ask(db, user, question="Wie viele Pendenzen sind offen?", area="todos", locale="de")
    assert first.kind == "data_answer", first
    # Die Organisation nimmt «Pendenzen» aus den Datenfragen
    settings_service.set_tenant_data(db, tenant.id, enabled=True, areas=["events"], confidential=False, actor_user_id=anna.id)
    db.flush()
    context = history.memory_context(tenant.id, anna.id, include_confidential=False,
                                     areas=frozenset(settings_service.data_access(db, user).areas) | frozenset({"help"}))
    assert context.pairs == []
    history.memory_forget(tenant.id, anna.id)
