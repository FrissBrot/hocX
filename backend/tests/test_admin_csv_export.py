"""CSV-Exporte des Plattform-Admins (ohne Datenbank): Format, Formel-Schutz, keine Personendaten."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime

from app.schemas.admin import AdminTenantRead
from app.schemas.cashflow import CashflowBalance, CashflowMonth, CashflowOverview, CashflowRunRate, TenantChargeStatusTotals
from app.services import admin_csv_export as export


def _parse(content: bytes) -> list[list[str]]:
    assert content.startswith(b"\xef\xbb\xbf")
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig")), delimiter=";"))


def _tenant(name: str, **values) -> AdminTenantRead:
    return AdminTenantRead(id=uuid.uuid4(), name=name, created_at=datetime(2025, 3, 12, 9, 41, tzinfo=UTC), **values)


def test_formula_cells_are_neutralised_but_numbers_stay_numbers():
    assert export.csv_cell("=HYPERLINK(\"http://x\")") == "'=HYPERLINK(\"http://x\")"
    assert export.csv_cell("@cmd") == "'@cmd"
    assert export.csv_cell("+41 79 000") == "'+41 79 000"
    assert export.csv_cell("-12.50") == "-12.50"
    assert export.csv_cell(-3) == -3
    assert export.csv_cell(None) == ""
    assert export.csv_cell("Verein A-Z") == "Verein A-Z"


def test_francs_without_floating_point():
    assert [export.francs(value) for value in (0, 5, 1234, 100000, -250)] == ["0.00", "0.05", "12.34", "1000.00", "-2.50"]


def test_tenant_csv_has_header_one_row_per_tenant_and_no_personal_columns():
    rows = _parse(export.render_csv(export.TENANT_HEADER, export.tenant_rows([
        _tenant("=SUM(A1) Verein; mit Semikolon", plan_code="basis", plan_name="Basis", user_count=5, effective_user_limit=5,
                storage_used_bytes=900, storage_quota_bytes=1000, contract_ends_on=date(2026, 12, 31), read_only_features=["finance"],
                billing_note="Kontakt: Hans Muster"),
        _tenant("Ohne Plan"),
    ])))
    assert rows[0] == export.TENANT_HEADER
    assert len(rows) == 3
    first = dict(zip(rows[0], rows[1], strict=True))
    assert first["name"] == "'=SUM(A1) Verein; mit Semikolon"
    assert (first["users"], first["user_limit"], first["created_at"], first["contract_ends_on"]) == ("5", "5", "2025-03-12", "2026-12-31")
    assert first["read_only_features"] == "finance"
    assert dict(zip(rows[0], rows[2], strict=True))["plan_code"] == ""
    # Freie Notizen und Bilder können Personenbezug haben und gehören nicht in die Datei.
    text = export.render_csv(export.TENANT_HEADER, export.tenant_rows([_tenant("X", billing_note="Hans Muster")])).decode("utf-8-sig")
    assert "Hans Muster" not in text
    assert not {"billing_note", "email", "profile_image_url"} & set(export.TENANT_HEADER)


def test_cashflow_csv_sums_only_reached_months():
    overview = CashflowOverview(
        year=2026, years=[2026], today=date(2026, 2, 15),
        months=[
            CashflowMonth(month="2026-01", income_rp=100000, fixed_rp=40000, percent_rp=2900, open_rp=900),
            CashflowMonth(month="2026-02", income_rp=110000, fixed_rp=40000, percent_rp=3190),
            CashflowMonth(month="2026-03", income_rp=110000, fixed_rp=40000, percent_rp=3190, is_future=True),
        ],
        year_to_date=CashflowBalance(), all_time=CashflowBalance(), run_rate=CashflowRunRate(),
        open=TenantChargeStatusTotals(), waived=TenantChargeStatusTotals(), overdue=TenantChargeStatusTotals(),
    )
    rows = _parse(export.render_csv(export.CASHFLOW_HEADER, export.cashflow_rows(overview)))
    assert rows[0] == export.CASHFLOW_HEADER
    assert rows[1] == ["2026-01", "1000.00", "400.00", "29.00", "571.00", "9.00", "no"]
    assert rows[3][-1] == "yes"
    assert rows[4] == ["2026 total", "2100.00", "800.00", "60.90", "1239.10", "9.00", "no"]
