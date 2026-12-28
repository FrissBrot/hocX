"""Erinnerungen an Sitzungen und Termine (1.19, Roadmap D2, Entscheide R5-R8).

Loop ab 07:00 Schweizer Zeit (Sommer-/Winterzeit), je Termin/Abstand/Zeitpunkt einmal, an alle
Eingeladenen ausser Abgemeldeten; nach dem Update aus; Termin-Schalter; beim Versand neu geprüft;
vertraulich neutral; Einstellungen nur mit settings.manage.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import event_attendance as attendance_routes
from app.api.routes import event_field_config as settings_routes
from app.core.security import build_current_user
from app.models import EventAttendance, InboxItem, Notification, Tenant
from app.notifications import dispatch, email_transport
from app.notifications import event_reminders as reminders
from app.schemas.event_attendance import AttendanceSettingsUpdate
from app.services.notification_settings_service import NotificationSettingsService
from tests.factories import make_app_user, make_event, make_tenant

EVENT_DAY = date(2027, 3, 19)  # Freitag, Winterzeit
# 2 Tage vorher (17.03.2027) 07:00 MEZ = 06:00 UTC
MORNING = datetime(2027, 3, 17, 6, 0, tzinfo=UTC)


@pytest.fixture
def sent():
    mails: list = []
    email_transport.override_transport(lambda config, email: mails.append(email))
    yield mails
    email_transport.override_transport(None)


def _enable_email(db):
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = True
    row.smtp_host = "smtp.example.com"
    row.email_from_address = "noreply@example.com"
    row.email_link_base_url = "https://app.example.com"
    db.flush()


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Pfadi Erinnerung")
    tenant.event_reminder_config = {"enabled": True, "days": [2]}
    admin = make_app_user(db, "admin@erinnerung.example", tenant_id=tenant.id, role_code="admin", first_name="Ada")
    anna = make_app_user(db, "anna@erinnerung.example", tenant_id=tenant.id, first_name="Anna")
    ben = make_app_user(db, "ben@erinnerung.example", tenant_id=tenant.id, first_name="Ben", last_name="B")
    cleo = make_app_user(db, "cleo@erinnerung.example", tenant_id=tenant.id, first_name="Cleo")
    event = make_event(db, tenant.id, title="Höck Leitungsteam", event_date=EVENT_DAY)
    event.start_time, event.location, event.attendance_enabled = time(19, 30), "Pfarreiheim", True
    event.created_at = MORNING - timedelta(days=10)
    rows = {}
    for person, rsvp in ((anna, "accepted"), (ben, None), (cleo, "declined")):
        rows[person.id] = EventAttendance(tenant_id=tenant.id, event_id=event.id, participant_id=person.id,
                                          participant_name_snapshot=person.display_name, rsvp=rsvp)
        db.add(rows[person.id])
    db.flush()
    return dict(tenant=tenant, admin=admin, anna=anna, ben=ben, cleo=cleo, event=event, rows=rows)


def _scan(db, now):
    db.flush()  # Test-Session ohne Autoflush
    return reminders.scan(db, now=now)["notifications"]


def _rows(db, event):
    return db.scalars(select(Notification).where(Notification.kind == "event.reminder", Notification.subject_id == event.id)).all()


def test_all_invited_except_declined_once_per_time(db, org):
    assert _scan(db, MORNING) == 2
    assert sorted(row.recipient_id for row in _rows(db, org["event"])) == sorted([org["anna"].id, org["ben"].id])
    # Zweiter Lauf am selben Morgen: nichts doppelt
    assert _scan(db, MORNING + timedelta(minutes=30)) == 0


def test_not_before_seven_local_time_winter_and_summer(db, org):
    assert _scan(db, MORNING - timedelta(minutes=1)) == 0  # 06:59 MEZ
    # Sommerzeit: 07:00 MESZ = 05:00 UTC
    org["event"].event_date = date(2027, 7, 9)
    org["event"].created_at = datetime(2027, 6, 1, tzinfo=UTC)
    assert _scan(db, datetime(2027, 7, 7, 4, 59, tzinfo=UTC)) == 0
    assert _scan(db, datetime(2027, 7, 7, 5, 0, tzinfo=UTC)) == 2


def test_daylight_saving_switch_day(db, org):
    # Termin am Di 30.03.2027, 2 Tage vorher = So 28.03. (Umstellung): 07:00 MESZ = 05:00 UTC
    org["event"].event_date = date(2027, 3, 30)
    assert _scan(db, datetime(2027, 3, 28, 4, 59, tzinfo=UTC)) == 0
    assert _scan(db, datetime(2027, 3, 28, 5, 0, tzinfo=UTC)) == 2


def test_off_after_update_and_per_event(db, org):
    org["tenant"].event_reminder_config = {"enabled": False, "days": [2]}
    assert _scan(db, MORNING) == 0
    org["tenant"].event_reminder_config = {"enabled": True, "days": [2]}
    org["event"].reminders_off = True
    assert _scan(db, MORNING) == 0


def test_never_for_cancelled_closed_or_late_created(db, org):
    org["event"].is_cancelled = True
    assert _scan(db, MORNING) == 0
    org["event"].is_cancelled = False
    org["event"].attendance_closed_at = MORNING
    assert _scan(db, MORNING) == 0
    org["event"].attendance_closed_at = None
    org["event"].created_at = MORNING + timedelta(hours=2)  # erst nach dem Erinnerungsmorgen angelegt
    assert _scan(db, MORNING + timedelta(hours=3)) == 0


def test_rescheduling_reminds_again(db, org):
    _scan(db, MORNING)
    org["event"].event_date = EVENT_DAY + timedelta(days=1)
    db.flush()
    assert _scan(db, MORNING + timedelta(days=1)) == 2


def test_three_times_and_config_validation(db, org):
    tenant = org["tenant"]
    assert reminders.write_config(tenant, enabled=True, days=[1, 7, 2]) == {"enabled": True, "days": [7, 2, 1], "audience": "invited"}
    for bad in ([], [0], [31], [1, 2, 3, 4]):
        with pytest.raises(ValueError):
            reminders.write_config(tenant, enabled=True, days=bad)
    assert reminders.normalize_days(["x", True, 99]) == [2]


def test_mail_rechecks_and_is_neutral_for_confidential(db, org, sent):
    _enable_email(db)
    _scan(db, MORNING)
    # Ben meldet sich vor dem Versand ab -> keine Mail an ihn
    org["rows"][org["ben"].id].rsvp = "declined"
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    dispatch.run(db)
    assert [mail.to for mail in sent] == ["anna@erinnerung.example"]
    body = sent[0].subject + sent[0].text
    assert "Höck Leitungsteam" in sent[0].text and "Pfarreiheim" in sent[0].text and "19.03.2027" in sent[0].text
    assert "Ben B" not in body and "Cleo" not in body  # keine Namenslisten

    # Vertraulich: nur neutraler Hinweis
    sent.clear()
    org["event"].classification = 2
    org["event"].event_date = EVENT_DAY + timedelta(days=7)
    db.flush()
    _scan(db, MORNING + timedelta(days=7))
    db.execute(Notification.__table__.update().where(Notification.status == "pending").values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    dispatch.run(db)
    assert sent and all("Höck" not in mail.subject + mail.text + mail.html and "Pfarreiheim" not in mail.text for mail in sent)


def test_inbox_entry_and_moved_event_is_obsolete(db, org, sent):
    _enable_email(db)
    _scan(db, MORNING)
    item = db.scalar(select(InboxItem).where(InboxItem.user_id == org["anna"].id, InboxItem.kind == "event.reminder"))
    assert item is not None and item.title == "Höck Leitungsteam"
    org["event"].event_date = EVENT_DAY + timedelta(days=3)
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    dispatch.run(db)
    assert sent == [] and {row.skip_reason for row in _rows(db, org["event"])} == {"obsolete"}


def test_settings_route_needs_settings_manage(db, org):
    admin_user = build_current_user(db, org["admin"])
    read = settings_routes.put_event_reminder_settings(settings_routes.EventReminderSettings(enabled=True, days=[7, 2]), db=db, user=admin_user)
    assert read.enabled and read.days == [7, 2]
    member = build_current_user(db, org["anna"])
    with pytest.raises(HTTPException) as error:
        settings_routes.get_event_reminder_settings(db=db, user=member)
    assert error.value.status_code == 403


def test_event_switch_and_next_reminder(db, org):
    admin_user = build_current_user(db, org["admin"])
    org["tenant"].event_reminder_config = {"enabled": True, "days": [7, 2]}
    db.flush()
    info = reminders.next_reminder(db, db.get(Tenant, org["tenant"].id), org["event"], today=date(2027, 3, 1))
    assert info == {"state": "on", "days": [7, 2], "audience": "invited", "source": "org", "next": "2027-03-12"}
    read = attendance_routes.put_attendance_settings(org["event"].public_id, AttendanceSettingsUpdate(reminders_off=True), db=db, user=admin_user)
    assert read.reminders_off is True and read.reminder_state == "event_off"


def test_new_tenant_starts_off(db):
    tenant = make_tenant(db, "Neu ohne Erinnerung")
    db.refresh(tenant)
    assert reminders.config_of(tenant) == {"enabled": False, "days": [2], "audience": "invited"}


def test_moved_start_time_sends_only_the_new_reminder(db, org, sent):
    _enable_email(db)
    _scan(db, MORNING)
    org["event"].start_time = time(20, 0)
    assert _scan(db, MORNING + timedelta(minutes=30)) == 2  # neue Zeit = neue Erinnerung
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    dispatch.run(db)
    assert sorted(mail.to for mail in sent) == ["anna@erinnerung.example", "ben@erinnerung.example"]
    assert all("20:00" in mail.text for mail in sent)


def test_open_invitees_get_rsvp_buttons_others_not(db, org, sent):
    """D1: Knöpfe «Ich komme / Ich komme nicht» nur für Personen ohne Antwort; Link im Fragment."""
    _enable_email(db)
    _scan(db, MORNING)
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    from unittest import mock

    # Einladung prüft D1 über die Anwesenheitsansicht (Kreis); hier steht die Liste direkt in den Zeilen
    with mock.patch("app.services.event_rsvp_link_service._now", return_value=MORNING), \
            mock.patch("app.services.event_rsvp_link_service._invited", return_value=True):
        dispatch.run(db)
    by_to = {mail.to: mail for mail in sent}
    open_mail, answered = by_to["ben@erinnerung.example"], by_to["anna@erinnerung.example"]
    assert "#token=" in open_mail.text and "answer=yes" in open_mail.text and "answer=no" in open_mail.text
    assert "#token=" not in answered.text
    assert "?token=" not in open_mail.text  # nie in der Query


# ── Ausbau 1.19: «An wen», Übersteuerung je Vorlage/Terminart, Vorschau ─────────────────────────


def _recipient_ids(db, event):
    return sorted(row.recipient_id for row in _rows(db, event))


@pytest.mark.parametrize("audience, who", [
    ("invited", ["anna", "ben"]),       # Vorgabe = bisheriges Verhalten (R6): alle ausser Abgemeldeten
    ("unanswered", ["ben"]),            # nur wer noch nicht geantwortet hat
    ("accepted", ["anna"]),             # nur Angemeldete
])
def test_audience_selects_recipients_never_declined(db, org, audience, who):
    org["tenant"].event_reminder_config = {"enabled": True, "days": [2], "audience": audience}
    _scan(db, MORNING)
    assert _recipient_ids(db, org["event"]) == sorted(org[name].id for name in who)
    assert org["cleo"].id not in _recipient_ids(db, org["event"])


def test_missing_audience_means_old_behaviour(db, org):
    """Nach dem Update (Config ohne «audience») ändert sich nichts."""
    assert reminders.config_of(org["tenant"])["audience"] == "invited"
    assert _scan(db, MORNING) == 2


def test_audience_validation(db, org):
    with pytest.raises(ValueError):
        reminders.write_config(org["tenant"], enabled=True, days=[2], audience="everyone")
    assert reminders.normalize_audience("x") == "invited"
    assert reminders.wants(None, "unanswered") and not reminders.wants("accepted", "unanswered")
    assert not reminders.wants("declined", "invited") and not reminders.wants("declined", "accepted")


def _with_template(db, org, config):
    """Sitzungsvorlage mit Protokoll am Termin der Organisation (das Protokoll bestimmt die Vorlage)."""
    from tests.factories import make_protocol, make_template

    template = make_template(db, org["tenant"].id, "Leitungsteam")
    template.reminder_config = config
    protocol = make_protocol(db, org["tenant"].id, template.id, protocol_date=EVENT_DAY)
    protocol.event_id = org["event"].id
    db.flush()
    return template


def test_resolution_event_over_template_over_org(db, org):
    tenant, event = org["tenant"], org["event"]
    tenant.event_reminder_config = {"enabled": True, "days": [2], "audience": "invited"}
    # Organisation
    assert reminders.effective_for(db, tenant, event) == {"enabled": True, "days": [2], "audience": "invited", "source": "org"}
    # Vorlage: eigene Zeitpunkte, «An wen» der Organisation bleibt, wenn die Vorlage keines wählt
    template = _with_template(db, org, {"days": [5, 1], "audience": None})
    assert reminders.effective_for(db, tenant, event) == {"enabled": True, "days": [5, 1], "audience": "invited", "source": "template"}
    template.reminder_config = {"days": [5, 1], "audience": "unanswered"}
    assert reminders.effective_for(db, tenant, event)["audience"] == "unanswered"
    # Vorlage ohne Eintrag (NULL) = Organisation; ungültiger Eintrag zählt als nicht gesetzt
    template.reminder_config = None
    assert reminders.effective_for(db, tenant, event)["source"] == "org"
    template.reminder_config = {"days": [99]}
    assert reminders.effective_for(db, tenant, event)["source"] == "org"
    # Organisation aus bleibt Hauptschalter, auch mit eigener Vorlage
    template.reminder_config = {"days": [2], "audience": None}
    tenant.event_reminder_config = {"enabled": False, "days": [2]}
    assert _scan(db, MORNING) == 0
    # Termin aus schlägt alles
    tenant.event_reminder_config = {"enabled": True, "days": [2]}
    event.reminders_off = True
    assert _scan(db, MORNING) == 0
    assert reminders.next_reminder(db, tenant, event, today=date(2027, 3, 1))["state"] == "event_off"


def test_template_override_times_and_audience_drive_the_scan(db, org):
    org["tenant"].event_reminder_config = {"enabled": True, "days": [2], "audience": "invited"}
    _with_template(db, org, {"days": [7], "audience": "unanswered"})
    # 2 Tage vorher: die Vorlage sagt «nur 7 Tage» -> nichts
    assert _scan(db, MORNING) == 0
    # 7 Tage vorher (12.03.2027, 07:00 MEZ): nur Ben (offen)
    assert _scan(db, MORNING - timedelta(days=5)) == 1
    assert _recipient_ids(db, org["event"]) == [org["ben"].id]
    # Zweiter Lauf: einmal je Zeitpunkt und Person
    assert _scan(db, MORNING - timedelta(days=5, minutes=-30)) == 0


def test_tag_override_applies_without_protocol(db, org):
    from app.models import Tenant as TenantModel  # noqa: F401

    org["tenant"].event_reminder_config = {"enabled": True, "days": [2], "audience": "invited"}
    org["tenant"].tag_config_json = {"Höck": {"reminder": {"days": [3], "audience": "accepted"}}}
    org["event"].tag = "Höck"
    db.flush()
    assert reminders.effective_for(db, org["tenant"], org["event"])["source"] == "tag"
    assert _scan(db, MORNING) == 0
    assert _scan(db, MORNING - timedelta(days=1)) == 1
    assert _recipient_ids(db, org["event"]) == [org["anna"].id]


def test_send_time_recheck_uses_audience_and_times(db, org, sent):
    _enable_email(db)
    org["tenant"].event_reminder_config = {"enabled": True, "days": [2], "audience": "unanswered"}
    _scan(db, MORNING)
    assert _recipient_ids(db, org["event"]) == [org["ben"].id]
    # Ben antwortet vor dem Versand -> bei «nur ohne Antwort» überholt
    org["rows"][org["ben"].id].rsvp = "accepted"
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    dispatch.run(db)
    assert sent == [] and {row.skip_reason for row in _rows(db, org["event"])} == {"obsolete"}


def test_preview_uses_real_rendering_and_respects_link_rules(db, org):
    admin_user = build_current_user(db, org["admin"])
    today = date(2027, 3, 1)
    result = reminders.preview(db, org["tenant"], lang="de", today=today, recipient_name="Ada")
    assert result["sample"] is False and "Höck Leitungsteam" in result["html"] and "Ich komme" in result["html"]
    assert result["has_links"] and "Erinnerung" in result["subject"]
    # Link am Termin aus: keine Knöpfe
    org["event"].rsvp_link_enabled = False
    db.flush()
    off = reminders.preview(db, org["tenant"], lang="de", today=today, recipient_name="Ada")
    assert not off["has_links"] and "Ich komme" not in off["html"]
    # Vertraulich: neutral, nie mit Link, kein Titel
    org["event"].rsvp_link_enabled = True
    org["event"].classification = 2
    db.flush()
    secret = reminders.preview(db, org["tenant"], lang="de", today=today, recipient_name="Ada")
    assert secret["confidential"] and not secret["has_links"] and "Höck" not in secret["html"] and "Ich komme" not in secret["html"]
    # Nie ein echter Link angelegt
    from app.models import EventRsvpToken

    assert db.scalar(select(EventRsvpToken.id).limit(1)) is None
    # Ohne kommenden Termin: Beispiel
    org["event"].is_cancelled = True
    db.flush()
    sample = reminders.preview(db, org["tenant"], lang="en", today=today, recipient_name="Ada")
    assert sample["sample"] is True and "Example" in sample["html"]
    # Route: nur mit settings.manage
    route = settings_routes.get_event_reminder_preview(days=3, db=db, user=admin_user)
    assert route.sample is True
    with pytest.raises(HTTPException) as error:
        settings_routes.get_event_reminder_preview(days=None, db=db, user=build_current_user(db, org["anna"]))
    assert error.value.status_code == 403


def test_template_defaults_route_saves_override(db, org):
    template = _with_template(db, org, None)
    admin_user = build_current_user(db, org["admin"])
    from app.schemas.event_attendance import ReminderOverride, TemplateAttendanceDefaults

    saved = attendance_routes.put_template_attendance_defaults(
        template.public_id, TemplateAttendanceDefaults(attendance_enabled_default=True, reminder=ReminderOverride(days=[1, 7], audience="accepted")),
        db=db, user=admin_user,
    )
    assert saved.reminder.days == [7, 1] and saved.reminder.audience == "accepted"
    # Feld fehlt im PUT: Einstellung bleibt
    again = attendance_routes.put_template_attendance_defaults(
        template.public_id, TemplateAttendanceDefaults.model_validate({"attendance_enabled_default": True}), db=db, user=admin_user,
    )
    assert again.reminder is not None and again.reminder.days == [7, 1]
    # Zurück auf Vorgabe der Organisation
    cleared = attendance_routes.put_template_attendance_defaults(
        template.public_id, TemplateAttendanceDefaults(attendance_enabled_default=True, reminder=None), db=db, user=admin_user,
    )
    assert cleared.reminder is None and template.reminder_config is None
    with pytest.raises(HTTPException) as error:
        attendance_routes.put_template_attendance_defaults(
            template.public_id, TemplateAttendanceDefaults(reminder=ReminderOverride(days=[0])), db=db, user=admin_user,
        )
    assert error.value.status_code == 400


def test_swiss_today_decides_the_day_near_midnight(db, org):
    """Der Erinnerungstag ist der Schweizer Kalendertag: 23:30 UTC am 16.03. ist schon der 17.03. (MEZ)
    und vor 07:00 - es geht nichts hinaus; 06:00 UTC am 17.03. ist 07:00 MEZ."""
    assert _scan(db, datetime(2027, 3, 16, 23, 30, tzinfo=UTC)) == 0
    assert _scan(db, MORNING) == 2


@pytest.mark.parametrize("days", [[None], [[1]], [{}], [True], [1.7], ["2"]])
def test_tag_reminder_rejects_non_integer_days(days):
    """Bug-Bounty 1.19: Terminart-Erinnerung (PATCH /tag-config) mit Nicht-Ganzzahlen - vorher TypeError aus dem
    Validator (500) bzw. still als 1 Tag gespeichert (True, 1.7); jetzt eine Prüfmeldung (422)."""
    from pydantic import ValidationError

    from app.schemas.tag_config import TagConfigPatch

    with pytest.raises(ValidationError):
        TagConfigPatch.model_validate({"Probe": {"reminder": {"days": days}}})
    with pytest.raises(ValueError):
        reminders.write_override(days, None)
