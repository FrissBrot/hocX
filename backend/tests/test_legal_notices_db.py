"""Rechtliches 1.10 gegen die Datenbank: Hinweise beim Öffnen (neue AVV-Version, einmalige Mitteilung
zu den Unterauftragsbearbeitern), Mail beim Veröffentlichen, Mandantentrennung."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import admin_dpa, dpa
from app.core.admin_security import CurrentAdmin
from app.core.security import RoleSummary
from app.models import Notification, PlatformAdmin
from app.notifications import platform as platform_notices
from app.services import dpa_service
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_tenant_rls import as_app

TEXT = "# AVV\n\nText für den Test."


# RLS-Testmodus: Vorbereitung braucht die Eigentümerrolle
pytestmark = pytest.mark.owner_setup(reason="leert dpa_version (Eigentümer: Trigger abschalten)")

def _admin(db) -> CurrentAdmin:
    row = PlatformAdmin(email=f"legal-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name="Owner", role="owner")
    db.add(row)
    db.flush()
    return CurrentAdmin(admin_id=row.id, admin_public_id=row.public_id, email=row.email, display_name=row.display_name, role="owner")


def _tenant_admin(db, tenant, email: str):
    account = make_app_user(db, email=email, tenant_id=tenant.id, role_code="admin")
    user = dataclasses.replace(
        make_current_user(tenant.id, role="admin", user_id=account.id),
        roles=(RoleSummary(public_id=uuid.uuid4(), name=None, system_key="admin"),),
    )
    return account, user


def _draft(db, label="1.0", valid_from=date(2026, 1, 1), change_summary=None):
    return dpa_service.create_version(
        db, version=f"{label}-{uuid.uuid4().hex[:6]}", valid_from=valid_from, title="AVV", body_markdown=TEXT, source_ref=None, admin_id=None,
        change_summary=change_summary,
    )


@pytest.fixture(autouse=True)
def _clean(db):
    db.execute(text("DELETE FROM tenant_dpa_acceptance"))
    db.execute(text("ALTER TABLE dpa_version DISABLE TRIGGER trg_dpa_version_immutable"))
    db.execute(text("DELETE FROM dpa_version"))
    db.execute(text("ALTER TABLE dpa_version ENABLE TRIGGER trg_dpa_version_immutable"))
    db.execute(text("DELETE FROM notification WHERE kind LIKE 'platform.%'"))
    db.flush()


def test_publishing_notifies_settings_managers_once_and_the_popup_shows_until_accepted(db):
    tenant = make_tenant(db)
    account, user = _tenant_admin(db, tenant, "legal-a@example.com")
    writer = make_app_user(db, email="legal-w@example.com", tenant_id=tenant.id, role_code="writer")
    owner = _admin(db)
    first = _draft(db, "1.0")
    admin_dpa.publish_dpa_version(first.public_id, admin_dpa.AdminDpaPublish(notify=False), db=db, admin=owner)
    dpa_service.accept(db, tenant_id=tenant.id, version_public_id=first.public_id, user_id=account.id, role="admin")
    assert dpa.get_legal_notices(db=db, user=user).dpa is None

    second = _draft(db, "2.0", valid_from=date(2026, 6, 1), change_summary="  Neuer Speicherort  ")
    result = admin_dpa.publish_dpa_version(second.public_id, None, db=db, admin=owner)

    rows = db.scalars(select(Notification).where(Notification.kind == platform_notices.KIND_DPA, Notification.tenant_id == tenant.id)).all()
    recipients = [row.recipient_id for row in rows]
    assert account.id in recipients and writer.id not in recipients  # nur settings.manage
    rows = [row for row in rows if row.recipient_id == account.id]
    assert result.notified_recipients is not None and result.notified_recipients >= 1
    notice = dpa.get_legal_notices(db=db, user=user).dpa
    assert notice is not None and notice.version == second.version and notice.previous_version == first.version
    assert notice.change_summary == "Neuer Speicherort"
    assert dpa.get_dpa_state(db=db, user=user).current.change_summary == "Neuer Speicherort"

    # Der Versand entfällt, sobald der Verein angenommen hat
    items = platform_notices.dpa_items_for(db, rows, account.id)
    assert items[rows[0].id]["previous"] == first.version and items[rows[0].id]["change_summary"] == "Neuer Speicherort"
    dpa_service.accept(db, tenant_id=tenant.id, version_public_id=second.public_id, user_id=account.id, role="admin")
    assert platform_notices.dpa_items_for(db, rows, account.id) == {}
    assert dpa.get_legal_notices(db=db, user=user).dpa is None

    logged = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'admin.dpa_version_published' ORDER BY id DESC LIMIT 1")).scalar_one()
    assert logged["notified"]["recipients"] == result.notified_recipients


def test_publish_without_notify_sends_nothing(db):
    tenant = make_tenant(db)
    _tenant_admin(db, tenant, "legal-silent@example.com")
    result = admin_dpa.publish_dpa_version(_draft(db).public_id, admin_dpa.AdminDpaPublish(notify=False), db=db, admin=_admin(db))
    assert result.notified_recipients is None
    assert db.scalar(select(Notification.id).where(Notification.kind == platform_notices.KIND_DPA)) is None


def test_legal_notices_require_settings_manage(db):
    tenant = make_tenant(db)
    account = make_app_user(db, email="legal-reader@example.com", tenant_id=tenant.id, role_code="reader")
    reader = make_current_user(tenant.id, role="reader", user_id=account.id)
    with pytest.raises(HTTPException) as exc_info:
        dpa.get_legal_notices(db=db, user=reader)
    assert exc_info.value.status_code == 403


def test_subprocessor_notice_shows_once_per_account_and_foreign_ids_are_404(db):
    tenant_a, tenant_b = make_tenant(db, "Verein A"), make_tenant(db, "Verein B")
    account_a, user_a = _tenant_admin(db, tenant_a, "legal-sub-a@example.com")
    account_b, user_b = _tenant_admin(db, tenant_b, "legal-sub-b@example.com")
    platform_notices.notify_subprocessors_changed(db, effective_date=date(2027, 2, 1), message="Neuer Mailversand")

    notice_a = dpa.get_legal_notices(db=db, user=user_a).subprocessors
    notice_b = dpa.get_legal_notices(db=db, user=user_b).subprocessors
    assert notice_a is not None and notice_a.effective_date == date(2027, 2, 1) and notice_a.message == "Neuer Mailversand"
    assert notice_b is not None and notice_a.id != notice_b.id

    # Fremde Mitteilung (anderes Konto, anderer Verein) und unbekannte ID: dieselbe 404
    for foreign in (notice_b.id, uuid.uuid4()):
        with pytest.raises(HTTPException) as exc_info:
            dpa.acknowledge_subprocessor_notice(dpa.LegalNoticeAck(id=foreign), db=db, user=user_a)
        assert exc_info.value.status_code == 404

    dpa.acknowledge_subprocessor_notice(dpa.LegalNoticeAck(id=notice_a.id), db=db, user=user_a)
    dpa.acknowledge_subprocessor_notice(dpa.LegalNoticeAck(id=notice_a.id), db=db, user=user_a)  # wiederholt: harmlos
    assert dpa.get_legal_notices(db=db, user=user_a).subprocessors is None
    assert dpa.get_legal_notices(db=db, user=user_b).subprocessors is not None

    # Eine neue Mitteilung erscheint wieder (einmal)
    # (eigener Zeitpunkt: der Dedupe-Schlüssel trennt Informationen sekundengenau)
    platform_notices.notify_subprocessors_changed(db, message="Noch eine Änderung", now=datetime.now(UTC) + timedelta(minutes=1))
    again = dpa.get_legal_notices(db=db, user=user_a).subprocessors
    assert again is not None and again.message == "Noch eine Änderung"
    assert account_b.id != account_a.id


def test_acknowledgements_are_tenant_isolated(db):
    tenant_a, tenant_b = make_tenant(db, "RLS A"), make_tenant(db, "RLS B")
    _account_a, user_a = _tenant_admin(db, tenant_a, "legal-rls-a@example.com")
    platform_notices.notify_subprocessors_changed(db)
    notice = dpa.get_legal_notices(db=db, user=user_a).subprocessors
    dpa.acknowledge_subprocessor_notice(dpa.LegalNoticeAck(id=notice.id), db=db, user=user_a)

    with as_app(db, tenant_b.id):
        assert db.scalar(text("SELECT count(*) FROM legal_notice_ack")) == 0
    with as_app(db, tenant_a.id):
        assert db.scalar(text("SELECT count(*) FROM legal_notice_ack")) == 1


def test_change_summary_is_editable_in_drafts_and_frozen_after_publishing(db):
    draft = _draft(db, "3.0")
    dpa_service.update_draft(db, draft, change_summary="Erste Fassung der Übersicht")
    assert draft.change_summary == "Erste Fassung der Übersicht"
    dpa_service.update_draft(db, draft, change_summary="")
    assert draft.change_summary is None
    dpa_service.update_draft(db, draft, change_summary="Was ist neu")
    dpa_service.publish(db, draft, admin_id=None)
    with pytest.raises(dpa_service.DpaError):
        dpa_service.update_draft(db, draft, change_summary="Nachträglich")
    # Auch direkt in der Datenbank unveränderlich (Trigger aus 0432)
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("UPDATE dpa_version SET change_summary = 'x' WHERE id = :id"), {"id": draft.id})
