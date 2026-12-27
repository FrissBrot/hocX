# GENERATED FILE - do not edit by hand. Source of truth: permissions/features.json (repo root).
# Regenerate with: python3 scripts/sync-feature-catalog.py
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class F(StrEnum):
    FINANCE = "finance"
    ABGABEBOX = "abgabebox"
    CUSTOM_DOMAIN = "custom_domain"
    VERIFY_DOMAIN = "verify_domain"
    TASK_PACKAGES = "task_packages"
    CUSTOM_ROLES = "custom_roles"
    PHOTO_SHARING = "photo_sharing"
    DOCUMENT_DESIGNER = "document_designer"
    FINES = "fines"
    TODO_FINES = "todo_fines"
    ACCOUNTING = "accounting"
    PROJECTS = "projects"
    PROJECT_BILLING = "project_billing"
    TIME_TRACKING = "time_tracking"
    BUSINESS_PARTNERS = "business_partners"
    INVOICING = "invoicing"
    CLAUDE_ACCESS = "claude_access"
    ASSISTANT = "assistant"


@dataclass(frozen=True)
class FeatureDef:
    module: str
    downgrade: str
    read_permissions: frozenset[str]
    requires: tuple[str, ...]


# Produktmodule in fester Reihenfolge (docs/PRODUCT_MODULE_ARCHITECTURE.md)
MODULES: tuple[str, ...] = ("meetings", "people", "projects", "documents", "finance", "media", "submissions", "administration", )

FEATURES: dict[F, FeatureDef] = {
    F.FINANCE: FeatureDef(module="finance", downgrade="read_only", read_permissions=frozenset({"finances.read"}), requires=()),
    F.ABGABEBOX: FeatureDef(module="submissions", downgrade="read_only", read_permissions=frozenset({"submissions.read"}), requires=()),
    F.CUSTOM_DOMAIN: FeatureDef(module="administration", downgrade="blocked", read_permissions=frozenset(), requires=()),
    F.VERIFY_DOMAIN: FeatureDef(module="documents", downgrade="blocked", read_permissions=frozenset(), requires=()),
    F.TASK_PACKAGES: FeatureDef(module="meetings", downgrade="read_only", read_permissions=frozenset(), requires=()),
    F.CUSTOM_ROLES: FeatureDef(module="people", downgrade="read_only", read_permissions=frozenset(), requires=()),
    F.PHOTO_SHARING: FeatureDef(module="media", downgrade="read_only", read_permissions=frozenset(), requires=()),
    F.DOCUMENT_DESIGNER: FeatureDef(module="documents", downgrade="read_only", read_permissions=frozenset(), requires=()),
    F.FINES: FeatureDef(module="finance", downgrade="read_only", read_permissions=frozenset({"finances.read"}), requires=("finance", )),
    F.TODO_FINES: FeatureDef(module="finance", downgrade="read_only", read_permissions=frozenset({"finances.read"}), requires=("finance", "fines", )),
    F.ACCOUNTING: FeatureDef(module="finance", downgrade="read_only", read_permissions=frozenset({"finances.read"}), requires=("finance", )),
    F.PROJECTS: FeatureDef(module="projects", downgrade="read_only", read_permissions=frozenset({"projects.read"}), requires=()),
    F.PROJECT_BILLING: FeatureDef(module="projects", downgrade="read_only", read_permissions=frozenset({"projects.read"}), requires=("projects", "invoicing", )),
    F.TIME_TRACKING: FeatureDef(module="projects", downgrade="read_only", read_permissions=frozenset({"time.track", "time.approve", "time.read_all"}), requires=("projects", )),
    F.BUSINESS_PARTNERS: FeatureDef(module="finance", downgrade="read_only", read_permissions=frozenset({"partners.read"}), requires=()),
    F.INVOICING: FeatureDef(module="finance", downgrade="read_only", read_permissions=frozenset({"finances.read"}), requires=("finance", )),
    F.CLAUDE_ACCESS: FeatureDef(module="administration", downgrade="blocked", read_permissions=frozenset(), requires=()),
    F.ASSISTANT: FeatureDef(module="administration", downgrade="blocked", read_permissions=frozenset(), requires=()),
}
