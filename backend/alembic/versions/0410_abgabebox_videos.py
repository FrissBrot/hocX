"""Videos in der Abgabebox (hocX 1.10): Grenze je Abgabe + Übergabe an die Video-Verarbeitung

- ``submission_assignment.max_video_size_mb`` (1-1024, Standard 1024 = Grenze der Galerie): eigene
  Grenze für Videos (.mp4/.m4v/.mov), weil ``max_file_size_mb`` höchstens 100 MB erlaubt. NULL =
  die öffentliche Abgabebox nimmt keine Videos an.
  **Bestandsschutz (Entscheid User 2026-11-30):** bestehende Abgaben bekommen NULL - sie nehmen
  über die Abgabebox erst Videos an, wenn ein Admin das im Formular ausdrücklich einschaltet, auch
  bei «alle Dateitypen». Neue Abgaben: Standard 1024, sofern die Endung erlaubt ist.
- ``abgabebox_register_video(...)`` (SECURITY DEFINER, nur für hocx_abgabebox): legt für ein soeben
  in derselben Transaktion eingereichtes Video die ``video_asset``-Zeile an (Warteschlange des
  media-workers: Abspielkopie, Standbild, Vorschau) - nur für eine Datei des Mandanten hinter dem
  gebundenen Upload-Link (``hocx_rls_abgabebox_tenant``), die zu einer Abgabe dieses Mandanten
  gehört. ``copies_allowed`` folgt dem Vereins-Schalter ``tenant.video_playback_copies``; die Rolle
  bekommt dafür weder Rechte auf ``video_asset`` noch auf ``tenant``.

Revision ID: 0410_abgabebox_videos
Revises: 0400_videos_increment2
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0410_abgabebox_videos"
down_revision = "0400_videos_increment2"
branch_labels = None
depends_on = None

ROLE = "hocx_abgabebox"

REGISTER_VIDEO = """
CREATE OR REPLACE FUNCTION public.abgabebox_register_video(
    p_stored_file_id bigint,
    p_duration_ms bigint,
    p_rotation integer,
    p_width integer,
    p_height integer,
    p_has_telemetry boolean,
    p_meta_regions jsonb
) RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
  v_tenant bigint := public.hocx_rls_abgabebox_tenant();
  v_size bigint;
  v_region jsonb;
BEGIN
  IF v_tenant IS NULL THEN
    RAISE EXCEPTION 'abgabebox_register_video: not permitted' USING ERRCODE = '42501';
  END IF;
  -- Nur ein Video dieses Mandanten, das in einer Abgabe dieses Mandanten eingereicht wurde
  IF NOT EXISTS (
    SELECT 1
      FROM public.stored_file f
      JOIN public.submission_upload_file uf ON uf.stored_file_id = f.id
      JOIN public.submission_upload u ON u.id = uf.upload_id
      JOIN public.submission_assignment a ON a.id = u.assignment_id
     WHERE f.id = p_stored_file_id
       AND f.tenant_id = v_tenant
       AND a.tenant_id = v_tenant
       AND f.mime_type IN ('video/mp4', 'video/quicktime')
  ) THEN
    RAISE EXCEPTION 'abgabebox_register_video: not permitted' USING ERRCODE = '42501';
  END IF;
  IF p_meta_regions IS NULL OR jsonb_typeof(p_meta_regions) <> 'object' OR octet_length(p_meta_regions::text) > 65536
     OR EXISTS (SELECT 1 FROM jsonb_object_keys(p_meta_regions) k WHERE k NOT IN ('location', 'location_withheld'))
     OR (p_meta_regions ? 'location' AND (jsonb_typeof(p_meta_regions->'location') <> 'array'
                                          OR jsonb_array_length(p_meta_regions->'location') > 64))
     OR (p_meta_regions ? 'location_withheld' AND jsonb_typeof(p_meta_regions->'location_withheld') <> 'boolean') THEN
    RAISE EXCEPTION 'abgabebox_register_video: invalid meta_regions' USING ERRCODE = '22023';
  END IF;
  -- Standortbereiche nur innerhalb dieser Datei und in der Grösse eines Metadatenwerts
  -- (video_container.MAX_VALUE_BYTES): wieder eingesetzt wird nur an diesen Stellen dieser Datei
  SELECT f.file_size_bytes INTO v_size FROM public.stored_file f WHERE f.id = p_stored_file_id;
  FOR v_region IN SELECT value FROM jsonb_array_elements(COALESCE(p_meta_regions->'location', '[]'::jsonb)) LOOP
    IF jsonb_typeof(v_region) <> 'object'
       OR jsonb_typeof(v_region->'offset') <> 'number' OR jsonb_typeof(v_region->'length') <> 'number'
       OR (v_region->>'offset')::numeric < 0 OR (v_region->>'length')::numeric NOT BETWEEN 1 AND 4096
       OR (v_region->>'offset')::numeric + (v_region->>'length')::numeric > COALESCE(v_size, 0)
       OR (v_region ? 'original' AND (jsonb_typeof(v_region->'original') <> 'string'
                                      OR length(v_region->>'original') > 5464)) THEN
      RAISE EXCEPTION 'abgabebox_register_video: invalid meta_regions' USING ERRCODE = '22023';
    END IF;
  END LOOP;
  INSERT INTO public.video_asset (tenant_id, stored_file_id, duration_ms, rotation, has_telemetry, copies_allowed, meta_regions)
  VALUES (
    v_tenant,
    p_stored_file_id,
    CASE WHEN p_duration_ms >= 0 THEN p_duration_ms END,
    CASE WHEN p_rotation IN (0, 90, 180, 270) THEN p_rotation END,
    COALESCE(p_has_telemetry, false),
    COALESCE((SELECT t.video_playback_copies FROM public.tenant t WHERE t.id = v_tenant), true),
    p_meta_regions
  )
  ON CONFLICT (stored_file_id) DO NOTHING;
  UPDATE public.stored_file
     SET width = COALESCE(width, CASE WHEN p_width BETWEEN 1 AND 65535 THEN p_width END),
         height = COALESCE(height, CASE WHEN p_height BETWEEN 1 AND 65535 THEN p_height END)
   WHERE id = p_stored_file_id AND tenant_id = v_tenant;
END
$$
"""


def upgrade() -> None:
    # Bestand: NULL (Videos aus), erst danach der Standard für neue Abgaben
    op.execute("ALTER TABLE submission_assignment ADD COLUMN max_video_size_mb integer")
    op.execute("ALTER TABLE submission_assignment ALTER COLUMN max_video_size_mb SET DEFAULT 1024")
    op.execute(
        "ALTER TABLE submission_assignment ADD CONSTRAINT ck_submission_assignment_max_video_size "
        "CHECK (max_video_size_mb IS NULL OR max_video_size_mb BETWEEN 1 AND 1024)"
    )
    op.execute(REGISTER_VIDEO)
    op.execute(
        "REVOKE ALL ON FUNCTION public.abgabebox_register_video(bigint, bigint, integer, integer, integer, boolean, jsonb) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION public.abgabebox_register_video(bigint, bigint, integer, integer, integer, boolean, jsonb) "
        f"TO {ROLE}"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS public.abgabebox_register_video(bigint, bigint, integer, integer, integer, boolean, jsonb)")
    op.execute("ALTER TABLE submission_assignment DROP CONSTRAINT IF EXISTS ck_submission_assignment_max_video_size")
    op.execute("ALTER TABLE submission_assignment DROP COLUMN IF EXISTS max_video_size_mb")
