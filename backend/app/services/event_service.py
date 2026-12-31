from __future__ import annotations

import csv
import uuid
from collections.abc import Iterable
from datetime import date, datetime, time
from io import StringIO
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.csv_limits import limit_csv_rows
from app.core.cycle_utils import format_cycle_name, get_cycle_year
from app.models import Event, Participant, Protocol
from app.models.entities import CycleConfig, EventCycle, SubmissionUpload, SubmissionUploadFile
from app.repositories.event_repository import EventRepository
from app.schemas.event import EVENT_DATE_MAX, EVENT_DATE_MIN, EVENT_PARTICIPANT_COUNT_MAX, EVENT_TAG_MAX_LENGTH, CycleAssignment, EventCreate, EventUpdate
from app.schemas.protocol import ProtocolCycleInfo
from app.services import event_attendance_service, public_id_service
from app.services.event_cycle_service import list_cycle_event_ids, lock_cycle_assignments, resolve_protocol_cycle
from app.services.event_categories import HOLIDAY_CATEGORY_ID, is_holiday
from app.services.event_visibility import EventReadScope, event_read_scope
from app.services import event_import_batch_service, event_import_review
from app.services import event_table_format as table_format
from app.services import import_matching
from app.services.tabular_import import MAX_CELL_CHARS, TabularData

if TYPE_CHECKING:
    from app.core.security import CurrentUser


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


class StaleEventVersionError(ValueError):
    """Rollenliste ohne Ausgangsstand (role_ids_base) auf einem inzwischen geänderten Termin
    (Entscheid E12): ``lock_version`` des Clients ist veraltet, die ganze Liste würde fremde
    Änderungen überschreiben. Erwartet und kuratiert (Route: 409 «stale_version»)."""

    def __init__(self, current_lock_version: int) -> None:
        super().__init__("stale_version")
        self.current_lock_version = current_lock_version


class EventHasProtocolError(ValueError):
    """Termin trägt ein Protokoll und lässt sich deshalb nicht löschen (1.16, Q4)."""


class EventService:
    def __init__(self, repository: EventRepository | None = None) -> None:
        self.repository = repository or EventRepository()

    def list_events(self, db: Session, *, scope: EventReadScope, skip: int = 0, limit: int = 100) -> list[Event]:
        return self.repository.list(db, scope=scope, skip=skip, limit=limit)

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
        read_scope: EventReadScope | None = None,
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
            db, tenant_id=protocol.tenant_id, event_ids=event_ids, search=search, skip=skip, limit=limit, scope=read_scope,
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

    def create_event(
        self, db: Session, payload: EventCreate, *, tenant_id: int, commit: bool = True,
        classification: int | None = None, origin_protocol_id: int | None = None,
    ) -> Event:
        """Termin anlegen. ``commit=False`` (Termin im Protokoll-Block, 1.17): nur flushen - der
        Aufrufer legt im selben Schritt den Block an und committet beides zusammen (bei einem Fehler
        bleibt kein Termin zurück). ``classification``/``origin_protocol_id`` prüft der Aufrufer."""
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
        if classification is not None:
            event.classification = classification
        if origin_protocol_id is not None:
            event.origin_protocol_id = origin_protocol_id
        try:
            lock_cycle_assignments(db, tenant_id, exclusive=False)
            # Anwesenheit pro Termin (1.16): Vorgabe «Anwesenheit erfassen» des Tags
            event_attendance_service.apply_creation_defaults(db, event)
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
        if not commit:
            db.flush()
            return created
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
        values = {
            k: v for k, v in payload.model_dump(exclude_unset=True).items() if k not in ("cycle_assignments", "role_ids_base", "expected", "lock_version")
        }
        self._check_role_version(event, values, payload)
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
        previous_start = event.start_time
        try:
            if values:
                values["lock_version"] = (event.lock_version or 1) + 1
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
            # Verschoben: Rückmeldungen zurücksetzen und Betroffene benachrichtigen (1.16, Q7)
            event_attendance_service.on_event_rescheduled(db, event, previous_date, previous_start)
            # Schreibpfad: Liste nach Datum (Ein-/Austritt) bzw. Tag-Vorgabe nachführen
            event_attendance_service.sync_events(db, [event])
        except Exception:
            db.rollback()
            raise
        db.commit()
        db.refresh(event)
        return event

    def _check_role_version(self, event: Event, values: dict, payload: EventUpdate) -> None:
        """Versionsprüfung der Rollenlisten (Entscheid E12, unter der Zeilensperre). Eine Liste mit
        Ausgangsstand (``role_ids_base``) wird verlustfrei als Differenz zusammengeführt und braucht
        keine Prüfung. Eine ganze Liste ohne Ausgangsstand überschriebe, was andere inzwischen
        geändert haben: mit veralteter ``lock_version`` abgelehnt. Ohne ``lock_version`` wie bisher."""
        if payload.lock_version is None or payload.lock_version == (event.lock_version or 1):
            return
        base = payload.role_ids_base or {}
        if any(field in values and field not in base for field in self._PARTICIPANT_ID_FIELDS):
            raise StaleEventVersionError(event.lock_version or 1)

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
        self.repository.update(db, event, {**values, "lock_version": (event.lock_version or 1) + 1}, commit=False)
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
        if db.scalar(select(Protocol.id).where(Protocol.event_id == event_id).limit(1)) is not None:
            # Jedes Protokoll gehört zu einem Termin (1.16, Q4): erst das Protokoll löschen
            raise EventHasProtocolError()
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
            # Ein Protokoll, das nach der ersten Prüfung angelegt wurde (es hält per FK einen
            # Key-Share-Lock und wartet, bis wir die Sperre haben), gehört in dieselbe 409-Antwort.
            if db.scalar(select(Protocol.id).where(Protocol.event_id == event_id).limit(1)) is not None:
                db.rollback()
                raise EventHasProtocolError()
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

    def _import_context(self, db: Session, tenant_id: int | None, *, people_allowed: bool, contacts_allowed: bool = False) -> dict:
        """Spalten-Aliase (alle Sprachen, eigener Name der Spezialfelder) und Personen-Zuordnung
        eines Imports (event_table_format.py). Ohne Mandant nur die festen Namen, ohne Personen."""
        from app.core.locale_config_generated import SUPPORTED_LOCALES
        from app.documents.strings import strings_for
        from app.models import Tenant
        from app.schemas.event_field_config import EventFieldConfig

        field_config = None
        if tenant_id is not None:
            field_config = EventFieldConfig.from_stored(db.scalar(select(Tenant.event_field_config_json).where(Tenant.id == tenant_id)))
        all_strings = [strings_for(locale) for locale in SUPPORTED_LOCALES]
        true_words = {strings.get(key, "") for strings in all_strings for key in ("eventImport.yes", "col.cancelled", "label.cancelled")}
        return {
            "aliases": table_format.import_aliases(all_strings, field_config),
            "people": import_matching.PersonResolver(db, tenant_id, by_email=contacts_allowed, first_name_fallback=False) if (people_allowed and tenant_id is not None) else None,
            "people_allowed": people_allowed,
            "true_words": true_words,
        }

    def preview_csv(
        self,
        db: Session,
        csv_text: str,
        *,
        column_map: dict[str, str] | None = None,
        tenant_id: int | None = None,
        people_allowed: bool = False,
        contacts_allowed: bool = False,
        scope: EventReadScope | None = None,
    ) -> dict:
        reader = self._open_csv_reader(csv_text)
        if reader is None:
            return {"detected_columns": [], "resolved_map": {}, "rows": [], "valid_count": 0, "error_count": 0}
        context = self._import_context(db, tenant_id, people_allowed=people_allowed, contacts_allowed=contacts_allowed)
        fieldnames = [name for name in reader.fieldnames if name is not None]
        resolved_map = table_format.resolve_columns(fieldnames, context["aliases"], column_map)
        rows = self._parse_csv_rows(reader, resolved_map, context)
        return self._preview_result(db, fieldnames, resolved_map, rows, scope=scope)

    def preview_table(
        self,
        db: Session,
        table: TabularData,
        *,
        column_map: dict[str, str] | None = None,
        tenant_id: int | None = None,
        people_allowed: bool = False,
        contacts_allowed: bool = False,
        scope: EventReadScope | None = None,
    ) -> dict:
        """Vorschau aus einer Tabelle (XLSX über tabular_import.py oder geprüfte Zeilen), gleiche Prüfungen wie preview_csv."""
        context = self._import_context(db, tenant_id, people_allowed=people_allowed, contacts_allowed=contacts_allowed)
        resolved_map = table_format.resolve_columns(table.headers, context["aliases"], column_map)
        rows = self._parse_table_rows(table, resolved_map, context)
        return self._preview_result(db, table.headers, resolved_map, rows, scope=scope)

    def _preview_result(
        self, db: Session, fieldnames: list[str], resolved_map: dict[str, str], rows: list[dict], *, scope: EventReadScope | None = None,
    ) -> dict:
        """Ergebnis der Vorschau. Mit ``scope`` (Route, Person) zusätzlich Status, Dubletten und Tag-/Ortsabgleich
        gegen den Bestand, den die Person sieht (1.19 I1, event_import_review.py)."""
        error_count = sum(1 for row in rows if row["error"])
        extras = (
            event_import_review.review_rows(db, rows, scope=scope)
            if scope is not None else {"new_tags": [], "known_tags": [], "duplicate_count": 0}
        )
        if scope is None:
            for row in rows:
                row["status"] = "error" if row["error"] else "ready"
        return {
            "detected_columns": fieldnames,
            "resolved_map": resolved_map,
            "rows": rows,
            "valid_count": len(rows) - error_count,
            "error_count": error_count,
            **extras,
        }

    def import_csv(
        self,
        db: Session,
        csv_text: str,
        *,
        tenant_id: int,
        column_map: dict[str, str] | None = None,
        people_allowed: bool = False,
        contacts_allowed: bool = False,
        **import_kwargs,
    ) -> ImportedEvents:
        reader = self._open_csv_reader(csv_text)
        if reader is None:
            return ImportedEvents()
        context = self._import_context(db, tenant_id, people_allowed=people_allowed, contacts_allowed=contacts_allowed)
        fieldnames = [name for name in reader.fieldnames if name is not None]
        resolved_map = table_format.resolve_columns(fieldnames, context["aliases"], column_map)
        rows = self._parse_csv_rows(reader, resolved_map, context)
        return self._import_parsed_rows(db, rows, tenant_id=tenant_id, **import_kwargs)

    def import_table(
        self,
        db: Session,
        table: TabularData,
        *,
        tenant_id: int,
        column_map: dict[str, str] | None = None,
        people_allowed: bool = False,
        contacts_allowed: bool = False,
        **import_kwargs,
    ) -> ImportedEvents:
        """Import aus einer Tabelle (XLSX über tabular_import.py oder geprüfte Zeilen), gleiche Prüfungen wie import_csv."""
        context = self._import_context(db, tenant_id, people_allowed=people_allowed, contacts_allowed=contacts_allowed)
        resolved_map = table_format.resolve_columns(table.headers, context["aliases"], column_map)
        rows = self._parse_table_rows(table, resolved_map, context)
        return self._import_parsed_rows(db, rows, tenant_id=tenant_id, **import_kwargs)

    def _parse_table_rows(self, table: TabularData, resolved_map: dict[str, str], context: dict) -> list[dict]:
        if any("\x00" in cell for row in table.rows for cell in row):
            raise ValueError("CSV file contains NUL characters")
        return self._parse_csv_rows_unchecked(
            table.as_dicts(), resolved_map, context, start=table.header_row + 1, cell_limit=MAX_CELL_CHARS
        )

    def _import_parsed_rows(
        self,
        db: Session,
        rows: list[dict],
        *,
        tenant_id: int,
        user: CurrentUser | None = None,
        options: event_import_review.EventImportOptions | None = None,
        source: str = "file",
        file_format: str | None = None,
    ) -> ImportedEvents:
        """Legt die Zeilen an. Mit ``user`` (Route): Auswahl und Entscheidungen (E8, E10, erneute
        Dublettenprüfung), Stapel und Audit ``event.imported`` in derselben Transaktion (1.19 I1).
        Ohne ``user`` wie bisher: alle Zeilen, eine fehlerhafte bricht ab, kein Stapel."""
        category_id = self.repository.category_id_by_code(db, "other")
        if category_id is None:
            raise ValueError("Default event category missing")

        result = ImportedEvents()
        if user is not None:
            selection = event_import_review.apply_selection(db, rows, options, scope=event_read_scope(user))
            rows = selection.rows
            result.skipped_count = selection.skipped_rows
            result.skipped_duplicate_rows = selection.skipped_duplicate_rows
        lock_cycle_assignments(db, tenant_id, exclusive=False)
        batch = None
        if user is not None and rows:
            batch = event_import_batch_service.create_batch(db, user, source=source)
            result.batch_public_id = batch.public_id
        created: list[Event] = []
        for row in rows:
            if row["error"]:
                raise ValueError(row["error"])
            values = row["values"]
            event = self._build_event_entity(
                tenant_id=tenant_id,
                category_id=category_id,
                event_date=date.fromisoformat(row["event_date"]),
                event_end_date=date.fromisoformat(row["event_end_date"]) if row["event_end_date"] else None,
                tag=row["tag"],
                title=row["title"],
                description=row["description"],
                participant_count=row["participant_count"] or 0,
                is_cancelled=bool(row["is_cancelled"]),
                location=row["location"],
                start_time=_time_or_none(row["start_time"]),
                end_time=_time_or_none(row["end_time"]),
                program=values.get("program"),
                spezial_text1=values.get("spezial_text1"),
                spezial_text2=values.get("spezial_text2"),
                spezial_text3=values.get("spezial_text3"),
                spezial_time1=_time_or_none(values.get("spezial_time1")),
                spezial_time2=_time_or_none(values.get("spezial_time2")),
                spezial_count1=values.get("spezial_count1"),
                spezial_count2=values.get("spezial_count2"),
                spezial_count3=values.get("spezial_count3"),
                **{field: row["people_ids"].get(field) or [] for field in table_format.PEOPLE_FIELDS},
            )
            event.import_batch_id = batch.id if batch is not None else None
            db.add(event)
            created.append(event)

        if not created:
            return result

        try:
            db.flush()
            # Wie beim einzelnen Anlegen: Standard-Zuordnung zum Zyklus nach Datum, sonst fehlen
            # importierte Termine in Zyklusfiltern von Protokollen, Abgaben und Fotoalben.
            for event in created:
                self._apply_default_cycle_assignments(db, event.id, event.event_date, tenant_id=tenant_id)
            if batch is not None and user is not None:
                event_import_batch_service.finish_batch(
                    db, user, batch, created=len(created), skipped=result.skipped_count, file_format=file_format,
                )
        except Exception:
            db.rollback()
            raise
        db.commit()
        for event in created:
            db.refresh(event)
        result.extend(created)
        return result

    def _open_csv_reader(self, csv_text: str) -> csv.DictReader | None:
        normalized = csv_text.lstrip("﻿").strip()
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

    def _parse_csv_rows(self, reader: csv.DictReader, resolved_map: dict[str, str], context: dict) -> list[dict]:
        # csv.Error (z. B. Feld über dem Feldlimit) ist ein Eingabefehler wie jeder andere: als
        # ValueError weitergeben, damit die Route mit 400 statt 500 antwortet.
        try:
            return self._parse_csv_rows_unchecked(reader, resolved_map, context)
        except csv.Error as exc:
            raise ValueError(f"CSV file could not be read: {exc}") from exc

    def _parse_csv_rows_unchecked(
        self, reader: Iterable[dict], resolved_map: dict[str, str], context: dict, *, start: int = 2, cell_limit: int | None = None
    ) -> list[dict]:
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
            title = table_format.clean_text(value_for("title"))
            if not start_date_raw and not title:
                continue

            entry = {
                "row_number": row_number,
                "event_date": None,
                "event_end_date": None,
                "start_time": None,
                "end_time": None,
                "tag": None,
                "title": None,
                "location": None,
                "description": None,
                "participant_count": None,
                "is_cancelled": False,
                "people": {},
                "people_ids": {},
                "values": {},
                "extra_fields": [],
                "warnings": [],
                "error": None,
                "error_code": None,
                "error_params": None,
            }
            try:
                self._parse_row(entry, value_for, resolved_map, context, row_number=row_number, start_date_raw=start_date_raw, title=title, cell_limit=cell_limit)
            except CsvRowError as exc:
                entry["error"] = str(exc)
                entry["error_code"] = exc.code
                entry["error_params"] = dict(exc.params)
            except ValueError as exc:
                entry["error"] = str(exc)
            results.append(entry)
        return results

    def _parse_row(
        self, entry: dict, value_for, resolved_map: dict[str, str], context: dict, *,
        row_number: int, start_date_raw: str, title: str, cell_limit: int | None,
    ) -> None:
        if not start_date_raw:
            raise CsvRowError("startDateMissing", f"CSV row {row_number}: Startdatum fehlt", row=row_number)
        if not title:
            raise CsvRowError("titleMissing", f"CSV row {row_number}: Titel fehlt", row=row_number)
        event_date, date_time, range_end = self._parse_csv_date_value(start_date_raw, row_number=row_number, field_label="Startdatum")
        end_date_raw = value_for("event_end_date")
        event_end_date = (
            self._parse_csv_date_value(end_date_raw, row_number=row_number, field_label="Enddatum")[0] if end_date_raw else range_end
        )
        if event_end_date and event_end_date < event_date:
            raise CsvRowError("endBeforeStart", f"CSV row {row_number}: Enddatum liegt vor dem Startdatum", row=row_number)
        if event_end_date == event_date:
            event_end_date = None
        tag = table_format.clean_text(value_for("tag")) or None
        if tag and len(tag) > EVENT_TAG_MAX_LENGTH:
            raise CsvRowError(
                "tagTooLong", f"CSV row {row_number}: Tag ist länger als {EVENT_TAG_MAX_LENGTH} Zeichen", row=row_number, max=EVENT_TAG_MAX_LENGTH,
            )
        times: dict[str, str | None] = {}
        for field in ("start_time", "end_time", "spezial_time1", "spezial_time2"):
            raw = value_for(field)
            if not raw:
                times[field] = None
                continue
            try:
                times[field] = table_format.format_time(table_format.parse_time_value(raw))
            except ValueError as exc:
                raise CsvRowError(
                    "timeFormat", f"CSV row {row_number}: Uhrzeit hat ein unbekanntes Format", row=row_number,
                    column=resolved_map.get(field, field)[:60], value=raw[:40],
                ) from exc
        if times["start_time"] is None and date_time is not None:
            times["start_time"] = table_format.format_time(date_time)
        if times["start_time"] and times["end_time"] and times["end_time"] < times["start_time"] and not event_end_date:
            raise CsvRowError("endTimeBeforeStart", f"CSV row {row_number}: Ende liegt vor dem Beginn", row=row_number)
        participant_count = self._parse_participant_count(value_for("participant_count"), row_number=row_number)
        counts: dict[str, int | None] = {}
        for field in ("spezial_count1", "spezial_count2", "spezial_count3"):
            raw = value_for(field)
            counts[field] = self._parse_participant_count(raw, row_number=row_number, column=resolved_map.get(field, field)) if raw else None
        cancelled_raw = value_for("is_cancelled")
        try:
            is_cancelled = table_format.parse_bool_value(cancelled_raw, context["true_words"])
        except ValueError as exc:
            raise CsvRowError(
                "cancelledInvalid", f"CSV row {row_number}: Abgesagt ist weder ja noch leer", row=row_number, value=cancelled_raw[:40],
            ) from exc
        texts = {field: table_format.clean_text(value_for(field)) or None for field in ("location", "description", "program", "spezial_text1", "spezial_text2", "spezial_text3")}
        warnings: list[dict] = []
        if cell_limit is not None:
            for field in ("title", "location", "description", "program", "spezial_text1", "spezial_text2", "spezial_text3"):
                if len(value_for(field)) >= cell_limit:
                    warnings.append({"code": "textTruncated", "params": {"row": row_number, "column": resolved_map.get(field, field)[:60], "max": cell_limit}})
        people, people_ids = self._match_people(value_for, resolved_map, context, row_number=row_number, warnings=warnings)
        del warnings[table_format.MAX_WARNINGS_PER_ROW:]

        values = {**texts, **times, **counts}
        entry.update(
            {
                "event_date": event_date.isoformat(),
                "event_end_date": event_end_date.isoformat() if event_end_date else None,
                "start_time": times["start_time"],
                "end_time": times["end_time"],
                "tag": tag,
                "title": title,
                "location": texts["location"],
                "description": texts["description"],
                "participant_count": participant_count,
                "is_cancelled": is_cancelled,
                "people": people,
                "people_ids": people_ids,
                "values": values,
                "extra_fields": [
                    field for field in ("program", "spezial_text1", "spezial_text2", "spezial_text3", "spezial_time1", "spezial_time2", *counts)
                    if values.get(field) is not None
                ],
                "warnings": warnings,
            }
        )

    def _match_people(self, value_for, resolved_map: dict[str, str], context: dict, *, row_number: int, warnings: list[dict]):
        """Personenspalten: Name oder E-Mail je Person, nur eindeutige Treffer werden eingetragen,
        alles andere ist ein Hinweis in der Vorschau (der Termin wird trotzdem importiert)."""
        people: dict[str, list[str]] = {}
        people_ids: dict[str, list[int]] = {}
        index = context["people"]
        for field in table_format.PEOPLE_FIELDS:
            tokens = table_format.split_people(value_for(field))
            if not tokens:
                continue
            column = resolved_map.get(field, field)[:60]
            if index is None:
                if not context["people_allowed"]:
                    warnings.append({"code": "peopleNoPermission", "params": {"row": row_number, "column": column}})
                continue
            ids: list[int] = []
            for token in tokens:
                match = index.match(token)
                if match.id is None and len(warnings) < table_format.MAX_WARNINGS_PER_ROW:
                    warnings.append({"code": f"person{match.status[0].upper()}{match.status[1:]}", "params": {"row": row_number, "column": column, "value": token[:80]}})
                elif match.id is not None and match.id not in ids:
                    ids.append(match.id)
            if ids:
                people_ids[field] = ids
                people[field] = index.names(ids)
        return people, people_ids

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

    def _parse_csv_date_value(self, value: str, *, row_number: int, field_label: str) -> tuple[date, time | None, date | None]:
        """Datum einer Zelle (event_table_format.parse_date_value): TT.MM.JJJJ, ISO, TT/MM/JJJJ,
        Excel-Seriennummer, Zeitraum des früheren Exports. Gibt (Datum, Uhrzeit, Ende) zurück."""
        normalized = value.strip()
        try:
            parsed, parsed_time, range_end = table_format.parse_date_value(normalized)
        except ValueError:
            code = "startDateFormat" if field_label == "Startdatum" else "endDateFormat"
            raise CsvRowError(code, f"CSV row {row_number}: {field_label} hat ein unbekanntes Format", row=row_number, value=normalized[:40]) from None
        for candidate in (parsed, range_end):
            if candidate is not None and not (EVENT_DATE_MIN <= candidate <= EVENT_DATE_MAX):
                raise CsvRowError(
                    "dateOutOfRange",
                    f"CSV row {row_number}: {field_label} liegt ausserhalb von {EVENT_DATE_MIN.year}–{EVENT_DATE_MAX.year}",
                    row=row_number,
                    value=normalized[:40],
                )
        return parsed, parsed_time, range_end

    def _parse_csv_date(self, value: str, *, row_number: int, field_label: str) -> date:
        return self._parse_csv_date_value(value, row_number=row_number, field_label=field_label)[0]

    def _parse_participant_count(self, value: str, *, row_number: int, column: str | None = None) -> int:
        """Ganze Zahl ab 0 (leer = 0). ``column``: Spalte eines Zahlen-Spezialfelds (eigener Fehlercode)."""
        normalized = table_format.clean_text(value).replace("'", "").replace("’", "")
        if not normalized:
            return 0
        if normalized.endswith(".0"):
            normalized = normalized[:-2]
        try:
            count = max(0, int(normalized))
        except ValueError as exc:
            if column is not None:
                raise CsvRowError("numberInvalid", f"CSV row {row_number}: {column} ist keine ganze Zahl", row=row_number, column=column[:60]) from exc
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


class ImportedEvents(list):
    """Angelegte Termine eines Imports (Liste wie bisher) plus Stapel und Auslassungen (1.19 I1)."""

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.batch_public_id = None
        self.skipped_count = 0
        self.skipped_duplicate_rows: list[int] = []


def _time_or_none(value: str | None) -> time | None:
    return time.fromisoformat(value) if value else None
