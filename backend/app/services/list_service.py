from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Text, bindparam, func, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.models import Event, ListColumn, ListDefinition, ListEntry, Participant
from app.models.entities import SubmissionUpload, SubmissionUploadFile
from app.repositories.list_repository import ListRepository
from app.schemas.list_definition import (
    ListColumnCreate,
    ListColumnRead,
    ListColumnUpdate,
    ListDefinitionCreate,
    ListDefinitionRead,
    ListDefinitionUpdate,
    ListEntryCreate,
    ListEntryRead,
    ListEntryUpdate,
)
from app.services import circle_source_service, field_values, list_classification, list_columns, list_profile_service, public_id_service


class RequiredMissingError(field_values.FieldValueError):
    """Pflichtspalte(n) beim Anlegen leer oder beim Ändern geleert (Entscheid F2)."""

    code = "list_required_missing"


class OptionInUseError(field_values.FieldValueError):
    """Option einer Auswahl-Spalte soll wegfallen, ist aber noch gewählt und der Aufruf sagt nicht,
    was mit den Werten geschieht (``option_moves``). Antwort 409 nennt je Option die Anzahl
    Einträge; die Oberfläche fragt dann «Werte leeren» oder «auf andere Option umhängen» (F6)."""

    code = "list_option_in_use"

    def __init__(self, message: str, *, options: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.options = list(options or [])

    def detail(self) -> dict[str, Any]:
        result = super().detail()
        if self.options:
            result["options"] = self.options
        return result


@dataclass
class _Conversion:
    target: field_values.Field
    converted: int
    cleared: int


def _yes_no(language: str) -> dict[str, str]:
    """Ja/Nein in der Sprache der Person (Umwandlung Ja/Nein -> Text, Vorschau)."""
    from app.documents.strings import strings_for

    strings = strings_for(language)
    return {"yes": strings.get("fieldValue.yes", "Ja"), "no": strings.get("fieldValue.no", "Nein")}


def _column_bound(db: Session, definition: ListDefinition, column: ListColumn) -> bool:
    """Bestimmt die Spalte Mitglieder eines Lesekreises? (Vorschau zeigt dann die Sperre.)"""
    try:
        circle_source_service.ensure_column_unbound(db, definition, column)
    except HTTPException:
        return True
    return False


def lock_linked_list_definitions(db: Session, list_ids, *, tenant_id: int | None, max_level: int | None = None) -> set[int]:
    """Sperrt die Listen, die ein Baustein gerade verknüpft, bis zum Commit (Audit 07, C10).

    Gegenstück zur Zeilensperre in DELETE /lists/{id}: läuft das Löschen zuerst, wartet das
    Verknüpfen und findet die Liste danach nicht mehr (-> «Linked list not found»); verknüpft
    der Baustein zuerst, sieht das Löschen nach dem Warten die Verknüpfung und antwortet 409.
    FOR SHARE statt FOR UPDATE: blockiert nur das Löschen/Ändern der Liste, nicht gleichzeitige
    Verknüpfungen oder neue Einträge. Feste Reihenfolge gegen Deadlocks.
    Liefert die gefundenen IDs (nur Listen des Mandanten; mit ``max_level`` nur bis zu dieser Stufe -
    eine vertrauliche Liste ohne Stufe der Person gilt wie unbekannt, 1.18 P5)."""
    ids = sorted({int(list_id) for list_id in list_ids if list_id})
    if not ids or tenant_id is None:
        return set()
    statement = select(ListDefinition.id).where(ListDefinition.id.in_(ids), ListDefinition.tenant_id == tenant_id)
    if max_level is not None:
        statement = statement.where(list_classification.level_clause(max_level))
    return set(db.scalars(statement.order_by(ListDefinition.id).with_for_update(read=True)))


def _uuid_or_error(value: Any, message: str) -> uuid.UUID:
    """Öffentliche ID aus einem Listenwert; ungültiger Text ergibt dieselbe Meldung wie eine
    unbekannte ID statt des rohen Parserfehlers als 400-Detail (F-392)."""
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(message) from exc


class ListService:
    def __init__(self, repository: ListRepository | None = None) -> None:
        self.repository = repository or ListRepository()

    def _normalize_value(self, db: Session, tenant_id: int, column: ListColumn | str, raw_value: dict[str, Any] | None) -> dict[str, Any]:
        """Wert einer Spalte prüfen und in gespeicherte Form bringen. Typen ohne Verweis (Text,
        Zahl, Datum, Auswahl, Ja/Nein) prüft allein das Feldwerte-Modul; ein unbekannter Typ ist ein
        Fehler (nie still Text)."""
        field = field_values.Field(value_type=column) if isinstance(column, str) else list_columns.field_of(column)
        value_type = field.value_type
        if value_type in field_values.SCALAR_TYPES:
            return field_values.normalize_scalar(field, raw_value)
        if value_type not in field_values.REFERENCE_TYPES:
            raise field_values.FieldValueError("Unsupported field type")
        if raw_value is not None and not isinstance(raw_value, dict):
            raise field_values.FieldValueError("Value must be an object")
        normalized = self._normalize_reference(db, tenant_id, value_type, raw_value)
        return {} if field_values.is_empty(field, normalized) else normalized

    def _normalize_reference(self, db: Session, tenant_id: int, value_type: str, raw_value: dict[str, Any] | None) -> dict[str, Any]:
        # participant_id(s)/event_id arrive as public UUIDs from the API - resolve to
        # internal ids scoped to tenant_id here, which also serves as their ownership
        # validation (an id from another tenant simply fails to resolve): before the
        # underlying tenant check existed at all, responsible_label_service resolved these
        # ids to a real Participant without a tenant filter of its own, so a writer could
        # store another tenant's participant_id here and have their name/label displayed -
        # a cross-tenant PII leak (audit finding H1, 2026-08-25).
        value = raw_value or {}
        if value_type == "participant":
            participant_id = value.get("participant_id")
            if not participant_id:
                return {}
            internal_id = public_id_service.resolve_internal_id(db, Participant, _uuid_or_error(participant_id, "Participant not found"), tenant_id=tenant_id)
            if internal_id is None:
                raise ValueError("Participant not found")
            return {"participant_id": internal_id}
        if value_type == "participants":
            participant_ids = value.get("participant_ids")
            if not isinstance(participant_ids, list):
                return {}
            if len(participant_ids) > 500:
                raise ValueError("Too many participants")
            # Jede Person nur einmal (Reihenfolge bleibt): sonst erschiene dieselbe Person mehrfach als Verantwortliche.
            public_ids = list(dict.fromkeys(
                _uuid_or_error(pid, "Participant not found") for pid in participant_ids if str(pid or "").strip()
            ))
            id_map = public_id_service.resolve_internal_ids(db, Participant, public_ids, tenant_id=tenant_id)
            if len(id_map) != len(set(public_ids)):
                raise ValueError("Participant not found")
            return {"participant_ids": [id_map[pid] for pid in public_ids]}
        if value_type == "event":
            event_id = value.get("event_id")
            if not event_id:
                return {}
            internal_id = public_id_service.resolve_internal_id(db, Event, _uuid_or_error(event_id, "Event not found"), tenant_id=tenant_id)
            if internal_id is None:
                raise ValueError("Event not found")
            return {"event_id": internal_id}
        return {}  # pragma: no cover - nur Verweis-Typen kommen hierher

    def _denormalize_value(self, db: Session, value_type: str, stored_value: dict[str, Any] | None) -> dict[str, Any]:
        """Inverse of _normalize_value - translates the internal ids stored in
        list_entry.values_json back to public UUIDs before a value crosses the API."""
        value = stored_value or {}
        if value_type == "participant" and value.get("participant_id") is not None:
            public_id = public_id_service.resolve_public_id(db, Participant, value["participant_id"])
            return {"participant_id": public_id} if public_id else {}
        if value_type == "participants" and isinstance(value.get("participant_ids"), list):
            mapping = public_id_service.resolve_public_ids(db, Participant, value["participant_ids"])
            return {"participant_ids": [mapping[i] for i in value["participant_ids"] if i in mapping]}
        if value_type == "event" and value.get("event_id") is not None:
            public_id = public_id_service.resolve_public_id(db, Event, value["event_id"])
            return {"event_id": public_id} if public_id else {}
        return dict(value)

    @staticmethod
    def _stats_columns(definition: ListDefinition) -> list[ListColumn]:
        return [
            column for column in definition.columns
            if column.value_type in field_values.SUMMABLE_TYPES or (column.is_required and column.value_type in field_values.REQUIRABLE_TYPES)
        ]

    def column_stats(self, db: Session, definitions: list[ListDefinition]) -> dict[int, dict[str, tuple[int, str | None]]]:
        """Je Liste und Spalte (fehlende Pflichtwerte, Summe einer Zahlspalte) über ALLE Einträge.
        Nur lesend; eine Abfrage für alle Listen, die Zahl- oder Pflichtspalten haben."""
        wanted = {definition.id: self._stats_columns(definition) for definition in definitions}
        wanted = {definition_id: columns for definition_id, columns in wanted.items() if columns}
        result: dict[int, dict[str, tuple[int, str | None]]] = {}
        if not wanted:
            return result
        values_by_list: dict[int, list[dict]] = {definition_id: [] for definition_id in wanted}
        for definition_id, values_json in db.execute(
            select(ListEntry.list_definition_id, ListEntry.values_json).where(ListEntry.list_definition_id.in_(wanted))
        ).all():
            values_by_list[definition_id].append(values_json or {})
        for definition_id, columns in wanted.items():
            rows = values_by_list[definition_id]
            stats: dict[str, tuple[int, str | None]] = {}
            for column in columns:
                field = list_columns.field_of(column)
                missing = sum(1 for values in rows if field_values.is_empty(field, values.get(column.key))) if field.required else 0
                summed = field_values.total(field, (values.get(column.key) for values in rows))
                stats[column.key] = (missing, format(summed[0], "f") if summed is not None else None)
            result[definition_id] = stats
        return result

    def _definition_read(self, definition: ListDefinition, *, db: Session | None = None,
                         stats: dict[str, tuple[int, str | None]] | None = None, user=None) -> ListDefinitionRead:
        columns = list_columns.columns_of(definition)
        by_id = {column.id: column for column in columns}
        role = lambda column_id: by_id[column_id].key if column_id in by_id else None  # noqa: E731
        if stats is None and db is not None:
            stats = self.column_stats(db, [definition]).get(definition.id, {})
        stats = stats or {}
        return ListDefinitionRead.model_validate(definition).model_copy(
            update={
                "columns": [
                    ListColumnRead(
                        id=column.key, title=column.title, value_type=column.value_type, sort_index=column.sort_index,
                        config=dict(column.config_json or {}), is_required=bool(column.is_required),
                        missing_count=stats.get(column.key, (0, None))[0], total=stats.get(column.key, (0, None))[1],
                    )
                    for column in columns
                ],
                "label_column_id": role(definition.label_column_id),
                "responsible_column_id": role(definition.responsible_column_id),
                # Profil aus Listen und Funktions-Liste (1.17, P3)
                **list_profile_service.read_fields(definition),
                # Klassifizierung (1.18, P5)
                **list_classification.read_fields(definition, user),
            }
        )

    def _entry_read(self, db: Session, entry: ListEntry, *, definition: ListDefinition | None = None) -> ListEntryRead:
        definition = definition or self.repository.get_definition(db, entry.list_definition_id)
        values = {}
        for column in list_columns.columns_of(definition):
            value = self._denormalize_value(db, column.value_type, list_columns.get_value(entry, column))
            if value:
                values[column.key] = value
        fields = {column.key: list_columns.field_of(column) for column in list_columns.columns_of(definition)}
        return ListEntryRead(
            id=entry.public_id,
            list_definition_id=public_id_service.resolve_public_id(db, ListDefinition, entry.list_definition_id),
            sort_index=entry.sort_index,
            values=values,
            missing_required=field_values.missing_required(fields, entry.values_json or {}),
            created_at=entry.created_at,
            updated_at=entry.updated_at,
        )

    def _normalize_values(
        self, db: Session, definition: ListDefinition, raw: dict[str, Any] | None, *, current: dict[str, Any] | None = None,
        actor=None,
    ) -> dict[str, Any]:
        """Werte aus der API (öffentliche IDs) je Spalte prüfen und intern speichern. Unbekannte
        Spalten-Keys sind ein Fehler; ``current`` wird mit den genannten Spalten überschrieben.
        ``actor``: ein neu gewählter Termin muss für die Person sichtbar sein (Stufe, K6-O1/K7) -
        sonst «Event not found» wie ein unbekannter; ein unveränderter Wert bleibt erlaubt."""
        by_key = {column.key: column for column in definition.columns}
        result = dict(current or {})
        scope = None
        cleared_required: list[str] = []
        for key, value in (raw or {}).items():
            column = by_key.get(str(key))
            if column is None:
                raise ValueError("Unknown list column")
            normalized = self._normalize_value(db, definition.tenant_id, column, value)
            if (
                actor is not None and column.value_type == "event" and normalized.get("event_id") is not None
                and normalized != (current or {}).get(column.key)
            ):
                from app.services import event_visibility

                scope = scope or event_visibility.event_read_scope(actor)
                if event_visibility.get_readable(db, scope, normalized["event_id"]) is None:
                    raise ValueError("Event not found")
            if normalized:
                result[column.key] = normalized
            else:
                if current is not None and getattr(column, "is_required", False) and column.key in current:
                    cleared_required.append(column.key)
                result.pop(column.key, None)
        # Pflicht (Entscheid F2): hart beim Anlegen und beim Leeren. Andere Zellen eines Eintrags
        # bleiben änderbar, auch wenn eine Pflichtzelle aus dem Bestand noch leer ist.
        fields = {column.key: list_columns.field_of(column) for column in definition.columns}
        missing = field_values.missing_required(fields, result)
        blocked = missing if current is None else [key for key in cleared_required if key in missing]
        if blocked:
            raise RequiredMissingError("Required list columns are empty", keys=blocked)
        return result

    def list_definitions(self, db: Session, *, user) -> list[ListDefinitionRead]:
        """Listen, die die Person sieht (1.18, P5: vertrauliche nur mit Stufe und MFA - sonst fehlen sie ganz)."""
        definitions = self.repository.list_definitions(db, tenant_id=user.current_tenant_id, max_level=list_classification.max_level(user))
        stats = self.column_stats(db, definitions)
        return [self._definition_read(item, stats=stats.get(item.id, {}), user=user) for item in definitions]

    def definition_read(self, db: Session, definition: ListDefinition, *, user) -> ListDefinitionRead:
        return self._definition_read(definition, db=db, user=user)

    def get_definition(self, db: Session, list_definition_id: int) -> ListDefinition | None:
        return self.repository.get_definition(db, list_definition_id)

    @staticmethod
    def new_definition(payload: ListDefinitionCreate, *, tenant_id: int) -> ListDefinition:
        """Neue Liste mit Startspalten, noch nicht gespeichert (Anlegen und «Neue Liste aus Datei»)."""
        entity = ListDefinition(
            tenant_id=tenant_id,
            name=payload.name,
            description=payload.description,
            is_active=payload.is_active,
            is_group_source=payload.is_group_source,
            classification=getattr(payload, "classification", 1),
        )
        # Mindestens eine Spalte; Rollen wie bei der Migration: erste Text-/Personen-Spalte
        starts = payload.columns or [ListColumnCreate(title="Name", value_type="text")]
        entity.columns = [
            ListColumn(
                title=column.title.strip(), value_type=column.value_type, sort_index=(index + 1) * 10,
                **ListService._column_settings(column.value_type, column.config, column.is_required),
            )
            for index, column in enumerate(starts[: list_columns.MAX_COLUMNS])
        ]
        return entity

    @staticmethod
    def _column_settings(value_type: str, config: Any, required: bool | None, *, previous: dict | None = None) -> dict[str, Any]:
        """Geprüfte Einstellungen und Pflicht einer Spalte (Feldwerte-Modul). Ja/Nein kann keine
        Pflicht sein (leer = Nein)."""
        settings = {"config_json": field_values.normalize_config(value_type, config, previous=previous)}
        if required is not None:
            if required and value_type not in field_values.REQUIRABLE_TYPES:
                raise field_values.FieldConfigError("This field type cannot be required")
            settings["is_required"] = bool(required)
        return settings

    @staticmethod
    def default_roles(definition: ListDefinition) -> dict[str, int | None]:
        """Rollen einer neuen Liste (nach dem Flush, braucht Spalten-IDs): erste Text-/Termin-Spalte
        benennt, erste Personen-Spalte ist verantwortlich. Leer, wenn keine passt."""
        label = next((c for c in definition.columns if c.value_type in list_columns.LABEL_TYPES), None)
        responsible = next((c for c in definition.columns if c.value_type in list_columns.PARTICIPANT_TYPES), None)
        if label is None and responsible is None:
            return {}
        return {"label_column_id": label.id if label else None, "responsible_column_id": responsible.id if responsible else None}

    def create_definition(self, db: Session, payload: ListDefinitionCreate, *, tenant_id: int, user=None) -> ListDefinitionRead:
        created = self.repository.create_definition(db, self.new_definition(payload, tenant_id=tenant_id))
        roles = self.default_roles(created)
        if roles and list_classification.is_confidential(created):
            # Vertrauliche Liste: keine Verantwortlichen-Spalte (Bezeichnungen lecken sonst über Pendenzen, P5)
            roles = {**roles, "responsible_column_id": None}
        if roles:
            created = self.repository.update_definition(db, created, roles)
        return self._definition_read(created, db=db, user=user)

    def update_definition(
        self, db: Session, list_definition_id: int, payload: ListDefinitionUpdate
    ) -> ListDefinitionRead | None:
        definition = self.repository.get_definition(db, list_definition_id)
        if definition is None:
            return None
        values = payload.model_dump(exclude_unset=True)
        by_key = {column.key: column for column in definition.columns}
        for role, allowed in (("label_column_id", list_columns.LABEL_TYPES), ("responsible_column_id", list_columns.PARTICIPANT_TYPES)):
            if role not in values:
                continue
            if values[role] is None:
                continue
            if role == "responsible_column_id":
                # Vertrauliche Liste: keine Verantwortlichen-Spalte (1.18, P5) - 409
                list_classification.ensure_usable_as_source(definition, "responsible_column", db)
            column = by_key.get(str(values[role]))
            if column is None:
                raise ValueError("Unknown list column")
            if column.value_type not in allowed:
                raise ValueError("List column type does not fit the role")
            values[role] = column.id
        # Funktions-Liste: Kernrollen bleiben (409); Profil-Einstellungen prüfen und setzen (1.17, P3)
        list_profile_service.guard_roles(definition, values)
        profile_keys = {"show_in_profile", "profile_label", "profile_person_columns", "since_column_id"}
        profile_touched = bool(profile_keys & set(values)) or "label_column_id" in values or "responsible_column_id" in values
        enabled = list_profile_service.apply_settings(definition, values)
        for role in ("label_column_id", "responsible_column_id"):
            if role in values:
                setattr(definition, role, values[role])
        list_profile_service.check_ready(definition)
        updated = self.repository.update_definition(db, definition, values) if values else definition
        if not values:
            db.commit()
        if profile_touched and updated.show_in_profile:
            if enabled:
                # Erstabgleich beim Einschalten: laufende Zuweisungen «seit unbekannt» (ausser «Seit» gefüllt)
                list_profile_service.sync_definition(db, updated, initial=True)
                db.commit()
            else:
                list_profile_service.after_list_change(db, updated)
        return self._definition_read(updated, db=db)

    # ── Spalten ────────────────────────────────────────────────────────────────────────────

    def add_column(self, db: Session, definition: ListDefinition, payload: ListColumnCreate) -> ListDefinitionRead:
        # Liste sperren, damit gleichzeitige Anfragen die Grenze nicht gemeinsam überschreiten
        db.execute(select(ListDefinition.id).where(ListDefinition.id == definition.id).with_for_update())
        db.refresh(definition, attribute_names=["columns"])
        if len(definition.columns) >= list_columns.MAX_COLUMNS:
            raise ValueError("Too many list columns")
        last = max((column.sort_index for column in definition.columns), default=0)
        column = ListColumn(
            title=payload.title.strip(), value_type=payload.value_type, sort_index=last + 10,
            **self._column_settings(payload.value_type, payload.config, payload.is_required),
        )
        self.repository.add_column(db, definition, column)
        # Neue Pflichtspalte: erlaubt, Bestand wird markiert (Antwort nennt missing_count)
        return self._definition_read(definition, db=db)

    def update_column(
        self, db: Session, definition: ListDefinition, column: ListColumn, payload: ListColumnUpdate, *, actor: Any = None, language: str = "de",
    ) -> ListDefinitionRead:
        values = payload.model_dump(exclude_unset=True, exclude_none=True)
        values.pop("option_moves", None)
        convert_mode = values.pop("convert", None)
        if "title" in values:
            values["title"] = values["title"].strip()
        type_changed = "value_type" in values and values["value_type"] != column.value_type
        new_type = values.get("value_type", column.value_type)
        config = values.pop("config", None)
        required = values.pop("is_required", None)
        if type_changed or config is not None or required is not None:
            previous = None if type_changed else dict(column.config_json or {})
            if config is None:
                # Typwechsel ohne Einstellungen: leer beginnen; sonst die bisherigen behalten
                config = {} if type_changed else previous
            if required is None and type_changed and new_type not in field_values.REQUIRABLE_TYPES:
                required = False
            settings = self._column_settings(new_type, config, required, previous=previous)
            if not type_changed and new_type == field_values.CHOICE:
                self._resolve_removed_options(
                    db, definition, column, previous or {}, settings["config_json"], payload.option_moves or {},
                    required=bool(settings.get("is_required", column.is_required)), actor=actor,
                )
            if settings["config_json"] != (column.config_json or {}) or type_changed:
                values["config_json"] = settings["config_json"]
            if "is_required" in settings and settings["is_required"] != bool(column.is_required):
                values["is_required"] = settings["is_required"]
        if convert_mode and not type_changed:
            raise field_values.FieldConfigError("Conversion needs a new field type", code="list_convert_unsupported")
        if type_changed:
            # Ein Typwechsel leert oder wandelt die Werte: nicht an einer Spalte, die Kreis-Mitglieder
            # bestimmt (409; Entscheid L4: gesperrt statt nur gewarnt)
            circle_source_service.ensure_column_unbound(db, definition, column)
            # ... und nicht an einer Kernspalte der Funktions-Liste (1.17, P3)
            list_profile_service.guard_column(definition, column)
        conversion = None
        if type_changed and convert_mode:
            conversion = self._convert_column(db, definition, column, new_type, config, mode=convert_mode, language=language)
            if new_type == field_values.CHOICE:
                values["config_json"] = dict(conversion.target.config)
        if type_changed:
            # Rollen, deren Typ nicht mehr passt, entfallen
            if definition.label_column_id == column.id and values["value_type"] not in list_columns.LABEL_TYPES:
                definition.label_column_id = None
            if definition.responsible_column_id == column.id and values["value_type"] not in list_columns.PARTICIPANT_TYPES:
                definition.responsible_column_id = None
        if conversion is not None:
            # In derselben Transaktion wie die Umwandlung (Commit im Repository); ohne Inhalte
            from app.services.audit_service import AuditService

            AuditService().log(
                db, action="list.column_converted", actor=actor, tenant_id=definition.tenant_id,
                entity_type="list_definition", entity_id=definition.id, commit=False,
                details={
                    "column": column.key, "from": column.value_type, "to": new_type, "mode": convert_mode,
                    "converted": conversion.converted, "cleared": conversion.cleared,
                },
            )
        self.repository.update_column(db, definition, column, values, clear_values=type_changed and conversion is None)
        return self._definition_read(definition, db=db)

    # ── Umwandlung (1.17, L4; Entscheide F7, F9) ───────────────────────────────────────────────

    @staticmethod
    def _column_values(db: Session, definition: ListDefinition, column: ListColumn) -> list[tuple[int, Any]]:
        """(Eintrag-ID, gespeicherter Wert) aller gefüllten Werte der Spalte, in Listenreihenfolge.
        Liest nur den einen Schlüssel aus values_json."""
        return [
            (row[0], row[1]) for row in db.execute(
                select(ListEntry.id, ListEntry.values_json[column.key])
                .where(ListEntry.list_definition_id == definition.id, ListEntry.values_json.has_key(column.key))
                .order_by(ListEntry.sort_index.asc(), ListEntry.id.asc())
            )
        ]

    def conversion_preview(
        self, db: Session, definition: ListDefinition, column: ListColumn, target_type: str, target_config: Any, *, language: str = "de",
    ) -> dict[str, Any]:
        """Vorschau einer Umwandlung: Zählung passt/passt nicht/leer und Beispiele. Schreibt nichts."""
        from app.services.field_values import convert

        source = list_columns.field_of(column)
        stored = self._column_values(db, definition, column)
        total = int(db.scalar(select(func.count(ListEntry.id)).where(ListEntry.list_definition_id == definition.id)) or 0)
        plan = convert.plan(source, target_type, target_config, [value for _id, value in stored], **_yes_no(language))
        fitting = failing = 0
        examples: list[dict[str, str]] = []
        failing_examples: list[str] = []
        for _entry_id, value in stored:
            text = plan.source_text(value)
            if not text:
                continue
            try:
                converted = plan.convert(value)
            except field_values.FieldValueError:
                failing += 1
                if len(failing_examples) < 20 and text[:100] not in failing_examples:
                    failing_examples.append(text[:100])
                continue
            fitting += 1
            if len(examples) < 5 and all(example["text"] != text[:100] for example in examples):
                examples.append({"text": text[:100], "result": plan.result_text(converted)[:100]})
        filled = fitting + failing
        return {
            "target": target_type,
            "total": total,
            "filled": filled,
            "convertible": fitting,
            "failing": failing,
            "empty": max(total - filled, 0),
            "examples": examples,
            "failing_examples": failing_examples,
            "options": [option["label"] for option in field_values.options_of(plan.target.config)] if target_type == field_values.CHOICE else [],
            "too_many_options": plan.too_many_options,
            "locked": _column_bound(db, definition, column),
        }

    def _convert_column(
        self, db: Session, definition: ListDefinition, column: ListColumn, target_type: str, target_config: Any, *, mode: str, language: str,
    ):
        """Werte der Spalte in den neuen Typ umrechnen, in Stapeln zu 500, in der laufenden
        Transaktion (Liste gesperrt). ``clear_failing`` leert Unpassendes, ``strict`` bricht dann ab."""
        from app.services.field_values import convert

        # Reihenfolge wie beim Bearbeiten eines Eintrags (erst Eintrag, dann Liste: das Hochzählen der
        # content_version sperrt die Liste): zuerst alle Einträge, dann die Liste. Umgekehrt entstand mit
        # einer gleichzeitigen Zellenänderung ein Deadlock, und eine Änderung zwischen Lesen und
        # Zurückschreiben der Werte ging verloren.
        db.execute(
            select(ListEntry.id).where(ListEntry.list_definition_id == definition.id).order_by(ListEntry.id).with_for_update()
        ).all()
        db.execute(select(ListDefinition.id).where(ListDefinition.id == definition.id).with_for_update())
        stored = self._column_values(db, definition, column)
        plan = convert.plan(list_columns.field_of(column), target_type, target_config, [value for _id, value in stored], **_yes_no(language))
        if plan.too_many_options:
            raise field_values.FieldConfigError("Too many different values for a choice", code="list_convert_too_many_options")
        patches: list[dict[str, Any]] = []
        clears: list[dict[str, Any]] = []
        failing = 0
        for entry_id, value in stored:
            try:
                converted = plan.convert(value)
            except field_values.FieldValueError:
                failing += 1
                converted = {}
            if converted:
                patches.append({"entry_id": entry_id, "patch": {column.key: converted}})
            else:
                clears.append({"entry_id": entry_id})
        if failing and mode == "strict":
            raise field_values.FieldValueError("Some values do not fit the new type", code="list_convert_failing")
        table = ListEntry.__table__
        scope = (table.c.id == bindparam("entry_id")) & (table.c.list_definition_id == definition.id)
        set_statement = update(table).where(scope).values(values_json=table.c.values_json.op("||")(bindparam("patch", type_=JSONB)))
        clear_statement = update(table).where(scope).values(values_json=table.c.values_json.op("-")(literal(column.key, type_=Text)))
        for start in range(0, len(patches), 500):
            db.execute(set_statement, patches[start:start + 500])
        for start in range(0, len(clears), 500):
            db.execute(clear_statement, clears[start:start + 500])
        return _Conversion(target=plan.target, converted=len(patches), cleared=failing)

    def _option_usage(self, db: Session, definition: ListDefinition, column: ListColumn, option_id: str) -> int:
        """Anzahl Einträge, in denen die Option gewählt ist (GIN-Index auf values_json)."""
        return int(db.scalar(
            select(func.count(ListEntry.id))
            .where(ListEntry.list_definition_id == definition.id, ListEntry.values_json.contains({column.key: {"option_id": option_id}}))
        ) or 0)

    def _resolve_removed_options(
        self, db: Session, definition: ListDefinition, column: ListColumn, previous: dict, current: dict,
        moves: dict[str, str | None], *, required: bool, actor: Any = None,
    ) -> None:
        """Wegfallende Optionen (Entscheid F6): unbenutzte fallen still weg; benutzte brauchen einen
        Eintrag in ``moves`` (Ziel-Option = umhängen, null = Werte leeren), sonst 409 mit Anzahl.
        Eine Pflichtspalte lässt nur Umhängen zu. Läuft in derselben Transaktion wie die Spalte."""
        removed = field_values.removed_option_ids(previous, current)
        if set(moves) - removed:
            raise field_values.FieldConfigError("Option moves must name removed options", code="list_option_move_invalid")
        kept = {option["id"] for option in field_values.options_of(current)} - removed
        labels = {option["id"]: option["label"] for option in field_values.options_of(previous)}
        open_usages: list[dict[str, Any]] = []
        planned: list[tuple[str, str | None]] = []
        for option_id in sorted(removed):
            count = self._option_usage(db, definition, column, option_id)
            if not count:
                continue
            if option_id not in moves:
                open_usages.append({"id": option_id, "label": labels.get(option_id, ""), "count": count})
                continue
            target = moves[option_id]
            if target is None and required:
                raise field_values.FieldConfigError("A required column can only move values", code="list_option_move_required")
            if target is not None and target not in kept:
                raise field_values.FieldConfigError("Target option does not exist", code="list_option_move_invalid")
            planned.append((option_id, target))
        if open_usages:
            raise OptionInUseError("Option is still in use", options=open_usages)
        for option_id, target in planned:
            chosen = ListEntry.values_json.contains({column.key: {"option_id": option_id}})
            replacement = (
                ListEntry.values_json - column.key if target is None
                else ListEntry.values_json.op("||")(literal({column.key: {"option_id": target}}, type_=JSONB))
            )
            db.execute(
                update(ListEntry).where(ListEntry.list_definition_id == definition.id, chosen)
                .values(values_json=replacement).execution_options(synchronize_session=False)
            )
        # Lesekreise mit Filter auf eine wegfallende Option: Bindung umhängen oder «Quelle fehlt» (L3)
        circle_source_service.options_changed(db, actor, definition, column, removed=removed, moves=moves, new_config=current)

    def delete_column(self, db: Session, definition: ListDefinition, column: ListColumn) -> ListDefinitionRead:
        if len(definition.columns) <= 1:
            raise ValueError("A list needs at least one column")
        circle_source_service.ensure_column_unbound(db, definition, column)
        list_profile_service.guard_column(definition, column)
        self.repository.delete_column(db, definition, column)
        return self._definition_read(definition, db=db)

    def reorder_columns(self, db: Session, definition: ListDefinition, column_ids: list[str]) -> ListDefinitionRead:
        by_key = {column.key: column for column in definition.columns}
        if set(column_ids) != set(by_key) or len(column_ids) != len(by_key):
            raise ValueError("Column order must name every column once")
        self.repository.reorder_columns(db, definition, [by_key[column_id] for column_id in column_ids])
        return self._definition_read(definition, db=db)

    def delete_definition(self, db: Session, list_definition_id: int) -> bool:
        definition = self.repository.get_definition(db, list_definition_id)
        if definition is None:
            return False
        # Gebundene Liste: nie stilles «kein Kreis» (409; zusätzlich Fremdschlüssel in der Datenbank)
        circle_source_service.ensure_list_unbound(db, definition)
        # Funktions-Liste: nie löschbar (409, 1.17 P3)
        list_profile_service.guard_delete(definition)
        self.repository.delete_definition(db, definition)
        return True

    def list_entries(self, db: Session, *, list_definition_id: int) -> list[ListEntryRead]:
        definition = self.repository.get_definition(db, list_definition_id)
        entries = self.repository.list_entries(db, list_definition_id=list_definition_id)
        self._prime_entry_references(db, definition, entries)
        return [self._entry_read(db, item, definition=definition) for item in entries]

    def entries_by_list(self, db: Session, *, user) -> dict[str, list[ListEntryRead]]:
        """Einträge aller sichtbaren Listen des Mandanten, nach öffentlicher Listen-ID: zwei Abfragen plus
        eine Sammelauflösung je Personen-/Termin-Typ und Liste (statt eines HTTP-Aufrufs je Liste)."""
        definitions = self.repository.list_definitions(db, tenant_id=user.current_tenant_id, max_level=list_classification.max_level(user))
        if not definitions:
            return {}
        by_id = {definition.id: definition for definition in definitions}
        entries = list(
            db.scalars(
                select(ListEntry)
                .where(ListEntry.list_definition_id.in_(by_id))
                .order_by(ListEntry.list_definition_id, ListEntry.sort_index.asc(), ListEntry.id.asc())
            )
        )
        grouped: dict[int, list[ListEntry]] = {definition_id: [] for definition_id in by_id}
        for entry in entries:
            grouped[entry.list_definition_id].append(entry)
        result: dict[str, list[ListEntryRead]] = {}
        for definition_id, items in grouped.items():
            definition = by_id[definition_id]
            self._prime_entry_references(db, definition, items)
            result[str(definition.public_id)] = [self._entry_read(db, item, definition=definition) for item in items]
        return result

    @staticmethod
    def _prime_entry_references(db: Session, definition: ListDefinition | None, entries: list[ListEntry]) -> None:
        """Eine Sammelabfrage je Modell (Liste, Personen, Termine) für alle Einträge, statt dass
        _denormalize_value jede Person/jeden Termin einzeln auflöst (16-20 Abfragen je Liste)."""
        if not entries:
            return
        public_id_service.prime_public_ids(db, ListDefinition, {entry.list_definition_id for entry in entries})
        wanted: dict[type, set[int]] = {Participant: set(), Event: set()}

        def add(model: type, value: Any) -> None:
            # Nur echte interne ids; alles andere löst _denormalize_value wie bisher selbst auf
            if isinstance(value, int) and not isinstance(value, bool):
                wanted[model].add(value)

        columns = list_columns.columns_of(definition)
        for entry in entries:
            for column in columns:
                value_type = column.value_type
                value = list_columns.get_value(entry, column)
                if value_type == "participant":
                    add(Participant, value.get("participant_id"))
                elif value_type == "participants" and isinstance(value.get("participant_ids"), list):
                    for item in value["participant_ids"]:
                        add(Participant, item)
                elif value_type == "event":
                    add(Event, value.get("event_id"))
        for model, ids in wanted.items():
            if ids:
                public_id_service.prime_public_ids(db, model, ids)

    def get_entry(self, db: Session, list_entry_id: int) -> ListEntry | None:
        return self.repository.get_entry(db, list_entry_id)

    def create_entry(self, db: Session, list_definition_id: int, payload: ListEntryCreate, *, actor=None) -> ListEntryRead:
        """``actor``: handelnde Person - bei einer an Kreise gebundenen Liste wird die Wirkung vorher
        geprüft (Selbsteintrag, Massenänderung) und die Kreise danach nachgeführt (1.16, L1)."""
        definition = self.repository.get_definition(db, list_definition_id)
        if definition is None:
            raise ValueError("Liste nicht gefunden")
        values_json = self._normalize_values(db, definition, payload.values, actor=actor)
        circle_source_service.guard_list_change(db, actor, definition, new_values=values_json)
        entity = ListEntry(
            list_definition_id=list_definition_id,
            sort_index=payload.sort_index,
            values_json=values_json,
        )
        created = self.repository.create_entry(db, entity)
        circle_source_service.after_list_change(db, actor, definition, reason="entry_created")
        return self._entry_read(db, created, definition=definition)

    def update_entry(self, db: Session, list_entry_id: int, payload: ListEntryUpdate, *, actor=None) -> ListEntryRead | None:
        entry = self.repository.get_entry_for_update(db, list_entry_id)
        if entry is None:
            return None
        # P6: ein aus hitobito übernommener Eintrag (Rollen → Funktion) ist auch hier gesperrt.
        from app.services import list_profile_service

        list_profile_service.ensure_entry_not_managed(entry)
        definition = self.repository.get_definition(db, entry.list_definition_id)
        if definition is None:
            raise ValueError("Liste nicht gefunden")
        values = payload.model_dump(exclude_unset=True)
        if "values" in values:
            raw = values.pop("values")
            if raw is not None:
                values["values_json"] = self._normalize_values(db, definition, raw, current=entry.values_json, actor=actor)
        if not values:
            return self._entry_read(db, entry, definition=definition)
        if "values_json" in values:
            circle_source_service.guard_list_change(db, actor, definition, entry_id=entry.id, new_values=values["values_json"])
        updated = self.repository.update_entry(db, entry, values)
        if "values_json" in values:
            circle_source_service.after_list_change(db, actor, definition, reason="entry_updated")
        return self._entry_read(db, updated, definition=definition)

    def delete_entry(self, db: Session, list_entry_id: int, *, actor=None) -> bool:
        from app.services import deletion_service

        current = self.repository.get_entry(db, list_entry_id)
        if current is None:
            return False
        from app.services import list_profile_service

        list_profile_service.ensure_entry_not_managed(current)
        definition = self.repository.get_definition(db, current.list_definition_id)
        if definition is not None and circle_source_service.is_list_bound(db, definition.tenant_id, definition.id):
            circle_source_service.guard_list_change(db, actor, definition, entry_id=current.id, delete=True)
        # Einreichungen zu diesem Eintrag samt Dateien löschen (sonst verwaist, PRIV-003).
        # erase_uploads_of committet: wie beim Termin (event_service.delete_event) den Eintrag
        # sperren und erst löschen, wenn unter der Sperre keine Datei mehr dranhängt - sonst fiele
        # eine Einreichung, die genau dazwischen eintrifft, per Kaskade weg und ihre Datei verwaiste.
        for _attempt in range(5):
            deletion_service.erase_uploads_of(db, list_entry_id=list_entry_id)
            entry = db.scalar(select(ListEntry).where(ListEntry.id == list_entry_id).with_for_update().execution_options(populate_existing=True))
            if entry is None:
                return False
            remaining = db.scalar(
                select(SubmissionUploadFile.id)
                .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
                .where(SubmissionUpload.list_entry_id == list_entry_id)
                .limit(1)
            )
            if remaining is None:
                break
        else:
            raise RuntimeError("Einreichungen des Listeneintrags konnten nicht vollständig gelöscht werden")
        if definition is not None:
            # Gruppenliste: Kreise des Eintrags archivieren - in derselben Transaktion wie das Löschen,
            # bevor der Fremdschlüssel den Verweis leert
            circle_source_service.archive_entry_circles(db, actor, entry, definition)
        self.repository.delete_entry(db, entry)
        if definition is not None:
            circle_source_service.after_list_change(db, actor, definition, reason="entry_deleted")
        return True
