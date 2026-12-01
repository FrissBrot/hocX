"""Nur-Lese-Schlüssel des Foto-Workers für den Objektspeicher (hocX 1.9.1, Security-Audit M21/F-04).

Der photo-analysis-worker dekodiert hochgeladene Bilder mit OpenCV und bekam bisher den vollwertigen
Hauptschlüssel (lesen, schreiben, löschen in beiden Buckets). Neu: ``storage_profile.readonly_*``
(verschlüsselt mit STORAGE_CREDENTIALS_KEY wie die übrigen Zugangsdaten) - ein Schlüssel nur mit
Leserecht auf den Haupt-Bucket. ``storage_active_config('photo-worker')`` liefert ihn, sobald er
gesetzt ist; ohne ihn bleibt es beim Hauptschlüssel (Rückfall, im Adminportal als Warnung sichtbar).
Für das eingebaute Garage legt garage-init den Schlüssel an (LOCAL_S3_PHOTO_WORKER_*), das Backend
trägt ihn beim Start ins eingebaute Profil ein.

Revision ID: 0381_storage_readonly_key
Revises: 0380_erasure_secret_kinds
Create Date: 2026-11-30
"""

from alembic import op

revision = "0381_storage_readonly_key"
down_revision = "0380_erasure_secret_kinds"
branch_labels = None
depends_on = None

ACTIVE_CONFIG_NEW = r"""
        CREATE OR REPLACE FUNCTION public.storage_active_config(p_service text)
        RETURNS TABLE (
          profile_id bigint, generation bigint, provider text, endpoint_url text, region text,
          bucket text, abgabebox_bucket text, prefix text, addressing_style text, access_key_enc text,
          secret_key_enc text, tls_verify boolean, ca_bundle_pem text, fenced boolean, config_version integer,
          server_side_encryption boolean
        )
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        BEGIN
          IF p_service NOT IN ('backend', 'abgabebox', 'photo-worker') THEN
            RAISE EXCEPTION 'invalid storage service: %', p_service;
          END IF;
          -- Der Dienst folgt aus der angemeldeten Rolle, nicht aus dem Parameter: die eingeschränkten
          -- Rollen bekommen nie die Konfiguration (und Zugangsdaten) eines anderen Dienstes.
          IF (session_user = 'hocx_abgabebox' AND p_service <> 'abgabebox')
             OR (session_user = 'hocx_photo_worker' AND p_service <> 'photo-worker')
             OR (session_user = 'hocx_connector' AND p_service <> 'photo-worker') THEN
            RAISE EXCEPTION 'storage service % not permitted for %', p_service, session_user USING ERRCODE = '42501';
          END IF;
          RETURN QUERY
            SELECT p.id, s.active_generation, p.provider, p.endpoint_url, p.region,
                   CASE WHEN p_service = 'abgabebox' THEN COALESCE(p.abgabebox_bucket, p.bucket) ELSE p.bucket END,
                   COALESCE(p.abgabebox_bucket, p.bucket),
                   p.prefix, p.addressing_style,
                   CASE WHEN p_service = 'abgabebox' AND p.restricted_access_key_enc IS NOT NULL
                        THEN p.restricted_access_key_enc
                        WHEN p_service = 'photo-worker' AND p.readonly_access_key_enc IS NOT NULL AND p.readonly_secret_key_enc IS NOT NULL
                        THEN p.readonly_access_key_enc ELSE p.access_key_enc END,
                   CASE WHEN p_service = 'abgabebox' AND p.restricted_secret_key_enc IS NOT NULL
                        THEN p.restricted_secret_key_enc
                        WHEN p_service = 'photo-worker' AND p.readonly_access_key_enc IS NOT NULL AND p.readonly_secret_key_enc IS NOT NULL
                        THEN p.readonly_secret_key_enc ELSE p.secret_key_enc END,
                   p.tls_verify, p.ca_bundle_pem, s.write_fenced, p.config_version, p.server_side_encryption
            FROM public.storage_state s JOIN public.storage_profile p ON p.id = s.active_profile_id
            WHERE s.id = 1;
        END
        $$
"""

ACTIVE_CONFIG_OLD = r"""
        CREATE OR REPLACE FUNCTION public.storage_active_config(p_service text)
        RETURNS TABLE (
          profile_id bigint, generation bigint, provider text, endpoint_url text, region text,
          bucket text, abgabebox_bucket text, prefix text, addressing_style text, access_key_enc text,
          secret_key_enc text, tls_verify boolean, ca_bundle_pem text, fenced boolean, config_version integer,
          server_side_encryption boolean
        )
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
        BEGIN
          IF p_service NOT IN ('backend', 'abgabebox', 'photo-worker') THEN
            RAISE EXCEPTION 'invalid storage service: %', p_service;
          END IF;
          -- Der Dienst folgt aus der angemeldeten Rolle, nicht aus dem Parameter: die eingeschränkten
          -- Rollen bekommen nie die Konfiguration (und Zugangsdaten) eines anderen Dienstes.
          IF (session_user = 'hocx_abgabebox' AND p_service <> 'abgabebox')
             OR (session_user = 'hocx_photo_worker' AND p_service <> 'photo-worker') THEN
            RAISE EXCEPTION 'storage service % not permitted for %', p_service, session_user USING ERRCODE = '42501';
          END IF;
          RETURN QUERY
            SELECT p.id, s.active_generation, p.provider, p.endpoint_url, p.region,
                   CASE WHEN p_service = 'abgabebox' THEN COALESCE(p.abgabebox_bucket, p.bucket) ELSE p.bucket END,
                   COALESCE(p.abgabebox_bucket, p.bucket),
                   p.prefix, p.addressing_style,
                   CASE WHEN p_service = 'abgabebox' AND p.restricted_access_key_enc IS NOT NULL
                        THEN p.restricted_access_key_enc ELSE p.access_key_enc END,
                   CASE WHEN p_service = 'abgabebox' AND p.restricted_secret_key_enc IS NOT NULL
                        THEN p.restricted_secret_key_enc ELSE p.secret_key_enc END,
                   p.tls_verify, p.ca_bundle_pem, s.write_fenced, p.config_version, p.server_side_encryption
            FROM public.storage_state s JOIN public.storage_profile p ON p.id = s.active_profile_id
            WHERE s.id = 1;
        END
        $$
"""


def upgrade() -> None:
    op.execute("ALTER TABLE storage_profile ADD COLUMN readonly_access_key_enc text")
    op.execute("ALTER TABLE storage_profile ADD COLUMN readonly_secret_key_enc text")
    op.execute(ACTIVE_CONFIG_NEW)


def downgrade() -> None:
    op.execute(ACTIVE_CONFIG_OLD)
    op.execute("ALTER TABLE storage_profile DROP COLUMN IF EXISTS readonly_secret_key_enc")
    op.execute("ALTER TABLE storage_profile DROP COLUMN IF EXISTS readonly_access_key_enc")
