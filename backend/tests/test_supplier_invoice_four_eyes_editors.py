"""Lieferantenrechnungen: Vier-Augen-Freigabe schliesst alle aus, die den Entwurf angelegt oder bearbeitet haben.

Quelle ist die Spalte ``draft_editor_ids`` (2430) bei der Rechnung; das Audit-Protokoll ist nur Zusatz (es unterliegt
der Aufbewahrung). Nach dem Erfassen ist die Liste eingefroren.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance_supplier_invoices as routes
from app.services import supplier_invoice_service as svc
from tests.bank_setup import FEATURES, PERMS, setup_book
from tests.factories import make_app_user, make_current_user
from tests.test_supplier_invoice_service import _account, _draft, _supplier

pytestmark = pytest.mark.serial
OTHER_IBAN = "CH5604835012345678009"


def _edit(db, book, inv, partner, user_id):
    data = svc.DraftInput(partner_public_id=partner.public_id, supplier_reference=inv.supplier_reference,
                          invoice_date=inv.invoice_date, due_date=inv.due_date, iban=OTHER_IBAN, reference_type="NON",
                          lines=[{"description": "X", "amount_rappen": 12_345,
                                  "expense_account_id": _account(db, book.id, "material").public_id, "vat_code": None}])
    svc.update_draft(db, inv, actor_user_id=user_id, data=data, lock_version=None)


def _setup(db, name):
    tenant, _bank, book, admin = setup_book(db, name)
    book.supplier_four_eyes = True
    db.flush()
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, [("X", 12_345, "material", None)])
    b_user = make_app_user(db, email=f"{name.split()[-1].lower()}-b@example.com", tenant_id=tenant.id, role_code="admin")
    third = make_app_user(db, email=f"{name.split()[-1].lower()}-c@example.com", tenant_id=tenant.id, role_code="admin")
    return tenant, book, admin, partner, inv, b_user, third


def test_draft_editor_cannot_approve(db):
    tenant, book, admin, partner, inv, b_user, third = _setup(db, "Vier-Augen Bearbeitende")
    routes._audit(db, admin, "created", inv)
    b = make_current_user(tenant.id, role="admin", user_id=b_user.id, features=FEATURES, permissions=PERMS)
    _edit(db, book, inv, partner, b.user_id)
    routes._audit(db, b, "updated", inv)  # wie die Route
    svc.capture(db, inv, actor_user_id=admin.user_id)
    assert inv.creditor_iban == OTHER_IBAN and inv.approved_at is None
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.approve(db, inv, actor_user_id=b.user_id)
    assert exc.value.code == "four_eyes_self"
    svc.approve(db, inv, actor_user_id=third.id)
    assert inv.approved_by == third.id


def test_draft_editor_excluded_without_audit_entries(db):
    """Auch wenn das Audit fehlt (Aufbewahrung abgelaufen): die Spalte bei der Rechnung genügt."""
    _tenant, book, admin, partner, inv, b_user, third = _setup(db, "Vier-Augen Spalte")
    _edit(db, book, inv, partner, b_user.id)
    assert set(inv.draft_editor_ids) == {admin.user_id, b_user.id}
    svc.capture(db, inv, actor_user_id=admin.user_id)
    assert not db.execute(text("SELECT 1 FROM audit_log WHERE entity_type = 'supplier_invoice' AND entity_id = :i"),
                          {"i": inv.id}).first()
    with pytest.raises(svc.SupplierInvoiceError) as exc:
        svc.approve(db, inv, actor_user_id=b_user.id)
    assert exc.value.code == "four_eyes_self"
    svc.approve(db, inv, actor_user_id=third.id)
    assert inv.approved_by == third.id


def test_editor_list_frozen_after_capture(db):
    _tenant, _book, admin, _partner, inv, _b_user, _third = _setup(db, "Vier-Augen Eingefroren")
    svc.capture(db, inv, actor_user_id=admin.user_id)
    db.flush()
    db.execute(text("SAVEPOINT guard"))
    with pytest.raises(DBAPIError, match="supplier_invoice_immutable"):
        db.execute(text("UPDATE supplier_invoice SET draft_editor_ids = '{}' WHERE id = :i"), {"i": inv.id})
    db.execute(text("ROLLBACK TO SAVEPOINT guard"))
