"""Verzeichnis der Datenschutzverletzungen gegen die Datenbank (1.10, Migration 0431): Nummern,
Status/Abschluss, betroffene Vereine, Meldung nur an den gewählten Verein, Audit, Aufbewahrung, RLS."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import admin_privacy_breaches as routes
from app.core.admin_security import CurrentAdmin
from app.models import Notification, PlatformAdmin
from app.models.legal_entities import PrivacyBreach
from app.notifications import platform as platform_notices
from app.services import privacy_breach_service as service
from tests.factories import make_app_user, make_tenant
from tests.test_tenant_rls import as_app


# RLS-Testmodus: Vorbereitung braucht die Eigentümerrolle
pytestmark = pytest.mark.owner_setup(reason="leert das Register privacy_breach (für hocx_app nicht löschbar, nur Purge-Funktion)")

def _admin(db) -> CurrentAdmin:
    row = PlatformAdmin(email=f"breach-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name="Owner", role="owner")
    db.add(row)
    db.flush()
    return CurrentAdmin(admin_id=row.id, admin_public_id=row.public_id, email=row.email, display_name=row.display_name, role="owner")


@pytest.fixture(autouse=True)
def _clean(db, monkeypatch):
    db.execute(text("DELETE FROM privacy_breach"))
    db.execute(text("DELETE FROM notification WHERE kind = 'platform.privacy_breach'"))
    db.flush()
    monkeypatch.setattr(routes, "enforce_rate_limit", lambda *args, **kwargs: None)


def _create(db, admin, *, hours_ago=1, **values):
    payload = routes.BreachCreate(title="Export an falsche Adresse", discovered_at=datetime.now(UTC) - timedelta(hours=hours_ago), **values)
    return routes.create_privacy_breach(payload, db=db, admin=admin)


def test_references_count_up_per_year_and_creation_is_audited(db):
    admin = _admin(db)
    first = _create(db, admin)
    second = _create(db, admin)
    year = datetime.now(UTC).year
    assert first.reference == f"{year}-001" and second.reference == f"{year}-002"
    assert first.status == "suspected" and first.closed_at is None and first.retention_years == service.RETENTION_YEARS
    logged = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'admin.privacy_breach_created' ORDER BY id DESC LIMIT 1")).scalar_one()
    assert logged["reference"] == second.reference and "title" in logged["fields"]
    assert "falsche Adresse" not in str(logged)  # Freitexte nie im Audit-Log


def test_update_closes_reopens_and_validates(db):
    admin = _admin(db)
    created = _create(db, admin)
    closed = routes.update_privacy_breach(created.id, routes.BreachUpdate(status="closed", nature="Mail an falsche Person"), db=db, admin=admin)
    assert closed.status == "closed" and closed.closed_at is not None and closed.nature == "Mail an falsche Person"
    reopened = routes.update_privacy_breach(created.id, routes.BreachUpdate(status="confirmed"), db=db, admin=admin)
    assert reopened.closed_at is None

    with pytest.raises(HTTPException) as exc_info:
        routes.update_privacy_breach(created.id, routes.BreachUpdate(authority_status="notified"), db=db, admin=admin)
    assert exc_info.value.status_code == 409 and exc_info.value.detail["code"] == "authority_date"

    now = datetime.now(UTC)
    with pytest.raises(HTTPException) as exc_info:
        routes.update_privacy_breach(created.id, routes.BreachUpdate(occurred_from=now, occurred_until=now - timedelta(days=1)), db=db, admin=admin)
    assert exc_info.value.detail["code"] == "period"

    with pytest.raises(HTTPException) as exc_info:
        routes.get_privacy_breach(uuid.uuid4(), db=db, admin=admin)
    assert exc_info.value.status_code == 404


def test_notification_goes_only_to_the_selected_tenant_and_marks_the_deadline(db):
    admin = _admin(db)
    tenant_a, tenant_b = make_tenant(db, "Betroffen A"), make_tenant(db, "Betroffen B")
    admin_a = make_app_user(db, email="breach-a@example.com", tenant_id=tenant_a.id, role_code="admin")
    admin_b = make_app_user(db, email="breach-b@example.com", tenant_id=tenant_b.id, role_code="admin")
    created = _create(db, admin, hours_ago=50, data_categories=["contact"])
    routes.add_privacy_breach_tenant(created.id, routes.BreachTenantAdd(tenant_id=tenant_a.public_id, persons_estimate=12), db=db, admin=admin)
    detail = routes.add_privacy_breach_tenant(created.id, routes.BreachTenantAdd(tenant_id=tenant_b.public_id), db=db, admin=admin)
    assert detail.overdue is True and detail.tenants == 2 and detail.tenants_notified == 0

    with pytest.raises(HTTPException) as exc_info:
        routes.add_privacy_breach_tenant(created.id, routes.BreachTenantAdd(tenant_id=tenant_a.public_id), db=db, admin=admin)
    assert exc_info.value.detail["code"] == "tenant_exists"
    with pytest.raises(HTTPException):
        routes.add_privacy_breach_tenant(created.id, routes.BreachTenantAdd(tenant_id=uuid.uuid4()), db=db, admin=admin)

    entry_a = next(item for item in detail.affected_tenants if item.tenant_name == "Betroffen A")
    preview = routes.preview_privacy_breach_notice(created.id, db=db, admin=admin)
    assert {item.entry_id for item in preview} == {item.id for item in detail.affected_tenants}

    notified = routes.notify_privacy_breach_tenants(
        created.id, routes.BreachNotify(entry_ids=[entry_a.id], message="Erstmeldung\n\nDetails folgen."), db=db, admin=admin,
    )
    rows = db.scalars(select(Notification).where(Notification.kind == platform_notices.KIND_BREACH)).all()
    assert {(row.tenant_id, row.recipient_id) for row in rows if row.recipient_id in (admin_a.id, admin_b.id)} == {(tenant_a.id, admin_a.id)}
    assert all(row.tenant_id == tenant_a.id for row in rows)
    assert rows[0].payload == {"reference": created.reference, "message": "Erstmeldung\n\nDetails folgen."}
    first_at = next(item for item in notified.affected_tenants if item.id == entry_a.id).notified_at
    assert first_at is not None and notified.tenants_notified == 1 and notified.overdue is True  # B fehlt noch

    # Nachmeldung: eigene Mail, Erstmeldung-Zeitpunkt bleibt
    again = routes.notify_privacy_breach_tenants(created.id, routes.BreachNotify(entry_ids=[entry_a.id], message="Nachmeldung"), db=db, admin=admin)
    assert next(item for item in again.affected_tenants if item.id == entry_a.id).notified_at == first_at
    assert db.scalar(select(Notification.id).where(Notification.kind == platform_notices.KIND_BREACH, Notification.recipient_id == admin_a.id).offset(1)) is not None

    # Gemeldete Vereine bleiben als Nachweis; fremde Eintrags-ID → 404
    with pytest.raises(HTTPException) as exc_info:
        routes.remove_privacy_breach_tenant(created.id, entry_a.id, db=db, admin=admin)
    assert exc_info.value.detail["code"] == "tenant_notified"
    other = _create(db, admin)
    with pytest.raises(HTTPException) as exc_info:
        routes.notify_privacy_breach_tenants(other.id, routes.BreachNotify(entry_ids=[entry_a.id], message="x"), db=db, admin=admin)
    assert exc_info.value.status_code == 404

    logged = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'admin.privacy_breach_tenants_notified' ORDER BY id DESC LIMIT 1")).scalar_one()
    assert logged["tenants"][0]["tenant_id"] == tenant_a.id and "Nachmeldung" not in str(logged)


def test_deleted_tenant_keeps_its_name_in_the_register(db):
    admin = _admin(db)
    tenant = make_tenant(db, "Wird gelöscht")
    created = _create(db, admin)
    routes.add_privacy_breach_tenant(created.id, routes.BreachTenantAdd(tenant_id=tenant.public_id), db=db, admin=admin)
    db.execute(text("DELETE FROM tenant WHERE id = :id"), {"id": tenant.id})
    db.flush()
    db.expire_all()
    detail = routes.get_privacy_breach(created.id, db=db, admin=admin)
    assert [(item.tenant_name, item.tenant_id) for item in detail.affected_tenants] == [("Wird gelöscht", None)]
    assert db.execute(text("SELECT count(*) FROM audit_log WHERE action = 'admin.privacy_breach_viewed'")).scalar_one() >= 1


def test_list_counts_cover_all_entries_and_filters(db):
    admin = _admin(db)
    _create(db, admin)
    closed = _create(db, admin)
    routes.update_privacy_breach(closed.id, routes.BreachUpdate(status="dismissed"), db=db, admin=admin)
    listing = routes.list_privacy_breaches(status="open", offset=0, limit=50, db=db, admin=admin)
    assert listing.total == 1 and listing.counts["total"] == 2 and listing.counts["open"] == 1
    assert routes.list_privacy_breaches(status="dismissed", offset=0, limit=50, db=db, admin=admin).total == 1


def test_retention_deletes_only_closed_entries_five_years_after_the_last_event(db):
    admin = _admin(db)
    old = _create(db, admin)
    recent = _create(db, admin)
    still_open = _create(db, admin)
    for item in (old, recent):
        routes.update_privacy_breach(item.id, routes.BreachUpdate(status="closed"), db=db, admin=admin)
    long_ago = datetime.now(UTC) - service.RETENTION - timedelta(days=1)
    db.execute(text("UPDATE privacy_breach SET closed_at = :at, discovered_at = :at WHERE public_id = :id"), {"at": long_ago, "id": old.id})
    db.execute(text("UPDATE privacy_breach SET discovered_at = :at WHERE public_id = :id"), {"at": long_ago, "id": still_open.id})
    db.flush()

    assert service.purge(db) == 1
    remaining = set(db.scalars(select(PrivacyBreach.public_id)))
    assert remaining == {recent.id, still_open.id}


def test_affected_tenants_are_isolated_under_rls(db):
    admin = _admin(db)
    tenant_a, tenant_b = make_tenant(db, "RLS Breach A"), make_tenant(db, "RLS Breach B")
    created = _create(db, admin)
    routes.add_privacy_breach_tenant(created.id, routes.BreachTenantAdd(tenant_id=tenant_a.public_id), db=db, admin=admin)
    with as_app(db, tenant_b.id):
        assert db.scalar(text("SELECT count(*) FROM privacy_breach_tenant")) == 0
    with as_app(db, None):
        assert db.scalar(text("SELECT count(*) FROM privacy_breach_tenant")) == 1


def test_app_role_cannot_delete_the_register_only_purge_with_floor(db):
    """0491: hocx_app löscht Einträge nie direkt, nur über die Aufbewahrungsfunktion mit 5-Jahres-Untergrenze."""
    from app.core.db import engine

    with engine.connect() as connection:
        has = connection.execute(text("SELECT has_table_privilege('hocx_app', 'public.privacy_breach', 'DELETE')")).scalar()
        assert has is False
    admin = _admin(db)
    entry = _create(db, admin)
    routes.update_privacy_breach(entry.id, routes.BreachUpdate(status="closed"), db=db, admin=admin)
    # Ein «zu junger» Stichtag wird auf 5 Jahre zurückgesetzt: nichts wird gelöscht
    assert db.execute(text("SELECT public.hocx_privacy_breach_purge(now() + interval '1 day')")).scalar() == 0
    assert db.scalar(select(PrivacyBreach.id).where(PrivacyBreach.public_id == entry.id)) is not None
