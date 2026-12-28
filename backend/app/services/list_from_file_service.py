"""Neue Liste aus Datei (hocX 1.16).

Aus einer CSV- oder Excel-Datei direkt eine neue Liste anlegen: Spalten aus der Kopfzeile, je
Spalte ein Typ-Vorschlag aus den Werten, in der Vorschau änderbar (Name, Typ, übernehmen),
danach Liste anlegen und füllen in einer Transaktion.

Wiederverwendet wird alles vom Listen-Import (1.15): Lesen der Datei (``tabular_import``: 5 MB,
Magic-Bytes, XLSX in der Sandbox, höchstens 2000 Zeilen und 50 Spalten), Auflösung je Zelle,
Vorschau und Übernahme (``ListImportService``) sowie das Anlegen einer Liste
(``ListService.new_definition``/``default_roles``, höchstens 20 Spalten). Hier stehen nur der
Typ-Vorschlag und das Zusammensetzen.

Typ-Vorschlag (nur aus Typen, die Listen kennen):
- Person: jeder Wert der Spalte ist genau einer Person zuzuordnen (nur mit participants.read,
  E-Mail nur mit Kontaktrecht, wie der Import) - sonst nie, auch nicht bei einem einzigen offenen
  Wert. Mehrere Personen in einer Zelle ergeben «Personen».
- Termin: jeder Wert im Format des Listen-Exports («TT.MM.JJJJ – Titel») und eindeutig.
- Seit 1.17 (L5, Entscheid F8), jeweils nur wenn ALLE gefüllten Werte passen:
  Datum (TT.MM.JJJJ, T.M.JJ, ISO, Excel-Datumszellen), Zahl (ohne führende Null; nicht unter
  Spaltenköpfen wie PLZ, Telefon, Nr.), Ja/Nein (Wörter in vier Sprachen, «x»), Auswahl (höchstens
  12 verschiedene Werte je höchstens 40 Zeichen, mindestens 6 gefüllte Zeilen und höchstens halb so
  viele verschiedene Werte wie Zeilen).
- sonst Text.
Reihenfolge: Termin, Datum, Zahl, Ja/Nein, Person(en), Auswahl, Text.
"""
from __future__ import annotations

import uuid
from collections.abc import Callable

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.models import ListColumn, ListDefinition
from app.schemas.list_definition import ListColumnCreate, ListDefinitionCreate
from app.schemas.list_import import (
    ListFromFileColumn,
    ListFromFileColumnRead,
    ListFromFilePreview,
    ListFromFileSpec,
    ListImportOptions,
    ListImportResult,
)
from app.services import field_values, import_matching, import_target, list_columns
from app.services.list_import_service import ImportScope, ListImportService
from app.services.list_service import ListService
from app.services.tabular_import import TabularData, TabularImportError

_import_service = ListImportService()
_list_service = ListService()


def preview_key(index: int) -> str:
    """Spalten-ID einer Dateispalte in der Vorschau (Position in der Kopfzeile). Ohne «:», weil
    der Auswahl-Schlüssel «Zeile:Spalte:Wert» daraus besteht."""
    return f"c{index}"


def _column_values(table: TabularData, index: int) -> list[str]:
    values = []
    for row in table.rows:
        text = import_matching.clean_cell(row[index] if index < len(row) else "")
        if text:
            values.append(text)
    return values


def _all_ok(values: list[str], match: Callable[[str], import_matching.Match]) -> bool:
    return all(match(value).status == "ok" for value in values)


CHOICE_MAX_DISTINCT = 12
CHOICE_MAX_LABEL = 40
CHOICE_MIN_ROWS = 6


def _fits(values: list[str], parse: Callable[[str], object]) -> bool:
    for value in values:
        try:
            parse(value)
        except ValueError:
            return False
    return True


def scalar_type(values: list[str], header: str | None = None) -> str | None:
    """Typ ohne Verweis, wenn alle gefüllten Werte passen: Datum, Zahl, Ja/Nein; sonst None.
    Ohne Datenbank (auch für Tests und die Umwandlungs-Hinweise)."""
    if not values:
        return None
    if all(field_values.looks_like_date(value) for value in values) and _fits(values, field_values.parse_date_text):
        return field_values.DATE
    comma = field_values.uses_comma_decimal(values)
    if not field_values.is_identifier_header(header) and _fits(values, lambda value: field_values.parse_number(value, comma_decimal=comma)):
        return field_values.NUMBER
    if _fits(values, lambda value: import_matching.parse_bool_value(value, field_values.YES_WORDS)):
        return field_values.BOOLEAN
    return None


def looks_like_choice(values: list[str]) -> bool:
    distinct = {value.strip().casefold() for value in values}
    return (
        len(values) >= CHOICE_MIN_ROWS
        and len(distinct) <= CHOICE_MAX_DISTINCT
        and len(distinct) * 2 <= len(values)
        and all(len(value.strip()) <= CHOICE_MAX_LABEL for value in values)
    )


class _Suggester:
    """Typ-Vorschlag je Spalte; Personen und Termine des Mandanten werden erst geladen, wenn eine
    Spalte danach aussieht."""

    def __init__(self, db: Session, scope: ImportScope) -> None:
        self._db = db
        self._scope = scope
        self._people: import_matching.PersonResolver | None = None
        self._events: import_matching.EventResolver | None = None
        # Personen-Werte über alle Spalten der Datei zusammen (wie MAX_TOKENS_PER_FILE beim Import)
        self._tokens = 0

    def people(self) -> import_matching.PersonResolver:
        if self._people is None:
            self._people = import_matching.PersonResolver(self._db, self._scope.tenant_id, by_email=self._scope.by_email)
        return self._people

    def events(self) -> import_matching.EventResolver:
        if self._events is None:
            self._events = import_matching.EventResolver(self._db, self._scope.tenant_id)
        return self._events

    def value_type(self, values: list[str], header: str | None = None) -> str:
        if not values:
            return "text"
        if all(import_matching.is_event_cell(value) for value in values):
            return "event" if _all_ok(values, self.events().match) else "text"
        scalar = scalar_type(values, header)
        if scalar is not None:
            return scalar
        fallback = field_values.CHOICE if looks_like_choice(values) and not field_values.is_identifier_header(header) else "text"
        # Namen enthalten keine Ziffern: Zahlen, Daten, Beträge nie mit Personen abgleichen
        if not self._scope.people_allowed or any(char.isdigit() for value in values for char in value):
            return fallback
        people = self.people()
        if _all_ok(values, people.match):
            return "participant"
        tokens: list[str] = []
        for value in values:
            parts = import_matching.split_tokens(value)
            self._tokens += len(parts)
            if self._tokens > import_matching.MAX_TOKENS_PER_FILE:
                return fallback
            tokens.extend(parts)
        return "participants" if _all_ok(tokens, people.match) else fallback


def suggest_columns(db: Session, table: TabularData, scope: ImportScope) -> list[ListFromFileColumn]:
    """Vorschlag je Spalte der Datei. Übernommen werden Spalten mit Werten, höchstens so viele, wie
    eine Liste haben darf; leere Spalten und der Rest stehen zur Auswahl."""
    suggester = _Suggester(db, scope)
    result: list[ListFromFileColumn] = []
    included = 0
    for index, header in enumerate(table.headers):
        values = _column_values(table, index)
        include = bool(values) and included < list_columns.MAX_COLUMNS
        included += int(include)
        value_type = suggester.value_type(values, header) if include else "text"
        result.append(ListFromFileColumn(source=header, title=header[:200], value_type=value_type, include=include))
    return result


def _checked_columns(table: TabularData, columns: list[ListFromFileColumn]) -> list[tuple[int, ListFromFileColumn]]:
    """Gewählte Spalten mit ihrer Position in der Datei; jede Dateispalte höchstens einmal."""
    position = {header: index for index, header in enumerate(table.headers)}
    seen: set[str] = set()
    result = []
    for column in columns:
        if column.source not in position or column.source in seen:
            raise TabularImportError("list_import_spec_invalid", "Die Spalten passen nicht zur Datei.")
        seen.add(column.source)
        if column.include:
            result.append((position[column.source], column))
    if not result:
        raise TabularImportError("list_import_no_columns", "Mindestens eine Spalte übernehmen.")
    if len(result) > list_columns.MAX_COLUMNS:
        raise TabularImportError("list_import_too_many_columns", "Zu viele Spalten für eine Liste.", max=list_columns.MAX_COLUMNS)
    return result


def _transient(table: TabularData, columns: list[ListFromFileColumn], scope: ImportScope) -> tuple[ListDefinition, dict[str, str]]:
    """Liste nur im Speicher (kommt nie in die Session) mit den gewählten Spalten; Auswahl-Spalten
    ohne Optionen - die Werte der Datei werden in der Vorschau zu neuen Optionen."""
    chosen = _checked_columns(table, columns) if any(column.include for column in columns) else []
    transient = ListDefinition(tenant_id=scope.tenant_id, name="")
    transient.columns = [
        ListColumn(key=preview_key(index), title=column.title, value_type=column.value_type, sort_index=(order + 1) * 10, config_json={})
        for order, (index, column) in enumerate(chosen)
    ]
    return transient, {preview_key(index): column.source for index, column in chosen}


def error_rows(db: Session, table: TabularData, spec: ListFromFileSpec, *, scope: ImportScope, strings: dict[str, str]) -> list[list[str]]:
    """Fehlerzeilen wie beim Import (Download), für die Spalten und Typen aus ``spec``. Schreibt nichts."""
    transient, mapping = _transient(table, spec.columns, scope)
    options = ListImportOptions(choices=spec.choices, create_missing_people=spec.create_missing_people)
    return _import_service.error_rows(db, transient, table, scope=scope, column_map=mapping, options=options, strings=strings)


def preview(db: Session, table: TabularData, spec: ListFromFileSpec, *, scope: ImportScope, classification: int = 1) -> ListFromFilePreview:
    """Vorschau wie beim Import in eine bestehende Liste, mit einer Liste nur im Speicher: schreibt
    nichts (die Liste kommt nie in die Session)."""
    columns = spec.columns or suggest_columns(db, table, scope)
    by_source = {column.source: column for column in columns}
    # Fehlende Dateispalten (Vorschlag unvollständig gesendet) erscheinen als «nicht übernehmen»
    columns = [
        by_source.get(header) or ListFromFileColumn(source=header, title=header[:200], include=False)
        for header in table.headers
    ]
    transient, mapping = _transient(table, columns, scope)
    result = _import_service.preview(db, transient, table, scope=scope, column_map=mapping, options=ListImportOptions())
    return ListFromFilePreview(
        columns=[ListFromFileColumnRead(**column.model_dump(), key=preview_key(index)) for index, column in enumerate(columns)],
        max_columns=list_columns.MAX_COLUMNS,
        preview=result,
        target_suggestion=import_target.suggest(table.headers),
        classification=classification,
    )


def create(
    db: Session, table: TabularData, spec: ListFromFileSpec, *, scope: ImportScope, classification: int = 1,
    batch_factory: Callable[[ListDefinition], object] | None = None,
) -> tuple[ListDefinition, ListImportResult]:
    """Liste anlegen und füllen in einer Transaktion: bis zum Commit am Ende von ``run_import``
    wird nur geflusht - scheitert der Import, verwirft die Route alles (keine halbe Liste).
    ``classification`` (1.20, O9): Stufe der neuen Liste (mindestens die der Quelldatei); ``batch_factory`` legt
    den Import-Stapel für die neue Liste an (Rückgängig, Verweis auf die Quelldatei)."""
    chosen = _checked_columns(table, spec.columns)
    try:
        payload = ListDefinitionCreate(
            name=spec.name or "",
            columns=[ListColumnCreate(title=column.title, value_type=column.value_type) for _index, column in chosen],
        )
    except ValidationError as exc:
        raise TabularImportError("list_import_name_missing", "Die Liste braucht einen Namen.") from exc
    definition = ListService.new_definition(payload, tenant_id=scope.tenant_id)
    definition.classification = classification
    db.add(definition)
    db.flush()
    for attribute, value in ListService.default_roles(definition).items():
        setattr(definition, attribute, value)
    ordered = list_columns.columns_of(definition)
    real_key = {preview_key(index): column.key for (index, _spec), column in zip(chosen, ordered, strict=True)}
    mapping = {column.key: spec_column.source for (_index, spec_column), column in zip(chosen, ordered, strict=True)}
    choices: dict[str, uuid.UUID] = {}
    for key, public_id in spec.choices.items():
        parts = key.split(":")
        if len(parts) == 3 and parts[1] in real_key:
            choices[f"{parts[0]}:{real_key[parts[1]]}:{parts[2]}"] = public_id
    options = ListImportOptions(choices=choices, create_missing_people=spec.create_missing_people)
    batch = batch_factory(definition) if batch_factory is not None else None
    result = _import_service.run_import(db, definition, table, scope=scope, column_map=mapping, options=options, batch=batch)
    return definition, result
