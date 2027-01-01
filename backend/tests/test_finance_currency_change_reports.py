"""Währungsumstellung (Einstellungen › Finanzen) und doppelte Buchhaltung: Die Konten und Hauptbuchzeilen
wechseln auf die neue Organisationswährung, die Bücher tragen ihre Währung aber als eigene Spalte
(``finance_book.currency``). Bilanz und Erfolgsrechnung filtern die Zeilen auf diese Buch-Währung:
bleibt sie alt, zeigen sie nach der Umstellung nichts mehr an."""
from __future__ import annotations

from app.api.routes import finance_settings as settings_routes
from app.services import accounting_reports
from tests.test_accounting_reports import _setup_jungwacht


def test_reports_survive_organisation_currency_change(db):
    tenant, admin, book, year, _accounts, _group = _setup_jungwacht(db)
    before = accounting_reports.income_statement(db, book, year=year)
    assert before.result_rappen != 0

    settings_routes.update_finance_settings(settings_routes.FinanceSettingsWrite(currency="EUR"), db=db, user=admin)
    db.refresh(book)
    db.refresh(year)

    after = accounting_reports.income_statement(db, book, year=year)
    assert after.result_rappen == before.result_rappen
    assert accounting_reports.balance_sheet(db, book, as_of=year.end_date).assets_total_rappen != 0
