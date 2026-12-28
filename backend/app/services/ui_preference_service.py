"""Persönliche UI-Einstellungen (1.14, Tabelle ``user_ui_preference``, Migration 0970).

Kleine, generische Ablage für Bedienzustände, die einer Person auf allen Geräten folgen (z. B. der
Ein-/Ausklappzustand der Studio-Leisten, Entscheid 9./10.12.2026). Nur Schlüssel aus ``ALLOWED``
mit genau der dort festgelegten Wertform; alles andere lehnt der Server ab. Gelesen und geschrieben
werden immer nur die Einträge des eigenen Kontos im aktiven Mandanten (``user_id`` und
``tenant_id`` aus der Sitzung, nie aus der Anfrage); RLS ``tenant_isolation`` sichert den Mandanten
zusätzlich in der Datenbank.
"""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models.entities import UserUiPreference
from app.services.close_check.rules import RULE_CODES


class StudioPanels(BaseModel):
    """Document Studio: linke und rechte Leiste ausgeklappt (``true``) oder als Symbolschiene."""

    model_config = ConfigDict(extra="forbid", strict=True)

    left: bool
    right: bool


class CloseCheckMuted(BaseModel):
    """Abschluss-Check (1.18): «Diese Art nicht mehr vorschlagen» - Regel-Codes, die die Person nicht
    mehr sehen will (``services/close_check/rules.py``)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    rules: list[Literal[RULE_CODES]] = Field(default_factory=list, max_length=40)  # type: ignore[valid-type]


# Spalten-Keys der Mitgliederliste: feste Spalten (Buchstaben/Unterstrich) oder ``list:<uuid>``.
_TABLE_COLUMN = re.compile(r"^(?:[a-z_]{1,40}|list:[0-9a-fA-F-]{36})$")


class ParticipantsTable(BaseModel):
    """Mitgliederliste (1.18, P8): gewählte Spalten und optional «Gruppieren nach» der Person. Der
    Server prüft die Sichtbarkeit bei jeder Anfrage erneut - hier nur Form und Obergrenzen."""

    model_config = ConfigDict(extra="forbid", strict=True)

    columns: list[str] = Field(default_factory=list, max_length=40)
    group_by: str | None = Field(default=None, max_length=42)

    @field_validator("columns")
    @classmethod
    def _check_columns(cls, value: list[str]) -> list[str]:
        if any(not _TABLE_COLUMN.fullmatch(key) for key in value):
            raise ValueError("invalid column key")
        return value

    @field_validator("group_by")
    @classmethod
    def _check_group(cls, value: str | None) -> str | None:
        if value is not None and not _TABLE_COLUMN.fullmatch(value):
            raise ValueError("invalid group key")
        return value


class ListImportHint(BaseModel):
    """«Diese Tabelle lässt sich als hocX-Liste übernehmen» an Tabellen-Dateien (1.20, T5, Entscheid O3): je Person
    abstellbar."""

    model_config = ConfigDict(extra="forbid", strict=True)

    hidden: bool = False


LIST_IMPORT_HINT_KEY = "files.list_import_hint"

# Schlüssel -> Wertform. Neuer Schlüssel: hier eintragen (kleines, streng geprüftes Modell).
ALLOWED: dict[str, type[BaseModel]] = {
    "document_studio.panels": StudioPanels,
    "close_check.muted": CloseCheckMuted,
    "participants.table": ParticipantsTable,
    LIST_IMPORT_HINT_KEY: ListImportHint,
}


class UnknownPreferenceKey(KeyError):
    pass


class InvalidPreferenceValue(ValueError):
    pass


def validate(key: str, value: Any) -> dict[str, Any]:
    model = ALLOWED.get(key)
    if model is None:
        raise UnknownPreferenceKey(key)
    try:
        return model.model_validate(value).model_dump(mode="json")
    except ValidationError as exc:
        raise InvalidPreferenceValue(key) from exc


def load_all(db: Session, user: CurrentUser) -> dict[str, Any]:
    """Eigene Einstellungen des aktiven Mandanten. Gespeicherte Werte, die nicht mehr zur Allowlist
    passen (Schlüssel entfernt, Form geändert), fallen still weg - der Client nimmt dann seinen Standard."""
    rows = db.scalars(
        select(UserUiPreference).where(UserUiPreference.user_id == user.user_id, UserUiPreference.tenant_id == user.current_tenant_id)
    ).all()
    result: dict[str, Any] = {}
    for row in rows:
        try:
            result[row.key] = validate(row.key, row.value)
        except (UnknownPreferenceKey, InvalidPreferenceValue):
            continue
    return result


def get_value(db: Session, user: CurrentUser, key: str) -> dict[str, Any] | None:
    """Ein Wert des eigenen Kontos im aktiven Mandanten (None, wenn nicht gesetzt oder nicht mehr gültig)."""
    row = db.scalar(select(UserUiPreference).where(
        UserUiPreference.user_id == user.user_id, UserUiPreference.tenant_id == user.current_tenant_id, UserUiPreference.key == key,
    ))
    if row is None:
        return None
    try:
        return validate(key, row.value)
    except (UnknownPreferenceKey, InvalidPreferenceValue):
        return None


def save(db: Session, user: CurrentUser, key: str, value: Any) -> dict[str, Any]:
    """Wert prüfen und für das eigene Konto speichern (Upsert). Ohne Commit."""
    checked = validate(key, value)
    statement = insert(UserUiPreference).values(user_id=user.user_id, tenant_id=user.current_tenant_id, key=key, value=checked)
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[UserUiPreference.user_id, UserUiPreference.tenant_id, UserUiPreference.key],
            set_={"value": statement.excluded.value, "updated_at": func.now()},
        )
    )
    return checked
