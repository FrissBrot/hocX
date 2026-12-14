"""Datenauskunft je Person: vertrauliche Termine nur ohne Titel/Ort (K6/K7, wie das Postfach) -
die Auskunft verlässt hocX als Datei, auch an Personen ohne Clearance für den Termin."""
from __future__ import annotations

from datetime import date

from app.models import Circle, CircleMember
from app.services import event_attendance_service as svc
from app.services.data_export import personal
from tests.factories import make_app_user, make_event, make_tenant


def test_personal_export_hides_confidential_event_titles(db):
    tenant = make_tenant(db, "Auskunft Org")
    anna = make_app_user(db, "anna-export@example.com", first_name="Anna", last_name="Muster", tenant_id=tenant.id, role_code="reader")
    circle = Circle(tenant_id=tenant.id, name="Kreis")
    db.add(circle)
    db.flush()
    db.add(CircleMember(tenant_id=tenant.id, circle_id=circle.id, kind="user", user_id=anna.id))
    secret = make_event(db, tenant.id, "Geheimes Personalgespräch", event_date=date(2027, 2, 1), event_category_id=2)
    secret.classification = 2  # vertraulich
    secret.location = "Büro Präsidium"
    secret.leadership_ids = [anna.id]
    normal = make_event(db, tenant.id, "Training", event_date=date(2027, 2, 2), event_category_id=2)
    for event in (secret, normal):
        event.attendance_enabled = True
        event.invitation_circle_id = circle.id
    db.flush()
    svc.sync_rows(db, secret)
    svc.sync_rows(db, normal)
    data = personal.collect(db, anna)
    assert {row["title"] for row in data["event_attendance"]} == {None, "Training"}
    leading = [row for row in data["events"] if row["role"] == "leadership"]
    assert leading and all(row["title"] is None and row["location"] is None for row in leading)
