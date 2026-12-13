"""Finanzen: Kontostände, Buchungen mit Zwischensummen, Bussen.

Setzt das Feature «Finanzen» und Leserecht voraus (Katalog: access="finance"). Konto-Referenzen
aus Parametern und ``configuration_snapshot_json`` sind benutzerkontrolliert und werden
mandantengebunden aufgelöst (Audit 2026-08-25)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from app.documents.catalog import BlockSpec, FinanceBalanceParams, FinanceTransactionsParams, FinesParams
from app.documents.context import BuildContext, format_amount, format_date
from app.documents.model import (
    BalanceLine,
    Cell,
    FinanceBalanceBlock,
    FinanceTransactionsBlock,
    FinesBlock,
    TableData,
    TableGroup,
    TableRow,
)
from app.documents.providers.common import amount_cell, col, sort_key, spec_fields, status_cell, text_cell
from app.models import AttendanceFine, FinanceAccount, FinanceTransaction, Protocol
from app.services.fine_name_masking import fine_names_by_transaction, hidden_fine_tasks, hides_fine_names, mask_name, mask_task


def account_transactions(ctx: BuildContext, account: FinanceAccount) -> list[FinanceTransaction]:
    """Alle Buchungen eines Kontos, einmal je Aufbau gelesen (Datum, dann ID). Kontostand,
    Anfangssaldo und Buchungsliste rechnen aus derselben Momentaufnahme - sonst passen sie bei einer
    gleichzeitigen Buchung nicht zusammen (F-284)."""
    return ctx.memo(("finance_transactions", account.id), lambda: list(ctx.db.scalars(
        select(FinanceTransaction).where(FinanceTransaction.account_id == account.id)
        .order_by(FinanceTransaction.transaction_date.asc(), FinanceTransaction.id.asc())
    )))


def balance_line(ctx: BuildContext, account: FinanceAccount, as_of: date | None) -> BalanceLine:
    # Decimal statt float: keine Rundungsabweichung bei vielen Buchungen
    balance = sum(
        (Decimal(str(tx.amount)) for tx in account_transactions(ctx, account) if as_of is None or tx.transaction_date <= as_of),
        Decimal(0),
    )
    return BalanceLine(name=account.name, amount=format_amount(balance), currency=account.currency_label or "", negative=balance < 0, as_of=format_date(as_of) if as_of else None)


def provide_balance(ctx: BuildContext, spec: BlockSpec, params: FinanceBalanceParams):
    if params.account_ids:
        accounts = [ctx.require_entity(FinanceAccount, ref) for ref in params.account_ids]
    else:
        accounts = list(ctx.db.scalars(select(FinanceAccount).where(FinanceAccount.tenant_id == ctx.tenant_id).order_by(FinanceAccount.name.asc())))
    return [FinanceBalanceBlock(**spec_fields(spec), balances=[balance_line(ctx, account, params.as_of) for account in accounts])]


def masked_fine_names(ctx: BuildContext, transactions: list[FinanceTransaction]) -> dict[int, str] | None:
    """Namen gebüsster Personen, die in diesem Dokument maskiert werden (ohne reports.personal)."""
    names = fine_names_by_transaction(ctx.db, [tx.id for tx in transactions])
    if names:
        # Namen gebüsster Personen im Dokument: fertige PDFs nur mit reports.personal (HIGH-1)
        ctx.note_used("fines_all")
    if not hides_fine_names(ctx.user):
        return None
    if names:
        # Ein Export mit maskierten Namen wäre unvollständig (1.14, «alles oder nichts»)
        ctx.note_missing("fines_all")
    return names


def masked_fine_tasks(ctx: BuildContext, transactions: list[FinanceTransaction]) -> dict[int, str] | None:
    """Aufgaben von Pendenzen-Bussen, deren Pendenz die exportierende Person nicht sieht (1.14)."""
    hidden = hidden_fine_tasks(ctx.db, ctx.user, [tx.id for tx in transactions]) or None
    if hidden:
        ctx.note_missing("todos")
    return hidden


def _description(tx: FinanceTransaction, fine_names: dict[int, str] | None, hidden_tasks: dict[int, str] | None) -> str:
    description = mask_name(tx.description, fine_names[tx.id]) if fine_names and tx.id in fine_names else tx.description
    return mask_task(description, hidden_tasks[tx.id]) if hidden_tasks and tx.id in hidden_tasks else description


def transactions_table(account: FinanceAccount, transactions: list[FinanceTransaction], *, subtotals: str = "none", strings: dict[str, str] | None = None, opening_balance: Decimal | float = Decimal(0), fine_names: dict[int, str] | None = None, hidden_tasks: dict[int, str] | None = None) -> TableData:
    """``fine_names``: Buchung → Name der gebüssten Person, deren Name im Text maskiert wird
    (fine_name_masking, Konten ohne reports.personal); None = Texte unverändert. ``hidden_tasks``:
    Buchung → Aufgabe einer Pendenzen-Busse, die im Text maskiert wird (masked_fine_tasks)."""
    currency = account.currency_label or ""
    columns = [
        col("date", "col.date"),
        col("description", "col.description", width="fill"),
        col("amount", "col.amount", align="right"),
        col("balance", "col.balance", align="right"),
    ]
    running = Decimal(str(opening_balance))
    groups: list[TableGroup] = []
    current_key: str | None = None
    group_sum = Decimal(0)

    def close_group() -> None:
        if groups and subtotals != "none":
            groups[-1].subtotal = [Cell(k="text", v="", note_key="label.subtotal"), text_cell(""), amount_cell(f"{format_amount(group_sum, sign=True)} {currency}"), amount_cell("")]

    for tx in transactions:
        amount = Decimal(tx.amount)
        running += amount
        if subtotals == "month":
            key = tx.transaction_date.strftime("%Y-%m")
        elif subtotals == "year":
            key = tx.transaction_date.strftime("%Y")
        else:
            key = ""
        if key != current_key:
            close_group()
            current_key = key
            group_sum = Decimal(0)
            label = None
            if subtotals == "month":
                label = f"{(strings or {}).get(f'month.{tx.transaction_date.month}', str(tx.transaction_date.month))} {tx.transaction_date.year}"
            elif subtotals == "year":
                label = str(tx.transaction_date.year)
            groups.append(TableGroup(label=label))
        group_sum += amount
        groups[-1].rows.append(
            TableRow(cells=[
                text_cell(format_date(tx.transaction_date)),
                text_cell(_description(tx, fine_names, hidden_tasks)),
                amount_cell(f"{format_amount(amount, sign=True)} {currency}", tone="danger" if amount < 0 else "default"),
                amount_cell(f"{format_amount(running)} {currency}"),
            ])
        )
    close_group()
    total = sum((Decimal(tx.amount) for tx in transactions), Decimal(0))
    totals = [Cell(k="text", v="", note_key="label.total"), text_cell(""), amount_cell(f"{format_amount(total, sign=True)} {currency}"), amount_cell(f"{format_amount(running)} {currency}")] if transactions else None
    return TableData(columns=columns, groups=groups, totals=totals)


def provide_transactions(ctx: BuildContext, spec: BlockSpec, params: FinanceTransactionsParams):
    from app.documents.strings import strings_for

    event_id = _event_filter(ctx, params)
    if params.account_id is None:
        accounts = list(ctx.db.scalars(select(FinanceAccount).where(FinanceAccount.tenant_id == ctx.tenant_id).order_by(FinanceAccount.name.asc())))
        if event_id is not None:
            # Abrechnung je Termin: nur Konten mit Buchungen dieses Termins
            accounts = [account for account in accounts if any(tx.event_id == event_id for tx in account_transactions(ctx, account))]
        if not accounts:
            # Ohne Konto: ein leerer Block (Leertext statt nichts, falls nicht ausgeblendet)
            return [FinanceTransactionsBlock(**spec_fields(spec), table=TableData(columns=[col("date", "col.date")]))]
        return [_transactions_block(ctx, spec, params, account) for account in accounts]
    return [_transactions_block(ctx, spec, params, ctx.require_entity(FinanceAccount, params.account_id))]


def _event_filter(ctx: BuildContext, params: FinanceTransactionsParams) -> int | None:
    """Termin der Abrechnung (1.16): im eigenen Mandanten und für die exportierende Person
    sichtbar (finance_event_service.visible_events), sonst wie unbekannt."""
    if params.event_id is None:
        return None
    from app.documents.context import DocumentNotFoundError
    from app.models import Event
    from app.services.finance_event_service import visible_event

    event = ctx.require_entity(Event, params.event_id)
    # Ohne Person (Hintergrund-Aufbau) keine Abrechnung je Termin: fail-closed
    if ctx.user is None or visible_event(ctx.db, ctx.user, event.public_id) is None:
        raise DocumentNotFoundError("Event")
    return event.id


def _transactions_block(ctx: BuildContext, spec: BlockSpec, params: FinanceTransactionsParams, account: FinanceAccount):
    from app.documents.context import relative_range
    from app.documents.strings import strings_for

    date_from, date_to = relative_range(ctx.today, params.relative) or (params.date_from, params.date_to)
    event_id = _event_filter(ctx, params)
    everything = account_transactions(ctx, account)
    if event_id is not None:
        # Abrechnung je Termin: Saldo-Spalte = laufende Summe des Termins (Anfangssaldo 0)
        everything = [tx for tx in everything if tx.event_id == event_id]
    transactions = [
        tx for tx in everything
        if (date_from is None or tx.transaction_date >= date_from) and (date_to is None or tx.transaction_date <= date_to)
    ]
    if params.last_n:
        transactions = transactions[-params.last_n:]
    opening = Decimal(0)
    if transactions:
        # Saldo vor der ersten gezeigten Buchung (Reihenfolge Datum, ID wie die Liste)
        index = everything.index(transactions[0])
        opening = sum((Decimal(str(tx.amount)) for tx in everything[:index]), Decimal(0))
    table = transactions_table(
        account, transactions, subtotals=params.subtotals, strings=strings_for(ctx.language), opening_balance=opening,
        fine_names=masked_fine_names(ctx, transactions), hidden_tasks=masked_fine_tasks(ctx, transactions),
    )
    return FinanceTransactionsBlock(**spec_fields(spec, title=spec.title if spec.title is not None else account.name), table=table)


FINE_STATUS = {"pending": "open", "collected": "collected"}


def fines_table(ctx: BuildContext, own: list[AttendanceFine], earlier: list[AttendanceFine], *, group_by_person: bool = False) -> TableData:
    # Herkunft jeder Busse als eigene Spalte (Nummer · Datum des Protokolls, in dem sie entstand)
    columns = [col("person", "col.person", width="fill"), col("reason", "col.reason"), col("protocol", "col.protocol"), col("amount", "col.amount", align="right"), col("status", "col.status")]
    accounts: dict[int, FinanceAccount | None] = {}
    origins: dict[int, Protocol | None] = {}

    def origin(fine: AttendanceFine) -> Protocol | None:
        if fine.protocol_id not in origins:
            origins[fine.protocol_id] = ctx.db.get(Protocol, fine.protocol_id)
        return origins[fine.protocol_id]

    def origin_label(fine: AttendanceFine) -> str:
        protocol = origin(fine)
        if protocol is None:
            return "–"
        return " · ".join(part for part in (protocol.protocol_number or "", format_date(protocol.protocol_date)) if part) or "–"

    def currency(fine: AttendanceFine) -> str:
        if fine.account_id not in accounts:
            accounts[fine.account_id] = ctx.db.get(FinanceAccount, fine.account_id)
        account = accounts[fine.account_id]
        return account.currency_label if account else ""

    def row(fine: AttendanceFine, status: Cell) -> TableRow:
        return TableRow(cells=[
            text_cell(fine.participant_name_snapshot),
            Cell(k="text", v="", note_key=f"fineType.{fine.fine_type}") if fine.fine_type in ("late", "absent") else text_cell(fine.fine_type),
            text_cell(origin_label(fine)),
            amount_cell(f"{format_amount(fine.amount)} {currency(fine)}"),
            status,
        ])

    items: list[tuple[str, TableRow, AttendanceFine]] = []
    for fine in own:
        if fine.status == "collected" and fine.closed_in_protocol_id is None:
            status = status_cell("fineStatus.collected")
        elif fine.status == "collected":
            status = status_cell("fineStatus.collectedLater")
        elif fine.status == "deleted":
            # Später mit Begründung gelöscht (MAIN-BE-002, aus main übernommen).
            status = Cell(k="status", status="fineStatus.deletedLater", v=fine.delete_comment or "")
        elif fine.status == "refunded":
            # Später zurückerstattet (1.13): Begründung als Zusatz
            status = Cell(k="status", status="fineStatus.refunded", v=fine.refund_reason or "")
        else:
            status = status_cell("fineStatus.open")
        items.append((fine.participant_name_snapshot, row(fine, status), fine))
    for fine in earlier:
        # Busse aus einem früheren Protokoll: noch offen, oder hier kassiert bzw. mit Begründung
        # gelöscht. Die Herkunft steht in der Spalte «Protokoll», beim Löschen die Begründung als Zusatz.
        if fine.status == "pending":
            status = status_cell("fineStatus.open")
        elif fine.status == "deleted":
            status = Cell(k="status", status="fineStatus.deleted", v=fine.delete_comment or "")
        else:
            status = status_cell("fineStatus.collected")
        items.append((fine.participant_name_snapshot, row(fine, status), fine))
    if group_by_person:
        items.sort(key=lambda item: sort_key(item[0]))
    rows = [item[1] for item in items]
    totals_by_currency: dict[str, Decimal] = {}
    for _, table_row, fine in items:
        if fine.status == "deleted":
            # Gelöschte Bussen zählen nicht zur Summe, der Betrag wird durchgestrichen.
            table_row.cells[3].strike = True
            continue
        totals_by_currency[currency(fine)] = totals_by_currency.get(currency(fine), Decimal(0)) + Decimal(fine.amount)
    totals = None
    if items:
        totals = [Cell(k="text", v="", note_key="label.total"), text_cell(""), text_cell(""), amount_cell(" · ".join(f"{format_amount(value)} {code}" for code, value in totals_by_currency.items())), text_cell("")]
    return TableData(columns=columns, groups=[TableGroup(rows=rows)] if rows else [], totals=totals)


def protocol_fines(ctx: BuildContext, protocol: Protocol, config: dict | None = None, *, only_participant_id: int | None = None) -> TableData:
    """Bussen eines Protokolls mit den Optionen der Bussenliste - dieselben Bussen wie im Editor
    (GET /protocols/{id}/fines und /pending-fines, Filter period.ts::filterFines): die eigenen,
    dazu aus früheren Protokollen die noch offenen und die hier kassierten bzw. gelöschten
    (Entscheid E5, 1.15: das PDF zeigt, was im Editor steht; Bussen aus Entwürfen markiert der Editor
    als «nicht im PDF»).
    ``only_participant_id``: nur die Bussen dieser Person (Komponente «Bussen» ohne reports.personal)."""
    from sqlalchemy import and_, or_

    from app.services import circle_freeze
    from app.services.protocol_period_service import protocol_period

    config = config or {}
    own = list(ctx.db.scalars(
        select(AttendanceFine).where(AttendanceFine.protocol_id == protocol.id, AttendanceFine.status.in_(["pending", "collected", "deleted", "refunded"])).order_by(AttendanceFine.created_at.asc())
    ))
    # wie FinesRepository.list_pending_fines_for_protocol (Abschnitt «Offene Bussen aus früheren Protokollen»)
    earlier_protocol = or_(
        Protocol.protocol_date < protocol.protocol_date,
        and_(Protocol.protocol_date == protocol.protocol_date, Protocol.id < protocol.id),
    )
    earlier = list(ctx.db.scalars(
        select(AttendanceFine)
        .join(Protocol, Protocol.id == AttendanceFine.protocol_id)
        .where(
            Protocol.tenant_id == protocol.tenant_id,
            AttendanceFine.protocol_id != protocol.id,
            or_(and_(AttendanceFine.status == "pending", earlier_protocol), AttendanceFine.closed_in_protocol_id == protocol.id),
            # Nur Bussen aus abgeschlossenen Protokollen (E5-Nachtrag, 1.15): sonst stünden Namen und
            # Beträge aus Entwürfen im PDF. Der Editor zeigt sie im offenen Protokoll mit dem Hinweis
            # «nicht im PDF – aus einem Entwurf» (AttendanceFineListItem.origin_draft).
            Protocol.status == "abgeschlossen",
            # Lesekreise (K2): das PDF lesen alle Leser dieses Protokolls - Bussen aus einem Protokoll
            # mit anderem Lesekreis gehören nicht hinein
            (Protocol.reading_circle_id.is_(None) if protocol.reading_circle_id is None
             else or_(Protocol.reading_circle_id.is_(None),
                      # gleicher Kreis inkl. seiner eingefrorenen Stände (1.16, L2)
                      Protocol.reading_circle_id.in_(sorted(circle_freeze.fines_circle_ids(ctx.db, protocol.tenant_id, protocol.reading_circle_id))))),
        )
        .order_by(Protocol.protocol_date.asc(), AttendanceFine.created_at.asc())
    ))
    if only_participant_id is not None:
        own = [fine for fine in own if fine.participant_id == only_participant_id]
        earlier = [fine for fine in earlier if fine.participant_id == only_participant_id]
    account_filter = ctx.ref_to_internal_id(FinanceAccount, config.get("fine_list_account_id"))
    if account_filter:
        own = [fine for fine in own if fine.account_id == account_filter]
        earlier = [fine for fine in earlier if fine.account_id == account_filter]
    if config.get("fine_list_status") == "open":
        own = [fine for fine in own if fine.status == "pending"]
        earlier = [fine for fine in earlier if fine.status == "pending"]
    fine_range = config.get("fine_list_range") or "all"
    if fine_range == "this_protocol":
        earlier = []
    elif fine_range == "this_cycle":
        bounds = protocol_period(ctx.db, protocol)
        if bounds.get("cycle_start"):
            def in_cycle(fine: AttendanceFine) -> bool:
                origin = ctx.db.get(Protocol, fine.protocol_id)
                return origin is not None and bounds["cycle_start"] <= origin.protocol_date.isoformat() <= (bounds.get("cycle_end") or origin.protocol_date.isoformat())

            earlier = [fine for fine in earlier if in_cycle(fine)]
    return fines_table(ctx, own, earlier, group_by_person=config.get("fine_list_group_by") == "participant")


def provide_fines(ctx: BuildContext, spec: BlockSpec, params: FinesParams):
    protocol = ctx.entity_by_ref(Protocol, params.protocol_id) if params.protocol_id else None
    if params.protocol_id and protocol is None:
        from app.documents.context import DocumentNotFoundError

        raise DocumentNotFoundError("Protocol")
    if protocol is None and ctx.protocol is not None and params.date_from is None and params.date_to is None and not params.relative:
        protocol = ctx.protocol
    own_participant_id = ctx.own_fines_participant_id()
    if protocol is not None:
        ctx.ensure_can_read_protocol(protocol.id)
        config = {"fine_list_status": params.status, "fine_list_group_by": "participant" if params.group_by_person else ""}
        table = protocol_fines(ctx, protocol, config, only_participant_id=own_participant_id)
        hidden = protocol_fines(ctx, protocol, config).row_count() - table.row_count() if own_participant_id is not None else 0
        if table.row_count() and not ctx.full_for(protocol):
            ctx.note_used("fines_all")  # Bussen je Person (ausser im eigenen abgeschlossenen Protokoll)
        # Bussen anderer Personen fehlen nie stillschweigend: Platzhalter am Block
        return [FinesBlock(**spec_fields(spec), table=table, restricted=ctx.restriction_note("finesHidden", count=hidden) if hidden else None)]
    statement = (
        select(AttendanceFine)
        .join(Protocol, Protocol.id == AttendanceFine.protocol_id)
        .where(Protocol.tenant_id == ctx.tenant_id, AttendanceFine.status.in_(["pending", "collected"]))
    )
    if params.status == "open":
        statement = statement.where(AttendanceFine.status == "pending")
    from app.documents.context import relative_range

    date_from, date_to = relative_range(ctx.today, params.relative) or (params.date_from, params.date_to)
    if date_from is not None:
        statement = statement.where(Protocol.protocol_date >= date_from)
    if date_to is not None:
        statement = statement.where(Protocol.protocol_date <= date_to)
    if own_participant_id is None and ctx.user is not None:
        # Wie GET /api/fines (list_fines_for_tenant): Bussen von Protokollen, die das Konto nicht
        # lesen darf (Entwürfe ohne meetings.read_drafts, nicht zugeordnete), erscheinen nicht -
        # sonst stünden Name, Betrag, Nummer und Datum eines Entwurfs im Export.
        from app.services.access_service import AccessService

        scope = AccessService().protocol_read_scope(ctx.db, ctx.user)
        if scope is not None:
            readable = statement.where(scope.readable(AttendanceFine.protocol_id))
            if ctx.db.scalar(select(func.count()).select_from(statement.subquery())) != ctx.db.scalar(select(func.count()).select_from(readable.subquery())):
                # Bussen aus Protokollen, die die Person nicht lesen darf: Export unvollständig (1.14)
                ctx.note_missing("drafts")
            statement = readable
    hidden = 0
    if own_participant_id is not None:
        # Ohne reports.personal nur die eigenen Bussen (wie GET /api/fines) - mit Platzhalter
        hidden = ctx.db.scalar(
            select(func.count()).select_from(statement.where(AttendanceFine.participant_id != own_participant_id).subquery())
        ) or 0
        statement = statement.where(AttendanceFine.participant_id == own_participant_id)
    fines = list(ctx.db.scalars(statement.order_by(Protocol.protocol_date.asc(), AttendanceFine.created_at.asc())))
    if fines:
        # Bussen je Person aus mehreren Protokollen: fertige PDFs nur mit denselben Rechten (HIGH-1)
        ctx.note_used("fines_all")
        ctx.note_used("drafts")
    return [FinesBlock(
        **spec_fields(spec), table=fines_table(ctx, fines, [], group_by_person=params.group_by_person),
        restricted=ctx.restriction_note("finesHidden", count=hidden) if hidden else None,
    )]

