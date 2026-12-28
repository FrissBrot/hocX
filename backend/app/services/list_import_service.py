"""Listen-Import aus CSV/Excel (hocX 1.15).

Ablauf wie bei Mitgliedern und Terminen: Datei lesen (``tabular_import``: Magic-Bytes, Grösse,
XLSX in der Sandbox), Spalten der Datei den Spalten der Liste zuordnen (automatisch über den
Spaltentitel, sonst über Synonyme des Spaltentyps, manuell änderbar), Vorschau je Zeile, dann
übernehmen. Das Format ist das des Listen-Exports (Document Studio, CSV/Excel ohne Passwort):
Spaltenköpfe = Spaltentitel, Personen als Namen mit «, » bzw. «; » getrennt, Termine als
«TT.MM.JJJJ – Titel».

Auflösung je Spaltentyp:
- Text: unverändert (ohne Formelschutz des Exports; Excel-Datumszellen als TT.MM.JJJJ).
- Person/Personen: ``import_matching.PersonResolver`` (Name, «Nachname Vorname», Spitzname,
  E-Mail mit Kontaktrecht, Vorname allein); mehrdeutig/nicht gefunden → Auswahl in der Vorschau,
  optional «als Person ohne Login anlegen» (nur mit participants.manage). Personen ordnet nur zu,
  wer Personen sehen darf (participants.read), wie beim Termin-Import.
- Termin: ``import_matching.EventResolver`` (Datum + Titel, nur Datum, nur Titel).

Modus: anhängen; optional bestehende Einträge über eine Schlüsselspalte aktualisieren (Text,
Person oder Termin). Beim Aktualisieren ändern nur gefüllte Zellen den Eintrag; leere Zellen lassen
den bisherigen Wert stehen (kein Datenverlust durch fehlende Spalten oder Zeilen).

Fehlerzeilen (1.17, L5, Entscheid F8): eine Zelle, die nicht zum Typ passt, bleibt leer und wird
gemeldet («invalid» mit Grund); fehlt einer neuen Zeile ein Pflichtwert, wird sie ausgelassen; der
Rest wird importiert. ``error_rows`` liefert diese Zeilen für den Download (CSV/XLSX mit Grund).
Auswahl: unbekannte Werte werden neue Optionen (bis zur Grenze), ausser ``create_missing_options``
ist aus.

Alles in einer Transaktion: entweder die ganze Datei oder nichts.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Event, ListDefinition, ListEntry, Participant
from app.repositories.list_repository import ListRepository
from app.services.content_access import INTERNAL as INTERNAL_LEVEL, effective_level_expr
from app.schemas.list_import import (
    ListImportCandidate,
    ListImportCell,
    ListImportFormat,
    ListImportFormatColumn,
    ListImportOptions,
    ListImportPreview,
    ListImportResult,
    ListImportRow,
    ListImportToken,
)
from app.schemas.participant import ParticipantCreate
from app.services import field_values, import_matching, list_columns, list_profile_service, public_id_service, role_service, tabular_import
from app.services.tabular_import import TabularData, TabularImportError
from app.services.tenant_locale import default_language_for

KEY_TYPES = ("text", "participant", "event")
MAX_CREATED_PEOPLE = 500

# Synonyme je Spaltentyp (de/en/fr/it), wenn kein Spaltentitel passt - nur für eine Liste mit genau
# einer Spalte dieses Typs (sonst wäre unklar, welche gemeint ist).
TYPE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "participant": (
        "Person", "Name", "Mitglied", "Teilnehmer", "Teilnehmende", "Verantwortlich", "Verantwortliche",
        "Member", "Participant", "Responsible", "Personne", "Membre", "Responsable", "Persona", "Membro", "Partecipante", "Responsabile",
    ),
    "participants": (
        "Personen", "Mitglieder", "Teilnehmer", "Teilnehmende", "Verantwortliche", "People", "Members", "Participants",
        "Personnes", "Membres", "Persone", "Membri", "Partecipanti",
    ),
    "event": ("Termin", "Anlass", "Datum", "Event", "Date", "Événement", "Evento", "Data", "Appuntamento"),
}


@dataclass
class ImportScope:
    tenant_id: int
    people_allowed: bool  # participants.read
    by_email: bool  # participants.contacts
    can_create_people: bool  # participants.manage


@dataclass
class _Token:
    text: str
    status: str
    id: int | None = None
    label: str | None = None
    candidates: tuple = ()
    # Grund bei «invalid» (notNumber, notDate, notBoolean, unknownOption, optionLimit, tooLong)
    reason: str | None = None


@dataclass
class _Cell:
    column: object
    text: str
    tokens: list[_Token] = field(default_factory=list)
    # Typen ohne Verweis (Text, Zahl, Datum, Auswahl, Ja/Nein): geprüfter Wert aus field_values
    stored: dict | None = None
    # Auswahl: Text einer Option, die der Import neu anlegt
    new_option: str | None = None


@dataclass
class _Row:
    index: int
    row_number: int
    cells: list[_Cell]
    target: ListEntry | None = None
    raw: list[str] = field(default_factory=list)


_INVALID_REASONS = {"number": "notNumber", "date": "notDate", "boolean": "notBoolean", "choice": "unknownOption"}


def _required_columns(definition: ListDefinition) -> list:
    return [
        column for column in list_columns.columns_of(definition)
        if column.is_required and column.value_type in field_values.REQUIRABLE_TYPES
    ]


def _cell_resolved(cell: "_Cell") -> bool:
    if cell.column.value_type in field_values.SCALAR_TYPES:
        return bool(cell.stored) or cell.new_option is not None
    return any(token.status == "ok" and token.id is not None for token in cell.tokens)


def missing_required(definition: ListDefinition, row: "_Row") -> list[str]:
    """Pflichtspalten ohne gültigen Wert in dieser Zeile (Keys). Nur für neue Einträge relevant."""
    cells = {cell.column.key: cell for cell in row.cells}
    return [column.key for column in _required_columns(definition) if column.key not in cells or not _cell_resolved(cells[column.key])]


def _column_map(definition: ListDefinition, headers: list[str], column_map: dict[str, str] | None) -> dict[str, str]:
    """Spalten-Key → Spaltenkopf der Datei."""
    columns = list_columns.columns_of(definition)
    if column_map is not None:
        known = set(headers)
        return {column.key: column_map[column.key] for column in columns if column_map.get(column.key) in known}
    by_normalized: dict[str, str] = {}
    for header in headers:
        by_normalized.setdefault(tabular_import.normalize_header(header), header)
    result: dict[str, str] = {}
    used: set[str] = set()
    # 1. Spaltentitel (Export → Import ohne Umbenennen)
    for column in columns:
        header = by_normalized.get(tabular_import.normalize_header(column.title))
        if header and header not in used:
            result[column.key] = header
            used.add(header)
    # 2. Synonyme des Typs, wenn die Liste nur eine Spalte dieses Typs hat
    type_counts: dict[str, int] = {}
    for column in columns:
        type_counts[column.value_type] = type_counts.get(column.value_type, 0) + 1
    for column in columns:
        if column.key in result or type_counts[column.value_type] != 1:
            continue
        for name in TYPE_SYNONYMS.get(column.value_type, ()):
            header = by_normalized.get(tabular_import.normalize_header(name))
            if header and header not in used:
                result[column.key] = header
                used.add(header)
                break
    return result


class ListImportService:
    @staticmethod
    def placeholders(strings: dict[str, str], definition: ListDefinition) -> list[str]:
        """Neutrale Platzhalter je Spalte (Sprache der Person, documentPdf listImport.placeholder)."""
        return [strings.get(f"listImport.placeholder.{column.value_type}", "") for column in list_columns.columns_of(definition)]

    def format_info(self, db: Session, definition: ListDefinition, *, scope: ImportScope, strings: dict[str, str]) -> ListImportFormat:
        """Spalten der Liste und zwei Beispielzeilen im Format von Export und Import: Werte aus
        bestehenden Einträgen (Personennamen nur mit participants.read), sonst Platzhalter. Nur für
        die Anzeige im Dialog - die Beispieldatei enthält nur Platzhalter (unverschlüsselt)."""
        columns = list_columns.columns_of(definition)
        entries = list(db.scalars(
            select(ListEntry).where(ListEntry.list_definition_id == definition.id)
            .order_by(ListEntry.sort_index.asc(), ListEntry.id.asc()).limit(200)
        ))
        wanted_people: set[int] = set()
        wanted_events: set[int] = set()
        for entry in entries:
            for column in columns:
                value = list_columns.get_value(entry, column)
                wanted_people.update(list_columns.participant_ids_of(value, column.value_type))
                event_id = list_columns.event_id_of(value) if column.value_type == "event" else None
                if event_id is not None:
                    wanted_events.add(event_id)
        names: dict[int, str] = {}
        if wanted_people and scope.people_allowed:
            names = dict(db.execute(
                select(Participant.id, Participant.display_name)
                .where(Participant.tenant_id == scope.tenant_id, Participant.id.in_(wanted_people))
            ).all())
        event_labels: dict[int, str] = {}
        if wanted_events:
            event_labels = {
                row.id: import_matching.event_label(row.event_date, row.event_end_date, row.title)
                for row in db.execute(
                    select(Event.id, Event.title, Event.event_date, Event.event_end_date)
                    # K6: Beispielzeilen nennen nur Termine bis «intern» (wie EventResolver beim Import)
                    .where(Event.tenant_id == scope.tenant_id, Event.id.in_(wanted_events), effective_level_expr(Event) <= INTERNAL_LEVEL)
                )
            }
        placeholders = self.placeholders(strings, definition)
        rows: list[list[str]] = [[], []]
        for position, column in enumerate(columns):
            examples: list[str] = []
            for entry in entries:
                value = list_columns.get_value(entry, column)
                if column.value_type in field_values.SCALAR_TYPES:
                    # Wie der Export: Zahl/Datum/Auswahl als Text, Ja als «x» (liest der Import wieder)
                    text = list_columns.text_of(value, column, yes="x")
                elif column.value_type == "event":
                    text = event_labels.get(list_columns.event_id_of(value) or 0, "")
                else:
                    text = import_matching.PEOPLE_SEPARATOR.join(
                        names[pid] for pid in list_columns.participant_ids_of(value, column.value_type) if pid in names
                    )
                if text and text not in examples:
                    examples.append(text[:200])
                if len(examples) == 2:
                    break
            for row_index in range(2):
                rows[row_index].append(examples[row_index] if row_index < len(examples) else placeholders[position])
        return ListImportFormat(
            columns=[ListImportFormatColumn(field=column.key, header=column.title, format=column.value_type) for column in columns],
            rows=rows,
        )

    def _analyze(
        self, db: Session, definition: ListDefinition, table: TabularData, mapping: dict[str, str], scope: ImportScope,
        *, choices: dict[str, int] | None = None, create_missing_options: bool = True,
    ) -> tuple[list[_Row], int, "import_matching.PersonResolver | None", "import_matching.EventResolver | None"]:
        columns = [column for column in list_columns.columns_of(definition) if column.key in mapping]
        index_of = {header: position for position, header in enumerate(table.headers)}
        needs_people = scope.people_allowed and any(c.value_type in list_columns.PARTICIPANT_TYPES for c in columns)
        people = import_matching.PersonResolver(db, scope.tenant_id, by_email=scope.by_email) if needs_people else None
        events = import_matching.EventResolver(db, scope.tenant_id) if any(c.value_type == "event" for c in columns) else None
        choices = choices or {}
        rows: list[_Row] = []
        skipped_empty = 0
        token_total = 0
        # Zahl: spaltenweise, ob ein Punkt Tausendertrenner ist (Komma als Dezimalzeichen)
        comma_decimal = {
            column.key: field_values.uses_comma_decimal(
                import_matching.clean_cell(raw[index_of[mapping[column.key]]] if index_of[mapping[column.key]] < len(raw) else "")
                for raw in table.rows
            )
            for column in columns if column.value_type == field_values.NUMBER
        }
        # Auswahl: neue Optionen aus der Datei (Text je casefold), bis zur Grenze der Spalte
        new_options: dict[str, dict[str, str]] = {
            column.key: {} for column in columns if column.value_type == field_values.CHOICE and create_missing_options
        }
        for row_index, raw in enumerate(table.rows):
            cells: list[_Cell] = []
            for column in columns:
                position = index_of[mapping[column.key]]
                text = import_matching.clean_cell(raw[position] if position < len(raw) else "")
                if not text:
                    continue
                if column.value_type in field_values.SCALAR_TYPES:
                    cells.append(self._scalar_cell(
                        column, import_matching.excel_text(text) if table.format == "xlsx" and column.value_type == "text" else text,
                        comma_decimal=comma_decimal.get(column.key, False), new_options=new_options.get(column.key),
                    ))
                    continue
                parts = import_matching.split_tokens(text) if column.value_type == "participants" else [text]
                token_total += len(parts)
                if token_total > import_matching.MAX_TOKENS_PER_FILE:
                    raise TabularImportError(
                        "list_import_too_many_values", "Zu viele Personen- oder Termin-Werte in einer Datei.",
                        max=import_matching.MAX_TOKENS_PER_FILE,
                    )
                tokens = []
                for token_index, part in enumerate(parts):
                    chosen = choices.get(f"{row_index}:{column.key}:{token_index}")
                    tokens.append(self._token(column.value_type, part, chosen, people, events, scope))
                cells.append(_Cell(column, text, tokens))
            if not cells:
                skipped_empty += 1
                continue
            rows.append(_Row(row_index, table.row_number(row_index), cells, raw=[str(value or "") for value in raw]))
        return rows, skipped_empty, people, events

    @staticmethod
    def _scalar_cell(column, text: str, *, comma_decimal: bool = False, new_options: dict[str, str] | None = None) -> _Cell:
        """Zelle eines Typs ohne Verweis über das Feldwerte-Modul; passt der Text nicht (oder ist
        ein Text zu lang), bleibt die Zelle leer, zählt als offen und wird mit Grund gemeldet
        («invalid»). Auswahl mit unbekanntem Text: neue Option (``new_options`` der Spalte), solange
        die Grenze der Spalte es zulässt."""
        field = list_columns.field_of(column)
        try:
            stored = field_values.parse_text(field, text, comma_decimal=comma_decimal)
        except field_values.FieldValueError as exc:
            reason = "tooLong" if exc.code == "field_value_too_long" else _INVALID_REASONS.get(column.value_type, "invalid")
            if column.value_type == field_values.CHOICE and exc.code == "field_option_unknown" and new_options is not None:
                label = text.strip()
                folded = label.casefold()
                fits = 0 < len(label) <= field_values.MAX_OPTION_LABEL and not field_values.core._has_control(label)
                if fits and (folded in new_options or len(field.options()) + len(new_options) < field_values.MAX_OPTIONS):
                    new_options.setdefault(folded, label)
                    return _Cell(column, text, [_Token(text, "newOption", None, new_options[folded])], stored={}, new_option=new_options[folded])
                reason = "optionLimit" if fits else "tooLong"
            return _Cell(column, text[:200], [_Token(text[:200], "invalid", reason=reason)], stored={})
        tokens = [] if column.value_type == "text" else [_Token(text, "ok", None, field_values.display_text(field, stored, yes="✓"))]
        return _Cell(column, text, tokens, stored=stored)

    @staticmethod
    def _token(value_type, text, chosen, people, events, scope) -> _Token:
        if value_type in list_columns.PARTICIPANT_TYPES:
            if people is None:
                return _Token(text, "notAllowed")
            if chosen is not None and people.knows(chosen):
                return _Token(text, "ok", chosen, people.label(chosen))
            match = people.match(text)
        else:
            if chosen is not None and events.knows(chosen):
                return _Token(text, "ok", chosen, events.label(chosen))
            match = events.match(text)
        return _Token(text, match.status, match.id, match.label, match.candidates)

    # ── Schlüssel (Modus «aktualisieren») ─────────────────────────────────────────────────────

    @staticmethod
    def _key_column(definition: ListDefinition, key: str | None, mapping: dict[str, str]):
        if not key:
            return None
        column = next((c for c in definition.columns if c.key == key), None)
        if column is None or column.value_type not in KEY_TYPES:
            raise TabularImportError("list_import_key_invalid", "Diese Spalte kann nicht als Schlüssel dienen.")
        if key not in mapping:
            raise TabularImportError("list_import_key_unmapped", "Die Schlüsselspalte ist keiner Spalte der Datei zugeordnet.")
        return column

    @staticmethod
    def _stored_key(value_type: str, value: dict) -> object:
        if value_type == "text":
            return import_matching.match_key(value.get("text_value")) or None
        if value_type == "participant":
            return value.get("participant_id")
        return value.get("event_id")

    def _row_key(self, row: _Row, key_column) -> object:
        cell = next((cell for cell in row.cells if cell.column.key == key_column.key), None)
        if cell is None:
            return None
        if key_column.value_type == "text":
            return import_matching.match_key(cell.text) or None
        token = cell.tokens[0] if cell.tokens else None
        return token.id if token is not None and token.status == "ok" else None

    def _assign_targets(self, db: Session, definition: ListDefinition, rows: list[_Row], key_column) -> None:
        if key_column is None:
            return
        existing: dict[object, list[ListEntry]] = {}
        for entry in db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id)):
            # Fremdverwaltete Einträge (hitobito, P6) sind in hocX gesperrt: nie als Ziel einer Aktualisierung
            if list_profile_service.entry_is_managed(entry):
                continue
            stored = self._stored_key(key_column.value_type, list_columns.get_value(entry, key_column))
            if stored is not None:
                existing.setdefault(stored, []).append(entry)
        for row in rows:
            key = self._row_key(row, key_column)
            matches = existing.get(key, []) if key is not None else []
            # Mehrere Einträge mit demselben Schlüssel: nicht raten, sondern neu anhängen
            row.target = matches[0] if len(matches) == 1 else None

    # ── Vorschau ──────────────────────────────────────────────────────────────────────────────

    def preview(
        self, db: Session, definition: ListDefinition, table: TabularData, *, scope: ImportScope,
        column_map: dict[str, str] | None, options: ListImportOptions,
    ) -> ListImportPreview:
        mapping = _column_map(definition, table.headers, column_map)
        key_column = self._key_column(definition, options.key_column, mapping)
        rows, skipped_empty, _people, _events = self._analyze(
            db, definition, table, mapping, scope, create_missing_options=options.create_missing_options,
        )
        self._assign_targets(db, definition, rows, key_column)
        participant_ids = {t.id for row in rows for cell in row.cells if cell.column.value_type != "event" for t in self._ids(cell)}
        participant_ids |= {c.id for row in rows for cell in row.cells if cell.column.value_type != "event" for t in cell.tokens for c in t.candidates}
        event_ids = {t.id for row in rows for cell in row.cells if cell.column.value_type == "event" for t in self._ids(cell)}
        event_ids |= {c.id for row in rows for cell in row.cells if cell.column.value_type == "event" for t in cell.tokens for c in t.candidates}
        participant_public = public_id_service.resolve_public_ids(db, Participant, sorted(participant_ids)) if participant_ids else {}
        event_public = public_id_service.resolve_public_ids(db, Event, sorted(event_ids)) if event_ids else {}

        def public(cell: _Cell, internal: int | None):
            if internal is None:
                return None
            return (event_public if cell.column.value_type == "event" else participant_public).get(internal)

        out_rows: list[ListImportRow] = []
        open_total = 0
        for row in rows:
            cells = []
            open_count = 0
            for cell in row.cells:
                tokens = []
                for token in cell.tokens:
                    if token.status not in ("ok", "newOption"):
                        open_count += 1
                    tokens.append(ListImportToken(
                        text=token.text, status=token.status, id=public(cell, token.id), label=token.label, reason=token.reason,
                        candidates=[
                            ListImportCandidate(id=public(cell, candidate.id), label=candidate.label, inactive=candidate.inactive)
                            for candidate in token.candidates if public(cell, candidate.id) is not None
                        ],
                    ))
                cells.append(ListImportCell(column_id=cell.column.key, text=cell.text, tokens=tokens))
            open_total += open_count
            out_rows.append(ListImportRow(
                index=row.index, row_number=row.row_number, action="update" if row.target is not None else "create",
                cells=cells, open_count=open_count,
                missing_required=missing_required(definition, row) if row.target is None else [],
            ))
        return ListImportPreview(
            detected_columns=table.headers,
            resolved_map=mapping,
            rows=out_rows,
            create_count=sum(1 for row in out_rows if row.action == "create"),
            update_count=sum(1 for row in out_rows if row.action == "update"),
            open_count=open_total,
            invalid_count=sum(1 for row in rows for cell in row.cells for token in cell.tokens if token.status == "invalid"),
            skip_count=sum(1 for row in out_rows if row.missing_required),
            skipped_empty=skipped_empty,
            people_allowed=scope.people_allowed,
            can_create_people=scope.can_create_people,
        )

    @staticmethod
    def _ids(cell: _Cell):
        return [token for token in cell.tokens if token.id is not None]

    # ── Import ────────────────────────────────────────────────────────────────────────────────

    def _resolve_choices(self, db: Session, scope: ImportScope, choices: dict, definition: ListDefinition) -> dict[str, int]:
        """Öffentliche IDs der Auswahl → interne IDs, nur Personen/Termine des Mandanten. Unbekannte
        oder fremde IDs fallen still weg (Zelle bleibt offen) - kein Existenz-Orakel."""
        if not choices:
            return {}
        types = {column.key: column.value_type for column in definition.columns}
        by_model: dict[type, list[tuple[str, object]]] = {Participant: [], Event: []}
        for key, public in choices.items():
            parts = key.split(":")
            if len(parts) != 3 or not parts[0].isdigit() or not parts[2].isdigit() or parts[1] not in types:
                continue
            value_type = types[parts[1]]
            if value_type in list_columns.PARTICIPANT_TYPES:
                if scope.people_allowed:
                    by_model[Participant].append((key, public))
            elif value_type == "event":
                by_model[Event].append((key, public))
        result: dict[str, int] = {}
        for model, items in by_model.items():
            if not items:
                continue
            mapping = public_id_service.resolve_internal_ids(db, model, list({public for _key, public in items}), tenant_id=scope.tenant_id)
            for key, public in items:
                if public in mapping:
                    result[key] = mapping[public]
        return result

    def _create_people(self, db: Session, scope: ImportScope, rows: list[_Row], people) -> int:
        """Nicht gefundene Namen als Personen ohne Login anlegen (nicht für E-Mail-Adressen und nicht
        für mehrdeutige Namen); derselbe Name in mehreren Zeilen ergibt eine Person."""
        created: dict[str, int] = {}
        language = None
        for row in rows:
            for cell in row.cells:
                if cell.column.value_type not in list_columns.PARTICIPANT_TYPES:
                    continue
                for token in cell.tokens:
                    if token.status != "notFound" or "@" in token.text:
                        continue
                    key = import_matching.match_key(token.text)
                    if not key:
                        continue
                    if key not in created:
                        if len(created) >= MAX_CREATED_PEOPLE:
                            raise TabularImportError(
                                "list_import_too_many_people", "Zu viele neue Personen in einer Datei.", max=MAX_CREATED_PEOPLE
                            )
                        language = language or default_language_for(db, scope.tenant_id)
                        created[key] = self._new_person(db, scope.tenant_id, token.text, language)
                        people.add(created[key], token.text)
                    token.status, token.id, token.label = "ok", created[key], token.text
        return len(created)

    @staticmethod
    def _new_person(db: Session, tenant_id: int, name: str, language: str) -> int:
        # Gleiche Prüfung wie das Formular (Anzeigename); Vor-/Nachname aus «Vorname Nachname»
        payload = ParticipantCreate(display_name=name[:200])
        parts = payload.display_name.split()
        participant = Participant(
            tenant_id=tenant_id, login_enabled=False, preferred_language=language, display_name=payload.display_name,
            first_name=parts[0] if len(parts) > 1 else None, last_name=" ".join(parts[1:]) if len(parts) > 1 else None,
            is_active=True,
        )
        db.add(participant)
        db.flush()
        # Wie participant_service.create_participant: Standardrolle «Mitglied»
        role_service.assign_default_role(db, participant)
        return participant.id

    @staticmethod
    def _stored_value(cell: _Cell) -> dict:
        value_type = cell.column.value_type
        if cell.stored is not None:
            return dict(cell.stored)
        ids = list(dict.fromkeys(token.id for token in cell.tokens if token.status == "ok" and token.id is not None))
        if not ids:
            return {}
        if value_type == "participant":
            return {"participant_id": ids[0]}
        if value_type == "participants":
            return {"participant_ids": ids}
        return {"event_id": ids[0]}

    def run_import(
        self, db: Session, definition: ListDefinition, table: TabularData, *, scope: ImportScope,
        column_map: dict[str, str] | None, options: ListImportOptions,
    ) -> ListImportResult:
        if options.create_missing_people and not scope.can_create_people:
            raise TabularImportError("list_import_create_forbidden", "Personen anlegen ist nicht erlaubt.")
        # Erst die Einträge, dann die Liste sperren (wie beim Speichern eines Eintrags: Eintrag, dann
        # content_version der Liste) - umgekehrt Deadlock mit einer gleichzeitigen Zellenänderung, und
        # deren Wert würde mit dem alten Stand überschrieben. Danach kein Löschen/Spaltenändern mehr.
        db.execute(
            select(ListEntry.id).where(ListEntry.list_definition_id == definition.id).order_by(ListEntry.id).with_for_update()
        ).all()
        db.execute(select(ListDefinition.id).where(ListDefinition.id == definition.id).with_for_update())
        mapping = _column_map(definition, table.headers, column_map)
        if not mapping:
            raise TabularImportError("list_import_nothing_mapped", "Keine Spalte der Datei ist einer Spalte der Liste zugeordnet.")
        key_column = self._key_column(definition, options.key_column, mapping)
        choices = self._resolve_choices(db, scope, options.choices, definition)
        rows, _skipped, people, _events = self._analyze(
            db, definition, table, mapping, scope, choices=choices, create_missing_options=options.create_missing_options,
        )
        people_created = self._create_people(db, scope, rows, people) if options.create_missing_people and people is not None else 0
        self._assign_targets(db, definition, rows, key_column)
        options_created = self._add_new_options(definition, rows)
        next_sort = (db.scalar(select(func.max(ListEntry.sort_index)).where(ListEntry.list_definition_id == definition.id)) or 0) + 10
        created = updated = open_count = skipped = invalid = 0
        for row in rows:
            values: dict[str, dict] = {}
            for cell in row.cells:
                open_count += sum(1 for token in cell.tokens if token.status not in ("ok", "newOption"))
                invalid += sum(1 for token in cell.tokens if token.status == "invalid")
                stored = self._stored_value(cell)
                if stored:
                    values[cell.column.key] = stored
            if row.target is None and missing_required(definition, row):
                # Pflichtwert fehlt: Zeile auslassen, der Rest wird importiert (Entscheid F8)
                skipped += 1
                continue
            if row.target is not None:
                if values:
                    row.target.values_json = {**dict(row.target.values_json or {}), **values}
                    updated += 1
                continue
            if not values:
                continue
            db.add(ListEntry(list_definition_id=definition.id, sort_index=min(next_sort, 2_000_000_000), values_json=values))
            next_sort += 10
            created += 1
        db.flush()
        if created or updated:
            # Verknüpfte Protokollblöcke sehen die Änderung (wie jede Einzeländerung)
            ListRepository()._bump_content_version(db, definition.id)
        db.commit()
        return ListImportResult(
            created=created, updated=updated, people_created=people_created, open_count=open_count, skipped=skipped, invalid=invalid,
            options_created=options_created,
        )

    @staticmethod
    def _add_new_options(definition: ListDefinition, rows: list[_Row]) -> int:
        """Neue Optionen aus der Datei an die Auswahl-Spalten anhängen (IDs vom Server) und die
        Zellen darauf zeigen lassen. Läuft in der Import-Transaktion."""
        wanted: dict[str, dict[str, str]] = {}
        columns = {}
        for row in rows:
            for cell in row.cells:
                if cell.new_option is not None:
                    columns[cell.column.key] = cell.column
                    wanted.setdefault(cell.column.key, {}).setdefault(cell.new_option.casefold(), cell.new_option)
        ids: dict[str, dict[str, str]] = {}
        for key, labels in wanted.items():
            column = columns[key]
            previous = dict(column.config_json or {})
            existing = field_values.options_of(previous)
            config = field_values.normalize_config(
                field_values.CHOICE, {"options": existing + [{"label": label} for label in labels.values()]}, previous=previous, strict=False,
            )
            column.config_json = config
            ids[key] = {option["label"].casefold(): option["id"] for option in field_values.options_of(config)}
        for row in rows:
            for cell in row.cells:
                if cell.new_option is not None:
                    option_id = ids.get(cell.column.key, {}).get(cell.new_option.casefold())
                    cell.stored = {"option_id": option_id} if option_id else {}
        return sum(len(labels) for labels in wanted.values())

    # ── Fehlerzeilen zum Herunterladen (1.17, L5) ──────────────────────────────────────────────

    def error_rows(
        self, db: Session, definition: ListDefinition, table: TabularData, *, scope: ImportScope,
        column_map: dict[str, str] | None, options: ListImportOptions, strings: dict[str, str],
    ) -> list[list[str]]:
        """Zeilen der Datei, die nicht vollständig importiert würden: Zeilennummer, alle Zellen der
        Datei unverändert und der Grund (Sprache der Person). Schreibt nichts; die gewählten
        Personen/Termine der Vorschau zählen als gelöst. Formelschutz macht der Aufrufer
        (``documents.exports.to_csv``/``to_xlsx``)."""
        mapping = _column_map(definition, table.headers, column_map)
        key_column = self._key_column(definition, options.key_column, mapping)
        choices = self._resolve_choices(db, scope, options.choices, definition)
        rows, _skipped, _people, _events = self._analyze(
            db, definition, table, mapping, scope, choices=choices, create_missing_options=options.create_missing_options,
        )
        self._assign_targets(db, definition, rows, key_column)
        creates_people = options.create_missing_people and scope.can_create_people
        titles = {column.key: column.title for column in list_columns.columns_of(definition)}

        def text(key: str, **values: object) -> str:
            template = strings.get(f"listImport.errors.{key}", key)
            for name, value in values.items():
                template = template.replace("{" + name + "}", str(value))
            return template

        result: list[list[str]] = [[strings.get("listImport.errors.row", "Row"), *table.headers, strings.get("listImport.errors.reason", "Reason")]]
        for row in rows:
            reasons: list[str] = []
            for cell in row.cells:
                for token in cell.tokens:
                    if token.status in ("ok", "newOption"):
                        continue
                    if creates_people and token.status == "notFound" and cell.column.value_type in list_columns.PARTICIPANT_TYPES and "@" not in token.text:
                        token.status, token.id = "ok", -1  # würde angelegt
                        continue
                    reasons.append(text(token.reason or token.status, column=titles.get(cell.column.key, ""), value=token.text[:100]))
            missing = missing_required(definition, row) if row.target is None else []
            if missing:
                reasons.insert(0, text("requiredMissing", columns=", ".join(titles.get(key, "") for key in missing)))
            if reasons:
                width = len(table.headers)
                result.append([str(row.row_number), *(row.raw + [""] * width)[:width], "; ".join(reasons)])
        return result
