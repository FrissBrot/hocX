"""KI-Finanzzahlen im Assistenten: zwei Lese-Sichten fuer hocx_assistant

Zweite Linie in der Datenbank fuer das Werkzeug ``finance_numbers`` (Paket FK, hocX 1.18).

Der KI-Assistent darf Finanzzahlen nur als **Aggregat** sehen (Ergebnis/Ertrag/Aufwand je
Geschaeftsjahr, offene/ueberfaellige Rechnungen, bezahlte Beitraege je Lauf, Kontoauszuege zur
Pruefung, Saldo je Geldkonto) - nie Einzelbuchungen, Personen, Rechnungsnummern, Referenzen, Belege
oder IBAN. Darum bekommt die Werkzeug-Rolle ``hocx_assistant`` (Migration 1620) **kein** Leserecht auf
die Finanz-Basistabellen (``invoice``, ``ledger_line`` ...), sondern nur SELECT auf zwei neue Sichten:

- ``v_assistant_finance_year``  - Erfolgsrechnung je (Buch, Geschaeftsjahr): Ertrag/Aufwand in Rappen.
- ``v_assistant_finance_open``  - aktuelle Kennzahlen je Buch (Lang-/Tall-Format, Spalte ``metric``):
  offene/ueberfaellige Rechnungen, bezahlte Beitraege je Lauf, offene Kontoauszugsposten, Saldo je
  Geldkonto. Nur Anzahlen und Summen, keine Personenspalten.

**Mandantentrennung (hart):** jede Sicht filtert selbst ``tenant_id = public.hocx_rls_tenant()`` im
Rumpf - die Sicht ist damit mandantengebunden, unabhaengig von Eigentuemer und RLS-Kontext (kein
Vermischen von Buechern verschiedener Mandanten). Die Sichten gehoeren ``hocx_app`` (nicht ein
Superuser): laeuft die Sicht als Eigentuemer, greifen zusaetzlich die Mandanten-Policies von
``hocx_app`` auf den Basistabellen (``hocx_app`` besitzt sie nicht und ist ihnen unterworfen).
Der ``WHERE``-Filter im Rumpf ist die harte Garantie, die RLS die zweite Linie.

**Warum DEFINER statt ``security_invoker = true``:** bei ``security_invoker = true`` pruefte PostgreSQL
die Rechte auf den Basistabellen gegen die aufrufende Rolle (``hocx_assistant``) - dann braeuchte sie
GRANTs auf die Finanz-Basistabellen und koennte sie direkt lesen. Genau das soll sie NICHT
(``tests/test_assistant_tool_role.py``). Darum laufen die Sichten als Eigentuemer (DEFINER) und
``hocx_assistant`` erhaelt ausschliesslich SELECT auf die beiden Sichten, nie auf die Basistabellen.

Keine Spaltenstufe (``classification``) auf den Finanztabellen - Finanzdaten sind «intern»; die Sichten
liefern nur Aggregate. Der Connector (``hocx_connector``) bekommt nichts (keine Finanzen).

Revision ID: 1780_assistant_finance
Revises: 1770_bank_statement
Create Date: 2026-12-17
"""

from alembic import op

revision = "1780_assistant_finance"
down_revision = "1770_bank_statement"
branch_labels = None
depends_on = None

APP_ROLE = "hocx_app"
TOOL_ROLE = "hocx_assistant"
VIEWS = ("v_assistant_finance_year", "v_assistant_finance_open")

# Erfolgsrechnung je (Buch, Geschaeftsjahr): nur Blattkonten (is_group = false) der Arten income/expense,
# Buchungen im Geschaeftsjahr (entry_date), Waehrung des Buchs. Vorzeichen wie
# ``accounting_math.signed_balance`` (Ertrag = Haben - Soll, Aufwand = Soll - Haben); linear, darum ist
# die SQL-Summe gleich der Summe der Einzelsalden (``accounting_reports.income_statement``).
_YEAR_VIEW = f"""
CREATE VIEW public.{VIEWS[0]} AS
SELECT
    fb.id            AS book_id,
    fb.public_id     AS book_public_id,
    fb.name          AS book_name,
    fb.currency      AS currency,
    fy.id            AS fiscal_year_id,
    fy.public_id     AS fiscal_year_public_id,
    fy.label         AS fiscal_year_label,
    fy.start_date    AS year_start,
    fy.end_date      AS year_end,
    fy.status        AS year_status,
    COALESCE(SUM(CASE WHEN la.kind = 'income'  THEN ll.credit_rappen - ll.debit_rappen END), 0)::bigint AS ertrag_rappen,
    COALESCE(SUM(CASE WHEN la.kind = 'expense' THEN ll.debit_rappen - ll.credit_rappen END), 0)::bigint AS aufwand_rappen
FROM public.fiscal_year fy
JOIN public.finance_book fb
    ON fb.id = fy.book_id AND fb.tenant_id = fy.tenant_id
LEFT JOIN public.ledger_entry le
    ON le.book_id = fy.book_id AND le.tenant_id = fy.tenant_id
   AND le.entry_date BETWEEN fy.start_date AND fy.end_date
LEFT JOIN public.ledger_line ll
    ON ll.entry_id = le.id AND ll.tenant_id = fy.tenant_id AND ll.currency = fb.currency
LEFT JOIN public.ledger_account la
    ON la.id = ll.ledger_account_id AND la.tenant_id = fy.tenant_id
   AND la.is_group = false AND la.kind IN ('income', 'expense')
WHERE fy.tenant_id = public.hocx_rls_tenant()
GROUP BY fb.id, fb.public_id, fb.name, fb.currency,
         fy.id, fy.public_id, fy.label, fy.start_date, fy.end_date, fy.status
"""  # sql-ok: feste Bezeichner, Mandant ueber hocx_rls_tenant()

# Aktuelle Kennzahlen je Buch, Lang-Format (Spalte ``metric``). ``sum_rappen`` NULL = reine Anzahl.
# ``label`` traegt nur bei dues_paid (Lauftitel) und account_balance (Kontoname) Text - beide maskiert
# die Quelle (koennten Personennamen enthalten). Keine Personenspalten, keine IBAN.
_OPEN_VIEW = f"""
CREATE VIEW public.{VIEWS[1]} AS
-- Offene Rechnungen (Anzahl, offene Summe = total - bezahlt)
SELECT fb.id AS book_id, fb.public_id AS book_public_id, fb.name AS book_name, fb.currency,
       'invoices_open'::text AS metric, NULL::uuid AS ref_public_id, NULL::text AS label,
       COUNT(i.id)::bigint AS item_count,
       COALESCE(SUM(i.total_rappen - i.paid_rappen), 0)::bigint AS sum_rappen
FROM public.finance_book fb
JOIN public.invoice i
    ON i.book_id = fb.id AND i.tenant_id = fb.tenant_id AND i.status IN ('issued', 'partially_paid')
WHERE fb.tenant_id = public.hocx_rls_tenant()
GROUP BY fb.id, fb.public_id, fb.name, fb.currency
UNION ALL
-- Ueberfaellige Rechnungen (Anzahl, offene Summe)
SELECT fb.id, fb.public_id, fb.name, fb.currency,
       'invoices_overdue', NULL, NULL,
       COUNT(i.id)::bigint,
       COALESCE(SUM(i.total_rappen - i.paid_rappen), 0)::bigint
FROM public.finance_book fb
JOIN public.invoice i
    ON i.book_id = fb.id AND i.tenant_id = fb.tenant_id AND i.status IN ('issued', 'partially_paid')
   AND i.due_date IS NOT NULL AND i.due_date < CURRENT_DATE
WHERE fb.tenant_id = public.hocx_rls_tenant()
GROUP BY fb.id, fb.public_id, fb.name, fb.currency
UNION ALL
-- Bezahlte Beitraege je Lauf (Anzahl, Summe), nur beglichene Rechnungen, ohne ausgeschlossene Posten
SELECT fb.id, fb.public_id, fb.name, fb.currency,
       'dues_paid', dr.public_id, dr.title,
       COUNT(dri.id)::bigint,
       COALESCE(SUM(dri.amount_rappen), 0)::bigint
FROM public.finance_book fb
JOIN public.dues_run dr
    ON dr.book_id = fb.id AND dr.tenant_id = fb.tenant_id
JOIN public.dues_run_item dri
    ON dri.run_id = dr.id AND dri.tenant_id = fb.tenant_id AND dri.excluded = false
JOIN public.invoice i
    ON i.id = dri.invoice_id AND i.tenant_id = fb.tenant_id AND i.status IN ('paid', 'credited')
WHERE fb.tenant_id = public.hocx_rls_tenant()
GROUP BY fb.id, fb.public_id, fb.name, fb.currency, dr.public_id, dr.title
UNION ALL
-- Kontoauszuege offen zur Pruefung (Anzahl; weder gebucht noch ignoriert noch rueckgaengig)
SELECT fb.id, fb.public_id, fb.name, fb.currency,
       'bank_open', NULL, NULL,
       COUNT(bsl.id)::bigint, NULL::bigint
FROM public.finance_book fb
JOIN public.bank_statement_line bsl
    ON bsl.book_id = fb.id AND bsl.tenant_id = fb.tenant_id
   AND bsl.status IN ('new', 'suggested', 'matched') AND bsl.undone_at IS NULL
WHERE fb.tenant_id = public.hocx_rls_tenant()
GROUP BY fb.id, fb.public_id, fb.name, fb.currency
UNION ALL
-- Saldo je Geldkonto (Kontoname ja, IBAN nie); Vorzeichen nach Kontoart wie signed_balance
SELECT fb.id, fb.public_id, fb.name, fb.currency,
       'account_balance', fa.public_id, fa.name,
       1::bigint,
       COALESCE(SUM(CASE WHEN la.kind IN ('asset', 'expense')
                         THEN ll.debit_rappen - ll.credit_rappen
                         ELSE ll.credit_rappen - ll.debit_rappen END), 0)::bigint
FROM public.finance_book fb
JOIN public.ledger_account la
    ON la.book_id = fb.id AND la.tenant_id = fb.tenant_id AND la.finance_account_id IS NOT NULL
JOIN public.finance_account fa
    ON fa.id = la.finance_account_id AND fa.tenant_id = fb.tenant_id AND fa.book_id = fb.id
LEFT JOIN public.ledger_line ll
    ON ll.ledger_account_id = la.id AND ll.tenant_id = fb.tenant_id
WHERE fb.tenant_id = public.hocx_rls_tenant()
GROUP BY fb.id, fb.public_id, fb.name, fb.currency, fa.public_id, fa.name
"""  # sql-ok: feste Bezeichner, Mandant ueber hocx_rls_tenant()


def _own_and_grant() -> str:
    """Eigentuemer ``hocx_app`` (DEFINER + dessen Mandanten-RLS) und SELECT nur fuer ``hocx_assistant``;
    beide nur, wenn die Rolle existiert (Restore-Datenbanken ohne Laufzeitrollen tun hier nichts)."""
    statements = []
    for view in VIEWS:
        statements.append(
            f"IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN "
            f"ALTER VIEW public.{view} OWNER TO {APP_ROLE}; END IF;"
        )
        statements.append(
            f"IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{TOOL_ROLE}') THEN "
            f"GRANT SELECT ON public.{view} TO {TOOL_ROLE}; END IF;"
        )
    body = "\n    ".join(statements)
    return f"DO $$\nBEGIN\n    {body}\nEND\n$$;"  # sql-ok: feste Rollen- und Sichtnamen


def upgrade() -> None:
    op.execute(_YEAR_VIEW)
    op.execute(_OPEN_VIEW)
    op.execute(_own_and_grant())


def downgrade() -> None:
    for view in VIEWS:
        op.execute(f"DROP VIEW IF EXISTS public.{view}")  # sql-ok: feste Sichtnamen
