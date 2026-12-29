"""Claude-Zugriff ohne Datenbank: Konfiguration, Erweitern/Einschränken, Maskierung, PKCE,
Rechtekürzung, Renderer-Ausschlüsse, CIMD-Prüfungen, Werkzeug-Inventar (AST) und Metadaten.

Läuft auch mit ``--noconftest`` (kein DB-Zugriff)."""
from __future__ import annotations

import ast
import base64
import hashlib
import json
import uuid
from datetime import date
from pathlib import Path

import pytest

from app.claude_access import cimd, consent, render
from app.claude_access.config_schema import ConnectionConfig, effective_sources, explicit_legacy, is_narrowing, parse_stored, to_stored
from app.claude_access.constants import READ_ALLOWLIST
from app.claude_access.masking import Masker
from app.claude_access.rights import cut_user
from app.core.permissions import P
from app.core.security import CurrentUser
from app.documents import model as m

TOOLS_DIR = Path(__file__).resolve().parents[1] / "app" / "claude_access" / "tools"


def _user(permissions: set[str]) -> CurrentUser:
    return CurrentUser(
        user_id=1, user_public_id=uuid.uuid4(), first_name="A", last_name="B", display_name="A B", email="a@example.com",
        preferred_language="de", current_tenant_id=1, current_tenant_public_id=uuid.uuid4(), current_tenant_name="Verein",
        current_tenant_profile_image_path=None, permissions=frozenset(permissions),
    )


# ── Konfiguration ─────────────────────────────────────────────────────────


def test_config_rejects_unknown_fields_and_versions():
    with pytest.raises(ValueError):
        ConnectionConfig.model_validate({"schema_version": 1, "protocols": {"only_final": False}})
    with pytest.raises(ValueError):
        ConnectionConfig.model_validate({"schema_version": 1, "files": {"bogus": 1}})
    with pytest.raises(ValueError):
        # Abgaben nur mit mindestens einem Auftrag (Plan 3: keine «alle»)
        ConnectionConfig.model_validate({"schema_version": 1, "submissions": {"assignment_ids": []}})
    assert parse_stored({"schema_version": 2, "protocols": {}}) is None
    assert parse_stored({"schema_version": 1, "protocols": {"bogus": 1}}) is None
    assert parse_stored("nope") is None
    config = parse_stored({"schema_version": 1, "protocols": {}})
    assert config is not None and config.areas() == ["protocols"] and config.protocols.mask_names is True


def test_config_date_range_ordered():
    with pytest.raises(ValueError):
        ConnectionConfig.model_validate({"photos": {"date_from": "2026-02-01", "date_to": "2026-01-01"}})


def test_photo_sources_default_excludes_submissions():
    config = ConnectionConfig.model_validate({"photos": {}})
    assert "submission_upload" not in effective_sources(config.photos)
    explicit = ConnectionConfig.model_validate({"photos": {"sources": ["submission_upload"]}})
    assert effective_sources(explicit.photos) == ("submission_upload",)


def _cfg(**areas) -> ConnectionConfig:
    """Format bis 1.10 («keine Auswahl = alles»), ausdrücklich gemacht wie Migration 0550."""
    return ConnectionConfig.model_validate(explicit_legacy(areas))


@pytest.mark.parametrize(("old", "new", "narrowing"), [
    ({"protocols": {}}, {"protocols": {}}, True),
    ({"protocols": {}}, {}, True),
    ({}, {"protocols": {}}, False),
    ({"protocols": {}}, {"protocols": {}, "photos": {}}, False),
    ({"protocols": {"mask_names": True}}, {"protocols": {"mask_names": False}}, False),
    ({"protocols": {"mask_names": False}}, {"protocols": {"mask_names": True}}, True),
    ({"protocols": {"template_ids": [str(uuid.UUID(int=1))]}}, {"protocols": {}}, False),
    ({"protocols": {}}, {"protocols": {"template_ids": [str(uuid.UUID(int=1))]}}, True),
    ({"protocols": {"date_from": "2026-01-01"}}, {"protocols": {}}, False),
    ({"protocols": {"date_from": "2026-01-01"}}, {"protocols": {"date_from": "2026-03-01"}}, True),
    ({"photos": {}}, {"photos": {"allow_originals": True}}, False),
    ({"photos": {}}, {"photos": {"sources": ["submission_upload"]}}, False),
    ({"photos": {"sources": ["gallery_upload", "protocol_image"]}}, {"photos": {}}, True),
    ({"photos": {"album_ids": [str(uuid.UUID(int=2))]}}, {"photos": {}}, False),
    ({"photos": {"album_ids": [str(uuid.UUID(int=2))]}}, {"photos": {"album_ids": [str(uuid.UUID(int=3))]}}, False),
    ({"photos": {"tags_any": ["a", "b"]}}, {"photos": {"tags_any": ["a"]}}, True),
    ({"photos": {"tags_any": ["a"]}}, {"photos": {}}, False),
    # 1.11: ausdrücklich ohne Freigabe (leer = nichts) - jede Freigabe erweitert
    ({"protocols": {"all_templates": False}}, {"protocols": {"template_ids": [str(uuid.UUID(int=1))]}}, False),
    ({"protocols": {"template_ids": [str(uuid.UUID(int=1))]}}, {"protocols": {"all_templates": False}}, True),
    ({"photos": {"all_photos": False}}, {"photos": {"album_ids": [str(uuid.UUID(int=2))]}}, False),
    ({"photos": {"album_ids": [str(uuid.UUID(int=2))]}}, {"photos": {"all_photos": True}}, False),
    ({"events": {"tags_any": ["Lager"]}}, {"events": {"all_events": True}}, False),
    ({"events": {"all_events": False}}, {"events": {"tags_any": ["Lager"]}}, False),
    ({"todos": {"only_mine": True}}, {"todos": {"all_todos": True}}, False),
    ({"files": {"file_ids": [str(uuid.UUID(int=4))]}}, {"files": {"all_files": True}}, False),
    # 1.10.2: Cloud-Importe freigeben erweitert (Step-up), wieder blockieren schränkt ein
    ({"photos": {}}, {"photos": {"exclude_cloud_imports": False}}, False),
    ({"photos": {"exclude_cloud_imports": False}}, {"photos": {}}, True),
    ({"files": {}}, {"files": {"exclude_cloud_imports": False}}, False),
    ({"files": {"exclude_cloud_imports": False}}, {"files": {}}, True),
    # Bereich «Termine» bei Fotos wegnehmen: Termin-Angaben über Fotos nicht mehr eingegrenzt (Erweitern)
    ({"photos": {"all_photos": True}, "events": {"all_events": False}}, {"photos": {"all_photos": True}}, False),
    ({"events": {"all_events": True}, "todos": {"all_todos": True}}, {"todos": {"all_todos": True}}, True),
])
def test_is_narrowing(old, new, narrowing):
    assert is_narrowing(_cfg(**old), _cfg(**new)) is narrowing


@pytest.mark.parametrize(("raw", "released"), [
    ({"protocols": {}}, False), ({"protocols": {"template_ids": [str(uuid.UUID(int=1))]}}, True), ({"protocols": {"all_templates": True}}, True),
    ({"photos": {"sources": ["gallery_upload"], "tags_any": ["Lager"], "date_from": "2026-01-01"}}, False),
    ({"photos": {"album_ids": [str(uuid.UUID(int=2))]}}, True), ({"photos": {"file_ids": [str(uuid.UUID(int=3))]}}, True),
    ({"photos": {"all_photos": True}}, True),
    ({"todos": {"only_open": True}}, False), ({"todos": {"only_mine": True}}, True), ({"todos": {"tags_any": ["Lager"]}}, True),
    ({"todos": {"all_todos": True}}, True),
    ({"events": {"date_from": "2026-01-01", "date_to": "2026-12-31"}}, False), ({"events": {"tags_any": ["Lager"]}}, True),
    ({"events": {"all_events": True}}, True),
    ({"files": {"sources": ["gallery_upload"], "tags_any": ["a"]}}, False), ({"files": {"file_ids": [str(uuid.UUID(int=4))]}}, True),
    ({"files": {"all_files": True}}, True),
])
def test_release_is_explicit(raw, released):
    """1.11: Standard «nichts» - nur eine ausdrückliche Auswahl oder «alle …» gibt etwas frei."""
    config = ConnectionConfig.model_validate(raw)
    assert (config.areas_without_release() == []) is released


def test_explicit_legacy_keeps_old_meaning_and_marks_wide_open():
    legacy = {"schema_version": 1, "protocols": {}, "photos": {"album_ids": [str(uuid.UUID(int=2))]}, "todos": {"only_mine": True},
              "events": {"tags_any": []}, "files": {"file_ids": []}, "submissions": {"assignment_ids": [str(uuid.UUID(int=5))]}}
    config = ConnectionConfig.model_validate(explicit_legacy(legacy))
    assert config.protocols.all_templates and config.events.all_events and config.files.all_files
    assert not config.photos.all_photos and not config.todos.all_todos  # hatten schon eine Auswahl
    assert config.areas_without_release() == []
    assert config.wide_open_areas() == ["protocols", "events", "files"]
    # ausdrückliche Werte bleiben unangetastet
    assert explicit_legacy({"protocols": {"all_templates": False}}) == {"protocols": {"all_templates": False}}


def test_all_clears_individual_selection():
    """«alle …» und Einzelauswahl schliessen sich aus (eindeutig gespeichert, angezeigt, ausgewertet)."""
    one = str(uuid.UUID(int=1))
    config = ConnectionConfig.model_validate({
        "protocols": {"all_templates": True, "template_ids": [one]}, "photos": {"all_photos": True, "album_ids": [one], "file_ids": [one]},
        "todos": {"all_todos": True, "only_mine": True, "tags_any": ["a"]}, "events": {"all_events": True, "tags_any": ["a"]},
        "files": {"all_files": True, "file_ids": [one]},
    })
    assert config.protocols.template_ids == [] and config.photos.album_ids == [] and config.photos.file_ids == []
    assert config.todos.tags_any == [] and not config.todos.only_mine and config.events.tags_any == [] and config.files.file_ids == []
    assert config.areas_without_release() == []


def test_stored_config_without_cloud_switch_stays_blocked():
    """Verbindungen vor 1.10.2 haben das Feld nicht: Cloud-Importe bleiben blockiert (kein Mehrzugriff)."""
    config = parse_stored({"schema_version": 1, "photos": {}, "files": {}})
    assert config is not None and config.photos.exclude_cloud_imports is True and config.files.exclude_cloud_imports is True


def test_config_roundtrip():
    config = _cfg(protocols={"date_from": "2026-01-01"}, photos={"tags_any": ["Lager"]})
    assert parse_stored(to_stored(config)) == config


# ── Rechtekürzung ─────────────────────────────────────────────────────────


def test_cut_user_keeps_only_read_allowlist():
    full = _user({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.MEETINGS_EDIT, P.FINANCES_READ, P.FINES_MANAGE, P.REPORTS_PERSONAL,
                  P.PHOTOS_READ, P.PHOTOS_MANAGE, P.SETTINGS_MANAGE, P.ACCESS_MANAGE, P.DATA_EXPORT, P.PARTICIPANTS_READ})
    cut = cut_user(full)
    assert cut.permissions == {P.MEETINGS_READ.value, P.PHOTOS_READ.value}
    assert cut.permissions <= READ_ALLOWLIST
    assert cut.session_id is None and cut.auth_time is None
    assert not cut.can(P.MEETINGS_READ_DRAFTS) and not cut.can(P.FINANCES_READ)


# ── Maskierung ────────────────────────────────────────────────────────────


def test_masker_replaces_known_names_consistently():
    masker = Masker.from_people([(1, "Anna", "Muster", "Anna Muster"), (2, "Beat", "Li", "Beat Li")])
    text = masker.mask("Anna Muster übernimmt. Anna meldet sich bei Beat. Muster, Anna fehlt. Lichtenstein bleibt.")
    assert "Anna" not in text and "Muster" not in text and "Beat" not in text
    assert text.count("Person 1") == 3 and "Person 2" in text
    # kurze Namensteile («Li») und Wortteile bleiben stehen
    assert "Lichtenstein" in text


def test_masker_without_people_is_identity():
    assert Masker.from_people([]).mask("Text") == "Text"


@pytest.mark.parametrize("value", [
    "anna.muster@beispiel.ch", "ANNA+lager@sub.example.co.uk",
    "079 123 45 67", "0791234567", "079/123 45 67", "044-123-45-67", "+41 79 123 45 67", "+41791234567",
    "0041 79 123 45 67", "+41 (0)44 123 45 67", "+49 30 1234567", "+1 (555) 123-4567",
    "CH93 0076 2011 6238 5295 7", "CH9300762011623852957", "DE89 3704 0044 0532 0130 00",
    "756.1234.5678.97", "7561234567897", "756 1234 5678 97",
    "756-1234-5678-97", "ch93 0076 2011 6238 5295 7", "CH93-0076-2011-6238-5295-7", "(079) 123 45 67",
])
def test_masker_hides_contact_details(value):
    masked = Masker.from_people([]).mask(f"Kontakt: {value}.")
    assert masked.startswith("Kontakt: [") and masked.endswith("].")
    assert not any(char.isdigit() for char in masked) and "@" not in masked


@pytest.mark.parametrize(("text", "expected"), [
    ("Tel:079 123 45 67", "Tel:[Telefon]"), ("Tel.:+41 79 123 45 67", "Tel.:[Telefon]"), ("tel:+41791234567", "tel:[Telefon]"),
    ("Tel.044 123 45 67", "Tel.[Telefon]"), ("AHV-Nr.756.1234.5678.97", "AHV-Nr.[AHV-Nr.]"),
    ("Foto Anna_Muster.jpg", "Foto Person 1_Person 1.jpg"),
])
def test_masker_contact_prefixes_and_filename_names(text, expected):
    assert Masker.from_people([(1, "Anna", "Muster", "Anna Muster")]).mask(text) == expected


def test_masker_contact_placeholders_and_names_together():
    masker = Masker.from_people([(1, "Anna", "Muster", "Anna Muster")])
    text = masker.mask("Anna Muster (anna.muster@beispiel.ch, 079 123 45 67), IBAN CH93 0076 2011 6238 5295 7, AHV 756.1234.5678.97")
    assert text == "Person 1 ([E-Mail], [Telefon]), IBAN [IBAN], AHV [AHV-Nr.]"


@pytest.mark.parametrize("value", [
    "Sitzung am 01.02.2026 10 Personen", "Betrag 1250.00 CHF", "um 10:00 12 Leute", "Protokoll V-1/2026",
    "Saldo 12345678", "Datum 2026-07-10", "Konto 30-12345-6", "um 19:30 Uhr", "Seite 12 von 340", "PLZ 8000 Zürich",
    "Version 1.10.2", "Tel. 079 fehlt",
])
def test_masker_leaves_ordinary_numbers(value):
    assert Masker.from_people([]).mask(value) == value


def test_todo_assignees_masked_by_person_id_even_for_short_names():
    from types import SimpleNamespace

    from app.claude_access.tools.todos import _item

    masker = Masker.from_people([(7, "Li", "Bo", "Li"), (8, "Anna", "Muster", "Anna Muster")])
    todo = SimpleNamespace(public_id=uuid.uuid4(), task="Anna Muster ruft Li an", due_date=None, completed_at=None, tags=[],
                           assigned_participant_id=7)
    row = SimpleNamespace(ProtocolTodo=todo, assignee_ids=[7, 8], assignee_names=["Li", "Anna Muster"], assigned_participant_name="Li, Anna Muster",
                          resolved_due_date=None, resolved_due_label=None, todo_status_code="open", protocol_number=None,
                          protocol_date=None, block_title=None)
    item = _item(row, masker)
    assert item["aufgabe"] == "Person 1 ruft Li an"  # Freitext: kurze Namen bleiben (bekannte Grenze)
    assert item["zustaendig"] == ["Person 2", "Person 1"]
    # Ohne Mehrfach-Zuständige: Hauptverantwortliche
    single = SimpleNamespace(**{**row.__dict__, "assignee_ids": None, "assignee_names": None, "assigned_participant_name": "Li"})
    assert _item(single, masker)["zustaendig"] == ["Person 2"]
    assert _item(single, None)["zustaendig"] == ["Li"]


# ── PKCE ──────────────────────────────────────────────────────────────────


def test_pkce_s256():
    verifier = "a" * 43 + "-._~B"
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert consent.pkce_ok(verifier, challenge)
    assert not consent.pkce_ok(verifier + "x", challenge)
    assert not consent.pkce_ok("short", challenge)
    assert not consent.pkce_ok(None, challenge)
    assert not consent.pkce_ok("ä" * 50, challenge)


# ── Renderer ──────────────────────────────────────────────────────────────


def _element(*children) -> m.ProtocolElementBlock:
    return m.ProtocolElementBlock(title="Kasse", level=1, children=list(children))


def test_renderer_excludes_finance_fines_and_charts():
    table = m.TableData(columns=[m.TableColumn(key="name", label="Name"), m.TableColumn(key="amount", label="Betrag")],
                        groups=[m.TableGroup(rows=[m.TableRow(cells=[m.Cell(v="Anna"), m.Cell(v="50.00")])])])
    elements = [_element(
        m.FinesBlock(title="Bussen", table=table),
        m.FinanceBalanceBlock(title="Kontostand", balances=[m.BalanceLine(name="Kasse", amount="1234.00")]),
        m.FinanceTransactionsBlock(title="Buchungen", table=table),
        m.ChartBlock(title="Diagramm", categories=["A"], series=[m.ChartSeries(values=[5])]),
        m.RichTextBlock(title="Bericht", content=[m.Paragraph(c=[m.TextSpan(v="Alles gut")])]),
    )]
    text, photos = render.render_protocol(elements, header=["# P"], language="de", image_refs={}, visible_photo_ids=set())
    assert "1234" not in text and "50.00" not in text and "Anna" not in text
    assert text.count(render.UNAVAILABLE) == 4
    assert "Alles gut" in text and photos == []


def test_renderer_images_only_as_reference_when_visible():
    visible, hidden = uuid.uuid4(), uuid.uuid4()
    block = m.ImageGalleryBlock(title="Bilder", images=[], origin="block-1")
    text, photos = render.render_protocol([_element(block)], header=[], language="de",
                                          image_refs={"block-1": [(visible, "Lagerfeuer"), (hidden, "Geheim")]}, visible_photo_ids={visible})
    assert str(visible) in text and "Lagerfeuer" in text
    assert str(hidden) not in text and "Geheim" not in text
    assert photos == [visible]


def test_renderer_tables_and_lists():
    todo_table = m.TableData(columns=[m.TableColumn(key="task", label="Aufgabe")], groups=[m.TableGroup(rows=[m.TableRow(cells=[m.Cell(v="Zelt | kaufen")])])])
    elements = [_element(m.TodoTableBlock(title="Pendenzen", table=todo_table), m.BulletListBlock(title="Liste", items=["eins"]))]
    text, _ = render.render_protocol(elements, header=[], language="de", image_refs={}, visible_photo_ids=set())
    assert "| Zelt \\| kaufen |" in text and "- eins" in text


def test_renderer_section_filter():
    elements = [m.ProtocolElementBlock(title="Begrüssung", level=1, children=[m.BulletListBlock(items=["a"])]),
                m.ProtocolElementBlock(title="Lager 2026", level=1, children=[m.BulletListBlock(items=["b"])])]
    text, _ = render.render_protocol(elements, header=[], language="de", image_refs={}, visible_photo_ids=set(), section="lager")
    assert "Lager 2026" in text and "Begrüssung" not in text


# ── CIMD ──────────────────────────────────────────────────────────────────


CLIENT_ID = "https://claude.ai/oauth/mcp-oauth-client-metadata"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"


@pytest.fixture
def cimd_settings(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "claude_allowed_client_ids", CLIENT_ID)
    monkeypatch.setattr(settings, "claude_allowed_redirect_uris", REDIRECT)

    class _NoRedis:
        def get(self, _key):
            return None

        def set(self, *_args, **_kwargs):
            return True

    monkeypatch.setattr("app.core.redis_client.get_redis_sync", lambda: _NoRedis())
    return settings


def test_cimd_rejects_unlisted_client(cimd_settings):
    with pytest.raises(cimd.ClientRejected):
        cimd.load("https://evil.example/client")


def test_cimd_document_must_match(cimd_settings, monkeypatch):
    monkeypatch.setattr(cimd, "fetch_document", lambda url: json.dumps({"client_id": "https://other", "redirect_uris": [REDIRECT]}).encode())
    with pytest.raises(cimd.ClientRejected):
        cimd.load(CLIENT_ID)
    monkeypatch.setattr(cimd, "fetch_document", lambda url: json.dumps({"client_id": CLIENT_ID, "client_name": "Claude", "redirect_uris": [REDIRECT, "http://localhost/callback"]}).encode())
    client = cimd.load(CLIENT_ID)
    assert client.host == "claude.ai"
    assert cimd.check_redirect(client, REDIRECT) == REDIRECT
    for bad in ("http://localhost/callback", "https://claude.ai/api/mcp/auth_callback?x=1", "https://evil.example/cb", None):
        with pytest.raises(cimd.ClientRejected):
            cimd.check_redirect(client, bad)


# ── Werkzeuge: Registry und AST-Inventar (Plan 4.3) ────────────────────────


FORBIDDEN_IMPORTS = ("app.models", "app.repositories", "sqlalchemy", "app.core.db")


def _tool_modules():
    return [path for path in TOOLS_DIR.glob("*.py") if path.name != "__init__.py"]


def test_tool_modules_import_no_models_repositories_or_sql():
    offenders = []
    for path in _tool_modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                if any(name == bad or name.startswith(bad + ".") for bad in FORBIDDEN_IMPORTS):
                    offenders.append(f"{path.name}: {name}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("execute", "scalar", "scalars", "query"):
                offenders.append(f"{path.name}: db.{node.func.attr}")
    assert not offenders, offenders


def test_every_tool_handler_returns_output_and_is_registered_with_area_and_permission():
    from app.claude_access.tools.registry import load_all

    tools = load_all()
    assert set(tools) == {"hocx_overview", "protocols_list", "protocol_get", "photos_search", "photos_list_albums", "photo_get_image", "photo_get_original", "photo_get_original_file",
                          "todos_list", "events_list", "event_get", "files_search", "file_get_text", "submissions_list", "submission_get", "submission_file_get",
                          "hocx_whoami", "todo_stats", "protocol_search", "file_text_search", "attendance_stats", "stats_overview",
                          "lists_search", "list_get", "finance_numbers", "finance_consolidated", "finance_vat", "finance_payables", "finance_supplier_invoices", "finance_partners",
                          "finance_archive", "finance_expenses", "person_get", "person_access", "access_who", "projects_list", "project_get", "project_billing",
                          # 1.20 (Assistent in die Breite)
                          "my_obligations", "my_account", "submissions_status", "event_stats", "attendance_by_person", "search_all"}
    for spec in tools.values():
        if spec.overview:
            assert spec.name in ("hocx_overview", "hocx_whoami")
            continue
        assert spec.area in ("protocols", "photos", "todos", "events", "files", "submissions", "finance", "people", "access", "projects",
                             "account", "submission_status") and spec.permission is not None, spec.name
    # Jede registrierte Funktion gibt im Quelltext ein Output(...) zurück (geht durch policy.emit)
    for path in _tool_modules():
        if path.name in ("registry.py", "common.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and any(
                isinstance(d, ast.Call) and getattr(d.func, "id", None) == "tool" for d in node.decorator_list
            ):
                returns = [n for n in ast.walk(node) if isinstance(n, ast.Return)]
                assert returns and all(isinstance(r.value, ast.Call) and getattr(r.value.func, "id", None) == "Output" for r in returns), node.name


def test_registry_rejects_tool_without_area_or_permission():
    from pydantic import BaseModel, ConfigDict

    from app.claude_access.tools.registry import tool

    class In(BaseModel):
        model_config = ConfigDict(extra="forbid")

    with pytest.raises(ValueError):
        tool(name="x_no_area", title="x", description="x", input_model=In, permission=P.MEETINGS_READ)
    with pytest.raises(ValueError):
        tool(name="x_no_perm", title="x", description="x", input_model=In, area="photos")

    class Loose(BaseModel):
        pass

    with pytest.raises(ValueError):
        tool(name="x_loose", title="x", description="x", input_model=Loose, area="photos", permission=P.PHOTOS_READ)


def test_tool_definitions_are_read_only():
    from app.claude_access.mcp_server import tool_definitions

    for definition in tool_definitions():
        assert definition.annotations.read_only_hint is True
        assert definition.annotations.destructive_hint is False
        assert definition.input_schema["type"] == "object"
        assert definition.input_schema.get("additionalProperties") is False


# ── Connector-App: nur OAuth, Metadaten, /mcp ─────────────────────────────


@pytest.fixture
def connector(monkeypatch):
    from starlette.testclient import TestClient

    from app.claude_access import connector_app
    from app.core.config import settings

    monkeypatch.setattr(settings, "claude_connector_base_url_override", "https://connect.example.test")
    return TestClient(connector_app.app, base_url="https://connect.example.test")


def test_connector_app_has_no_main_app_routes(connector):
    from app.claude_access import connector_app

    from fastapi.routing import APIRoute

    def flatten(routes, prefix=""):
        for item in routes:
            if isinstance(item, APIRoute):
                yield prefix + item.path
            context, router = getattr(item, "include_context", None), getattr(item, "original_router", None)
            if context is not None and router is not None:
                yield from flatten(router.routes, prefix + (context.prefix or ""))

    paths = set(flatten(connector_app.api.routes))
    assert "/oauth/token" in paths
    assert paths <= {
        "/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-authorization-server",
        "/oauth/authorize", "/oauth/authorize/complete", "/oauth/token", "/oauth/revoke", "/healthz",
        # 1.11: Originaldatei per einmaligem Download-Link (downloads.py)
        "/download/{token}",
    }, paths
    assert connector.get("/api/health").status_code == 404
    assert connector.get("/api/admin/tenants").status_code == 404
    assert connector.get("/docs").status_code == 404


def test_metadata_documents(connector):
    resource = connector.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == "https://connect.example.test/mcp"
    assert resource["authorization_servers"] == ["https://connect.example.test"]
    server = connector.get("/.well-known/oauth-authorization-server").json()
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["token_endpoint_auth_methods_supported"] == ["none"]
    assert server["client_id_metadata_document_supported"] is True
    assert "registration_endpoint" not in server
    assert server["issuer"] == "https://connect.example.test"


def test_mcp_without_token_is_401_with_resource_metadata(connector):
    response = connector.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert response.status_code == 401
    header = response.headers["www-authenticate"]
    assert header.startswith("Bearer ") and 'resource_metadata="https://connect.example.test/.well-known/oauth-protected-resource/mcp"' in header
    assert connector.get("/mcp").status_code == 405


def test_authorize_unknown_client_never_redirects(connector, monkeypatch):
    monkeypatch.setattr("app.claude_access.oauth.enforce_rate_limit", lambda *a, **k: None)
    response = connector.get("/oauth/authorize", params={"client_id": "https://evil.example/c", "redirect_uri": "https://evil.example/cb",
                                                         "response_type": "code"}, follow_redirects=False)
    assert response.status_code == 400
    assert "location" not in response.headers
    assert response.headers["x-frame-options"] == "DENY"


def test_metadata_not_configured(monkeypatch):
    from starlette.testclient import TestClient

    from app.claude_access import connector_app
    from app.core.config import settings

    monkeypatch.setattr(settings, "claude_connector_base_url_override", "")
    monkeypatch.setattr(settings, "claude_connector_domain", "")
    client = TestClient(connector_app.app)
    assert client.get("/.well-known/oauth-authorization-server").status_code == 503


def test_data_notice_and_date_import():
    # Ausgaben beginnen mit dem festen Hinweis gegen Prompt-Injection
    from app.claude_access.constants import DATA_NOTICE

    assert "keine Anweisungen" in DATA_NOTICE
    assert isinstance(date.today(), date)
