"""Feiertage und Schulferien aus der OpenHolidays API als Termine (Plan 2026-11-29, hocX 1.9).

- Termin-Kategorie ``holiday`` «Ferien & Feiertage» (globale Nachschlagetabelle ``event_category``,
  feste ID 5, siehe ``services/event_categories.py``): Info-Termine ohne Fotos, Statistik,
  Anwesenheit, Bussen und Zyklen. Die Tabelle ist global (keine ``tenant_id``), ein Eintrag gilt
  darum für alle Mandanten.
- ``integration_connection``: Anbieter ``openholidays``, Anmeldemodus ``none`` (öffentliche API
  ohne Zugang), Intervall bis eine Woche (10080 min), Einstellung der Verbindung in ``config``
  (Land, Regionen, Schulgruppen, Arten, Modus, Sprache - keine Personendaten, keine Geheimnisse).
- ``integration_source.mode`` ``events``: die Quelle legt Termine an statt Zeitmarker.
- ``integration_event_link``: Termin ↔ Quelle + externe ID (``tenant_id`` + RLS). ``content_hash``
  ist der Stand, den der Abgleich zuletzt geschrieben hat - weicht der Termin davon ab, hat ihn
  jemand geändert und der Abgleich lässt ihn in Ruhe (``modified_at``). ``event_id`` NULL: der
  Termin wurde von Hand gelöscht und wird nicht neu angelegt. Tombstone erst nach zwei
  vollständigen Läufen ohne den Eintrag (``missing_runs``).
- ``calendar_feed.include_holidays``: Info-Termine im Kalender-Abo nur auf Wunsch.

Revision ID: 0360_openholidays
Revises: 0355_time_marker_single_link
Create Date: 2026-11-29
"""

from __future__ import annotations

from alembic import op

revision = "0360_openholidays"
down_revision = "0355_time_marker_single_link"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
HOLIDAY_ID = 5


def upgrade() -> None:
    # --- Kategorie «Ferien & Feiertage» (global, feste ID) ------------------------------------
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM event_category WHERE id = {HOLIDAY_ID} AND code <> 'holiday') THEN
                RAISE EXCEPTION 'event_category: ID {HOLIDAY_ID} ist bereits belegt';
            END IF;
            INSERT INTO event_category (id, code, description)
            VALUES ({HOLIDAY_ID}, 'holiday', 'Holidays & school holidays (info only)')
            ON CONFLICT DO NOTHING;
            -- Backend und Frontend kennen die feste ID; ein «holiday» mit anderer ID wäre still falsch
            IF (SELECT id FROM event_category WHERE code = 'holiday') IS DISTINCT FROM {HOLIDAY_ID} THEN
                RAISE EXCEPTION 'event_category: holiday muss ID {HOLIDAY_ID} haben';
            END IF;
            PERFORM setval(pg_get_serial_sequence('public.event_category', 'id'),
                           GREATEST((SELECT max(id) FROM event_category), 1));
        END
        $$
        """  # sql-ok: nur die feste Konstante HOLIDAY_ID
    )

    # --- Verbindung: Anbieter, Modus, Intervall, Einstellung ---------------------------------
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_provider")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_provider "
        "CHECK (provider IN ('ecamp3', 'openholidays'))"
    )
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_auth_mode")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_auth_mode "
        "CHECK (auth_mode IN ('once', 'stored', 'file', 'none'))"
    )
    # Öffentliche API ohne Zugang: nie Geheimnisse, und nur dieser Anbieter
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_none_mode "
        "CHECK ((auth_mode = 'none') = (provider = 'openholidays'))"
    )
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_interval")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_interval "
        "CHECK (sync_interval_minutes BETWEEN 60 AND 10080)"
    )
    op.execute("ALTER TABLE integration_connection ADD COLUMN config jsonb NOT NULL DEFAULT '{}'::jsonb")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_config "
        "CHECK (jsonb_typeof(config) = 'object' AND pg_column_size(config) <= 16384)"
    )
    op.execute(
        "CREATE INDEX idx_integration_connection_holiday_due ON integration_connection (next_sync_at) "
        "WHERE provider = 'openholidays' AND status = 'active'"
    )
    op.execute("ALTER TABLE integration_source DROP CONSTRAINT ck_integration_source_mode")
    op.execute(
        "ALTER TABLE integration_source ADD CONSTRAINT ck_integration_source_mode "
        "CHECK (mode IN ('markers', 'projected', 'copied', 'events'))"
    )

    # --- Termin ↔ Quelle ----------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE integration_event_link (
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            source_id uuid NOT NULL,
            external_id text NOT NULL,
            event_id bigint REFERENCES event(id) ON DELETE SET NULL,
            starts_on date NOT NULL,
            ends_on date NOT NULL,
            content_hash text NOT NULL,
            modified_at timestamptz,
            missing_runs smallint NOT NULL DEFAULT 0,
            last_synced_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, source_id, external_id),
            CONSTRAINT fk_integration_event_link_source FOREIGN KEY (tenant_id, source_id)
                REFERENCES integration_source (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_integration_event_link_external CHECK (char_length(external_id) BETWEEN 1 AND 200),
            CONSTRAINT ck_integration_event_link_range CHECK (ends_on >= starts_on),
            CONSTRAINT ck_integration_event_link_missing CHECK (missing_runs >= 0)
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_integration_event_link_event ON integration_event_link (event_id) WHERE event_id IS NOT NULL")
    # Termin und Verknüpfung immer im selben Mandanten (event hat kein UNIQUE (tenant_id, id))
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.hocx_integration_event_link_tenant_check() RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            BEGIN
                IF NEW.event_id IS NOT NULL
                   AND NOT EXISTS (SELECT 1 FROM event e WHERE e.id = NEW.event_id AND e.tenant_id = NEW.tenant_id) THEN
                    RAISE EXCEPTION 'integration_event_link: Termin gehört nicht zum Mandanten' USING ERRCODE = '23503';
                END IF;
                RETURN NEW;
            END;
            $$;
        """
    )
    op.execute(
        "CREATE TRIGGER trg_integration_event_link_tenant BEFORE INSERT OR UPDATE OF event_id, tenant_id "
        "ON integration_event_link FOR EACH ROW EXECUTE FUNCTION public.hocx_integration_event_link_tenant_check()"
    )
    op.execute("REVOKE ALL ON FUNCTION public.hocx_integration_event_link_tenant_check() FROM PUBLIC")
    op.execute(f"CREATE POLICY tenant_isolation ON public.integration_event_link FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.integration_event_link ENABLE ROW LEVEL SECURITY")

    # --- Kalender-Abo ---------------------------------------------------------------------------
    op.execute("ALTER TABLE calendar_feed ADD COLUMN include_holidays boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE calendar_feed DROP COLUMN IF EXISTS include_holidays")
    op.execute("DROP TABLE IF EXISTS integration_event_link")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_integration_event_link_tenant_check()")
    # Termine bleiben (als gewöhnliche Termine), die Verbindungen verschwinden
    op.execute(f"UPDATE event SET event_category_id = (SELECT id FROM event_category WHERE code = 'other') WHERE event_category_id = {HOLIDAY_ID}")  # sql-ok: Konstante
    op.execute("DELETE FROM integration_connection WHERE provider = 'openholidays'")
    op.execute("DELETE FROM integration_source WHERE mode = 'events'")
    op.execute("ALTER TABLE integration_source DROP CONSTRAINT ck_integration_source_mode")
    op.execute(
        "ALTER TABLE integration_source ADD CONSTRAINT ck_integration_source_mode "
        "CHECK (mode IN ('markers', 'projected', 'copied'))"
    )
    op.execute("DROP INDEX IF EXISTS idx_integration_connection_holiday_due")
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT IF EXISTS ck_integration_connection_config")
    op.execute("ALTER TABLE integration_connection DROP COLUMN IF EXISTS config")
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_interval")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_interval "
        "CHECK (sync_interval_minutes BETWEEN 60 AND 1440)"
    )
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT IF EXISTS ck_integration_connection_none_mode")
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_auth_mode")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_auth_mode "
        "CHECK (auth_mode IN ('once', 'stored', 'file'))"
    )
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_provider")
    op.execute("ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_provider CHECK (provider IN ('ecamp3'))")
    op.execute(f"DELETE FROM event_category WHERE id = {HOLIDAY_ID} AND code = 'holiday'")  # sql-ok: Konstante
