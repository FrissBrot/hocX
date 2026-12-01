"""Aufgabenpakete 1.10: mehrere Termin-Tags je Aufgabe «pro Termin» (recurrence_json.event_tags),
Migration 0485 (event_tag → event_tags), Termin-Tags mit Anzahl, Duplizieren, Lösch-Vorschau und
nächste Fälligkeit."""
from __future__ import annotations

import dataclasses
import importlib.util
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, text

from app.api.routes import events as events_route
from app.api.routes import task_packages as routes
from app.models import ProtocolTodo, TaskPackage, TaskPackageCycle, TaskPackageItem, TodoStatus
from app.schemas.event import EventUpdate
from app.schemas.task_package import EVENT_TAGS_MAX, TaskPackageDuplicate, TaskPackageItemCreate, TaskPackageRecurrence
from app.services import task_package_service as packages
from app.services.event_categories import HOLIDAY_CATEGORY_ID
from tests.factories import make_current_user, make_cycle_config, make_event, make_tenant

BACKEND_ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 10, 12)


@pytest.fixture
def setup(db):
    tenant = make_tenant(db, "Pfadi Tags")
    cycle = make_cycle_config(db, tenant.id, name="Scharjahr", reset_month=7, reset_day=31)
    return {"tenant": tenant, "cycle": cycle, "admin": make_current_user(tenant.id, role="admin")}


def _package(db, s, *, tags, name="Höcks", tenant_id=None):
    package = TaskPackage(tenant_id=tenant_id or s["tenant"].id, name=name)
    db.add(package)
    db.flush()
    item = TaskPackageItem(
        task_package_id=package.id, task="Höck vorbereiten",
        recurrence_json={"type": "events", "event_tags": tags}, due_rule_json={"type": "offset", "offset_days": -2},
    )
    db.add_all([item, TaskPackageCycle(task_package_id=package.id, cycle_config_id=s["cycle"].id, start_cycle_year=2026)])
    db.flush()
    return package, item


def _event(db, tenant_id, tag, day, **extra):
    event = make_event(db, tenant_id, title=f"{tag} {day}", event_date=day, **extra)
    event.tag = tag
    db.flush()
    return event


def _keys(db, item):
    return sorted(db.scalars(select(ProtocolTodo.occurrence_key).where(ProtocolTodo.task_package_item_id == item.id)))


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def test_schema_accepts_legacy_event_tag_and_normalizes_list():
    legacy = TaskPackageRecurrence(type="events", event_tag=" Höck ")
    assert legacy.event_tags == ["Höck"]
    merged = TaskPackageRecurrence.model_validate({"type": "events", "event_tags": ["Übung"], "event_tag": "Höck"})
    assert merged.event_tags == ["Übung", "Höck"]
    cleaned = TaskPackageRecurrence(type="events", event_tags=[" Höck", "", "Höck", "Übung "])
    assert cleaned.event_tags == ["Höck", "Übung"]
    dumped = cleaned.model_dump(exclude_none=True)
    assert dumped == {"type": "events", "event_tags": ["Höck", "Übung"]} and "event_tag" not in dumped


@pytest.mark.parametrize(
    "recurrence",
    [
        {"type": "events"},
        {"type": "events", "event_tags": []},
        {"type": "events", "event_tags": ["  "]},
        {"type": "events", "event_tag": ""},
        {"type": "events", "event_tags": [f"T{i}" for i in range(EVENT_TAGS_MAX + 1)]},
        {"type": "events", "event_tags": ["x" * 101]},
    ],
)
def test_schema_rejects_missing_too_many_or_too_long_tags(recurrence):
    with pytest.raises(ValidationError):
        TaskPackageItemCreate(task="X", recurrence=recurrence)


def test_schema_rejects_huge_tag_list_quickly():
    import time

    started = time.monotonic()
    with pytest.raises(ValidationError):
        TaskPackageRecurrence(type="events", event_tags=[f"T{i}" for i in range(200_000)])
    with pytest.raises(ValidationError):
        TaskPackageRecurrence.model_validate({"type": "events", "event_tags": [f"T{i}" for i in range(200_000)], "event_tag": "X"})
    assert time.monotonic() - started < 2


def test_schema_non_event_recurrence_stores_no_tags():
    item = TaskPackageItemCreate(task="X", recurrence={"type": "weekly", "weekday": 2, "event_tags": ["Höck"], "event_tag": "Übung"})
    assert item.recurrence.model_dump(exclude_none=True) == {"type": "weekly", "weekday": 2}


# ---------------------------------------------------------------------------
# Migration 0485
# ---------------------------------------------------------------------------


@pytest.fixture
def migration(db, monkeypatch):
    spec = importlib.util.spec_from_file_location("migration_0485", BACKEND_ROOT / "alembic/versions/0485_task_pkg_event_tags.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.op, "execute", lambda sql: db.execute(text(sql)), raising=False)
    return module


def test_migration_up_and_down_with_existing_rows(db, setup, migration):
    package = TaskPackage(tenant_id=setup["tenant"].id, name="Alt")
    db.add(package)
    db.flush()

    def item(recurrence):
        row = TaskPackageItem(task_package_id=package.id, task="A", recurrence_json=recurrence)
        db.add(row)
        db.flush()
        return row

    single = item({"type": "events", "event_tag": " Höck ", "create_days_before": 7})
    empty = item({"type": "events", "event_tag": ""})
    weekly = item({"type": "weekly", "weekday": 1})
    already = item({"type": "events", "event_tags": ["Übung"]})

    migration.upgrade()
    db.expire_all()
    assert single.recurrence_json == {"type": "events", "event_tags": ["Höck"], "create_days_before": 7}
    assert empty.recurrence_json == {"type": "events", "event_tags": []}
    assert weekly.recurrence_json == {"type": "weekly", "weekday": 1}
    assert already.recurrence_json == {"type": "events", "event_tags": ["Übung"]}

    multi = item({"type": "events", "event_tags": ["Höck", "Übung"]})
    migration.downgrade()
    db.expire_all()
    assert single.recurrence_json == {"type": "events", "event_tag": "Höck", "create_days_before": 7}
    assert empty.recurrence_json == {"type": "events"}
    assert weekly.recurrence_json == {"type": "weekly", "weekday": 1}
    # mehrere Tags: erster für den alten Code, Liste bleibt erhalten
    assert multi.recurrence_json == {"type": "events", "event_tag": "Höck", "event_tags": ["Höck", "Übung"]}

    # erneutes Upgrade: die erhaltene Liste gilt wieder; hat der alte Code den Tag geändert,
    # gilt der einzelne (neue) Tag
    stale = item({"type": "events", "event_tag": "Lager", "event_tags": ["Höck", "Übung"]})
    migration.upgrade()
    db.expire_all()
    assert multi.recurrence_json == {"type": "events", "event_tags": ["Höck", "Übung"]}
    assert stale.recurrence_json == {"type": "events", "event_tags": ["Lager"]}
    assert single.recurrence_json == {"type": "events", "event_tags": ["Höck"], "create_days_before": 7}


def test_legacy_row_still_generates_before_migration(db, setup):
    package, item = _package(db, setup, tags=["x"])
    item.recurrence_json = {"type": "events", "event_tag": "Höck"}
    event = _event(db, setup["tenant"].id, "Höck", date(2026, 11, 6))
    packages.sync_package(db, package, today=TODAY)
    assert _keys(db, item) == [f"event:{event.id}"]


# ---------------------------------------------------------------------------
# Erzeugung und Abgleich
# ---------------------------------------------------------------------------


def test_two_tags_create_each_event_exactly_once(db, setup):
    tid = setup["tenant"].id
    package, item = _package(db, setup, tags=["Höck", "Leitersitzung", "Höck"])
    hock = _event(db, tid, "Höck", date(2026, 11, 6))
    sitzung = _event(db, tid, "Leitersitzung", date(2026, 11, 20))
    _event(db, tid, "Übung", date(2026, 11, 13))
    _event(db, tid, "Höck", date(2026, 11, 27), is_cancelled=True)
    holiday = _event(db, tid, "Höck", date(2026, 12, 24))
    holiday.event_category_id = HOLIDAY_CATEGORY_ID
    db.flush()

    packages.sync_package(db, package, today=TODAY)
    packages.sync_package(db, package, today=TODAY)

    assert _keys(db, item) == sorted([f"event:{hock.id}", f"event:{sitzung.id}"])
    due = dict(db.execute(select(ProtocolTodo.occurrence_key, ProtocolTodo.due_date).where(ProtocolTodo.task_package_item_id == item.id)).all())
    assert due[f"event:{hock.id}"] == date(2026, 11, 4)


def test_foreign_tenant_events_create_nothing(db, setup):
    other = make_tenant(db, "Fremd Tags")
    package, item = _package(db, setup, tags=["Höck"])
    _event(db, other.id, "Höck", date(2026, 11, 6))
    packages.sync_package(db, package, today=TODAY)
    assert _keys(db, item) == []


def test_sync_for_event_tags_syncs_each_package_once(db, setup, monkeypatch):
    tid = setup["tenant"].id
    both, _ = _package(db, setup, tags=["Höck", "Übung"], name="Beide")
    only_new, _ = _package(db, setup, tags=["Übung"], name="Neu")
    _package(db, setup, tags=["Lager"], name="Fremder Tag")
    other = make_tenant(db, "Fremd Sync")
    _package(db, setup, tags=["Höck"], name="Anderer Verein", tenant_id=other.id)
    calls = []
    monkeypatch.setattr(packages, "sync_package", lambda db_, package, **kw: calls.append(package.name) or (0, 0))
    count = packages.sync_packages_for_event_tags(db, tenant_id=tid, tags=["Höck", "Übung", None, "Höck"], today=TODAY)
    assert count == 2
    assert sorted(calls) == ["Beide", "Neu"]


def test_event_tag_change_updates_old_and_new_tag(db, setup):
    tid = setup["tenant"].id
    old_package, old_item = _package(db, setup, tags=["Höck"], name="Alt")
    new_package, new_item = _package(db, setup, tags=["Übung"], name="Neu")
    event = _event(db, tid, "Höck", date(2026, 11, 6))
    packages.sync_package(db, old_package, today=TODAY)
    assert _keys(db, old_item) == [f"event:{event.id}"]

    user = make_current_user(tid, role="admin")
    events_route.patch_event(event.public_id, EventUpdate(tag="Übung"), db=db, user=user)
    # neuer Tag: Instanz entsteht sofort; alter Tag: bestehende Instanz bleibt (nie automatisch gelöscht)
    assert _keys(db, new_item) == [f"event:{event.id}"]
    assert _keys(db, old_item) == [f"event:{event.id}"]


def test_rename_tag_keeps_list_unique(db, setup):
    _, item = _package(db, setup, tags=["Höck", "Probe"])
    events_route.rename_tag(events_route.RenameTagPayload(old_tag="Höck", new_tag="Probe"), db=db, user=setup["admin"])
    db.refresh(item)
    assert item.recurrence_json["event_tags"] == ["Probe"]


# ---------------------------------------------------------------------------
# Neue Routen
# ---------------------------------------------------------------------------


def test_event_tags_route_counts_only_own_events(db, setup):
    tid = setup["tenant"].id
    today = packages._swiss_today()
    _event(db, tid, "Höck", today - timedelta(days=30))
    _event(db, tid, "Höck", today + timedelta(days=5))
    _event(db, tid, "Höck", today + timedelta(days=12))
    _event(db, tid, "Höck", today + timedelta(days=1), is_cancelled=True)
    _event(db, tid, "Lager", today - timedelta(days=3))
    other = make_tenant(db, "Fremd Count")
    _event(db, other.id, "Höck", today + timedelta(days=2))
    _event(db, other.id, "Geheim", today + timedelta(days=2))

    rows = {row.tag: row for row in routes.list_task_package_event_tags(db=db, user=setup["admin"])}
    assert set(rows) == {"Höck", "Lager"}
    assert rows["Höck"].event_count == 3 and rows["Höck"].next_date == today + timedelta(days=5)
    assert rows["Lager"].event_count == 1 and rows["Lager"].next_date is None


def test_duplicate_copies_items_without_cycles(db, setup):
    package, item = _package(db, setup, tags=["Höck"])
    item.tags = ["Planung"]
    db.flush()
    copy = routes.duplicate_task_package(package.public_id, TaskPackageDuplicate(name="  Höcks (Kopie) "), db=db, user=setup["admin"])
    assert copy.name == "Höcks (Kopie)" and copy.is_active and copy.cycles == [] and copy.todo_count == 0
    assert [(i.task, i.tags, i.recurrence.event_tags) for i in copy.items] == [("Höck vorbereiten", ["Planung"], ["Höck"])]

    with pytest.raises(HTTPException) as error:
        routes.duplicate_task_package(package.public_id, TaskPackageDuplicate(name="Höcks"), db=db, user=setup["admin"])
    assert error.value.status_code == 409 and error.value.detail["code"] == "name_taken"


def test_new_routes_reject_foreign_tenant(db, setup):
    package, _ = _package(db, setup, tags=["Höck"])
    other = make_tenant(db, "Fremd Routen")
    stranger = make_current_user(other.id, role="admin")
    with pytest.raises(HTTPException) as error:
        routes.duplicate_task_package(package.public_id, TaskPackageDuplicate(name="Klau"), db=db, user=stranger)
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        routes.task_package_removal_impact(package.public_id, db=db, user=stranger)
    assert error.value.status_code == 404
    # Zuweisung eines anderen Pakets → 404
    foreign_package, _ = _package(db, setup, tags=["Höck"], name="Anderes", tenant_id=other.id)
    foreign_cycle = db.scalar(select(TaskPackageCycle).where(TaskPackageCycle.task_package_id == foreign_package.id))
    with pytest.raises(HTTPException) as error:
        routes.task_package_removal_impact(package.public_id, package_cycle_id=foreign_cycle.public_id, db=db, user=setup["admin"])
    assert error.value.status_code == 404


def test_read_only_subscription_allows_reads_but_not_duplicate(db, setup):
    package, _ = _package(db, setup, tags=["Höck"])
    admin = setup["admin"]
    read_only = dataclasses.replace(
        admin,
        current_tenant_features=frozenset(admin.current_tenant_features - {"task_packages"}),
        current_tenant_read_only_features=frozenset({"task_packages"}),
    )
    assert routes.list_task_package_event_tags(db=db, user=read_only) == []
    assert routes.task_package_removal_impact(package.public_id, db=db, user=read_only).all.deleted == 0
    with pytest.raises(HTTPException) as error:
        routes.duplicate_task_package(package.public_id, TaskPackageDuplicate(name="Kopie"), db=db, user=read_only)
    assert error.value.status_code == 403 and error.value.detail["code"] == "feature_read_only"


def test_removal_impact_counts_per_mode_without_deleting(db, setup):
    tid = setup["tenant"].id
    package, item = _package(db, setup, tags=["Höck"])
    current_year = packages.current_cycle_year(setup["cycle"])
    open_id = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "open"))
    for year in (current_year - 1, current_year, current_year + 1):
        db.add(ProtocolTodo(
            tenant_id=tid, task="Höck", task_package_item_id=item.id, cycle_config_id=setup["cycle"].id,
            cycle_year=year, occurrence_key=f"event:{year}", todo_status_id=open_id,
        ))
    db.flush()
    cycle = db.scalar(select(TaskPackageCycle).where(TaskPackageCycle.task_package_id == package.id))

    for kwargs in ({}, {"package_cycle_id": cycle.public_id}):
        impact = routes.task_package_removal_impact(package.public_id, db=db, user=setup["admin"], **kwargs)
        assert (impact.all.deleted, impact.all.kept) == (3, 0)
        assert (impact.future.deleted, impact.future.kept) == (1, 2)
        assert (impact.none.deleted, impact.none.kept) == (0, 3)
    assert len(_keys(db, item)) == 3


def test_next_due_is_earliest_open_due_date_from_today(db, setup):
    tid = setup["tenant"].id
    package, item = _package(db, setup, tags=["Höck"])
    empty, _ = _package(db, setup, tags=["Höck"], name="Leer")
    status = {code: db.scalar(select(TodoStatus.id).where(TodoStatus.code == code)) for code in ("open", "done")}
    today = packages._swiss_today()
    for key, due, code in (
        ("past", today - timedelta(days=1), "open"),
        ("done", today + timedelta(days=1), "done"),
        ("next", today + timedelta(days=3), "open"),
        ("later", today + timedelta(days=9), "open"),
    ):
        db.add(ProtocolTodo(
            tenant_id=tid, task=f"Aufgabe {key}", task_package_item_id=item.id, cycle_config_id=setup["cycle"].id,
            cycle_year=2026, occurrence_key=key, todo_status_id=status[code], due_date=due,
        ))
    db.flush()
    result = {row.name: row.next_due for row in routes.list_task_packages(db=db, user=setup["admin"])}
    assert result["Höcks"].due_date == today + timedelta(days=3) and result["Höcks"].task == "Aufgabe next"
    assert result["Leer"] is None
    assert routes.get_task_package(package.public_id, db=db, user=setup["admin"]).next_due.task == "Aufgabe next"


def test_camp_starter_due_dates_relative_to_camp_event(db, setup):
    """Vorlage «Lager-Checkliste» (frontend task-package-starters.ts): Aufgaben «pro Termin» mit dem
    gewählten Tag, Vorlauf 365 Tage, Fristen relativ zum Lagerbeginn. Auch ein Lager kurz nach dem
    Zykluswechsel (nächster Zyklus) erzeugt die Aufgaben schon jetzt."""
    tid = setup["tenant"].id
    package, first = _package(db, setup, tags=["Lager"])
    db.delete(first)
    db.flush()
    items = {}
    for index, (key, offset) in enumerate([("datesFixed", -330), ("packing", -3), ("settlement", 30)]):
        payload = TaskPackageItemCreate(
            task=key,
            recurrence={"type": "events", "event_tags": ["Lager"], "create_days_before": 365},
            due_rule={"type": "offset", "offset_days": offset},
        )
        item = TaskPackageItem(
            task_package_id=package.id, sort_index=index, task=payload.task,
            recurrence_json=payload.recurrence.model_dump(exclude_none=True),
            due_rule_json=payload.due_rule.model_dump(exclude_none=True),
        )
        db.add(item)
        items[key] = item
    db.flush()
    summer = _event(db, tid, "Lager", date(2027, 7, 10))  # laufender Zyklus (ab 01.08.2026)
    autumn = _event(db, tid, "Lager", date(2027, 8, 20))  # nächster Zyklus, Stichtag 20.08.2026 erreicht
    _event(db, tid, "Lager", date(2027, 10, 20))  # Stichtag 20.10.2026 noch nicht erreicht

    packages.sync_package(db, package, today=TODAY)

    def due(item):
        return dict(db.execute(select(ProtocolTodo.occurrence_key, ProtocolTodo.due_date).where(ProtocolTodo.task_package_item_id == item.id)).all())

    assert due(items["datesFixed"]) == {f"event:{summer.id}": date(2026, 8, 14), f"event:{autumn.id}": date(2026, 9, 24)}
    assert due(items["packing"]) == {f"event:{summer.id}": date(2027, 7, 7), f"event:{autumn.id}": date(2027, 8, 17)}
    assert due(items["settlement"]) == {f"event:{summer.id}": date(2027, 8, 9), f"event:{autumn.id}": date(2027, 9, 19)}
