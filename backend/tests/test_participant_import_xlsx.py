"""Personen-Import aus CSV/XLSX mit Spaltenzuordnung (hocX 1.11, Einrichtung E2).

Prüft Zuordnung (Synonyme in allen Sprachen, explizite column_map), Dubletten, Zeilenlimit,
Abwehr von ZIP-Bomben und hängenden Dateien (Kindprozess mit Timeout), falsche Magic-Bytes,
Rechte und Mandantentrennung sowie den XLSX-Termin-Import."""
from __future__ import annotations

import asyncio
import io
import json
import zipfile
from datetime import date

import pytest
from fastapi import HTTPException, UploadFile
from openpyxl import Workbook
from sqlalchemy import select
from starlette.datastructures import Headers

from app.api.routes import events as event_routes
from app.api.routes import participants as routes
from app.core.csv_limits import MAX_CSV_IMPORT_ROWS
from app.models import Participant
from app.models.entities import Event
from app.services import tabular_import
from app.services.participant_service import IMPORT_COLUMNS
from tests.factories import make_app_user, make_current_user, make_tenant

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


_REAL_PREPARE_IMPORT = tabular_import.prepare_import


@pytest.fixture(autouse=True)
def _keep_test_savepoint(monkeypatch):
    """prepare_import beendet die Transaktion vor dem Lesen (Pool-Verbindung frei). Im db-Fixture
    (äusserer Rollback + neu gestarteter Savepoint) verträgt sich dieser frühe Commit nicht mit den
    Savepoints je Zeile; geprüft wird er separat in test_prepare_import_releases_connection."""
    real = tabular_import.prepare_import

    class _NoCommit:
        def __init__(self, db):
            self._db = db

        def commit(self):
            self._db.flush()

    monkeypatch.setattr(tabular_import, "prepare_import", lambda db, user: real(_NoCommit(db), user))


def test_prepare_import_releases_connection():
    calls = []

    class _Db:
        def commit(self):
            calls.append("commit")

    _REAL_PREPARE_IMPORT(_Db(), make_current_user(1, role="admin"))
    assert calls == ["commit"]


def _xlsx(rows: list[list]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _upload(data: bytes, filename: str = "mitglieder.xlsx", content_type: str = XLSX_TYPE) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=filename, headers=Headers({"content-type": content_type}))


def _admin(db, tenant, email="admin@example.com"):
    person = make_app_user(db, email, tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, role="admin", user_id=person.id)


def _preview(db, user, data: bytes, column_map: dict | None = None, filename="mitglieder.xlsx"):
    return asyncio.run(
        routes._preview_participant_import_impl(
            file=_upload(data, filename), column_map=json.dumps(column_map) if column_map is not None else "", db=db, user=user
        )
    )


def _import(db, user, data: bytes, column_map: dict | None = None, filename="mitglieder.xlsx"):
    return asyncio.run(
        routes._import_participants_impl(
            file=_upload(data, filename), column_map=json.dumps(column_map) if column_map is not None else "", db=db, user=user
        )
    )


def _names(db, tenant_id: int) -> set[str]:
    return set(db.scalars(select(Participant.display_name).where(Participant.tenant_id == tenant_id)).all())


# ── Zuordnung ─────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "headers",
    [
        ["Vorname", "Nachname", "Pfadiname", "E-Mail", "Eintritt"],
        ["Prénom", "Nom", "Nom de totem", "Courriel", "Membre depuis"],
        ["Nome", "Cognome", "Nome scout", "Indirizzo e-mail", "Membro dal"],
        ["First name", "Last name", "Nickname", "Email address", "Member since"],
    ],
)
def test_mapping_suggestion_recognises_synonyms_in_all_locales(headers):
    columns = tabular_import.resolve_columns(headers, IMPORT_COLUMNS, None)
    assert {field: values[0] for field, values in columns.items()} == {
        "first_name": headers[0],
        "last_name": headers[1],
        "nickname": headers[2],
        "email": headers[3],
        "joined_at": headers[4],
    }


def test_xlsx_preview_and_import_with_explicit_mapping(db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    data = _xlsx(
        [
            [],  # Leerzeile vor der Kopfzeile
            ["Spalte 1", "Spalte 2", "Kontakt", "Seit"],
            ["Anna", "Muster", "anna@example.org", date(2019, 8, 17)],
            [None, None, None, None],
            ["Beat", "Beispiel", None, "01.02.2021"],
            ["Cora", "Kaputt", None, "kein Datum"],
        ]
    )
    mapping = {"first_name": "Spalte 1", "last_name": "Spalte 2", "email": "Kontakt", "joined_at": "Seit", "nickname": ""}

    auto = _preview(db, user, data)
    assert auto.format == "xlsx"
    assert auto.detected_columns == ["Spalte 1", "Spalte 2", "Kontakt", "Seit"]
    # Beispielwerte (erster nicht-leerer Wert je Spalte) für den Zuordnungsschritt (P4-Nachschliff).
    assert auto.samples["Spalte 1"] == "Anna"
    assert auto.samples["Kontakt"] == "anna@example.org"
    # Ohne Synonym-Treffer bleibt die Zuordnung leer und keine Zeile hat einen Namen.
    assert auto.resolved_map == {}
    assert auto.new_count == 0 and auto.skipped_count == 3

    preview = _preview(db, user, data, mapping)
    assert preview.resolved_map == {"first_name": "Spalte 1", "last_name": "Spalte 2", "email": "Kontakt", "joined_at": "Seit"}
    assert [(row.row_number, row.status, row.display_name) for row in preview.rows] == [
        (3, "new", "Anna Muster"),
        (5, "new", "Beat Beispiel"),
        (6, "error", "Cora Kaputt"),
    ]
    assert preview.rows[2].error_code == "joinedAtInvalid"
    assert preview.rows[0].joined_at == date(2019, 8, 17)
    # Vorschau schreibt nichts
    assert "Anna Muster" not in _names(db, tenant.id)

    result = _import(db, user, data, mapping)
    assert [p.display_name for p in result.imported] == ["Anna Muster", "Beat Beispiel"]
    assert result.errors == ["6"]
    anna = db.scalar(select(Participant).where(Participant.tenant_id == tenant.id, Participant.display_name == "Anna Muster"))
    assert anna.email == "anna@example.org"
    assert anna.joined_at == date(2019, 8, 17)
    assert anna.login_enabled is False
    beat = db.scalar(select(Participant).where(Participant.tenant_id == tenant.id, Participant.display_name == "Beat Beispiel"))
    assert beat.joined_at == date(2021, 2, 1)


def test_duplicates_in_tenant_and_within_file_are_skipped(db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    db.add(Participant(tenant_id=tenant.id, display_name="Fuchs", email="alt@example.org", login_enabled=False))
    db.flush()
    data = _xlsx(
        [
            ["Vorname", "Nachname", "Pfadiname", "Haupt-E-Mail"],
            ["Anna", "Muster", "Fuchs", None],  # Name existiert
            ["Neu", "Person", None, "ALT@example.org"],  # E-Mail existiert
            ["Doppelt", "Inder Datei", None, "d@example.org"],
            ["Doppelt", "Inder Datei", None, None],  # gleiche Person zweimal in der Datei
        ]
    )
    preview = _preview(db, user, data)
    assert [row.status for row in preview.rows] == ["duplicate", "duplicate", "new", "duplicate"]
    assert preview.duplicate_count == 3

    result = _import(db, user, data)
    assert [p.display_name for p in result.imported] == ["Doppelt Inder Datei"]
    assert sorted(result.duplicates) == ["Doppelt Inder Datei", "Fuchs", "Neu Person"]
    # Erneuter Import legt nichts doppelt an: alle Zeilen sind jetzt Dubletten
    again = _import(db, user, data)
    assert again.imported == [] and len(again.duplicates) == 4 and again.errors == []


def test_csv_still_works_via_new_route_and_alias(db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    csv_data = "Prénom;Nom;Courriel\nAnna;Muster;anna@example.org\n".encode()
    result = _import(db, user, csv_data, filename="liste.csv")
    assert [p.display_name for p in result.imported] == ["Anna Muster"]


def test_import_csv_alias_accepts_xlsx(db):
    # Eigener Test: im db-Fixture verträgt ein zweiter Import nach dem Commit des ersten keine
    # weiteren Savepoints (Fixture-Eigenheit, siehe _keep_test_savepoint).
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    alias = asyncio.run(
        routes._import_participants_csv_impl(
            file=_upload(_xlsx([["Vorname", "Nachname"], ["Beat", "Muster"]])), db=db, user=user
        )
    )
    assert [p.display_name for p in alias.imported] == ["Beat Muster"]


# ── Grenzen und kaputte Dateien ──────────────────────────────────────────────────────────


def test_row_limit_is_enforced_for_xlsx(db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    db.commit()
    tenant_id = tenant.id  # die Route rollt bei Fehler zurück (RLS-Testmodus: Objekte danach abgelöst)
    rows = [["Vorname", "Nachname"]] + [[f"P{i}", "X"] for i in range(MAX_CSV_IMPORT_ROWS + 1)]
    with pytest.raises(HTTPException) as caught:
        _import(db, user, _xlsx(rows))
    assert caught.value.status_code == 400
    assert caught.value.detail["code"] == "csv_too_many_rows"
    assert db.query(Participant).filter(Participant.tenant_id == tenant_id, Participant.last_name == "X").count() == 0


def test_wrong_magic_bytes_are_rejected(db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    with pytest.raises(HTTPException) as caught:
        _preview(db, user, b"Vorname;Nachname\nAnna;Muster\n", filename="liste.xlsx")
    assert caught.value.status_code == 400
    assert caught.value.detail["code"] == "tabular_unsupported_format"

    with pytest.raises(HTTPException) as caught:
        _preview(db, user, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512, filename="liste.xls")
    assert caught.value.detail["code"] == "tabular_xls_unsupported"

    # ZIP, aber keine Excel-Datei (z. B. umbenanntes Archiv)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("hallo.txt", "kein Excel")
    with pytest.raises(HTTPException) as caught:
        _preview(db, user, archive.getvalue(), filename="liste.xlsx")
    assert caught.value.detail["code"] == "tabular_invalid_xlsx"


def test_zip_bomb_is_rejected_before_parsing(db, monkeypatch):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    source = zipfile.ZipFile(io.BytesIO(_xlsx([["Vorname"], ["Anna"]])))
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as handle:
        for name in source.namelist():
            handle.writestr(name, source.read(name))
        handle.writestr("xl/worksheets/padding.xml", b"\0" * (60 * 1024 * 1024))

    def must_not_run(*_args, **_kwargs):
        raise AssertionError("Kindprozess darf für eine ZIP-Bombe nicht starten")

    monkeypatch.setattr(tabular_import, "run_xlsx_child", must_not_run)
    with pytest.raises(HTTPException) as caught:
        _preview(db, user, bomb.getvalue())
    assert caught.value.status_code == 400
    assert caught.value.detail["code"] == "tabular_xlsx_too_complex"


def test_hanging_parse_is_killed_after_timeout(db, monkeypatch):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    real_run = tabular_import._run_child
    monkeypatch.setattr(tabular_import, "_run_child", lambda data, timeout: real_run(data, timeout=0.01))
    with pytest.raises(HTTPException) as caught:
        _preview(db, user, _xlsx([["Vorname"], ["Anna"]]))
    assert caught.value.status_code == 400
    assert caught.value.detail["code"] == "tabular_xlsx_too_complex"


def test_child_process_gets_no_secrets(monkeypatch):
    """Die Umgebung des Kindprozesses enthält nichts aus dem Webprozess (DB-URL, Secrets)."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://geheim")
    env = tabular_import._child_env("/tmp/x")
    assert "DATABASE_URL" not in env and "AUTH_SECRET" not in env
    assert set(env) <= {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "PYTHONDONTWRITEBYTECODE", "OPENBLAS_NUM_THREADS", "OMP_THREAD_LIMIT"}


def test_too_large_upload_is_413(db, monkeypatch):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    monkeypatch.setattr(routes, "MAX_PARTICIPANT_CSV_BYTES", 100)
    with pytest.raises(HTTPException) as caught:
        _preview(db, user, b"Vorname\n" + b"a\n" * 200, filename="liste.csv")
    assert caught.value.status_code == 413


def test_invalid_column_map_is_400(db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(
            routes._preview_participant_import_impl(
                file=_upload(b"Vorname\nAnna\n", "a.csv"), column_map="[1,2]", db=db, user=user
            )
        )
    assert caught.value.status_code == 400
    assert caught.value.detail["code"] == "column_map_invalid"


# ── Rechte und Mandanten ─────────────────────────────────────────────────────────────────


def test_import_requires_participants_manage(db):
    tenant = make_tenant(db)
    reader = make_current_user(tenant.id, role="reader")
    data = _xlsx([["Vorname", "Nachname"], ["Anna", "Muster"]])
    for call in (_preview, _import):
        with pytest.raises(HTTPException) as caught:
            call(db, reader, data)
        assert caught.value.status_code == 403
    assert "Anna Muster" not in _names(db, tenant.id)


def test_import_is_bound_to_the_callers_tenant(db):
    own = make_tenant(db, name="Eigener Verein")
    other = make_tenant(db, name="Fremder Verein")
    db.add(Participant(tenant_id=other.id, display_name="Anna Muster", email="anna@example.org", login_enabled=False))
    db.flush()
    user = _admin(db, own)
    data = _xlsx([["Vorname", "Nachname", "E-Mail"], ["Anna", "Muster", "anna@example.org"]])

    # Personen eines fremden Vereins sind keine Dubletten (kein Orakel über fremde Daten) ...
    preview = _preview(db, user, data)
    assert [row.status for row in preview.rows] == ["new"]
    result = _import(db, user, data)
    assert [p.display_name for p in result.imported] == ["Anna Muster"]
    # ... und der Import landet nur im eigenen Verein.
    assert db.query(Participant).filter(Participant.tenant_id == own.id, Participant.display_name == "Anna Muster").count() == 1
    assert db.query(Participant).filter(Participant.tenant_id == other.id, Participant.display_name == "Anna Muster").count() == 1


# ── Termine aus XLSX ─────────────────────────────────────────────────────────────────────


def test_event_import_accepts_xlsx(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    data = _xlsx(
        [
            ["Startdatum", "Enddatum", "Titel", "Tag"],
            [date(2026, 7, 12), date(2026, 7, 18), "Sommerlager", "Lager"],
            ["29.04.2026", None, "Leiterrunde", None],
        ]
    )
    preview = asyncio.run(
        event_routes._preview_events_csv_impl(file=_upload(data, "termine.xlsx"), column_map="", db=db, user=user)
    )
    assert preview["valid_count"] == 2 and preview["error_count"] == 0
    assert [row["row_number"] for row in preview["rows"]] == [2, 3]
    created = asyncio.run(
        event_routes._import_events_csv_impl(file=_upload(data, "termine.xlsx"), column_map="", db=db, user=user)
    )
    assert sorted(event.title for event in created.events) == ["Leiterrunde", "Sommerlager"]
    camp = db.scalar(select(Event).where(Event.tenant_id == tenant.id, Event.title == "Sommerlager"))
    assert camp.event_date == date(2026, 7, 12) and camp.event_end_date == date(2026, 7, 18)


def test_event_import_rejects_fake_xlsx(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    with pytest.raises(HTTPException) as caught:
        asyncio.run(
            event_routes._preview_events_csv_impl(file=_upload(b"Datum;Titel\n", "termine.xlsx"), column_map="", db=db, user=user)
        )
    assert caught.value.status_code == 400
    assert caught.value.detail["code"] == "tabular_unsupported_format"
