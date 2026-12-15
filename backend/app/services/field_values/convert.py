"""Spalten umwandeln (hocX 1.17, L4; Entscheide F7, F9) - ohne Datenbank.

Wege: Text → Zahl, Datum, Auswahl, Ja/Nein und jeder dieser Typen → Text. Personen/Termin haben
keine Umwandlung (ein Typwechsel leert dort wie bisher). Dieselben Parser wie der Import.

- Zahl: ``parse.parse_number``; spaltenweise entschieden, ob ein Punkt Tausendertrenner ist
  (``uses_comma_decimal``); führende Null (Postleitzahl, Telefon, Mitgliedernummer) passt nie.
- Datum: nur geschriebene Daten (TT.MM.JJJJ, T.M.JJ, ISO), keine Excel-Seriennummern.
- Ja/Nein: Wortlisten in vier Sprachen; «Nein» passt und wird zu leer (leer = Nein, F10).
- Auswahl: die verschiedenen Werte (Gross/Klein egal, getrimmt) werden Optionen in der
  Reihenfolge ihres ersten Vorkommens; mehr als ``MAX_OPTIONS`` → keine Umwandlung.
- → Text: der formatierte Wert («1’234.50 kg», «14.12.2026», Optionstext, «Ja»).

``plan`` rechnet zuerst die Einstellungen des Ziels (Optionen, Komma-Dezimal) aus allen Werten,
``convert`` dann je Wert. Wer schreibt, entscheidet der Aufrufer (Vorschau schreibt nie).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from app.services.field_values.core import (
    BOOLEAN,
    CHOICE,
    DATE,
    MAX_OPTION_LABEL,
    MAX_OPTIONS,
    NUMBER,
    TEXT,
    Field,
    FieldValueError,
    _has_control,
    display_text,
    new_option_id,
    normalize_config,
    parse_text,
)
from app.services.field_values.parse import uses_comma_decimal

CONVERTIBLE: dict[str, tuple[str, ...]] = {
    TEXT: (NUMBER, DATE, CHOICE, BOOLEAN),
    NUMBER: (TEXT,),
    DATE: (TEXT,),
    CHOICE: (TEXT,),
    BOOLEAN: (TEXT,),
}


def can_convert(source_type: str, target_type: str) -> bool:
    return target_type in CONVERTIBLE.get(source_type, ())


@dataclass
class Plan:
    """Ziel einer Umwandlung mit den Einstellungen, die aus den Werten folgen."""

    source: Field
    target: Field
    comma_decimal: bool = False
    # Wörter für Ja/Nein in der Sprache der Person (documentPdf fieldValue.yes/no)
    yes: str = "Ja"
    no: str = "Nein"
    # Auswahl: mehr verschiedene Werte als Optionen erlaubt → Umwandlung nicht möglich
    too_many_options: bool = False
    _option_by_label: dict[str, str] = field(default_factory=dict)

    def source_text(self, stored: Any) -> str:
        """Wert der Quellspalte als Text (Text unverändert, sonst formatiert)."""
        if self.source.value_type == TEXT:
            return str((stored or {}).get("text_value") or "").strip() if isinstance(stored, Mapping) else ""
        return display_text(self.source, stored, yes=self.yes, no="")

    def convert(self, stored: Any) -> dict[str, Any]:
        """Gespeicherter Wert im Zieltyp; {} = leer (z. B. «Nein»). FieldValueError, wenn der Wert
        nicht passt."""
        text = self.source_text(stored)
        if not text:
            return {}
        if self.target.value_type == TEXT:
            return parse_text(self.target, text)
        if self.target.value_type == CHOICE:
            option_id = self._option_by_label.get(text.casefold())
            if option_id is None:
                raise FieldValueError("Value does not fit an option")
            return {"option_id": option_id}
        return parse_text(self.target, text, comma_decimal=self.comma_decimal, strict_date=True)

    def result_text(self, converted: Mapping[str, Any]) -> str:
        """Ergebnis für die Vorschau (Sprache der Person)."""
        return display_text(self.target, converted, yes=self.yes, no=self.no)


def _option_label(text: str) -> str | None:
    label = text.strip()
    if not label or len(label) > MAX_OPTION_LABEL or _has_control(label):
        return None
    return label


def plan(source: Field | Any, target_type: str, target_config: Any, stored_values: Iterable[Any], *, yes: str = "Ja", no: str = "Nein") -> Plan:
    """Einstellungen des Ziels aus allen Werten der Spalte. ``target_config`` (Zahl: Nachkomma-
    stellen, Einheit) wird wie beim Speichern geprüft; bei Auswahl kommen die Optionen allein aus
    den Werten."""
    source = Field.of(source)
    if not can_convert(source.value_type, target_type):
        raise FieldValueError("This conversion is not supported", code="list_convert_unsupported")
    result = Plan(source=source, target=Field(target_type), yes=yes, no=no)
    texts = [result.source_text(stored) for stored in stored_values]
    if target_type == NUMBER:
        result.target = Field(NUMBER, normalize_config(NUMBER, target_config))
        result.comma_decimal = uses_comma_decimal(texts)
    elif target_type == CHOICE:
        labels: dict[str, str] = {}
        for text in texts:
            label = _option_label(text)
            if label is not None:
                labels.setdefault(label.casefold(), label)
        if len(labels) > MAX_OPTIONS:
            result.too_many_options = True
            labels = dict(list(labels.items())[:MAX_OPTIONS])
        taken: set[str] = set()
        options = []
        for folded, label in labels.items():
            option_id = new_option_id(taken)
            taken.add(option_id)
            options.append({"id": option_id, "label": label})
            result._option_by_label[folded] = option_id
        result.target = Field(CHOICE, {"options": options})
    return result
