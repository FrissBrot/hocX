"""KI-Assistent: vertrauliche Dateien (1.19, Befund «Dateien»).

Bis 1.19 deckelte die Dateiliste der Werkzeuge (``ConnectorPhotoScope``) auch den Assistenten hart auf
«intern» (Obergrenze des Connectors). Die stille Nachprüfung fand darum nie vertrauliche Dateien (kein
Angebot «Mit vertraulichen Inhalten fragen»), und eine bestätigte Frage las sie trotzdem nicht. Jetzt:

- ohne Bestätigung: vertrauliche Datei nie beim Anbieter, aber im Angebot (anonymisiert);
- mit Bestätigung (Opt-in der Organisation, App-Stufe «vertraulich» mit MFA): ``file_text_search`` und
  ``file_get_text`` lesen sie, pseudonymisiert über ``policy.emit``;
- ohne Opt-in oder ohne MFA kein Angebot; der Connector sieht sie nie (Obergrenze «intern»).
Die Datenbank-Linie der Rolle ``hocx_assistant`` (Stufe der Werkzeug-Session) prüft
``test_assistant_tool_role.py``."""
from __future__ import annotations

import json
import re

import pytest
from sqlalchemy import text

from app.assistant import service
from app.repositories.connector_scope import CHANNEL_MAX_LEVEL, CONNECTOR_MAX_LEVEL, ConnectorPhotoScope
from tests.factories import make_app_user
from tests.test_assistant_a2 import (  # noqa: F401 - Fixtures
    CONFIDENTIAL, ROUTER_DATA, _final, _ready, _sent, _tool_text, _user, fake_provider, tool_phase_in_test_session,
)
from tests.test_claude_access import _call, _connection, club, connector_settings  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import _document, areas  # noqa: F401 - Fixture

QUESTION = "In welchen Gruppen sind die jüngsten Leiter eingeteilt?"
SECRET_TEXT = "Gruppeneinteilung Arbeitsweekend: Paula Präsidentin leitet die Gruppe Fuchs."


def _setup(db, areas, *, opt_in: bool = True):  # noqa: F811
    tenant = areas["tenant"]
    boss = make_app_user(db, f"praesi-{tenant.id}@example.com", tenant_id=tenant.id, role_code="president", first_name="Paula",
                         last_name="Präsidentin")
    _ready(db, tenant, boss, confidential=opt_in)
    secret = _document(db, tenant.id, "Protokoll Arbeitsweekend 2026.pdf", SECRET_TEXT)
    secret.classification = CONFIDENTIAL
    db.flush()
    return tenant, boss, secret


def _search_then_read(request):
    """Erst file_text_search, dann file_get_text mit der ID aus dem Treffer, dann die Schlussantwort."""
    tools = [message for message in request.messages if message["role"] == "tool"]
    if not tools:
        return [("file_text_search", {"query": "Gruppeneinteilung"})]
    found = re.search(r'"id": "([0-9a-f-]{36})"', tools[-1]["content"])
    if len(tools) == 1 and found:
        return [("file_get_text", {"file_id": found.group(1)})]
    source = re.search(r'"kennung": "(q\d+)"', _tool_text(request))
    return _final("Die Gruppe Fuchs.", sources=[source.group(1)] if source else [])


def _ask(db, user, fake, token=None):
    fake.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "files"})]}
    fake.tool_replies = [_search_then_read, _search_then_read, _search_then_read]
    return service.ask(db, user, question=QUESTION, area="files", locale="de", confidential_token=token)


def test_scope_ceiling_per_channel():
    assert CHANNEL_MAX_LEVEL["connector"] == CONNECTOR_MAX_LEVEL == 1
    assert ConnectorPhotoScope(sources=(), max_level=2).ceiling == 1  # Connector: nie über «intern»
    assert ConnectorPhotoScope(sources=(), max_level=2, channel="assistant").ceiling == 2
    assert ConnectorPhotoScope(sources=(), max_level=1, channel="assistant").ceiling == 1
    assert ConnectorPhotoScope(sources=(), max_level=3, channel="assistant").ceiling == 2  # nie «streng vertraulich»
    assert ConnectorPhotoScope(sources=(), max_level=2, channel="unbekannt").ceiling == 1  # fail closed


def test_confidential_file_offer_then_confirmed_read(db, areas, fake_provider, tool_phase_in_test_session):  # noqa: F811
    _tenant, boss, _secret = _setup(db, areas)
    user = _user(db, boss, mfa=True)
    first = _ask(db, user, fake_provider)
    # Ohne Bestätigung: der Inhalt geht nie an den Anbieter, die Datei steht aber im Angebot
    assert "Gruppe Fuchs" not in _sent(fake_provider)
    offer = first.confidential_offer
    assert offer and offer["count"] == 1 and offer["objects"][0]["area"] == "files"
    assert offer["objects"][0]["title"] == "Protokoll Arbeitsweekend 2026.pdf"
    assert tool_phase_in_test_session == [1, 2]

    fake_provider.tool_requests.clear()
    second = _ask(db, user, fake_provider, token=offer["token"])
    assert second.kind == "data_answer" and second.confidential, second
    sent = _sent(fake_provider)
    # Bestätigt: Suche und Volltext lesen die Datei - pseudonymisiert (policy.emit/ANON)
    assert sent.count("Gruppe Fuchs") >= 2 and "Paula" not in sent and "Präsidentin" not in sent
    assert tool_phase_in_test_session[-1] == 2
    assert [(source["area"], source["title"]) for source in second.data_sources] == [("files", "Protokoll Arbeitsweekend 2026.pdf")]


@pytest.mark.parametrize(("opt_in", "mfa"), [(False, True), (True, False)])
def test_no_offer_without_opt_in_or_mfa(db, areas, fake_provider, opt_in, mfa):  # noqa: F811
    _tenant, boss, _secret = _setup(db, areas, opt_in=opt_in)
    result = _ask(db, _user(db, boss, mfa=mfa), fake_provider)
    assert result.confidential_offer is None
    assert "Gruppe Fuchs" not in _sent(fake_provider)


def test_connector_never_reads_confidential_file(db, areas):  # noqa: F811
    secret = _document(db, areas["tenant"].id, "vertraulich-connector.pdf", "VERTRAULICH-CONNECTOR")
    secret.classification = CONFIDENTIAL
    db.flush()
    _row, access, _ = _connection(db, areas["admin"], {"files": {"all_files": True}})
    search = _call(db, access, "file_text_search", {"query": "VERTRAULICH-CONNECTOR"})
    assert "VERTRAULICH-CONNECTOR" not in search.text
    text = _call(db, access, "file_get_text", {"file_id": str(secret.public_id)})
    assert text.is_error and "VERTRAULICH-CONNECTOR" not in text.text


def _visible_texts(db, tenant_id: int, file_ids: list[int], *, level: str | None) -> tuple[set[int], set[int]]:
    """(Dateien, Dateien mit lesbarem Text) unter der Werkzeug-Rolle - wie test_assistant_tool_role."""
    connection = db.connection()
    connection.execute(text("SAVEPOINT files_probe"))
    try:
        connection.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_app"))
        connection.execute(text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant_id)})
        if level is not None:
            connection.execute(text("SELECT set_config('hocx.assistant_level', :level, true)"), {"level": level})
        connection.execute(text("SET LOCAL ROLE hocx_assistant"))
        files = set(connection.execute(text("SELECT id FROM public.stored_file WHERE id = ANY(:ids)"), {"ids": file_ids}).scalars())
        texts = set(connection.execute(text(
            "SELECT df.stored_file_id FROM public.document_extraction de JOIN public.document_file df "
            "ON df.document_version_id = de.document_version_id AND df.role = 'original' WHERE df.stored_file_id = ANY(:ids)"),
            {"ids": file_ids}).scalars())
        return files, texts
    finally:
        connection.execute(text("ROLLBACK TO SAVEPOINT files_probe"))


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf hocx_app und von dort per SET ROLE auf hocx_assistant")
def test_tool_role_reads_confidential_file_text_only_at_level_two(db, areas):  # noqa: F811
    tenant_id = areas["tenant"].id
    internal = _document(db, tenant_id, "intern.pdf", "INTERN")
    secret = _document(db, tenant_id, "vertraulich.pdf", "VERTRAULICH")
    secret.classification = CONFIDENTIAL  # höher ist nicht speicherbar (ck_stored_file_classification)
    db.flush()
    ids = [internal.id, secret.id]
    assert _visible_texts(db, tenant_id, ids, level=None) == ({internal.id}, {internal.id})
    assert _visible_texts(db, tenant_id, ids, level="3") == ({internal.id}, {internal.id})
    assert _visible_texts(db, tenant_id, ids, level="2") == ({internal.id, secret.id}, {internal.id, secret.id})
