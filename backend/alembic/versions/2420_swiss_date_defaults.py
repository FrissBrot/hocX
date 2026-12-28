"""Schweizer Kalendertag in Spaltenvorgaben, Ansichten und Triggerfunktionen

Die App rechnet «heute» in Europe/Zurich (``swiss_today()``), die Datenbank lief mit ``current_date`` in UTC.
Zwischen 00:00 und 01:00/02:00 Schweizer Zeit lag das DB-Datum einen Tag hinter dem der App: eine in der DB gesetzte
Vorgabe (``partner_payer_link.valid_from``, ``todo_fine_rule.applies_from``) oder eine Ansicht («überfällig» im
Assistenten: ``v_assistant_finance_open``/``_payables``) und die Auto-Enddatierung der Zahlerzuordnung bei
Mitglieds-/Partnerlöschung wichen um einen Tag von der Oberfläche ab. Diese Migration ersetzt ``current_date`` durch
``(now() AT TIME ZONE 'Europe/Zurich')::date``: in den beiden Spaltenvorgaben und in allen Funktionen/Ansichten im
Schema ``public``, die es noch verwenden (Funktionsrumpf bzw. Ansichtsdefinition werden aus der Datenbank gelesen und
unverändert bis auf diesen Ausdruck neu gesetzt; Rechte und Eigentümer bleiben). Keine Datenänderung.

Revision ID: 2420_swiss_date_defaults
Revises: 2410_billing_function_grants
Create Date: 2026-12-28
"""

from alembic import op

revision = "2420_swiss_date_defaults"
down_revision = "2410_billing_function_grants"
branch_labels = None
depends_on = None

SWISS = "(now() AT TIME ZONE 'Europe/Zurich')::date"
DEFAULTS = (("partner_payer_link", "valid_from"), ("todo_fine_rule", "applies_from"))

# Umschreibung: sucht Funktionen/Ansichten, die das Suchmuster enthalten, und setzt sie mit dem Ersatz neu. Rumpf kommt aus pg_get_functiondef/pg_get_viewdef, nichts wird von Hand nachgebaut.
REWRITE = r"""
DO $do$
DECLARE
    r record;
    ddl text;
BEGIN
    FOR r IN
        SELECT p.oid
          FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public' AND p.prokind = 'f' AND p.prosrc ~* '{search}'
    LOOP
        ddl := regexp_replace(pg_get_functiondef(r.oid), '{search}', '{replace}', 'gi');
        EXECUTE ddl;
    END LOOP;
    FOR r IN
        SELECT c.oid, c.relname
          FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relkind = 'v' AND pg_get_viewdef(c.oid) ~* '{search}'
    LOOP
        ddl := regexp_replace(pg_get_viewdef(r.oid), '{search}', '{replace}', 'gi');
        EXECUTE 'CREATE OR REPLACE VIEW public.' || quote_ident(r.relname) || ' AS ' || regexp_replace(ddl, '[;[:space:]]+$', '');
    END LOOP;
END
$do$
"""  # sql-ok: feste Muster, keine Eingaben


def upgrade() -> None:
    for table, column in DEFAULTS:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN {column} SET DEFAULT {SWISS}")  # sql-ok: feste Bezeichner
    op.execute(REWRITE.format(search=r"\mcurrent_date\M", replace=SWISS.replace("'", "''")))


def downgrade() -> None:
    # Funktionen/Ansichten bleiben auf dem Schweizer Datum (inhaltlich gleichwertig, nur ohne Mitternachtsfehler).
    for table, column in DEFAULTS:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN {column} SET DEFAULT CURRENT_DATE")  # sql-ok: feste Bezeichner
