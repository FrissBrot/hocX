"""Connector/Assistent «todos_list»: «erledigt_am» und das Erfassungsdatum der Quelle in Schweizer Zeit.

Beides war das UTC-Datum des Zeitstempels: eine um 00:30 am 1.1. erledigte Pendenz erschien mit dem
31.12. des Vorjahres (App und Export zeigen das Schweizer Datum)."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from app.claude_access.tools import todos as tool

# 31.12.2026 23:30 UTC = 1.1.2027 00:30 in der Schweiz
STAMP = datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)


def _row(**todo_fields):
    todo = SimpleNamespace(
        public_id="00000000-0000-0000-0000-000000000001", task="Material", tags=[], notes=None, parent_id=None,
        assigned_participant_id=None, due_date=None, completed_at=None, created_at=None, **todo_fields,
    )
    return SimpleNamespace(
        ProtocolTodo=todo, resolved_due_date=None, todo_status_code="done", resolved_due_label=None,
        protocol_number=None, protocol_date=None, block_title=None, assignee_ids=None, assignee_names=None,
        assigned_participant_name=None,
    )


def test_completed_on_is_swiss_date():
    row = _row()
    row.ProtocolTodo.completed_at = STAMP
    assert tool._item(row, None)["erledigt_am"] == "2027-01-01"


def test_created_on_is_swiss_date():
    assert tool._created_on(SimpleNamespace(created_at=STAMP)).isoformat() == "2027-01-01"
