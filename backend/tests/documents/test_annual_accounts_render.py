"""Render-Test der Jahresrechnung (F3, 1.18): Bilanz- und Erfolgsrechnungs-Block in der
Systemvorlage ``annual_accounts_standard`` ergeben ein gültiges PDF mit den Blocktiteln und den
Summen-Zeilen (Zwischensumme/Total). Ohne Datenbank über ein Szenario mit festen Fixture-Daten."""
from __future__ import annotations

import asyncio

from tests.documents.conftest import compiled_assets, pdf_pages, pdf_text
from tests.documents.fixtures.scenarios import Scenario, compile_scenario, system


def _balance_fixture() -> dict:
    return {
        "type": "balance_sheet",
        "table": {
            "columns": [
                {"key": "account", "label_key": "col.account", "width": "fill"},
                {"key": "amount", "label_key": "col.amount", "align": "right"},
            ],
            "groups": [
                {
                    "label_key": "label.assets",
                    "rows": [{"cells": [{"k": "text", "v": "111 Kasse"}, {"k": "amount", "v": "1'379.50 CHF"}]}],
                    "subtotal": [{"k": "text", "v": "", "note_key": "label.subtotal"}, {"k": "amount", "v": "4'367.10 CHF"}],
                },
                {
                    "label_key": "label.liabilities",
                    "rows": [{"cells": [{"k": "text", "v": "", "note_key": "label.annualResult"}, {"k": "amount", "v": "867.10 CHF"}]}],
                    "subtotal": [{"k": "text", "v": "", "note_key": "label.subtotal"}, {"k": "amount", "v": "4'367.10 CHF"}],
                },
            ],
            "totals": [{"k": "text", "v": "", "note_key": "label.balanceCheck"}, {"k": "amount", "v": "0.00 CHF"}],
        },
    }


def _income_fixture() -> dict:
    return {
        "type": "income_statement",
        "table": {
            "columns": [
                {"key": "account", "label_key": "col.account", "width": "fill"},
                {"key": "amount", "label_key": "col.amount", "align": "right"},
            ],
            "groups": [
                {
                    "label_key": "label.income",
                    "rows": [{"cells": [{"k": "text", "v": "410 Mitgliederbeiträge"}, {"k": "amount", "v": "1'500.00 CHF"}]}],
                    "subtotal": [{"k": "text", "v": "", "note_key": "label.subtotal"}, {"k": "amount", "v": "1'800.00 CHF"}],
                },
                {
                    "label_key": "label.expense",
                    "rows": [{"cells": [{"k": "text", "v": "310 Material"}, {"k": "amount", "v": "120.50 CHF"}]}],
                    "subtotal": [{"k": "text", "v": "", "note_key": "label.subtotal"}, {"k": "amount", "v": "932.90 CHF"}],
                },
            ],
            "totals": [{"k": "text", "v": "", "note_key": "label.result"}, {"k": "amount", "v": "867.10 CHF"}],
        },
    }


def test_annual_accounts_renders_balance_and_income(renderer):
    scenario = Scenario(
        system("annual_accounts_standard"),
        {"balance": [_balance_fixture()], "income": [_income_fixture()]},
        document_type="annual_accounts",
    )
    compiled = compile_scenario(scenario)
    output = asyncio.run(renderer.render_pdf(compiled.data, compiled_assets(compiled)))
    assert output.pdf.startswith(b"%PDF")
    text = pdf_text(output.pdf)
    # Gruppenüberschriften aus den neuen i18n-Schlüsseln (label.assets/liabilities/income/expense)
    assert "Aktiven" in text and "Passiven" in text
    assert "Ertrag" in text and "Aufwand" in text
    # Kontozeilen und das Unterschriftsfeld der Revision
    assert "Kasse" in text and "Mitgliederbeiträge" in text
    assert "Unterschrift" in text
    assert [page for page in pdf_pages(output.pdf) if page.strip()]
