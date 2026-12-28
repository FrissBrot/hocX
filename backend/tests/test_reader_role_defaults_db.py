"""Standardrolle «Leser» neuer Vereine gegen die Datenbank (PBD-001, Migration 0330)."""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import finance as finance_routes
from app.api.routes import submission_assignments as submission_routes
from app.core.permissions import P
from app.core.security import load_role_permissions
from app.models import TenantRole, TenantRolePermission
from app.schemas.submission import SubmissionAssignmentCreate
from app.services import submission_reviewer_service
from app.services.submission_service import SubmissionService
from app.models.entities import SubmissionAssignment
from tests.factories import make_app_user, make_current_user, make_tenant, system_role_permissions

NO_LONGER_FOR_READERS = {"finances.read", "submissions.read"}


def _role_keys(db, tenant_id: int, system_key: str) -> set[str]:
    role = db.scalar(select(TenantRole).where(TenantRole.tenant_id == tenant_id, TenantRole.system_key == system_key))
    return set(db.scalars(select(TenantRolePermission.permission_key).where(TenantRolePermission.role_id == role.id)))


def test_new_tenant_reader_has_exactly_the_narrow_default(db):
    tenant = make_tenant(db, "Neuer Verein", legacy_reader=False)

    # assistant.use: seit 1170_assistant_a1 für alle Rollen (Hilfe ohne Organisationsdaten);
    # assistant.data: seit 1620_assistant_a2 für alle Rollen mit assistant.use
    # expenses.submit: seit 3020_expense_claim (eigene Auslagen einreichen, liest keine Finanzen)
    assert _role_keys(db, tenant.id, "reader") == {"meetings.read", "todos.complete_own", "assistant.use", "assistant.data", "projects.read",
                                                   "expenses.submit"}
    assert NO_LONGER_FOR_READERS <= _role_keys(db, tenant.id, "kassier")
    assert NO_LONGER_FOR_READERS <= _role_keys(db, tenant.id, "writer")


def test_account_with_the_new_reader_role_gets_no_ledger_or_submission_rights(db):
    tenant = make_tenant(db, "Neuer Verein", legacy_reader=False)
    user = make_app_user(db, email="neu-leser@example.com", tenant_id=tenant.id, role_code="reader")

    effective = load_role_permissions(db, user.id)[0]

    assert not effective & NO_LONGER_FOR_READERS
    assert "meetings.read" in effective


def test_existing_tenant_keeps_its_reader_rights_when_the_seed_runs_again(db):
    """Die Seed-Funktion ergänzt nur (ON CONFLICT DO NOTHING) und nimmt bestehenden Vereinen nichts."""
    tenant = make_tenant(db, "Bestandsverein")  # Leser wie vor 0330
    before = _role_keys(db, tenant.id, "reader")
    assert NO_LONGER_FOR_READERS <= before

    db.execute(text("SELECT public.hocx_seed_tenant_roles(:tenant_id)"), {"tenant_id": tenant.id})

    assert _role_keys(db, tenant.id, "reader") == before


def test_new_reader_cannot_open_the_ledger(db):
    tenant = make_tenant(db, "Neuer Verein", legacy_reader=False)
    reader = make_current_user(tenant.id, permissions=system_role_permissions("reader", legacy_reader=False), features=frozenset({"finance"}))

    with pytest.raises(HTTPException) as exc_info:
        finance_routes.list_accounts(db=db, user=reader)

    assert exc_info.value.status_code == 403


def test_new_reader_without_assignment_reads_no_submission(db):
    """PBD-001: «Leser ohne Zuweisung liest keine Einreichung»."""
    tenant = make_tenant(db, "Neuer Verein", legacy_reader=False)
    created = SubmissionService().create_assignment(
        db,
        SubmissionAssignmentCreate(title="Lageranmeldung", public_slug="lager", source_type="events", tag_filter="lager",
                                   offset_days_before=7, offset_days_after=7),
        tenant_id=tenant.id,
    )
    assignment = db.scalar(select(SubmissionAssignment).where(SubmissionAssignment.public_id == created.id))
    account = make_app_user(db, email="neu-leser2@example.com", tenant_id=tenant.id, role_code="reader")
    reader = make_current_user(
        tenant.id, user_id=account.id, permissions=system_role_permissions("reader", legacy_reader=False), features=frozenset({"abgabebox"})
    )

    # Das Recht fehlt ganz: jede Abgabe-Route lehnt mit 403 ab, bevor die Reichweite geprüft wird.
    # (can_read/sees_all prüfen bewusst NUR die Reichweite «alle/zugewiesene», nicht das Recht -
    # siehe CurrentUser.sees_all; deshalb zählt hier die Route, nicht der Helfer allein.)
    assert reader.can(P.SUBMISSIONS_READ) is False
    for call in (
        lambda: submission_routes.list_assignments(db=db, user=reader),
        lambda: submission_routes.list_elements(assignment.public_id, db=db, user=reader),
        lambda: submission_routes.get_assignment_summary(assignment.public_id, db=db, user=reader),
        lambda: submission_routes.download_all_files_zip(assignment.public_id, db=db, user=reader),
    ):
        with pytest.raises(HTTPException) as exc_info:
            call()
        assert exc_info.value.status_code == 403
    # Ohne Zuweisung als Prüfer ist der Auftrag auch nicht in der eigenen Reichweite
    assert submission_reviewer_service._assigned_ids(db, reader) == set()
    assert assignment.id not in submission_reviewer_service._assigned_ids(db, reader)


def test_existing_tenant_reader_still_reads_the_ledger(db):
    tenant = make_tenant(db, "Bestandsverein")
    reader = make_current_user(tenant.id, role="reader", features=frozenset({"finance"}))

    assert finance_routes.list_accounts(db=db, user=reader) == []
