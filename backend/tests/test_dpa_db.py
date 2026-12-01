"""Auftragsbearbeitungsvertrag gegen die Datenbank (LEG-003, Migration 0331): Veröffentlichen als
Schalter, Annahme je Verein, Mandantentrennung (RLS), Unveränderlichkeit, Plattform-Übersicht."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.api.routes import admin_dpa, dpa
from app.core.admin_security import CurrentAdmin
from app.core.security import RoleSummary
from app.models import PlatformAdmin
from app.models.legal_entities import DpaVersion, TenantDpaAcceptance
from app.services import dpa_service
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_tenant_rls import as_app

TEXT = "# AVV\n\nEntwurf für den Test."


def _admin(db) -> CurrentAdmin:
    row = PlatformAdmin(email=f"dpa-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name="Owner", role="owner")
    db.add(row)
    db.flush()
    return CurrentAdmin(admin_id=row.id, admin_public_id=row.public_id, email=row.email, display_name=row.display_name, role="owner")


def _version(db, version="1.0", *, published=True, valid_from: date | None = None, body=TEXT) -> DpaVersion:
    row = dpa_service.create_version(
        db, version=f"{version}-{uuid.uuid4().hex[:6]}", valid_from=valid_from or date(2026, 1, 1), title="Auftragsbearbeitungsvertrag",
        body_markdown=body, source_ref="docs/legal/avv-entwurf.md", admin_id=None,
    )
    if published:
        dpa_service.publish(db, row, admin_id=None)
    return row


def _tenant_admin(db, tenant, email: str):
    account = make_app_user(db, email=email, tenant_id=tenant.id, role_code="admin")
    user = dataclasses.replace(
        make_current_user(tenant.id, role="admin", user_id=account.id),
        roles=(RoleSummary(public_id=uuid.uuid4(), name=None, system_key="admin"),),
    )
    return account, user


pytestmark = pytest.mark.owner_setup(reason="Vorbereitung schaltet den Trigger von dpa_version ab (nur als Eigentümerin möglich)")


@pytest.fixture(autouse=True)
def _no_other_versions(db):
    """Die aktuelle Version ist plattformweit: Reste anderer Tests würden sie verschieben."""
    db.execute(text("DELETE FROM tenant_dpa_acceptance"))
    db.execute(text("ALTER TABLE dpa_version DISABLE TRIGGER trg_dpa_version_immutable"))
    db.execute(text("DELETE FROM dpa_version"))
    db.execute(text("ALTER TABLE dpa_version ENABLE TRIGGER trg_dpa_version_immutable"))
    db.flush()


# ── Veröffentlicht = angeboten ───────────────────────────────────────


def test_nothing_is_offered_without_a_published_version(db):
    tenant = make_tenant(db)
    _account, user = _tenant_admin(db, tenant, "dpa-a@example.com")
    draft = _version(db, published=False)

    state = dpa.get_dpa_state(db=db, user=user)

    assert state.available is False and state.current is None and state.pending is False and state.history == []
    with pytest.raises(HTTPException) as exc_info:
        dpa.download_dpa_document(draft.public_id, db=db, user=user)
    assert exc_info.value.status_code == 404
    with pytest.raises(HTTPException) as exc_info:
        dpa.accept_dpa(dpa.DpaAccept(version_id=draft.public_id), db=db, user=user)
    assert exc_info.value.status_code == 409 and exc_info.value.detail["code"] == "not_current"


def test_published_version_with_future_valid_from_is_not_current_yet(db):
    _version(db, "0.9", valid_from=date(2026, 1, 1))
    future = _version(db, "2.0", valid_from=dpa_service.today() + timedelta(days=30))

    assert dpa_service.current_version(db).version.startswith("0.9")
    assert dpa_service.current_version(db, on=future.valid_from).id == future.id


def test_reading_and_accepting_need_settings_manage(db):
    tenant = make_tenant(db)
    current = _version(db)
    for role in ("writer", "kassier", "reader"):
        user = make_current_user(tenant.id, role=role)
        for call in (
            lambda: dpa.get_dpa_state(db=db, user=user),
            lambda: dpa.download_dpa_document(current.public_id, db=db, user=user),
            lambda: dpa.accept_dpa(dpa.DpaAccept(version_id=current.public_id), db=db, user=user),
        ):
            with pytest.raises(HTTPException) as exc_info:
                call()
            assert exc_info.value.status_code == 403, role


def test_accepting_needs_a_recent_strong_login(db):
    tenant = make_tenant(db)
    current = _version(db)
    _account, user = _tenant_admin(db, tenant, "dpa-stale@example.com")
    stale = dataclasses.replace(user, auth_time=datetime.now(UTC) - timedelta(days=2))

    with pytest.raises(HTTPException) as exc_info:
        dpa.accept_dpa(dpa.DpaAccept(version_id=current.public_id), db=db, user=stale)

    assert exc_info.value.status_code == 403 and exc_info.value.detail["code"] == "step_up_required"
    assert db.query(TenantDpaAcceptance).filter(TenantDpaAcceptance.tenant_id == tenant.id).count() == 0


# ── Annahme ──────────────────────────────────────────────────────────


def test_accept_stores_version_time_account_id_role_and_hash(db):
    tenant = make_tenant(db)
    current = _version(db)
    account, user = _tenant_admin(db, tenant, "dpa-b@example.com")

    state = dpa.accept_dpa(dpa.DpaAccept(version_id=current.public_id), db=db, user=user)

    assert state.accepted_current is True and state.pending is False
    row = db.query(TenantDpaAcceptance).filter(TenantDpaAcceptance.tenant_id == tenant.id).one()
    assert (row.dpa_version_id, row.accepted_by_user_id, row.accepted_role) == (current.id, account.id, "admin")
    assert row.content_sha256 == dpa_service.content_hash(TEXT) and row.accepted_at is not None
    assert state.history[0].accepted_by_name == account.display_name
    logged = db.scalar(text("SELECT count(*) FROM audit_log WHERE action = 'dpa.accepted' AND tenant_id = :t"), {"t": tenant.id})
    assert logged == 1


def test_accepting_twice_or_an_outdated_version_is_refused(db):
    tenant = make_tenant(db)
    old = _version(db, "1.0", valid_from=date(2026, 1, 1))
    _account, user = _tenant_admin(db, tenant, "dpa-c@example.com")
    dpa.accept_dpa(dpa.DpaAccept(version_id=old.public_id), db=db, user=user)
    with pytest.raises(HTTPException) as exc_info:
        dpa.accept_dpa(dpa.DpaAccept(version_id=old.public_id), db=db, user=user)
    assert exc_info.value.detail["code"] == "already_accepted"

    new = _version(db, "2.0", valid_from=date(2026, 6, 1))
    with pytest.raises(HTTPException) as exc_info:
        dpa.accept_dpa(dpa.DpaAccept(version_id=old.public_id), db=db, user=user)
    assert exc_info.value.detail["code"] == "not_current"
    assert dpa.accept_dpa(dpa.DpaAccept(version_id=new.public_id), db=db, user=user).accepted_current is True


def test_new_version_only_raises_a_hint_and_keeps_the_history(db):
    tenant = make_tenant(db)
    old = _version(db, "1.0", valid_from=date(2026, 1, 1))
    _account, user = _tenant_admin(db, tenant, "dpa-d@example.com")
    dpa.accept_dpa(dpa.DpaAccept(version_id=old.public_id), db=db, user=user)

    new = _version(db, "2.0", valid_from=date(2026, 6, 1))
    state = dpa.get_dpa_state(db=db, user=user)

    assert state.pending is True and state.accepted_current is False and state.current.id == new.public_id
    assert [item.version_id for item in state.history] == [old.public_id]
    # Die früher angenommene Version bleibt herunterladbar (Nachweis)
    assert dpa.download_dpa_document(old.public_id, db=db, user=user).body == TEXT.encode("utf-8")


def test_document_download_is_an_attachment_with_a_safe_filename(db):
    tenant = make_tenant(db)
    current = _version(db)
    _account, user = _tenant_admin(db, tenant, "dpa-e@example.com")

    response = dpa.download_dpa_document(current.public_id, db=db, user=user)

    assert response.media_type.startswith("text/markdown")
    assert response.headers["content-disposition"] == f'attachment; filename="avv-{current.version}.md"'
    assert response.headers["x-content-type-options"] == "nosniff"


# ── Mandantentrennung ────────────────────────────────────────────────


def test_acceptances_of_other_tenants_are_invisible(db):
    mine, other = make_tenant(db, "Mein Verein"), make_tenant(db, "Anderer Verein")
    old = _version(db, "1.0", valid_from=date(2026, 1, 1))
    _a, other_admin = _tenant_admin(db, other, "dpa-other@example.com")
    dpa.accept_dpa(dpa.DpaAccept(version_id=old.public_id), db=db, user=other_admin)
    _version(db, "2.0", valid_from=date(2026, 6, 1))
    _b, my_admin = _tenant_admin(db, mine, "dpa-mine@example.com")

    state = dpa.get_dpa_state(db=db, user=my_admin)

    assert state.history == []
    # Die ältere Version hat nur der andere Verein angenommen: für mich wie unbekannt
    with pytest.raises(HTTPException) as exc_info:
        dpa.download_dpa_document(old.public_id, db=db, user=my_admin)
    assert exc_info.value.status_code == 404
    with pytest.raises(HTTPException) as unknown:
        dpa.download_dpa_document(uuid.uuid4(), db=db, user=my_admin)
    assert (exc_info.value.status_code, exc_info.value.detail) == (unknown.value.status_code, unknown.value.detail)


def test_row_level_security_hides_and_rejects_foreign_acceptances(db):
    mine, other = make_tenant(db), make_tenant(db)
    current = _version(db)
    for tenant in (mine, other):
        dpa_service.accept(db, tenant_id=tenant.id, version_public_id=current.public_id, user_id=None, role="admin")
    db.flush()

    spare = _version(db, "9.9")
    mine_id, other_id, spare_id = mine.id, other.id, spare.id

    with as_app(db, mine_id):
        visible = list(db.scalars(text("SELECT tenant_id FROM tenant_dpa_acceptance")))
        assert visible == [mine_id]
        with pytest.raises(DBAPIError, match="row-level security"):
            with db.begin_nested():
                db.execute(
                    text("INSERT INTO tenant_dpa_acceptance (tenant_id, dpa_version_id, accepted_role, content_sha256) VALUES (:t, :v, 'admin', :h)"),
                    {"t": other_id, "v": spare_id, "h": "0" * 64},
                )


def test_tenant_deletion_removes_its_acceptances_and_account_deletion_keeps_the_proof(db):
    tenant = make_tenant(db)
    current = _version(db)
    account, user = _tenant_admin(db, tenant, "dpa-f@example.com")
    dpa.accept_dpa(dpa.DpaAccept(version_id=current.public_id), db=db, user=user)

    # Konto fällt weg (ON DELETE SET NULL): Zeitpunkt, Rolle und Version bleiben als Nachweis
    db.execute(text("UPDATE tenant_dpa_acceptance SET accepted_by_user_id = NULL WHERE tenant_id = :t AND accepted_by_user_id = :u"),
               {"t": tenant.id, "u": account.id})
    db.expire_all()
    state = dpa.get_dpa_state(db=db, user=user)
    assert state.history[0].accepted_by_name is None and state.history[0].accepted_role == "admin"

    # Mandantenlöschung nimmt die Annahmen mit (ON DELETE CASCADE), Kontolöschung setzt nur das
    # Konto auf NULL. Geprüft am Fremdschlüssel selbst: ein rohes DELETE FROM tenant scheitert im
    # Test an anderen Tabellen (audit_log), die die echte Löschung vorher aufräumt.
    rules = dict(db.execute(text(
        "SELECT a.attname, c.confdeltype FROM pg_constraint c "
        "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1] "
        "WHERE c.conrelid = 'public.tenant_dpa_acceptance'::regclass AND c.contype = 'f'"
    )).all())
    assert rules["tenant_id"] == "c" and rules["accepted_by_user_id"] == "n" and rules["dpa_version_id"] == "r"


# ── Unveränderlichkeit ───────────────────────────────────────────────


def test_published_versions_and_acceptances_cannot_be_rewritten(db):
    tenant = make_tenant(db)
    current = _version(db)
    dpa_service.accept(db, tenant_id=tenant.id, version_public_id=current.public_id, user_id=None, role="admin")
    db.flush()

    with pytest.raises(dpa_service.DpaError):
        dpa_service.update_draft(db, current, body_markdown="Anderer Text")
    with pytest.raises(dpa_service.DpaError):
        dpa_service.delete_draft(db, current)
    for statement in (
        "UPDATE dpa_version SET body_markdown = 'x' WHERE id = :v",
        "UPDATE dpa_version SET published_at = NULL WHERE id = :v",
        "DELETE FROM dpa_version WHERE id = :v",
        "UPDATE tenant_dpa_acceptance SET accepted_at = now() - interval '1 year' WHERE dpa_version_id = :v",
        "UPDATE tenant_dpa_acceptance SET accepted_role = 'x' WHERE dpa_version_id = :v",
    ):
        with pytest.raises(DBAPIError):
            with db.begin_nested():
                db.execute(text(statement), {"v": current.id})


def test_drafts_can_be_changed_and_deleted(db):
    draft = _version(db, published=False)

    dpa_service.update_draft(db, draft, body_markdown="Neuer Text", title="Neu")
    assert draft.content_sha256 == dpa_service.content_hash("Neuer Text")
    dpa_service.delete_draft(db, draft)
    assert dpa_service.list_versions(db) == []


# ── Plattform-Admin ──────────────────────────────────────────────────


def test_admin_publishes_a_draft_and_sees_who_accepted_which_version(db):
    admin = _admin(db)
    accepted, outdated, none = make_tenant(db, "A angenommen"), make_tenant(db, "B veraltet"), make_tenant(db, "C nichts")
    old = _version(db, "1.0", valid_from=date(2026, 1, 1))
    for tenant in (accepted, outdated):
        dpa_service.accept(db, tenant_id=tenant.id, version_public_id=old.public_id, user_id=None, role="admin")
    created = admin_dpa.create_dpa_version(
        admin_dpa.AdminDpaVersionCreate(version=f"2.0-{uuid.uuid4().hex[:6]}", valid_from=date(2026, 6, 1), title="AVV 2", body_markdown="Neu"),
        db=db, admin=admin,
    )
    assert created.published_at is None and created.is_current is False
    assert dpa_service.current_version(db).id == old.id  # Entwurf ändert nichts für Vereine

    published = admin_dpa.publish_dpa_version(created.id, db=db, admin=admin)
    assert published.published_at is not None and published.is_current is True
    dpa_service.accept(db, tenant_id=accepted.id, version_public_id=created.id, user_id=None, role="admin")
    db.flush()

    def names(status: str) -> set[str]:
        return {item["tenant_name"] for item in admin_dpa.list_dpa_acceptances(status=status, offset=0, limit=100, db=db)["items"]}

    assert "A angenommen" in names("current") and "B veraltet" not in names("current")
    assert "B veraltet" in names("outdated") and "A angenommen" not in names("outdated")
    assert "C nichts" in names("none") and "A angenommen" not in names("none")
    overview = admin_dpa.list_dpa_acceptances(status="all", offset=0, limit=100, db=db)
    assert overview["counts"]["accepted_current"] == 1 and overview["counts"]["accepted_any"] == 2
    row = next(item for item in overview["items"] if item["tenant_name"] == "A angenommen")
    assert row["is_current"] is True and set(row) == {"tenant_id", "tenant_name", "version", "accepted_at", "accepted_role", "is_current"}
    actions = set(db.scalars(text("SELECT action FROM audit_log WHERE actor_email = :e"), {"e": admin.email}))
    assert {"admin.dpa_version_created", "admin.dpa_version_published"} <= actions


def test_admin_cannot_change_or_delete_a_published_version(db):
    admin = _admin(db)
    current = _version(db)

    with pytest.raises(HTTPException) as exc_info:
        admin_dpa.update_dpa_version(current.public_id, admin_dpa.AdminDpaVersionUpdate(body_markdown="x"), db=db, admin=admin)
    assert exc_info.value.status_code == 409 and exc_info.value.detail["code"] == "published_immutable"
    with pytest.raises(HTTPException) as exc_info:
        admin_dpa.delete_dpa_version(current.public_id, db=db, admin=admin)
    assert exc_info.value.status_code == 409
    with pytest.raises(HTTPException) as exc_info:
        admin_dpa.publish_dpa_version(current.public_id, db=db, admin=admin)
    assert exc_info.value.detail["code"] == "already_published"
