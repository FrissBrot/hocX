"""Export der Mitgliederliste (hocX 1.18, P8): Recht ``participants.export`` + frische Anmeldung,
immer passwortgeschütztes ZIP, Audit mit Spaltennamen ohne Werte."""
import dataclasses
import io
import secrets
from datetime import UTC, date, datetime, timedelta

import pyzipper
import pytest
from fastapi import HTTPException

from app.api.routes import participants
from app.schemas.participant_table import ParticipantExportRequest
from tests.factories import make_current_user, make_participant, make_tenant


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    monkeypatch.setattr(participants, "enforce_rate_limit", lambda *a, **k: None)


# Testpasswort zur Laufzeit (SECURITY-RULES 5.1), ≥ 12 Zeichen
_PW = "test-" + secrets.token_hex(8)


def _export(db, user, **kwargs):
    kwargs.setdefault("password", _PW)
    kwargs.setdefault("columns", ["nickname", "email"])
    return participants.export_participants(ParticipantExportRequest(**kwargs), db=db, user=user)


def test_export_produces_password_protected_zip(db):
    tenant = make_tenant(db)
    person = make_participant(db, tenant.id, "Alice")
    person.email = "alice@example.org"
    db.flush()
    user = make_current_user(tenant.id, role="admin")
    response = _export(db, user, format="csv")
    assert response.media_type == "application/zip"
    with pyzipper.AESZipFile(io.BytesIO(response.body)) as archive:
        archive.setpassword(_PW.encode())
        names = archive.namelist()
        assert any(name.endswith(".csv") for name in names)
        assert "LIESMICH.txt" in names
        csv_text = archive.read(next(n for n in names if n.endswith(".csv"))).decode("utf-8-sig")
    assert "Alice" in csv_text and "alice@example.org" in csv_text


def test_export_xlsx_default_produces_zip(db):
    # Standardformat ist XLSX (ParticipantExportRequest.format = "xlsx"): der Normalpfad darf nicht abstürzen.
    tenant = make_tenant(db)
    person = make_participant(db, tenant.id, "Elvira")
    person.email = "elvira@example.org"
    db.flush()
    user = make_current_user(tenant.id, role="admin")
    response = _export(db, user)  # ohne format -> xlsx
    assert response.media_type == "application/zip"
    with pyzipper.AESZipFile(io.BytesIO(response.body)) as archive:
        archive.setpassword(_PW.encode())
        names = archive.namelist()
        assert any(name.endswith(".xlsx") for name in names)
        assert "LIESMICH.txt" in names


def test_export_dues_column_localizes_status(db):
    # P3-Nachschliff: Beitragsspalte exportiert den Status als Klartext (hier «überfällig»).
    from app.models.entities import Invoice
    from app.services import finance_book_service

    tenant = make_tenant(db)
    person = make_participant(db, tenant.id, "Rita")
    book = finance_book_service.ensure_default(db, tenant.id)
    db.add(Invoice(
        tenant_id=tenant.id, book_id=book.id, status="issued", number="RB-1", number_year=2026, number_seq=1,
        recipient_user_id=person.id, recipient_snapshot={"name": "Rita"}, creditor_snapshot={"name": "Org"},
        currency="CHF", total_rappen=5000, paid_rappen=0, issue_date=date(2026, 1, 1),
        due_date=date(2026, 1, 31), reference_type="NON",
    ))
    db.flush()
    user = make_current_user(tenant.id, role="admin", features=frozenset({"finance", "invoicing"}))
    response = _export(db, user, columns=["dues"], format="csv")
    with pyzipper.AESZipFile(io.BytesIO(response.body)) as archive:
        archive.setpassword(_PW.encode())
        csv_text = archive.read(next(n for n in archive.namelist() if n.endswith(".csv"))).decode("utf-8-sig")
    assert "Beitrag" in csv_text and "überfällig" in csv_text


def test_export_requires_export_permission(db):
    tenant = make_tenant(db)
    make_participant(db, tenant.id, "Bob")
    reader = make_current_user(tenant.id, permissions=frozenset({"participants.read"}))
    with pytest.raises(HTTPException) as exc:
        _export(db, reader)
    assert exc.value.status_code == 403


def test_export_requires_fresh_login(db):
    tenant = make_tenant(db)
    make_participant(db, tenant.id, "Cara")
    user = make_current_user(tenant.id, role="admin")
    stale = dataclasses.replace(user, auth_time=datetime.now(UTC) - timedelta(days=1))
    with pytest.raises(HTTPException) as exc:
        _export(db, stale)
    assert exc.value.status_code == 403
    assert exc.value.detail.get("code") == "step_up_required"


def test_export_invisible_column_is_403(db):
    tenant = make_tenant(db)
    make_participant(db, tenant.id, "Dana")
    # Export-Recht, aber keine Kontaktdaten-Sicht: Geburtsdatum-Spalte ergibt 403 ohne Inhalt.
    user = make_current_user(tenant.id, permissions=frozenset({"participants.read", "participants.export"}))
    with pytest.raises(HTTPException) as exc:
        _export(db, user, columns=["birthdate"])
    assert exc.value.status_code == 403
