"""Deploy-naher Migrationstest für 1730_finance_book (Buch-Fundament, FB).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags
(1660_connector_extraction_level = v1.17.0) mit Finanzdaten im Schema vor F1/F2, dann ``alembic
upgrade head`` in EINER Transaktion über 1700 → 1710 → 1720 → 1730; danach Rückbau und erneut
Upgrade. Prüft: genau ein Standard-Buch «Hauptbuch» je Verein, ``book_id`` auf allen berührten
Tabellen, Saldo je Geldkonto vorher = nachher (unabhängig in Python nachgerechnet), Eindeutigkeit
und Jahressperre je Buch, Spiegel je Buch, Mandantentrennung, Audit, Rückbau-Datenverlustsperre.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

BASE_REVISION = "1660_connector_extraction_level"
REVISION = "1730_finance_book"


def _seed(engine) -> dict:
    """Zwei Vereine mit Kassenbuch auf dem Stand v1.17.0 (Schema 0860/0880/1190, vor F1/F2):
    Geldkonto, Kategorien (ensure_chart je Mandant), Buchungen im Vor- und im laufenden Jahr, Storno,
    abgeschlossenes Vorjahr mit Schnappschuss. Verein B führt eine andere Währung (EUR)."""
    year = swiss_today().year
    with engine.begin() as conn:
        a = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('FB Org A', 'CHF') RETURNING id")).scalar_one()
        b = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('FB Org B', 'EUR') RETURNING id")).scalar_one()
        for t in (a, b):
            conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
            conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:t)"), {"t": t})
        acc_a = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, name, currency_label) VALUES (:t, 'Kasse', 'CHF') RETURNING id"),
            {"t": a}).scalar_one()
        acc_b = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, name, currency_label) VALUES (:t, 'Kasse B', 'EUR') RETURNING id"),
            {"t": b}).scalar_one()

        def cat(tenant: int, key: str) -> int:
            return conn.execute(text(
                "SELECT id FROM ledger_account WHERE tenant_id = :t AND template_key = :k"), {"t": tenant, "k": key}).scalar_one()

        insert = text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id, reversal_of_id, reversal_reason) "
            "VALUES (:a, :amount, :d, :on, :c, :r, :reason) RETURNING id")
        # Verein A: unabhängig in Python nachgerechnet (siehe expected_a)
        conn.execute(insert, {"a": acc_a, "amount": 100, "d": "Beitrag", "on": date(year - 1, 3, 1), "c": cat(a, "member_fees"), "r": None, "reason": None})
        conn.execute(insert, {"a": acc_a, "amount": 12.50, "d": "Busse", "on": date(year - 1, 4, 1), "c": cat(a, "fines"), "r": None, "reason": None})
        spent = conn.execute(insert, {"a": acc_a, "amount": -20.05, "d": "Material", "on": date(year, 1, 2), "c": cat(a, "material"), "r": None, "reason": None}).scalar_one()
        conn.execute(insert, {"a": acc_a, "amount": 20.05, "d": "Storno", "on": date(year, 1, 3), "c": cat(a, "material"), "r": spent, "reason": "Fehlbuchung"})
        conn.execute(insert, {"a": acc_a, "amount": 7, "d": "Spende", "on": date(year, 1, 4), "c": cat(a, "donations"), "r": None, "reason": None})
        # Verein B: eine Buchung, andere Währung
        conn.execute(insert, {"a": acc_b, "amount": 50, "d": "Beitrag B", "on": date(year, 2, 1), "c": cat(b, "member_fees"), "r": None, "reason": None})
        # Abgeschlossenes Vorjahr bei A (mit Schnappschuss)
        fiscal_a = conn.execute(text(
            "INSERT INTO fiscal_year (tenant_id, start_date, end_date, label, status) VALUES (:t, :s, :e, :l, 'open') RETURNING id"),
            {"t": a, "s": date(year - 1, 1, 1), "e": date(year - 1, 12, 31), "l": str(year - 1)}).scalar_one()
        conn.execute(text(
            "UPDATE fiscal_year SET status = 'closed', closed_at = now(), account_snapshot = public.hocx_fiscal_year_snapshot(id) WHERE id = :y"),
            {"y": fiscal_a})
        bal_a = conn.execute(text("SELECT round(sum(amount) * 100)::bigint FROM finance_transaction WHERE account_id = :a"), {"a": acc_a}).scalar_one()
        bal_b = conn.execute(text("SELECT round(sum(amount) * 100)::bigint FROM finance_transaction WHERE account_id = :a"), {"a": acc_b}).scalar_one()
    return {"a": a, "b": b, "acc_a": acc_a, "acc_b": acc_b, "bal_a": bal_a, "bal_b": bal_b, "year": year, "fiscal_a": fiscal_a}


def _default_book(conn, tenant_id: int) -> int:
    return conn.execute(text("SELECT id FROM finance_book WHERE tenant_id = :t AND is_default"), {"t": tenant_id}).scalar_one()


def _assert_upgraded(engine, ids: dict) -> None:
    a, b, acc_a, acc_b, year = ids["a"], ids["b"], ids["acc_a"], ids["acc_b"], ids["year"]
    # Unabhängige Referenz-Nachrechnung des A-Saldos (Rappen-Ganzzahlen, nicht aus der DB-Summe):
    expected_a = round(100 * 100) + round(12.50 * 100) + round(-20.05 * 100) + round(20.05 * 100) + round(7 * 100)
    assert expected_a == 11950
    with engine.begin() as conn:
        # Genau ein Standard-Buch «Hauptbuch» je Verein mit Finanzdaten
        for t, currency in ((a, "CHF"), (b, "EUR")):
            rows = conn.execute(text(
                "SELECT name, method, chart, currency, is_default FROM finance_book WHERE tenant_id = :t"), {"t": t}).all()
            assert len(rows) == 1, rows
            name, method, chart, cur, is_default = rows[0]
            assert name == "Hauptbuch" and method == "cashbook" and chart is None and cur == currency and is_default
        book_a, book_b = _default_book(conn, a), _default_book(conn, b)
        assert book_a != book_b

        # book_id auf allen berührten Tabellen = Standard-Buch des jeweiligen Vereins
        assert conn.execute(text("SELECT book_id FROM finance_account WHERE id = :x"), {"x": acc_a}).scalar() == book_a
        assert conn.execute(text("SELECT bool_and(book_id = :bk) FROM finance_transaction WHERE account_id = :a"), {"bk": book_a, "a": acc_a}).scalar()
        assert conn.execute(text("SELECT bool_and(book_id = :bk) FROM ledger_account WHERE tenant_id = :t"), {"bk": book_a, "t": a}).scalar()
        assert conn.execute(text("SELECT bool_and(book_id = :bk) FROM ledger_entry WHERE tenant_id = :t"), {"bk": book_a, "t": a}).scalar()
        assert conn.execute(text("SELECT bool_and(book_id = :bk) FROM ledger_line WHERE tenant_id = :t"), {"bk": book_a, "t": a}).scalar()
        assert conn.execute(text("SELECT bool_and(book_id = :bk) FROM fiscal_year WHERE tenant_id = :t"), {"bk": book_a, "t": a}).scalar()

        # Saldo je Geldkonto im Hauptbuch unverändert = Summe der einfachen Buchungen = Python-Referenz
        money_a = conn.execute(text("SELECT id FROM ledger_account WHERE finance_account_id = :x"), {"x": acc_a}).scalar_one()
        ledger_a = conn.execute(text("SELECT sum(debit_rappen - credit_rappen) FROM ledger_line WHERE ledger_account_id = :m"), {"m": money_a}).scalar_one()
        assert ledger_a == ids["bal_a"] == expected_a
        money_b = conn.execute(text("SELECT id FROM ledger_account WHERE finance_account_id = :x"), {"x": acc_b}).scalar_one()
        ledger_b = conn.execute(text("SELECT sum(debit_rappen - credit_rappen) FROM ledger_line WHERE ledger_account_id = :m"), {"m": money_b}).scalar_one()
        assert ledger_b == ids["bal_b"] == 5000

        # Jede Buchung je Währung ausgeglichen
        assert conn.execute(text(
            "SELECT count(*) FROM (SELECT entry_id FROM ledger_line GROUP BY entry_id, currency "
            "HAVING sum(debit_rappen) <> sum(credit_rappen)) x")).scalar() == 0

        # Abgeschlossenes Jahr behält Buch-Bezug und Schnappschuss; HX001 je Buch
        assert conn.execute(text("SELECT book_id FROM fiscal_year WHERE id = :y"), {"y": ids["fiscal_a"]}).scalar() == book_a
        assert conn.execute(text("SELECT jsonb_array_length(account_snapshot) FROM fiscal_year WHERE id = :y"), {"y": ids["fiscal_a"]}).scalar() > 0
        conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        with pytest.raises(Exception) as exc:
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                    "VALUES (:a, 5, 'alt', :on, :c)"),
                    {"a": acc_a, "on": date(year - 1, 6, 1), "c": conn.execute(text(
                        "SELECT id FROM ledger_account WHERE book_id = :bk AND template_key = 'member_fees'"), {"bk": book_a}).scalar_one()})
        assert "fiscal_year_closed" in str(exc.value)

        # Spiegel je Buch: neue einfache Buchung im offenen Jahr erzeugt ausgeglichene Zeilen mit book_id = book_a
        tx = conn.execute(text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
            "VALUES (:a, 30, 'Test', :on, :c) RETURNING id"),
            {"a": acc_a, "on": date(year, 3, 1), "c": conn.execute(text(
                "SELECT id FROM ledger_account WHERE book_id = :bk AND template_key = 'donations'"), {"bk": book_a}).scalar_one()}).scalar_one()
        new_lines = conn.execute(text(
            "SELECT l.book_id, l.debit_rappen, l.credit_rappen FROM ledger_line l JOIN ledger_entry e ON e.id = l.entry_id "
            "WHERE e.finance_transaction_id = :tx"), {"tx": tx}).all()
        assert len(new_lines) == 2 and all(row[0] == book_a for row in new_lines)
        assert sum(row[1] - row[2] for row in new_lines) == 0

        # Eindeutigkeit je Buch: ein zweites Buch darf dieselbe Kontonummer führen; im selben Buch nicht
        book2 = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, method, currency) VALUES (:t, 'Leiterkasse', 'cashbook', 'CHF') RETURNING id"),
            {"t": a}).scalar_one()
        existing_410 = conn.execute(text(
            "SELECT id FROM ledger_account WHERE book_id = :bk AND number = '410'"), {"bk": book_a}).scalar_one()
        # gleiche Nummer in anderem Buch: erlaubt
        acc2 = conn.execute(text(
            "INSERT INTO ledger_account (tenant_id, book_id, kind, number, name) VALUES (:t, :bk, 'income', '410', 'Beiträge 2') RETURNING id"),
            {"t": a, "bk": book2}).scalar_one()
        # gleiche Nummer im selben Buch: abgelehnt
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO ledger_account (tenant_id, book_id, kind, number, name) VALUES (:t, :bk, 'income', '410', 'Doppelt')"),
                    {"t": a, "bk": book_a})
        assert existing_410 is not None

        # Fremdes Buch als Gegenkonto wird abgewiesen (HX002): Buchung in book_a mit Kategorie aus book2
        with pytest.raises(Exception) as exc2:
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                    "VALUES (:a, 9, 'Fremd', :on, :c)"), {"a": acc_a, "on": date(year, 3, 2), "c": acc2})
        assert "ledger_category_invalid" in str(exc2.value) or "HX002" in str(exc2.value)

        # Audit je Verein (audit_log ist append-only; nach downgrade+erneutem upgrade ≥ 1 Eintrag).
        for t in (a, b):
            assert conn.execute(text(
                "SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'finance.default_book_created'"), {"t": t}).scalar() >= 1

        # Aufräumen der Testdaten, damit Rückbau (nur ein Buch je Verein) und erneutes Upgrade dieselben Daten sehen
        conn.execute(text("DELETE FROM finance_transaction WHERE id = :tx"), {"tx": tx})
        conn.execute(text("DELETE FROM ledger_account WHERE id = :x"), {"x": acc2})
        conn.execute(text("DELETE FROM finance_book WHERE id = :x"), {"x": book2})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1730") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        # Rückbau (nur Standard-Bücher vorhanden: Datenverlustsperre greift nicht) und erneut hoch
        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.begin() as conn:
            assert conn.execute(text("SELECT to_regclass('public.finance_book')")).scalar() is None
            assert conn.execute(text(
                "SELECT count(*) FROM information_schema.columns WHERE table_name = 'finance_account' AND column_name = 'book_id'")).scalar() == 0
            # Saldo nach dem Rückbau unverändert (mandantenweit wie vor FB)
            assert conn.execute(text(
                "SELECT round(sum(amount) * 100)::bigint FROM finance_transaction WHERE account_id = :a"), {"a": ids["acc_a"]}).scalar() == ids["bal_a"]
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
