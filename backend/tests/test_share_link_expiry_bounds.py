"""Ablaufdatum öffentlicher Links: Werte am Rand des Datumsbereichs (Nachtlauf 2026-12-26).

«9999-12-31T23:59:59-12:00» liegt in UTC im Jahr 10000, «0001-01-01T00:00:00+14:00» vor Jahr 1:
beides lässt sich nicht als Python-datetime zurücklesen und darf nie gespeichert werden."""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.routes import share_links as share_links_routes
from app.core.config import settings
from app.schemas.files import ShareLinkCreate, ShareLinkExpiryUpdate
from tests.factories import make_current_user, make_tenant
from tests.test_share_link_routes import _make_file


@pytest.fixture(autouse=True)
def _isolated_storage_root(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))


EXTREME = ["9999-12-31T23:59:59-12:00", "0001-01-01T00:00:00+14:00"]


@pytest.mark.parametrize("value", EXTREME)
def test_create_rejects_unrepresentable_expiry(db, value):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    stored = _make_file(db, tenant.id)
    try:
        payload = ShareLinkCreate(name="X", file_ids=[stored.public_id], expires_at=value)
    except ValidationError:
        return  # im Schema abgelehnt: ok
    with pytest.raises(HTTPException) as caught:
        share_links_routes.create_share_link(payload, db, user)
    assert caught.value.status_code == 422


@pytest.mark.parametrize("value", EXTREME)
def test_expiry_update_schema_rejects_unrepresentable_expiry(value):
    with pytest.raises(ValidationError):
        ShareLinkExpiryUpdate(expires_at=value)


@pytest.mark.parametrize("value", EXTREME)
def test_submission_link_schemas_reject_unrepresentable_expiry(value):
    from app.schemas.submission import SubmissionLinkCreate, SubmissionLinkUpdate

    with pytest.raises(ValidationError):
        SubmissionLinkCreate(name="Eltern", expires_at=value)
    with pytest.raises(ValidationError):
        SubmissionLinkUpdate(expires_at=value)


def test_ordinary_expiry_values_still_accepted():
    assert ShareLinkExpiryUpdate(expires_at="2030-01-05").expires_at is not None
    assert ShareLinkExpiryUpdate(expires_at=None).expires_at is None
    from app.schemas.submission import SubmissionLinkUpdate

    assert SubmissionLinkUpdate(expires_at="9999-12-31T23:59:59+00:00").expires_at is not None
