"""Sichere Lock-Schlüssel für Nummernkreise je Mandant (1.19, Nachgang zu 2290)

Revision ID: 2340_lock_key_tenant_numbers
Revises: 2330_credit_balance
Create Date: 2026-12-26

2290 hat die Advisory-Locks je Buch auf ``public.hocx_lock_key`` umgestellt (kein int4-Überlauf bei Buch-IDs über
2^31 − 1). Die vier Nummernkreis-Trigger je Mandant nehmen ihren Lock noch mit ``NEW.tenant_id::integer`` - bei einer
Mandanten-ID über 2^31 − 1 schlüge jede Ausstellung mit «integer out of range» fehl (theoretisch, IDs sind heute klein):

* ``hocx_invoice_number`` (Lock-Namensraum ``INVOICE_NUMBER_LOCK_NAMESPACE``),
* ``hocx_business_partner_number`` (``PARTNER_NUMBER_LOCK_NAMESPACE``),
* ``hocx_project_number`` (``PROJECT_NUMBER_LOCK_NAMESPACE``),
* ``hocx_supplier_invoice_number`` (``SUPPLIER_INVOICE_NUMBER_LOCK_NAMESPACE``).

Die Namensräume nutzt nur der jeweilige Trigger (kein Python-Code nimmt denselben Lock, Register ``core/lock_ids.py``),
und ``hocx_lock_key(id) = id`` für alle heutigen IDs: derselbe Schlüssel, keine Lücke im Ausschluss während des Deploys.
Ersetzt wird genau der Ausdruck im heute gültigen Funktionstext (``pg_get_functiondef``), sonst nichts; steht er nicht
genau einmal dort, bricht die Migration ab. Rückbau stellt den Cast wieder her. Keine Datenänderung.
"""

from alembic import op

revision = "2340_lock_key_tenant_numbers"
down_revision = "2330_credit_balance"
branch_labels = None
depends_on = None

FUNCTIONS = ("hocx_invoice_number", "hocx_business_partner_number", "hocx_project_number", "hocx_supplier_invoice_number")
OLD = "NEW.tenant_id::integer"
NEW = "public.hocx_lock_key(NEW.tenant_id)"


def _swap(function: str, old: str, new: str) -> str:
    return f"""
DO $$
DECLARE
    v_def text;
BEGIN
    SELECT pg_get_functiondef(p.oid) INTO v_def FROM pg_proc p
     WHERE p.proname = '{function}' AND p.pronamespace = 'public'::regnamespace AND p.pronargs = 0;
    IF v_def IS NULL THEN
        RAISE EXCEPTION 'Funktion {function} fehlt';
    END IF;
    IF (length(v_def) - length(replace(v_def, '{old}', ''))) / length('{old}') <> 1 THEN
        RAISE EXCEPTION 'Funktion {function}: Lock-Ausdruck nicht genau einmal';
    END IF;
    EXECUTE replace(v_def, '{old}', '{new}');
END
$$;
"""  # sql-ok: feste Funktionsnamen und Ausdrücke aus dem Code


def upgrade() -> None:
    for function in FUNCTIONS:
        op.execute(_swap(function, OLD, NEW))


def downgrade() -> None:
    for function in FUNCTIONS:
        op.execute(_swap(function, NEW, OLD))
