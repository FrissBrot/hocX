"""Statistik «Gruppen»: ein Termin zählt einmal, auch wenn der Mandant mehrere Zyklen führt
(jeder Termin hat je Zyklus eine Zeile in event_cycle)."""
from __future__ import annotations

from datetime import date

from app.services.event_service import EventService
from app.services.statistics_common import aggregate_group_rows, fetch_group_session_rows
from tests.factories import make_cycle_config, make_event, make_list_definition, make_list_entry, make_tenant


def _setup(db):
    tenant = make_tenant(db)
    list_def = make_list_definition(db, tenant.id, name="Gruppen", first_title="Name", second_title="Leitung", is_group_source=True)
    make_list_entry(db, list_def.id, first_value={"text_value": "Adler"}, second_value={"text_value": "x"})
    make_cycle_config(db, tenant.id, "Kalenderjahr", 12, 31)
    make_cycle_config(db, tenant.id, "Schuljahr", 7, 31)
    event = make_event(db, tenant.id, title="Adler 1", event_date=date(2026, 3, 1))
    event.tag = "Adler"
    event.participant_count = 6
    db.flush()
    EventService()._apply_default_cycle_assignments(db, event.id, event.event_date, tenant_id=tenant.id)
    db.flush()
    return tenant


def test_termin_zaehlt_mit_zwei_zyklen_einmal(db):
    tenant = _setup(db)
    merged = aggregate_group_rows(fetch_group_session_rows(db, tenant.id))
    assert [(g["name"], g["sessions"], g["sessions_with_p"], g["avg"]) for g in merged] == [("Adler", 1, 1, 6.0)]


def test_ein_zyklus_filter_bleibt_moeglich(db):
    tenant = _setup(db)
    rows = fetch_group_session_rows(db, tenant.id, per_cycle=True)
    assert len(rows) == 2
    first = rows[0]
    merged = aggregate_group_rows(rows, f"{first.cycle_config_id}:{first.cycle_year}")
    assert [(g["name"], g["sessions"]) for g in merged] == [("Adler", 1)]
