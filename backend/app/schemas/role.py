from __future__ import annotations

import uuid
from datetime import datetime

from typing import Literal

from pydantic import BaseModel, Field

# Reichweite eines Rechts mit Reichweite (permissions/catalog.json "scopes", Migration 0195)
Scope = Literal["all", "assigned"]


class RoleRef(BaseModel):
    """Kurzform einer Rolle an Konten (Benutzerliste, Session). name ist NULL für unbenannte
    Standardrollen - die Oberfläche übersetzt dann system_key."""

    id: uuid.UUID
    name: str | None = None
    system_key: str | None = None
    # Ablaufdatum DIESER Zuweisung (1.18, Paket 7): nur an Konto->Rolle-Zuweisungen gesetzt, nie an
    # der Rollendefinition. NULL = unbefristet. Die Oberfläche zeigt «läuft ab am …»/«abgelaufen».
    expires_at: datetime | None = None


class RoleRead(RoleRef):
    description: str | None = None
    # Effektive Berechtigungen inkl. Implikationen; Standardrolle admin: alle.
    permissions: list[str]
    # Reichweite je Recht mit Reichweite, das die Rolle hat (aufgelöst inkl. Implikationen)
    scopes: dict[str, Scope] = Field(default_factory=dict)
    user_count: int
    # Standardrolle admin: nicht änderbar, nicht löschbar.
    locked: bool = False
    # MFA für alle Konten mit dieser Rolle (Migration 0192)
    require_mfa: bool = False
    # Passkey für alle Konten mit dieser Rolle (1.13, Migration 0800; Einstellungen › Sicherheit)
    require_passkey: bool = False
    # Klassifizierung (1.15): höchste Stufe, die Konten mit dieser Rolle sehen (0 öffentlich,
    # 1 intern, 2 vertraulich). Ab 2 gilt MFA-Pflicht (mfa_required_by_classification).
    max_classification: int = 1
    mfa_required_by_classification: bool = False


class RoleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    permissions: list[str] = Field(default_factory=list, max_length=100)
    # Reichweiten für Rechte mit Reichweite; fehlt ein Recht, erbt es von implizierenden Rechten
    # bzw. gilt für alle (role_service._validated_scopes)
    scopes: dict[str, Scope] | None = Field(default=None, max_length=20)
    require_mfa: bool = False
    # Klassifizierung (1.15): Standard «intern»; höchstens die eigene Höchststufe (Schutzregel 1)
    max_classification: int = Field(default=1, ge=0, le=2)


class RoleUpdate(BaseModel):
    # Bei Standardrollen setzt ein leerer Name auf die übersetzte Standardbezeichnung zurück.
    name: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    permissions: list[str] | None = Field(default=None, max_length=100)
    # None = Reichweiten unverändert lassen (auch wenn permissions neu gesetzt wird)
    scopes: dict[str, Scope] | None = Field(default=None, max_length=20)
    require_mfa: bool | None = None
    # None = unverändert; 3 (streng vertraulich) gibt es nur im Vault
    max_classification: int | None = Field(default=None, ge=0, le=2)


class UserRolesUpdate(BaseModel):
    role_ids: list[uuid.UUID] = Field(max_length=50)
    # Optionale Ablaufdaten je Rolle (public_id -> Zeitpunkt oder null = unbefristet), 1.18 Paket 7.
    # Nur für zugewiesene, benutzerdefinierte Rollen (z. B. Revisor); Systemrollen werden abgelehnt.
    # Fehlt der Schlüssel, bleibt das bestehende Ablaufdatum der Zuweisung unverändert.
    expirations: dict[uuid.UUID, datetime | None] | None = Field(default=None, max_length=50)


class PermissionInfo(BaseModel):
    key: str
    area: str
    feature: str | None = None
    requires_mfa: bool = False
    implies: list[str] = Field(default_factory=list)
    scopes: list[str] = Field(default_factory=list)


# ── «Ansehen als …» (Plan «Berechtigungen», Phase 7) ─────────────────────────────────────────


class AccessPreviewPermission(BaseModel):
    key: str
    # Reichweite bei Rechten mit Reichweite, sonst None
    scope: Scope | None = None
    # full = wirkt; read_only = Modul nur noch lesend (wirkt nur, wenn es ein Lese-Recht ist);
    # none = Modul nicht gebucht (Recht wirkt nicht)
    feature_access: Literal["full", "read_only", "none"] = "full"
    # Wirkt im Moment tatsächlich (CurrentUser.can des Kontos)
    effective: bool = True
    # Rollen des Kontos, die das Recht geben (auch über Implikationen, z. B. meetings.edit => meetings.read)
    granted_by: list[RoleRef] = Field(default_factory=list)


class AccessPreviewSubmission(BaseModel):
    id: uuid.UUID
    title: str


class AccessPreviewSubmissions(BaseModel):
    # all = alle Abgabe-Aufträge des Mandanten; assigned = nur die unten aufgeführten
    scope: Scope
    visible_count: int
    # Bei «nur zugewiesene»: die zugewiesenen Aufträge (Titel), höchstens MAX_PREVIEW_SUBMISSIONS
    assigned: list[AccessPreviewSubmission] = Field(default_factory=list)


class AccessPreviewRead(BaseModel):
    """Nur lesende Vorschau, was ein Konto sehen und tun darf - berechnet aus denselben Regeln wie
    jeder Request (build_current_user), ohne Sitzung des Kontos und ohne fremde Inhalte."""

    user_id: uuid.UUID
    display_name: str
    is_active: bool
    login_enabled: bool
    roles: list[RoleRef]
    permissions: list[AccessPreviewPermission]
    # Gebuchte bzw. nur noch lesende Module des Mandanten (für die Navigation im Frontend)
    enabled_features: list[str]
    read_only_features: list[str]
    mfa_required: bool
    mfa_active: bool
    # Klassifizierung (1.15): höchste Stufe über alle Rollen (0 öffentlich, 1 intern, 2 vertraulich)
    max_classification: int = 1
    # None = Konto sieht keine Abgaben
    submissions: AccessPreviewSubmissions | None = None
