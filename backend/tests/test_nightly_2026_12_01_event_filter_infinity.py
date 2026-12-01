"""Nachtlauf 2026-12-01 (dokumente/eingaben): unendliche Zahlen im Terminfilter.

Pythons JSON-Parser nimmt ``Infinity`` und ``1e999`` an und macht daraus ``float("inf")``. Der
Terminfilter eines Dokument-Bausteins (``event_filter``, frei geformtes Objekt) wandelte Grenze,
Fenster und Zyklus-Versatz mit ``int()`` um und fing nur TypeError/ValueError ab: ``int(inf)``
wirft OverflowError. Export, Vorschau und PDF des Dokuments endeten so mit HTTP 500 und einem
Eintrag im Fehlerprotokoll statt mit dem Standardwert wie bei jeder anderen ungültigen Zahl."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.api.routes import documents as routes
from app.api.routes import document_studio as studio
from app.models import DocumentTemplate, DocumentTemplateRevision
from app.services.event_filter import DEFAULT_WINDOW_END_DAYS, DEFAULT_WINDOW_START_DAYS, normalize_event_filter
from tests.factories import make_app_user, make_current_user, make_tenant

INFINITY = float("inf")


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    monkeypatch.setattr(db, "rollback", lambda: None)


@pytest.fixture
def admin(db):
    from app.documents.system_templates import sync_system_templates

    sync_system_templates(db)
    tenant = make_tenant(db, "Terminfilter")
    user = make_app_user(db, email="admin@terminfilter.example", tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, role="admin", user_id=user.id)


@pytest.mark.parametrize("value", [INFINITY, -INFINITY, float("nan")])
def test_non_finite_numbers_fall_back_to_the_defaults(value):
    normalized = normalize_event_filter({
        "limit": value,
        "range": {"mode": "window", "start_days": value, "end_days": value},
        "cycle": {"offset": value},
    })

    assert normalized["limit"] is None
    assert normalized["range"]["start_days"] == DEFAULT_WINDOW_START_DAYS
    assert normalized["range"]["end_days"] == DEFAULT_WINDOW_END_DAYS
    assert normalized["cycle"]["offset"] == 0


def test_calendar_export_with_infinite_limit_does_not_crash(db, admin):
    body = routes.FormatExportRequest(document_type="events", format="ics", params={"event_filter": {"limit": INFINITY}})

    response = routes.export_document_format(body, db=db, user=admin)

    assert response.status_code == 200 and response.body.startswith(b"BEGIN:VCALENDAR")


def test_template_with_infinite_filter_values_is_stored_as_valid_json(db, admin):
    content = {
        "masters": [{"id": "default"}],
        "body": [{"type": "data_block", "id": "ev", "component": "event_table", "params": {"event_filter": {"limit": INFINITY}}}],
    }

    created = studio.create_document_template(studio.TemplateCreate(name="Unendlich", document_type="events", content=content), db=db, user=admin)
    db.flush()

    template = db.scalar(select(DocumentTemplate).where(DocumentTemplate.public_id == created.id))
    stored = db.scalars(select(DocumentTemplateRevision.content_json).where(DocumentTemplateRevision.template_id == template.id)).all()
    assert stored
    # allow_nan=False: so streng wie PostgreSQL (jsonb kennt weder Infinity noch NaN)
    json.dumps(stored, allow_nan=False)
