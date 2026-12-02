"""Fehlergruppen mit Status (hocX 1.10, Plan Admin-Panel §6.3).

- ``system_error_log.fingerprint``: MD5 aus Fehlertyp und normalisierter Route («GET
  /api/protocols/{id}»), gesetzt von einem BEFORE-INSERT-Trigger. So bekommen auch Einträge der
  Abgabebox (eigener Schreibweg, abgabebox-backend/app/repository.py) den Fingerabdruck, ohne
  dass deren Code ihn kennen muss. Die Normalisierung entspricht
  ``admin_error_log_service.normalize_route`` (Zahlen und UUIDs als «{id}»); der Test
  ``test_error_groups.py`` hält beide gleich.
- ``system_error_group``: eine Zeile je Fingerabdruck mit Status ``open``/``resolved``/``ignored``,
  wer ihn wann gesetzt hat, erstes und letztes Auftreten und eine kurze Notiz. Der Trigger legt die
  Gruppe an bzw. schiebt ``last_seen`` nach; tritt ein «erledigter» Fehler erneut auf, springt die
  Gruppe auf «offen» zurück (Regression, ``regressed_at``). «Ignoriert» bleibt, zählt aber nicht
  in Kennzahlen und Monitoring.
- Plattformdaten ohne ``tenant_id`` (kein RLS, wie ``system_error_log``). Die Triggerfunktion ist
  SECURITY DEFINER mit festem ``search_path``: die Laufzeitrolle der Abgabebox schreibt nur ins
  Fehlerprotokoll, nicht in die Gruppen.
- Backfill: Fingerabdruck für den Bestand (höchstens 90 Tage, siehe log_cleanup) und Gruppen daraus.

Revision ID: 0441_system_error_group
Revises: 0440_tenant_admin_note
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0441_system_error_group"
down_revision = "0440_tenant_admin_note"
branch_labels = None
depends_on = None

# Wie admin_error_log_service._ID_SEGMENT: Zahlen und UUIDs als Pfadsegment
ID_SEGMENT = r"/([0-9]+|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?=/|$)"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION public.hocx_error_route(method text, path text) RETURNS text
            LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog, pg_temp AS $$
            SELECT CASE
                WHEN path IS NULL OR path = '' THEN NULL
                WHEN method IS NULL OR method = '' THEN regexp_replace(path, '{ID_SEGMENT}', '/{{id}}', 'g')
                ELSE method || ' ' || regexp_replace(path, '{ID_SEGMENT}', '/{{id}}', 'g')
            END
        $$
        """  # sql-ok: feste Konstante ID_SEGMENT
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.hocx_error_fingerprint(error_type text, method text, path text) RETURNS text
            LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog, public, pg_temp AS $$
            SELECT md5(error_type || chr(10) || coalesce(public.hocx_error_route(method, path), ''))
        $$
        """
    )
    op.execute("ALTER TABLE system_error_log ADD COLUMN fingerprint text")
    op.execute(
        """
        CREATE TABLE system_error_group (
            fingerprint text PRIMARY KEY,
            error_type text NOT NULL,
            route text,
            status text NOT NULL DEFAULT 'open',
            status_changed_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            status_changed_at timestamptz,
            regressed_at timestamptz,
            first_seen timestamptz NOT NULL,
            last_seen timestamptz NOT NULL,
            note text,
            CONSTRAINT ck_system_error_group_status CHECK (status IN ('open', 'resolved', 'ignored')),
            CONSTRAINT ck_system_error_group_note CHECK (note IS NULL OR char_length(note) <= 500)
        )
        """
    )
    op.execute("CREATE INDEX idx_system_error_group_status ON system_error_group (status, last_seen DESC)")
    # Bestand (Backfill) vor dem Trigger, damit der Trigger nur neue Zeilen behandelt
    op.execute("UPDATE system_error_log SET fingerprint = public.hocx_error_fingerprint(error_type, request_method, request_path)")
    op.execute(
        """
        INSERT INTO system_error_group (fingerprint, error_type, route, first_seen, last_seen)
        SELECT fingerprint, min(left(error_type, 200)), min(left(public.hocx_error_route(request_method, request_path), 500)),
               min(created_at), max(created_at)
        FROM system_error_log
        GROUP BY fingerprint
        """
    )
    op.execute("CREATE INDEX idx_system_error_log_fingerprint ON system_error_log (fingerprint, created_at)")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.hocx_system_error_group_track() RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            BEGIN
                NEW.fingerprint := public.hocx_error_fingerprint(NEW.error_type, NEW.request_method, NEW.request_path);
                INSERT INTO system_error_group AS g (fingerprint, error_type, route, first_seen, last_seen)
                VALUES (NEW.fingerprint, left(NEW.error_type, 200), left(public.hocx_error_route(NEW.request_method, NEW.request_path), 500),
                        NEW.created_at, NEW.created_at)
                ON CONFLICT (fingerprint) DO UPDATE SET
                    last_seen = GREATEST(g.last_seen, EXCLUDED.last_seen),
                    -- Regression: ein erledigter Fehler tritt erneut auf -> wieder offen
                    status = CASE WHEN g.status = 'resolved' THEN 'open' ELSE g.status END,
                    regressed_at = CASE WHEN g.status = 'resolved' THEN EXCLUDED.last_seen ELSE g.regressed_at END,
                    status_changed_at = CASE WHEN g.status = 'resolved' THEN now() ELSE g.status_changed_at END,
                    status_changed_by_admin_id = CASE WHEN g.status = 'resolved' THEN NULL ELSE g.status_changed_by_admin_id END;
                RETURN NEW;
            END;
            $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.hocx_system_error_group_track() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER trg_system_error_log_group BEFORE INSERT ON system_error_log "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_system_error_group_track()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_system_error_log_group ON system_error_log")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_system_error_group_track()")
    op.execute("DROP TABLE IF EXISTS system_error_group")
    op.execute("DROP INDEX IF EXISTS idx_system_error_log_fingerprint")
    op.execute("ALTER TABLE system_error_log DROP COLUMN IF EXISTS fingerprint")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_error_fingerprint(text, text, text)")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_error_route(text, text)")
