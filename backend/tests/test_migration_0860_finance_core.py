"""Deploy-naher Migrationstest für die Finanz-Migrationen 0860 bis 0890 (hocX 1.14, ex 1.13).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags v1.13.1
(0850_font_license_confirm), Daten in ALLEN berührten Tabellen (Konten, Kassenbuchungen, Bussen,
Bussen-Standardkonten, Rollen/Rechte), dann ``alembic upgrade head`` - alle vier Migrationen in EINER
Transaktion. Der Fall, der hier gesichert wird: 0860 übernimmt die Buchungen ins Hauptbuch und reiht
Ereignisse des zurückgestellten Constraint-Triggers ``trg_ledger_line_balanced`` ein; 0880 ändert
``ledger_line`` danach (ALTER TABLE, DISABLE/ENABLE TRIGGER) und scheitert ohne
``SET CONSTRAINTS … IMMEDIATE`` mit «pending trigger events» (Lehre 1.13.1, 0790).
Danach Rückbau auf den Release-Stand (mit zurückerstatteter Busse und vergebenem Recht) und erneutes Upgrade.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1
BASE_REVISION = "0850_font_license_confirm"
REVISION = "0890_fine_account_currency"


def _seed(engine) -> dict:
    """Daten auf dem Schema-Stand 0850 (1.13.1): Konten (auch Fremdwährung), Buchungen, Bussen, Tarife."""
    ids: dict = {}
    with engine.begin() as conn:
        template = conn.execute(text("SELECT id, tenant_id, version FROM template ORDER BY id LIMIT 1")).one()
        tenant = template.tenant_id
        ids["tenant"], ids["template"] = tenant, template.id
        # Zweite, frische Organisation: Konten und Buchungen ohne Bezug zur ersten (RLS-Trennung)
        other = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Finanz B') RETURNING id")).scalar_one()
        ids["other_tenant"] = other

        def account(tenant_id, name, currency="CHF"):
            return conn.execute(
                text("INSERT INTO finance_account (tenant_id, name, currency_label) VALUES (:t, :n, :c) RETURNING id"),
                {"t": tenant_id, "n": name, "c": currency},
            ).scalar_one()

        def booking(account_id, amount, description, day):
            return conn.execute(
                text(
                    "INSERT INTO finance_transaction (account_id, amount, description, transaction_date) "
                    "VALUES (:a, :m, :d, :day) RETURNING id"
                ),
                {"a": account_id, "m": amount, "d": description, "day": day},
            ).scalar_one()

        cash = account(tenant, "Kasse")
        bank = account(tenant, "Bank")
        euro = account(tenant, "Euro-Konto", "EUR")  # Fremdwährung (Organisationswährung ist CHF)
        other_cash = account(other, "Kasse B")
        ids.update(cash=cash, bank=bank, euro=euro, other_cash=other_cash)

        booking(cash, Decimal("100.50"), "Mitgliederbeitrag", "2023-03-01")
        booking(cash, Decimal("-20.25"), "Material", "2024-07-15")
        booking(bank, Decimal("1234.05"), "Spende", "2024-12-24")
        booking(euro, Decimal("40.00"), "Lagerbeitrag EUR", "2025-01-10")
        booking(other_cash, Decimal("-3.15"), "Porto", "2025-02-02")
        ids["tx_attendance"] = booking(cash, Decimal("5.00"), "Busse Anna", "2026-01-05")
        ids["tx_todo"] = booking(cash, Decimal("7.50"), "Busse Pendenz", "2026-01-06")

        protocol = conn.execute(
            text(
                "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date, status) "
                "VALUES (:t, :tpl, :v, :n, (now() AT TIME ZONE 'Europe/Zurich')::date, 'durchgeführt') RETURNING id"
            ),
            {"t": tenant, "tpl": template.id, "v": template.version, "n": f"MIG-FIN-{uuid.uuid4().hex[:8]}"},
        ).scalar_one()

        def attendance_fine(name, fine_type, amount, status, **extra):
            columns = {
                "protocol_id": protocol, "participant_name_snapshot": name, "fine_type": fine_type,
                "amount": amount, "account_id": cash, "status": status, **extra,
            }
            names = ", ".join(columns)
            values = ", ".join(f":{key}" for key in columns)
            return conn.execute(
                text(f"INSERT INTO attendance_fine ({names}) VALUES ({values}) RETURNING id"),  # sql-ok: feste Spaltennamen
                columns,
            ).scalar_one()

        ids["fine_collected"] = attendance_fine(
            "Anna", "late", Decimal("5.00"), "collected", collected_at="2026-01-05 20:00+01", collected_transaction_id=ids["tx_attendance"]
        )
        ids["fine_pending"] = attendance_fine("Ben", "absent", Decimal("10.00"), "pending")
        ids["fine_deleted"] = attendance_fine(
            "Cleo", "late", Decimal("5.00"), "deleted", delete_comment="Irrtum", deleted_at="2026-01-07 10:00+01"
        )

        def todo_fine(task, amount, status, **extra):
            columns = {
                "tenant_id": tenant, "participant_name_snapshot": "Dora", "task_snapshot": task, "due_date": "2026-01-01",
                "completed_on": "2026-01-04", "days_late": 3, "amount": amount, "account_id": cash, "status": status, **extra,
            }
            names = ", ".join(columns)
            values = ", ".join(f":{key}" for key in columns)
            return conn.execute(
                text(f"INSERT INTO todo_fine ({names}) VALUES ({values}) RETURNING id"),  # sql-ok: feste Spaltennamen
                columns,
            ).scalar_one()

        ids["todo_collected"] = todo_fine(
            "Material zurückbringen", Decimal("7.50"), "collected",
            collected_at="2026-01-06 18:00+01", collected_transaction_id=ids["tx_todo"],
        )
        ids["todo_pending"] = todo_fine("Protokoll schreiben", Decimal("2.50"), "pending")

        # Bussen-Standardkonten auf dem Fremdwährungskonto: 0890 setzt sie zurück (Audit finance.fine_account_reset)
        conn.execute(
            text(
                "INSERT INTO fine_tariff (tenant_id, account_id, amount_late, amount_absent) VALUES (:t, :a, 5, 10) "
                "ON CONFLICT (tenant_id) DO UPDATE SET account_id = EXCLUDED.account_id"
            ),
            {"t": tenant, "a": euro},
        )
        conn.execute(text("UPDATE template SET fine_account_id = :a WHERE id = :tpl"), {"a": euro, "tpl": template.id})
    return ids


def _assert_upgraded(engine, ids) -> None:
    with engine.connect() as conn:
        # 0860: jede Buchung gespiegelt, je Geldkonto Saldo Buchungen = Soll - Haben (Rappen)
        for key in ("cash", "bank", "euro", "other_cash"):
            expected = conn.execute(
                text("SELECT COALESCE(round(sum(amount) * 100), 0)::bigint FROM finance_transaction WHERE account_id = :a"),
                {"a": ids[key]},
            ).scalar_one()
            booked = conn.execute(
                text(
                    "SELECT COALESCE(sum(l.debit_rappen) - sum(l.credit_rappen), 0)::bigint FROM ledger_line l "
                    "JOIN ledger_account la ON la.id = l.ledger_account_id WHERE la.finance_account_id = :a"
                ),
                {"a": ids[key]},
            ).scalar_one()
            assert booked == expected, key
        assert conn.execute(
            text(
                "SELECT count(*) FROM finance_transaction t JOIN finance_account a ON a.id = t.account_id "
                "WHERE a.id = ANY(:ids) AND NOT EXISTS (SELECT 1 FROM ledger_entry e WHERE e.finance_transaction_id = t.id)"
            ),
            {"ids": [ids["cash"], ids["bank"], ids["euro"], ids["other_cash"]]},
        ).scalar_one() == 0
        # Soll = Haben je Buchung
        assert conn.execute(
            text("SELECT count(*) FROM (SELECT entry_id FROM ledger_line GROUP BY entry_id HAVING sum(debit_rappen) <> sum(credit_rappen)) x")
        ).scalar_one() == 0
        # eingezogene Bussen stehen auf der Kategorie «Bussen»
        fines_account = conn.execute(
            text("SELECT id FROM ledger_account WHERE tenant_id = :t AND template_key = 'fines'"), {"t": ids["tenant"]}
        ).scalar_one()
        for key in ("tx_attendance", "tx_todo"):
            assert conn.execute(
                text("SELECT category_id FROM finance_transaction WHERE id = :i"), {"i": ids[key]}
            ).scalar_one() == fines_account
        assert conn.execute(
            text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'finance.ledger_backfill'"), {"t": ids["tenant"]}
        ).scalar_one() >= 1

        # 0880: Währung je Hauptbuchzeile aus dem Geldkonto, Zeilen ohne NULL
        assert conn.execute(text("SELECT count(*) FROM ledger_line WHERE currency IS NULL")).scalar_one() == 0
        euro_currencies = conn.execute(
            text(
                "SELECT DISTINCT l.currency FROM ledger_line l JOIN ledger_entry e ON e.id = l.entry_id "
                "JOIN finance_transaction t ON t.id = e.finance_transaction_id WHERE t.account_id = :a"
            ),
            {"a": ids["euro"]},
        ).scalars().all()
        assert euro_currencies == ["EUR"]
        statuses = {
            row.id: row.status for row in conn.execute(text("SELECT id, status FROM attendance_fine WHERE id = ANY(:i)"), {
                "i": [ids["fine_collected"], ids["fine_pending"], ids["fine_deleted"]]})
        }
        assert statuses == {ids["fine_collected"]: "collected", ids["fine_pending"]: "pending", ids["fine_deleted"]: "deleted"}

        # 0890: Bussen-Standardkonten auf dem Fremdwährungskonto zurückgesetzt, Audit mit Zähler
        assert conn.execute(text("SELECT account_id FROM fine_tariff WHERE tenant_id = :t"), {"t": ids["tenant"]}).scalar_one() is None
        assert conn.execute(text("SELECT fine_account_id FROM template WHERE id = :i"), {"i": ids["template"]}).scalar_one() is None
        reset = conn.execute(
            text("SELECT details_json ->> 'reset' FROM audit_log WHERE tenant_id = :t AND action = 'finance.fine_account_reset'"),
            {"t": ids["tenant"]},
        ).scalars().all()
        assert reset == ["2"]

        # 0870: Recht history.edit vorhanden, keiner Rolle automatisch zugewiesen
        assert conn.execute(text("SELECT count(*) FROM permission WHERE key = 'history.edit'")).scalar_one() == 1
        assert conn.execute(text("SELECT count(*) FROM tenant_role_permission WHERE permission_key = 'history.edit'")).scalar_one() == 0

        # RLS der neuen Tabellen und Trigger wieder aktiv
        rls = dict(
            conn.execute(
                text(
                    "SELECT relname, relrowsecurity FROM pg_class WHERE relnamespace = 'public'::regnamespace "
                    "AND relname IN ('ledger_account', 'ledger_entry', 'ledger_line', 'fiscal_year')"
                )
            ).all()
        )
        assert rls == {"ledger_account": True, "ledger_entry": True, "ledger_line": True, "fiscal_year": True}
        policies = conn.execute(
            text("SELECT count(*) FROM pg_policies WHERE schemaname = 'public' AND policyname = 'tenant_isolation' "
                 "AND tablename IN ('ledger_account', 'ledger_entry', 'ledger_line', 'fiscal_year')")
        ).scalar_one()
        assert policies == 4
        triggers = dict(
            conn.execute(
                text(
                    "SELECT tgname, tgenabled FROM pg_trigger WHERE tgrelid = 'public.ledger_line'::regclass AND NOT tgisinternal"
                )
            ).all()
        )
        assert triggers["trg_ledger_line_guard"] == "O"
        assert triggers["trg_ledger_line_balanced"] == "O"


def _add_state_for_downgrade(engine, ids) -> None:
    """Daten der neuen Spalten, damit der Rückbau echte Werte entfernt."""
    with engine.begin() as conn:
        # zurückerstattete Busse (0880): der Rückbau stellt sie auf «einkassiert» zurück
        conn.execute(
            text(
                "UPDATE attendance_fine SET status = 'refunded', refunded_at = now(), refund_reason = 'Irrtum' WHERE id = :i"
            ),
            {"i": ids["fine_collected"]},
        )
        # Recht history.edit einer Rolle zugewiesen (0870): der Rückbau entfernt es wieder
        role = conn.execute(
            text("INSERT INTO tenant_role (tenant_id, name) VALUES (:t, 'Kassier extern') RETURNING id"), {"t": ids["tenant"]}
        ).scalar_one()
        conn.execute(text("INSERT INTO tenant_role_permission (role_id, permission_key) VALUES (:r, 'history.edit')"), {"r": role})
        # offenes Geschäftsjahr (0860): fällt beim Rückbau mit der Tabelle weg
        conn.execute(
            text(
                "INSERT INTO fiscal_year (tenant_id, book_id, start_date, end_date, label) "
                "VALUES (:t, (SELECT id FROM finance_book WHERE tenant_id = :t AND is_default), '2026-01-01', '2026-12-31', '2026')"
            ),
            {"t": ids["tenant"]},
        )


def test_deploy_upgrade_from_1_13_1_with_finance_data_downgrade_and_upgrade_again():
    with deploy_db("fin114") as (url, engine):
        head = version(engine)
        # Spätere Migrationen derselben Version (z. B. 0900_rls_fail_closed) laufen im selben Deploy mit
        assert head >= REVISION, head
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)
        _add_state_for_downgrade(engine, ids)

        # Rückbau auf den Release-Stand (eine Transaktion über alle vier Migrationen)
        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('public.ledger_line')")).scalar_one() is None
            assert conn.execute(text("SELECT count(*) FROM permission WHERE key = 'history.edit'")).scalar_one() == 0
            assert conn.execute(
                text("SELECT status FROM attendance_fine WHERE id = :i"), {"i": ids["fine_collected"]}
            ).scalar_one() == "collected"
            assert conn.execute(text("SELECT count(*) FROM finance_transaction WHERE account_id = :a"), {"a": ids["cash"]}).scalar_one() == 4

        # erneutes Upgrade: Hauptbuch wird wieder aus den Buchungen übernommen (Bussen-Verweise bleiben zurückgesetzt)
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM ledger_line WHERE currency IS NULL")).scalar_one() == 0
            assert conn.execute(
                text("SELECT count(*) FROM finance_transaction t JOIN ledger_entry e ON e.finance_transaction_id = t.id "
                     "WHERE t.account_id = ANY(:ids)"),
                {"ids": [ids["cash"], ids["bank"], ids["euro"], ids["other_cash"]]},
            ).scalar_one() == 7
