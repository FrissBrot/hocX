"""Rollenbezeichnungen in PDFs/Exporten (role_labels) nennen keine abgelaufenen Zuweisungen."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from app.models import TenantRole, UserRole
from app.services import role_service
from tests.factories import make_app_user, make_tenant


def test_role_labels_skip_expired_assignment(db):
    tenant = make_tenant(db, "Label Org")
    member = make_app_user(db, email=f"m-{uuid.uuid4().hex[:8]}@label.example", tenant_id=tenant.id)
    role = TenantRole(tenant_id=tenant.id, name="Revisor")
    db.add(role)
    db.flush()
    db.add(UserRole(tenant_id=tenant.id, user_id=member.id, role_id=role.id, expires_at=datetime.now(UTC) - timedelta(days=1)))
    db.flush()
    labels = role_service.role_labels(db, tenant.id, [member.id], "de")
    assert "Revisor" not in labels.get(member.id, "")
