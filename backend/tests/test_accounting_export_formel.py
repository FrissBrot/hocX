"""Banana-CSV: Buchungstexte (auch von aussen, z. B. Verwendungszweck einer Zahlung) dürfen in
Excel/LibreOffice nicht als Formel laufen (CSV-Injection, wie in den anderen Exporten)."""

from __future__ import annotations

import csv
import io

from app.services import accounting_export


def test_banana_csv_entschaerft_formeln(monkeypatch):
    rows = [
        ["15.01.2027", "1", '=HYPERLINK("http://x.invalid","Klick")', "1000", "3000", "50.00"],
        ["15.01.2027", "2", "+1+1", "1000", "3000", "5.00"],
        ["15.01.2027", "3", "@SUM(A1)", "1000", "3000", "5.00"],
        ["15.01.2027", "4", "Mitgliederbeitrag", "1000", "3000", "5.00"],
    ]
    monkeypatch.setattr(accounting_export, "banana_rows", lambda db, book, year: rows)
    parsed = list(csv.reader(io.StringIO(accounting_export.banana_csv(None, None, None)), delimiter=";"))
    descriptions = [row[2] for row in parsed[1:]]
    assert descriptions[0].startswith("'=")
    assert descriptions[1].startswith("'+")
    assert descriptions[2].startswith("'@")
    assert descriptions[3] == "Mitgliederbeitrag"
    assert parsed[1][5] == "50.00"
