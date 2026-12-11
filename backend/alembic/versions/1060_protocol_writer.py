"""Schreibende je Protokoll für das Vier-Augen-Prinzip (Entscheid E2, F-118).

Bisher galt als Verfasser nur ``protocol.created_by``; ein automatisch angelegtes Folgeprotokoll
erbte den Verfasser des Vorgängers, und wer tatsächlich Inhalt schrieb, wurde nicht erfasst.
Entscheid E2 b: als Verfasser gelten alle, die Inhalt geschrieben haben. Diese Tabelle hält je
Protokoll die Konten fest, die es angelegt oder inhaltlich geändert haben (geschrieben von
``collab_events`` im selben Commit wie die Änderung bzw. beim Anlegen).

- Nur die Zuordnung Protokoll -> Konto und der Zeitpunkt der ersten Änderung, keine Inhalte.
- ``tenant_id`` NOT NULL, RLS ``tenant_isolation`` wie ``protocol_change_log`` (0284).
- Aufbewahrung: so lange wie das Protokoll (ON DELETE CASCADE); beim Löschen eines Kontos
  verschwindet seine Zeile (ON DELETE CASCADE) - eine gelöschte Person schliesst nichts mehr ab.
- Der Claude-Connector (``hocx_connector``) bekommt keine Rechte auf die Tabelle.
- Bestand: angelegt hat, wer in ``created_by`` steht; geschrieben hat, wer im Änderungsverlauf
  (``protocol_change_log``, ohne reine Statuswechsel und den Änderungsmodus-Schalter) steht. So
  bleibt die bisherige Sperre für bestehende Protokolle mindestens erhalten.

Revision ID: 1060_protocol_writer
Revises: 1050_p5_integrity_versions
Create Date: 2026-12-11
"""

from alembic import op

revision = "1060_protocol_writer"
down_revision = "1050_p5_integrity_versions"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE protocol_writer (
            protocol_id bigint NOT NULL REFERENCES protocol(id) ON DELETE CASCADE,
            user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            first_written_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (protocol_id, user_id)
        )
        """
    )
    op.execute("CREATE INDEX idx_protocol_writer_tenant ON protocol_writer (tenant_id)")
    op.execute("CREATE INDEX idx_protocol_writer_user ON protocol_writer (user_id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.protocol_writer FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.protocol_writer ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        INSERT INTO protocol_writer (protocol_id, user_id, tenant_id, first_written_at)
        SELECT protocol_id, user_id, tenant_id, min(written_at)
        FROM (
            SELECT p.id AS protocol_id, p.created_by AS user_id, p.tenant_id, p.created_at AS written_at
            FROM protocol p
            JOIN app_user u ON u.id = p.created_by
            UNION ALL
            SELECT l.protocol_id, l.actor_user_id, l.tenant_id, l.created_at
            FROM protocol_change_log l
            JOIN protocol p ON p.id = l.protocol_id AND p.tenant_id = l.tenant_id
            WHERE l.actor_user_id IS NOT NULL AND l.kind NOT IN ('status', 'track_changes')
        ) AS writers
        GROUP BY protocol_id, user_id, tenant_id
        ON CONFLICT DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS protocol_writer")
