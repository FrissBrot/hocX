"""Schemas der server-seitigen Mitgliederliste (hocX 1.18, P8).

Die Tabelle wird im Server zusammengestellt (``GET /participants/table``): gewählte Spalten, Filter
je Spaltentyp und «Gruppieren nach» einer Profil-Liste. Sichtbarkeit entscheidet der Server - eine
Spalte, ein Filter oder eine Gruppe, die die Person nicht sehen darf, fehlt ganz (kein Orakel); ein
unzulässiger Parameter ergibt 403 ohne Inhalt (``participant_table_service``).
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# Spalten ohne Liste (feste Keys). Profil-Listen kommen als ``list:<public_id>`` dazu.
BASE_COLUMNS: tuple[str, ...] = (
    "nickname", "email", "address", "phone", "birthdate", "age", "joined_at", "left_at", "roles", "tariff",
)
# Obergrenze wie GET /participants (Parametergrenze PostgreSQL, Audit 2026-11-22)
MAX_TABLE_LIMIT = 2000
DEFAULT_TABLE_LIMIT = 1000
MAX_COLUMNS = 40
MAX_FILTERS = 40
LIST_PREFIX = "list:"


class TableFilterSpec(BaseModel):
    """Ein Filter je Spalte: Listen ``has``/``empty`` (mit/ohne Eintrag ``value``), Datum ``date``
    (``date_from``/``date_to``), Text ``contains`` (``value``) bzw. ``empty``."""

    model_config = ConfigDict(extra="forbid")

    column: str = Field(max_length=80)
    op: Literal["has", "empty", "contains", "date"] = "contains"
    value: str | None = Field(default=None, max_length=200)
    date_from: date | None = None
    date_to: date | None = None


class ParticipantExportRequest(BaseModel):
    """``POST /participants/export``: gewählte und sichtbare Spalten als XLSX/CSV im passwortgeschützten
    ZIP. Passwort im Body, nie in der URL (SECURITY-RULES 3.2)."""

    model_config = ConfigDict(extra="forbid")

    at: date | None = None
    columns: list[str] = Field(default_factory=list, max_length=MAX_COLUMNS)
    filters: list[TableFilterSpec] = Field(default_factory=list, max_length=MAX_FILTERS)
    group_by: str | None = None
    status: Literal["all", "active", "inactive", "left"] = "all"
    format: Literal["xlsx", "csv"] = "xlsx"
    password: str = Field(min_length=12, max_length=200)


class ColumnType:
    TEXT = "text"
    DATE = "date"
    AGE = "age"
    ROLES = "roles"
    TARIFF = "tariff"
    LIST = "list"
    # Beitragsstatus je Person (F5): ``paid``/``open``/``overdue``/``none`` – nur finances.read + Rechnungs-Feature.
    DUES = "dues"


class TableColumnInfo(BaseModel):
    """Eine tatsächlich gelieferte Spalte (geprüft und zugelassen)."""

    key: str
    type: Literal["text", "date", "age", "roles", "tariff", "list", "dues"]
    # Name der Profil-Liste bei ``list:``-Spalten, sonst None
    label: str | None = None


class TableRow(BaseModel):
    participant_id: uuid.UUID
    display_name: str
    is_active: bool = True
    left_at: date | None = None
    # Spalten-Key -> Wert (Text, Datum, Zahl oder Liste von Bezeichnungen)
    cells: dict[str, Any] = Field(default_factory=dict)


class TableGroup(BaseModel):
    """Gruppe beim «Gruppieren nach»: Bezeichnung (``label``), Anzahl und die Personen dieser Gruppe.
    Eine Person steht in jeder ihrer Gruppen; ``label`` None = Gruppe «ohne»."""

    label: str | None
    count: int
    participant_ids: list[uuid.UUID] = Field(default_factory=list)


class ParticipantTableRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: date
    columns: list[TableColumnInfo]
    rows: list[TableRow]
    # Gesamtzahl der Personen, die zu den Filtern passen (unabhängig von ``limit``)
    total: int
    truncated: bool = False
    group_by: str | None = None
    groups: list[TableGroup] | None = None
