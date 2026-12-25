"""Roadmap D (1.19), Paket D0: Benachrichtigungs-Basis für Erinnerungen, Versand und Abgaben-Meldung.

Katalog (Kategorien/Arten), ``publish(deliver_after=..., group_suffix=...)``, Zeit-Helfer in
Schweizer Zeit (Sommerzeit), Mail-Gerüste in allen Sprachen und die fail-closed Lader-Gerüste.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.locale_config_generated import SUPPORTED_LOCALES
from app.core.swiss_date import SWISS_TZ, next_swiss_time, swiss_datetime, swiss_time_reached
from app.models import InboxItem, Notification
from app.notifications import dispatch, email_transport, publish, render
from app.notifications.catalog import CATEGORIES, GROUPS, KINDS, base_group
from app.services import notification_classification as classification
from app.services.notification_settings_service import NotificationSettingsService
from tests.factories import make_app_user, make_event, make_tenant

NEW_KINDS = {
    "event.reminder": ("event_reminders", "event.reminder"),
    "event.invitation": ("meeting_mail", "meeting.invitation"),
    "protocol.sent": ("meeting_mail", "meeting.protocol"),
    "submission.received": ("submission_arrivals", "submission.received"),
}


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
def club(db):
    tenant = make_tenant(db, "Pfadi Roadmap D")
    anna = make_app_user(db, "anna.d@example.com", tenant_id=tenant.id, first_name="Anna", last_name="A")
    return {"tenant": tenant, "anna": anna}


# ── Katalog ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", sorted(NEW_KINDS))
def test_new_kinds_are_complete(kind):
    category, group = NEW_KINDS[kind]
    spec = KINDS[kind]
    assert (spec.category, spec.group) == (category, group)
    assert spec.mail and spec.inbox
    assert CATEGORIES[category].configurable and CATEGORIES[category].default
    # Lader, Mailtext, neutraler Link (vertraulich) und Stufe im Inventar
    assert group in dispatch.ITEM_LOADERS and group in render.FINE_RENDERERS
    assert group in classification.MAIL_LINKS and kind in classification.KIND_SUBJECTS


def test_submission_arrivals_only_for_readers():
    assert CATEGORIES["submission_arrivals"].permission == "submissions.read"
    assert CATEGORIES["event_reminders"].permission is None and CATEGORIES["meeting_mail"].permission is None


def test_base_group_strips_the_suffix():
    assert base_group("meeting.invitation#42") == "meeting.invitation"
    assert base_group("todo.new") == "todo.new"
    assert {base_group(group) for group in GROUPS} == GROUPS


# ── publish ──────────────────────────────────────────────────────────────────


def test_publish_with_fixed_delivery_time(db, club):
    later = datetime.now(UTC) + timedelta(hours=5)
    publish(db, kind="event.reminder", tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id], subject_id=1, dedupe="a", deliver_after=later)
    row = db.scalar(select(Notification).where(Notification.dedupe_key == f"event.reminder:a:{club['anna'].id}"))
    assert abs((row.deliver_after - later).total_seconds()) < 1


def test_publish_never_earlier_than_the_kind_delay(db, club):
    before = datetime.now(UTC)
    publish(
        db, kind="submission.received", tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id], subject_id=1, dedupe="b",
        deliver_after=before - timedelta(hours=1),
    )
    row = db.scalar(select(Notification).where(Notification.dedupe_key == f"submission.received:b:{club['anna'].id}"))
    assert row.deliver_after >= before + KINDS["submission.received"].delay - timedelta(seconds=1)


def test_publish_rejects_naive_time_and_bad_suffix(db, club):
    args = dict(kind="event.invitation", tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id], subject_id=1)
    with pytest.raises(ValueError):
        publish(db, **args, deliver_after=datetime(2027, 1, 1, 18))
    for suffix in ("", "a#b", "x" * 65):
        with pytest.raises(ValueError):
            publish(db, **args, group_suffix=suffix)


def test_group_suffix_sends_one_mail_per_dispatch_with_attachments(db, club, sent, monkeypatch):
    """Zwei Versände an dieselbe Person verschmelzen nie (je Versand eine Gruppe); Lader und Text der
    Katalog-Gruppe, Anhänge gehen mit."""
    _enable_email(db)
    seen_groups: list[str] = []
    pdf = email_transport.Attachment(filename="protokoll.pdf", content=b"%PDF-1.4 test")

    def loader(db_, rows, recipient_id, **_):
        seen_groups.append(rows[0].group_key)
        return {row.id: {"title": f"Sitzung {row.payload['n']}", "message": "<b>Bitte</b> pünktlich", "attachments": (pdf,)} for row in rows}

    monkeypatch.setitem(dispatch.ITEM_LOADERS, "meeting.invitation", loader)
    for n in (1, 2):
        publish(
            db, kind="event.invitation", tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id], subject_id=None,
            payload={"n": n}, group_suffix=f"dispatch-{n}",
        )
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    result = dispatch.run(db)
    assert result.get("sent") == 2 and len(sent) == 2
    assert sorted(seen_groups) == ["meeting.invitation#dispatch-1", "meeting.invitation#dispatch-2"]
    assert {mail.subject for mail in sent} == {"Pfadi Roadmap D: Einladung – Sitzung 1", "Pfadi Roadmap D: Einladung – Sitzung 2"}
    assert all(mail.attachments == (pdf,) for mail in sent)
    # Freitext des Absenders: escaped im HTML
    assert "&lt;b&gt;Bitte&lt;/b&gt;" in sent[0].html and "<b>Bitte</b>" not in sent[0].html


def test_skeleton_loaders_send_nothing(db, club, sent):
    """Bis D2-D4 gebaut sind, geht aus den neuen Arten nichts hinaus (fail-closed: überholt)."""
    _enable_email(db)
    for kind in NEW_KINDS:
        publish(db, kind=kind, tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id], subject_id=None, dedupe=f"skel-{kind}")
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(UTC) - timedelta(minutes=1)))
    dispatch.run(db)
    assert sent == []
    rows = db.scalars(select(Notification).where(Notification.kind.in_(list(NEW_KINDS)))).all()
    assert {row.skip_reason for row in rows} == {"obsolete"}


def test_reminder_inbox_entry_names_the_event(db, club):
    event = make_event(db, club["tenant"].id, title="Höck Leitungsteam", event_date=date(2027, 3, 19))
    publish(db, kind="event.reminder", tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id], subject_id=event.id, dedupe="inbox")
    item = db.scalar(select(InboxItem).where(InboxItem.user_id == club["anna"].id, InboxItem.kind == "event.reminder"))
    assert item is not None and item.subject_type == "event" and item.title == "Höck Leitungsteam"
    assert item.category == "event_reminders"


# ── Zeit-Helfer (Europe/Zurich, Sommerzeit) ──────────────────────────────────


def test_swiss_datetime_across_daylight_saving():
    assert swiss_datetime(date(2027, 1, 5), 18) == datetime(2027, 1, 5, 17, tzinfo=UTC)  # Winterzeit +1
    assert swiss_datetime(date(2027, 7, 5), 18) == datetime(2027, 7, 5, 16, tzinfo=UTC)  # Sommerzeit +2
    # Umstellungstage (28.03.2027 / 31.10.2027): 07:00 und 18:00 stimmen auf der Uhr
    for day in (date(2027, 3, 28), date(2027, 10, 31)):
        for hour in (7, 18):
            local = swiss_datetime(day, hour).astimezone(SWISS_TZ)
            assert (local.date(), local.hour, local.minute) == (day, hour, 0)
    # Lücke im Frühling: 02:30 gibt es nicht -> 03:30 Sommerzeit; doppelte Stunde im Herbst -> die erste
    assert swiss_datetime(date(2027, 3, 28), 2, 30).astimezone(SWISS_TZ).hour == 3
    assert swiss_datetime(date(2027, 10, 31), 2, 30) == datetime(2027, 10, 31, 0, 30, tzinfo=UTC)


def test_next_swiss_time():
    # 17:30 UTC am 27.03. = 18:30 Winterzeit -> nächster Tag (Sommerzeit) 18:00 = 16:00 UTC
    assert next_swiss_time(18, now=datetime(2027, 3, 27, 17, 30, tzinfo=UTC)) == datetime(2027, 3, 28, 16, tzinfo=UTC)
    assert next_swiss_time(18, now=datetime(2027, 3, 27, 16, 59, tzinfo=UTC)) == datetime(2027, 3, 27, 17, tzinfo=UTC)
    # genau 18:00 zählt als jetzt
    assert next_swiss_time(18, now=datetime(2027, 1, 5, 17, tzinfo=UTC)) == datetime(2027, 1, 5, 17, tzinfo=UTC)
    # kurz nach Mitternacht Schweizer Zeit (UTC noch Vortag): heute 18:00, nicht gestern
    assert next_swiss_time(18, now=datetime(2027, 7, 4, 22, 30, tzinfo=UTC)) == datetime(2027, 7, 5, 16, tzinfo=UTC)
    # naive Werte gelten als UTC
    assert next_swiss_time(7, now=datetime(2027, 1, 5, 7)) == datetime(2027, 1, 6, 6, tzinfo=UTC)


def test_swiss_time_reached():
    assert not swiss_time_reached(7, now=datetime(2027, 1, 5, 5, 59, tzinfo=UTC))  # 06:59 Winterzeit
    assert swiss_time_reached(7, now=datetime(2027, 1, 5, 6, 0, tzinfo=UTC))
    assert swiss_time_reached(7, now=datetime(2027, 7, 5, 5, 0, tzinfo=UTC))  # 07:00 Sommerzeit
    assert not swiss_time_reached(7, now=datetime(2027, 7, 5, 4, 59, tzinfo=UTC))


# ── Mailtexte: alle Sprachen, keine rohen Schlüssel, nichts Fremdes ──────────


@pytest.mark.parametrize("lang", sorted(SUPPORTED_LOCALES))
def test_mail_skeletons_render_in_every_language(lang):
    base = dict(lang=lang, recipient_name="Anna", tenant_name="Muster", base_url="https://app.example.com", can_login=True)
    reminder = render.render(group="event.reminder", items=[{"title": "Höck", "date": "2027-03-19", "start_time": "19:30", "location": "Pfarreiheim", "days": 2,
                                                              "rsvp_links": {"yes": "https://app.example.com/termin#y", "no": "https://app.example.com/termin#n"}}], **base)
    invitation = render.render(group="meeting.invitation", items=[{"title": "GV", "date": "2027-03-19", "agenda": ["Begrüssung"], "ics_attached": True,
                                                                   "url": "https://app.example.com/"}], **base)
    protocol = render.render(group="meeting.protocol", items=[{"title": "GV", "draft": True, "pdf_attached": True, "url": "https://app.example.com/protocols"}], **base)
    arrivals = render.render(group="submission.received", items=[{"title": "Lageranmeldung", "count": 3}, {"title": "", "count": 1}], **base)
    for mail in (reminder, invitation, protocol, arrivals):
        assert "email." not in mail.subject + mail.text, (lang, mail.subject)
        assert "Muster" in mail.subject
    assert "termin#y" in reminder.text and "termin#n" in reminder.text
    assert "Begrüssung" in invitation.text
    assert "4" in arrivals.subject  # Summe über alle Abgaben


def test_confidential_mail_for_new_groups_stays_neutral():
    for group in ("event.reminder", "meeting.invitation", "meeting.protocol", "submission.received"):
        mail = render.render_confidential(
            lang="de", group=group, items=[{"title": "Geheim"}], recipient_name="Anna", tenant_name="Muster",
            base_url="https://app.example.com", can_login=True,
        )
        assert "Geheim" not in mail.subject + mail.text + mail.html
