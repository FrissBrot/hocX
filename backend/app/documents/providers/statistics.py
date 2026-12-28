"""Statistik: Kennzahlen, Diagramme (Datenreihen, gezeichnet in Typst), Statistiktabellen.

Alle Werte kommen aus statistics_common.py - derselben Quelle wie ``/statistics/overview`` -,
damit PDF und Dashboard nicht auseinanderlaufen. Finanz- und Bussendaten setzen das Feature
«Finanzen» voraus."""
from __future__ import annotations

from datetime import date

from sqlalchemy import func, or_, select

from app.documents.catalog import FD_CHART_TYPES, BlockSpec, ChartParams, KpiTilesParams, StatTableParams
from app.documents.context import BuildContext, format_amount, format_number, format_percent
from app.documents.model import ChartBlock, ChartSeries, KpiTile, KpiTilesBlock, StatTableBlock, TableData, TableGroup, TableRow
from app.documents.providers.common import amount_cell, col, sort_key, spec_fields, text_cell
from app.documents.providers.people import resolve_period
from app.models import Event, Participant, Protocol
from app.services import statistics_common as stats
from app.services.event_categories import HOLIDAY_CATEGORY_ID

FINANCE_CHARTS = {"finance_by_month", "fines_by_participant", "fines_by_type"} | set(FD_CHART_TYPES)
FINANCE_TABLES = {"fines_by_participant", "finance_by_month"}
FINANCE_TILES = {"finesTotal"}
FINE_KPIS = FINANCE_TILES  # Bussen-Kennzahlen (catalog.FINE_KPIS)


def _month_label(value: str) -> str:
    """"2026-03" → "03/26" (sprachneutral)."""
    try:
        year, month = value.split("-")
        return f"{month}/{year[2:]}"
    except ValueError:
        return value


def _todo_scope(ctx: BuildContext):
    """Pendenzen-Zahlen wie /statistics/overview und die Pendenzenliste (todo_read_scope, 1.14);
    fehlen dadurch Pendenzen, steht der Hinweis «todos» (providers.todos.list_tenant_todo_rows)."""
    from app.documents.providers.todos import todo_scope_for

    scope = todo_scope_for(ctx)
    if not scope.sees_everything and ctx.memo(("statistics", "todos_hidden"), lambda: _todos_hidden(ctx, scope)):
        ctx.restriction_note("todos")
    if ctx.memo(("statistics", "todos_standalone"), lambda: _has_standalone_todos(ctx)):
        # Zahlen können Pendenzen ohne Protokoll enthalten (auch nur die eigenen des Exportierenden,
        # die andere nicht sehen): fremde Exporte nur mit «Alle Pendenzen sehen»
        ctx.used_access.add("todos")
        ctx.tenant_wide_access = True
    return scope


def _has_standalone_todos(ctx: BuildContext) -> bool:
    from app.models import ProtocolTodo

    return ctx.db.scalar(select(ProtocolTodo.id).where(
        ProtocolTodo.tenant_id == ctx.tenant_id, ProtocolTodo.protocol_element_block_id.is_(None),
    ).limit(1)) is not None


def _todos_hidden(ctx: BuildContext, scope) -> bool:
    from app.models import ProtocolTodo

    visible = ctx.db.scalar(select(func.count()).select_from(ProtocolTodo).where(ProtocolTodo.tenant_id == ctx.tenant_id, scope.clause()))
    total = ctx.db.scalar(select(func.count()).select_from(ProtocolTodo).where(ProtocolTodo.tenant_id == ctx.tenant_id))
    return (visible or 0) < (total or 0)


def _protocol_scope(ctx: BuildContext):
    """Welche Protokolle Protokollzahl, Anwesenheit, Bussen und Pendenzen zählen - wie
    /statistics/overview (1.12.2, B-2/B-3/B-5; ersetzt den Vorlagen-Filter aus Audit 07, C9):
    ohne «Entwürfe ansehen» nur abgeschlossene, eingeschränkte Leser nur die zugeordneten.
    Fehlen dadurch Protokolle, steht ein Platzhalter am Block."""
    # Zahlen über mehrere Protokolle (auch Entwürfe bzw. nicht zugeordnete): fertige PDFs nur für
    # Personen, die alle Protokolle lesen (Security-Review 10.12.2026 HIGH-1)
    ctx.note_used("drafts")
    if ctx.user is None:
        return None
    from app.services.access_service import AccessService

    scope = ctx.memo(("statistics", "protocol_scope"), lambda: AccessService().protocol_read_scope(ctx.db, ctx.user))
    if scope is not None:
        hidden = ctx.memo(("statistics", "protocols_hidden"), lambda: ctx.db.scalar(
            select(Protocol.id).where(
                Protocol.tenant_id == ctx.tenant_id, Protocol.status.in_(["durchgeführt", "abgeschlossen"]),
                ~scope.readable(Protocol.id),
            ).limit(1)
        ) is not None)
        if hidden:
            ctx.restriction_note("statisticsScope" if scope.mode == "assigned" else "statisticsFinal")
    return scope


def _attendance(ctx: BuildContext, bounds):
    return stats.aggregate_attendance(stats.fetch_attendance_blocks(ctx.db, ctx.tenant_id, bounds, protocol_scope=_protocol_scope(ctx)))


def _visible_people(ctx: BuildContext, people):
    """Ranglisten je Person: Leser sehen nur sich selbst (PRIV-001), wie /statistics/overview."""
    own_key = stats.own_person_key(ctx.db, ctx.user)
    people = list(people)
    if people:
        ctx.note_used("people_all")  # Angaben je Person (PRIV-001)
    if own_key is None:
        return people
    visible = [person for person in people if person.key == own_key]
    if len(visible) < len(people):
        ctx.restriction_note("peopleHidden", count=len(people) - len(visible))
    return visible


def _visible_fine_rows(ctx: BuildContext, rows):
    own_key = stats.own_person_key(ctx.db, ctx.user)
    rows = list(rows)
    if rows:
        ctx.note_used("fines_all")  # Bussen je Person
    if own_key is None:
        return rows
    visible = [row for row in rows if row.participant_key == own_key]
    if len(visible) < len(rows):
        ctx.restriction_note("peopleHidden", count=len(rows) - len(visible))
    return visible


def provide_chart(ctx: BuildContext, spec: BlockSpec, params: ChartParams):
    if params.chart_type in FINANCE_CHARTS:
        ctx.require("finance")
    bounds = resolve_period(ctx, params)
    kind = "bar"
    horizontal = False
    categories: list[str] = []
    category_keys: list[str | None] = []
    category_tones: list[str] = []
    series: list[ChartSeries] = []
    value_format = "number"
    chart = params.chart_type

    if chart == "attendance_over_time":
        monthly, _ = _attendance(ctx, bounds)
        months = sorted(monthly)
        categories = [_month_label(month) for month in months]
        kind = "stacked_bar"
        series = [
            ChartSeries(label_key=f"chart.{status}", values=[getattr(monthly[month], status) for month in months], tone=tone)
            for status, tone in (("present", "success"), ("late", "info"), ("excused", "warning"), ("absent", "danger"))
        ]
    elif chart == "attendance_by_participant":
        _, people = _attendance(ctx, bounds)
        people = _visible_people(ctx, people)
        top = sorted(people, key=lambda person: person.counts.total, reverse=True)[:15]
        categories = [person.name for person in top]
        kind, horizontal = "stacked_bar", True
        series = [
            ChartSeries(label_key=f"chart.{status}", values=[getattr(person.counts, status) for person in top], tone=tone)
            for status, tone in (("present", "success"), ("late", "info"), ("excused", "warning"), ("absent", "danger"))
        ]
    elif chart == "finance_by_month":
        rows = stats.fetch_finance_by_month(ctx.db, ctx.tenant_id, bounds)
        categories = [_month_label(row.month) for row in rows]
        value_format = "amount"
        series = [
            ChartSeries(label_key="chart.income", values=[float(row.income or 0) for row in rows], tone="success"),
            ChartSeries(label_key="chart.expenses", values=[float(row.expenses or 0) for row in rows], tone="danger"),
        ]
    elif chart == "fines_by_participant":
        # Beträge verschiedener Währungen nicht addieren (MAIN-BE-019 aus main): Hauptwährung.
        rows = _main_currency_rows(_visible_fine_rows(ctx, stats.fetch_fines_by_participant(ctx.db, ctx.tenant_id, bounds, protocol_scope=_protocol_scope(ctx))))
        rows = sorted(rows, key=lambda row: float(row.amount or 0), reverse=True)[:10]
        categories = [row.name for row in rows]
        horizontal = True
        value_format = "amount"
        series = [ChartSeries(label_key="chart.amount", values=[float(row.amount or 0) for row in rows], tone="primary")]
    elif chart == "fines_by_type":
        # Anzahl je Typ über alle Währungen (die Abfrage liefert je Typ und Währung eine Zeile).
        counts: dict[str, int] = {}
        for row in stats.fetch_fines_by_type(ctx.db, ctx.tenant_id, bounds, protocol_scope=_protocol_scope(ctx)):
            counts[row.fine_type] = counts.get(row.fine_type, 0) + int(row.count)
        kind = "donut"
        categories = list(counts)
        category_keys = [f"fineType.{fine_type}" if fine_type in ("late", "absent") else None for fine_type in counts]
        category_tones = ["warning" if fine_type == "late" else "danger" for fine_type in counts]
        series = [ChartSeries(label_key="chart.count", values=list(counts.values()))]
    elif chart == "todos":
        open_count, done_count = stats.aggregate_todo_counts(stats.fetch_todo_rows(ctx.db, ctx.tenant_id, bounds, todo_scope=_todo_scope(ctx)))
        kind = "donut"
        categories = ["done", "open"]
        category_keys = ["chart.done", "chart.open"]
        category_tones = ["success", "neutral"]
        series = [ChartSeries(label_key="chart.count", values=[done_count, open_count])]
    elif chart in ("groups_sessions", "groups_avg"):
        groups = stats.aggregate_group_rows(
            stats.fetch_group_session_rows(ctx.db, ctx.tenant_id, bounds, protocol_scope=_protocol_scope(ctx),
                                           per_cycle=bool(params.cycle_key and params.cycle_key != "all")),
            params.cycle_key,
        )
        categories = [group["name"] for group in groups]
        horizontal = True
        if chart == "groups_sessions":
            series = [
                ChartSeries(label_key="chart.sessions", values=[group["sessions"] for group in groups], tone="secondary"),
                ChartSeries(label_key="chart.sessionsWithParticipants", values=[group["sessions_with_p"] for group in groups], tone="primary"),
            ]
        else:
            value_format = "decimal"
            series = [ChartSeries(label_key="chart.avgParticipants", values=[group["avg"] for group in groups], tone="secondary")]
    elif chart in FD_CHART_TYPES:
        # Finanz-Diagramme (FD, 1.18): buch-fähig über services/finance_charts; Werte beim Abschluss
        # eingefroren (Bezug ctx.today). Beträge in Rappen -> Einheiten (/100) für value_format "amount".
        kind, horizontal, value_format, categories, category_keys, series = _finance_chart(ctx, params)

    return [
        ChartBlock(
            **spec_fields(spec),
            kind=kind,
            horizontal=horizontal,
            categories=categories,
            category_keys=category_keys,
            category_tones=category_tones,
            series=series,
            value_format=value_format,
        )
    ]


def _rp(rappen: int | None) -> float:
    """Rappen -> Währungseinheiten (float) für value_format «amount»."""
    return (rappen or 0) / 100


def _finance_chart(ctx: BuildContext, params: ChartParams):
    """Finanz-Diagramm (FD) für den PDF-Baustein aus der einen Datenquelle (services/finance_charts).
    Buch = ``params.book`` (sonst Standard-Buch) bzw. konsolidiert; Bezug ``ctx.today`` (eingefroren
    beim Abschluss). Rückgabe: ``(kind, horizontal, value_format, categories, series)``."""
    from app.services import finance_book_service, finance_charts
    from sqlalchemy import select as _select
    from app.models.entities import Tenant as _Tenant

    all_books = finance_book_service.list_books(ctx.db, ctx.tenant_id)
    currency = ctx.db.scalar(_select(_Tenant.finance_currency).where(_Tenant.id == ctx.tenant_id)) or "CHF"
    consolidated = bool(getattr(params, "consolidated", False))
    if consolidated:
        target = [b for b in all_books if b.method == "double" and b.currency == currency]
    else:
        book = finance_book_service.resolve_book(ctx.db, ctx.tenant_id, params.book) if params.book else finance_book_service.get_default(ctx.db, ctx.tenant_id)
        target = [book] if book is not None else []
        if book is not None:
            currency = book.currency
    data = finance_charts.compute(
        ctx.db, ctx.tenant_id, books=target, consolidated=consolidated, all_books=all_books, currency=currency, today=ctx.today
    )
    chart = params.chart_type

    if chart == "finance_group_year":
        points = list(data.group_year.income) + list(data.group_year.expense)
        categories = [p.name for p in points]
        series = [
            ChartSeries(label_key="chart.current", values=[_rp(p.current_rappen) for p in points], tone="primary"),
            ChartSeries(label_key="chart.prior", values=[_rp(p.prior_rappen) for p in points], tone="secondary"),
        ]
        return "bar", True, "amount", categories, [], series

    if chart == "finance_month_trend":
        categories = [_month_label(p.month) for p in data.month_trend]
        series = [
            ChartSeries(label_key="chart.current", values=[_rp(p.current_net_rappen) for p in data.month_trend], tone="primary"),
            ChartSeries(label_key="chart.prior", values=[_rp(p.prior_net_rappen) for p in data.month_trend], tone="secondary"),
        ]
        return "line", False, "amount", categories, [], series

    if chart == "finance_projection":
        proj = data.projection
        if proj is None:
            return "bar", False, "amount", [], [], []
        categories = ["income", "expenses", "result"]
        to_date = [_rp(proj.income_to_date_rappen), _rp(proj.expense_to_date_rappen), _rp(proj.result_to_date_rappen)]
        projected = [_rp(proj.income_projected_rappen), _rp(proj.expense_projected_rappen), _rp(proj.result_projected_rappen)]
        series = [
            ChartSeries(label_key="chart.toDate", values=to_date, tone="secondary"),
            ChartSeries(label_key="chart.projected", values=projected, tone="primary"),
        ]
        # category_keys werden von provide_chart nicht gesetzt; der Baustein nutzt die Kategorie-Labels.
        return "bar", False, "amount", ["income", "expenses", "result"], ["chart.income", "chart.expenses", "chart.result"], series

    if chart == "finance_open_items":
        categories = [_month_label(p.month) for p in data.open_items]
        series = [
            ChartSeries(label_key="chart.overdue", values=[_rp(p.overdue_rappen) for p in data.open_items], tone="danger"),
            ChartSeries(label_key="chart.open", values=[_rp(p.open_rappen) for p in data.open_items], tone="warning"),
        ]
        return "stacked_bar", False, "amount", categories, [], series

    # finance_account_balance
    categories = [(f"{p.book_name}: {p.account_name}" if p.book_name else p.account_name) for p in data.account_balances]
    series = [ChartSeries(label_key="chart.balance", values=[_rp(p.balance_rappen) for p in data.account_balances], tone="primary")]
    return "bar", True, "amount", categories, [], series


def _protocol_count(ctx: BuildContext, bounds) -> int:
    # Nur lesbare Sitzungen, wie Anwesenheit und Bussen im selben Block (B-3)
    return stats.count_protocols(ctx.db, ctx.tenant_id, bounds, protocol_scope=_protocol_scope(ctx))


def _event_count(ctx: BuildContext, bounds) -> int:
    # Info-Termine «Ferien & Feiertage» zählen nicht in die Statistik (services/event_categories.py)
    statement = select(func.count(Event.id)).where(
        Event.tenant_id == ctx.tenant_id, Event.is_session_marker.is_(False), Event.is_cancelled.is_(False),
        Event.event_category_id != HOLIDAY_CATEGORY_ID,
    )
    if bounds is not None:
        statement = statement.where(Event.event_date >= bounds[0], Event.event_date <= bounds[1])
    return int(ctx.db.scalar(statement) or 0)


def provide_kpis(ctx: BuildContext, spec: BlockSpec, params: KpiTilesParams):
    # Bussen ausgeschaltet (core/fines_switch.py): Bussen-Kennzahl weglassen; bleibt keine übrig,
    # entfällt der ganze Block (kein leerer Kasten)
    keys = [key for key in params.tiles if key not in FINE_KPIS or ctx.fines_on()]
    if not keys:
        return []
    bounds = resolve_period(ctx, params)
    tiles: list[KpiTile] = []
    todo_counts: tuple[int, int] | None = None
    for key in keys:
        if key in FINANCE_TILES:
            ctx.require("finance")
        if key == "sessions":
            tiles.append(KpiTile(label_key="kpi.sessions", value=format_number(_protocol_count(ctx, bounds))))
        elif key == "attendanceRate":
            monthly, _ = _attendance(ctx, bounds)
            attended = sum(counts.present + counts.late for counts in monthly.values())
            total = sum(counts.total for counts in monthly.values())
            tiles.append(KpiTile(label_key="kpi.attendanceRate", value=format_percent(attended, total), tone="success"))
        elif key in ("openTodos", "doneTodos"):
            if todo_counts is None:
                todo_counts = stats.aggregate_todo_counts(stats.fetch_todo_rows(ctx.db, ctx.tenant_id, bounds, todo_scope=_todo_scope(ctx)))
            value = todo_counts[0] if key == "openTodos" else todo_counts[1]
            tiles.append(KpiTile(label_key=f"kpi.{key}", value=format_number(value), tone="warning" if key == "openTodos" else "success"))
        elif key == "events":
            tiles.append(KpiTile(label_key="kpi.events", value=format_number(_event_count(ctx, bounds))))
        elif key == "members":
            # Aktiv = nicht deaktiviert und nicht ausgetreten (wie members.active_count, has_left)
            count = ctx.db.scalar(select(func.count(Participant.id)).where(
                Participant.tenant_id == ctx.tenant_id, Participant.is_active.is_(True),
                or_(Participant.left_at.is_(None), Participant.left_at >= ctx.today),
            )) or 0
            tiles.append(KpiTile(label_key="kpi.members", value=format_number(count)))
        elif key == "finesTotal":
            totals: dict[str, float] = {}
            for row in stats.fetch_fines_by_participant(ctx.db, ctx.tenant_id, bounds, protocol_scope=_protocol_scope(ctx)):
                totals[row.currency or ""] = totals.get(row.currency or "", 0.0) + float(row.amount or 0)
            value = " · ".join(f"{format_amount(total)} {code}".strip() for code, total in totals.items()) or format_amount(0)
            tiles.append(KpiTile(label_key="kpi.finesTotal", value=value))
    return [KpiTilesBlock(**spec_fields(spec), tiles=tiles)]


def provide_table(ctx: BuildContext, spec: BlockSpec, params: StatTableParams):
    if params.table in FINANCE_TABLES:
        ctx.require("finance")
    bounds = resolve_period(ctx, params)
    rows: list[TableRow] = []
    if params.table == "attendance_by_participant":
        _, people = _attendance(ctx, bounds)
        people = _visible_people(ctx, people)
        columns = [col("name", "col.name", width="fill")] + [col(status, f"attendanceStatus.{status}", align="right") for status in ("present", "late", "excused", "absent")] + [col("rate", "col.rate", align="right")]
        for person in sorted(people, key=lambda item: sort_key(item.name)):
            counts = person.counts
            rows.append(TableRow(cells=[text_cell(person.name), *(amount_cell(str(getattr(counts, status))) for status in ("present", "late", "excused", "absent")), amount_cell(format_percent(counts.present + counts.late, counts.total))]))
    elif params.table == "fines_by_participant":
        columns = [col("name", "col.person", width="fill"), col("count", "col.count", align="right"), col("amount", "col.amount", align="right")]
        for row in sorted(_visible_fine_rows(ctx, stats.fetch_fines_by_participant(ctx.db, ctx.tenant_id, bounds, protocol_scope=_protocol_scope(ctx))), key=lambda item: float(item.amount or 0), reverse=True):
            rows.append(TableRow(cells=[text_cell(row.name), amount_cell(str(int(row.count))), amount_cell(f"{format_amount(row.amount)} {row.currency or ''}".strip())]))
    elif params.table == "groups":
        columns = [col("group", "col.group", width="fill"), col("sessions", "col.sessions", align="right"), col("with", "col.sessionsWithParticipants", align="right"), col("avg", "col.avgParticipants", align="right")]
        for group in stats.aggregate_group_rows(stats.fetch_group_session_rows(ctx.db, ctx.tenant_id, bounds, protocol_scope=_protocol_scope(ctx))):
            rows.append(TableRow(cells=[text_cell(group["name"]), amount_cell(str(group["sessions"])), amount_cell(str(group["sessions_with_p"])), amount_cell(format_number(group["avg"], 1))]))
    else:
        columns = [col("month", "col.month"), col("income", "col.income", align="right"), col("expenses", "col.expenses", align="right"), col("balance", "col.balance", align="right", width="fill")]
        for row in stats.fetch_finance_by_month(ctx.db, ctx.tenant_id, bounds):
            income, expenses = float(row.income or 0), float(row.expenses or 0)
            rows.append(TableRow(cells=[text_cell(_month_label(row.month)), amount_cell(format_amount(income)), amount_cell(format_amount(expenses)), amount_cell(format_amount(income - expenses, sign=True))]))
    table = TableData(columns=columns, groups=[TableGroup(rows=rows)] if rows else [])
    return [StatTableBlock(**spec_fields(spec), table=table)]


def default_period(today: date) -> tuple[date, date]:
    return date(today.year, 1, 1), date(today.year, 12, 31)


def _main_currency_rows(rows):
    """Zeilen der Währung mit den meisten Bussen (Diagramme zeigen nur eine Währung)."""
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.currency or ""] = counts.get(row.currency or "", 0) + int(row.count)
    if not counts:
        return []
    main = max(counts, key=lambda code: (counts[code], code))
    return [row for row in rows if (row.currency or "") == main]

