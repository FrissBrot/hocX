# GENERATED FILE - do not edit by hand. Source of truth: permissions/catalog.json (repo root).
# Regenerate with: python3 scripts/sync-permission-catalog.py
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class P(StrEnum):
    MEETINGS_READ = "meetings.read"
    MEETINGS_READ_DRAFTS = "meetings.read_drafts"
    MEETINGS_EDIT = "meetings.edit"
    MEETINGS_APPROVE = "meetings.approve"
    ATTENDANCE_MANAGE = "attendance.manage"
    TODOS_COMPLETE_OWN = "todos.complete_own"
    TODOS_READ_ALL = "todos.read_all"
    TEMPLATES_EDIT = "templates.edit"
    TEMPLATES_MANAGE = "templates.manage"
    PARTICIPANTS_READ = "participants.read"
    PARTICIPANTS_CONTACTS = "participants.contacts"
    PARTICIPANTS_MANAGE = "participants.manage"
    PARTICIPANTS_CONTACT_DETAILS = "participants.contact_details"
    PARTICIPANTS_EXPORT = "participants.export"
    FINANCES_READ = "finances.read"
    FINANCES_MANAGE = "finances.manage"
    FINANCES_CLOSE = "finances.close"
    EXPENSES_SUBMIT = "expenses.submit"
    EXPENSES_DECIDE = "expenses.decide"
    FINES_MANAGE = "fines.manage"
    PARTNERS_READ = "partners.read"
    PARTNERS_MANAGE = "partners.manage"
    PROJECTS_READ = "projects.read"
    PROJECTS_MANAGE = "projects.manage"
    TIME_TRACK = "time.track"
    TIME_APPROVE = "time.approve"
    TIME_READ_ALL = "time.read_all"
    TIME_MANAGE = "time.manage"
    BILLING_MANAGE = "billing.manage"
    REPORTS_PERSONAL = "reports.personal"
    FILES_READ = "files.read"
    FILES_MANAGE = "files.manage"
    FILES_IMPORT = "files.import"
    PHOTOS_READ = "photos.read"
    PHOTOS_MANAGE = "photos.manage"
    TIME_MARKERS_MANAGE = "time_markers.manage"
    SHARING_PUBLIC = "sharing.public"
    SUBMISSIONS_READ = "submissions.read"
    SUBMISSIONS_REVIEW = "submissions.review"
    SUBMISSIONS_MANAGE = "submissions.manage"
    SETTINGS_MANAGE = "settings.manage"
    INTEGRATIONS_MANAGE = "integrations.manage"
    ACTIVITY_READ = "activity.read"
    SECURITY_READ = "security.read"
    ACCESS_MANAGE = "access.manage"
    READING_CIRCLES_MANAGE = "reading_circles.manage"
    DATA_EXPORT = "data.export"
    HISTORY_EDIT = "history.edit"
    ASSISTANT_USE = "assistant.use"
    ASSISTANT_DATA = "assistant.data"


@dataclass(frozen=True)
class PermissionDef:
    area: str
    feature: str | None
    requires_mfa: bool
    implies: tuple[P, ...]
    # Mögliche Reichweiten ("all" zuerst = Standard); leer = Recht ohne Reichweite (immer alle).
    scopes: tuple[str, ...] = ()
    # Passkey-Pflicht (1.15, app/core/passkey_policy.py): Anmeldung nur mit Passkey
    requires_passkey: bool = False


AREAS: tuple[str, ...] = ("meetings", "templates", "participants", "finances", "projects", "reports", "files", "submissions", "administration",)

CATALOG: dict[P, PermissionDef] = {
    P.MEETINGS_READ: PermissionDef(area="meetings", feature=None, requires_mfa=False, implies=()),
    P.MEETINGS_READ_DRAFTS: PermissionDef(area="meetings", feature=None, requires_mfa=False, implies=(P.MEETINGS_READ,)),
    P.MEETINGS_EDIT: PermissionDef(area="meetings", feature=None, requires_mfa=False, implies=(P.MEETINGS_READ_DRAFTS,)),
    P.MEETINGS_APPROVE: PermissionDef(area="meetings", feature=None, requires_mfa=False, implies=(P.MEETINGS_READ_DRAFTS,)),
    P.ATTENDANCE_MANAGE: PermissionDef(area="meetings", feature=None, requires_mfa=False, implies=(P.MEETINGS_READ,)),
    P.TODOS_COMPLETE_OWN: PermissionDef(area="meetings", feature=None, requires_mfa=False, implies=()),
    P.TODOS_READ_ALL: PermissionDef(area="meetings", feature=None, requires_mfa=False, implies=()),
    P.TEMPLATES_EDIT: PermissionDef(area="templates", feature=None, requires_mfa=False, implies=(P.MEETINGS_READ,)),
    P.TEMPLATES_MANAGE: PermissionDef(area="templates", feature=None, requires_mfa=False, implies=(P.TEMPLATES_EDIT,)),
    P.PARTICIPANTS_READ: PermissionDef(area="participants", feature=None, requires_mfa=False, implies=()),
    P.PARTICIPANTS_CONTACTS: PermissionDef(area="participants", feature=None, requires_mfa=False, implies=(P.PARTICIPANTS_READ,)),
    P.PARTICIPANTS_MANAGE: PermissionDef(area="participants", feature=None, requires_mfa=False, implies=(P.PARTICIPANTS_CONTACTS,)),
    P.PARTICIPANTS_CONTACT_DETAILS: PermissionDef(area="participants", feature=None, requires_mfa=True, implies=(P.PARTICIPANTS_READ,), requires_passkey=True),
    P.PARTICIPANTS_EXPORT: PermissionDef(area="participants", feature=None, requires_mfa=True, implies=(P.PARTICIPANTS_READ,), requires_passkey=True),
    P.FINANCES_READ: PermissionDef(area="finances", feature="finance", requires_mfa=False, implies=()),
    P.FINANCES_MANAGE: PermissionDef(area="finances", feature="finance", requires_mfa=False, implies=(P.FINANCES_READ,)),
    P.FINANCES_CLOSE: PermissionDef(area="finances", feature="accounting", requires_mfa=True, implies=(P.FINANCES_READ,), requires_passkey=True),
    P.EXPENSES_SUBMIT: PermissionDef(area="finances", feature="finance", requires_mfa=False, implies=()),
    P.EXPENSES_DECIDE: PermissionDef(area="finances", feature="finance", requires_mfa=False, implies=(P.FINANCES_READ,)),
    P.FINES_MANAGE: PermissionDef(area="finances", feature="fines", requires_mfa=False, implies=(P.FINANCES_READ,)),
    P.PARTNERS_READ: PermissionDef(area="finances", feature="business_partners", requires_mfa=False, implies=()),
    P.PARTNERS_MANAGE: PermissionDef(area="finances", feature="business_partners", requires_mfa=False, implies=(P.PARTNERS_READ,)),
    P.PROJECTS_READ: PermissionDef(area="projects", feature="projects", requires_mfa=False, implies=()),
    P.PROJECTS_MANAGE: PermissionDef(area="projects", feature="projects", requires_mfa=False, implies=(P.PROJECTS_READ,)),
    P.TIME_TRACK: PermissionDef(area="projects", feature="time_tracking", requires_mfa=False, implies=(P.PROJECTS_READ,)),
    P.TIME_APPROVE: PermissionDef(area="projects", feature="time_tracking", requires_mfa=False, implies=(P.PROJECTS_READ,)),
    P.TIME_READ_ALL: PermissionDef(area="projects", feature="time_tracking", requires_mfa=True, implies=(P.PROJECTS_READ,), requires_passkey=True),
    P.TIME_MANAGE: PermissionDef(area="projects", feature="time_tracking", requires_mfa=True, implies=(), requires_passkey=True),
    P.BILLING_MANAGE: PermissionDef(area="projects", feature="project_billing", requires_mfa=False, implies=(P.PROJECTS_READ,)),
    P.REPORTS_PERSONAL: PermissionDef(area="reports", feature=None, requires_mfa=False, implies=()),
    P.FILES_READ: PermissionDef(area="files", feature=None, requires_mfa=False, implies=()),
    P.FILES_MANAGE: PermissionDef(area="files", feature=None, requires_mfa=False, implies=(P.FILES_READ,)),
    P.FILES_IMPORT: PermissionDef(area="files", feature=None, requires_mfa=False, implies=()),
    P.PHOTOS_READ: PermissionDef(area="files", feature=None, requires_mfa=False, implies=()),
    P.PHOTOS_MANAGE: PermissionDef(area="files", feature=None, requires_mfa=False, implies=(P.PHOTOS_READ,)),
    P.TIME_MARKERS_MANAGE: PermissionDef(area="files", feature=None, requires_mfa=False, implies=(P.PHOTOS_READ,)),
    P.SHARING_PUBLIC: PermissionDef(area="files", feature=None, requires_mfa=False, implies=()),
    P.SUBMISSIONS_READ: PermissionDef(area="submissions", feature="abgabebox", requires_mfa=False, implies=(), scopes=("all", "assigned",)),
    P.SUBMISSIONS_REVIEW: PermissionDef(area="submissions", feature="abgabebox", requires_mfa=False, implies=(P.SUBMISSIONS_READ,), scopes=("all", "assigned",)),
    P.SUBMISSIONS_MANAGE: PermissionDef(area="submissions", feature="abgabebox", requires_mfa=False, implies=(P.SUBMISSIONS_READ,)),
    P.SETTINGS_MANAGE: PermissionDef(area="administration", feature=None, requires_mfa=True, implies=(), requires_passkey=True),
    P.INTEGRATIONS_MANAGE: PermissionDef(area="administration", feature=None, requires_mfa=True, implies=(), requires_passkey=True),
    P.ACTIVITY_READ: PermissionDef(area="administration", feature=None, requires_mfa=True, implies=(), requires_passkey=True),
    P.SECURITY_READ: PermissionDef(area="administration", feature=None, requires_mfa=True, implies=(), requires_passkey=True),
    P.ACCESS_MANAGE: PermissionDef(area="administration", feature=None, requires_mfa=True, implies=(), requires_passkey=True),
    P.READING_CIRCLES_MANAGE: PermissionDef(area="administration", feature=None, requires_mfa=True, implies=(), requires_passkey=True),
    P.DATA_EXPORT: PermissionDef(area="administration", feature=None, requires_mfa=True, implies=(), requires_passkey=True),
    P.HISTORY_EDIT: PermissionDef(area="administration", feature=None, requires_mfa=True, implies=(), requires_passkey=True),
    P.ASSISTANT_USE: PermissionDef(area="administration", feature="assistant", requires_mfa=False, implies=()),
    P.ASSISTANT_DATA: PermissionDef(area="administration", feature="assistant", requires_mfa=False, implies=()),
}

# Rechte mit Reichweite (alle | zugewiesene), siehe docs/permissions-plan.md, Phase 4.
SCOPED_PERMISSIONS: frozenset[P] = frozenset(key for key, definition in CATALOG.items() if definition.scopes)

# Standardrollen je Mandant (tenant_role.system_key). "admin" hat immer alle Permissions, auch
# künftig neu hinzukommende - beim Laden ausgewertet, nicht über tenant_role_permission.
SYSTEM_ROLE_KEYS: tuple[str, ...] = ('admin', 'president', 'writer', 'kassier', 'reader')
SYSTEM_ROLE_PERMISSIONS: dict[str, frozenset[P]] = {
    "admin": frozenset(P),
    "president": frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.MEETINGS_APPROVE, P.TODOS_COMPLETE_OWN, P.TODOS_READ_ALL, P.PARTICIPANTS_READ, P.PARTICIPANTS_CONTACTS, P.FINANCES_READ, P.REPORTS_PERSONAL, P.FILES_READ, P.PHOTOS_READ, P.SUBMISSIONS_READ, P.ASSISTANT_USE, P.ASSISTANT_DATA, P.ATTENDANCE_MANAGE, P.PARTNERS_READ, P.PROJECTS_READ, P.PROJECTS_MANAGE, P.TIME_TRACK, P.TIME_APPROVE, P.TIME_READ_ALL, P.TIME_MANAGE, P.BILLING_MANAGE, P.EXPENSES_SUBMIT}),
    "writer": frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.MEETINGS_EDIT, P.MEETINGS_APPROVE, P.TODOS_COMPLETE_OWN, P.TEMPLATES_EDIT, P.PARTICIPANTS_READ, P.PARTICIPANTS_CONTACTS, P.PARTICIPANTS_MANAGE, P.FINANCES_READ, P.REPORTS_PERSONAL, P.FILES_READ, P.FILES_MANAGE, P.PHOTOS_READ, P.PHOTOS_MANAGE, P.TIME_MARKERS_MANAGE, P.SHARING_PUBLIC, P.SUBMISSIONS_READ, P.SUBMISSIONS_REVIEW, P.SUBMISSIONS_MANAGE, P.ASSISTANT_USE, P.ASSISTANT_DATA, P.ATTENDANCE_MANAGE, P.PROJECTS_READ, P.PROJECTS_MANAGE, P.TIME_TRACK, P.TIME_APPROVE, P.EXPENSES_SUBMIT}),
    "kassier": frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.TODOS_COMPLETE_OWN, P.FINANCES_READ, P.FINANCES_MANAGE, P.FINES_MANAGE, P.REPORTS_PERSONAL, P.SUBMISSIONS_READ, P.ASSISTANT_USE, P.ASSISTANT_DATA, P.PARTNERS_READ, P.PARTNERS_MANAGE, P.PARTICIPANTS_READ, P.PARTICIPANTS_CONTACT_DETAILS, P.PROJECTS_READ, P.BILLING_MANAGE, P.EXPENSES_SUBMIT, P.EXPENSES_DECIDE}),
    "reader": frozenset({P.MEETINGS_READ, P.TODOS_COMPLETE_OWN, P.ASSISTANT_USE, P.ASSISTANT_DATA, P.PROJECTS_READ, P.EXPENSES_SUBMIT}),
}

# Klassifizierung (1.15, K1; Wirkung in app/services/content_access.py): Stufen als Zahl
# (0 öffentlich, 1 intern, 2 vertraulich, 3 streng vertraulich = nur Vault).
CLASSIFICATION_LEVELS: tuple[str, ...] = ('public', 'internal', 'confidential', 'strictly_confidential')
CLASSIFICATION_DEFAULT: int = 1
# Höchste Stufe in normalen Tabellen (CHECK); darüber nur im Vault.
CLASSIFICATION_MAX_STORED: int = 2
# Ab dieser Stufe nur mit MFA-Nachweis der Sitzung; Rollen mit dieser Höchststufe verlangen MFA.
CLASSIFICATION_MFA_FROM: int = 2
# Kanal -> Obergrenze; None = Rollen-Höchststufe (nur app).
CLASSIFICATION_CHANNEL_CAPS: dict[str, int | None] = {
    "app": None,
    "public": 0,
    "connector": 1,
    "assistant": 1,
    "mail": 1,
    "feed": 1,
    "share": 1,
    "system": 2,
}
# Höchststufe je Standardrolle (tenant_role.max_classification beim Anlegen/Migrieren).
SYSTEM_ROLE_MAX_CLASSIFICATION: dict[str, int] = {
    "admin": 2,
    "president": 2,
    "writer": 1,
    "kassier": 2,
    "reader": 1,
}
