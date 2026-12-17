"""Finanzarchiv vor der Organisations-Löschung (FX, 1.18): AES-ZIP mit Journal, Rechnungen und
Belegen aller Bücher. Sicherheitskern: nie Daten eines anderen Mandanten im Archiv."""
from __future__ import annotations

import io
from datetime import UTC, date, datetime

import pyzipper
import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app.models import FiscalYear
from app.models.entities import Invoice
from app.services import finance_book_service
from app.services.data_export import finance_archive
from tests.factories import make_finance_account, make_tenant

PASSWORD = "archivpasswort-123"


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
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


def _members(path, password: str) -> dict[str, bytes]:
    with pyzipper.AESZipFile(path, "r") as zf:
        zf.setpassword(password.encode("utf-8"))
        return {name: zf.read(name) for name in zf.namelist()}


def test_finance_archive_builds_and_contains_expected_parts(db):
    tenant = _seed(db, "Archiv Org", "R2022-1")
    db.commit()
    path, stats = finance_archive.build_now(db, tenant.id, "Archiv Org", password=PASSWORD, language="de")
    try:
        members = _members(path, PASSWORD)
    finally:
        path.unlink(missing_ok=True)
    assert stats["books"] >= 1 and stats["years"] >= 1
    assert any(n.endswith(".csv") and "Journal" in n for n in members), members.keys()
    assert any("Rechnungen" in n and n.endswith(".xlsx") for n in members), members.keys()
    assert any(n.endswith(".txt") for n in members)  # README


def test_finance_archive_only_own_tenant(db):
    """Das Archiv eines Mandanten enthält nie die Rechnung eines anderen."""
    a = _seed(db, "Mandant A", "RA-2022-1")
    b = _seed(db, "Mandant B", "RB-2022-1")
    db.commit()
    path, _stats = finance_archive.build_now(db, a.id, "Mandant A", password=PASSWORD, language="de")
    try:
        members = _members(path, PASSWORD)
    finally:
        path.unlink(missing_ok=True)
    xlsx = next(data for name, data in members.items() if "Rechnungen" in name and name.endswith(".xlsx"))
    wb = load_workbook(io.BytesIO(xlsx))
    cells = {str(c.value) for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value is not None}
    assert "RA-2022-1" in cells
    assert "RB-2022-1" not in cells
    # Gegenprobe: die Rechnung von B existiert in der DB, taucht aber nicht im Archiv von A auf.
    assert db.scalar(select(Invoice).where(Invoice.tenant_id == b.id, Invoice.number == "RB-2022-1")) is not None
