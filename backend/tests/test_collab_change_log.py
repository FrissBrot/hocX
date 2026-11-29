"""Änderungsverlauf der Protokolle (Collaboration 1.7, Entscheid Frage 4 = B, Migration 0284).

Anzeige «zuletzt geändert von X» je Block, Aufbewahrung 365 Tage, Kontolöschung, fremder
Mandant, Vereinsexport und Datenauskunft (analog Datenschutz-Entscheid F-6)."""
from __future__ import annotations

import io
import secrets
from dataclasses import replace

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook
from sqlalchemy import select, text

from app.api.routes import protocol_elements as element_routes
from app.models import ProtocolChangeLog
from app.services import collab_events
from app.services.data_export import personal
from tests.factories import (
    make_app_user,
    make_current_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)


def _setup(db, label: str = "a"):
    tenant = make_tenant(db, f"Verlauf {label}")
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id, protocol_number=f"V-{label}")
    element = make_protocol_element(db, protocol.id, section_name="Finanzen")
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={}, element_type_code="text")
    account = make_app_user(db, email=f"verlauf-{label}-{tenant.id}@example.com", first_name="Vera", last_name=label.upper(), tenant_id=tenant.id, role_code="writer")
    user = replace(make_current_user(tenant.id, role="writer", user_id=account.id), user_public_id=account.public_id)
    return tenant, protocol, element, block, account, user


def _note(db, protocol, element, block, account, kind="text"):
    collab_events.note_change(db, protocol.id, kind, actor_user_id=account.id, element_id=element.id, block_id=block.id)
    db.commit()


def test_block_changes_show_the_latest_change_per_block(db):
    tenant, protocol, element, block, account, user = _setup(db)
    other = make_app_user(db, email=f"zweite-{tenant.id}@example.com", first_name="Zora", last_name="Zwei", tenant_id=tenant.id)
    _note(db, protocol, element, block, account, "text")
    _note(db, protocol, element, block, other, "config")
    [change] = element_routes.list_protocol_block_changes(protocol.public_id, db=db, user=user)
    assert change.block_id == block.public_id and change.element_id == element.public_id
    assert change.changed_by == "Zora Zwei" and change.kind == "config" and change.revision == 2


def test_block_changes_of_a_foreign_protocol_are_not_found(db):
    _, protocol_a, element_a, block_a, account_a, _ = _setup(db, "a")
    _, _, _, _, _, user_b = _setup(db, "b")
    _note(db, protocol_a, element_a, block_a, account_a)
    with pytest.raises(HTTPException) as exc_info:
        element_routes.list_protocol_block_changes(protocol_a.public_id, db=db, user=user_b)
    assert exc_info.value.status_code == 404


def test_retention_deletes_only_old_entries(db):
    _, protocol, element, block, account, _ = _setup(db)
    _note(db, protocol, element, block, account)
    _note(db, protocol, element, block, account, "config")
    old_id = db.scalar(select(ProtocolChangeLog.id).where(ProtocolChangeLog.protocol_id == protocol.id, ProtocolChangeLog.kind == "text"))
    db.execute(text("UPDATE protocol_change_log SET created_at = now() - interval '366 days' WHERE id = :id"), {"id": old_id})
    assert collab_events.purge_change_log(db, retention_days=365) >= 1
    kinds = db.scalars(select(ProtocolChangeLog.kind).where(ProtocolChangeLog.protocol_id == protocol.id)).all()
    assert kinds == ["config"]


def test_deleting_the_account_keeps_the_entry_without_the_person(db):
    tenant, protocol, element, block, account, user = _setup(db)
    _note(db, protocol, element, block, account)
    from app.services.participant_service import ParticipantService

    assert ParticipantService().delete_participant(db, account.id, tenant_id=tenant.id)
    viewer_account = make_app_user(db, email=f"leser-{tenant.id}@example.com", tenant_id=tenant.id, role_code="writer")
    viewer = replace(make_current_user(tenant.id, role="writer", user_id=viewer_account.id), user_public_id=viewer_account.public_id)
    [change] = element_routes.list_protocol_block_changes(protocol.public_id, db=db, user=viewer)
    assert change.changed_by is None and change.kind == "text"


def test_personal_export_contains_only_own_protocol_changes(db):
    tenant, protocol, element, block, account, _ = _setup(db)
    other = make_app_user(db, email=f"andere-{tenant.id}@example.com", tenant_id=tenant.id)
    _note(db, protocol, element, block, account, "text")
    _note(db, protocol, element, block, other, "config")
    rows = personal.collect(db, account)["protocol_changes"]
    assert [(row["protocol"], row["element"], row["block"], row["kind"]) for row in rows] == [("V-a", "Finanzen", "Test Block", "text")]
    assert set(rows[0]) == {"created_at", "protocol", "element", "block", "kind"}


def test_tenant_export_contains_protocol_history_of_the_own_tenant_only(db, monkeypatch, tmp_path):
    from app.core.config import settings
    from app.services.data_export import tenant as tenant_export
    from tests.test_privacy_tenant_export import _open

    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "export_root", str(tmp_path / "storage" / "exports"))
    monkeypatch.setattr(settings, "storage_work_root", str(tmp_path / "work"))
    tenant, protocol, element, block, account, _ = _setup(db, "eigen")
    admin = make_app_user(db, email=f"verlauf-admin-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    _note(db, protocol, element, block, account)
    _, protocol_b, element_b, block_b, account_b, _ = _setup(db, "fremd")
    _note(db, protocol_b, element_b, block_b, account_b)

    password = secrets.token_urlsafe(16)
    job = tenant_export.request_export(db, tenant_id=tenant.id, user_id=admin.id, password=password, include_files=False, language="de")
    db.commit()
    tenant_export.process_pending(db)
    db.refresh(job)
    sheet = load_workbook(io.BytesIO(_open(db, job, password).read("Protokoll-Verlauf.xlsx")))["Protokoll-Änderungen"]
    rows = [row for row in sheet.iter_rows(min_row=2, values_only=True)]
    assert [(row[1], row[2], row[4], row[5], row[6]) for row in rows] == [("Vera EIGEN", "V-eigen", "Finanzen", "Test Block", "text")]
