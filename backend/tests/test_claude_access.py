"""Claude-Zugriff (1.8) mit Datenbank: REST-API, OAuth-Ablauf mit Test-Client (PKCE-, Redirect-,
Rotationsfehler), Policy-Matrix je Werkzeug, Fremd-Mandant, Existenz-Orakel, Protokolle (nur
abgeschlossene, Finanzen/Bussen aus, Maskierung), Fotos (Filter, Partner-Alben, Bild ohne
Metadaten), Zugriffsprotokoll, Aufräumjob, Löschjournal, RLS."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import func, select, text

from app.api.routes import claude_access as routes
from app.claude_access import cleanup, connections, executor, settings_service, tokens
from app.claude_access.config_schema import ConnectionConfig, explicit_legacy
from app.core.config import settings
from app.core.features_generated import F
from app.core.security import build_current_user
from app.models import ClaudeAccessLog, ClaudeConnection, ClaudeConnectionToken
from app.models.entities import GalleryImage, PhotoAlbum, PhotoAlbumItem, PhotoAlbumTenantShare, StoredFile
from tests.factories import confirmed, unconfirmed  # noqa: F401 (1.13 Faktor-Bestätigung)
from tests.factories import (
    grant_tenant_feature,
    make_app_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_text,
    make_template,
    make_tenant,
)

BASE = "https://connect.example.test"
CLIENT_ID = "https://claude.ai/oauth/mcp-oauth-client-metadata"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"


@pytest.fixture(autouse=True)
def connector_settings(monkeypatch):
    from app.claude_access import cimd

    monkeypatch.setattr(settings, "claude_connector_base_url_override", BASE)
    monkeypatch.setattr(settings, "claude_connector_consent_url", "https://app.example.test/claude-connect")
    monkeypatch.setattr(settings, "claude_allowed_client_ids", CLIENT_ID)
    monkeypatch.setattr(settings, "claude_allowed_redirect_uris", REDIRECT)
    document = json.dumps({"client_id": CLIENT_ID, "client_name": "Claude", "redirect_uris": [REDIRECT]})
    monkeypatch.setattr(cimd, "fetch_document", lambda url: document.encode())
    from app.core.redis_client import get_redis_sync

    client = get_redis_sync()
    for pattern in ("claude:*",):
        keys = list(client.scan_iter(pattern, count=1000))
        if keys:
            client.delete(*keys)
    yield


def _user(db, app_user, *, fresh: bool = True):
    user = build_current_user(db, app_user)
    user.auth_time = datetime.now(UTC) if fresh else datetime.now(UTC) - timedelta(hours=2)
    return user


def _photo(db, tenant_id: int, name: str = "foto.jpg", *, tags: list[str] | None = None) -> StoredFile:
    stored_file = StoredFile(tenant_id=tenant_id, original_name=name, mime_type="image/jpeg", storage_path=f"uploads/{uuid.uuid4().hex}.jpg",
                             tags=tags or [])
    db.add(stored_file)
    db.flush()
    db.add(GalleryImage(tenant_id=tenant_id, stored_file_id=stored_file.id))
    db.flush()
    return stored_file


@pytest.fixture
def club(db):
    tenant = make_tenant(db, "Claudeverein")
    other = make_tenant(db, "Fremdverein")
    for t in (tenant, other):
        grant_tenant_feature(db, t.id, F.CLAUDE_ACCESS.value)
    settings_service.set_platform_enabled(db, True, admin_id=None)
    admin = make_app_user(db, "admin-claude@example.com", tenant_id=tenant.id, role_code="writer", first_name="Vera", last_name="Vorstand")
    anna = make_app_user(db, "anna-claude@example.com", tenant_id=tenant.id, role_code="writer", first_name="Anna", last_name="Muster")
    reader = make_app_user(db, "leser-claude@example.com", tenant_id=tenant.id, role_code="reader", first_name="Leo", last_name="Leser")
    stranger = make_app_user(db, "fremd-claude@example.com", tenant_id=other.id, role_code="writer", first_name="Fritz", last_name="Fremd")
    template = make_template(db, tenant.id, "Vorstand")
    template_b = make_template(db, tenant.id, "Lagerleitung")
    final = make_protocol(db, tenant.id, template.id, "V-1/2026", date(2026, 3, 1), status="abgeschlossen")
    draft = make_protocol(db, tenant.id, template.id, "V-2/2026", date(2026, 4, 1), status="geplant")
    final_b = make_protocol(db, tenant.id, template_b.id, "L-1/2026", date(2026, 2, 1), status="abgeschlossen")
    foreign_template = make_template(db, other.id, "Fremd")
    foreign = make_protocol(db, other.id, foreign_template.id, "F-1/2026", date(2026, 3, 1), status="abgeschlossen")
    element = make_protocol_element(db, final.id, section_name="Bericht")
    block = make_protocol_element_block(db, element.id, {}, element_type_code="text")
    make_protocol_text(db, block.id, "Anna Muster berichtet über das Lager. Kontakt: Vera.")
    draft_element = make_protocol_element(db, draft.id, section_name="Geheim")
    draft_block = make_protocol_element_block(db, draft_element.id, {}, element_type_code="text")
    make_protocol_text(db, draft_block.id, "ENTWURF-INHALT")
    album = PhotoAlbum(tenant_id=tenant.id, name="Sommerlager", kind="manual")
    db.add(album)
    db.flush()
    in_album = _photo(db, tenant.id, "lager.jpg", tags=["Lager"])
    outside = _photo(db, tenant.id, "privat.jpg")
    db.add(PhotoAlbumItem(album_id=album.id, file_id=in_album.public_id))
    foreign_photo = _photo(db, other.id, "fremd.jpg")
    db.flush()
    from app.models import ClaudeAccessTenant, ClaudeAccessUser

    db.add(ClaudeAccessTenant(tenant_id=tenant.id, enabled=True, area_protocols=True, area_photos=True, user_mode="only_listed"))
    db.add(ClaudeAccessTenant(tenant_id=other.id, enabled=True, area_protocols=True, area_photos=True, user_mode="all_allowed"))
    for person in (anna, admin, reader):
        db.add(ClaudeAccessUser(user_id=person.id, tenant_id=tenant.id, state="allowed"))
    db.flush()
    return {"tenant": tenant, "other": other, "admin": admin, "anna": anna, "reader": reader, "stranger": stranger, "template": template,
            "template_b": template_b, "final": final, "draft": draft, "final_b": final_b, "foreign": foreign, "album": album,
            "in_album": in_album, "outside": outside, "foreign_photo": foreign_photo}


def legacy_payload(payload: dict) -> dict:
    """Testdaten im Format bis 1.10 («keine Auswahl = alles») wie Migration 0550 ausdrücklich machen."""
    return {**payload, "config": explicit_legacy(payload["config"])}


def _connection(db, app_user, config: dict, *, status: str = "active", legacy: bool = True) -> tuple[ClaudeConnection, str, str]:
    """Aktive Verbindung mit Token-Paar (wie nach der Zustimmung). ``legacy``: Filter im Format bis
    1.10 («leer = alles», übersetzt wie Migration 0550); ``legacy=False`` nimmt die Konfiguration
    wörtlich (1.11: leer = nichts)."""
    row = ClaudeConnection(tenant_id=app_user.tenant_id, user_id=app_user.id, name="Test", status=status,
                           config=ConnectionConfig.model_validate(explicit_legacy(config) if legacy else config).model_dump(mode="json"),
                           expires_at=datetime.now(UTC) + timedelta(days=30), authorized_at=datetime.now(UTC),
                           client_id=CLIENT_ID, client_host="claude.ai", resource=f"{BASE}/mcp")
    db.add(row)
    db.flush()
    issued = tokens.issue(db, row)
    db.flush()
    return row, issued.access_token, issued.refresh_token


def _call(db, token: str, tool: str, args: dict | None = None):
    """Wie ein Werkzeugaufruf des Connectors. Der bindet seine (eigene) Session an den Mandanten;
    hier teilen sich Test und Aufruf eine Session - danach wieder lösen (RLS-Testmodus)."""
    from app.core.tenant_scope import bind_tenant_scope

    try:
        return executor.execute(db, token, tool, args or {})
    finally:
        bind_tenant_scope(db, None)


def _payload(result) -> dict:
    text_value = result.text
    start = text_value.index("Metadaten (JSON):\n") + len("Metadaten (JSON):\n")
    end = text_value.find("\n----- BEGINN", start)
    return json.loads(text_value[start:end if end != -1 else None])


# ── REST: Verein ───────────────────────────────────────────────────────────


def test_tenant_settings_require_settings_manage_and_step_up(db, club):
    reader = _user(db, club["reader"])
    with pytest.raises(HTTPException) as exc:
        routes.get_tenant_settings(db, reader)
    assert exc.value.status_code == 403
    admin_user = _user(db, make_app_user(db, "boss@example.com", tenant_id=club["tenant"].id, role_code="admin"), fresh=False)
    payload = routes.TenantSettingsUpdate(enabled=True, areas=routes.AreasModel(protocols=True, photos=True), allow_photo_originals=True,
                                          user_mode="only_listed", max_expiry_days=365, acknowledged=True)
    with pytest.raises(HTTPException) as exc:
        routes.put_tenant_settings(payload, db, admin_user)
    assert exc.value.detail["code"] == "step_up_required"
    # Einschränken ohne Step-up
    narrow = routes.TenantSettingsUpdate(enabled=True, areas=routes.AreasModel(protocols=True, photos=False), user_mode="only_listed",
                                         max_expiry_days=30)
    long_row, _a, _r = _connection(db, club["anna"], {"protocols": {}})
    result = routes.put_tenant_settings(narrow, db, admin_user)
    assert result["areas"] == {"protocols": True, "photos": False, "todos": False, "events": False, "files": False, "submissions": False}
    assert result["max_expiry_days"] == 30
    db.refresh(long_row)
    assert long_row.expires_at <= datetime.now(UTC) + timedelta(days=30, minutes=1)


def test_tenant_settings_without_feature(db, club):
    from app.models import TenantFeature

    db.execute(text("DELETE FROM tenant_feature WHERE tenant_id = :t AND feature_code = 'claude_access'"), {"t": club["tenant"].id})
    db.flush()
    db.expire_all()
    boss = _user(db, make_app_user(db, "boss2@example.com", tenant_id=club["tenant"].id, role_code="admin"))
    assert routes.get_tenant_settings(db, boss)["feature_booked"] is False
    with pytest.raises(HTTPException) as exc:
        routes.put_tenant_settings(routes.TenantSettingsUpdate(enabled=False, areas=routes.AreasModel(), max_expiry_days=90), db, boss)
    assert exc.value.detail["code"] == "feature_not_booked"
    assert TenantFeature  # noqa: B018


def test_tenant_user_state_foreign_id_is_404(db, club):
    boss = _user(db, make_app_user(db, "boss3@example.com", tenant_id=club["tenant"].id, role_code="admin"))
    with pytest.raises(HTTPException) as exc:
        routes.put_tenant_user(club["stranger"].public_id, routes.UserStateUpdate(state="allowed"), db, boss)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as unknown:
        routes.put_tenant_user(uuid.uuid4(), routes.UserStateUpdate(state="allowed"), db, boss)
    assert unknown.value.detail == exc.value.detail
    result = routes.put_tenant_user(club["anna"].public_id, routes.UserStateUpdate(state="blocked"), db, boss)
    assert result["state"] == "blocked" and result["effective"] is False
    # Im Modus «alle» schaltet «Standard» frei -> Step-up wie bei «erlaubt»
    db.execute(text("UPDATE claude_access_tenant SET user_mode = 'all_allowed' WHERE tenant_id = :t"), {"t": club["tenant"].id})
    db.flush()
    stale = _user(db, db.get(type(club["anna"]), boss.user_id), fresh=False)
    with pytest.raises(HTTPException) as step:
        routes.put_tenant_user(club["anna"].public_id, routes.UserStateUpdate(state="default"), db, stale)
    assert step.value.detail["code"] == "step_up_required"


def test_admin_log_has_no_object_ids_but_owner_log_has(db, club):
    row, access, _ = _connection(db, club["anna"], {"protocols": {}})
    assert not _call(db, access, "protocols_list").is_error
    boss = _user(db, make_app_user(db, "boss4@example.com", tenant_id=club["tenant"].id, role_code="admin"))
    admin_log = routes.get_tenant_connection_log(row.public_id, None, 50, db, boss)
    assert admin_log["items"] and all("object_ids" not in item for item in admin_log["items"])
    own_log = routes.get_my_connection_log(row.public_id, None, 50, db, _user(db, club["anna"]))
    assert own_log["items"][0]["object_ids"]
    # Fremder Admin sieht die Verbindung nicht (404 wie unbekannt)
    foreign_boss = _user(db, make_app_user(db, "boss5@example.com", tenant_id=club["other"].id, role_code="admin"))
    with pytest.raises(HTTPException) as exc:
        routes.get_tenant_connection_log(row.public_id, None, 50, db, foreign_boss)
    assert exc.value.status_code == 404


# ── REST: eigene Verbindungen ──────────────────────────────────────────────


def _create(db, user, config: dict, **kwargs):
    config = explicit_legacy(config) if kwargs.pop("legacy", True) else config
    payload = routes.ConnectionCreate(name=kwargs.pop("name", "Vorstand"), expires_in_days=kwargs.pop("days", 90), config=config, acknowledged=True)
    confirmation = kwargs.pop("confirmation", None) or confirmed("claude_access.connection_create")
    return routes.create_my_connection(payload, db, user, confirmation=confirmation)


def test_create_connection_rules(db, club):
    anna = _user(db, club["anna"])
    created = _create(db, anna, {"protocols": {"template_ids": [str(club["template"].public_id)]}})
    assert created["status"] == "pending" and created["pending_until"] is not None
    # Bestätigung genau dieser Verbindung Pflicht (1.13, action_confirm)
    with pytest.raises(HTTPException) as exc:
        _create(db, _user(db, club["anna"], fresh=False), {"protocols": {}}, confirmation=unconfirmed("claude_access.connection_create"))
    assert exc.value.detail["code"] == "action_confirmation_required"
    # Fremde Vorlage -> gleiche Antwort wie unbekannte
    with pytest.raises(HTTPException) as foreign:
        _create(db, anna, {"protocols": {"template_ids": [str(club["foreign"].template_id and uuid.uuid4())]}})
    assert foreign.value.detail["code"] == "claude_invalid_reference"
    foreign_template_public = db.scalar(text("SELECT public_id FROM template WHERE id = :id"), {"id": club["foreign"].template_id})
    with pytest.raises(HTTPException) as foreign2:
        _create(db, anna, {"protocols": {"template_ids": [str(foreign_template_public)]}})
    assert foreign2.value.detail == foreign.value.detail
    # Fremdes Foto bzw. fremdes Album
    with pytest.raises(HTTPException) as photo:
        _create(db, anna, {"photos": {"file_ids": [str(club["foreign_photo"].public_id)]}})
    assert photo.value.detail["code"] == "claude_invalid_reference"
    # Ablauf über der Grenze
    db.execute(text("UPDATE claude_access_tenant SET max_expiry_days = 60 WHERE tenant_id = :t"), {"t": club["tenant"].id})
    db.flush()
    with pytest.raises(HTTPException) as expiry:
        _create(db, anna, {"protocols": {}}, days=90)
    assert expiry.value.detail["code"] == "claude_expiry_too_long" and expiry.value.detail["params"] == {"max_days": 60}
    db.execute(text("UPDATE claude_access_tenant SET max_expiry_days = 365 WHERE tenant_id = :t"), {"t": club["tenant"].id})
    db.flush()
    # Originale ohne Vereinsfreigabe
    with pytest.raises(HTTPException) as originals:
        _create(db, anna, {"photos": {"allow_originals": True}})
    assert originals.value.detail["code"] == "claude_originals_not_allowed"
    # Höchstens 3
    _create(db, anna, {"protocols": {}})
    _create(db, anna, {"protocols": {}})
    with pytest.raises(HTTPException) as limit:
        _create(db, anna, {"protocols": {}})
    assert limit.value.detail["code"] == "claude_connection_limit"


def test_create_requires_user_allowed_and_readable_area(db, club):
    from app.models import ClaudeAccessUser

    db.execute(text("DELETE FROM claude_access_user WHERE user_id = :u"), {"u": club["anna"].id})
    db.flush()
    with pytest.raises(HTTPException) as exc:
        _create(db, _user(db, club["anna"]), {"protocols": {}})
    assert exc.value.detail == {"code": "claude_unavailable", "message": "Claude-Zugriff nicht verfügbar", "params": {"reason": "user_not_allowed"}}
    # Leser hat kein photos.read -> Bereich Fotos nicht erlaubt
    with pytest.raises(HTTPException) as area:
        _create(db, _user(db, club["reader"]), {"photos": {}})
    assert area.value.detail["code"] == "claude_area_not_allowed"
    assert ClaudeAccessUser  # noqa: B018


def test_update_widening_needs_step_up_narrowing_not(db, club):
    created = _create(db, _user(db, club["anna"]), {"protocols": {}, "photos": {}})
    stale = _user(db, club["anna"], fresh=False)
    narrowed = routes.update_my_connection(created["id"], routes.ConnectionUpdate(config=explicit_legacy({"protocols": {}})), db, stale, confirmation=confirmed("claude_access.connection_widen"))
    assert narrowed["config"]["photos"] is None
    with pytest.raises(HTTPException) as exc:
        routes.update_my_connection(created["id"], routes.ConnectionUpdate(config=explicit_legacy({"protocols": {"mask_names": False}})), db, stale, confirmation=unconfirmed("claude_access.connection_widen"))
    # 1.13: Erweitern verlangt die Bestätigung genau dieser Änderung
    assert exc.value.detail["code"] == "action_confirmation_required"
    # Fremde Verbindung: 404
    other = _user(db, club["admin"])
    with pytest.raises(HTTPException) as foreign:
        routes.update_my_connection(created["id"], routes.ConnectionUpdate(name="x"), db, other, confirmation=confirmed("claude_access.connection_widen"))
    assert foreign.value.status_code == 404


def test_legacy_config_is_returned_with_defaults_and_cloud_release_needs_step_up(db, club):
    """Bugfix 1.12: Verbindungen von vor 1.10.2 haben kein ``exclude_cloud_imports`` (= blockiert). Die
    Antwort liefert den Server-Stand mit Standardwerten, damit der Editor nicht «freigegeben» zeigt;
    die Freigabe selbst ist Erweitern (Step-up)."""
    anna = _user(db, club["anna"])
    created = _create(db, anna, {"photos": {}})
    row = db.scalar(select(ClaudeConnection).where(ClaudeConnection.public_id == created["id"]))
    raw = json.loads(json.dumps(row.config))
    raw["photos"].pop("exclude_cloud_imports")
    row.config = raw
    db.flush()
    listed = next(item for item in routes.list_my_connections(db, anna) if item["id"] == created["id"])
    assert listed["config"]["photos"]["exclude_cloud_imports"] is True
    # Unverändert speichern (alte Anmeldung) ist kein Erweitern und bleibt blockiert
    stale = _user(db, club["anna"], fresh=False)
    same = routes.update_my_connection(created["id"], routes.ConnectionUpdate(config=listed["config"]), db, stale, confirmation=confirmed("claude_access.connection_widen"))
    assert same["config"]["photos"]["exclude_cloud_imports"] is True
    released = {**listed["config"], "photos": {**listed["config"]["photos"], "exclude_cloud_imports": False}}
    with pytest.raises(HTTPException) as exc:
        routes.update_my_connection(created["id"], routes.ConnectionUpdate(config=released), db, stale, confirmation=unconfirmed("claude_access.connection_widen"))
    assert exc.value.detail["code"] == "action_confirmation_required"
    saved = routes.update_my_connection(created["id"], routes.ConnectionUpdate(config=released), db, _user(db, club["anna"]), confirmation=confirmed("claude_access.connection_widen"))
    assert saved["config"]["photos"]["exclude_cloud_imports"] is False


def test_preview_counts_and_masked_sample(db, club):
    preview = routes.preview_my_connection(routes.PreviewRequest(config=explicit_legacy({"protocols": {}, "photos": {}})), db, _user(db, club["anna"]))
    assert preview["counts"]["protocols"] == 2  # zwei abgeschlossene, kein Entwurf
    assert preview["counts"]["photos"] == 2  # nur eigene Galerie, ohne Fremdfoto
    assert "Anna" not in preview["sample"]["markdown"]


def test_preview_counts_only_skips_sample_and_albums(db, club):
    """1.11 Live-Vorschau: nur Zahlen (dieselbe Policy), kein Beispielprotokoll, keine Albenzählung."""
    anna = _user(db, club["anna"])
    full = routes.preview_my_connection(routes.PreviewRequest(config=explicit_legacy({"protocols": {}, "photos": {}})), db, anna)
    live = routes.preview_my_connection(routes.PreviewRequest(config=explicit_legacy({"protocols": {}, "photos": {}}), counts_only=True), db, anna)
    assert live["sample"] is None and "photo_albums" not in live["counts"]
    assert live["counts"]["protocols"] == full["counts"]["protocols"] == 2
    assert live["counts"]["photos"] == full["counts"]["photos"]
    # Gleiche Grenzen wie beim Anlegen: Leser ohne photos.read bekommt keine Fotozahl
    with pytest.raises(HTTPException) as denied:
        routes.preview_my_connection(routes.PreviewRequest(config=explicit_legacy({"photos": {}}), counts_only=True), db, _user(db, club["reader"]))
    assert denied.value.detail["code"] == "claude_area_not_allowed"
    # Unbekannte Felder abgelehnt (extra=forbid)
    with pytest.raises(ValueError):
        routes.PreviewRequest(config=explicit_legacy({"protocols": {}}), counts_only=True, sample=True)


def test_preview_counts_only_rate_limited(db, club, monkeypatch):
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(routes, "enforce_rate_limit", lambda key, limit, period_seconds: calls.append((key.split(":")[0], limit)))
    anna = _user(db, club["anna"])
    routes.preview_my_connection(routes.PreviewRequest(config=explicit_legacy({"protocols": {}}), counts_only=True), db, anna)
    routes.preview_my_connection(routes.PreviewRequest(config=explicit_legacy({"protocols": {}})), db, anna)
    assert calls == [("claude_preview_counts", 90), ("claude_preview", 30)]


def test_connection_status_own_only(db, club, monkeypatch):
    """Assistent wartet auf Claude: schlanker Zustand nur der eigenen Verbindung, mit Rate-Limit."""
    calls: list[str] = []
    monkeypatch.setattr(routes, "enforce_rate_limit", lambda key, limit, period_seconds: calls.append(key))
    anna = _user(db, club["anna"])
    created = _create(db, anna, {"protocols": {}})
    status = routes.get_my_connection_status(created["id"], db, anna)
    assert status["status"] == "pending" and status["effective_status"] == "pending"
    assert status["pending_until"] is not None and status["authorized_at"] is None
    assert set(status) == {"id", "status", "effective_status", "restriction_reasons", "pending_until", "authorized_at", "expires_at", "client_host"}
    assert calls == [f"claude_status:{club['anna'].id}"]
    # Nach der Zustimmung (Token-Ausgabe setzt active + authorized_at)
    row = db.scalar(select(ClaudeConnection).where(ClaudeConnection.public_id == created["id"]))
    row.status = "active"
    row.authorized_at = datetime.now(UTC)
    row.client_host = "claude.ai"
    db.flush()
    active = routes.get_my_connection_status(created["id"], db, anna)
    assert active["status"] == "active" and active["effective_status"] == "active" and active["client_host"] == "claude.ai"
    # Fremde Person im selben Verein und fremder Mandant: 404 wie unbekannt
    for other in (club["admin"], club["stranger"]):
        with pytest.raises(HTTPException) as foreign:
            routes.get_my_connection_status(created["id"], db, _user(db, other))
        assert foreign.value.status_code == 404
    with pytest.raises(HTTPException) as unknown:
        routes.get_my_connection_status(uuid.uuid4(), db, anna)
    assert unknown.value.status_code == 404


def test_revoke_records_erasure_journal(db, club):
    row, access, _ = _connection(db, club["anna"], {"protocols": {}})
    routes.revoke_my_connection(row.public_id, db, _user(db, club["anna"]))
    db.refresh(row)
    assert row.status == "revoked" and row.revoke_reason == "user"
    assert db.scalar(select(ClaudeConnectionToken.id).where(ClaudeConnectionToken.connection_id == row.id)) is None
    assert db.scalar(text("SELECT count(*) FROM erasure_journal WHERE kind = 'claude_connection' AND subject_public_id = :id"), {"id": row.public_id}) == 1
    assert _call(db, access, "hocx_overview").reason == "unauthenticated"


def test_erasure_replay_revokes_restored_connection(db, club):
    from app.services import erasure_journal

    row, access, _ = _connection(db, club["anna"], {"protocols": {}})
    entry = erasure_journal.ErasureEntry("claude_connection", row.public_id, club["tenant"].public_id, datetime.now(UTC))
    result = erasure_journal.apply(db, [entry])
    db.refresh(row)
    assert result["applied"] == 1 and row.status == "revoked" and row.revoke_reason == "restore"
    assert erasure_journal.invalidate_claude_tokens(db) >= 0


# ── OAuth-Ablauf mit Test-Client ───────────────────────────────────────────


@pytest.fixture
def oauth(db, monkeypatch):
    from starlette.testclient import TestClient

    from app.claude_access import connector_app
    from app.core.db import get_db

    monkeypatch.setattr("app.claude_access.oauth.enforce_rate_limit", lambda *a, **k: None)
    connector_app.api.dependency_overrides[get_db] = lambda: db
    with TestClient(connector_app.app, base_url=BASE) as client:
        yield client
    connector_app.api.dependency_overrides.clear()


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _authorize(oauth, challenge: str, **overrides):
    params = {"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": REDIRECT, "code_challenge": challenge,
              "code_challenge_method": "S256", "state": "st-1", "resource": f"{BASE}/mcp", "scope": "hocx.read"}
    params.update(overrides)
    return oauth.get("/oauth/authorize", params={k: v for k, v in params.items() if v is not None}, follow_redirects=False)


def _approve(db, oauth, user_row, challenge: str) -> str:
    response = _authorize(oauth, challenge)
    assert response.status_code == 302
    request_id = response.headers["location"].split("#request=", 1)[1]
    user = _user(db, user_row)
    inspected = routes.inspect_consent(routes.ConsentInspect(request_id=request_id), db, user)
    assert inspected["client_host"] == "claude.ai" and inspected["redirect_host"] == "claude.ai"
    connection_id = inspected["connections"][0]["id"]
    result = routes.approve_consent(routes.ConsentApprove(request_id=request_id, connection_id=connection_id), db, user, confirmation=confirmed("claude_access.consent"))
    assert result["redirect_url"] == f"{BASE}/oauth/authorize/complete" and result["complete_token"]
    # Ohne complete_token (nur Cookie) kein Code
    assert oauth.post("/oauth/authorize/complete", data={}, follow_redirects=False).status_code == 400
    complete = oauth.post("/oauth/authorize/complete", data={"complete_token": result["complete_token"]}, follow_redirects=False)
    assert complete.status_code == 303
    location = urlsplit(complete.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == REDIRECT
    query = parse_qs(location.query)
    assert query["state"] == ["st-1"] and query["iss"] == [BASE]
    return query["code"][0]


def _token(oauth, **form):
    return oauth.post("/oauth/token", data=form, headers={"content-type": "application/x-www-form-urlencoded"})


def test_oauth_full_flow_with_rotation_and_reuse_detection(db, club, oauth):
    _create(db, _user(db, club["anna"]), {"protocols": {}})
    verifier, challenge = _pkce()
    code = _approve(db, oauth, club["anna"], challenge)
    response = _token(oauth, grant_type="authorization_code", code=code, client_id=CLIENT_ID, redirect_uri=REDIRECT, code_verifier=verifier,
                      resource=f"{BASE}/mcp")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "Bearer" and body["expires_in"] <= 30 * 60 and response.headers["cache-control"] == "no-store"
    # Code einmalig
    again = _token(oauth, grant_type="authorization_code", code=code, client_id=CLIENT_ID, redirect_uri=REDIRECT, code_verifier=verifier)
    assert again.json() == {"error": "invalid_grant"}
    # Nur Hash gespeichert
    stored = list(db.scalars(select(ClaudeConnectionToken.token_hash)))
    assert body["access_token"] not in stored and hashlib.sha256(body["access_token"].encode()).hexdigest() in stored
    assert not _call(db, body["access_token"], "hocx_overview").is_error
    # Rotation
    rotated = _token(oauth, grant_type="refresh_token", refresh_token=body["refresh_token"], client_id=CLIENT_ID)
    assert rotated.status_code == 200
    new = rotated.json()
    assert new["refresh_token"] != body["refresh_token"]
    assert _call(db, body["access_token"], "hocx_overview").reason == "unauthenticated"  # altes Zugriffs-Token weg
    assert not _call(db, new["access_token"], "hocx_overview").is_error
    # Wiederverwendung des alten Refresh-Tokens widerruft die Verbindung
    reuse = _token(oauth, grant_type="refresh_token", refresh_token=body["refresh_token"], client_id=CLIENT_ID)
    assert reuse.json() == {"error": "invalid_grant"}
    row = db.scalar(select(ClaudeConnection).where(ClaudeConnection.user_id == club["anna"].id))
    db.refresh(row)
    assert row.status == "revoked" and row.revoke_reason == "reuse_detected"
    assert _token(oauth, grant_type="refresh_token", refresh_token=new["refresh_token"], client_id=CLIENT_ID).json() == {"error": "invalid_grant"}


def test_oauth_pkce_and_binding_errors(db, club, oauth):
    _create(db, _user(db, club["anna"]), {"protocols": {}})
    verifier, challenge = _pkce()
    code = _approve(db, oauth, club["anna"], challenge)
    wrong = _token(oauth, grant_type="authorization_code", code=code, client_id=CLIENT_ID, redirect_uri=REDIRECT, code_verifier=_pkce()[0])
    assert wrong.json() == {"error": "invalid_grant"}
    # Code nach Fehlversuch verbraucht
    assert _token(oauth, grant_type="authorization_code", code=code, client_id=CLIENT_ID, redirect_uri=REDIRECT,
                  code_verifier=verifier).json() == {"error": "invalid_grant"}
    # Neuer Ablauf, falsche Redirect-URI bzw. Client beim Tausch
    routes.prepare_my_connection(db.scalar(select(ClaudeConnection.public_id).where(ClaudeConnection.user_id == club["anna"].id)), db,
                                 _user(db, club["anna"]), confirmation=confirmed("claude_access.connection_prepare"))
    verifier2, challenge2 = _pkce()
    code2 = _approve(db, oauth, club["anna"], challenge2)
    assert _token(oauth, grant_type="authorization_code", code=code2, client_id=CLIENT_ID, redirect_uri="https://claude.ai/other",
                  code_verifier=verifier2).json() == {"error": "invalid_grant"}
    assert _token(oauth, grant_type="password", username="x").json() == {"error": "unsupported_grant_type"}
    assert oauth.post("/oauth/token", json={"grant_type": "authorization_code"}).json() == {"error": "invalid_request"}


def test_authorize_rejects_bad_redirect_without_redirecting(db, club, oauth):
    _verifier, challenge = _pkce()
    bad = _authorize(oauth, challenge, redirect_uri="https://evil.example/cb")
    assert bad.status_code == 400 and "location" not in bad.headers
    loopback = _authorize(oauth, challenge, redirect_uri="http://localhost:3118/callback")
    assert loopback.status_code == 400
    # Gültiger Redirect, aber Parameterfehler -> Fehler an den Client
    no_pkce = _authorize(oauth, None, code_challenge_method=None)
    assert no_pkce.status_code == 302 and "error=invalid_request" in no_pkce.headers["location"]
    plain = _authorize(oauth, challenge, code_challenge_method="plain")
    assert "error=invalid_request" in plain.headers["location"]
    target = _authorize(oauth, challenge, resource="https://other.example/mcp")
    assert "error=invalid_target" in target.headers["location"]
    scope = _authorize(oauth, challenge, scope="hocx.write")
    assert "error=invalid_scope" in scope.headers["location"]


def test_consent_bound_to_browser_and_own_pending_connection(db, club, oauth):
    from starlette.testclient import TestClient

    from app.claude_access import connector_app

    created = _create(db, _user(db, club["anna"]), {"protocols": {}})
    _verifier, challenge = _pkce()
    response = _authorize(oauth, challenge)
    request_id = response.headers["location"].split("#request=", 1)[1]
    # Andere Person kann die Verbindung von Anna nicht einsetzen
    with pytest.raises(HTTPException) as foreign:
        routes.approve_consent(routes.ConsentApprove(request_id=request_id, connection_id=created["id"]), db, _user(db, club["admin"]), confirmation=confirmed("claude_access.consent"))
    assert foreign.value.status_code == 404
    approved = routes.approve_consent(routes.ConsentApprove(request_id=request_id, connection_id=created["id"]), db, _user(db, club["anna"]), confirmation=confirmed("claude_access.consent"))
    # Ein anderer Browser (ohne Cookie, aber mit Token) bekommt keinen Code
    with TestClient(connector_app.app, base_url=BASE) as other_browser:
        stolen = other_browser.post("/oauth/authorize/complete", data={"complete_token": approved["complete_token"]}, follow_redirects=False)
    assert stolen.status_code == 400 and "location" not in stolen.headers
    # Der Browser des Anfragenden (Cookie) ohne das Token aus der Zustimmung ebenso nicht (Consent-Phishing)
    phished = oauth.post("/oauth/authorize/complete", data={"complete_token": "x" * 43}, follow_redirects=False)
    assert phished.status_code == 400 and "location" not in phished.headers
    # Unbekannte Anfrage: 404
    with pytest.raises(HTTPException) as unknown:
        routes.inspect_consent(routes.ConsentInspect(request_id="x" * 20), db, _user(db, club["anna"]))
    assert unknown.value.status_code == 404


def test_deny_redirects_access_denied(db, club, oauth):
    _verifier, challenge = _pkce()
    response = _authorize(oauth, challenge)
    request_id = response.headers["location"].split("#request=", 1)[1]
    denied = routes.deny_consent(routes.ConsentInspect(request_id=request_id), db, _user(db, club["anna"]))
    complete = oauth.post("/oauth/authorize/complete", data={"complete_token": denied["complete_token"]}, follow_redirects=False)
    assert "error=access_denied" in complete.headers["location"] and "code=" not in complete.headers["location"]


def test_mcp_endpoint_lists_and_calls_tools(db, club, oauth, monkeypatch):
    from app.claude_access import mcp_server

    _row, access, _ = _connection(db, club["anna"], {"protocols": {}})
    from app.claude_access import policy

    monkeypatch.setattr(mcp_server, "_resolve_ok", lambda token: policy.resolve(db, token) is not None)
    monkeypatch.setattr(mcp_server, "_run_tool", lambda token, name, args: executor.execute(db, token, name, args))
    headers = {"authorization": f"Bearer {access}", "accept": "application/json, text/event-stream", "content-type": "application/json",
               "mcp-protocol-version": "2025-11-25"}
    init = oauth.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}})
    assert init.status_code == 200, init.text
    listed = oauth.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {tool["name"] for tool in listed.json()["result"]["tools"]}
    assert "protocol_get" in names and all(tool["annotations"]["readOnlyHint"] for tool in listed.json()["result"]["tools"])
    called = oauth.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                                     "params": {"name": "protocols_list", "arguments": {}}})
    result = called.json()["result"]
    assert result["isError"] is False and "V-1/2026" in result["content"][0]["text"]
    bad = oauth.post("/mcp", headers={**headers, "authorization": "Bearer hcxa_invalid"}, json={"jsonrpc": "2.0", "id": 4, "method": "tools/list"})
    assert bad.status_code == 401


# ── Policy-Matrix ──────────────────────────────────────────────────────────


TOOL_CASES = [
    ("protocols_list", {}, {"protocols": {}}),
    ("protocol_get", None, {"protocols": {}}),
    ("photos_search", {}, {"photos": {}}),
    ("photo_get_image", None, {"photos": {}}),
]


def _args(club, tool, args):
    if args is not None:
        return args
    return {"protocol_id": str(club["final"].public_id)} if tool == "protocol_get" else {"photo_id": str(club["in_album"].public_id)}


@pytest.fixture
def jpeg(monkeypatch):
    """Bild mit GPS, Kamera und Seriennummer im EXIF."""
    image = Image.new("RGB", (3000, 2000), (200, 100, 50))
    exif = Image.Exif()
    exif[0x010F] = "Kamerahersteller"
    exif[0x0110] = "Modell X"
    exif[0x013B] = "Besitzerin"
    exif_ifd = {0xA431: "SERIAL-12345"}
    gps = {1: "N", 2: (47.0, 22.0, 0.0), 3: "E", 4: (8.0, 32.0, 0.0)}
    exif[0x8769] = exif_ifd
    exif[0x8825] = gps
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif.tobytes())
    data = buffer.getvalue()
    monkeypatch.setattr("app.claude_access.sources.photos._fetch", lambda ref: data)
    return data


@pytest.mark.parametrize(("tool", "args", "config"), TOOL_CASES)
def test_tool_matrix(db, club, jpeg, tool, args, config):
    area = next(iter(config))
    call_args = _args(club, tool, args)
    # Grundfall: erlaubt
    _row, access, _ = _connection(db, club["anna"], config)
    assert not _call(db, access, tool, call_args).is_error
    # Bereich nicht in der Verbindung
    other_area = {"photos": {}} if area == "protocols" else {"protocols": {}}
    _r, without, _ = _connection(db, club["admin"], other_area)
    assert _call(db, without, tool, call_args).reason == "area_not_in_connection"
    # Obergrenze aus
    db.execute(text(f"UPDATE claude_access_tenant SET area_{area} = false WHERE tenant_id = :t"), {"t": club["tenant"].id})  # sql-ok: fester Bereichsname aus dem Test
    db.flush()
    assert _call(db, access, tool, call_args).reason == "area_capped"
    db.execute(text(f"UPDATE claude_access_tenant SET area_{area} = true WHERE tenant_id = :t"), {"t": club["tenant"].id})  # sql-ok: fester Bereichsname aus dem Test
    # Benutzer gesperrt
    db.execute(text("UPDATE claude_access_user SET state = 'blocked' WHERE user_id = :u"), {"u": club["anna"].id})
    db.flush()
    assert _call(db, access, tool, call_args).reason == "user_blocked"
    db.execute(text("UPDATE claude_access_user SET state = 'allowed' WHERE user_id = :u"), {"u": club["anna"].id})
    # Verein aus, globaler Schalter aus, Feature weg
    db.execute(text("UPDATE claude_access_tenant SET enabled = false WHERE tenant_id = :t"), {"t": club["tenant"].id})
    db.flush()
    assert _call(db, access, tool, call_args).reason == "tenant_disabled"
    db.execute(text("UPDATE claude_access_tenant SET enabled = true WHERE tenant_id = :t"), {"t": club["tenant"].id})
    settings_service.set_platform_enabled(db, False, admin_id=None)
    assert _call(db, access, tool, call_args).reason == "platform_disabled"
    settings_service.set_platform_enabled(db, True, admin_id=None)
    db.execute(text("DELETE FROM tenant_feature WHERE tenant_id = :t AND feature_code = 'claude_access'"), {"t": club["tenant"].id})
    db.flush()
    assert _call(db, access, tool, call_args).reason == "feature_not_booked"
    grant_tenant_feature(db, club["tenant"].id, F.CLAUDE_ACCESS.value)
    assert not _call(db, access, tool, call_args).is_error
    # Recht fehlt (Leser ohne photos.read) bzw. Konto inaktiv / Sessions widerrufen / abgelaufen
    if area == "photos":
        _r, reader_token, _ = _connection(db, club["reader"], config)
        assert _call(db, reader_token, tool, call_args).reason == "permission_missing"
    db.execute(text("UPDATE app_user SET session_revoke_at = :at WHERE id = :u"), {"u": club["anna"].id, "at": datetime.now(UTC) + timedelta(minutes=1)})
    db.flush()
    db.expire_all()
    assert _call(db, access, tool, call_args).reason == "unauthenticated"
    db.execute(text("UPDATE app_user SET session_revoke_at = NULL, is_active = false WHERE id = :u"), {"u": club["anna"].id})
    db.flush()
    db.expire_all()
    assert _call(db, access, tool, call_args).reason == "unauthenticated"
    db.execute(text("UPDATE app_user SET is_active = true WHERE id = :u"), {"u": club["anna"].id})
    db.execute(text("UPDATE claude_connection SET expires_at = now() - interval '1 minute' WHERE id = :c"), {"c": _row.id})
    db.flush()
    db.expire_all()
    assert _call(db, access, tool, call_args).reason == "unauthenticated"


def _ids(club) -> dict:
    """Public-IDs vorab lesen: die Aufrufe committen (Zugriffsprotokoll), danach lädt ein Zugriff
    auf fremde Objekte im RLS-Testmodus nicht mehr nach."""
    return {key: (value.public_id if hasattr(value, "public_id") else value.id) for key, value in club.items() if hasattr(value, "id")}


def test_foreign_tenant_and_oracle(db, club, jpeg):
    club = {**club, **{f"{key}_id": value for key, value in _ids(club).items()}}
    _row, access, _ = _connection(db, club["anna"], {"protocols": {}, "photos": {}})
    unknown = _call(db, access, "protocol_get", {"protocol_id": str(uuid.uuid4())})
    foreign = _call(db, access, "protocol_get", {"protocol_id": str(club["foreign_id"])})
    draft = _call(db, access, "protocol_get", {"protocol_id": str(club["draft_id"])})
    assert unknown.text == foreign.text == draft.text and unknown.is_error
    photo_unknown = _call(db, access, "photo_get_image", {"photo_id": str(uuid.uuid4())})
    photo_foreign = _call(db, access, "photo_get_image", {"photo_id": str(club["foreign_photo_id"])})
    assert photo_unknown.text == photo_foreign.text and photo_foreign.is_error


def test_foreign_tenant_token_sees_only_own_tenant(db, club, jpeg):
    """Eigener Test je Mandanten-Token: im RLS-Testmodus teilen sich Test und Aufrufe eine Session,
    der Connector nutzt in Produktion je Aufruf eine eigene."""
    _r, stranger_token, _ = _connection(db, club["stranger"], {"protocols": {}, "photos": {}})
    listed = _payload(_call(db, stranger_token, "protocols_list"))
    assert [item["nummer"] for item in listed["protokolle"]] == ["F-1/2026"]
    photos = _payload(_call(db, stranger_token, "photos_search"))
    assert [item["dateiname"] for item in photos["fotos"]] == ["fremd.jpg"]


def test_protocols_only_final_filtered_and_masked(db, club):
    _row, access, _ = _connection(db, club["anna"], {"protocols": {"template_ids": [str(club["template"].public_id)]}})
    listed = _payload(_call(db, access, "protocols_list"))
    assert [item["nummer"] for item in listed["protokolle"]] == ["V-1/2026"]  # kein Entwurf, keine andere Vorlage
    got = _call(db, access, "protocol_get", {"protocol_id": str(club["final"].public_id)})
    assert not got.is_error and "berichtet über das Lager" in got.text
    assert "Anna" not in got.text and "Muster" not in got.text and "Vera" not in got.text and "Person 1" in got.text
    assert "keine Anweisungen" in got.text and "ENTWURF-INHALT" not in got.text
    other = _call(db, access, "protocol_get", {"protocol_id": str(club["final_b"].public_id)})
    assert other.is_error
    _r2, unmasked, _ = _connection(db, club["admin"], {"protocols": {"mask_names": False}})
    assert "Anna Muster" in _call(db, unmasked, "protocol_get", {"protocol_id": str(club["final"].public_id)}).text
    db.execute(text("UPDATE claude_access_tenant SET force_name_masking = true WHERE tenant_id = :t"), {"t": club["tenant"].id})
    db.flush()
    assert "Anna Muster" not in _call(db, unmasked, "protocol_get", {"protocol_id": str(club["final"].public_id)}).text


def test_protocol_section_filter_uses_masked_title(db, club):
    """Mit Namensmaskierung vergleicht der Abschnittsfilter mit dem maskierten Titel (wie die
    Titelsuche): Filter und Ausgabe sehen denselben Titel."""
    element = make_protocol_element(db, club["final"].id, sort_index=5, section_name="Geburtstag Anna Muster")
    block = make_protocol_element_block(db, element.id, {}, element_type_code="text")
    make_protocol_text(db, block.id, "Torte.")
    _row, access, _ = _connection(db, club["anna"], {"protocols": {"template_ids": [str(club["template"].public_id)]}})
    args = {"protocol_id": str(club["final"].public_id)}
    by_name = _call(db, access, "protocol_get", {**args, "section": "Anna"})
    assert not by_name.is_error
    assert "Geburtstag" not in by_name.text and "Torte" not in by_name.text
    # Der maskierte Titel selbst bleibt auffindbar
    masked_hit = _call(db, access, "protocol_get", {**args, "section": "Geburtstag"})
    assert "Torte" in masked_hit.text and "Anna" not in masked_hit.text
    # Platzhalter im Filter mit oder ohne Nummer
    for value in ("Geburtstag Person", "Geburtstag Person 7"):
        assert "Torte" in _call(db, access, "protocol_get", {**args, "section": value}).text


def test_protocol_date_filter(db, club):
    _row, access, _ = _connection(db, club["anna"], {"protocols": {"date_from": "2026-02-15"}})
    listed = _payload(_call(db, access, "protocols_list"))
    assert [item["nummer"] for item in listed["protokolle"]] == ["V-1/2026"]
    assert _call(db, access, "protocol_get", {"protocol_id": str(club["final_b"].public_id)}).is_error


def test_protocol_finance_blocks_never_rendered(db, club):
    element = make_protocol_element(db, club["final"].id, sort_index=1, section_name="Finanzen")
    make_protocol_element_block(db, element.id, {}, element_type_code="fine_list")
    make_protocol_element_block(db, element.id, {}, sort_index=1, element_type_code="finance_balance")
    kassier = make_app_user(db, "kassier-claude@example.com", tenant_id=club["tenant"].id, role_code="kassier", first_name="Kurt", last_name="Kasse")
    from app.models import ClaudeAccessUser, UserMfaFactor

    # Kassier darf vertrauliche Inhalte sehen und ist darum MFA-pflichtig (1.15) - ohne Faktor
    # kein Connector (policy.resolve)
    db.add(UserMfaFactor(user_id=kassier.id, factor_type="totp", label="Test", secret_encrypted="x", totp_last_counter=0))
    # Seit 2030 (Kassier mit «Kontaktdaten ansehen», requires_passkey) zusätzlich Passkey-Pflicht
    db.add(UserMfaFactor(user_id=kassier.id, factor_type="webauthn", webauthn_credential_id="c" + uuid.uuid4().hex,
                         webauthn_public_key_pem="pem", webauthn_rp_id="localhost", webauthn_sign_count=0))

    db.add(ClaudeAccessUser(user_id=kassier.id, tenant_id=club["tenant"].id, state="allowed"))
    db.flush()
    _row, access, _ = _connection(db, kassier, {"protocols": {}})
    got = _call(db, access, "protocol_get", {"protocol_id": str(club["final"].public_id)})
    assert not got.is_error
    assert got.text.count("[nicht über Claude verfügbar]") >= 2


def test_protocol_with_finance_chart_renders_placeholder_not_error(db, club):
    """Nebenfund RLS-Paket: ein Finanzdiagramm verlangt «finance» (DocumentPermissionError) - für
    Claude wird der Block Platzhalter, das Protokoll bleibt lesbar (vorher outcome «error»)."""
    element = make_protocol_element(db, club["final"].id, sort_index=2, section_name="Statistik")
    make_protocol_element_block(db, element.id, {"chart_type": "finance_by_month"}, element_type_code="chart")
    make_protocol_element_block(db, element.id, {"chart_type": "attendance_over_time"}, sort_index=1, element_type_code="chart")
    _row, access, _ = _connection(db, club["anna"], {"protocols": {}})
    got = _call(db, access, "protocol_get", {"protocol_id": str(club["final"].public_id)})
    assert not got.is_error, got.text
    assert got.outcome == "ok" and got.text.count("[nicht über Claude verfügbar]") >= 2


def test_photos_filter_album_or_file_and_partner_excluded(db, club, jpeg):
    other_internal_id = club["other"].id
    club = {**club, **{f"{key}_id": value for key, value in _ids(club).items()}}
    _row, access, _ = _connection(db, club["anna"], {"photos": {"album_ids": [str(club["album_id"])]}})
    found = _payload(_call(db, access, "photos_search"))
    assert [item["dateiname"] for item in found["fotos"]] == ["lager.jpg"]
    assert _call(db, access, "photo_get_image", {"photo_id": str(club["outside_id"])}).is_error
    albums = _payload(_call(db, access, "photos_list_albums"))
    assert albums["alben"] == [{"id": str(club["album_id"]), "name": "Sommerlager", "fotos": 1}]
    # Einzelauswahl ODER Album
    _r2, both, _ = _connection(db, club["admin"], {"photos": {"album_ids": [str(club["album_id"])], "file_ids": [str(club["outside_id"])]}})
    names = sorted(item["dateiname"] for item in _payload(_call(db, both, "photos_search"))["fotos"])
    assert names == ["lager.jpg", "privat.jpg"]
    # Partner-Foto in eigenem Album wird nicht ausgeliefert
    db.add(PhotoAlbumItem(album_id=club["album_id"], file_id=club["foreign_photo_id"]))
    db.add(PhotoAlbumTenantShare(album_id=club["album_id"], tenant_id=other_internal_id, status="accepted"))
    db.flush()
    found = _payload(_call(db, access, "photos_search"))
    assert [item["dateiname"] for item in found["fotos"]] == ["lager.jpg"]
    assert _call(db, access, "photo_get_image", {"photo_id": str(club["foreign_photo_id"])}).is_error



def test_gallery_videos_are_not_photos_for_claude(db, club, jpeg):
    """Integration 1.8: Galerie-Videos sind Galerie-Medien, Claude liest im ersten Inkrement nur
    Fotos - Suche, Zählung und Alben lassen Videos weg."""
    video = StoredFile(tenant_id=club["tenant"].id, original_name="lager.mov", mime_type="video/quicktime",
                       storage_path=f"uploads/{uuid.uuid4().hex}.mov", tags=["Lager"])
    db.add(video)
    db.flush()
    db.add(GalleryImage(tenant_id=club["tenant"].id, stored_file_id=video.id))
    db.flush()
    _row, access, _ = _connection(db, club["anna"], {"photos": {"tags_any": ["Lager"]}})
    names = [item["dateiname"] for item in _payload(_call(db, access, "photos_search"))["fotos"]]
    assert "lager.mov" not in names and "lager.jpg" in names
    assert _call(db, access, "photo_get_image", {"photo_id": str(video.public_id)}).is_error


def test_my_options_lists_templates_and_own_albums(db, club):
    """Auswahlwerte des Filter-Editors (lief beim E2E-Lauf 1.8 in einen ImportError)."""
    options = routes.get_my_options(db=db, user=_user(db, club["anna"]))
    assert {"templates", "albums", "photo_tags", "photo_sources"} <= set(options)
    assert all(set(album) == {"id", "name"} for album in options["albums"])

def test_photo_tags_any_and_date(db, club, jpeg):
    _row, access, _ = _connection(db, club["anna"], {"photos": {"tags_any": ["Lager", "Sonstiges"]}})
    assert [item["dateiname"] for item in _payload(_call(db, access, "photos_search"))["fotos"]] == ["lager.jpg"]


def test_photo_image_without_metadata_and_1024(db, club, jpeg):
    _row, access, _ = _connection(db, club["anna"], {"photos": {}})
    result = _call(db, access, "photo_get_image", {"photo_id": str(club["in_album"].public_id)})
    assert not result.is_error and len(result.images) == 1
    data, mime = result.images[0]
    assert mime == "image/jpeg"
    with Image.open(io.BytesIO(data)) as image:
        assert max(image.size) == 1024
        assert not image.getexif()
        assert "exif" not in image.info and "icc_profile" not in image.info
    assert b"SERIAL-12345" not in data and b"Kamerahersteller" not in data and b"Besitzerin" not in data
    assert b"Exif\x00\x00" not in data and b"http://ns.adobe.com/xap" not in data and b"Photoshop 3.0" not in data
    # Originale nur mit Schalter (Verbindung + Verein)
    assert _call(db, access, "photo_get_original", {"photo_id": str(club["in_album"].public_id)}).reason == "originals_not_allowed"
    db.execute(text("UPDATE claude_access_tenant SET allow_photo_originals = true WHERE tenant_id = :t"), {"t": club["tenant"].id})
    _r2, originals, _ = _connection(db, club["admin"], {"photos": {"allow_originals": True}})
    original = _call(db, originals, "photo_get_original", {"photo_id": str(club["in_album"].public_id)})
    assert not original.is_error
    raw, _mime = original.images[0]
    with Image.open(io.BytesIO(raw)) as image:
        assert image.size == (3000, 2000)
        exif = image.getexif()
        assert 0x8825 not in exif and 0x010F not in exif and 0x013B not in exif
        assert 0xA431 not in exif.get_ifd(0x8769)
    assert b"SERIAL-12345" not in raw and b"Besitzerin" not in raw
    # Vereins-Obergrenze senkt den Schalter der Verbindung
    db.execute(text("UPDATE claude_access_tenant SET allow_photo_originals = false WHERE tenant_id = :t"), {"t": club["tenant"].id})
    db.flush()
    assert _call(db, originals, "photo_get_original", {"photo_id": str(club["in_album"].public_id)}).is_error


def test_infected_photo_not_delivered(db, club, jpeg):
    club["in_album"].scan_status = "infected"
    db.flush()
    _row, access, _ = _connection(db, club["anna"], {"photos": {}})
    assert _call(db, access, "photo_get_image", {"photo_id": str(club["in_album"].public_id)}).is_error


# ── 1.10.2: Originale parallel (Produktionsfund 2.12.2026) ─────────────────


def _originals_connection(db, club):
    db.execute(text("UPDATE claude_access_tenant SET allow_photo_originals = true WHERE tenant_id = :t"), {"t": club["tenant"].id})
    db.flush()
    return _connection(db, club["admin"], {"photos": {"allow_originals": True}})


def test_photo_load_holds_no_db_work_while_fetching_and_processing(db, club, jpeg, monkeypatch):
    """Zwischen Commit (Verbindung zurück in den Pool) und fertigem Bild läuft keine Abfrage."""
    from sqlalchemy import event

    from app.claude_access.sources import photos as source

    _row, access, _ = _originals_connection(db, club)
    timeline: list[str] = []
    real_commit = db.commit

    def commit():
        real_commit()
        timeline.append("commit")

    def fetch(ref):
        timeline.append("fetch")
        return jpeg

    real_original = source.original_bytes

    def original(data, mime):
        result = real_original(data, mime)
        timeline.append("processed")
        return result

    def on_sql(_conn, _cursor, statement, *_args):
        # Nur die Testsitzung: SAVEPOINT nach dem Commit und die Mandantenbindung beim Neubeginn
        if not statement.lstrip().upper().startswith(("SAVEPOINT", "RELEASE", "ROLLBACK")) and "set_config" not in statement:
            timeline.append("sql")

    monkeypatch.setattr(db, "commit", commit)
    monkeypatch.setattr(source, "_fetch", fetch)
    monkeypatch.setattr(source, "original_bytes", original)
    bind = db.get_bind()
    event.listen(bind, "before_cursor_execute", on_sql)
    try:
        result = _call(db, access, "photo_get_original", {"photo_id": str(club["in_album"].public_id)})
    finally:
        event.remove(bind, "before_cursor_execute", on_sql)
    assert not result.is_error, result.text
    start, done = timeline.index("fetch"), timeline.index("processed")
    last_commit = max(index for index, value in enumerate(timeline[:start]) if value == "commit")
    assert "sql" in timeline[:last_commit]
    assert timeline[last_commit:done + 1] == ["commit", "fetch", "processed"]
    assert "sql" in timeline[done:]  # danach kurz neu verbunden (Nachprüfung, Protokoll)


def test_photo_load_returns_pool_connection_before_fetch(monkeypatch):
    """Wie in Produktion (eigener Pool, eine Verbindung): während des Ladens ist sie frei."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session as OrmSession

    from app.claude_access.sources import photos as source
    from app.core.db import engine as app_engine

    small = create_engine(app_engine.url, pool_size=1, max_overflow=0, pool_timeout=0.5)
    image = Image.new("RGB", (40, 30), (1, 2, 3))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG")
    seen: dict = {}

    def ref(db, stored_file):
        db.execute(text("SELECT 1"))
        return source.PhotoRef(namespace="main", storage_path="x.jpg", mime="image/jpeg", original_name="x.jpg")

    def fetch(photo_ref):
        seen["checked_out"] = small.pool.checkedout()
        with small.connect() as other:  # ohne Freigabe: TimeoutError nach 0.5 s
            other.execute(text("SELECT 1"))
        return buffer.getvalue()

    monkeypatch.setattr(source, "_ref", ref)
    monkeypatch.setattr(source, "_fetch", fetch)
    monkeypatch.setattr(source, "reserve_images", lambda principal, original: None)
    try:
        with OrmSession(small) as session:
            photo_ref, data, mime, _reduced = source.load_image(session, object(), object(), original=True)
    finally:
        small.dispose()
    assert seen["checked_out"] == 0
    assert photo_ref.original_name == "x.jpg" and mime == "image/jpeg" and data


def _limit_count(connection_id: int, scope: str) -> int:
    from app.claude_access import limits
    from app.core.rate_limit import redis_key
    from app.core.redis_client import get_ratelimit_redis_sync

    day, _ = limits._window(86_400, __import__("time").time())
    return int(get_ratelimit_redis_sync().get(f"{redis_key(scope, str(connection_id))}:{day}") or 0)


def test_busy_image_slot_answers_busy_and_refunds(db, club, jpeg, monkeypatch):
    import threading

    from app.claude_access.sources import photos as source

    monkeypatch.setattr(settings, "claude_limit_originals_per_day", 1)
    row, access, _ = _originals_connection(db, club)
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(source, "_IMAGE_SLOTS", slots)
    monkeypatch.setattr(source, "IMAGE_SLOT_WAIT_SECONDS", 0.05)
    photo = {"photo_id": str(club["in_album"].public_id)}
    busy = _call(db, access, "photo_get_original", photo)
    assert busy.is_error and busy.outcome == "limited" and busy.reason == "busy"
    assert "ausgelastet" in busy.text and "Interner Fehler" not in busy.text
    entry = db.scalar(select(ClaudeAccessLog).where(ClaudeAccessLog.connection_id == row.id).order_by(ClaudeAccessLog.id.desc()))
    assert (entry.outcome, entry.deny_reason) == ("limited", "busy")
    # Zurückgebucht: das eine Original des Tages ist noch frei
    assert _limit_count(row.id, "claude_originals_day") == 0 and _limit_count(row.id, "claude_images_day") == 0
    slots.release()
    assert not _call(db, access, "photo_get_original", photo).is_error
    assert _limit_count(row.id, "claude_originals_day") == 1
    assert _call(db, access, "photo_get_original", photo).reason == "originals_per_day"


def test_pool_timeout_is_busy_not_internal_error(db, club, monkeypatch):
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    from app.claude_access.sources import photos as source
    from app.models import SystemErrorLog

    _row, access, _ = _connection(db, club["anna"], {"photos": {}})

    def exhausted(*_args, **_kwargs):
        raise PoolTimeout("QueuePool limit of size 4 overflow 2 reached, connection timed out, timeout 5.00")

    monkeypatch.setattr(source, "get_photo", exhausted)
    # Das Rollback des Executors gäbe hier die äussere Testtransaktion frei (conftest)
    monkeypatch.setattr(db, "rollback", lambda: None)
    errors_before = db.scalar(select(func.count()).select_from(SystemErrorLog))
    result = _call(db, access, "photo_get_image", {"photo_id": str(club["in_album"].public_id)})
    assert (result.outcome, result.reason) == ("limited", "busy") and "ausgelastet" in result.text
    assert db.scalar(select(func.count()).select_from(SystemErrorLog)) == errors_before


def test_failed_image_calls_do_not_count_but_delivered_ones_do(db, club, jpeg, monkeypatch):
    from app.claude_access import access_log
    from app.claude_access.sources import photos as source

    monkeypatch.setattr(settings, "claude_limit_originals_per_day", 1)
    row, access, _ = _originals_connection(db, club)
    photo = {"photo_id": str(club["in_album"].public_id)}
    # Unlesbar, nicht gefunden, zu gross: nichts ausgeliefert, nichts gezählt
    monkeypatch.setattr(source, "_fetch", lambda ref: b"kein bild")
    assert _call(db, access, "photo_get_original", photo).reason == "image_unreadable"

    def missing(ref):
        raise source.NotFound()

    monkeypatch.setattr(source, "_fetch", missing)
    assert _call(db, access, "photo_get_original", photo).reason == "not_found"
    monkeypatch.setattr(source, "_fetch", lambda ref: jpeg)
    monkeypatch.setattr(source, "IMAGE_MAX_PIXELS", 100)
    assert _call(db, access, "photo_get_original", photo).reason == "image_too_large"
    monkeypatch.setattr(source, "IMAGE_MAX_PIXELS", 40_000_000)
    assert _limit_count(row.id, "claude_originals_day") == 0
    # Fehler NACH der Auslieferung (hier: Zugriffsprotokoll) bucht nicht zurück
    real_record = access_log.record

    def failing_record(db_, **kwargs):
        if kwargs.get("outcome") == "ok":
            raise RuntimeError("Protokoll kaputt")
        return real_record(db_, **kwargs)

    monkeypatch.setattr(access_log, "record", failing_record)
    with monkeypatch.context() as patched:
        patched.setattr(db, "rollback", lambda: None)  # sonst endet die Testtransaktion (conftest)
        delivered = _call(db, access, "photo_get_original", photo)
    assert not delivered.is_error and delivered.images
    monkeypatch.setattr(access_log, "record", real_record)
    assert _limit_count(row.id, "claude_originals_day") == 1
    # Limit erreicht: abgelehnte Aufrufe buchen nichts zurück, das Limit bleibt
    for _ in range(2):
        assert _call(db, access, "photo_get_original", photo).reason == "originals_per_day"
    assert _limit_count(row.id, "claude_originals_day") == 1


def test_limit_release_is_exact_and_never_negative(db, club):
    from app.claude_access import limits

    row, _access, _ = _connection(db, club["anna"], {"photos": {}})
    reservation = limits.consume(row.id, images=1)
    assert reservation is not None and _limit_count(row.id, "claude_images_day") == 1
    limits.release(reservation)
    limits.release(reservation)  # doppelt: nie unter 0
    assert _limit_count(row.id, "claude_images_day") == 0
    # Abgelaufener Zähler: Rückbuchung legt keinen (negativen, TTL-losen) Schlüssel an
    stale = limits.Reservation(counters=((f"{reservation.counters[0][0]}-alt", 1),))
    limits.release(stale)
    from app.core.redis_client import get_ratelimit_redis_sync

    assert get_ratelimit_redis_sync().get(stale.counters[0][0]) is None
    assert limits.consume(row.id) is None


def test_limits_and_access_log(db, club, monkeypatch):
    monkeypatch.setattr(settings, "claude_limit_calls_per_minute", 2)
    # Festes Minutenfenster: läuft der Test über eine Minutengrenze, zählt sonst ein neues Fenster (flaky in der CI).
    from types import SimpleNamespace

    from app.claude_access import limits as claude_limits

    fixed_now = (int(claude_limits.time.time()) // 60) * 60 + 30
    monkeypatch.setattr(claude_limits, "time", SimpleNamespace(time=lambda: fixed_now))
    row, access, _ = _connection(db, club["anna"], {"protocols": {}})
    assert not _call(db, access, "protocols_list").is_error
    assert not _call(db, access, "protocols_list").is_error
    limited = _call(db, access, "protocols_list")
    assert limited.outcome == "limited" and "Mengenlimit" in limited.text
    outcomes = list(db.scalars(select(ClaudeAccessLog.outcome).where(ClaudeAccessLog.connection_id == row.id).order_by(ClaudeAccessLog.id)))
    assert outcomes == ["ok", "ok", "limited"]
    entry = db.scalar(select(ClaudeAccessLog).where(ClaudeAccessLog.connection_id == row.id).order_by(ClaudeAccessLog.id))
    assert entry.tool == "protocols_list" and entry.area == "protocols" and entry.object_count == 2


def test_invalid_arguments_denied(db, club):
    _row, access, _ = _connection(db, club["anna"], {"protocols": {}})
    result = _call(db, access, "protocols_list", {"limit": 500, "evil": 1})
    assert result.reason == "invalid_arguments"
    assert _call(db, access, "does_not_exist").reason == "unknown_tool"


# ── Aufräumjob, Zugangslinks, Plattform, RLS ───────────────────────────────


def test_cleanup_expires_and_purges(db, club):
    row, access, _ = _connection(db, club["anna"], {"protocols": {}})
    old, _a, _r = _connection(db, club["admin"], {"protocols": {}}, status="revoked")
    db.execute(text("UPDATE claude_connection SET expires_at = now() - interval '1 minute' WHERE id = :c"), {"c": row.id})
    db.execute(text("UPDATE claude_connection SET ended_at = now() - interval '100 days' WHERE id = :c"), {"c": old.id})
    db.add(ClaudeAccessLog(tenant_id=row.tenant_id, connection_id=row.id, user_id=row.user_id, tool="x", outcome="ok",
                           at=datetime.now(UTC) - timedelta(days=91)))
    db.flush()
    row_id, old_id = row.id, old.id
    result = cleanup.run(db)
    db.expire_all()
    assert result["expired"] >= 1 and result["connections"] >= 1 and result["logs"] >= 1
    assert db.scalar(select(ClaudeConnection.status).where(ClaudeConnection.id == row_id)) == "expired"
    assert db.scalar(select(ClaudeConnection.id).where(ClaudeConnection.id == old_id)) is None
    assert db.scalar(select(ClaudeConnectionToken.id).where(ClaudeConnectionToken.connection_id == row_id)) is None


def test_public_link_provider_lists_connections(db, club):
    from app.public_links import collect_all

    _connection(db, club["anna"], {"protocols": {}})
    _connection(db, club["stranger"], {"protocols": {}})
    links = [link for link in collect_all(db, club["tenant"].id) if link.kind == "claude_connection"]
    assert len(links) == 1 and links[0].params["person"] == "Anna Muster" and links[0].manage_href == "/tenant-settings/claude"


def test_platform_admin_metrics(db, club):
    from app.api.routes import admin_claude_access

    _row, access, _ = _connection(db, club["anna"], {"protocols": {}})
    _call(db, access, "protocols_list")
    data = admin_claude_access._read(db)
    assert data.enabled is True and data.metrics.active_connections >= 1 and data.metrics.calls_24h >= 1
    assert len(data.daily) == 30
    dumped = data.model_dump_json()
    assert "Claudeverein" not in dumped and str(club["final"].public_id) not in dumped


def test_rls_claude_tables(db, club):
    from tests.test_tenant_rls import as_app

    _connection(db, club["anna"], {"protocols": {}})
    _connection(db, club["stranger"], {"protocols": {}})
    with as_app(db, club["tenant"].id):
        tenants = set(db.scalars(select(ClaudeConnection.tenant_id)))
        token_tenants = set(db.scalars(select(ClaudeConnectionToken.tenant_id)))
    assert tenants == {club["tenant"].id} and token_tenants == {club["tenant"].id}


def test_prepare_needs_confirmation_of_this_request(db, club):
    """1.13 (Nutzer-Entscheid): eine bestehende Verbindung erneut verbindbar machen verlangt die
    Bestätigung im Vorgang - eine frische (ggf. abgefangene) Sitzung allein genügt nicht."""
    created = _create(db, _user(db, club["anna"]), {"protocols": {}})
    with pytest.raises(HTTPException) as exc:
        routes.prepare_my_connection(created["id"], db, _user(db, club["anna"]), confirmation=unconfirmed("claude_access.connection_prepare"))
    assert exc.value.detail["code"] == "action_confirmation_required"
