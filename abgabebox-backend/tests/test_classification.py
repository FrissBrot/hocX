"""Klassifizierung (Haupt-Backend 1.16, K5): ein Abgabebox-Link zeigt nur Aufträge bis «intern».

Die Abgabebox ist ein Weg ohne Anmeldung (Kanal share). Vertrauliche Aufträge fehlen in der Liste,
sind per Adresse nicht erreichbar und nehmen keine Dateien an. Dieselbe Grenze setzt die
RESTRICTIVE-Policy ``abgabebox_classification`` in der Datenbank (Haupt-Backend, Migration 1180).
"""
from __future__ import annotations

from sqlalchemy.dialects import postgresql

from app import repository


class _Capture:
    def __init__(self):
        self.statements = []

    def execute(self, statement, *args, **kwargs):
        self.statements.append(str(statement.compile(dialect=postgresql.dialect())))
        return self

    def mappings(self):
        return self

    def first(self):
        return None

    def __iter__(self):
        return iter(())


def _sql(call) -> str:
    db = _Capture()
    call(db)
    return db.statements[0]


def test_shareable_level_is_internal():
    assert repository.SHAREABLE_LEVEL == 1


def test_every_assignment_query_of_a_link_filters_the_level():
    queries = (
        lambda db: repository.list_active_assignments(db, tenant_id=1, link_id=2),
        lambda db: repository.get_assignment_by_slug(db, tenant_id=1, link_id=2, public_slug="x"),
        lambda db: repository._assignment_reachable(db, assignment_id=3, link_id=2),
    )
    for query in queries:
        sql = _sql(query)
        assert "greatest(coalesce(submission_assignment.classification" in sql.lower(), sql


def test_every_event_query_of_a_link_filters_the_level():
    """K7: Termine (Elemente «pro Termin», Bezeichnungen von Listeneinträgen) nur bis «intern» -
    zusätzlich zur RESTRICTIVE-Policy event_classification_abgabebox (Migration 1220)."""
    queries = (
        lambda db: repository.list_events_by_tag(db, tenant_id=1, tag="lager"),
        lambda db: repository.list_events_by_tag(db, tenant_id=1, tag="lager", cycle_config_id=2, cycle_years={2026}),
        lambda db: repository.get_events(db, tenant_id=1, event_ids=[3]),
    )
    for query in queries:
        sql = _sql(query)
        assert "greatest(coalesce(event.classification" in sql.lower(), sql
