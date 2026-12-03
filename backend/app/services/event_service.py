from __future__ import annotations

import csv
import uuid
from collections.abc import Iterable
from datetime import date, datetime, time
from io import StringIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.csv_limits import limit_csv_rows
from app.core.cycle_utils import format_cycle_name, get_cycle_year
from app.models import Event, Participant, Protocol
from app.models.entities import CycleConfig, EventCycle, SubmissionUpload, SubmissionUploadFile
from app.repositories.event_repository import EventRepository
from app.schemas.event import EVENT_DATE_MAX, EVENT_DATE_MIN, EVENT_PARTICIPANT_COUNT_MAX, EVENT_TAG_MAX_LENGTH, CycleAssignment, EventCreate, EventUpdate
from app.schemas.protocol import ProtocolCycleInfo
from app.services import public_id_service
from app.services.event_cycle_service import list_cycle_event_ids, lock_cycle_assignments, resolve_protocol_cycle
from app.services.event_categories import HOLIDAY_CATEGORY_ID, is_holiday
from app.services.tabular_import import TabularData


def swiss_today() -> date:
    """Fachliches «heute» in Schweizer Zeit (nie date.today() in UTC: zwischen 00:00 und
    02:00 wäre das noch der Vortag). Zentral über todo_fine_service.today()."""
    from app.services.todo_fine_service import today

    return today()


class CsvRowError(ValueError):
    """Fehler einer CSV-Zeile mit übersetzbarem Code und Parametern (Frontend: events.csvErrors.*).
    Der Text (str) bleibt als Rückfall für ältere Clients erhalten."""

    def __init__(self, code: str, message: str, **params: str | int) -> None:
        super().__init__(message)
        self.code = code
        self.params = params


class ManagedFieldsError(ValueError):
    """Änderung an einem Feld, das eine externe Quelle verwaltet (hitobito-Anlass, «Verwaltet über hitobito»)."""

    def __init__(self, fields: list[str]) -> None:
        super().__init__("managed_by_hitobito")
        self.fields = fields


class EventService:
    def __init__(self, repository: EventRepository | None = None) -> None:
        self.repository = repository or EventRepository()

    def list_events(self, db: Session, *, tenant_id: int, skip: int = 0, limit: int = 100) -> list[Event]:
        return self.repository.list(db, tenant_id=tenant_id, skip=skip, limit=limit)

    def list_for_protocol_cycle(
        self,
        db: Session,
        *,
        protocol: Protocol,
        scope: str = "current",
        search: str = "",
        skip: int = 0,
        limit: int = 200,
        cycle_config_public_id: uuid.UUID | None = None,
        cycle_offset: int = 0,
    ) -> tuple[list[Event], int, ProtocolCycleInfo | None]:
        """Event pool for the planning-mode "Terminübersicht"/candidate popups.

        scope="current" restricts to the protocol's resolved cycle (template's
        CycleConfig + protocol_date); falls back to the full tenant event list
        (cycle=None in the result) if the template has no cycle configured, so
        the popup is never silently empty. scope="all" ignores cycles entirely.

        cycle_config_public_id (optional, überschreibt scope): Termine eines frei gewählten
        Zyklus, relativ zum Protokolldatum um cycle_offset verschoben (0 = Zyklus des
        Protokolls, -1 = vorheriger, ...). Genutzt vom Zyklus-Filter automatischer
        Matrix-Spalten. Ohne Protokolldatum ist der Bezug der heutige Tag.
        """
        event_ids: set[int] | None = None
        cycle_info: ProtocolCycleInfo | None = None
        if cycle_config_public_id is not None:
            cycle_cfg = db.scalar(
                select(CycleConfig).where(
                    CycleConfig.tenant_id == protocol.tenant_id,
                    CycleConfig.public_id == cycle_config_public_id,
                )
            )
            if cycle_cfg is None:
                raise ValueError("Zyklus nicht gefunden")
            reference_date = protocol.protocol_date or swiss_today()
            cycle_year = get_cycle_year(reference_date, cycle_cfg.reset_month, cycle_cfg.reset_day) + cycle_offset
            event_ids = list_cycle_event_ids(db, cycle_cfg.id, cycle_year)
            cycle_info = ProtocolCycleInfo(
                cycle_config_id=cycle_cfg.public_id,
                cycle_year=cycle_year,
                label=format_cycle_name(cycle_cfg.name_pattern, cycle_year),
            )
        elif scope == "current":
            resolved = resolve_protocol_cycle(db, protocol)
            if resolved:
                cycle_cfg, cycle_year = resolved
                event_ids = list_cycle_event_ids(db, cycle_cfg.id, cycle_year)
                cycle_info = ProtocolCycleInfo(
                    cycle_config_id=cycle_cfg.public_id,
                    cycle_year=cycle_year,
                    label=format_cycle_name(cycle_cfg.name_pattern, cycle_year),
                )
        items, total = self.repository.list_filtered(
            db, tenant_id=protocol.tenant_id, event_ids=event_ids, search=search, skip=skip, limit=limit
        )
        return items, total, cycle_info

    def get_event(self, db: Session, event_id: int) -> Event | None:
        return self.repository.get(db, event_id)

    # The six role slots on an Event that reference Participant rows. Kept as a single list
    # so create/update validation can't silently miss a slot if a new one is ever added.
    _PARTICIPANT_ID_FIELDS = (
        "organizer_ids",
        "leadership_ids",
        "participant_ids",
        "spezial1_ids",
        "spezial2_ids",
        "spezial3_ids",
    )

    def _resolve_participant_ids(
        self, db: Session, *, tenant_id: int, id_lists: dict[str, list[uuid.UUID] | None]
    ) -> dict[str, list[int] | None]:
        """Resolves organizer_ids/leadership_ids/participant_ids/spezial1-3_ids from public
        UUIDs to internal ids, scoped to tenant_id. Also serves as this data's tenant-
        ownership validation (what a separate _validate_participant_ids used to do): an id
        from another tenant or a deleted participant simply fails to resolve here, exactly
        as it would have failed the old ownership check - otherwise an event could reference
        a foreign participant (e.g. via a raw API call), surfacing that participant's name."""
        requested_ids: set[uuid.UUID] = set()
        for ids in id_lists.values():
            if ids:
                requested_ids.update(ids)
        mapping = public_id_service.resolve_internal_ids(db, Participant, list(requested_ids), tenant_id=tenant_id) if requested_ids else {}
        resolved: dict[str, list[int] | None] = {}
        for field, ids in id_lists.items():
            if not ids:
                resolved[field] = ids
                continue
            unknown = [i for i in ids if i not in mapping]
            if unknown:
                raise ValueError(f"Unknown participant id(s): {sorted(str(i) for i in unknown)}")
            resolved[field] = [mapping[i] for i in ids]
        return resolved

    def _merge_role_ids(
        self, db: Session, event: Event, values: dict, base: dict[str, list[uuid.UUID]] | None
    ) -> dict[str, list[int] | None]:
        """Rollenlisten mit Ausgangsstand (``EventUpdate.role_ids_base``) als Differenz anwenden:
        entfernt wird, was im Ausgangsstand war und in der gesendeten Liste fehlt, hinzugefügt, was
        neu dazukam. Alles andere bleibt wie in der (unter Zeilensperre gelesenen) Datenbank - so
        gehen gleichzeitig hinzugefügte Personen nicht verloren. Unbekannte IDs im Ausgangsstand
        (inzwischen gelöschte Personen) werden ignoriert."""
        fields = [field for field in (base or {}) if field in values]
        if not fields:
            return {}
        requested = {public_id for field in fields for public_id in base[field]}
        mapping = public_id_service.resolve_internal_ids(db, Participant, list(requested), tenant_id=event.tenant_id)
        merged: dict[str, list[int] | None] = {}
        for field in fields:
            sent = list(values[field] or [])
            before = {mapping[public_id] for public_id in base[field] if public_id in mapping}
            removed = before - set(sent)
            current = [pid for pid in (getattr(event, field) or []) if pid not in removed]
            current += [pid for pid in sent if pid not in before and pid not in current]
            merged[field] = current
        return merged

    def create_event(self, db: Session, payload: EventCreate, *, tenant_id: int) -> Event:
        category_id = self.repository.category_id_by_code(db, "other")
        if category_id is None:
            raise ValueError("Default event category missing")
        resolved_ids = self._resolve_participant_ids(
            db,
            tenant_id=tenant_id,
            id_lists={field: getattr(payload, field) for field in self._PARTICIPANT_ID_FIELDS},
        )
        event = self._build_event_entity(
            tenant_id=tenant_id,
            category_id=category_id,
            event_date=payload.event_date,
            event_end_date=payload.event_end_date,
            tag=payload.tag,
            title=payload.title,
            description=payload.description,
            participant_count=payload.participant_count,
            is_cancelled=payload.is_cancelled,
            organizer_ids=resolved_ids["organizer_ids"],
            leadership_ids=resolved_ids["leadership_ids"],
            participant_ids=resolved_ids["participant_ids"],
            spezial1_ids=resolved_ids["spezial1_ids"],
            spezial2_ids=resolved_ids["spezial2_ids"],
            spezial3_ids=resolved_ids["spezial3_ids"],
            location=payload.location,
            spezial_text1=payload.spezial_text1,
            spezial_text2=payload.spezial_text2,
            spezial_text3=payload.spezial_text3,
            start_time=payload.start_time,
            end_time=payload.end_time,
            spezial_time1=payload.spezial_time1,
            spezial_time2=payload.spezial_time2,
            spezial_count1=payload.spezial_count1,
            spezial_count2=payload.spezial_count2,
            spezial_count3=payload.spezial_count3,
            program=payload.program,
        )
        try:
            lock_cycle_assignments(db, tenant_id, exclusive=False)
            created = self.repository.create(db, event, commit=False)
            if payload.cycle_assignments is None:
                # Ohne explizite Angabe gehört ein Termin standardmässig zu dem Zyklus, in den
                # sein eigenes Datum fällt (je Zyklus-Definition des Mandanten).
                self._apply_default_cycle_assignments(db, created.id, created.event_date, tenant_id=tenant_id)
            elif payload.cycle_assignments:
                self._set_cycle_assignments(db, created.id, payload.cycle_assignments, tenant_id=tenant_id, commit=False)
        except Exception:
            # Repository used to commit the new Event immediately, before cycle assignment
            # validation (foreign cycle_config_id) could still fail - leaving an Event
            # permanently in the DB despite the client seeing an error response.
            db.rollback()
            raise
        db.commit()
        db.refresh(created)
        return created

    def update_event(
        self, db: Session, event_id: int, payload: EventUpdate, *, package_todo_changes: list[dict] | None = None,
    ) -> Event | None:
        """package_todo_changes (optional): nimmt die durch Absage/Wiederaktivieren geänderten
        Aufgabenpaket-Instanzen auf (für das Audit-Log der Route)."""
        # Zeile sperren: zwei gleichzeitige Änderungen ersetzten sonst beide die Zyklus-Zuordnungen
        # (DELETE + INSERT, der zweite scheiterte an pk_event_cycle), und ein PATCH während des
        # Löschens lief auf eine verschwundene Zeile (StaleDataError statt 404).
        if "event_date" in payload.model_fields_set or payload.cycle_assignments is not None:
            # Zyklus-Zuordnungen ändern sich: nicht gleichzeitig mit einer Zyklus-Änderung
            # (lock_cycle_assignments, vor der Zeilensperre).
            tenant_id = db.scalar(select(Event.tenant_id).where(Event.id == event_id))
            if tenant_id is None:
                return None
            lock_cycle_assignments(db, tenant_id, exclusive=False)
        event = db.scalar(
            select(Event).where(Event.id == event_id).with_for_update().execution_options(populate_existing=True)
        )
        if event is None:
            return None
        values = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if k not in ("cycle_assignments", "role_ids_base", "expected")}
        self._reject_managed_fields(db, event, values)
        next_start = values.get("event_date", event.event_date)
        next_end = values.get("event_end_date", event.event_end_date)
        if next_end and next_end < next_start:
            raise ValueError("Event end date must be on or after the start date")
        if "participant_count" in values and values["participant_count"] is not None:
            values["participant_count"] = max(0, int(values["participant_count"]))
        resolved_ids = self._resolve_participant_ids(
            db,
            tenant_id=event.tenant_id,
            id_lists={field: values[field] for field in self._PARTICIPANT_ID_FIELDS if field in values},
        )
        values.update(resolved_ids)
        values.update(self._merge_role_ids(db, event, values, payload.role_ids_base))
        previous_date = event.event_date
        # Zuordnungen, die noch exakt dem Standard fürs alte Datum entsprechen, gelten als
        # nicht manuell angepasst und wandern bei einer Datumsänderung mit.
        follows_default_cycles = (
            payload.cycle_assignments is None
            and next_start != previous_date
            and self._current_cycle_keys(db, event.id) == self._default_cycle_keys(db, previous_date, tenant_id=event.tenant_id)
        )
        was_cancelled = bool(event.is_cancelled)
        try:
            if values:
                event = self.repository.update(db, event, values, commit=False)
            if bool(event.is_cancelled) != was_cancelled:
                # In derselben Transaktion wie die Absage: offene Paket-Instanzen des Termins
                # abbrechen bzw. beim Wiederaktivieren genau diese wieder öffnen.
                from app.services.task_package_service import apply_event_cancellation

                changes = apply_event_cancellation(db, event, cancelled=bool(event.is_cancelled))
                if package_todo_changes is not None:
                    package_todo_changes.extend(changes)
            if payload.cycle_assignments is not None:
                self._set_cycle_assignments(db, event.id, payload.cycle_assignments, tenant_id=event.tenant_id, commit=False)
            elif follows_default_cycles:
                db.query(EventCycle).filter(EventCycle.event_id == event.id).delete(synchronize_session=False)
                self._apply_default_cycle_assignments(db, event.id, next_start, tenant_id=event.tenant_id)
        except Exception:
            db.rollback()
            raise
        db.commit()
        db.refresh(event)
        return event

    def _reject_managed_fields(self, db: Session, event: Event, values: dict) -> None:
        """Felder mit Datenhoheit hitobito (Anlässe 1.12) sind in hocX gesperrt: eine Änderung daran
        lehnt der Server ab (gleicher Wert wie bisher ist kein Fehler - der Dialog sendet alle Felder)."""
        from app.services.connections.hitobito import events as hitobito_events

        locked = hitobito_events.locked_for_event(db, event.id, event.tenant_id)
        if not locked:
            return
        changed: list[str] = []
        for field in locked:
            if field not in values:
                continue
            new = values[field]
            current = getattr(event, field)
            if field in self._PARTICIPANT_ID_FIELDS:
                resolved = self._resolve_participant_ids(db, tenant_id=event.tenant_id, id_lists={field: new})[field]
                if sorted(resolved or []) != sorted(current or []):
                    changed.append(field)
            elif not (new == current or (new in (None, "") and current in (None, ""))):
                changed.append(field)
        if changed:
            raise ManagedFieldsError(sorted(changed))

    def create_external_event(
        self, db: Session, *, tenant_id: int, values: dict, category_id: int | None = None, tag: str | None = None,
    ) -> Event:
        """Termin aus einer externen Quelle (hitobito-Anlass) anlegen, ohne Commit. ``values`` mit
        internen Personen-IDs; Zyklen nach Datum wie beim normalen Anlegen."""
        category = category_id or self.repository.category_id_by_code(db, "other")
        if category is None:
            raise ValueError("Default event category missing")
        allowed = {
            key: value for key, value in values.items()
            if key in ("title", "description", "location", "is_cancelled", "event_date", "event_end_date", "start_time", "end_time",
                       "spezial_text1", "spezial_text2", "spezial_text3", "spezial_time1", "spezial_time2",
                       "spezial_count1", "spezial_count2", "spezial_count3", *self._PARTICIPANT_ID_FIELDS)
        }
        event = self._build_event_entity(
            tenant_id=tenant_id, category_id=category, tag=tag, participant_count=int(values.get("participant_count") or 0),
            **{"title": "", "description": None, "event_end_date": None, **allowed},
        )
        lock_cycle_assignments(db, tenant_id, exclusive=False)
        created = self.repository.create(db, event, commit=False)
        self._apply_default_cycle_assignments(db, created.id, created.event_date, tenant_id=tenant_id)
        return created

    def apply_external_values(self, db: Session, event: Event, values: dict) -> None:
        """Von einer externen Quelle verwaltete Felder schreiben (ohne Commit, ohne Sperre - der
        Aufrufer hält die Zeilensperre). Absage/Wiederaktivieren mit den Paket-Folgen wie
        ``update_event``; Zyklen wandern mit, wenn sie noch dem Standard fürs alte Datum folgen."""
        if not values:
            return
        next_start = values.get("event_date", event.event_date)
        next_end = values.get("event_end_date", event.event_end_date)
        if next_end and next_end < next_start:
            values = {**values, "event_end_date": None}
        if "participant_count" in values:
            values = {**values, "participant_count": max(0, int(values["participant_count"] or 0))}
        previous_date = event.event_date
        follows_default_cycles = next_start != previous_date and (
            self._current_cycle_keys(db, event.id) == self._default_cycle_keys(db, previous_date, tenant_id=event.tenant_id)
        )
        was_cancelled = bool(event.is_cancelled)
        if follows_default_cycles:
            lock_cycle_assignments(db, event.tenant_id, exclusive=False)
        self.repository.update(db, event, values, commit=False)
        if bool(event.is_cancelled) != was_cancelled:
            from app.services.task_package_service import apply_event_cancellation

            apply_event_cancellation(db, event, cancelled=bool(event.is_cancelled))
        if follows_default_cycles:
            db.query(EventCycle).filter(EventCycle.event_id == event.id).delete(synchronize_session=False)
            self._apply_default_cycle_assignments(db, event.id, next_start, tenant_id=event.tenant_id)

    def delete_event(self, db: Session, event_id: int) -> bool:
        """Löscht den Termin. Einreichungen der Abgabebox zu diesem Termin verschwinden per Kaskade -
        ihre Dateien werden vorher vollständig gelöscht, sonst blieben sie verwaist (PRIV-003)."""
        from app.services import deletion_service, erasure_journal

        existing = self.repository.get(db, event_id)
        if existing is None:
            return False
        tenant_id = existing.tenant_id
        # erase_uploads_of committet. Eine Einreichung, die danach, aber vor dem Löschen des
        # Termins eintrifft, fiele per Kaskade weg und liesse ihre Datei verwaist zurück. Daher
        # den Termin sperren (ein neuer Upload braucht per FK einen Key-Share-Lock auf ihn und
        # wartet) und erst löschen, wenn unter der Sperre keine Datei mehr dranhängt.
        for _attempt in range(5):
            deletion_service.erase_uploads_of(db, event_id=event_id)
            # Geteilter Zyklus-Lock vor der Zeilensperre (wie update_event): ein gleichzeitig neu
            # angelegter Zyklus wartet, statt beim Zuordnen am gelöschten Termin zu scheitern.
            lock_cycle_assignments(db, tenant_id, exclusive=False)
            event = db.scalar(select(Event).where(Event.id == event_id).with_for_update().execution_options(populate_existing=True))
            if event is None:
                return False
            remaining = db.scalar(
                select(SubmissionUploadFile.id)
                .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
                .where(SubmissionUpload.event_id == event_id)
                .limit(1)
            )
            if remaining is None:
                break
            # Nächster Durchgang löscht die neue Datei (und committet, gibt die Sperre frei).
        else:
            raise RuntimeError("Einreichungen des Termins konnten nicht vollständig gelöscht werden")
        erasure_journal.record(db, "event", event.public_id, tenant_id=event.tenant_id)
        self.repository.delete(db, event)
        return True

    def delete_impact(self, db: Session, event_id: int) -> dict[str, int]:
        """Was beim Löschen mitverschwindet: Abgabe-Einreichungen (per Kaskade) und deren Dateien.
        Für die Rückfrage im Löschdialog."""
        upload_count = db.scalar(select(func.count()).select_from(SubmissionUpload).where(SubmissionUpload.event_id == event_id)) or 0
        file_count = (
            db.scalar(
                select(func.count())
                .select_from(SubmissionUploadFile)
                .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
                .where(SubmissionUpload.event_id == event_id)
            )
            or 0
        )
        return {"submission_count": int(upload_count), "file_count": int(file_count)}

    def apply_cycle_config_to_events(
        self, db: Session, config: CycleConfig, *, previous_reset: tuple[int, int] | None = None
    ) -> int:
        """Wendet eine neue bzw. geänderte Zyklus-Definition auf die bestehenden Termine an.

        - Neu (previous_reset None): jeder Termin ohne Zuordnung zu diesem Zyklus erhält die
          Standard-Zuordnung nach seinem Datum (wie beim Anlegen eines Termins).
        - Stichtag geändert: Termine, deren Zuordnung zu diesem Zyklus noch genau dem Standard
          des alten Stichtags entspricht, wandern auf den Standard des neuen Stichtags. Manuell
          abweichende Zuordnungen bleiben unverändert.
        Automatisch erzeugte Sitzungs-Platzhalter und Info-Termine «Ferien & Feiertage» bleiben
        aussen vor (sie haben nie Zuordnungen).
        Committet nicht. Gibt die Zahl geänderter Termine zurück."""
        events = db.execute(
            select(Event.id, Event.event_date).where(
                Event.tenant_id == config.tenant_id, Event.is_session_marker.is_(False),
                # Info-Termine «Ferien & Feiertage» haben nie Zyklen (services/event_categories.py)
                Event.event_category_id != HOLIDAY_CATEGORY_ID,
            )
        ).all()
        if not events:
            return 0
        existing: dict[int, set[int]] = {}
        for event_id, cycle_year in db.execute(
            select(EventCycle.event_id, EventCycle.cycle_year).where(EventCycle.cycle_config_id == config.id)
        ).all():
            existing.setdefault(event_id, set()).add(cycle_year)
        changed = 0
        for event_id, event_date in events:
            new_year = get_cycle_year(event_date, config.reset_month, config.reset_day)
            current = existing.get(event_id)
            if previous_reset is None:
                if current:
                    continue
                db.add(EventCycle(event_id=event_id, cycle_config_id=config.id, cycle_year=new_year))
                changed += 1
                continue
            old_year = get_cycle_year(event_date, previous_reset[0], previous_reset[1])
            if current != {old_year} or old_year == new_year:
                continue
            db.query(EventCycle).filter(
                EventCycle.event_id == event_id, EventCycle.cycle_config_id == config.id
            ).delete(synchronize_session=False)
            db.add(EventCycle(event_id=event_id, cycle_config_id=config.id, cycle_year=new_year))
            changed += 1
        return changed

    def _default_cycle_keys(self, db: Session, event_date: date, *, tenant_id: int) -> set[tuple[int, int]]:
        configs = db.query(CycleConfig).filter(CycleConfig.tenant_id == tenant_id).all()
        return {(config.id, get_cycle_year(event_date, config.reset_month, config.reset_day)) for config in configs}

    def _current_cycle_keys(self, db: Session, event_id: int) -> set[tuple[int, int]]:
        rows = db.query(EventCycle).filter(EventCycle.event_id == event_id).all()
        return {(row.cycle_config_id, row.cycle_year) for row in rows}

    def _apply_default_cycle_assignments(self, db: Session, event_id: int, event_date: date, *, tenant_id: int) -> None:
        event = db.get(Event, event_id)
        if event is not None and is_holiday(event):
            return  # Info-Termine «Ferien & Feiertage» bekommen nie Zyklen
        for cycle_config_id, cycle_year in self._default_cycle_keys(db, event_date, tenant_id=tenant_id):
            db.add(EventCycle(event_id=event_id, cycle_config_id=cycle_config_id, cycle_year=cycle_year))

    def _set_cycle_assignments(
        self, db: Session, event_id: int, assignments: list[CycleAssignment], *, tenant_id: int, commit: bool = True
    ) -> None:
        cycle_config_public_ids = {a.cycle_config_id for a in assignments}
        cycle_config_map = public_id_service.resolve_internal_ids(db, CycleConfig, list(cycle_config_public_ids), tenant_id=tenant_id)
        unknown = cycle_config_public_ids - cycle_config_map.keys()
        if unknown:
            raise ValueError(f"Unknown cycle_config_id: {sorted(str(i) for i in unknown)}")
        db.query(EventCycle).filter(EventCycle.event_id == event_id).delete(synchronize_session=False)
        # Derselbe Zyklus zweimal in der Liste verletzte sonst pk_event_cycle (IntegrityError,
        # 400 plus Fehlerprotokoll) - doppelte Einträge sind gleichbedeutend mit einem.
        keys = dict.fromkeys((cycle_config_map[a.cycle_config_id], a.cycle_year) for a in assignments)
        for cycle_config_id, cycle_year in keys:
            db.add(EventCycle(event_id=event_id, cycle_config_id=cycle_config_id, cycle_year=cycle_year))
        if commit:
            db.commit()

    _CSV_ALIASES = {
        "event_date": ["event_date", "startdatum", "start_datum", "datum", "date", "startdate"],
        "event_end_date": ["event_end_date", "enddatum", "end_datum", "endedatum", "enddate"],
        "tag": ["tag", "kategorie", "kategorietag"],
        "title": ["title", "titel", "name"],
        "description": ["description", "beschreibung", "details", "notiz"],
        "participant_count": ["participant_count", "teilnehmerzahl", "teilnehmer", "tn", "anzahl"],
    }

    def preview_csv(
        self, db: Session, csv_text: str, *, column_map: dict[str, str] | None = None
    ) -> dict:
        reader = self._open_csv_reader(csv_text)
        if reader is None:
            return {"detected_columns": [], "resolved_map": {}, "rows": [], "valid_count": 0, "error_count": 0}
        fieldnames = [name for name in reader.fieldnames if name is not None]
        resolved_map = self._resolve_column_map(fieldnames, column_map)
        rows = self._parse_csv_rows(reader, resolved_map)
        return self._preview_result(fieldnames, resolved_map, rows)

    def preview_table(self, db: Session, table: TabularData, *, column_map: dict[str, str] | None = None) -> dict:
        """Vorschau aus einer XLSX-Tabelle (tabular_import.py), gleiche Prüfungen wie preview_csv."""
        resolved_map = self._resolve_column_map(table.headers, column_map)
        rows = self._parse_table_rows(table, resolved_map)
        return self._preview_result(table.headers, resolved_map, rows)

    def _preview_result(self, fieldnames: list[str], resolved_map: dict[str, str], rows: list[dict]) -> dict:
        error_count = sum(1 for row in rows if row["error"])
        return {
            "detected_columns": fieldnames,
            "resolved_map": resolved_map,
            "rows": rows,
            "valid_count": len(rows) - error_count,
            "error_count": error_count,
        }

    def import_csv(
        self, db: Session, csv_text: str, *, tenant_id: int, column_map: dict[str, str] | None = None
    ) -> list[Event]:
        reader = self._open_csv_reader(csv_text)
        if reader is None:
            return []
        fieldnames = [name for name in reader.fieldnames if name is not None]
        resolved_map = self._resolve_column_map(fieldnames, column_map)
        rows = self._parse_csv_rows(reader, resolved_map)
        return self._import_parsed_rows(db, rows, tenant_id=tenant_id)

    def import_table(
        self, db: Session, table: TabularData, *, tenant_id: int, column_map: dict[str, str] | None = None
    ) -> list[Event]:
        """Import aus einer XLSX-Tabelle (tabular_import.py), gleiche Prüfungen wie import_csv."""
        resolved_map = self._resolve_column_map(table.headers, column_map)
        rows = self._parse_table_rows(table, resolved_map)
        return self._import_parsed_rows(db, rows, tenant_id=tenant_id)

    def _parse_table_rows(self, table: TabularData, resolved_map: dict[str, str]) -> list[dict]:
        if any("\x00" in cell for row in table.rows for cell in row):
            raise ValueError("CSV file contains NUL characters")
        return self._parse_csv_rows_unchecked(table.as_dicts(), resolved_map, start=table.header_row + 1)

    def _import_parsed_rows(self, db: Session, rows: list[dict], *, tenant_id: int) -> list[Event]:
        category_id = self.repository.category_id_by_code(db, "other")
        if category_id is None:
            raise ValueError("Default event category missing")

        lock_cycle_assignments(db, tenant_id, exclusive=False)
        created: list[Event] = []
        for row in rows:
            if row["error"]:
                raise ValueError(row["error"])
            event = self._build_event_entity(
                tenant_id=tenant_id,
                category_id=category_id,
                event_date=date.fromisoformat(row["event_date"]),
                event_end_date=date.fromisoformat(row["event_end_date"]) if row["event_end_date"] else None,
                tag=row["tag"],
                title=row["title"],
                description=row["description"],
                participant_count=row["participant_count"],
            )
            db.add(event)
            created.append(event)

        if not created:
            return []

        try:
            db.flush()
            # Wie beim einzelnen Anlegen: Standard-Zuordnung zum Zyklus nach Datum, sonst fehlen
            # importierte Termine in Zyklusfiltern von Protokollen, Abgaben und Fotoalben.
            for event in created:
                self._apply_default_cycle_assignments(db, event.id, event.event_date, tenant_id=tenant_id)
        except Exception:
            db.rollback()
            raise
        db.commit()
        for event in created:
            db.refresh(event)
        return created

    def _open_csv_reader(self, csv_text: str) -> csv.DictReader | None:
        normalized = csv_text.lstrip("\ufeff").strip()
        if not normalized:
            return None
        if "\x00" in normalized:
            # PostgreSQL speichert kein NUL in Textfeldern: der Import scheiterte sonst erst beim
            # INSERT (Fehlerprotokoll-Eintrag), obwohl die Vorschau die Zeilen als gültig zeigte.
            raise ValueError("CSV file contains NUL characters")

        sample = normalized[:2048]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel

        reader = csv.DictReader(StringIO(normalized), dialect=dialect)
        try:
            fieldnames = reader.fieldnames
        except csv.Error as exc:
            raise ValueError(f"CSV file could not be read: {exc}") from exc
        if not fieldnames:
            raise ValueError("CSV headers missing")
        return reader

    def _resolve_column_map(self, fieldnames: list[str], explicit_map: dict[str, str] | None) -> dict[str, str]:
        """Maps target field -> source CSV header. Explicit choices (incl. deliberately unmapped
        fields, signalled by an empty string) always win; otherwise fall back to alias detection."""
        normalized_fieldnames = {self._normalize_header(str(name)): str(name) for name in fieldnames}
        resolved: dict[str, str] = {}
        for field in self._CSV_ALIASES:
            if explicit_map is not None:
                chosen = explicit_map.get(field) or ""
                if chosen and chosen in fieldnames:
                    resolved[field] = chosen
                continue
            for alias in self._CSV_ALIASES[field]:
                match = normalized_fieldnames.get(self._normalize_header(alias))
                if match:
                    resolved[field] = match
                    break
        return resolved

    def _parse_csv_rows(self, reader: csv.DictReader, resolved_map: dict[str, str]) -> list[dict]:
        # csv.Error (z. B. Feld über dem Feldlimit) ist ein Eingabefehler wie jeder andere: als
        # ValueError weitergeben, damit die Route mit 400 statt 500 antwortet.
        try:
            return self._parse_csv_rows_unchecked(reader, resolved_map)
        except csv.Error as exc:
            raise ValueError(f"CSV file could not be read: {exc}") from exc

    def _parse_csv_rows_unchecked(self, reader: Iterable[dict], resolved_map: dict[str, str], *, start: int = 2) -> list[dict]:
        results: list[dict] = []
        for row_number, row in enumerate(limit_csv_rows(reader), start=start):
            if not row or not any(str(value or "").strip() for value in row.values()):
                continue

            normalized_row = {
                self._normalize_header(str(key)): str(value or "").strip()
                for key, value in row.items()
                if key is not None
            }

            def value_for(field: str) -> str:
                header = resolved_map.get(field)
                return normalized_row.get(self._normalize_header(header), "") if header else ""

            start_date_raw = value_for("event_date")
            title = value_for("title")
            if not start_date_raw and not title:
                continue

            entry = {
                "row_number": row_number,
                "event_date": None,
                "event_end_date": None,
                "tag": None,
                "title": None,
                "description": None,
                "participant_count": None,
                "error": None,
                "error_code": None,
                "error_params": None,
            }
            try:
                if not start_date_raw:
                    raise CsvRowError("startDateMissing", f"CSV row {row_number}: Startdatum fehlt", row=row_number)
                if not title:
                    raise CsvRowError("titleMissing", f"CSV row {row_number}: Titel fehlt", row=row_number)
                event_date = self._parse_csv_date(start_date_raw, row_number=row_number, field_label="Startdatum")
                end_date_raw = value_for("event_end_date")
                event_end_date = (
                    self._parse_csv_date(end_date_raw, row_number=row_number, field_label="Enddatum")
                    if end_date_raw
                    else None
                )
                if event_end_date and event_end_date < event_date:
                    raise CsvRowError(
                        "endBeforeStart", f"CSV row {row_number}: Enddatum liegt vor dem Startdatum", row=row_number
                    )
                tag = value_for("tag") or None
                if tag and len(tag) > EVENT_TAG_MAX_LENGTH:
                    raise CsvRowError(
                        "tagTooLong",
                        f"CSV row {row_number}: Tag ist länger als {EVENT_TAG_MAX_LENGTH} Zeichen",
                        row=row_number,
                        max=EVENT_TAG_MAX_LENGTH,
                    )
                participant_count = self._parse_participant_count(value_for("participant_count"), row_number=row_number)
                entry.update(
                    {
                        "event_date": event_date.isoformat(),
                        "event_end_date": event_end_date.isoformat() if event_end_date else None,
                        "tag": tag,
                        "title": title,
                        "description": value_for("description") or None,
                        "participant_count": participant_count,
                    }
                )
            except CsvRowError as exc:
                entry["error"] = str(exc)
                entry["error_code"] = exc.code
                entry["error_params"] = dict(exc.params)
            except ValueError as exc:
                entry["error"] = str(exc)
            results.append(entry)
        return results

    def _build_event_entity(
        self,
        *,
        tenant_id: int,
        category_id: int,
        event_date: date,
        event_end_date: date | None,
        tag: str | None,
        title: str,
        description: str | None,
        participant_count: int,
        is_cancelled: bool = False,
        organizer_ids: list[int] | None = None,
        leadership_ids: list[int] | None = None,
        participant_ids: list[int] | None = None,
        spezial1_ids: list[int] | None = None,
        spezial2_ids: list[int] | None = None,
        spezial3_ids: list[int] | None = None,
        location: str | None = None,
        spezial_text1: str | None = None,
        spezial_text2: str | None = None,
        spezial_text3: str | None = None,
        start_time: time | None = None,
        end_time: time | None = None,
        spezial_time1: time | None = None,
        spezial_time2: time | None = None,
        spezial_count1: int | None = None,
        spezial_count2: int | None = None,
        spezial_count3: int | None = None,
        program: str | None = None,
    ) -> Event:
        self._validate_end_after_start(event_date, event_end_date, error_message="Event end date must be on or after the start date")
        return Event(
            tenant_id=tenant_id,
            event_date=event_date,
            event_end_date=event_end_date,
            event_category_id=category_id,
            tag=tag,
            title=title,
            description=description,
            participant_count=max(0, int(participant_count)),
            is_cancelled=is_cancelled,
            group_id=None,
            organizer_ids=organizer_ids or [],
            leadership_ids=leadership_ids or [],
            participant_ids=participant_ids or [],
            spezial1_ids=spezial1_ids or [],
            spezial2_ids=spezial2_ids or [],
            spezial3_ids=spezial3_ids or [],
            location=location,
            spezial_text1=spezial_text1,
            spezial_text2=spezial_text2,
            spezial_text3=spezial_text3,
            start_time=start_time,
            end_time=end_time,
            spezial_time1=spezial_time1,
            spezial_time2=spezial_time2,
            spezial_count1=spezial_count1,
            spezial_count2=spezial_count2,
            spezial_count3=spezial_count3,
            program=program,
        )

    def _normalize_header(self, value: str) -> str:
        return (
            value.strip()
            .lower()
            .replace("\ufeff", "")
            .replace(" ", "")
            .replace("-", "")
            .replace("_", "")
        )

    def _validate_end_after_start(self, event_date: date, event_end_date: date | None, *, error_message: str) -> None:
        if event_end_date and event_end_date < event_date:
            raise ValueError(error_message)

    def _parse_csv_date(self, value: str, *, row_number: int, field_label: str) -> date:
        normalized = value.strip()
        for parser in (
            date.fromisoformat,
            lambda raw: datetime.strptime(raw, "%d.%m.%Y").date(),
            lambda raw: datetime.strptime(raw, "%d/%m/%Y").date(),
            lambda raw: datetime.strptime(raw, "%Y/%m/%d").date(),
        ):
            try:
                parsed = parser(normalized)
            except ValueError:
                continue
            if not (EVENT_DATE_MIN <= parsed <= EVENT_DATE_MAX):
                raise CsvRowError(
                    "dateOutOfRange",
                    f"CSV row {row_number}: {field_label} liegt ausserhalb von {EVENT_DATE_MIN.year}–{EVENT_DATE_MAX.year}",
                    row=row_number,
                    value=normalized[:40],
                )
            return parsed
        code = "startDateFormat" if field_label == "Startdatum" else "endDateFormat"
        raise CsvRowError(code, f"CSV row {row_number}: {field_label} hat ein unbekanntes Format", row=row_number, value=normalized[:40])

    def _parse_participant_count(self, value: str, *, row_number: int) -> int:
        normalized = value.strip()
        if not normalized:
            return 0
        try:
            count = max(0, int(normalized))
        except ValueError as exc:
            raise CsvRowError(
                "participantCountInvalid", f"CSV row {row_number}: Teilnehmerzahl ist keine ganze Zahl", row=row_number
            ) from exc
        if count > EVENT_PARTICIPANT_COUNT_MAX:
            raise CsvRowError(
                "participantCountTooLarge",
                f"CSV row {row_number}: Teilnehmerzahl ist zu gross",
                row=row_number,
                max=EVENT_PARTICIPANT_COUNT_MAX,
            )
        return count
