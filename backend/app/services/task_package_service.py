"""Aufgabenpakete: wiederkehrende Aufgaben pro Zyklus.

Ein Paket (z. B. "Sommerlager") ist einem oder mehreren Zyklen zugewiesen (task_package_cycle,
ab start_cycle_year). Für jeden Zyklus, in dem es gilt, entstehen aus seinen Aufgaben echte
Todos (protocol_todo ohne Protokollblock) - eine Instanz je Aufgabe und Wiederholung, eindeutig
über (task_package_item_id, cycle_config_id, cycle_year, occurrence_key).

Regeln:
- Erzeugt wird nur der *laufende* Zyklus eines Zyklus-Configs (beim Zuweisen, beim Ändern des
  Pakets, bei Listenänderungen und täglich im Job task_package_rollover - dieser legt beim
  Zykluswechsel die Instanzen des neuen Zyklus an).
- Verantwortliche kommen live aus der Liste (gleiche Form/Auflösung wie im Protokoll, siehe
  responsible_label_service). Weil nur der laufende Zyklus angefasst wird, bleiben Aufgaben
  vergangener Zyklen bei einer Listenänderung unverändert.
- Änderungen an Paket oder Liste gelten für offene Instanzen des laufenden Zyklus; erledigte
  oder abgebrochene Instanzen und von Hand geänderte Felder (overridden_fields) bleiben.
- Es wird nie automatisch gelöscht. Löschen nur explizit über remove_todos (Paket oder
  Zyklus-Zuweisung entfernen) mit Modus all/future/none.
- Termin abgesagt (Wiederholung "pro Termin"): noch offene Instanzen dieses Termins werden
  abgebrochen (keine Busse, keine Erinnerung), erledigte bleiben. Die Herkunft steht als Marker
  in overridden_fields (EVENT_CANCELLED_MARKER_PREFIX + bisheriger Status); wird der Termin
  wieder aktiviert, gehen genau diese Instanzen auf ihren vorherigen Status zurück. Ändert ein
  Mensch den Status danach von Hand, entfällt der Marker (mark_overrides) - von Hand
  abgebrochene Instanzen gehen nie automatisch wieder auf.
- Vorlauf (nur "pro Termin", recurrence_json.create_days_before = X): die Instanz eines Termins
  entsteht erst ab event_date - X Tagen (Schweizer Datum). Vorher legt kein Abgleich sie an; der
  tägliche Job und die Abgleiche nach Terminänderungen holen sie ab dem Stichtag nach. Massgebend
  ist das aktuelle Termindatum (verschobener Termin = neuer Stichtag). Bereits angelegte Instanzen
  werden wie bisher nachgeführt, nie gelöscht - auch wenn der Termin später wieder ausserhalb des
  Fensters liegt. Ausnahme zur Regel "nur der laufende Zyklus": Aufgaben mit Vorlauf berücksichtigen
  auch die Termine des *nächsten* Zyklus, deren Stichtag schon erreicht ist (Termin am 05.08.,
  Zykluswechsel am 01.08., 14 Tage Vorlauf: Pendenz am 22.07.). Die Instanz gehört zum Zyklusjahr
  ihres Termins (gleicher cycle_year/occurrence_key wie beim späteren regulären Abgleich), der
  Zykluswechsel legt sie also nicht doppelt an. start_cycle_year, Paketstatus und Feature-Gating
  gelten unverändert.
"""

from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Iterable

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.orm import Session

from app.core.error_log import record_system_error
from app.core.cycle_utils import cycle_bounds, format_cycle_name, get_cycle_year
from app.core.features_generated import F
from app.models import (
    CycleConfig,
    Event,
    ListDefinition,
    ListEntry,
    Participant,
    ProtocolTodo,
    ProtocolTodoAssignee,
    TaskPackage,
    TaskPackageCycle,
    TaskPackageItem,
    TenantFeature,
    TodoStatus,
)
from app.services import content_access
from app.services.responsible_label_service import _resolve_ids_for_assignments
from app.services.event_categories import HOLIDAY_CATEGORY_ID
from app.core.lock_ids import TASK_PACKAGE_SYNC_LOCK_NAMESPACE

_logger = logging.getLogger(__name__)

# Felder, die das Paket in seinen Instanzen pflegt. Ein Feld, das von Hand geändert wurde,
# landet in protocol_todo.overridden_fields und wird danach nicht mehr überschrieben.
MANAGED_FIELDS = ("task", "reference_link", "tags", "due_date", "assignees")
_CLOSED_STATUS_CODES = ("done", "cancelled")

# Marker in protocol_todo.overridden_fields: Instanz wurde durch die Absage ihres Termins
# abgebrochen; dahinter der Status-Code davor ("event_cancelled:open"). Kein Paket-Feld, wird von
# _sync_item also nie als Überschreibung gelesen.
EVENT_CANCELLED_MARKER_PREFIX = "event_cancelled:"
_OPEN_STATUS_CODES = ("open", "in_progress")

# Transaktions-Lock je Paket für den Abgleich. Andere Namensräume: upload_lock (909100001),
# submission_service (909100002), protocol_service (909100011).


@dataclass(frozen=True)
class Occurrence:
    key: str
    anchor: date


# ---------------------------------------------------------------------------
# Reine Berechnungen (ohne DB, ausser Termin-Abfrage)
# ---------------------------------------------------------------------------


def _swiss_today() -> date:
    from app.services.todo_fine_service import today as swiss_today

    return swiss_today()


def current_cycle_year(cycle_config: CycleConfig, today: date | None = None) -> int:
    # Schweizer Datum: der Zykluswechsel um 00:30 Ortszeit gehört schon zum neuen Jahr
    return get_cycle_year(today or _swiss_today(), cycle_config.reset_month, cycle_config.reset_day)


def cycle_label(cycle_config: CycleConfig, cycle_year: int) -> str:
    return format_cycle_name(cycle_config.name_pattern, cycle_year)


def _clamped(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def recurrence_event_tags(recurrence: dict[str, Any] | None) -> list[str]:
    """Termin-Tags einer Wiederholung "pro Termin" (bereinigt, ohne Duplikate). Liest event_tags,
    für nicht migrierte Altdaten auch das frühere einzelne event_tag."""
    recurrence = recurrence or {}
    raw = recurrence.get("event_tags")
    values: list[Any] = list(raw) if isinstance(raw, list) else []
    legacy = recurrence.get("event_tag")
    if isinstance(legacy, str):
        values.append(legacy)
    result: list[str] = []
    for value in values:
        tag = value.strip() if isinstance(value, str) else ""
        if tag and tag not in result:
            result.append(tag)
    return result


def occurrences_for(
    db: Session, item: TaskPackageItem, *, tenant_id: int, cycle_config: CycleConfig, cycle_year: int
) -> list[Occurrence]:
    start, end = cycle_bounds(cycle_year, cycle_config.reset_month, cycle_config.reset_day)
    recurrence = item.recurrence_json or {}
    kind = recurrence.get("type") or "once"
    if kind == "monthly":
        day = int(recurrence.get("day_of_month") or 1)
        result = []
        year, month = start.year, start.month
        while date(year, month, 1) <= end:
            candidate = _clamped(year, month, day)
            if start <= candidate <= end:
                result.append(Occurrence(candidate.isoformat(), candidate))
            month += 1
            if month > 12:
                year, month = year + 1, 1
        return result
    if kind == "weekly":
        weekday = int(recurrence.get("weekday") or 0)
        current = start + timedelta(days=(weekday - start.weekday()) % 7)
        result = []
        while current <= end:
            result.append(Occurrence(current.isoformat(), current))
            current += timedelta(days=7)
        return result
    if kind == "events":
        tags = recurrence_event_tags(recurrence)
        if not tags:
            return []
        # Ein Termin hat genau einen Tag: jeder passende Termin ist genau eine Instanz (event:<id>),
        # auch wenn die Aufgabe mehrere Tags nennt.
        events = db.execute(
            select(Event.id, Event.event_date)
            .where(
                Event.tenant_id == tenant_id,
                Event.tag.in_(tags),
                Event.is_cancelled.is_(False),
                Event.event_category_id != HOLIDAY_CATEGORY_ID,
                Event.event_date >= start,
                Event.event_date <= end,
            )
            .order_by(Event.event_date, Event.id)
        ).all()
        return [Occurrence(f"event:{row.id}", row.event_date) for row in events]
    return [Occurrence("once", start)]


def create_lead_days(item: TaskPackageItem) -> int | None:
    """Vorlauf einer Wiederholung "pro Termin" in Tagen, None = ohne Vorlauf."""
    recurrence = item.recurrence_json or {}
    if recurrence.get("type") != "events":
        return None
    lead = recurrence.get("create_days_before")
    # Das Schema lässt nur int 0..3650 zu; alles andere (Altdaten, Handarbeit in der DB) heisst
    # "kein Vorlauf" wie bisher, statt den Abgleich des ganzen Pakets scheitern zu lassen.
    if isinstance(lead, bool) or not isinstance(lead, int) or lead < 0:
        return None
    return min(lead, 3650)


def create_date_for(item: TaskPackageItem, occurrence: Occurrence) -> date | None:
    """Ab wann die Instanz einer Wiederholung "pro Termin" mit Vorlauf entstehen darf (Termindatum
    minus create_days_before). None = ohne Vorlauf, entsteht sofort beim Abgleich."""
    lead = create_lead_days(item)
    return None if lead is None else occurrence.anchor - timedelta(days=lead)


def due_date_for(item: TaskPackageItem, occurrence: Occurrence, *, cycle_config: CycleConfig, cycle_year: int) -> date | None:
    rule = item.due_rule_json or {}
    kind = rule.get("type") or "none"
    if kind == "offset":
        return occurrence.anchor + timedelta(days=int(rule.get("offset_days") or 0))
    if kind == "fixed":
        start, end = cycle_bounds(cycle_year, cycle_config.reset_month, cycle_config.reset_day)
        month, day = int(rule.get("month") or 1), int(rule.get("day") or 1)
        for year in (start.year, start.year + 1):
            candidate = _clamped(year, month, day)
            if start <= candidate <= end:
                return candidate
        return None
    return None


def resolve_assignee_ids(db: Session, item: TaskPackageItem, *, tenant_id: int) -> list[int]:
    """Verantwortliche einer Aufgabe, live aus den verknüpften Listenzeilen. Nur Personen des
    eigenen Mandanten - responsible_json wird zwar beim Speichern geprüft, eine Listenzeile kann
    sich danach aber ändern."""
    ids = _resolve_ids_for_assignments(item.responsible_json, live=True, db=db, tenant_id=tenant_id)
    if not ids:
        return []
    allowed = set(
        db.scalars(select(Participant.id).where(Participant.id.in_(ids), Participant.tenant_id == tenant_id))
    )
    return [pid for pid in ids if pid in allowed]


# ---------------------------------------------------------------------------
# Instanzen erzeugen und nachführen
# ---------------------------------------------------------------------------


def _status_ids(db: Session) -> tuple[int, set[int]]:
    rows = db.execute(select(TodoStatus.id, TodoStatus.code)).all()
    open_id = next((row.id for row in rows if row.code == "open"), 1)
    closed = {row.id for row in rows if row.code in _CLOSED_STATUS_CODES}
    return open_id, closed


def set_todo_assignees(db: Session, todo: ProtocolTodo, participant_ids: list[int]) -> None:
    """Setzt alle Verantwortlichen eines Todos. Die erste Person steht zusätzlich in
    assigned_participant_id (bestehende Anzeigen/Filter lesen nur dieses Feld)."""
    db.execute(delete(ProtocolTodoAssignee).where(ProtocolTodoAssignee.protocol_todo_id == todo.id))
    for index, participant_id in enumerate(participant_ids):
        db.add(ProtocolTodoAssignee(protocol_todo_id=todo.id, participant_id=participant_id, sort_index=index))
    todo.assigned_participant_id = participant_ids[0] if participant_ids else None
    # Sessions laufen mit autoflush=False - spätere Abfragen in derselben Transaktion sollen
    # die neuen Zeilen sehen.
    db.flush()


def todo_assignee_ids(db: Session, todo_id: int) -> list[int]:
    return list(
        db.scalars(
            select(ProtocolTodoAssignee.participant_id)
            .where(ProtocolTodoAssignee.protocol_todo_id == todo_id)
            .order_by(ProtocolTodoAssignee.sort_index, ProtocolTodoAssignee.participant_id)
        )
    )


def _sync_item(
    db: Session,
    item: TaskPackageItem,
    *,
    tenant_id: int,
    cycle_config: CycleConfig,
    cycle_year: int,
    open_status_id: int,
    closed_status_ids: set[int],
    today: date,
) -> tuple[int, int]:
    occurrences = occurrences_for(db, item, tenant_id=tenant_id, cycle_config=cycle_config, cycle_year=cycle_year)
    existing = {
        todo.occurrence_key: todo
        for todo in db.scalars(
            select(ProtocolTodo).where(
                ProtocolTodo.task_package_item_id == item.id,
                ProtocolTodo.cycle_config_id == cycle_config.id,
                ProtocolTodo.cycle_year == cycle_year,
            )
        )
    }
    assignees = resolve_assignee_ids(db, item, tenant_id=tenant_id)
    created = updated = 0
    for occurrence in occurrences:
        values: dict[str, Any] = {
            "task": item.task,
            "reference_link": item.reference_link,
            "tags": list(item.tags or []),
            "due_date": due_date_for(item, occurrence, cycle_config=cycle_config, cycle_year=cycle_year),
        }
        todo = existing.get(occurrence.key)
        if todo is None:
            create_date = create_date_for(item, occurrence)
            if create_date is not None and today < create_date:
                continue  # Vorlauf noch nicht erreicht: entsteht später (Job/Terminänderung)
            todo = ProtocolTodo(
                tenant_id=tenant_id,
                protocol_element_block_id=None,
                sort_index=0,
                todo_status_id=open_status_id,
                task_package_item_id=item.id,
                cycle_config_id=cycle_config.id,
                cycle_year=cycle_year,
                occurrence_key=occurrence.key,
                overridden_fields=[],
                **values,
            )
            db.add(todo)
            db.flush()
            set_todo_assignees(db, todo, assignees)
            _notify_assignees(db, todo, assignees)
            created += 1
            continue
        if todo.todo_status_id in closed_status_ids or todo.pending_delete:
            continue
        overridden = set(todo.overridden_fields or [])
        changed = False
        for field, value in values.items():
            if field in overridden or getattr(todo, field) == value:
                continue
            setattr(todo, field, value)
            changed = True
        if _clear_foreign_due(todo, overridden):
            changed = True
        if "assignees" not in overridden and (previous := todo_assignee_ids(db, todo.id)) != assignees:
            set_todo_assignees(db, todo, assignees)
            _notify_assignees(db, todo, [pid for pid in assignees if pid not in previous])
            changed = True
        if changed:
            db.add(todo)
            updated += 1
    return created, updated


def _notify_assignees(db: Session, todo: ProtocolTodo, participant_ids: list[int]) -> None:
    """Neue Paket-Aufgaben melden (gebündelt, app/notifications/todos.py)."""
    from app.notifications import todos as todo_notifications

    todo_notifications.on_assignees_added(db, todo, participant_ids)


def _clear_foreign_due(todo: ProtocolTodo, overridden: set[str]) -> bool:
    """Eine Paket-Instanz hat ihre Fälligkeit immer als Datum. Ein von Hand gesetzter Termin oder
    Sitzungsmarker gilt als Überschreibung der Fälligkeit (siehe mark_overrides); ohne diese
    Überschreibung werden Reste davon entfernt."""
    if "due_date" in overridden or (todo.due_event_id is None and todo.due_marker is None):
        return False
    todo.due_event_id = None
    todo.due_marker = None
    return True


def sync_package_cycle(db: Session, package: TaskPackage, package_cycle: TaskPackageCycle, *, today: date | None = None) -> tuple[int, int]:
    """Erzeugt/aktualisiert die Instanzen des laufenden Zyklus, bei Aufgaben mit Vorlauf auch die
    schon fälligen Termin-Instanzen des nächsten Zyklus. Kein Commit."""
    if not package.is_active:
        return 0, 0
    cycle_config = db.get(CycleConfig, package_cycle.cycle_config_id)
    if cycle_config is None:
        return 0, 0
    today = today or _swiss_today()
    current = current_cycle_year(cycle_config, today)
    items = _items(db, package.id)
    # (Zyklusjahr, Aufgaben): der laufende Zyklus mit allen Aufgaben, der nächste nur mit den
    # Aufgaben mit Vorlauf - deren Termine kurz nach dem Wechsel sollen schon vorher entstehen.
    targets = []
    if current >= package_cycle.start_cycle_year:
        targets.append((current, items))
    lead_items = [item for item in items if create_lead_days(item) is not None]
    if lead_items and current + 1 >= package_cycle.start_cycle_year:
        targets.append((current + 1, lead_items))
    if not targets:
        return 0, 0
    open_status_id, closed_status_ids = _status_ids(db)
    created = updated = 0
    for cycle_year, cycle_items in targets:
        for item in cycle_items:
            c, u = _sync_item(
                db,
                item,
                tenant_id=package.tenant_id,
                cycle_config=cycle_config,
                cycle_year=cycle_year,
                open_status_id=open_status_id,
                closed_status_ids=closed_status_ids,
                today=today,
            )
            created += c
            updated += u
    return created, updated


def _lock_package(db: Session, package: TaskPackage) -> None:
    """Paketsperre bis zum Ende der Transaktion (Abgleich, Löschen und Zyklus lösen schliessen sich aus)."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(:ns, :package_id)"),
        {"ns": TASK_PACKAGE_SYNC_LOCK_NAMESPACE, "package_id": package.id},
    )


def sync_package(db: Session, package: TaskPackage, *, today: date | None = None, commit: bool = True) -> tuple[int, int]:
    # Zwei gleichzeitige Abgleiche desselben Pakets (z. B. zwei Terminänderungen mit demselben
    # Tag) legten sonst beide dieselbe Instanz an: der zweite scheiterte am Unique-Index
    # uq_protocol_todo_package_occurrence und rollte seinen ganzen Abgleich zurück. Mit dem
    # Lock wartet er und sieht danach (READ COMMITTED) die Instanzen des ersten.
    _lock_package(db, package)
    created = updated = 0
    for package_cycle in _package_cycles(db, package.id):
        c, u = sync_package_cycle(db, package, package_cycle, today=today)
        created += c
        updated += u
    if commit:
        db.commit()
    return created, updated


def sync_packages_for_list(db: Session, *, tenant_id: int, list_definition_id: int, today: date | None = None) -> int:
    """Nach einer Listenänderung: alle Pakete, deren Aufgaben diese Liste verwenden, für den
    laufenden Zyklus neu auflösen. Vergangene Zyklen bleiben unberührt."""
    packages = db.scalars(
        select(TaskPackage)
        .join(TaskPackageItem, TaskPackageItem.task_package_id == TaskPackage.id)
        .where(
            TaskPackage.tenant_id == tenant_id,
            TaskPackage.is_active.is_(True),
            TaskPackageItem.responsible_json.contains([{"list_definition_id": list_definition_id}]),
        )
        .distinct()
        .order_by(TaskPackage.id)  # feste Lock-Reihenfolge (sync_package), sonst Deadlock möglich
    ).all()
    for package in packages:
        sync_package(db, package, today=today, commit=False)
    db.commit()
    return len(packages)


def sync_packages_for_event_tags(db: Session, *, tenant_id: int, tags: Iterable[str | None], today: date | None = None) -> int:
    """Nach Anlegen/Ändern eines Termins: Pakete mit Wiederholung "pro Termin" für einen dieser
    Tags nachführen, damit die Aufgabe für den neuen Termin sofort entsteht (bzw. beim Tag-Wechsel
    beim alten Tag wegfällt). Jedes Paket genau einmal, auch wenn mehrere Tags passen."""
    wanted: list[str] = []
    for tag in tags:
        if tag and tag not in wanted:
            wanted.append(tag)
    if not wanted:
        return 0
    # JSONB-Enthaltensein je Tag (gebundene Parameter): {"event_tags": ["A"]} ist in ["A", "B"] enthalten.
    # Altdaten mit einzelnem event_tag (vor Migration 0485) zählen ebenfalls.
    conditions = []
    for tag in wanted:
        conditions.append(TaskPackageItem.recurrence_json.contains({"type": "events", "event_tags": [tag]}))
        conditions.append(TaskPackageItem.recurrence_json.contains({"type": "events", "event_tag": tag}))
    packages = db.scalars(
        select(TaskPackage)
        .join(TaskPackageItem, TaskPackageItem.task_package_id == TaskPackage.id)
        .where(
            TaskPackage.tenant_id == tenant_id,
            TaskPackage.is_active.is_(True),
            or_(*conditions),
        )
        .distinct()
        .order_by(TaskPackage.id)  # feste Lock-Reihenfolge (sync_package), sonst Deadlock möglich
    ).all()
    for package in packages:
        sync_package(db, package, today=today, commit=False)
    db.commit()
    return len(packages)


def sync_packages_for_event_tag(db: Session, *, tenant_id: int, tag: str | None, today: date | None = None) -> None:
    """Ein einzelner Tag (ältere Aufrufer), siehe sync_packages_for_event_tags."""
    sync_packages_for_event_tags(db, tenant_id=tenant_id, tags=[tag], today=today)


def sync_packages_after_change(
    db: Session,
    *,
    tenant_id: int,
    list_definition_id: int | None = None,
    event_tag: str | None = None,
    event_tags: Iterable[str | None] | None = None,
) -> None:
    """Best-Effort-Nachführen nach einer Listen- oder Terminänderung aus einer Route heraus.
    Die eigentliche Änderung ist dann bereits gespeichert und soll nicht scheitern, nur weil das
    Nachführen scheitert (der tägliche Job holt es nach) - der Fehler wird aber zentral erfasst.
    Wie run_due_task_packages nur mit gebuchtem Feature: nach einem Downgrade (nur lesen) bleiben
    bestehende Pendenzen, durch neue Termine/Listeneinträge entstehen aber keine neuen."""
    try:
        booked = db.scalar(
            select(TenantFeature.tenant_id).where(
                TenantFeature.tenant_id == tenant_id,
                TenantFeature.feature_code == F.TASK_PACKAGES,
                TenantFeature.access == "full",
            )
        )
        if booked is None:
            return
        if list_definition_id is not None:
            sync_packages_for_list(db, tenant_id=tenant_id, list_definition_id=list_definition_id)
        tags = [event_tag, *(event_tags or [])]
        if any(tags):
            sync_packages_for_event_tags(db, tenant_id=tenant_id, tags=tags)
    except Exception as exc:
        db.rollback()
        record_system_error(db, exc=exc, tenant_id=tenant_id)


def run_due_task_packages(db: Session, *, today: date | None = None) -> dict[str, int]:
    """Täglicher Job task_package_rollover: legt beim Zykluswechsel die Instanzen des neuen
    Zyklus an und ergänzt neue Wiederholungen (z. B. neu erfasste Termine) sowie Termin-Instanzen,
    deren Vorlauf (create_days_before) heute erreicht ist. Läuft einmal pro Tag (Intervall ab
    Start, nicht zu fester Uhrzeit): eine Instanz entsteht so spätestens am Tag nach ihrem
    Stichtag, bei einer Terminänderung sofort. Idempotent."""
    created = updated = packages = failed = 0
    # Nur Mandanten mit gebuchtem Feature; nach einem Downgrade (nur lesen) bleiben die
    # bestehenden Pendenzen, es entstehen aber keine neuen (permissions/features.json).
    booked = select(TenantFeature.tenant_id).where(TenantFeature.feature_code == F.TASK_PACKAGES, TenantFeature.access == "full")
    package_ids = list(db.execute(
        select(TaskPackage.id, TaskPackage.tenant_id)
        .where(TaskPackage.is_active.is_(True), TaskPackage.tenant_id.in_(booked))
        .order_by(TaskPackage.id)
    ))
    for package_id, tenant_id in package_ids:
        # Ein fehlerhaftes Paket darf die übrigen nicht blockieren - Fehler landet trotzdem
        # in system_error_log (der Loop selbst sähe ihn nicht mehr).
        try:
            package = db.get(TaskPackage, package_id)
            if package is None:
                continue
            c, u = sync_package(db, package, today=today, commit=True)
        except Exception as exc:
            db.rollback()
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            failed += 1
            continue
        created += c
        updated += u
        packages += 1
    if failed:
        raise RuntimeError(f"{failed} Aufgabenpaket(e) konnten nicht nachgeführt werden")
    return {"packages": packages, "created": created, "updated": updated}


# ---------------------------------------------------------------------------
# Löschen / Lösen
# ---------------------------------------------------------------------------


def remove_todos(
    db: Session,
    package: TaskPackage,
    *,
    mode: str,
    cycle_config_id: int | None = None,
    today: date | None = None,
    dry_run: bool = False,
) -> tuple[int, int]:
    """dry_run: nur zählen, nichts löschen (Vorschau im Löschdialog).
    Entfernt die Instanzen eines Pakets (optional nur eines Zyklus):
    - all: alle Instanzen löschen
    - future: nur Instanzen ab dem nächsten Zyklus löschen (laufender und vergangene bleiben)
    - none: nichts löschen
    Gibt (gelöscht, behalten) zurück. Kein Commit."""
    if mode not in ("all", "future", "none"):
        raise ValueError("Unbekannter Löschmodus")
    item_ids = select(TaskPackageItem.id).where(TaskPackageItem.task_package_id == package.id)
    conditions = [ProtocolTodo.task_package_item_id.in_(item_ids)]
    if cycle_config_id is not None:
        conditions.append(ProtocolTodo.cycle_config_id == cycle_config_id)
    todos = db.scalars(select(ProtocolTodo).where(*conditions)).all()
    current_years: dict[int, int] = {}
    deleted = 0
    for todo in todos:
        remove = mode == "all"
        if mode == "future" and todo.cycle_config_id is not None and todo.cycle_year is not None:
            if todo.cycle_config_id not in current_years:
                cycle_config = db.get(CycleConfig, todo.cycle_config_id)
                current_years[todo.cycle_config_id] = current_cycle_year(cycle_config, today) if cycle_config else 0
            remove = todo.cycle_year > current_years[todo.cycle_config_id]
        if remove:
            if not dry_run:
                db.delete(todo)
            deleted += 1
    return deleted, len(todos) - deleted


def removal_impact(db: Session, package: TaskPackage, *, cycle_config_id: int | None = None, today: date | None = None) -> dict[str, tuple[int, int]]:
    """{modus: (gelöscht, behalten)} für alle Löschmodi, ohne etwas zu löschen."""
    return {
        mode: remove_todos(db, package, mode=mode, cycle_config_id=cycle_config_id, today=today, dry_run=True)
        for mode in ("all", "future", "none")
    }


def delete_package(db: Session, package: TaskPackage, *, mode: str, today: date | None = None) -> tuple[int, int]:
    # Läuft gleichzeitig ein Abgleich, bliebe dessen frische Instanz sonst als normale Pendenz übrig
    _lock_package(db, package)
    deleted, kept = remove_todos(db, package, mode=mode, today=today)
    db.flush()
    # Behaltene Instanzen werden zu normalen Todos (FK ON DELETE SET NULL).
    db.delete(package)
    db.commit()
    return deleted, kept


def unassign_cycle(db: Session, package: TaskPackage, package_cycle: TaskPackageCycle, *, mode: str, today: date | None = None) -> tuple[int, int]:
    _lock_package(db, package)
    deleted, kept = remove_todos(db, package, mode=mode, cycle_config_id=package_cycle.cycle_config_id, today=today)
    # Behaltene Instanzen dieses Zyklus vom Paket lösen, sonst würden sie bei einer erneuten
    # Zuweisung wieder vom Paket überschrieben.
    item_ids = select(TaskPackageItem.id).where(TaskPackageItem.task_package_id == package.id)
    db.execute(
        update(ProtocolTodo)
        .where(ProtocolTodo.task_package_item_id.in_(item_ids), ProtocolTodo.cycle_config_id == package_cycle.cycle_config_id)
        .values(task_package_item_id=None)
        .execution_options(synchronize_session=False)
    )
    db.delete(package_cycle)
    db.commit()
    return deleted, kept


# ---------------------------------------------------------------------------
# Lesen
# ---------------------------------------------------------------------------


def _items(db: Session, package_id: int) -> list[TaskPackageItem]:
    return list(
        db.scalars(
            select(TaskPackageItem)
            .where(TaskPackageItem.task_package_id == package_id)
            .order_by(TaskPackageItem.sort_index, TaskPackageItem.id)
        )
    )


def _package_cycles(db: Session, package_id: int) -> list[TaskPackageCycle]:
    return list(
        db.scalars(select(TaskPackageCycle).where(TaskPackageCycle.task_package_id == package_id).order_by(TaskPackageCycle.id))
    )


def list_items(db: Session, package_id: int) -> list[TaskPackageItem]:
    return _items(db, package_id)


def list_package_cycles(db: Session, package_id: int) -> list[TaskPackageCycle]:
    return _package_cycles(db, package_id)


def todo_counts(db: Session, package_ids: Iterable[int]) -> dict[int, tuple[int, int]]:
    """{package_id: (offen, gesamt)} der verknüpften Instanzen."""
    ids = list(package_ids)
    if not ids:
        return {}
    _, closed = _status_ids(db)
    rows = db.execute(
        select(
            TaskPackageItem.task_package_id,
            func.count(ProtocolTodo.id),
            func.count(ProtocolTodo.id).filter(ProtocolTodo.todo_status_id.not_in(closed or {-1})),
        )
        .join(ProtocolTodo, ProtocolTodo.task_package_item_id == TaskPackageItem.id)
        .where(TaskPackageItem.task_package_id.in_(ids))
        .group_by(TaskPackageItem.task_package_id)
    ).all()
    return {row[0]: (row[2], row[1]) for row in rows}


def next_due(db: Session, package_ids: Iterable[int], *, today: date | None = None) -> dict[int, tuple[date, str]]:
    """{package_id: (Fälligkeit, Aufgabe)} der frühesten Fälligkeit ab heute unter den offenen
    Instanzen - eine Abfrage für alle Pakete."""
    ids = list(package_ids)
    if not ids:
        return {}
    today = today or _swiss_today()
    _, closed = _status_ids(db)
    rows = db.execute(
        select(TaskPackageItem.task_package_id, ProtocolTodo.due_date, ProtocolTodo.task)
        .join(ProtocolTodo, ProtocolTodo.task_package_item_id == TaskPackageItem.id)
        .where(
            TaskPackageItem.task_package_id.in_(ids),
            ProtocolTodo.todo_status_id.not_in(closed or {-1}),
            ProtocolTodo.pending_delete.is_(False),
            ProtocolTodo.due_date.is_not(None),
            ProtocolTodo.due_date >= today,
        )
        .distinct(TaskPackageItem.task_package_id)
        .order_by(TaskPackageItem.task_package_id, ProtocolTodo.due_date, TaskPackageItem.sort_index, ProtocolTodo.id)
    ).all()
    return {row[0]: (row[1], row[2]) for row in rows}


def event_tag_summary(db: Session, *, tenant_id: int, today: date | None = None, scope=None) -> list[dict[str, Any]]:
    """Termin-Tags des Mandanten mit Anzahl Termine und nächstem Termin (ohne abgesagte und
    Ferien/Feiertage) - für die Tag-Auswahl und den Hinweis «Termin-Tag fehlt». ``scope``
    (``EventReadScope`` der Person): nur sichtbare Termine zählen (K7)."""
    today = today or _swiss_today()
    rows = db.execute(
        select(
            Event.tag,
            func.count(Event.id),
            func.min(Event.event_date).filter(Event.event_date >= today),
        )
        .where(
            Event.tenant_id == tenant_id,
            Event.tag.is_not(None),
            Event.tag != "",
            Event.is_cancelled.is_(False),
            Event.event_category_id != HOLIDAY_CATEGORY_ID,
            *((scope.clause(),) if scope is not None else ()),
        )
        .group_by(Event.tag)
        .order_by(Event.tag)
    ).all()
    return [{"tag": row[0], "event_count": int(row[1]), "next_date": row[2]} for row in rows]


def preview(
    db: Session, package: TaskPackage, *, cycle_config: CycleConfig, cycle_year: int, today: date | None = None
) -> list[dict[str, Any]]:
    """Was im angegebenen Zyklus entstehen würde - mit den Verantwortlichen, wie sie heute in
    der Liste stehen. create_date: ab wann eine Instanz mit Vorlauf entsteht; scheduled: noch nicht
    angelegt, weil der Vorlauf heute noch nicht erreicht ist."""
    today = today or _swiss_today()
    entries: list[dict[str, Any]] = []
    for item in _items(db, package.id):
        assignee_ids = resolve_assignee_ids(db, item, tenant_id=package.tenant_id)
        names_by_id = dict(
            db.execute(select(Participant.id, Participant.display_name).where(Participant.id.in_(assignee_ids or [-1]))).all()
        )
        existing_keys = set(
            db.scalars(
                select(ProtocolTodo.occurrence_key).where(
                    ProtocolTodo.task_package_item_id == item.id,
                    ProtocolTodo.cycle_config_id == cycle_config.id,
                    ProtocolTodo.cycle_year == cycle_year,
                )
            )
        )
        for occurrence in occurrences_for(db, item, tenant_id=package.tenant_id, cycle_config=cycle_config, cycle_year=cycle_year):
            exists = occurrence.key in existing_keys
            create_date = create_date_for(item, occurrence)
            entries.append(
                {
                    "item": item,
                    "occurrence": occurrence,
                    "due_date": due_date_for(item, occurrence, cycle_config=cycle_config, cycle_year=cycle_year),
                    "assignee_names": [names_by_id[pid] for pid in assignee_ids if pid in names_by_id],
                    "exists": exists,
                    "create_date": create_date,
                    "scheduled": not exists and create_date is not None and today < create_date,
                }
            )
    entries.sort(key=lambda entry: (entry["occurrence"].anchor, entry["item"].sort_index))
    return entries


# ---------------------------------------------------------------------------
# Überschreibungen aus der normalen Todo-Bearbeitung
# ---------------------------------------------------------------------------

_OVERRIDE_FIELD_MAP = {
    "task": "task",
    "reference_link": "reference_link",
    "tags": "tags",
    "due_date": "due_date",
    "due_event_id": "due_date",
    "due_marker": "due_date",
    "assigned_participant_id": "assignees",
}


def mark_overrides(todo: ProtocolTodo, changed_fields: Iterable[str]) -> None:
    """Merkt sich, welche Paket-Felder ein Mensch an dieser Instanz geändert hat."""
    if todo.task_package_item_id is None:
        return
    overridden = list(todo.overridden_fields or [])
    for field in changed_fields:
        if field == "todo_status_id":
            # Status von Hand geändert: die Absage des Termins ist nicht mehr der Grund des
            # Abbruchs, ein Wiederaktivieren des Termins öffnet die Instanz nicht mehr.
            overridden = [entry for entry in overridden if not str(entry).startswith(EVENT_CANCELLED_MARKER_PREFIX)]
        managed = _OVERRIDE_FIELD_MAP.get(field)
        if managed and managed not in overridden:
            overridden.append(managed)
    todo.overridden_fields = overridden


# ---------------------------------------------------------------------------
# Termin abgesagt / wieder aktiviert
# ---------------------------------------------------------------------------


def _event_cancel_marker(todo: ProtocolTodo) -> str | None:
    return next((str(entry) for entry in (todo.overridden_fields or []) if str(entry).startswith(EVENT_CANCELLED_MARKER_PREFIX)), None)


def apply_event_cancellation(db: Session, event: Event, *, cancelled: bool) -> list[dict[str, Any]]:
    """Absage (cancelled=True): offene Paket-Instanzen des Termins abbrechen und die Herkunft
    merken. Wiederaktivieren (cancelled=False): genau diese Instanzen auf den Status davor
    zurücksetzen. Nur Instanzen des Mandanten des Termins. Kein Commit; liefert je geänderte
    Instanz {todo_id, from_status_id, to_status_id} für das Audit-Log."""
    from datetime import datetime, timezone

    from app.services import todo_fine_service

    status_by_code = {row.code: row.id for row in db.execute(select(TodoStatus.id, TodoStatus.code)).all()}
    code_by_id = {status_id: code for code, status_id in status_by_code.items()}
    todos = db.scalars(
        select(ProtocolTodo)
        .where(
            ProtocolTodo.tenant_id == event.tenant_id,
            ProtocolTodo.task_package_item_id.is_not(None),
            ProtocolTodo.occurrence_key == f"event:{event.id}",
            ProtocolTodo.pending_delete.is_(False),
        )
        .order_by(ProtocolTodo.id)
        .with_for_update()
    ).all()
    changes: list[dict[str, Any]] = []
    for todo in todos:
        current_code = code_by_id.get(todo.todo_status_id)
        marker = _event_cancel_marker(todo)
        if cancelled:
            if current_code not in _OPEN_STATUS_CODES or "cancelled" not in status_by_code:
                continue
            target_id = status_by_code["cancelled"]
            todo.overridden_fields = [*(todo.overridden_fields or []), f"{EVENT_CANCELLED_MARKER_PREFIX}{current_code}"]
            # Wie ein Abbruch von Hand (ProtocolTodoService.update_todo): Abschlusszeitpunkt setzen
            todo.completed_at = datetime.now(timezone.utc)
        else:
            if marker is None:
                continue
            todo.overridden_fields = [entry for entry in (todo.overridden_fields or []) if entry != marker]
            previous_code = marker[len(EVENT_CANCELLED_MARKER_PREFIX):]
            if current_code != "cancelled":
                continue
            target_id = status_by_code.get(previous_code if previous_code in _OPEN_STATUS_CODES else "open")
            if target_id is None:
                continue
            todo.completed_at = None
        changes.append({"todo_id": todo.id, "from_status_id": todo.todo_status_id, "to_status_id": target_id})
        todo.todo_status_id = target_id
        db.add(todo)
        # Busse: abgebrochen läuft keine; wieder offen läuft sie wie vorher (sync_todo setzt
        # nur den Bewertungs-Merker zurück, eingefrorene Bussen bleiben).
        todo_fine_service.sync_todo(db, todo)
    db.flush()
    return changes


def list_entry_belongs_to_tenant(db: Session, *, list_definition_id: int, list_entry_id: int, tenant_id: int) -> bool:
    return bool(
        db.scalar(
            select(func.count(ListEntry.id))
            .join(ListDefinition, ListDefinition.id == ListEntry.list_definition_id)
            .where(ListEntry.id == list_entry_id, ListDefinition.id == list_definition_id, ListDefinition.tenant_id == tenant_id,
                   # Vertrauliche Liste (1.18, P5): keine Rolle «Verantwortliche» - wie unbekannt
                   content_access.effective_level_expr(ListDefinition) <= content_access.INTERNAL)
        )
    )
