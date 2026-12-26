"""Assistent: Erfolgsrechnung je Buch und Monat (konsolidierte ER, 1.19 Finanz-Reste C1)

Revision ID: 2280_assistant_finance_month
Revises: 2270_meeting_dispatch
Create Date: 2026-12-26

Die konsolidierte Erfolgsrechnung (``accounting_reports.consolidated_income_statement``, Bericht
«Gesamtsicht») wird für den KI-Assistenten lesbar (Assistent-Zugang ist Teil von «fertig»). Neue Sicht
``v_assistant_finance_month`` (wie 1780/2060): je (Buch, Monat) Ertrag und Aufwand in Rappen aus dem
Hauptbuch (nur Blattkonten der Arten income/expense, Zeilen in der Buchwährung) und die Zufluss-Seite der
Innentransfers (``transfer_in_rappen``), dazu Methode und Archiv-Kennzeichen des Buchs. Das Werkzeug
``finance_consolidated`` summiert daraus ganze Monate genau wie der Bericht:

* konsolidiert = Summe über die ``double``-Bücher (nicht archiviert) einer Währung; ``cashbook``-Bücher
  stehen daneben (``accounting_reports._double_books``/``_cashbooks``);
* Ertrag = Haben - Soll, Aufwand = Soll - Haben (``accounting_math.signed_balance``; linear, darum ist die
  Summe der Monatswerte gleich dem Saldo des Zeitraums);
* Innentransfers buchen auf das Umbuchungskonto (clearing) und sind nie Ertrag/Aufwand. Das herausgerechnete
  Volumen zählt wie ``accounting_reports._internal_transfer_volume``: aktive, nicht stornierte Original-Beine
  mit Betrag > 0 in der Währung des Buchs, deren Gruppe genau zwei Bücher betrifft, die beide ``double``,
  nicht archiviert und in derselben Währung sind.

Mandantentrennung hart im Rumpf (``hocx_rls_tenant()``), Eigentümer ``hocx_app``, SELECT nur für
``hocx_assistant`` (nie die Basistabellen, ``tests/test_assistant_tool_role.py``); der Connector bekommt
nichts (keine Finanzen). Keine Datenänderung (Qualitätsregel Finanzen 10): nur eine Sicht.
"""

from alembic import op

revision = "2280_assistant_finance_month"
down_revision = "2270_meeting_dispatch"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
TOOL_ROLE = "hocx_assistant"
VIEW = "v_assistant_finance_month"

_VIEW_SQL = f"""
CREATE VIEW public.{VIEW} AS
WITH ea AS (
    SELECT ll.book_id, date_trunc('month', le.entry_date)::date AS month,
           SUM(CASE WHEN la.kind = 'income'  THEN ll.credit_rappen - ll.debit_rappen ELSE 0 END)::bigint AS ertrag_rappen,
           SUM(CASE WHEN la.kind = 'expense' THEN ll.debit_rappen - ll.credit_rappen ELSE 0 END)::bigint AS aufwand_rappen
      FROM public.ledger_line ll
      JOIN public.ledger_entry le ON le.id = ll.entry_id AND le.tenant_id = ll.tenant_id
      JOIN public.ledger_account la ON la.id = ll.ledger_account_id AND la.tenant_id = ll.tenant_id
       AND la.is_group = false AND la.kind IN ('income', 'expense')
      JOIN public.finance_book fb ON fb.id = ll.book_id AND fb.tenant_id = ll.tenant_id AND ll.currency = fb.currency
     WHERE ll.tenant_id = public.hocx_rls_tenant()
     GROUP BY ll.book_id, date_trunc('month', le.entry_date)
),
legs AS (
    SELECT ft.id, ft.transfer_group, ft.book_id, ft.amount, ft.transaction_date, ft.reversal_of_id,
           fa.currency_label, fb.method, fb.is_archived, fb.currency AS book_currency
      FROM public.finance_transaction ft
      JOIN public.finance_account fa ON fa.id = ft.account_id
      JOIN public.finance_book fb ON fb.id = ft.book_id AND fb.tenant_id = fa.tenant_id
     WHERE ft.transfer_group IS NOT NULL AND fa.tenant_id = public.hocx_rls_tenant()
       AND fb.tenant_id = public.hocx_rls_tenant()
),
reversed AS (
    -- jede Gegenbuchung der Organisation (wie accounting_reports: nicht nur solche mit transfer_group)
    SELECT ft.reversal_of_id
      FROM public.finance_transaction ft
      JOIN public.finance_account fa ON fa.id = ft.account_id
     WHERE ft.reversal_of_id IS NOT NULL AND fa.tenant_id = public.hocx_rls_tenant()
),
inscope AS (
    -- Je Währung (Kontowährung = Buchwährung, wie der Bericht nur Beine in der Zielwährung betrachtet): Gruppen, deren
    -- Beine alle in double-Büchern (nicht archiviert) liegen und genau zwei Bücher betreffen
    SELECT transfer_group, book_currency AS currency
      FROM legs
     WHERE currency_label = book_currency
     GROUP BY transfer_group, book_currency
    HAVING bool_and(method = 'double' AND NOT is_archived) AND COUNT(DISTINCT book_id) = 2
),
tr AS (
    SELECT l.book_id, date_trunc('month', l.transaction_date)::date AS month,
           SUM(round(l.amount * 100))::bigint AS transfer_in_rappen
      FROM legs l
      JOIN inscope s ON s.transfer_group = l.transfer_group AND l.currency_label = s.currency
       AND l.book_currency = s.currency
     WHERE l.reversal_of_id IS NULL AND l.amount > 0
       AND NOT EXISTS (SELECT 1 FROM reversed r WHERE r.reversal_of_id = l.id)
     GROUP BY l.book_id, date_trunc('month', l.transaction_date)
),
months AS (
    SELECT book_id, month FROM ea
    UNION
    SELECT book_id, month FROM tr
)
SELECT fb.id AS book_id, fb.public_id AS book_public_id, fb.name AS book_name, fb.currency, fb.method,
       fb.is_archived, m.month,
       COALESCE(ea.ertrag_rappen, 0)::bigint AS ertrag_rappen,
       COALESCE(ea.aufwand_rappen, 0)::bigint AS aufwand_rappen,
       COALESCE(tr.transfer_in_rappen, 0)::bigint AS transfer_in_rappen
  FROM months m
  JOIN public.finance_book fb ON fb.id = m.book_id AND fb.tenant_id = public.hocx_rls_tenant()
  LEFT JOIN ea ON ea.book_id = m.book_id AND ea.month = m.month
  LEFT JOIN tr ON tr.book_id = m.book_id AND tr.month = m.month
 WHERE fb.tenant_id = public.hocx_rls_tenant()
"""  # sql-ok: feste Bezeichner, Mandant über hocx_rls_tenant()


def _own_and_grant() -> str:
    return (
        "DO $$\nBEGIN\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN ALTER VIEW public.{VIEW} OWNER TO {APP_ROLE}; END IF;\n"
        f"    IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{TOOL_ROLE}') THEN GRANT SELECT ON public.{VIEW} TO {TOOL_ROLE}; END IF;\n"
        "END\n$$;"
    )  # sql-ok: feste Rollen- und Sichtnamen


def upgrade() -> None:
    op.execute(_VIEW_SQL)
    op.execute(_own_and_grant())


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS public.{VIEW}")  # sql-ok: fester Sichtname
