"""Deploy-naher Migrationstest für 1990_invoice_partner (Rechnung an Geschäftspartner, 1.19 GP3).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (v1.17.0,
``1660_connector_extraction_level``) mit einem Verein, dann ``alembic upgrade head`` in EINER Transaktion.
Weil es Rechnungen erst ab 1740 gibt, folgt ein zweiter Schritt direkt vor dieser Migration
(``1980_document_image_crop``): realistische Altdaten in ALLEN berührten Tabellen (Rechnungen im Entwurf/ausgestellt/
teilbezahlt/bezahlt/storniert, Positionen, Zahlungen, Beitragslauf, Mitglied, Geschäftspartner), dann
``upgrade head``, Rückbau und erneut Upgrade.

Qualitätsregel Finanzen 10: Nachweis «Summen/Hashes vorher = nachher» - ein Hash über alle alten Spalten
jeder Rechnung, Position, Zahlung und Zustellung sowie die Summen (Total, bezahlt, offen, Zahlungen) bleiben über Upgrade,
Rückbau und erneutes Upgrade identisch; die neuen Spalten sind bei Altdaten leer.
"""
from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.17.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1660_connector_extraction_level"
BEFORE = "1980_document_image_crop"
REVISION = "1990_invoice_partner"

# Neue Spalten dieser Migration: aus dem Fingerabdruck entfernt, alles andere (jede alte Spalte) bleibt drin
_NEW_INVOICE_COLUMNS = ("partner_id", "subject_user_id", "dues_run_id", "project_id")
_NEW_LINE_COLUMNS = ("project_id",)


def _seed_release(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('GP3 Release', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
    return {"release_tenant": t}


def _seed_finance(engine) -> dict:
    """Altdaten auf dem Stand direkt vor der Migration (Schema 1740-1960)."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('GP3 Altdaten', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method) VALUES (:t, 'Hauptbuch', 'CHF', true, 'cashbook') RETURNING id"
        ), {"t": t}).scalar_one()
        member = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, first_name, last_name, login_enabled) "
            "VALUES (:t, 'Mia Muster', 'Mia', 'Muster', false) RETURNING id"
        ), {"t": t}).scalar_one()
        payer = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, first_name, last_name, login_enabled) "
            "VALUES (:t, 'Paul Zahler', 'Paul', 'Zahler', false) RETURNING id"
        ), {"t": t}).scalar_one()
        partner = conn.execute(text(
            "INSERT INTO business_partner (tenant_id, kind, member_user_id) VALUES (:t, 'person', :u) RETURNING id"
        ), {"t": t, "u": payer}).scalar_one()
        fy = conn.execute(text(
            "INSERT INTO fiscal_year (tenant_id, book_id, start_date, end_date, label, status) "
            "VALUES (:t, :b, :s, :e, :l, 'open') RETURNING id"
        ), {"t": t, "b": book, "s": date(swiss_today().year, 1, 1), "e": date(swiss_today().year, 12, 31), "l": str(swiss_today().year)}).scalar_one()
        run = conn.execute(text(
            "INSERT INTO dues_run (tenant_id, book_id, fiscal_year_id, title, status) VALUES (:t, :b, :f, 'Beitrag', 'draft') RETURNING id"
        ), {"t": t, "b": book, "f": fy}).scalar_one()

        snapshot_member = json.dumps({"name": "Mia Muster", "street": "Weg 1", "postal_code": "3000", "town": "Bern", "country": "CH", "has_address": True})
        snapshot_third = json.dumps({"name": "Pia Dritt", "street": "Gasse 2", "postal_code": "9400", "town": "Rorschach", "country": "CH", "has_address": True})
        creditor = json.dumps({"name": "GP3 Altdaten", "iban": "CH4431999123000889012", "iban_type": "qr_iban"})
        invoices = []
        # (Status, Empfänger, Total, bezahlt, Nummer)
        for seq, (status, user, total, paid) in enumerate((
            ("draft", member, 1500, 0), ("issued", member, 194975, 0), ("partially_paid", None, 10000, 2505),
            ("paid", member, 4000, 4000), ("cancelled", None, 700, 0), ("credited", member, 900, 900),
        ), start=1):
            number = None if status == "draft" else f"2027-{seq:04d}"
            invoice = conn.execute(text(
                "INSERT INTO invoice (tenant_id, book_id, status, number, number_year, number_seq, recipient_user_id, recipient_snapshot, "
                "creditor_snapshot, currency, total_rappen, paid_rappen, issue_date, due_date, reference_type, message) "
                "VALUES (:t, :b, 'draft', NULL, NULL, NULL, :u, CAST(:rs AS jsonb), CAST(:cs AS jsonb), 'CHF', :total, 0, :iss, :due, 'NON', 'Beitrag') RETURNING id"
            ), {"t": t, "b": book, "u": user, "rs": snapshot_member if user else snapshot_third, "cs": creditor, "total": total,
                "iss": date(2027, 1, 15), "due": date(2027, 2, 14)}).scalar_one()
            conn.execute(text(
                "INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen) "
                "VALUES (:t, :i, 1, 'Position', 1, :a, :a)"
            ), {"t": t, "i": invoice, "a": total})
            if status != "draft":
                conn.execute(text("UPDATE invoice SET status = 'issued' WHERE id = :i"), {"i": invoice})
                if paid:
                    conn.execute(text(
                        "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) VALUES (:t, :i, :a, :d, 'manual')"
                    ), {"t": t, "i": invoice, "a": paid, "d": date(2027, 2, 1)})
                if status != "issued":
                    conn.execute(text("UPDATE invoice SET status = :s, paid_rappen = :p WHERE id = :i"), {"s": status, "p": paid, "i": invoice})
                conn.execute(text(
                    "INSERT INTO invoice_delivery (tenant_id, invoice_id, channel, to_address, status) VALUES (:t, :i, 'print', '', 'sent')"
                ), {"t": t, "i": invoice})
            invoices.append(invoice)
    return {"t": t, "book": book, "member": member, "payer": payer, "partner": partner, "run": run, "invoices": invoices,
            "fingerprint": _fingerprint(engine, t)}


_SEED = SeedColumns()  # Spalten beim Seed festhalten (spätere Migrationen ergänzen Spalten, z. B. 2050 MWST)


def _row_hash(conn, table: str, tenant_id: int, drop: tuple[str, ...] = ()) -> str | None:
    return _SEED.row_hash(conn, table, f"SELECT * FROM {table} WHERE tenant_id = :t", {"t": tenant_id}, drop)  # sql-ok: feste Tabellennamen


def _fingerprint(engine, tenant_id: int) -> dict:
    with engine.connect() as conn:
        rows = {
            "invoices": _row_hash(conn, "invoice", tenant_id, _NEW_INVOICE_COLUMNS),
            "lines": _row_hash(conn, "invoice_line", tenant_id, _NEW_LINE_COLUMNS),
            "payments_rows": _row_hash(conn, "invoice_payment", tenant_id),
            "deliveries": _row_hash(conn, "invoice_delivery", tenant_id),
        }
        sums = conn.execute(text(
            "SELECT count(*), sum(total_rappen), sum(paid_rappen), sum(total_rappen - paid_rappen) FILTER (WHERE status IN ('issued','partially_paid')) "
            "FROM invoice WHERE tenant_id = :t"
        ), {"t": tenant_id}).one()
        payments = conn.execute(text("SELECT count(*), sum(amount_rappen) FROM invoice_payment WHERE tenant_id = :t"), {"t": tenant_id}).one()
    return {**rows, "sums": tuple(int(x or 0) for x in sums), "payments": tuple(int(x or 0) for x in payments)}


def _assert_upgraded(engine, ids: dict) -> None:
    t = ids["t"]
    assert _fingerprint(engine, t) == ids["fingerprint"]  # keine alte Rechnung/Position verändert
    # Unabhängige Nachrechnung der Summen aus den Saat-Werten: 5 Rechnungen, offen = 194975 + (10000 - 2505)
    assert ids["fingerprint"]["sums"] == (6, 1500 + 194975 + 10000 + 4000 + 700 + 900, 2505 + 4000 + 900, 194975 + 10000 - 2505)
    assert ids["fingerprint"]["payments"] == (3, 2505 + 4000 + 900)
    assert all(ids["fingerprint"][key] for key in ("invoices", "lines", "payments_rows", "deliveries"))
    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT count(*) FROM invoice WHERE tenant_id = :t AND (partner_id IS NOT NULL OR subject_user_id IS NOT NULL "
            "OR dues_run_id IS NOT NULL OR project_id IS NOT NULL)"
        ), {"t": t}).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM invoice_line WHERE tenant_id = :t AND project_id IS NOT NULL"), {"t": t}).scalar_one() == 0
        for name in ("fk_invoice_partner", "fk_invoice_subject_user", "fk_invoice_dues_run", "ck_invoice_one_recipient",
                     "ck_invoice_subject_with_partner", "uq_dues_run_tenant_id"):
            assert conn.execute(text("SELECT count(*) FROM pg_constraint WHERE conname = :n"), {"n": name}).scalar_one() == 1, name
        for function in ("hocx_invoice_partner_check", "hocx_business_partner_member_deleted"):
            assert conn.execute(text("SELECT has_function_privilege('public', p.oid, 'EXECUTE') FROM pg_proc p WHERE p.proname = :f"),
                                {"f": function}).scalar_one() is False
    # Altdaten funktionieren mit den neuen Regeln: ausgestellte Rechnung bleibt unveränderlich (auch partner_id) ...
    issued = ids["invoices"][1]
    with pytest.raises(Exception, match="invoice_immutable"):
        with engine.begin() as bad:
            bad.execute(text("UPDATE invoice SET partner_id = :p WHERE id = :i"), {"p": ids["partner"], "i": issued})
    # ... ein Entwurf darf an den Partner gehen, aber nie an Mitglied UND Partner zugleich.
    draft = ids["invoices"][0]
    with pytest.raises(Exception, match="ck_invoice_one_recipient"):
        with engine.begin() as bad:
            bad.execute(text("UPDATE invoice SET partner_id = :p WHERE id = :i"), {"p": ids["partner"], "i": draft})


def test_deploy_upgrade_from_last_release_with_finance_data_downgrade_and_upgrade_again():
    with deploy_db("gp3") as (url, engine):
        head = version(engine)
        release = deploy_upgrade(url, engine, BASE_REVISION, _seed_release)
        assert version(engine) == head and release["release_tenant"]

        # Altdaten direkt vor der Migration (Rechnungen gibt es erst ab 1740)
        ids = deploy_upgrade(url, engine, BEFORE, _seed_finance)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BEFORE))
        assert version(engine) == BEFORE
        assert _fingerprint(engine, ids["t"]) == ids["fingerprint"]
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
