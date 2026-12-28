from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.documents.locking import lock_row

from app.models import Event, EventCategory, Protocol, ProtocolElement, ProtocolElementBlock, Template
from app.repositories.protocol_element_repository import (
    ProtocolElementBlockRepository,
    ProtocolElementRepository,
)
from app.schemas.protocol import (
    LinkedTodoRead,
    ProtocolElementBlockRead,
    ProtocolElementBlockUpdate,
    ProtocolElementRead,
    ProtocolElementUpdate,
)
from app.services.snapshot_reference_ids import (
    SnapshotReferenceLoader,
    participant_display_names,
    snapshot_reference_ids,
    translate_attendance_entries,
    translate_list_snapshot_refs,
    translate_participant_refs,
)
from app.schemas.event import EVENT_DATE_MAX, EVENT_DATE_MIN
from app.services import public_id_service
from app.services.element_config import parse_session_time
from app.services.linked_todo import linked_todo_id, load_linked_todo, public_config
from app.services.todo_visibility import TodoReadScope
from app.core import fines_switch
from app.services.fine_tariff_service import attendance_fine_values
from app.services.responsible_label_service import resolve_display_section_titles_batch


class BlockConfigConflict(Exception):
    """Blockkonfiguration wurde seit dem Stand des Clients geändert (409 config_conflict)."""

    def __init__(self, block: ProtocolElementBlock) -> None:
        super().__init__("config_conflict")
        self.block = block


class ProtocolElementService:
    def __init__(
        self,
        repository: ProtocolElementRepository | None = None,
        block_repository: ProtocolElementBlockRepository | None = None,
    ) -> None:
        self.repository = repository or ProtocolElementRepository()
        self.block_repository = block_repository or ProtocolElementBlockRepository()

    def list_protocol_elements(self, db: Session, protocol_id: int, *, todo_scope: TodoReadScope | None = None) -> list[ProtocolElementRead]:
        """``todo_scope``: Sichtbarkeit der Pendenzen der betrachtenden Person (todo_read_scope) für
        «Pro Pendenz»-Blöcke (linked_todo). Ohne Scope keine verknüpfte Pendenz (fail-closed)."""
        from app.services.protocol_service import ProtocolService

        ProtocolService().refresh_membership_blocks(db, protocol_id)
        protocol_row = db.execute(
            select(Protocol.status, Protocol.tenant_id, Protocol.template_id, Protocol.public_id).where(Protocol.id == protocol_id)
        ).one_or_none()
        protocol_status = protocol_row.status if protocol_row else ""
        protocol_tenant_id = protocol_row.tenant_id if protocol_row else None
        protocol_template_id = protocol_row.template_id if protocol_row else None
        protocol_public_id = protocol_row.public_id if protocol_row else None
        element_rows = self.repository.list_for_protocol(db, protocol_id)
        elements = [row[0] for row in element_rows]
        show_when_empty_by_id = {row[0].id: row[1] for row in element_rows}
        template_element_public_ids = {row[0].id: row[2] for row in element_rows}
        element_public_ids = {element.id: element.public_id for element in elements}
        block_rows = self.repository.list_blocks_for_elements(db, [element.id for element in elements])
        blocks_by_element: dict[int, list[ProtocolElementBlockRead]] = {}
        section_titles_by_element_id = resolve_display_section_titles_batch(db, elements, protocol_status or "", protocol_tenant_id)

        # Erst alle Konfigurationen aufbereiten, dann die Referenzen aller Blöcke gesammelt
        # nachschlagen (SnapshotReferenceLoader) - vorher bis zu acht Abfragen je Block.
        refs = SnapshotReferenceLoader(db, protocol_tenant_id)
        fine_values: dict | None = None
        # Bussen wirksam (core/fines_switch.py): einmal je Protokoll, nur bei Anwesenheitsblöcken
        fines_on: bool | None = None
        configs: list[dict] = []
        for row in block_rows:
            block = row.ProtocolElementBlock
            config = public_config(dict(block.configuration_snapshot_json or {}))
            # Bussen: der Block trägt nur fines_enabled, Konto und Beträge kommen aus dem Tarif
            # der Vorlage bzw. des Mandanten (fine_tariff_service). attendance-fines.ts liest
            # diese Schlüssel.
            if row.element_type_code == "attendance":
                if fines_on is None and config.get("fines_enabled") and protocol_tenant_id is not None:
                    fines_on = fines_switch.fines_enabled(db, protocol_tenant_id)
                values = attendance_fine_values(db, config, protocol_tenant_id, protocol_template_id, fine_values, enabled=fines_on)
                if config.get("fines_enabled") and protocol_tenant_id is not None and fines_on:
                    fine_values = values
                config.update(values)
            if protocol_tenant_id is not None or row.element_type_code == "attendance":
                refs.want_translations(config, attendance=row.element_type_code == "attendance")
            configs.append(config)

        for index, row in enumerate(block_rows):
            config = configs[index]
            if row.element_type_code == "attendance":
                config = translate_attendance_entries(db, config, protocol_tenant_id, refs=refs)
            if protocol_tenant_id is not None:
                config = translate_participant_refs(db, config, protocol_tenant_id, refs=refs)
                config = translate_list_snapshot_refs(db, config, protocol_tenant_id, refs=refs)
            configs[index] = config
            refs.want_display(config)

        for row, config in zip(block_rows, configs):
            block = row.ProtocolElementBlock
            blocks_by_element.setdefault(block.protocol_element_id, []).append(
                ProtocolElementBlockRead(
                    id=block.public_id,
                    protocol_element_id=element_public_ids.get(block.protocol_element_id)
                    or public_id_service.resolve_public_id(db, ProtocolElement, block.protocol_element_id),
                    template_element_block_id=row.template_element_block_public_id,
                    element_definition_id=row.element_definition_public_id,
                    element_type_id=block.element_type_id,
                    render_type_id=block.render_type_id,
                    element_type_code=row.element_type_code,
                    render_type_code=row.render_type_code,
                    config_version=block.config_version,
                    title_snapshot=block.title_snapshot,
                    display_title_snapshot=block.display_title_snapshot,
                    description_snapshot=block.description_snapshot,
                    block_title_snapshot=block.block_title_snapshot,
                    copy_from_last_protocol=bool(config.get("copy_from_last_protocol", False)),
                    is_editable_snapshot=block.is_editable_snapshot,
                    allows_multiple_values_snapshot=block.allows_multiple_values_snapshot,
                    sort_index=block.sort_index,
                    render_order=block.render_order,
                    is_required_snapshot=block.is_required_snapshot,
                    is_visible_snapshot=block.is_visible_snapshot,
                    export_visible_snapshot=block.export_visible_snapshot,
                    configuration_snapshot_json=config,
                    public_reference_ids=snapshot_reference_ids(db, config, protocol_tenant_id, refs=refs),
                    linked_todo=_linked_todo_read(db, config, protocol_tenant_id, todo_scope),
                    participant_names=participant_display_names(db, config, protocol_tenant_id, refs=refs)
                    if protocol_tenant_id is not None
                    else {},
                    text_content=row.text_content,
                    tracked_dirty=bool(row.tracked_dirty),
                    tracked_baseline_content=row.tracked_baseline_content,
                    display_compiled_text=row.display_compiled_text,
                    display_snapshot_json=row.display_snapshot_json or {},
                    origin=block.origin,
                    config_customized=block.config_customized,
                )
            )

        return [
            ProtocolElementRead(
                id=element.public_id,
                protocol_id=protocol_public_id
                if protocol_public_id is not None
                else public_id_service.resolve_public_id(db, Protocol, element.protocol_id),
                template_element_id=template_element_public_ids.get(element.id),
                sort_index=element.sort_index,
                section_name_snapshot=section_titles_by_element_id[element.id],
                section_order_snapshot=element.section_order_snapshot,
                is_required_snapshot=element.is_required_snapshot,
                is_visible_snapshot=element.is_visible_snapshot,
                export_visible_snapshot=element.export_visible_snapshot,
                show_when_empty=show_when_empty_by_id.get(element.id, False),
                origin=element.origin,
                template_title=element.template_title_snapshot,
                visibility_customized=element.visibility_customized,
                blocks=blocks_by_element.get(element.id, []),
            )
            for element in elements
        ]

    def update_protocol_element(self, db: Session, protocol_element_id: int, payload: ProtocolElementUpdate):
        """Umbenennen und Aus-/Einblenden laufen über ProtocolAgendaService (merkt die Abweichung
        von der Vorlage, Editor 1a); sort_index per PATCH ist veraltet (PUT element-order), zählt
        aber ebenfalls als eigene Reihenfolge des Protokolls."""
        from app.services.protocol_agenda_service import AgendaError, ProtocolAgendaService

        protocol_element = self.repository.get(db, protocol_element_id)
        if protocol_element is None:
            return None
        values = payload.model_dump(exclude_unset=True, exclude={"expected"})
        if not values:
            return protocol_element
        agenda = ProtocolAgendaService()
        # Wie Hinzufügen/Sortieren: Protokollzeile sperren, Element danach frisch laden
        if lock_row(db, db.get(Protocol, protocol_element.protocol_id)).status == "abgeschlossen":
            # Abschluss lief gleichzeitig (die Route prüft den Status ohne Sperre)
            raise AgendaError("protocol_closed", "Protocol is already abgeschlossen")
        protocol_element = lock_row(db, protocol_element)
        title = values.pop("section_name_snapshot", None)
        if title is not None:
            agenda.rename_element(protocol_element, title)
        visible = values.pop("is_visible_snapshot", None)
        if visible is not None:
            agenda.set_visibility(protocol_element, visible)
        if values.keys() & {"sort_index", "section_order_snapshot"}:
            protocol = db.get(Protocol, protocol_element.protocol_id)
            protocol.agenda_order_customized = True
            db.add(protocol)
        if values:
            return self.repository.update(db, protocol_element, values)
        db.add(protocol_element)
        db.commit()
        db.refresh(protocol_element)
        return protocol_element

    def delete_protocol_element_block(self, db: Session, protocol_element_block_id: int) -> bool:
        protocol_element_block = self.block_repository.get(db, protocol_element_block_id)
        if protocol_element_block is None:
            return False
        self.block_repository.delete(db, protocol_element_block)
        return True

    def update_protocol_element_block(
        self, db: Session, protocol_element_block_id: int, payload: ProtocolElementBlockUpdate, *, actor_id: int | None = None,
    ):
        values = payload.model_dump(exclude_unset=True)
        expected_version = values.pop("expected_config_version", None)
        protocol_element_block = self.block_repository.get(db, protocol_element_block_id)
        if protocol_element_block is None:
            return None
        if not values:
            return protocol_element_block
        if "configuration_snapshot_json" in values:
            # Optimistische Sperre (Concurrency-Audit CONC-005): Zeile sperren und frisch laden,
            # dann gegen den Stand des Clients prüfen - sonst überschriebe das Gesamt-JSON still
            # eine gleichzeitige Änderung (z. B. eine andere Matrixzelle).
            protocol_element_block = lock_row(db, protocol_element_block)
            if expected_version is not None and expected_version != protocol_element_block.config_version:
                raise BlockConfigConflict(protocol_element_block)
        previous_config = dict(protocol_element_block.configuration_snapshot_json or {})
        if "configuration_snapshot_json" in values:
            # «Personen anzeigen» (1.17, P4): Auswahl, Spalten und Momentaufnahme nur über die Routen
            # settings/refresh (Rechte der handelnden Person), nie über das freie Konfigurations-JSON
            from app.services import people_block_service

            values["configuration_snapshot_json"] = people_block_service.protect_config(previous_config, values["configuration_snapshot_json"])
        updated = self.block_repository.update(db, protocol_element_block, values)
        if "configuration_snapshot_json" in values:
            self._sync_event_attendance(db, updated, previous_config, actor_id)
        self._sync_session_date_marker(db, updated)
        return updated

    def _has_attendance_block(self, db: Session, protocol_id: int) -> bool:
        from app.services import event_attendance_service

        return event_attendance_service.protocol_has_attendance_block(db, protocol_id)

    def _sync_event_attendance(self, db: Session, block: ProtocolElementBlock, previous_config: dict, actor_id: int | None) -> None:
        """Geänderte Status eines Anwesenheitsblocks bzw. einer Matrix-Spalte mit Termin in die Zeilen
        des Termins schreiben (1.16, event_attendance_service.on_block_saved)."""
        from app.services import event_attendance_service

        element = db.get(ProtocolElement, block.protocol_element_id)
        protocol = db.get(Protocol, element.protocol_id) if element is not None else None
        if protocol is None or protocol.status == "abgeschlossen":
            return
        event_attendance_service.on_block_saved(db, protocol, block, previous_config, actor_id)
        db.commit()

    def set_attendance_status(
        self, db: Session, block_id: int, participant_id: int, participant_name: str, status: str, *, actor_id: int | None = None,
    ) -> ProtocolElementBlock | None:
        """Atomic, single-participant upsert into one attendance block's attendance_entries -
        reads the block fresh *under a row lock* and writes back only this participant's entry,
        instead of the client sending the whole array back (see focused-element-editor.tsx::
        handleAttendanceChange). Ohne die Zeilensperre (Concurrency-Audit CONC-005) lasen zwei
        gleichzeitige Klicks denselben Stand und der zweite Commit verwarf den ersten."""
        block = self.block_repository.get(db, block_id)
        if block is None:
            return None
        block = lock_row(db, block)
        config = dict(block.configuration_snapshot_json or {})
        entries = [
            entry for entry in config.get("attendance_entries", []) if entry.get("participant_id") != participant_id
        ]
        previous_entry = next(
            (entry for entry in config.get("attendance_entries", []) if entry.get("participant_id") == participant_id), {}
        )
        previous_config = dict(config)
        # Rückmeldungs-Vermerke (abgemeldet am …) bleiben am Eintrag
        entries.append({**previous_entry, "participant_id": participant_id, "participant_name": participant_name, "status": status})
        config["attendance_entries"] = entries
        updated = self.block_repository.update(db, block, {"configuration_snapshot_json": config})
        self._sync_event_attendance(db, updated, previous_config, actor_id)
        return updated

    def _sync_session_date_marker(self, db: Session, block: ProtocolElementBlock) -> None:
        config = block.configuration_snapshot_json or {}
        if config.get("block_kind") != "session_date":
            return

        protocol_element = db.get(ProtocolElement, block.protocol_element_id)
        if protocol_element is None:
            return
        protocol = db.get(Protocol, protocol_element.protocol_id)
        if protocol is None:
            return
        template = db.get(Template, protocol.template_id)
        if template is None:
            return

        selected_date = config.get("selected_date")
        parsed_date = None
        if isinstance(selected_date, str) and selected_date:
            try:
                parsed_date = date.fromisoformat(selected_date.strip())
            except ValueError:
                return  # kein Datum (freier Text im Block): nur im Block, kein Termin, kein 500
            if not EVENT_DATE_MIN <= parsed_date <= EVENT_DATE_MAX:
                return  # ausserhalb des Terminbereichs (wie POST /events): Kalender-Abo/Zyklus liefen über
        parsed_time = parse_session_time(config.get("selected_time"))
        title = (config.get("session_label") or "Nächste Sitzung").strip() or "Nächste Sitzung"
        tag = (config.get("session_tag") or "next_session").strip() or "next_session"

        # Gibt es von dieser Vorlage schon ein späteres Protokoll, gehört template.next_event_id
        # (und damit der verknüpfte Termin) zur Kette dieses späteren Protokolls. Eine Korrektur im
        # älteren Protokoll darf ihn weder verschieben noch leeren - sie bleibt nur im Block (PDF).
        newer_protocol_exists = db.scalar(
            select(Protocol.id)
            .where(
                Protocol.tenant_id == protocol.tenant_id,
                Protocol.template_id == protocol.template_id,
                Protocol.protocol_date > protocol.protocol_date,
            )
            .limit(1)
        )
        if newer_protocol_exists is not None:
            return

        if not parsed_date:
            # Folgeprotokoll ohne eigene «nächste Sitzung» (Vorbelegung leer): der Zeiger zeigt noch
            # auf die Sitzung dieses Protokolls. Nicht leeren, sonst verlieren offene Pendenzen
            # «bis nächste Sitzung» ihr Datum, nur weil hier z. B. die Bezeichnung geändert wurde.
            if template.next_event_id is not None and template.next_event_id != protocol.event_id:
                template.next_event_id = None
            if protocol.event_id:
                template.last_event_id = protocol.event_id
            db.add(template)
            db.commit()
            return

        next_event = db.get(Event, template.next_event_id) if template.next_event_id else None
        if next_event is not None and next_event.id == protocol.event_id:
            # Das Folgeprotokoll hängt an genau dem Termin, den das vorherige Protokoll als
            # «nächste Sitzung» angelegt hat. Seine eigene nächste Sitzung ist ein neuer Termin -
            # sonst würde die Sitzung dieses Protokolls (samt Pendenzen «bis nächste Sitzung»)
            # auf das neue Datum verschoben.
            next_event = None
        if next_event is not None and not next_event.is_session_marker and next_event.event_date != parsed_date:
            # Übernommener, normaler Termin wird nie verschoben: anderes Datum = anderer Termin
            next_event = None
        if next_event is None:
            # Kein Doppel (1.16, Q10): ein Termin mit dem Tag der Sitzung am gewählten Datum, an dem
            # noch kein Protokoll dieser Vorlage hängt, wird die nächste Sitzung.
            next_event = db.scalar(
                select(Event).where(
                    Event.tenant_id == protocol.tenant_id, Event.event_date == parsed_date, Event.tag == tag,
                    Event.is_cancelled.is_(False), Event.id != protocol.event_id,
                    ~select(Protocol.id).where(Protocol.event_id == Event.id, Protocol.template_id == template.id).exists(),
                ).order_by(Event.id).limit(1)
            )
            if next_event is not None:
                template.next_event_id = next_event.id
        if next_event is None:
            category_id = db.scalar(select(EventCategory.id).where(EventCategory.code == "group_session"))
            if category_id is None:
                category_id = db.scalar(select(EventCategory.id).where(EventCategory.code == "other"))
            if category_id is None:
                # Falling back to the magic id 1 here (audit finding, 2026-08-25) would
                # silently attach the generated session-marker event to whatever category
                # happens to occupy that id - a missing seed category is a data/setup bug
                # that should surface loudly instead.
                raise ValueError("Neither 'group_session' nor 'other' event category is seeded for this installation")
            next_event = Event(
                tenant_id=protocol.tenant_id,
                event_date=parsed_date,
                start_time=parsed_time,
                event_category_id=int(category_id),
                tag=tag,
                title=title,
                description="Generated from session date block",
                is_session_marker=True,
                # Sofort sichtbar mit Einladungskreis der Vorlage (1.16, Q10); Stufe wie das Protokoll
                attendance_enabled=bool(template.attendance_enabled_default) or self._has_attendance_block(db, protocol.id),
                classification=protocol.classification,
            )
            db.add(next_event)
            db.flush()
            template.next_event_id = next_event.id
            from app.services.event_service import EventService

            EventService()._apply_default_cycle_assignments(db, next_event.id, parsed_date, tenant_id=protocol.tenant_id)
        elif next_event.is_session_marker:
            previous_date, previous_start = next_event.event_date, next_event.start_time
            next_event.event_date = parsed_date
            next_event.start_time = parsed_time
            next_event.tag = tag
            next_event.title = title
            db.add(next_event)
            db.flush()
            # Verschoben: Rückmeldungen zurücksetzen und Betroffene benachrichtigen (Q7)
            from app.services import event_attendance_service

            event_attendance_service.on_event_rescheduled(db, next_event, previous_date, previous_start)

        if protocol.event_id:
            template.last_event_id = protocol.event_id

        db.add(template)
        db.commit()
        # Termin mit Tag kann Element einer Abgabe sein
        from app.services.submission_service import SubmissionService

        SubmissionService().sync_todos_for_tenant(db, tenant_id=protocol.tenant_id)


def _linked_todo_read(db, config: dict, tenant_id: int | None, todo_scope: TodoReadScope | None) -> LinkedTodoRead | None:
    """Nur für Tabellenblöcke «Pro Pendenz» mit Pendenzfeldern - sonst keine Abfrage. Eine für die
    Person nicht sichtbare Pendenz ergibt None wie eine gelöschte (linked_todo.load_linked_todo)."""
    if todo_scope is None or linked_todo_id(config) is None or not any(isinstance(item, dict) and item.get("enabled") for item in config.get("todo_fields") or []):
        return None
    todo = load_linked_todo(db, config, tenant_id, scope=todo_scope)
    if todo is None:
        return None
    return LinkedTodoRead(
        task=todo.task,
        description=todo.description,
        participant=todo.participant,
        due_date=todo.due_date,
        due_marker=todo.due_marker,
        status_code=todo.status_code,
        origin=todo.origin,
    )

# Registriert den Session-Hook überall, wo Personen-Blöcke geschrieben werden (nicht in app/core/db.py:
# der storage-worker bleibt ohne Protokoll-Dienste, tests/test_process_kind_secrets.py)
from app.services import protocol_contact_level as _protocol_contact_level  # noqa: F401,E402  Session-Hook: Kontaktdaten im Personen-Block stufen das offene Protokoll sofort
