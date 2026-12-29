"""Voll-Ketten-Migrationstest der Finanzkette 1.18 (FX schliesst die Kette).

Nach dem Muster von test_migration_1_13_chain.py: ab dem Stand des letzten Release-Tags
(1660_connector_extraction_level = v1.17.0) mit Finanzdaten im Schema vor F1/F2 fährt der Deploy die
ganze Kette (1700 Kontenrahmen → 1710 Journal → 1730 Buch-Fundament → 1740 Rechnungen → 1750
Beiträge → 1770 Bankauszug → 1780 KI-Finanzzahlen → 1790 Aufbewahrung, dazwischen die nicht-
finanziellen 1720/1760) in EINER Transaktion hoch. Dann wird die Aufbewahrung (1790) gegen echte
Daten geprüft, bis **1700** zurückgebaut und erneut hochgefahren.

Qualitätsregel Finanzen: der Geldkonto-Saldo wird unabhängig in Python nachgerechnet und bleibt über
die ganze Kette (und über Rückbau/erneutes Upgrade) erhalten; die Mandantentrennung bleibt die RLS.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

BASE_REVISION = "1660_connector_extraction_level"
FINANCE_FLOOR = "1700_accounting_chart"
OLD_YEAR = swiss_today().year - 12


def _seed(engine) -> dict:
    """Ein Verein mit Kassenbuch auf dem Stand v1.17.0 (Schema 0860/0880/1190, vor F1/F2)."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('FX Chain', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:t)"), {"t": t})
        acc = conn.execute(text("INSERT INTO finance_account (tenant_id, name, currency_label) VALUES (:t, 'Kasse', 'CHF') RETURNING id"), {"t": t}).scalar_one()

        def cat(key: str) -> int:
            return conn.execute(text("SELECT id FROM ledger_account WHERE tenant_id = :t AND template_key = :k"), {"t": t, "k": key}).scalar_one()

        insert = text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) VALUES (:a, :m, :d, :on, :c)")
        conn.execute(insert, {"a": acc, "m": 100, "d": "Beitrag", "on": date(OLD_YEAR, 3, 1), "c": cat("member_fees")})
        conn.execute(insert, {"a": acc, "m": -20.05, "d": "Material", "on": date(OLD_YEAR, 4, 1), "c": cat("material")})
        conn.execute(insert, {"a": acc, "m": 7, "d": "Spende", "on": swiss_today().replace(month=1, day=4), "c": cat("donations")})
        bal = conn.execute(text("SELECT round(sum(amount) * 100)::bigint FROM finance_transaction WHERE account_id = :a"), {"a": acc}).scalar_one()
    return {"t": t, "acc": acc, "bal": bal}


def _balance(engine, acc: int) -> int:
    with engine.connect() as conn:
        money = conn.execute(text("SELECT id FROM ledger_account WHERE finance_account_id = :x"), {"x": acc}).scalar_one()
        return conn.execute(text("SELECT sum(debit_rappen - credit_rappen) FROM ledger_line WHERE ledger_account_id = :m"), {"m": money}).scalar_one()


def _assert_upgraded(engine, ids: dict) -> None:
    t, acc = ids["t"], ids["acc"]
    expected = round(100 * 100) + round(-20.05 * 100) + round(7 * 100)  # 8695 Rappen
    assert ids["bal"] == expected
    assert _balance(engine, acc) == expected

    with engine.connect() as conn:
        book = conn.execute(text("SELECT id FROM finance_book WHERE tenant_id = :t AND is_default"), {"t": t}).scalar_one()
        # 1790: Pflichtfrist finance_years (10) existiert für den Mandanten (lazy beim ersten Lesen angelegt,
        # hier prüfen wir den Default über eine frisch eingefügte Policy).
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO tenant_retention_policy (tenant_id) VALUES (:t) ON CONFLICT (tenant_id) DO NOTHING"), {"t": t})
        assert conn.execute(text("SELECT finance_years FROM tenant_retention_policy WHERE tenant_id = :t"), {"t": t}).scalar_one() == 10
        # Abgeschlossenes Geschäftsjahr (> 10 Jahre her) + ausgestellte Rechnung darin.
        fy = conn.execute(text(
            "INSERT INTO fiscal_year (tenant_id, book_id, start_date, end_date, label, status, closed_at) "
            "VALUES (:t, :b, :s, :e, :l, 'closed', now()) RETURNING id"),
            {"t": t, "b": book, "s": date(OLD_YEAR, 1, 1), "e": date(OLD_YEAR, 12, 31), "l": str(OLD_YEAR)}).scalar_one()
        inv = conn.execute(text(
            "INSERT INTO invoice (tenant_id, book_id, status, number, number_year, number_seq, recipient_snapshot, creditor_snapshot, "
            "currency, total_rappen, paid_rappen, issue_date, due_date, reference_type) "
            "VALUES (:t, :b, 'issued', :num, :y, 1, '{}'::jsonb, '{}'::jsonb, 'CHF', 5000, 0, :iss, :due, 'NON') RETURNING id"),
            {"t": t, "b": book, "num": f"R{OLD_YEAR}-1", "y": OLD_YEAR, "iss": date(OLD_YEAR, 6, 1), "due": date(OLD_YEAR, 7, 1)}).scalar_one()
        # Fälliges Geschäftsjahr erkennbar (Regel: abgeschlossen, Ende > 10 Jahre her).
        due = conn.execute(text(
            "SELECT count(*) FROM fiscal_year WHERE tenant_id = :t AND status = 'closed' "
            "AND end_date < (CAST(now() AS date) - make_interval(years => 10))"), {"t": t}).scalar_one()
        assert due >= 1

    # 1790-Kern: ausgestellte Rechnung bleibt ohne Freigabe unveränderlich (HX006) ...
    with pytest.raises(Exception):
        with engine.begin() as bad:
            bad.execute(text("DELETE FROM invoice WHERE id = :i"), {"i": inv})
    # ... und lässt sich nur im mandanten-scharf markierten Aufbewahrungslauf löschen.
    with engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.finance_retention_tenant', CAST(:t AS text), true)"), {"t": t})
        conn.execute(text("DELETE FROM invoice WHERE id = :i"), {"i": inv})
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM invoice WHERE id = :i"), {"i": inv}).scalar_one() == 0
        # Journal/Buchungen des Mandanten bleiben (Saldo unverändert).
    assert _balance(engine, acc) == expected
    # Aufgeräumt für den anschliessenden Rückbau (das Jahr löschen wir nicht - es bleibt gültig).


def test_finance_chain_deploy_downgrade_to_1700_and_upgrade_again():
    with deploy_db("fxchain") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        # Rückbau bis zum Anfang der Finanzkette (1700) und erneut hoch - die Kette ist als Block reversibel.
        ok(alembic(url, "downgrade", FINANCE_FLOOR))
        assert version(engine) == FINANCE_FLOOR
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        assert _balance(engine, ids["acc"]) == ids["bal"]
