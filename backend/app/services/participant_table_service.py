"""Server-seitige Mitgliederliste (hocX 1.18, P8).

Stellt ``GET /participants/table`` zusammen: gewählte Spalten, Filter je Spaltentyp und
«Gruppieren nach» einer Profil-Liste, zu einem Stichtag (``at``, Standard heute).

**Sichtbarkeit (die eine Stelle, kein Orakel):** jede Spalte, jeder Filter und jede Gruppe wird zuerst
geprüft. Fehlt der Person ein Recht (``participants.contacts`` für die E-Mail; ``contact_details`` +
MFA für Adresse/Telefon/Geburtsdatum/Alter; ``participants.manage``/``access.manage`` für Rollen;
``finances.read`` für die Tarifgruppe) oder nennt sie eine Profil-Liste, die sie nicht sieht (P5,
``visible_lists``), antwortet die Route **403 ohne Inhalt** - nie «es gibt da etwas, das du nicht
siehst». Profil-Listen laufen ausschliesslich über ``list_profile_service.visible_lists``.

**Abfragebudget (fest, Test ``test_participant_table_query_counts``):** die Personen, die Rollen, die
Tarifgruppen, die Kontakte und das Journal zum Stichtag kommen in je genau einer Abfrage über
``(tenant_id, list_definition_id)`` bzw. ``(tenant_id, user_id)`` - die Zahl der Abfragen wächst nicht
mit der Zahl der Personen oder Einträge.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import Select, and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import FineTariffGroup, ListAssignment, ListDefinition, Participant, PersonContact
from app.schemas.participant_table import (
    BASE_COLUMNS,
    DEFAULT_TABLE_LIMIT,
    LIST_PREFIX,
    MAX_COLUMNS,
    MAX_FILTERS,
    MAX_TABLE_LIMIT,
    ColumnType,
    ParticipantTableRead,
    TableColumnInfo,
    TableGroup,
    TableRow,
)

# Spalten, die ein Recht brauchen. Fehlt es, ist die Spalte nicht wählbar (403, kein Orakel).
_TEXT_COLUMNS = {"nickname", "email", "address", "phone"}
_DATE_COLUMNS = {"birthdate", "joined_at", "left_at"}
_CONTACT_DETAIL_COLUMNS = {"address", "phone", "birthdate", "age"}  # participants.contact_details + MFA


class TableParamError(HTTPException):
    """403 ohne Inhalt: ein unzulässiger oder unsichtbarer Parameter (Spalte/Filter/Gruppe). Die
    Meldung verrät nicht, welcher - sonst wäre sie ein Orakel (Spez «kein Orakel»)."""

    def __init__(self) -> None:
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "table_param_forbidden"})


@dataclass
class _Filter:
    column: str
    # Listen: has/empty; Datum: from/to; Text: contains
    op: str
    value: str | None = None
    date_from: date | None = None
    date_to: date | None = None


@dataclass
class TableQuery:
    at: date
    columns: list[str] = field(default_factory=list)
    filters: list[_Filter] = field(default_factory=list)
    group_by: str | None = None
    status_filter: str = "all"  # all|active|inactive|left
    skip: int = 0
    limit: int = DEFAULT_TABLE_LIMIT


def make_query(at: date | None, columns: list[str], filter_specs, group_by: str | None, status_filter: str,
               skip: int, limit: int) -> TableQuery:
    """Baut die interne ``TableQuery`` aus den Pydantic-Filtern (Route/Export). Stichtag Standard heute."""
    from app.services.todo_fine_service import today

    filters = [
        _Filter(column=spec.column, op=spec.op, value=spec.value, date_from=spec.date_from, date_to=spec.date_to)
        for spec in (filter_specs or [])
    ]
    return TableQuery(
        at=at or today(), columns=list(columns or []), filters=filters, group_by=group_by,
        status_filter=status_filter if status_filter in ("all", "active", "inactive", "left") else "all",
        skip=skip, limit=limit,
    )


# ── Rechte je Spalte ──────────────────────────────────────────────────────────────────────────


def _may_see_contacts(user: CurrentUser) -> bool:
    return user.can(P.PARTICIPANTS_CONTACTS)


def _may_see_contact_details(user: CurrentUser) -> bool:
    # Adresse/Telefon/Geburtsdatum/Alter: Recht UND MFA-Nachweis der Sitzung (person_contact_service)
    from app.services.person_contact_service import can_see_contact_details

    return can_see_contact_details(user)


def _may_see_roles(user: CurrentUser) -> bool:
    return user.can(P.PARTICIPANTS_MANAGE) or user.can(P.ACCESS_MANAGE)


def _may_see_tariff(user: CurrentUser) -> bool:
    from app.core.features_generated import F

    return user.can(P.FINANCES_READ) and user.has_feature(F.FINES, write=False)


def _may_see_dues(user: CurrentUser) -> bool:
    # Beitragsstatus (F5): wie die Route /finance/dues/member-status – finances.read UND Rechnungs-Feature.
    from app.core.features_generated import F

    return user.can(P.FINANCES_READ) and user.has_feature(F.INVOICING, write=False)


def _base_column_allowed(user: CurrentUser, key: str) -> bool:
    if key == "email":
        return _may_see_contacts(user)
    if key in _CONTACT_DETAIL_COLUMNS:
        return _may_see_contact_details(user)
    if key == "roles":
        return _may_see_roles(user)
    if key == "tariff":
        return _may_see_tariff(user)
    if key == "dues":
        return _may_see_dues(user)
    # nickname, joined_at, left_at: participants.read (die Route prüft es)
    return key in BASE_COLUMNS


def _column_type(key: str) -> str:
    if key.startswith(LIST_PREFIX):
        return ColumnType.LIST
    if key == "roles":
        return ColumnType.ROLES
    if key == "tariff":
        return ColumnType.TARIFF
    if key == "dues":
        return ColumnType.DUES
    if key == "age":
        return ColumnType.AGE
    if key in _DATE_COLUMNS:
        return ColumnType.DATE
    return ColumnType.TEXT


def available_columns(db: Session, user: CurrentUser) -> list[TableColumnInfo]:
    """Die Spalten, die diese Person wählen darf (für Spaltenwahl, «Gruppieren nach» und Export).
    Nur sichtbare Spalten erscheinen - so verrät die Auswahl nichts (kein Orakel)."""
    result: list[TableColumnInfo] = [
        TableColumnInfo(key="nickname", type=ColumnType.TEXT),
        TableColumnInfo(key="joined_at", type=ColumnType.DATE),
        TableColumnInfo(key="left_at", type=ColumnType.DATE),
    ]
    if _may_see_contacts(user):
        result.insert(1, TableColumnInfo(key="email", type=ColumnType.TEXT))
    if _may_see_contact_details(user):
        result += [
            TableColumnInfo(key="address", type=ColumnType.TEXT),
            TableColumnInfo(key="phone", type=ColumnType.TEXT),
            TableColumnInfo(key="birthdate", type=ColumnType.DATE),
            TableColumnInfo(key="age", type=ColumnType.AGE),
        ]
    if _may_see_roles(user):
        result.append(TableColumnInfo(key="roles", type=ColumnType.ROLES))
    if _may_see_tariff(user):
        result.append(TableColumnInfo(key="tariff", type=ColumnType.TARIFF))
    if _may_see_dues(user):
        result.append(TableColumnInfo(key="dues", type=ColumnType.DUES))
    for public_id, definition in sorted(_visible_lists(db, user).items(), key=lambda item: item[1].name.casefold()):
        result.append(TableColumnInfo(key=f"{LIST_PREFIX}{public_id}", type=ColumnType.LIST, label=definition.name))
    return result


# ── Profil-Listen (P5) ──────────────────────────────────────────────────────────────────────


def _visible_lists(db: Session, user: CurrentUser) -> dict[uuid.UUID, ListDefinition]:
    """Profil-Listen, die die Person sehen darf (``list_profile_service.visible_lists``), nach
    public_id. Eine Liste über ihrer Stufe fehlt hier - und damit überall in der Tabelle (kein Orakel)."""
    from app.services import list_profile_service

    return {d.public_id: d for d in list_profile_service.visible_lists(db, user, own=False)}


def _resolve_list(column_or_group: str, visible: dict[uuid.UUID, ListDefinition]) -> ListDefinition:
    raw = column_or_group[len(LIST_PREFIX):]
    try:
        public_id = uuid.UUID(raw)
    except ValueError:
        raise TableParamError() from None
    definition = visible.get(public_id)
    if definition is None:
        raise TableParamError()
    return definition


# ── Parameter prüfen ────────────────────────────────────────────────────────────────────────


def _validate_columns(user: CurrentUser, query: TableQuery, visible: dict[uuid.UUID, ListDefinition]) -> list[TableColumnInfo]:
    if len(query.columns) > MAX_COLUMNS:
        raise TableParamError()
    seen: set[str] = set()
    result: list[TableColumnInfo] = []
    for key in query.columns:
        if key in seen:
            continue
        seen.add(key)
        if key.startswith(LIST_PREFIX):
            definition = _resolve_list(key, visible)
            result.append(TableColumnInfo(key=key, type=ColumnType.LIST, label=definition.name))
        else:
            if not _base_column_allowed(user, key):
                raise TableParamError()
            result.append(TableColumnInfo(key=key, type=_column_type(key)))
    return result


def _validate_filter_column(user: CurrentUser, column: str, visible: dict[uuid.UUID, ListDefinition]) -> None:
    if column.startswith(LIST_PREFIX):
        _resolve_list(column, visible)
        return
    if column in ("display_name",):
        return  # Name immer erlaubt (participants.read)
    if not _base_column_allowed(user, column):
        raise TableParamError()


def _validate_group(user: CurrentUser, query: TableQuery, visible: dict[uuid.UUID, ListDefinition]) -> ListDefinition | None:
    if query.group_by is None:
        return None
    if not query.group_by.startswith(LIST_PREFIX):
        raise TableParamError()
    return _resolve_list(query.group_by, visible)


# ── Journal zum Stichtag ──────────────────────────────────────────────────────────────────────


def _active_at(at: date):
    """SQL-Bedingung: die Zuweisung ist am Stichtag ``at`` wirksam. ``valid_from`` leer = «seit
    unbekannt» (gilt als begonnen); ``manual_valid_from`` hat Vorrang (P10); ``valid_to`` ist der
    erste Tag ohne (halboffenes Intervall)."""
    effective_from = func.coalesce(ListAssignment.manual_valid_from, ListAssignment.valid_from)
    started = or_(effective_from.is_(None), effective_from <= at)
    not_ended = or_(ListAssignment.valid_to.is_(None), ListAssignment.valid_to > at)
    return and_(started, not_ended)


def _list_entry_exists(tenant_id: int, list_internal_id: int, at: date, label: str | None):
    """EXISTS-Unterabfrage: die Person hat am Stichtag im Journal dieser Liste (optional mit
    Bezeichnung ``label``) einen wirksamen Eintrag."""
    clause = and_(
        ListAssignment.tenant_id == tenant_id,
        ListAssignment.list_definition_id == list_internal_id,
        ListAssignment.user_id == Participant.id,
        _active_at(at),
    )
    if label is not None:
        clause = and_(clause, ListAssignment.label_text == label)
    return exists(select(ListAssignment.id).where(clause))


# ── Grundabfrage ────────────────────────────────────────────────────────────────────────────


def _base_query(db: Session, user: CurrentUser, query: TableQuery, visible: dict[uuid.UUID, ListDefinition]) -> Select:
    tenant_id = user.current_tenant_id
    stmt = select(Participant).where(Participant.tenant_id == tenant_id)
    from app.services.todo_fine_service import today

    today_value = today()
    if query.status_filter == "active":
        stmt = stmt.where(Participant.is_active.is_(True), or_(Participant.left_at.is_(None), Participant.left_at >= today_value))
    elif query.status_filter == "inactive":
        stmt = stmt.where(Participant.is_active.is_(False), or_(Participant.left_at.is_(None), Participant.left_at >= today_value))
    elif query.status_filter == "left":
        stmt = stmt.where(Participant.left_at.is_not(None), Participant.left_at < today_value)
    needs_contact_join = any(
        f.column in ("address", "phone", "birthdate") for f in query.filters
    )
    if needs_contact_join:
        stmt = stmt.outerjoin(PersonContact, and_(PersonContact.tenant_id == Participant.tenant_id, PersonContact.user_id == Participant.id))
    for flt in query.filters:
        stmt = _apply_filter(stmt, tenant_id, query.at, flt, visible)
    return stmt


def _apply_filter(stmt: Select, tenant_id: int, at: date, flt: _Filter, visible: dict[uuid.UUID, ListDefinition]) -> Select:
    if flt.column.startswith(LIST_PREFIX):
        definition = _resolve_list(flt.column, visible)
        sub = _list_entry_exists(tenant_id, definition.id, at, flt.value if flt.op == "has" and flt.value else None)
        if flt.op == "empty":
            # ohne Eintrag in dieser Liste zum Stichtag
            return stmt.where(~_list_entry_exists(tenant_id, definition.id, at, None))
        return stmt.where(sub)
    if flt.column == "email":
        if flt.op == "empty":
            return stmt.where(or_(Participant.email.is_(None), func.trim(Participant.email) == ""))
        if flt.value:
            return stmt.where(Participant.email.ilike(f"%{_escape(flt.value)}%", escape="\\"))
        return stmt
    if flt.column in ("display_name", "nickname"):
        col = Participant.display_name if flt.column == "display_name" else Participant.nickname
        if flt.value:
            return stmt.where(col.ilike(f"%{_escape(flt.value)}%", escape="\\"))
        return stmt
    if flt.column in ("address", "phone"):
        if flt.column == "phone":
            target = func.coalesce(PersonContact.phone_mobile, PersonContact.phone_other)
        else:
            target = func.concat_ws(" ", PersonContact.street, PersonContact.zip, PersonContact.town, PersonContact.address_extra)
        if flt.op == "empty":
            return stmt.where(or_(target.is_(None), func.trim(target) == ""))
        if flt.value:
            return stmt.where(target.ilike(f"%{_escape(flt.value)}%", escape="\\"))
        return stmt
    if flt.column in ("joined_at", "left_at", "birthdate"):
        col = {
            "joined_at": Participant.joined_at,
            "left_at": Participant.left_at,
            "birthdate": PersonContact.birthdate,
        }[flt.column]
        if flt.date_from is not None:
            stmt = stmt.where(col >= flt.date_from)
        if flt.date_to is not None:
            stmt = stmt.where(col <= flt.date_to)
        return stmt
    raise TableParamError()


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ── Zusammenstellen ─────────────────────────────────────────────────────────────────────────


def build_table(db: Session, user: CurrentUser, query: TableQuery) -> ParticipantTableRead:
    if len(query.filters) > MAX_FILTERS:
        raise TableParamError()
    visible = _visible_lists(db, user)
    columns = _validate_columns(user, query, visible)
    for flt in query.filters:
        _validate_filter_column(user, flt.column, visible)
    group_definition = _validate_group(user, query, visible)

    base = _base_query(db, user, query, visible)
    total = db.scalar(select(func.count()).select_from(base.order_by(None).subquery())) or 0
    limit = max(1, min(query.limit, MAX_TABLE_LIMIT))
    page = db.scalars(
        base.order_by(func.lower(Participant.display_name), Participant.id).offset(max(0, query.skip)).limit(limit)
    ).all()
    ids = [p.id for p in page]

    wants_roles = any(c.key == "roles" for c in columns)
    wants_tariff = any(c.key == "tariff" for c in columns)
    wants_dues = any(c.key == "dues" for c in columns)
    wants_contact = any(c.key in _CONTACT_DETAIL_COLUMNS for c in columns)
    list_columns = [c for c in columns if c.type == ColumnType.LIST]
    list_internal_ids = {visible[uuid.UUID(c.key[len(LIST_PREFIX):])].id: c.key for c in list_columns}
    if group_definition is not None:
        list_internal_ids.setdefault(group_definition.id, None)

    roles_by_user = _roles_for(db, ids) if wants_roles else {}
    tariff_names = _tariff_names(db, user.current_tenant_id) if wants_tariff else {}
    dues_status = _dues_for(db, user.current_tenant_id, ids) if wants_dues else {}
    contacts = _contacts_for(db, user.current_tenant_id, ids) if wants_contact else {}
    # Journal zum Stichtag: eine Abfrage über (tenant_id, list_definition_id) für alle Listenspalten
    # UND das Gruppieren (Spez «Journal per Stichtag in EINER Abfrage»).
    assignments = _assignments_for(db, user.current_tenant_id, ids, list(list_internal_ids), query.at) if list_internal_ids else {}

    rows = [
        _row(user, participant, columns, roles_by_user, tariff_names, dues_status, contacts, assignments, visible, query.at)
        for participant in page
    ]
    groups = None
    group_by = None
    if group_definition is not None:
        group_by = query.group_by
        groups = _groups(page, assignments, group_definition.id)

    return ParticipantTableRead(
        at=query.at, columns=columns, rows=rows, total=int(total),
        truncated=int(total) > query.skip + len(page), group_by=group_by, groups=groups,
    )


def _roles_for(db: Session, ids: list[int]) -> dict[int, list]:
    if not ids:
        return {}
    from app.services import role_service

    return role_service.roles_by_user(db, ids)


def _tariff_names(db: Session, tenant_id: int) -> dict[int, str]:
    return dict(db.execute(
        select(FineTariffGroup.id, FineTariffGroup.name).where(FineTariffGroup.tenant_id == tenant_id)
    ).all())


def _dues_for(db: Session, tenant_id: int, ids: list[int]) -> dict[int, str]:
    """Beitragsstatus je Person (F5), reine Ableitung aus ``invoice`` – keine Beträge. Sichtbarkeit
    (finances.read + Rechnungs-Feature) ist bei der Spaltenprüfung schon durchgesetzt."""
    if not ids:
        return {}
    from app.services import dues_service

    return dues_service.member_status(db, tenant_id, ids)


def _contacts_for(db: Session, tenant_id: int, ids: list[int]) -> dict[int, PersonContact]:
    if not ids:
        return {}
    rows = db.scalars(
        select(PersonContact).where(PersonContact.tenant_id == tenant_id, PersonContact.user_id.in_(ids))
    ).all()
    return {row.user_id: row for row in rows}


def _assignments_for(db: Session, tenant_id: int, ids: list[int], list_internal_ids: list[int], at: date) -> dict[int, list[tuple[int, str | None]]]:
    """Wirksame Journal-Zeilen (list_definition_id, label_text) je Person zum Stichtag, in genau einer
    Abfrage. Leere ``ids``/``list_internal_ids`` = keine Abfrage."""
    if not ids or not list_internal_ids:
        return {}
    rows = db.execute(
        select(ListAssignment.user_id, ListAssignment.list_definition_id, ListAssignment.label_text).where(
            ListAssignment.tenant_id == tenant_id,
            ListAssignment.user_id.in_(ids),
            ListAssignment.list_definition_id.in_(list_internal_ids),
            _active_at(at),
        )
    ).all()
    result: dict[int, list[tuple[int, str | None]]] = {}
    for user_id, list_id, label in rows:
        result.setdefault(user_id, []).append((list_id, label))
    return result


def _age(birthdate: date | None, at: date) -> int | None:
    if birthdate is None:
        return None
    years = at.year - birthdate.year - ((at.month, at.day) < (birthdate.month, birthdate.day))
    return years if years >= 0 else None


def _address_block(contact: PersonContact | None) -> str | None:
    if contact is None:
        return None
    parts = [contact.street, " ".join(part for part in (contact.zip, contact.town) if part), contact.address_extra]
    text = ", ".join(part for part in parts if part)
    return text or None


def _row(user: CurrentUser, participant: Participant, columns: list[TableColumnInfo], roles_by_user, tariff_names,
         dues_status, contacts, assignments, visible, at: date) -> TableRow:
    from app.services import role_service

    contact = contacts.get(participant.id)
    cells: dict[str, Any] = {}
    person_lists = assignments.get(participant.id, [])
    for column in columns:
        key = column.key
        if column.type == ColumnType.LIST:
            list_id = visible[uuid.UUID(key[len(LIST_PREFIX):])].id
            labels = sorted({label for lid, label in person_lists if lid == list_id and label}, key=str.casefold)
            cells[key] = labels
        elif key == "nickname":
            cells[key] = participant.nickname
        elif key == "email":
            cells[key] = participant.email
        elif key == "joined_at":
            cells[key] = participant.joined_at
        elif key == "left_at":
            cells[key] = participant.left_at
        elif key == "address":
            cells[key] = _address_block(contact)
        elif key == "phone":
            cells[key] = (contact.phone_mobile or contact.phone_other) if contact else None
        elif key == "birthdate":
            cells[key] = contact.birthdate if contact else None
        elif key == "age":
            cells[key] = _age(contact.birthdate if contact else None, at)
        elif key == "roles":
            cells[key] = [role_service.role_ref(role).model_dump(mode="json") for role in roles_by_user.get(participant.id, [])]
        elif key == "tariff":
            cells[key] = tariff_names.get(participant.fine_tariff_group_id) if participant.fine_tariff_group_id else None
        elif key == "dues":
            # Rohschlüssel (paid/open/overdue); «none»/fehlend = keine Rechnung → leer. Das Frontend übersetzt.
            cells[key] = dues_status.get(participant.id)
    return TableRow(
        participant_id=participant.public_id, display_name=participant.display_name,
        is_active=participant.is_active, left_at=participant.left_at, cells=cells,
    )


def _groups(page: list[Participant], assignments, list_internal_id: int) -> list[TableGroup]:
    """Gruppen des «Gruppieren nach»: je Bezeichnung die Personen mit wirksamem Eintrag, dazu die
    Gruppe «ohne» (``label`` None) für Personen ohne Eintrag in dieser Liste zum Stichtag. Eine Person
    steht in jeder ihrer Gruppen (Spez)."""
    by_label: dict[str | None, list[uuid.UUID]] = {}
    for participant in page:
        labels = sorted({label for lid, label in assignments.get(participant.id, []) if lid == list_internal_id and label}, key=str.casefold)
        if labels:
            for label in labels:
                by_label.setdefault(label, []).append(participant.public_id)
        else:
            by_label.setdefault(None, []).append(participant.public_id)
    ordered = sorted((key for key in by_label if key is not None), key=str.casefold)
    groups = [TableGroup(label=label, count=len(by_label[label]), participant_ids=by_label[label]) for label in ordered]
    if None in by_label:
        groups.append(TableGroup(label=None, count=len(by_label[None]), participant_ids=by_label[None]))
    return groups
