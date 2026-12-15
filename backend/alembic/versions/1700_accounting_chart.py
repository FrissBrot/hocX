"""Buchhaltung F1: Kontenrahmen mit Gruppen, Buchhaltungs-Schalter, Recht «Geschäftsjahr abschliessen» (hocX 1.18).

1. **Kontenrahmen** (``ledger_account``):
   - ``parent_id`` (Gruppe), ``is_group`` (Gruppen tragen keine Buchungen), ``description``.
   - Trigger ``trg_ledger_account_guard``: Gruppe gehört demselben Mandanten, ist eine Gruppe, gleiche
     Kontoart-Familie (Aktiven | Passiven/Eigenkapital | Aufwand | Ertrag | Umbuchung), keine Zyklen,
     höchstens zwei Gruppen-Ebenen über einem Konto. Ein Konto mit Buchungen wird keine Gruppe, eine
     Gruppe mit Unterkonten kein Konto. Geldkonten sind nie Gruppen (CHECK).
   - Trigger ``trg_ledger_line_not_group``: Hauptbuchzeile auf einer Gruppe → HX005.
   - Kontonummer eindeutig je Mandant unter den nicht archivierten Konten (Teilindex). **Bestand:**
     doppelte Nummern (möglich über «Vorlage anwenden» oder eigene Kategorien) werden nicht
     umnummeriert; das zweite Konto (Systemkonten zuerst, sonst das ältere bleibt) verliert seine
     Nummer. Je Mandant ein Audit-Eintrag (``finance.account_numbers_deduplicated``) mit Konto-ID und
     verlorener Nummer je Konto; der Kontenplan zeigt sie als Hinweis, der Rückbau schreibt sie zurück.
   - Nummernformat (1–6 Ziffern, optional Punkt und 1–2 Ziffern) für neue und geänderte Nummern im
     Trigger (Dienst prüft vorher mit Fehlercode). Bewusst kein ``CHECK … NOT VALID``: ein CHECK gilt
     bei jeder Zeilenänderung, alte Kategorien mit Nummern wie «4100a» liessen sich dann nicht einmal
     mehr umbenennen oder archivieren.
   - Konto mit Buchungen: Art und Geldkonto unveränderlich (HX005), Mandant nie änderbar (HX003).
     Gruppen-Änderungen je Mandant serialisiert (Advisory-Lock ``ledger_chart``).
2. **Spiegel-Trigger** ``hocx_ledger_post_transaction`` (Stand 0880, ersetzt): Gegenkonto einer
   einfachen Buchung darf zusätzlich ein Bilanzkonto sein (Aktiven ohne Geldkonto, Passiven,
   Eigenkapital) - «Bank an Debitoren», «Kasse an Darlehen». Nie ein Geldkonto, nie eine Gruppe,
   nie ein fremdes Konto (HX002). **Storno ohne Kategorie** spiegelt jetzt das Gegenkonto des
   Originals (Fehler seit 1.13: Rückfall nach Vorzeichen traf das andere «Übrige»-Konto). Bestand wird
   automatisch korrigiert (nur offene Jahre, Saldo je Geldkonto vorher = nachher geprüft, Audit
   ``finance.reversal_counter_repaired`` je Mandant).
3. **Schnappschuss** abgeschlossener Jahre (``hocx_fiscal_year_snapshot``, Stand 0880 ersetzt): zusätzlich
   ``parent_id``, ``parent_number``, ``is_group``; Gruppen sind immer dabei. Bereits abgeschlossene
   Jahre behalten ihren Schnappschuss (eingefroren).
4. **``tenant_finance_settings``** (1:1 zum Mandanten, RLS ``tenant_isolation``): Organisationseinstellungen
   der Finanzen, damit ``tenant`` nicht weiter wächst. Hier nur der Buchhaltungs-Schalter
   (``accounting_enabled``, ``accounting_enabled_at``, ``accounting_chart``); spätere Pakete bringen
   ihre Spalten mit eigener Migration. Kein Zugriff für Connector, Assistent, Abgabebox, Foto-Dienst.
5. **Feature** ``accounting`` (Buchhaltung) im Modul Finanzen mit ``finance`` als Voraussetzung. Kein
   Bestandsschutz (neu); welche Pakete es enthalten, pflegt die Plattform-Administration. ``invoicing``
   kommt mit F4 (der Katalog-Check verlangt eine Prüfung im Backend).
6. **Recht** ``finances.close`` (MFA und Passkey wie alle MFA-Rechte seit 1.15, Feature ``accounting``):
   Geschäftsjahr abschliessen und wiedereröffnen, sobald die Buchhaltung eingeschaltet ist (ohne
   Buchhaltung bleibt es bei ``finances.manage``). Ab Werk nur ``admin`` (hat immer alle Rechte, keine
   Zeilen); ``hocx_seed_tenant_roles`` bleibt unverändert. Bewusst nicht dem Kassier: ein MFA-Recht in
   der Kassier-Rolle machte jedes Kassier-Konto aller Organisationen MFA-pflichtig, auch ohne
   Buchhaltung (Security-Review F1). Der Admin gibt es der Kassier-Rolle gezielt.

Revision ID: 1700_accounting_chart
Revises: 1690_close_check
Create Date: 2026-12-15
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import sqlalchemy as sa  # noqa: F401
from alembic import op

revision = "1700_accounting_chart"
down_revision = "1690_close_check"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
PERMISSION = "finances.close"
FEATURES = (
    ("accounting", "Buchhaltung", "Doppelte Buchhaltung mit Kontenrahmen, Journal und Jahresrechnung"),
)


def _load(filename: str):
    """Frühere Migration als Modul laden (liefen produktiv, ändern sich nicht mehr)."""
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(f"hocx_migration_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


_M0880 = _load("0880_finance_followup.py")

# Gegenkonto einer einfachen Buchung (Stand 0880 + Bilanzkonten ohne Geldkonto, keine Gruppen)
POST_TRANSACTION = (
    _M0880.POST_TRANSACTION
    .replace("    v_cat_kind text;\n", "    v_cat_kind text;\n    v_cat_money bigint;\n    v_cat_group boolean;\n")
    .replace(
        "SELECT tenant_id, kind INTO v_cat_tenant, v_cat_kind FROM ledger_account WHERE id = v_tx.category_id;",
        "SELECT tenant_id, kind, finance_account_id, is_group INTO v_cat_tenant, v_cat_kind, v_cat_money, v_cat_group\n"
        "          FROM ledger_account WHERE id = v_tx.category_id;",
    )
    .replace(
        "IF v_cat_tenant IS DISTINCT FROM v_tenant OR v_cat_kind NOT IN ('income', 'expense', 'clearing') THEN",
        "-- 1700: auch Bilanzkonten (Debitoren, Kreditoren, Darlehen, Eigenkapital), nie ein Geldkonto\n"
        "        -- (das wäre eine Umbuchung zwischen Geldkonten) und nie eine Gruppe\n"
        "        IF v_cat_tenant IS DISTINCT FROM v_tenant\n"
        "           OR v_cat_group IS NOT FALSE\n"
        "           OR v_cat_money IS NOT NULL\n"
        "           OR v_cat_kind NOT IN ('income', 'expense', 'clearing', 'asset', 'liability', 'equity') THEN",
    )
)
_FALLBACK = """        SELECT id INTO v_counter FROM ledger_account
         WHERE tenant_id = v_tenant
           AND template_key = CASE WHEN v_rappen >= 0 THEN 'other_income' ELSE 'other_expense' END;
"""
assert _FALLBACK in POST_TRANSACTION
POST_TRANSACTION = POST_TRANSACTION.replace(_FALLBACK, """        -- 1700 (F1-Review H1): ein Storno ohne Kategorie spiegelt das Gegenkonto des Originals. Bisher
        -- wählte der Rückfall nach dem Vorzeichen und traf beim Storno das andere Konto (Übrige
        -- Einnahmen statt Übrige Ausgaben) - Ertrag und Aufwand wurden brutto aufgebläht.
        IF v_tx.reversal_of_id IS NOT NULL THEN
            SELECT l.ledger_account_id INTO v_counter
              FROM ledger_line l JOIN ledger_entry e ON e.id = l.entry_id
             WHERE e.finance_transaction_id = v_tx.reversal_of_id AND l.ledger_account_id <> v_money
             ORDER BY l.id LIMIT 1;
        END IF;
        IF v_counter IS NULL THEN
""" + _FALLBACK.replace("\n        ", "\n            ").replace("        SELECT id INTO", "            SELECT id INTO", 1) + """        END IF;
""")
assert POST_TRANSACTION.count("v_cat_money") == 3 and "1700:" in POST_TRANSACTION and "F1-Review H1" in POST_TRANSACTION

SNAPSHOT_0880 = _M0880.SNAPSHOT.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
SNAPSHOT = """
CREATE OR REPLACE FUNCTION public.hocx_fiscal_year_snapshot(p_year bigint) RETURNS jsonb
    LANGUAGE sql STABLE SET search_path = public
AS $$
    SELECT COALESCE(jsonb_agg(jsonb_build_object(
               'account_id', la.id,
               'kind', la.kind,
               'number', la.number,
               'name', la.name,
               'template_key', la.template_key,
               'finance_account_id', la.finance_account_id,
               'finance_account_name', fa.name,
               'parent_id', la.parent_id,
               'parent_number', pa.number,
               'is_group', la.is_group
           ) ORDER BY la.id), '[]'::jsonb)
      FROM fiscal_year fy
      JOIN ledger_account la ON la.tenant_id = fy.tenant_id
      LEFT JOIN finance_account fa ON fa.id = la.finance_account_id
      LEFT JOIN ledger_account pa ON pa.id = la.parent_id
     WHERE fy.id = p_year
       AND (la.finance_account_id IS NOT NULL
            OR la.is_group
            OR EXISTS (
                SELECT 1 FROM ledger_line l JOIN ledger_entry e ON e.id = l.entry_id
                 WHERE l.ledger_account_id = la.id AND e.entry_date <= fy.end_date
            ))
$$
"""

# Kontoart-Familie: Gruppe und Unterkonto gehören zusammen (Passiven-Gruppe darf Eigenkapital enthalten)
ACCOUNT_GUARD = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_account_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
DECLARE
    v_parent_tenant bigint;
    v_parent_group boolean;
    v_parent_kind text;
    v_cursor bigint;
    v_above integer := 0;
    v_below integer := 0;
BEGIN
    -- Kontenplan-Änderungen je Mandant nacheinander (Zyklen/Tiefe auch bei gleichzeitigen Schreibern;
    -- Namensraum LEDGER_CHART_LOCK_NAMESPACE in app/core/lock_ids.py)
    IF TG_OP = 'INSERT' OR NEW.parent_id IS DISTINCT FROM OLD.parent_id OR NEW.is_group IS DISTINCT FROM OLD.is_group THEN
        PERFORM pg_advisory_xact_lock(909101700, NEW.tenant_id::integer);
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
        RAISE EXCEPTION 'ledger_account_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    -- Konto mit Buchungen (Zeilen oder Kategorie einer einfachen Buchung): Art und Geldkonto bleiben
    -- fest - sonst drehten sich Vorzeichen bzw. Kassenbuch und Hauptbuch liefen auseinander, auch
    -- rückwirkend in abgeschlossenen Jahren (F1-Review M2)
    IF TG_OP = 'UPDATE'
       AND (NEW.kind IS DISTINCT FROM OLD.kind OR NEW.finance_account_id IS DISTINCT FROM OLD.finance_account_id)
       AND (EXISTS (SELECT 1 FROM ledger_line WHERE ledger_account_id = OLD.id)
            OR EXISTS (SELECT 1 FROM finance_transaction WHERE category_id = OLD.id)) THEN
        RAISE EXCEPTION 'ledger_account_in_use' USING ERRCODE = 'HX005';
    END IF;
    -- Nummernformat für neue und geänderte Nummern (Bestand mit alten Nummern bleibt änderbar,
    -- deshalb kein CHECK: der prüfte jede Zeilenänderung, auch nur Name oder Archiv)
    IF NEW.number IS NOT NULL AND (TG_OP = 'INSERT' OR NEW.number IS DISTINCT FROM OLD.number)
       AND NEW.number !~ '^[0-9]{1,6}([.][0-9]{1,2})?$' THEN
        RAISE EXCEPTION 'ledger_account_number_format' USING ERRCODE = 'HX005';
    END IF;
    IF NEW.is_group AND (TG_OP = 'INSERT' OR NOT OLD.is_group) THEN
        IF EXISTS (SELECT 1 FROM ledger_line WHERE ledger_account_id = NEW.id)
           OR EXISTS (SELECT 1 FROM finance_transaction WHERE category_id = NEW.id) THEN
            RAISE EXCEPTION 'ledger_group_has_bookings' USING ERRCODE = 'HX005';
        END IF;
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.is_group AND NOT NEW.is_group
       AND EXISTS (SELECT 1 FROM ledger_account WHERE parent_id = NEW.id) THEN
        RAISE EXCEPTION 'ledger_group_has_children' USING ERRCODE = 'HX005';
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.kind IS DISTINCT FROM OLD.kind
       AND EXISTS (SELECT 1 FROM ledger_account WHERE parent_id = NEW.id) THEN
        RAISE EXCEPTION 'ledger_group_kind_mismatch' USING ERRCODE = 'HX005';
    END IF;
    IF NEW.parent_id IS NULL THEN
        IF NEW.is_group AND EXISTS (
            SELECT 1 FROM ledger_account c JOIN ledger_account g ON g.parent_id = c.id
             JOIN ledger_account x ON x.parent_id = g.id WHERE c.parent_id = NEW.id
        ) THEN
            RAISE EXCEPTION 'ledger_group_depth' USING ERRCODE = 'HX005';
        END IF;
        RETURN NEW;
    END IF;
    SELECT tenant_id, is_group, kind INTO v_parent_tenant, v_parent_group, v_parent_kind
      FROM ledger_account WHERE id = NEW.parent_id;
    IF v_parent_tenant IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'ledger_account_tenant_mismatch' USING ERRCODE = 'HX003';
    END IF;
    IF NOT v_parent_group THEN
        RAISE EXCEPTION 'ledger_parent_not_group' USING ERRCODE = 'HX005';
    END IF;
    IF (CASE v_parent_kind WHEN 'equity' THEN 'liability' ELSE v_parent_kind END)
       <> (CASE NEW.kind WHEN 'equity' THEN 'liability' ELSE NEW.kind END) THEN
        RAISE EXCEPTION 'ledger_group_kind_mismatch' USING ERRCODE = 'HX005';
    END IF;
    -- Ebenen über dem Konto (inkl. Zyklus: das Konto taucht in der eigenen Kette auf)
    v_cursor := NEW.parent_id;
    WHILE v_cursor IS NOT NULL LOOP
        v_above := v_above + 1;
        IF v_cursor = NEW.id OR v_above > 2 THEN
            RAISE EXCEPTION 'ledger_group_depth' USING ERRCODE = 'HX005';
        END IF;
        SELECT parent_id INTO v_cursor FROM ledger_account WHERE id = v_cursor;
    END LOOP;
    -- Ebenen unter dem Konto (eine Gruppe mit Unterkonten wird verschoben)
    IF NEW.is_group THEN
        IF EXISTS (
            SELECT 1 FROM ledger_account c JOIN ledger_account g ON g.parent_id = c.id WHERE c.parent_id = NEW.id
        ) THEN
            v_below := 2;
        ELSE
            -- Auch eine leere Gruppe braucht Platz für ihre Konten (F1-Review T1)
            v_below := 1;
        END IF;
        IF v_above + v_below > 2 THEN
            RAISE EXCEPTION 'ledger_group_depth' USING ERRCODE = 'HX005';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

LINE_NOT_GROUP = """
CREATE OR REPLACE FUNCTION public.hocx_ledger_line_not_group() RETURNS trigger
    LANGUAGE plpgsql SET search_path = public
AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM ledger_account WHERE id = NEW.ledger_account_id AND is_group) THEN
        RAISE EXCEPTION 'ledger_account_is_group' USING ERRCODE = 'HX005';
    END IF;
    RETURN NEW;
END
$$
"""


# F1-Review H1: Bestand der Stornos ohne Kategorie, deren Hauptbuch-Gegenkonto nicht dem Original
# entspricht, neu spiegeln (mit dem korrigierten Trigger). Nur im offenen Jahr; Stornos in einem
# abgeschlossenen Jahr bleiben unverändert und werden gezählt. Nachweis im selben Schritt: Saldo je
# Geldkonto im Hauptbuch vorher = nachher, sonst Abbruch des ganzen Deploys. Je Mandant ein Audit-Eintrag.
REPAIR_REVERSALS = """
DO $$
DECLARE
    v_row record;
    v_closed boolean;
    v_bad integer;
BEGIN
    CREATE TEMP TABLE hocx_1700_money_before ON COMMIT DROP AS
        SELECT l.ledger_account_id, sum(l.debit_rappen - l.credit_rappen) AS saldo, count(*) AS lines
          FROM ledger_line l JOIN ledger_account a ON a.id = l.ledger_account_id
         WHERE a.finance_account_id IS NOT NULL
         GROUP BY l.ledger_account_id;
    CREATE TEMP TABLE hocx_1700_repair (tenant_id bigint, transaction_id bigint, fixed boolean) ON COMMIT DROP;
    FOR v_row IN
        SELECT t.id, fa.tenant_id, e.entry_date
          FROM finance_transaction t
          JOIN finance_account fa ON fa.id = t.account_id
          JOIN ledger_entry e ON e.finance_transaction_id = t.id
          JOIN ledger_account money ON money.finance_account_id = t.account_id
          JOIN finance_transaction o ON o.id = t.reversal_of_id
          JOIN ledger_entry oe ON oe.finance_transaction_id = o.id
         WHERE t.reversal_of_id IS NOT NULL AND t.category_id IS NULL AND o.account_id = t.account_id
           AND EXISTS (SELECT 1 FROM ledger_line ol WHERE ol.entry_id = oe.id AND ol.ledger_account_id <> money.id)
           AND NOT EXISTS (
               SELECT 1 FROM ledger_line rl JOIN ledger_line ol ON ol.ledger_account_id = rl.ledger_account_id
                WHERE rl.entry_id = e.id AND ol.entry_id = oe.id AND rl.ledger_account_id <> money.id
           )
         ORDER BY t.id
    LOOP
        v_closed := public.hocx_fiscal_year_closed(v_row.tenant_id, v_row.entry_date);
        IF NOT v_closed THEN
            PERFORM public.hocx_ledger_post_transaction(v_row.id);
        END IF;
        INSERT INTO hocx_1700_repair VALUES (v_row.tenant_id, v_row.id, NOT v_closed);
    END LOOP;
    SELECT count(*) INTO v_bad FROM (
        SELECT b.ledger_account_id FROM hocx_1700_money_before b
          LEFT JOIN (SELECT ledger_account_id, sum(debit_rappen - credit_rappen) AS saldo FROM ledger_line GROUP BY ledger_account_id) a
            ON a.ledger_account_id = b.ledger_account_id
         WHERE a.saldo IS DISTINCT FROM b.saldo
    ) diff;
    IF v_bad > 0 THEN
        RAISE EXCEPTION 'Storno-Korrektur 1700: % Geldkonto/-konten mit abweichendem Saldo', v_bad;
    END IF;
    INSERT INTO audit_log (tenant_id, action, entity_type, details_json)
    SELECT tenant_id, 'finance.reversal_counter_repaired', 'tenant',
           jsonb_build_object(
               'migration', '1700_accounting_chart',
               'fixed', count(*) FILTER (WHERE fixed),
               'skipped_closed_year', count(*) FILTER (WHERE NOT fixed),
               'transactions', jsonb_agg(jsonb_build_object('transaction_id', transaction_id, 'fixed', fixed) ORDER BY transaction_id)
           )
      FROM hocx_1700_repair GROUP BY tenant_id;
    DROP TABLE hocx_1700_money_before;
    DROP TABLE hocx_1700_repair;
END
$$
"""

# Rückbau: verlorene Nummern aus dem Audit zurückschreiben (nur wo das Konto noch keine hat)
RESTORE_NUMBERS = """
UPDATE public.ledger_account la SET number = item->>'number'
  FROM public.audit_log a, jsonb_array_elements(a.details_json->'accounts') AS item
 WHERE a.action = 'finance.account_numbers_deduplicated'
   AND a.details_json->>'migration' = '1700_accounting_chart'
   AND la.tenant_id = a.tenant_id
   AND la.id = (item->>'account_id')::bigint
   AND la.number IS NULL
"""


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _chart() -> None:
    op.execute(
        """
        ALTER TABLE public.ledger_account
            ADD COLUMN parent_id bigint REFERENCES ledger_account(id),
            ADD COLUMN is_group boolean NOT NULL DEFAULT false,
            ADD COLUMN description text,
            ADD CONSTRAINT ck_ledger_account_description_len CHECK (description IS NULL OR char_length(description) <= 500),
            ADD CONSTRAINT ck_ledger_account_group_money CHECK (NOT is_group OR finance_account_id IS NULL),
            ADD CONSTRAINT ck_ledger_account_parent_self CHECK (parent_id IS NULL OR parent_id <> id)
        """
    )
    op.execute("CREATE INDEX idx_ledger_account_parent ON public.ledger_account (parent_id) WHERE parent_id IS NOT NULL")
    # Bestand: doppelte Nummern je Mandant (nicht archiviert) - das zweite Konto verliert die Nummer
    op.execute(
        """
        WITH ranked AS (
            SELECT id, number, row_number() OVER (PARTITION BY tenant_id, number ORDER BY is_system DESC, id) AS rn
              FROM public.ledger_account
             WHERE number IS NOT NULL AND NOT is_archived
        ), cleared AS (
            UPDATE public.ledger_account la SET number = NULL
              FROM ranked r
             WHERE la.id = r.id AND r.rn > 1
            RETURNING la.tenant_id, la.id, la.public_id, r.number AS old_number
        )
        INSERT INTO public.audit_log (tenant_id, action, entity_type, details_json)
        SELECT tenant_id, 'finance.account_numbers_deduplicated', 'tenant',
               jsonb_build_object(
                   'migration', '1700_accounting_chart', 'cleared', count(*),
                   -- je Konto die verlorene Nummer: Hinweis im Kontenplan (accounting_service) und Rückbau
                   'accounts', jsonb_agg(jsonb_build_object('account_id', id, 'public_id', public_id, 'number', old_number) ORDER BY id)
               )
          FROM cleared
         GROUP BY tenant_id
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_ledger_account_number ON public.ledger_account (tenant_id, number) "
        "WHERE number IS NOT NULL AND NOT is_archived"
    )
    op.execute(ACCOUNT_GUARD)
    op.execute(
        "CREATE TRIGGER trg_ledger_account_guard BEFORE INSERT OR UPDATE OF parent_id, is_group, kind, tenant_id, finance_account_id, number "
        "ON public.ledger_account FOR EACH ROW EXECUTE FUNCTION public.hocx_ledger_account_guard()"
    )
    op.execute(LINE_NOT_GROUP)
    op.execute(
        "CREATE TRIGGER trg_ledger_line_not_group BEFORE INSERT OR UPDATE OF ledger_account_id "
        "ON public.ledger_line FOR EACH ROW EXECUTE FUNCTION public.hocx_ledger_line_not_group()"
    )
    op.execute(POST_TRANSACTION)
    op.execute(REPAIR_REVERSALS)
    op.execute(SNAPSHOT)


def _settings() -> None:
    op.execute(
        """
        CREATE TABLE public.tenant_finance_settings (
            tenant_id bigint PRIMARY KEY REFERENCES tenant(id) ON DELETE CASCADE,
            accounting_enabled boolean NOT NULL DEFAULT false,
            accounting_enabled_at timestamptz,
            accounting_chart text,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            CONSTRAINT ck_tenant_finance_settings_chart CHECK (accounting_chart IS NULL OR accounting_chart IN ('jugendverein', 'verein')),
            CONSTRAINT ck_tenant_finance_settings_enabled CHECK (
                NOT accounting_enabled OR (accounting_enabled_at IS NOT NULL AND accounting_chart IS NOT NULL)
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_tenant_finance_settings_updated_by ON public.tenant_finance_settings (updated_by) WHERE updated_by IS NOT NULL")
    op.execute(f"CREATE POLICY tenant_isolation ON public.tenant_finance_settings FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.tenant_finance_settings ENABLE ROW LEVEL SECURITY")
    # Ausdrücklich: Connector, Assistent, Abgabebox und Foto-Dienst lesen die Finanzeinstellungen nie
    for role in ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker"):
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.tenant_finance_settings FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def _features_and_permission() -> None:
    for code, name, description in FEATURES:
        op.execute(
            f"INSERT INTO feature (code, name, description) VALUES ({_quote(code)}, {_quote(name)}, {_quote(description)}) "  # sql-ok: Literale aus dieser Migration
            "ON CONFLICT (code) DO NOTHING"
        )
    op.execute(f"INSERT INTO permission (key) VALUES ({_quote(PERMISSION)}) ON CONFLICT DO NOTHING")  # sql-ok: Literal aus dieser Migration


def upgrade() -> None:
    # Ausstehende Ereignisse des zurückgestellten Soll=Haben-Triggers (frühere Migrationen derselben
    # Deploy-Transaktion) vor dem Umbau ausführen (Lehre 1.13.1)
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _chart()
    _settings()
    _features_and_permission()
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(f"DELETE FROM tenant_role_permission WHERE permission_key = {_quote(PERMISSION)}")  # sql-ok: Literal aus dieser Migration
    op.execute(f"DELETE FROM permission WHERE key = {_quote(PERMISSION)}")  # sql-ok: Literal aus dieser Migration
    for code, _name, _description in FEATURES:
        for table, column in (("tenant_feature", "feature_code"), ("plan_feature", "feature_code"), ("feature", "code")):
            op.execute(f"DELETE FROM {table} WHERE {column} = {_quote(code)}")  # sql-ok: feste Bezeichner und Literale
    op.execute("DROP TABLE IF EXISTS public.tenant_finance_settings")
    op.execute(SNAPSHOT_0880)
    op.execute(_M0880.POST_TRANSACTION)
    op.execute("DROP TRIGGER IF EXISTS trg_ledger_line_not_group ON public.ledger_line")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_ledger_line_not_group()")
    op.execute("DROP TRIGGER IF EXISTS trg_ledger_account_guard ON public.ledger_account")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_ledger_account_guard()")
    op.execute("DROP INDEX IF EXISTS public.uq_ledger_account_number")
    op.execute(RESTORE_NUMBERS)
    op.execute("DROP INDEX IF EXISTS public.idx_ledger_account_parent")
    op.execute(
        "ALTER TABLE public.ledger_account "
        "DROP CONSTRAINT IF EXISTS ck_ledger_account_parent_self, DROP CONSTRAINT IF EXISTS ck_ledger_account_group_money, "
        "DROP CONSTRAINT IF EXISTS ck_ledger_account_description_len, "
        "DROP COLUMN IF EXISTS description, DROP COLUMN IF EXISTS is_group, DROP COLUMN IF EXISTS parent_id"
    )
    op.execute("SET CONSTRAINTS ALL DEFERRED")
