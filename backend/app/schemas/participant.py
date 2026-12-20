from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import ClassVar, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.entities import Tenant
from app.schemas.base import PublicIdModel, clean_display_name, reject_null
from app.schemas.role import RoleRef
from app.schemas.user import EMAIL_MAX_LENGTH, left_before_joined_error


class ParticipantBase(BaseModel):
    first_name: str | None = None
    last_name: str | None = None
    display_name: str = Field(min_length=1)
    email: str | None = None
    is_active: bool = True
    joined_at: date | None = None
    left_at: date | None = None

    @model_validator(mode="after")
    def _check_date_order(self) -> "ParticipantBase":
        if self.joined_at is not None and self.left_at is not None and self.left_at < self.joined_at:
            raise left_before_joined_error()
        return self


class ParticipantCreate(ParticipantBase):
    # Obergrenze nur beim Schreiben (ParticipantRead erbt ParticipantBase und liest Altbestand):
    # app_user.email ist indexiert, überlange Werte scheiterten erst in der Datenbank.
    email: str | None = Field(default=None, max_length=EMAIL_MAX_LENGTH)

    _clean_display_name = field_validator("display_name")(clean_display_name)


class ParticipantUpdate(BaseModel):
    login_enabled: bool | None = None
    password: str | None = Field(default=None, min_length=12)
    # Rollen setzen (nur mit access.manage, siehe routes/participants.py).
    role_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    # Ablaufdaten je Rolle (public_id -> Zeitpunkt oder null = unbefristet), 1.18 Paket 7: befristetes
    # Revisor-Recht. Wird über UserUpdate an role_service.apply_role_expirations weitergereicht.
    role_expirations: dict[uuid.UUID, datetime | None] | None = Field(default=None, max_length=50)
    first_name: str | None = None
    last_name: str | None = None
    display_name: str | None = None
    email: str | None = Field(default=None, max_length=EMAIL_MAX_LENGTH)
    is_active: bool | None = None
    joined_at: date | None = None
    left_at: date | None = None
    # E-Mail-Benachrichtigungen für Personen ohne Login (Migration 0170) - nur der Admin schaltet sie ein.
    notify_without_login: bool | None = None

    _clean_display_name = field_validator("display_name")(clean_display_name)
    _reject_null = field_validator("is_active")(reject_null)

    @model_validator(mode="after")
    def _check_date_order(self) -> "ParticipantUpdate":
        if self.joined_at is not None and self.left_at is not None and self.left_at < self.joined_at:
            raise left_before_joined_error()
        return self


class ParticipantRead(PublicIdModel, ParticipantBase):
    _fk_models: ClassVar[dict[str, type]] = {"tenant_id": Tenant}

    login_enabled: bool = False
    notify_without_login: bool = False
    id: uuid.UUID
    tenant_id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class TemplateParticipantAssignment(BaseModel):
    participant_id: uuid.UUID
    exclude_from_attendance: bool = False


class TemplateParticipantAssignmentRead(ParticipantRead):
    exclude_from_attendance: bool = False


class ParticipantNameRead(BaseModel):
    """Nur der Name einer Person (1.12.2, Klasse A): für Leser eines Protokolls bzw. Termins ohne
    participants.read/-manage. Bewusst ohne E-Mail, Login, Rollen und Mitgliedschaftsdaten."""

    id: uuid.UUID
    display_name: str
    first_name: str | None = None
    last_name: str | None = None
    # Anwesenheitsliste: Person steht in der Vorlage, zählt aber nicht zur Anwesenheit
    exclude_from_attendance: bool = False


class ParticipantImportRow(BaseModel):
    display_name: str
    first_name: str | None = None
    last_name: str | None = None
    email: str | None = None


class ParticipantImportResult(BaseModel):
    imported: list[ParticipantRead]
    duplicates: list[str]
    # Zeilennummern (als Text) nicht importierbarer Zeilen; die Oberfläche übersetzt die Meldung.
    errors: list[str]
    # Zeilennummern übersprungener Zeilen (kein Name in den zugeordneten Spalten).
    skipped: list[str] = Field(default_factory=list)


class ParticipantImportPreviewRow(BaseModel):
    row_number: int
    # new = wird angelegt, duplicate = Name oder E-Mail gibt es schon, skipped = kein Name,
    # error = Wert ungültig (error_code, übersetzt unter participants.importModal.rowErrors.<code>)
    status: Literal["new", "duplicate", "skipped", "error"]
    display_name: str
    first_name: str | None = None
    last_name: str | None = None
    email: str | None = None
    joined_at: date | None = None
    error_code: str | None = None


class ParticipantImportPreview(BaseModel):
    format: Literal["csv", "xlsx"]
    detected_columns: list[str]
    # Spaltenkopf -> erster nicht-leerer Beispielwert aus der Datei (Zuordnungsschritt). Nur zur
    # Orientierung; gekürzt. Leer, wenn die Spalte in allen Zeilen leer ist.
    samples: dict[str, str] = Field(default_factory=dict)
    # Zielfeld -> Spaltenkopf (Vorschlag oder die übergebene Zuordnung)
    resolved_map: dict[str, str]
    rows: list[ParticipantImportPreviewRow]
    new_count: int
    duplicate_count: int
    error_count: int
    skipped_count: int


# ── Import «Bestehende aktualisieren» (P8, 1.18) ──────────────────────────────────────────────


class ParticipantUpdateFieldChange(BaseModel):
    field: str
    old: str | None = None
    new: str | None = None


class ParticipantUpdatePreviewRow(BaseModel):
    row_number: int
    # new = neue Person, updated = n Felder ändern sich, unchanged = nichts, unclear = mehrdeutig
    # (z. B. gleiche E-Mail bei mehreren Personen), error = Wert ungültig (error_code)
    status: Literal["new", "updated", "unchanged", "unclear", "error"]
    display_name: str
    email: str | None = None
    # Betroffene Felder bei «updated» (alt -> neu); nie Werte anderer Personen
    changes: list[ParticipantUpdateFieldChange] = Field(default_factory=list)
    # Von hitobito geführte Felder dieser Zeile, die übersprungen wurden (P6)
    skipped_managed: list[str] = Field(default_factory=list)
    error_code: str | None = None


class ParticipantUpdatePreview(BaseModel):
    format: Literal["csv", "xlsx"]
    detected_columns: list[str]
    resolved_map: dict[str, str]
    rows: list[ParticipantUpdatePreviewRow]
    new_count: int
    updated_count: int
    unchanged_count: int
    unclear_count: int
    error_count: int
    # Felder, die hitobito führt und übersprungen werden (über alle Zeilen, entdublettiert)
    managed_fields_skipped: list[str] = Field(default_factory=list)


class ParticipantUpdateResult(BaseModel):
    created: list[ParticipantRead] = Field(default_factory=list)
    updated_count: int = 0
    unchanged_count: int = 0
    unclear: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    managed_fields_skipped: list[str] = Field(default_factory=list)


# Obergrenze für ID-Listen ohne eigene Grenze: so viele Personen, wie GET /participants höchstens
# liefert (limit le=2000). Ohne Grenze sprengten > 65 535 IDs die Parametergrenze von PostgreSQL
# in resolve_internal_ids (500 statt 422, Bug-Bounty 2026-11-22).
MAX_PARTICIPANT_ID_LIST = 2000


class TemplateParticipantAssignmentUpdate(BaseModel):
    participant_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_PARTICIPANT_ID_LIST)
    participants: list[TemplateParticipantAssignment] | None = Field(default=None, max_length=MAX_PARTICIPANT_ID_LIST)


class ParticipantTemplateAssignmentUpdate(BaseModel):
    template_ids: list[uuid.UUID] = Field(max_length=MAX_PARTICIPANT_ID_LIST)


class ParticipantBulkDelete(BaseModel):
    participant_ids: list[uuid.UUID] = Field(max_length=MAX_PARTICIPANT_ID_LIST)


class ParticipantInviteRead(BaseModel):
    """Offene Einladung per E-Mail (notifications/account.py). sent_at/expires_at erst nach Versand."""

    participant_id: uuid.UUID
    created_at: datetime
    sent_at: datetime | None = None
    expires_at: datetime | None = None


class ParticipantOverviewRead(ParticipantRead):
    """Mitgliederliste und Personenseite (Konzept «Personen an einem Ort»): zusätzlich Login-Status,
    Rollen und Bussentarif. tariff_id nur mit finances.read (der Tarif sagt etwas über die Person
    aus), sonst immer None."""

    login_status: Literal["active", "invited", "none"] = "none"
    # Übername (1.17): für alle mit participants.read sichtbar; Adresse, Telefon, Geburtsdatum nur
    # über /participants/{id}/contact (participants.contact_details mit MFA)
    nickname: str | None = None
    roles: list[RoleRef] = Field(default_factory=list)
    tariff_id: uuid.UUID | None = None
    # Letzte erfolgreiche Anmeldung (Anmeldeprotokoll), nur mit access.manage sichtbar, sonst None
    last_login_at: datetime | None = None
    # Neue Login-Adresse wartet auf Bestätigung per Link (1.10), nur für Verwaltende
    pending_email: str | None = None
    pending_email_expires_at: datetime | None = None
    # Von hitobito gepflegt (1.11): Instanzschlüssel midata/jubla/cevi/other, sonst None
    external_source: str | None = None
    # Anzeigename der Datenbank (MiData, jubla.db, cevi.db bzw. Name der Verbindung), für Texte statt «hitobito»
    external_source_name: str | None = None
    # Datenhoheit (1.12): diese Felder führt hitobito (in hocX gesperrt), Link zur Person in
    # hitobito und ob die offene Login-Adresse (pending_email) aus hitobito stammt
    external_managed_fields: list[str] = Field(default_factory=list)
    external_url: str | None = None
    external_pending_email: bool = False
    # Vorschlag aus hitobito für die Login-Adresse (1.12, nie automatisch übernommen)
    external_email_suggestion: str | None = None
    # «Ignorieren»: Hinweis ausgeblendet, Adresse bleibt über eine dezente Aktion übernehmbar
    external_email_suggestion_hidden: bool = False


class ParticipantBulkInvite(BaseModel):
    participant_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    # Rolle für alle Eingeladenen (ersetzt deren Rollen); None = Rollen unverändert
    role_id: uuid.UUID | None = None


class ParticipantBulkRoles(BaseModel):
    participant_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    role_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    mode: Literal["add", "remove"]


class ParticipantBulkSkipped(BaseModel):
    participant_id: uuid.UUID
    # has_login, inactive, former, no_email, invalid_email, no_roles_left, not_allowed, protected, rate_limited, not_found, failed
    reason: str


class ParticipantBulkResult(BaseModel):
    done: list[uuid.UUID] = Field(default_factory=list)
    skipped: list[ParticipantBulkSkipped] = Field(default_factory=list)
