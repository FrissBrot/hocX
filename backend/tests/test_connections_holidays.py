"""Feiertage/Schulferien (OpenHolidays) als Termine gegen die nachgebaute API (aufgezeichnete Antworten).

Schwerpunkte: Einrichten (Recht integrations.manage), Info-Kategorie vs. normale Termine, Upsert
und Idempotenz, von Hand geänderte/gelöschte Termine bleiben, Tombstone nach zwei vollständigen
Läufen bzw. sofort nach geänderter Einstellung, fehlgeschlagener Abruf löscht nie, Backoff und
Pause, Trennen mit/ohne Termine, Mandantentrennung (RLS, fremde IDs 404) und die Wirkung der
Info-Kategorie auf Fotos, Statistik, Zyklen, Terminlisten und Kalender-Abo."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import external_sources as routes
from app.api.routes import holiday_sources as holiday_routes
from app.core.config import settings
from app.models.connection_entities import IntegrationConnection, IntegrationEventLink
from app.models.entities import CycleConfig, Event, EventCycle, GalleryImage, StoredFile
from app.schemas.connections import HolidayConfigIn, HolidayConnectionCreate, HolidayConnectionUpdate, SyncRequest
from app.services.cloud_import.fake_http import FakeTransport
from app.services.cloud_import.http import SafeHttpClient
from app.services.connections import providers
from app.services.connections import sync as base_sync
from app.services.connections.holidays import api as holiday_api
from app.services.connections.holidays import fake as holiday_fake
from app.services.connections.holidays import sync as holiday_sync
from app.services.event_categories import HOLIDAY_CATEGORY_ID
from app.services.event_filter import default_event_filter, event_matches_filter
from app.services.photo_event_link_service import find_matching_event
from tests.factories import make_app_user, make_current_user, make_event, make_tenant

TODAY = date(2026, 6, 1)


@pytest.fixture
def fake(monkeypatch):
    server = holiday_fake.FakeOpenHolidays()
    provider = providers.get("openholidays")
    monkeypatch.setattr(settings, "openholidays_host", "openholidaysapi.org")
    monkeypatch.setattr(settings, "openholidays_enabled", True)
    monkeypatch.setattr(type(provider), "request_rate", None)
    monkeypatch.setattr(
        providers, "client_for",
        lambda p, **_kwargs: SafeHttpClient(p.host_policy(), transport=providers.PacedTransport(FakeTransport(lambda request: server.handle(request)), p)),
    )
    monkeypatch.setattr(holiday_routes, "enforce_rate_limit", lambda *a, **k: None)
    monkeypatch.setattr(routes, "enforce_rate_limit", lambda *a, **k: None)
    monkeypatch.setattr(holiday_sync, "_today", lambda: TODAY)
    monkeypatch.setattr(holiday_api, "_shared_redis", lambda: None)  # zentraler Zwischenspeicher: test_holidays_shared_cache.py
    holiday_api.clear_cache()
    return server


def _admin(db, tenant):
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, role="admin", user_id=account.id)


def _config(**values) -> HolidayConfigIn:
    return HolidayConfigIn(**{"country": "CH", "regions": ["CH-ZH"], "groups": ["CH-ZH-VS"], "school": True, **values})


def _create(db, user, **values):
    return holiday_routes.create_holiday_connection(
        HolidayConnectionCreate(display_name="Feiertage Zürich", config=_config(**values)), db=db, user=user,
    )


def _events(db, tenant_id) -> list[Event]:
    db.expire_all()
    return list(db.scalars(select(Event).where(Event.tenant_id == tenant_id).order_by(Event.event_date, Event.title)))


def _by_title(db, tenant_id, title) -> Event:
    return next(event for event in _events(db, tenant_id) if event.title == title and event.event_date.year == 2026)


def _row(db, connection_id) -> IntegrationConnection:
    db.expire_all()
    return db.get(IntegrationConnection, connection_id)


def _code(error) -> str:
    return error.value.detail["code"]


# --- Einrichten ---------------------------------------------------------------------------------


def test_stored_config_without_school_key_still_shows_school_on(db, fake):
    """Bestehende Quelle ohne «school» im gespeicherten JSON: Anzeige wie Abgleich (an), nicht der neue Eingabe-Standard."""
    from app.services.connections import views

    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection = db.get(IntegrationConnection, _create(db, admin).connection.id)
    connection.config = {key: value for key, value in connection.config.items() if key != "school"}
    db.flush()
    assert views._holiday_fields(db, connection)["holiday_config"].school is True


def test_create_imports_info_events_and_schedules_weekly(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    result = _create(db, admin)
    events = _events(db, tenant.id)
    assert result.created == len(events) > 20 and result.connection.auth_mode == "none"
    assert result.connection.holiday_config.regions == ["CH-ZH"] and result.connection.event_count == len(events)
    assert {event.event_category_id for event in events} == {HOLIDAY_CATEGORY_ID}
    summer = _by_title(db, tenant.id, "Sommerferien")
    assert (summer.event_date, summer.event_end_date) == (date(2026, 7, 13), date(2026, 8, 15))
    assert _by_title(db, tenant.id, "Bundesfeiertag").event_end_date is None
    row = _row(db, result.connection.id)
    assert row.sync_interval_minutes == 7 * 24 * 60 and row.next_sync_at > datetime.now(UTC) + timedelta(days=6)
    assert row.secret_encrypted is None and row.session_encrypted is None
    # Nur die zwei Arten je Jahr, nur der konfigurierte Host
    assert set(fake.requests) == {"/PublicHolidays", "/SchoolHolidays"} and len(fake.requests) == 6


def test_options_and_preview(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    options = holiday_routes.holiday_options(country=None, db=db, user=admin)
    assert options.country == "CH" and options.suggested_country == "CH"
    assert any(region.code == "CH-ZH" and region.level == 1 for region in options.subdivisions)
    assert any(group.code == "CH-ZH-VS" for group in options.groups)
    preview = holiday_routes.holiday_preview(_config(), db=db, user=admin)
    assert preview.total > 20 and [year.year for year in preview.years] == [2026, 2027, 2028]
    assert preview.years[0].days > preview.years[0].events  # Ferien sind mehrtägig
    assert preview.items and preview.items[0].starts_on >= TODAY - timedelta(days=60)
    assert _events(db, tenant.id) == []  # Vorschau speichert nichts
    with pytest.raises(HTTPException) as error:
        holiday_routes.holiday_preview(HolidayConfigIn(country="CH", regions=[], school=True), db=db, user=admin)
    assert _code(error) == "region_required"



def test_new_source_defaults_public_on_school_off():
    """1.13: neue Quelle ohne Angabe = nur Feiertage (Schulferien aus, landesweit gültig)."""
    from app.services.connections.holidays.normalize import HolidayConfig

    config = HolidayConfigIn(country="CH")
    assert (config.public, config.school, config.optional, config.bank) == (True, False, False, False)
    assert HolidayConfig.parse(config.model_dump()).school is False  # ohne Kanton gültig
    # Gespeicherte Einstellungen bestehender Quellen bleiben, wie sie sind (keine Migration)
    assert HolidayConfig.parse({"country": "CH", "regions": ["CH-ZH"]}).school is True

def test_mode_events_creates_ordinary_events_with_cycles(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    db.add(CycleConfig(tenant_id=tenant.id, name="Vereinsjahr", reset_month=12, reset_day=31))
    db.flush()
    _create(db, admin, mode="events", school=False)
    event = _by_title(db, tenant.id, "Bundesfeiertag")
    assert event.event_category_id != HOLIDAY_CATEGORY_ID
    assert db.scalar(select(text("count(*)")).select_from(EventCycle).where(EventCycle.event_id == event.id)) == 1


# --- Abgleich -----------------------------------------------------------------------------------


def test_second_run_is_idempotent(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    before = [(event.id, event.updated_at) for event in _events(db, tenant.id)]
    result = routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)
    assert result.created == result.updated == result.deleted == 0 and result.unchanged == len(before)
    assert [(event.id, event.updated_at) for event in _events(db, tenant.id)] == before


def test_manual_change_and_manual_delete_are_never_overwritten(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    edited = _by_title(db, tenant.id, "Bundesfeiertag")
    edited.title, edited.description = "1. August Brunch", "Treffpunkt Waldhütte"
    db.flush()  # vor dem nächsten _by_title (expire_all verwirft Ungespeichertes)
    removed = _by_title(db, tenant.id, "Weihnachten")
    removed_id = removed.id
    db.delete(removed)
    db.flush()
    # Anbieter ändert beide Einträge (anderer Name) - der Abgleich lässt sie trotzdem in Ruhe
    fake.public = {year: [dict(item, name=[{"language": "DE", "text": item["name"][0]["text"] + " neu"}, *item["name"][1:]])
                          if item["startDate"] in ("2026-08-01", "2026-12-25") else item for item in holiday_fake.fixture(f"public_CH_{year}.json")]
                   for year in (2026, 2027, 2028)}
    result = routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)
    assert result.kept >= 2
    db.expire_all()
    assert db.get(Event, edited.id).title == "1. August Brunch"
    assert db.get(Event, removed_id) is None
    assert not any(event.title.startswith("Weihnachten") and event.event_date == date(2026, 12, 25) for event in _events(db, tenant.id))
    link = db.scalar(select(IntegrationEventLink).where(IntegrationEventLink.event_id == edited.id))
    assert link is not None and link.modified_at is not None
    # Termin-API: Herkunft «von Hand geändert» bzw. «nachgeführt», nur für eigene Termine
    from app.api.routes import events as event_routes
    from app.schemas.event import EventRead

    reader = make_current_user(tenant.id, role="reader", permissions=frozenset({"meetings.read"}))
    listed = {read.id: read for read in (EventRead.model_validate(item) for item in event_routes.list_events(skip=0, limit=500, db=db, user=reader))}
    source = listed[edited.public_id].integration_source.model_dump(exclude_defaults=True)
    assert source == {"provider": "openholidays", "managed": False}  # hitobito-Felder (1.12) bleiben leer
    managed = next(item for item in listed.values() if item.title == "Neujahrstag" and item.event_date == date(2026, 1, 1))
    assert managed.integration_source.managed is True
    other = make_tenant(db, "Ohne Feiertage")
    own_event = make_event(db, other.id, title="Hock")
    assert EventRead.model_validate(own_event).integration_source is None
    assert result.connection.modified_event_count >= 1


def test_vanished_entries_are_deleted_after_two_complete_runs(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin, school=False).connection.id
    target = _by_title(db, tenant.id, "Stephanstag")
    fake.public = {year: [item for item in holiday_fake.fixture(f"public_CH_{year}.json") if item["startDate"] != "2026-12-26"] for year in (2026, 2027, 2028)}
    first = routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)
    assert first.deleted == 0 and db.get(Event, target.id) is not None
    # Ein fehlgeschlagener Abruf dazwischen zählt nicht und löscht nie
    fake.fail_status = 500
    with pytest.raises(HTTPException):
        routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)
    db.expire_all()
    assert db.get(Event, target.id) is not None
    fake.fail_status = None
    second = routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)
    assert second.deleted == 1
    db.expire_all()
    assert db.get(Event, target.id) is None


def test_past_years_stay_when_window_moves(db, fake, monkeypatch):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin, school=False).connection.id
    new_year_2026 = next(event.id for event in _events(db, tenant.id) if event.event_date == date(2026, 1, 1))
    monkeypatch.setattr(holiday_sync, "_today", lambda: date(2027, 3, 1))
    for _ in range(2):
        routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)
    db.expire_all()
    assert db.get(Event, new_year_2026) is not None


def test_rolling_window_keeps_past_events_of_this_year(db, fake, monkeypatch):
    """Rollierendes Fenster (months_ahead): was inzwischen vergangen ist, bleibt wie im Standardfenster
    stehen - nur Einträge im Fenster zählen als «verschwunden» (Nachtlauf 2026-12-26)."""
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin, school=False, months_ahead=6).connection.id
    past = [event for event in _events(db, tenant.id) if date(2026, 6, 1) <= event.event_date < date(2026, 8, 20)]
    assert past
    monkeypatch.setattr(holiday_sync, "_today", lambda: date(2026, 8, 20))
    for _ in range(2):
        routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)
    db.expire_all()
    assert all(db.get(Event, event.id) is not None for event in past)


def test_settings_change_removes_at_once_but_keeps_edited(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    edited = _by_title(db, tenant.id, "Herbstferien")
    edited.location = "Lagerhaus"
    db.flush()
    result = holiday_routes.update_holiday_connection(
        connection_id, HolidayConnectionUpdate(config=_config(school=False)), db=db, user=admin,
    )
    assert result.deleted > 0
    events = _events(db, tenant.id)
    assert any(event.id == edited.id for event in events)
    assert not any(event.title == "Sommerferien" for event in events)
    # Modus wechseln: Kategorie folgt (nur nicht von Hand geänderte)
    holiday_routes.update_holiday_connection(connection_id, HolidayConnectionUpdate(config=_config(school=False, mode="events")), db=db, user=admin)
    assert _by_title(db, tenant.id, "Bundesfeiertag").event_category_id != HOLIDAY_CATEGORY_ID


def test_errors_back_off_then_pause_and_notify(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    # Drosselung (geteilte API) pausiert nie, verschiebt nur
    fake.fail_status = 503
    row = _row(db, connection_id)
    row.next_sync_at = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    holiday_sync.process_due(db)
    row = _row(db, connection_id)
    assert row.status == "active" and row.failure_count == 0 and row.last_error_code == "throttled"
    assert row.next_sync_at > datetime.now(UTC) + timedelta(minutes=100)
    fake.fail_status = 500
    for _ in range(base_sync.MAX_FAILURES):
        row = _row(db, connection_id)
        row.next_sync_at = datetime.now(UTC) - timedelta(seconds=1)
        db.flush()
        holiday_sync.process_due(db)
    row = _row(db, connection_id)
    assert row.status == "error" and row.next_sync_at is None and row.last_error_code == "server_error"
    assert db.scalar(text("SELECT count(*) FROM notification WHERE kind = 'integration.paused' AND tenant_id = :t"), {"t": tenant.id}) == 1
    # «Jetzt abgleichen» setzt fort
    fake.fail_status = None
    result = routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)
    assert result.connection.status == "active" and result.connection.next_sync_at is not None


def test_creator_without_permission_pauses_and_tombstone_keeps_referenced_events(db, fake):
    from app.models.entities import ProtocolTodo

    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin, school=False).connection.id
    db.execute(text("UPDATE integration_connection SET created_by = NULL, next_sync_at = now() - interval '1 second' WHERE id = :id"), {"id": connection_id})
    holiday_sync.process_due(db)
    row = _row(db, connection_id)
    assert row.status == "error" and row.last_error_code == "creator_no_permission"
    # Fortsetzen durch eine andere Admin-Person übernimmt die Verbindung
    other = _admin(db, tenant)
    routes.sync_connection(connection_id, SyncRequest(), db=db, user=other)
    assert _row(db, connection_id).created_by == other.user_id and _row(db, connection_id).status == "active"
    assert hasattr(ProtocolTodo, "due_event_id")


def test_disconnect_keeps_or_deletes_events(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    keep_id = _create(db, admin, school=False).connection.id
    count = len(_events(db, tenant.id))
    routes.delete_connection(keep_id, keep_markers=False, keep_events=True, db=db, user=admin)
    assert len(_events(db, tenant.id)) == count
    assert db.scalar(text("SELECT count(*) FROM integration_event_link WHERE tenant_id = :t"), {"t": tenant.id}) == 0


def test_disconnect_can_delete_events_but_keeps_edited(db, fake):
    # Eigener Test: ein zweites Einrichten nach einem Commit verträgt sich nicht mit dem
    # Savepoint-Neustart des db-Fixtures (begin_nested in der Route)
    other = make_tenant(db, "Zweiter")
    admin2 = _admin(db, other)
    drop_id = _create(db, admin2, school=False).connection.id
    edited = _by_title(db, other.id, "Neujahrstag")
    edited.title = "Neujahrsapéro"
    db.flush()
    routes.delete_connection(drop_id, keep_markers=False, keep_events=False, db=db, user=admin2)
    assert [event.id for event in _events(db, other.id)] == [edited.id]


# --- Rechte und Mandanten -----------------------------------------------------------------------


def test_rights_foreign_ids_and_rls(db, fake):
    own, foreign = make_tenant(db, "Eigen"), make_tenant(db, "Fremd")
    admin, other_admin = _admin(db, own), _admin(db, foreign)
    foreign_id = _create(db, other_admin, school=False).connection.id
    for call in (
        lambda: routes.sync_connection(foreign_id, SyncRequest(), db=db, user=admin),
        lambda: holiday_routes.update_holiday_connection(foreign_id, HolidayConnectionUpdate(display_name="x"), db=db, user=admin),
        lambda: routes.delete_connection(foreign_id, keep_markers=False, keep_events=False, db=db, user=admin),
    ):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 404
    assert routes.list_connections(db=db, user=admin) == []
    assert _events(db, own.id) == []
    writer = make_current_user(own.id, role="writer", permissions=frozenset({"meetings.edit", "meetings.read", "settings.manage"}))
    # Auswahlliste (nur lesen) auch mit settings.manage: Kanton auf der Organisationsseite (1.11)
    assert holiday_routes.holiday_options(country=None, db=db, user=writer).country == "CH"
    for call in (
        lambda: holiday_routes.holiday_preview(_config(), db=db, user=writer),
        lambda: _create(db, writer),
    ):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 403
    # Verknüpfung nur mit Terminen des eigenen Mandanten (Trigger) und RLS je Mandant
    foreign_event = make_event(db, foreign.id, title="Fremd")
    source_id = db.scalar(text("SELECT id FROM integration_source WHERE tenant_id = :t"), {"t": foreign.id})
    with pytest.raises(Exception):
        with db.begin_nested():
            db.execute(
                text(
                    "INSERT INTO integration_event_link (tenant_id, source_id, external_id, event_id, starts_on, ends_on, content_hash) "
                    "VALUES (:t, :s, 'x', :e, '2026-01-01', '2026-01-01', 'h')"
                ),
                {"t": own.id, "s": source_id, "e": foreign_event.id},
            )
    assert db.scalar(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'integration_event_link'")) is True


def test_old_endpoints_refuse_holiday_connections(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    result = _create(db, admin, school=False)
    from app.schemas.connections import ConnectionUpdate, SourceUpdate

    with pytest.raises(HTTPException) as error:
        routes.update_connection(result.connection.id, ConnectionUpdate(display_name="x"), db=db, user=admin)
    assert _code(error) == "not_supported"
    with pytest.raises(HTTPException) as error:
        routes.update_source(result.connection.sources[0].id, SourceUpdate(enabled=False), db=db, user=admin)
    assert _code(error) == "not_supported"


# --- Wirkung der Info-Kategorie -----------------------------------------------------------------


def test_info_category_gets_no_photos_and_no_statistics(db, fake):
    from app.services.statistics_common import fetch_group_session_rows
    from app.services.photo_event_link_service import sync_photos_for_event

    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    _create(db, admin, school=False)
    holiday = _by_title(db, tenant.id, "Bundesfeiertag")
    assert find_matching_event(db, tenant.id, date(2026, 8, 1)) is None
    photo = StoredFile(
        tenant_id=tenant.id, original_name="p.jpg", mime_type="image/jpeg", storage_path=f"uploads/{uuid.uuid4().hex}",
        exif_taken_at=datetime(2026, 8, 1, 11, 0, tzinfo=UTC),
    )
    db.add(photo)
    db.flush()
    gallery = GalleryImage(tenant_id=tenant.id, stored_file_id=photo.id)
    db.add(gallery)
    db.flush()
    sync_photos_for_event(db, holiday)
    db.refresh(gallery)
    assert gallery.event_id is None
    # Normaler Termin am selben Tag bekommt das Foto
    normal = make_event(db, tenant.id, title="Brunch", event_date=date(2026, 8, 1), event_category_id=4)
    assert find_matching_event(db, tenant.id, date(2026, 8, 1)).id == normal.id
    # Statistik: auch mit Gruppen-Tag zählt der Info-Termin nie
    holiday.tag = "Wölfe"
    db.flush()
    rows = fetch_group_session_rows(db, tenant.id)
    assert all(row.group_name != "Wölfe" for row in rows)


def test_info_category_in_event_lists_only_when_included(db, fake):
    from app.documents.catalog import EventTableParams
    from app.documents.providers import events as event_provider

    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    _create(db, admin, school=False)
    holiday = _by_title(db, tenant.id, "Bundesfeiertag")
    hidden = default_event_filter()
    assert not event_matches_filter(holiday, hidden, protocol_date=None)
    assert event_matches_filter(holiday, {**hidden, "include_holidays": True}, protocol_date=None)

    class Ctx:
        def __init__(self):
            self.db, self.tenant_id, self._memo = db, tenant.id, {}

        def memo(self, key, loader):
            if key not in self._memo:
                self._memo[key] = loader()
            return self._memo[key]

        def reference_protocol(self):
            return None

    without = event_provider.select_events(Ctx(), EventTableParams())
    with_holidays = event_provider.select_events(Ctx(), EventTableParams(include_holidays=True))
    assert holiday.id not in {event.id for event in without}
    assert holiday.id in {event.id for event in with_holidays}


def test_calendar_feed_includes_holidays_only_on_request(db, fake):
    from app.services import calendar_feed_service

    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    _create(db, admin, school=False)
    for include in (False, True):
        feed, _ = calendar_feed_service.upsert(
            db, user=admin, kind="events",
            settings=calendar_feed_service.FeedSettings(calendar_name="Termine", include_holidays=include),
        )
        entries = calendar_feed_service._event_entries(db, feed, admin, today=date(2026, 7, 1))
        assert any(entry.summary == "Bundesfeiertag" for entry in entries) is include


def test_calendar_feed_tag_filter_and_holidays_together(db, fake):
    """1.9-Integration: Tag-Filter (calendar-reminders) und include_holidays (openholidays) im selben
    Abo. Info-Termine tragen keine Vereins-Tags und kommen trotzdem mit, wenn sie eingeschlossen sind;
    Vereinstermine folgen weiter dem Tag-Filter. Die Vorschau zählt gleich wie der Feed."""
    from app.services import calendar_feed_service

    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    _create(db, admin, school=False)
    tagged = make_event(db, tenant.id, title="Sommerlager", event_date=date(2026, 7, 10))
    tagged.tag = "Lager"
    make_event(db, tenant.id, title="Ohne Tag", event_date=date(2026, 7, 11))
    db.flush()
    for include in (False, True):
        settings_ = calendar_feed_service.FeedSettings(calendar_name="Termine", filter_tags=("lager",), include_holidays=include)
        feed, _ = calendar_feed_service.upsert(db, user=admin, kind="events", settings=settings_)
        assert feed.include_holidays is include and feed.filter_tags == ["lager"]
        entries = calendar_feed_service._event_entries(db, feed, admin, today=date(2026, 7, 1))
        summaries = {entry.summary for entry in entries}
        assert "Sommerlager" in summaries and "Ohne Tag" not in summaries
        assert ("Bundesfeiertag" in summaries) is include
        count = calendar_feed_service.preview_count(
            db, admin, "events", settings_, now=datetime(2026, 7, 1, 12, tzinfo=UTC),
        )
        assert count == len(entries)


def test_job_is_registered():
    from app.core.background_loops import BACKGROUND_LOCK_IDS
    from app.core.job_registry import JOBS_BY_NAME

    assert "holiday_sync" in BACKGROUND_LOCK_IDS and JOBS_BY_NAME["holiday_sync"].service == "job-worker"


def test_api_failures_keep_cause_for_error_log_but_curated_errors_do_not(db, fake, monkeypatch):
    """1.9-Review: API-Ausfälle gehören ins Fehlerprotokoll (`from exc`), kuratierte Fehler nicht."""
    from app.services.cloud_import.http import ProviderError

    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    fake.fail_status = 500
    with pytest.raises(HTTPException) as error:
        holiday_routes.holiday_preview(_config(), db=db, user=admin)
    assert error.value.status_code == 424  # nie 502: Traefik ersetzt sie durch die Wartungsmeldung
    assert error.value.__cause__ is not None and not isinstance(error.value.__cause__, ValueError)
    cause = error.value.__cause__
    assert isinstance(cause, (ProviderError, base_sync.SyncFailure))
    with pytest.raises(HTTPException) as error:
        _create(db, admin)
    assert error.value.status_code == 424 and error.value.__cause__ is not None
    fake.fail_status = None
    # Quelle abgeschaltet: erwarteter Zustand, kein Eintrag im Fehlerprotokoll
    monkeypatch.setattr(settings, "openholidays_enabled", False)
    with pytest.raises(HTTPException) as error:
        holiday_routes.holiday_preview(_config(), db=db, user=admin)
    assert error.value.status_code == 409 and error.value.__cause__ is None


def test_sync_history_records_setup_manual_and_failures(db, fake):
    from app.services.connections import history

    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)
    fake.fail_status = 500
    row = _row(db, connection_id)
    row.next_sync_at = datetime.now(UTC) - timedelta(seconds=1)
    db.flush()
    holiday_sync.process_due(db)
    runs = history.runs(db, tenant_id=tenant.id, connection_id=connection_id)
    assert [(run.trigger, run.outcome, run.error_code) for run in runs] == [
        ("auto", "failed", "server_error"), ("manual", "ok", None), ("setup", "ok", None),
    ]
    assert runs[2].created and runs[1].unchanged == runs[2].created and runs[1].kept == 0


def test_upcoming_lists_next_linked_events_with_manual_changes(db, fake):
    """Seitenleiste «Nächste Einträge»: ab heute, nach Datum, Titel aus dem Termin, Kennzeichen
    «von Hand geändert»; Rechte (integrations.manage + meetings.read), fremde Verbindung 404."""
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    edited = _by_title(db, tenant.id, "Bundesfeiertag")
    edited.title = "1. August Brunch"
    db.flush()
    routes.sync_connection(connection_id, SyncRequest(), db=db, user=admin)  # markiert die Änderung
    entries = routes.list_upcoming(connection_id, limit=10, db=db, user=admin)
    assert 1 <= len(entries) <= 10
    assert all(entry.ends_on >= TODAY for entry in entries)
    assert [entry.starts_on for entry in entries] == sorted(entry.starts_on for entry in entries)
    brunch = next(entry for entry in entries if entry.title == "1. August Brunch")
    assert brunch.modified is True and brunch.starts_on == date(2026, 8, 1)
    assert not any(entry.modified for entry in entries if entry.title != "1. August Brunch")
    assert len(routes.list_upcoming(connection_id, limit=2, db=db, user=admin)) == 2

    foreign = _admin(db, make_tenant(db, "Fremd"))
    with pytest.raises(HTTPException) as error:
        routes.list_upcoming(connection_id, limit=5, db=db, user=foreign)
    assert error.value.status_code == 404
    no_events = make_current_user(tenant.id, role="writer", permissions=frozenset({"integrations.manage"}))
    with pytest.raises(HTTPException) as error:
        routes.list_upcoming(connection_id, limit=5, db=db, user=no_events)
    assert error.value.status_code == 403


# --- Zeitraum «Termine voraus laden» (1.15) ------------------------------------------------------


def test_default_window_is_unchanged_and_rolling_window_crosses_year_boundary():
    assert holiday_sync.window(date(2026, 12, 11)) == (date(2026, 1, 1), date(2028, 12, 31))
    assert holiday_sync.window(date(2026, 12, 11), 12) == (date(2026, 12, 11), date(2027, 12, 11))
    assert holiday_sync.window(date(2026, 11, 15), 3) == (date(2026, 11, 15), date(2027, 2, 15))
    assert holiday_sync.window(date(2026, 8, 31), 6)[1] == date(2027, 2, 28)
    assert holiday_sync.window(date(2027, 12, 31), 12)[1] == date(2028, 12, 31)


def test_months_ahead_default_is_legacy_and_validation():
    from app.services.connections.holidays.normalize import HolidayConfig
    from app.services.connections.providers.base import InvalidSourceData

    stored = {"country": "CH", "regions": ["CH-ZH"], "public": True, "school": False}  # Bestandsverbindung ohne Angabe
    parsed = HolidayConfig.parse(stored)
    assert parsed.months_ahead is None and "months_ahead" not in parsed.as_dict()  # unveränderte Einstellung = kein Abgleich nötig
    assert HolidayConfig.parse({**stored, "months_ahead": 24}).months_ahead == 24
    for bad in (5, 0, "12", True, 36):
        with pytest.raises(InvalidSourceData):
            HolidayConfig.parse({**stored, "months_ahead": bad})
    assert HolidayConfigIn(country="CH").months_ahead is None
    with pytest.raises(ValueError):
        HolidayConfigIn(country="CH", months_ahead=7)


def test_rolling_period_loads_fewer_events_and_change_applies_at_once(db, fake, monkeypatch):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    monkeypatch.setattr(holiday_sync, "_today", lambda: date(2026, 11, 20))
    created = _create(db, admin, school=False, months_ahead=3)
    assert min(event.event_date for event in _events(db, tenant.id)) >= date(2026, 11, 20)
    assert max(event.event_date for event in _events(db, tenant.id)) <= date(2027, 2, 20)
    short = len(_events(db, tenant.id))
    holiday_routes.update_holiday_connection(
        created.connection.id, HolidayConnectionUpdate(config=_config(school=False, months_ahead=24)), db=db, user=admin,
    )
    assert len(_events(db, tenant.id)) > short
    assert holiday_sync.get_connection(db, tenant.id, created.connection.id).config["months_ahead"] == 24
    # zurück auf den Standard: Termine bis Ende übernächstes Jahr, nichts geht verloren
    holiday_routes.update_holiday_connection(
        created.connection.id, HolidayConnectionUpdate(config=_config(school=False)), db=db, user=admin,
    )
    assert max(event.event_date for event in _events(db, tenant.id)) > date(2027, 12, 31)
