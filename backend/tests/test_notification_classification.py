"""Klassifizierung in Mails, Postfach und Suche (hocX 1.16, Paket K7).

- Inventar: jede Mitteilungsart trägt die Stufe ihres Objekts oder steht begründet als «ohne
  klassifizierten Inhalt» (neue Art ohne Eintrag = roter Test).
- Mail: ein Eintrag ab «vertraulich» → ganze Mail nur neutral mit Link (kein Titel, Inhalt, Datum).
- Postfach: neutral beim Anlegen, maskiert beim Lesen (ohne Schreiben), neutralisiert beim Hochstufen.
- Fotosuche: Titel vertraulicher Protokolle, Aufträge und Alben nicht im Suchtext (Migration 1230).
- Seltene Terminbezüge (K6-O1): Protokoll aus Termin, Listenwert mit Termin, Speicherverlauf.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text

from app.api.routes import inbox as inbox_routes
from app.models import InboxItem, Notification
from app.models.entities import GalleryImage, PhotoAlbum, PhotoAlbumItem, StoredFile, SubmissionAssignment
from app.notifications import dispatch, inbox, publish
from app.services import notification_classification as classification
from app.notifications.catalog import GROUPS, KINDS
from app.notifications.render import render_confidential
from app.services import content_access, protocol_classification
from app.services.notification_settings_service import NotificationSettingsService
from tests.factories import (
    make_app_user,
    make_current_user,
    make_event,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)

CONFIDENTIAL = content_access.CONFIDENTIAL
TZ = ZoneInfo("Europe/Zurich")


# ── Inventar ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_kind_carries_a_level_or_says_why_not(kind):
    classified = kind in classification.KIND_SUBJECTS
    reason = classification.unclassified_reason(kind)
    assert classified != bool(reason), f"{kind}: Stufe im Inventar (KIND_SUBJECTS) oder Begründung (UNCLASSIFIED_KINDS)"
    assert reason is None or len(reason) >= 20


def test_inventory_has_no_stale_entries():
    assert set(classification.KIND_SUBJECTS) <= set(KINDS)
    for prefix in classification.UNCLASSIFIED_KINDS:
        assert any(kind == prefix or kind.startswith(prefix) for kind in KINDS), prefix


def test_every_mail_group_with_classified_content_has_a_neutral_link():
    groups = {KINDS[kind].group for kind in classification.KIND_SUBJECTS if KINDS[kind].mail}
    assert groups <= set(classification.MAIL_LINKS) <= GROUPS


def test_inbox_subjects_of_classified_kinds_are_checked_on_read(db):
    """Jede klassifizierte Art legt im Postfach ein Subjekt an, dessen Stufe beim Lesen geprüft wird."""
    resolvers = {
        "todo": inbox._todo_subject, "fine": inbox._fine_subject, "submission_assignment": inbox._assignment_subject,
        "event": inbox._event_subject, "protocol": inbox._protocol_subject,
    }
    for kind in classification.KIND_SUBJECTS:
        if KINDS[kind].inbox:
            assert inbox._RESOLVERS[kind] in resolvers.values(), kind
    assert set(resolvers) == classification.INBOX_SUBJECT_TYPES


def test_mail_cap_is_internal():
    assert classification.MAIL_CAP == content_access.INTERNAL
    assert classification.shows_details(None) and classification.shows_details(content_access.INTERNAL)
    assert not classification.shows_details(CONFIDENTIAL)


def test_unknown_kind_is_treated_as_confidential(db):
    row = SimpleNamespace(id=7, kind="neu.ohne_inventar", tenant_id=1, subject_id=1, payload={})
    assert classification.notification_levels(db, [row]) == {7: CONFIDENTIAL}


# ── Mail ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def sent():
    from app.notifications import email_transport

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
    tenant = make_tenant(db, "Pfadi K7")
    anna = make_app_user(db, "anna-k7@example.com", tenant_id=tenant.id, first_name="Anna", last_name="A")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="vorbereitet")
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, {}, element_type_code="todo")
    todo = make_protocol_todo(db, block.id, task="Kündigung Leiterin Muster vorbereiten")
    todo.assigned_participant_id = anna.id
    db.flush()
    return SimpleNamespace(tenant=tenant, anna=anna, protocol=protocol, todo=todo)


def _due(db):
    db.execute(Notification.__table__.update().values(deliver_after=datetime.now(TZ) - timedelta(minutes=1)))


def _close(db, club):
    # Aufgaben-Mails eines Protokolls gehen erst nach dem Abschluss (sonst zurückgestellt, B-5)
    club.protocol.status = "abgeschlossen"
    db.flush()


def test_confidential_todo_mail_has_only_a_neutral_text_and_the_link(db, club, sent):
    club.protocol.classification = CONFIDENTIAL
    _close(db, club)
    publish(db, kind="todo.assigned", tenant_id=club.tenant.id, recipient_ids=[club.anna.id], subject_id=club.todo.id, dedupe="k7")
    _due(db)
    _enable_email(db)
    assert dispatch.run(db).get("sent") == 1
    mail = sent[0]
    for part in (mail.subject, mail.text, mail.html):
        assert "Kündigung" not in part and "Muster" not in part
    assert f"https://app.example.com/todos?todo={club.todo.public_id}" in mail.text


def test_internal_todo_mail_keeps_its_content(db, club, sent):
    _close(db, club)
    publish(db, kind="todo.assigned", tenant_id=club.tenant.id, recipient_ids=[club.anna.id], subject_id=club.todo.id, dedupe="k7")
    _due(db)
    _enable_email(db)
    dispatch.run(db)
    assert "Kündigung Leiterin Muster vorbereiten" in sent[0].text


def test_neutral_mail_never_names_the_content():
    rendered = render_confidential(
        lang="de", group="fine.issued", items=[{"ref": "abc", "amount": 50, "task": "Geheim"}], recipient_name="Anna",
        tenant_name="Pfadi", base_url="https://app.example.com", can_login=True,
    )
    assert "Geheim" not in rendered.text and "50" not in rendered.text
    assert "https://app.example.com/fines?fine=abc" in rendered.text
    no_login = render_confidential(
        lang="fr", group="todo.new", items=[], recipient_name="Anna", tenant_name="Pfadi", base_url="https://app.example.com", can_login=False,
    )
    assert "https://app.example.com/todos" not in no_login.text


def test_levels_of_fines_and_withdrawn_submissions(db, club):
    from tests.factories import make_finance_account, make_fine

    club.protocol.classification = CONFIDENTIAL
    fine = make_fine(db, club.protocol.id, make_finance_account(db, club.tenant.id).id)
    assignment = SubmissionAssignment(tenant_id=club.tenant.id, title="Fotos", public_slug=f"a-{uuid.uuid4().hex[:8]}", source_type="manual")
    db.add(assignment)
    secret = make_event(db, club.tenant.id, "Personalgespräch")
    secret.classification = CONFIDENTIAL
    db.flush()
    rows = [
        SimpleNamespace(id=1, kind="fine.issued", tenant_id=club.tenant.id, subject_id=fine.id, payload={"type": "attendance"}),
        SimpleNamespace(id=2, kind="submission.withdrawn", tenant_id=club.tenant.id, subject_id=assignment.id, payload={"element_ref": "manual"}),
        SimpleNamespace(id=3, kind="submission.withdrawn", tenant_id=club.tenant.id, subject_id=assignment.id,
                        payload={"element_ref": f"event-{secret.public_id}"}),
        SimpleNamespace(id=4, kind="storage.threshold", tenant_id=club.tenant.id, subject_id=None, payload={}),
    ]
    assert classification.confidential_notification_ids(db, rows) == {1, 3}
    # Fremder Mandant bzw. gelöschtes Objekt: keine Stufe aus einem anderen Verein - fail-closed
    other = make_tenant(db, "Fremd K7")
    foreign = SimpleNamespace(id=5, kind="todo.assigned", tenant_id=other.id, subject_id=club.todo.id, payload={})
    assert classification.notification_levels(db, [foreign]) == {5: CONFIDENTIAL}


def test_fine_of_a_deleted_todo_and_open_total_fail_closed(db, club):
    from app.models import TodoFine
    from app.notifications import fines as fine_notifications
    from tests.factories import make_finance_account, make_fine

    account = make_finance_account(db, club.tenant.id)
    orphan = TodoFine(tenant_id=club.tenant.id, protocol_todo_id=None, participant_id=club.anna.id, participant_name_snapshot="Anna A",
                      task_snapshot="Geheime Pendenz", due_date=datetime.now(TZ).date(), completed_on=datetime.now(TZ).date(),
                      days_late=1, amount=7, classification=CONFIDENTIAL)  # Bestand ohne Pendenz: Backfill 1240 «vertraulich»
    db.add(orphan)
    visible = make_fine(db, club.protocol.id, account.id, amount=5)
    visible.participant_id = club.anna.id
    db.flush()
    assert classification.todo_fine_levels(db, club.tenant.id, [orphan.id]) == {str(orphan.id): CONFIDENTIAL}
    # Summe «offen insgesamt» ohne Bussen über «intern»
    assert fine_notifications.open_total(db, club.tenant.id, club.anna.id) == 5
    club.protocol.classification = CONFIDENTIAL
    db.flush()
    assert fine_notifications.open_total(db, club.tenant.id, club.anna.id) == 0


def test_every_inbox_subject_type_is_inventoried():
    import re
    from pathlib import Path

    source = Path(inbox.__file__).read_text(encoding="utf-8")
    produced = set(re.findall(r'Subject\("([a-z_]+)"', source))
    assert produced <= classification.INBOX_SUBJECT_TYPES | classification.INBOX_UNCLASSIFIED_SUBJECT_TYPES
    assert not classification.INBOX_SUBJECT_TYPES & classification.INBOX_UNCLASSIFIED_SUBJECT_TYPES


def test_read_mask_is_fail_closed_for_unknown_or_missing_subjects(db):
    rows = [
        SimpleNamespace(id=1, tenant_id=1, subject_type="todo", subject_ref=str(uuid.uuid4()), title="Alt", params={"due": "2026-12-01"}),
        SimpleNamespace(id=2, tenant_id=1, subject_type="neu_typ", subject_ref="x", title="Alt", params={}),
        SimpleNamespace(id=3, tenant_id=1, subject_type="notice", subject_ref="x", title="Wartung", params={"message": "Heute"}),
    ]
    shown = classification.mask_for_read(db, rows)
    assert shown[1] == ("", {"confidential": "yes"}) and shown[2] == ("", {"confidential": "yes"})
    assert shown[3] == ("Wartung", {"message": "Heute"})


# ── Postfach ─────────────────────────────────────────────────────────────────


def _item(db, club) -> InboxItem:
    return db.scalar(select(InboxItem).where(InboxItem.user_id == club.anna.id, InboxItem.subject_ref == str(club.todo.public_id)))


def test_inbox_entry_of_a_confidential_todo_stores_no_title(db, club):
    club.protocol.classification = CONFIDENTIAL
    db.flush()
    publish(db, kind="todo.due_soon", tenant_id=club.tenant.id, recipient_ids=[club.anna.id], subject_id=club.todo.id,
            payload={"due": "2026-12-20"}, dedupe="k7")
    item = _item(db, club)
    assert item.title == "" and item.params == {"confidential": "yes"}


def test_raising_the_protocol_neutralizes_stored_copies(db, club):
    publish(db, kind="todo.due_soon", tenant_id=club.tenant.id, recipient_ids=[club.anna.id], subject_id=club.todo.id,
            payload={"due": "2026-12-20"}, dedupe="k7")
    item = _item(db, club)
    assert item.title.startswith("Kündigung") and item.params == {"due": "2026-12-20"}
    item.read_at = datetime.now(TZ)  # auch gelesene Kopien
    db.flush()
    admin = make_current_user(club.tenant.id, "admin")
    protocol_classification.change(db, admin, club.protocol, CONFIDENTIAL, reason=None)
    db.flush()
    db.refresh(item)
    assert item.title == "" and item.params == {"confidential": "yes"}


def test_reading_masks_old_copies_without_writing(db, club):
    publish(db, kind="todo.assigned", tenant_id=club.tenant.id, recipient_ids=[club.anna.id], subject_id=club.todo.id, dedupe="k7")
    # Stufe am Hochstufen-Weg vorbei gesetzt (z. B. Mindeststufe aus dem Inhalt)
    db.execute(text("UPDATE protocol SET classification_min = 2 WHERE id = :id"), {"id": club.protocol.id})
    user = make_current_user(club.tenant.id, "writer", user_id=club.anna.id)
    listed = inbox_routes.list_inbox(unread=False, category=None, limit=20, before=None, db=db, user=user)
    shown = next(entry for entry in listed.items if entry.subject_ref == str(club.todo.public_id))
    assert shown.title == "" and shown.params == {"confidential": "yes"}
    assert _item(db, club).title.startswith("Kündigung")  # GET schreibt nichts


def test_raising_an_assignment_neutralizes_its_entries(db, club):
    from app.services import file_classification

    assignment = SubmissionAssignment(tenant_id=club.tenant.id, title="Arztzeugnisse", public_slug=f"a-{uuid.uuid4().hex[:8]}", source_type="manual")
    db.add(assignment)
    db.flush()
    # Kopie wie von inbox._write (Kategorie mit Recht submissions.manage) - direkt angelegt
    subject = inbox.resolve(db, "submission.withdrawn", club.tenant.id, assignment.id, {"files": 1})
    item = InboxItem(
        tenant_id=club.tenant.id, user_id=club.anna.id, category="submission_changes", kind="submission.withdrawn",
        subject_type=subject.type, subject_ref=subject.ref, bundle_key="k7", title=subject.title, params=subject.params, event_count=1,
    )
    db.add(item)
    db.flush()
    assert item.title == "Arztzeugnisse" and item.params == {"files": 1}
    file_classification.change_assignment(db, make_current_user(club.tenant.id, "admin"), assignment, CONFIDENTIAL, reason=None)
    db.flush()
    db.refresh(item)
    assert item.title == "" and item.params == {"confidential": "yes"}


# ── Fotosuche (Migration 1230) ───────────────────────────────────────────────


def _haystack(db, stored_id: int) -> str:
    return db.scalar(text("SELECT lower(haystack) FROM photo_search_doc WHERE stored_file_id = :id"), {"id": stored_id}) or ""


def _photo(db, tenant_id: int) -> StoredFile:
    stored = StoredFile(tenant_id=tenant_id, original_name="foto.png", mime_type="image/png", storage_path=f"uploads/{uuid.uuid4().hex}.png",
                        tags=[], scan_status="clean")
    db.add(stored)
    db.flush()
    return stored


def test_photo_search_text_drops_confidential_album_and_assignment_titles(db):
    tenant = make_tenant(db, "Suche K7")
    stored = _photo(db, tenant.id)
    album = PhotoAlbum(tenant_id=tenant.id, name="Disziplinarfall")
    assignment = SubmissionAssignment(tenant_id=tenant.id, title="Gesundheitsformulare", public_slug=f"a-{uuid.uuid4().hex[:8]}", source_type="manual")
    db.add_all([album, assignment])
    db.flush()
    db.add(PhotoAlbumItem(album_id=album.id, file_id=stored.public_id))
    db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=stored.id, submission_assignment_id=assignment.id))
    db.flush()
    assert "disziplinarfall" in _haystack(db, stored.id) and "gesundheitsformulare" in _haystack(db, stored.id)
    album.classification = CONFIDENTIAL  # Trigger frischt die Fotos auf (1230)
    db.flush()
    assert "disziplinarfall" not in _haystack(db, stored.id)
    assignment.classification = CONFIDENTIAL
    db.flush()
    assert "gesundheitsformulare" not in _haystack(db, stored.id)


def test_photo_search_text_drops_confidential_protocol_titles(db):
    from app.models import ProtocolImage

    tenant = make_tenant(db, "Suche Protokoll K7")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="vorbereitet")
    protocol.title = "Krisensitzung"
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, {})
    stored = _photo(db, tenant.id)
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=stored.id))
    db.flush()
    assert "krisensitzung" in _haystack(db, stored.id)
    protocol.classification = CONFIDENTIAL
    db.flush()
    assert "krisensitzung" not in _haystack(db, stored.id)


# ── Seltene Terminbezüge (K6-O1) ─────────────────────────────────────────────


def test_protocol_from_a_confidential_event_answers_like_an_unknown_event(db):
    from app.schemas.protocol import ProtocolCreateFromTemplate
    from app.services.protocol_service import ProtocolService

    tenant = make_tenant(db, "Termin K7")
    template = make_template(db, tenant.id)
    secret = make_event(db, tenant.id, "Personalgespräch")
    secret.classification = CONFIDENTIAL
    db.flush()
    writer = make_current_user(tenant.id, "writer")
    payload = ProtocolCreateFromTemplate(template_id=template.public_id, protocol_date=secret.event_date, event_id=secret.public_id)
    with pytest.raises(ValueError, match="Event does not belong"):
        ProtocolService().create_from_template(db, payload, tenant_id=tenant.id, created_by=None, actor=writer)


def test_list_value_with_a_confidential_event_answers_like_an_unknown_event(db):
    from app.services.list_service import ListService

    tenant = make_tenant(db, "Liste K7")
    secret = make_event(db, tenant.id, "Personalgespräch")
    secret.classification = CONFIDENTIAL
    db.flush()
    definition = SimpleNamespace(tenant_id=tenant.id, columns=[SimpleNamespace(key="termin", value_type="event")])
    writer = make_current_user(tenant.id, "writer")
    raw = {"termin": {"event_id": str(secret.public_id)}}
    with pytest.raises(ValueError, match="Event not found"):
        ListService()._normalize_values(db, definition, raw, actor=writer)
    # Unveränderter Wert bleibt erlaubt (Bearbeiten anderer Spalten), ohne Person wie bisher
    current = {"termin": {"event_id": secret.id}}
    assert ListService()._normalize_values(db, definition, raw, current=current, actor=writer) == current
    assert ListService()._normalize_values(db, definition, raw) == current


def test_storage_history_names_no_confidential_contexts(db):
    from app.services import storage_usage_history_service as history

    tenant = make_tenant(db, "Speicher K7")
    secret = make_event(db, tenant.id, "Personalgespräch")
    secret.classification = CONFIDENTIAL
    db.flush()
    writer = make_current_user(tenant.id, "writer")
    admin = make_current_user(tenant.id, "admin")
    label = history._visible_title
    assert label(db, writer, "event", str(secret.id)) is None
    assert label(db, admin, "event", str(secret.id)) == "Personalgespräch"
