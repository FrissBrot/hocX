"""Unterauftragsbearbeiter gegen die Datenbank (LEG-004, Migration 0332): Pflege, öffentliche
Liste, Systemstatus, Benachrichtigung der Vereins-Admins."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import text

from app.api.routes import admin_subprocessors, public_catalog
from app.core.admin_security import CurrentAdmin
from app.models import PlatformAdmin
from app.notifications import platform as platform_notices
from app.services import subprocessor_service, system_health_service
from tests.factories import make_app_user, make_tenant
from tests.test_share_link_routes import _FakeRequest


def _admin(db) -> CurrentAdmin:
    row = PlatformAdmin(email=f"sub-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name="Owner", role="owner")
    db.add(row)
    db.flush()
    return CurrentAdmin(admin_id=row.id, admin_public_id=row.public_id, email=row.email, display_name=row.display_name, role="owner")


def _payload(name="Beispiel Hosting AG", **overrides) -> admin_subprocessors.SubprocessorCreate:
    values = dict(name=name, purpose="Betrieb der Server", country="Schweiz", data_categories="Alle Daten der Plattform", sort_order=10)
    values.update(overrides)
    return admin_subprocessors.SubprocessorCreate(**values)


@pytest.fixture(autouse=True)
def _empty_list(db):
    db.execute(text("DELETE FROM subprocessor"))
    db.execute(text("UPDATE subprocessor_list_state SET changed_at = NULL"))
    db.execute(text("DELETE FROM notification WHERE kind = 'platform.subprocessors_changed'"))
    db.flush()


def _public(db):
    return public_catalog.list_public_subprocessors(_FakeRequest(), Response(), db)


def test_empty_list_is_public_empty_and_the_system_status_warns(db):
    public = _public(db)
    assert public.items == [] and public.changed_at is None

    check = system_health_service._check_subprocessors(db)
    assert (check.key, check.status, check.params) == ("subprocessors", "warning", {"count": 0})


def test_admin_entries_appear_on_the_public_list_in_order_without_internal_fields(db):
    admin = _admin(db)
    admin_subprocessors.create_subprocessor(_payload("Zweiter", sort_order=20), db=db, admin=admin)
    admin_subprocessors.create_subprocessor(_payload("Erster", sort_order=10), db=db, admin=admin)

    public = _public(db)

    assert [item.name for item in public.items] == ["Erster", "Zweiter"]
    assert set(public.items[0].model_dump()) == {"name", "purpose", "country", "data_categories"}
    assert public.changed_at is not None
    assert system_health_service._check_subprocessors(db).status == "ok"


def test_update_and_delete_move_the_public_state_and_are_audited(db):
    admin = _admin(db)
    listing = admin_subprocessors.create_subprocessor(_payload(), db=db, admin=admin)
    entry_id = listing.items[0].id
    db.execute(text("UPDATE subprocessor_list_state SET changed_at = now() - interval '1 day'"))
    before = subprocessor_service.changed_at(db)

    admin_subprocessors.update_subprocessor(entry_id, admin_subprocessors.SubprocessorUpdate(country="Deutschland"), db=db, admin=admin)
    assert _public(db).items[0].country == "Deutschland"
    assert subprocessor_service.changed_at(db) > before

    assert admin_subprocessors.delete_subprocessor(entry_id, db=db, admin=admin).items == []
    assert _public(db).items == [] and _public(db).changed_at is not None  # Stand bleibt nach dem Löschen
    actions = list(db.scalars(text("SELECT action FROM audit_log WHERE actor_email = :e ORDER BY id"), {"e": admin.email}))
    assert actions == ["admin.subprocessor_created", "admin.subprocessor_updated", "admin.subprocessor_deleted"]
    with pytest.raises(HTTPException) as exc_info:
        admin_subprocessors.delete_subprocessor(entry_id, db=db, admin=admin)
    assert exc_info.value.status_code == 404


def test_unchanged_update_neither_notifies_nor_moves_the_state(db):
    admin = _admin(db)
    listing = admin_subprocessors.create_subprocessor(_payload(), db=db, admin=admin)
    db.execute(text("DELETE FROM notification WHERE kind = 'platform.subprocessors_changed'"))
    before = subprocessor_service.changed_at(db)

    admin_subprocessors.update_subprocessor(listing.items[0].id, admin_subprocessors.SubprocessorUpdate(country="Schweiz"), db=db, admin=admin)

    assert subprocessor_service.changed_at(db) == before
    assert db.scalar(text("SELECT count(*) FROM notification WHERE kind = 'platform.subprocessors_changed'")) == 0


def test_change_notifies_exactly_the_settings_managers_of_every_tenant_once_a_day(db):
    first, second = make_tenant(db, "Erster Verein"), make_tenant(db, "Zweiter Verein")
    admin_a = make_app_user(db, email="sub-admin-a@example.com", tenant_id=first.id, role_code="admin")
    admin_b = make_app_user(db, email="sub-admin-b@example.com", tenant_id=second.id, role_code="admin")
    writer = make_app_user(db, email="sub-writer@example.com", tenant_id=first.id, role_code="writer")
    reader = make_app_user(db, email="sub-reader@example.com", tenant_id=first.id, role_code="reader")
    inactive = make_app_user(db, email="sub-inactive@example.com", tenant_id=second.id, role_code="admin", is_active=False)
    platform = _admin(db)

    admin_subprocessors.create_subprocessor(_payload(), db=db, admin=platform)
    admin_subprocessors.create_subprocessor(_payload("Zweiter Anbieter"), db=db, admin=platform)  # selber Tag: keine zweite Mitteilung

    rows = db.execute(
        text("SELECT tenant_id, recipient_id FROM notification WHERE kind = 'platform.subprocessors_changed' AND recipient_id = ANY(:ids)"),
        {"ids": [admin_a.id, admin_b.id, writer.id, reader.id, inactive.id]},
    ).all()
    assert sorted(tuple(row) for row in rows) == sorted([(first.id, admin_a.id), (second.id, admin_b.id)])
    managers = platform_notices.settings_managers_by_tenant(db)
    assert admin_a.id in managers[first.id] and writer.id not in managers[first.id] and admin_b.id not in managers[first.id]


def test_public_listing_is_rate_limited(db, monkeypatch):
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(public_catalog, "enforce_rate_limit", lambda key, *, limit, period_seconds, fail_open: calls.append((key.split(":")[0], limit)))

    _public(db)

    assert calls == [("public-subprocessors", public_catalog.SUBPROCESSORS_LIMIT_PER_MINUTE)]
