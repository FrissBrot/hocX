"""Deploy-naher Migrationstest für 2190_finance_open_items (Finanz-Altfehler 1.19).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2 = v1.18.0)
mit Finanz-Altdaten wie in Produktion (doppisches Buch mit im Kassenbuch ausgestellten Rechnungen ohne Debitoren-Buchung,
Altzahlung auf zwei Ertragskonten, Rückbuchung mit Gegenbuchungen, doppische Zahlung «Bank an Debitoren», nicht
eindeutige Zahlung, Kassenbuch-Buch, Gutschrift), dann ``alembic upgrade head`` in EINER Transaktion; danach Rückbau und
erneut Upgrade. Qualitätsregel Finanzen 10: kein Betrag und keine Buchung ändert sich (Fingerabdruck der alten Spalten);
nur Verweise (``booking_ids``) und die Erledigt-Markierung ``opening_due`` kommen dazu.
"""
from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2190_finance_open_items"
_SEED = SeedColumns()


def _tx(conn, cash, book, amount, category, day, description, reversal_of=None):
    return conn.execute(text(
        "INSERT INTO finance_transaction (account_id, book_id, amount, description, transaction_date, category_id, reversal_of_id, "
        "reversal_reason) VALUES (:a, :b, :amt, :d, :day, :c, :r, CASE WHEN CAST(:r AS bigint) IS NULL THEN NULL ELSE 'Storno' END) "
        "RETURNING id"), {"a": cash, "b": book, "amt": amount, "d": description, "day": day, "c": category, "r": reversal_of}).scalar_one()


def _invoice(conn, t, book, number, lines, *, status="issued"):
    snapshot = json.dumps({"name": "Pia Dritt", "street": "Gasse 2", "postal_code": "9400", "town": "Rorschach", "country": "CH"})
    creditor = json.dumps({"name": "Altfehler", "iban": "CH4431999123000889012", "iban_type": "qr_iban"})
    total = sum(a for _acc, a in lines)
    invoice = conn.execute(text(
        "INSERT INTO invoice (tenant_id, book_id, status, recipient_snapshot, creditor_snapshot, currency, total_rappen, paid_rappen, "
        "issue_date, due_date, reference_type) VALUES (:t, :b, 'draft', CAST(:rs AS jsonb), CAST(:cs AS jsonb), 'CHF', :total, 0, "
        ":d, :d, 'NON') RETURNING id"),
        {"t": t, "b": book, "rs": snapshot, "cs": creditor, "total": total, "d": date(swiss_today().year, 1, 10)}).scalar_one()
    for pos, (account, amount) in enumerate(lines, start=1):
        conn.execute(text(
            "INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen, income_account_id) "
            "VALUES (:t, :i, :p, 'Beitrag', 1, :a, :a, :inc)"), {"t": t, "i": invoice, "p": pos, "a": amount, "inc": account})
    conn.execute(text("UPDATE invoice SET status = :s, number = :n WHERE id = :i"), {"s": status, "n": number, "i": invoice})
    return invoice


def _payment(conn, t, invoice, amount, day, tx=None, reversed_payment=None, source="manual"):
    return conn.execute(text(
        "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source, finance_transaction_id, reversed_payment_id) "
        "VALUES (:t, :i, :a, :d, :s, :tx, :r) RETURNING id"),
        {"t": t, "i": invoice, "a": amount, "d": day, "s": source, "tx": tx, "r": reversed_payment}).scalar_one()


def _seed(engine) -> dict:
    year = swiss_today().year
    day = date(year, 2, 1)
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Altfehler Bestand', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method, chart) "
            "VALUES (:t, 'Hauptbuch', 'CHF', true, 'double', 'jugendverein') RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
        fees = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'member_fees'"), {"b": book}).scalar_one()
        donations = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'donations'"), {"b": book}).scalar_one()
        receivables = conn.execute(text(
            "INSERT INTO ledger_account (tenant_id, book_id, kind, number, template_key, is_system) "
            "VALUES (:t, :b, 'asset', '114', 'receivables', true) ON CONFLICT DO NOTHING RETURNING id"), {"t": t, "b": book}).scalar()
        if receivables is None:
            receivables = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'receivables'"), {"b": book}).scalar_one()
        cash = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, book_id, name, currency_label) VALUES (:t, :b, 'Bank', 'CHF') RETURNING id"),
            {"t": t, "b": book}).scalar_one()
        # 1) Altzahlung im Kassenbuch auf zwei Ertragskonten (nur die erste Buchung war verknüpft), dazu eine fremde Buchung
        legacy = _invoice(conn, t, book, f"{year}-0001", [(fees, 6_000), (donations, 4_000)], status="partially_paid")
        tx1 = _tx(conn, cash, book, "30.00", fees, day, f"Zahlung Rechnung {year}-0001")
        tx2 = _tx(conn, cash, book, "20.00", donations, day, f"Zahlung Rechnung {year}-0001")
        foreign = _tx(conn, cash, book, "7.00", fees, day, "Kassenbuch Eintrag")
        legacy_pay = _payment(conn, t, legacy, 5_000, day, tx1)
        conn.execute(text("UPDATE invoice SET paid_rappen = 5000 WHERE id = :i"), {"i": legacy})
        # 2) Altzahlung + Rückbuchung (Bankabgleich «Rückgängig»: Gegenbuchungen beider Buchungen)
        undone = _invoice(conn, t, book, f"{year}-0002", [(fees, 3_000), (donations, 1_000)])
        u1 = _tx(conn, cash, book, "15.00", fees, day, f"Zahlung Rechnung {year}-0002")
        u2 = _tx(conn, cash, book, "5.00", donations, day, f"Zahlung Rechnung {year}-0002")
        undone_pay = _payment(conn, t, undone, 2_000, day, u1, source="bank")
        m1 = _tx(conn, cash, book, "-15.00", fees, date(year, 2, 2), f"Zahlung Rechnung {year}-0002", reversal_of=u1)
        m2 = _tx(conn, cash, book, "-5.00", donations, date(year, 2, 2), f"Zahlung Rechnung {year}-0002", reversal_of=u2)
        undone_rev = _payment(conn, t, undone, -2_000, date(year, 2, 2), reversed_payment=undone_pay, source="bank")
        # 3) doppische Zahlung «Bank an Debitoren» auf eine Rechnung ohne Ausstellungsbuchung (Altfehler 1)
        dbl = _invoice(conn, t, book, f"{year}-0003", [(fees, 2_500)], status="partially_paid")
        d1 = _tx(conn, cash, book, "10.00", receivables, day, f"Zahlung Rechnung {year}-0003")
        dbl_pay = _payment(conn, t, dbl, 1_000, day, d1)
        conn.execute(text("UPDATE invoice SET paid_rappen = 1000 WHERE id = :i"), {"i": dbl})
        # 4) nicht eindeutig (Summe passt nicht): bleibt ohne booking_ids
        odd = _invoice(conn, t, book, f"{year}-0004", [(fees, 900), (donations, 100)], status="partially_paid")
        o1 = _tx(conn, cash, book, "4.00", fees, day, f"Zahlung Rechnung {year}-0004")
        odd_pay = _payment(conn, t, odd, 700, day, o1)
        conn.execute(text("UPDATE invoice SET paid_rappen = 700 WHERE id = :i"), {"i": odd})
        # 5) Gutschrift (keine Kassenbuch-Buchung)
        credit = _payment(conn, t, dbl, 500, day, source="credit")
        conn.execute(text("UPDATE invoice SET paid_rappen = 1500 WHERE id = :i"), {"i": dbl})
        # 6) zweites Buch im Kassenbuch: keine Markierung
        cashbook = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method) VALUES (:t, 'Leiterkasse', 'CHF', false, 'cashbook') "
            "RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": cashbook})
        fees2 = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'member_fees'"), {"b": cashbook}).scalar_one()
        _invoice(conn, t, cashbook, f"{year}-0101", [(fees2, 1_000)])
    ids = {"t": t, "book": book, "cashbook": cashbook, "cash": cash, "legacy_pay": legacy_pay, "tx1": tx1, "tx2": tx2,
           "foreign": foreign, "undone_pay": undone_pay, "u1": u1, "u2": u2, "undone_rev": undone_rev, "m1": m1, "m2": m2,
           "dbl_pay": dbl_pay, "d1": d1, "odd_pay": odd_pay, "credit": credit}
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


def _fingerprint(engine, ids: dict) -> dict:
    p = {"t": ids["t"], "cash": ids["cash"]}
    with engine.connect() as conn:
        rows = {
            table: _SEED.row_hash(conn, table, sql, p)
            for table, sql in (
                ("invoice", "SELECT * FROM invoice WHERE tenant_id = :t"),
                ("invoice_line", "SELECT * FROM invoice_line WHERE tenant_id = :t"),
                ("invoice_payment", "SELECT * FROM invoice_payment WHERE tenant_id = :t"),
                ("finance_transaction", "SELECT * FROM finance_transaction WHERE account_id = :cash"),
                ("finance_book", "SELECT * FROM finance_book WHERE tenant_id = :t"),
                ("ledger_line", "SELECT * FROM ledger_line WHERE tenant_id = :t"),
            )
        }
        totals = conn.execute(text("SELECT sum(total_rappen), sum(paid_rappen) FROM invoice WHERE tenant_id = :t"), p).one()
    return {**rows, "totals": tuple(int(v) for v in totals)}


def _assert_upgraded(engine, ids: dict) -> None:
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    with engine.connect() as conn:
        booking = dict(conn.execute(text("SELECT id, booking_ids FROM invoice_payment WHERE tenant_id = :t"), {"t": ids["t"]}).all())
        due = dict(conn.execute(text("SELECT id, opening_due FROM finance_book WHERE tenant_id = :t"), {"t": ids["t"]}).all())
        assert conn.execute(text("SELECT count(*) FROM invoice WHERE tenant_id = :t AND (opening_entry_id IS NOT NULL "
                                 "OR cancel_entry_id IS NOT NULL)"), {"t": ids["t"]}).scalar_one() == 0
    assert booking[ids["legacy_pay"]] == [ids["tx1"], ids["tx2"]]  # fremde Buchung nicht eingesammelt
    assert booking[ids["undone_pay"]] == [ids["u1"], ids["u2"]]
    assert booking[ids["undone_rev"]] == [ids["m1"], ids["m2"]]
    assert booking[ids["dbl_pay"]] == [ids["d1"]]
    assert booking[ids["odd_pay"]] is None and booking[ids["credit"]] is None
    assert due == {ids["book"]: True, ids["cashbook"]: False}
    # booking_ids einmal gesetzt fest; Altbestand ohne Zuordnung darf (einmal) nachgetragen werden
    with pytest.raises(Exception, match="invoice_payment_split_immutable"):
        with engine.begin() as bad:
            bad.execute(text("UPDATE invoice_payment SET booking_ids = '{}' WHERE id = :p"), {"p": ids["legacy_pay"]})
    with engine.begin() as conn:
        conn.execute(text("SAVEPOINT s"))
        conn.execute(text("UPDATE invoice_payment SET booking_ids = ARRAY[:x]::bigint[] WHERE id = :p"),
                     {"p": ids["odd_pay"], "x": ids["foreign"]})
        conn.execute(text("ROLLBACK TO SAVEPOINT s"))


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2190") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        assert _fingerprint(engine, ids) == ids["fingerprint"]
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
