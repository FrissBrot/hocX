"""Benachrichtigungen: Einstellungen der Person (app/notifications/)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.mfa import MfaPendingLoginRead

NotificationCategory = Literal[
    "todo_new", "todo_reminders", "todo_submissions", "fines", "submission_changes", "exports", "security_logins", "imports",
    "integrations", "platform_announcements", "claude_access", "setup_reminders",
]
# Kategorien in den Einstellungen (1.11): Katalog-Schlüssel (app/notifications/catalog.py), auch
# Pflichtmitteilungen mit festem Mail-Kanal und künftige Kategorien anderer Pakete.
PreferenceCategory = str


class NotificationPreferenceRead(BaseModel):
    category: PreferenceCategory
    # Kanal E-Mail (bisher der einzige)
    enabled: bool
    # Kanal «In hocX» (1.11)
    app_enabled: bool = True
    # Mail kommt immer (Pflichtmitteilung zu Konto und Sicherheit bzw. des Betreibers)
    mail_locked: bool = False
    # Kanal für diese Kategorie verfügbar (z. B. Speicher nur in der App)
    mail_available: bool = True
    app_available: bool = True


class NotificationPreferencesRead(BaseModel):
    preferences: list[NotificationPreferenceRead]
    # Ohne E-Mail-Adresse kommt nichts an - die Oberfläche weist darauf hin.
    has_email: bool
    email_enabled: bool


class NotificationPreferenceWrite(BaseModel):
    category: str = Field(min_length=1, max_length=40)
    # None: Kanal unverändert
    enabled: bool | None = None
    app_enabled: bool | None = None


class NotificationPreferencesWrite(BaseModel):
    preferences: list[NotificationPreferenceWrite] = Field(max_length=30)


# ── App-Benachrichtigungen (1.11, app/notifications/inbox.py) ─────────────


class InboxItemRead(BaseModel):
    id: str
    category: str
    kind: str
    subject_type: str
    subject_ref: str
    title: str
    params: dict
    count: int
    created_at: datetime
    updated_at: datetime
    read: bool
    resolved: bool


class InboxListRead(BaseModel):
    items: list[InboxItemRead]
    unread: int
    unread_by_category: dict[str, int]
    # Weitere ältere Einträge vorhanden (Seite «Mehr laden» mit before=<letzte id>)
    has_more: bool


class InboxSummaryRead(BaseModel):
    unread: int


class InboxReadState(BaseModel):
    read: bool


class InboxReadAll(BaseModel):
    categories: list[str] | None = Field(default=None, max_length=30)


class InboxSeen(BaseModel):
    subject_type: str = Field(min_length=1, max_length=40)
    subject_ref: str = Field(min_length=1, max_length=80)


# ── Konto (Phase 3): «Passwort vergessen» und Einladung ──────────────────


class PasswordResetAvailableRead(BaseModel):
    # Nur ob der Versand eingerichtet ist (Login-Seite blendet «Passwort vergessen» sonst aus).
    enabled: bool
    # Versand eingerichtet, aber gestört (notifications/delivery_status.py): Hinweis auf
    # «Passwort vergessen» und bei Einladungen. Plattformweiter Zustand, sagt nichts über Konten.
    disturbed: bool = False


class PasswordResetRequest(BaseModel):
    email: str = Field(min_length=1, max_length=320)


class AccountLinkToken(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class AccountLinkComplete(AccountLinkToken):
    password: str = Field(min_length=12, max_length=1024)


class AccountLinkPreviewRead(BaseModel):
    purpose: Literal["password_reset", "invite", "email_change", "login_confirm"]
    display_name: str
    # email_change: die neue Adresse (an die der Link ging)
    email: str
    tenant_name: str
    # Nur für die Person mit dem Link (1.10): False, wenn die Adresse auf hocX schon einen Login hat
    email_available: bool = True


class AccountLinkConfirmRead(BaseModel):
    # email_change_held (1.13): bestätigt, wirksam erst ab effective_at (Konto ohne zweiten Faktor)
    purpose: Literal["email_change", "email_change_held", "login_confirm"]
    email: str
    effective_at: datetime | None = None


class EmailChangeVetoRead(BaseModel):
    """«Das war ich nicht» (1.13): Änderung abgebrochen bzw. schon wirksam (nur Sitzungen beendet)."""
    result: Literal["cancelled", "already_applied"]


class AccountLinkCompleteRead(BaseModel):
    purpose: Literal["password_reset", "invite"]
    # Erstlogin über Einladung: Login-Ticket für den zweiten Faktor (None, wenn das Konto schon
    # einen Faktor hat - dann normaler Login) und ob MFA Pflicht ist (account_requires_mfa).
    mfa: MfaPendingLoginRead | None = None
    mfa_required: bool | None = None
