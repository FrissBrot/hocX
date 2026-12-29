"""Klassifizierung - Fundament (hocX 1.15, Paket K1).

Modell und Katalog, Clearance je Kanal (content_access), MFA-Pflicht als Folge der Rollen-
Höchststufe, Standardrollen inkl. «Präsident», Schutzregel 1 für Höchststufen, Organisations-
einstellung + Ausnahme je Vorlage, Fremd-Mandant. Der deploy-nahe Migrationstest steht in
test_migration_1020_classification_foundation.py.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import classification as classification_routes
from app.api.routes import templates as template_routes
from app.core.mfa_policy import account_requires_mfa, role_requires_mfa_for_level
from app.core.permissions import P, SYSTEM_ROLE_KEYS, SYSTEM_ROLE_PERMISSIONS
from app.core.permissions_generated import CLASSIFICATION_CHANNEL_CAPS, SYSTEM_ROLE_MAX_CLASSIFICATION
from app.core.security import build_current_user
from app.models import TenantRole, TenantRolePermission
from app.models.entities import Protocol, StoredFile
from app.schemas.classification import ClassificationPolicyUpdate
from app.schemas.role import RoleCreate, RoleUpdate
from app.schemas.template import TemplateUpdate
from app.services import content_access, role_service
from app.services.content_access import Clearance, clearance_for, content_minimum, effective_level
from tests.factories import (
    confirmed,
    make_app_user,
    make_current_user,
    make_protocol,
    make_template,
    make_tenant,
    unconfirmed,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
CATALOG_CANDIDATES = (BACKEND_ROOT.parent / "permissions/catalog.json", Path("/repo/permissions/catalog.json"))


# Geschäftspartner-Rechte kamen mit 1970_business_partner dazu (Vergleich in test_migration_1970_business_partner.py)
# Projekt-Rechte kamen mit 2000_project_core dazu (Vergleich in test_migration_2000_project_core.py)
# Zeit-Rechte kamen mit 2010_time_tracking dazu (Vergleich in test_time_tracking.py)
PARTNER_KEYS = {"partners.read", "partners.manage", "projects.read", "projects.manage", "time.track", "time.approve", "time.read_all", "time.manage"}
# Kassier/Leser: 2030_kassier_reader_rights (Vergleich in test_migration_2030_kassier_reader_rights.py)
LATER_2030 = {"kassier": {"participants.read", "participants.contact_details", "projects.read", "billing.manage"}, "reader": {"projects.read"},
              "president": {"billing.manage"}}  # 2030_kassier_reader_rights, 2390_project_billing (billing.manage)

# 3070_expense_claim (1.20 K13): Auslagen einreichen für alle Standardrollen, freigeben für die Kasse
for _role, _keys in {"president": {"expenses.submit"}, "writer": {"expenses.submit"}, "kassier": {"expenses.submit", "expenses.decide"},
                     "reader": {"expenses.submit"}}.items():
    LATER_2030[_role] = LATER_2030.get(_role, set()) | _keys


def _migration():
    spec = importlib.util.spec_from_file_location("migration_1020", BACKEND_ROOT / "alembic/versions/1020_classification_foundation.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── Katalog und Migration ────────────────────────────────────────────────────────────────────


def test_catalog_levels_channels_and_role_levels():
    assert content_access.PUBLIC == 0 and content_access.INTERNAL == 1 and content_access.CONFIDENTIAL == 2
    assert content_access.STRICTLY_CONFIDENTIAL == 3 and content_access.MAX_STORED_LEVEL == 2
    assert CLASSIFICATION_CHANNEL_CAPS == {"app": None, "public": 0, "connector": 1, "assistant": 1, "mail": 1, "feed": 1, "share": 1, "system": 2}
    # Entscheid 10.12.2026: Admin, Präsident, Kassier bis vertraulich; Schreiber/Leser bis intern
    assert SYSTEM_ROLE_MAX_CLASSIFICATION == {"admin": 2, "president": 2, "writer": 1, "kassier": 2, "reader": 1}
    assert "president" in SYSTEM_ROLE_KEYS


def test_migration_matches_generated_catalog():
    migration = _migration()
    assert migration.SYSTEM_ROLE_MAX == SYSTEM_ROLE_MAX_CLASSIFICATION
    # Spätere Migrationen ergänzen Standardrollen (1200: attendance.manage); die aktuelle Seed-Funktion
    # prüft test_event_attendance_migration_matches_generated_catalog
    later = {"writer": {"attendance.manage"}, "president": {"attendance.manage"}}
    for role, keys in migration.SYSTEM_ROLES.items():
        # assistant.use (1170), attendance.manage (1200) und assistant.data (1620) kamen später dazu, eigene Vergleiche dort
        assert set(keys) == {key.value for key in SYSTEM_ROLE_PERMISSIONS[role]} - later.get(role, set()) - {"assistant.use", "assistant.data"} - PARTNER_KEYS - LATER_2030.get(role, set()), role
    assert set(migration.CLASSIFIED_TABLES) == {
        "protocol", "template", "stored_file", "document_export", "event", "photo_album", "submission_assignment",
    }


def test_migration_matches_the_catalog_file_when_available():
    path = next((candidate for candidate in CATALOG_CANDIDATES if candidate.exists()), None)
    if path is None:
        return
    catalog = {role["key"]: role for role in json.loads(path.read_text(encoding="utf-8"))["system_roles"]}
    migration = _migration()
    for role, level in migration.SYSTEM_ROLE_MAX.items():
        assert catalog[role]["max_classification"] == level, role


def test_president_has_no_administration_rights():
    """Der Präsident verwaltet weder Zugriff noch Einstellungen; MFA kommt allein aus der Höchststufe."""
    rights = {key.value for key in SYSTEM_ROLE_PERMISSIONS["president"]}
    assert not {"access.manage", "settings.manage", "data.export", "finances.manage", "meetings.edit"} & rights
    assert {"meetings.read", "meetings.approve", "finances.read", "reports.personal"} <= rights


# ── Modell: wirksame Stufe, Mindeststufe aus dem Inhalt ──────────────────────────────────────


def test_effective_level_is_the_maximum():
    assert effective_level(1, 0) == 1
    assert effective_level(1, 2) == 2
    assert effective_level(0, 0) == 0
    assert effective_level(None, None) == 1


def test_content_minimum_and_exception():
    sensitive = [content_access.INTERNAL, content_access.CONFIDENTIAL]
    assert content_minimum(sensitive, tenant_allows_internal=False, template_allows_internal=False) == 2
    # Ausnahme nur, wenn Organisation UND Vorlage sie erlauben
    assert content_minimum(sensitive, tenant_allows_internal=True, template_allows_internal=False) == 2
    assert content_minimum(sensitive, tenant_allows_internal=False, template_allows_internal=True) == 2
    assert content_minimum(sensitive, tenant_allows_internal=True, template_allows_internal=True) == 1
    # Streng vertraulich bleibt immer streng vertraulich
    assert content_minimum([3, 1], tenant_allows_internal=True, template_allows_internal=True) == 3
    assert content_minimum([], tenant_allows_internal=False, template_allows_internal=False) == 0


def test_new_objects_default_to_internal(db):
    tenant = make_tenant(db, "Stufen")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    db.flush()
    db.refresh(template)
    assert (template.classification, template.classification_min, template.sensitive_content_internal) == (1, 0, False)
    db.refresh(protocol)
    assert effective_level(protocol.classification, protocol.classification_min) == 1
    db.refresh(tenant)
    assert tenant.classification_sensitive_internal_allowed is False


def test_database_rejects_strictly_confidential_in_normal_tables(db):
    from sqlalchemy.exc import IntegrityError

    tenant = make_tenant(db, "Vault")
    template = make_template(db, tenant.id)
    savepoint = db.begin_nested()
    template.classification = 3
    with pytest.raises(IntegrityError):
        db.flush()
    savepoint.rollback()


# ── Clearance je Kanal ───────────────────────────────────────────────────────────────────────


def _user(tenant_id: int, level: int, *, mfa: bool = True):
    user = make_current_user(tenant_id, max_classification=level)
    user.mfa_verified = mfa
    return user


@pytest.mark.parametrize(
    ("channel", "role_level", "mfa", "expected"),
    [
        ("app", 2, True, 2),
        ("app", 2, False, 1),  # vertraulich nur mit MFA-Nachweis der Sitzung
        ("app", 1, False, 1),
        ("app", 0, True, 0),
        ("connector", 2, True, 1),
        ("connector", 0, True, 0),  # Kanal-Obergrenze nie über der Rolle
        ("assistant", 2, True, 1),  # KI-Assistent (1.17): eigener Kanal, höchstens intern
        ("assistant", 0, True, 0),
        ("mail", 2, True, 1),
        ("feed", 2, True, 1),
        ("public", 2, True, 0),
        ("share", 2, True, 1),  # geteilte Links: bis intern, nie vertraulich (K4)
    ],
)
def test_clearance_per_channel(channel, role_level, mfa, expected):
    clearance = clearance_for(_user(7, role_level, mfa=mfa), channel)
    assert clearance.max_level == expected
    # Kanal public: nur Veröffentlichtes (K9) - andere Kanäle kennen «veröffentlicht» nicht
    assert clearance.can_see(expected, tenant_id=7, published=True)
    assert clearance.can_see(expected, tenant_id=7) is (channel != "public")
    assert not clearance.can_see(expected + 1, tenant_id=7, published=True)


def test_clearance_reports_missing_mfa_only_in_the_app():
    assert clearance_for(_user(7, 2, mfa=False), "app").mfa_missing is True
    assert clearance_for(_user(7, 2, mfa=True), "app").mfa_missing is False
    assert clearance_for(_user(7, 2, mfa=False), "connector").mfa_missing is False


def test_clearance_without_person_and_system_channel():
    assert clearance_for(None, "app").max_level < 0
    assert not clearance_for(None, "app").can_see(0, tenant_id=1)
    with pytest.raises(ValueError):
        clearance_for(_user(7, 2), "system")
    with pytest.raises(ValueError):
        clearance_for(_user(7, 2), "intranet")  # type: ignore[arg-type]
    assert Clearance.system(7).max_level == 2
    assert Clearance.public(7).max_level == 0


def test_clearance_never_sees_a_foreign_tenant():
    clearance = clearance_for(_user(7, 2), "app")
    assert not clearance.can_see(0, tenant_id=8)

    class Obj:
        tenant_id = 8
        classification = 0
        classification_min = 0

    assert not clearance.can_see_object(Obj())
    Obj.tenant_id = None
    assert not clearance.can_see_object(Obj())  # ohne Mandant: fail-closed
    Obj.tenant_id = 7
    assert clearance.can_see_object(Obj())


def test_clearance_sql_matches_single_check(db):
    """Liste (SQL) und Einzelprüfung nach derselben Regel - inklusive Fremd-Mandant."""
    tenant = make_tenant(db, "Liste")
    other = make_tenant(db, "Fremd")
    template = make_template(db, tenant.id)
    template.classification_min = 2
    foreign = make_template(db, other.id)
    foreign.classification = 0
    plain = make_template(db, tenant.id, name="Intern")
    db.flush()
    from app.models.entities import Template

    for level in (0, 1, 2):
        clearance = clearance_for(_user(tenant.id, level), "app")
        visible = set(db.scalars(select(Template.id).where(Template.id.in_([template.id, foreign.id, plain.id]), clearance.allows(Template))))
        expected = {row.id for row in (template, foreign, plain) if clearance.can_see_object(row)}
        assert visible == expected
        assert foreign.id not in visible


# ── Rollen, MFA-Pflicht ──────────────────────────────────────────────────────────────────────


def _role(db, tenant_id: int, key: str) -> TenantRole:
    return db.scalar(select(TenantRole).where(TenantRole.tenant_id == tenant_id, TenantRole.system_key == key))


def test_new_tenant_gets_five_standard_roles_with_levels(db):
    tenant = make_tenant(db, "Neu", legacy_reader=False)
    for key, level in SYSTEM_ROLE_MAX_CLASSIFICATION.items():
        assert _role(db, tenant.id, key).max_classification == level, key
    president = _role(db, tenant.id, "president")
    keys = set(db.scalars(select(TenantRolePermission.permission_key).where(TenantRolePermission.role_id == president.id)))
    assert keys == {key.value for key in SYSTEM_ROLE_PERMISSIONS["president"]}


def test_level_from_roles_and_mfa_obligation(db):
    tenant = make_tenant(db, "MFA")
    kassier = make_app_user(db, email="kasse@example.com", tenant_id=tenant.id, role_code="kassier")
    president = make_app_user(db, email="praesidium@example.com", tenant_id=tenant.id, role_code="president")
    reader = make_app_user(db, email="leser@example.com", tenant_id=tenant.id, role_code="reader")
    writer = make_app_user(db, email="schreiber@example.com", tenant_id=tenant.id, role_code="writer")

    for account, level, mfa in ((kassier, 2, True), (president, 2, True), (reader, 1, False), (writer, 1, False)):
        current = build_current_user(db, account)
        assert current.max_classification == level
        assert current.role_requires_mfa is mfa
        assert account_requires_mfa(db, account.id) is mfa

    assert role_requires_mfa_for_level(2) and not role_requires_mfa_for_level(1) and not role_requires_mfa_for_level(None)


def test_raising_a_role_to_confidential_makes_it_mfa_bound(db):
    tenant = make_tenant(db, "Heben")
    admin = make_app_user(db, email="admin@example.com", tenant_id=tenant.id, role_code="admin")
    reader = make_app_user(db, email="leser2@example.com", tenant_id=tenant.id, role_code="reader")
    actor = build_current_user(db, admin, mfa_verified=True)
    role = _role(db, tenant.id, "reader")

    role_service.update_role(db, actor, role, RoleUpdate(max_classification=2))
    db.flush()
    assert account_requires_mfa(db, reader.id) is True
    assert role_service.read_role(db, role).mfa_required_by_classification is True

    role_service.update_role(db, actor, role, RoleUpdate(max_classification=1))
    db.flush()
    assert account_requires_mfa(db, reader.id) is False


def test_actor_cannot_grant_a_level_above_its_own(db):
    tenant = make_tenant(db, "Schutzregel")
    manager_permissions = frozenset({"access.manage", "meetings.read"})
    actor = make_current_user(tenant.id, permissions=manager_permissions, max_classification=1)

    with pytest.raises(HTTPException) as exc_info:
        role_service.create_role(db, actor, RoleCreate(name="Geheim", permissions=["meetings.read"], max_classification=2))
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail["code"] == "classification_not_held"

    role = role_service.create_role(db, actor, RoleCreate(name="Offen", permissions=["meetings.read"], max_classification=1))
    with pytest.raises(HTTPException):
        role_service.update_role(db, actor, role, RoleUpdate(max_classification=2))

    # Konto mit vertraulicher Rolle verwalten bzw. die Rolle vergeben: ebenfalls nicht
    president = make_app_user(db, email="p@example.com", tenant_id=tenant.id, role_code="reader")
    with pytest.raises(HTTPException) as assign_exc:
        role_service.set_user_roles(db, actor, president, [_role(db, tenant.id, "president")])
    assert assign_exc.value.status_code == 403


def test_lowering_a_confidential_role_needs_confirmation(db):
    from app.api.routes import roles as role_routes

    tenant = make_tenant(db, "Senken")
    admin = make_app_user(db, email="admin2@example.com", tenant_id=tenant.id, role_code="admin")
    actor = build_current_user(db, admin, mfa_verified=True)
    from datetime import UTC, datetime

    actor.auth_time = datetime.now(UTC)
    kassier = _role(db, tenant.id, "kassier")
    with pytest.raises(HTTPException) as exc_info:
        role_routes.update_role(kassier.public_id, RoleUpdate(max_classification=1), db=db, user=actor, confirmation=unconfirmed("tenant.security_policy"))
    assert exc_info.value.status_code in (401, 403, 428)
    db.refresh(kassier)
    assert kassier.max_classification == 2


# ── Organisationseinstellung und Ausnahme je Vorlage ─────────────────────────────────────────


def test_policy_and_template_exception(db):
    tenant = make_tenant(db, "Ausnahme")
    template = make_template(db, tenant.id)
    admin = make_current_user(tenant.id, role="admin")

    assert classification_routes.get_classification_policy(db=db, user=admin).sensitive_internal_allowed is False

    # Vorlage darf die Ausnahme nicht nutzen, solange die Organisation sie nicht erlaubt
    with pytest.raises(HTTPException) as exc_info:
        template_routes.patch_template(template.public_id, TemplateUpdate(sensitive_content_internal=True), db=db, user=admin)
    assert exc_info.value.status_code == 409

    # Erlauben schwächt den Schutz: ohne Bestätigung im Vorgang abgelehnt
    with pytest.raises(HTTPException):
        classification_routes.put_classification_policy(
            ClassificationPolicyUpdate(sensitive_internal_allowed=True), db=db, user=admin, confirmation=unconfirmed("tenant.security_policy"),
        )
    result = classification_routes.put_classification_policy(
        ClassificationPolicyUpdate(sensitive_internal_allowed=True), db=db, user=admin, confirmation=confirmed("tenant.security_policy"),
    )
    assert result.sensitive_internal_allowed is True
    assert result.levels == ["public", "internal", "confidential", "strictly_confidential"]

    # Je Vorlage: Bestätigung im Vorgang und Höchststufe «vertraulich» nötig (Security-Review K1)
    with pytest.raises(HTTPException):
        template_routes.patch_template(template.public_id, TemplateUpdate(sensitive_content_internal=True), db=db, user=admin,
                                       confirmation=unconfirmed("tenant.security_policy"))
    designer = make_current_user(tenant.id, permissions=frozenset({"templates.manage", "templates.edit", "meetings.read"}), max_classification=1)
    with pytest.raises(HTTPException) as level_exc:
        template_routes.patch_template(template.public_id, TemplateUpdate(sensitive_content_internal=True), db=db, user=designer,
                                       confirmation=confirmed("tenant.security_policy"))
    assert level_exc.value.status_code == 403
    updated = template_routes.patch_template(template.public_id, TemplateUpdate(sensitive_content_internal=True), db=db, user=admin,
                                             confirmation=confirmed("tenant.security_policy"))
    assert updated.sensitive_content_internal is True

    # Zurücknehmen braucht keine Bestätigung und setzt die Ausnahme aller Vorlagen zurück
    result = classification_routes.put_classification_policy(
        ClassificationPolicyUpdate(sensitive_internal_allowed=False), db=db, user=admin, confirmation=unconfirmed("tenant.security_policy"),
    )
    assert result.sensitive_internal_allowed is False
    db.refresh(template)
    assert template.sensitive_content_internal is False


def test_policy_cannot_be_loosened_by_an_internal_level_role(db):
    tenant = make_tenant(db, "Einstellungen intern")
    settings_only = make_current_user(tenant.id, permissions=frozenset({"settings.manage"}), max_classification=1)
    with pytest.raises(HTTPException) as exc_info:
        classification_routes.put_classification_policy(
            ClassificationPolicyUpdate(sensitive_internal_allowed=True), db=db, user=settings_only, confirmation=confirmed("tenant.security_policy"),
        )
    assert exc_info.value.status_code == 403


def test_policy_requires_settings_permission(db):
    tenant = make_tenant(db, "Rechte")
    writer = make_current_user(tenant.id, role="writer")
    with pytest.raises(HTTPException) as exc_info:
        classification_routes.get_classification_policy(db=db, user=writer)
    assert exc_info.value.status_code == 403


def test_policy_and_template_of_foreign_tenant_untouched(db):
    tenant = make_tenant(db, "Eigen")
    other = make_tenant(db, "Fremd2")
    foreign_template = make_template(db, other.id)
    admin = make_current_user(tenant.id, role="admin")

    classification_routes.put_classification_policy(
        ClassificationPolicyUpdate(sensitive_internal_allowed=True), db=db, user=admin, confirmation=confirmed("tenant.security_policy"),
    )
    db.refresh(other)
    assert other.classification_sensitive_internal_allowed is False
    with pytest.raises(HTTPException) as exc_info:
        template_routes.patch_template(foreign_template.public_id, TemplateUpdate(sensitive_content_internal=True), db=db, user=admin)
    assert exc_info.value.status_code == 404
    db.refresh(foreign_template)
    assert foreign_template.sensitive_content_internal is False


def test_classified_models_carry_both_columns():
    for model in (Protocol, StoredFile):
        assert {"classification", "classification_min"} <= set(model.__table__.columns.keys())
    assert P.ACCESS_MANAGE  # Katalog geladen


def test_conflicts_come_before_the_confirmation_when_removing_a_confidential_role(db):
    """Admin (Höchststufe vertraulich = Sicherheitsrolle) entzieht sich selbst die Admin-Rolle: der
    Selbstentzug ist ein Konflikt (409) und wird vor der Bestätigung im Vorgang abgelehnt; eine
    erlaubte Änderung ohne Bestätigung bleibt 403 und speichert nichts."""
    from datetime import UTC, datetime

    from app.api.routes import roles as role_routes
    from app.models import UserRole
    from app.schemas.role import UserRolesUpdate

    tenant = make_tenant(db, "Reihenfolge")
    admin = make_app_user(db, email="admin-order@example.com", tenant_id=tenant.id, role_code="admin")
    actor = build_current_user(db, admin, mfa_verified=True)
    actor.auth_time = datetime.now(UTC)
    reader = _role(db, tenant.id, "reader")
    with pytest.raises(HTTPException) as exc_info:
        role_routes.set_user_roles(admin.public_id, UserRolesUpdate(role_ids=[reader.public_id]), db=db, user=actor,
                                   confirmation=unconfirmed("tenant.security_policy"))
    assert exc_info.value.status_code == 409

    kassier = make_app_user(db, email="kasse-order@example.com", tenant_id=tenant.id, role_code="kassier")
    with pytest.raises(HTTPException) as confirm_exc:
        role_routes.set_user_roles(kassier.public_id, UserRolesUpdate(role_ids=[reader.public_id]), db=db, user=actor,
                                   confirmation=unconfirmed("tenant.security_policy"))
    assert confirm_exc.value.status_code == 403
    assert confirm_exc.value.detail["code"] == "action_confirmation_required"
    assert {row.role_id for row in db.scalars(select(UserRole).where(UserRole.user_id == kassier.id))} == {_role(db, tenant.id, "kassier").id}


def test_event_attendance_migration_matches_generated_catalog():
    """Seed-Funktion der Standardrollen nach 1200 (Anwesenheit pro Termin) = Katalog."""
    spec = importlib.util.spec_from_file_location("migration_1200", BACKEND_ROOT / "alembic/versions/1200_event_attendance.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.SYSTEM_ROLE_MAX == SYSTEM_ROLE_MAX_CLASSIFICATION
    for role, keys in module.SYSTEM_ROLES.items():
        # assistant.data kam mit 1620 dazu (Vergleich in test_assistant_a2.py)
        assert set(keys) == {key.value for key in SYSTEM_ROLE_PERMISSIONS[role]} - {"assistant.data"} - PARTNER_KEYS - LATER_2030.get(role, set()), role
