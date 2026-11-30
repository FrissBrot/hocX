"""Kalender-Abo mit Tag-Filter + Pendenzen in Apple Erinnerungen (CalDAV), hocX 1.9.0.

Plan: audit-reports/plans/2026-11-29-kalender-erinnerungen-plan.md (Entscheide des Users).

- ``calendar_feed.filter_tags``: Tags, von denen ein Eintrag mindestens einen tragen muss (leer =
  alles, wie bisher). Termine: ``event.tag``, Pendenzen: ``protocol_todo.tags``.
- ``tenant.caldav_write_allowed``: Vereinseinstellung «Abhaken aus Kalender-Apps erlauben»
  (Standard erlaubt; jede Verbindung ist trotzdem nur lesend, bis die Person es einschaltet).
- ``caldav_connection``: eine Verbindung je Gerät (eigene Liste, eigenes App-Passwort, nur als
  SHA-256-Hash). Widerruf löscht die Zeile und landet im Löschjournal (neue Art
  ``caldav_connection``), damit ein Restore von vor dem Widerruf das Passwort nicht zurückbringt.
- ``caldav_profile_ticket``: einmaliger, kurzlebiger Download des Apple-Konfigurationsprofils
  (Token nur als Hash, Passwort bis zum Abruf Fernet-verschlüsselt, danach gelöscht).

Alle Mandantentabellen: tenant_id NOT NULL, FK ON DELETE CASCADE, RLS-Policy (SECURITY-RULES §2.1).

Nummer bewusst mit Abstand (0350) - parallele Zweige belegen 0339 ff.; beim Zusammenführen hinter
den Kopf des Integrationszweigs umhängen.

Revision ID: 0350_calendar_tags_caldav
Revises: 0338_claude_access
Create Date: 2026-11-29
"""

from __future__ import annotations

from alembic import op

revision = "0350_calendar_tags_caldav"
down_revision = "0338_claude_access"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
TENANT_TABLES = ("caldav_connection", "caldav_profile_ticket")

ERASURE_KINDS_OLD = ("tenant", "app_user", "protocol", "event", "submission_assignment", "submission_upload", "stored_file", "claude_connection")
ERASURE_KINDS_NEW = ERASURE_KINDS_OLD + ("caldav_connection",)


def _kinds(kinds: tuple[str, ...]) -> str:
    return ", ".join(f"'{kind}'" for kind in kinds)


def upgrade() -> None:
    op.execute("ALTER TABLE calendar_feed ADD COLUMN filter_tags jsonb NOT NULL DEFAULT '[]'::jsonb")
    op.execute(
        "ALTER TABLE calendar_feed ADD CONSTRAINT ck_calendar_feed_filter_tags "
        "CHECK (jsonb_typeof(filter_tags) = 'array' AND jsonb_array_length(filter_tags) <= 20)"
    )
    op.execute("ALTER TABLE tenant ADD COLUMN caldav_write_allowed boolean NOT NULL DEFAULT true")

    op.execute(
        """
        CREATE TABLE caldav_connection (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7() UNIQUE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            name text NOT NULL,
            list_name text NOT NULL,
            username text NOT NULL UNIQUE,
            secret_hash text NOT NULL UNIQUE,
            secret_created_at timestamptz NOT NULL DEFAULT now(),
            todo_scope text NOT NULL DEFAULT 'mine',
            filter_tags jsonb NOT NULL DEFAULT '[]'::jsonb,
            allow_complete boolean NOT NULL DEFAULT false,
            sync_snapshot jsonb,
            last_accessed_at timestamptz,
            last_client text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_caldav_connection_name CHECK (length(btrim(name)) BETWEEN 1 AND 80),
            CONSTRAINT ck_caldav_connection_list_name CHECK (length(btrim(list_name)) BETWEEN 1 AND 120),
            CONSTRAINT ck_caldav_connection_username CHECK (username ~ '^[a-z0-9-]{6,40}$'),
            CONSTRAINT ck_caldav_connection_secret_hash CHECK (length(secret_hash) = 64),
            CONSTRAINT ck_caldav_connection_todo_scope CHECK (todo_scope IN ('mine', 'all')),
            CONSTRAINT ck_caldav_connection_filter_tags CHECK (jsonb_typeof(filter_tags) = 'array' AND jsonb_array_length(filter_tags) <= 20),
            CONSTRAINT ck_caldav_connection_last_client CHECK (last_client IS NULL OR last_client IN ('apple', 'davx5', 'thunderbird', 'other'))
        )
        """
    )
    op.execute("CREATE INDEX idx_caldav_connection_tenant ON caldav_connection (tenant_id)")
    op.execute("CREATE INDEX idx_caldav_connection_user ON caldav_connection (user_id)")
    op.execute(
        "CREATE TRIGGER trg_caldav_connection_updated_at BEFORE UPDATE ON public.caldav_connection "
        "FOR EACH ROW EXECUTE FUNCTION public.set_updated_at()"
    )

    op.execute(
        """
        CREATE TABLE caldav_profile_ticket (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            connection_id bigint NOT NULL REFERENCES caldav_connection(id) ON DELETE CASCADE,
            token_hash text NOT NULL UNIQUE,
            secret_encrypted text NOT NULL,
            expires_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_caldav_profile_ticket_token_hash CHECK (length(token_hash) = 64)
        )
        """
    )
    op.execute("CREATE INDEX idx_caldav_profile_ticket_connection ON caldav_profile_ticket (connection_id)")
    op.execute("CREATE INDEX idx_caldav_profile_ticket_tenant ON caldav_profile_ticket (tenant_id)")
    op.execute("CREATE INDEX idx_caldav_profile_ticket_expires ON caldav_profile_ticket (expires_at)")

    for table in TENANT_TABLES:
        op.execute(f"CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Bezeichner und Policy-Ausdrücke
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")  # sql-ok: fester Tabellenname

    op.execute("ALTER TABLE erasure_journal DROP CONSTRAINT ck_erasure_journal_kind")
    op.execute(f"ALTER TABLE erasure_journal ADD CONSTRAINT ck_erasure_journal_kind CHECK (kind IN ({_kinds(ERASURE_KINDS_NEW)}))")  # sql-ok: feste Arten aus dieser Migration


def downgrade() -> None:
    op.execute("DELETE FROM erasure_journal WHERE kind = 'caldav_connection'")
    op.execute("ALTER TABLE erasure_journal DROP CONSTRAINT ck_erasure_journal_kind")
    op.execute(f"ALTER TABLE erasure_journal ADD CONSTRAINT ck_erasure_journal_kind CHECK (kind IN ({_kinds(ERASURE_KINDS_OLD)}))")  # sql-ok: feste Arten aus dieser Migration
    op.execute("DROP TABLE IF EXISTS caldav_profile_ticket")
    op.execute("DROP TABLE IF EXISTS caldav_connection")
    op.execute("ALTER TABLE tenant DROP COLUMN IF EXISTS caldav_write_allowed")
    op.execute("ALTER TABLE calendar_feed DROP CONSTRAINT IF EXISTS ck_calendar_feed_filter_tags")
    op.execute("ALTER TABLE calendar_feed DROP COLUMN IF EXISTS filter_tags")
