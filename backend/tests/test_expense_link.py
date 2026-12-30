"""Persönlicher Auslagen-Link (1.20 K13 FU5): ausstellen, auflösen ohne Orakel, Einreichen als die Person des Links,
Vier-Augen, Widerruf, fremder Mandant."""
from __future__ import annotations

import asyncio
import io
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response, UploadFile
from sqlalchemy import select
from starlette.datastructures import Headers

from app import scanner
from app.api.routes import expenses as routes
from app.api.routes import public_expense_link as public
from app.core.permissions import P
from app.core.tenant_scope import bind_system_scope
from app.models.expense_entities import ExpenseClaim
from app.services import approval_service, expense_link_service as links
from tests.bank_setup import FEATURES, setup_book
from tests.factories import make_app_user, make_current_user, make_tenant

pytestmark = pytest.mark.serial

PDF = b"%PDF-1.7\n%Quittung Link\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
DECIDE = frozenset({P.EXPENSES_DECIDE.value, P.FINANCES_READ.value, P.FINANCES_MANAGE.value})


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    from app.core import rate_limit
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))

    async def clean(contents, **_kwargs):
        return ["clean" for _ in contents]

    monkeypatch.setattr(scanner, "scan_many", clean)
    monkeypatch.setattr(public, "enforce_rate_limit", lambda *args, **kwargs: None)
    _ = rate_limit


def _org(db, name):
    tenant, _bank, book, _admin = setup_book(db, name)
    leader = make_app_user(db, email=f"leiter-{name}@example.test", tenant_id=tenant.id, role_code="reader")
    leader.login_enabled = False
    cashier = make_app_user(db, email=f"kasse-{name}@example.test", tenant_id=tenant.id, role_code="kassier")
    db.flush()
    return SimpleNamespace(tenant=tenant, book=book, leader=leader, cashier=cashier,
                           u_cashier=make_current_user(tenant.id, role="kassier", user_id=cashier.id, features=FEATURES, permissions=DECIDE))


def _request():
    return SimpleNamespace(headers={}, client=SimpleNamespace(host="127.0.0.1"), scope={"type": "http"})


def _submit(db, token, *, lines=((8_430, "Seil"),), files=None):
    from app.core.swiss_date import swiss_today

    payload = json.dumps({"title": "Lagermaterial", "payee_iban": "CH9300762011623852957",
                          "lines": [{"spent_on": swiss_today().isoformat(), "description": d, "amount_rappen": a} for a, d in lines]})
    files = files if files is not None else [UploadFile(file=io.BytesIO(PDF), filename="q.pdf", headers=Headers({"content-type": "application/pdf"}))]
    return asyncio.run(public._submit_impl(request=_request(), response=Response(), token=token, payload=payload, files=files,
                                           file_positions=[1] * len(files), db=db))


def test_link_submits_as_the_person_and_cashier_decides(db):
    org = _org(db, "Link Einreichen")
    created = routes.create_expense_link(routes.ExpenseLinkCreate(person_id=org.leader.public_id), db=db, user=org.u_cashier)
    assert created.token and created.person_name
    bind_system_scope(db, "test:public")
    view = public.view_expense_link(public.LinkTokenBody(token=created.token), request=_request(), response=Response(), db=db)
    assert view.claims == [] and view.tenant_name
    after = _submit(db, created.token)
    assert [c.status for c in after.claims] == ["submitted"] and after.claims[0].total_rappen == 8_430
    claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.tenant_id == org.tenant.id))
    assert claim.requested_by == org.leader.id and claim.status == "submitted"
    assert claim.via_link_id is not None
    request = approval_service.for_subject(db, org.tenant.id, "expense_claim", claim.id)
    assert request.requested_by == org.leader.id and request.excluded_decider_id == org.cashier.id
    leader_user = make_current_user(org.tenant.id, role="kassier", user_id=org.leader.id, features=FEATURES, permissions=DECIDE)
    assert not approval_service.can_decide(leader_user, request)  # auch mit Recht nie die eigene
    # wer den Link ausgestellt hat, kennt das Token: entscheidet nie über diese Auslage (Security-Review FU5 Fund 1)
    assert not approval_service.can_decide(org.u_cashier, request)
    assert request.id not in {r.id for r in approval_service.to_decide(db, org.u_cashier)}
    assert org.cashier.id not in approval_service.deciders(db, request)
    with pytest.raises(approval_service.ApprovalError) as exc:
        approval_service._check_decision(db, org.u_cashier, request, request.revision)
    assert exc.value.code == "self_decision"
    second = make_app_user(db, email="kasse2-link@example.test", tenant_id=org.tenant.id, role_code="kassier")
    u_second = make_current_user(org.tenant.id, role="kassier", user_id=second.id, features=FEATURES, permissions=DECIDE)
    assert approval_service.can_decide(u_second, request)
    read = routes._read(db, u_second, claim)
    assert read.via_link and read.via_link_issuer == org.cashier.display_name


def test_invalid_revoked_and_foreign_links_look_the_same(db):
    org = _org(db, "Link Widerruf")
    created = routes.create_expense_link(routes.ExpenseLinkCreate(person_id=org.leader.public_id), db=db, user=org.u_cashier)
    second = routes.create_expense_link(routes.ExpenseLinkCreate(person_id=org.leader.public_id), db=db, user=org.u_cashier)
    bind_system_scope(db, "test:public")
    for token in ("x" * 40, created.token):  # unbekannt bzw. durch den neuen Link ersetzt
        with pytest.raises(HTTPException) as exc:
            public.view_expense_link(public.LinkTokenBody(token=token), request=_request(), response=Response(), db=db)
        assert exc.value.status_code == 404 and exc.value.detail["code"] == "link_invalid"
    assert links.resolve(db, second.token) is not None
    routes.revoke_expense_link(second.id, db=db, user=org.u_cashier)
    assert links.resolve(db, second.token) is None
    other = make_tenant(db, "Fremd Link")
    stranger = make_app_user(db, email="fremd-link@example.test", tenant_id=other.id, role_code="reader")
    with pytest.raises(HTTPException) as exc:
        routes.create_expense_link(routes.ExpenseLinkCreate(person_id=stranger.public_id), db=db, user=org.u_cashier)
    assert exc.value.status_code == 404


def test_receipt_is_required_and_failed_submit_leaves_no_draft(db):
    org = _org(db, "Link Beleg")
    created = routes.create_expense_link(routes.ExpenseLinkCreate(person_id=org.leader.public_id), db=db, user=org.u_cashier)
    bind_system_scope(db, "test:public")
    with pytest.raises(HTTPException) as exc:
        _submit(db, created.token, files=[])
    assert exc.value.detail["code"] == "receipt_missing"
    assert db.scalar(select(ExpenseClaim).where(ExpenseClaim.tenant_id == org.tenant.id)) is None


def test_person_without_submit_right_gets_no_link(db):
    org = _org(db, "Link Recht")
    from app.models import TenantRolePermission, UserRole

    # Rolle der Person ohne «Auslagen einreichen»
    role_ids = [r.role_id for r in db.scalars(select(UserRole).where(UserRole.user_id == org.leader.id))]
    for row in db.scalars(select(TenantRolePermission).where(TenantRolePermission.role_id.in_(role_ids),
                                                            TenantRolePermission.permission_key == "expenses.submit")):
        db.delete(row)
    db.flush()
    with pytest.raises(links.LinkError) as exc:
        links.issue(db, org.u_cashier, org.leader.id)
    assert exc.value.code == "person_cannot_submit"


def test_link_user_only_submits_and_daily_limits(db, monkeypatch):
    org = _org(db, "Link Rechte")
    created = routes.create_expense_link(routes.ExpenseLinkCreate(person_id=org.leader.public_id), db=db, user=org.u_cashier)
    bind_system_scope(db, "test:public")
    access = links.resolve(db, created.token)
    # über den Link nur «Auslagen einreichen», auch wenn die Rolle mehr kann (Fund 4)
    assert access.user.permissions == frozenset({P.EXPENSES_SUBMIT.value})
    keys = []
    monkeypatch.setattr(public, "enforce_rate_limit", lambda key, **kwargs: keys.append((key, kwargs.get("limit"))))
    _submit(db, created.token)
    assert (f"expense-link-day:link:{access.token.id}", public.PER_LINK_DAY) in keys
    assert (f"expense-link-day:tenant:{org.tenant.id}", public.PER_TENANT_DAY) in keys
    assert links.VALIDITY.days == 30


def test_submit_upload_needs_token_header_before_body_is_read(monkeypatch):
    """Multipart-Schutz in main.py: ohne bzw. mit ungültigem Header 404, bevor der Upload gelesen wird (Fund 2)."""
    from fastapi.testclient import TestClient

    from app.main import app

    checked = []
    monkeypatch.setattr(links, "token_active", lambda token: checked.append(token) or False)
    client = TestClient(app)
    files = {"files": ("q.pdf", PDF, "application/pdf")}
    data = {"payload": "{}", "file_positions": "1"}
    assert client.post(public.SUBMIT_PATH, files=files, data=data).status_code == 404
    assert checked == []
    response = client.post(public.SUBMIT_PATH, files=files, data=data, headers={public.TOKEN_HEADER: "y" * 43})
    assert response.status_code == 404 and response.json()["detail"]["code"] == "link_invalid"
    assert checked == ["y" * 43]
