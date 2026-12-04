"""link_state einer Abgabe (1.12.2): Personen mit «Abgaben ansehen», aber ohne «Abgaben verwalten»
laden die Abgabe-Links (mit Token) nicht. Früher berechnete das Frontend den Link-Zustand aus der
leeren Link-Liste und zeigte bei jeder offenen Abgabe «Keinem aktiven Link zugeordnet». Jetzt
liefert das Backend den Zustand mit der Abgabe, ohne Token oder Link-Liste offenzulegen.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException

from app.api.routes import submission_assignments as routes
from app.core.security import build_current_user
from app.models import SubmissionAssignment, SubmissionLink
from app.services import submission_link_service
from tests.factories import GRANDFATHERED_FEATURES, make_app_user, make_tenant

FEATURES = GRANDFATHERED_FEATURES + ("abgabebox",)


def _link(db, tenant_id: int, name: str, expires_at: datetime | None = None) -> SubmissionLink:
    link = SubmissionLink(
        tenant_id=tenant_id, name=name, token=submission_link_service.generate_token(), expires_at=expires_at,
    )
    db.add(link)
    db.flush()
    return link


def _assignment(db, tenant_id: int, title: str, links: list[SubmissionLink]) -> SubmissionAssignment:
    assignment = SubmissionAssignment(tenant_id=tenant_id, title=title, public_slug=f"a-{uuid.uuid4().hex[:8]}", source_type="manual")
    assignment.links = links
    db.add(assignment)
    db.flush()
    return assignment


def test_link_state_rule():
    now = datetime.now(UTC)
    active = SubmissionLink(name="a", token="x", expires_at=None)
    later = SubmissionLink(name="b", token="y", expires_at=now + timedelta(days=1))
    old = SubmissionLink(name="c", token="z", expires_at=now - timedelta(seconds=1))
    assert submission_link_service.link_state([]) == "unassigned"
    assert submission_link_service.link_state([old]) == "expired"
    assert submission_link_service.link_state([old, later]) == "ok"
    assert submission_link_service.link_state([active]) == "ok"


@pytest.mark.parametrize("role_code", ["reader", "admin"])
def test_list_returns_link_state_for_readers_and_managers(db, role_code):
    tenant = make_tenant(db, "Organisation A", features=FEATURES)
    other = make_tenant(db, "Organisation B", features=FEATURES)
    active = _link(db, tenant.id, "Eltern")
    expired = _link(db, tenant.id, "Alt", expires_at=datetime.now(UTC) - timedelta(days=1))
    ok = _assignment(db, tenant.id, "Berichte", [active, expired])
    only_expired = _assignment(db, tenant.id, "Fotos", [expired])
    none = _assignment(db, tenant.id, "Ohne Link", [])
    # Fremder Mandant mit aktivem Link: taucht nicht auf
    _assignment(db, other.id, "Fremd", [_link(db, other.id, "Fremd")])

    account = make_app_user(db, f"{role_code}@a.example", tenant_id=tenant.id, role_code=role_code)
    user = build_current_user(db, account)
    states = {item.id: item.link_state for item in routes.list_assignments(db=db, user=user)}

    assert states == {ok.public_id: "ok", only_expired.public_id: "expired", none.public_id: "unassigned"}


def test_reader_gets_no_link_tokens(db):
    """Der Zustand ersetzt die Link-Liste nicht: Leser bekommen weiterhin keine Links (Token)."""
    tenant = make_tenant(db, "Organisation A", features=FEATURES)
    link = _link(db, tenant.id, "Eltern")
    _assignment(db, tenant.id, "Berichte", [link])
    reader = build_current_user(db, make_app_user(db, "leser@a.example", tenant_id=tenant.id, role_code="reader"))

    with pytest.raises(HTTPException) as caught:
        routes.list_links(db=db, user=reader)
    assert caught.value.status_code == 403
    dumped = [item.model_dump(mode="json") for item in routes.list_assignments(db=db, user=reader)]
    assert dumped and all(link.token not in str(item) for item in dumped)
