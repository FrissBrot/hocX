"""Neue Liste aus Datei (hocX 1.16): Typ-Vorschlag, Anlegen und Füllen in einer Transaktion,
Grenzen, Rechte, Mandantentrennung und Audit."""
from __future__ import annotations

import asyncio
import io
import json
from datetime import date

import pytest
from fastapi import HTTPException, UploadFile
from openpyxl import Workbook
from sqlalchemy import func, select, text
from starlette.datastructures import Headers

from app.api.routes import lists as list_routes
from app.models import ListDefinition, ListEntry, Participant
from app.services import list_import_service, tabular_import
from tests.factories import make_app_user, make_current_user, make_event, make_participant, make_tenant


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    """prepare_import beendet die Transaktion vor dem Lesen; im db-Fixture nur flushen. Rollback
    der Route verwirft einen Sicherungspunkt dieses Tests (wie in Produktion die Transaktion)."""
    real = tabular_import.prepare_import

    class _NoCommit:
        def __init__(self, inner):
            self._db = inner

        def commit(self):
            self._db.flush()

    monkeypatch.setattr(tabular_import, "prepare_import", lambda session, user: real(_NoCommit(session), user))
    monkeypatch.setattr(db, "rollback", lambda: None)


def _upload(data: bytes, filename: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=filename, headers=Headers({"content-type": "application/octet-stream"}))


def _xlsx(rows: list[list]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _preview(db, user, data: bytes, *, filename="liste.csv", spec=None):
    return asyncio.run(list_routes._preview_list_from_file_impl(
        file=_upload(data, filename), spec=json.dumps(spec) if spec is not None else "", db=db, user=user,
    ))


def _create(db, user, data: bytes, spec: dict, *, filename="liste.csv"):
    return asyncio.run(list_routes._create_list_from_file_impl(file=_upload(data, filename), spec=json.dumps(spec), db=db, user=user))


def _person(db, tenant_id, display, first=None, last=None):
    person = make_participant(db, tenant_id, display)
    person.first_name, person.last_name = first, last
    db.flush()
    return person


def _writer(db, tenant, email="writer@example.org"):
    account = make_app_user(db, email, tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, role="admin", user_id=account.id)


def _lists(db, tenant_id):
    return list(db.scalars(select(ListDefinition).where(ListDefinition.tenant_id == tenant_id)))


def _entries(db, definition):
    return list(db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id).order_by(ListEntry.sort_index)))


def _spec(preview, name="Neue Liste", **changes):
    columns = []
    for column in preview.columns:
        data = column.model_dump(exclude={"key"})
        data.update(changes.get(column.source, {}))
        columns.append(data)
    return {"name": name, "columns": columns}


# ── Typ-Vorschlag ────────────────────────────────────────────────────────────────────────────


def test_suggests_person_only_when_every_value_is_unique(db):
    tenant = make_tenant(db, "Vorschlag")
    _person(db, tenant.id, "Anna Müller", "Anna", "Müller")
    _person(db, tenant.id, "Beat Keller", "Beat", "Keller")
    _person(db, tenant.id, "Max Muster", "Max", "Muster")
    _person(db, tenant.id, "Max Muster", "Max", "Muster")
    camp = make_event(db, tenant.id, title="Lager", event_date=date(2099, 7, 10))
    user = _writer(db, tenant)
    data = (
        "Aufgabe;Chef;Team;Unklar;Anlass;Menge;Leer\n"
        "Zelte;Anna Müller;Anna Müller, Beat Keller;Max Muster;10.07.2099 – Lager;3;\n"
        "Küche;beat keller;Beat Keller;Anna Müller;10.07.2099 – Lager;12,5;\n"
    ).encode()
    preview = _preview(db, user, data)
    types = {column.source: (column.value_type, column.include) for column in preview.columns}
    assert types == {
        "Aufgabe": ("text", True), "Chef": ("participant", True), "Team": ("participants", True),
        # ein mehrdeutiger Wert genügt: kein Personenvorschlag
        "Unklar": ("text", True), "Anlass": ("event", True), "Menge": ("number", True), "Leer": ("text", False),
    }
    assert preview.max_columns == 20
    assert preview.preview.create_count == 2 and preview.preview.open_count == 0
    cell = next(c for c in preview.preview.rows[0].cells if c.column_id == next(col.key for col in preview.columns if col.source == "Anlass"))
    assert cell.tokens[0].label and camp.title in cell.tokens[0].label


def test_people_are_never_suggested_without_participants_read_or_from_other_tenant(db):
    tenant = make_tenant(db, "Ohne Personen")
    other = make_tenant(db, "Andere")
    _person(db, tenant.id, "Anna Müller", "Anna", "Müller")
    _person(db, other.id, "Geheim Person", "Geheim", "Person")
    data = "Name\nAnna Müller\n".encode()
    no_people = make_current_user(tenant.id, role="writer", permissions=frozenset({"meetings.edit"}))
    assert _preview(db, no_people, data).columns[0].value_type == "text"
    user = _writer(db, tenant)
    assert _preview(db, user, data).columns[0].value_type == "participant"
    assert _preview(db, user, "Name\nGeheim Person\n".encode()).columns[0].value_type == "text"


def test_changed_types_drive_the_preview_and_write_nothing(db):
    tenant = make_tenant(db, "Vorschau")
    _person(db, tenant.id, "Anna Müller", "Anna", "Müller")
    user = _writer(db, tenant)
    data = "Aufgabe;Wer\nZelte;Anna Müller\nKüche;Unbekannt\n".encode()
    first = _preview(db, user, data)
    assert [c.value_type for c in first.columns] == ["text", "text"]
    spec = _spec(first, Wer={"value_type": "participant"}, Aufgabe={"include": False})
    second = _preview(db, user, data, spec=spec)
    assert [c.include for c in second.columns] == [False, True]
    statuses = [cell.tokens[0].status for row in second.preview.rows for cell in row.cells]
    assert statuses == ["ok", "notFound"] and second.preview.open_count == 1
    assert _lists(db, tenant.id) == []


# ── Anlegen ──────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_create_list_with_columns_roles_and_entries(db, fmt):
    tenant = make_tenant(db, f"Anlegen {fmt}")
    anna = _person(db, tenant.id, "Anna Müller", "Anna", "Müller")
    user = _writer(db, tenant)
    rows = [["Aufgabe", "Wer", "Notiz"], ["Zelte", "Anna Müller", "'=1+1"], ["Küche", "Anna Müller", None], [None, None, None]]
    if fmt == "xlsx":
        data, filename = _xlsx(rows), "ämtli.xlsx"
    else:
        data, filename = "\n".join(";".join(cell or "" for cell in row) for row in rows).encode(), "ämtli.csv"
    preview = _preview(db, user, data, filename=filename)
    spec = _spec(preview, name="  Ämtli  ", Notiz={"title": "Bemerkung"})
    result = _create(db, user, data, spec, filename=filename)
    assert result.created == 2 and result.open_count == 0

    (definition,) = _lists(db, tenant.id)
    assert definition.public_id == result.list_id and definition.name == "Ämtli"
    columns = sorted(definition.columns, key=lambda c: c.sort_index)
    assert [(c.title, c.value_type) for c in columns] == [("Aufgabe", "text"), ("Wer", "participant"), ("Bemerkung", "text")]
    assert definition.label_column_id == columns[0].id and definition.responsible_column_id == columns[1].id
    first, second = _entries(db, definition)
    assert first.values_json[columns[1].key] == {"participant_id": anna.id}
    # Formelzellen wie beim Import: als Text gespeichert, nie ausgewertet
    assert first.values_json[columns[2].key] == {"text_value": "=1+1"}
    assert columns[2].key not in second.values_json


def test_choices_and_created_people_use_preview_keys(db):
    tenant = make_tenant(db, "Auswahl")
    max_a = _person(db, tenant.id, "Max Muster", "Max", "Muster")
    _person(db, tenant.id, "Max Muster", "Max", "Muster")
    user = _writer(db, tenant)
    data = "Wer\nMax Muster\nNeu Person\n".encode()
    preview = _preview(db, user, data, spec={"columns": [{"source": "Wer", "title": "Wer", "value_type": "participant"}]})
    key = preview.columns[0].key
    spec = _spec(preview)
    spec["choices"] = {f"0:{key}:0": str(max_a.public_id)}
    spec["create_missing_people"] = True
    result = _create(db, user, data, spec)
    assert result.created == 2 and result.people_created == 1 and result.open_count == 0
    (definition,) = _lists(db, tenant.id)
    column = definition.columns[0]
    first, second = _entries(db, definition)
    assert first.values_json[column.key] == {"participant_id": max_a.id}
    created = db.get(Participant, second.values_json[column.key]["participant_id"])
    assert created.tenant_id == tenant.id and created.login_enabled is False


def test_failed_import_leaves_no_list(db, monkeypatch):
    """Anlegen und Füllen in einer Transaktion: bis zum Fehler kein Commit, danach Rollback."""
    tenant = make_tenant(db, "Transaktion")
    user = _writer(db, tenant)
    data = "Wer\nErste Neue\nZweite Neue\n".encode()
    spec = {"name": "Halb", "columns": [{"source": "Wer", "title": "Wer", "value_type": "participant"}], "create_missing_people": True}
    monkeypatch.setattr(list_import_service, "MAX_CREATED_PEOPLE", 1)
    count_people = lambda: db.scalar(select(func.count()).select_from(Participant).where(Participant.tenant_id == tenant.id))  # noqa: E731
    people_before = count_people()
    savepoint = db.begin_nested()
    monkeypatch.setattr(db, "rollback", savepoint.rollback)
    commits = []
    monkeypatch.setattr(db, "commit", lambda: commits.append(1))
    with pytest.raises(HTTPException) as failed:
        _create(db, user, data, spec)
    assert failed.value.status_code == 400 and failed.value.detail["code"] == "list_import_too_many_people"
    assert commits == []
    assert _lists(db, tenant.id) == []
    assert count_people() == people_before


# ── Grenzen und Eingaben ─────────────────────────────────────────────────────────────────────


def test_column_and_row_limits(db, monkeypatch):
    tenant = make_tenant(db, "Grenzen")
    user = _writer(db, tenant)
    headers = [f"S{i}" for i in range(25)]
    data = (";".join(headers) + "\n" + ";".join("x" for _ in headers) + "\n").encode()
    preview = _preview(db, user, data)
    # Vorschlag übernimmt höchstens 20 Spalten, der Rest steht zur Auswahl
    assert sum(c.include for c in preview.columns) == 20 and len(preview.columns) == 25
    too_many = _spec(preview, **{header: {"include": True} for header in headers})
    with pytest.raises(HTTPException) as columns_error:
        _create(db, user, data, too_many)
    assert columns_error.value.detail["code"] == "list_import_too_many_columns"
    with pytest.raises(HTTPException) as none_error:
        _create(db, user, data, _spec(preview, **{header: {"include": False} for header in headers}))
    assert none_error.value.detail["code"] == "list_import_no_columns"

    with pytest.raises(HTTPException) as wide:
        _preview(db, user, (";".join(f"S{i}" for i in range(51)) + "\nx\n").encode())
    assert wide.value.detail["code"] == "tabular_too_many_columns"
    monkeypatch.setattr(tabular_import, "limit_csv_rows", lambda rows: _limit(rows, 2))
    with pytest.raises(HTTPException) as rows_error:
        _preview(db, user, b"Name\na\nb\nc\n")
    assert rows_error.value.detail["code"] == "csv_too_many_rows"
    assert _lists(db, tenant.id) == []


def _limit(rows, limit):
    from app.core.csv_limits import limit_csv_rows

    return limit_csv_rows(rows, limit)


def test_spec_must_match_file_and_name_is_required(db):
    tenant = make_tenant(db, "Eingaben")
    user = _writer(db, tenant)
    data = b"Name\nX\n"
    for spec, code in (
        ({"name": "L", "columns": [{"source": "Fremd", "title": "Fremd"}]}, "list_import_spec_invalid"),
        ({"name": "L", "columns": [{"source": "Name", "title": "A"}, {"source": "Name", "title": "B"}]}, "list_import_spec_invalid"),
        ({"name": "   ", "columns": [{"source": "Name", "title": "Name"}]}, "list_import_name_missing"),
        ({"name": "L", "columns": [{"source": "Name", "title": "Name", "value_type": "rating"}]}, "list_import_spec_invalid"),
        ({"name": "L", "unbekannt": 1}, "list_import_spec_invalid"),
    ):
        with pytest.raises(HTTPException) as error:
            _create(db, user, data, spec)
        assert error.value.detail["code"] == code, spec
    with pytest.raises(HTTPException) as old_excel:
        _preview(db, user, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", filename="alt.xls")
    assert old_excel.value.detail["code"] == "tabular_xls_unsupported"
    assert _lists(db, tenant.id) == []


# ── Rechte, Mandant, Audit ───────────────────────────────────────────────────────────────────


def test_needs_meetings_edit_and_people_creation_needs_participants_manage(db):
    tenant = make_tenant(db, "Rechte")
    data = b"Name\nX\n"
    reader = make_current_user(tenant.id, role="reader", permissions=frozenset({"participants.read"}))
    for call in (lambda: _preview(db, reader, data), lambda: _create(db, reader, data, {"name": "L", "columns": [{"source": "Name", "title": "Name"}]})):
        with pytest.raises(HTTPException) as denied:
            call()
        assert denied.value.status_code == 403
    writer = make_current_user(tenant.id, role="writer", permissions=frozenset({"meetings.edit", "participants.read"}))
    spec = {"name": "L", "columns": [{"source": "Name", "title": "Name", "value_type": "participant"}], "create_missing_people": True}
    with pytest.raises(HTTPException) as no_manage:
        _create(db, writer, data, spec)
    assert no_manage.value.status_code == 403
    assert _lists(db, tenant.id) == []


def test_list_belongs_to_callers_tenant_and_choices_of_other_tenant_are_ignored(db):
    tenant = make_tenant(db, "Eigen")
    other = make_tenant(db, "Fremd")
    foreign = _person(db, other.id, "Fremde Person", "Fremde", "Person")
    user = _writer(db, tenant)
    data = b"Wer\nFremde Person\n"
    preview = _preview(db, user, data, spec={"columns": [{"source": "Wer", "title": "Wer", "value_type": "participant"}]})
    assert preview.preview.rows[0].cells[0].tokens[0].status == "notFound"
    spec = _spec(preview, name="Eigene")
    spec["choices"] = {f"0:{preview.columns[0].key}:0": str(foreign.public_id)}
    result = _create(db, user, data, spec)
    assert result.open_count == 1
    (definition,) = _lists(db, tenant.id)
    assert _lists(db, other.id) == []
    assert _entries(db, definition) == []  # einzige Zelle offen: kein Eintrag


def test_create_is_audited_without_content(db):
    tenant = make_tenant(db, "Audit")
    user = _writer(db, tenant)
    _create(db, user, "Geheimer Kopf\nGeheimer Inhalt\n".encode(), {"name": "Audit-Liste", "columns": [{"source": "Geheimer Kopf", "title": "Kopf"}]})
    details = db.scalar(
        text("SELECT details_json FROM audit_log WHERE tenant_id = :tenant AND action = 'list.created_from_file'"), {"tenant": tenant.id}
    )
    batch_id = details.pop("batch_id")
    assert batch_id
    # 1.20: Herkunft (Upload) und Stufe der neuen Liste, nie Inhalte
    assert details == {"format": "csv", "rows": 1, "columns": 1, "created": 1, "people_created": 0, "open": 0, "invalid": 0,
                       "classification": 1, "source": "file"}
    assert "Geheim" not in json.dumps(details)
