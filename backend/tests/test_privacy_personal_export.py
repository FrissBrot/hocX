"""Datenschutz-Audit PRIV-006 (Umsetzungsplan Paket 5): Datenauskunft je Person als
passwortgeschütztes ZIP mit Excel und JSON - nur Daten der Person, keine Zugangsdaten."""
from __future__ import annotations

import io
import json
import secrets
from datetime import date
from decimal import Decimal

import pytest
import pyzipper
from fastapi import HTTPException
from openpyxl import load_workbook

from app.api.routes.participants import export_participant_personal_data
from app.api.routes.users import export_my_personal_data
from app.schemas.data_export import ProtectedExportRequest
from app.services.data_export import personal
from tests.factories import (
    make_app_user,
    make_current_user,
    make_finance_account,
    make_fine,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_text,
    make_template,
    make_tenant,
)


def _setup(db):
    tenant = make_tenant(db, "Auskunft")
    anna = make_app_user(db, email="anna@example.com", first_name="Anna", last_name="Auskunft", tenant_id=tenant.id)
    ben = make_app_user(db, email="ben@example.com", first_name="Ben", last_name="Anderer", tenant_id=tenant.id)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="P-7", protocol_date=date(2026, 5, 4), status="durchgeführt")
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(
        db, element.id, element_type_code="attendance",
        configuration_snapshot_json={"attendance_entries": [
            {"participant_id": anna.id, "participant_name": "Anna Auskunft", "status": "excused"},
            {"participant_id": ben.id, "participant_name": "Ben Anderer", "status": "absent"},
        ]},
    )
    make_protocol_text(db, block.id, content="Anna Auskunft übernimmt das Protokoll, Ben Anderer die Kasse.")
    account = make_finance_account(db, tenant.id)
    for person, name in ((anna, "Anna Auskunft"), (ben, "Ben Anderer")):
        fine = make_fine(db, protocol_id=protocol.id, account_id=account.id, amount=Decimal("5.00"), participant_name_snapshot=name)
        fine.participant_id = person.id
    db.flush()
    return tenant, anna, ben


def test_collect_returns_only_the_persons_own_rows(db):
    _tenant, anna, _ben = _setup(db)

    data = personal.collect(db, anna, mentions=personal.FORMAL_REQUEST)

    assert [row["status"] for row in data["attendance"]] == ["excused"]
    assert len(data["fines"]) == 1
    assert data["person"][0]["email"] == "anna@example.com"
    assert data["mentions"] and "Anna Auskunft" in data["mentions"][0]["excerpt"]
    dumped = json.dumps(data, default=str)
    assert "Ben" not in json.dumps(data["attendance"], default=str) and "password" not in dumped


def test_archive_is_encrypted_and_readable_with_the_password(db):
    _tenant, anna, _ben = _setup(db)
    password = secrets.token_urlsafe(16)

    archive, filename = personal.build_archive(db, anna, password=password, language="de")
    try:
        assert filename.startswith("Datenauskunft-Anna Auskunft-")
        with pyzipper.AESZipFile(archive.path) as zf:
            with pytest.raises(RuntimeError):
                zf.read("daten.json", pwd=b"falsches-passwort-123")
            zf.setpassword(password.encode())
            names = zf.namelist()
            data = json.loads(zf.read("daten.json"))
            sheets = load_workbook(io.BytesIO(zf.read("Auskunft.xlsx"))).sheetnames
        assert {"Auskunft.xlsx", "daten.json", "LIESMICH.txt"} <= set(names)
        assert data["tenant"] == "Auskunft"
        assert "Anwesenheit" in sheets and "Bussen" in sheets
    finally:
        archive.path.unlink(missing_ok=True)


def test_short_password_is_rejected(db):
    _tenant, anna, _ben = _setup(db)

    with pytest.raises(ValueError):
        personal.build_archive(db, anna, password="zu-kurz", language="de")


def test_only_admins_export_others_and_everyone_exports_themselves(db):
    tenant, anna, _ben = _setup(db)
    admin = make_app_user(db, email="auskunft-admin@example.com", tenant_id=tenant.id, role_code="admin")
    password = ProtectedExportRequest(password=secrets.token_urlsafe(16))

    with pytest.raises(HTTPException) as denied:
        export_participant_personal_data(anna.public_id, password, db, make_current_user(tenant.id, role="writer", user_id=admin.id))
    assert denied.value.status_code == 403

    response = export_participant_personal_data(anna.public_id, password, db, make_current_user(tenant.id, role="admin", user_id=admin.id))
    own = export_my_personal_data(password, db, make_current_user(tenant.id, role="reader", user_id=anna.id))

    assert response.media_type == own.media_type == "application/zip"


def test_person_of_another_tenant_is_not_found(db):
    _tenant, anna, _ben = _setup(db)
    other = make_tenant(db, "Fremd")

    with pytest.raises(HTTPException) as exc:
        export_participant_personal_data(anna.public_id, ProtectedExportRequest(password=secrets.token_urlsafe(16)), db, make_current_user(other.id, role="admin"))
    assert exc.value.status_code == 404


def _history(db, tenant_id: int, person_id: int, *, label: str):
    """Upload-Eintrag (abgelehnt), Datei-Import und Datumskorrektur einer Person (F-6, 1.6)."""
    from datetime import UTC, datetime

    from app.models import StoredFile
    from app.models.import_entities import ImportItem, ImportJob
    from app.models.upload_history_entities import CaptureChangeBatch, CaptureChangeItem, UploadJob, UploadJobItem

    job = UploadJob(tenant_id=tenant_id, channel="gallery", created_by=person_id, status="done")
    imp = ImportJob(tenant_id=tenant_id, requested_by=person_id, source="zip", status="done")
    photo = StoredFile(tenant_id=tenant_id, original_name=f"{label}-foto.jpg", mime_type="image/jpeg", storage_path=f"uploads/{label}.jpg", scan_status="clean", created_by=person_id)
    batch = CaptureChangeBatch(tenant_id=tenant_id, created_by=person_id, mode="set")
    db.add_all([job, imp, photo, batch])
    db.flush()
    db.add_all([
        UploadJobItem(upload_job_id=job.id, tenant_id=tenant_id, original_name=f"{label}-abgelehnt.exe", status="rejected", reason_code="type_not_allowed"),
        ImportItem(tenant_id=tenant_id, job_id=imp.id, path=f"Lager/{label}/bild.png", kind="image", status="imported"),
        CaptureChangeItem(batch_id=batch.id, tenant_id=tenant_id, stored_file_id=photo.id,
                          new_corrected_at=datetime(2026, 7, 1, 10, 30, tzinfo=UTC), new_has_time=True),
    ])
    db.flush()


def test_personal_export_contains_own_upload_items_imports_and_date_corrections(db):
    tenant, anna, ben = _setup(db)
    _history(db, tenant.id, anna.id, label="anna")
    _history(db, tenant.id, ben.id, label="ben")

    data = personal.collect(db, anna)

    assert [row["name"] for row in data["upload_items"]] == ["anna-abgelehnt.exe"]
    assert data["upload_items"][0]["reason"] == "type_not_allowed"
    assert [row["path"] for row in data["import_items"]] == ["Lager/anna/bild.png"]
    assert [(row["name"], row["after"]) for row in data["capture_changes"]] == [("anna-foto.jpg", "01.07.2026 12:30")]
    assert "ben" not in json.dumps({key: data[key] for key in ("upload_items", "import_items", "capture_changes")}, default=str)

    password = secrets.token_urlsafe(16)
    archive, _name = personal.build_archive(db, anna, password=password, language="de")
    try:
        with pyzipper.AESZipFile(archive.path) as zf:
            zf.setpassword(password.encode())
            book = load_workbook(io.BytesIO(zf.read("Auskunft.xlsx")))
        assert {"Upload-Einträge", "Datei-Importe", "Datumskorrekturen"} <= set(book.sheetnames)
        assert book["Datei-Importe"].cell(2, 3).value == "Lager/anna/bild.png"
    finally:
        archive.path.unlink(missing_ok=True)


def _places(db, tenant_id: int, person_id: int, *, label: str):
    """Ortsänderung (Rückgängig-Historie) und von Hand gesetzter Ort einer Person (0260)."""
    from app.models import StoredFile
    from app.models.place_entities import PhotoLocation, PlaceChangeBatch, PlaceChangeItem

    photo = StoredFile(tenant_id=tenant_id, original_name=f"{label}-ort.jpg", mime_type="image/jpeg", storage_path=f"uploads/{label}-ort.jpg", scan_status="clean")
    batch = PlaceChangeBatch(tenant_id=tenant_id, created_by=person_id, mode="set")
    db.add_all([photo, batch])
    db.flush()
    db.add_all([
        PlaceChangeItem(batch_id=batch.id, tenant_id=tenant_id, stored_file_id=photo.id, prev_place_key=None, new_place_key=f"sn:{label}-huette"),
        PhotoLocation(stored_file_id=photo.id, tenant_id=tenant_id, source="manual", latitude=46.5, longitude=7.7,
                      place_key=f"sn:{label}-huette", place_name=f"{label} Hütte", set_by=person_id),
    ])
    db.flush()


def test_personal_export_contains_only_own_place_changes(db):
    tenant, anna, ben = _setup(db)
    _places(db, tenant.id, anna.id, label="anna")
    _places(db, tenant.id, ben.id, label="ben")

    rows = personal.collect(db, anna)["place_changes"]

    assert sorted((row["mode"], row["name"], row["after"]) for row in rows) == [
        ("manual", "anna-ort.jpg", "anna Hütte"), ("set", "anna-ort.jpg", "sn:anna-huette"),
    ]
    assert "ben" not in json.dumps(rows, default=str)


@pytest.mark.owner_setup(reason="Vorbereitung schaltet den Trigger von dpa_version ab (nur als Eigentümerin möglich)")
def test_personal_export_contains_the_dpa_acceptances_of_the_accepting_account_only(db):
    """LEG-003 / DSR-001: die Annahme des Auftragsbearbeitungsvertrags speichert das Konto der
    annehmenden Person - diese Zeilen gehören in ihre Auskunft, nicht in die anderer."""
    from sqlalchemy import text as sql

    from app.services import dpa_service

    tenant, anna, ben = _setup(db)
    other_tenant = make_tenant(db, "Anderer Verein")
    fremd = make_app_user(db, email="fremd-avv@example.com", first_name="Fremde", last_name="Person", tenant_id=other_tenant.id)
    db.execute(sql("DELETE FROM tenant_dpa_acceptance"))
    db.execute(sql("ALTER TABLE dpa_version DISABLE TRIGGER trg_dpa_version_immutable"))
    db.execute(sql("DELETE FROM dpa_version"))
    db.execute(sql("ALTER TABLE dpa_version ENABLE TRIGGER trg_dpa_version_immutable"))
    version = dpa_service.create_version(
        db, version="1.0-export", valid_from=date(2026, 1, 1), title="Auftragsbearbeitungsvertrag", body_markdown="# AVV", source_ref=None, admin_id=None,
    )
    dpa_service.publish(db, version, admin_id=None)
    dpa_service.accept(db, tenant_id=tenant.id, version_public_id=version.public_id, user_id=anna.id, role="admin")
    dpa_service.accept(db, tenant_id=other_tenant.id, version_public_id=version.public_id, user_id=fremd.id, role="admin")
    db.flush()

    mine = personal.collect(db, anna)["dpa_acceptances"]
    assert [(row["title"], row["version"], row["role"]) for row in mine] == [("Auftragsbearbeitungsvertrag", "1.0-export", "admin")]
    assert mine[0]["accepted_at"] is not None
    # Nicht bei einer anderen Person desselben Vereins und nicht mandantenübergreifend
    assert personal.collect(db, ben)["dpa_acceptances"] == []
    assert len(personal.collect(db, fremd)["dpa_acceptances"]) == 1

    password = secrets.token_urlsafe(16)
    archive, _filename = personal.build_archive(db, anna, password=password, language="de")
    try:
        with pyzipper.AESZipFile(archive.path) as zipped:
            zipped.setpassword(password.encode())
            book = load_workbook(io.BytesIO(zipped.read("Auskunft.xlsx")))
            payload = json.loads(zipped.read("daten.json"))
    finally:
        archive.path.unlink(missing_ok=True)
    sheet = book["Auftragsbearbeitungsvertrag"]
    assert [cell.value for cell in sheet[1]] == ["Titel", "Version", "Angenommen am", "Rolle"]
    assert sheet.cell(row=2, column=2).value == "1.0-export"
    assert payload["dpa_acceptances"][0]["version"] == "1.0-export"
