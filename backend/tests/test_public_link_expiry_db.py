"""Standardfrist und Ablauf öffentlicher Links gegen die Datenbank (PBD-003 / ABG-002).

Kernaussage: ein abgelaufener Link antwortet wie ein unbekannter - kein Orakel. Für Abgabe-Links
setzt das die Datenbank durch (Migration 0333): die Rolle hocx_abgabebox sieht weder die Link-Zeile
noch irgendeine Zeile des Mandanten."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.api.routes import public_share as public_share_routes
from app.api.routes import share_links as share_links_routes
from app.api.routes import submission_assignments as submission_routes
from app.core.config import settings
from app.models.entities import ShareLink, SubmissionLink
from app.public_links import collect_all
from app.schemas.files import ShareLinkCreate
from app.schemas.submission import SubmissionLinkCreate, SubmissionLinkUpdate
from app.services import submission_link_service
from app.services.submission_link_service import SubmissionLinkService
from tests.factories import make_current_user, make_tenant
from tests.test_share_link_routes import _FakeRequest, _make_file
from tests.test_submission_links import _probe_as_abgabebox

links = SubmissionLinkService()


@pytest.fixture(autouse=True)
def _isolated_storage_root(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))

NINETY = timedelta(days=90)


def _about_ninety_days(moment: datetime) -> bool:
    return NINETY - timedelta(days=1) <= moment - datetime.now(UTC) <= NINETY + timedelta(days=1, hours=2)


# ── Freigabelinks ────────────────────────────────────────────────────


def test_share_link_without_expiry_gets_the_default(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    stored = _make_file(db, tenant.id)

    created = share_links_routes.create_share_link(ShareLinkCreate(name="X", file_ids=[stored.public_id]), db, user)

    assert created.expires_at is not None and _about_ninety_days(created.expires_at)


def test_share_link_is_unlimited_only_on_explicit_choice(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    stored = _make_file(db, tenant.id)

    created = share_links_routes.create_share_link(ShareLinkCreate(name="X", file_ids=[stored.public_id], unlimited=True), db, user)

    assert created.expires_at is None


def test_existing_unlimited_share_links_stay_untouched(db):
    """Keine Datenmigration: ein Link ohne Ablauf aus der Zeit vor der Standardfrist gilt weiter."""
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    stored = _make_file(db, tenant.id)
    created = share_links_routes.create_share_link(ShareLinkCreate(name="Alt", file_ids=[stored.public_id], unlimited=True), db, user)
    token = created.url.removeprefix("/share/")

    assert db.query(ShareLink).filter(ShareLink.token == token).one().expires_at is None
    assert public_share_routes.get_public_share(token, _FakeRequest(), db) is not None


def test_expired_share_link_answers_exactly_like_an_unknown_one(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    stored = _make_file(db, tenant.id)
    created = share_links_routes.create_share_link(
        ShareLinkCreate(name="X", file_ids=[stored.public_id], expires_at=datetime.now(UTC) - timedelta(minutes=1)), db, user
    )
    expired_token = created.url.removeprefix("/share/")

    answers = []
    for token in (expired_token, "gibt-es-nicht-" + "a" * 20):
        with pytest.raises(HTTPException) as exc_info:
            public_share_routes.get_public_share(token, _FakeRequest(), db)
        answers.append((exc_info.value.status_code, exc_info.value.detail, exc_info.value.headers))
    assert answers[0] == answers[1]
    assert answers[0][0] == 404


# ── Abgabe-Links ─────────────────────────────────────────────────────


def test_submission_link_from_the_dialog_gets_the_default(db):
    tenant = make_tenant(db)

    created = links.create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)

    assert created.expires_at is not None and _about_ninety_days(created.expires_at)
    assert created.expired is False


def test_submission_link_is_unlimited_only_on_explicit_choice(db):
    tenant = make_tenant(db)

    created = links.create_link(db, SubmissionLinkCreate(name="Dauer", unlimited=True), tenant_id=tenant.id)

    assert created.expires_at is None


def test_system_created_default_link_stays_unlimited(db):
    """Der Standard-Link eines neuen Vereins entsteht ohne Dialog und bleibt unbefristet (defaults.py)."""
    tenant = make_tenant(db)

    link = submission_link_service.create_default_link(db, tenant.id)

    assert link.expires_at is None


def test_expired_submission_link_is_invisible_to_the_abgabebox_role(db):
    """Abgelaufen = unbekannt: dieselben leeren Antworten wie für ein Token, das es nie gab."""
    tenant = make_tenant(db)
    created = links.create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)
    link = db.query(SubmissionLink).filter(SubmissionLink.public_id == created.id).one()
    link_query = "SELECT id, tenant_id, token FROM submission_link WHERE token = :token"
    tenant_query = "SELECT public.hocx_rls_abgabebox_tenant() AS tenant_id"

    rows, error = _probe_as_abgabebox(db, link_query, {"token": link.token}, link_token=link.token)
    assert error is None and [row.tenant_id for row in rows] == [tenant.id]

    link.expires_at = datetime.now(UTC) - timedelta(seconds=5)
    db.flush()

    expired = _probe_as_abgabebox(db, link_query, {"token": link.token}, link_token=link.token)
    unknown = _probe_as_abgabebox(db, link_query, {"token": "unbekannt" + "a" * 24}, link_token="unbekannt" + "a" * 24)
    assert expired == unknown == ([], None)
    rows, error = _probe_as_abgabebox(db, tenant_query, link_token=link.token)
    assert error is None and rows[0].tenant_id is None
    # Auch sonst nichts vom Mandanten (Abgaben, Features) - die Bindung an den Link greift nicht mehr
    rows, error = _probe_as_abgabebox(db, "SELECT tenant_id FROM tenant_feature", link_token=link.token)
    assert error is None and rows == []


def test_abgabebox_role_still_cannot_read_the_expiry_column(db):
    tenant = make_tenant(db)
    created = links.create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)

    _rows, error = _probe_as_abgabebox(db, "SELECT expires_at FROM submission_link", link_token=created.token)

    assert error is not None


def test_extending_the_expiry_makes_the_link_reachable_again(db):
    tenant = make_tenant(db)
    created = links.create_link(db, SubmissionLinkCreate(name="Eltern", expires_at=datetime.now(UTC) - timedelta(days=1)), tenant_id=tenant.id)
    link = db.query(SubmissionLink).filter(SubmissionLink.public_id == created.id).one()
    assert links.read(db, link).expired is True

    updated = links.update_link(db, link, SubmissionLinkUpdate.model_validate({"expires_at": None}))

    assert updated.expires_at is None and updated.expired is False
    rows, error = _probe_as_abgabebox(db, "SELECT id FROM submission_link", link_token=link.token)
    assert error is None and len(rows) == 1


def test_rename_leaves_the_expiry_alone(db):
    tenant = make_tenant(db)
    created = links.create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)
    link = db.query(SubmissionLink).filter(SubmissionLink.public_id == created.id).one()

    updated = links.update_link(db, link, SubmissionLinkUpdate(name="Eltern 2027"))

    assert updated.expires_at == created.expires_at


def test_changing_the_expiry_needs_public_sharing_and_is_audited(db):
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    created = submission_routes.create_link(SubmissionLinkCreate(name="Eltern"), db, admin)

    updated = submission_routes.patch_link(created.id, SubmissionLinkUpdate.model_validate({"expires_at": None}), db, admin)

    assert updated.expires_at is None
    logged = db.scalar(
        text("SELECT count(*) FROM audit_log WHERE action = 'public_link.expiry_changed' AND tenant_id = :tenant"), {"tenant": tenant.id}
    )
    assert logged == 1


def test_expired_submission_links_leave_the_access_link_overview(db):
    tenant = make_tenant(db)
    links.create_link(db, SubmissionLinkCreate(name="Gilt"), tenant_id=tenant.id)
    links.create_link(db, SubmissionLinkCreate(name="Vorbei", expires_at=datetime.now(UTC) - timedelta(days=1)), tenant_id=tenant.id)

    overview = {link.label: link for link in collect_all(db, tenant.id) if link.kind == "submission_link"}

    assert set(overview) == {"Gilt"}
    assert overview["Gilt"].expiry == "date" and overview["Gilt"].expires_at is not None


def test_no_backfill_existing_links_keep_null_expiry(db):
    """0333 fügt nur die Spalte an: kein DEFAULT, der bestehende Links befristen würde."""
    default = db.execute(
        text("SELECT column_default, is_nullable FROM information_schema.columns WHERE table_name = 'submission_link' AND column_name = 'expires_at'")
    ).one()
    assert default.column_default is None and default.is_nullable == "YES"


# ── Frist nachträglich setzen (Zugangslinks: «unbefristet - Ablaufdatum setzen») ─────────


def test_expiry_of_an_unlimited_share_link_can_be_set_and_is_audited(db):
    from app.schemas.files import ShareLinkExpiryUpdate

    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    stored = _make_file(db, tenant.id)
    created = share_links_routes.create_share_link(ShareLinkCreate(name="Alt", file_ids=[stored.public_id], unlimited=True), db, user)

    updated = share_links_routes.update_share_link_expiry(created.id, ShareLinkExpiryUpdate.model_validate({"expires_at": "2031-01-15"}), db, user)

    assert updated.expires_at is not None and updated.expires_at.year == 2031
    assert collect_all(db, tenant.id)[0].expiry == "date"
    logged = db.scalar(text("SELECT count(*) FROM audit_log WHERE action = 'public_link.expiry_changed' AND tenant_id = :t"), {"t": tenant.id})
    assert logged == 1


def test_share_link_expiry_of_foreign_unknown_or_revoked_links_answers_alike(db):
    from app.schemas.files import ShareLinkExpiryUpdate

    mine, other = make_tenant(db), make_tenant(db)
    me, them = make_current_user(mine.id, role="writer"), make_current_user(other.id, role="writer")
    foreign = share_links_routes.create_share_link(ShareLinkCreate(name="Fremd", file_ids=[_make_file(db, other.id).public_id], unlimited=True), db, them)
    revoked = share_links_routes.create_share_link(ShareLinkCreate(name="Weg", file_ids=[_make_file(db, mine.id).public_id], unlimited=True), db, me)
    share_links_routes.revoke_share_link(revoked.id, db, me)
    payload = ShareLinkExpiryUpdate.model_validate({"expires_at": "2031-01-15"})

    answers = []
    for link_id in (foreign.id, revoked.id, uuid.uuid4()):
        with pytest.raises(HTTPException) as exc_info:
            share_links_routes.update_share_link_expiry(link_id, payload, db, me)
        answers.append((exc_info.value.status_code, exc_info.value.detail))
    assert answers[0] == answers[1] == answers[2] and answers[0][0] == 404
    assert db.query(ShareLink).filter(ShareLink.id == foreign.id).one().expires_at is None


def test_share_link_expiry_needs_public_sharing(db):
    from app.schemas.files import ShareLinkExpiryUpdate

    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    created = share_links_routes.create_share_link(ShareLinkCreate(name="X", file_ids=[_make_file(db, tenant.id).public_id], unlimited=True), db, writer)

    with pytest.raises(HTTPException) as exc_info:
        share_links_routes.update_share_link_expiry(created.id, ShareLinkExpiryUpdate(expires_at=None), db, make_current_user(tenant.id, role="reader"))

    assert exc_info.value.status_code == 403
