"""Videos in der Galerie: video_asset (Verarbeitung, Wiedergabe, Standort-Bereiche) + Mandanten-Schalter

- ``video_asset``: 1:1 zur Originaldatei eines Galerie-Videos (stored_file mit video/* und
  gallery_image). Zugleich Warteschlange des Media-Workers (state, Lease, Versuche, Backoff) und
  Cache-Steuerung der bereinigten Fassung ohne Telemetriespuren (clean_*). ``tenant_id`` NOT NULL,
  RLS ``tenant_isolation`` wie 0251. Abspielkopie und Hover-Vorschau sind eigene stored_file-Zeilen
  (ON DELETE SET NULL), das Original hängt mit ON DELETE CASCADE.
- ``tenant.video_playback_copies`` (Standard an): Abspielkopien und Vorschau anlegen.

Kein Backfill: Live-Photo-Clips bleiben unverändert und bekommen nie eine video_asset-Zeile.

Revision ID: 0337_video_assets
Revises: 0336_erasure_journal_waived
Create Date: 2026-11-29
"""

from __future__ import annotations

from alembic import op

revision = "0337_video_assets"
down_revision = "0336_erasure_journal_waived"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
# Wie stored_file/gallery_image (0132): Partner geteilter Alben lesen mit, schreiben nie
PARTNERS = "tenant_id = ANY ((SELECT public.hocx_rls_partner_tenants())::bigint[])"


def upgrade() -> None:
    op.execute("ALTER TABLE tenant ADD COLUMN video_playback_copies boolean NOT NULL DEFAULT true")
    op.execute(
        """
        CREATE TABLE video_asset (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            stored_file_id bigint NOT NULL UNIQUE REFERENCES stored_file(id) ON DELETE CASCADE,
            state text NOT NULL DEFAULT 'pending',
            attempts integer NOT NULL DEFAULT 0,
            lease_owner text,
            lease_expires_at timestamptz,
            next_attempt_at timestamptz NOT NULL DEFAULT NOW(),
            error_code text,
            processed_at timestamptz,
            duration_ms bigint,
            container text,
            video_codec text,
            video_profile text,
            pix_fmt text,
            audio_codec text,
            has_audio boolean,
            rotation integer,
            frame_rate double precision,
            has_telemetry boolean NOT NULL DEFAULT false,
            copies_allowed boolean NOT NULL DEFAULT true,
            playback_mode text,
            playback_stored_file_id bigint REFERENCES stored_file(id) ON DELETE SET NULL,
            preview_stored_file_id bigint REFERENCES stored_file(id) ON DELETE SET NULL,
            poster_state text NOT NULL DEFAULT 'pending',
            meta_regions jsonb NOT NULL DEFAULT '{}'::jsonb,
            clean_state text NOT NULL DEFAULT 'none',
            clean_requested_at timestamptz,
            clean_lease_expires_at timestamptz,
            clean_attempts integer NOT NULL DEFAULT 0,
            clean_size_bytes bigint,
            clean_last_access_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT NOW(),
            updated_at timestamptz NOT NULL DEFAULT NOW(),
            CONSTRAINT ck_video_asset_state CHECK (state IN ('pending', 'processing', 'ready', 'failed', 'blocked')),
            CONSTRAINT ck_video_asset_playback_mode CHECK (
                playback_mode IS NULL OR playback_mode IN ('original', 'remux', 'transcode', 'none')
            ),
            CONSTRAINT ck_video_asset_poster_state CHECK (poster_state IN ('pending', 'ready', 'failed')),
            CONSTRAINT ck_video_asset_clean_state CHECK (clean_state IN ('none', 'requested', 'processing', 'ready', 'failed'))
        )
        """
    )
    op.execute("CREATE INDEX idx_video_asset_tenant ON video_asset (tenant_id)")
    op.execute("CREATE INDEX idx_video_asset_queue ON video_asset (next_attempt_at) WHERE state IN ('pending', 'processing')")
    op.execute(
        "CREATE INDEX idx_video_asset_clean_queue ON video_asset (clean_requested_at) WHERE clean_state IN ('requested', 'processing')"
    )
    op.execute("CREATE INDEX idx_video_asset_playback ON video_asset (playback_stored_file_id)")
    op.execute("CREATE INDEX idx_video_asset_preview ON video_asset (preview_stored_file_id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.video_asset FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute(f"CREATE POLICY tenant_isolation_read ON public.video_asset FOR SELECT USING ({BASE} OR {PARTNERS})")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.video_asset ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS video_asset")
    op.execute("ALTER TABLE tenant DROP COLUMN IF EXISTS video_playback_copies")
