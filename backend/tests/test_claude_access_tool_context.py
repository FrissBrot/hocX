"""Werkzeug-Kontext (hocX 1.17, Paket T0): eine Registry, eine Ausführung, ein ``emit`` für den
Claude-Connector (``ConnectionPrincipal``) und den KI-Assistenten (``AssistantPrincipal``).

- Inventar (AST): kein Werkzeug und keine Quelle greift direkt auf Verbindung, Konfiguration,
  Obergrenzen oder Konto zu; jeder Handler nimmt den ``ToolContext``.
- Registry: Kanal und Gruppe je Werkzeug; der Connector sieht genau die Werkzeuge wie bis 1.16.
- Kanal ``assistant``: eigene Obergrenze «intern», ein Opt-in des Connectors öffnet ihn nie mit.
- Maskierung: umkehrbar, für den Assistenten immer an, ein Masker je Frage.
- Parität: jedes Werkzeug des Assistenten läuft mit beiden Principals auf demselben Mandanten
  (auch unter der Rolle ``hocx_assistant``, zweite Linie, Migration 1620).
"""
from __future__ import annotations

import ast
import json
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import text

from app.claude_access import executor
from app.claude_access.assistant_context import (
    ASSISTANT_AREAS,
    ASSISTANT_READ_ALLOWLIST,
    AssistantPrincipal,
    build_assistant_principal,
)
from app.claude_access.anon import KnownEntities, load_known_entities
from app.claude_access.context import TOOL_CHANNELS, ToolContext
from app.claude_access.masking import Masker
from app.claude_access.policy import ConnectionPrincipal
from app.claude_access.tools.registry import TOOL_GROUPS, load_all, tools_for
from app.core.permissions import P
from app.core.tenant_scope import bind_tenant_scope
from tests.factories import make_current_user
from tests.test_claude_access import _call, _connection, _payload, _user, club, connector_settings  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import areas  # noqa: F401 - Fixture

NO_KNOWN = KnownEntities()
PACKAGE = Path(__file__).resolve().parents[1] / "app" / "claude_access"
CONNECTOR_TOOLS = {
    "hocx_overview", "protocols_list", "protocol_get", "photos_search", "photos_list_albums", "photo_get_image", "photo_get_original",
    "photo_get_original_file", "todos_list", "events_list", "files_search", "file_get_text", "submissions_list", "submission_get",
    "submission_file_get", "hocx_whoami", "todo_stats",
    # 1.17, Paket W: Volltext und Zahlen auch für den Connector
    "protocol_search", "file_text_search", "attendance_stats", "stats_overview",
}
ASSISTANT_TOOLS = {"protocols_list", "protocol_get", "todos_list", "todo_stats", "events_list", "event_get", "files_search", "file_get_text",
                   "protocol_search", "file_text_search", "attendance_stats", "stats_overview", "lists_search", "list_get",
                   "finance_numbers", "finance_consolidated", "finance_vat", "finance_payables", "finance_supplier_invoices",
                   "finance_partners",
                   # 1.19 B0: Finanz-Archiv (nur Assistent)
                   "finance_archive",
                   # 1.20 K13: Auslagen als Summen (nur Assistent)
                   "finance_expenses",
                   # 1.19: Personen und Zugriffe (nur Assistent, Lesenachweise)
                   "person_get", "person_access", "access_who",
                   # 1.19 (P9): Projekte (nur Assistent)
                   "projects_list", "project_get", "project_billing",
                   # 1.20 (Assistent in die Breite): eigene Aufgaben, Konto, Abgaben-Stand, Zählen, Suche über alles
                   "my_obligations", "my_account", "submissions_status", "event_stats", "attendance_by_person", "search_all"}
# Attribute, die nur der Connector-Principal hat - Werkzeuge und Quellen nutzen den ToolContext
FORBIDDEN_ATTRIBUTES = {"connection", "config", "caps", "owner", "mask_names"}


# ── Inventar (AST) ─────────────────────────────────────────────────────────


def _modules():
    return [path for folder in ("tools", "sources") for path in (PACKAGE / folder).glob("*.py") if path.name != "__init__.py"]


def test_no_tool_or_source_reads_connection_config_caps_or_owner():
    offenders = []
    for path in _modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRIBUTES:
                offenders.append(f"{path.parent.name}/{path.name}:{node.lineno} .{node.attr}")
            if isinstance(node, ast.Name) and node.id in ("Principal", "ConnectionPrincipal", "AssistantPrincipal"):
                offenders.append(f"{path.parent.name}/{path.name}:{node.lineno} {node.id}")
            if isinstance(node, ast.ImportFrom) and node.module == "app.claude_access.policy":
                imported = {alias.name for alias in node.names}
                if imported & {"Principal", "ConnectionPrincipal"}:
                    offenders.append(f"{path.parent.name}/{path.name}: import {imported}")
    assert not offenders, offenders


def test_every_tool_handler_takes_the_tool_context():
    for path in (PACKAGE / "tools").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and any(
                isinstance(d, ast.Call) and getattr(d.func, "id", None) == "tool" for d in node.decorator_list
            ):
                second = node.args.args[1]
                assert isinstance(second.annotation, ast.Name) and second.annotation.id == "ToolContext", f"{path.name}:{node.name}"
                keywords = {keyword.arg for decorator in node.decorator_list for keyword in getattr(decorator, "keywords", [])}
                assert "group" in keywords, f"{path.name}:{node.name} ohne group"


def test_both_principals_fulfil_the_tool_context():
    from app.claude_access.config_schema import ConnectionConfig
    from app.claude_access.settings_service import TenantCaps
    from app.models import AppUser, ClaudeConnection

    user = make_current_user(1, role="writer")
    connector = ConnectionPrincipal(connection=ClaudeConnection(tenant_id=1, user_id=1, name="x"), owner=AppUser(id=1),
                                    user=user, config=ConnectionConfig(), caps=TenantCaps(), tenant_name="")
    assistant = build_assistant_principal(user, areas=ASSISTANT_AREAS, known=NO_KNOWN)
    for principal in (connector, assistant):
        assert isinstance(principal, ToolContext)
    assert connector.channel == "connector" and assistant.channel == "assistant"


# ── Registry ───────────────────────────────────────────────────────────────


def test_registry_channels_and_groups():
    tools = load_all()
    for spec in tools.values():
        assert spec.channels and spec.channels <= set(TOOL_CHANNELS), spec.name
        assert spec.group in TOOL_GROUPS, spec.name
        if spec.overview:
            assert spec.channels == {"connector"}, spec.name
    # Der Connector sieht genau die Werkzeuge wie bis 1.16 (Verhalten unverändert)
    assert set(tools_for("connector")) == CONNECTOR_TOOLS
    assert set(tools_for("assistant")) == ASSISTANT_TOOLS
    assert set(tools_for("assistant", group="todos")) == {"todos_list", "todo_stats", "my_obligations"}
    # Nie Fotos, Abgaben oder Übersicht der Verbindung im Assistenten (Plan A2 1.3)
    for name in ASSISTANT_TOOLS:
        assert tools[name].area in ASSISTANT_AREAS, name


def test_mcp_lists_only_connector_tools():
    from app.claude_access.mcp_server import tool_definitions

    assert {definition.name for definition in tool_definitions()} == CONNECTOR_TOOLS


def test_registry_rejects_unknown_channel_group_and_assistant_overview():
    from pydantic import BaseModel, ConfigDict

    from app.claude_access.tools.registry import tool

    class In(BaseModel):
        model_config = ConfigDict(extra="forbid")

    with pytest.raises(ValueError):
        tool(name="x_channel", title="x", description="x", input_model=In, area="todos", permission=P.MEETINGS_READ, group="todos",
             channels=("mail",))
    with pytest.raises(ValueError):
        tool(name="x_group", title="x", description="x", input_model=In, area="todos", permission=P.MEETINGS_READ, group="finanzen")
    with pytest.raises(ValueError):
        tool(name="x_overview", title="x", description="x", input_model=In, overview=True, group="overview",
             channels=("connector", "assistant"))


# ── Kanal assistant: Rechte und Stufe ─────────────────────────────────────


def test_assistant_cut_user_and_cap():
    from app.services.content_access import INTERNAL

    admin = make_current_user(1, role="admin")
    principal = build_assistant_principal(admin, areas=ASSISTANT_AREAS, known=NO_KNOWN)
    assert principal.user.permissions <= ASSISTANT_READ_ALLOWLIST
    assert P.PHOTOS_READ.value not in principal.user.permissions and P.SUBMISSIONS_READ.value not in principal.user.permissions
    assert not principal.user.mfa_verified and principal.user.session_id is None
    assert principal.clearance.channel == "assistant" and principal.clearance.max_level == INTERNAL
    assert principal.user.max_classification <= INTERNAL


def test_connector_opt_in_never_opens_the_assistant(monkeypatch):
    """K8: ein künftiges Opt-in «vertraulich» des Connectors hebt nur dessen Kanal an."""
    from app.services import content_access

    monkeypatch.setitem(content_access.CLASSIFICATION_CHANNEL_CAPS, "connector", content_access.CONFIDENTIAL)
    admin = make_current_user(1, role="admin")
    assert content_access.clearance_for(admin, "assistant").max_level == content_access.INTERNAL
    assert build_assistant_principal(admin, areas=ASSISTANT_AREAS, known=NO_KNOWN).clearance.max_level == content_access.INTERNAL


def test_assistant_area_denial_and_fixed_filters():
    writer = make_current_user(1, role="writer")
    principal = build_assistant_principal(writer, areas=("protocols", "todos", "photos"), known=NO_KNOWN)
    assert principal.areas == {"protocols", "todos"}
    assert principal.area_denial("protocols") is None
    assert principal.area_denial("events") == "area_capped"
    assert principal.area_denial("photos") == "area_not_in_channel"
    assert principal.area_denial("submissions") == "area_not_in_channel"
    assert principal.filters("protocols").all_templates and principal.filters("events") is None
    todos = principal.filters("todos")
    assert todos.all_todos and not todos.only_open
    assert all(principal.mask_names_for(area) for area in ("protocols", "todos", "events", "files"))
    assert principal.names_forced and not principal.originals_allowed and principal.tenant_name == ""
    blocked = build_assistant_principal(writer, areas=ASSISTANT_AREAS, known=NO_KNOWN, blocked_reason="tenant_disabled")
    assert blocked.area_denial("protocols") == "tenant_disabled"
    without_files = make_current_user(1, role="reader")
    if not without_files.can(P.FILES_READ):
        assert build_assistant_principal(without_files, areas=ASSISTANT_AREAS, known=NO_KNOWN).area_denial("files") == "permission_missing"


# ── Maskierung mit Rückersetzung ─────────────────────────────────────────


def test_masker_unmask_and_labels():
    masker = Masker.from_people([(1, "Anna", "Muster", None), (2, "Vera", "Vorstand", "Vera V."), (3, "Li", "Wu", None)])
    masked = masker.mask("Anna Muster und Vera V. treffen Anna; Mail anna@example.org")
    assert "Anna" not in masked and "Vera" not in masked and "[E-Mail]" in masked
    assert masked.startswith("Person 1 und Person 2")
    # Antwort des Modells: bekannte Platzhalter zurück, unbekannte bleiben stehen
    answer = "Person 1 übernimmt, Person 2 prüft, Person 12 und Person 7 fehlen."
    assert masker.unmask(answer) == "Anna Muster übernimmt, Vera V. prüft, Person 12 und Person 7 fehlen."
    assert masker.person_for_label("Person 2") == 2
    assert masker.person_for_label("Person 9") is None and masker.person_for_label("Anna") is None
    # Ohne Nummer abgeglichen (Filter) verändert die Nummerierung nicht
    masker.mask_unnumbered("Vera Vorstand")
    assert masker.person_for_label("Person 3") is None
    assert masker.unmask("Person 3") == "Person 3"


# ── Parität: jedes Werkzeug mit beiden Principals ────────────────────────


def _connector_token(db, areas):  # noqa: F811
    _row, token, _refresh = _connection(db, areas["anna"], {"protocols": {}, "todos": {"only_open": False}, "events": {}, "files": {}})
    return token


def _assistant(db, areas):  # noqa: F811
    return build_assistant_principal(_user(db, areas["anna"]), areas=ASSISTANT_AREAS, known=load_known_entities(db, areas["anna"].tenant_id))


def _run(db, principal, name: str, args: dict, *, tool_role: bool = True):
    """Assistent wie mit A2: Werkzeug-Phase unter der Rolle hocx_assistant (zweite Linie). Die Rolle
    gilt nur im Savepoint (SET LOCAL), danach läuft der Test wieder mit seiner eigenen Rolle."""
    bind_tenant_scope(db, principal.tenant_id)
    try:
        if principal.channel != "assistant" or not tool_role:
            return executor.run_tool(db, principal, name, args, log=lambda *a, **k: None)
        with _tool_role(db):
            return executor.run_tool(db, principal, name, args, log=lambda *a, **k: None)
    finally:
        bind_tenant_scope(db, None)


@contextmanager
def _tool_role(db):
    from app.claude_access.tool_db_role import TOOL_ROLE_KEY, bind_tool_role, tool_role_active

    db.flush()
    nested = db.begin_nested()
    bind_tool_role(db)
    assert tool_role_active(db)
    try:
        yield
    finally:
        db.info.pop(TOOL_ROLE_KEY, None)
        db.info.pop("tool_db_level", None)
        if nested.is_active:
            nested.rollback()
        # Die Test-Session hat eine äussere Transaktion: ein SET LOCAL aus der Werkzeug-Phase kann darin
        # über einen freigegebenen Savepoint (Commit im Werkzeug) stehen bleiben - hier ausdrücklich zurück
        # auf die Test-Rolle (in Produktion endet SET LOCAL mit der Transaktion der eigenen Werkzeug-Session)
        db.execute(text("RESET ROLE"))
        db.execute(text("RESET statement_timeout"))


PARITY_CASES = [
    ("protocols_list", {}, "protokolle"),
    ("todos_list", {}, "pendenzen"),
    ("events_list", {"date_from": "2025-01-01"}, "termine"),
    ("files_search", {}, "dateien"),
]


def _ids(result, key: str) -> set[str]:
    assert result.outcome == "ok", (result.reason, result.text)
    return {item["id"] for item in _payload(result)[key]}


@pytest.mark.parametrize("name,args,key", PARITY_CASES)
def test_parity_lists_with_both_principals(db, areas, name, args, key):  # noqa: F811
    token = _connector_token(db, areas)
    via_connector = _ids(_call(db, token, name, args), key)
    via_assistant = _ids(_run(db, _assistant(db, areas), name, args), key)
    assert via_connector and via_connector == via_assistant


def test_assistant_tools_refuse_without_the_tool_role(db, areas):  # noqa: F811
    result = _run(db, _assistant(db, areas), "todos_list", {}, tool_role=False)
    assert result.outcome == "denied" and result.reason == "tool_role_missing"


def test_assistant_list_length_is_capped(db, areas, monkeypatch):  # noqa: F811
    from app.claude_access.sources import protocols as protocol_source

    seen = []
    original = protocol_source.list_protocols

    def spy(db, principal, args, *, offset, limit):
        seen.append(limit)
        return original(db, principal, args, offset=offset, limit=limit)

    monkeypatch.setattr(protocol_source, "list_protocols", spy)
    _run(db, _assistant(db, areas), "protocols_list", {"limit": 50})
    _call(db, _connector_token(db, areas), "protocols_list", {"limit": 50})
    assert seen == [15, 50]


def test_parity_todo_stats(db, areas):  # noqa: F811
    token = _connector_token(db, areas)
    connector = _payload(_call(db, token, "todo_stats", {}))["zahlen"]
    assistant = _payload(_run(db, _assistant(db, areas), "todo_stats", {}))["zahlen"]
    # A2: der Assistent gibt jedem Zahlenblock eine Kennung je Frage (Zahlen-Karte), sonst gleich
    assert assistant.pop("kennung") == "z1"
    assert connector == assistant and assistant["gesamt"] >= 1


def test_assistant_protocol_get_masks_names_and_unmasks_answer(db, areas):  # noqa: F811
    principal = _assistant(db, areas)
    result = _run(db, principal, "protocol_get", {"protocol_id": str(areas["final"].public_id)})
    assert result.outcome == "ok"
    assert "Anna" not in result.text and "Muster" not in result.text and "Vera" not in result.text
    # Derselbe Pseudonymisierer (ANON) für die Frage und spätere Werkzeuge: dieselbe Nummer für dieselbe Person
    anna = principal.masker(db).shown(principal.masker(db).label(areas["anna"].id))
    assert anna.startswith("[Person ") and anna in result.text
    assert principal.mask(db, "Was macht Anna Muster?") == f"Was macht {anna}?"
    listed = _run(db, principal, "todos_list", {})
    assert "Anna" not in listed.text and "Muster" not in listed.text and anna in listed.text
    assert principal.unmask(f"{anna} bestellt das Zelt.") == "Anna Muster bestellt das Zelt."


def test_assistant_never_sees_drafts_foreign_or_confidential(db, areas):  # noqa: F811
    from app.services.content_access import CONFIDENTIAL

    areas["final_b"].classification = CONFIDENTIAL
    db.flush()
    principal = _assistant(db, areas)
    ids = _ids(_run(db, principal, "protocols_list", {}), "protokolle")
    assert str(areas["final"].public_id) in ids
    assert {str(areas["draft"].public_id), str(areas["foreign"].public_id), str(areas["final_b"].public_id)}.isdisjoint(ids)
    for protocol in ("draft", "foreign", "final_b"):
        result = _run(db, principal, "protocol_get", {"protocol_id": str(areas[protocol].public_id)})
        assert result.outcome == "denied" and result.reason == "not_found", protocol
    todos = _run(db, principal, "todos_list", {})
    assert "ENTWURF-AUFGABE" not in todos.text and "FREMDE-AUFGABE" not in todos.text


def test_assistant_cannot_call_connector_only_tools(db, areas):  # noqa: F811
    principal = _assistant(db, areas)
    unknown = _run(db, principal, "does_not_exist", {})
    for name in ("photos_search", "submissions_list", "hocx_overview", "hocx_whoami", "photo_get_original_file"):
        result = _run(db, principal, name, {})
        # Wortgleich wie ein unbekanntes Werkzeug (kein Orakel)
        assert (result.outcome, result.reason, result.text) == (unknown.outcome, unknown.reason, unknown.text), name


def test_assistant_area_capped_and_blocked(db, areas):  # noqa: F811
    user = _user(db, areas["anna"])
    capped = build_assistant_principal(user, areas=("todos",), known=NO_KNOWN)
    result = _run(db, capped, "protocols_list", {})
    assert result.outcome == "denied" and result.reason == "area_capped"
    blocked = build_assistant_principal(user, areas=ASSISTANT_AREAS, known=NO_KNOWN, blocked_reason="tenant_disabled")
    result = _run(db, blocked, "todos_list", {})
    assert result.outcome == "denied" and result.reason == "tenant_disabled"


def test_assistant_budget_cuts_long_answers(db, areas):  # noqa: F811
    from app.claude_access.assistant_context import ASSISTANT_BUDGET
    from app.claude_access.policy import Output, emit

    principal = _assistant(db, areas)
    emitted = emit(db, principal, Output(data={"x": 1}, content_markdown="a" * 20_000))
    assert len(emitted.text) <= ASSISTANT_BUDGET.response_chars + 200
    assert "gekürzt" in emitted.text


def test_assistant_limits_use_their_own_subject(db, areas, monkeypatch):  # noqa: F811
    from app.claude_access import limits

    seen = []
    monkeypatch.setattr(limits, "consume", lambda subject, **kwargs: seen.append(subject))
    principal = _assistant(db, areas)
    _run(db, principal, "todo_stats", {})
    assert seen and all(subject == f"assistant:{principal.tenant_id}:{principal.user.user_id}" for subject in seen)


def test_tool_session_fails_closed_without_role(monkeypatch):
    from app.claude_access import tool_db_role

    monkeypatch.setattr(tool_db_role, "tool_role_active", lambda db: False)
    with pytest.raises(tool_db_role.ToolRoleUnavailable):
        with tool_db_role.tool_session(1):
            pass


def test_assistant_principal_is_json_free_of_identity(db, areas):  # noqa: F811
    principal = _assistant(db, areas)
    assert isinstance(principal, AssistantPrincipal)
    assert principal.self_description() == {}
    assert json.dumps(principal.filter_summary(db)) == json.dumps({"areas": list(ASSISTANT_AREAS)})
