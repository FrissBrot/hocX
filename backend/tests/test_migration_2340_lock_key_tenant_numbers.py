"""Migration 2340: die vier Nummernkreis-Trigger je Mandant nehmen ihren Advisory-Lock über ``hocx_lock_key`` (kein
int4-Überlauf), Rückbau stellt den Cast wieder her; Nummernvergabe funktioniert danach unverändert (Tests der Dienste)."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, ok, version

pytestmark = pytest.mark.serial

FUNCTIONS = ("hocx_invoice_number", "hocx_business_partner_number", "hocx_project_number", "hocx_supplier_invoice_number")


def _sources(engine) -> dict[str, str]:
    with engine.connect() as conn:
        return {name: conn.execute(text("SELECT prosrc FROM pg_proc WHERE proname = :n AND pronamespace = 'public'::regnamespace AND pronargs = 0"), {"n": name}).scalar_one()
                for name in FUNCTIONS}


def test_lock_keys_swapped_and_reversible():
    with deploy_db("m2340") as (url, engine):
        head = version(engine)
        for name, src in _sources(engine).items():
            assert "hocx_lock_key(NEW.tenant_id)" in src and "NEW.tenant_id::integer" not in src, name
        ok(alembic(url, "downgrade", "2330_credit_balance"))
        for name, src in _sources(engine).items():
            assert "NEW.tenant_id::integer" in src and "hocx_lock_key(NEW.tenant_id)" not in src, name
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        for name, src in _sources(engine).items():
            assert "hocx_lock_key(NEW.tenant_id)" in src, name
