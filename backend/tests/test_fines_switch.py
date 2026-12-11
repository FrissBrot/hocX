"""Bussen ein-/ausschaltbar (1.15, core/fines_switch.py): Abo-Feature ``fines`` und
Organisationsschalter ``tenant.fines_enabled``.

«Aus» heisst: jede Bussen-Route lehnt mit 403 ``fines_disabled`` ab, gemischte Endpunkte liefern
ohne Bussen-Teil, Jobs erzeugen keine Bussen, Dokumente lassen Bussen-Blöcke ganz weg. Die Daten
bleiben; nach dem Wiedereinschalten ist alles wieder da.
"""
from __future__ import annotations

import asyncio
import dataclasses
import inspect
import typing
import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException
from fastapi.params import Depends as DependsParam, Param as FastapiParam
from pydantic import BaseModel
from sqlalchemy import select

from app.api.routes import fines as fine_routes
from app.api.routes import statistics as statistics_routes
from app.api.routes import todo_fines as todo_fine_routes
from app.core import fines_switch
from app.core.fines_switch import DISABLED_CODE
from app.documents.catalog import BlockSpec
from app.documents.compiler import run_component
from app.documents.components import catalog_payload
from app.documents.context import BuildContext
from app.models import AttendanceFine, Tenant, TodoFine, TodoStatus
from app.notifications import fines as fine_notifications
from app.notifications import inbox
from app.schemas.fines import AttendanceFineCreate, FineTariffUpdate
from app.schemas.protocol import ProtocolTodoUpdate
from app.services import fine_tariff_service, todo_fine_service
from app.services.fine_name_masking import hide_fine_context
from app.services.protocol_todo_service import ProtocolTodoService
from app.services.task_package_service import set_todo_assignees
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_finance_account,
    make_fine,
    make_participant,
    make_protocol,
    make_protocol_todo,
    make_template,
    make_tenant,
)

FEATURES = DEFAULT_TEST_FEATURES | {"todo_fines"}
FINE_CODES = frozenset({"fines", "todo_fines"})

# Bussen-Routen, die bei ausgeschalteten Bussen erreichbar bleiben müssen - mit Begründung
EXEMPT_ROUTES = {
    # Der Schalter selbst: sonst liesse sich das Bussen-System nie wieder einschalten
    ("PUT", "/api/finance-settings/fines"),
}


def _is_fine_path(path: str) -> bool:
    """Ein Pfadsegment nennt Bussen (fines, todo-fines, pending-fines, fine, fine-tariff …)."""
    return any("fine" in segment.replace("finance", "") for segment in path.split("/"))


def _off(user):
    """Konto, wie build_current_user es bei ausgeschaltetem Schalter liefert (security.py)."""
    return dataclasses.replace(
        user,
        current_tenant_features=user.current_tenant_features - FINE_CODES,
        current_tenant_read_only_features=user.current_tenant_read_only_features - FINE_CODES,
        current_tenant_disabled_features=(user.current_tenant_features | user.current_tenant_read_only_features) & FINE_CODES,
    )


def _switch(db, tenant, on: bool) -> None:
    tenant.fines_enabled = on
    db.flush()


@pytest.fixture
def setup(db):
    tenant = make_tenant(db, "Bussen-Schalter", features=GRANDFATHERED_FEATURES + ("finance", "todo_fines"))
    account = make_finance_account(db, tenant.id, "Bussenkasse")
    anna = make_participant(db, tenant.id, "Anna")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    fine = make_fine(db, protocol.id, account.id, participant_name_snapshot="Anna")
    fine.participant_id = anna.id
    db.flush()
    admin = make_current_user(tenant.id, role="admin", user_id=anna.id, features=FEATURES)
    return {"tenant": tenant, "account": account, "anna": anna, "template": template, "protocol": protocol, "fine": fine, "admin": admin}


# ── (a) Inventar: jede Bussen-Route lehnt bei «aus» ab ───────────────────────


def _all_routes():
    """Alle Routen mit vollem Pfad. FastAPI kopiert eingebundene Router nicht mehr flach nach
    app.routes - deshalb über die Einbindungen in main.py (wie test_admin_step_up)."""
    import importlib
    import re
    from pathlib import Path

    from fastapi.routing import APIRoute

    main_source = (Path(__file__).resolve().parents[1] / "app/main.py").read_text(encoding="utf-8")
    found = []
    for module_name, prefix in re.findall(r'app\.include_router\((\w+)\.router, prefix="([^"]*)"', main_source):
        module = importlib.import_module(f"app.api.routes.{module_name}")
        for route in module.router.routes:
            if isinstance(route, APIRoute):
                found.append((prefix + route.path, route))
    return found


def _fine_routes():
    found = []
    for path, route in _all_routes():
        if not _is_fine_path(path):
            continue
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            found.append((method, path, route.endpoint))
    return found


def _call_args(endpoint, db, user) -> dict:
    """Argumente für einen direkten Aufruf: die Prüfungen stehen am Anfang jeder Route, Werte
    dahinter werden nie gelesen (Payloads ohne Validierung)."""
    hints = typing.get_type_hints(endpoint)
    args = {}
    for name, parameter in inspect.signature(endpoint).parameters.items():
        annotation = hints.get(name)
        default = parameter.default
        if name == "db":
            args[name] = db
        elif name == "user":
            args[name] = user
        elif annotation is uuid.UUID:
            args[name] = uuid.uuid4()
        elif isinstance(annotation, type) and issubclass(annotation, BaseModel):
            args[name] = annotation.model_construct()
        elif isinstance(default, (FastapiParam, DependsParam)):
            args[name] = None if default.default is Ellipsis else default.default
        elif default is not inspect.Parameter.empty:
            args[name] = default
        else:
            args[name] = None
    return args


def test_inventory_every_fine_route_is_rejected_when_switched_off(db, setup):
    _switch(db, setup["tenant"], False)
    user = _off(setup["admin"])
    routes = _fine_routes()
    # Plausibilität: die Bussen-Routen werden wirklich gefunden
    paths = {path for _method, path, _endpoint in routes}
    assert {"/api/fines", "/api/todo-fines", "/api/fines/tariff", "/api/protocols/{protocol_id}/pending-fines"} <= paths
    assert any(endpoint.__module__ == todo_fine_routes.__name__ for _m, _p, endpoint in routes)
    not_rejected = []
    for method, path, endpoint in routes:
        if (method, path) in EXEMPT_ROUTES:
            continue
        try:
            result = endpoint(**_call_args(endpoint, db, user))
            if inspect.iscoroutine(result):
                asyncio.run(result)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            if exc.status_code == 403 and detail.get("code") == DISABLED_CODE:
                continue
            not_rejected.append(f"{method} {path}: {exc.status_code} {exc.detail}")
        else:
            not_rejected.append(f"{method} {path}: kein Fehler")
    assert not not_rejected, "Bussen-Routen ohne Schalterprüfung:\n" + "\n".join(not_rejected)


def test_inventory_covers_all_routes_of_fine_modules():
    """Jede Route aus routes/fines.py und routes/todo_fines.py liegt im geprüften Pfadbereich."""
    modules = {fine_routes.__name__, todo_fine_routes.__name__}
    in_modules = [path for path, route in _all_routes() if route.endpoint.__module__ in modules]
    assert in_modules
    assert [path for path in in_modules if not _is_fine_path(path)] == []


# ── (b) Schreiben bei «aus» ──────────────────────────────────────────────────


def test_writes_are_rejected_with_fines_disabled(db, setup):
    s = setup
    _switch(db, s["tenant"], False)
    user = _off(s["admin"])
    payload = AttendanceFineCreate(
        protocol_id=s["protocol"].public_id, account_id=s["account"].public_id, participant_name_snapshot="Anna",
        amount=5, fine_type="absent",
    )
    for call in (
        lambda: fine_routes.create_fine(payload, db=db, user=user),
        lambda: fine_routes.update_fine_tariff(FineTariffUpdate(amount_late=1, amount_absent=2), db=db, user=user),
        lambda: fine_routes.collect_fine(s["fine"].public_id, db=db, user=user),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 403
        assert exc.value.detail["code"] == DISABLED_CODE
    # Auch ohne Route: das Repository legt keine Busse an (Absicherung weiterer Aufrufer)
    from app.repositories.fines_repository import FinesRepository

    assert FinesRepository().create_fine(db, payload, s["tenant"].id) is None
    # Nichts verändert
    assert db.get(AttendanceFine, s["fine"].id).status == "pending"


def test_template_tariff_override_rejected_when_off(db, setup):
    from app.api.routes import templates as template_routes
    from app.schemas.fines import TemplateFineTariffUpdate

    _switch(db, setup["tenant"], False)
    with pytest.raises(HTTPException) as exc:
        template_routes.update_template_fine_tariff(
            setup["template"].public_id, TemplateFineTariffUpdate(override=True, amount_late=1, amount_absent=1), db=db, user=_off(setup["admin"]),
        )
    assert exc.value.status_code == 403 and exc.value.detail["code"] == DISABLED_CODE


# ── (c) Gemischte Endpunkte liefern ohne Bussen ─────────────────────────────


def test_mixed_endpoints_without_fines(db, setup):
    s = setup
    _switch(db, s["tenant"], False)
    off = _off(s["admin"])
    # Statistik: Bussenfelder leer
    assert statistics_routes._fines_visible(off) is False
    assert statistics_routes._fines_visible(s["admin"]) is True
    # Inbox: Kategorie «Bussen» nicht sichtbar
    assert "fines" not in inbox.visible_categories(off)
    assert "fines" in inbox.visible_categories(s["admin"])
    # Kasse: Buchung bleibt, Bussen-Kontext (Person) entfällt
    item = type("Tx", (), {"locked_reason": "fine_transaction", "locked_detail": "Anna"})()
    hide_fine_context([item], off)
    assert item.locked_reason == "fine_transaction" and item.locked_detail is None
    # Document Studio: keine Bussen-Bausteine, -Werte oder -Dokumenttypen
    payload = catalog_payload(fines=False)
    assert "fines" not in {entry["type"] for entry in payload["data_components"]}
    assert "fines" not in {entry["key"] for entry in payload["document_types"]}
    assert "fines_by_participant" not in str(payload["data_components"])
    assert "fines" in {entry["type"] for entry in catalog_payload()["data_components"]}


def test_attendance_block_without_fines_keeps_stored_flag(db, setup):
    s = setup
    tenant_id = s["tenant"].id
    stored = {"fines_enabled": True, "attendance_entries": []}
    _switch(db, s["tenant"], False)
    values = fine_tariff_service.attendance_fine_values(db, stored, tenant_id, None)
    assert values["fines_enabled"] is False and values["fine_account_id"] is None
    # Der Client schickt die ganze Konfiguration mit fines_enabled=False zurück: gespeichert bleibt True
    saved = fine_tariff_service.keep_stored_fines_flag(db, {**stored, "fines_enabled": False}, stored, tenant_id)
    assert saved["fines_enabled"] is True
    _switch(db, s["tenant"], True)
    assert "fines_enabled" not in fine_tariff_service.attendance_fine_values(db, stored, tenant_id, None)
    assert fine_tariff_service.keep_stored_fines_flag(db, {**stored, "fines_enabled": False}, stored, tenant_id)["fines_enabled"] is False


def test_documents_omit_fine_blocks(db, setup):
    s = setup
    _switch(db, s["tenant"], False)
    ctx = BuildContext(db=db, tenant_id=s["tenant"].id, language="de", protocol=s["protocol"])
    assert run_component(ctx, BlockSpec(type="fines", params={})) == []
    assert run_component(ctx, BlockSpec(type="chart", params={"chart_type": "fines_by_type"})) == []
    assert run_component(ctx, BlockSpec(type="kpi_tiles", params={"tiles": ["finesTotal"]})) == []
    tiles = run_component(ctx, BlockSpec(type="kpi_tiles", params={"tiles": ["sessions", "finesTotal"]}))
    assert [tile.label_key for tile in tiles[0].tiles] == ["kpi.sessions"]
    _switch(db, s["tenant"], True)
    on = BuildContext(db=db, tenant_id=s["tenant"].id, language="de", protocol=s["protocol"])
    assert run_component(on, BlockSpec(type="fines", params={}))


# ── (d) Jobs erzeugen keine Bussen ───────────────────────────────────────────


def _late_todo(db, s):
    todo = make_protocol_todo(db, None, task="Material bringen", tenant_id=s["tenant"].id)
    todo.due_date = todo_fine_service.today() - timedelta(days=3)
    todo.fine_mode = "fixed"
    todo.fine_fixed_amount = 10
    set_todo_assignees(db, todo, [s["anna"].id])
    db.flush()
    return todo


def _complete(db, todo) -> None:
    done = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "done"))
    ProtocolTodoService().update_todo(db, todo.id, ProtocolTodoUpdate(todo_status_id=done))


def test_jobs_create_no_fines_when_off(db, setup):
    s = setup
    _switch(db, s["tenant"], False)
    assert todo_fine_service.module_active(db, s["tenant"].id) is False
    assert fines_switch.fines_enabled(db, s["tenant"].id) is False
    todo = _late_todo(db, s)
    _complete(db, todo)
    assert db.scalar(select(TodoFine.id).where(TodoFine.protocol_todo_id == todo.id)) is None
    # Keine Meldung «Busse erhalten» für die bestehende Anwesenheitsbusse
    assert fine_notifications.on_protocol_closed(db, s["protocol"]) == 0


def test_jobs_active_again_when_on(db, setup):
    s = setup
    _switch(db, s["tenant"], False)
    assert todo_fine_service.module_active(db, s["tenant"].id) is False
    _switch(db, s["tenant"], True)
    assert todo_fine_service.module_active(db, s["tenant"].id) is True
    # Meldung «Busse erhalten» wieder möglich (bestehende offene Anwesenheitsbusse)
    assert fines_switch.fines_enabled(db, s["tenant"].id)


# ── (e) Wiedereinschalten ────────────────────────────────────────────────────


def test_everything_back_after_switching_on(db, setup):
    s = setup
    _switch(db, s["tenant"], False)
    with pytest.raises(HTTPException):
        fine_routes.list_fines(skip=0, limit=50, db=db, user=_off(s["admin"]))
    _switch(db, s["tenant"], True)
    rows = fine_routes.list_fines(skip=0, limit=50, db=db, user=s["admin"])
    assert [row.id for row in rows] == [s["fine"].public_id]
    assert db.scalar(select(Tenant.fines_enabled).where(Tenant.id == s["tenant"].id)) is True
    assert fines_switch.fines_enabled(db, s["tenant"].id, write=True)


def test_effective_features_enforce_requires():
    """Security-Review 1.15: fines wirkt nie stärker als finance, todo_fines nie stärker als fines."""
    from app.core.fines_switch import effective_features

    full, read_only, hidden = effective_features(
        frozenset({"fines", "todo_fines"}), frozenset({"finance"}), switch_on=True,
    )
    assert "fines" not in full and "todo_fines" not in full
    assert {"fines", "todo_fines"} <= read_only and hidden == frozenset()

    full, read_only, _ = effective_features(frozenset({"fines", "todo_fines"}), frozenset(), switch_on=True)
    assert not ({"fines", "todo_fines"} & (full | read_only))

    full, read_only, _ = effective_features(frozenset({"finance", "todo_fines"}), frozenset({"fines"}), switch_on=True)
    assert "todo_fines" in read_only and "todo_fines" not in full

    full, read_only, hidden = effective_features(frozenset({"finance", "fines", "todo_fines"}), frozenset(), switch_on=False)
    assert full == {"finance"} and hidden == {"fines", "todo_fines"}
