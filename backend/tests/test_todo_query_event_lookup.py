"""Pendenzen-Grundabfrage (ProtocolTodoRepository._base_todo_query): Termin-Bezüge nur als skalare
Unterabfragen über den Primärschlüssel, nie als Join auf ``event``.

Hintergrund (1.16, CI-Timeout in test_dashboard_runtime_with_large_tenant): Seit Migration 1200 hat
jedes Protokoll einen Termin. Mit veralteter Tabellenstatistik plante Postgres die früheren drei
LEFT JOINs auf ``event`` als Nested Loop über den ganzen Termin-Index je Pendenz (über 7 s statt
0,1 s für 4000 Pendenzen). Eine Unterabfrage ``WHERE id = <Wert>`` nutzt den Index immer."""
from __future__ import annotations

import re

from sqlalchemy.dialects import postgresql

from app.repositories.protocol_todo_repository import ProtocolTodoRepository


def test_base_todo_query_does_not_join_event():
    query, *_ = ProtocolTodoRepository()._base_todo_query()
    sql = str(query.compile(dialect=postgresql.dialect()))
    assert not re.search(r"\bJOIN event\b", sql), sql
    # Die Termin-Werte kommen weiter aus event (Fälligkeit, Titel nur bis «intern»)
    assert "FROM event AS event_1" in sql
