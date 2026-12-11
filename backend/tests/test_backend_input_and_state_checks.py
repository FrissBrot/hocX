"""Kleinere Eingabe- und Zustandsprüfungen im Backend (Pendenzen, Domains, Plattform-Mitteilungen):
ungültige Eingaben werden früh abgelehnt, verschwundene Zeilen ergeben 404 statt 500, Mitteilungen erreichen nur anmeldefähige Konten."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy.orm.exc import StaleDataError

from app.api.routes import admin_actions
from app.notifications import platform as platform_notices
from app.schemas.protocol import ProtocolTodoCreate, ProtocolTodoUpdate, QuickTodoCreate
from app.schemas.task_package import TaskPackageItemCreate, TaskPackageItemRead, TaskPackageItemUpdate, check_item_tags_changed
from tests.factories import make_app_user, make_tenant


# ── Pendenzen und Paket-Aufgaben ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("task", ["", "   "])
def test_blank_todo_task_is_rejected(task):
    with pytest.raises(ValidationError):
        ProtocolTodoCreate(task=task)
    with pytest.raises(ValidationError):
        ProtocolTodoUpdate(task=task)
    with pytest.raises(ValidationError):
        QuickTodoCreate(task=task)
    with pytest.raises(ValidationError):
        TaskPackageItemCreate(task=task)
    with pytest.raises(ValidationError):
        TaskPackageItemUpdate(task=task)


def test_todo_task_is_trimmed():
    assert ProtocolTodoCreate(task="  Getränke kaufen ").task == "Getränke kaufen"
    assert TaskPackageItemCreate(task=" Zelt ").task == "Zelt"


def test_todo_tags_are_limited():
    assert ProtocolTodoCreate(task="x", tags=["a" * 100]).tags == ["a" * 100]
    with pytest.raises(ValidationError):
        ProtocolTodoCreate(task="x", tags=["a" * 101])
    with pytest.raises(ValidationError):
        ProtocolTodoUpdate(tags=["a" * 101])
    with pytest.raises(ValidationError):
        QuickTodoCreate(task="x", tag="a" * 101)
    with pytest.raises(ValidationError):
        TaskPackageItemCreate(task="x", tags=[f"t{i}" for i in range(51)])
    # Ändern: Anzahl (und bei Paket-Aufgaben auch die Länge) prüft der Service bzw. die Route nur,
    # wenn sich die Tags ändern (Entscheid E16, test_fixes_1_15_p3a.py)
    ProtocolTodoUpdate(tags=[f"t{i}" for i in range(51)])
    with pytest.raises(ValueError):
        check_item_tags_changed(["a" * 101], [])


def test_existing_package_items_still_read():
    """Lesen bestehender Daten bleibt tolerant (ältere Aufgaben mit Leerzeichen-Text)."""
    item = TaskPackageItemRead(id="00000000-0000-0000-0000-000000000001", sort_index=0, task=" ", tags=[f"t{i}" for i in range(60)])
    assert item.task == " "


# ── Plattform-Mitteilungen ──────────────────────────────────────────────────────────────────


def test_platform_notices_reach_only_accounts_that_can_sign_in(db):
    tenant = make_tenant(db, "Mitteilung Empfänger")
    admin = make_app_user(db, email="notice-admin@example.com", tenant_id=tenant.id, role_code="admin")
    without_login = make_app_user(db, email="notice-nologin@example.com", tenant_id=tenant.id, role_code="admin")
    left = make_app_user(db, email="notice-left@example.com", tenant_id=tenant.id, role_code="admin")
    leaving_today = make_app_user(db, email="notice-leaving@example.com", tenant_id=tenant.id, role_code="admin")
    from app.services.todo_fine_service import today

    without_login.login_enabled = False
    left.left_at = today() - timedelta(days=1)
    leaving_today.left_at = today()
    db.flush()

    managers = platform_notices.settings_managers_by_tenant(db).get(tenant.id, [])
    assert sorted(managers) == sorted([admin.id, leaving_today.id])


# ── Domains (Adminportal) ───────────────────────────────────────────────────────────────────


class _VanishingDomainSession:
    """Session, deren Commit wie bei einer gleichzeitig gelöschten Domain scheitert."""

    def __init__(self):
        self.rolled_back = False

    def get(self, model, key):
        return object()

    def commit(self):
        raise StaleDataError("domain vanished")

    def rollback(self):
        self.rolled_back = True


def test_admin_domain_check_of_a_vanished_domain_reports_not_found(monkeypatch):
    from app.core import db as core_db
    from app.services import domain_health_check_service

    session = _VanishingDomainSession()

    @contextmanager
    def fake_system_session(reason):
        yield session

    monkeypatch.setattr(core_db, "system_session", fake_system_session)
    monkeypatch.setattr(domain_health_check_service, "check_domain", lambda row, booked: {})
    monkeypatch.setattr(domain_health_check_service, "is_booked", lambda db, domain_id: True)

    assert admin_actions._check_one(4711) is False
    assert session.rolled_back is True


def test_swiss_today_is_used_for_snapshot_cycle_year(monkeypatch):
    """Zyklusjahr nach Schweizer «heute» (nicht UTC-Tag): beide Services nutzen todo_fine_service.today."""
    from app.services import table_snapshot_service, todo_fine_service, word_import_history_service

    monkeypatch.setattr(todo_fine_service, "today", lambda: date(2031, 7, 1))
    assert table_snapshot_service._swiss_today() == date(2031, 7, 1)
    assert word_import_history_service._swiss_today() == date(2031, 7, 1)
