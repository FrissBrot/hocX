"""«Pro Pendenz»-Blöcke folgen der Sichtbarkeitsregel der Pendenzen (Querreview 1.14, 10.12.2026).

- Text-Abgleich (PUT …/text mit sync_target_field) schreibt nur über den regulären Pendenz-Weg der
  speichernden Person: unsichtbare und fremde Pendenzen bleiben unverändert, die Kind-Sperre der
  Sammelpendenz greift, bussenrelevante Änderungen werden auditiert.
- Verknüpfen per Block-PATCH nur mit sichtbaren Pendenzen aus Protokollen derselben Vorlage;
  fremd, unsichtbar und unbekannt ergeben dieselbe Antwort.
- Lesen (GET /protocols/{id}/elements, Protokoll-PDF): verknüpfte Pendenz nur, wenn sichtbar;
  Kinder fremder Sammelpendenzen ohne Person und Status.
"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.api.routes import protocol_elements
from app.core.permissions import P
from app.documents.context import BuildContext
from app.documents.providers.protocol import _event_field_rows
from app.repositories.protocol_todo_repository import ProtocolTodoRepository
from app.schemas.protocol import ProtocolElementBlockUpdate, ProtocolTextUpdate
from app.services import todo_collective_service
from app.services.linked_todo import load_linked_todo, write_linked_todo_field
from app.services.todo_visibility import TodoReadScope, todo_read_scope
from tests.factories import (
    make_app_user,
    make_current_user,
    make_participant,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)

EDIT = frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.MEETINGS_EDIT})
TODO_FIELDS = [{"field": "task", "label": "", "enabled": True}, {"field": "participant", "label": "", "enabled": True},
               {"field": "status", "label": "", "enabled": True}]


@pytest.fixture
def org(db, monkeypatch):
    monkeypatch.setattr(protocol_elements, "_ensure_block_not_locked_by_other", lambda *args: None)
    tenant = make_tenant(db, "Verknuepfte Pendenzen")
    template = make_template(db, tenant.id)
    other_template = make_template(db, tenant.id, name="Andere Vorlage")
    writer = make_app_user(db, "schreiber-link@example.com", tenant_id=tenant.id)
    admin = make_app_user(db, "admin-link@example.com", tenant_id=tenant.id)

    previous = make_protocol(db, tenant.id, template.id, protocol_number="P-1", protocol_date=date(2026, 11, 1), status="abgeschlossen")
    todo_block = make_protocol_element_block(db, make_protocol_element(db, previous.id).id, {}, element_type_code="todo")
    visible = make_protocol_todo(db, todo_block.id, task="Sichtbar aus Protokoll")
    hidden = make_protocol_todo(db, None, task="Geheim ohne Protokoll", tenant_id=tenant.id)
    hidden.created_by = admin.id

    elsewhere = make_protocol(db, tenant.id, other_template.id, protocol_number="A-1", protocol_date=date(2026, 11, 2), status="abgeschlossen")
    elsewhere_block = make_protocol_element_block(db, make_protocol_element(db, elsewhere.id).id, {}, element_type_code="todo")
    other_template_todo = make_protocol_todo(db, elsewhere_block.id, task="Andere Vorlage")

    current = make_protocol(db, tenant.id, template.id, protocol_number="P-2", protocol_date=date(2026, 12, 1), status="geplant",
                            track_changes_enabled=False)
    element = make_protocol_element(db, current.id)
    text_block = make_protocol_element_block(db, element.id, {}, element_type_code="text")

    foreign_tenant = make_tenant(db, "Fremde Organisation Link")
    foreign_template = make_template(db, foreign_tenant.id)
    foreign_protocol = make_protocol(db, foreign_tenant.id, foreign_template.id, status="abgeschlossen")
    foreign_block = make_protocol_element_block(db, make_protocol_element(db, foreign_protocol.id).id, {}, element_type_code="todo")
    foreign = make_protocol_todo(db, foreign_block.id, task="Fremd")
    db.flush()
    return SimpleNamespace(
        tenant=tenant, current=current, text_block=text_block, visible=visible, hidden=hidden, foreign=foreign,
        other_template_todo=other_template_todo, writer_row=writer, admin_row=admin,
        writer=make_current_user(tenant.id, user_id=writer.id, permissions=EDIT),
        admin=make_current_user(tenant.id, user_id=admin.id, permissions=EDIT | {P.TODOS_READ_ALL, P.MEETINGS_READ_DRAFTS}),
    )


def _link(db, block, todo_id: int, **extra) -> None:
    """Verknüpfung direkt in der Datenbank (wie ein bestehender, älterer Block)."""
    block.configuration_snapshot_json = {"repeat_source_type": "todo", "repeat_source_id": todo_id, **extra}
    db.flush()


def _save(s, user, content: str):
    return protocol_elements.put_protocol_text(s.text_block.public_id, ProtocolTextUpdate(content=content), db=s.db, user=user)


@pytest.fixture
def setup(db, org):
    org.db = db
    return org


# --- 1. Schreiben -------------------------------------------------------------------------------


def test_text_sync_skips_invisible_and_foreign_todos(db, setup):
    s = setup
    for target in (s.hidden, s.foreign):
        _link(db, s.text_block, target.id, sync_target_field="task")
        saved = _save(s, s.writer, f"Überschrieben {target.id}")
        # Der Text selbst wird gespeichert, die Pendenz bleibt unverändert (wie gelöscht)
        assert saved.content == f"Überschrieben {target.id}"
        db.refresh(target)
        assert not target.task.startswith("Überschrieben")


def test_text_sync_writes_visible_todo_via_regular_path(db, setup):
    s = setup
    _link(db, s.text_block, s.visible.id, sync_target_field="task")
    _save(s, s.writer, "Neue Aufgabe")
    db.refresh(s.visible)
    assert s.visible.task == "Neue Aufgabe"
    # Wer alle Pendenzen sieht, schreibt auch in eine Pendenz ohne Protokoll
    _link(db, s.text_block, s.hidden.id, sync_target_field="task")
    _save(s, s.admin, "Admin-Text")
    db.refresh(s.hidden)
    assert s.hidden.task == "Admin-Text"


def test_text_sync_rejects_invalid_reference_link_without_touching_the_todo(db, setup):
    s = setup
    s.visible.reference_link = "https://example.org/alt"
    _link(db, s.text_block, s.visible.id, sync_target_field="reference_link")
    _save(s, s.writer, "javascript:alert(1)")
    db.refresh(s.visible)
    assert s.visible.reference_link == "https://example.org/alt"
    _save(s, s.writer, "https://example.org/neu")
    db.refresh(s.visible)
    assert s.visible.reference_link == "https://example.org/neu"


def test_text_sync_into_collective_child_is_locked(db, setup):
    s = setup
    person = make_participant(db, s.tenant.id, "Kind Person")
    parent = make_protocol_todo(db, None, task="Sichtbar aus Protokoll", tenant_id=s.tenant.id)
    parent.created_by = s.writer_row.id  # die schreibende Person sieht Eltern-Pendenz und Kinder
    db.flush()
    children = todo_collective_service.make_collective(db, parent, [person.id], repository=ProtocolTodoRepository(), actor_user_id=None)
    db.flush()
    child = children[0]
    # Service: Ablehnung vor jedem Schreiben
    with pytest.raises(todo_collective_service.CollectiveError):
        write_linked_todo_field(db, s.writer, tenant_id=s.tenant.id, todo_id=child.id, field="task", content="Nur das Kind ändern")
    db.refresh(child)
    assert child.task == "Sichtbar aus Protokoll"
    # Route: 409 mit stabilem Code, der Text wird nicht gespeichert (Rollback)
    _link(db, s.text_block, child.id, sync_target_field="task")
    with pytest.raises(HTTPException) as exc:
        _save(s, s.writer, "Nur das Kind ändern")
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "todo_collective_child_locked"


def test_text_sync_of_due_marker_is_audited(db, setup):
    s = setup
    _link(db, s.text_block, s.visible.id, sync_target_field="due_marker")
    _save(s, s.writer, "nächster Hock")
    db.refresh(s.visible)
    assert s.visible.due_marker == "nächster Hock"
    actions = db.execute(text(
        "SELECT action, details_json->>'origin' FROM audit_log WHERE entity_type = 'protocol_todo' AND entity_id = :id"
    ), {"id": s.visible.id}).all()
    assert ("todo.fine_relevant_changed", "block_text") in [tuple(row) for row in actions]


# --- 1b. Verknüpfen per PATCH -------------------------------------------------------------------


def _patch(s, user, config: dict):
    return protocol_elements.patch_protocol_element_block(
        s.text_block.public_id, ProtocolElementBlockUpdate(configuration_snapshot_json=config), db=s.db, user=user
    )


@pytest.mark.parametrize("target", ["hidden", "foreign", "other_template_todo", "unknown"])
def test_patch_link_to_unavailable_todo_has_one_answer(db, setup, target):
    s = setup
    todo_id = 10**9 if target == "unknown" else getattr(s, target).id
    with pytest.raises(HTTPException) as exc:
        _patch(s, s.writer, {"repeat_source_type": "todo", "repeat_source_id": todo_id, "sync_target_field": "task"})
    assert exc.value.status_code == 400
    assert exc.value.detail == {"code": "invalid_block_config", "message": "Linked todo is not available"}


def test_patch_link_to_visible_todo_of_same_template_and_unchanged_link(db, setup):
    s = setup
    read = _patch(s, s.writer, {"repeat_source_type": "todo", "repeat_source_id": s.visible.id, "sync_target_field": "task"})
    assert read.configuration_snapshot_json["repeat_source_id"] == s.visible.id
    # Bestehende (ältere) Verknüpfung bleibt bei anderen Änderungen unangetastet
    _link(db, s.text_block, s.hidden.id, sync_target_field="task")
    read = _patch(s, s.writer, {"repeat_source_type": "todo", "repeat_source_id": s.hidden.id, "sync_target_field": "task", "label": "x"})
    assert read.configuration_snapshot_json["label"] == "x"
    # Wer alle Pendenzen sieht, aber aus einer anderen Vorlage: trotzdem nicht
    with pytest.raises(HTTPException):
        _patch(s, s.admin, {"repeat_source_type": "todo", "repeat_source_id": s.other_template_todo.id})


# --- 2. Lesen -----------------------------------------------------------------------------------


def _linked(s, user):
    elements = protocol_elements.list_protocol_elements(s.current.public_id, db=s.db, user=user)
    block = next(block for element in elements for block in element.blocks if block.id == s.text_block.public_id)
    return block.linked_todo


def test_editor_shows_linked_todo_only_when_visible(db, setup):
    s = setup
    _link(db, s.text_block, s.hidden.id, todo_fields=TODO_FIELDS)
    assert _linked(s, s.writer) is None
    assert _linked(s, s.admin).task == "Geheim ohne Protokoll"
    _link(db, s.text_block, s.visible.id, todo_fields=TODO_FIELDS)
    assert _linked(s, s.writer).task == "Sichtbar aus Protokoll"
    _link(db, s.text_block, s.foreign.id, todo_fields=TODO_FIELDS)
    assert _linked(s, s.admin) is None


def test_pdf_shows_linked_todo_only_when_visible(db, setup):
    s = setup
    config = {"repeat_source_type": "todo", "repeat_source_id": str(s.hidden.id), "todo_fields": TODO_FIELDS}
    assert _event_field_rows(BuildContext(db=db, tenant_id=s.tenant.id, language="de", user=s.writer), config) == []
    admin_ctx = BuildContext(db=db, tenant_id=s.tenant.id, language="de", user=s.admin)
    rows = _event_field_rows(admin_ctx, config)
    assert "Geheim ohne Protokoll" in str([row.model_dump() for row in rows])
    # Pendenz ohne Protokoll im Dokument: fertiges Export nur für wer alle Pendenzen sieht
    assert "todos" in admin_ctx.used_access


def test_child_of_foreign_collective_shows_no_person_or_status(db, setup):
    s = setup
    anna = make_participant(db, s.tenant.id, "Anna Kind")
    parent = make_protocol_todo(db, None, task="Sammeln", tenant_id=s.tenant.id)
    parent.created_by = s.admin_row.id
    db.flush()
    child = todo_collective_service.make_collective(db, parent, [anna.id], repository=ProtocolTodoRepository(), actor_user_id=None)[0]
    # Die schreibende Person sieht das Kind (selbst erfasst), aber nicht die Eltern-Pendenz
    child.created_by = s.writer_row.id
    db.flush()
    config = {"repeat_source_type": "todo", "repeat_source_id": str(child.id)}
    writer_view = load_linked_todo(db, config, s.tenant.id, scope=todo_read_scope(db, s.writer))
    assert writer_view is not None and writer_view.task == "Sammeln"
    assert (writer_view.participant, writer_view.status_code) == (None, None)
    admin_view = load_linked_todo(db, config, s.tenant.id, scope=todo_read_scope(db, s.admin))
    assert (admin_view.participant, admin_view.status_code) == ("Anna Kind", "open")
    # Systemlauf ohne Person: alles; fremder Mandant: nichts
    assert load_linked_todo(db, config, s.tenant.id, scope=TodoReadScope.whole_tenant(s.tenant.id)).participant == "Anna Kind"
    foreign_scope = TodoReadScope.whole_tenant(s.foreign.tenant_id)
    assert load_linked_todo(db, config, s.foreign.tenant_id, scope=foreign_scope) is None


def test_api_does_not_expose_todo_values_remembered_at_creation(db, setup):
    s = setup
    _link(db, s.text_block, s.hidden.id, repeat_context={"{task}": "Geheim ohne Protokoll"}, repeat_source_label="Geheim ohne Protokoll")
    elements = protocol_elements.list_protocol_elements(s.current.public_id, db=s.db, user=s.writer)
    config = next(block for element in elements for block in element.blocks if block.id == s.text_block.public_id).configuration_snapshot_json
    assert "Geheim" not in str(config)
    assert config["repeat_source_type"] == "todo"
    # Auch die PATCH-Antwort (= Live-Meldung an alle Editoren) nicht
    read = _patch(s, s.writer, {"repeat_source_type": "todo", "repeat_source_id": s.hidden.id, "label": "y",
                                "repeat_context": {"{task}": "Geheim ohne Protokoll"}})
    assert "Geheim" not in str(read.configuration_snapshot_json)


def test_patch_with_non_ascii_digit_id_is_rejected_cleanly(db, setup):
    s = setup
    with pytest.raises(HTTPException) as exc:
        _patch(s, s.writer, {"repeat_source_type": "todo", "repeat_source_id": "²"})
    assert exc.value.status_code == 400
