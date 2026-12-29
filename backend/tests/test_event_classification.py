"""Klassifizierung von Terminen (hocX 1.16, Paket K6).

- Eine Regel (``event_visibility.EventReadScope``) für Terminliste, Einzelabruf, Anwesenheit,
  «Meine Termine», Widgets, Finanzen-Auswahl, Fälligkeitstermine.
- Kalender-Abo und CalDAV (Kanal feed, F2 = C): vertraulich als neutraler Block ohne Titel,
  Beschreibung und Ort; Personen ohne Clearance sehen ihn gar nicht.
- Mails/Postfach (Kanal mail): vertraulich nur neutral mit Link.
- Stufe ändern: Hochstufen mit meetings.edit bis zur eigenen Clearance, Herabstufen mit MFA,
  Step-up und Begründung; auditiert.
- Datenbank: RESTRICTIVE-Policy für hocx_connector und hocx_abgabebox (Migration 1220).
- Inventar: jede Stelle, die Termine lädt, nutzt den Scope oder steht begründet in der Ausnahmeliste.
"""
from __future__ import annotations

import dataclasses
import re
from datetime import date, time, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import event_attendance as attendance_routes
from app.api.routes import events as event_routes
from app.models import Event
from app.notifications import events as event_notifications
from app.notifications import inbox
from app.notifications.render import render_event
from app.schemas.event import EventUpdate
from app.schemas.files import ClassificationChange
from app.services import calendar_feed_service, event_visibility
from app.services.access_service import AccessService
from app.services.event_visibility import EventReadScope, event_feed_scope, event_read_scope
from tests.factories import make_app_user, make_current_user, make_event, make_tenant
from app.core.swiss_date import swiss_today

CONFIDENTIAL = 2
APP_ROOT = Path(__file__).resolve().parents[1] / "app"


def _org(db):
    tenant = make_tenant(db, "Termine K6")
    today = swiss_today()
    internal = make_event(db, tenant.id, "Sommerlager", event_date=today + timedelta(days=5), event_category_id=2)
    secret = make_event(db, tenant.id, "Personalgespräch Leitung", event_date=today + timedelta(days=6), event_category_id=2)
    secret.classification = CONFIDENTIAL
    secret.location = "Büro Präsidium"
    secret.description = "Kündigung besprechen"
    secret.start_time = time(18, 0)
    db.flush()
    return tenant, internal, secret


# ── Eine Regel ───────────────────────────────────────────────────────────────


def test_scope_follows_the_app_clearance(db):
    tenant, internal, secret = _org(db)
    writer = make_current_user(tenant.id, "writer")
    admin = make_current_user(tenant.id, "admin")
    no_mfa = dataclasses.replace(make_current_user(tenant.id, "admin"), mfa_verified=False)
    assert event_read_scope(writer).can_read(internal) and not event_read_scope(writer).can_read(secret)
    assert event_read_scope(admin).can_read(secret)
    # Rolle bis «vertraulich», Sitzung ohne MFA-Nachweis: höchstens «intern»
    assert not event_read_scope(no_mfa).can_read(secret)
    ids = set(db.scalars(select(Event.id).where(event_read_scope(writer).clause())))
    assert internal.id in ids and secret.id not in ids
    # Fremder Mandant: nie
    other = make_tenant(db, "Fremd K6")
    assert not event_read_scope(make_current_user(other.id, "admin")).can_read(internal)
    assert event_visibility.visible_event_ids(db, event_read_scope(writer), [internal.id, secret.id]) == {internal.id}


def test_minimum_level_counts_like_the_chosen_level(db):
    tenant, internal, _secret = _org(db)
    internal.classification_min = CONFIDENTIAL
    db.flush()
    assert not event_read_scope(make_current_user(tenant.id, "writer")).can_read(internal)


def test_event_list_and_single_routes_hide_confidential_events(db):
    tenant, internal, secret = _org(db)
    writer = make_current_user(tenant.id, "writer")
    titles = {row.title for row in event_routes.list_events(skip=0, limit=100, db=db, user=writer)}
    assert internal.title in titles and secret.title not in titles
    for call in (
        lambda: event_routes.patch_event(secret.public_id, EventUpdate(title="x"), db=db, user=writer),
        lambda: event_routes.event_delete_impact(secret.public_id, db=db, user=writer),
        lambda: event_routes.delete_event(secret.public_id, db=db, user=writer),
        lambda: attendance_routes.get_event_attendance(secret.public_id, db=db, user=writer),
    ):
        with pytest.raises(HTTPException) as exc_info:
            call()
        assert exc_info.value.status_code == 404
    admin = make_current_user(tenant.id, "admin")
    rows = {row.title: row for row in event_routes.list_events(skip=0, limit=100, db=db, user=admin)}
    assert rows[secret.title].classification == CONFIDENTIAL


def test_my_events_hide_confidential_invitations_without_clearance(db):
    tenant, internal, secret = _org(db)
    anna = make_app_user(db, "anna-k6@example.com", first_name="Anna", last_name="K", tenant_id=tenant.id, role_code="reader")
    for event in (internal, secret):
        event.attendance_enabled = True
        event.participant_ids = [anna.id]
    db.flush()
    reader = make_current_user(tenant.id, "reader", user_id=anna.id)
    shown = {item.title for item in attendance_routes.list_my_events(db=db, user=reader)}
    assert secret.title not in shown
    summary = attendance_routes.attendance_summary(ids=[internal.public_id, secret.public_id], db=db, user=reader)
    assert secret.public_id not in {item.event_id for item in summary}


# ── Stufe ändern ─────────────────────────────────────────────────────────────


def test_raise_and_lower_with_rules_and_audit(db):
    tenant, internal, _secret = _org(db)
    writer = make_current_user(tenant.id, "writer")
    with pytest.raises(HTTPException) as exc_info:
        event_routes.put_event_classification(internal.public_id, ClassificationChange(classification=CONFIDENTIAL), db=db, user=writer)
    assert exc_info.value.status_code == 403  # über der eigenen Clearance
    admin = make_current_user(tenant.id, "admin")
    result = event_routes.put_event_classification(internal.public_id, ClassificationChange(classification=CONFIDENTIAL), db=db, user=admin)
    assert result.classification == CONFIDENTIAL
    with pytest.raises(HTTPException) as exc_info:
        event_routes.put_event_classification(internal.public_id, ClassificationChange(classification=1), db=db, user=admin)
    assert exc_info.value.status_code == 422  # Herabstufen ohne Begründung
    event_routes.put_event_classification(internal.public_id, ClassificationChange(classification=1, reason="Falsch eingestuft"), db=db, user=admin)
    actions = [row.action for row in db.execute(text(
        "SELECT action FROM audit_log WHERE entity_type = 'event' AND entity_id = :id ORDER BY id"), {"id": internal.id})]
    assert "event.classification_raised" in actions and "event.classification_lowered" in actions


# ── Kalender-Abo / CalDAV ────────────────────────────────────────────────────


def test_feed_shows_confidential_events_only_as_neutral_block(db):
    tenant, internal, secret = _org(db)
    admin = make_current_user(tenant.id, "admin")
    entries = calendar_feed_service.event_entries(db, admin, filter_tags=[], include_holidays=False, hide_details=False, today=swiss_today())
    by_uid = {entry.uid: entry for entry in entries}
    neutral = by_uid[f"event-{secret.public_id}@hocx"]
    assert neutral.summary == calendar_feed_service.confidential_summary(admin)
    assert neutral.description is None and neutral.location is None and neutral.start_time == time(18, 0)
    rendered = "".join(" ".join(calendar_feed_service.vevent_lines(entry)) for entry in entries)
    for secret_text in (secret.title, secret.location, secret.description):
        assert secret_text not in rendered
    assert internal.title in rendered
    # Ohne Clearance (Rolle bis «intern") fehlt der Termin ganz
    writer = make_current_user(tenant.id, "writer")
    uids = {entry.uid for entry in calendar_feed_service.event_entries(
        db, writer, filter_tags=[], include_holidays=False, hide_details=False, today=swiss_today())}
    assert f"event-{secret.public_id}@hocx" not in uids


def test_feed_scope_ignores_missing_session_mfa_but_never_shows_details(db):
    tenant, _internal, secret = _org(db)
    # Abo: keine Sitzung, kein MFA-Nachweis
    admin = dataclasses.replace(make_current_user(tenant.id, "admin", max_classification=CONFIDENTIAL), mfa_verified=False)
    scope = event_feed_scope(admin)
    assert scope.can_read(secret) and scope.redacted(secret)


def test_caldav_events_are_neutral_too(db):
    from app.services.caldav import connections

    tenant, _internal, secret = _org(db)
    admin = make_current_user(tenant.id, "admin")
    entries = connections.visible_events(db, admin, filter_tags=(), include_holidays=False)
    neutral = next(entry for entry in entries if entry.uid == f"event-{secret.public_id}@hocx")
    assert secret.title not in neutral.summary and neutral.location is None and neutral.description is None


# ── Mail und Postfach ────────────────────────────────────────────────────────


def test_attendance_mails_and_inbox_hide_confidential_content(db):
    tenant, internal, secret = _org(db)
    notification = SimpleNamespace(id=1, subject_id=secret.id, tenant_id=tenant.id, kind="event.declined", payload={})
    secret.leadership_ids = [7]
    db.flush()
    # event.declined braucht eine gültige Abmeldung - die neutrale Form prüfen wir direkt
    assert event_notifications._event_data(secret) == {"event_id": str(secret.public_id), "confidential": True}
    assert event_notifications._event_data(internal)["title"] == internal.title
    rendered = render_event(
        lang="de", group="event.rescheduled", items=[{"event_id": str(secret.public_id), "confidential": True}],
        recipient_name="Anna", tenant_name="Org", base_url="https://hocx.example", can_login=True,
    )
    body = f"{rendered.subject} {rendered.html} {rendered.text}"
    # «Meine Termine» ist in die Übersicht integriert: der Antwort-Knopf führt zur Startseite.
    assert secret.title not in body and "Büro" not in body and "https://hocx.example/" in body
    subject = inbox._event_subject(db, tenant.id, secret.id, {"late": True})
    assert subject.title == "" and subject.params == {"confidential": "yes", "late": "yes"}
    assert notification.kind == "event.declined"


# ── Datenbank: Connector und Abgabebox ───────────────────────────────────────


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf die Laufzeitrolle hocx_connector")
def test_connector_role_never_sees_confidential_events(db):
    tenant, internal, secret = _org(db)
    db.flush()
    connection = db.connection()
    connection.execute(text("SAVEPOINT k6_probe"))
    try:
        connection.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_connector"))
        connection.execute(text("SELECT set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant.id)})
        seen = set(connection.execute(
            text("SELECT id FROM public.event WHERE id IN (:a, :b)"), {"a": internal.id, "b": secret.id},
        ).scalars())
    except DBAPIError as exc:  # pragma: no cover - Fehlerdiagnose
        raise AssertionError(str(exc.orig)) from exc
    finally:
        connection.execute(text("ROLLBACK TO SAVEPOINT k6_probe"))
    assert seen == {internal.id}


@pytest.mark.parametrize("role", ["hocx_connector", "hocx_abgabebox"])
def test_restrictive_policy_on_event_per_runtime_role(db, role):
    row = db.execute(text(
        "SELECT cmd, qual FROM pg_policies WHERE schemaname = 'public' AND tablename = 'event' "
        "AND permissive = 'RESTRICTIVE' AND :role = ANY(roles)"
    ), {"role": role}).first()
    assert row is not None and row.cmd == "SELECT"
    assert "classification" in row.qual and "<= 1" in row.qual


# ── Inventar: jede Stelle, die Termine lädt ──────────────────────────────────

_LOADS_EVENTS = re.compile(
    r"select\(\s*Event\b(?!Category|Attendance|Cycle)|\bget\(\s*Event\s*,|get_by_public_id\(\s*db\s*,\s*Event\s*,"
    r"|resolve_internal_ids\(\s*db\s*,\s*Event\s*,|join\(\s*Event\s*,|query\(\s*Event\s*\)|select_from\(\s*Event\s*\)"
    r"|\bEvent\.__table__|aliased\(\s*Event\s*\)"
)
_USES_RULE = re.compile(
    r"event_read_scope|event_feed_scope|EventReadScope|label_shown_everywhere|mail_shows_details"
    r"|effective_level_expr\(Event\)|clearance\.allows\(Event\)|shown_title_expr|event_level_cap_for_protocol"
)
# Stellen ohne Ausgabe an eine Person bzw. mit eigener Regel - mit Begründung (neue Stelle = roter Test)
REVIEWED_WITHOUT_SCOPE = {
    "notifications/meetings.py": "Versand Einladung (1.19 D3): Termin des Versands; Inhalt ab «vertraulich» neutral (notification_classification), Route prüft EventReadScope",
    "services/meeting_dispatch_service.py": "Versand Einladung (1.19 D3): Termin bereits über EventReadScope der Route geladen; Stufe für Mail/Traktanden/ICS",
    "notifications/event_reminders.py": "Erinnerungs-Job (1.19 D2, System): Termine je Mandant; Mail/Glocke beim Versand neutral ab «vertraulich» (notification_classification)",
    "notifications/todos.py": "nur Element-Bezug einer Abgabe (EXISTS), kein Termininhalt",
    "public_links/providers.py": "Zugangslinks (1.19 D1): Termine mit persönlichen An-/Abmelde-Links, nur bis «intern» über Clearance.share (Kanal share), Titel/Datum für Admins",
    "repositories/submission_repository.py": "Abgabe-Elemente: Bezeichnung über submission_service (label_shown_everywhere)",
    "services/connections/holidays/sync.py": "Synchronisation Feiertage (System)",
    "services/element_definition_service.py": "Elementdefinition (Bearbeitende), Termin nur als Bezug",
    "services/finance_project_service.py": "Projekt-Vorschlag des Termins (1.19 P3): nur public_id des sichtbaren Projekts für bereits sichtbare Termine",
    "services/project_finance_service.py": "Projekt-Kostenstelle (1.19 P3): Termin nur als ID/project_id in Summen und Hinweisen, kein Termininhalt",
    "services/photo_album_service.py": "automatische Alben je Abgabe: Bezeichnung über submission_service",
    "services/submission_display_date_service.py": "Anzeigedatum Abgabe-Bilder (1.19 B++, System-Job): nur Termine bis «intern» (effective_level), Datum, nie Titel; Hinweis ohne Termininhalt",
    "services/photo_event_link_service.py": "Systemzuordnung Foto↔Termin; Bezeichnung in Listen über file_repository (≤ intern)",
    "services/protocol_element_service.py": "Protokollblock aus Termin (meetings.edit), folgt dem Protokoll",
    "services/tenant_cleanup_service.py": "Mandant löschen (System)",
    "services/tenant_clone_service.py": "Mandant kopieren inkl. Stufe (System)",
    "services/tenant_export_service.py": "Vereinsexport (data.export + Bestätigung, verschlüsselt) - enthält alles",
    "services/todo_collective_service.py": "Sammelpendenz: Fälligkeitsdatum des Termins, kein Termininhalt",
    "services/video_ingest.py": "Systemzuordnung Video↔Termin",
}


def _files_loading_events() -> dict[str, bool]:
    result = {}
    for path in sorted(APP_ROOT.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if _LOADS_EVENTS.search(source):
            result[path.relative_to(APP_ROOT).as_posix()] = bool(_USES_RULE.search(source))
    return result


def test_every_place_that_loads_events_uses_the_rule_or_is_reviewed():
    files = _files_loading_events()
    unguarded = sorted(name for name, guarded in files.items() if not guarded and name not in REVIEWED_WITHOUT_SCOPE)
    assert unguarded == [], f"Termine ohne EventReadScope geladen (Scope nutzen oder begründet eintragen): {unguarded}"


def test_review_list_has_no_stale_entries():
    files = _files_loading_events()
    stale = sorted(name for name in REVIEWED_WITHOUT_SCOPE if name not in files or files[name])
    assert stale == [], f"Eintrag nicht mehr nötig: {stale}"


def test_whole_tenant_scope_is_only_for_system_paths():
    scope = EventReadScope.whole_tenant(5)
    assert scope.channel == "system" and scope.max_level == 2
    assert not EventReadScope(tenant_id=None, max_level=2, detail_level=2).can_read(SimpleNamespace(tenant_id=None))


# ── Security-Review K6: Bezeichnungen an anderen Objekten ────────────────────


def test_photo_search_text_drops_confidential_event_titles(db):
    from app.models import GalleryImage, StoredFile

    tenant, internal, _secret = _org(db)
    internal.title = "Zeltlager Bergsee"
    db.flush()
    stored = StoredFile(tenant_id=tenant.id, original_name="foto.png", mime_type="image/png", storage_path="uploads/k6.png", tags=[],
                        scan_status="clean")
    db.add(stored)
    db.flush()
    db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=stored.id, event_id=internal.id))
    db.flush()

    def ctx() -> str:
        return db.scalar(text("SELECT lower(haystack) FROM photo_search_doc WHERE stored_file_id = :id"), {"id": stored.id}) or ""

    assert "bergsee" in ctx()
    internal.classification = CONFIDENTIAL  # Trigger auf event frischt die Fotos auf (1220)
    db.flush()
    assert "bergsee" not in ctx()


def test_rename_tag_counts_and_changes_only_visible_events(db):
    tenant, internal, secret = _org(db)
    internal.tag = "lager"
    secret.tag = "lager"
    db.flush()
    writer = make_current_user(tenant.id, "writer")
    result = event_routes.rename_tag(event_routes.RenameTagPayload(old_tag="lager", new_tag="camp", dry_run=True), db=db, user=writer)
    assert result["events"] == 1
    event_routes.rename_tag(event_routes.RenameTagPayload(old_tag="lager", new_tag="camp"), db=db, user=writer)
    db.refresh(secret)
    assert secret.tag == "lager"


def test_shown_title_hides_confidential_titles_on_todo_due_labels(db):
    tenant, internal, secret = _org(db)
    table = Event.__table__
    rows = dict(db.execute(select(table.c.id, event_visibility.shown_title_expr(table)).where(table.c.id.in_([internal.id, secret.id]))).all())
    assert rows == {internal.id: internal.title, secret.id: None}


def test_block_field_sync_never_writes_a_confidential_event(db):
    from app.services import block_field_sync

    tenant, _internal, secret = _org(db)
    block_field_sync.apply_text_sync(
        db, tenant_id=tenant.id, repeat_source_type="event", repeat_source_id=secret.id, sync_target_field="description", content="überschrieben",
    )
    db.refresh(secret)
    assert secret.description == "Kündigung besprechen"


def test_raising_an_event_neutralizes_stored_inbox_copies(db):
    from app.models import InboxItem

    tenant, internal, _secret = _org(db)
    user = make_app_user(db, "inbox-k6@example.com", first_name="I", last_name="K", tenant_id=tenant.id, role_code="admin")
    db.add(InboxItem(
        tenant_id=tenant.id, user_id=user.id, category="events", kind="event.declined", subject_type="event",
        subject_ref=str(internal.public_id), bundle_key=f"event.declined:event:{internal.public_id}", title=internal.title,
        params={"due": "2026-12-20", "late": "yes"}, event_count=1,
    ))
    db.flush()
    admin = make_current_user(tenant.id, "admin")
    event_routes.put_event_classification(internal.public_id, ClassificationChange(classification=CONFIDENTIAL), db=db, user=admin)
    row = db.scalar(select(InboxItem).where(InboxItem.subject_ref == str(internal.public_id)))
    db.refresh(row)
    assert row.title == "" and row.params == {"late": "yes", "confidential": "yes"}


def test_protocol_document_names_a_confidential_event_only_in_a_confidential_protocol(db):
    """Bug-Bounty 1.16: Bindung protocol.event_title gab den Titel eines (später) vertraulichen
    Termins in Dokumenten eines internen Protokolls aus - wie _linked_event bis zur Protokollstufe."""
    from app.documents.bindings import BindingEnvironment, BindingResolver
    from app.documents.context import BuildContext
    from app.documents.strings import strings_for
    from tests.factories import make_protocol, make_template

    tenant, _internal, secret = _org(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")
    protocol.event_id = secret.id
    db.flush()
    admin = make_current_user(tenant.id, role="admin")

    def event_title() -> str | None:
        ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=admin, protocol=protocol)
        return BindingResolver(ctx, BindingEnvironment(), strings=strings_for("de")).resolve("protocol.event_title")

    assert event_title() in ("", None)
    protocol.classification = CONFIDENTIAL
    db.flush()
    assert event_title() == "Personalgespräch Leitung"


def test_statistics_count_attendance_of_confidential_events_only_with_clearance(db):
    """Bug-Bounty 1.16: abgeschlossene Termine ohne Protokoll zählten in der Statistik (Anwesenheit
    je Person und Monat) unabhängig von der Stufe - Termine über der Clearance fehlen auch in Zahlen."""
    from datetime import UTC, datetime

    from app.models.entities import EventAttendance
    from app.services.access_service import AccessService
    from app.services.statistics_common import fetch_attendance_blocks

    tenant, _internal, secret = _org(db)
    secret.attendance_enabled = True
    secret.attendance_closed_at = datetime.now(UTC)
    db.add(EventAttendance(tenant_id=tenant.id, event_id=secret.id, participant_name_snapshot="Meier", status="present"))
    db.flush()
    bounds = (secret.event_date - timedelta(days=1), secret.event_date + timedelta(days=1))
    access = AccessService()

    def counted(user) -> list:
        return fetch_attendance_blocks(db, tenant.id, bounds, protocol_scope=access.protocol_read_scope(db, user))

    assert counted(make_current_user(tenant.id, role="writer")) == []
    admin = dataclasses.replace(make_current_user(tenant.id, role="admin"), mfa_verified=True)
    assert [date_ for date_, _block in counted(admin)] == [secret.event_date]
    # Ohne MFA-Nachweis der Sitzung höchstens «intern»
    assert counted(dataclasses.replace(admin, mfa_verified=False)) == []


def test_statistics_groups_skip_confidential_events_without_clearance(db):
    """Gruppen-Statistik: Termine über der Clearance fehlen auch in Zählungen und Zyklenliste."""
    from app.api.routes import statistics as statistics_routes
    from tests.factories import make_list_definition, make_list_entry

    tenant, internal, secret = _org(db)
    groups = make_list_definition(db, tenant.id, name="Gruppen", first_title="Name", second_title=None, is_group_source=True)
    make_list_entry(db, groups.id, first_value={"text_value": "Leitung"})
    make_list_entry(db, groups.id, first_value={"text_value": "Adler"})
    secret.tag = "Leitung"
    secret.participant_count = 4
    internal.tag = "Adler"
    internal.participant_count = 6
    db.flush()
    writer = make_current_user(tenant.id, "writer")
    result = statistics_routes._compute_statistics_overview(
        db, writer, None, 0, year=secret.event_date.year, protocol_scope=AccessService().protocol_read_scope(db, writer),
    )
    names = {stat.group_name for stat in result.groups_stats}
    assert "Adler" in names and "Leitung" not in names
    admin = dataclasses.replace(make_current_user(tenant.id, "admin"), mfa_verified=True)
    full = statistics_routes._compute_statistics_overview(
        db, admin, None, 0, year=secret.event_date.year, protocol_scope=AccessService().protocol_read_scope(db, admin),
    )
    assert {"Adler", "Leitung"} <= {stat.group_name for stat in full.groups_stats}


def test_document_list_table_hides_confidential_event_titles_without_clearance(db):
    """Dokument-Baustein «Liste»: Termin-Spalte nennt keinen Titel über der Clearance der Person."""
    from app.documents.context import BuildContext
    from app.documents.providers.lists import list_table
    from tests.factories import make_list_definition, make_list_entry

    tenant, internal, secret = _org(db)
    definition = make_list_definition(db, tenant.id, first_title="Notiz", second_title="Anlass", second_type="event")
    make_list_entry(db, definition.id, sort_index=10, values={"k1": {"text_value": "A"}, "k2": {"event_id": secret.id}})
    make_list_entry(db, definition.id, sort_index=20, values={"k1": {"text_value": "B"}, "k2": {"event_id": internal.id}})
    writer = make_current_user(tenant.id, "writer")
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=writer)
    table = list_table(ctx, definition.id, {})
    flat = repr(table)
    assert "Sommerlager" in flat
    assert "Personalgespräch" not in flat
