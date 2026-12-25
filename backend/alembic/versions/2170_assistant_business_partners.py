"""KI-Assistent: Geschäftspartner, Zahler und offene Forderungen (hocX 1.19, «KI-Werkzeuge für 1.19-Neuheiten»)

Revision ID: 2170_assistant_business_partners
Revises: 2160_assistant_supplier_invoices
Create Date: 2026-12-25

Geschäftspartner (GP1), Rechnung an Partner (GP3) und Zahler-Zuordnung (GP4) für das Werkzeug ``finance_partners``. Drei
Sichten nur für die Werkzeug-Rolle ``hocx_assistant`` (wie 2160: mandantengebunden über ``hocx_rls_tenant()``, Eigentümer
``hocx_app``; der Connector bekommt nichts):

* ``v_assistant_business_partner``: Art, Mitglieds-Partner ja/nein, Status, anonymisiert, Rollen. **Keine** Namen,
  Adressen, E-Mail, IBAN, Notizen oder Nummern - den Namen setzt das Werkzeug als ANON-Platzhalter ein
  (``anon.Pseudonymizer.partner``, Namen lädt ANON mit der App-Rolle).
* ``v_assistant_partner_payer_link``: wer zahlt für welches Mitglied (Status, gültig von/bis; abgelehnte nicht).
* ``v_assistant_partner_receivable``: offene Kundenrechnungen je Partner (Fälligkeit, offener Betrag = Total − bezahlt
  wie ``v_assistant_finance_open``), ohne Nummer, Referenz, Adresse oder Text.

Reine Sichten, keine Datenänderung, keine neue Tabelle, kein neues Recht.
"""

from alembic import op

revision = "2170_assistant_business_partners"
down_revision = "2160_assistant_supplier_invoices"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
TOOL_ROLE = "hocx_assistant"
VIEWS = ("v_assistant_business_partner", "v_assistant_partner_payer_link", "v_assistant_partner_receivable")

PARTNER_VIEW = """
CREATE VIEW public.v_assistant_business_partner AS
SELECT bp.id AS partner_id, bp.public_id, bp.kind, (bp.member_user_id IS NOT NULL) AS is_member, bp.member_user_id,
       bp.status, (bp.anonymized_at IS NOT NULL) AS anonymized,
       COALESCE(ARRAY(SELECT r.role FROM public.business_partner_role r
                       WHERE r.partner_id = bp.id AND r.tenant_id = bp.tenant_id ORDER BY r.role), ARRAY[]::text[]) AS roles
  FROM public.business_partner bp
 WHERE bp.tenant_id = public.hocx_rls_tenant()
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()

PAYER_VIEW = """
CREATE VIEW public.v_assistant_partner_payer_link AS
SELECT l.id AS link_id, l.partner_id, l.member_user_id, l.status, l.valid_from, l.valid_to
  FROM public.partner_payer_link l
 WHERE l.tenant_id = public.hocx_rls_tenant() AND l.status <> 'rejected' AND l.member_user_id IS NOT NULL
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()

RECEIVABLE_VIEW = """
CREATE VIEW public.v_assistant_partner_receivable AS
SELECT i.partner_id, i.currency, i.due_date, (i.total_rappen - i.paid_rappen)::bigint AS open_rappen
  FROM public.invoice i
  JOIN public.finance_book fb ON fb.id = i.book_id AND fb.tenant_id = i.tenant_id
 WHERE i.tenant_id = public.hocx_rls_tenant() AND i.partner_id IS NOT NULL AND i.status IN ('issued', 'partially_paid')
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _own_and_grant(view: str) -> str:
    return (
        "DO $$\nBEGIN\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN ALTER VIEW public.{view} OWNER TO {APP_ROLE}; END IF;\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{TOOL_ROLE}') THEN GRANT SELECT ON public.{view} TO {TOOL_ROLE}; END IF;\n"
        "END\n$$;"
    )  # sql-ok: feste Rollen- und Sichtnamen


def upgrade() -> None:
    for sql in (PARTNER_VIEW, PAYER_VIEW, RECEIVABLE_VIEW):
        op.execute(sql)
    for view in VIEWS:
        op.execute(_own_and_grant(view))


def downgrade() -> None:
    for view in reversed(VIEWS):
        op.execute(f"DROP VIEW IF EXISTS public.{view}")  # sql-ok: feste Sichtnamen
