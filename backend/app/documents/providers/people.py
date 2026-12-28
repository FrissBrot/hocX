"""Personen: Anwesenheit einer Sitzung, Anwesenheitsmatrix eines Zeitraums, Mitgliederliste,
Präsenzliste zum Ausdrucken, Ein- und Austritte.

Mitgliederdaten (Namen, E-Mail, Rollen) sind wie in ``GET /api/participants`` nur für
schreibberechtigte Rollen (Katalog: access="writer"). Anwesenheiten aus Protokollen folgen dem
Protokoll-Leserecht."""
from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import or_, select

from app.documents.catalog import (
    AttendanceMatrixParams,
    AttendanceSheetParams,
    BlockSpec,
    EntryExitParams,
    MemberDirectoryParams,
    MemberListParams,
    PeriodParams,
    ProtocolRefParams,
)
from app.documents.context import BuildContext, DocumentNotFoundError, DocumentPermissionError, format_date
from app.services.statistics_common import attendance_status, own_person_key
from app.documents.model import (
    AttendanceBlock,
    AttendanceEntry,
    AttendanceMatrixBlock,
    AttendanceSheetBlock,
    Cell,
    EntryExitBlock,
    EntryExitItem,
    MemberDirectoryBlock,
    MemberListBlock,
    TableData,
    TableGroup,
    TableRow,
)
from app.documents.providers.common import col, sort_key, spec_fields, text_cell
from app.models import ElementType, ListAssignment, ListDefinition, Participant, PersonContact, Protocol, ProtocolElement, ProtocolElementBlock, Template, TemplateParticipant
from app.services import list_classification, list_profile_service, person_address, role_service

ATTENDANCE_STATUSES = ("present", "late", "excused", "absent")


def resolve_period(ctx: BuildContext, params: PeriodParams) -> tuple[date, date] | None:
    """Zeitraum aus Zyklus (relativ zu heute, wie die Statistik) oder festen Daten."""
    from app.documents.context import relative_range
    from app.services.statistics_common import chart_cycle_bounds

    relative = relative_range(ctx.today, getattr(params, "relative", ""))
    if relative is not None:
        return relative
    if params.cycle_config_id is not None:
        try:
            bounds = chart_cycle_bounds(ctx.db, ctx.tenant_id, params.cycle_config_id, params.cycle_offset)
        except ValueError as exc:
            raise DocumentNotFoundError("CycleConfig") from exc
        if bounds is not None:
            return bounds
    if params.date_from is not None or params.date_to is not None:
        return (params.date_from or date.min, params.date_to or date.max)
    return None


def attendance_entries(ctx: BuildContext, config: dict) -> list[AttendanceEntry]:
    entries: list[AttendanceEntry] = []
    for entry in (config or {}).get("attendance_entries") or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("participant_name")
        if not name and entry.get("participant_id"):
            participant = ctx.entity_by_ref(Participant, entry["participant_id"])
            name = participant.display_name if participant else None
        status = entry.get("status")
        entries.append(AttendanceEntry(name=str(name or "–"), status=status if status in ATTENDANCE_STATUSES else None))
    return entries


def _attendance_type_id(ctx: BuildContext) -> int | None:
    return ctx.db.scalar(select(ElementType.id).where(ElementType.code == "attendance"))


def protocol_attendance_configs(ctx: BuildContext, protocol: Protocol) -> list[dict]:
    type_id = _attendance_type_id(ctx)
    if not type_id:
        return []
    return [
        config or {}
        for config in ctx.db.scalars(
            select(ProtocolElementBlock.configuration_snapshot_json)
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .where(ProtocolElement.protocol_id == protocol.id, ProtocolElementBlock.element_type_id == type_id)
            .order_by(ProtocolElement.sort_index.asc(), ProtocolElementBlock.sort_index.asc())
        )
    ]


def _protocol_from_params(ctx: BuildContext, protocol_ref: Any) -> Protocol | None:
    protocol = ctx.require_entity(Protocol, protocol_ref) if protocol_ref else ctx.protocol
    if protocol is not None:
        ctx.ensure_can_read_protocol(protocol.id)
    return protocol


def provide_attendance(ctx: BuildContext, spec: BlockSpec, params: ProtocolRefParams):
    protocol = _protocol_from_params(ctx, params.protocol_id)
    entries: list[AttendanceEntry] = []
    if protocol is not None:
        for config in protocol_attendance_configs(ctx, protocol):
            entries.extend(attendance_entries(ctx, config))
    return [AttendanceBlock(**spec_fields(spec), entries=entries)]


def provide_attendance_matrix(ctx: BuildContext, spec: BlockSpec, params: AttendanceMatrixParams):
    type_id = _attendance_type_id(ctx)
    bounds = resolve_period(ctx, params)
    statement = (
        select(Protocol.id, Protocol.protocol_date, ProtocolElementBlock.configuration_snapshot_json)
        .join(ProtocolElement, ProtocolElement.protocol_id == Protocol.id)
        .join(ProtocolElementBlock, ProtocolElementBlock.protocol_element_id == ProtocolElement.id)
        .where(
            Protocol.tenant_id == ctx.tenant_id,
            Protocol.status.in_(["durchgeführt", "abgeschlossen"]),
            ProtocolElementBlock.element_type_id == (type_id or -1),
        )
        .order_by(Protocol.protocol_date.asc(), Protocol.id.asc())
    )
    if bounds is not None:
        statement = statement.where(Protocol.protocol_date >= bounds[0], Protocol.protocol_date <= bounds[1])
    if params.template_id is not None:
        template = ctx.require_entity(Template, params.template_id)
        statement = statement.where(Protocol.template_id == template.id)

    sessions: list[tuple[int, date]] = []
    statuses: dict[tuple[str, int], str] = {}
    names: dict[str, str] = {}
    hidden_sessions: set[int] = set()
    for protocol_id, protocol_date, config in ctx.db.execute(statement).all():
        if ctx.user is not None:
            from app.services.access_service import AccessService

            if not AccessService().can_read_protocol(ctx.db, ctx.user, protocol_id):
                hidden_sessions.add(protocol_id)
                continue
        if (protocol_id, protocol_date) not in sessions:
            sessions.append((protocol_id, protocol_date))
        for entry in (config or {}).get("attendance_entries") or []:
            if not isinstance(entry, dict):
                continue
            key = f"id:{entry.get('participant_id')}" if entry.get("participant_id") is not None else f"name:{entry.get('participant_name')}"
            names[key] = str(entry.get("participant_name") or names.get(key) or "–")
            # Eingetragen, aber ohne Status: abwesend, wie in der Statistik (Entscheid E6)
            statuses[(key, protocol_id)] = attendance_status(entry)
    people = sorted(names, key=lambda key: sort_key(names[key]))
    # Anwesenheit je Person über mehrere Sitzungen (mit Quote) ist eine Rangliste wie in der
    # Statistik: ohne reports.personal nur die eigene Zeile (Datenschutz-Audit PRIV-001).
    own_key = own_person_key(ctx.db, ctx.user)
    if people:
        # Anwesenheit je Person über mehrere Sitzungen: fertige PDFs nur mit denselben Rechten (HIGH-1)
        ctx.note_used("people_all")
        ctx.note_used("drafts")
    hidden_people = 0
    if own_key is not None:
        hidden_people = sum(1 for key in people if key != own_key)
        people = [key for key in people if key == own_key]
    cells = [[statuses.get((key, protocol_id)) for protocol_id, _ in sessions] for key in people]
    # Fehlende Berechtigung nie stillschweigend: Platzhalter am Block
    notes = []
    if hidden_sessions:
        notes.append(ctx.restriction_note("sessionsHidden", count=len(hidden_sessions)))
    if hidden_people:
        notes.append(ctx.restriction_note("peopleHidden", count=hidden_people))
    rates: list[str] = []
    if params.show_rates:
        for row in cells:
            recorded = [status for status in row if status]
            attended = sum(1 for status in recorded if status in ("present", "late"))
            rates.append(f"{round(attended / len(recorded) * 100)}%" if recorded else "–")
    return [
        AttendanceMatrixBlock(
            **spec_fields(spec),
            sessions=[protocol_date.strftime("%d.%m.%y") for _, protocol_date in sessions],
            people=[names[key] for key in people],
            cells=cells,
            rates=rates,
            restricted=" ".join(notes) or None,
        )
    ]


def _members(ctx: BuildContext, *, active_only: bool, template_ref: Any = None) -> list[Participant]:
    statement = select(Participant).where(Participant.tenant_id == ctx.tenant_id)
    if active_only:
        # Ausgetretene (Austrittsdatum vor dem Stichtag des Dokuments) sind nicht mehr aktiv - wie
        # Participant.has_left und GET /participants; am Austrittstag selbst noch dabei.
        statement = statement.where(
            Participant.is_active.is_(True), or_(Participant.left_at.is_(None), Participant.left_at >= ctx.today),
        )
    if template_ref is not None:
        template = ctx.require_entity(Template, template_ref)
        # Wie GET /templates/{id}/participants: eingeschränkte Leser kennen nur ihre Vorlagen; eine
        # fremde Vorlage antwortet wie eine unbekannte (404-Fassung)
        if ctx.user is not None:
            from app.services.access_service import AccessService

            if not AccessService().can_read_template(ctx.db, ctx.user, template.id):
                raise DocumentNotFoundError(Template.__name__)
        statement = statement.join(TemplateParticipant, TemplateParticipant.participant_id == Participant.id).where(TemplateParticipant.template_id == template.id)
    return sorted(ctx.db.scalars(statement), key=lambda participant: sort_key(participant.display_name))


# Spalten der Mitgliederliste/-verzeichnisses (1.18, P9). Übername (nickname) ist für alle sichtbar;
# die Kontaktspalten tragen die Marke «contact_details» (participants.contact_details + MFA).
_CONTACT_COLUMNS: frozenset[str] = frozenset({"phone_mobile", "address_block", "street", "zip", "town", "birthdate"})
_COLUMN_LABELS = {
    "nickname": "col.nickname", "email": "col.email", "role": "col.role",
    "joined_at": "col.joined", "left_at": "col.left", "status": "col.status",
    "phone_mobile": "col.phone", "address_block": "col.address",
    "street": "col.street", "zip": "col.zip", "town": "col.town", "birthdate": "col.birthdate",
}


def _filter_member_columns(ctx: BuildContext, wanted: list[str]) -> list[str]:
    """Spalten gegen die Rechte filtern (nie stillschweigend: fehlendes Recht → Platzhalter).
    E-Mail wie participants.contacts, Rollen wie Verwaltende, Kontaktspalten wie
    participants.contact_details (+ MFA)."""
    columns = list(wanted)
    if "email" in columns and not ctx.sees_contacts():
        columns = [key for key in columns if key != "email"]
        ctx.restriction_note("contactsHidden")
    if "role" in columns and not ctx.sees_roles():
        columns = [key for key in columns if key != "role"]
        ctx.restriction_note("rolesHidden")
    if any(key in _CONTACT_COLUMNS for key in columns) and not ctx.sees_contact_details():
        columns = [key for key in columns if key not in _CONTACT_COLUMNS]
        ctx.restriction_note("contactDetailsHidden")
    return columns


def _contacts_for(ctx: BuildContext, member_ids: list[int]) -> dict[int, PersonContact]:
    """Kontaktdaten je Person in einer Abfrage (Abfragebudget). Der Aufrufer hat die Sicht geprüft."""
    if not member_ids:
        return {}
    return {
        row.user_id: row
        for row in ctx.db.scalars(select(PersonContact).where(
            PersonContact.tenant_id == ctx.tenant_id, PersonContact.user_id.in_(member_ids),
        ))
    }


def _members_have_details(contacts: dict[int, PersonContact]) -> bool:
    return any(person_address.has_address(contact) or contact.phone_mobile or contact.birthdate for contact in contacts.values())


def _note_member_marks(ctx: BuildContext, columns: list[str], members: list[Participant], contacts: dict[int, PersonContact]) -> None:
    """Was wirklich im Dokument steht, für fremde Exporte vermerken (permissions.may_read_export,
    Security-Review 10.12.2026 HIGH-1): E-Mail → contacts, Rollen → roles, Kontaktdaten →
    contact_details (vertraulich)."""
    if "email" in columns and any(member.email for member in members):
        ctx.used_access.add("contacts")
    if "role" in columns and members:
        ctx.used_access.add("roles")
    if any(key in _CONTACT_COLUMNS for key in columns) and _members_have_details(contacts):
        ctx.used_access.add("contact_details")


def _member_active(member: Participant, as_of: date) -> bool:
    # Aktiv = nicht deaktiviert und am Stichtag nicht ausgetreten (Austritt vor dem Stichtag)
    return bool(member.is_active) and not (member.left_at is not None and member.left_at < as_of)


def _member_cell(ctx: BuildContext, key: str, member: Participant, contact: PersonContact | None, roles: dict[int, str], as_of: date) -> Cell:
    if key == "nickname":
        return text_cell(getattr(member, "nickname", None) or "")
    if key == "email":
        return text_cell(member.email or "")
    if key == "role":
        return text_cell(roles.get(member.id, ""))
    if key == "joined_at":
        return text_cell(format_date(member.joined_at))
    if key == "left_at":
        return text_cell(format_date(member.left_at))
    if key == "status":
        return Cell(k="text", v="", note_key="memberStatus.active" if _member_active(member, as_of) else "memberStatus.inactive")
    if key == "phone_mobile":
        return text_cell((contact.phone_mobile if contact else None) or "")
    if key == "address_block":
        return text_cell(person_address.format_block(contact, recipient_name=member.display_name) if contact else "")
    if key in ("street", "zip", "town"):
        return text_cell((getattr(contact, key, None) if contact else None) or "")
    if key == "birthdate":
        return text_cell(format_date(contact.birthdate) if contact else "")
    return text_cell("")


def _member_row(ctx: BuildContext, member: Participant, columns: list[str], contacts: dict[int, PersonContact], roles: dict[int, str], *, as_of: date | None = None) -> TableRow:
    at = as_of or ctx.today
    cells = [text_cell(member.display_name)]
    cells += [_member_cell(ctx, key, member, contacts.get(member.id), roles, at) for key in columns]
    return TableRow(cells=cells, muted=not _member_active(member, at))


def _member_columns(columns: list[str]) -> list:
    return [col("name", "col.name", width="fill")] + [col(key, _COLUMN_LABELS[key]) for key in columns]


def provide_member_list(ctx: BuildContext, spec: BlockSpec, params: MemberListParams):
    members = _members(ctx, active_only=params.active_only, template_ref=params.template_id)
    columns = _filter_member_columns(ctx, params.columns)
    contacts = _contacts_for(ctx, [member.id for member in members]) if any(key in _CONTACT_COLUMNS for key in columns) else {}
    roles = role_service.role_labels(ctx.db, ctx.tenant_id, [member.id for member in members], ctx.language) if "role" in columns else {}
    _note_member_marks(ctx, columns, members, contacts)
    rows = [_member_row(ctx, member, columns, contacts, roles) for member in members]
    return [MemberListBlock(**spec_fields(spec), table=TableData(columns=_member_columns(columns), groups=[TableGroup(rows=rows)] if rows else []))]


def _directory_list(ctx: BuildContext, list_id) -> ListDefinition | None:
    """Profil-Liste für das Verzeichnis (1.18, P9): leer = Funktions-Liste. Eine unsichtbare oder
    keine Profil-Liste fehlt ganz (404 wie die Listen-Quelle); eine vertrauliche macht den Export
    vertraulich (Marke confidential_list)."""
    if list_id is None:
        definition = list_profile_service.function_list(ctx.db, ctx.tenant_id)
    else:
        definition = ctx.entity_by_ref(ListDefinition, list_id)
    if definition is None or not definition.show_in_profile:
        if list_id is not None:
            raise DocumentNotFoundError(ListDefinition.__name__)
        return None
    if list_classification.is_confidential(definition):
        if ctx.user is not None and not list_classification.can_see(ctx.user, definition):
            raise DocumentNotFoundError(ListDefinition.__name__)
        ctx.note_used("confidential_list")
    return definition


def provide_member_directory(ctx: BuildContext, spec: BlockSpec, params: MemberDirectoryParams):
    at = params.at or ctx.today
    columns = _filter_member_columns(ctx, params.columns)
    definition = _directory_list(ctx, params.list_id)
    if definition is None:
        return [MemberDirectoryBlock(**spec_fields(spec), table=TableData(columns=_member_columns(columns), groups=[]))]
    # Am Stichtag laufende Zuweisungen (wie _members: Grenztag zählt noch dazu)
    pairs = list(ctx.db.execute(
        select(ListAssignment, Participant)
        .join(Participant, Participant.id == ListAssignment.user_id)
        .where(
            ListAssignment.tenant_id == ctx.tenant_id,
            ListAssignment.list_definition_id == definition.id,
            or_(ListAssignment.valid_from.is_(None), ListAssignment.valid_from <= at),
            or_(ListAssignment.valid_to.is_(None), ListAssignment.valid_to >= at),
        )
    ).all())
    if params.active_only:
        pairs = [(a, m) for a, m in pairs if bool(m.is_active) and not (m.left_at is not None and m.left_at < at)]
    member_ids = [member.id for _, member in pairs]
    contacts = _contacts_for(ctx, member_ids) if any(key in _CONTACT_COLUMNS for key in columns) else {}
    roles = role_service.role_labels(ctx.db, ctx.tenant_id, member_ids, ctx.language) if "role" in columns else {}
    _note_member_marks(ctx, columns, [member for _, member in pairs], contacts)
    buckets: dict[str, list[tuple[str, TableRow]]] = {}
    for assignment, member in pairs:
        label = (assignment.label_text or "").strip() or "–"
        buckets.setdefault(label, []).append((member.display_name, _member_row(ctx, member, columns, contacts, roles, as_of=at)))
    groups = [
        TableGroup(label=label, rows=[row for _, row in sorted(rows, key=lambda item: sort_key(item[0]))])
        for label, rows in sorted(buckets.items(), key=lambda item: sort_key(item[0]))
    ]
    return [MemberDirectoryBlock(**spec_fields(spec), table=TableData(columns=_member_columns(columns), groups=groups))]


def provide_attendance_sheet(ctx: BuildContext, spec: BlockSpec, params: AttendanceSheetParams):
    names: list[str] = []
    if params.source == "protocol":
        protocol = _protocol_from_params(ctx, params.protocol_id)
        if protocol is not None:
            for config in protocol_attendance_configs(ctx, protocol):
                names.extend(entry.name for entry in attendance_entries(ctx, config))
            if not names:
                names = [member.display_name for member in _members(ctx, active_only=True, template_ref=protocol.template_id)]
    elif params.source == "template":
        names = [member.display_name for member in _members(ctx, active_only=True, template_ref=params.template_id)] if params.template_id else []
    else:
        names = [member.display_name for member in _members(ctx, active_only=True)]
    return [AttendanceSheetBlock(**spec_fields(spec), names=names, columns=[label for label in params.columns if label.strip()], blank_rows=params.blank_rows)]


def entry_exit_from_config(config: dict) -> tuple[list[EntryExitItem], list[EntryExitItem]]:
    entries = (config or {}).get("entries") or []
    joins = [EntryExitItem(name=str(entry.get("participant_name") or "–"), date=format_date(entry.get("date")) or None) for entry in entries if isinstance(entry, dict) and entry.get("type") == "join" and not entry.get("hidden")]
    leaves = [EntryExitItem(name=str(entry.get("participant_name") or "–"), date=format_date(entry.get("date")) or None) for entry in entries if isinstance(entry, dict) and entry.get("type") == "leave" and not entry.get("hidden")]
    return joins, leaves


def provide_entry_exit(ctx: BuildContext, spec: BlockSpec, params: EntryExitParams):
    start = params.date_from or date.min
    end = params.date_to or date.max
    members = list(ctx.db.scalars(select(Participant).where(Participant.tenant_id == ctx.tenant_id)))
    joins = sorted(
        (member for member in members if member.joined_at and start <= member.joined_at <= end),
        key=lambda member: (member.joined_at, sort_key(member.display_name)),
    )
    leaves = sorted(
        (member for member in members if member.left_at and start <= member.left_at <= end),
        key=lambda member: (member.left_at, sort_key(member.display_name)),
    )
    return [
        EntryExitBlock(
            **spec_fields(spec),
            joins=[EntryExitItem(name=member.display_name, date=format_date(member.joined_at)) for member in joins],
            leaves=[EntryExitItem(name=member.display_name, date=format_date(member.left_at)) for member in leaves],
        )
    ]
