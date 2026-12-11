"""Termin-Import über alle Felder und gleiches Format wie der Export (hocX 1.15).

Export (CSV/Excel der Terminseite) → bearbeiten → Import ohne Umbenennen; alte Spaltennamen,
Spaltenköpfe aller Sprachen, Personen über Name/E-Mail mit eindeutiger Treffer-Regel, Datums- und
Zeitformate, Fehlerfälle."""
from __future__ import annotations

import csv
import io
from datetime import date, time

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app.api.routes import documents as document_routes
from app.api.routes import events as event_routes
from app.models import DocumentTemplate, Event, Tenant
from app.services import event_table_format as table_format
from app.services.event_service import EventService
from tests.factories import make_current_user, make_event, make_participant, make_tenant


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    monkeypatch.setattr(db, "rollback", lambda: None)


def _person(db, tenant_id: int, display: str, first: str | None = None, last: str | None = None, email: str | None = None):
    person = make_participant(db, tenant_id, display)
    person.first_name, person.last_name, person.email = first, last, email
    db.flush()
    return person


def _full_event(db, tenant_id: int, people: dict[str, list[int]]) -> Event:
    event = make_event(db, tenant_id, title="Sommerlager", event_date=date(2099, 7, 10), event_end_date=date(2099, 7, 24), event_category_id=4)
    values = dict(
        tag="Lager", description="- Zelte\n- Essen", program="=Ablauf\nTag 1", location="Bergwiese", participant_count=42,
        is_cancelled=True, start_time=time(9, 30), end_time=time(17, 0), spezial_text1="Text eins", spezial_text2="Text zwei",
        spezial_text3="Text drei", spezial_time1=time(7, 15), spezial_time2=time(22, 0), spezial_count1=30, spezial_count2=0,
        spezial_count3=5, **people,
    )
    for key, value in values.items():
        setattr(event, key, value)
    db.flush()
    return event


_COMPARED = (
    "title", "event_date", "event_end_date", "start_time", "end_time", "tag", "location", "description", "program", "participant_count",
    "is_cancelled", "spezial_text1", "spezial_text2", "spezial_text3", "spezial_time1", "spezial_time2", "spezial_count1", "spezial_count2",
    "spezial_count3", *table_format.PEOPLE_FIELDS,
)


def _export(db, user, fmt: str) -> bytes:
    template = db.scalar(select(DocumentTemplate).where(DocumentTemplate.document_type == "events", DocumentTemplate.system_key == "events_table"))
    body = document_routes.FormatExportRequest(
        document_type="events", format=fmt, encrypt=False, params={"export_filter": {"range": "all"}},
        template_id=template.public_id if template is not None else None,
    )
    return document_routes.export_document_format(body, db=db, user=user).body


def test_export_then_import_keeps_every_field(db):
    tenant = make_tenant(db, "Rundlauf")
    anna = _person(db, tenant.id, "Anna Muster", "Anna", "Muster", "anna@example.org")
    ben = _person(db, tenant.id, "Ben Beispiel")
    cleo = _person(db, tenant.id, "Cleo Test")
    people = {
        "organizer_ids": [anna.id], "leadership_ids": [anna.id, ben.id], "participant_ids": [cleo.id],
        "spezial1_ids": [ben.id], "spezial2_ids": [], "spezial3_ids": [cleo.id],
    }
    original = _full_event(db, tenant.id, people)
    user = make_current_user(tenant.id, role="admin")

    exported = _export(db, user, "csv").decode("utf-8-sig")
    header = next(csv.reader(io.StringIO(exported), delimiter=";"))
    assert header[:6] == ["Titel", "Startdatum", "Enddatum", "Beginn", "Ende", "Tag"]
    assert "Teilnehmer (Namen)" in header and "Spezial Zahl 3" in header
    # Formelschutz des Exports bleibt (Markdown-Liste, «=»), der Import nimmt ihn wieder weg
    assert "'- Zelte" in exported and "'=Ablauf" in exported

    preview = EventService().preview_csv(db, exported, tenant_id=tenant.id, people_allowed=True)
    assert preview["error_count"] == 0 and preview["rows"][0]["warnings"] == []
    assert set(preview["resolved_map"]) == set(table_format.FIELDS)

    imported = EventService().import_csv(db, exported, tenant_id=tenant.id, people_allowed=True)
    assert len(imported) == 1
    for field in _COMPARED:
        assert getattr(imported[0], field) == getattr(original, field), field


def test_excel_export_round_trip(db):
    tenant = make_tenant(db, "Rundlauf Excel")
    original = _full_event(db, tenant.id, {})
    content = _export(db, make_current_user(tenant.id, role="admin"), "xlsx")
    sheet = load_workbook(io.BytesIO(content)).active
    rows = [[str(value) if value is not None else "" for value in row] for row in sheet.iter_rows(values_only=True)]
    from app.services.tabular_import import TabularData

    imported = EventService().import_table(db, TabularData("xlsx", rows[0], rows[1:]), tenant_id=tenant.id)
    for field in _COMPARED:
        assert getattr(imported[0], field) == getattr(original, field) or (getattr(original, field) is None and not getattr(imported[0], field)), field


def test_old_column_names_and_old_table_export_are_still_read(db):
    tenant = make_tenant(db, "Altformat")
    old_import = "Startdatum;Enddatum;Tag;Titel;Beschreibung;Teilnehmerzahl\n2026-04-29;;Sitzung;Leiterrunde;Planung;8\n"
    old_export = "Datum;Tags;Titel;Teilnehmende;Ort;Abgesagt\n12.07.2026 – 18.07.2026;Lager;Sommerlager;42;Wiese;Abgesagt\n"
    first = EventService().import_csv(db, old_import, tenant_id=tenant.id)[0]
    assert (first.title, first.participant_count, first.description) == ("Leiterrunde", 8, "Planung")
    second = EventService().import_csv(db, old_export, tenant_id=tenant.id)[0]
    assert (second.event_date, second.event_end_date, second.location, second.is_cancelled, second.participant_count) == (
        date(2026, 7, 12), date(2026, 7, 18), "Wiese", True, 42,
    )


@pytest.mark.parametrize(
    "header",
    [
        "Title;Start date;Start time;Location;Participant count",
        "Titre;Date de début;Heure de début;Lieu;Nombre de participants",
        "Titolo;Data di inizio;Ora di inizio;Luogo;Numero partecipanti",
    ],
)
def test_headers_of_every_language(db, header):
    tenant = make_tenant(db, "Sprachen")
    event = EventService().import_csv(db, f"{header}\nHock;2026-05-05;19.30;Saal;7\n", tenant_id=tenant.id)[0]
    assert (event.title, event.start_time, event.location, event.participant_count) == ("Hock", time(19, 30), "Saal", 7)


def test_people_by_name_or_email_only_unique_matches(db):
    tenant = make_tenant(db, "Personen")
    anna = _person(db, tenant.id, "Anna Muster", "Anna", "Muster", "anna@example.org")
    _person(db, tenant.id, "Max Gleich")
    _person(db, tenant.id, "Max Gleich")
    other_tenant = make_tenant(db, "Fremd")
    _person(db, other_tenant.id, "Fremde Person")
    text = "Titel;Startdatum;Organisatoren;Leitungsteam\nHock;01.05.2026;ANNA@example.org;\"Muster Anna; Max Gleich; Fremde Person\"\n"
    preview = EventService().preview_csv(db, text, tenant_id=tenant.id, people_allowed=True, contacts_allowed=True)
    row = preview["rows"][0]
    assert row["error"] is None
    assert row["people"] == {"organizer_ids": ["Anna Muster"], "leadership_ids": ["Anna Muster"]}
    assert [(w["code"], w["params"]["value"]) for w in row["warnings"]] == [("personAmbiguous", "Max Gleich"), ("personNotFound", "Fremde Person")]
    event = EventService().import_csv(db, text, tenant_id=tenant.id, people_allowed=True, contacts_allowed=True)[0]
    assert event.organizer_ids == [anna.id] and event.leadership_ids == [anna.id]
    # Ohne Kontaktrecht keine Suche über E-Mail (kein Orakel, wem eine Adresse gehört)
    row = EventService().preview_csv(db, text, tenant_id=tenant.id, people_allowed=True)["rows"][0]
    assert "organizer_ids" not in row["people"] and row["warnings"][0]["code"] == "personNotFound"


def test_oversized_cells_are_bounded(db):
    """Security-Review 1.15: lange Datumszellen sofort ablehnen (Regex), Hinweise je Zeile begrenzen."""
    text = "Titel;Startdatum;Organisatoren\nB;01.05.2026;\"" + ";".join(["x"] * 500) + "\"\nA;1" + " " * 20000 + "1;\n"
    rows = EventService().preview_csv(db, text, tenant_id=make_tenant(db, "Grenzen").id, people_allowed=True)["rows"]
    assert len(rows[0]["warnings"]) == table_format.MAX_WARNINGS_PER_ROW
    assert rows[1]["error_code"] == "startDateFormat"


def test_people_need_participants_read(db):
    tenant = make_tenant(db, "Ohne Personenrecht")
    _person(db, tenant.id, "Anna Muster")
    text = "Titel;Startdatum;Organisatoren\nHock;01.05.2026;Anna Muster\n"
    row = EventService().preview_csv(db, text, tenant_id=tenant.id, people_allowed=False)["rows"][0]
    assert row["people"] == {} and row["warnings"][0]["code"] == "peopleNoPermission"
    assert EventService().import_csv(db, text, tenant_id=tenant.id, people_allowed=False)[0].organizer_ids == []


@pytest.mark.parametrize(
    ("raw", "expected", "expected_time"),
    [
        ("2026-07-12", date(2026, 7, 12), None),
        ("12.07.2026", date(2026, 7, 12), None),
        ("1.7.26", date(2026, 7, 1), None),
        ("12/07/2026", date(2026, 7, 12), None),
        ("46215", date(2026, 7, 12), None),
        ("46215.75", date(2026, 7, 12), time(18, 0)),
        ("2026-07-12 18:30", date(2026, 7, 12), time(18, 30)),
    ],
)
def test_date_formats(raw, expected, expected_time):
    parsed, parsed_time, _end = table_format.parse_date_value(raw)
    assert (parsed, parsed_time) == (expected, expected_time)


@pytest.mark.parametrize(("raw", "expected"), [("18:30", time(18, 30)), ("18.30", time(18, 30)), ("1830", time(18, 30)), ("930", time(9, 30)), ("18", time(18, 0)), ("18 Uhr", time(18, 0)), ("18:30:00", time(18, 30)), ("0.75", time(18, 0))])
def test_time_formats(raw, expected):
    assert table_format.parse_time_value(raw) == expected


def test_row_errors_are_translatable(db):
    text = (
        "Titel;Startdatum;Beginn;Spezial Zahl 1;Abgesagt;Ende\n"
        "A;01.05.2026;25:99;;;\n"
        "B;01.05.2026;;viele;;\n"
        "C;01.05.2026;;;vielleicht;\n"
        "D;01.05.2026;20:00;;;19:00\n"
        "E;2026;;;;\n"
    )
    rows = EventService().preview_csv(db, text)["rows"]
    assert [row["error_code"] for row in rows] == ["timeFormat", "numberInvalid", "cancelledInvalid", "endTimeBeforeStart", "startDateFormat"]
    assert rows[0]["error_params"]["column"] == "Beginn"


def test_tenant_aliases_and_hidden_special_fields(db):
    tenant = make_tenant(db, "Eigene Namen")
    tenant.event_field_config_json = {"spezial_count1": {"label": "Anzahl Kinder", "hidden": False}, "spezial_text2": {"label": "", "hidden": True}}
    db.flush()
    text = "Titel;Startdatum;Anzahl Kinder;Spezial Text 2\nLager;01.07.2026;12;versteckt\n"
    preview = EventService().preview_csv(db, text, tenant_id=tenant.id)
    assert preview["resolved_map"].get("spezial_count1") == "Anzahl Kinder"
    assert "spezial_text2" not in preview["resolved_map"]

    user = make_current_user(tenant.id, role="admin")
    response = event_routes.download_event_import_template(format="csv", db=db, user=user)
    header = response.body.decode("utf-8-sig").splitlines()[0].split(";")
    assert "Anzahl Kinder" in header and "Spezial Text 2" not in header


def test_template_imports_without_changes(db):
    tenant = make_tenant(db, "Vorlage")
    user = make_current_user(tenant.id, role="admin")
    for fmt in ("csv", "xlsx"):
        response = event_routes.download_event_import_template(format=fmt, db=db, user=user)
        if fmt == "csv":
            preview = EventService().preview_csv(db, response.body.decode("utf-8-sig"), tenant_id=tenant.id, people_allowed=True)
        else:
            sheet = load_workbook(io.BytesIO(response.body)).active
            rows = [[str(value) if value is not None else "" for value in row] for row in sheet.iter_rows(values_only=True)]
            from app.services.tabular_import import TabularData

            preview = EventService().preview_table(db, TabularData("xlsx", rows[0], rows[1:]), tenant_id=tenant.id)
        assert preview["valid_count"] == 2 and preview["error_count"] == 0, fmt
        assert len(preview["resolved_map"]) == len(table_format.FIELDS)
    assert db.get(Tenant, tenant.id) is not None


def test_import_format_example_uses_own_data_and_the_shared_definition(db):
    tenant = make_tenant(db, "Beispiel")
    for title in ("A", "B"):
        event = make_event(db, tenant.id, title=title, event_date=date(2026, 3, 1))
        event.tag, event.location = "Höck", "Pfadiheim"
    _person(db, tenant.id, "Zora Beispiel")
    db.flush()
    with_people = make_current_user(tenant.id, role="admin")
    result = event_routes.get_event_import_format(db=db, user=with_people)
    assert [column.field for column in result.columns] == list(table_format.FIELDS)
    assert [column.field for column in result.columns if column.required] == ["title", "event_date"]
    headers = [column.header for column in result.columns]
    first = dict(zip(headers, result.rows[0]))
    assert first["Tag"] == "Höck" and first["Standort"] == "Pfadiheim" and first["Organisatoren"] == "Zora Beispiel"
    # Ohne participants.read nur ein neutraler Platzhalter, nie ein Name aus der Organisation
    without_people = make_current_user(tenant.id, permissions=frozenset({"meetings.read", "meetings.edit"}))
    first = dict(zip(headers, event_routes.get_event_import_format(db=db, user=without_people).rows[0]))
    assert first["Organisatoren"] == "Vorname Nachname"
    # Die Datei enthält keinen Personennamen, aber den Tag der Organisation
    file_text = event_routes.download_event_import_template(format="csv", db=db, user=with_people).body.decode("utf-8-sig")
    assert "Zora Beispiel" not in file_text and "Höck" in file_text
