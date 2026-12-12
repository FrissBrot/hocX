"""KI-Assistent A1 (Hilfe, hocX 1.16): Feature, Recht, Freigaben, Zählung ohne Inhalte.

Plan: audit-reports/plans/2026-12-10-ki-assistent-infomaniak.md (Entscheide 10.12.) und
design-assistent-2026-12-10/PRUEFUNG.md (v2: Admin-Konsole).

- Feature ``assistant`` (Modul Verwaltung, ``downgrade: blocked``): neu, für keinen bestehenden
  Mandanten und keinen Plan vorgegeben (wie ``claude_access``). Die Plattform-Administration ordnet
  es Plänen bzw. Mandanten zu.
- Recht ``assistant.use`` (Entscheid 10.12.: in A1 standardmässig für alle Rollen): allen
  Standardrollen (admin hat ohnehin alle Rechte) und den eigenen Rollen bestehender Mandanten;
  ``hocx_seed_tenant_roles`` gibt es neuen Mandanten. Ein Admin kann es einer Rolle entziehen.
- ``assistant_platform`` (eine Zeile, Plattformdaten ohne Mandant): Verfügbarkeit dreistufig
  (``none`` / ``pilot`` / ``all``, Standard **none**), Notschalter (pausiert), Grenzen und die
  Modelltabelle je Stufe (Konsole, nur Owner, mit Audit). Anbieter, Endpunkt und Schlüssel stehen
  nie hier, nur in der Server-Konfiguration.
- ``assistant_tenant``: Opt-in der Organisation (Standard aus) und Pilot-Kennzeichen (setzt nur
  die Plattform-Administration).
- ``assistant_question``: eine Zeile je Frage **ohne Inhalt** (kein Fragetext, keine Antwort, keine
  Suchbegriffe): Bereich der Seite, Pfad, Ergebnis, Modell, Tokens, Credits, Dauer, Daumen.
  Aufbewahrung 90 Tage (Job ``assistant_cleanup``).

Alle Mandantentabellen: tenant_id NOT NULL, FK ON DELETE CASCADE, RLS-Policy (SECURITY-RULES §2.1).

Revision ID: 1110_assistant_a1
Revises: 1100_protocol_classification
Create Date: 2026-12-12
"""

from __future__ import annotations

from alembic import op

revision = "1110_assistant_a1"
down_revision = "1100_protocol_classification"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
TENANT_TABLES = ("assistant_tenant", "assistant_question")

# Standardrollen wie permissions/catalog.json (system_roles), Stand nach 1020_classification_foundation
# plus assistant.use; admin hat keine Zeilen = alle Rechte. tests/test_assistant_a1.py vergleicht.
SYSTEM_ROLE_MAX: dict[str, int] = {"admin": 2, "president": 2, "writer": 1, "kassier": 2, "reader": 1}
PREVIOUS_SYSTEM_ROLES: dict[str, tuple[str, ...]] = {
    "president": (
        "meetings.read", "meetings.read_drafts", "meetings.approve", "todos.complete_own", "todos.read_all",
        "participants.read", "participants.contacts", "finances.read", "reports.personal", "files.read", "photos.read",
        "submissions.read",
    ),
    "writer": (
        "meetings.read", "meetings.read_drafts", "meetings.edit", "meetings.approve", "todos.complete_own",
        "templates.edit", "participants.read", "participants.contacts", "participants.manage", "finances.read",
        "reports.personal", "files.read", "files.manage", "photos.read", "photos.manage", "time_markers.manage",
        "sharing.public", "submissions.read", "submissions.review", "submissions.manage",
    ),
    "kassier": (
        "meetings.read", "meetings.read_drafts", "todos.complete_own", "finances.read", "finances.manage",
        "fines.manage", "reports.personal", "submissions.read",
    ),
    "reader": ("meetings.read", "todos.complete_own"),
}
SYSTEM_ROLES: dict[str, tuple[str, ...]] = {role: keys + ("assistant.use",) for role, keys in PREVIOUS_SYSTEM_ROLES.items()}

# Modelltabelle (Entscheid 10.12.: nur stabile Modelle). R = Einordnung, S = einfache Hilfe (A1);
# M/L folgen mit A2. Gewichte = Credits je 1000 Tokens (Plan 6, Faktor 4 auf Einkauf).
DEFAULT_MODELS = (
    '{"R": {"model": "google/gemma-4-31B-it", "fallback": "mistralai/Ministral-3-14B-Instruct-2512", '
    '"max_tokens": 200, "weight_in": 0.16, "weight_out": 0.32}, '
    '"S": {"model": "google/gemma-4-31B-it", "fallback": "mistralai/Ministral-3-14B-Instruct-2512", '
    '"max_tokens": 700, "weight_in": 0.16, "weight_out": 0.32}}'
)


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _seed_function(system_roles: dict[str, tuple[str, ...]]) -> str:
    """Gleiche Signatur und Eigenschaften wie 1020 (plpgsql, kein SECURITY DEFINER, fester search_path)."""
    pairs = ", ".join(f"({_quote(role)}, {_quote(key)})" for role, keys in system_roles.items() for key in keys)
    roles = ", ".join(f"({_quote(role)}, {level})" for role, level in SYSTEM_ROLE_MAX.items())
    return f"""
        CREATE OR REPLACE FUNCTION public.hocx_seed_tenant_roles(p_tenant_id bigint) RETURNS void
            LANGUAGE plpgsql
            SET search_path = public
        AS $$
        BEGIN
            INSERT INTO tenant_role (tenant_id, system_key, max_classification)
            SELECT p_tenant_id, v.k, v.m FROM (VALUES {roles}) AS v(k, m)
            ON CONFLICT DO NOTHING;
            INSERT INTO tenant_role_permission (role_id, permission_key)
            SELECT r.id, v.permission_key
              FROM tenant_role r
              JOIN (VALUES {pairs}) AS v(system_key, permission_key) ON v.system_key = r.system_key
             WHERE r.tenant_id = p_tenant_id
            ON CONFLICT DO NOTHING;
        END
        $$
    """  # sql-ok: feste Literale aus dieser Migration


def upgrade() -> None:
    # 1. Schema
    op.execute(
        """
        CREATE TABLE assistant_platform (
            id boolean PRIMARY KEY DEFAULT true,
            availability text NOT NULL DEFAULT 'none',
            paused boolean NOT NULL DEFAULT false,
            user_per_minute integer NOT NULL DEFAULT 6,
            max_question_chars integer NOT NULL DEFAULT 2000,
            models jsonb NOT NULL DEFAULT '{}'::jsonb,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            CONSTRAINT ck_assistant_platform_single CHECK (id),
            CONSTRAINT ck_assistant_platform_availability CHECK (availability IN ('none', 'pilot', 'all')),
            CONSTRAINT ck_assistant_platform_user_per_minute CHECK (user_per_minute BETWEEN 1 AND 60),
            CONSTRAINT ck_assistant_platform_max_chars CHECK (max_question_chars BETWEEN 200 AND 4000),
            CONSTRAINT ck_assistant_platform_models CHECK (jsonb_typeof(models) = 'object')
        )
        """
    )
    op.execute("CREATE INDEX idx_assistant_platform_updated_by ON assistant_platform (updated_by_admin_id)")
    op.execute(
        """
        CREATE TABLE assistant_tenant (
            tenant_id bigint PRIMARY KEY REFERENCES tenant(id) ON DELETE CASCADE,
            enabled boolean NOT NULL DEFAULT false,
            pilot boolean NOT NULL DEFAULT false,
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX idx_assistant_tenant_updated_by ON assistant_tenant (updated_by)")
    op.execute(
        "CREATE TRIGGER trg_assistant_tenant_updated_at BEFORE UPDATE ON public.assistant_tenant "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )
    op.execute(
        """
        CREATE TABLE assistant_question (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7() UNIQUE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            user_id bigint REFERENCES app_user(id) ON DELETE CASCADE,
            at timestamptz NOT NULL DEFAULT now(),
            area text NOT NULL DEFAULT 'other',
            path text NOT NULL,
            outcome text NOT NULL,
            model text,
            tokens_in integer NOT NULL DEFAULT 0,
            tokens_out integer NOT NULL DEFAULT 0,
            credits integer NOT NULL DEFAULT 0,
            duration_ms integer NOT NULL DEFAULT 0,
            feedback smallint,
            error_code text,
            CONSTRAINT ck_assistant_question_area CHECK (area ~ '^[a-z][a-z_]{0,31}$'),
            CONSTRAINT ck_assistant_question_path CHECK (
                path IN ('rule', 'help', 'navigation', 'access', 'data', 'greeting', 'off_topic', 'unclear')
            ),
            CONSTRAINT ck_assistant_question_outcome CHECK (
                outcome IN ('answered', 'no_source', 'refused', 'greeting', 'data_later', 'error')
            ),
            CONSTRAINT ck_assistant_question_feedback CHECK (feedback IS NULL OR feedback IN (-1, 1)),
            CONSTRAINT ck_assistant_question_model CHECK (model IS NULL OR length(model) BETWEEN 1 AND 120),
            CONSTRAINT ck_assistant_question_error CHECK (error_code IS NULL OR error_code ~ '^[a-z_]{1,40}$'),
            CONSTRAINT ck_assistant_question_counts CHECK (tokens_in >= 0 AND tokens_out >= 0 AND credits >= 0 AND duration_ms >= 0)
        )
        """
    )
    op.execute("CREATE INDEX idx_assistant_question_tenant_at ON assistant_question (tenant_id, at)")
    op.execute("CREATE INDEX idx_assistant_question_user ON assistant_question (user_id)")
    op.execute("CREATE INDEX idx_assistant_question_at ON assistant_question (at)")

    # Pilot-Kennzeichen setzt nur die Plattform (ohne gebundenen Mandanten); mit gebundenem Mandanten
    # bleibt es unverändert bzw. aus, auch wenn ein Pfad die ganze Zeile schriebe
    op.execute(
        """
        CREATE FUNCTION public.hocx_assistant_tenant_pilot_guard() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = public
        AS $$
        BEGIN
            IF NULLIF(current_setting('app.tenant_id', true), '') IS NOT NULL THEN
                IF TG_OP = 'INSERT' THEN
                    NEW.pilot := false;
                ELSE
                    NEW.pilot := OLD.pilot;
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_assistant_tenant_pilot_guard BEFORE INSERT OR UPDATE ON public.assistant_tenant "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_assistant_tenant_pilot_guard()"
    )

    for table in TENANT_TABLES:
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Bezeichner und Policy-Ausdrücke
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname

    # 2. Daten: Feature, Recht, Plattformzeile (aus), Standardrollen und eigene Rollen
    op.execute(
        "INSERT INTO feature (code, name, description) VALUES ('assistant', 'KI-Assistent', "
        "'Hilfe zur Bedienung von hocX, beantwortet von einem europäischen KI-Anbieter') ON CONFLICT (code) DO NOTHING"
    )
    op.execute("INSERT INTO permission (key) VALUES ('assistant.use') ON CONFLICT DO NOTHING")
    op.execute(f"INSERT INTO assistant_platform (id, models) VALUES (true, {_quote(DEFAULT_MODELS)}::jsonb)")  # sql-ok: Literal aus dieser Migration
    # Alle Rollen ausser admin (alle Rechte ohne Zeilen): Standardrollen und eigene Rollen (Entscheid 10.12.)
    op.execute(
        "INSERT INTO public.tenant_role_permission (role_id, permission_key) "
        "SELECT r.id, 'assistant.use' FROM public.tenant_role r "
        "WHERE r.system_key IS DISTINCT FROM 'admin' ON CONFLICT DO NOTHING"
    )
    op.execute(_seed_function(SYSTEM_ROLES))


def downgrade() -> None:
    op.execute(_seed_function(PREVIOUS_SYSTEM_ROLES))
    op.execute("DELETE FROM tenant_role_permission WHERE permission_key = 'assistant.use'")
    op.execute("DELETE FROM permission WHERE key = 'assistant.use'")
    for table in ("assistant_question", "assistant_tenant", "assistant_platform"):
        op.execute(f"DROP TABLE IF EXISTS {table}")  # sql-ok: feste Tabellennamen
    op.execute("DROP FUNCTION IF EXISTS public.hocx_assistant_tenant_pilot_guard()")
    op.execute("DELETE FROM plan_feature WHERE feature_code = 'assistant'")
    op.execute("DELETE FROM tenant_feature WHERE feature_code = 'assistant'")
    op.execute("DELETE FROM feature WHERE code = 'assistant'")
