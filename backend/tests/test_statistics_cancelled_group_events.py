"""Statistik «Gruppen»: abgesagte Termine sind keine durchgeführten Sitzungen."""
from __future__ import annotations

from datetime import date

from app.services.statistics_common import fetch_group_session_rows
from tests.factories import make_event, make_list_definition, make_list_entry, make_tenant


def test_abgesagter_gruppentermin_zaehlt_nicht_als_sitzung(db):
    tenant = make_tenant(db)
    list_def = make_list_definition(db, tenant.id, name="Gruppen", first_title="Name", second_title="Leitung", is_group_source=True)
    make_list_entry(db, list_def.id, first_value={"text_value": "Adler"}, second_value={"text_value": "x"})

    held = make_event(db, tenant.id, title="Adler 1", event_date=date(2026, 3, 1))
    held.tag = "Adler"
    held.participant_count = 6
    cancelled = make_event(db, tenant.id, title="Adler 2 (abgesagt)", event_date=date(2026, 3, 8), is_cancelled=True)
    cancelled.tag = "Adler"
    db.flush()

    rows = [r for r in fetch_group_session_rows(db, tenant.id) if r.group_name == "Adler"]
    assert sum(int(r.session_count) for r in rows) == 1
