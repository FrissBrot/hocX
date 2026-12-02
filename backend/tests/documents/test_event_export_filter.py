"""Filter des Export-Dialogs für Termine (1.11, Seitenkontext ``export_filter``).

Der Dialog rechnet dieselben Filter im Browser nach (frontend/lib/documents/event-export-filter.ts):
was er als «N Termine» zählt, muss in PDF, CSV, Excel und Kalender stehen - nur Termine des
eigenen Mandanten, ungültige Filter ergeben 422."""
from __future__ import annotations

import io
import secrets
from datetime import date
from types import SimpleNamespace

import msoffcrypto
import pytest
from fastapi import HTTPException
from openpyxl import load_workbook
from pydantic import ValidationError
from sqlalchemy import select

from app.api.routes import documents as routes
from app.documents import service as document_service
from app.documents.catalog import EventExportFilter
from app.documents.service import DocumentRequest
from app.models import DocumentTemplate, EventCycle
from app.services.event_categories import HOLIDAY_CATEGORY_ID
from app.services.event_filter import event_matches_export_filter
from tests.factories import make_app_user, make_current_user, make_cycle_config, make_event, make_tenant

TODAY = date(2026, 6, 15)
PASSWORD = secrets.token_urlsafe(16)


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    monkeypatch.setattr(db, "rollback", lambda: None)


def _event(title: str, start: date, end: date | None = None, *, tag: str | None = None, category: int = 4, cancelled: bool = False):
    return SimpleNamespace(
        id=hash(title) % 100000, public_id=title, title=title, event_date=start, event_end_date=end, tag=tag,
        event_category_id=category, is_cancelled=cancelled, description=None, location=None,
    )


def _matches(event, **raw) -> bool:
    return event_matches_export_filter(event, EventExportFilter(**raw).model_dump(), today=TODAY)


# ── Regeln (ohne Datenbank) ──────────────────────────────────────────────────


def test_range_upcoming_past_and_custom():
    running = _event("läuft", date(2026, 6, 10), date(2026, 6, 20))
    past = _event("vorbei", date(2026, 6, 1))
    today = _event("heute", TODAY)
    assert _matches(running, range="upcoming") and _matches(today, range="upcoming")
    assert not _matches(past, range="upcoming") and _matches(past, range="past")
    assert not _matches(today, range="past")
    # von–bis: überlappend zählt
    assert _matches(running, range="custom", date_from=date(2026, 6, 18), date_to=date(2026, 6, 30))
    assert not _matches(past, range="custom", date_from=date(2026, 6, 2))
    assert _matches(past, range="custom", date_to=date(2026, 6, 1))


def test_tags_untagged_categories_holidays_cancelled_query():
    multi = _event("Lager", TODAY, tag="Lager, Sommer")
    plain = _event("ohne", TODAY)
    holiday = _event("Ferien", TODAY, category=HOLIDAY_CATEGORY_ID)
    cancelled = _event("abgesagt", TODAY, tag="Sitzung", cancelled=True)
    assert _matches(multi, tags=["sommer"]) and _matches(multi, tags=["Lager, Sommer"])
    assert not _matches(plain, tags=["Sommer"]) and _matches(plain, untagged=True)
    assert not _matches(multi, untagged=True) and _matches(multi, untagged=True, tags=["Lager"])
    assert _matches(plain, categories=["other"]) and not _matches(plain, categories=["camp"])
    assert not _matches(holiday) and _matches(holiday, holidays="include") and not _matches(plain, holidays="only")
    # Tag/Kategorie gelten nicht für Ferien & Feiertage
    assert _matches(holiday, holidays="include", tags=["Lager"], categories=["camp"])
    assert _matches(cancelled) and not _matches(cancelled, include_cancelled=False)
    assert _matches(multi, query="lag") and not _matches(multi, query="xyz")


@pytest.mark.parametrize(
    "raw",
    [
        {"range": "soon"},
        {"unbekannt": True},
        {"date_from": "2026-07-01", "date_to": "2026-06-01"},
        {"date_from": "kein-datum"},
        {"cycles": [{"config_id": "nicht-uuid", "year": 2026}]},
        {"cycles": [{"config_id": "00000000-0000-0000-0000-000000000001", "year": 99999}]},
        {"categories": ["holiday"]},
        {"holidays": "maybe"},
        {"tags": ["x" * 121]},
        {"exclude_ids": ["abc"]},
        {"query": "x" * 201},
        "kein-objekt",
    ],
)
def test_invalid_filter_is_rejected(raw):
    with pytest.raises(ValidationError):
        DocumentRequest(document_type="events", params={"export_filter": raw})


# ── Export über die Routen (alle Formate) ────────────────────────────────────


@pytest.fixture
def world(db):
    tenant = make_tenant(db, "Termin-Verein")
    other = make_tenant(db, "Fremder Verein")
    events = {
        "zukunft": make_event(db, tenant.id, title="Sommerlager", event_date=date(2099, 7, 4), event_category_id=4),
        "vergangen": make_event(db, tenant.id, title="Altjahrshock", event_date=date(2001, 12, 30), event_category_id=4),
        "abgesagt": make_event(db, tenant.id, title="Abgesagter Ausflug", event_date=date(2099, 8, 1), event_category_id=4, is_cancelled=True),
        "ferien": make_event(db, tenant.id, title="Sommerferien", event_date=date(2099, 7, 10), event_category_id=HOLIDAY_CATEGORY_ID),
    }
    events["zukunft"].tag = "Lager"
    events["abgesagt"].tag = "Ausflug"
    make_event(db, other.id, title="Fremdtermin", event_date=date(2099, 7, 5))
    db.flush()
    reader = make_app_user(db, email="reader@termin.example", tenant_id=tenant.id, role_code="reader")
    admin = make_app_user(db, email="admin@fremd.example", tenant_id=other.id, role_code="admin")
    return {
        "tenant": tenant,
        "other": other,
        "events": events,
        "reader": make_current_user(tenant.id, role="reader", user_id=reader.id),
        "other_admin": make_current_user(other.id, role="admin", user_id=admin.id),
        "foreign_cycle": make_cycle_config(db, other.id, name="Fremder Zyklus"),
        "cycle": make_cycle_config(db, tenant.id, name="Vereinsjahr"),
    }


def _decrypt(response) -> str:
    office = msoffcrypto.OfficeFile(io.BytesIO(response.body))
    office.load_key(password=PASSWORD)
    plain = io.BytesIO()
    office.decrypt(plain)
    workbook = load_workbook(plain)
    return "\n".join(";".join(str(value) for value in row if value is not None) for sheet in workbook for row in sheet.iter_rows(values_only=True))


def _table_template(db, tenant_id: int):
    """Tabellenvorlage für Termine (Plattform-Vorlage «Tabelle»), damit CSV/Excel eine Tabelle haben."""
    return db.scalar(select(DocumentTemplate).where(DocumentTemplate.document_type == "events", DocumentTemplate.system_key == "events_table"))


def _export(db, user, fmt: str, export_filter: dict, *, template=None) -> str:
    body = routes.FormatExportRequest(
        document_type="events", format=fmt, password=PASSWORD, params={"export_filter": export_filter},
        template_id=template.public_id if template is not None else None,
    )
    try:
        response = routes.export_document_format(body, db=db, user=user)
    except HTTPException as exc:
        assert exc.status_code == 422  # keine Zeile mehr -> keine Tabelle
        return ""
    return response.body.decode("utf-8") if fmt == "ics" else _decrypt(response)


def _pdf_titles(db, user, export_filter: dict) -> str:
    """Inhalt des PDFs: die kompilierten Blöcke, aus denen Typst rendert."""
    prepared = document_service.prepare(db, user, user.current_tenant_id, DocumentRequest(document_type="events", params={"export_filter": export_filter}))
    return str([block.model_dump(mode="json") for block in prepared.compiled.blocks])


@pytest.mark.parametrize("fmt", ["pdf", "csv", "xlsx", "ics"])
def test_each_format_applies_the_filter(db, world, fmt):
    template = _table_template(db, world["tenant"].id)

    def exported(**raw) -> str:
        if fmt == "pdf":
            return _pdf_titles(db, world["reader"], raw)
        return _export(db, world["reader"], fmt, raw, template=template)

    everything = exported(range="all", holidays="include")
    for title in ("Sommerlager", "Altjahrshock", "Abgesagter Ausflug", "Sommerferien"):
        assert title in everything
    assert "Fremdtermin" not in everything

    upcoming = exported(range="upcoming", include_cancelled=False)
    assert "Sommerlager" in upcoming
    assert "Altjahrshock" not in upcoming and "Abgesagter Ausflug" not in upcoming and "Sommerferien" not in upcoming

    tagged = exported(tags=["Ausflug"])
    assert "Abgesagter Ausflug" in tagged and "Sommerlager" not in tagged

    excluded = exported(range="upcoming", exclude_ids=[str(world["events"]["zukunft"].public_id)])
    assert "Sommerlager" not in excluded and "Abgesagter Ausflug" in excluded

    custom = exported(range="custom", date_from="2001-01-01", date_to="2001-12-31")
    assert "Altjahrshock" in custom and "Sommerlager" not in custom


def test_cycle_period_by_date_or_assignment(db, world):
    cycle = world["cycle"]
    # Altjahrshock ist ausdrücklich dem Vereinsjahr 2099 zugeordnet, liegt zeitlich aber 2001
    db.add(EventCycle(event_id=world["events"]["vergangen"].id, cycle_config_id=cycle.id, cycle_year=2099))
    db.flush()
    text = _pdf_titles(db, world["reader"], {"cycles": [{"config_id": str(cycle.public_id), "year": 2099}]})
    assert "Sommerlager" in text and "Altjahrshock" in text
    text = _pdf_titles(db, world["reader"], {"cycles": [{"config_id": str(cycle.public_id), "year": 2098}]})
    assert "Sommerlager" not in text and "Altjahrshock" not in text


def test_foreign_cycle_is_not_found(db, world):
    """Zyklus eines fremden Mandanten: wie nicht vorhanden (404), kein Export."""
    foreign = {"cycles": [{"config_id": str(world["foreign_cycle"].public_id), "year": 2099}]}
    with pytest.raises(HTTPException) as excinfo:
        routes.export_document_format(
            routes.FormatExportRequest(document_type="events", format="ics", params={"export_filter": foreign}), db=db, user=world["reader"]
        )
    assert excinfo.value.status_code == 404


def test_foreign_tenant_sees_only_own_events(db, world):
    """Ein fremder Admin mit den IDs unserer Termine bekommt nur seine eigenen."""
    ids = [str(event.public_id) for event in world["events"].values()]
    text = _export(db, world["other_admin"], "ics", {"range": "all", "holidays": "include", "exclude_ids": ids})
    assert "Fremdtermin" in text and "Sommerlager" not in text


def test_invalid_filter_returns_422_over_http(db, world):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.core.db import get_db
    from app.core.security import get_current_user

    app = FastAPI()
    app.include_router(routes.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: world["reader"]
    with TestClient(app) as client:
        for bad in ({"range": "bald"}, {"exclude_ids": ["x"]}, {"tags": [], "extra": 1}):
            response = client.post("/api/documents/export", json={"document_type": "events", "format": "ics", "params": {"export_filter": bad}})
            assert response.status_code == 422, bad
