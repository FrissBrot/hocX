from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.orm import Session

from app.services.event_visibility import label_shown_everywhere
from app.models import Event

SYNC_TARGET_FIELDS: dict[str, tuple[str, ...]] = {
    "event": ("description", "program", "location", "spezial_text1", "spezial_text2", "spezial_text3"),
    "todo": ("task", "reference_link", "due_marker"),
}


def apply_text_sync(
    db: Session,
    *,
    tenant_id: int,
    repeat_source_type: str | None,
    repeat_source_id: int | None,
    sync_target_field: str | None,
    content: str,
    todo_writer: Callable[[int, str, str], None] | None = None,
) -> None:
    """Writes a "Pro Termin"/"Pro Todo" block's text content into the configured field of
    its linked Event/ProtocolTodo row. No-op unless a repeat source, target row and an
    allowlisted field for that source type are all present - protects against writing an
    arbitrary column if template configuration ever drifts (e.g. repeat_source switched
    away from event/todo after sync_target_field was already set).

    Also requires repeat_source_id to resolve to a row belonging to tenant_id (audit S9,
    2026-08-16): repeat_source_id comes from a block's configuration_snapshot_json, which a
    PATCH on the block can set freely - without this check, a cross-tenant repeat_source_id
    would write this block's text straight into a foreign tenant's Event/ProtocolTodo row.
    Not currently reachable end-to-end (both call sites already tenant-check upstream of
    here, see their own comments) - this closes the gap in the shared function itself so a
    future caller can't reintroduce it by skipping that upstream check.

    Pendenzen (1.14, Querreview): nie direkt per setattr - das umging Sichtbarkeit, Kind-Sperre der
    Sammelpendenz, Bussen-Neubewertung und Audit. Geschrieben wird nur über ``todo_writer(todo_id,
    field, content)`` der aufrufenden Person (linked_todo.write_linked_todo_field, derselbe Weg wie
    PATCH /protocol-todos/{id}); ohne ``todo_writer`` (Aufrufer ohne Person) nichts."""
    if not sync_target_field or repeat_source_id is None or repeat_source_type not in SYNC_TARGET_FIELDS:
        return
    if sync_target_field not in SYNC_TARGET_FIELDS[repeat_source_type]:
        return
    if repeat_source_type == "todo":
        if todo_writer is None or not (str(repeat_source_id).isascii() and str(repeat_source_id).isdigit()):
            return
        todo_writer(int(repeat_source_id), sync_target_field, content)
        return
    row = db.get(Event, repeat_source_id)
    if row is None or row.tenant_id != tenant_id:
        return
    # K6 (Security-Review P1): repeat_source_id ist per Block-PATCH frei setzbar - einen
    # vertraulichen Termin nie über einen Protokollblock ändern (die Person sieht ihn evtl. nicht)
    if not label_shown_everywhere(row):
        return
    setattr(row, sync_target_field, content)
    db.add(row)
