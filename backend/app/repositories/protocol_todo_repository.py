import uuid

from sqlalchemy import case, func, literal_column, or_, select, true
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session, aliased

from app.services.event_labels import shown_title_expr as _shown_title
from app.models import (
    AppUser,
    ElementType,
    Event,
    Participant,
    Protocol,
    ProtocolElement,
    ProtocolElementBlock,
    ProtocolTodo,
    ProtocolTodoAssignee,
    SubmissionAssignment,
    TaskPackage,
    TaskPackageItem,
    Template,
    TemplateParticipant,
    TodoStatus,
)
from app.repositories.participant_repository import participant_eligible_on
from app.services import public_id_service


def _assigned_to_participant(participant_id):
    """Todo ist der Person zugewiesen: als Hauptverantwortliche oder als eine von mehreren
    (protocol_todo_assignee, z. B. alle Personen eines Ämtlis aus einem Aufgabenpaket)."""
    return or_(
        ProtocolTodo.assigned_participant_id == participant_id,
        ProtocolTodo.id.in_(
            select(ProtocolTodoAssignee.protocol_todo_id).where(ProtocolTodoAssignee.participant_id == participant_id)
        ),
    )


def protocol_scope_clause(protocol_scope):
    """Nur für Listen, die ausschliesslich Pendenzen AUS Protokollen liefern (list_pending_for_protocol):
    das Protokoll muss lesbar sein (AccessService.protocol_read_scope; 1.12.2, Entscheid B-5).
    Pendenzen ohne Protokoll lässt diese Bedingung durch - für gemischte Listen immer
    ``TodoReadScope.clause()`` (app/services/todo_visibility.py) verwenden. ``None`` = keine Einschränkung."""
    if protocol_scope is None:
        return true()
    return or_(ProtocolTodo.protocol_element_block_id.is_(None), protocol_scope.readable(Protocol.id))


def _event_value(column, event_id):
    """Skalare Unterabfrage: ``column(event)`` des Termins ``event_id`` (NULL ohne Termin) - immer
    über den Primärschlüssel, unabhängig von der Tabellenstatistik (siehe _base_todo_query)."""
    event = Event.__table__.alias()
    return select(column(event)).where(event.c.id == event_id).correlate_except(event).scalar_subquery()


class ProtocolTodoRepository:
    def _base_todo_query(self):
        """Shared SELECT + JOIN base used by all list queries.

        Termin-Bezüge (Fälligkeit «zum Termin», nächste/letzte Sitzung der Vorlage) als skalare
        Unterabfragen über den Primärschlüssel statt als LEFT JOIN auf ``event``: Seit 1.16 legt jedes
        Protokoll einen Termin an (Migration 1200), die Tabelle wächst entsprechend. Mit veralteter
        Statistik (frisch geladene Daten, ``reltuples = 0``) plante Postgres die drei Joins als Nested
        Loop über den ganzen Termin-Index je Pendenz (4000 Pendenzen x 5000 Termine = 40 Mio.
        Vergleiche, Statistik-Kennzahlen > 7 s). Eine Unterabfrage mit ``id = <Wert>`` nutzt immer den
        Index - gleiches Ergebnis, gleiche Sichtbarkeit (RLS, Titel nur bis «intern»)."""
        assignee = aliased(Participant)
        # Mehrere Verantwortliche: Namen kommasepariert (bestehende Anzeigen/Exporte lesen
        # assigned_participant_name), IDs als Arrays für Filter und API.
        assignee_names = (
            select(func.string_agg(assignee.display_name, aggregate_order_by(literal_column("', '"), ProtocolTodoAssignee.sort_index)))
            .select_from(ProtocolTodoAssignee)
            .join(assignee, assignee.id == ProtocolTodoAssignee.participant_id)
            .where(ProtocolTodoAssignee.protocol_todo_id == ProtocolTodo.id)
            .correlate(ProtocolTodo)
            .scalar_subquery()
        )
        assignee_ids = (
            select(func.array_agg(aggregate_order_by(ProtocolTodoAssignee.participant_id, ProtocolTodoAssignee.sort_index)))
            .where(ProtocolTodoAssignee.protocol_todo_id == ProtocolTodo.id)
            .correlate(ProtocolTodo)
            .scalar_subquery()
        )
        # Namen als Array in derselben Reihenfolge wie assignee_ids (Pendenzen-Board: eine Spalte
        # je Person, auch für Leser ohne Personenliste).
        assignee_name_list = (
            select(func.array_agg(aggregate_order_by(assignee.display_name, ProtocolTodoAssignee.sort_index)))
            .select_from(ProtocolTodoAssignee)
            .join(assignee, assignee.id == ProtocolTodoAssignee.participant_id)
            .where(ProtocolTodoAssignee.protocol_todo_id == ProtocolTodo.id)
            .correlate(ProtocolTodo)
            .scalar_subquery()
        )
        # Sammelpendenz (0960): Zahlen der Kinder - bei der Eltern-Pendenz ihre eigenen Kinder, bei
        # einem Kind die Geschwister samt sich selbst. Nur Zahlen, keine Namen (eine Person mit nur
        # ihrem Kind sieht «3 von 8 erledigt»).
        sibling = aliased(ProtocolTodo)
        sibling_status = aliased(TodoStatus)
        group_id = func.coalesce(ProtocolTodo.parent_id, ProtocolTodo.id)
        collective_total = (
            select(func.count(sibling.id))
            .where(sibling.parent_id == group_id, sibling.pending_delete.is_(False))
            .correlate(ProtocolTodo)
            .scalar_subquery()
        )
        collective_done = (
            select(func.count(sibling.id))
            .join(sibling_status, sibling_status.id == sibling.todo_status_id)
            .where(sibling.parent_id == group_id, sibling.pending_delete.is_(False), sibling_status.code == "done")
            .correlate(ProtocolTodo)
            .scalar_subquery()
        )
        # Namen der Personen einer Sammelpendenz - nur an der Eltern-Pendenz (die nur sieht, wer das
        # Protokoll lesen darf, sie erstellt hat oder alle Pendenzen sieht); Exporte, Kalender und
        # Anzeigen lesen sie wie bisher aus assigned_participant_name.
        child = aliased(ProtocolTodo)
        child_person = aliased(Participant)
        collective_names = (
            select(func.string_agg(child_person.display_name, aggregate_order_by(literal_column("', '"), child.id)))
            .select_from(child)
            .join(child_person, child_person.id == child.assigned_participant_id)
            .where(child.parent_id == ProtocolTodo.id, child.pending_delete.is_(False), ProtocolTodo.completion_mode == "individual")
            .correlate(ProtocolTodo)
            .scalar_subquery()
        )
        # K6: Titel eines vertraulichen Termins nicht an der Pendenz (Datum bleibt Fälligkeit)
        due_event_title = _event_value(_shown_title, ProtocolTodo.due_event_id)
        due_event_date = _event_value(lambda event: event.c.event_date, ProtocolTodo.due_event_id)
        return (
            select(
                ProtocolTodo,
                TodoStatus.code.label("todo_status_code"),
                func.coalesce(assignee_names, Participant.display_name, collective_names).label("assigned_participant_name"),
                collective_total.label("collective_total"),
                collective_done.label("collective_done"),
                assignee_ids.label("assignee_ids"),
                assignee_name_list.label("assignee_names"),
                TaskPackage.public_id.label("task_package_public_id"),
                TaskPackage.name.label("task_package_name"),
                due_event_title.label("due_event_title"),
                due_event_date.label("due_event_date"),
                case(
                    (ProtocolTodo.due_date.is_not(None), ProtocolTodo.due_date),
                    (ProtocolTodo.due_event_id.is_not(None), due_event_date),
                    (ProtocolTodo.due_marker == "next_session", _event_value(lambda event: event.c.event_date, Template.next_event_id)),
                    (ProtocolTodo.due_marker == "last_session", _event_value(lambda event: event.c.event_date, Template.last_event_id)),
                    else_=None,
                ).label("resolved_due_date"),
                case(
                    (ProtocolTodo.due_event_id.is_not(None), due_event_title),  # K6
                    (ProtocolTodo.due_marker == "next_session", "nächste Sitzung"),
                    (ProtocolTodo.due_marker == "last_session", "letzte Sitzung"),
                    else_=None,
                ).label("resolved_due_label"),
                case(
                    (ProtocolTodo.due_marker == "next_session", _event_value(_shown_title, Template.next_event_id)),
                    else_=None,
                ).label("due_session_title"),
                SubmissionAssignment.title.label("submission_title"),
                Protocol.id.label("protocol_id"),
                Protocol.protocol_number.label("protocol_number"),
                Protocol.protocol_date.label("protocol_date"),
                Protocol.title.label("protocol_title"),
                Protocol.status.label("protocol_status"),
                ProtocolElementBlock.block_title_snapshot.label("block_title"),
            )
            .join(TodoStatus, TodoStatus.id == ProtocolTodo.todo_status_id)
            .outerjoin(Participant, Participant.id == ProtocolTodo.assigned_participant_id)
            .outerjoin(TaskPackageItem, TaskPackageItem.id == ProtocolTodo.task_package_item_id)
            .outerjoin(TaskPackage, TaskPackage.id == TaskPackageItem.task_package_id)
            .outerjoin(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
            .outerjoin(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .outerjoin(Protocol, Protocol.id == ProtocolElement.protocol_id)
            .outerjoin(Template, Template.id == Protocol.template_id)
            # Abgabe, die die Pendenz automatisch schliesst (Quelle «Abgabebox …»), nur im Mandanten der Pendenz
            .outerjoin(
                SubmissionAssignment,
                (SubmissionAssignment.id == ProtocolTodo.submission_assignment_id)
                & (SubmissionAssignment.tenant_id == ProtocolTodo.tenant_id),
            )
        ),

    def list_for_tenant(self, db: Session, tenant_id: int, skip: int = 0, limit: int = 100, *, todo_scope):
        """Alle Pendenzen des Mandanten, die ``todo_scope`` sehen darf (AccessService.todo_read_scope,
        app/services/todo_visibility.py - dieselbe Regel wie der Einzelabruf)."""
        query, *_ = self._base_todo_query()
        query = query.where(ProtocolTodo.tenant_id == tenant_id).where(
            ProtocolTodo.pending_delete.is_(False)
        ).where(todo_scope.clause()).order_by(
            ProtocolTodo.todo_status_id.asc(),
            Protocol.protocol_date.desc(),
            ProtocolTodo.sort_index.asc(),
        ).offset(skip).limit(limit)
        return db.execute(query).all()

    def list_for_user(self, db: Session, tenant_id: int, user_id: int, skip: int = 0, limit: int = 100, *, todo_scope):
        """Die ``user_id`` zugewiesenen Pendenzen («Meine Aufgaben»), zusätzlich gefiltert mit
        ``todo_scope`` (z. B. Pendenzen aus Protokollen erst, wenn das Protokoll lesbar ist)."""
        # Inline subquery avoids a separate round-trip to find the linked participant
        linked_participant_subq = (
            select(Participant.id)
            .where(Participant.id == user_id, Participant.tenant_id == tenant_id)
            .limit(1)
            .scalar_subquery()
        )
        query, *_ = self._base_todo_query()
        query = query.where(ProtocolTodo.tenant_id == tenant_id).where(
            ProtocolTodo.pending_delete.is_(False)
        ).where(
            or_(
                ProtocolTodo.assigned_user_id == user_id,
                _assigned_to_participant(linked_participant_subq),
            )
        ).where(todo_scope.clause()).order_by(
            ProtocolTodo.todo_status_id.asc(),
            Protocol.protocol_date.desc(),
            ProtocolTodo.sort_index.asc(),
        ).offset(skip).limit(limit)
        return db.execute(query).all()

    def list_for_protocol_block(self, db: Session, protocol_element_block_id: int):
        query, *_ = self._base_todo_query()
        query = query.where(
            ProtocolTodo.protocol_element_block_id == protocol_element_block_id,
            # Kinder einer Sammelpendenz sind keine eigenen Zeilen im Protokoll
            ProtocolTodo.parent_id.is_(None),
        ).order_by(ProtocolTodo.sort_index.asc(), ProtocolTodo.id.asc())
        return db.execute(query).all()

    def list_pending_for_protocol(self, db: Session, protocol_id: int, template_id: int, protocol_date, *, protocol_scope=None):
        """Session todos from strictly earlier protocols of the same template (all statuses).
        'Earlier' = older date, or same date with lower protocol ID."""
        query, *_ = self._base_todo_query()
        query = (
            query
            .where(
                Protocol.template_id == template_id,
                ProtocolElement.section_name_snapshot == "Sitzungsnotizen",
                ProtocolTodo.pending_delete.is_(False),
                ProtocolTodo.parent_id.is_(None),
                or_(
                    Protocol.protocol_date < protocol_date,
                    (Protocol.protocol_date == protocol_date) & (Protocol.id < protocol_id),
                ),
                protocol_scope_clause(protocol_scope),
            )
            .order_by(Protocol.protocol_date.desc(), ProtocolTodo.sort_index.asc())
        )
        return db.execute(query).all()

    def get(self, db: Session, todo_id: int) -> ProtocolTodo | None:
        return db.get(ProtocolTodo, todo_id)

    def get_by_public_id(self, db: Session, public_id: uuid.UUID, *, tenant_id: int) -> ProtocolTodo | None:
        return public_id_service.get_by_public_id(db, ProtocolTodo, public_id, tenant_id=tenant_id)

    def get_row(self, db: Session, todo_id: int):
        """Same joined shape as the list_* queries (status code, participant name, resolved
        due date/label, ...) but for exactly one todo - used to build a TodoListItem response
        right after create/update without re-listing (and potentially paginating past) the
        whole tenant."""
        query, *_ = self._base_todo_query()
        query = query.where(ProtocolTodo.id == todo_id)
        return db.execute(query).first()

    def next_sort_index(self, db: Session, protocol_element_block_id: int | None) -> int:
        if protocol_element_block_id is None:
            current = db.scalar(
                select(func.max(ProtocolTodo.sort_index)).where(ProtocolTodo.protocol_element_block_id.is_(None))
            )
        else:
            current = db.scalar(
                select(func.max(ProtocolTodo.sort_index)).where(
                    ProtocolTodo.protocol_element_block_id == protocol_element_block_id, ProtocolTodo.parent_id.is_(None),
                )
            )
        return 0 if current is None else int(current) + 1

    def participant_allowed_for_block(self, db: Session, protocol_element_block_id: int, participant_id: int) -> bool:
        """A participant may be assigned a todo only if they are a template member AND were
        an active member (joined_at/left_at) on the owning protocol's date - otherwise a
        long-departed participant could still be assigned, since template membership alone
        never expires. Standalone todos (protocol_element_block_id is None) are checked by
        the caller before this is ever reached, so Protocol.protocol_date is always resolvable
        here via the block's protocol."""
        statement = (
            select(func.count(TemplateParticipant.participant_id))
            .join(Protocol, Protocol.template_id == TemplateParticipant.template_id)
            .join(ProtocolElement, ProtocolElement.protocol_id == Protocol.id)
            .join(ProtocolElementBlock, ProtocolElementBlock.protocol_element_id == ProtocolElement.id)
            .join(Participant, Participant.id == TemplateParticipant.participant_id)
            .where(ProtocolElementBlock.id == protocol_element_block_id)
            .where(TemplateParticipant.participant_id == participant_id)
            .where(participant_eligible_on(Protocol.protocol_date))
        )
        return bool(db.scalar(statement))

    def event_allowed_for_block(self, db: Session, protocol_element_block_id: int, event_id: int) -> bool:
        statement = (
            select(func.count(Event.id))
            .join(Protocol, Protocol.tenant_id == Event.tenant_id)
            .join(ProtocolElement, ProtocolElement.protocol_id == Protocol.id)
            .join(ProtocolElementBlock, ProtocolElementBlock.protocol_element_id == ProtocolElement.id)
            .where(ProtocolElementBlock.id == protocol_element_block_id)
            .where(Event.id == event_id)
        )
        return bool(db.scalar(statement))

    def participant_allowed_for_tenant(self, db: Session, tenant_id: int, participant_id: int) -> bool:
        """Standalone-todo counterpart to participant_allowed_for_block() (audit D5/D6,
        2026-08-16): a standalone todo has no protocol_element_block_id, so there's no
        template/protocol context to check membership against - just that the participant
        belongs to the same tenant as the todo."""
        return bool(
            db.scalar(
                select(func.count(Participant.id)).where(
                    Participant.id == participant_id, Participant.tenant_id == tenant_id
                )
            )
        )

    def event_allowed_for_tenant(self, db: Session, tenant_id: int, event_id: int) -> bool:
        """Standalone-todo counterpart to event_allowed_for_block() - see
        participant_allowed_for_tenant() above."""
        return bool(
            db.scalar(select(func.count(Event.id)).where(Event.id == event_id, Event.tenant_id == tenant_id))
        )

    def user_allowed_for_tenant(self, db: Session, tenant_id: int, user_id: int) -> bool:
        """assigned_user_id is client-supplied and, unlike assigned_participant_id/
        due_event_id, was never validated at all - a writer could assign a todo to any
        app_user.id, including one that belongs to another tenant (audit finding,
        2026-08-25)."""
        return bool(db.scalar(select(func.count(AppUser.id)).where(AppUser.id == user_id, AppUser.tenant_id == tenant_id)))

    def tenant_id_for_block(self, db: Session, protocol_element_block_id: int) -> int | None:
        """Resolves a block-scoped todo's tenant via its owning protocol - block-scoped
        ProtocolTodo rows don't carry tenant_id themselves (only standalone ones do), so
        this is needed to validate assigned_user_id/closed_in_protocol_id against the
        correct tenant for both create_todo and update_todo."""
        return db.scalar(
            select(Protocol.tenant_id)
            .join(ProtocolElement, ProtocolElement.protocol_id == Protocol.id)
            .join(ProtocolElementBlock, ProtocolElementBlock.protocol_element_id == ProtocolElement.id)
            .where(ProtocolElementBlock.id == protocol_element_block_id)
        )

    def protocol_allowed_for_tenant(self, db: Session, tenant_id: int, protocol_id: int) -> bool:
        """closed_in_protocol_id is client-supplied and was never validated at all - a
        writer could close a todo "in" an arbitrary, potentially cross-tenant protocol_id
        (audit finding, 2026-08-25)."""
        return bool(
            db.scalar(
                select(func.count(Protocol.id)).where(Protocol.id == protocol_id, Protocol.tenant_id == tenant_id)
            )
        )

    def list_todo_blocks(self, db: Session, tenant_id: int):
        """Return all protocol-element blocks of type 'todo' for a tenant, ordered by protocol date desc."""
        return db.execute(
            select(
                ProtocolElementBlock.public_id.label("block_id"),
                ProtocolElementBlock.block_title_snapshot.label("block_title"),
                Protocol.public_id.label("protocol_id"),
                Protocol.protocol_number.label("protocol_number"),
                Protocol.title.label("protocol_title"),
                Protocol.protocol_date.label("protocol_date"),
                Protocol.id.label("protocol_internal_id"),
                Protocol.status.label("protocol_status"),
                Protocol.reading_circle_id.label("protocol_reading_circle_id"),
                Protocol.classification.label("protocol_classification"),
                Protocol.classification_min.label("protocol_classification_min"),
            )
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
            .join(ElementType, ElementType.id == ProtocolElementBlock.element_type_id)
            .where(Protocol.tenant_id == tenant_id)
            .where(ElementType.code == "todo")
            .order_by(Protocol.protocol_date.desc(), Protocol.id.desc())
        ).all()

    def create(self, db: Session, todo: ProtocolTodo) -> ProtocolTodo:
        db.add(todo)
        db.commit()
        db.refresh(todo)
        return todo

    def update(self, db: Session, todo: ProtocolTodo, values: dict) -> ProtocolTodo:
        for key, value in values.items():
            setattr(todo, key, value)
        db.add(todo)
        db.commit()
        db.refresh(todo)
        return todo

    def delete(self, db: Session, todo: ProtocolTodo) -> None:
        db.delete(todo)
        db.commit()
