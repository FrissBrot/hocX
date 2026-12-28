"""camt-Import: Sammelbuchung ohne TxDtls mit langem AddtlNtryInf (bis 500 Zeichen laut camt) darf den
Import nicht kippen (DB-Check remittance <= 140)."""

from __future__ import annotations

import pytest

from app.services import bank_statement_service as svc
from tests.bank_setup import setup_book
from tests.camt_fixtures import Entry, build_camt053

pytestmark = pytest.mark.serial


def _batch(addtl: str, amount: str = "10.00") -> bytes:
    xml = build_camt053([Entry(acct_svcr_ref="B-1", amount_total=amount, txs=[])]).decode()
    xml = xml.replace("</Ntry>", f"<AddtlNtryInf>{addtl}</AddtlNtryInf></Ntry>")
    return xml.encode()


def test_sammelbuchung_langer_text_wird_gekuerzt(db):
    tenant, bank, book, admin = setup_book(db, "Camt Lang")
    rec = svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                               data=_batch("Sammelzahlung " * 30), has_invoicing=True)
    db.flush()
    from tests.test_bank_statement_service import _lines
    lines = _lines(db, rec)
    assert len(lines) == 1
    assert len(lines[0].remittance) <= 140


def test_riesiger_betrag_wird_sauber_abgelehnt(db):
    from app.services.bank_import import camt
    tenant, bank, book, admin = setup_book(db, "Camt Gross")
    data = build_camt053([Entry(acct_svcr_ref="B-9", amount_total="99999999999999999999.99", txs=[])])
    with pytest.raises(camt.CamtImportError):
        svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                             data=data, has_invoicing=True)
