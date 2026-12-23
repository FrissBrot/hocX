"""Freie Terminlisten über die Routen (1.19 I2): eingefügter Text (E13) und Excel/CSV/Text-Datei ohne
hocX-Format deuten, Rückfragen beantworten, über den Termin-Import (I1) mit Auswahl übernehmen."""
from __future__ import annotations

import asyncio
import io
import json
from datetime import date

import pytest
from fastapi import HTTPException, UploadFile
from openpyxl import Workbook
from pydantic import ValidationError
from sqlalchemy import select
from starlette.datastructures import Headers

from app.api.routes import events as routes
from app.models import Event, ImportBatch
from app.services import event_free_import
from app.services.event_import_review import EventImportOptions
from tests.factories import make_app_user, make_current_user, make_event, make_tenant

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch):
    monkeypatch.setattr("app.services.event_service.swiss_today", lambda: date(2026, 12, 23))


def _setup(db, role: str = "writer"):
    tenant = make_tenant(db)
    person = make_app_user(db, email=f"free-{tenant.id}@example.com", tenant_id=tenant.id, role_code="writer")
    return tenant, make_current_user(tenant.id, role=role, user_id=person.id)


def _text(db, user, text: str, answers: dict | None = None) -> dict:
    payload = routes.EventFreeImportTextRequest(text=text, answers=routes.EventFreeImportAnswers(**(answers or {})))
    return routes.analyze_free_events_text(payload=payload, db=db, user=user)


def _xlsx(rows: list[list]) -> bytes:
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _file(db, user, data: bytes, filename: str, answers: dict | None = None) -> dict:
    upload = UploadFile(file=io.BytesIO(data), filename=filename, headers=Headers({"content-type": XLSX_TYPE}))
    return asyncio.run(routes._analyze_free_events_file_impl(file=upload, answers=json.dumps(answers or {}), db=db, user=user))


def _import(db, user, analysis: dict, selected: list[int], **options):
    payload = routes.EventImportRowsRequest(
        headers=analysis["headers"], rows=analysis["rows"], column_map=analysis["column_map"], source="text",
        options=EventImportOptions(selected_rows=selected, **options),
    )
    return routes.import_events_rows(payload=payload, db=db, user=user)


def test_pasted_text_is_interpreted_checked_and_imported(db):
    tenant, user = _setup(db)
    existing = make_event(db, tenant.id, title="Höck", event_date=date(2027, 3, 20))
    existing.location = "Pfarreiheim"
    db.flush()
    analysis = _text(db, user, "Jahresprogramm 2027\nMärz\n14. Waldweihnacht 14–17 Uhr pfarreiheim\nSa 20.3. Höck\n31.2. Kaputt")
    assert (analysis["year"], analysis["year_source"]) == (2027, "heading")
    rows = {row["row_number"]: row for row in analysis["preview"]["rows"]}
    assert rows[2]["event_date"] == "2027-03-14" and rows[2]["start_time"] == "14:00" and rows[2]["end_time"] == "17:00"
    assert rows[2]["location_suggestion"] == "Pfarreiheim" and rows[2]["source_row"] == 3 and rows[2]["status"] == "ready"
    assert rows[3]["status"] == "duplicate" and rows[3]["duplicate"]["event_id"] == str(existing.public_id)
    assert rows[4]["error_code"] == "startDateFormat"
    result = _import(db, user, analysis, [2])
    assert result.created_count == 1 and result.skipped_count == 2
    created = db.scalar(select(Event).where(Event.tenant_id == tenant.id, Event.title == "Waldweihnacht"))
    assert (created.event_date, created.location, created.start_time.hour) == (date(2027, 3, 14), "Pfarreiheim", 14)
    assert db.scalar(select(ImportBatch.source).where(ImportBatch.public_id == result.batch_id)) == "text"


def test_year_question_and_answer(db):
    _tenant, user = _setup(db)
    analysis = _text(db, user, "5.12. Chlausabend\n20.12. Weihnachtsfeier")
    assert analysis["questions"] == [{"kind": "year", "options": [2026, 2027], "rows": 2, "series_id": None, "problem": None, "max": None}] or \
        analysis["questions"][0]["kind"] == "year"
    assert all(row["error_code"] == "startDateMissing" for row in analysis["preview"]["rows"])
    answered = _text(db, user, "5.12. Chlausabend\n20.12. Weihnachtsfeier", answers={"year": 2026})
    assert [row["event_date"] for row in answered["preview"]["rows"]] == ["2026-12-05", "2026-12-20"]


def test_series_become_single_events_and_can_be_deselected(db):
    tenant, user = _setup(db)
    text = "jeden Dienstag 19–21 Uhr Probe ab 5.1.2027\nSa 13.3.2027 Konzert"
    analysis = _text(db, user, text)
    [series] = analysis["series"]
    assert series["problem"] == "missing_end"
    answered = _text(db, user, text, answers={"series": {series["id"]: {"start": None, "end": "2027-01-26"}}})
    rows = answered["preview"]["rows"]
    occurrences = [row for row in rows if row["series_id"] == series["id"]]
    assert [row["event_date"] for row in occurrences] == ["2027-01-05", "2027-01-12", "2027-01-19", "2027-01-26"]
    # Einzeln abwählen: die zweite Probe fällt weg
    selected = [row["row_number"] for row in rows if row["event_date"] != "2027-01-12"]
    result = _import(db, user, answered, selected)
    titles = sorted((event.title, event.event_date) for event in db.scalars(select(Event).where(Event.tenant_id == tenant.id)))
    assert result.created_count == 4
    assert titles == [("Konzert", date(2027, 3, 13)), ("Probe", date(2027, 1, 5)), ("Probe", date(2027, 1, 19)), ("Probe", date(2027, 1, 26))]


def test_excel_without_hocx_format(db):
    _tenant, user = _setup(db)
    data = _xlsx([
        ["Programm 2026/27"], [], ["Wann", "Was", "Wo", "Zeit"],
        ["Sa 15.8.", "Sommerlager Abschluss", "Wald", "ganzer Tag"], ["12.12.", "Chlaus", "Pfarreiheim", "18-20"],
        [date(2027, 1, 16), "Schlittelplausch", "Flumserberg", "9.00-16.00"],
    ])
    analysis = _file(db, user, data, "programm.xlsx")
    rows = analysis["preview"]["rows"]
    assert [(row["event_date"], row["title"], row["location"], row["start_time"]) for row in rows] == [
        ("2026-08-15", "Sommerlager Abschluss", "Wald", None),
        ("2026-12-12", "Chlaus", "Pfarreiheim", "18:00"),
        ("2027-01-16", "Schlittelplausch", "Flumserberg", "09:00"),
    ]
    assert analysis["year_source"] == "heading"


def test_text_file_and_csv(db):
    _tenant, user = _setup(db)
    txt = _file(db, user, "Jahresprogramm 2027\n14.3. Waldtag, Wald\n".encode(), "programm.txt")
    assert [(row["event_date"], row["title"], row["location"]) for row in txt["preview"]["rows"]] == [("2027-03-14", "Waldtag", "Wald")]
    csv = _file(db, user, "Datum;Anlass\n14.03.2027;Waldtag\n".encode(), "liste.csv")
    assert [(row["event_date"], row["title"]) for row in csv["preview"]["rows"]] == [("2027-03-14", "Waldtag")]


def test_file_checks_magic_bytes_and_limits(db):
    _tenant, user = _setup(db)
    with pytest.raises(HTTPException) as caught:
        _file(db, user, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"x" * 100, "alt.xls")
    assert caught.value.detail["code"] == "tabular_xls_unsupported"
    with pytest.raises(HTTPException) as caught:
        _file(db, user, b"not a zip", "fake.xlsx")
    assert caught.value.detail["code"] == "tabular_unsupported_format"
    with pytest.raises(HTTPException) as caught:
        _file(db, user, ("x;" * 60 + "\n").encode(), "breit.csv")
    assert caught.value.detail["code"] == "tabular_too_many_columns"


def test_text_limits_and_answers_validation():
    with pytest.raises(ValidationError):
        routes.EventFreeImportTextRequest(text="x" * (event_free_import.MAX_TEXT_CHARS + 1))
    with pytest.raises(ValidationError):
        routes.EventFreeImportTextRequest(text="a\x00b")
    with pytest.raises(ValidationError):
        routes.EventFreeImportAnswers(year=1500)


def test_too_many_lines_is_a_400(db):
    _tenant, user = _setup(db)
    with pytest.raises(HTTPException) as caught:
        _text(db, user, "14.3.2027 Waldtag\n" * (event_free_import.MAX_TEXT_LINES + 1))
    assert caught.value.status_code == 400 and caught.value.detail["code"].startswith("free_import_")


def test_reader_cannot_analyze(db):
    tenant = make_tenant(db)
    reader = make_current_user(tenant.id, role="reader")
    with pytest.raises(HTTPException) as caught:
        _text(db, reader, "14.3.2027 Waldtag")
    assert caught.value.status_code == 403


def test_known_locations_and_tags_only_from_own_tenant(db):
    _tenant, user = _setup(db)
    other = make_tenant(db, "Fremd")
    foreign = make_event(db, other.id, title="X", event_date=date(2027, 1, 1))
    foreign.location = "Geheimort"
    db.flush()
    analysis = _text(db, user, "Jahresprogramm 2027\n14.3. Waldtag, geheimort")
    assert analysis["preview"]["rows"][0]["location"] == "geheimort"
    assert analysis["preview"]["rows"][0]["location_suggestion"] is None


def test_security_review_limits(db):
    """Security-Review I2: Rechenlast und Speicher begrenzt, Datumsbereich der Antworten geprüft."""
    import time as clock

    _tenant, user = _setup(db)
    # Raster über dem Zeichenbudget: abgelehnt statt minutenlang gedeutet
    big = ("14.03.2027;" + "Waldtag mit vielen Worten " * 20 + "\n") * 1000
    started = clock.monotonic()
    with pytest.raises(HTTPException) as caught:
        _file(db, user, big.encode(), "gross.csv")
    assert caught.value.detail["code"] == "free_import_too_large" and clock.monotonic() - started < 10
    # Textdatei nur aus Zeilenumbrüchen: vor dem Aufteilen abgelehnt
    with pytest.raises(HTTPException) as caught:
        _file(db, user, b"x\n" * 500_000, "lang.txt")
    assert caught.value.detail["code"] == "csv_too_many_rows"
    # Eingefügter Text mit zu vielen Spalten
    with pytest.raises(HTTPException) as caught:
        _text(db, user, "a\t" * 60 + "\n" + "b\t" * 60)
    assert caught.value.detail["code"] == "free_import_too_many_columns"
    with pytest.raises(ValidationError):
        routes.EventFreeImportAnswers(series={"s1": {"start": "2027-01-05", "end": "9999-12-31"}})


def test_large_but_allowed_grid_is_fast(db):
    import time as clock

    _tenant, user = _setup(db)
    lines = "\n".join(f"{day % 28 + 1}.{day % 12 + 1}.2027 A{day} 14 Uhr" for day in range(2000))
    assert len(lines) <= event_free_import.MAX_TEXT_CHARS
    started = clock.monotonic()
    analysis = _text(db, user, lines)
    assert len(analysis["preview"]["rows"]) == 2000 and clock.monotonic() - started < 30
