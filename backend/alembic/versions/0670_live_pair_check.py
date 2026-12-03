"""Live Photos 1.12: einmalige Nachprüfung bestehender Foto↔Clip-Paare

Bis 1.12 wurden Foto und Live-Clip nur über den Dateinamen gepaart; ein gleichnamiges normales Video
(zweites iPhone, Nummern-Überlauf, zwei Ordner im selben Upload) konnte als Live-Clip angehängt
werden. ``live_pair_check`` ist die Warteschlange der einmaligen Nachprüfung im media-worker
(services/live_pair_check.py): je bestehendem Foto mit Clip eine Zeile, beim Update angelegt. Der
media-worker prüft Seitenverhältnis, Dauer und Bildähnlichkeit, löst nur bei klarem Verdacht den Clip
(als eigenes Video in den Papierkorb) und meldet je Mandant nur Zähler (audit_log ``gallery.live_pair_check``). Ist ein Mandant fertig,
werden seine Zeilen gelöscht - eine leere Tabelle heisst «erledigt». Neue Uploads kommen nicht hinein
(sie werden seit 1.12 über die Apple-Kennung gepaart).

``tenant_id`` NOT NULL, RLS wie ``live_clip_job``.

Revision ID: 0670_live_pair_check
Revises: 0555_claude_original_link
Create Date: 2026-12-03
"""

from __future__ import annotations

from alembic import op

revision = "0670_live_pair_check"
down_revision = "0555_claude_original_link"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE live_pair_check (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            gallery_image_id bigint NOT NULL UNIQUE REFERENCES gallery_image(id) ON DELETE CASCADE,
            state text NOT NULL DEFAULT 'pending',
            verdict text,
            attempts integer NOT NULL DEFAULT 0,
            lease_owner text,
            lease_expires_at timestamptz,
            next_attempt_at timestamptz NOT NULL DEFAULT NOW(),
            created_at timestamptz NOT NULL DEFAULT NOW(),
            updated_at timestamptz NOT NULL DEFAULT NOW(),
            CONSTRAINT ck_live_pair_check_state CHECK (state IN ('pending', 'processing', 'done'))
        )
        """
    )
    op.execute("CREATE INDEX idx_live_pair_check_tenant ON live_pair_check (tenant_id)")
    op.execute("CREATE INDEX idx_live_pair_check_queue ON live_pair_check (next_attempt_at) WHERE state IN ('pending', 'processing')")
    op.execute(f"CREATE POLICY tenant_isolation ON public.live_pair_check FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.live_pair_check ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        INSERT INTO live_pair_check (tenant_id, gallery_image_id)
        SELECT gi.tenant_id, gi.id
        FROM gallery_image gi
        WHERE gi.live_video_stored_file_id IS NOT NULL
        ON CONFLICT (gallery_image_id) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS live_pair_check")
