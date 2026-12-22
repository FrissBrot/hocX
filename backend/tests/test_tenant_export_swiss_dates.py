"""Vereinsexport: Zeitstempel (completed_at, collected_at …) erscheinen als Schweizer Datum.

Der Export schrieb das UTC-Datum: eine um 00:30 Ortszeit am 1.1. erledigte Pendenz oder kassierte
Busse stand im Vorjahr (der persönliche Export rechnet dagegen schon auf Zürcher Zeit um)."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from app.models import TodoFine
from app.services.data_export import tenant as export
from sqlalchemy import select
from app.models import TodoStatus
from tests.factories import make_protocol_todo, make_tenant, make_participant

# 31.12.2026 23:30 UTC = 1.1.2027 00:30 in der Schweiz (Winterzeit, UTC+1)
STAMP = datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)


def test_todo_sheet_shows_completed_at_in_swiss_time(db):
    tenant = make_tenant(db, "Export Zeit")
    anna = make_participant(db, tenant.id, "Anna")
    todo = make_protocol_todo(db, None, task="Spät erledigt", tenant_id=tenant.id)
    todo.todo_status_id = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "done"))
    todo.completed_at = STAMP
    db.flush()

    sheet = export._todos(db, tenant.id, "de", {anna.id: "Anna"})
    row = next(r for r in sheet.rows if r[0] == "Spät erledigt")
    assert row[4] == "01.01.2027"
