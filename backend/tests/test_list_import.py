"""Listen-Import aus CSV/Excel (hocX 1.15): Auflösung von Personen und Terminen, Formate,
Schlüsselspalte, Rechte, Mandantentrennung und Rundlauf Export → Import."""
from __future__ import annotations

import asyncio
import io
import json
from datetime import date

import pytest
from fastapi import HTTPException, UploadFile
from openpyxl import Workbook
from sqlalchemy import select, text
from starlette.datastructures import Headers

from app.api.routes import documents as document_routes
from app.api.routes import lists as list_routes
from app.models import ListEntry, Participant
from app.services import import_matching, tabular_import
from tests.factories import make_app_user, make_current_user, make_event, make_list_definition, make_list_entry, make_participant, make_tenant


@pytest.fixture(autouse=True)
def _keep_test_transaction(db, monkeypatch):
    """prepare_import beendet die Transaktion vor dem Lesen; im db-Fixture nur flushen."""
    real = tabular_import.prepare_import

    class _NoCommit:
        def __init__(self, inner):
            self._db = inner

        def commit(self):
            self._db.flush()

    monkeypatch.setattr(tabular_import, "prepare_import", lambda session, user: real(_NoCommit(session), user))
    monkeypatch.setattr(db, "rollback", lambda: None)


def _upload(data: bytes, filename: str = "liste.csv") -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=filename, headers=Headers({"content-type": "text/csv"}))


def _csv(text: str, encoding: str = "utf-8") -> bytes:
    return text.encode(encoding)


def _xlsx(rows: list[list]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _preview(db, user, definition, data: bytes, *, filename="liste.csv", column_map=None, options=None):
    return asyncio.run(list_routes._preview_list_import_impl(
        list_definition_id=definition.public_id, file=_upload(data, filename),
        column_map=json.dumps(column_map) if column_map is not None else "", options=json.dumps(options or {}), db=db, user=user,
    ))


def _import(db, user, definition, data: bytes, *, filename="liste.csv", column_map=None, options=None):
    return asyncio.run(list_routes._import_list_impl(
        list_definition_id=definition.public_id, file=_upload(data, filename),
        column_map=json.dumps(column_map) if column_map is not None else "", options=json.dumps(options or {}), db=db, user=user,
    ))


def _person(db, tenant_id, display, first=None, last=None, email=None, active=True):
    person = make_participant(db, tenant_id, display)
    person.first_name, person.last_name, person.email, person.is_active = first, last, email, active
    db.flush()
    return person


def _writer(db, tenant, email="writer@example.org"):
    account = make_app_user(db, email, tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, role="admin", user_id=account.id)


def _entries(db, definition):
    return list(db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id).order_by(ListEntry.sort_index, ListEntry.id)))


def _people_list(db, tenant_id, name="Ämtli"):
    return make_list_definition(db, tenant_id, name=name, first_title="Aufgabe", second_title="Verantwortlich", second_type="participant",
                                extra_columns=[("Helfende", "participants"), ("Anlass", "event")])


# ── Personen ─────────────────────────────────────────────────────────────────────────────────


def test_people_resolve_by_name_variants_email_and_nickname(db):
    tenant = make_tenant(db, "Personen")
    anna = _person(db, tenant.id, "Anna Müller", "Anna", "Müller", "anna@example.org")
    zorro = _person(db, tenant.id, "Zorro", "Beat", "Keller")
    definition = _people_list(db, tenant.id)
    user = _writer(db, tenant)

    data = _csv("Aufgabe;Verantwortlich;Helfende\nZelte;muller anna;Zorro, ANNA@example.org\nKüche;Müller, Anna;beat keller\n")
    preview = _preview(db, user, definition, data)
    assert preview.resolved_map == {"k1": "Aufgabe", "k2": "Verantwortlich", "k3": "Helfende"}
    assert preview.open_count == 0 and preview.create_count == 2

    result = _import(db, user, definition, data)
    assert result.created == 2 and result.open_count == 0
    first, second = _entries(db, definition)
    assert first.values_json["k2"] == {"participant_id": anna.id}
    assert first.values_json["k3"] == {"participant_ids": [zorro.id, anna.id]}
    assert second.values_json["k2"] == {"participant_id": anna.id}
    assert second.values_json["k3"] == {"participant_ids": [zorro.id]}


def test_ambiguous_person_needs_choice_and_choice_is_tenant_bound(db):
    tenant = make_tenant(db, "Mehrdeutig")
    other_tenant = make_tenant(db, "Fremd")
    max_a = _person(db, tenant.id, "Max Muster", "Max", "Muster")
    max_b = _person(db, tenant.id, "Max Muster", "Max", "Muster")
    foreign = _person(db, other_tenant.id, "Max Muster", "Max", "Muster")
    definition = _people_list(db, tenant.id)
    user = _writer(db, tenant)
    data = _csv("Aufgabe;Verantwortlich\nGrill;Max Muster\nSalat;Max Muster\n")

    preview = _preview(db, user, definition, data)
    token = preview.rows[0].cells[1].tokens[0]
    assert token.status == "ambiguous"
    assert {candidate.id for candidate in token.candidates} == {max_a.public_id, max_b.public_id}
    assert preview.open_count == 2

    # Zeile 0 wählt eine eigene Person, Zeile 1 eine fremde: die fremde fällt weg (bleibt offen)
    result = _import(db, user, definition, data, options={"choices": {"0:k2:0": str(max_b.public_id), "1:k2:0": str(foreign.public_id)}})
    assert result.created == 2 and result.open_count == 1
    grill, salat = _entries(db, definition)
    assert grill.values_json["k2"] == {"participant_id": max_b.id}
    assert "k2" not in salat.values_json


def test_single_active_person_wins_over_departed_namesake(db):
    tenant = make_tenant(db, "Aktiv")
    _person(db, tenant.id, "Lea Graf", "Lea", "Graf", active=False)
    active = _person(db, tenant.id, "Lea Graf", "Lea", "Graf")
    match = import_matching.PersonResolver(db, tenant.id).match("lea graf")
    assert match.status == "ok" and match.id == active.id


def test_email_only_with_contacts_permission(db):
    tenant = make_tenant(db, "Kontakte")
    _person(db, tenant.id, "Ida Frei", "Ida", "Frei", "ida@example.org")
    assert import_matching.PersonResolver(db, tenant.id, by_email=False).match("ida@example.org").status == "notFound"
    assert import_matching.PersonResolver(db, tenant.id, by_email=True).match("IDA@example.org").status == "ok"


def test_create_missing_people_needs_participants_manage(db):
    tenant = make_tenant(db, "Anlegen")
    definition = _people_list(db, tenant.id)
    data = _csv("Aufgabe;Verantwortlich;Helfende\nFeuer;Neue Person;\"Neue Person, nobody@example.org\"\n")

    reader = make_current_user(tenant.id, role="writer", permissions=frozenset({"meetings.edit", "participants.read"}))
    with pytest.raises(HTTPException) as denied:
        _import(db, reader, definition, data, options={"create_missing_people": True})
    assert denied.value.status_code == 403

    admin = _writer(db, tenant)
    preview = _preview(db, admin, definition, data)
    assert preview.can_create_people and preview.open_count == 3
    result = _import(db, admin, definition, data, options={"create_missing_people": True})
    assert result.people_created == 1 and result.open_count == 1  # E-Mail wird nie angelegt
    created = db.scalars(select(Participant).where(Participant.tenant_id == tenant.id, Participant.display_name == "Neue Person")).all()
    assert len(created) == 1 and created[0].login_enabled is False
    assert (created[0].first_name, created[0].last_name) == ("Neue", "Person")
    (entry,) = _entries(db, definition)
    assert entry.values_json["k2"] == {"participant_id": created[0].id}
    assert entry.values_json["k3"] == {"participant_ids": [created[0].id]}


def test_people_columns_need_participants_read(db):
    tenant = make_tenant(db, "Ohne Personenrecht")
    _person(db, tenant.id, "Tom Berg", "Tom", "Berg")
    definition = _people_list(db, tenant.id)
    user = make_current_user(tenant.id, role="writer", permissions=frozenset({"meetings.edit"}))
    preview = _preview(db, user, definition, _csv("Aufgabe;Verantwortlich\nA;Tom Berg\n"))
    assert preview.people_allowed is False
    assert preview.rows[0].cells[1].tokens[0].status == "notAllowed"


# ── Termine, Formate ─────────────────────────────────────────────────────────────────────────


def test_events_resolve_by_date_and_title(db):
    tenant = make_tenant(db, "Termine")
    camp = make_event(db, tenant.id, title="Sommerlager", event_date=date(2099, 7, 10), event_end_date=date(2099, 7, 24))
    meeting_a = make_event(db, tenant.id, title="Höck", event_date=date(2099, 3, 5))
    make_event(db, tenant.id, title="Höck", event_date=date(2099, 4, 2))
    resolver = import_matching.EventResolver(db, tenant.id)
    assert resolver.match("10.07.2099 – 24.07.2099 – Sommerlager").id == camp.id
    assert resolver.match("2099-07-10 - sommerlager").id == camp.id
    assert resolver.match("10.07.2099").id == camp.id
    assert resolver.match("05.03.2099 – Hock").id == meeting_a.id
    assert resolver.match("Höck").status == "ambiguous"
    assert resolver.match("05.03.2099 – Anderer Titel").status == "ambiguous"
    assert resolver.match("01.01.2099").status == "notFound"


def test_xlsx_dates_text_and_windows_csv(db):
    tenant = make_tenant(db, "Formate")
    camp = make_event(db, tenant.id, title="Lager", event_date=date(2099, 7, 10))
    definition = make_list_definition(db, tenant.id, first_title="Notiz", second_title="Anlass", second_type="event")
    user = _writer(db, tenant)
    result = _import(db, user, definition, _xlsx([["Notiz", "Anlass"], [date(2099, 1, 2), date(2099, 7, 10)], ["'=1+1", None]]),
                     filename="liste.xlsx")
    assert result.created == 2
    first, second = _entries(db, definition)
    assert first.values_json == {"k1": {"text_value": "02.01.2099"}, "k2": {"event_id": camp.id}}
    assert second.values_json == {"k1": {"text_value": "=1+1"}}

    # «CSV (Trennzeichen-getrennt)» aus Excel unter Windows: Windows-1252, Komma als Trennzeichen
    other = make_list_definition(db, tenant.id, name="Win", first_title="Bemerkung", second_title=None)
    _import(db, user, other, _csv("Bemerkung\nGrösse ändern\n", "cp1252"))
    assert _entries(db, other)[0].values_json == {"k1": {"text_value": "Grösse ändern"}}


def test_parse_day_formats():
    assert import_matching.parse_day("5.3.99") == date(1999, 3, 5)
    assert import_matching.parse_day("2026-07-12 18:30") == date(2026, 7, 12)
    assert import_matching.parse_day("46215") == date(2026, 7, 12)
    with pytest.raises(ValueError):
        import_matching.parse_day("2026")


def test_synonyms_map_single_typed_column_and_explicit_map_wins(db):
    tenant = make_tenant(db, "Synonyme")
    definition = make_list_definition(db, tenant.id, first_title="Aufgabe", second_title="Zuständig", second_type="participant")
    user = _writer(db, tenant)
    preview = _preview(db, user, definition, _csv("Task;Personne\nA;X\n"))
    assert preview.resolved_map == {"k2": "Personne"}
    preview = _preview(db, user, definition, _csv("Task;Personne\nA;X\n"), column_map={"k1": "Task", "k2": ""})
    assert preview.resolved_map == {"k1": "Task"}


# ── Aktualisieren über Schlüsselspalte ──────────────────────────────────────────────────────


def test_update_by_key_column_keeps_values_of_empty_cells(db):
    tenant = make_tenant(db, "Schlüssel")
    anna = _person(db, tenant.id, "Anna Graf", "Anna", "Graf")
    definition = _people_list(db, tenant.id)
    existing = make_list_entry(db, definition.id, sort_index=10, values={"k1": {"text_value": "Zelte"}, "k3": {"participant_ids": [anna.id]}})
    user = _writer(db, tenant)
    data = _csv("Aufgabe;Verantwortlich;Helfende\nzelte;Anna Graf;\nKochen;;Anna Graf\n")

    preview = _preview(db, user, definition, data, options={"key_column": "k1"})
    assert [row.action for row in preview.rows] == ["update", "create"]
    result = _import(db, user, definition, data, options={"key_column": "k1"})
    assert (result.created, result.updated) == (1, 1)
    db.refresh(existing)
    assert existing.values_json == {"k1": {"text_value": "zelte"}, "k2": {"participant_id": anna.id}, "k3": {"participant_ids": [anna.id]}}
    assert len(_entries(db, definition)) == 2


def test_key_column_must_be_mapped_and_single_valued(db):
    tenant = make_tenant(db, "Schlüssel ungültig")
    definition = _people_list(db, tenant.id)
    user = _writer(db, tenant)
    with pytest.raises(HTTPException) as invalid:
        _preview(db, user, definition, _csv("Aufgabe\nA\n"), options={"key_column": "k3"})
    assert invalid.value.detail["code"] == "list_import_key_invalid"
    with pytest.raises(HTTPException) as unmapped:
        _preview(db, user, definition, _csv("Aufgabe\nA\n"), options={"key_column": "k2"})
    assert unmapped.value.detail["code"] == "list_import_key_unmapped"


# ── Rechte, Mandant, Audit ─────────────────────────────────────────────────────────────────


def test_foreign_list_is_404_and_needs_meetings_edit(db):
    tenant = make_tenant(db, "Eigen")
    foreign_tenant = make_tenant(db, "Fremd")
    foreign = make_list_definition(db, foreign_tenant.id)
    user = _writer(db, tenant)
    with pytest.raises(HTTPException) as missing:
        _import(db, user, foreign, _csv("Name\nX\n"))
    assert missing.value.status_code == 404
    assert _entries(db, foreign) == []
    reader = make_current_user(tenant.id, role="reader", permissions=frozenset({"participants.read"}))
    own = make_list_definition(db, tenant.id)
    with pytest.raises(HTTPException) as denied:
        _preview(db, reader, own, _csv("Name\nX\n"))
    assert denied.value.status_code == 403


def test_people_of_other_tenant_are_never_matched(db):
    tenant = make_tenant(db, "Hier")
    other = make_tenant(db, "Dort")
    _person(db, other.id, "Geheim Person", "Geheim", "Person")
    make_event(db, other.id, title="Fremdtermin", event_date=date(2099, 1, 1))
    assert import_matching.PersonResolver(db, tenant.id).match("Geheim Person").status == "notFound"
    assert import_matching.EventResolver(db, tenant.id).match("01.01.2099 – Fremdtermin").status == "notFound"


def test_import_is_audited_without_content(db):
    tenant = make_tenant(db, "Audit")
    definition = make_list_definition(db, tenant.id, second_title=None)
    user = _writer(db, tenant)
    _import(db, user, definition, _csv("Name\nGeheimer Inhalt\n\nZweiter\n"))
    details = db.scalar(
        text("SELECT details_json FROM audit_log WHERE tenant_id = :tenant AND action = 'list.imported'"), {"tenant": tenant.id}
    )
    assert details is not None and details["created"] == 2
    assert "Geheimer" not in json.dumps(details)


def test_template_and_format_come_from_list_definition(db):
    tenant = make_tenant(db, "Vorlage")
    anna = _person(db, tenant.id, "Anna Muster", "Anna", "Muster")
    definition = _people_list(db, tenant.id)
    make_list_entry(db, definition.id, values={"k1": {"text_value": "Zelte"}, "k2": {"participant_id": anna.id}})
    user = _writer(db, tenant)
    info = list_routes.get_list_import_format(definition.public_id, db=db, user=user)
    assert [(c.header, c.format) for c in info.columns] == [
        ("Aufgabe", "text"), ("Verantwortlich", "participant"), ("Helfende", "participants"), ("Anlass", "event"),
    ]
    assert info.rows[0] == ["Zelte", "Anna Muster", "Vorname Nachname; Vorname Nachname", "TT.MM.JJJJ – Titel"]
    assert info.rows[1][:2] == ["Text", "Vorname Nachname"]
    # Ohne Personenrecht keine Namen als Beispiel
    no_people = make_current_user(tenant.id, role="writer", permissions=frozenset({"meetings.edit"}))
    assert list_routes.get_list_import_format(definition.public_id, db=db, user=no_people).rows[0][1] == "Vorname Nachname"

    # Beispieldatei: nur Platzhalter, nie Einträge oder Namen (unverschlüsselt)
    response = list_routes.download_list_import_template(definition.public_id, format="csv", db=db, user=user)
    body = response.body.decode("utf-8-sig")
    assert body.splitlines()[0] == "Aufgabe;Verantwortlich;Helfende;Anlass"
    assert "Zelte" not in body and "Anna" not in body
    assert response.headers["content-disposition"].endswith('.csv"')


# ── Rundlauf ─────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_export_then_import_round_trip(db, fmt):
    tenant = make_tenant(db, f"Rundlauf {fmt}")
    anna = _person(db, tenant.id, "Anna Muster", "Anna", "Muster")
    ben = _person(db, tenant.id, "Ben Beispiel", "Ben", "Beispiel")
    camp = make_event(db, tenant.id, title="Sommerlager", event_date=date(2099, 7, 10), event_end_date=date(2099, 7, 24))
    source = _people_list(db, tenant.id)
    make_list_entry(db, source.id, sort_index=10, values={
        "k1": {"text_value": "- Zelte aufstellen"}, "k2": {"participant_id": anna.id},
        "k3": {"participant_ids": [anna.id, ben.id]}, "k4": {"event_id": camp.id},
    })
    make_list_entry(db, source.id, sort_index=20, values={"k1": {"text_value": "Kochen"}, "k3": {"participant_ids": [ben.id]}})
    user = _writer(db, tenant)
    body = document_routes.FormatExportRequest(document_type="list", format=fmt, encrypt=False, params={"list_id": str(source.public_id)})
    exported = document_routes.export_document_format(body, db=db, user=user).body

    target = _people_list(db, tenant.id, name="Ziel")
    preview = _preview(db, user, target, exported, filename=f"liste.{fmt}")
    assert preview.resolved_map == {"k1": "Aufgabe", "k2": "Verantwortlich", "k3": "Helfende", "k4": "Anlass"}
    assert preview.open_count == 0
    _import(db, user, target, exported, filename=f"liste.{fmt}")
    assert [entry.values_json for entry in _entries(db, target)] == [entry.values_json for entry in _entries(db, source)]


def test_preview_limits_person_values_per_file_and_dedupes_spellings(db, monkeypatch):
    tenant = make_tenant(db, "Grenze")
    definition = _people_list(db, tenant.id)
    user = _writer(db, tenant)
    assert import_matching.split_tokens("anna; Anna ;ANNA; Ben") == ["anna", "Ben"]
    assert import_matching.split_tokens("Ben, Anna, ben") == ["Ben", "Anna"]
    monkeypatch.setattr(import_matching, "MAX_TOKENS_PER_FILE", 2)
    with pytest.raises(HTTPException) as limited:
        _preview(db, user, definition, _csv("Aufgabe;Helfende\nA;\"X, Y, Z\"\n"))
    assert limited.value.detail["code"] == "list_import_too_many_values"


# ── Fremdverwaltete Einträge (hitobito, P6) ─────────────────────────────────────────────────


def test_update_by_key_column_skips_hitobito_managed_entry(db):
    """Ein aus hitobito übernommener Eintrag ist in hocX gesperrt (Route, Import, Umwandlung, Verlauf):
    der Import über die Schlüsselspalte darf ihn nicht überschreiben, sondern hängt die Zeile neu an."""
    tenant = make_tenant(db, "Verwaltet")
    definition = _people_list(db, tenant.id)
    managed = make_list_entry(db, definition.id, sort_index=10, values={"k1": {"text_value": "Präsident"}})
    managed.source = "hitobito"
    db.flush()
    user = _writer(db, tenant)
    data = _csv("Aufgabe;Verantwortlich;Helfende\npräsident;;\n")

    result = _import(db, user, definition, data, options={"key_column": "k1"})

    db.refresh(managed)
    assert managed.values_json == {"k1": {"text_value": "Präsident"}}
    assert (result.created, result.updated) == (1, 0)


def test_import_format_example_hides_title_of_confidential_event(db):
    """K6: Beispielzeile des Import-Formats nennt keinen Titel eines Termins über der Clearance
    (Schreibende ohne MFA-Nachweis der Sitzung bzw. ohne Stufe «vertraulich»)."""
    tenant = make_tenant(db, "Beispiel Stufe")
    internal = make_event(db, tenant.id, "Sommerlager", event_date=date(2099, 7, 1))
    secret = make_event(db, tenant.id, "Personalgespräch Leitung", event_date=date(2099, 8, 1))
    secret.classification = 2
    db.flush()
    definition = make_list_definition(db, tenant.id, first_title="Notiz", second_title="Anlass", second_type="event")
    make_list_entry(db, definition.id, sort_index=10, values={"k1": {"text_value": "A"}, "k2": {"event_id": secret.id}})
    make_list_entry(db, definition.id, sort_index=20, values={"k1": {"text_value": "B"}, "k2": {"event_id": internal.id}})
    writer = _writer(db, tenant)
    info = list_routes.get_list_import_format(definition.public_id, db=db, user=writer)
    flat = json.dumps(info.rows, ensure_ascii=False)
    assert "Personalgespräch" not in flat
    assert "Sommerlager" in flat
