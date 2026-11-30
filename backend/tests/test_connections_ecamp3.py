"""Externe Quellen / eCamp3 gegen die nachgebaute eCamp-API (aufgezeichnete HAL-Form, kein Netz).

Schwerpunkte: beide Anmeldemodi («Nur einmalig» speichert nichts, «Passwort merken» nur
verschlüsselt und mit Zustimmung), Sitzung/Refresh/Ablauf, abgelehnte Anmeldung pausiert ohne
Endlos-Versuche (Mail, Audit), Backoff, Tombstones und Idempotenz, kein Passwort in Logs, Audit
oder Antworten, SSRF/Host-Allowlist, Rechte und fremde Mandanten (404), Aufräumen."""

from __future__ import annotations

import io
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import select, text

from app.api.routes import external_sources as routes
from app.core.config import settings
from app.models.connection_entities import IntegrationConnection, IntegrationSource, PhotoTimeMarkerLink, TimeMarker
from app.models.entities import AppUser, GalleryImage, StoredFile
from app.schemas.connections import CampListRequest, ConnectionCreate, ConnectionUpdate, SyncRequest
from app.services.cloud_import.fake_http import FakeResponse, FakeTransport
from app.services.cloud_import.http import SafeHttpClient
from app.services.connections import fake_ecamp3, providers, secrets, sync
from app.services.connections.fake_ecamp3 import FAKE_CAMP_ID, FakeECamp
from app.services.connections.providers.base import InvalidSourceData, ProviderSession
from tests.factories import make_app_user, make_current_user, make_tenant

CAMP_URL = f"https://app.ecamp3.ch/camps/{FAKE_CAMP_ID}/SoLa26/dashboard"
LEADER = "leitung@ecamp.test"


def _password() -> str:
    # Testpasswort zur Laufzeit (SECURITY-RULES §5.1)
    return "ec-" + uuid.uuid4().hex


@pytest.fixture
def fake(monkeypatch):
    server = FakeECamp()
    provider = providers.get("ecamp3")
    monkeypatch.setattr(settings, "connections_secret_key", "test-connections-secret-key-0123456789abcdef")
    monkeypatch.setattr(settings, "connections_secret_key_previous", "")
    monkeypatch.setattr(settings, "ecamp3_host", "app.ecamp3.ch")
    monkeypatch.setattr(settings, "ecamp3_enabled", True)
    monkeypatch.setattr(type(provider), "request_rate", None)
    monkeypatch.setattr(providers, "client_for", lambda p: SafeHttpClient(p.host_policy(), transport=providers.PacedTransport(FakeTransport(server.handle), p)))
    monkeypatch.setattr(routes, "enforce_rate_limit", lambda *a, **k: None)
    return server


def _admin(db, tenant):
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, role="admin", user_id=account.id)


def _create(db, user, *, mode="once", password=None, consent=None, identifier=LEADER):
    payload = ConnectionCreate(
        identifier=identifier, password=password or _password(), camp_url=CAMP_URL, auth_mode=mode,
        consent=(mode == "stored") if consent is None else consent,
    )
    return routes.create_connection(payload, db=db, user=user)


def _row(db, connection_id) -> IntegrationConnection:
    db.expire_all()
    return db.get(IntegrationConnection, connection_id)


def _code(error) -> str:
    return error.value.detail["code"]


# --- Adapter ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://app.ecamp3.ch/camps/a1b2c3d4e5f6/x",
        "https://evil.example/camps/a1b2c3d4e5f6/x",
        "https://app.ecamp3.ch.evil.example/camps/a1b2c3d4e5f6",
        "https://user:pw@app.ecamp3.ch/camps/a1b2c3d4e5f6",
        "https://app.ecamp3.ch:8443/camps/a1b2c3d4e5f6",
        "https://app.ecamp3.ch/camps/../../api/users",
        "https://app.ecamp3.ch/camps/A1B2C3D4E5F6",
        "javascript:alert(1)",
    ],
)
def test_camp_url_is_only_parsed_and_strict(url):
    provider = providers.get("ecamp3")
    with pytest.raises(InvalidSourceData):
        provider.parse_source_url(url)


def test_camp_url_and_plain_id_accepted():
    provider = providers.get("ecamp3")
    ref = provider.parse_source_url(CAMP_URL)
    assert ref.external_id == FAKE_CAMP_ID and ref.slug == "SoLa26"
    assert provider.parse_source_url(FAKE_CAMP_ID).external_id == FAKE_CAMP_ID


def test_hal_link_to_foreign_host_is_refused(fake, monkeypatch):
    original = fake.camp_hal

    def evil(camp):
        data = original(camp)
        data["_links"]["activities"]["href"] = "https://metadata.internal/latest"
        return data

    monkeypatch.setattr(fake, "camp_hal", evil)
    provider = providers.get("ecamp3")
    client = providers.client_for(provider)
    session = provider.login(client, LEADER, _password())
    with pytest.raises(Exception) as error:
        provider.fetch_snapshot(client, session, FAKE_CAMP_ID)
    assert getattr(error.value, "code", "") == "bad_response"
    # die Anfrage ging nie an einen anderen Host
    assert all(request.host == "app.ecamp3.ch" for request in FakeTransport.__dict__.get("requests", []))


def test_normalize_maps_schedule_entries_to_activities_without_personal_data(fake):
    provider = providers.get("ecamp3")
    client = providers.client_for(provider)
    session = provider.login(client, LEADER, _password())
    snapshot = provider.fetch_snapshot(client, session, FAKE_CAMP_ID)
    by_id = {record.external_id: record for record in snapshot.records}
    assert snapshot.source.title == "SoLa 2026 Test"
    period = by_id["period:b1b2b3b4b5b6"]
    assert period.all_day and period.starts_at == datetime(2026, 7, 11) and period.ends_at == datetime(2026, 7, 19)
    game = by_id["se:e00000000001"]
    assert game.title == "Geländespiel" and game.metadata["number"] == "2.a" and game.starts_at == datetime(2026, 7, 12, 14) and game.location == "Waldlichtung"
    assert game.parent_external_id == "period:b1b2b3b4b5b6" and game.metadata["category_short"] == "LS"
    assert game.url == f"https://app.ecamp3.ch/camps/{FAKE_CAMP_ID}/SoLa26/program/activities/e00000000001"
    # eine Aktivität mit zwei Terminen → zwei Marker
    assert {"se:e00000000004", "se:e00000000005"} <= set(by_id)
    assert "activityResponsibles" not in json.dumps([record.metadata for record in snapshot.records])


def test_upload_fallback_parses_saved_api_files(fake):
    provider = providers.get("ecamp3")
    camp = fake.camps[0]
    activities = json.dumps(fake.activities_hal(camp)).encode()
    camp_json = json.dumps(fake.camp_hal(camp)).encode()
    snapshot = provider.parse_upload([activities, camp_json], None)
    assert snapshot.source.external_id == FAKE_CAMP_ID and len(snapshot.records) == 6
    with pytest.raises(InvalidSourceData) as error:
        provider.parse_upload([camp_json], None)
    assert error.value.code == "file_missing_activities"
    with pytest.raises(InvalidSourceData) as error:
        provider.parse_upload([activities], "ffffffffffff")
    assert error.value.code == "file_other_camp"
    with pytest.raises(InvalidSourceData):
        provider.parse_upload([b"<html>Swagger</html>"], None)


def test_upload_with_deeply_nested_json_is_an_input_error():
    """Security-Review 1.7 (H3): tief verschachteltes JSON darf keinen 500 auslösen."""
    provider = providers.get("ecamp3")
    for raw in (b"[" * 200_000 + b"]" * 200_000, b'{"a":' * 200_000 + b"1" + b"}" * 200_000):
        with pytest.raises(InvalidSourceData) as error:
            provider.parse_upload([raw], None)
        assert error.value.code == "file_not_json"


# --- Modus «Nur einmalig» --------------------------------------------------------------------


def test_once_mode_stores_no_password_or_session(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    result = _create(db, admin)
    assert result.created == 6 and result.connection.auth_mode == "once"
    row = _row(db, result.connection.id)
    assert row.secret_encrypted is None and row.session_encrypted is None and row.next_sync_at is None
    assert row.display_name == "SoLa 2026 Test"
    markers = db.scalars(select(TimeMarker).where(TimeMarker.tenant_id == tenant.id)).all()
    assert len(markers) == 6 and all(marker.origin == "external" for marker in markers)
    # erneuter Abgleich nur mit Anmeldung
    with pytest.raises(HTTPException) as error:
        routes.sync_connection(row.id, SyncRequest(), db=db, user=admin)
    assert _code(error) == "credentials_required"
    again = routes.sync_connection(row.id, SyncRequest(identifier=LEADER, password=_password()), db=db, user=admin)
    assert again.unchanged == 6 and again.created == again.updated == 0  # idempotent
    assert _row(db, row.id).secret_encrypted is None


def test_wrong_password_on_create_is_audited_and_nothing_stored(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    with pytest.raises(HTTPException) as error:
        _create(db, admin, identifier="falsch@ecamp.test", mode="stored")
    assert _code(error) == "auth_failed"
    assert db.scalar(select(IntegrationConnection).where(IntegrationConnection.tenant_id == tenant.id)) is None
    audited = db.execute(text("SELECT action FROM audit_log WHERE tenant_id = :t ORDER BY id"), {"t": tenant.id}).all()
    assert [row.action for row in audited] == ["integration.login_failed"]


# --- Modus «Passwort merken» -----------------------------------------------------------------


def test_stored_mode_requires_consent_and_key(db, fake, monkeypatch):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    with pytest.raises(HTTPException) as error:
        _create(db, admin, mode="stored", consent=False)
    assert _code(error) == "consent_required"
    monkeypatch.setattr(settings, "connections_secret_key", "")
    with pytest.raises(HTTPException) as error:
        _create(db, admin, mode="stored")
    assert _code(error) == "secret_storage_unavailable"


def test_stored_mode_encrypts_and_never_leaks_password(db, fake, caplog):
    caplog.set_level(logging.DEBUG)
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    password = _password()
    result = _create(db, admin, mode="stored", password=password)
    row = _row(db, result.connection.id)
    assert row.secret_encrypted and password not in row.secret_encrypted
    assert secrets.decrypt(row.secret_encrypted) == {"identifier": LEADER, "password": password}
    assert row.session_encrypted and row.consent_at is not None and row.next_sync_at is not None
    assert result.connection.has_stored_password
    # nirgends im Klartext: Logs, Antwort, Audit, Benachrichtigungen
    assert password not in caplog.text
    assert password not in result.model_dump_json()
    dumped = db.execute(text("SELECT coalesce(string_agg(details_json::text, ' '), '') FROM audit_log WHERE tenant_id = :t"), {"t": tenant.id}).scalar()
    assert password not in dumped
    assert "password" not in repr(sync.Credentials(LEADER, password)) or password not in repr(sync.Credentials(LEADER, password))


def test_background_sync_reuses_session_then_refreshes_then_relogins(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    result = _create(db, admin, mode="stored")
    connection_id = result.connection.id
    logins = fake.logins
    row = _row(db, connection_id)
    row.next_sync_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    assert sync.process_due(db)["synced"] == 1
    assert fake.logins == logins and fake.refreshes == 0  # Sitzung (12 h) wiederverwendet
    # Sitzung abgelaufen → Einmal-Refresh, keine neue Anmeldung
    row = _row(db, connection_id)
    session = ProviderSession.from_secret(secrets.decrypt(row.session_encrypted))
    session.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    row.session_encrypted = secrets.encrypt(session.to_secret())
    row.next_sync_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    assert sync.process_due(db)["synced"] == 1
    assert fake.refreshes == 1 and fake.logins == logins
    # Refresh-Token schon verbraucht (Einmal-Token) → mit gespeichertem Passwort neu anmelden
    row = _row(db, connection_id)
    stale = ProviderSession.from_secret(secrets.decrypt(row.session_encrypted))
    fake.used_refresh.update(value for name, value in stale.cookies.items() if name.endswith("refresh_token"))
    stale.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    row.session_encrypted = secrets.encrypt(stale.to_secret())
    row.next_sync_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    assert sync.process_due(db)["synced"] == 1
    assert fake.logins == logins + 1
    row = _row(db, connection_id)
    assert row.status == "active" and row.next_sync_at > datetime.now(UTC) + timedelta(minutes=170)


def test_rejected_login_pauses_without_retry_and_notifies(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    result = _create(db, admin, mode="stored")
    connection_id = result.connection.id
    fake.failing = fake.failing | {LEADER}
    row = _row(db, connection_id)
    row.session_encrypted = None  # erzwingt Anmeldung mit gespeichertem Passwort
    row.next_sync_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    assert sync.process_due(db)["paused"] == 1
    row = _row(db, connection_id)
    assert row.status == "needs_reauth" and row.secret_encrypted is None and row.session_encrypted is None
    assert row.next_sync_at is None and row.last_error_code == "auth_failed"
    logins = fake.logins
    for _ in range(3):
        sync.process_due(db)
    assert fake.logins == logins  # keine Endlos-Versuche
    kinds = db.execute(text("SELECT kind FROM notification WHERE tenant_id = :t"), {"t": tenant.id}).scalars().all()
    assert kinds == ["integration.paused"]
    actions = db.execute(text("SELECT action FROM audit_log WHERE tenant_id = :t"), {"t": tenant.id}).scalars().all()
    assert "integration.login_failed" in actions
    # Manuell ohne neues Passwort: klare Meldung statt Anmeldeversuch
    with pytest.raises(HTTPException) as error:
        routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)
    assert _code(error) == "paused_reenter_password"
    # neues Passwort eingeben setzt fort
    fake.failing = fake_ecamp3.FAILING_IDENTIFIERS
    updated = routes.update_connection(
        connection_id, ConnectionUpdate(identifier=LEADER, password=_password(), consent=True), db=db, user=admin
    )
    assert updated.status == "active" and updated.has_stored_password


def test_server_errors_back_off_and_pause_after_limit(db, fake, monkeypatch):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin, mode="stored").connection.id
    monkeypatch.setattr(fake, "handle", lambda request: FakeResponse(503, {"Retry-After": "120"}, b""))
    waits = []
    for _ in range(sync.MAX_FAILURES):
        row = _row(db, connection_id)
        row.next_sync_at = datetime.now(UTC) - timedelta(seconds=1)
        db.flush()
        sync.process_due(db)
        row = _row(db, connection_id)
        if row.next_sync_at:
            waits.append(row.next_sync_at - datetime.now(UTC))
    row = _row(db, connection_id)
    assert row.status == "error" and row.failure_count == sync.MAX_FAILURES and row.next_sync_at is None
    assert row.secret_encrypted is not None  # Passwort bleibt (Anmeldung war nicht das Problem)
    assert waits[0] >= timedelta(minutes=4) and waits[1] > waits[0]


def test_creator_losing_permission_or_account_clears_password(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin, mode="stored").connection.id
    # Konto gelöscht → Trigger löscht Passwort und Sitzung, Verbindung pausiert
    db.execute(text("UPDATE integration_connection SET created_by = NULL WHERE id = :id"), {"id": connection_id})
    row = _row(db, connection_id)
    assert row.secret_encrypted is None and row.session_encrypted is None and row.status == "paused"
    assert row.last_error_code == "creator_removed"
    # auch die eCamp-Anmeldeadresse des gelöschten Kontos bleibt nicht beim Verein (Security-Review N5)
    assert row.account_label is None and routes.list_connections(db=db, user=_admin(db, tenant))[0].account_label is None


def test_creator_without_permission_is_paused_by_job(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin, mode="stored").connection.id
    db.execute(text("UPDATE app_user SET is_active = false WHERE id = :id"), {"id": admin.user_id})
    row = _row(db, connection_id)
    row.next_sync_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    logins = fake.logins
    assert sync.process_due(db)["paused"] == 1
    row = _row(db, connection_id)
    assert row.secret_encrypted is None and row.last_error_code == "creator_no_permission" and fake.logins == logins


def test_switching_to_once_and_disconnect_delete_secrets(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin, mode="stored").connection.id
    routes.update_connection(connection_id, ConnectionUpdate(auth_mode="once"), db=db, user=admin)
    row = _row(db, connection_id)
    assert row.secret_encrypted is None and row.session_encrypted is None and row.consent_at is None
    # Trennen, Aktivitäten als manuell behalten
    routes.delete_connection(connection_id, keep_markers=True, db=db, user=admin)
    assert _row(db, connection_id) is None
    kept = db.scalars(select(TimeMarker).where(TimeMarker.tenant_id == tenant.id)).all()
    assert len(kept) == 6 and {marker.origin for marker in kept} == {"manual"}
    assert all(marker.metadata_.get("kept_from") == "ecamp3" for marker in kept)
    actions = db.execute(text("SELECT action FROM audit_log WHERE tenant_id = :t ORDER BY id"), {"t": tenant.id}).scalars().all()
    assert actions[-2:] == ["integration.connection_updated", "integration.connection_deleted"]


def test_key_rotation_reencrypts(db, fake, monkeypatch):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    password = _password()
    connection_id = _create(db, admin, mode="stored", password=password).connection.id
    old = settings.connections_secret_key
    monkeypatch.setattr(settings, "connections_secret_key", "rotated-connections-secret-key-0123456789ab")
    monkeypatch.setattr(settings, "connections_secret_key_previous", old)
    assert secrets.needs_rotation(_row(db, connection_id).secret_encrypted)
    assert sync.reencrypt_pending(db) == 2
    monkeypatch.setattr(settings, "connections_secret_key_previous", "")
    assert secrets.decrypt(_row(db, connection_id).secret_encrypted)["password"] == password


# --- Abgleich: Änderungen, Tombstones ---------------------------------------------------------


def test_changes_tombstones_and_photo_relink(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    photo = StoredFile(
        tenant_id=tenant.id, original_name="p.jpg", mime_type="image/jpeg", storage_path=f"uploads/{uuid.uuid4().hex}",
        exif_taken_at=datetime(2026, 7, 12, 14, 30, tzinfo=UTC),
    )
    db.add(photo)
    db.flush()

    def linked():
        return set(db.scalars(
            select(TimeMarker.external_id).join(PhotoTimeMarkerLink, PhotoTimeMarkerLink.marker_id == TimeMarker.id)
            .where(PhotoTimeMarkerLink.stored_file_id == photo.id)
        ))

    # genau eine Aktivität je Foto (0355): die Aktivität ist kürzer als die Periode
    assert linked() == {"se:e00000000001"}
    camp = fake.camps[0]
    # Programmänderung: Geländespiel eine Stunde später, Workshop gestrichen
    camp.activities[0]["entries"][0]["start"] = "2026-07-12T15:00:00+00:00"
    camp.activities[0]["entries"][0]["end"] = "2026-07-12T17:30:00+00:00"
    workshop = camp.activities.pop(1)
    login = SyncRequest(identifier=LEADER, password=_password())
    first = routes.sync_connection(connection_id, login, db=db, user=admin)
    assert first.updated == 1 and first.deleted == 0  # Workshop fehlt erst einmal
    # verschoben: das Foto fällt auf die Periode zurück
    assert linked() == {"period:b1b2b3b4b5b6"}
    second = routes.sync_connection(connection_id, SyncRequest(identifier=LEADER, password=_password()), db=db, user=admin)
    assert second.deleted == 1
    gone = db.scalar(select(TimeMarker).where(TimeMarker.external_id == "se:e00000000002"))
    assert gone.deleted_at is not None
    # taucht wieder auf → wieder aktiv, gleicher Datensatz
    camp.activities.insert(1, workshop)
    third = routes.sync_connection(connection_id, SyncRequest(identifier=LEADER, password=_password()), db=db, user=admin)
    assert third.updated == 1
    db.refresh(gone)
    assert gone.deleted_at is None


def test_failed_fetch_never_deletes(db, fake, monkeypatch):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    before = db.scalar(select(text("count(*)")).select_from(TimeMarker).where(TimeMarker.deleted_at.is_(None), TimeMarker.tenant_id == tenant.id))
    original = fake.handle

    def broken(request):
        if request.path.endswith("/activities"):
            return FakeResponse(500, {}, b"{}")
        return original(request)

    monkeypatch.setattr(fake, "handle", broken)
    for _ in range(3):
        with pytest.raises(HTTPException):
            routes.sync_connection(connection_id, SyncRequest(identifier=LEADER, password=_password()), db=db, user=admin)
    after = db.scalar(select(text("count(*)")).select_from(TimeMarker).where(TimeMarker.deleted_at.is_(None), TimeMarker.tenant_id == tenant.id))
    assert before == after == 6


# --- Rechte und Mandanten -----------------------------------------------------------------------


def test_rights_and_foreign_ids(db, fake):
    own, foreign = make_tenant(db, "Eigen"), make_tenant(db, "Fremd")
    admin, other_admin = _admin(db, own), _admin(db, foreign)
    foreign_id = _create(db, other_admin).connection.id
    for call in (
        lambda: routes.sync_connection(foreign_id, SyncRequest(identifier=LEADER, password=_password()), db=db, user=admin),
        lambda: routes.update_connection(foreign_id, ConnectionUpdate(display_name="x"), db=db, user=admin),
        lambda: routes.delete_connection(foreign_id, keep_markers=False, db=db, user=admin),
    ):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 404
    assert routes.list_connections(db=db, user=admin) == []
    writer = make_current_user(own.id, role="writer", permissions=frozenset({"photos.manage", "photos.read", "settings.manage"}))
    for call in (
        lambda: routes.list_connections(db=db, user=writer),
        lambda: routes.list_providers(user=writer),
        lambda: _create(db, writer),
        lambda: routes.list_ecamp_camps(CampListRequest(identifier=LEADER, password=_password()), db=db, user=writer),
    ):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 403


def test_camp_list_and_upload_route(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    camps = routes.list_ecamp_camps(CampListRequest(identifier=LEADER, password=_password()), db=db, user=admin)
    assert [camp.external_id for camp in camps] == [FAKE_CAMP_ID]
    data = json.dumps(fake.activities_hal(fake.camps[0])).encode()
    result = routes.create_connection_from_upload(
        files=[UploadFile(io.BytesIO(data), filename="activities.json")], camp_url=None, display_name=None, db=db, user=admin
    )
    assert result.connection.auth_mode == "file" and result.created == 5
    with pytest.raises(HTTPException) as error:
        routes.sync_connection(result.connection.id, SyncRequest(), db=db, user=admin)
    assert _code(error) == "upload_required"


def test_instance_host_change_blocks_credentials(db, fake, monkeypatch):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin, mode="stored").connection.id
    monkeypatch.setattr(settings, "ecamp3_host", "ecamp.verein.example")
    with pytest.raises(HTTPException) as error:
        routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)
    assert _code(error) == "instance_changed"


def test_job_is_registered():
    from app.core.background_loops import BACKGROUND_LOCK_IDS
    from app.core.job_registry import JOBS_BY_NAME

    assert "connection_sync" in BACKGROUND_LOCK_IDS and JOBS_BY_NAME["connection_sync"].service == "job-worker"


def test_connection_read_has_photo_count_and_source_range(db, fake):
    """Design «Externe Quellen» (2026-11-29): Fotos zugeordnet je Verbindung und Zeitraum je Lager.
    Fotos nur mit photos.read und nur aus dem eigenen Mandanten."""
    tenant, other = make_tenant(db, "Eigen"), make_tenant(db, "Fremd")
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    # Galeriefoto des eigenen Vereins zählt; ein Foto ohne Herkunft (in keiner Fotoliste) und ein
    # Foto eines fremden Vereins nicht
    for owner, in_gallery in ((tenant, True), (tenant, False), (other, True)):
        photo = StoredFile(
            tenant_id=owner.id, original_name="p.jpg", mime_type="image/jpeg", storage_path=f"uploads/{uuid.uuid4().hex}",
            exif_taken_at=datetime(2026, 7, 12, 14, 30, tzinfo=UTC),
        )
        db.add(photo)
        db.flush()
        if in_gallery:
            db.add(GalleryImage(tenant_id=owner.id, stored_file_id=photo.id))
    db.flush()
    listed = routes.list_connections(db=db, user=admin)
    assert [entry.id for entry in listed] == [connection_id]
    assert listed[0].photo_count == 1
    source = listed[0].sources[0]
    assert source.first_starts_at is not None and source.last_ends_at is not None
    assert source.first_starts_at < source.last_ends_at
    manager = make_current_user(tenant.id, role="writer", user_id=admin.user_id, permissions=frozenset({"integrations.manage"}))
    assert routes.list_connections(db=db, user=manager)[0].photo_count is None


def test_leading_program_numbers_are_removed_from_titles():
    from app.services.connections.providers.ecamp3 import strip_leading_number

    assert strip_leading_number("7.1 Morgensport") == "Morgensport"
    assert strip_leading_number("7.2 Zweitageswanderung Nussknacker") == "Zweitageswanderung Nussknacker"
    assert strip_leading_number("2.a Geländespiel") == "Geländespiel"
    assert strip_leading_number("12) Lagerfeuer") == "Lagerfeuer"
    assert strip_leading_number("Morgenessen") == "Morgenessen"
    assert strip_leading_number("1. August Feier") == "1. August Feier"  # Datum, keine Programmnummer
    assert strip_leading_number("2026") == "2026"  # nur Zahl: bleibt
    assert strip_leading_number("3 Musketiere") == "Musketiere"
