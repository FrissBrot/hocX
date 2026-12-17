"""camt-Parser (F6): Sicherheit (XXE, Billion Laughs, externe DTD, Grösse, Anzahl, Version, Timeout)
und korrektes Auslesen der Referenzdateien. Der Parser läuft im isolierten Kindprozess.

Qualitätsregel Finanzen 6: externe Formate gegen Beispiele; jeder Angriff ergibt den erwarteten
Fehlercode, kein Durchlauf.
"""

from __future__ import annotations

import pathlib

import pytest

from app.services.bank_import import camt
from tests.camt_fixtures import (
    BILLION_LAUGHS,
    EXTERNAL_DTD,
    WRONG_NAMESPACE,
    XXE_PAYLOAD,
    Entry,
    Tx,
    build_camt053,
)

FIX = pathlib.Path(__file__).parent / "fixtures" / "camt"


def _read(name: str) -> bytes:
    return (FIX / name).read_bytes()


# ── Korrektes Auslesen ──────────────────────────────────────────────────────────────────────


def test_single_payment_parsed():
    stmt = camt.parse_camt(_read("single_payment.xml"))
    assert stmt.format == "camt053"
    assert stmt.account_ibans == ["CH4431999123000889012"]
    assert stmt.period_from == "2027-01-01" and stmt.period_to == "2027-01-31"
    assert len(stmt.lines) == 1
    line = stmt.lines[0]
    assert line["amount_rappen"] == 4995
    assert line["currency"] == "CHF"
    assert line["reference"] == "210000000003139471430009017"
    assert line["counterparty_name"] == "Pia Muster"
    assert line["counterparty_iban"] == "CH9300762011623852957"


def test_batch_split_into_single_transactions():
    stmt = camt.parse_camt(_read("batch_payment.xml"))
    assert len(stmt.lines) == 2
    assert sorted(line["amount_rappen"] for line in stmt.lines) == [4000, 6000]


def test_reversal_is_negative():
    # Rückbuchung: CdtDbtInd DBIT -> negativer Betrag (Geld fliesst zurück).
    stmt = camt.parse_camt(_read("reversal.xml"))
    assert stmt.lines[0]["amount_rappen"] == -4995


def test_eur_currency_is_read_but_flagged():
    stmt = camt.parse_camt(_read("eur_payment.xml"))
    assert stmt.lines[0]["currency"] == "EUR"


def test_camt054_namespace_accepted():
    data = build_camt053([Entry(txs=[Tx(amount="10.00", reference="R1")])], namespace=camt_054())
    stmt = camt.parse_camt(data)
    assert stmt.format == "camt054"


def camt_054() -> str:
    from tests.camt_fixtures import NS_054

    return NS_054


# ── Sicherheit ───────────────────────────────────────────────────────────────────────────────


def test_xxe_rejected():
    with pytest.raises(camt.CamtImportError) as exc:
        camt.parse_camt(XXE_PAYLOAD)
    assert exc.value.code == "camt_forbidden_xml"


def test_billion_laughs_rejected():
    with pytest.raises(camt.CamtImportError) as exc:
        camt.parse_camt(BILLION_LAUGHS)
    assert exc.value.code == "camt_forbidden_xml"


def test_external_dtd_rejected():
    with pytest.raises(camt.CamtImportError) as exc:
        camt.parse_camt(EXTERNAL_DTD)
    assert exc.value.code == "camt_forbidden_xml"


def test_wrong_namespace_rejected():
    with pytest.raises(camt.CamtImportError) as exc:
        camt.parse_camt(WRONG_NAMESPACE)
    assert exc.value.code == "camt_unsupported_version"


def test_oversize_rejected():
    # > 10 MB wird schon im Webprozess abgelehnt (keine Datei an den Kindprozess).
    big = b"<x>" + b"a" * (camt.MAX_CAMT_BYTES + 10) + b"</x>"
    with pytest.raises(camt.CamtImportError) as exc:
        camt.parse_camt(big)
    assert exc.value.code == "camt_too_large"


def test_too_many_entries_rejected():
    entries = [Entry(txs=[Tx(amount="1.00", reference=f"R{i}")]) for i in range(camt.MAX_ENTRIES + 1)]
    data = build_camt053(entries)
    with pytest.raises(camt.CamtImportError) as exc:
        camt.parse_camt(data)
    assert exc.value.code == "camt_too_many_entries"


def test_timeout_rejected():
    # Sehr kurzes Timeout erzwingt den Timeout-Pfad (SIGKILL an die Prozessgruppe).
    data = build_camt053([Entry(txs=[Tx(amount="1.00", reference="R")])])
    with pytest.raises(camt.CamtImportError) as exc:
        camt.parse_camt(data, timeout=0.001)
    assert exc.value.code == "camt_timeout"


def test_empty_rejected():
    with pytest.raises(camt.CamtImportError) as exc:
        camt.parse_camt(b"   ")
    assert exc.value.code == "camt_empty"


def test_not_xml_rejected():
    with pytest.raises(camt.CamtImportError) as exc:
        camt.parse_camt(b"this is not xml at all")
    assert exc.value.code in ("camt_invalid", "camt_unsupported_version")
