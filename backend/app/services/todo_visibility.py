"""Sichtbarkeit von Pendenzen - EINE Regel für Listen (SQL) und Einzelabrufe (hocX 1.14).

Wer eine Pendenz sehen darf (immer nur im eigenen Mandanten):

- Pendenz aus einem Protokoll (``protocol_element_block_id`` gesetzt): nur, wenn das Protokoll
  lesbar ist (AccessService.protocol_read_scope; 1.12.2, Entscheid B-5 - ohne «Entwürfe ansehen»
  erst nach dem Abschluss, eingeschränkte Leser nur aus zugeordneten Protokollen, auch eigene).
- Pendenz ohne Protokoll (frei erstellt, Aufgabenpaket, Abgabe):
  - mit «Alle Pendenzen sehen» (``todos.read_all``) alle;
  - sonst nur, wenn die Person sie hauptverantwortlich oder mitverantwortlich trägt
    (``assigned_user_id``, ``assigned_participant_id``, ``protocol_todo_assignee``), sie erstellt hat
    (``created_by``), oder - automatisch erzeugt, ohne Ersteller - sie aus einer Abgabe stammt und die
    Person Abgaben verwalten darf (``submissions.manage``) bzw. aus einem Aufgabenpaket und die Person
    Aufgabenpakete verwalten darf (``templates.manage``; Nutzerentscheid 9.12.2026).

``TodoReadScope.clause()`` ist die SQL-Bedingung für jede Liste, Zählung und Statistik;
``can_read_todo`` prüft ein einzelnes Objekt mit genau derselben Bedingung (SELECT EXISTS), damit
Liste und Einzelabruf nie auseinanderlaufen. Schreiben bleibt strenger (eigene Rechteprüfung der
Schreibwege, SECURITY-RULES 1.2).

Sammelpendenz (Migration 0960): Kind-Pendenzen liegen im Protokollblock der Eltern-Pendenz und folgen
damit derselben Protokoll-Regel. Ohne Protokoll erweitert nur ``_personal_clause`` die Regel: wer die
Eltern-Pendenz erstellt hat, sieht auch alle Kinder. Die Eltern-Pendenz selbst hat keine
Verantwortlichen - wer nur ein Kind trägt, sieht sie nicht und erfährt über sein Kind nur die
Zahlen («3 von 8 erledigt», ``collective_total``/``collective_done``), nie Namen oder Status anderer.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import and_, exists, false, literal, or_, select, true
from sqlalchemy.orm import Session, aliased

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models.entities import Protocol, ProtocolElement, ProtocolElementBlock, ProtocolTodo, ProtocolTodoAssignee

# Status eines abgeschlossenen Protokolls (wie access_service.FINAL_PROTOCOL_STATUS; hier
# wiederholt, damit dieses Modul keinen Import-Zyklus mit access_service bildet).
_FINAL_PROTOCOL_STATUS = "abgeschlossen"


@dataclass(frozen=True)
class TodoReadScope:
    """Welche Pendenzen ein Konto sehen darf. Aufbauen nur über ``todo_read_scope``."""

    tenant_id: int | None
    user_id: int | None
    # "all": alle Protokolle des Mandanten; "assigned": nur protocol_ids; "final": nur
    # abgeschlossene; "none": keine (kein meetings.read)
    protocol_mode: str
    protocol_ids: frozenset[int] = frozenset()
    read_all: bool = False
    manages_submissions: bool = False
    manages_task_packages: bool = False

    @classmethod
    def whole_tenant(cls, tenant_id: int) -> TodoReadScope:
        """Alle Pendenzen eines Mandanten - nur für Systempfade ohne Person (Jobs, Tests), nie für
        Anfragen einer Person."""
        return cls(tenant_id=tenant_id, user_id=None, protocol_mode="all", read_all=True)

    @property
    def sees_everything(self) -> bool:
        """Alle Pendenzen des Mandanten (Statistik/Listen dürfen dann ohne Filter zählen)."""
        return self.tenant_id is not None and self.read_all and self.protocol_mode == "all"

    def _protocol_condition(self, protocol):
        if self.tenant_id is None or self.protocol_mode == "none":
            return false()
        if self.protocol_mode == "all":
            return protocol.tenant_id == self.tenant_id
        if self.protocol_mode == "assigned":
            if not self.protocol_ids:
                return false()
            return and_(protocol.tenant_id == self.tenant_id, protocol.id.in_(sorted(self.protocol_ids)))
        return and_(protocol.tenant_id == self.tenant_id, protocol.status == _FINAL_PROTOCOL_STATUS)

    def _protocol_readable(self, todo):
        """EXISTS über Block -> Element -> Protokoll mit eigenen Aliassen: unabhängig davon, ob die
        aufrufende Abfrage Protocol schon joint (keine ungewollte Korrelation)."""
        condition = self._protocol_condition(protocol := aliased(Protocol))
        block = aliased(ProtocolElementBlock)
        element = aliased(ProtocolElement)
        return exists(
            select(literal(1))
            .select_from(block)
            .join(element, element.id == block.protocol_element_id)
            .join(protocol, protocol.id == element.protocol_id)
            .where(block.id == todo.protocol_element_block_id, condition)
        )

    def _personal_clause(self, todo):
        """Persönlicher Bezug: zugewiesen (Haupt- oder Mitverantwortung) oder selbst erstellt.
        Seit 0108 sind Teilnehmende und Konten dieselbe ID."""
        uid = self.user_id
        if uid is None:
            return false()
        assignee = aliased(ProtocolTodoAssignee)
        parent = aliased(ProtocolTodo)
        return or_(
            todo.assigned_user_id == uid,
            todo.assigned_participant_id == uid,
            todo.created_by == uid,
            exists(select(literal(1)).select_from(assignee).where(assignee.protocol_todo_id == todo.id, assignee.participant_id == uid)),
            # Kind einer Sammelpendenz: wer die Eltern-Pendenz erstellt hat, sieht alle Kinder
            and_(
                todo.parent_id.is_not(None),
                exists(select(literal(1)).select_from(parent).where(parent.id == todo.parent_id, parent.created_by == uid)),
            ),
        )

    def _standalone_condition(self, todo):
        if self.read_all:
            return true()
        options = [self._personal_clause(todo)]
        # Automatisch erzeugte Pendenzen haben keinen Ersteller (Abgabe: SubmissionService,
        # Aufgabenpaket: TaskPackageService) - sie gehören denen, die die Quelle verwalten.
        if self.manages_submissions:
            options.append(and_(todo.created_by.is_(None), todo.submission_assignment_id.is_not(None)))
        if self.manages_task_packages:
            options.append(and_(todo.created_by.is_(None), todo.task_package_item_id.is_not(None)))
        return or_(*options)

    def clause(self, todo=ProtocolTodo):
        """SQL-Bedingung «Pendenz sichtbar» auf ``todo`` (ProtocolTodo oder ein Alias davon)."""
        if self.tenant_id is None:
            return false()
        if self.sees_everything:
            return todo.tenant_id == self.tenant_id
        return and_(
            todo.tenant_id == self.tenant_id,
            or_(
                and_(todo.protocol_element_block_id.is_(None), self._standalone_condition(todo)),
                and_(todo.protocol_element_block_id.is_not(None), self._protocol_readable(todo)),
            ),
        )


def todo_read_scope(db: Session, user: CurrentUser) -> TodoReadScope:
    """Sichtbarkeit für ``user`` aufbauen (Protokoll-Regel aus AccessService.protocol_read_scope)."""
    from app.services.access_service import AccessService

    tenant_id = user.current_tenant_id
    protocol_scope = AccessService().protocol_read_scope(db, user)
    if protocol_scope is None:
        mode, protocol_ids = "all", frozenset()
    else:
        mode, protocol_ids = protocol_scope.mode, protocol_scope.protocol_ids
    return TodoReadScope(
        tenant_id=tenant_id,
        user_id=user.user_id,
        protocol_mode=mode,
        protocol_ids=protocol_ids,
        read_all=user.can(P.TODOS_READ_ALL),
        manages_submissions=user.can(P.SUBMISSIONS_MANAGE),
        manages_task_packages=user.can(P.TEMPLATES_MANAGE),
    )


def can_read_todo(db: Session, scope: TodoReadScope, todo_id: int) -> bool:
    """Einzelprüfung mit derselben SQL-Bedingung wie die Listen."""
    return bool(db.scalar(select(exists(select(literal(1)).select_from(ProtocolTodo).where(ProtocolTodo.id == todo_id, scope.clause())))))


def visible_todo_ids(db: Session, scope: TodoReadScope, todo_ids) -> set[int]:
    """Teilmenge sichtbarer Pendenzen (für Nachfilter von Treffern aus anderen Quellen)."""
    ids = sorted({int(todo_id) for todo_id in todo_ids if todo_id is not None})
    if not ids:
        return set()
    return set(db.scalars(select(ProtocolTodo.id).where(ProtocolTodo.id.in_(ids), scope.clause())))
