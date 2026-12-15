"""Dialog «Neues Protokoll» (1.17): Datumsvorschlag «Nächste Sitzung» und Doppel-Hinweis.

Beide Wege lesen nur: Vorschlag aus ``template.next_event_id`` (nicht vor heute, nicht abgesagt,
noch ohne Protokoll der Vorlage), Doppel-Hinweis in ``GET /protocols/preview`` nur für lesbare
Protokolle; fremde Vorlagen ergeben 404, Leser ohne meetings.edit 403."""
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from app.api.routes.protocols import preview_protocol, protocol_create_suggestion
from app.services import todo_fine_service
from tests.factories import make_current_user, make_event, make_protocol, make_template, make_tenant


def _setup(db, *, days_ahead: int = 10, cancelled: bool = False):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id, name="Vorstandssitzung")
    today = todo_fine_service.today()
    event = make_event(db, tenant.id, title="Nächste Sitzung", event_date=today + timedelta(days=days_ahead), is_cancelled=cancelled)
    template.next_event_id = event.id
    make_protocol(db, tenant.id, template.id, protocol_number="P-1", protocol_date=today - timedelta(days=30))
    db.flush()
    return tenant, template, event, today


def test_suggests_next_session_with_source_protocol(db):
    tenant, template, event, today = _setup(db)
    result = protocol_create_suggestion(template.public_id, db=db, user=make_current_user(tenant.id))
    assert result == {"next_session_date": event.event_date, "source_protocol_date": today - timedelta(days=30)}


@pytest.mark.parametrize("days_ahead,cancelled", [(-1, False), (5, True)])
def test_no_suggestion_for_past_or_cancelled_session(db, days_ahead, cancelled):
    tenant, template, _event, _today = _setup(db, days_ahead=days_ahead, cancelled=cancelled)
    result = protocol_create_suggestion(template.public_id, db=db, user=make_current_user(tenant.id))
    assert result == {"next_session_date": None, "source_protocol_date": None}


def test_no_suggestion_when_protocol_for_session_exists(db):
    tenant, template, event, _today = _setup(db)
    make_protocol(db, tenant.id, template.id, protocol_number="P-2", protocol_date=event.event_date)
    db.flush()
    result = protocol_create_suggestion(template.public_id, db=db, user=make_current_user(tenant.id))
    assert result["next_session_date"] is None


def test_suggestion_is_tenant_scoped_and_needs_edit_right(db):
    tenant, template, _event, _today = _setup(db)
    other = make_tenant(db)
    with pytest.raises(HTTPException) as error:
        protocol_create_suggestion(template.public_id, db=db, user=make_current_user(other.id))
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        protocol_create_suggestion(template.public_id, db=db, user=make_current_user(tenant.id, role="reader"))
    assert error.value.status_code == 403


def test_preview_names_existing_protocol_on_same_date(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    other_template = make_template(db, tenant.id, name="Andere")
    existing = make_protocol(db, tenant.id, template.id, protocol_number="P-1", protocol_date=date(2027, 1, 10))
    make_protocol(db, tenant.id, other_template.id, protocol_number="A-1", protocol_date=date(2027, 1, 17))
    db.flush()
    user = make_current_user(tenant.id)
    same_day = preview_protocol(template.public_id, date(2027, 1, 10), db=db, user=user)
    assert same_day["existing_protocol_id"] == str(existing.public_id)
    # Anderes Datum oder Protokoll einer anderen Vorlage: kein Hinweis
    assert preview_protocol(template.public_id, date(2027, 1, 11), db=db, user=user)["existing_protocol_id"] is None
    assert preview_protocol(template.public_id, date(2027, 1, 17), db=db, user=user)["existing_protocol_id"] is None
