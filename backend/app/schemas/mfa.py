from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.base import PublicIdModel
from app.schemas.user import SessionRead


MfaFactorType = Literal["totp", "webauthn"]


class MfaFactorRead(PublicIdModel):
    id: uuid.UUID
    factor_type: MfaFactorType
    # None = kein eigener Name, die Oberfläche zeigt den übersetzten Typ (0290)
    label: str | None = None
    created_at: datetime
    last_used_at: datetime | None = None
    # Neuer Faktor in der Abkühlzeit (1.13, TM-14): bis dann keine anderen Faktoren entfernen und
    # keine Login-Adresse ändern
    cooldown_until: datetime | None = None
    # Passkey (1.15, B-04): synchronisierbar (BE) bzw. gerade synchronisiert (BS); None = unbekannt
    # (vor 1.15 eingerichtet, noch nicht wieder benutzt) oder kein Passkey
    backup_eligible: bool | None = None
    backup_state: bool | None = None
    # Gesperrt, weil der Zähler zurücklief (möglicher Klon, B-03): meldet nicht mehr an
    locked: bool = False


class UserMfaRead(BaseModel):
    required: bool
    has_factors: bool
    can_add_passkey_here: bool
    preferred_factor_type: MfaFactorType | None = None
    preferred_factor_label: str | None = None
    factors: list[MfaFactorRead] = Field(default_factory=list)
    # Passkey-Pflicht für das Konto (1.15): das Profil empfiehlt dann einen zweiten Passkey
    passkey_required: bool = False
    # Notweg (1.15): Passkeys zurückgesetzt, Neueinrichtung über den Einrichtungslink steht an
    passkey_reset_pending: bool = False
    # Rücksetzung durch den hocX-Support geplant (Ausführung ab diesem Zeitpunkt, abbrechbar)
    support_reset_due_at: datetime | None = None


class TotpEnrollmentStartRead(BaseModel):
    flow_token: str
    secret: str
    manual_entry_key: str
    provisioning_uri: str
    issuer: str
    account_name: str


# Längen für Tickets, Vorgänge und Codes (SEC-AUTH-002): Tickets sind 43 Zeichen, Codes 6.
_TICKET = Field(min_length=1, max_length=128)
_CODE = Field(min_length=1, max_length=16)
_LABEL = Field(default=None, max_length=200)


class TotpEnrollmentComplete(BaseModel):
    flow_token: str = _TICKET
    code: str = _CODE
    label: str | None = _LABEL


class PasskeyRegistrationStartRead(BaseModel):
    flow_token: str
    public_key: dict[str, Any]


class PasskeyRegistrationComplete(BaseModel):
    flow_token: str = _TICKET
    label: str | None = _LABEL
    credential: dict[str, Any]


class TotpLoginVerifyRequest(BaseModel):
    ticket: str = _TICKET
    code: str = _CODE


class MfaTicketRequest(BaseModel):
    ticket: str = _TICKET


class PasskeySetupStartRequest(MfaTicketRequest):
    """Passkey im Login einrichten. ``reset_token``: Einrichtungslink nach dem Zurücksetzen der
    Passkeys (1.15, Notweg; Token aus dem Fragment des Links, nur im Body)."""
    reset_token: str | None = Field(default=None, max_length=200)


class SupportResetRequest(BaseModel):
    """Rücksetzung durch den hocX-Support (1.15): Grund und Prüfvermerk (Rückkanal, über den die
    Identität bestätigt wurde) sind Pflicht."""
    reason: str = Field(min_length=10, max_length=1000)
    verification_note: str = Field(min_length=10, max_length=1000)


class EmailChallengeVerifyRequest(BaseModel):
    """Bestätigungscode per E-Mail bei erhöhtem Risiko (app/auth_security/email_challenge.py)."""
    ticket: str = _TICKET
    code: str = _CODE


class PreferredMfaMethodUpdate(BaseModel):
    factor_type: MfaFactorType


class PasskeyAssertionStartRequest(BaseModel):
    ticket: str = _TICKET


class PasskeyAssertionStartRead(BaseModel):
    flow_token: str
    public_key: dict[str, Any]


class PasskeyAssertionVerifyRequest(BaseModel):
    flow_token: str = _TICKET
    credential: dict[str, Any]


class MfaPendingLoginMethodRead(BaseModel):
    factor_type: MfaFactorType
    label: str


class MfaPendingLoginRead(BaseModel):
    # email_verification_required: erhöhtes Risiko, Konto ohne Faktor - Code per E-Mail
    status: Literal["setup_required", "verification_required", "email_verification_required"]
    ticket: str
    required: bool
    # Pflicht kommt aus der Mandanten-Einstellung «MFA für alle Logins» (tenant.require_mfa)
    required_by_tenant: bool = False
    user_display_name: str
    user_email: str
    tenant_name: str | None = None
    available_methods: list[MfaPendingLoginMethodRead] = Field(default_factory=list)
    default_factor_type: MfaFactorType | None = None
    default_factor_label: str | None = None
    can_add_totp: bool = True
    can_add_passkey: bool = True
    # «Später einrichten» (POST /auth/mfa/setup/skip): Erstlogin über Einladung ohne MFA-Pflicht
    # oder bestehendes Konto in der 3-Tage-Frist (Migration 0192)
    can_skip: bool = False
    # Ende der Frist, wenn sie der Grund für can_skip ist
    grace_until: datetime | None = None
    # Passkey-Pflicht (1.13, app/core/passkey_policy.py): nur Passkey bzw. Hinweis auf die Einrichtung
    passkey_required: bool = False
    # Übergangsfrist der Passkey-Pflicht für ein Konto mit bisherigem Faktor
    passkey_grace_until: datetime | None = None


class MfaSkipRequest(BaseModel):
    ticket: str = _TICKET


class LoginResponse(SessionRead):
    mfa: MfaPendingLoginRead | None = None


class PasskeyResetEntryRead(BaseModel):
    """Laufende Passkey-Rücksetzung eines Kontos (1.15, Notweg): Neueinrichtung über den Link steht
    an bzw. Rücksetzung durch den hocX-Support ist geplant (abbrechbar)."""
    user_id: uuid.UUID
    display_name: str
    link_pending: bool = False
    support_reset_due_at: datetime | None = None


class TenantMfaPolicyRead(BaseModel):
    """MFA-Pflicht der Organisation (tenant.require_mfa) mit dem Stand der Logins."""
    require_mfa: bool
    # Passkey-Pflicht (1.13): alle Logins bzw. Rollen (public_id) mit Pflicht
    require_passkey: bool = False
    passkey_role_ids: list[uuid.UUID] = Field(default_factory=list)
    # Aktive Logins, für die die Passkey-Pflicht gilt, und davon ohne Passkey
    passkey_logins_total: int = 0
    passkey_logins_without: int = 0
    # Aktive Logins der Organisation (aktiv, Login erlaubt, nicht ausgetreten)
    logins_total: int
    # Davon ohne eingerichteten MFA-Faktor
    logins_without_mfa: int
    # Konten, die Zugänge verwalten (access.manage) - bei 1 Hinweis «zweite Person als Admin»
    # (1.15: der Notweg bei Verlust aller Passkeys läuft sonst nur über den hocX-Support)
    capable_admins: int = 0
    # Laufende Rücksetzungen (Notweg 1.15), verwaltet unter Zugriff › Sicherheit
    passkey_resets: list[PasskeyResetEntryRead] = Field(default_factory=list)
    # «Wer fehlt?» (1.16, Zugriff › Wer hat Zugriff): aktive Logins (public_id), die die Pflicht
    # ihrer Rolle bzw. der Organisation noch nicht erfüllen - nur hat/hat nicht, keine Faktor-Details
    mfa_missing_user_ids: list[uuid.UUID] = Field(default_factory=list)
    passkey_missing_user_ids: list[uuid.UUID] = Field(default_factory=list)


class TenantMfaPolicyUpdate(BaseModel):
    require_mfa: bool


class TenantPasskeyPolicyUpdate(BaseModel):
    """Passkey-Pflicht (1.13): für alle Logins und/oder für gewählte Rollen (public_id)."""
    require_passkey: bool
    role_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)


class TenantProtocolPolicy(BaseModel):
    """Vier-Augen-Prinzip für Protokolle (tenant.four_eyes_protocols, Migration 0191)."""
    four_eyes_protocols: bool


class AdminStepUpStart(BaseModel):
    """Zweck und Zielaktion der Bestätigung (app/core/admin_step_up.py) - die Assertion gilt nur für
    genau diese Anfrage: Methode, Pfad und SHA-256 des Bodys (leerer Body = Hash von b"")."""

    purpose: Literal[
        "passkey-manage", "admin-manage", "tenant-delete", "tenant-export", "storage-destructive",
        "backup-restore", "backup-settings", "catalog-change", "user-mfa-reset", "user-manage", "platform-settings",
        "user-credentials", "tenant-import", "security-block", "security-export", "security-resolve",
        "cloud-import-cancel", "security-incident", "recovery-kit", "privacy-breach", "tenant-bulk", "charge-bulk", "job-run",
        "tenant-verification", "approval-decide",
    ]
    method: Literal["POST", "PUT", "PATCH", "DELETE"]
    path: str = Field(pattern=r"^/api/admin/[A-Za-z0-9/_.%-]+$", max_length=500)
    body_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
