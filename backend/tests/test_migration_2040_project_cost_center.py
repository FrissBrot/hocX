"""Deploy-naher Migrationstest für 2040_project_cost_center (Projekt als Kostenstelle, 1.19 P3).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (v1.17.0,
``1660_connector_extraction_level``) mit einem Verein, dann ``alembic upgrade head`` in EINER Transaktion. Weil es
Projekte erst ab 2000 gibt, folgt ein zweiter Schritt direkt vor dieser Migration (``2020_partner_payer_link``):
realistische Finanz-Altdaten in ALLEN berührten Tabellen (einfache Buchungen in einem abgeschlossenen und einem
offenen Jahr, Storno, Journalbuchung mit Termin-Kostenstelle und Geldkonto-Buchung, Rechnungen im Entwurf und
ausgestellt, ein Projekt mit Termin), dann ``upgrade head``, Rückbau und erneut Upgrade.

Qualitätsregel Finanzen 10: Fingerabdruck (Hash über alle alten Spalten jeder Buchung, Hauptbuch-Buchung und -Zeile,
Rechnung und Position) sowie Salden je Geldkonto und Summen je Konto bleiben über Upgrade, Rückbau und erneutes
Upgrade identisch; die neuen Spalten sind bei Altdaten leer. Danach greifen die neuen Regeln auf den Altdaten
(Jahressperre, Journal, Mandant, Löschsperre).
"""
from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

BASE_REVISION = "1660_connector_extraction_level"
BEFORE = "2020_partner_payer_link"
REVISION = "2040_project_cost_center"


def _seed_release(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('P3 Release', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
    return {"release_tenant": t}


def _seed_finance(engine) -> dict:
    year = swiss_today().year
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('P3 Altdaten', 'CHF') RETURNING id")).scalar_one()
        other = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('P3 Fremd', 'CHF') RETURNING id")).scalar_one()
        for tenant_id in (t, other):
            conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": tenant_id})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method, chart) "
            "VALUES (:t, 'Hauptbuch', 'CHF', true, 'double', 'jugendverein') RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
        cash = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, book_id, name, currency_label) VALUES (:t, :b, 'Kasse', 'CHF') RETURNING id"),
            {"t": t, "b": book}).scalar_one()

        def cat(key: str) -> int:
            return conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = :k"), {"b": book, "k": key}).scalar_one()

        project_type = conn.execute(text("SELECT id FROM project_type WHERE tenant_id = :t ORDER BY id LIMIT 1"), {"t": t}).scalar_one()
        project = conn.execute(text(
            "INSERT INTO project (tenant_id, title, project_type_id, status) VALUES (:t, 'Sommerlager', :pt, 'active') RETURNING id"),
            {"t": t, "pt": project_type}).scalar_one()
        other_type = conn.execute(text("SELECT id FROM project_type WHERE tenant_id = :t ORDER BY id LIMIT 1"), {"t": other}).scalar_one()
        foreign_project = conn.execute(text(
            "INSERT INTO project (tenant_id, title, project_type_id, status) VALUES (:t, 'Fremd', :pt, 'active') RETURNING id"),
            {"t": other, "pt": other_type}).scalar_one()
        event = conn.execute(text(
            "INSERT INTO event (tenant_id, title, event_date, event_category_id, project_id) VALUES (:t, 'Lagertag', :d, 1, :p) RETURNING id"),
            {"t": t, "d": date(year, 7, 1), "p": project}).scalar_one()

        insert = text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id, event_id, reversal_of_id, reversal_reason) "
            "VALUES (:a, :amount, :d, :on, :c, :e, :r, :reason) RETURNING id")
        old = conn.execute(insert, {"a": cash, "amount": 1200, "d": "Beitrag", "on": date(year - 1, 3, 1), "c": cat("member_fees"),
                                    "e": None, "r": None, "reason": None}).scalar_one()
        conn.execute(insert, {"a": cash, "amount": -80.35, "d": "Material", "on": date(year - 1, 5, 1), "c": cat("material"),
                              "e": None, "r": None, "reason": None})
        spent = conn.execute(insert, {"a": cash, "amount": -250.05, "d": "Zelt", "on": date(year, 1, 2), "c": cat("material"),
                                      "e": event, "r": None, "reason": None}).scalar_one()
        conn.execute(insert, {"a": cash, "amount": 250.05, "d": "Storno", "on": date(year, 1, 3), "c": cat("material"),
                              "e": event, "r": spent, "reason": "Fehlbuchung"})
        open_tx = conn.execute(insert, {"a": cash, "amount": -19.95, "d": "Verpflegung", "on": date(year, 1, 4), "c": cat("bank_fees"),
                                        "e": event, "r": None, "reason": None}).scalar_one()
        # Journalbuchung: Aufwand mit Termin-Kostenstelle gegen das Geldkonto, plus die Geldkonto-Buchung (Kassenbuch-Saldo)
        money = conn.execute(text("SELECT public.hocx_ledger_money_account(:a, :b)"), {"a": cash, "b": book}).scalar_one()
        entry = conn.execute(text(
            "INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) VALUES (:t, :b, :d, 'Material', 'journal') RETURNING id"),
            {"t": t, "b": book, "d": date(year, 2, 1)}).scalar_one()
        for account, debit, credit, ev in ((cat("material"), 4000, 0, event), (money, 0, 4000, None)):
            conn.execute(text(
                "INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency, event_id) "
                "VALUES (:t, :b, :e, :a, :d, :c, 'CHF', :ev)"), {"t": t, "b": book, "e": entry, "a": account, "d": debit, "c": credit, "ev": ev})
        journal_tx = conn.execute(text(
            "INSERT INTO finance_transaction (account_id, book_id, amount, description, transaction_date, journal_entry_id) "
            "VALUES (:a, :b, -40, 'Material', :d, :e) RETURNING id"), {"a": cash, "b": book, "d": date(year, 2, 1), "e": entry}).scalar_one()
        # Vorjahr abschliessen (Schnappschuss)
        fy_old = conn.execute(text(
            "INSERT INTO fiscal_year (tenant_id, book_id, start_date, end_date, label, status) VALUES (:t, :b, :s, :e, :l, 'open') RETURNING id"),
            {"t": t, "b": book, "s": date(year - 1, 1, 1), "e": date(year - 1, 12, 31), "l": str(year - 1)}).scalar_one()
        conn.execute(text(
            "UPDATE fiscal_year SET status = 'closed', closed_at = now(), account_snapshot = public.hocx_fiscal_year_snapshot(id) WHERE id = :y"),
            {"y": fy_old})
        conn.execute(text(
            "INSERT INTO fiscal_year (tenant_id, book_id, start_date, end_date, label, status) VALUES (:t, :b, :s, :e, :l, 'open')"),
            {"t": t, "b": book, "s": date(year, 1, 1), "e": date(year, 12, 31), "l": str(year)})
        # Rechnungen: Entwurf und ausgestellt (Spalten project_id aus 1990, leer)
        snapshot = json.dumps({"name": "Pia Dritt", "street": "Gasse 2", "postal_code": "9400", "town": "Rorschach", "country": "CH", "has_address": True})
        creditor = json.dumps({"name": "P3 Altdaten", "iban": "CH4431999123000889012", "iban_type": "qr_iban"})
        invoices = []
        for status, total in (("draft", 1500), ("issued", 19975)):
            invoice = conn.execute(text(
                "INSERT INTO invoice (tenant_id, book_id, status, recipient_snapshot, creditor_snapshot, currency, total_rappen, paid_rappen, "
                "issue_date, due_date, reference_type, message) VALUES (:t, :b, 'draft', CAST(:rs AS jsonb), CAST(:cs AS jsonb), 'CHF', :total, 0, "
                ":iss, :due, 'NON', 'Lager') RETURNING id"),
                {"t": t, "b": book, "rs": snapshot, "cs": creditor, "total": total, "iss": date(year, 1, 15), "due": date(year, 2, 14)}).scalar_one()
            conn.execute(text(
                "INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen) "
                "VALUES (:t, :i, 1, 'Lagerbeitrag', 1, :a, :a)"), {"t": t, "i": invoice, "a": total})
            if status == "issued":
                conn.execute(text("UPDATE invoice SET status = 'issued', number = :n WHERE id = :i"), {"n": f"{year}-0001", "i": invoice})
            invoices.append(invoice)
    ids = {"t": t, "other": other, "book": book, "cash": cash, "project": project, "foreign_project": foreign_project, "event": event,
           "old_tx": old, "open_tx": open_tx, "journal_tx": journal_tx, "entry": entry, "invoices": invoices}
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


_SEED = SeedColumns()  # Spalten beim Seed festhalten (spätere Migrationen ergänzen Spalten, z. B. 2050 MWST)


def _hash(conn, table: str, sql: str, params: dict) -> str | None:
    return _SEED.row_hash(conn, table, sql, params, ("project_id",))


def _fingerprint(engine, ids: dict) -> dict:
    p = {"t": ids["t"], "cash": ids["cash"]}
    with engine.connect() as conn:
        rows = {
            "transactions": _hash(conn, "finance_transaction", "SELECT * FROM finance_transaction WHERE account_id = :cash", p),
            "entries": _hash(conn, "ledger_entry", "SELECT * FROM ledger_entry WHERE tenant_id = :t", p),
            "lines": _hash(conn, "ledger_line", "SELECT * FROM ledger_line WHERE tenant_id = :t", p),
            "invoices": _hash(conn, "invoice", "SELECT * FROM invoice WHERE tenant_id = :t", p),
            "invoice_lines": _hash(conn, "invoice_line", "SELECT * FROM invoice_line WHERE tenant_id = :t", p),
        }
        per_account = conn.execute(text(
            "SELECT ledger_account_id, sum(debit_rappen), sum(credit_rappen) FROM ledger_line WHERE tenant_id = :t "
            "GROUP BY ledger_account_id ORDER BY ledger_account_id"), p).all()
        cash_balance = conn.execute(text("SELECT round(sum(amount) * 100)::bigint FROM finance_transaction WHERE account_id = :cash"), p).scalar_one()
    return {**rows, "per_account": [tuple(int(v) for v in row) for row in per_account], "cash_balance": int(cash_balance)}


def _rejects(engine, sql: str, params: dict, marker: str) -> None:
    with pytest.raises(Exception, match=marker):
        with engine.begin() as bad:
            bad.execute(text(sql), params)
            bad.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def _assert_upgraded(engine, ids: dict) -> None:
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    # Unabhängige Nachrechnung des Kassensaldos aus den Saat-Werten (Rappen): 1200 - 80.35 - 250.05 + 250.05 - 19.95 - 40
    assert ids["fingerprint"]["cash_balance"] == 120_000 - 8_035 - 25_005 + 25_005 - 1_995 - 4_000 == 105_970
    assert all(ids["fingerprint"][key] for key in ("transactions", "entries", "lines", "invoices", "invoice_lines"))
    with engine.connect() as conn:
        for table, where in (("finance_transaction", "account_id = :cash"), ("ledger_line", "tenant_id = :t"),
                             ("invoice", "tenant_id = :t"), ("invoice_line", "tenant_id = :t")):
            assert conn.execute(text(f"SELECT count(*) FROM {table} WHERE {where} AND project_id IS NOT NULL"),  # sql-ok: feste Namen
                                {"t": ids["t"], "cash": ids["cash"]}).scalar_one() == 0, table
        for name in ("fk_ledger_line_project", "fk_invoice_project", "fk_invoice_line_project"):
            assert conn.execute(text("SELECT count(*) FROM pg_constraint WHERE conname = :n"), {"n": name}).scalar_one() == 1, name
        for function in ("hocx_finance_tx_project", "hocx_ledger_line_project"):
            assert conn.execute(text("SELECT has_function_privilege('public', p.oid, 'EXECUTE') FROM pg_proc p WHERE p.proname = :f"),
                                {"f": function}).scalar_one() is False
    # Neue Regeln auf den Altdaten
    p = {"p": ids["project"], "fp": ids["foreign_project"]}
    _rejects(engine, "UPDATE finance_transaction SET project_id = :p WHERE id = :x", {**p, "x": ids["old_tx"]}, "fiscal_year_closed")
    _rejects(engine, "UPDATE finance_transaction SET project_id = :p WHERE id = :x", {**p, "x": ids["journal_tx"]}, "finance_tx_journal_locked")
    _rejects(engine, "UPDATE finance_transaction SET project_id = :fp WHERE id = :x", {**p, "x": ids["open_tx"]}, "finance_tx_project_tenant")
    _rejects(engine, "UPDATE invoice SET project_id = :p WHERE id = :x", {**p, "x": ids["invoices"][1]}, "invoice_immutable")
    _rejects(engine, "UPDATE ledger_line SET project_id = :fp WHERE entry_id = :x", {**p, "x": ids["entry"]}, "fk_ledger_line_project")
    # Offenes Jahr: Projekt an einer einfachen Buchung zuordnen ist eine reine Verknüpfung (Hauptbuch unverändert)
    with engine.begin() as conn:
        conn.execute(text("UPDATE finance_transaction SET project_id = :p WHERE id = :x"), {**p, "x": ids["open_tx"]})
        conn.execute(text("UPDATE invoice SET project_id = :p WHERE id = :x"), {**p, "x": ids["invoices"][0]})
    assert _fingerprint(engine, ids)["per_account"] == ids["fingerprint"]["per_account"]
    # Projekt mit Buchung lässt sich nicht löschen (FK ohne SET NULL)
    _rejects(engine, "DELETE FROM project WHERE id = :p", p, "violates foreign key")
    with engine.begin() as conn:
        conn.execute(text("UPDATE finance_transaction SET project_id = NULL WHERE id = :x"), {"x": ids["open_tx"]})
        conn.execute(text("UPDATE invoice SET project_id = NULL WHERE id = :x"), {"x": ids["invoices"][0]})
    assert _fingerprint(engine, ids) == ids["fingerprint"]


def test_deploy_upgrade_from_last_release_with_finance_data_downgrade_and_upgrade_again():
    with deploy_db("p3") as (url, engine):
        head = version(engine)
        release = deploy_upgrade(url, engine, BASE_REVISION, _seed_release)
        assert version(engine) == head and release["release_tenant"]

        ids = deploy_upgrade(url, engine, BEFORE, _seed_finance)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BEFORE))
        assert version(engine) == BEFORE
        assert _fingerprint(engine, ids) == ids["fingerprint"]
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
