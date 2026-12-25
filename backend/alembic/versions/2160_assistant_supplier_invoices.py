"""KI-Assistent: Lieferantenrechnungen einzeln und Vorsteuer je Satz (hocX 1.19, «KI-Werkzeuge für 1.19-Neuheiten»)

Revision ID: 2160_assistant_supplier_invoices
Revises: 2150_supplier_invoice_discount
Create Date: 2026-12-25

Neue Regel des Nutzers (24.12.2026): jede neue Funktion ist für den Assistenten zugänglich. Für die Lieferantenrechnungen
(1.19 GP6/GP6b) gab es bisher nur Summen je Buch (``v_assistant_finance_payables``). Drei neue Sichten für die
Werkzeug-Rolle ``hocx_assistant`` (wie 1780/2060/2100: mandantengebunden im Rumpf über ``hocx_rls_tenant()``, Eigentümer
``hocx_app``, SELECT nur für ``hocx_assistant``, nie die Basistabellen; der Connector bekommt nichts):

* ``v_assistant_supplier_invoice``: eine Zeile je Lieferantenrechnung (nicht archivierte Bücher) mit Status, Freigabe,
  Rechnungs-/Fälligkeitsdatum, Betrag, Vorsteuer, bezahlt (Geld), Skonto und Abschreibung (je netto nach Rückbuchungen),
  Skonto-Bedingung (Satz, letzter Tag), «im Zahlungsauftrag» und der Partner-Kennung. **Keine** Namen, Adressen, IBAN,
  Referenzen, Rechnungsnummern (eigene wie die des Lieferanten), Mitteilungen, Notizen oder Stornogründe: den Lieferanten
  setzt das Werkzeug als ANON-Platzhalter ein (``anon.Pseudonymizer.partner`` über die interne Partner-ID, die Namen lädt
  ANON mit der App-Rolle, nicht über diese Sicht).
* ``v_assistant_supplier_invoice_payment``: Zahlungen, Skonto, Abschreibungen und Rückbuchungen je Rechnung (Datum, Art,
  Betrag), ohne Geldkonto, Buchungen oder Notizen.
* ``v_assistant_finance_input_vat``: Vorsteuer je Buch, Monat und Satz - dieselbe Regel wie
  ``supplier_invoice_service.input_vat_report`` (erfasst nach Rechnungsdatum, abzüglich Skonto/Abschreibung nach ihrem
  Datum mit der gespeicherten Aufteilung, Storno nach Stornodatum); der Test vergleicht beide.

Reine Sichten, keine Datenänderung, keine neue Tabelle, kein neues Recht.
"""

from alembic import op

revision = "2160_assistant_supplier_invoices"
down_revision = "2150_supplier_invoice_discount"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
TOOL_ROLE = "hocx_assistant"
VIEWS = ("v_assistant_supplier_invoice", "v_assistant_supplier_invoice_payment", "v_assistant_finance_input_vat")

INVOICE_VIEW = """
CREATE VIEW public.v_assistant_supplier_invoice AS
SELECT si.id AS invoice_id, si.public_id, fb.public_id AS book_public_id, fb.name AS book_name, si.currency,
       si.status, (si.approved_at IS NOT NULL) AS approved, si.partner_id, bp.public_id AS partner_public_id,
       si.invoice_date, si.due_date, si.cancelled_on,
       si.total_rappen, si.vat_rappen, si.paid_rappen,
       COALESCE(p.money_rappen, 0)::bigint AS money_rappen,
       COALESCE(p.discount_rappen, 0)::bigint AS discount_rappen,
       COALESCE(p.write_off_rappen, 0)::bigint AS write_off_rappen,
       p.last_paid_on, si.discount_bp, si.discount_until,
       EXISTS (SELECT 1 FROM public.payment_order_line pol
                WHERE pol.supplier_invoice_id = si.id AND pol.tenant_id = si.tenant_id) AS in_payment_order
  FROM public.supplier_invoice si
  JOIN public.finance_book fb ON fb.id = si.book_id AND fb.tenant_id = si.tenant_id
  JOIN public.business_partner bp ON bp.id = si.partner_id AND bp.tenant_id = si.tenant_id
  LEFT JOIN LATERAL (
      SELECT SUM(sp.amount_rappen) FILTER (WHERE sp.kind = 'payment') AS money_rappen,
             SUM(sp.amount_rappen) FILTER (WHERE sp.kind = 'discount') AS discount_rappen,
             SUM(sp.amount_rappen) FILTER (WHERE sp.kind = 'write_off') AS write_off_rappen,
             MAX(sp.paid_on) FILTER (WHERE sp.kind = 'payment' AND sp.amount_rappen > 0) AS last_paid_on
        FROM public.supplier_invoice_payment sp
       WHERE sp.invoice_id = si.id AND sp.tenant_id = si.tenant_id
  ) p ON true
 WHERE si.tenant_id = public.hocx_rls_tenant() AND fb.is_archived = false
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()

PAYMENT_VIEW = """
CREATE VIEW public.v_assistant_supplier_invoice_payment AS
SELECT sp.id AS payment_id, si.public_id AS invoice_public_id, sp.paid_on, sp.kind, sp.amount_rappen,
       (sp.reversed_payment_id IS NOT NULL) AS is_reversal
  FROM public.supplier_invoice_payment sp
  JOIN public.supplier_invoice si ON si.id = sp.invoice_id AND si.tenant_id = sp.tenant_id
 WHERE sp.tenant_id = public.hocx_rls_tenant()
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()

# Wie supplier_invoice_service.input_vat_report: Sätze ohne rate_bp zählen nicht; Storno nur mit Stornodatum.
INPUT_VAT_VIEW = """
CREATE VIEW public.v_assistant_finance_input_vat AS
WITH movements AS (
    SELECT si.tenant_id, si.book_id, si.invoice_date AS tax_date, 'captured'::text AS kind,
           (e ->> 'rate_bp')::integer AS rate_bp, (e ->> 'vat_rappen')::bigint AS vat_rappen
      FROM public.supplier_invoice si CROSS JOIN LATERAL jsonb_array_elements(si.vat_breakdown) e
     WHERE si.status <> 'draft' AND si.invoice_date IS NOT NULL AND jsonb_typeof(si.vat_breakdown) = 'array'
       AND jsonb_typeof(e -> 'rate_bp') = 'number'
    UNION ALL
    SELECT si.tenant_id, si.book_id, sp.paid_on, 'reduced',
           (e ->> 'rate_bp')::integer, (e ->> 'vat_rappen')::bigint
      FROM public.supplier_invoice_payment sp
      JOIN public.supplier_invoice si ON si.id = sp.invoice_id AND si.tenant_id = sp.tenant_id
      CROSS JOIN LATERAL jsonb_array_elements(sp.vat_breakdown) e
     WHERE sp.kind <> 'payment' AND jsonb_typeof(sp.vat_breakdown) = 'array' AND jsonb_typeof(e -> 'rate_bp') = 'number'
    UNION ALL
    SELECT si.tenant_id, si.book_id, si.cancelled_on, 'reduced',
           (e ->> 'rate_bp')::integer, (e ->> 'vat_rappen')::bigint
      FROM public.supplier_invoice si CROSS JOIN LATERAL jsonb_array_elements(si.vat_breakdown) e
     WHERE si.status = 'cancelled' AND si.cancelled_on IS NOT NULL AND jsonb_typeof(si.vat_breakdown) = 'array'
       AND jsonb_typeof(e -> 'rate_bp') = 'number'
)
SELECT fb.id AS book_id, fb.public_id AS book_public_id, fb.name AS book_name, fb.currency,
       date_trunc('month', m.tax_date)::date AS month, m.rate_bp,
       COALESCE(SUM(m.vat_rappen) FILTER (WHERE m.kind = 'captured'), 0)::bigint AS captured_vat_rappen,
       COALESCE(SUM(m.vat_rappen) FILTER (WHERE m.kind = 'reduced'), 0)::bigint AS reduced_vat_rappen
  FROM movements m
  JOIN public.finance_book fb ON fb.id = m.book_id AND fb.tenant_id = m.tenant_id
 WHERE m.tenant_id = public.hocx_rls_tenant()
 GROUP BY fb.id, fb.public_id, fb.name, fb.currency, date_trunc('month', m.tax_date), m.rate_bp
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _own_and_grant(view: str) -> str:
    return (
        "DO $$\nBEGIN\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN ALTER VIEW public.{view} OWNER TO {APP_ROLE}; END IF;\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{TOOL_ROLE}') THEN GRANT SELECT ON public.{view} TO {TOOL_ROLE}; END IF;\n"
        "END\n$$;"
    )  # sql-ok: feste Rollen- und Sichtnamen


def upgrade() -> None:
    for sql in (INVOICE_VIEW, PAYMENT_VIEW, INPUT_VAT_VIEW):
        op.execute(sql)
    for view in VIEWS:
        op.execute(_own_and_grant(view))


def downgrade() -> None:
    for view in reversed(VIEWS):
        op.execute(f"DROP VIEW IF EXISTS public.{view}")  # sql-ok: feste Sichtnamen
