"""Datenauskunft: Dateiname und README tragen das Schweizer Datum, nicht den UTC-Tag des Servers."""
from datetime import date

import pyzipper
import secrets

from app.services.data_export import personal
from tests.factories import make_app_user, make_tenant


def test_personal_export_uses_swiss_today(db, monkeypatch):
    monkeypatch.setattr("app.services.data_export.personal.today", lambda: date(2031, 5, 6))
    tenant = make_tenant(db, "Datum")
    person = make_app_user(db, email="d@example.com", first_name="Dora", last_name="Datum", tenant_id=tenant.id)
    password = secrets.token_urlsafe(16)

    archive, filename = personal.build_archive(db, person, password=password, language="de")
    try:
        assert filename.endswith("-20310506.zip")
        with pyzipper.AESZipFile(archive.path) as zf:
            zf.setpassword(password.encode())
            readme = next(zf.read(n).decode() for n in zf.namelist() if n.lower().endswith(".txt"))
        assert "06.05.2031" in readme
    finally:
        archive.discard()
