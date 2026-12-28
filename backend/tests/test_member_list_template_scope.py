"""Mitgliederliste im Document Studio mit template_id: Teilnehmer einer Vorlage, die das Konto
nicht lesen darf.

GET /templates/{id}/participants verlangt ensure_can_read_template (eingeschränkte Leser sehen nur
ihre Vorlagen). Die Mitgliederliste (und das Anwesenheitsblatt) lösten die Vorlage nur im Mandanten
auf und gaben deren Teilnehmer trotzdem aus."""
from __future__ import annotations

from datetime import date

import pytest

from app.core.permissions import P
from app.documents.catalog import BlockSpec, MemberListParams
from app.documents.context import BuildContext
from app.documents.context import DocumentNotFoundError
from app.documents.providers import people as people_provider
from app.models import UserTemplateAccess
from tests.factories import (
    make_app_user, make_current_user, make_participant, make_template, make_template_participant, make_tenant,
)

TODAY = date(2026, 12, 22)


def _setup(db):
    tenant = make_tenant(db, "Vorlagen-Sicht-Organisation")
    own = make_template(db, tenant.id, "Vorstand")
    other = make_template(db, tenant.id, "Geheimes Gremium")
    make_template_participant(db, other.id, make_participant(db, tenant.id, "Geheime Gerda").id)
    account = make_app_user(db, "pflege-vorlage@example.com", tenant_id=tenant.id, role_code="reader")
    db.add(UserTemplateAccess(user_id=account.id, tenant_id=tenant.id, template_id=own.id))
    db.flush()
    # Teilnehmerpflege ohne «Entwürfe ansehen»: eingeschränkter Leser der Vorlage «Vorstand»
    user = make_current_user(
        tenant.id, user_id=account.id,
        permissions=frozenset({P.MEETINGS_READ, P.PARTICIPANTS_MANAGE}),
    )
    return tenant, other, user


def test_member_list_of_unreadable_template_is_not_available(db):
    tenant, other, user = _setup(db)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", today=TODAY, user=user)

    with pytest.raises(DocumentNotFoundError):
        people_provider.provide_member_list(
            ctx, BlockSpec(type="member_list"), MemberListParams(template_id=other.public_id, columns=[]),
        )


def test_member_list_of_readable_template_still_works(db):
    tenant, other, user = _setup(db)
    own = make_template(db, tenant.id, "Eigene Vorlage")
    db.add(UserTemplateAccess(user_id=user.user_id, tenant_id=tenant.id, template_id=own.id))
    make_template_participant(db, own.id, make_participant(db, tenant.id, "Sichtbare Sina").id)
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", today=TODAY, user=user)

    block = people_provider.provide_member_list(
        ctx, BlockSpec(type="member_list"), MemberListParams(template_id=own.public_id, columns=[]),
    )[0]

    assert [row.cells[0].v for group in block.table.groups for row in group.rows] == ["Sichtbare Sina"]
