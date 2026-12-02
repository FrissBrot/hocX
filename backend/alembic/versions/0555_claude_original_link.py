"""Claude-Zugriff 1.11: Download-Links für Originaldateien (``claude_original_link``).

Das Werkzeug «Originaldatei herunterladen» (``photo_get_original_file``) liefert statt Bilddaten
einen kurzlebigen Link (10 Minuten, einmalig, an Verbindung und Foto gebunden). Gespeichert wird
nur der SHA-256-Hash des Tokens (wie ``claude_connection_token``).

- Tabelle mit ``tenant_id`` und RLS (``tenant_isolation`` wie 0338).
- ``hocx_connector`` (0371, keine Default-Rechte): Links anlegen, lesen und nur ``used_at`` bzw.
  ``expired_at`` setzen (Einlösen, Verfallen); löschen darf nur der Aufräumjob im Backend.
- Zugriffsprotokoll: neues Ergebnis ``expired`` (Link verfallen, ohne Einlösung; Tageslimit
  zurückgebucht).

Revision ID: 0555_claude_original_link
Revises: 0550_claude_default_deny
Create Date: 2026-12-02
"""

from __future__ import annotations

from alembic import op

revision = "0555_claude_original_link"
down_revision = "0550_claude_default_deny"
branch_labels = None
depends_on = None

ROLE = "hocx_connector"
SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE claude_original_link (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            connection_id bigint NOT NULL REFERENCES claude_connection(id) ON DELETE CASCADE,
            stored_file_id bigint NOT NULL REFERENCES stored_file(id) ON DELETE CASCADE,
            token_hash text NOT NULL UNIQUE,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            used_at timestamptz,
            expired_at timestamptz,
            CONSTRAINT ck_claude_original_link_hash CHECK (length(token_hash) = 64),
            CONSTRAINT ck_claude_original_link_state CHECK (used_at IS NULL OR expired_at IS NULL)
        )
        """
    )
    op.execute("CREATE INDEX idx_claude_original_link_connection ON claude_original_link (connection_id)")
    op.execute("CREATE INDEX idx_claude_original_link_tenant ON claude_original_link (tenant_id)")
    op.execute("CREATE INDEX idx_claude_original_link_file ON claude_original_link (stored_file_id)")
    op.execute("CREATE INDEX idx_claude_original_link_expires ON claude_original_link (expires_at)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.claude_original_link FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy-Ausdrücke
    op.execute("ALTER TABLE public.claude_original_link ENABLE ROW LEVEL SECURITY")

    op.execute(f"GRANT SELECT, INSERT ON TABLE public.claude_original_link TO {ROLE}")  # sql-ok: fester Rollenname
    op.execute(f"GRANT UPDATE (used_at, expired_at) ON TABLE public.claude_original_link TO {ROLE}")  # sql-ok: fester Rollenname
    op.execute(f"GRANT USAGE ON SEQUENCE public.claude_original_link_id_seq TO {ROLE}")  # sql-ok: fester Rollenname

    op.execute("ALTER TABLE claude_access_log DROP CONSTRAINT ck_claude_access_log_outcome")
    op.execute("ALTER TABLE claude_access_log ADD CONSTRAINT ck_claude_access_log_outcome "
               "CHECK (outcome IN ('ok', 'denied', 'limited', 'error', 'expired'))")


def downgrade() -> None:
    op.execute("DELETE FROM claude_access_log WHERE outcome = 'expired'")
    op.execute("ALTER TABLE claude_access_log DROP CONSTRAINT ck_claude_access_log_outcome")
    op.execute("ALTER TABLE claude_access_log ADD CONSTRAINT ck_claude_access_log_outcome "
               "CHECK (outcome IN ('ok', 'denied', 'limited', 'error'))")
    op.execute("DROP TABLE IF EXISTS claude_original_link")
