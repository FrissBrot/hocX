"""Dashboard-System 1.12 (services/dashboard_service.py, api/routes/dashboard.py, Migration 0600):
Sichtbarkeit je Widget nach Berechtigung und Abo, Schwerpunkte, Zusammenfassungen mit denselben
Rechten wie die Fach-Endpunkte, persönliches Layout (Version, RLS, fremder Mandant) und Fehler
einzelner Widgets."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import dashboard as dashboard_routes
from app.api.routes import fines as fine_routes
from app.core.dashboard_catalog_generated import CATALOG
from app.models import FinanceTransaction, SystemErrorLog, UserDashboardPreference
from app.schemas.dashboard import DashboardLayoutItem, DashboardLayoutUpdate
from app.services import dashboard_service
from tests.factories import (
    make_app_user,
    make_cycle_config,
    make_current_user,
    make_event,
    make_finance_account,
    make_fine,
    make_protocol,
    make_template,
    make_tenant,
)
from tests.test_tenant_rls import as_app
from app.core.swiss_date import swiss_today

ALL_FEATURES = frozenset({"finance", "fines", "abgabebox", "task_packages", "custom_roles"})  # fines: Bussen seit 1.15 eigenes Feature (Bestandsschutz wie finance)
# Leser wie ein neuer Verein ihn anlegt (ohne Kassenbuch/Abgaben-Lesen der Bestandsmandanten)
READER = frozenset({"meetings.read", "todos.complete_own"})


class _Request:
    method = "GET"

    class url:  # noqa: N801 - wie starlette.Request.url.path
        path = "/api/dashboard"


def _account(db, tenant, role: str, *, features=ALL_FEATURES, mfa: bool = True, permissions=None):
    if role == "reader" and permissions is None:
        permissions = READER
    row = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code=role if role != "custom" else "reader")
    user = make_current_user(tenant.id, role=role if role != "custom" else "reader", user_id=row.id, features=features, permissions=permissions)
    return dataclasses.replace(user, mfa_verified=mfa)


def _get(db, user):
    return dashboard_routes.get_dashboard(request=_Request(), db=db, user=user)


def _ids(result) -> list[str]:
    return [item["id"] for item in result["layout"]]


def _available(result) -> set[str]:
    return {item["id"] for item in result["available"]}


# ── Sichtbarkeit und Schwerpunkte ─────────────────────────────────────────


def test_reader_gets_member_focus_without_foreign_widgets(db):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())
    result = _get(db, reader)
    assert result["focus"] == "member" and result["foci"] == ["member"]
    assert _ids(result) == ["session", "todos", "agenda"]
    # Nie mehr zeigen als erlaubt: auch nicht im Anpassen-Katalog
    assert _available(result) == {"session", "todos", "agenda"}
    assert result["quick_actions"] == []
    assert set(result["widgets"]) == {"session", "todos", "agenda"}


def test_member_sees_own_fines_only_with_finance_booked(db):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset({"finance", "fines"}))
    result = _get(db, reader)
    assert "myfines" in _ids(result)
    assert "cash" not in _available(result) and "fines" not in _available(result)


def test_kassier_gets_cash_focus_with_booking_action(db):
    tenant = make_tenant(db)
    kassier = _account(db, tenant, "kassier")
    result = _get(db, kassier)
    assert result["focus"] == "cash"
    assert _ids(result)[:4] == ["cash", "fines", "tx", "chart"]
    assert result["widgets"]["cash"]["actions"] == ["create_transaction"]
    assert result["quick_actions"] == ["new_transaction", "new_fine"]
    assert not {"org", "access", "security", "drafts"} & _available(result)


def test_writer_gets_meetings_focus(db):
    tenant = make_tenant(db)
    writer = _account(db, tenant, "writer")
    result = _get(db, writer)
    assert result["focus"] == "meet"
    assert _ids(result) == ["session", "drafts", "todos", "subs", "agenda", "files"]
    assert result["widgets"]["session"]["actions"] == ["excuse"]
    assert "cash" in _available(result)  # finances.read: über «Anpassen» hinzufügbar
    assert "fines" not in _available(result)


def test_admin_has_all_foci_and_admin_widgets_need_second_factor(db):
    tenant = make_tenant(db)
    admin = _account(db, tenant, "admin", mfa=False)
    result = _get(db, admin)
    assert result["foci"] == ["admin", "cash", "meet"]
    assert result["focus"] == "admin"
    assert result["widgets"]["org"]["state"] == "step_up" and result["widgets"]["org"]["data"] is None
    assert result["widgets"]["access"]["state"] == "step_up"
    verified = _get(db, dataclasses.replace(admin, mfa_verified=True))
    assert verified["widgets"]["org"]["state"] in {"normal", "empty"}
    assert verified["widgets"]["access"]["data"]["logins"] >= 1


def test_admin_hero_switches_to_next_session_after_setup(db):
    tenant = make_tenant(db)
    admin = _account(db, tenant, "admin")
    open_layout = dashboard_service.default_layout(admin, "admin", setup_open=True)
    done_layout = dashboard_service.default_layout(admin, "admin", setup_open=False)
    assert open_layout[0]["id"] == "org"
    assert done_layout[0]["id"] == "session" and done_layout[1]["id"] == "org"


def test_custom_role_without_matching_focus_appends_its_widgets_to_member(db):
    tenant = make_tenant(db)
    files_only = _account(db, tenant, "custom", permissions=frozenset({"meetings.read", "todos.complete_own", "files.read", "files.manage"}))
    result = _get(db, files_only)
    assert result["focus"] == "member"
    assert _ids(result)[-1] == "files"
    assert result["widgets"]["files"]["actions"] == ["upload"]


def test_feature_not_booked_hides_widgets_and_focus(db):
    tenant = make_tenant(db)
    kassier = _account(db, tenant, "kassier", features=frozenset())
    result = _get(db, kassier)
    assert result["focus"] == "member"
    assert not {"cash", "fines", "tx", "chart", "myfines"} & _available(result)


def test_read_only_feature_shows_content_without_actions(db):
    tenant = make_tenant(db)
    kassier = dataclasses.replace(
        _account(db, tenant, "kassier", features=frozenset()), current_tenant_read_only_features=frozenset({"finance", "fines"}),
    )
    assert dashboard_service.widget_visible(kassier, "cash")
    result = dashboard_service.build_widget(db, kassier, "cash")
    assert result.state == "read_only" and result.actions == []
    # Kein Schwerpunkt «Kasse» ohne Schreibrecht im Abo
    assert "cash" not in dashboard_service.available_foci(kassier)
    # Offene Bussen und Abgaben: Liste bleibt lesbar, nur ohne Aktionen (nicht «Fehler»)
    fines = dashboard_service.build_widget(db, kassier, "fines")
    assert fines.state == "read_only" and fines.actions == [] and fines.data is not None
    admin = dataclasses.replace(
        _account(db, tenant, "admin", features=frozenset()), current_tenant_read_only_features=frozenset({"abgabebox"}),
    )
    subs = dashboard_service.build_widget(db, admin, "subs")
    assert subs.state == "read_only" and subs.actions == [] and subs.data is not None


# ── Zusammenfassungen: dieselben Rechte wie die Fach-Endpunkte ─────────────


def test_fines_summary_matches_fach_endpoint(db):
    tenant = make_tenant(db)
    kassier = _account(db, tenant, "kassier")
    account = make_finance_account(db, tenant.id)
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    make_fine(db, protocol.id, account.id, amount=10, participant_name_snapshot="Anna")
    make_fine(db, protocol.id, account.id, amount=5, participant_name_snapshot="Noah")
    data = dashboard_service.build_widget(db, kassier, "fines").data
    summary = fine_routes.open_fines_summary(db=db, user=kassier)
    assert data["summary"]["count"] == summary.count == 2
    assert len(data["items"]) == 2


def test_chart_period_is_current_fiscal_year_of_primary_cycle(db):
    tenant = make_tenant(db)
    cycle = make_cycle_config(db, tenant.id, name="Scharjahr", reset_month=7, reset_day=31)
    cycle.is_primary = True
    make_cycle_config(db, tenant.id, name="Kalender")  # nicht Hauptzyklus
    db.flush()
    period = dashboard_service.chart_period(db, tenant.id, date(2026, 12, 3))
    assert period == {"basis": "cycle", "start": date(2026, 8, 1), "end": date(2027, 7, 31), "cycle_name": "Scharjahr"}
    # Am Stichtag selbst noch das alte Geschäftsjahr
    assert dashboard_service.chart_period(db, tenant.id, date(2026, 7, 31))["start"] == date(2025, 8, 1)


def test_chart_period_without_primary_cycle_is_last_twelve_months(db):
    tenant = make_tenant(db)
    make_cycle_config(db, tenant.id)  # vorhanden, aber nicht Hauptzyklus
    period = dashboard_service.chart_period(db, tenant.id, date(2026, 12, 3))
    assert period == {"basis": "rolling", "start": date(2026, 1, 1), "end": date(2026, 12, 3), "cycle_name": None}
    assert dashboard_service.chart_period(db, tenant.id, date(2026, 3, 31))["start"] == date(2025, 4, 1)


def test_chart_sums_only_current_fiscal_year(db, monkeypatch):
    from app.services import todo_fine_service

    tenant = make_tenant(db)
    kassier = _account(db, tenant, "kassier")
    cycle = make_cycle_config(db, tenant.id, name="Geschäftsjahr", reset_month=7, reset_day=31)
    cycle.is_primary = True
    account = make_finance_account(db, tenant.id)
    for amount, when in ((100, date(2026, 8, 1)), (-40, date(2026, 11, 20)), (500, date(2026, 7, 31))):
        db.add(FinanceTransaction(account_id=account.id, amount=amount, description="x", transaction_date=when))
    db.flush()
    monkeypatch.setattr(todo_fine_service, "today", lambda: date(2026, 12, 3))
    data = dashboard_service.build_widget(db, kassier, "chart").data
    assert data["basis"] == "cycle" and data["cycle_name"] == "Geschäftsjahr"
    assert (data["period_start"], data["period_end"]) == ("2026-08-01", "2027-07-31")
    assert [month["month"] for month in data["months"]][:2] == ["2026-08", "2026-09"] and len(data["months"]) == 12
    assert sum(month["income"] for month in data["months"]) == 100  # 31.7. gehört zum Vorjahr
    assert sum(month["expense"] for month in data["months"]) == 40

    cycle.is_primary = False
    db.flush()
    data = dashboard_service.build_widget(db, kassier, "chart").data
    assert data["basis"] == "rolling" and data["months"][0]["month"] == "2026-01" and len(data["months"]) == 12
    assert sum(month["income"] for month in data["months"]) == 600


def test_myfines_are_only_own_even_with_reports_personal(db):
    tenant = make_tenant(db)
    kassier = _account(db, tenant, "kassier")
    account = make_finance_account(db, tenant.id)
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    make_fine(db, protocol.id, account.id, amount=10)  # Busse ohne Bezug zum Konto
    data = dashboard_service.build_widget(db, kassier, "myfines").data
    assert data["count"] == 0 and data["items"] == []


def test_agenda_lists_upcoming_events_holidays_quiet_without_cancelled(db):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())
    soon = swiss_today() + timedelta(days=3)
    make_event(db, tenant.id, title="Leitersitzung", event_date=soon)
    make_event(db, tenant.id, title="Abgesagt", event_date=soon, is_cancelled=True)
    make_event(db, tenant.id, title="Ferien", event_date=soon + timedelta(days=1), event_category_id=dashboard_service.HOLIDAY_CATEGORY_ID)
    make_event(db, tenant.id, title="Vorbei", event_date=swiss_today() - timedelta(days=3))
    # Läuft noch (Beginn vorbei, Ende in der Zukunft): steht vorne, Datum bleibt der Beginn
    make_event(db, tenant.id, title="Lager", event_date=swiss_today() - timedelta(days=2), event_end_date=swiss_today() + timedelta(days=2))
    other = make_tenant(db, "Fremd")
    make_event(db, other.id, title="Fremder Termin", event_date=soon)
    data = dashboard_service.build_widget(db, reader, "agenda").data
    assert [item["title"] for item in data["items"]] == ["Lager", "Leitersitzung", "Ferien"]
    assert data["days"] == dashboard_service.AGENDA_DAYS
    by_title = {item["title"]: item for item in data["items"]}
    # Ferien & Feiertage nur als ruhige Info-Zeile (Design 6accd39c2348)
    assert by_title["Ferien"]["quiet"] is True and by_title["Leitersitzung"]["quiet"] is False
    assert by_title["Ferien"]["category_id"] == dashboard_service.HOLIDAY_CATEGORY_ID
    assert by_title["Lager"]["end_date"] == (swiss_today() + timedelta(days=2)).isoformat()
    # Ohne submissions.read keine Abgabefristen und kein Fortschritt
    assert all(item["kind"] == "event" for item in data["items"])


def test_agenda_limit(db):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())
    for day in range(dashboard_service.AGENDA_LIMIT + 3):
        make_event(db, tenant.id, title=f"Termin {day}", event_date=swiss_today() + timedelta(days=day % dashboard_service.AGENDA_DAYS))
    data = dashboard_service.build_widget(db, reader, "agenda").data
    assert len(data["items"]) == dashboard_service.AGENDA_LIMIT


def test_agenda_deadline_carries_progress_like_summaries_route(db):
    from app.api.routes import submission_assignments as submission_routes
    from app.models import SubmissionAssignment
    from tests.factories import make_list_definition

    tenant = make_tenant(db)
    admin = _account(db, tenant, "admin")
    lists = make_list_definition(db, tenant.id)
    row = SubmissionAssignment(tenant_id=tenant.id, title="Lagerfotos", public_slug=f"lagerfotos-{uuid.uuid4().hex[:6]}", source_type="list",
                               list_definition_id=lists.id, deadline=swiss_today() + timedelta(days=5))
    db.add(row)
    db.flush()
    data = dashboard_service.build_widget(db, admin, "agenda").data
    deadline = next(item for item in data["items"] if item["kind"] == "deadline")
    summary = submission_routes.get_assignment_summaries(db=db, user=admin)[str(row.public_id)]
    assert deadline["id"] == str(row.public_id) and deadline["title"] == "Lagerfotos"
    assert (deadline["submitted"], deadline["total"]) == (summary["submitted"], summary["total"])
    assert deadline["quiet"] is False


def _manual_assignment(db, tenant, admin, title: str, elements: list[dict]):
    from app.api.routes import submission_assignments as submission_routes
    from app.schemas.submission import SubmissionAssignmentCreate, SubmissionLinkCreate, SubmissionManualElementWrite
    from app.services.submission_link_service import SubmissionLinkService

    link = SubmissionLinkService().create_link(db, SubmissionLinkCreate(name=f"Link {title}"), tenant_id=tenant.id)
    return submission_routes.create_assignment(
        SubmissionAssignmentCreate(
            title=title, public_slug=f"s-{uuid.uuid4().hex[:8]}", source_type="manual", link_ids=[link.id],
            manual_elements=[SubmissionManualElementWrite(**element) for element in elements],
        ),
        db=db, user=admin,
    )


def test_agenda_element_deadlines_with_same_reach_as_assignment_list(db):
    from app.api.routes import submission_assignments as submission_routes

    tenant = make_tenant(db)
    admin = _account(db, tenant, "admin")
    soon, later = swiss_today() + timedelta(days=4), swiss_today() + timedelta(days=60)
    camp = _manual_assignment(db, tenant, admin, "Lagerfotos", [
        {"name": "Gruppe Bär", "window_end": soon},
        {"name": "Gruppe Wolf", "window_end": later},  # ausserhalb der 4 Wochen
        {"name": "Ohne Frist"},
    ])
    closed = next(element for element in submission_routes.list_elements(camp.id, db=db, user=admin) if element.label == "Gruppe Bär")
    single = _manual_assignment(db, tenant, admin, "Anmeldung", [{"name": "Anmeldung", "window_end": soon + timedelta(days=1)}])
    other_tenant = make_tenant(db, "Fremd")
    _manual_assignment(db, other_tenant, _account(db, other_tenant, "admin"), "Fremde Abgabe", [{"name": "Fremd", "window_end": soon}])

    items = [item for item in dashboard_service.build_widget(db, admin, "agenda").data["items"] if item["kind"] == "deadline"]
    rows = {(item["title"], item.get("element")): item for item in items}
    # Element mit eigener Frist als eigene Zeile, Standard-Element einer Einzelabgabe ohne Zusatz
    assert set(rows) == {("Lagerfotos", "Gruppe Bär"), ("Anmeldung", None)}
    bear = rows[("Lagerfotos", "Gruppe Bär")]
    assert bear["id"] == str(camp.id) and bear["date"] == soon.isoformat()
    assert (bear["submitted"], bear["total"]) == (0, 1) and bear["element_ref"] == closed.element_ref
    assert rows[("Anmeldung", None)]["id"] == str(single.id)

    # Von Hand geschlossenes Element fällt weg
    submission_routes.close_element(camp.id, closed.element_ref, db=db, user=admin)
    items = dashboard_service.build_widget(db, admin, "agenda").data["items"]
    assert ("Lagerfotos", "Gruppe Bär") not in {(item["title"], item.get("element")) for item in items}

    # Prüfer mit Reichweite «zugewiesene» ohne Zuweisung: keine Element-Fristen (wie die Abgabenliste)
    reviewer = dataclasses.replace(
        _account(db, tenant, "custom", permissions=READER | {"submissions.read"}),
        assigned_only=frozenset({"submissions.read"}),
    )
    assert submission_routes.list_assignments(db=db, user=reviewer) == []
    assert [item for item in dashboard_service.build_widget(db, reviewer, "agenda").data["items"] if item["kind"] == "deadline"] == []
    # Ohne submissions.read gar keine Fristen
    reader = _account(db, tenant, "reader")
    assert all(item["kind"] == "event" for item in dashboard_service.build_widget(db, reader, "agenda").data["items"])


def test_widget_error_is_isolated_and_logged(db, monkeypatch):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())

    def broken(_db, _user):
        raise RuntimeError("kaputt")

    monkeypatch.setitem(dashboard_service.SUMMARIES, "agenda", broken)
    result = _get(db, reader)
    assert result["widgets"]["agenda"]["state"] == "error"
    assert result["widgets"]["todos"]["state"] in {"normal", "empty"}
    logged = db.scalars(select(SystemErrorLog).where(SystemErrorLog.tenant_id == tenant.id, SystemErrorLog.error_type == "RuntimeError")).all()
    assert logged


# ── Persönliches Layout ────────────────────────────────────────────────────


def _put(db, user, focus, widgets, version=None, *, reset=False):
    payload = DashboardLayoutUpdate(
        focus=focus, widgets=None if widgets is None else [DashboardLayoutItem(id=wid, size=size) for wid, size in widgets],
        version=version or CATALOG["layout_version"], reset=reset,
    )
    return dashboard_routes.put_my_dashboard_layout(payload=payload, request=_Request(), db=db, user=user)


def test_layout_is_saved_per_focus_and_restored(db):
    tenant = make_tenant(db)
    writer = _account(db, tenant, "writer")
    saved = _put(db, writer, "meet", [("todos", "L"), ("session", "M")])
    assert saved["customized"] is True
    assert saved["layout"] == [{"id": "todos", "size": "L"}, {"id": "session", "size": "M"}]
    # Ausgeblendete Widgets bleiben weg (beim Speichern bekannt)
    again = dashboard_routes.get_my_dashboard_layout(request=_Request(), db=db, user=writer)
    assert [item["id"] for item in again["layout"]] == ["todos", "session"]
    # Nur Schwerpunkt setzen: Layout bleibt
    assert _put(db, writer, "meet", None)["customized"] is True
    reset = _put(db, writer, "meet", None, reset=True)
    assert reset["customized"] is False and reset["layout"][0]["id"] == "session"


def test_focus_choice_is_remembered_per_person(db):
    tenant = make_tenant(db)
    admin = _account(db, tenant, "admin")
    assert _put(db, admin, "cash", None)["focus"] == "cash"
    assert _get(db, admin)["focus"] == "cash"
    other_admin = _account(db, tenant, "admin")
    assert _get(db, other_admin)["focus"] == "admin"


def test_layout_rejects_foreign_widgets_sizes_foci_and_old_versions(db):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())
    with pytest.raises(HTTPException) as error:
        _put(db, reader, "member", [("cash", "L")])
    assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        _put(db, reader, "member", [("attend", "S")])  # Widget ohne Recht (reports.personal)
    assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        _put(db, reader, "cash", [("todos", "M")])
    assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        _put(db, reader, "member", [("todos", "M")], version=CATALOG["layout_version"] + 1)
    assert error.value.status_code == 409


def test_size_outside_widget_sizes_is_rejected(db):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())
    with pytest.raises(HTTPException) as error:
        _put(db, reader, "member", [("session", "S")])
    assert error.value.status_code == 422


def test_lost_right_removes_widget_and_new_right_appends_it(db):
    tenant = make_tenant(db)
    writer = _account(db, tenant, "writer")
    _put(db, writer, "meet", [("session", "L"), ("subs", "M")])
    without_abgabebox = dataclasses.replace(writer, current_tenant_features=frozenset({"finance"}))
    assert [item["id"] for item in dashboard_routes.get_my_dashboard_layout(request=_Request(), db=db, user=without_abgabebox)["layout"]] == ["session"]
    # Gespeichert, als «files» noch nicht erlaubt war: kommt mit dem neuen Recht ans Ende
    row = db.get(UserDashboardPreference, (writer.user_id, tenant.id))
    layout = dict(row.layout)
    layout["layouts"] = {"meet": {"widgets": [{"id": "session", "size": "L"}], "known": ["session", "todos", "drafts", "subs", "agenda"]}}
    row.layout = layout
    db.flush()
    ids = [item["id"] for item in dashboard_routes.get_my_dashboard_layout(request=_Request(), db=db, user=writer)["layout"]]
    assert ids == ["session", "files"]


def test_layout_of_foreign_tenant_is_invisible(db):
    tenant = make_tenant(db)
    other = make_tenant(db, "Fremd")
    writer = _account(db, tenant, "writer")
    stranger = _account(db, other, "writer")
    _put(db, writer, "meet", [("todos", "M")])
    _put(db, stranger, "meet", [("files", "M")])
    # Laufzeitrolle mit RLS: gebunden an den eigenen Mandanten nur die eigene Zeile
    with as_app(db, tenant.id):
        rows = db.execute(text("SELECT tenant_id FROM user_dashboard_preference")).scalars().all()
    assert set(rows) == {tenant.id}
    with as_app(db, tenant.id):
        foreign = db.execute(
            text("UPDATE user_dashboard_preference SET layout = '{}'::jsonb WHERE tenant_id = :tenant_id"), {"tenant_id": other.id},
        ).rowcount
    assert foreign == 0
    # Gleiches Konto, anderer Mandant in der Session: keine Übernahme fremder Layouts
    swapped = dataclasses.replace(writer, current_tenant_id=other.id)
    assert dashboard_service.load_preference(db, swapped) == {}


def test_call_refuses_routes_with_unpassed_dependencies():
    """_call darf keine Abhängigkeit (Guard) still überspringen (Security-Review N3)."""
    from fastapi import Depends

    def guarded(db=None, user=None, _guard=Depends(lambda: None)):
        return "ok"

    with pytest.raises(TypeError):
        dashboard_service._call(guarded, db=None, user=None)


def test_wrapped_unexpected_error_is_logged(db, monkeypatch):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())

    def wrapped(_db, _user):
        try:
            raise KeyError("intern")
        except KeyError as exc:
            raise HTTPException(status_code=500, detail="kuratiert") from exc

    monkeypatch.setitem(dashboard_service.SUMMARIES, "agenda", wrapped)
    assert _get(db, reader)["widgets"]["agenda"]["state"] == "error"
    assert db.scalars(select(SystemErrorLog).where(SystemErrorLog.tenant_id == tenant.id, SystemErrorLog.error_type == "KeyError")).all()


def test_request_budget_marks_remaining_widgets_as_error(db, monkeypatch):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())
    monkeypatch.setattr(dashboard_service, "REQUEST_BUDGET_SECONDS", -1.0)
    result = _get(db, reader)
    assert {widget["state"] for widget in result["widgets"].values()} == {"error"}


def test_dashboard_requests_are_rate_limited_per_account(db, monkeypatch):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader")
    monkeypatch.setattr(dashboard_routes, "DASHBOARD_LIMIT_PER_MINUTE", 1)
    _get(db, reader)
    with pytest.raises(HTTPException) as info:
        _get(db, reader)
    assert info.value.status_code == 429
    # Anderes Konto ist nicht betroffen
    _get(db, _account(db, tenant, "reader"))


# ── Robustheit (1.12.2: Übersicht blieb auf «Wird geladen …») ─────────────


def test_attend_without_meetings_read_is_empty_instead_of_loading_forever(db):
    # Statistik (Kennzahl des Widgets) verlangt meetings.read; eine eigene Rolle nur mit
    # reports.personal bekam 403 und das Widget blieb auf «Wird geladen …».
    tenant = make_tenant(db)
    personal = _account(db, tenant, "custom", permissions=frozenset({"reports.personal"}))
    result = dashboard_service.build_widget(db, personal, "attend")
    assert result.state == "empty"
    writer = _account(db, tenant, "writer")
    assert dashboard_service.build_widget(db, writer, "attend").state == "normal"


def test_unreadable_layout_falls_back_to_default_and_is_logged(db, monkeypatch):
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())

    def broken(_db, _user):
        raise RuntimeError("Layout kaputt")

    monkeypatch.setattr(dashboard_service, "load_preference", broken)
    result = _get(db, reader)
    assert _ids(result) == ["session", "todos", "agenda"] and result["customized"] is False
    assert {widget["state"] for widget in result["widgets"].values()} <= {"normal", "empty"}
    assert db.scalars(select(SystemErrorLog).where(SystemErrorLog.tenant_id == tenant.id, SystemErrorLog.error_type == "RuntimeError")).all()


def test_widget_timeout_keeps_other_widgets_and_answers(db, monkeypatch):
    # Zeitlimit einer Zusammenfassung (statement_timeout) bricht nur dieses Widget ab, die
    # Transaktion bleibt für die übrigen Widgets nutzbar.
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())

    def slow(_db, _user):
        _db.execute(text("SET LOCAL statement_timeout = 50"))
        _db.execute(text("SELECT pg_sleep(1)"))

    monkeypatch.setitem(dashboard_service.SUMMARIES, "session", slow)
    result = _get(db, reader)
    assert result["widgets"]["session"]["state"] == "error"
    assert result["widgets"]["todos"]["state"] in {"normal", "empty"}
    assert result["widgets"]["agenda"]["state"] in {"normal", "empty"}


def _count_statements(db, call):
    """Führt call() aus und zählt die SQL-Statements (Muster wie test_list_query_counts)."""
    from sqlalchemy import event

    counter = {"n": 0}

    def count(*_args):
        counter["n"] += 1

    engine = db.connection().engine
    event.listen(engine, "before_cursor_execute", count)
    try:
        result = call()
    finally:
        event.remove(engine, "before_cursor_execute", count)
    return result, counter["n"]


# Obergrenzen der SQL-Statements je Anfrage mit grossem Mandanten. Gemessen wird die Statement-Zahl statt der Wandzeit
# (CI unter Last schwankt um Faktoren): N+1-Abfragen sprengen die Grenze, ein fehlender Index bleibt über die
# grosszügige Hänger-Grenze sichtbar. Obergrenzen = Messwert (admin 101, cash 135, meet 74, Statistik 16) + gut 20 % Reserve.
LARGE_TENANT_MAX_STATEMENTS = {"admin": 125, "cash": 165, "meet": 90}
LARGE_TENANT_STATS_MAX_STATEMENTS = 24
LARGE_TENANT_HANG_GUARD_SECONDS = 30


def test_dashboard_runtime_with_large_tenant(db, monkeypatch):
    """Grosser Mandant (viele Protokolle, Pendenzen, Termine, Buchungen, Dateien): die ganze Übersicht
    (jeder Schwerpunkt) scheitert in keinem Widget und braucht höchstens eine feste Zahl SQL-Statements
    (erkennt N+1); die Wandzeit gilt nur als Hänger-Schutz."""
    import time

    from sqlalchemy import insert

    # Das Produkt kappt Widgets nach 2,5 s Statement-Timeout bzw. 6 s Anfragebudget (-> state "error"). Unter CI-Last
    # reisst das zufällig Widgets weg; der Test prüft deshalb Statement-Zahl + Hänger-Schutz statt dieser Zeitgrenzen.
    monkeypatch.setattr(dashboard_service, "SUMMARY_STATEMENT_TIMEOUT_MS", LARGE_TENANT_HANG_GUARD_SECONDS * 1000)
    monkeypatch.setattr(dashboard_service, "REQUEST_BUDGET_SECONDS", float(LARGE_TENANT_HANG_GUARD_SECONDS))

    from app.models import Event, Protocol, ProtocolTodo, StoredFile, TodoStatus

    tenant = make_tenant(db)
    admin = _account(db, tenant, "admin")
    template = make_template(db, tenant.id)
    today = swiss_today()
    db.execute(insert(Protocol), [
        {"tenant_id": tenant.id, "template_id": template.id, "template_version": 1, "protocol_number": f"P-{i}",
         "protocol_date": today - timedelta(days=i % 900), "status": ("geplant", "durchgeführt", "abgeschlossen")[i % 3],
         "track_changes_enabled": False}
        for i in range(3000)
    ])
    open_status = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "open"))
    db.execute(insert(ProtocolTodo), [
        {"tenant_id": tenant.id, "sort_index": i, "task": f"Pendenz {i}", "todo_status_id": open_status}
        for i in range(4000)
    ])
    db.execute(insert(Event), [
        {"tenant_id": tenant.id, "title": f"Termin {i}", "event_date": today + timedelta(days=(i % 400) - 200), "event_category_id": 1}
        for i in range(2000)
    ])
    accounts = [make_finance_account(db, tenant.id, name=f"Konto {n}") for n in range(4)]
    db.execute(insert(FinanceTransaction), [
        {"account_id": accounts[i % 4].id, "amount": (i % 50) - 20, "description": f"Buchung {i}",
         "transaction_date": today - timedelta(days=i % 700)}
        for i in range(8000)
    ])
    db.execute(insert(StoredFile), [
        {"tenant_id": tenant.id, "original_name": f"foto-{i}.jpg", "mime_type": "image/jpeg", "storage_path": f"t/{i}.jpg",
         "file_size_bytes": 1000}
        for i in range(5000)
    ])
    db.flush()
    # Planer-Statistik wie im Betrieb (Autovacuum): ohne ANALYZE wählt Postgres je nach Zeitpunkt des Autovacuum-Laufs
    # unterschiedliche Pläne (Test dauerte dann 60 s statt 1 s)
    db.execute(text("ANALYZE protocol, protocol_todo, event, finance_transaction, stored_file"))
    for focus in ("admin", "cash", "meet"):
        _put(db, admin, focus, None)
        started = time.monotonic()
        result, n_statements = _count_statements(db, lambda: _get(db, admin))
        elapsed = time.monotonic() - started
        assert {widget["state"] for widget in result["widgets"].values()} <= {"normal", "empty", "read_only"}, result["widgets"]
        print(f"Schwerpunkt {focus}: {elapsed * 1000:.0f} ms, {n_statements} Statements für {len(result['widgets'])} Widgets")
        assert n_statements <= LARGE_TENANT_MAX_STATEMENTS[focus], n_statements
        assert elapsed < LARGE_TENANT_HANG_GUARD_SECONDS
    for widget_id in dashboard_service.WIDGET_ORDER:
        started = time.monotonic()
        dashboard_service.build_widget(db, admin, widget_id)
        print(f"  {widget_id}: {(time.monotonic() - started) * 1000:.0f} ms")
    # Kennzahl des Widgets «Anwesenheit» (lädt der Browser über die Statistik, ohne Cache). Eigene Anfrage: ohne das
    # Statement-Timeout der Übersicht (set_config(..., true) gilt sonst für die ganze Test-Transaktion; unter CI-Last
    # brach die Statistik daran ab, obwohl sie in der App eine eigene Transaktion hat)
    db.execute(text("SELECT set_config('statement_timeout', '0', true)"))
    from app.api.routes.statistics import get_statistics_overview

    started = time.monotonic()
    _, n_statements = _count_statements(
        db,
        lambda: get_statistics_overview(
            db=db, user=admin, year=today.year, cycle_config_id=None, cycle_offset=0, cached=False, compare=False
        ),
    )
    elapsed = time.monotonic() - started
    print(f"  attend (Statistik): {elapsed * 1000:.0f} ms, {n_statements} Statements")
    assert n_statements <= LARGE_TENANT_STATS_MAX_STATEMENTS, n_statements
    assert elapsed < LARGE_TENANT_HANG_GUARD_SECONDS


def test_session_widget_refresh_does_not_close_the_request_transaction(db):
    """Prod-Fehlerprotokoll 1.12.x: GET /api/dashboard -> 500 ResourceClosedError «This transaction
    is closed». Das Widget «Nächste Sitzung» führt veraltete Anwesenheitslisten nach
    (refresh_membership_blocks) und committete dabei im Savepoint des Widgets - das schloss die
    äussere Transaktion samt Savepoint. Jetzt: kein Commit im Widget, alle Widgets antworten."""
    from tests.factories import make_participant, make_protocol_element, make_template_participant
    from tests.factories import make_protocol_element_block

    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())
    template = make_template(db, tenant.id)
    person = make_participant(db, tenant.id, "Neu Dabei")
    make_template_participant(db, template.id, person.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="P-next", protocol_date=swiss_today() + timedelta(days=3))
    # Veraltete Liste: die neue Person fehlt -> Nachführen ändert den Block
    make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {"attendance_entries": []}, element_type_code="attendance")
    result = _get(db, reader)
    assert result["widgets"]["session"]["state"] == "normal", result["widgets"]
    assert result["widgets"]["todos"]["state"] in {"normal", "empty"}
    assert result["widgets"]["agenda"]["state"] in {"normal", "empty"}
    # Die Anfrage-Transaktion lebt weiter (Zeitlimit gilt weiter für alle Widgets)
    assert db.execute(text("SHOW statement_timeout")).scalar() == f"{dashboard_service.SUMMARY_STATEMENT_TIMEOUT_MS}ms"


def test_widget_that_commits_or_rolls_back_is_isolated(db, monkeypatch):
    """Ein Widget darf die Transaktion der Anfrage nie beenden: Commit im Fach-Code wird zum Flush
    im Savepoint, Rollback/Close gelten als Fehler dieses Widgets; die übrigen Widgets antworten."""
    tenant = make_tenant(db)
    reader = _account(db, tenant, "reader", features=frozenset())
    for method in ("commit", "rollback", "close"):
        def closing(_db, _user, _method=method):
            getattr(_db, _method)()
            return {"empty": True}

        monkeypatch.setitem(dashboard_service.SUMMARIES, "session", closing)
        result = _get(db, reader)
        assert result["widgets"]["session"]["state"] == ("empty" if method == "commit" else "error"), method
        assert result["widgets"]["todos"]["state"] in {"normal", "empty"}, method
        assert result["widgets"]["agenda"]["state"] in {"normal", "empty"}, method
        assert db.execute(text("SHOW statement_timeout")).scalar() == f"{dashboard_service.SUMMARY_STATEMENT_TIMEOUT_MS}ms"


# ── Ladezeit (1.17, TTFB Startseite) ─────────────────────────────────────


def test_visibility_building_blocks_are_loaded_once_per_request(db):
    """Lesekreise und Aufträge über der Clearance: je Anfrage eine Abfrage statt eine je Widget;
    ausserhalb der Übersicht gilt der Zwischenspeicher nicht (Schreibwege sehen nie einen alten Stand)."""
    from sqlalchemy import event

    from app.core.db import engine
    from app.core.request_memo import memoized, request_memo

    tenant = make_tenant(db)
    writer = _account(db, tenant, "writer")
    _put(db, writer, "meet", None)
    statements: list[str] = []

    def _before(_conn, _cursor, statement, _params, _ctx, _many):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _before)
    try:
        result = _get(db, writer)
    finally:
        event.remove(engine, "before_cursor_execute", _before)
    assert {"todos", "files", "session"} <= set(result["widgets"])
    assert sum("FROM circle_member" in sql for sql in statements) == 1
    assert sum("FROM submission_assignment WHERE" in sql and "greatest" in sql for sql in statements) <= 1
    assert "hocx.request_memo" not in db.info

    calls = []
    assert memoized(db, ("k",), lambda: calls.append(1) or 1) == 1
    assert memoized(db, ("k",), lambda: calls.append(1) or 1) == 1
    assert len(calls) == 2  # ohne request_memo immer frisch
    with request_memo(db):
        memoized(db, ("k",), lambda: calls.append(1) or 1)
        memoized(db, ("k",), lambda: calls.append(1) or 1)
    assert len(calls) == 3


def test_dashboard_sends_server_timing_per_widget(db):
    from fastapi import Response

    tenant = make_tenant(db)
    writer = _account(db, tenant, "writer")
    _put(db, writer, "meet", None)
    response = Response()
    result = dashboard_routes.get_dashboard(request=_Request(), response=response, db=db, user=writer)
    header = response.headers["server-timing"]
    names = [part.split(";")[0].strip() for part in header.split(",")]
    assert names == [f"w-{item['id']}" for item in result["layout"]] + ["total"]
    assert all(";dur=" in part for part in header.split(","))


def test_dashboard_runs_without_jit(db, monkeypatch):
    """JIT übersetzte die Dateiliste (hohe Kostenschätzung durch die K5-Bedingungen) bei jedem
    Aufruf neu (gemessen 190 ms bei 45 ms Laufzeit); seit 1.17 ist er für jede App-Verbindung aus
    (Verbindungsparameter des Engines, test_db_connection_options)."""
    from sqlalchemy import text as sql_text

    tenant = make_tenant(db)
    writer = _account(db, tenant, "writer")
    seen = {}

    def _probe(db_, user_):
        seen["jit"] = db_.scalar(sql_text("SELECT current_setting('jit')"))
        return {"empty": True}

    monkeypatch.setitem(dashboard_service.SUMMARIES, "todos", _probe)
    _get(db, writer)
    assert seen["jit"] == "off"
