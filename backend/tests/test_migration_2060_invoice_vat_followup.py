"""Deploy-naher Migrationstest für 2060_invoice_vat_followup (MWST-Nachgang, 1.19 MW2).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (v1.17.0,
``1660_connector_extraction_level``) mit einer Organisation, dann ``alembic upgrade head`` in EINER Transaktion. Danach
ein zweiter Schritt direkt vor dieser Migration (``2050_invoice_vat``): Finanz-Altdaten in ALLEN berührten Tabellen
(MWST-Buch, ausgestellte MWST-Rechnung mit Ausstellungs-Buchung und Total NICHT durch 5 teilbar, Teilgutschrift,
stornierte Rechnung, Entwurf, Rechnung ohne MWST), dann ``upgrade head``, Rückbau und erneut Upgrade.

Qualitätsregel Finanzen 10: Fingerabdruck über alle alten Spalten (``SeedColumns``) von Rechnungen, Positionen,
Zahlungen, Buchungen und Hauptbuch-Zeilen sowie Summen je Konto bleiben identisch; die neuen Spalten sind bei
Altdaten leer (Altrechnungen ohne Rundung bleiben gültig). Danach greifen die neuen Regeln auf den Altdaten.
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
BEFORE = "2050_invoice_vat"
REVISION = "2060_invoice_vat_followup"
VAT_NUMBER = "CHE-123.456.788 MWST"


def _seed_release(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('MW2 Release', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
    return {"release_tenant": t}


def _invoice(conn, ids, *, number: str | None, status: str, lines: list[tuple[int, int | None]], vat: bool,
             issue: date, entry: bool) -> int:
    """Rechnung auf dem Stand 2050 (Entwurf anlegen, Positionen, dann Status setzen wie der Dienst)."""
    snapshot = json.dumps({"name": "Pia Dritt", "street": "Gasse 2", "postal_code": "9400", "town": "Rorschach", "country": "CH"})
    creditor = json.dumps({"name": "MW2 Altdaten", "iban": "CH4431999123000889012", "iban_type": "qr_iban"})
    net = sum(n for n, _ in lines)
    groups: dict = {}
    for n, r in lines:
        groups[r] = groups.get(r, 0) + n
    breakdown = [{"rate_bp": r, "net_rappen": n, "vat_rappen": 0 if r is None else (n * r + 5_000) // 10_000}
                 for r, n in sorted(groups.items(), key=lambda kv: (kv[0] is None, -(kv[0] or 0)))]
    tax = sum(g["vat_rappen"] for g in breakdown)
    total = net + tax if vat else net
    invoice = conn.execute(text(
        "INSERT INTO invoice (tenant_id, book_id, status, recipient_snapshot, creditor_snapshot, currency, total_rappen, paid_rappen, "
        "issue_date, due_date, reference_type, message, vat_number, vat_account_id, vat_rounding_rappen, net_rappen, vat_rappen, vat_breakdown) "
        "VALUES (:t, :b, 'draft', CAST(:rs AS jsonb), CAST(:cs AS jsonb), 'CHF', :total, 0, :iss, :iss, 'NON', 'Leistung', "
        ":vn, :va, :vr, :net, :tax, CAST(:bd AS jsonb)) RETURNING id"),
        {"t": ids["t"], "b": ids["book"], "rs": snapshot, "cs": creditor, "total": total, "iss": issue,
         "vn": VAT_NUMBER if vat else None, "va": ids["vat_account"] if vat else None, "vr": 1 if vat else None,
         "net": net if vat else None, "tax": tax if vat else None, "bd": json.dumps(breakdown) if vat else None}).scalar_one()
    for pos, (n, r) in enumerate(lines, start=1):
        conn.execute(text(
            "INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen, "
            "income_account_id, vat_code, vat_rate_bp) VALUES (:t, :i, :p, 'Leistung', 1, :a, :a, :inc, :code, :rate)"),
            {"t": ids["t"], "i": invoice, "p": pos, "a": n, "inc": ids["income"],
             "code": ("normal" if r == 810 else "reduced") if (vat and r is not None) else None, "rate": r if vat else None})
    if status != "draft":
        entry_id = None
        if entry:
            entry_id = conn.execute(text(
                "INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) "
                "VALUES (:t, :b, :d, 'Rechnung', 'invoice') RETURNING id"), {"t": ids["t"], "b": ids["book"], "d": issue}).scalar_one()
            rows = [(ids["receivables"], total, 0), (ids["income"], 0, net)]
            if vat and tax:
                rows.append((ids["vat_account"], 0, tax))
            for account, debit, credit in rows:
                conn.execute(text(
                    "INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency) "
                    "VALUES (:t, :b, :e, :a, :d, :c, 'CHF')"), {"t": ids["t"], "b": ids["book"], "e": entry_id, "a": account, "d": debit, "c": credit})
        conn.execute(text("UPDATE invoice SET status = 'issued', number = :n, ledger_entry_id = :e WHERE id = :i"),
                     {"n": number, "e": entry_id, "i": invoice})
        if status == "cancelled":
            conn.execute(text("UPDATE invoice SET status = 'cancelled', cancel_reason = 'Falsch' WHERE id = :i"), {"i": invoice})
    return invoice


def _seed_finance(engine) -> dict:
    year = swiss_today().year
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('MW2 Altdaten', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method, chart) "
            "VALUES (:t, 'Hauptbuch', 'CHF', true, 'double', 'jugendverein') RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
        income = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'member_fees'"), {"b": book}).scalar_one()
        receivables = conn.execute(text(
            "INSERT INTO ledger_account (tenant_id, book_id, kind, number, template_key, is_system) "
            "VALUES (:t, :b, 'asset', '114', 'receivables', true) ON CONFLICT DO NOTHING RETURNING id"), {"t": t, "b": book}).scalar()
        if receivables is None:
            receivables = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'receivables'"), {"b": book}).scalar_one()
        vat_account = conn.execute(text(
            "INSERT INTO ledger_account (tenant_id, book_id, kind, number, template_key) "
            "VALUES (:t, :b, 'liability', '2200', 'vat_payable') RETURNING id"), {"t": t, "b": book}).scalar_one()
        conn.execute(text("UPDATE finance_book SET vat_enabled = true, vat_number = :n, vat_account_id = :a WHERE id = :b"),
                     {"n": VAT_NUMBER, "a": vat_account, "b": book})
        for code, rate in (("normal", 810), ("reduced", 260)):
            conn.execute(text(
                "INSERT INTO finance_vat_rate (tenant_id, book_id, code, label, rate_bp, valid_from) VALUES (:t, :b, :c, :c, :r, DATE '2024-01-01')"),
                {"t": t, "b": book, "c": code, "r": rate})
        ids = {"t": t, "book": book, "income": income, "receivables": receivables, "vat_account": vat_account}
        # 120.00 (8.1 %) + 49.90 (2.6 %) = 169.90 + 9.72 + 1.30 = 180.92 (vor 2060: nicht gerundet)
        issued = _invoice(conn, ids, number=f"{year}-0001", status="issued", lines=[(12_000, 810), (4_990, 260)], vat=True,
                          issue=date(year, 1, 15), entry=True)
        conn.execute(text(
            "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source, note) "
            "VALUES (:t, :i, 5000, :d, 'credit', 'Rabatt')"), {"t": t, "i": issued, "d": date(year, 2, 1)})
        conn.execute(text("UPDATE invoice SET status = 'partially_paid', paid_rappen = 5000 WHERE id = :i"), {"i": issued})
        cancelled = _invoice(conn, ids, number=f"{year}-0002", status="cancelled", lines=[(1_000, 810)], vat=True,
                             issue=date(year, 1, 20), entry=False)
        draft = _invoice(conn, ids, number=None, status="draft", lines=[(1_234, 810)], vat=True, issue=date(year, 3, 1), entry=False)
        plain = _invoice(conn, ids, number=f"{year}-0003", status="issued", lines=[(1_999, None)], vat=False,
                         issue=date(year, 1, 25), entry=False)
    ids.update({"issued": issued, "cancelled": cancelled, "draft": draft, "plain": plain, "year": year})
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


_SEED = SeedColumns()


def _fingerprint(engine, ids: dict) -> dict:
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        rows = {
            table: _SEED.row_hash(conn, table, f"SELECT * FROM {table} WHERE tenant_id = :t", p)  # sql-ok: feste Tabellennamen
            for table in ("invoice", "invoice_line", "invoice_payment", "ledger_entry", "ledger_line")
        }
        per_account = conn.execute(text(
            "SELECT ledger_account_id, sum(debit_rappen), sum(credit_rappen) FROM ledger_line WHERE tenant_id = :t "
            "GROUP BY ledger_account_id ORDER BY ledger_account_id"), p).all()
        totals = conn.execute(text("SELECT sum(total_rappen), sum(paid_rappen) FROM invoice WHERE tenant_id = :t"), p).one()
    return {**rows, "per_account": [tuple(int(v) for v in row) for row in per_account], "totals": tuple(int(v) for v in totals)}


def _rejects(engine, sql: str, params: dict, marker: str) -> None:
    with pytest.raises(Exception, match=marker):
        with engine.begin() as bad:
            bad.execute(text(sql), params)
            bad.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def _assert_upgraded(engine, ids: dict) -> None:
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    assert ids["fingerprint"]["totals"] == (18_092 + 1_081 + 1_334 + 1_999, 5_000)
    assert all(ids["fingerprint"][k] for k in ("invoice", "invoice_line", "invoice_payment", "ledger_entry", "ledger_line"))
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT count(*) FROM invoice WHERE tenant_id = :t AND (service_date IS NOT NULL OR payable_rounding_rappen IS NOT NULL "
            "OR rounding_account_id IS NOT NULL OR cancelled_on IS NOT NULL)"), p).scalar_one() == 0
        assert conn.execute(text(
            "SELECT count(*) FROM invoice_payment WHERE tenant_id = :t AND (vat_breakdown IS NOT NULL OR payable_rounding_rappen IS NOT NULL)"),
            p).scalar_one() == 0
        for function in ("hocx_invoice_rounding_check", "hocx_invoice_payment_vat_check"):
            assert conn.execute(text("SELECT has_function_privilege('public', p.oid, 'EXECUTE') FROM pg_proc p WHERE p.proname = :f"),
                                {"f": function}).scalar_one() is False
        # Sicht: Altrechnung im Januar (180.92, ohne Rundung), Storno ohne Datum am Änderungstag; ohne Mandant leer
        assert conn.execute(text("SELECT count(*) FROM public.v_assistant_finance_vat")).scalar_one() == 0
        conn.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(ids["t"])})
        rows = conn.execute(text(
            "SELECT rate_bp, sum(invoiced_net_rappen), sum(invoiced_vat_rappen) FROM public.v_assistant_finance_vat "
            "WHERE month = make_date(:y, 1, 1) GROUP BY rate_bp ORDER BY rate_bp"), {"y": ids["year"]}).all()
        conn.execute(text("SELECT set_config('app.tenant_id', '', false)"))
    assert [tuple(int(v) for v in r) for r in rows] == [(260, 4_990, 130), (810, 12_000 + 1_000, 972 + 81)]
    issued = ids["issued"]
    # Eingefroren: Leistungsdatum, Rundung, Rundungskonto, Stornodatum einer stornierten Altrechnung
    _rejects(engine, "UPDATE invoice SET service_date = DATE '2024-05-01' WHERE id = :i", {"i": issued}, "invoice_immutable")
    _rejects(engine, "UPDATE invoice SET cancelled_on = DATE '2024-05-01' WHERE id = :i", {"i": ids["cancelled"]}, "invoice_immutable")
    _rejects(engine, "UPDATE invoice SET payable_rounding_rappen = -2, total_rappen = 18090 WHERE id = :i", {"i": issued}, "invoice_immutable")
    # Entwurf: Rundung nur passend zum Total; Rechnung ohne MWST nie mit Rundung
    _rejects(engine, "UPDATE invoice SET payable_rounding_rappen = 2 WHERE id = :i", {"i": ids["draft"]}, "ck_invoice_vat")
    _rejects(engine, "UPDATE invoice SET payable_rounding_rappen = 0 WHERE id = :i", {"i": ids["plain"]}, "invoice_immutable")
    with engine.begin() as conn:
        # 12.34 + 1.00 = 13.34 -> 13.35 geht und lässt sich zurücksetzen
        conn.execute(text("UPDATE invoice SET payable_rounding_rappen = 1, total_rappen = 1335, service_date = DATE '2024-02-01' WHERE id = :i"),
                     {"i": ids["draft"]})
        conn.execute(text("UPDATE invoice SET payable_rounding_rappen = NULL, total_rappen = 1334, service_date = NULL WHERE id = :i"),
                     {"i": ids["draft"]})
    # Gutschrift-Aufteilung nur passend zur Rechnung
    _rejects(engine, "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source, vat_breakdown, payable_rounding_rappen) "
             "VALUES (:t, :i, 100, (now() AT TIME ZONE 'Europe/Zurich')::date, 'manual', CAST(:b AS jsonb), 0)",
             {"t": ids["t"], "i": issued, "b": '[{"rate_bp": 810, "net_rappen": 93, "vat_rappen": 7}]'}, "invoice_payment_vat_invalid")
    assert _fingerprint(engine, ids) == ids["fingerprint"]


def test_deploy_upgrade_from_last_release_with_vat_data_downgrade_and_upgrade_again():
    with deploy_db("mw2") as (url, engine):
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
