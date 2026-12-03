"""Ausgetretene Personen im Document Studio: Kachel «Mitglieder» und Spalte «Status»
(Bug-Bounty 2026-12-03, dokumente/logik).

Seit dem Fix vom 23.11. (Mitgliederliste, Präsenzliste, Platzhalter members.active_count) gilt:
aktiv = nicht deaktiviert und nicht ausgetreten (Austrittsdatum vor dem Stichtag, wie
Participant.has_left). Zwei Stellen rechneten weiter nur mit is_active: die Kachel «Mitglieder»
(zählte Ausgetretene mit, anders als members.active_count im selben Dokument) und die Spalte
«Status» der Mitgliederliste «alle Personen» (Ausgetretene als «Aktiv», nicht ausgegraut)."""
from __future__ import annotations

from datetime import date, timedelta

from app.documents.bindings import BindingEnvironment, BindingResolver
from app.documents.catalog import BlockSpec, KpiTilesParams, MemberListParams
from app.documents.context import BuildContext
from app.documents.providers import people as people_provider
from app.documents.providers import statistics as statistics_provider
from tests.factories import make_participant, make_tenant

TODAY = date(2026, 12, 3)


def _tenant(db):
    tenant = make_tenant(db)
    make_participant(db, tenant.id, "Anna Aktiv")
    make_participant(db, tenant.id, "Dora Deaktiviert").is_active = False
    make_participant(db, tenant.id, "Gabi Gegangen").left_at = TODAY - timedelta(days=1)
    # Am Austrittstag selbst noch Mitglied
    make_participant(db, tenant.id, "Hugo Heute").left_at = TODAY
    db.flush()
    return tenant


def _ctx(db, tenant) -> BuildContext:
    return BuildContext(db=db, tenant_id=tenant.id, language="de", today=TODAY)


def test_kpi_tile_members_does_not_count_people_who_left(db):
    tenant = _tenant(db)
    ctx = _ctx(db, tenant)

    block = statistics_provider.provide_kpis(ctx, BlockSpec(type="kpi_tiles"), KpiTilesParams(tiles=["members"]))[0]

    assert block.tiles[0].value == "2"
    # Dieselbe Zahl wie der Platzhalter im selben Dokument
    assert BindingResolver(ctx, BindingEnvironment(), strings={}).resolve("members.active_count") == 2


def test_member_list_of_all_people_marks_people_who_left_as_inactive(db):
    tenant = _tenant(db)

    block = people_provider.provide_member_list(
        _ctx(db, tenant), BlockSpec(type="member_list"), MemberListParams(active_only=False, columns=["left_at", "status"]),
    )[0]

    rows = {row.cells[0].v: row for group in block.table.groups for row in group.rows}
    status = {name: row.cells[2].note_key for name, row in rows.items()}
    assert status == {
        "Anna Aktiv": "memberStatus.active",
        "Dora Deaktiviert": "memberStatus.inactive",
        "Gabi Gegangen": "memberStatus.inactive",
        "Hugo Heute": "memberStatus.active",
    }
    assert {name for name, row in rows.items() if row.muted} == {"Dora Deaktiviert", "Gabi Gegangen"}
