"""Reste der Zeiterfassung 1.19 (Entscheid 28.12.2026): Einstellungen «Text ist Pflicht» und Wochen-Erinnerung,
Textpflicht im Dienst (Erfassen, Ändern, Korrigieren, Einreichen), Erinnerung Montag 07:00 für die Vorwoche (Job,
idempotent, Europe/Zurich, beim Versand neu geprüft), Datenbank-Guard «keine offene Zeit an abgeschlossenen
Projekten» und Assistent (``time_mine`` zeigt die Regeln).

Die Nebenläufigkeit «Abschliessen während jemand Zeit erfasst» prüft ``test_time_close_race.py`` mit echten,
getrennten Verbindungen. Nur erfundene Testdaten; läuft in der äusseren Testtransaktion (conftest.db).
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import projects as project_routes
from app.api.routes import time_tracking as routes
from app.models import InboxItem, Notification
from app.models.time_entities import TimeEntry
from app.notifications import catalog, dispatch, inbox
from app.notifications import time_reminders as reminders
from app.notifications.render import render
from app.schemas import project as project_sch
from app.schemas import time_tracking as sch
from app.services import time_service as svc
from tests.test_time_tracking import MANAGE, _anna, _audit, _carla, _db_rejects, _entry, _require_approval, _row, _user, org  # noqa: F401
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

ZURICH_SUMMER = 2  # UTC-Versatz im Sommer
ZURICH_WINTER = 1


def _settings(db, org, **values):
    user = _user(org["tenant"].id, MANAGE, user_id=org["anna"].id)
    current = routes.get_time_settings(db=db, user=user)
    return routes.update_time_settings(sch.TimeSettingsUpdate(lock_version=current.lock_version, **values), db=db, user=user)


# ── Einstellungen ────────────────────────────────────────────────────────


def test_settings_default_partial_update_conflict_and_audit(db, org):
    user = _user(org["tenant"].id, MANAGE, user_id=org["anna"].id)
    first = routes.get_time_settings(db=db, user=user)
    assert (first.rounding_unit, first.text_required, first.week_reminder, first.lock_version) == (15, False, True, 0)
    saved = _settings(db, org, text_required=True)
    assert (saved.rounding_unit, saved.text_required, saved.week_reminder) == (15, True, True)
    saved = _settings(db, org, week_reminder=False)
    assert (saved.rounding_unit, saved.text_required, saved.week_reminder) == (15, True, False)
    with pytest.raises(HTTPException) as stale:
        routes.update_time_settings(sch.TimeSettingsUpdate(lock_version=1, rounding_unit=6), db=db, user=user)
    assert stale.value.status_code == 409
    with pytest.raises(HTTPException) as empty:
        routes.update_time_settings(sch.TimeSettingsUpdate(lock_version=saved.lock_version), db=db, user=user)
    assert empty.value.status_code == 422
    details = _audit(db, org["tenant"].id, "time_settings.updated")
    assert details[-2:] == [{"text_required": True}, {"week_reminder": False}]


def test_settings_need_time_manage(db, org):
    with pytest.raises(HTTPException) as denied:
        routes.update_time_settings(sch.TimeSettingsUpdate(lock_version=0, text_required=True), db=db, user=_carla(org))
    assert denied.value.status_code == 403


# ── Text ist Pflicht ─────────────────────────────────────────────────────


def _code(exc: pytest.ExceptionInfo) -> str:
    return exc.value.detail["code"]


def test_text_required_blocks_create_update_correct_and_submit(db, org):
    carla, anna = _carla(org), _anna(org)
    _require_approval(db, org)
    old = _entry(db, carla, org)  # vor dem Einschalten ohne Text erfasst: bleibt gültig
    _settings(db, org, text_required=True)
    with pytest.raises(HTTPException) as missing:
        _entry(db, carla, org)
    assert missing.value.status_code == 422 and _code(missing) == "time_description_required"
    with pytest.raises(HTTPException) as blank:
        _entry(db, carla, org, description="   ")
    assert _code(blank) == "time_description_required"
    # Einreichen des alten Eintrags ohne Text: abgelehnt, nichts geändert
    with pytest.raises(HTTPException) as submit:
        routes.submit_entries(sch.BatchRequest(entry_ids=[old.id]), db=db, user=carla)
    assert _code(submit) == "time_description_required" and _row(db, old.id).status == "draft"
    # Ändern ohne Text (z. B. nur Minuten) ebenfalls abgelehnt; mit Text geht beides
    with pytest.raises(HTTPException) as update:
        routes.update_entry(old.id, sch.EntryUpdate(minutes=30, lock_version=old.lock_version), db=db, user=carla)
    assert _code(update) == "time_description_required"
    fixed = routes.update_entry(old.id, sch.EntryUpdate(description="Offerte vorbereitet", lock_version=old.lock_version), db=db, user=carla)
    routes.submit_entries(sch.BatchRequest(entry_ids=[fixed.id]), db=db, user=carla)
    routes.approve_entries(sch.BatchRequest(entry_ids=[fixed.id]), db=db, user=anna)
    # Korrektur, die den Text leert: abgelehnt
    approved = _row(db, fixed.id)
    with pytest.raises(HTTPException) as correct:
        routes.correct_entry(fixed.id, sch.EntryCorrect(description="", reason="Text gehört nicht hierher", lock_version=approved.lock_version),
                             db=db, user=anna)
    assert _code(correct) == "time_description_required"
    created = _entry(db, carla, org, description="Montage Küche")
    assert _row(db, created.id).description == "Montage Küche"


def test_text_optional_by_default(db, org):
    created = _entry(db, _carla(org), org)
    assert _row(db, created.id).description is None


# ── Abschliessen und offene Zeit: Datenbank-Guard ────────────────────────


def _project_row(db, org):
    from app.models.project_entities import Project

    db.expire_all()
    return db.scalar(select(Project).where(Project.public_id == org["project"].id))


def test_db_rejects_open_time_on_closed_project(db, org):
    carla, anna = _carla(org), _anna(org)
    project = _project_row(db, org)
    draft = _row(db, _entry(db, carla, org, description="Entwurf").id)
    # Abschliessen mit offener Zeit verhindert die Datenbank auch ohne den Dienst
    _db_rejects(db, text("UPDATE project SET status = 'closed', closed_at = now() WHERE id = :p"), {"p": project.id}, "project_time_open")
    routes.delete_entry(draft.public_id, db=db, user=carla)
    current = project_routes.get_project(org["project"].id, db=db, user=anna)
    project_routes.close_project(org["project"].id, project_sch.ProjectClose(reason=None, lock_version=current.lock_version), db=db, user=anna)
    assert _project_row(db, org).status == "closed"
    # Neuer Entwurf am abgeschlossenen Projekt: Dienst lehnt ab, Datenbank ebenfalls
    with pytest.raises(HTTPException) as service:
        _entry(db, carla, org, description="Nachtrag")
    assert service.value.status_code == 409 and _code(service) == "time_project_not_open"
    values = {"t": org["tenant"].id, "u": org["carla"].id, "p": project.id, "a": _activity_id(db, org), "d": swiss_today() - timedelta(days=1)}
    _db_rejects(db, text(
        "INSERT INTO time_entry (tenant_id, person_user_id, person_name, project_id, activity_type_id, work_date, minutes, "
        "rounding_unit, rounded_minutes, status) VALUES (:t, :u, 'Carla', :p, :a, :d, 30, 15, 30, 'draft')"), values, "time_project_ended")


def test_cancelled_project_keeps_open_time_and_reopen_allows_new_time(db, org):
    carla, anna = _carla(org), _anna(org)
    draft = _entry(db, carla, org, description="Entwurf")
    current = project_routes.get_project(org["project"].id, db=db, user=anna)
    project_routes.cancel_project(org["project"].id, project_sch.ProjectClose(reason="Kunde hat abgesagt", lock_version=current.lock_version),
                                  db=db, user=anna)
    assert _row(db, draft.id).status == "draft"  # Abbrechen friert nichts ein, offene Zeit bleibt sichtbar
    current = project_routes.get_project(org["project"].id, db=db, user=anna)
    project_routes.reopen_project(org["project"].id, project_sch.ProjectReopen(reason="Doch weiter", lock_version=current.lock_version),
                                  db=db, user=anna)
    assert _entry(db, carla, org, description="Weiter")


def _activity_id(db, org) -> int:
    from app.models.time_entities import ActivityType

    return db.scalar(select(ActivityType.id).where(ActivityType.public_id == org["activity"].id))


# ── Erinnerung «Woche nicht eingereicht» ─────────────────────────────────


def _enable_feature(db, org) -> None:
    db.execute(text("INSERT INTO tenant_feature (tenant_id, feature_code, access) VALUES (:t, 'time_tracking', 'full') "
                    "ON CONFLICT (tenant_id, feature_code) DO UPDATE SET access = 'full'"), {"t": org["tenant"].id})
    db.flush()


def _monday() -> date:
    """Montag dieser Woche (Schweizer Datum): die Vorwoche liegt sicher in der Vergangenheit."""
    today = svc.today()
    return today - timedelta(days=today.weekday())


def _local(day: date, hour: int, minute: int = 0) -> datetime:
    from app.core.swiss_date import swiss_datetime

    return swiss_datetime(day, hour, minute).astimezone(UTC)


def _reminders(db, org) -> list[Notification]:
    db.expire_all()
    return list(db.scalars(select(Notification).where(Notification.tenant_id == org["tenant"].id, Notification.kind == reminders.KIND)
                           .order_by(Notification.id)))


@pytest.fixture
def week(db, org):
    """Carla hat in der Vorwoche zwei Entwürfe und einen eingereichten Eintrag; Beat einen eingereichten."""
    _enable_feature(db, org)
    _require_approval(db, org)
    # Carla ist im Fixture «Leser» (ohne «Zeit erfassen»): für die Erinnerung braucht sie das Recht in ihrer Rolle
    db.execute(text("INSERT INTO user_role (tenant_id, user_id, role_id) SELECT :t, :u, r.id FROM tenant_role r "
                    "WHERE r.tenant_id = :t AND r.system_key = 'writer' ON CONFLICT DO NOTHING"),
               {"t": org["tenant"].id, "u": org["carla"].id})
    db.flush()
    monday = _monday()
    start, end = reminders.week_of(monday)
    carla = _carla(org)
    first = _entry(db, carla, org, work_date=start, description="Planung")
    _entry(db, carla, org, work_date=end, description="Montage")
    done = _entry(db, carla, org, work_date=start + timedelta(days=2), description="Abnahme")
    routes.submit_entries(sch.BatchRequest(entry_ids=[done.id]), db=db, user=carla)
    beat = _user(org["tenant"].id, frozenset({"projects.read", "time.track"}), user_id=org["beat"].id)
    other = _entry(db, beat, org, work_date=start, description="Fahrt")
    routes.submit_entries(sch.BatchRequest(entry_ids=[other.id]), db=db, user=beat)
    # Eintrag der laufenden Woche zählt nicht zur Vorwoche
    if monday <= svc.today():
        _entry(db, carla, org, work_date=monday, description="Diese Woche")
    return {"monday": monday, "start": start, "end": end, "first": first}


def test_week_of_is_previous_monday_to_sunday():
    assert reminders.week_of(date(2027, 3, 15)) == (date(2027, 3, 8), date(2027, 3, 14))
    assert reminders.week_of(date(2027, 1, 4)) == (date(2026, 12, 28), date(2027, 1, 3))


def test_scan_runs_only_on_monday_from_seven_local_time(db, org, week):
    monday = week["monday"]
    assert reminders.scan(db, now=_local(monday, 6, 59))["notifications"] == 0
    assert reminders.scan(db, now=_local(monday - timedelta(days=1), 23, 30))["notifications"] == 0  # Sonntag
    assert reminders.scan(db, now=_local(monday + timedelta(days=1), 7, 30))["notifications"] == 0  # Dienstag
    assert _reminders(db, org) == []
    reminders.scan(db, now=_local(monday, 7, 0))
    rows = _reminders(db, org)
    assert [(row.recipient_id, row.payload) for row in rows] == [(org["carla"].id, {"week": week["start"].isoformat(), "open": 2})]
    # Idempotent: weitere Läufe am selben Montag und danach legen nichts nach
    reminders.scan(db, now=_local(monday, 7, 30))
    reminders.scan(db, now=_local(monday, 18, 0))
    assert len(_reminders(db, org)) == 1


def test_seven_oclock_is_swiss_local_time_in_summer_and_winter():
    winter = date(2027, 1, 4)
    summer = date(2027, 7, 5)
    assert _local(winter, 7).hour == 7 - ZURICH_WINTER
    assert _local(summer, 7).hour == 7 - ZURICH_SUMMER


def test_scan_respects_switch_feature_locks_and_rejected(db, org, week):
    monday = week["monday"]
    _settings(db, org, week_reminder=False)
    reminders.scan(db, now=_local(monday, 8))
    assert _reminders(db, org) == []
    _settings(db, org, week_reminder=True)
    db.execute(text("UPDATE tenant_feature SET access = 'read_only' WHERE tenant_id = :t AND feature_code = 'time_tracking'"),
               {"t": org["tenant"].id})
    reminders.scan(db, now=_local(monday, 8))
    assert _reminders(db, org) == []
    _enable_feature(db, org)
    # Gesperrter Monat: dort lässt sich nichts einreichen - keine Erinnerung dafür
    locked = sorted({svc.month_start(week["start"]), svc.month_start(week["end"])})
    for month in locked:
        db.add(svc.TimePeriodLock(tenant_id=org["tenant"].id, month=month))
    db.flush()
    assert reminders.open_counts(db, org["tenant"].id, week["start"], week["end"]) == {}
    for month in locked:
        db.execute(text("DELETE FROM time_period_lock WHERE tenant_id = :t AND month = :m"), {"t": org["tenant"].id, "m": month})
    # Zurückgewiesen zählt als offen
    beat_entry = db.scalar(select(TimeEntry).where(TimeEntry.tenant_id == org["tenant"].id, TimeEntry.person_user_id == org["beat"].id))
    routes.reject_entries(sch.RejectRequest(entry_ids=[beat_entry.public_id], reason="Bitte Projekt prüfen"), db=db, user=_anna(org))
    assert reminders.open_counts(db, org["tenant"].id, week["start"], week["end"]) == {org["carla"].id: 2, org["beat"].id: 1}


def test_person_without_time_track_gets_nothing(db, org, week):
    db.execute(text("DELETE FROM user_role WHERE user_id = :u"), {"u": org["carla"].id})
    db.flush()
    reminders.scan(db, now=_local(week["monday"], 8))
    assert _reminders(db, org) == []


def test_delivery_rechecks_and_drops_when_week_submitted(db, org, week):
    reminders.scan(db, now=_local(week["monday"], 8))
    (row,) = _reminders(db, org)
    items = reminders.items_for(db, [row], org["carla"].id)
    assert items == {row.id: {"week": week["start"].isoformat(), "week_end": week["end"].isoformat(), "open": 2}}
    open_ids = list(db.scalars(select(TimeEntry.public_id).where(
        TimeEntry.tenant_id == org["tenant"].id, TimeEntry.person_user_id == org["carla"].id, TimeEntry.status == "draft",
        TimeEntry.work_date >= week["start"], TimeEntry.work_date <= week["end"])))
    routes.submit_entries(sch.BatchRequest(entry_ids=open_ids), db=db, user=_carla(org))
    assert reminders.items_for(db, [row], org["carla"].id) == {}


def test_mail_and_inbox_name_week_and_count_only(db, org, week):
    rendered = render(lang="de", group=reminders.KIND, items=[{"week": "2027-03-08", "week_end": "2027-03-14", "open": 2}],
                      recipient_name="Carla", tenant_name="Zeit Verein", base_url="https://hocx.example", can_login=True)
    assert "Zeit Verein" in rendered.subject
    assert "08.03.2027" in rendered.text and "14.03.2027" in rendered.text and "2 Einträge" in rendered.text
    assert "https://hocx.example/time" in rendered.text
    for lang in ("en", "fr", "it"):
        assert render(lang=lang, group=reminders.KIND, items=[{"week": "2027-03-08", "week_end": "2027-03-14", "open": 1}],
                      recipient_name="Carla", tenant_name="Zeit Verein", base_url=None, can_login=False).subject
    subject = inbox.resolve(db, reminders.KIND, org["tenant"].id, None, {"week": "2027-03-08", "open": 2})
    assert subject.type == "notice" and subject.params == {"week": "08.03.2027", "open": 2}
    assert catalog.CATEGORIES["time_reminders"].permission == "time.track"
    assert dispatch.ITEM_LOADERS[reminders.KIND] is reminders.items_for


def test_scan_writes_inbox_entry_for_person(db, org, week):
    reminders.scan(db, now=_local(week["monday"], 8))
    items = list(db.scalars(select(InboxItem).where(InboxItem.tenant_id == org["tenant"].id, InboxItem.kind == reminders.KIND)))
    assert [item.user_id for item in items] == [org["carla"].id]


def test_job_is_registered_with_own_lock():
    from app.core.job_registry import JOB_DEFINITIONS
    from app.core.lock_ids import BACKGROUND_LOCK_IDS

    assert "time_week_reminders" in {job.name for job in JOB_DEFINITIONS}
    assert BACKGROUND_LOCK_IDS["time_week_reminders"] == 202602440


def test_clone_skips_legacy_open_time_on_closed_project(db, org):
    """Altbestand vor dem Fix (offener Entwurf an abgeschlossenem Projekt): der Klon lässt ihn aus statt abzubrechen."""
    from app.models import Tenant
    from app.services import tenant_clone_service as clone

    carla, anna = _carla(org), _anna(org)
    draft = _entry(db, carla, org, description="Altbestand")
    done = _entry(db, carla, org, description="Fertig")
    routes.submit_entries(sch.BatchRequest(entry_ids=[done.id]), db=db, user=carla)
    routes.approve_entries(sch.BatchRequest(entry_ids=[done.id]), db=db, user=anna) if _row(db, done.id).status == "submitted" else None
    project = _project_row(db, org)
    db.execute(text("ALTER TABLE project DISABLE TRIGGER trg_project_close_time_check"))
    db.execute(text("UPDATE project SET status = 'closed', closed_at = now() WHERE id = :p"), {"p": project.id})
    db.execute(text("ALTER TABLE project ENABLE TRIGGER trg_project_close_time_check"))
    target = Tenant(name="Zeit Klon Altbestand")
    db.add(target)
    db.flush()
    target_project = project_routes.Project(tenant_id=target.id, title="Kopie", status="closed", closed_at=datetime.now(UTC),
                                            project_type_id=db.scalar(text("SELECT id FROM project_type WHERE tenant_id = :t LIMIT 1"),
                                                                      {"t": target.id}))
    db.add(target_project)
    db.flush()
    token = clone._PROJECT_MAP.set({project.id: target_project.id})
    try:
        clone.TenantCloneService()._clone_time(db, org["tenant"].id, target.id, participant_map={})
    finally:
        clone._PROJECT_MAP.reset(token)
    statuses = sorted(db.scalars(select(TimeEntry.status).where(TimeEntry.tenant_id == target.id)))
    assert statuses == ["approved"] and _row(db, draft.id).status == "draft"


# ── Review N1: Trigger HX006 als 409 statt 500 ───────────────────────────


def test_close_trigger_answers_409_not_500(db, org, monkeypatch):
    """Weg ohne die Prüfung im Dienst (simuliert: ``_has_open_time`` sieht den Entwurf nicht): der Trigger lehnt ab,
    die Route antwortet wie die Dienstprüfung (409 ``project_time_open``), die Sitzung bleibt nutzbar."""
    from app.services import project_service

    carla, anna = _carla(org), _anna(org)
    draft = _entry(db, carla, org, description="Entwurf")
    monkeypatch.setattr(project_service, "_has_open_time", lambda _db, _project: False)
    current = project_routes.get_project(org["project"].id, db=db, user=anna)
    with pytest.raises(HTTPException) as rejected:
        project_routes.close_project(org["project"].id, project_sch.ProjectClose(reason=None, lock_version=current.lock_version),
                                     db=db, user=anna)
    assert rejected.value.status_code == 409 and _code(rejected) == "project_time_open"
    assert _project_row(db, org).status != "closed" and _row(db, draft.id).status == "draft"


def test_entry_trigger_answers_409_not_500(db, org, monkeypatch):
    """Erfassen an einem abgeschlossenen Projekt an der Dienstprüfung vorbei (simuliert): Trigger ``time_project_ended``
    → 409 ``time_project_not_open`` wie die Prüfung im Dienst; nichts gespeichert, Sitzung nutzbar."""
    carla, anna = _carla(org), _anna(org)
    current = project_routes.get_project(org["project"].id, db=db, user=anna)
    project_routes.close_project(org["project"].id, project_sch.ProjectClose(reason=None, lock_version=current.lock_version), db=db, user=anna)
    before = db.scalar(text("SELECT count(*) FROM time_entry WHERE tenant_id = :t"), {"t": org["tenant"].id})
    monkeypatch.setattr(svc, "TRACKABLE_PROJECT_STATUSES", (*svc.TRACKABLE_PROJECT_STATUSES, "closed"))
    with pytest.raises(HTTPException) as rejected:
        _entry(db, carla, org, description="Nachtrag")
    assert rejected.value.status_code == 409 and _code(rejected) == "time_project_not_open"
    assert db.scalar(text("SELECT count(*) FROM time_entry WHERE tenant_id = :t"), {"t": org["tenant"].id}) == before



# ── Finanz-Nacharbeit K-d: Projektwechsel über «Ändern» ─────────────────


def _second_project(db, org, *, rate_rappen: int | None = None):
    from app.models.project_entities import Project
    from app.models.time_entities import ActivityRate
    from tests.test_time_tracking import ALL, _type

    admin = _user(org["tenant"].id, ALL, user_id=org["anna"].id)
    created = project_routes.create_project(project_sch.ProjectCreate(
        title="Kundenauftrag Meier", type_id=_type(db, org["tenant"].id, "customer_order").public_id,
        leader_id=org["anna"].public_id, deputy_id=org["beat"].public_id), db=db, user=admin)
    if rate_rappen is not None:
        project_id = db.scalar(select(Project.id).where(Project.public_id == created.id))
        activity_id = db.scalar(select(svc.ActivityType.id).where(svc.ActivityType.public_id == org["activity"].id))
        db.add(ActivityRate(tenant_id=org["tenant"].id, activity_type_id=activity_id, project_id=project_id,
                            valid_from=date(2020, 1, 1), rate_rappen=rate_rappen))
        db.flush()
    return created


def _move(db, user, entry_id, project_id):
    current = _row(db, entry_id)
    return routes.update_entry(entry_id, sch.EntryUpdate(project_id=project_id, lock_version=current.lock_version), db=db, user=user)


def test_update_entry_moves_project_and_takes_its_rate(db, org):
    """Entwurf in ein anderes Projekt verschieben: Projekt und Satz wechseln (Projekt-Übersteuerung 150.00 statt
    Grundsatz 120.00), Minuten und Rundung bleiben (50 → 45, 15er-Einheit kaufmännisch), Audit nennt die Felder."""
    carla = _carla(org)
    draft = _entry(db, carla, org, minutes=50, description="Montage")
    row = _row(db, draft.id)
    before = (row.project_id, row.rate_rappen, row.rounded_minutes, row.lock_version)  # Werte, nicht das Objekt (Identity-Map)
    assert (row.rate_rappen, row.minutes, row.rounded_minutes) == (12000, 50, 45)
    other = _second_project(db, org, rate_rappen=15000)
    _move(db, carla, draft.id, other.id)
    after = _row(db, draft.id)
    from app.models.project_entities import Project

    assert after.project_id == db.scalar(select(Project.id).where(Project.public_id == other.id))
    assert (after.rate_rappen, after.minutes, after.rounded_minutes, after.status) == (15000, 50, 45, "draft")
    assert after.project_id != before[0] and after.lock_version == before[3] + 1
    # Unabhängig nachgerechnet: 45 min × 150.00/h = 112.50 (vorher 45 × 120.00/h = 90.00)
    from app.services import time_math

    assert time_math.amount_rappen(after.rounded_minutes, after.rate_rappen) == 11250
    assert time_math.amount_rappen(before[2], before[1]) == 9000
    assert _audit(db, org["tenant"].id, "time_entry.updated")[-1] == {"fields": ["project_id", "rate_rappen"]}


def test_update_entry_into_closed_project_is_rejected_by_service_and_trigger(db, org, monkeypatch):
    """In ein abgeschlossenes Projekt verschieben: die Dienstprüfung lehnt mit 409 ab; an ihr vorbei (simuliert)
    lehnt der Trigger HX006 im Savepoint von ``_atomic`` gleich ab (409 ``time_project_not_open``, nicht 500). Der
    Eintrag bleibt unverändert im alten Projekt, die Sitzung bleibt nutzbar."""
    carla, anna = _carla(org), _anna(org)
    draft = _entry(db, carla, org, minutes=30, description="Planung")
    row = _row(db, draft.id)
    before = (row.project_id, row.rate_rappen, row.lock_version)
    other = _second_project(db, org)
    current = project_routes.get_project(other.id, db=db, user=anna)
    project_routes.close_project(other.id, project_sch.ProjectClose(reason=None, lock_version=current.lock_version), db=db, user=anna)
    with pytest.raises(HTTPException) as service:
        _move(db, carla, draft.id, other.id)
    assert service.value.status_code == 409 and _code(service) == "time_project_not_open"
    monkeypatch.setattr(svc, "TRACKABLE_PROJECT_STATUSES", (*svc.TRACKABLE_PROJECT_STATUSES, "closed"))
    with pytest.raises(HTTPException) as trigger:
        _move(db, carla, draft.id, other.id)
    assert trigger.value.status_code == 409 and _code(trigger) == "time_project_not_open"
    after = _row(db, draft.id)
    assert (after.project_id, after.rate_rappen, after.lock_version) == before
    # Sitzung nutzbar: eine gewöhnliche Änderung geht danach durch
    current_entry = _row(db, draft.id)
    routes.update_entry(draft.id, sch.EntryUpdate(minutes=45, lock_version=current_entry.lock_version), db=db, user=carla)
    assert _row(db, draft.id).minutes == 45
