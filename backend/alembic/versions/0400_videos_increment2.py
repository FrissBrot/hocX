"""Videos Inkrement 2 (1.10.0): Live-Clips im media-worker, Videos im Datei-Import

- ``live_clip_job``: Warteschlange des media-workers für Live-Photo-Clips. Der job-worker speichert
  einen Clip seit 1.10 unverändert (ohne Standort-Atome, sonst roh) und ffmpeg läuft nur noch in der
  Sandbox des media-workers (Landlock, ohne Secrets, ohne Netz):
  ``transcode`` = neu hochgeladener Clip → H.264-MP4 ohne Metadaten, danach ersetzt;
  ``sanitize`` = Clip von vor 1.10 bzw. aus einem Mandanten-Import → ohne Metadaten neu verpackt.
  Solange ein Auftrag offen ist, wird ein roher Clip nie ausgeliefert, ein alter nur an Personen mit
  Standortrecht. Nach Erfolg wird die Zeile gelöscht. ``tenant_id`` NOT NULL, RLS wie video_asset
  (Partner geteilter Alben lesen mit, damit die Auslieferung den Zustand prüfen kann).
- Backfill: je bestehendem Live-Clip ein ``sanitize``-Auftrag (der media-worker arbeitet sie nach den
  Galerie-Videos ab; Sekundenbruchteile je Clip).
- ``import_item.kind`` erlaubt ``video``, ``import_job.type_filter`` zusätzlich ``videos`` und
  ``media`` (Fotos und Videos). Bestandsschutz: gespeicherte Aufträge mit ``images`` bleiben «nur Fotos».

Revision ID: 0400_videos_increment2
Revises: 0360_openholidays
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0400_videos_increment2"
down_revision = "0360_openholidays"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
PARTNERS = "tenant_id = ANY ((SELECT public.hocx_rls_partner_tenants())::bigint[])"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE live_clip_job (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            gallery_image_id bigint NOT NULL REFERENCES gallery_image(id) ON DELETE CASCADE,
            source_stored_file_id bigint NOT NULL UNIQUE REFERENCES stored_file(id) ON DELETE CASCADE,
            mode text NOT NULL,
            state text NOT NULL DEFAULT 'pending',
            attempts integer NOT NULL DEFAULT 0,
            lease_owner text,
            lease_expires_at timestamptz,
            next_attempt_at timestamptz NOT NULL DEFAULT NOW(),
            error_code text,
            created_at timestamptz NOT NULL DEFAULT NOW(),
            updated_at timestamptz NOT NULL DEFAULT NOW(),
            CONSTRAINT ck_live_clip_job_mode CHECK (mode IN ('transcode', 'sanitize')),
            CONSTRAINT ck_live_clip_job_state CHECK (state IN ('pending', 'processing', 'failed'))
        )
        """
    )
    op.execute("CREATE INDEX idx_live_clip_job_tenant ON live_clip_job (tenant_id)")
    op.execute("CREATE INDEX idx_live_clip_job_image ON live_clip_job (gallery_image_id)")
    op.execute("CREATE INDEX idx_live_clip_job_queue ON live_clip_job (mode, next_attempt_at) WHERE state IN ('pending', 'processing')")
    op.execute(f"CREATE POLICY tenant_isolation ON public.live_clip_job FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute(f"CREATE POLICY tenant_isolation_read ON public.live_clip_job FOR SELECT USING ({BASE} OR {PARTNERS})")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.live_clip_job ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        INSERT INTO live_clip_job (tenant_id, gallery_image_id, source_stored_file_id, mode)
        SELECT gi.tenant_id, gi.id, gi.live_video_stored_file_id, 'sanitize'
        FROM gallery_image gi
        JOIN stored_file sf ON sf.id = gi.live_video_stored_file_id
        WHERE gi.live_video_stored_file_id IS NOT NULL
        ON CONFLICT (source_stored_file_id) DO NOTHING
        """
    )

    op.execute("ALTER TABLE import_item DROP CONSTRAINT ck_import_item_kind")
    op.execute("ALTER TABLE import_item ADD CONSTRAINT ck_import_item_kind CHECK (kind IN ('image', 'video', 'document', 'other'))")
    op.execute("ALTER TABLE import_job DROP CONSTRAINT ck_import_job_type_filter")
    op.execute(
        "ALTER TABLE import_job ADD CONSTRAINT ck_import_job_type_filter "
        "CHECK (type_filter IN ('all', 'images', 'videos', 'media', 'documents'))"
    )


def downgrade() -> None:
    op.execute("UPDATE import_job SET type_filter = 'images' WHERE type_filter IN ('videos', 'media')")
    op.execute("ALTER TABLE import_job DROP CONSTRAINT ck_import_job_type_filter")
    op.execute("ALTER TABLE import_job ADD CONSTRAINT ck_import_job_type_filter CHECK (type_filter IN ('all', 'images', 'documents'))")
    op.execute("UPDATE import_item SET kind = 'other' WHERE kind = 'video'")
    op.execute("ALTER TABLE import_item DROP CONSTRAINT ck_import_item_kind")
    op.execute("ALTER TABLE import_item ADD CONSTRAINT ck_import_item_kind CHECK (kind IN ('image', 'document', 'other'))")
    op.execute("DROP TABLE IF EXISTS live_clip_job")
