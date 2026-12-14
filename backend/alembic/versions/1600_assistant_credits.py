"""KI-Assistent B1 (hocX 1.17): Monatskonto, Reservierung, Tarif je Stufe, Gratis-Kontingent am Abo,
Plattform-Monatsbudget.

Plan: audit-reports/plans/release-1.17/ki-assistent-A2-B-PRUEFUNG.md (Abschnitt 4, Entscheide 14.12.).

- ``plan.included_assistant_credits``: Gratis-Kontingent je Abo und Monat (NULL = keines).
- ``assistant_platform``: Monatsbudget in Franken Einkauf (NULL = keines), Tageslimit je Person für
  Hilfe-Fragen bei leerem Kontingent, Grund des Notschalters (``manual`` / ``budget``) und Monat
  einer Budget-Pause (der Job ``assistant_credits`` hebt sie im neuen Monat auf).
- ``assistant_usage_month`` (Organisation, Monat): abgebuchte und reservierte Einheiten
  («Fragen»), gemessene Credits, Einkauf in Mikrofranken, Fragen je Stufe, Tokens. **Bleibt
  bestehen** (Rechnungsbeleg ohne Personenbezug), anders als ``assistant_question`` (90 Tage).
- ``assistant_credit_hold``: eine Reservierung je Frage (``reserved`` -> ``settled``/``released``).
  Abrechnen und Freigeben ändern nur eine Zeile im Zustand ``reserved`` - eine Wiederholung bucht
  nie doppelt. Abgeschlossene Zeilen löscht der Job nach zwei Tagen, hängende gibt er frei.
- ``assistant_platform_month`` (Plattformdaten, ohne Mandant): Einkauf aller Organisationen je
  Monat für das Monatsbudget.
- Modelltabelle (``assistant_platform.models``): Stufen M (Daten) und L (gründlich) sowie je Stufe
  ``tariff`` (abgebuchte «Fragen») und Einkaufspreise ``price_in``/``price_out`` (CHF je 1 Mio.
  Tokens) werden Pflicht. Die gespeicherte Tabelle wird ergänzt, eigene Werte bleiben - sonst fiele
  das Lesen still auf die Standardtabelle zurück (Falle laut PRUEFUNG 2.2).

Mandantentabellen: tenant_id NOT NULL, FK ON DELETE CASCADE, RLS-Policy (SECURITY-RULES §2.1).

Revision ID: 1600_assistant_credits
Revises: 1510_contact_details_permission
Create Date: 2026-12-14
"""

from alembic import op

revision = "1600_assistant_credits"
down_revision = "1510_contact_details_permission"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
TENANT_TABLES = ("assistant_usage_month", "assistant_credit_hold")

# Ergänzung je Stufe (Plan 2026-12-10 Abschnitt 2/6, Tarif PRUEFUNG 4.2): eigene Werte bleiben, nur
# fehlende Schlüssel und fehlende Stufen kommen dazu. R wird nie abgebucht (Tarif 0).
STAGE_DEFAULTS = {
    "R": '{"tariff": 0, "price_in": 0.20, "price_out": 0.40}',
    "S": '{"tariff": 1, "price_in": 0.20, "price_out": 0.40}',
}
NEW_STAGES = {
    "M": (
        '{"model": "mistralai/Mistral-Small-4-119B-2603", "fallback": "google/gemma-4-31B-it", "max_tokens": 900, '
        '"weight_in": 0.16, "weight_out": 0.60, "tariff": 5, "price_in": 0.20, "price_out": 0.75}'
    ),
    "L": (
        '{"model": "mistralai/Mistral-Small-4-119B-2603", "fallback": null, "max_tokens": 2500, '
        '"weight_in": 0.16, "weight_out": 0.60, "tariff": 25, "price_in": 0.20, "price_out": 0.75}'
    ),
}


def upgrade() -> None:
    op.execute(
        "ALTER TABLE plan ADD COLUMN included_assistant_credits integer, ADD CONSTRAINT ck_plan_included_assistant_credits "
        "CHECK (included_assistant_credits IS NULL OR included_assistant_credits BETWEEN 0 AND 10000000)"
    )
    op.execute(
        """
        ALTER TABLE assistant_platform
            ADD COLUMN monthly_budget_chf integer,
            ADD COLUMN help_per_day integer NOT NULL DEFAULT 20,
            ADD COLUMN paused_reason text,
            ADD COLUMN paused_month date,
            ADD CONSTRAINT ck_assistant_platform_budget CHECK (monthly_budget_chf IS NULL OR monthly_budget_chf BETWEEN 0 AND 1000000),
            ADD CONSTRAINT ck_assistant_platform_help_per_day CHECK (help_per_day BETWEEN 1 AND 500),
            ADD CONSTRAINT ck_assistant_platform_paused_reason CHECK (paused_reason IS NULL OR paused_reason IN ('manual', 'budget'))
        """
    )
    # Bestehender Notschalter gilt als von Hand gesetzt
    op.execute("UPDATE assistant_platform SET paused_reason = 'manual' WHERE paused")

    op.execute(
        """
        CREATE TABLE assistant_usage_month (
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            month date NOT NULL,
            booked integer NOT NULL DEFAULT 0,
            reserved integer NOT NULL DEFAULT 0,
            measured integer NOT NULL DEFAULT 0,
            cost_uchf bigint NOT NULL DEFAULT 0,
            questions_help integer NOT NULL DEFAULT 0,
            questions_data integer NOT NULL DEFAULT 0,
            questions_deep integer NOT NULL DEFAULT 0,
            questions_free integer NOT NULL DEFAULT 0,
            tokens_in bigint NOT NULL DEFAULT 0,
            tokens_out bigint NOT NULL DEFAULT 0,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, month),
            CONSTRAINT ck_assistant_usage_month_first CHECK (extract(day FROM month) = 1),
            CONSTRAINT ck_assistant_usage_month_counts CHECK (
                booked >= 0 AND reserved >= 0 AND measured >= 0 AND cost_uchf >= 0 AND questions_help >= 0
                AND questions_data >= 0 AND questions_deep >= 0 AND questions_free >= 0 AND tokens_in >= 0 AND tokens_out >= 0
            )
        )
        """
    )
    op.execute(
        """
        CREATE TABLE assistant_credit_hold (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id bigint NOT NULL,
            month date NOT NULL,
            stage text NOT NULL,
            amount integer NOT NULL,
            state text NOT NULL DEFAULT 'reserved',
            created_at timestamptz NOT NULL DEFAULT now(),
            closed_at timestamptz,
            FOREIGN KEY (tenant_id, month) REFERENCES assistant_usage_month (tenant_id, month) ON DELETE CASCADE,
            CONSTRAINT ck_assistant_credit_hold_stage CHECK (stage IN ('S', 'M', 'L')),
            CONSTRAINT ck_assistant_credit_hold_amount CHECK (amount > 0),
            CONSTRAINT ck_assistant_credit_hold_state CHECK (state IN ('reserved', 'settled', 'released')),
            CONSTRAINT ck_assistant_credit_hold_closed CHECK ((state = 'reserved') = (closed_at IS NULL))
        )
        """
    )
    op.execute("CREATE INDEX idx_assistant_credit_hold_tenant_month ON assistant_credit_hold (tenant_id, month)")
    op.execute("CREATE INDEX idx_assistant_credit_hold_open ON assistant_credit_hold (created_at) WHERE state = 'reserved'")
    op.execute("CREATE INDEX idx_assistant_credit_hold_closed ON assistant_credit_hold (closed_at) WHERE state <> 'reserved'")
    op.execute(
        """
        CREATE TABLE assistant_platform_month (
            month date PRIMARY KEY,
            cost_uchf bigint NOT NULL DEFAULT 0,
            budget_paused_at timestamptz,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_assistant_platform_month_first CHECK (extract(day FROM month) = 1),
            CONSTRAINT ck_assistant_platform_month_cost CHECK (cost_uchf >= 0)
        )
        """
    )
    for table in TENANT_TABLES:
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Bezeichner und Policy-Ausdrücke
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname

    # Modelltabelle ergänzen: fehlende Schlüssel je Stufe (eigene Werte gehen vor) und fehlende Stufen.
    # Eine leere oder kaputte Tabelle (kein Objekt mit R und S) bleibt, wie sie ist - das Lesen nimmt
    # dann wie bisher die Standardtabelle.
    for stage, defaults in STAGE_DEFAULTS.items():
        op.execute(
            f"UPDATE assistant_platform SET models = jsonb_set(models, '{{{stage}}}', '{defaults}'::jsonb || (models -> '{stage}')) "
            f"WHERE jsonb_typeof(models -> '{stage}') = 'object'"
        )  # sql-ok: feste Literale aus dieser Migration
    for stage, value in NEW_STAGES.items():
        op.execute(
            f"UPDATE assistant_platform SET models = models || jsonb_build_object('{stage}', '{value}'::jsonb) "
            f"WHERE NOT models ? '{stage}' AND jsonb_typeof(models -> 'S') = 'object'"
        )  # sql-ok: feste Literale aus dieser Migration


def downgrade() -> None:
    op.execute("UPDATE assistant_platform SET models = (models - 'M' - 'L')")
    for stage in STAGE_DEFAULTS:
        op.execute(
            f"UPDATE assistant_platform SET models = jsonb_set(models, '{{{stage}}}', (models -> '{stage}') - 'tariff' - 'price_in' - 'price_out') "
            f"WHERE jsonb_typeof(models -> '{stage}') = 'object'"
        )  # sql-ok: feste Literale aus dieser Migration
    for table in ("assistant_credit_hold", "assistant_usage_month", "assistant_platform_month"):
        op.execute(f"DROP TABLE IF EXISTS {table}")  # sql-ok: feste Tabellennamen
    op.execute(
        "ALTER TABLE assistant_platform DROP CONSTRAINT IF EXISTS ck_assistant_platform_budget, "
        "DROP CONSTRAINT IF EXISTS ck_assistant_platform_help_per_day, DROP CONSTRAINT IF EXISTS ck_assistant_platform_paused_reason, "
        "DROP COLUMN IF EXISTS monthly_budget_chf, DROP COLUMN IF EXISTS help_per_day, DROP COLUMN IF EXISTS paused_reason, "
        "DROP COLUMN IF EXISTS paused_month"
    )
    op.execute("ALTER TABLE plan DROP CONSTRAINT IF EXISTS ck_plan_included_assistant_credits, DROP COLUMN IF EXISTS included_assistant_credits")
