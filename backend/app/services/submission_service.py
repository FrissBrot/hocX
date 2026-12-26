from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pathlib import Path

from app.core.config import settings
from app.core.error_log import record_system_error
from app.core.cycle_utils import cycle_years_for_offsets
from app.core.trash_scope import not_trashed_id
from app import scanner
from app.core.features_generated import F
from app.models import CycleConfig, GalleryImage, Event, ListDefinition, ListEntry, Participant, ProtocolTodo, StoredFile, SubmissionAssignment, SubmissionManualElement, SubmissionUpload, SubmissionUploadFile, TenantFeature, TodoStatus, ProtocolTodoFile
from app.repositories.submission_repository import MANUAL_ELEMENT_REF, SubmissionRepository, manual_element_ref
from app.schemas.submission import (
    SubmissionAssignmentCreate,
    SubmissionAssignmentRead,
    SubmissionAssignmentUpdate,
    SubmissionElementRead,
    SubmissionFileRead,
    SubmissionManualElementRead,
    SubmissionManualElementWrite,
    SubmissionUploadLogEntry,
)
from app.notifications import todos as todo_notifications
from app.services.event_labels import label_shown_everywhere
from app.services import field_values, list_columns, public_id_service, submission_link_service, todo_collective_service, todo_fine_service
from app.services.task_package_service import set_todo_assignees, todo_assignee_ids
from app.core.storage import ABGABEBOX, ObjectNotFound, get_object_store, storage_work_dir, validate_key
from app.core.lock_ids import SUBMISSION_ELEMENT_LOCK_NAMESPACE


def quarantine_target_key(quarantine_rel_path: str) -> str:
    """Pfad-Vertrag Quarantäne -> regulärer Speicher (geteilt mit abgabebox-backend, siehe
    tests/fixtures/quarantine_path_parity.json): das führende "quarantine"-Segment fällt weg."""
    validate_key(quarantine_rel_path)
    # quarantine/tenant-1/assignment-2/abc.pdf -> tenant-1/assignment-2/abc.pdf
    parts = Path(quarantine_rel_path).parts
    if not parts or parts[0] != "quarantine" or len(parts) < 2:
        # Blindly dropping parts[0] on the (previously unchecked) assumption that it's
        # always "quarantine" silently moved the file to the wrong path - stripping a real
        # tenant-id/assignment-id segment instead - for any path that didn't start with it
        # (audit finding, 2026-08-25). Fail loudly instead.
        raise ValueError(f"Expected a quarantine-prefixed path, got {quarantine_rel_path!r}")
    return validate_key(Path(*parts[1:]).as_posix())


# Abgabebox-Dateien aus einem Mandantenimport (tenant_import_service._restore_file, Namespace
# «abgabebox»): liegen ausserhalb der Quarantäne und werden beim Rescan nur freigegeben.
IMPORTED_SUBMISSION_PREFIX = "tenant_imports/"


def _move_from_quarantine(db: Session, quarantine_rel_path: str) -> str:
    """Move a quarantined file to regular storage (Namespace "abgabebox"). Returns the new key.
    Kopieren + Löschen über den Objektspeicher, beides im Journal der aufrufenden Transaktion."""
    new_rel = quarantine_target_key(quarantine_rel_path)
    get_object_store().move(db, ABGABEBOX, quarantine_rel_path, new_rel)
    return new_rel



# Gemeinsam mit abgabebox-backend/app/repository.py (SUBMISSION_ELEMENT_LOCK_NAMESPACE): Schliessen
# von Hand und das Speichern einer Einreichung laufen je Abgabe nacheinander, damit ein Upload, der
# gerade läuft, ein eben geschlossenes Element nicht wieder öffnet.
# Nachscan (abgabebox_rescan, Knopf «Erneut prüfen»): so lange auf den plattformweiten Slot für grosse
# Scans warten (Videos > 100 MB), danach bleibt die Datei pending bis zum nächsten Lauf.
RESCAN_LARGE_SLOT_WAIT_SECONDS = 30


def submission_todo_tags(assignment: SubmissionAssignment) -> list[str]:
    """Tags, die jede Pendenz der Abgabe bekommt (Migration 0202): die gewählten Tags und, mit
    «Abgabe-Tag erstellen», ein eigenes Tag mit dem Titel der Abgabe."""
    from app.schemas.submission import clean_todo_tags

    tags = list(assignment.todo_tags or [])
    if assignment.todo_own_tag and (assignment.title or "").strip():
        tags.append(assignment.title)
    return clean_todo_tags(tags)


def merge_submission_todo_tags(current: list[str], *, previous: list[str], wanted: list[str]) -> list[str]:
    """Tags einer Pendenz nach dem Abgleich: vorher von der Abgabe vorgegebene, nicht mehr gewollte
    Tags fallen weg, gewollte kommen dazu; von Hand gesetzte bleiben, Reihenfolge bleibt."""
    wanted_lower = {tag.lower() for tag in wanted}
    dropped = {tag.lower() for tag in previous} - wanted_lower
    result = [tag for tag in (current or []) if str(tag).lower() not in dropped]
    present = {str(tag).lower() for tag in result}
    result += [tag for tag in wanted if tag.lower() not in present]
    return result


def window_expired(element: SubmissionElementRead, assignment: SubmissionAssignment, today: date) -> bool:
    """Element automatisch zu: Fenster bzw. Stichtag vorbei und die Abgabe hält es danach nicht
    offen (``keep_open_after_end``, Migration 0173). Gleiche Regel wie die Abgabebox
    (abgabebox-backend element_resolver: ``today > deadline and not keep_open``)."""
    return element.window_end is not None and element.window_end < today and not assignment.keep_open_after_end


# Zustand eines Elements gegenüber der öffentlichen Abgabebox (Abgabenliste der Verwaltung):
# nur «open» erscheint in der Box. Reihenfolge der Prüfung wie die Abgabebox nicht nötig - dort
# fällt jedes Element ausser «open» weg -, hier zählt jedes Element genau einmal:
# geschlossen → noch nicht offen → abgelaufen → nur noch persönlicher Link → einreichbar.
BOX_STATES = ("open", "upcoming", "expired", "closed", "personal_only")


def element_box_state(
    *, window_start: date | None, window_end: date | None, today: date, keep_open: bool, closed: bool,
    personal_only: bool = False,
) -> str:
    """Bewusst parallel zu abgabebox-backend/app/element_resolver.py::element_box_state (Paritäts-
    katalog backend/tests/fixtures/submission_window_parity.json, beide Seiten prüfen ihn)."""
    if closed:
        return "closed"
    if window_start is not None and today < window_start:
        return "upcoming"
    if window_end is not None and today > window_end and not keep_open:
        return "expired"
    # «nach dem Zurückziehen nur über den persönlichen Link» (0182) und Dateien zurückgezogen
    if personal_only:
        return "personal_only"
    return "open"


def event_window(event: Event, assignment: SubmissionAssignment) -> tuple[date | None, date | None]:
    """Zeitfenster eines Termins: ab ``event_date - offset_days_before`` bis zum letzten Tag des
    Termins ``+ offset_days_after``; None (kein Offset) = auf dieser Seite offen. Gleiche Regel wie
    die Abgabebox (element_resolver)."""
    start = _shift_date(event.event_date, -assignment.offset_days_before) if assignment.offset_days_before is not None else None
    end = (
        _shift_date(event.event_end_date or event.event_date, assignment.offset_days_after)
        if assignment.offset_days_after is not None else None
    )
    return start, end


def local_today() -> date:
    """Heute in Schweizer Zeit wie die Abgabebox (element_resolver) und die Bussen; der Container
    läuft in UTC, sonst öffnen und schliessen Zeitfenster nachts bis zu zwei Stunden zu spät."""
    return todo_fine_service.today()


def lock_submission_element(db: Session, assignment_id: int) -> None:
    """Transaktions-Lock je Abgabe (wird mit Commit/Rollback frei)."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(:ns, :assignment_id)"),
        {"ns": SUBMISSION_ELEMENT_LOCK_NAMESPACE, "assignment_id": assignment_id},
    )


def element_has_clean_files(element: SubmissionElementRead) -> bool:
    """Einheitliche Regel für «abgegeben»: mindestens eine sauber geprüfte Datei. Dateien im
    Virenscan, mit Scanfehler oder infizierte zählen nicht."""
    return any(file.scan_status == "clean" for file in element.files)


def _shift_date(day: date, days: int) -> date:
    """Datum ± Tage, an date.min/date.max geklemmt: Altbestände mit riesigem Offset (vor der
    Schema-Grenze OFFSET_DAYS_MAX) liefen sonst in einen OverflowError, und die Abgabe glich nie
    mehr ab."""
    try:
        return day + timedelta(days=days)
    except OverflowError:
        return date.max if days > 0 else date.min


def _element_ref(*, event_public_id: uuid.UUID | None, list_entry_public_id: uuid.UUID | None) -> str:
    if event_public_id is not None:
        return f"event-{event_public_id}"
    if list_entry_public_id is not None:
        return f"entry-{list_entry_public_id}"
    return MANUAL_ELEMENT_REF


def raw_element_ref(raw: dict) -> str:
    """element_ref eines Elements aus _resolve_raw_elements (Elemente einer Einzelabgabe tragen ihre
    Referenz selbst, Migration 0198)."""
    return raw.get("element_ref") or _element_ref(event_public_id=raw["event_public_id"], list_entry_public_id=raw["list_entry_public_id"])


ElementKey = tuple[int | None, int | None, int | None]


def raw_element_key(raw: dict) -> ElementKey:
    """Schlüssel der Einreichungen eines Elements: (event_id, list_entry_id, manual_element_id)."""
    return raw["event_id"], raw["list_entry_id"], raw.get("manual_element_id")


def upload_key(upload: SubmissionUpload) -> ElementKey:
    return upload.event_id, upload.list_entry_id, upload.manual_element_id


def upload_key_filter(key: ElementKey) -> list:
    """WHERE-Bedingungen für die Einreichungen eines Elements (NULL-sicher)."""
    columns = (SubmissionUpload.event_id, SubmissionUpload.list_entry_id, SubmissionUpload.manual_element_id)
    return [column == value if value is not None else column.is_(None) for column, value in zip(columns, key)]


# Personenfelder eines Termins, die eine Termin-Abgabe als «verantwortliche Person» nutzen darf.
# Nur diese - der Wert kommt aus dem Formular und wurde früher ungeprüft per getattr gelesen.
def people_without_login(db: Session, tenant_id: int, ids: set[int]) -> list[str]:
    """Namen der Personen (des Mandanten), die sich nicht anmelden können: ohne Login, inaktiv oder
    ausgetreten (Participant.has_left). Sortiert, für Warnungen bei «nur intern»."""
    if not ids:
        return []
    people = db.scalars(select(Participant).where(Participant.id.in_(ids), Participant.tenant_id == tenant_id))
    return sorted(
        (person.display_name for person in people if not person.login_enabled or not person.is_active or person.has_left),
        key=str.lower,
    )


# Höchstens so viele Namen in der Warnung «können nicht einreichen» (die Zahl ist immer vollständig)
MAX_CANNOT_SUBMIT_NAMES = 20
# Wie eine Abgabe erreichbar ist (Migration 0980)
INTERNAL = "internal"
LINK = "link"

EVENT_RESPONSIBLE_FIELDS = (
    "organizer_ids", "leadership_ids", "participant_ids", "spezial1_ids", "spezial2_ids", "spezial3_ids",
)


def _resolve_event_responsible(event: Event, source: str | None) -> list[int]:
    """Alle Personen im Verantwortlichen-Feld des Termins (mehrere = gemeinsam verantwortlich)."""
    if not source or source not in EVENT_RESPONSIBLE_FIELDS:
        return []
    return list(dict.fromkeys(int(pid) for pid in (getattr(event, source, None) or []) if pid))


def _resolve_list_responsible(entry: ListEntry, definition: ListDefinition, source: str | None) -> list[int]:
    """Verantwortliche eines Listeneintrags: die gewählte Personen-Spalte (``source`` = Spalten-Key;
    alte Werte der festen Spalten vor 0186 löst der v1-Adapter auf). Ohne Quelle niemand."""
    if not source:
        return []
    column = list_columns.resolve_column(definition, source)
    if column is None or column.value_type not in list_columns.PARTICIPANT_TYPES:
        return []
    ids = list_columns.participant_ids_of(list_columns.get_value(entry, column), column.value_type)
    return list(dict.fromkeys(int(pid) for pid in ids if pid))


def _parse_element_ref(db: Session, element_ref: str) -> ElementKey:
    """Referenz -> (event_id, list_entry_id, manual_element_id). Löst ohne Mandantenfilter auf: der
    Aufrufer prüft danach, dass das Element zu seiner (mandantengebundenen) Abgabe gehört."""
    if element_ref == MANUAL_ELEMENT_REF:
        return None, None, None
    kind, _, raw_id = element_ref.partition("-")
    try:
        public_id = uuid.UUID(raw_id)
    except ValueError:
        raise ValueError("Ungültige Element-Referenz") from None
    if kind == "event":
        internal_id = public_id_service.resolve_internal_id(db, Event, public_id)
        if internal_id is None:
            raise ValueError("Ungültige Element-Referenz")
        return internal_id, None, None
    if kind == "entry":
        internal_id = public_id_service.resolve_internal_id(db, ListEntry, public_id)
        if internal_id is None:
            raise ValueError("Ungültige Element-Referenz")
        return None, internal_id, None
    if kind == "manual":
        element = public_id_service.get_by_public_id(db, SubmissionManualElement, public_id)  # nosemgrep: public-id-lookup-without-tenant -- Aufrufer prüft die Zugehörigkeit zur Abgabe
        if element is None or element.is_default:
            raise ValueError("Ungültige Element-Referenz")
        return None, None, element.id
    raise ValueError("Ungültige Element-Referenz")


def _value_label(
    value_type: str,
    value_json: dict,
    *,
    participants_by_id: dict[int, Participant],
    events_by_id: dict[int, Event],
    column=None,
) -> str:
    if value_type in field_values.SCALAR_TYPES:
        # Text, Zahl, Datum, Auswahl, Ja/Nein über das Feldwerte-Modul (Ja ohne Sprache: Haken)
        field = field_values.Field.of(column) if column is not None else field_values.Field(value_type=value_type)
        return field_values.display_text(field, value_json, yes="✓") or "—"
    if value_type == "participant":
        participant = participants_by_id.get(int(value_json.get("participant_id") or 0))
        return participant.display_name if participant else "—"
    if value_type == "participants":
        names = [
            participants_by_id[int(pid)].display_name
            for pid in value_json.get("participant_ids", [])
            if int(pid) in participants_by_id
        ]
        return ", ".join(names) if names else "—"
    if value_type == "event":
        event = events_by_id.get(int(value_json.get("event_id") or 0))
        # Klassifizierung (K6): vertraulicher Termin ohne Titel
        return event.title if event and label_shown_everywhere(event) else "—"
    return "—"


class SubmissionService:
    def __init__(self, repository: SubmissionRepository | None = None) -> None:
        self.repository = repository or SubmissionRepository()

    def _assignment_read(self, assignment: SubmissionAssignment, db: Session | None = None) -> SubmissionAssignmentRead:
        read = SubmissionAssignmentRead.model_validate(assignment)
        read.link_ids = [link.public_id for link in assignment.links]
        read.link_state = submission_link_service.link_state(assignment.links)
        if assignment.source_type == "manual":
            session = db or Session.object_session(assignment)
            if session is not None:
                read.manual_elements = self.manual_elements_read(session, assignment)
        return read

    def manual_elements_read(self, db: Session, assignment: SubmissionAssignment) -> list[SubmissionManualElementRead]:
        elements = self.repository.list_manual_elements(db, assignment_id=assignment.id)
        all_ids = {int(pid) for element in elements for pid in (element.responsible_participant_ids or [])}
        public_ids = self._tenant_participant_public_ids(db, assignment.tenant_id, all_ids)
        return [
            SubmissionManualElementRead(
                id=element.public_id,
                element_ref=manual_element_ref(element),
                name=element.name,
                window_start=element.window_start,
                window_end=element.window_end,
                is_default=element.is_default,
                responsible_participant_ids=[
                    public_ids[int(pid)] for pid in (element.responsible_participant_ids or []) if int(pid) in public_ids
                ],
            )
            for element in elements
        ]

    @staticmethod
    def _tenant_participant_public_ids(db: Session, tenant_id: int, ids: set[int]) -> dict[int, uuid.UUID]:
        """Nur Personen des Mandanten (gespeicherte IDs fremder oder gelöschter Personen fallen weg)."""
        if not ids:
            return {}
        return dict(db.execute(
            select(Participant.id, Participant.public_id).where(Participant.id.in_(ids), Participant.tenant_id == tenant_id)
        ).all())

    @staticmethod
    def _resolve_responsible(db: Session, tenant_id: int, public_ids: list[uuid.UUID]) -> list[int]:
        """Öffentliche Personen-IDs -> interne, nur im eigenen Mandanten. Eine fremde oder unbekannte
        ID lehnt die ganze Änderung ab (gleiche Meldung, kein Existenz-Orakel)."""
        result: list[int] = []
        for public_id in dict.fromkeys(public_ids):
            internal_id = public_id_service.resolve_internal_id(db, Participant, public_id, tenant_id=tenant_id)
            if internal_id is None:
                raise ValueError("Verantwortliche Person nicht gefunden")
            result.append(internal_id)
        return result

    def _sync_manual_elements(
        self,
        db: Session,
        assignment: SubmissionAssignment,
        items: list[SubmissionManualElementWrite] | None,
        *,
        fallback_deadline: date | None = None,
        eraser=None,
    ) -> None:
        """Elemente einer Einzelabgabe anlegen, ändern, entfernen (ohne Commit). Dateien entfernter
        Elemente sammelt `eraser`: der Aufrufer committet die ganze Änderung und löscht die
        Speicherobjekte danach (eraser.after_commit) - kein halber Stand bei einem späteren Fehler. `items` None = unverändert; gibt es
        noch keine Elemente, entsteht das Standard-Element aus Titel und (altem) Stichtag. Bestehende
        Elemente werden über ihre öffentliche ID erkannt - nur Elemente dieser Abgabe, sonst ValueError.
        Alle Prüfungen laufen, bevor etwas geändert wird."""
        existing = self.repository.list_manual_elements(db, assignment_id=assignment.id)
        if items is None:
            if not existing:
                db.add(SubmissionManualElement(
                    tenant_id=assignment.tenant_id, assignment_id=assignment.id, is_default=True,
                    name=(assignment.title or "").strip()[:200] or "Abgabe", window_end=fallback_deadline, sort_index=0,
                ))
                db.flush()
            return
        if not items:
            raise ValueError("Eine Einzelabgabe braucht mindestens ein Element")
        by_public_id = {element.public_id: element for element in existing}
        kept: set[int] = set()
        prepared: list[tuple[SubmissionManualElement | None, SubmissionManualElementWrite, list[int]]] = []
        for item in items:
            current = None
            if item.id is not None:
                current = by_public_id.get(item.id)
                if current is None or current.id in kept:
                    raise ValueError("Element nicht gefunden")
                kept.add(current.id)
            prepared.append((current, item, self._resolve_responsible(db, assignment.tenant_id, item.responsible_participant_ids)))
        for element in existing:
            if element.id not in kept:
                self._delete_manual_element(db, assignment, element, eraser=eraser)
        has_default = any(element.is_default for element in existing if element.id in kept)
        for index, (current, item, responsible) in enumerate(prepared):
            if current is None:
                # Neue Abgabe: das erste Element ist das Standard-Element (Referenz «manual»)
                current = SubmissionManualElement(
                    tenant_id=assignment.tenant_id, assignment_id=assignment.id,
                    is_default=not existing and not has_default and index == 0,
                )
                has_default = has_default or current.is_default
            current.name = item.name
            current.window_start = item.window_start
            current.window_end = item.window_end
            current.responsible_participant_ids = responsible
            current.sort_index = index
            db.add(current)
        db.flush()

    def _delete_manual_element(self, db: Session, assignment: SubmissionAssignment, element: SubmissionManualElement, *, eraser=None) -> None:
        """Element entfernen: Dateien seiner Einreichungen vollständig löschen (wie beim Löschen eines
        Listeneintrags, PRIV-003), App-Verknüpfungen lösen. Pendenzen gleicht der Abgleich danach ab."""
        from app.services import deletion_service

        # Wie beim Löschen der Abgabe (deletion_service.delete_assignment): unter dem Element-Lock,
        # damit keine Einreichung zwischen dem Löschen der Dateien und dem Löschen des Elements
        # gespeichert wird (Kaskade, Datei verwaist). Die Abgabebox prüft unter demselben Lock, ob
        # ihr Element noch da ist. Der Lock gilt bis zum Commit der ganzen Änderung.
        lock_submission_element(db, assignment.id)
        ref = manual_element_ref(element)
        if element.is_default:
            deletion_service.erase_uploads_of(db, manual_default_assignment_id=assignment.id, eraser=eraser)
            # Schliessen/Wiederöffnen-Zeilen ohne Dateien
            db.execute(
                SubmissionUpload.__table__.delete().where(
                    SubmissionUpload.assignment_id == assignment.id, *upload_key_filter((None, None, None))
                )
            )
        else:
            deletion_service.erase_uploads_of(db, manual_element_id=element.id, eraser=eraser)
        db.execute(
            GalleryImage.__table__.update()
            .where(
                GalleryImage.tenant_id == assignment.tenant_id,
                GalleryImage.submission_assignment_id == assignment.id,
                GalleryImage.submission_element_ref == ref,
            )
            .values(submission_assignment_id=None, submission_element_ref=None, submission_withdrawn_at=None)
        )
        db.delete(element)
        db.flush()

    def list_assignments(self, db: Session, *, tenant_id: int) -> list[SubmissionAssignmentRead]:
        return [self._assignment_read(item, db) for item in self.repository.list_assignments(db, tenant_id=tenant_id)]

    def get_assignment(self, db: Session, assignment_id: int) -> SubmissionAssignment | None:
        return self.repository.get_assignment(db, assignment_id)

    def create_assignment(
        self, db: Session, payload: SubmissionAssignmentCreate, *, tenant_id: int, link_todo: ProtocolTodo | None = None,
        element_todos: list[ProtocolTodo] | None = None,
    ) -> SubmissionAssignmentRead:
        """Abgabe anlegen. ``link_todo`` (nur Einzelabgaben, todo_submission_service): diese
        bestehende Pendenz wird im selben Commit zur Pendenz des Standard-Elements, bevor der
        Abgleich läuft - er übernimmt sie statt eine zweite anzulegen. ``element_todos`` (Abgabe aus
        einer Sammelpendenz, 1.14): je Element in der Reihenfolge von ``manual_elements`` die
        bestehende Kind-Pendenz; ist sie schon erledigt/abgebrochen, ist ihr Element gleich zu."""
        self._validate_source_fields(payload)
        if payload.manual_elements is not None and payload.source_type != "manual":
            raise ValueError("Elemente gibt es nur bei Einzelabgaben")
        list_definition_id = self._resolve_list_definition_tenant(db, payload.list_definition_id, tenant_id=tenant_id)
        values = payload.model_dump(exclude={"reviewer_ids", "file_visibility", "manual_elements", "notify_recipients"})  # Prüfer/Freigabe/Meldeempfänger setzt die Route
        link_ids = values.pop("link_ids")
        if values.get("notify_mode", "off") != "off":
            # Meldung bei neuen Abgaben (1.19 D4): gemeldet wird ab jetzt
            values["notify_cursor_at"] = datetime.now(UTC)
        internal = payload.access_mode == INTERNAL
        if internal:
            # «Nur intern» (0980): kein Abgabe-Link, kein persönlicher Link - eingereicht wird nur
            # angemeldet aus der Pendenz. Verantwortliche sind Pflicht (sonst kann niemand einreichen).
            if link_ids:
                raise ValueError("Eine interne Abgabe ist über keinen Link erreichbar")
            values["owner_access"] = "off"
            self._ensure_internal_responsible(values, payload.manual_elements)
        # Einzelabgabe: das Zeitfenster gehört zu den Elementen (0198); ein Stichtag von älteren
        # Clients wird zum Ende des Standard-Elements
        fallback_deadline = values["deadline"] if payload.source_type == "manual" else None
        if payload.source_type == "manual":
            values["deadline"] = None
        values["list_definition_id"] = list_definition_id
        values["cycle_config_id"] = self._resolve_cycle_config_tenant(db, payload.cycle_config_id, tenant_id=tenant_id)
        values["cycle_offsets"] = sorted(set(values["cycle_offsets"]), reverse=True)
        links = (
            []
            if internal
            else submission_link_service.default_links(db, tenant_id)
            if link_ids is None
            else submission_link_service.resolve_links(db, link_ids, tenant_id=tenant_id)
        )
        entity = SubmissionAssignment(tenant_id=tenant_id, links=links, **values)
        if payload.source_type == "manual":
            # Abgabe und Elemente in einer Transaktion (eine fremde Person bricht alles ab)
            db.add(entity)
            db.flush()
            self._sync_manual_elements(db, entity, payload.manual_elements, fallback_deadline=fallback_deadline)
            if link_todo is not None:
                link_todo.submission_assignment_id = entity.id
                link_todo.element_ref = MANUAL_ELEMENT_REF
                db.add(link_todo)
                db.flush()
            if element_todos is not None:
                self._link_element_todos(db, entity, element_todos)
        elif link_todo is not None or element_todos is not None:
            raise ValueError("Eine Pendenz lässt sich nur mit einer Einzelabgabe verknüpfen")
        created = self.repository.create_assignment(db, entity)
        self.sync_todos_if_tracked(db, created)
        return self._assignment_read(created, db)

    def update_assignment(
        self, db: Session, assignment_id: int, payload: SubmissionAssignmentUpdate
    ) -> SubmissionAssignmentRead | None:
        assignment = self.repository.get_assignment(db, assignment_id)
        if assignment is None:
            return None
        values = payload.model_dump(exclude_unset=True)
        if values.get("keep_open_after_end", False) is None:
            values.pop("keep_open_after_end")  # null = unverändert (Spalte ist NOT NULL)
        for key in ("owner_access", "owner_access_days", "owner_resubmit_only_personal", "todo_tags", "todo_own_tag"):
            if key in values and values[key] is None:
                values.pop(key)  # null = unverändert (Spalten sind NOT NULL)
        # Vor der Änderung: welche Tags die Pendenzen bisher von der Abgabe bekamen (Titel, Tags,
        # Schalter können sich ändern) - der Abgleich nimmt nur diese wieder weg.
        previous_todo_tags = submission_todo_tags(assignment)
        values.pop("reviewer_ids", None)  # Prüfer setzt die Route (submission_reviewer_service)
        values.pop("file_visibility", None)  # Kontext-Freigabe setzt die Route (context_visibility_service)
        values.pop("notify_recipients", None)  # Meldeempfänger setzt die Route (notifications/submissions.py)
        if values.get("notify_mode", "") is None:
            values.pop("notify_mode")  # null = unverändert (Spalte ist NOT NULL)
        elif values.get("notify_mode", "off") != "off" and assignment.notify_mode == "off":
            # Eingeschaltet (1.19 D4): ab jetzt melden, ältere Eingänge nie nachträglich
            values["notify_cursor_at"] = datetime.now(UTC)
        values.pop("manual_elements", None)
        manual_items = payload.manual_elements
        link_ids = values.pop("link_ids", None)
        if values.get("access_mode") is None:
            values.pop("access_mode", None)  # null = unverändert (Spalte ist NOT NULL)
        target_mode = values.get("access_mode", assignment.access_mode)
        if target_mode == INTERNAL:
            if link_ids:
                raise ValueError("Eine interne Abgabe ist über keinen Link erreichbar")
            link_ids = None
            if assignment.owner_access != "off" or "owner_access" in values:
                values["owner_access"] = "off"
            existing_elements = None
            if values.get("source_type", assignment.source_type) == "manual" and payload.manual_elements is None:
                existing_elements = self.repository.list_manual_elements(db, assignment_id=assignment.id)
            self._ensure_internal_responsible(
                {
                    "source_type": values.get("source_type", assignment.source_type),
                    "responsible_participant_source": values.get("responsible_participant_source", assignment.responsible_participant_source),
                },
                payload.manual_elements,
                existing_elements=existing_elements,
            )
        mode_changed = target_mode != assignment.access_mode
        if mode_changed and target_mode == INTERNAL:
            # P7 «auf nur intern umstellen»: Link-Zuordnungen weg (die Links selbst bleiben), vor dem
            # Umstellen - der Trigger trg_submission_assignment_internal_links prüft genau das
            self._clear_links(db, assignment)
            # Persönliche Links endgültig widerrufen (gälten sonst nach einem Zurückstellen wieder)
            from app.models import SubmissionAccessToken

            db.execute(
                update(SubmissionAccessToken)
                .where(SubmissionAccessToken.assignment_id == assignment.id, SubmissionAccessToken.revoked_at.is_(None))
                .values(revoked_at=func.now()).execution_options(synchronize_session=False)
            )
        elif mode_changed:
            # Zurück auf «mit Link»: erst umstellen, dann die Links zuordnen (Trigger
            # trg_submission_assignment_link_internal); ohne Auswahl die Standard-Links
            db.execute(
                update(SubmissionAssignment).where(SubmissionAssignment.id == assignment.id).values(access_mode=LINK)
                .execution_options(synchronize_session=False)
            )
            db.flush()
            assignment.access_mode = LINK
            values.pop("access_mode", None)
            if link_ids is None:
                link_ids = [link.public_id for link in submission_link_service.default_links(db, assignment.tenant_id)]
        sync_manual = False
        fallback_deadline = None
        if values.get("source_type", assignment.source_type) == "manual":
            # Stichtag älterer Clients: Ende des Standard-Elements, falls es noch keine Elemente gibt
            fallback_deadline = values.pop("deadline", None) or assignment.deadline
            if assignment.deadline is not None:
                values["deadline"] = None
            sync_manual = manual_items is not None or not self.repository.list_manual_elements(db, assignment_id=assignment.id)
        elif manual_items is not None:
            raise ValueError("Elemente gibt es nur bei Einzelabgaben")
        from app.services.file_eraser import FileEraser

        # Dateien entfernter Elemente erst nach dem Commit der ganzen Änderung löschen
        eraser = FileEraser()
        if link_ids is not None:
            assignment.links = submission_link_service.resolve_links(db, link_ids, tenant_id=assignment.tenant_id)
        if not values:
            if sync_manual:
                self._sync_manual_elements(db, assignment, manual_items, fallback_deadline=fallback_deadline, eraser=eraser)
            if link_ids is not None or sync_manual:
                db.add(assignment)
                db.commit()
                eraser.after_commit(db)
                db.refresh(assignment)
                if link_ids is not None:
                    self.refresh_todo_links(db, assignment)
                self.sync_todos_if_tracked(db, assignment)
            return self._assignment_read(assignment, db)
        if "list_definition_id" in values:
            values["list_definition_id"] = self._resolve_list_definition_tenant(
                db, values["list_definition_id"], tenant_id=assignment.tenant_id
            )
        if "cycle_config_id" in values:
            values["cycle_config_id"] = self._resolve_cycle_config_tenant(
                db, values["cycle_config_id"], tenant_id=assignment.tenant_id
            )
        if values.get("cycle_offsets") is not None:
            values["cycle_offsets"] = sorted(set(values["cycle_offsets"]), reverse=True)
        merged = {
            "source_type": values.get("source_type", assignment.source_type),
            "tag_filter": values.get("tag_filter", assignment.tag_filter),
            "offset_days_before": values.get("offset_days_before", assignment.offset_days_before),
            "offset_days_after": values.get("offset_days_after", assignment.offset_days_after),
            "cycle_config_id": values.get("cycle_config_id", assignment.cycle_config_id),
            "cycle_offsets": values.get("cycle_offsets") if values.get("cycle_offsets") is not None else assignment.cycle_offsets,
            "list_definition_id": values.get("list_definition_id", assignment.list_definition_id),
            "deadline": values.get("deadline", assignment.deadline),
            "responsible_participant_source": values.get("responsible_participant_source", assignment.responsible_participant_source),
        }
        self._validate_source_fields_dict(merged)
        if sync_manual:
            self._sync_manual_elements(db, assignment, manual_items, fallback_deadline=fallback_deadline, eraser=eraser)
        updated = self.repository.update_assignment(db, assignment, values)  # committet alles zusammen
        eraser.after_commit(db)
        if link_ids is not None or mode_changed:
            self.refresh_todo_links(db, updated)
        self.sync_todos_if_tracked(db, updated, previous_todo_tags=previous_todo_tags)
        return self._assignment_read(updated, db)

    def _link_element_todos(self, db: Session, assignment: SubmissionAssignment, todos: list[ProtocolTodo]) -> None:
        """Bestehende Pendenzen mit den Elementen verknüpfen (gleiche Reihenfolge, ohne Commit).
        Erledigte/abgebrochene behalten ihren Status: ihr Element wird gleich geschlossen (der Abgleich
        lässt eine von Hand geschlossene Pendenz, wie sie ist)."""
        elements = self.repository.list_manual_elements(db, assignment_id=assignment.id)
        if len(elements) != len(todos):
            raise ValueError("Elemente und Pendenzen passen nicht zusammen")
        closed_ids = set(db.scalars(select(TodoStatus.id).where(TodoStatus.code.in_(("done", "cancelled")))))
        for element, todo in zip(elements, todos):
            todo.submission_assignment_id = assignment.id
            todo.element_ref = manual_element_ref(element)
            db.add(todo)
            if todo.todo_status_id in closed_ids:
                db.add(SubmissionUpload(
                    assignment_id=assignment.id, event_id=None, list_entry_id=None,
                    manual_element_id=None if element.is_default else element.id, status="closed", submitted_at=None,
                ))
        db.flush()

    def _ensure_internal_responsible(
        self, values: dict, manual_items: list[SubmissionManualElementWrite] | None, *, existing_elements=None,
    ) -> None:
        """«Nur intern» braucht Verantwortliche: Personenfeld bzw. Listenspalte, bei einer
        Einzelabgabe mindestens eine Person je Abgabefeld (sonst kann niemand einreichen)."""
        if values.get("source_type") in ("events", "list"):
            if not values.get("responsible_participant_source"):
                raise ValueError("Eine interne Abgabe braucht verantwortliche Personen")
            return
        if manual_items is not None:
            if not manual_items or any(not item.responsible_participant_ids for item in manual_items):
                raise ValueError("Eine interne Abgabe braucht verantwortliche Personen")
            return
        if not existing_elements or any(not (element.responsible_participant_ids or []) for element in existing_elements):
            raise ValueError("Eine interne Abgabe braucht verantwortliche Personen")

    @staticmethod
    def _clear_links(db: Session, assignment: SubmissionAssignment) -> None:
        """Alle Link-Zuordnungen der Abgabe lösen (ohne Commit); die Links selbst bleiben."""
        from app.models.entities import submission_assignment_link_table

        db.execute(delete(submission_assignment_link_table).where(submission_assignment_link_table.c.assignment_id == assignment.id))
        db.flush()
        db.expire(assignment, ["links"])

    def _resolve_list_definition_tenant(self, db: Session, list_definition_public_id: uuid.UUID | None, *, tenant_id: int) -> int | None:
        # list_definition_id is client-supplied - without this, a writer could point a
        # submission assignment at another tenant's list, exposing its entries both in the
        # admin UI and in the public Abgabebox (audit finding, 2026-08-25). Resolving scoped
        # to tenant_id here is also the ownership check itself: a foreign id simply fails to
        # resolve.
        if list_definition_public_id is None:
            return None
        internal_id = public_id_service.resolve_internal_id(db, ListDefinition, list_definition_public_id, tenant_id=tenant_id)
        if internal_id is None:
            raise ValueError("list_definition_id not found")
        # Vertrauliche Liste als Abgabe-Quelle gesperrt (1.18, P5): die Abgabebox zeigt Bezeichnungen
        # der Einträge ohne Anmeldung - 409 list_confidential_source
        from app.services import list_classification

        list_classification.ensure_ids_usable_as_source(db, [internal_id], "submission")
        return internal_id

    def _resolve_cycle_config_tenant(self, db: Session, cycle_config_public_id: uuid.UUID | None, *, tenant_id: int) -> int | None:
        # Wie bei list_definition_id: client-geliefert, die tenant-gescopte Aufloesung ist zugleich
        # der Ownership-Check - eine fremde Zyklus-Konfiguration loest gar nicht erst auf.
        if cycle_config_public_id is None:
            return None
        internal_id = public_id_service.resolve_internal_id(db, CycleConfig, cycle_config_public_id, tenant_id=tenant_id)
        if internal_id is None:
            raise ValueError("cycle_config_id not found")
        return internal_id

    def list_assignment_events(self, db: Session, assignment: SubmissionAssignment) -> list[Event]:
        """Termine einer Termin-Abgabe: Tag-Filter, optional eingeschraenkt auf die Zyklen
        (cycle_config + cycle_offsets relativ zum heutigen Zyklus)."""
        cycle_years: set[int] | None = None
        if assignment.cycle_config_id is not None:
            config = self.repository.get_cycle_config(db, assignment.cycle_config_id)
            cycle_years = (
                cycle_years_for_offsets(local_today(), config.reset_month, config.reset_day, assignment.cycle_offsets)
                if config is not None else set()
            )
        return self.repository.list_events_by_tag(
            db,
            tenant_id=assignment.tenant_id,
            tag=assignment.tag_filter or "",
            cycle_config_id=assignment.cycle_config_id,
            cycle_years=cycle_years,
        )

    def delete_assignment(self, db: Session, assignment_id: int) -> bool:
        """Löscht die Abgabe samt aller eingereichten Dateien (deletion_service, PRIV-003)."""
        from app.services import deletion_service

        assignment = self.repository.get_assignment(db, assignment_id)
        if assignment is None:
            return False
        deletion_service.delete_assignment(db, assignment, delete_file_ids=None, actor_user_id=None)
        return True

    def _validate_source_fields(self, payload: SubmissionAssignmentCreate) -> None:
        self._validate_source_fields_dict(payload.model_dump())

    def _validate_source_fields_dict(self, values: dict) -> None:
        # offset_days_before/after (Termine) und deadline (Liste) sind bewusst optional: eine
        # Abgabe ohne diese Werte bleibt offen, bis sie manuell geschlossen wird (siehe
        # close_element/reopen_element), statt an ein festes Zeitfenster gebunden zu sein.
        if values["source_type"] == "events":
            if not values.get("tag_filter"):
                raise ValueError("tag_filter ist für Termin-Abgaben erforderlich")
            source = values.get("responsible_participant_source")
            if source and source not in EVENT_RESPONSIBLE_FIELDS:
                raise ValueError("responsible_participant_source ist kein Personenfeld des Termins")
            if values.get("list_definition_id") is not None or values.get("deadline") is not None:
                raise ValueError("list_definition_id/deadline duerfen bei Termin-Abgaben nicht gesetzt sein")
            # Zyklus-Filter: Konfiguration und Zyklen gehoeren zusammen (ohne beides = alle Termine).
            if (values.get("cycle_config_id") is None) != (not values.get("cycle_offsets")):
                raise ValueError("cycle_config_id und cycle_offsets müssen zusammen gesetzt sein")
        elif values["source_type"] == "manual":
            if (
                values.get("tag_filter") is not None
                or values.get("list_definition_id") is not None
                or values.get("offset_days_before") is not None
                or values.get("offset_days_after") is not None
            ):
                raise ValueError("tag_filter/list_definition_id/offset_days_* duerfen bei manuellen Abgaben nicht gesetzt sein")
            if values.get("cycle_config_id") is not None or values.get("cycle_offsets"):
                raise ValueError("cycle_config_id/cycle_offsets duerfen bei manuellen Abgaben nicht gesetzt sein")
        else:
            if values.get("list_definition_id") is None:
                raise ValueError("list_definition_id ist für Listen-Abgaben erforderlich")
            if values.get("tag_filter") is not None or values.get("offset_days_before") is not None or values.get("offset_days_after") is not None:
                raise ValueError("tag_filter/offset_days_* duerfen bei Listen-Abgaben nicht gesetzt sein")
            if values.get("cycle_config_id") is not None or values.get("cycle_offsets"):
                raise ValueError("cycle_config_id/cycle_offsets duerfen bei Listen-Abgaben nicht gesetzt sein")

    def _resolve_raw_elements(self, db: Session, assignment: SubmissionAssignment) -> list[dict]:
        source = assignment.responsible_participant_source
        if assignment.source_type == "events":
            events = self.list_assignment_events(db, assignment)
            raw = [
                {
                    "event_id": event.id,
                    "event_public_id": event.public_id,
                    "list_entry_id": None,
                    "list_entry_public_id": None,
                    # Klassifizierung (K6): vertrauliche Termine ohne Titel (Abgaben kennen keine Clearance)
                    "label": event.title if label_shown_everywhere(event) else "—",
                    "sort_date": event.event_date,
                    # None (kein Offset gesetzt) = kein Zeitfenster auf dieser Seite - die
                    # Abgabe bleibt offen, bis sie manuell geschlossen wird.
                    "window_start": window[0],
                    "window_end": window[1],
                    "responsible_participant_ids": _resolve_event_responsible(event, source),
                }
                for event in events
                for window in (event_window(event, assignment),)
            ]
            return self._sort_raw_elements(raw, assignment.sort_order)

        if assignment.source_type == "manual":
            # Von Hand angelegte Elemente (Migration 0198) in ihrer Reihenfolge aus dem Formular.
            # Das Standard-Element hat kein Ziel in der Einreichung (Schlüssel wie vor 0198).
            elements = self.repository.list_manual_elements(db, assignment_id=assignment.id)
            if not elements:
                # Ohne Elemente (nur bei Daten, die am Dienst vorbei entstanden sind): wie vor 0198
                # ein Element, die Abgabe selbst - gleiche Regel wie die Abgabebox
                return [{
                    "event_id": None, "event_public_id": None, "list_entry_id": None, "list_entry_public_id": None,
                    "manual_element_id": None, "element_ref": MANUAL_ELEMENT_REF, "label": assignment.title,
                    "sort_date": None, "window_start": None, "window_end": None, "responsible_participant_ids": [],
                }]
            all_ids = {int(pid) for element in elements for pid in (element.responsible_participant_ids or [])}
            own = set(self._tenant_participant_public_ids(db, assignment.tenant_id, all_ids))
            return [
                {
                    "event_id": None,
                    "event_public_id": None,
                    "list_entry_id": None,
                    "list_entry_public_id": None,
                    "manual_element_id": None if element.is_default else element.id,
                    "element_ref": manual_element_ref(element),
                    "label": element.name,
                    "sort_date": element.window_end or element.window_start,
                    "window_start": element.window_start,
                    "window_end": element.window_end,
                    "responsible_participant_ids": list(dict.fromkeys(
                        int(pid) for pid in (element.responsible_participant_ids or []) if int(pid) in own
                    )),
                }
                for element in elements
            ]

        definition = self.repository.get_list_definition(db, assignment.list_definition_id) if assignment.list_definition_id else None
        if definition is None:
            return []
        entries = self.repository.list_list_entries(db, list_definition_id=definition.id)
        participant_ids: set[int] = set()
        event_ids: set[int] = set()
        # Bezeichnung der Abgabe-Einträge aus der Spalte mit der Rolle «Bezeichnung» (0186)
        label_column = list_columns.label_column(definition)
        label_type = label_column.value_type if label_column else "text"
        for entry in entries:
            self._collect_referenced_ids(label_type, list_columns.get_value(entry, label_column), participant_ids, event_ids)
        participants_by_id = self.repository.get_participants(db, participant_ids=list(participant_ids))
        events_by_id = {eid: event for eid in event_ids if (event := self.repository.get_event(db, eid)) is not None}

        raw = [
            {
                "event_id": None,
                "event_public_id": None,
                "list_entry_id": entry.id,
                "list_entry_public_id": entry.public_id,
                "label": _value_label(
                    label_type,
                    list_columns.get_value(entry, label_column),
                    participants_by_id=participants_by_id,
                    events_by_id=events_by_id,
                    column=label_column,
                ),
                # Listen-Eintraege haben kein eigenes Datum - nur der (optionale) Stichtag der
                # ganzen Abgabe existiert, gleich fuer alle Eintraege. "date"/"proximity"-Sortierung
                # kann sie also nicht unterscheiden und faellt auf die urspruengliche Reihenfolge zurueck.
                "sort_date": None,
                "window_start": None,
                "window_end": assignment.deadline,
                "responsible_participant_ids": _resolve_list_responsible(entry, definition, source),
            }
            for entry in entries
        ]
        return self._sort_raw_elements(raw, assignment.sort_order)

    @staticmethod
    def _sort_raw_elements(raw: list[dict], sort_order: str) -> list[dict]:
        """Reihenfolge, in der Elemente sowohl im Admin-Bereich als auch (unveraendert
        uebernommen) in der oeffentlichen Abgabebox erscheinen - siehe sort_order auf
        SubmissionAssignment. Python's sort ist stabil, daher bleibt bei Gleichstand
        (z.B. "proximity" bei gleichem Datum, oder "date"/"proximity" bei Listen-Eintraegen
        ohne eigenes Datum) die urspruengliche Reihenfolge erhalten."""
        if sort_order == "alphabetical":
            return sorted(raw, key=lambda item: item["label"].lower())
        if sort_order == "proximity":
            today = local_today()
            return sorted(
                raw,
                key=lambda item: abs((item["sort_date"] - today).days) if item["sort_date"] is not None else float("inf"),
            )
        # "date" (Default): chronologisch, Elemente ohne eigenes Datum (Listen-Eintraege) zuletzt.
        return sorted(
            raw,
            key=lambda item: (item["sort_date"] is None, item["sort_date"] or date.min),
        )

    @staticmethod
    def _collect_referenced_ids(value_type: str, value_json: dict, participant_ids: set[int], event_ids: set[int]) -> None:
        if value_type == "participant" and value_json.get("participant_id"):
            participant_ids.add(int(value_json["participant_id"]))
        elif value_type == "participants":
            participant_ids.update(int(pid) for pid in value_json.get("participant_ids", []))
        elif value_type == "event" and value_json.get("event_id"):
            event_ids.add(int(value_json["event_id"]))

    def element_windows(self, db: Session, assignment: SubmissionAssignment) -> list[tuple[str, date | None, date | None]]:
        """(Referenz, Fensterbeginn, Fensterende) aller Elemente, die heute zur Abgabe gehören - ohne
        Bezeichnungen und Verantwortliche (für den Fortschritt, günstiger als _resolve_raw_elements)."""
        if assignment.source_type == "manual":
            elements = self.repository.list_manual_elements(db, assignment_id=assignment.id)
            if not elements:
                return [(MANUAL_ELEMENT_REF, None, None)]
            return [(manual_element_ref(element), element.window_start, element.window_end) for element in elements]
        if assignment.source_type == "events":
            return [
                (f"event-{event.public_id}", *event_window(event, assignment))
                for event in self.list_assignment_events(db, assignment)
            ]
        if assignment.list_definition_id is None:
            return []
        # Listen-Einträge haben kein eigenes Fenster, nur den gemeinsamen Stichtag
        return [
            (f"entry-{entry.public_id}", None, assignment.deadline)
            for entry in self.repository.list_list_entries(db, list_definition_id=assignment.list_definition_id)
        ]

    def element_refs(self, db: Session, assignment: SubmissionAssignment) -> list[str]:
        """Referenzen aller Elemente, die heute zur Abgabe gehören."""
        return [ref for ref, _start, _end in self.element_windows(db, assignment)]

    @staticmethod
    def box_availability(
        windows: list[tuple[str, date | None, date | None]],
        states: dict[str, dict],
        *,
        keep_open: bool,
        today: date,
        resubmit_only_personal: bool = False,
    ) -> dict:
        """Wie viele Elemente die öffentliche Abgabebox heute zeigt (``open``) und warum die übrigen
        fehlen (noch nicht offen, Fenster abgelaufen, von Hand geschlossen). Gleiche Regel wie
        abgabebox-backend element_resolver (siehe element_box_state). Dazu der früheste Beginn eines
        noch nicht offenen Fensters und das späteste Ende eines abgelaufenen. Mit
        ``resubmit_only_personal`` zählen offene Elemente mit zurückgezogenen Dateien als
        «personal_only» (Abgabebox: resolve_open_elements blendet sie aus)."""
        counts = {state: 0 for state in BOX_STATES}
        next_opens_on: date | None = None
        last_window_end: date | None = None
        for ref, start, end in windows:
            element_state = states.get(ref) or {}
            state = element_box_state(
                window_start=start, window_end=end, today=today, keep_open=keep_open,
                closed=element_state.get("latest") == "closed",
                personal_only=resubmit_only_personal and bool(element_state.get("withdrawn")),
            )
            counts[state] += 1
            if state == "upcoming" and start is not None and (next_opens_on is None or start < next_opens_on):
                next_opens_on = start
            if state == "expired" and end is not None and (last_window_end is None or end > last_window_end):
                last_window_end = end
        return {**counts, "next_opens_on": next_opens_on, "last_window_end": last_window_end}

    @staticmethod
    def outstanding_status(
        windows: list[tuple[str, date | None, date | None]],
        states: dict[str, dict],
        *,
        keep_open: bool,
        today: date,
    ) -> dict:
        """Noch nicht eingereichte Elemente nach Zeitfenster (Liste «Offen», 1.14): ``open`` =
        Fenster offen, ``overdue`` = Fenster bzw. Stichtag vorbei, ``upcoming`` = Fenster beginnt
        später. Erledigt (und nicht gezählt) wie im Fortschritt (summarize_states): geprüfte Datei,
        Datei im Scan oder von Hand geschlossen; nur infizierte Dateien zählen als nicht eingereicht.
        Ohne Zeitfenster bzw. mit «nach dem Ende offen halten» ist ein Element nie überfällig."""
        counts = {"open": 0, "overdue": 0, "upcoming": 0}
        next_opens_on: date | None = None
        # «Nächster Anlass schliesst in …» (1.14): frühestes Ende eines offenen, noch leeren Elements
        next_closes_on: date | None = None
        for ref, start, end in windows:
            state = states.get(ref)
            if state is not None and (
                "clean" in state["scan"] or state["scan"] & {"pending", "error"} or state.get("latest") == "closed"
            ):
                continue
            window_state = element_box_state(window_start=start, window_end=end, today=today, keep_open=keep_open, closed=False)
            if window_state == "upcoming":
                counts["upcoming"] += 1
                if start is not None and (next_opens_on is None or start < next_opens_on):
                    next_opens_on = start
            elif window_state == "expired":
                counts["overdue"] += 1
            else:
                counts["open"] += 1
                if end is not None and end >= today and (next_closes_on is None or end < next_closes_on):
                    next_closes_on = end
        return {**counts, "next_opens_on": next_opens_on, "next_closes_on": next_closes_on}

    def summaries(self, db: Session, assignments: list[SubmissionAssignment]) -> dict[int, dict]:
        """Fortschritt mehrerer Abgaben: Element-Zustände in einer Runde Abfragen statt je Abgabe,
        dazu die Sichtbarkeit in der Abgabebox (``box``)."""
        states = self.repository.element_states(db, assignment_ids=[assignment.id for assignment in assignments])
        today = local_today()
        result: dict[int, dict] = {}
        for assignment in assignments:
            assignment_states = states.get(assignment.id, {})
            windows = self.element_windows(db, assignment)
            summary = self.repository.summarize_states(assignment_states, [ref for ref, _start, _end in windows])
            summary["box"] = self.box_availability(
                windows, assignment_states, keep_open=bool(assignment.keep_open_after_end), today=today,
                resubmit_only_personal=bool(assignment.owner_resubmit_only_personal),
            )
            summary["outstanding"] = self.outstanding_status(
                windows, assignment_states, keep_open=bool(assignment.keep_open_after_end), today=today,
            )
            names = self.responsible_without_login(db, assignment) if assignment.access_mode == INTERNAL else []
            summary["cannot_submit"] = len(names)
            summary["cannot_submit_names"] = names[:MAX_CANNOT_SUBMIT_NAMES]
            result[assignment.id] = summary
        return result

    PREVIEW_SAMPLES = 4

    def preview(self, db: Session, payload, *, tenant_id: int) -> dict:
        """Vorschau für den Erstell-Assistenten (SubmissionPreviewRequest): Abgabefelder, Personen-
        quellen mit Anzahl gefüllter Einträge (B6) und Personen ohne Login bei «nur intern». Baut
        eine Abgabe nur im Speicher (nie in der Session), IDs nur im eigenen Mandanten."""
        responsible: set[int] = set()
        sources: list[dict] = []
        if payload.source_type == "manual":
            ids = self._resolve_responsible(db, tenant_id, list(payload.responsible_participant_ids))
            responsible = set(ids)
            raw = [{"label": "", "window_start": None, "window_end": payload.deadline, "responsible_participant_ids": ids}]
        else:
            draft = SubmissionAssignment(
                tenant_id=tenant_id, title="", source_type=payload.source_type, sort_order="date",
                tag_filter=(payload.tag_filter or "").strip() or None if payload.source_type == "events" else None,
                offset_days_before=payload.offset_days_before if payload.source_type == "events" else None,
                offset_days_after=payload.offset_days_after if payload.source_type == "events" else None,
                cycle_config_id=self._resolve_cycle_config_tenant(db, payload.cycle_config_id, tenant_id=tenant_id) if payload.source_type == "events" else None,
                cycle_offsets=list(payload.cycle_offsets) if payload.source_type == "events" else [],
                list_definition_id=self._resolve_list_definition_tenant(db, payload.list_definition_id, tenant_id=tenant_id) if payload.source_type == "list" else None,
                deadline=payload.deadline if payload.source_type == "list" else None,
                responsible_participant_source=payload.responsible_participant_source,
            )
            if payload.source_type == "events" and not draft.tag_filter:
                raw = []
            elif payload.source_type == "list" and draft.list_definition_id is None:
                raw = []
            else:
                raw = self._resolve_raw_elements(db, draft)
            if payload.source_type == "events" and draft.tag_filter:
                events = self.list_assignment_events(db, draft)
                sources = [
                    {"key": field, "title": None, "filled": sum(1 for event in events if getattr(event, field, None))}
                    for field in EVENT_RESPONSIBLE_FIELDS
                ]
            elif payload.source_type == "list" and draft.list_definition_id is not None:
                definition = self.repository.get_list_definition(db, draft.list_definition_id)
                entries = self.repository.list_list_entries(db, list_definition_id=draft.list_definition_id)
                sources = [
                    {
                        "key": column.key, "title": column.title,
                        "filled": sum(1 for entry in entries if list_columns.participant_ids_of(list_columns.get_value(entry, column), column.value_type)),
                    }
                    for column in list_columns.columns_of(definition) if column.value_type in list_columns.PARTICIPANT_TYPES
                ]
            responsible = {int(pid) for item in raw for pid in (item.get("responsible_participant_ids") or [])}
        names = people_without_login(db, tenant_id, responsible) if payload.access_mode == INTERNAL else []
        return {
            "element_count": len(raw),
            "samples": [
                {"label": item["label"], "window_start": item.get("window_start"), "window_end": item.get("window_end")}
                for item in raw[: self.PREVIEW_SAMPLES] if payload.source_type != "manual"
            ],
            "responsible_sources": sources,
            "people": len(responsible),
            "cannot_submit": len(names),
            "cannot_submit_names": names[:MAX_CANNOT_SUBMIT_NAMES],
        }

    def responsible_without_login(self, db: Session, assignment: SubmissionAssignment, *, raw_elements: list[dict] | None = None) -> list[str]:
        """Verantwortliche, die bei «nur intern» nicht einreichen können (kein aktives Konto mit
        Login, ausgetreten). Live berechnet: kommt später über das Terminfeld bzw. die Listenspalte
        eine solche Person dazu, erscheint die Warnung in der Übersicht von selbst (Entscheid 9.12.)."""
        raw = raw_elements if raw_elements is not None else self._resolve_raw_elements(db, assignment)
        ids = {int(pid) for item in raw for pid in (item.get("responsible_participant_ids") or [])}
        return people_without_login(db, assignment.tenant_id, ids)

    def get_assignment_elements(self, db: Session, assignment: SubmissionAssignment) -> list[SubmissionElementRead]:
        """Abgaben sind kumulativ (siehe 2026-08-17 Umstellung): jede oeffentliche Einreichung
        legt eine neue SubmissionUpload-Zeile mit ihren eigenen Dateien an, statt eine
        vorherige zu ersetzen. Der sichtbare Zustand eines Elements ergibt sich daher aus ALLEN
        Zeilen dieses Elements, nicht nur der letzten:
        - status = 'closed', wenn die juengste Zeile status='closed' hat (explizit geschlossen,
          siehe close_element) - unabhaengig davon, ob vorher schon Dateien eingegangen sind.
        - sonst 'submitted', wenn irgendeine Zeile Dateien beigetragen hat (weiterhin offen fuer
          weitere Uploads).
        - sonst 'open' (noch nie etwas eingereicht).
        Verknuepfte Direkt-Uploads zaehlen ebenfalls als eingereichte Dateien; ihr
        Download bleibt beim internen Dateispeicher.
        Dateien = Vereinigung aller Zeilen, mit dem tatsaechlichen Owner-Upload pro Datei (fuer
        content_url), nicht der Datei-Liste der juengsten Zeile allein.
        """
        raw_elements = self._resolve_raw_elements(db, assignment)
        uploads = self.repository.list_uploads_for_assignment(db, assignment_id=assignment.id)
        uploads_by_key: dict[ElementKey, list[SubmissionUpload]] = {}
        for upload in uploads:
            uploads_by_key.setdefault(upload_key(upload), []).append(upload)

        linked_files: dict[str, list[StoredFile]] = {}
        for gallery_image, stored_file in db.execute(
            select(GalleryImage, StoredFile)
            .join(StoredFile, StoredFile.id == GalleryImage.stored_file_id)
            .where(
                GalleryImage.tenant_id == assignment.tenant_id,
                StoredFile.tenant_id == assignment.tenant_id,
                GalleryImage.submission_assignment_id == assignment.id,
                GalleryImage.submission_withdrawn_at.is_(None),
            )
            .order_by(GalleryImage.id)
        ):
            linked_files.setdefault(gallery_image.submission_element_ref, []).append(stored_file)

        files_by_upload = self.repository.list_files_for_uploads(db, upload_ids=[upload.id for upload in uploads])
        withdrawn_by_key: dict[ElementKey, int] = {}
        if uploads:
            for event_id, list_entry_id, manual_element_id, count in db.execute(
                select(SubmissionUpload.event_id, SubmissionUpload.list_entry_id, SubmissionUpload.manual_element_id, func.count(SubmissionUploadFile.id))
                .join(SubmissionUploadFile, SubmissionUploadFile.upload_id == SubmissionUpload.id)
                .where(SubmissionUpload.assignment_id == assignment.id, SubmissionUploadFile.withdrawn_at.is_not(None))
                .group_by(SubmissionUpload.event_id, SubmissionUpload.list_entry_id, SubmissionUpload.manual_element_id)
            ):
                withdrawn_by_key[(event_id, list_entry_id, manual_element_id)] = int(count)
        withdrawn_linked = dict(db.execute(
            select(GalleryImage.submission_element_ref, func.count(GalleryImage.id))
            .where(
                GalleryImage.tenant_id == assignment.tenant_id, GalleryImage.submission_assignment_id == assignment.id,
                GalleryImage.submission_withdrawn_at.is_not(None),
                # wie die Abgabebox (submission_withdrawn_elements, 0199): Papierkorb zählt nicht
                not_trashed_id(GalleryImage.stored_file_id),
            )
            .group_by(GalleryImage.submission_element_ref)
        ).all())
        all_responsible = {pid for raw in raw_elements for pid in (raw.get("responsible_participant_ids") or [])}
        participant_public_ids = public_id_service.resolve_public_ids(db, Participant, list(all_responsible)) if all_responsible else {}
        # Namen gleich mitliefern (A-6), nur aus dem eigenen Mandanten
        participant_names = dict(db.execute(
            select(Participant.id, Participant.display_name)
            .where(Participant.tenant_id == assignment.tenant_id, Participant.id.in_(all_responsible))
        ).all()) if all_responsible else {}

        results: list[SubmissionElementRead] = []
        for raw in raw_elements:
            key = raw_element_key(raw)
            element_uploads = uploads_by_key.get(key, [])

            files: list[SubmissionFileRead] = []
            submitted_at: datetime | None = None
            for upload in element_uploads:
                if upload.submitted_at is not None and (submitted_at is None or upload.submitted_at > submitted_at):
                    submitted_at = upload.submitted_at
                for stored_file in files_by_upload.get(upload.id, []):
                    files.append(
                        SubmissionFileRead(
                            id=stored_file.public_id,
                            original_name=stored_file.original_name,
                            mime_type=stored_file.mime_type,
                            file_size_bytes=stored_file.file_size_bytes,
                            content_url=f"/api/submission-uploads/{upload.public_id}/files/{stored_file.public_id}/content",
                            scan_status=stored_file.scan_status,
                        )
                    )

            element_ref = raw_element_ref(raw)
            known_file_ids = {file.id for file in files}
            for stored_file in linked_files.get(element_ref, []):
                if stored_file.public_id in known_file_ids:
                    continue
                known_file_ids.add(stored_file.public_id)
                files.append(SubmissionFileRead(
                    id=stored_file.public_id,
                    original_name=stored_file.original_name,
                    mime_type=stored_file.mime_type,
                    file_size_bytes=stored_file.file_size_bytes,
                    content_url=f"/api/stored-files/{stored_file.public_id}/content",
                    scan_status=stored_file.scan_status,
                ))
                if submitted_at is None or stored_file.created_at > submitted_at:
                    submitted_at = stored_file.created_at

            if element_uploads and element_uploads[-1].status == "closed":
                status = "closed"
            elif files:
                status = "submitted"
            else:
                status = "open"

            responsible_ids = raw.get("responsible_participant_ids") or []
            # Nur Personen des eigenen Mandanten (Security-Review 1.12.2, L-2): IDs und Namen bleiben gleich lang
            responsible_known = [pid for pid in responsible_ids if pid in participant_public_ids and pid in participant_names]
            responsible_public_ids = [participant_public_ids[pid] for pid in responsible_known]
            results.append(
                SubmissionElementRead(
                    element_ref=element_ref,
                    label=raw["label"],
                    window_start=raw["window_start"],
                    window_end=raw["window_end"],
                    event_date=raw.get("sort_date") if raw.get("event_id") is not None else None,
                    status=status,
                    submitted_at=submitted_at,
                    upload_id=element_uploads[-1].public_id if element_uploads else None,
                    files=files,
                    responsible_participant_id=responsible_public_ids[0] if responsible_public_ids else None,
                    responsible_participant_ids=responsible_public_ids,
                    responsible_participant_names=[participant_names[pid] for pid in responsible_known],
                    withdrawn_count=withdrawn_by_key.get(key, 0) + int(withdrawn_linked.get(element_ref, 0)),
                )
            )
        return results

    def _latest_upload_for_element(
        self, db: Session, assignment: SubmissionAssignment, element_ref: str
    ) -> tuple[ElementKey, SubmissionUpload | None]:
        # Nur Elemente dieser Abgabe (und damit dieses Mandanten): eine fremde oder erfundene
        # Referenz darf weder eine Zeile anlegen noch verraten, ob es den Termin gibt.
        raw = next((item for item in self._resolve_raw_elements(db, assignment) if raw_element_ref(item) == element_ref), None)
        if raw is None:
            raise ValueError("Element gehört nicht zu dieser Abgabe")
        key = raw_element_key(raw)
        uploads = self.repository.list_uploads_for_assignment(db, assignment_id=assignment.id)
        matching = [u for u in uploads if upload_key(u) == key]
        return key, (matching[-1] if matching else None)

    def close_element(self, db: Session, assignment: SubmissionAssignment, element_ref: str) -> SubmissionElementRead:
        """Schliesst ein Element manuell (keine weiteren Uploads mehr moeglich), unabhaengig
        davon, ob schon Dateien eingegangen sind - das Gegenstueck zu reopen_element, seit
        Abgaben ohne Tage-Fenster sonst unbegrenzt offen blieben."""
        lock_submission_element(db, assignment.id)
        (event_id, list_entry_id, manual_element_id), latest = self._latest_upload_for_element(db, assignment, element_ref)
        if latest is not None and latest.status == "closed":
            raise ValueError("Element ist bereits geschlossen")

        self.repository.create_upload(
            db,
            SubmissionUpload(
                assignment_id=assignment.id,
                event_id=event_id,
                list_entry_id=list_entry_id,
                manual_element_id=manual_element_id,
                status="closed",
                submitted_at=None,
            ),
        )
        return self._element_with_todo_sync(db, assignment, element_ref)

    def reopen_element(self, db: Session, assignment: SubmissionAssignment, element_ref: str) -> SubmissionElementRead:
        """Hebt eine manuelle Schliessung wieder auf. Bereits eingereichte Dateien bleiben
        erhalten (kumulatives Modell) - anders als vor der 2026-08-17 Umstellung, als reopen
        die bisherigen Dateien geloescht hat."""
        # Wie close_element unter dem Element-Lock: zwei gleichzeitige Aufrufe legten sonst je eine
        # Wiederöffnungs-Zeile an.
        lock_submission_element(db, assignment.id)
        (event_id, list_entry_id, manual_element_id), latest = self._latest_upload_for_element(db, assignment, element_ref)
        if latest is None or latest.status != "closed":
            raise ValueError("Element ist nicht geschlossen")

        self.repository.create_upload(
            db,
            SubmissionUpload(
                assignment_id=assignment.id,
                event_id=event_id,
                list_entry_id=list_entry_id,
                manual_element_id=manual_element_id,
                status="submitted",
                submitted_at=None,
            ),
        )
        return self._element_with_todo_sync(db, assignment, element_ref)

    def _element_with_todo_sync(self, db: Session, assignment: SubmissionAssignment, element_ref: str) -> SubmissionElementRead:
        """Nach Schliessen/Wiederöffnen: Element neu lesen und seine Aufgabe nachführen."""
        element = next(
            (element for element in self.get_assignment_elements(db, assignment) if element.element_ref == element_ref),
            None,
        )
        if element is None:
            raise ValueError("Element gehört nicht zu dieser Abgabe")
        todo = db.scalar(
            select(ProtocolTodo).where(
                ProtocolTodo.submission_assignment_id == assignment.id,
                ProtocolTodo.element_ref == element.element_ref,
                ProtocolTodo.tenant_id == assignment.tenant_id,
                ProtocolTodo.pending_delete.is_(False),
            )
        )
        changed = todo is not None and self._apply_element_state(
            db, todo, element, expired=window_expired(element, assignment, local_today())
        )
        if self.refresh_completion(db, assignment) or changed:
            db.commit()
        return element

    def assignment_completion(self, db: Session, assignment: SubmissionAssignment) -> bool:
        """Regel «abgeschlossen» (docs/SUBMISSION_OWNER_ACCESS.md, Teil 2):

        - Jedes bekannte Element ist geschlossen oder hat eine geprüfte Datei (Quarantäne zählt nicht).
        - Und es kann nichts mehr dazukommen: manuell sofort; Termine/Zyklus, wenn kein Fenster mehr
          in der Zukunft endet; Listen, wenn der Stichtag vorbei ist (ohne Stichtag zählt der Stand).
        Ohne Elemente ist eine Abgabe nie abgeschlossen."""
        elements = self.get_assignment_elements(db, assignment)
        if not elements:
            return False
        if not all(element.status == "closed" or element_has_clean_files(element) for element in elements):
            return False
        today = local_today()
        if assignment.source_type == "manual":
            return True
        if assignment.source_type == "list":
            return assignment.deadline is None or assignment.deadline < today
        return not any(element.window_end is not None and element.window_end >= today for element in elements)

    def refresh_completion(self, db: Session, assignment: SubmissionAssignment) -> bool:
        """completed_at nachführen (ohne Commit). Liefert True bei einer Änderung."""
        done = self.assignment_completion(db, assignment)
        if done and assignment.completed_at is None:
            assignment.completed_at = datetime.now(UTC)
        elif not done and assignment.completed_at is not None:
            assignment.completed_at = None
        else:
            return False
        db.add(assignment)
        return True

    @staticmethod
    def _apply_element_state(db: Session, todo: ProtocolTodo, element: SubmissionElementRead, *, expired: bool = False) -> bool:
        """Aufgabe eines Elements nach seinem Zustand (Entscheid 2026-11-12, ergänzt 2026-11-18):

        - geprüfte Datei vorhanden → erledigt (Busse einfrieren, Mail «Abgabe eingegangen»)
        - von Hand geschlossen ohne geprüfte Datei → eine offene Aufgabe wird abgebrochen (keine
          Busse). Eine von Hand erledigte oder abgebrochene bleibt, wie sie ist.
        - automatisch geschlossen (``expired``: Fenster/Stichtag vorbei, ohne «nach dem Ende offen
          halten») ohne geprüfte Datei → wie von Hand geschlossen: abgebrochen. Mit «offen halten»
          bleibt sie offen und wird überfällig (Busse läuft ab der Fälligkeit = letzter Tag).
        - wieder geöffnet (von Hand oder Frist verlängert) ohne geprüfte Datei → eine abgebrochene
          Aufgabe wird wieder offen, samt Busse, falls eine Regel greift.

        Dateien im Virenscan zählen nicht: der Scan oder der Job submission_todo_sync erledigen
        die Aufgabe, sobald sie sauber sind. Liefert True, wenn sich etwas geändert hat (ohne Commit)."""
        statuses = dict(db.execute(select(TodoStatus.code, TodoStatus.id)).all())
        current = next((code for code, status_id in statuses.items() if status_id == todo.todo_status_id), None)
        if element_has_clean_files(element):
            target = "done"
        elif element.status == "closed" or expired:
            target = "cancelled" if current in ("open", "in_progress") else None
        else:
            target = "open" if current == "cancelled" else None
        target_id = statuses.get(target) if target else None
        if target_id is None or todo.todo_status_id == target_id:
            return False
        todo.todo_status_id = target_id
        if target == "open":
            todo.completed_at = None
        elif target == "done":
            todo.completed_at = element.submitted_at or datetime.now(UTC)
        else:
            todo.completed_at = datetime.now(UTC)
        db.add(todo)
        db.flush()
        todo_fine_service.sync_todo(db, todo)
        if target == "done":
            todo_notifications.on_submission_done(db, todo)
        return True

    def sync_todos_for_event(self, db: Session, event: Event) -> None:
        """Nach Anlegen/Ändern eines Termins. Gleicht alle Abgaben des Mandanten ab, nicht nur
        die mit dem neuen Tag: bei einem Tag-Wechsel muss auch die Abgabe des alten Tags ihre
        Pendenz verlieren, und Listen-Abgaben zeigen Termintitel."""
        self.sync_todos_for_tenant(db, tenant_id=event.tenant_id)

    def sync_todos_for_list(self, db: Session, *, tenant_id: int, list_definition_id: int) -> None:
        """Nach Änderungen an Einträgen einer Liste: Todos der Listen-Abgaben nachführen, die
        diese Liste als Quelle haben (Verantwortliche je Eintrag)."""
        if not self._abgabebox_booked(db, tenant_id):
            return
        for assignment in self._live_assignments(db, tenant_id):
            if assignment.source_type == "list" and assignment.list_definition_id == list_definition_id:
                self.sync_todos_if_tracked(db, assignment)

    def _live_assignments(self, db: Session, tenant_id: int):
        """Abgaben des Mandanten einzeln und frisch geladen. Jeder Abgleich committet und lässt die
        übrigen bereits geladenen Abgaben verfallen; löscht eine andere Anfrage inzwischen eine davon
        (z. B. die Aufräumschritte einer Spec), wäre schon der Zugriff auf ein Feld ein
        ObjectDeletedError und die Termin-Route antwortete mit 500. Verschwundene Abgaben entfallen."""
        for assignment_id in [a.id for a in self.repository.list_assignments(db, tenant_id=tenant_id)]:
            assignment = self.repository.get_assignment(db, assignment_id)
            if assignment is not None:
                yield assignment

    def sync_todos_for_tenant(self, db: Session, *, tenant_id: int) -> None:
        """Alle Abgaben eines Mandanten abgleichen - nach Änderungen, die mehrere Abgaben treffen
        können (Termin gelöscht, Tag umbenannt, Import)."""
        if not self._abgabebox_booked(db, tenant_id):
            return
        for assignment in self._live_assignments(db, tenant_id):
            if assignment.source_type != "manual":
                self.sync_todos_if_tracked(db, assignment)

    @staticmethod
    def _abgabebox_booked(db: Session, tenant_id: int) -> bool:
        """Wie sync_all_todos: Abgleich aus Termin-/Listenänderungen nur bei voller Buchung. Nach
        einem Downgrade (nur lesen) nimmt die öffentliche Box nichts mehr an - neue Pendenzen
        zeigten auf einen toten Link; bestehende bleiben unverändert stehen."""
        return db.scalar(
            select(TenantFeature.tenant_id).where(
                TenantFeature.tenant_id == tenant_id,
                TenantFeature.feature_code == F.ABGABEBOX,
                TenantFeature.access == "full",
            )
        ) is not None

    def sync_all_todos(self, db: Session) -> dict[str, int]:
        """Job submission_todo_sync: gleicht alle Abgaben aller Mandanten mit gebuchter Abgabebox
        ab. Fängt auf, was kein direkter Auslöser abdeckt (Zykluswechsel, verknüpfte Dateien aus
        dem Upload-Import, Änderungen an Wegen ohne eigenen Abgleich). Idempotent."""
        booked = select(TenantFeature.tenant_id).where(
            TenantFeature.feature_code == F.ABGABEBOX, TenantFeature.access == "full"
        )
        rows = db.execute(
            select(SubmissionAssignment.id, SubmissionAssignment.tenant_id)
            .where(SubmissionAssignment.tenant_id.in_(booked))
            .order_by(SubmissionAssignment.id)
        ).all()
        synced = failed = 0
        # Persönliche Links und zurückgezogene Dateien aufräumen (Fehler nicht stumm, Abgleich läuft weiter)
        try:
            from app.services import submission_access_service

            submission_access_service.cleanup(db)
        except Exception as exc:
            db.rollback()
            record_system_error(db, exc=exc)
            failed += 1
        for assignment_id, tenant_id in rows:
            assignment = db.get(SubmissionAssignment, assignment_id)
            if assignment is None:
                continue
            if self.sync_todos_if_tracked(db, assignment):
                synced += 1
            else:
                failed += 1
        # Meldung bei neuen Abgaben (1.19 D4): im selben Job, keine eigene Lock-ID
        arrivals: dict[str, int] = {}
        try:
            from app.notifications import submissions as submission_notifications

            arrivals = submission_notifications.scan_arrivals(db)
            db.commit()
        except Exception as exc:
            db.rollback()
            record_system_error(db, exc=exc)
            failed += 1
        if failed:
            raise RuntimeError(f"{failed} Abgabe(n) konnten nicht abgeglichen werden")
        return {"assignments": synced, "arrival_files": arrivals.get("files", 0)}

    def sync_todos_if_tracked(
        self, db: Session, assignment: SubmissionAssignment, *, previous_todo_tags: list[str] | None = None
    ) -> bool:
        """Automatischer Todo-Abgleich (FAR-010): nach Anlegen/Ändern einer Abgabe, eines
        Termins oder eines Listeneintrags und periodisch im Job submission_todo_sync.

        Ohne erreichbaren Link gibt es nichts abzugleichen (erwarteter Zustand, kein Fehler).
        Ein unerwarteter Fehler bricht die auslösende Änderung nicht ab, landet aber im
        Fehlerprotokoll. Rückgabe False nur bei einem solchen Fehler."""
        tenant_id = assignment.tenant_id
        try:
            if assignment.access_mode != INTERNAL and submission_link_service.preferred_link(assignment) is None:
                # Keine Aufgaben abzugleichen, «abgeschlossen» trotzdem nachführen
                if self.refresh_completion(db, assignment):
                    db.commit()
                return True
            self.sync_submission_todos(db, assignment, previous_todo_tags=previous_todo_tags)
        except Exception as exc:
            # Nur ein Datenbankfehler hinterlässt eine abgebrochene Transaktion; alles andere
            # lässt die bereits committete auslösende Änderung unberührt.
            if isinstance(exc, SQLAlchemyError):
                db.rollback()
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            return False
        return True

    def sync_submission_todos(
        self, db: Session, assignment: SubmissionAssignment, *, previous_todo_tags: list[str] | None = None
    ) -> dict:
        """Eine Pendenz je Element mit Verantwortlicher Person; Titel, Person, Frist und Link
        folgen dem Element. Hat das Element schon Dateien, ist die Pendenz erledigt (auch bei
        direkt verknüpften Dateien, die den Datenbank-Trigger nicht auslösen).

        Offene Pendenzen, deren Element weggefallen ist (Termin gelöscht, Tag oder Zyklus
        gewechselt, Verantwortliche entfernt, Abgabe ohne Verantwortlichen-Quelle), werden
        gelöscht. Erledigte bleiben als Verlauf stehen."""
        link = submission_link_service.preferred_link(assignment)
        if link is None and assignment.access_mode != INTERNAL:
            raise ValueError("Die Abgabe ist über keinen Link erreichbar – bitte zuerst einen Link auswählen")

        # Zwei gleichzeitige Abgleiche (z. B. zwei Terminänderungen) legten sonst dieselbe Pendenz
        # an; der zweite scheiterte an uix_protocol_todo_submission_element und landete im
        # Fehlerprotokoll. Mit dem Lock je Abgabe wartet er und sieht danach die Pendenzen des ersten.
        lock_submission_element(db, assignment.id)
        # Einzelabgaben: Verantwortliche je Element von Hand (0198), ohne Quelle
        tracked = bool(assignment.responsible_participant_source) or assignment.source_type == "manual"
        raw_elements = self._resolve_raw_elements(db, assignment) if tracked else []
        states = (
            {element.element_ref: element for element in self.get_assignment_elements(db, assignment)}
            if raw_elements else {}
        )
        existing = self.repository.list_todos_for_submission_assignment(db, assignment.id)
        todos_by_ref: dict[str, ProtocolTodo] = {t.element_ref: t for t in existing if t.element_ref}
        # Sammelpendenz aus Abgabe (1.14): Termin- und Listen-Abgaben führen ihre Pendenzen als Kinder
        # einer Eltern-Pendenz («je Anlass eine Person, erledigt sich mit der Datei»)
        parent = next((t for t in existing if not t.element_ref and t.completion_mode == "individual"), None)
        grouped = assignment.source_type in ("events", "list")
        statuses = dict(db.execute(select(TodoStatus.code, TodoStatus.id)).all())
        open_id, done_id = statuses.get("open", 1), statuses.get("done", 3)
        cancelled_id = statuses.get("cancelled", done_id)
        closed_ids = {statuses[code] for code in ("done", "cancelled") if code in statuses}

        created = updated = removed = 0
        today = local_today()
        # Tags der Abgabe (0202); previous_todo_tags = Vorgabe vor einer Änderung der Abgabe
        wanted_tags = submission_todo_tags(assignment)
        previous_tags = wanted_tags if previous_todo_tags is None else previous_todo_tags
        base_url = submission_link_service.abgabebox_base_url(db, assignment.tenant_id)
        current_refs: set[str] = set()

        for raw in raw_elements:
            participant_ids = raw.get("responsible_participant_ids") or []
            if not participant_ids:
                continue
            element_ref = raw_element_ref(raw)
            current_refs.add(element_ref)
            # «Nur intern» (0980): kein Link - eingereicht wird in der Pendenz selbst
            url = f"{submission_link_service.link_url(base_url, link)}/{assignment.public_slug}/{element_ref}" if link is not None else None
            # Das Standard-Element einer Einzelabgabe heisst meist wie die Abgabe: nicht doppelt
            task = assignment.title if raw["label"] == assignment.title else f"{assignment.title}: {raw['label']}"
            due_date = raw.get("window_end")
            state = states.get(element_ref)
            expired = state is not None and window_expired(state, assignment, today)
            # Nur geprüfte Dateien erledigen die Pendenz; Quarantäne/Scanfehler nicht (der Job
            # holt das nach, sobald der Scan sauber ist)
            has_files = bool(state and element_has_clean_files(state))

            todo = todos_by_ref.get(element_ref)
            if todo is None:
                todo = ProtocolTodo(
                    tenant_id=assignment.tenant_id,
                    protocol_element_block_id=None,
                    sort_index=0,
                    task=task,
                    assigned_participant_id=participant_ids[0],
                    todo_status_id=open_id,
                    due_date=due_date,
                    reference_link=url,
                    tags=list(wanted_tags),
                    submission_assignment_id=assignment.id,
                    element_ref=element_ref,
                )
                db.add(todo)
                db.flush()
                created += 1
            else:
                updated += 1
            previous_due = todo.due_date
            merged_tags = merge_submission_todo_tags(list(todo.tags or []), previous=previous_tags, wanted=wanted_tags)
            if merged_tags != list(todo.tags or []):
                todo.tags = merged_tags
            # Kind einer Sammelpendenz aus einem Protokoll (Abgabe aus der Sammelpendenz): die Aufgabe
            # gilt für alle und kommt von der Eltern-Pendenz
            if todo.parent_id is None or grouped:
                todo.task = task
            todo.due_date = due_date
            todo.reference_link = url
            # Alle Verantwortlichen des Elements (mehrere = gemeinsam). Die Anzeige liest
            # protocol_todo_assignee vor assigned_participant_id, daher immer beide nachführen.
            previous = todo_assignee_ids(db, todo.id)
            if not previous and todo.parent_id is not None and todo.assigned_participant_id is not None:
                # Kinder einer Sammelpendenz führen ihre Person nur in assigned_participant_id
                previous = [todo.assigned_participant_id]
            if previous != participant_ids or todo.assigned_participant_id != participant_ids[0]:
                set_todo_assignees(db, todo, participant_ids)
                # Abgabe-Aufgaben haben kein Protokoll: neu Verantwortliche sofort (gebündelt) melden
                todo_notifications.on_assignees_added(db, todo, [pid for pid in participant_ids if pid not in previous])
            if grouped and todo.protocol_element_block_id is None:
                if parent is None:
                    parent = self._new_collective_parent(db, assignment, wanted_tags, open_id)
                if todo.parent_id != parent.id:
                    todo.parent_id = parent.id
            if todo.parent_id is not None and parent is not None and todo.parent_id == parent.id:
                # Bussen-Einstellung der Sammelpendenz (1.15) - vor dem Erledigen unten, damit eine
                # sofort eingefrorene Busse schon nach ihr gerechnet wird; gleicht auch den Bestand an
                todo_collective_service.inherit_fine_settings(db, parent, todo)
            # Frist verlängert: war das Element automatisch zu (alte Frist vorbei) und ist es jetzt
            # wieder offen, geht die Aufgabe wieder auf. Nur dann - eine von Hand abgebrochene
            # Aufgabe eines laufenden Elements bleibt abgebrochen.
            reopened_by_extension = (
                todo.todo_status_id == cancelled_id and not expired and previous_due is not None
                and previous_due < today and (due_date is None or due_date >= today)
            )
            if state is not None and (has_files or state.status == "closed" or expired or reopened_by_extension):
                # Datei geprüft → erledigt (auch aus «abgebrochen»: geschlossen, während die Datei
                # noch im Scan war); ohne Datei geschlossen (von Hand oder Frist vorbei) →
                # abgebrochen, keine Busse; Frist verlängert → wieder offen
                self._apply_element_state(db, todo, state, expired=expired)
            if has_files and todo.todo_status_id == done_id and todo.completed_at is not None:
                self._freeze_fines_after_trigger(db, todo)
            db.add(todo)

        for element_ref, todo in todos_by_ref.items():
            if element_ref not in current_refs and todo.todo_status_id not in closed_ids:
                # Von Hand ergänzte Pendenzen (Notizen, Dateien) nicht löschen, nur abbrechen -
                # fällt das Element nur kurz weg, bleibt die Arbeit erhalten
                # Pendenzen aus einem Protokoll (Abgabe aus der Pendenz erstellt) gehören zum
                # Protokoll: nie löschen, nur abbrechen
                has_details = todo.protocol_element_block_id is not None or (todo.notes or "").strip() or db.scalar(
                    select(ProtocolTodoFile.protocol_todo_id).where(ProtocolTodoFile.protocol_todo_id == todo.id).limit(1)
                )
                if has_details:
                    todo.todo_status_id = cancelled_id
                    db.add(todo)
                else:
                    db.delete(todo)
                removed += 1

        if parent is not None:
            db.flush()
            self._settle_collective_parent(db, assignment, parent, grouped=grouped, wanted_tags=wanted_tags)
        self.refresh_completion(db, assignment)
        db.commit()
        return {"created": created, "updated": updated, "removed": removed}

    @staticmethod
    def _new_collective_parent(db: Session, assignment: SubmissionAssignment, tags: list[str], open_id: int) -> ProtocolTodo:
        """Eltern-Pendenz einer Termin-/Listen-Abgabe: ohne Person, ohne Element, Titel der Abgabe.
        Ihr Status folgt den Kindern (Trigger trg_protocol_todo_collective_status)."""
        parent = ProtocolTodo(
            tenant_id=assignment.tenant_id, protocol_element_block_id=None, sort_index=0, task=assignment.title,
            todo_status_id=open_id, tags=list(tags), submission_assignment_id=assignment.id, element_ref=None,
            completion_mode="individual",
        )
        db.add(parent)
        db.flush()
        return parent

    @staticmethod
    def _settle_collective_parent(db: Session, assignment: SubmissionAssignment, parent: ProtocolTodo, *, grouped: bool, wanted_tags: list[str]) -> None:
        """Eltern-Pendenz nachführen: Titel/Tags der Abgabe; ohne Kinder oder bei einer Einzelabgabe
        (Quelle gewechselt) fällt sie weg, ihre Kinder bleiben als normale Pendenzen."""
        children = list(db.scalars(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent.id)))
        if not grouped or not children:
            for child in children:
                child.parent_id = None
                db.add(child)
            db.flush()
            has_details = (parent.notes or "").strip() or db.scalar(
                select(ProtocolTodoFile.protocol_todo_id).where(ProtocolTodoFile.protocol_todo_id == parent.id).limit(1)
            )
            if has_details and not children:
                # Von Hand gepflegte Notizen/Dateien bleiben: nur abbrechen (wie bei den Kindern)
                cancelled_id = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "cancelled"))
                if cancelled_id is not None and parent.todo_status_id != cancelled_id:
                    parent.todo_status_id = cancelled_id
                    parent.completed_at = datetime.now(UTC)
                    db.add(parent)
                return
            if has_details:
                # Quelle gewechselt (Einzelabgabe): Eltern-Pendenz bleibt als normale, abgebrochene Pendenz
                parent.completion_mode = "shared"
                cancelled_id = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "cancelled"))
                parent.todo_status_id = cancelled_id or parent.todo_status_id
                parent.completed_at = datetime.now(UTC)
                db.add(parent)
                return
            db.delete(parent)
            return
        parent.task = assignment.title
        if list(parent.tags or []) != list(wanted_tags):
            parent.tags = list(wanted_tags)
        db.add(parent)

    @staticmethod
    def _freeze_fines_after_trigger(db: Session, todo: ProtocolTodo) -> None:
        """Der Datenbank-Trigger (Einreichung in der Abgabebox) erledigt die Aufgabe ohne Python,
        also ohne Pendenzen-Busse. Der Abgleich friert sie nach - genau einmal je Abschluss
        (protocol_todo.fine_evaluated_at, Migration 0177), auch wenn der Job tagelang ausfiel.
        Früher galt ein Fenster von zwei Tagen; danach ging die Busse still verloren."""
        if todo.fine_evaluated_at is not None:
            return
        todo_fine_service.sync_todo(db, todo)

    def refresh_todo_links(self, db: Session, assignment: SubmissionAssignment) -> None:
        """Points the reference_link of the Abgabe's existing todos at the current preferred
        link - called whenever the set of links (or a link's token) changes, so todos never
        keep a dead URL. Unlike sync_submission_todos this never creates todos. No link left
        = no reachable URL, so the reference is cleared."""
        link = submission_link_service.preferred_link(assignment)
        base_url = submission_link_service.abgabebox_base_url(db, assignment.tenant_id)
        for todo in self.repository.list_todos_for_submission_assignment(db, assignment.id):
            if not todo.element_ref:
                continue
            todo.reference_link = (
                f"{submission_link_service.link_url(base_url, link)}/{assignment.public_slug}/{todo.element_ref}"
                if link is not None
                else None
            )
            db.add(todo)
        db.commit()

    def get_upload_log(self, db: Session, *, assignment_id: int, element_ref: str | None) -> list[SubmissionUploadLogEntry]:
        rows = self.repository.list_upload_log(db, assignment_id=assignment_id, element_ref=element_ref)
        return [SubmissionUploadLogEntry.model_validate(row) for row in rows]

    def rescan_pending(self, db: Session, assignment_id: int) -> dict:
        """Rescan all pending files for an assignment via ClamAV. Returns scan summary."""
        # ID und Pfad sofort festhalten: die Commits in der Schleife lassen die Objekte verfallen,
        # und ein paralleler Lauf oder eine Löschung kann die Zeile inzwischen geändert haben.
        pending = [
            (stored_file.id, stored_file.storage_path, element_ref)
            for stored_file, element_ref in self.repository.list_pending_files_for_assignment(db, assignment_id=assignment_id)
        ]
        results = {"scanned": len(pending), "clean": 0, "infected": 0, "still_pending": 0}
        for stored_file_id, storage_path, element_ref in pending:
            try:
                # Auf der Platte (STORAGE_WORK_ROOT), nie im RAM-/tmp: Abgabebox-Videos bis 1 GiB
                # (1.10) über den plattformweiten Slot für grosse Scans; kurz warten, sonst pending
                # bis zum nächsten Lauf.
                with get_object_store().local_copy(
                    ABGABEBOX, storage_path, work_dir=storage_work_dir("abgabebox-rescan")
                ) as file_path:
                    result = scanner.scan_large_file(
                        file_path, host=settings.clamav_host, port=settings.clamav_port, wait_seconds=RESCAN_LARGE_SLOT_WAIT_SECONDS
                    )
            except ObjectNotFound:
                result = "error"
            # Ergebnis nur übernehmen, wenn die Datei noch so dasteht wie beim Lesen der Liste: der
            # Job und der Knopf «Erneut prüfen» (oder zwei Personen) können dieselbe Datei
            # gleichzeitig prüfen, und sie kann während des Scans gelöscht werden. Ohne diese
            # Prüfung unter Zeilensperre wurde eine eben freigegebene Datei als «error» gesperrt
            # bzw. der ganze Lauf brach ab. Die Sperre endet mit dem Commit des Ergebnisses.
            stored_file = self.repository.lock_pending_file(db, stored_file_id, storage_path=storage_path)
            if stored_file is None:
                db.commit()
                results["scanned"] -= 1
                continue
            if result == "clean":
                try:
                    if stored_file.storage_path.startswith(IMPORTED_SUBMISSION_PREFIX):
                        # Mandantenimport: die Datei lag nie in der Quarantäne, nur der Status
                        # fehlte (Scan beim Import «pending») - sonst bliebe sie für immer gesperrt
                        # (Security-Audit 2026-11-28, C-05).
                        new_path = stored_file.storage_path
                    else:
                        new_path = _move_from_quarantine(db, stored_file.storage_path)
                except ValueError:
                    # _move_from_quarantine now rejects a storage_path that doesn't
                    # actually start with "quarantine/" instead of silently mismoving it
                    # (audit finding, 2026-08-25) - caught here specifically so one
                    # malformed row can't abort the whole rescan batch for every other
                    # still-pending file behind it in this loop.
                    self.repository.create_upload_log(
                        db, assignment_id=assignment_id, element_ref=element_ref,
                        status="rescan_pending", error_message="Ungültiger Quarantäne-Pfad",
                    )
                    results["still_pending"] += 1
                    continue
                self.repository.update_stored_file_scan(db, stored_file, scan_status="clean", storage_path=new_path)
                self.repository.create_upload_log(db, assignment_id=assignment_id, element_ref=element_ref, status="rescan_clean")
                results["clean"] += 1
            elif result == "error":
                self.repository.update_stored_file_scan(db, stored_file, scan_status="error")
                self.repository.create_upload_log(db, assignment_id=assignment_id, element_ref=element_ref, status="scan_error", error_message="Datei konnte nicht geprüft werden")
                results["still_pending"] += 1
            elif result == "infected":
                self.repository.update_stored_file_scan(db, stored_file, scan_status="infected")
                self.repository.create_upload_log(db, assignment_id=assignment_id, element_ref=element_ref, status="rescan_infected", error_message=stored_file.original_name)
                results["infected"] += 1
            else:
                self.repository.create_upload_log(db, assignment_id=assignment_id, element_ref=element_ref, status="rescan_pending", error_message="ClamAV nicht erreichbar")
                results["still_pending"] += 1
        if results["clean"]:
            # Freigegebene Dateien erledigen ihre Aufgabe gleich (der Trigger greift nur beim
            # Einreichen mit sofort sauberer Datei)
            assignment = self.repository.get_assignment(db, assignment_id)
            if assignment is not None:
                self.sync_todos_if_tracked(db, assignment)
        return results

    def rescan_all_pending(self, db: Session) -> dict:
        """Periodic sweep (see main.py's abgabebox_rescan_loop) so files that were stuck
        `pending` because ClamAV was briefly unreachable at upload time get picked up
        automatically instead of staying invisible until an admin clicks the manual per-
        assignment rescan button."""
        assignment_ids = self.repository.list_assignment_ids_with_pending_files(db)
        totals = {"assignments": len(assignment_ids), "scanned": 0, "clean": 0, "infected": 0, "still_pending": 0}
        for assignment_id in assignment_ids:
            result = self.rescan_pending(db, assignment_id)
            for key in ("scanned", "clean", "infected", "still_pending"):
                totals[key] += result[key]
        return totals

    def get_stored_file_for_upload(self, db: Session, *, upload_id: int, stored_file_id: int):
        upload = self.repository.get_upload(db, upload_id)
        if upload is None:
            return None, None
        for upload_file, stored_file in self.repository.list_upload_files(db, upload_id=upload_id):
            if stored_file.id == stored_file_id:
                return upload, stored_file
        return upload, None
