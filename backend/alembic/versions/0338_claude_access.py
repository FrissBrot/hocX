"""Claude-Zugriff (MCP-Connector, nur lesend, hocX 1.8.0): Feature, Tabellen, Notschalter.

Plan: audit-reports/plans/2026-11-28-claude-zugriff-mcp-plan.md (Abschnitt 3, Entscheide des Users).

- Feature ``claude_access`` (Modul Verwaltung, ``downgrade: blocked``): neu, darum für keinen
  bestehenden Mandanten und keinen Plan vorgegeben (kein Bestandsschutz-Backfill - es gab die
  Funktion vorher nicht). Die Plattform-Administration schaltet es je Mandant bzw. Plan ein.
- ``claude_access_platform`` (eine Zeile, Plattformdaten ohne Mandant): globaler Notschalter,
  Standard **aus**.
- ``claude_access_tenant``: Freigabe des Vereins, Obergrenze je Bereich (alles aus), Benutzermodus
  (Standard «nur ausgewählte», Entscheid 8), höchster Ablauf (365 Tage, Entscheid 3), erzwungene
  Namensmaskierung (Entscheid 5), Originale (Entscheid 9).
- ``claude_access_user``: Freischaltung bzw. Sperre einer Person (Sperre schlägt immer).
- ``claude_connection``: Verbindung einer Person (Bereiche und Filter als validiertes JSON).
- ``claude_connection_token``: Zugriffs-/Refresh-Tokens nur als SHA-256-Hash (kein Klartext, keine
  verschlüsselte Kopie), Familie für die Rotation.
- ``claude_access_log``: datensparsames Zugriffsprotokoll (Werkzeug, Bereich, Ergebnis, Anzahl,
  höchstens 50 Public-IDs; keine Inhalte, keine Suchbegriffe, keine IP). 90 Tage (Job
  claude_access_cleanup).

Alle Mandantentabellen: tenant_id NOT NULL, FK ON DELETE CASCADE, RLS-Policy (SECURITY-RULES §2.1).
Löschjournal: neue Art ``claude_connection`` - ein Restore von vor einem Widerruf darf die Verbindung
nicht wieder aufleben lassen.

Hinweis Zusammenführung: auf einem parallelen Zweig belegt 0337_video_assets die Nummer 0337; diese
Revision hängt bewusst an 0336 und muss beim Merge hinter 0337 umgehängt werden.

Revision ID: 0338_claude_access
Revises: 0336_erasure_journal_waived
Create Date: 2026-11-29
"""

from __future__ import annotations

from alembic import op

revision = "0338_claude_access"
down_revision = "0336_erasure_journal_waived"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
TENANT_TABLES = ("claude_access_tenant", "claude_access_user", "claude_connection", "claude_connection_token", "claude_access_log")

ERASURE_KINDS_OLD = ("tenant", "app_user", "protocol", "event", "submission_assignment", "submission_upload", "stored_file")
ERASURE_KINDS_NEW = ERASURE_KINDS_OLD + ("claude_connection",)


def _kinds(kinds: tuple[str, ...]) -> str:
    return ", ".join(f"'{kind}'" for kind in kinds)


def upgrade() -> None:
    op.execute(
        "INSERT INTO feature (code, name, description) VALUES ('claude_access', 'Claude-Zugriff', "
        "'Mitglieder verbinden ausgewählte Vereinsdaten nur lesend mit ihrem eigenen Claude') ON CONFLICT (code) DO NOTHING"
    )
    op.execute(
        """
        CREATE TABLE claude_access_platform (
            id boolean PRIMARY KEY DEFAULT true,
            enabled boolean NOT NULL DEFAULT false,
            updated_at timestamptz NOT NULL DEFAULT now(),
            updated_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            CONSTRAINT ck_claude_access_platform_single CHECK (id)
        )
        """
    )
    op.execute("INSERT INTO claude_access_platform (id) VALUES (true)")

    op.execute(
        """
        CREATE TABLE claude_access_tenant (
            tenant_id bigint PRIMARY KEY REFERENCES tenant(id) ON DELETE CASCADE,
            enabled boolean NOT NULL DEFAULT false,
            area_protocols boolean NOT NULL DEFAULT false,
            area_photos boolean NOT NULL DEFAULT false,
            area_files boolean NOT NULL DEFAULT false,
            area_submissions boolean NOT NULL DEFAULT false,
            area_todos boolean NOT NULL DEFAULT false,
            area_events boolean NOT NULL DEFAULT false,
            allow_photo_originals boolean NOT NULL DEFAULT false,
            user_mode text NOT NULL DEFAULT 'only_listed',
            max_expiry_days integer NOT NULL DEFAULT 365,
            force_name_masking boolean NOT NULL DEFAULT false,
            acknowledged_at timestamptz,
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_claude_access_tenant_user_mode CHECK (user_mode IN ('only_listed', 'all_allowed')),
            CONSTRAINT ck_claude_access_tenant_expiry CHECK (max_expiry_days BETWEEN 1 AND 365)
        )
        """
    )
    op.execute("CREATE INDEX idx_claude_access_tenant_updated_by ON claude_access_tenant (updated_by)")

    op.execute(
        """
        CREATE TABLE claude_access_user (
            user_id bigint PRIMARY KEY REFERENCES app_user(id) ON DELETE CASCADE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            state text NOT NULL,
            set_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            set_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_claude_access_user_state CHECK (state IN ('allowed', 'blocked'))
        )
        """
    )
    op.execute("CREATE INDEX idx_claude_access_user_tenant ON claude_access_user (tenant_id)")
    op.execute("CREATE INDEX idx_claude_access_user_set_by ON claude_access_user (set_by)")

    op.execute(
        """
        CREATE TABLE claude_connection (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7() UNIQUE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            name text NOT NULL,
            status text NOT NULL DEFAULT 'pending',
            config jsonb NOT NULL,
            pending_until timestamptz,
            client_id text,
            client_host text,
            resource text,
            authorized_at timestamptz,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            revoked_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            revoke_reason text,
            ended_at timestamptz,
            last_used_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_claude_connection_status CHECK (status IN ('pending', 'active', 'revoked', 'expired')),
            CONSTRAINT ck_claude_connection_name CHECK (length(btrim(name)) BETWEEN 1 AND 80),
            CONSTRAINT ck_claude_connection_config CHECK (jsonb_typeof(config) = 'object'),
            CONSTRAINT ck_claude_connection_revoke_reason CHECK (
                revoke_reason IS NULL OR revoke_reason IN ('user', 'admin', 'client', 'reuse_detected', 'restore')
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_claude_connection_tenant ON claude_connection (tenant_id, status)")
    op.execute("CREATE INDEX idx_claude_connection_user ON claude_connection (user_id, status)")
    op.execute("CREATE INDEX idx_claude_connection_revoked_by ON claude_connection (revoked_by)")
    op.execute("CREATE INDEX idx_claude_connection_ended ON claude_connection (ended_at) WHERE ended_at IS NOT NULL")
    op.execute(
        "CREATE TRIGGER trg_claude_connection_updated_at BEFORE UPDATE ON public.claude_connection "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )
    op.execute(
        "CREATE TRIGGER trg_claude_access_tenant_updated_at BEFORE UPDATE ON public.claude_access_tenant "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )

    op.execute(
        """
        CREATE TABLE claude_connection_token (
            id bigserial PRIMARY KEY,
            connection_id bigint NOT NULL REFERENCES claude_connection(id) ON DELETE CASCADE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            kind text NOT NULL,
            token_hash text NOT NULL UNIQUE,
            family_id uuid NOT NULL,
            expires_at timestamptz NOT NULL,
            used_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_claude_connection_token_kind CHECK (kind IN ('access', 'refresh')),
            CONSTRAINT ck_claude_connection_token_hash CHECK (length(token_hash) = 64)
        )
        """
    )
    op.execute("CREATE INDEX idx_claude_connection_token_connection ON claude_connection_token (connection_id)")
    op.execute("CREATE INDEX idx_claude_connection_token_tenant ON claude_connection_token (tenant_id)")
    op.execute("CREATE INDEX idx_claude_connection_token_expires ON claude_connection_token (expires_at)")

    op.execute(
        """
        CREATE TABLE claude_access_log (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            connection_id bigint NOT NULL REFERENCES claude_connection(id) ON DELETE CASCADE,
            user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            at timestamptz NOT NULL DEFAULT now(),
            tool text NOT NULL,
            area text,
            outcome text NOT NULL,
            deny_reason text,
            object_count integer NOT NULL DEFAULT 0,
            object_ids uuid[] NOT NULL DEFAULT '{}',
            bytes_out integer NOT NULL DEFAULT 0,
            duration_ms integer NOT NULL DEFAULT 0,
            CONSTRAINT ck_claude_access_log_outcome CHECK (outcome IN ('ok', 'denied', 'limited', 'error')),
            CONSTRAINT ck_claude_access_log_object_ids CHECK (cardinality(object_ids) <= 50),
            CONSTRAINT ck_claude_access_log_tool CHECK (length(tool) BETWEEN 1 AND 64)
        )
        """
    )
    op.execute("CREATE INDEX idx_claude_access_log_connection ON claude_access_log (connection_id, at DESC)")
    op.execute("CREATE INDEX idx_claude_access_log_tenant_at ON claude_access_log (tenant_id, at)")
    op.execute("CREATE INDEX idx_claude_access_log_user ON claude_access_log (user_id)")
    op.execute("CREATE INDEX idx_claude_access_log_at ON claude_access_log (at)")

    for table in TENANT_TABLES:
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Bezeichner und Policy-Ausdrücke
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname

    op.execute("ALTER TABLE erasure_journal DROP CONSTRAINT ck_erasure_journal_kind")
    op.execute(f"ALTER TABLE erasure_journal ADD CONSTRAINT ck_erasure_journal_kind CHECK (kind IN ({_kinds(ERASURE_KINDS_NEW)}))")  # sql-ok: feste Arten aus dieser Migration


def downgrade() -> None:
    op.execute("DELETE FROM erasure_journal WHERE kind = 'claude_connection'")
    op.execute("ALTER TABLE erasure_journal DROP CONSTRAINT ck_erasure_journal_kind")
    op.execute(f"ALTER TABLE erasure_journal ADD CONSTRAINT ck_erasure_journal_kind CHECK (kind IN ({_kinds(ERASURE_KINDS_OLD)}))")  # sql-ok: feste Arten aus dieser Migration
    for table in ("claude_access_log", "claude_connection_token", "claude_connection", "claude_access_user", "claude_access_tenant", "claude_access_platform"):
        op.execute(f"DROP TABLE IF EXISTS {table}")  # sql-ok: feste Tabellennamen
    op.execute("DELETE FROM plan_feature WHERE feature_code = 'claude_access'")
    op.execute("DELETE FROM tenant_feature WHERE feature_code = 'claude_access'")
    op.execute("DELETE FROM feature WHERE code = 'claude_access'")
