"""Werkzeug «Pendenzen»: Liste (nur lesend, ohne Bussen, Namen je nach Maskierung)."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.claude_access.policy import Output, Principal
from app.claude_access.sources import protocols as protocol_source
from app.claude_access.sources import todos as source
from app.claude_access.tools.common import Cursor, Limit, TagText, next_cursor, offset_of
from app.claude_access.tools.registry import tool
from app.core.permissions import P

_STATUS_TEXT = {"open": "offen", "in_progress": "in Arbeit", "done": "erledigt", "cancelled": "abgebrochen"}


class TodosListInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["open", "done"] | None = None
    only_mine: bool = False
    due_before: date | None = None
    tag: TagText | None = None
    cursor: Cursor | None = None
    limit: Limit = 30


def _item(row, masker) -> dict:
    todo = row.ProtocolTodo
    due = row.resolved_due_date or todo.due_date

    def text(value: str | None) -> str | None:
        return masker.mask(value) if masker is not None and value else value

    return {
        "id": str(todo.public_id),
        "aufgabe": text(todo.task),
        "status": _STATUS_TEXT.get(row.todo_status_code or "", row.todo_status_code),
        "faellig": due.isoformat() if due else None,
        "faellig_text": text(row.resolved_due_label) if not due else None,
        "erledigt_am": todo.completed_at.date().isoformat() if todo.completed_at else None,
        "tags": [text(str(tag)) for tag in (todo.tags or [])],
        "protokoll": {"nummer": row.protocol_number, "datum": row.protocol_date.isoformat() if row.protocol_date else None}
        if row.protocol_number else None,
        "abschnitt": text(row.block_title),
        # Strukturierte Namen: mit Maskierung über die Personen-IDs als stabile Platzhalter («Person 1»,
        # dieselbe Nummer wie im Freitext) - nie über die Namen, sonst blieben kurze Namen («Li») stehen
        "zustaendig": [masker.label(person_id) for person_id in source.assignee_ids(row)] if masker is not None
        else source.assignee_names(row),
        # Teil einer Sammelpendenz: nur die Zahlen, nie Namen oder Status der anderen Personen
        "sammelpendenz": {"erledigt": getattr(row, "collective_done", None) or 0, "personen": getattr(row, "collective_total", None) or 0}
        if getattr(todo, "parent_id", None) is not None else None,
    }


@tool(
    name="todos_list", title="hocX: Pendenzen auflisten", area="todos", permission=P.MEETINGS_READ, input_model=TodosListInput,
    description=(
        "Listet Pendenzen (Aufgaben) des Vereins, die diese Verbindung freigibt: Aufgabe, Status, Fälligkeit, Tags, "
        "Protokoll (Nummer/Datum) und Zuständige (je nach Verbindung maskiert, «Person 1»). Bussen sind nie enthalten; "
        "Pendenzen aus Protokoll-Entwürfen ebenfalls nicht. Filter: status (open/done), only_mine, due_before (JJJJ-MM-TT), "
        "tag (bei Namensmaskierung nicht verfügbar). "
        "Mit cursor aus next_cursor weiterblättern."
    ),
)
def todos_list(db, principal: Principal, args: TodosListInput) -> Output:
    offset = offset_of(args.cursor)
    masked = principal.mask_names_for("todos")
    # Mit Namensmaskierung kein frei gewählter Tag-Filter: Tags können Namen enthalten, die Treffer
    # verrieten sonst, welche Pendenzen einen bestimmten Namen als Tag tragen (wie files_search, N1).
    # Die Tags der Verbindung gelten weiter.
    tag = None if masked else args.tag
    rows = source.list_todos(
        db, principal, source.ListArgs(status=args.status, only_mine=args.only_mine, due_before=args.due_before, tag=tag),
        offset=offset, limit=args.limit,
    )
    masker = protocol_source.masker(db, principal.tenant_id) if masked else None
    items = [_item(row, masker) for row in rows]
    data = {"pendenzen": items, "namen_maskiert": masked, "next_cursor": next_cursor(offset, args.limit, len(items))}
    if masked and args.tag:
        data["hinweis"] = "Der Tag-Filter ist bei Namensmaskierung nicht verfügbar; es wurden alle passenden Pendenzen geliefert."
    return Output(
        data=data,
        area="todos", items=[("todos", row.ProtocolTodo.public_id) for row in rows],
    )
