"""Finanzarchiv vor der Organisations-Löschung (FX/Paket 7, 1.18): AES-ZIP mit Journal, Rechnungen
und Belegen aller Bücher, seit Paket 7 asynchron gebaut (Hintergrundjob finance_archive_export).
Sicherheitskern: nie Daten eines anderen Mandanten im Archiv; kein Doppelarchiv je Mandant."""
from __future__ import annotations

import io
from datetime import UTC, date, datetime, timedelta

import pyzipper
import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app.core.storage import MAIN, get_object_store
from app.models import FinanceArchiveExport, FiscalYear
from app.models.entities import Invoice
from app.services import finance_book_service
from app.services.data_export import finance_archive
from app.services.data_export.archive import EncryptedZip
from tests.factories import make_finance_account, make_tenant

PASSWORD = "archivpasswort-123"


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "export_root", str(tmp_path / "storage" / "exports"))
    monkeypatch.setattr(settings, "storage_work_root", str(tmp_path / "work"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))


def _seed(db, name: str, number: str):
    tenant = make_tenant(db, name)
    make_finance_account(db, tenant.id, name="Kasse")
    book_id = finance_book_service.default_book_id(db, tenant.id)
    db.add(FiscalYear(tenant_id=tenant.id, book_id=book_id, start_date=date(2022, 1, 1), end_date=date(2022, 12, 31), label="2022", status="closed", closed_at=datetime.now(UTC)))
    db.add(Invoice(
        tenant_id=tenant.id, book_id=book_id, status="issued", number=number, number_year=2022, number_seq=1,
        recipient_snapshot={"name": f"Empfänger {name}"}, creditor_snapshot={"name": name}, currency="CHF",
        total_rappen=9900, paid_rappen=0, issue_date=date(2022, 6, 1), due_date=date(2022, 7, 1), reference_type="NON",
    ))
    db.flush()
    return tenant


def _build_local(db, tenant_id: int, tenant_name: str, tmp_path) -> tuple[dict, bytes]:
    """Baut das Archiv direkt über _write_contents (ohne Job/Objektspeicher) und gibt Zähler + ZIP-Bytes."""
    work = tmp_path / "local"
    work.mkdir(parents=True, exist_ok=True)
    archive = EncryptedZip(PASSWORD, directory=work)
    stats = finance_archive._write_contents(db, archive, tenant_id, tenant_name, "de", work)
    path = archive.close()
    data = path.read_bytes()
    path.unlink(missing_ok=True)
    return stats, data


def _members(data: bytes, password: str) -> dict[str, bytes]:
    with pyzipper.AESZipFile(io.BytesIO(data), "r") as zf:
        zf.setpassword(password.encode("utf-8"))
        return {name: zf.read(name) for name in zf.namelist()}


def test_finance_archive_builds_and_contains_expected_parts(db, tmp_path):
    tenant = _seed(db, "Archiv Org", "R2022-1")
    db.commit()
    stats, data = _build_local(db, tenant.id, "Archiv Org", tmp_path)
    members = _members(data, PASSWORD)
    assert stats["books"] >= 1 and stats["years"] >= 1
    assert any(n.endswith(".csv") and "Journal" in n for n in members), members.keys()
    assert any("Rechnungen" in n and n.endswith(".xlsx") for n in members), members.keys()
    assert any(n.endswith(".txt") for n in members)  # README


def test_finance_archive_only_own_tenant(db, tmp_path):
    """Das Archiv eines Mandanten enthält nie die Rechnung eines anderen."""
    a = _seed(db, "Mandant A", "RA-2022-1")
    b = _seed(db, "Mandant B", "RB-2022-1")
    db.commit()
    _stats, data = _build_local(db, a.id, "Mandant A", tmp_path)
    members = _members(data, PASSWORD)
    xlsx = next(data for name, data in members.items() if "Rechnungen" in name and name.endswith(".xlsx"))
    wb = load_workbook(io.BytesIO(xlsx))
    cells = {str(c.value) for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value is not None}
    assert "RA-2022-1" in cells
    assert "RB-2022-1" not in cells
    # Gegenprobe: die Rechnung von B existiert in der DB, taucht aber nicht im Archiv von A auf.
    assert db.scalar(select(Invoice).where(Invoice.tenant_id == b.id, Invoice.number == "RB-2022-1")) is not None


# ── Asynchroner Auftrag (Paket 7) ──────────────────────────────────────────────────────────────


def test_async_job_builds_archive_and_is_downloadable(db):
    tenant = _seed(db, "Async Org", "RJ-2022-1")
    db.commit()
    job = finance_archive.request_archive(db, tenant_id=tenant.id, admin_id=None, password=PASSWORD, language="de")
    db.commit()
    assert job.status == "queued" and job.password_encrypted
    result = finance_archive.process_pending(db)
    assert result["built"] == 1
    done = db.get(FinanceArchiveExport, job.id)
    assert done.status == "done" and done.object_key and done.expires_at is not None
    # Passwort nach dem Bau geleert; Zähler gesetzt.
    assert done.password_encrypted is None and done.books >= 1
    data = b"".join(get_object_store().iter_bytes(MAIN, done.object_key))
    members = _members(data, PASSWORD)
    assert any(n.endswith(".csv") and "Journal" in n for n in members)


def test_async_job_is_idempotent_no_double_archive(db):
    tenant = _seed(db, "Single Org", "RS-2022-1")
    db.commit()
    finance_archive.request_archive(db, tenant_id=tenant.id, admin_id=None, password=PASSWORD, language="de")
    db.commit()
    with pytest.raises(finance_archive.ArchiveInProgress):
        finance_archive.request_archive(db, tenant_id=tenant.id, admin_id=None, password=PASSWORD, language="de")


def test_async_job_expiry_removes_the_file(db):
    tenant = _seed(db, "Expiring Org", "RE-2022-1")
    db.commit()
    job = finance_archive.request_archive(db, tenant_id=tenant.id, admin_id=None, password=PASSWORD, language="de")
    db.commit()
    finance_archive.process_pending(db)
    done = db.get(FinanceArchiveExport, job.id)
    assert done.status == "done" and done.object_key
    done.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    # Nächster Lauf räumt abgelaufene Archive: Datei gelöscht, Zeile auf «expired», kein Objektschlüssel mehr.
    finance_archive.process_pending(db)
    db.refresh(done)
    assert done.status == "expired" and done.object_key is None


def test_deleting_the_tenant_removes_its_finished_finance_archive(db):
    """Das fertige Finanzarchiv enthält alle Rechnungen (PDF mit Empfängeradressen), Journale und
    Belege. Die Archivzeile verschwindet mit dem Mandanten (CASCADE); danach findet der Ablauf-Job
    das Objekt nie mehr - es muss deshalb beim Löschen des Mandanten selbst weg (Löschversprechen)."""
    from app.services.admin_tenant_service import AdminTenantService

    tenant = _seed(db, "Loesch Org", "RL-2022-1")
    db.commit()
    job = finance_archive.request_archive(db, tenant_id=tenant.id, admin_id=None, password=PASSWORD, language="de")
    db.commit()
    finance_archive.process_pending(db)
    db.refresh(job)
    key = job.object_key
    store = get_object_store()
    assert key and store.exists(MAIN, key)

    assert AdminTenantService().delete_tenant(db, tenant.id) is not None
    store.purge_deleted(db)
    db.commit()

    assert not store.exists(MAIN, key)
