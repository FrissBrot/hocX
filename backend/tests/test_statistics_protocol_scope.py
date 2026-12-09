"""Berechtigungs-Konsistenz 1.12.2 (B-2/B-3): Statistik zählt nur Protokolle, die der Aufrufer
auch öffnen darf.

- R1 (nur meetings.read): Protokollzahl, Anwesenheit, Jahre und Bussen-Summen nur aus
  abgeschlossenen Protokollen - ein «durchgeführtes» ist für R1 ein Entwurf (404).
- R2 (mit meetings.read_drafts): unverändert alles.
- Eingeschränkte Leser: nur die zugeordneten Protokolle (user_protocol_access), nicht mehr alle
  Protokolle der zugeordneten Vorlagen.
- Pendenzen (B-5, wie GET /todos): aus Protokollen nur aus lesbaren, Pendenzen ohne Protokoll
  zählen weiter (eingeschränkte Leser wie bisher nur die ihrer Protokolle).
- Fremde Mandanten zählen nie; der Diagramm-Cache trennt die Sichten.
Dieselben Regeln gelten für Kennzahlen und Diagramme der Dokument-Engine."""
from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from app.api.routes.statistics import get_statistics_overview
from app.core.permissions import P
from app.documents.catalog import BlockSpec, ChartParams, KpiTilesParams
from app.documents.context import BuildContext
from app.documents.providers.statistics import provide_chart, provide_kpis
from app.models.entities import UserProtocolAccess, UserTemplateAccess
from app.services.todo_fine_service import today as today_local
from tests.factories import (
    make_app_user,
    make_current_user,
    make_finance_account,
    make_fine,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)

R1 = frozenset({P.MEETINGS_READ})
R2 = frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS})


def _session(db, tenant_id, template_id, number, when, status, account_id, people):
    """Protokoll mit Anwesenheitsblock (alle «absent») und je Person einer Busse von 5.00."""
    protocol = make_protocol(db, tenant_id, template_id, protocol_number=number, protocol_date=when, status=status)
    element = make_protocol_element(db, protocol.id)
    make_protocol_element_block(
        db, element.id, element_type_code="attendance",
        configuration_snapshot_json={"attendance_entries": [
            {"participant_id": person.id, "participant_name": person.display_name, "status": "absent"} for person in people
        ]},
    )
    for person in people:
        fine = make_fine(db, protocol_id=protocol.id, account_id=account_id, amount=Decimal("5.00"), participant_name_snapshot=person.display_name, fine_type="absent")
        fine.participant_id = person.id
    db.flush()
    return protocol


def _setup(db):
    """Laufendes Jahr: F-1 abgeschlossen (2 Personen), D-1 durchgeführt (3 Personen), V-1 vorbereitet.
    Vorjahr: nur D-0 durchgeführt (1 Person). Alles in derselben Vorlage."""
    year = today_local().year
    tenant = make_tenant(db, f"Statistik Scope {uuid.uuid4().hex[:6]}")
    template = make_template(db, tenant.id, "Vorstand")
    lea = make_app_user(db, email=f"lea-{tenant.id}@example.com", first_name="Lea", last_name="Leser", tenant_id=tenant.id)
    otto = make_app_user(db, email=f"otto-{tenant.id}@example.com", first_name="Otto", last_name="Andere", tenant_id=tenant.id)
    rita = make_app_user(db, email=f"rita-{tenant.id}@example.com", first_name="Rita", last_name="Dritte", tenant_id=tenant.id)
    account = make_finance_account(db, tenant.id)
    final = _session(db, tenant.id, template.id, "F-1", date(year, 1, 10), "abgeschlossen", account.id, [lea, otto])
    draft = _session(db, tenant.id, template.id, "D-1", date(year, 1, 20), "durchgeführt", account.id, [lea, otto, rita])
    make_protocol(db, tenant.id, template.id, protocol_number="V-1", protocol_date=date(year, 1, 30), status="vorbereitet")
    _session(db, tenant.id, template.id, "D-0", date(year - 1, 1, 20), "durchgeführt", account.id, [lea])
    return tenant, template, lea, final, draft, year


def _restricted(db, tenant_id, template_id, protocol_ids, user_id):
    db.add(UserTemplateAccess(user_id=user_id, tenant_id=tenant_id, template_id=template_id))
    for protocol_id in protocol_ids:
        db.add(UserProtocolAccess(user_id=user_id, tenant_id=tenant_id, protocol_id=protocol_id))
    db.flush()
    return make_current_user(tenant_id, user_id=user_id, permissions=R1)


def _fine_count(overview):
    return sum(row.count for row in overview.fines_by_type)


def _attendance_total(overview):
    return sum(month.total for month in overview.attendance_over_time)


def test_reader_without_drafts_counts_only_final_protocols(db):
    tenant, _, lea, _, _, year = _setup(db)

    overview = get_statistics_overview(year=year, db=db, user=make_current_user(tenant.id, user_id=lea.id, permissions=R1))

    assert overview.protocols_total == 1
    assert _attendance_total(overview) == 2
    # B-2: anonyme Summen bleiben sichtbar, aber nur aus dem abgeschlossenen Protokoll
    assert _fine_count(overview) == 2 and sum(row.amount for row in overview.fines_by_type) == 10.0
    # Persönliche Sicht (ohne reports.personal): eigene Zeile, ebenfalls nur aus F-1
    assert [(row.name, row.total) for row in overview.attendance_by_participant] == [("Lea Leser", 1)]
    assert [(row.count, row.amount) for row in overview.fines_by_participant] == [(1, 5.0)]
    assert sum(row.open_count for row in overview.fines_status) == 1
    # Das Vorjahr hat nur ein durchgeführtes Protokoll: kein Eintrag in der Jahresauswahl
    assert year - 1 not in overview.available_years


def test_reader_with_drafts_sees_everything_as_before(db):
    tenant, _, lea, _, _, year = _setup(db)
    user = make_current_user(tenant.id, user_id=lea.id, permissions=R2 | {P.REPORTS_PERSONAL})

    overview = get_statistics_overview(year=year, db=db, user=user)

    assert overview.protocols_total == 2  # F-1 und D-1, das vorbereitete zählt nie
    assert _attendance_total(overview) == 5
    assert _fine_count(overview) == 5
    assert len(overview.attendance_by_participant) == 3
    assert year - 1 in overview.available_years


def test_comparison_follows_the_same_scope(db):
    tenant, _, lea, _, _, year = _setup(db)

    r1 = get_statistics_overview(year=year, compare=True, db=db, user=make_current_user(tenant.id, user_id=lea.id, permissions=R1))
    r2 = get_statistics_overview(year=year, compare=True, db=db, user=make_current_user(tenant.id, user_id=lea.id, permissions=R2))

    assert r1.comparison.protocols_total == 0 and r1.comparison.attendance_over_time == [] and r1.comparison.fines_by_type == []
    assert r1.comparison.own_fines == []
    assert r2.comparison.protocols_total == 1 and sum(row.count for row in r2.comparison.fines_by_type) == 1


def test_restricted_reader_counts_assigned_protocols_not_whole_templates(db):
    tenant, template, lea, final, draft, year = _setup(db)
    # Nur D-1 zugeordnet: F-1 derselben Vorlage zählt nicht mehr (vorher Vorlagen-Filter)
    reader = _restricted(db, tenant.id, template.id, [draft.id], lea.id)

    overview = get_statistics_overview(year=year, db=db, user=reader)

    assert overview.protocols_total == 1
    assert _attendance_total(overview) == 3
    assert _fine_count(overview) == 3
    assert [(row.name, row.total) for row in overview.attendance_by_participant] == [("Lea Leser", 1)]

    nothing = _restricted(db, tenant.id, template.id, [], make_app_user(db, email=f"leer-{tenant.id}@example.com", tenant_id=tenant.id).id)
    empty = get_statistics_overview(year=year, db=db, user=nothing)
    assert empty.protocols_total == 0 and _attendance_total(empty) == 0 and _fine_count(empty) == 0


def test_other_tenants_never_count(db):
    tenant, _, lea, _, _, year = _setup(db)
    foreign, _, _, foreign_final, _, _ = _setup(db)

    r2 = get_statistics_overview(year=year, db=db, user=make_current_user(tenant.id, user_id=lea.id, permissions=R2))
    assert r2.protocols_total == 2 and _fine_count(r2) == 5

    # Eine fremde Protokoll-ID in der Zuordnung (darf es nicht geben) zählt trotzdem nicht:
    # die Abfragen bleiben auf den eigenen Mandanten beschränkt.
    template_id = foreign_final.template_id
    intruder = make_app_user(db, email=f"fremd-{tenant.id}@example.com", tenant_id=tenant.id)
    db.add(UserTemplateAccess(user_id=intruder.id, tenant_id=tenant.id, template_id=template_id))
    db.add(UserProtocolAccess(user_id=intruder.id, tenant_id=tenant.id, protocol_id=foreign_final.id))
    db.flush()
    leaked = get_statistics_overview(year=year, db=db, user=make_current_user(tenant.id, user_id=intruder.id, permissions=R1))
    assert leaked.protocols_total == 0 and _attendance_total(leaked) == 0 and _fine_count(leaked) == 0
    assert foreign.id != tenant.id


class _FakeRedis:
    def __init__(self):
        self.values: dict[str, str] = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, ex=None):
        self.values[key] = value


def test_cache_never_shares_results_between_protocol_scopes(db, monkeypatch):
    import app.api.routes.statistics as statistics_route

    fake = _FakeRedis()
    monkeypatch.setattr(statistics_route, "get_redis_sync", lambda: fake)
    tenant, template, lea, final, draft, year = _setup(db)
    # Gleiche Personen-Sicht (alle Personen dank reports.personal), nur die Protokoll-Sicht unterscheidet sich
    r2 = make_current_user(tenant.id, user_id=lea.id, permissions=R2 | {P.REPORTS_PERSONAL})
    r1 = make_current_user(tenant.id, user_id=lea.id, permissions=R1 | {P.REPORTS_PERSONAL})

    assert get_statistics_overview(cached=True, year=year, db=db, user=r2).protocols_total == 2
    assert get_statistics_overview(cached=True, year=year, db=db, user=r1).protocols_total == 1
    assert len(fake.values) == 2

    # Eingeschränkte Leser: eigener Eintrag, der sich mit der Zuordnung ändert
    restricted = _restricted(db, tenant.id, template.id, [draft.id], make_app_user(db, email=f"r-{tenant.id}@example.com", tenant_id=tenant.id).id)
    assert get_statistics_overview(cached=True, year=year, db=db, user=restricted).protocols_total == 1
    db.add(UserProtocolAccess(user_id=restricted.user_id, tenant_id=tenant.id, protocol_id=final.id))
    db.flush()
    assert get_statistics_overview(cached=True, year=year, db=db, user=restricted).protocols_total == 2
    assert len(fake.values) == 4


def test_document_kpis_and_charts_follow_the_same_scope(db):
    tenant, _, lea, _, _, year = _setup(db)
    period = {"date_from": date(year, 1, 1), "date_to": date(year, 12, 31)}
    r1_ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=make_current_user(tenant.id, user_id=lea.id, permissions=R1))
    r2_ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=make_current_user(tenant.id, user_id=lea.id, permissions=R2))

    [r1_tiles] = provide_kpis(r1_ctx, BlockSpec(type="kpi_tiles"), KpiTilesParams(tiles=["sessions"], **period))
    [r2_tiles] = provide_kpis(r2_ctx, BlockSpec(type="kpi_tiles"), KpiTilesParams(tiles=["sessions"], **period))
    assert r1_tiles.tiles[0].value == "1" and r2_tiles.tiles[0].value == "2"
    # Fehlende Entwürfe nie stillschweigend: Platzhalter nur bei R1
    assert r1_ctx.restrictions == ["statisticsFinal"] and r2_ctx.restrictions == []

    [chart] = provide_chart(r1_ctx, BlockSpec(type="chart"), ChartParams(chart_type="attendance_over_time", **period))
    assert sum(sum(series.values) for series in chart.series) == 2


def _todos(db, tenant_id, protocols):
    """Je eine überfällige Pendenz in jedem Protokoll und eine ohne Protokoll."""
    due = today_local() - timedelta(days=3)
    todos = []
    for protocol in protocols:
        block = make_protocol_element_block(db, make_protocol_element(db, protocol.id, sort_index=1).id, {})
        todos.append(make_protocol_todo(db, block.id, task=f"Pendenz {protocol.protocol_number}"))
    todos.append(make_protocol_todo(db, None, task="Pendenz ohne Protokoll", tenant_id=tenant_id))
    for todo in todos:
        todo.due_date = due
    db.flush()


def test_todo_figures_follow_the_protocol_scope(db):
    tenant, template, lea, final, draft, year = _setup(db)
    _todos(db, tenant.id, [final, draft])

    # Die freie Pendenz hat weder Verantwortliche noch Ersteller: zählt nur mit «Alle Pendenzen sehen» (1.14)
    r1 = get_statistics_overview(year=year, db=db, user=make_current_user(tenant.id, user_id=lea.id, permissions=R1 | {P.TODOS_READ_ALL}))
    r2 = get_statistics_overview(year=year, db=db, user=make_current_user(tenant.id, user_id=lea.id, permissions=R2 | {P.TODOS_READ_ALL}))
    r1_own = get_statistics_overview(year=year, db=db, user=make_current_user(tenant.id, user_id=lea.id, permissions=R1))
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=make_current_user(tenant.id, user_id=lea.id, permissions=R1 | {P.TODOS_READ_ALL}))
    [tiles] = provide_kpis(ctx, BlockSpec(type="kpi_tiles"), KpiTilesParams(tiles=["openTodos"], date_from=date(year, 1, 1), date_to=date(year, 12, 31)))
    own_ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=make_current_user(tenant.id, user_id=lea.id, permissions=R1))
    [own_tiles] = provide_kpis(own_ctx, BlockSpec(type="kpi_tiles"), KpiTilesParams(tiles=["openTodos"], date_from=date(year, 1, 1), date_to=date(year, 12, 31)))
    # Danach wird Lea zur eingeschränkten Leserin (Zuordnung zu D-1)
    restricted = get_statistics_overview(year=year, db=db, user=_restricted(db, tenant.id, template.id, [draft.id], lea.id))

    # R1: F-1 und die freie Pendenz, nicht die aus dem durchgeführten D-1
    assert (r1.todos.total, r1.todo_insights.overdue) == (2, 2)
    assert (r2.todos.total, r2.todo_insights.overdue) == (3, 3)
    # Ohne «Alle Pendenzen sehen»: die fremde freie Pendenz zählt nicht (keine Zahl verrät sie)
    assert (r1_own.todos.total, r1_own.todo_insights.overdue) == (1, 1)
    # Eingeschränkter Leser: nur aus dem zugeordneten D-1, freie Pendenzen anderer nicht
    assert (restricted.todos.total, restricted.todo_insights.overdue) == (1, 1)
    # PDF-Kennzahl wie die Übersicht (R1), ohne das Recht mit Hinweis auf fehlende Pendenzen
    assert tiles.tiles[0].value == "2"
    assert own_tiles.tiles[0].value == "1" and "todos" in own_ctx.restrictions

