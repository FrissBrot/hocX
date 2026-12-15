"""KI-Assistent: Kostendeckel je Organisation und atomarer Tageszähler der Gratis-Hilfe (hocX 1.17,
Nachtrag zu B1; PRUEFUNG ``ki-assistent-A2-B-PRUEFUNG.md``, Abschnitt «Offen aus B1»).

- ``plan.assistant_cost_cap_rp``: Standard-Kostendeckel je Abo und Monat in Rappen Einkauf (intern
  gemessen, ``assistant_usage_month.cost_uchf``); NULL = kein Deckel.
- ``assistant_tenant.cost_cap_override`` / ``cost_cap_rp``: Abweichung je Organisation (nur
  Plattform-Konsole). ``override`` = true: es gilt ``cost_cap_rp`` (NULL = kein Deckel), sonst der
  Wert des Abos. Der bestehende Wächter-Trigger schützt die Spalten wie das Pilot-Kennzeichen: mit
  gebundenem Mandanten bleiben sie unverändert bzw. aus.
- ``assistant_help_day``: Hilfe-Fragen ohne Abbuchung je Person und Tag (Schweizer Zeit). Gezählt
  wird mit einer einzigen bedingten UPSERT-Anweisung vor dem Modellaufruf - parallele Anfragen
  überschreiten das Tageslimit nicht. Der Job ``assistant_credits`` löscht Zeilen nach zwei Tagen.

Mandantentabelle: tenant_id NOT NULL, FK auf die Person (CASCADE), RLS-Policy (SECURITY-RULES §2.1).

Revision ID: 1605_assistant_cost_cap
Revises: 1600_assistant_credits
Create Date: 2026-12-14
"""

from alembic import op

revision = "1605_assistant_cost_cap"
down_revision = "1600_assistant_credits"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
CAP_CHECK = "BETWEEN 0 AND 10000000"

_GUARD = """
        CREATE OR REPLACE FUNCTION public.hocx_assistant_tenant_pilot_guard() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = public
        AS $$
        BEGIN
            IF NULLIF(current_setting('app.tenant_id', true), '') IS NOT NULL THEN
                IF TG_OP = 'INSERT' THEN
                    NEW.pilot := false;{insert_extra}
                ELSE
                    NEW.pilot := OLD.pilot;{update_extra}
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
"""


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE plan ADD COLUMN assistant_cost_cap_rp integer, ADD CONSTRAINT ck_plan_assistant_cost_cap "
        f"CHECK (assistant_cost_cap_rp IS NULL OR assistant_cost_cap_rp {CAP_CHECK})"
    )  # sql-ok: feste Bezeichner
    op.execute(
        f"""
        ALTER TABLE assistant_tenant
            ADD COLUMN cost_cap_override boolean NOT NULL DEFAULT false,
            ADD COLUMN cost_cap_rp integer,
            ADD CONSTRAINT ck_assistant_tenant_cost_cap CHECK (cost_cap_rp IS NULL OR cost_cap_rp {CAP_CHECK})
        """
    )  # sql-ok: feste Bezeichner
    op.execute(_GUARD.format(
        insert_extra="\n                    NEW.cost_cap_override := false;\n                    NEW.cost_cap_rp := NULL;",
        update_extra="\n                    NEW.cost_cap_override := OLD.cost_cap_override;\n                    NEW.cost_cap_rp := OLD.cost_cap_rp;",
    ))
    op.execute(
        """
        CREATE TABLE assistant_help_day (
            tenant_id bigint NOT NULL,
            user_id bigint NOT NULL,
            day date NOT NULL,
            count integer NOT NULL DEFAULT 0,
            PRIMARY KEY (tenant_id, user_id, day),
            FOREIGN KEY (tenant_id, user_id) REFERENCES app_user (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_assistant_help_day_count CHECK (count >= 0)
        )
        """
    )
    op.execute("CREATE INDEX idx_assistant_help_day_day ON assistant_help_day (day)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.assistant_help_day FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy-Ausdrücke
    op.execute("ALTER TABLE public.assistant_help_day ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS assistant_help_day")
    op.execute(_GUARD.format(insert_extra="", update_extra=""))
    op.execute(
        "ALTER TABLE assistant_tenant DROP CONSTRAINT IF EXISTS ck_assistant_tenant_cost_cap, "
        "DROP COLUMN IF EXISTS cost_cap_override, DROP COLUMN IF EXISTS cost_cap_rp"
    )
    op.execute("ALTER TABLE plan DROP CONSTRAINT IF EXISTS ck_plan_assistant_cost_cap, DROP COLUMN IF EXISTS assistant_cost_cap_rp")
