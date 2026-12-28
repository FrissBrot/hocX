"""Deploy-naher Migrationstest für 3020_expense_claim.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "3020_expense_claim"


def _seed(engine) -> dict:
    """Bestand v1.18.0: Organisation mit Rollen, Buch und Person; die Migration ergänzt Rechte und neue Tabellen."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Auslagen Bestand', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        b = conn.execute(text("INSERT INTO finance_book (tenant_id, name, currency, is_default, method) "
                              "VALUES (:t, 'Hauptbuch', 'CHF', true, 'cashbook') RETURNING id"), {"t": t}).scalar_one()
        u = conn.execute(text("INSERT INTO app_user (tenant_id, email, display_name) VALUES (:t, 'auslage-bestand@example.test', 'A') "
                              "RETURNING id"), {"t": t}).scalar_one()
    return {"t": t, "b": b, "u": u}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.connect() as conn:
        for table in ("expense_claim", "expense_claim_line", "expense_claim_file"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :n"), {"n": table}).scalar_one() is True
        rights = conn.execute(text(
            "SELECT r.system_key, p.permission_key FROM tenant_role_permission p JOIN tenant_role r ON r.id = p.role_id "
            "WHERE r.tenant_id = :t AND p.permission_key LIKE 'expenses.%'"), ids).all()
        assert ("kassier", "expenses.decide") in rights and ("reader", "expenses.submit") in rights
        assert ("reader", "expenses.decide") not in rights
        conn.execute(text("SELECT * FROM public.v_assistant_expense_claim LIMIT 1"))
    with engine.begin() as conn:
        c = conn.execute(text("INSERT INTO expense_claim (tenant_id, book_id, requested_by, title) VALUES (:t, :b, :u, 'Probe') RETURNING id"),
                         ids).scalar_one()
        conn.execute(text("INSERT INTO expense_claim_line (tenant_id, claim_id, position, spent_on, description, amount_rappen) "
                          "VALUES (:t, :c, 1, CURRENT_DATE, 'Seil', 2500)"), {**ids, "c": c})
        conn.execute(text("UPDATE expense_claim SET status = 'submitted', total_rappen = 2500 WHERE id = :c"), {"c": c})
    with engine.connect() as conn:
        with pytest.raises(Exception):
            conn.execute(text("UPDATE expense_claim_line SET amount_rappen = 1 WHERE claim_id = :c"), {"c": c})
    with engine.connect() as conn:
        with pytest.raises(Exception):  # eingereichte Auslagen lassen sich nicht löschen
            conn.execute(text("DELETE FROM expense_claim WHERE id = :c"), {"c": c})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m3020") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
