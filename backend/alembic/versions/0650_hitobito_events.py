"""Anlässe und Lager aus hitobito übernehmen - hocX 1.12.0 (Plan 2026-12-03).

- ``event.spezial_count1..3``: frei benennbare Zahlenfelder am Termin (Alias/Ausblenden über
  ``tenant.event_field_config_json`` wie die übrigen Spezialfelder), z. B. «Anzahl Kinder» aus
  den Rollen eines hitobito-Lagers. NULL = keine Angabe.
- ``hitobito_event_sync``: Abgleich der Anlässe je hitobito-Verbindung (an/aus, Zeitpunkte,
  kuratierter Fehlercode). Fehlt dem Token der Bereich «Anlässe», steht hier ``events_scope_missing``.
- ``hitobito_event_link``: hitobito-Anlass (``external_id``) ↔ hocX-Termin. Zustände:
  ``pending`` (neu, wartet auf einen Entscheid), ``linked``, ``ignored``, ``unlinked`` (Verknüpfung
  aufgehoben: alles in hocX frei, der Anlass wird nicht mehr gemeldet; «wieder verknüpfen» möglich).
  ``snapshot`` hält nur Angaben zum Anlass (Titel, Daten, Ort, Art, Beschreibung) und **Zahlen**
  je Rolle - nie Namen oder andere Personendaten aus hitobito (Teilnehmende sind oft Kinder).
  ``field_map``/``role_map``: Zuordnung der Angaben bzw. Rollen auf hocX-Felder.
  Termin in hocX gelöscht (FK ``SET NULL``) → Trigger setzt den Link auf ``ignored``.
- ``hitobito_event_rule``: Zuordnung als Vorlage fürs Folgejahr (Schlüssel aus Art, Gruppe und
  normalisiertem Titel ohne Jahreszahl), optional «künftig automatisch übernehmen».

Alle neuen Tabellen: ``tenant_id NOT NULL``, mandantengleiche Fremdschlüssel bzw. Trigger für den
Termin (event hat kein UNIQUE (tenant_id, id), Muster 0360), RLS-Policy ``tenant_isolation``.

Revision ID: 0650_hitobito_events
Revises: 0555_claude_original_link
Create Date: 2026-12-03
"""

from __future__ import annotations

from alembic import op

revision = "0650_hitobito_events"
down_revision = "0555_claude_original_link"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

FIELD_TARGETS = (
    "'leadership_ids', 'participant_ids', 'organizer_ids', 'spezial1_ids', 'spezial2_ids', 'spezial3_ids'"
)


def upgrade() -> None:
    # --- Zahlen-Spezialfelder am Termin -------------------------------------------------------------
    for index in (1, 2, 3):
        op.execute(f"ALTER TABLE event ADD COLUMN spezial_count{index} integer")  # sql-ok: feste Spaltennamen
        op.execute(  # sql-ok: feste Spaltennamen
            f"ALTER TABLE event ADD CONSTRAINT ck_event_spezial_count{index} CHECK (spezial_count{index} IS NULL OR spezial_count{index} >= 0)"
        )

    # --- Abgleich je Verbindung -------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE hitobito_event_sync (
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            connection_id uuid NOT NULL,
            enabled boolean NOT NULL DEFAULT false,
            next_sync_at timestamptz,
            last_attempt_at timestamptz,
            last_success_at timestamptz,
            last_error_code text,
            failure_count smallint NOT NULL DEFAULT 0,
            notified_through timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, connection_id),
            CONSTRAINT fk_hitobito_event_sync_connection FOREIGN KEY (tenant_id, connection_id)
                REFERENCES integration_connection (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_hitobito_event_sync_error CHECK (last_error_code IS NULL OR char_length(last_error_code) <= 60),
            CONSTRAINT ck_hitobito_event_sync_failures CHECK (failure_count >= 0)
        )
        """
    )
    op.execute("CREATE INDEX idx_hitobito_event_sync_due ON hitobito_event_sync (next_sync_at) WHERE enabled")
    op.execute(f"CREATE POLICY tenant_isolation ON public.hitobito_event_sync FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.hitobito_event_sync ENABLE ROW LEVEL SECURITY")

    # --- Vorlagen fürs Folgejahr ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE hitobito_event_rule (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            connection_id uuid NOT NULL,
            match_key text NOT NULL,
            label text NOT NULL DEFAULT '',
            field_map jsonb NOT NULL DEFAULT '{}'::jsonb,
            role_map jsonb NOT NULL DEFAULT '{}'::jsonb,
            auto_apply boolean NOT NULL DEFAULT false,
            last_event_id bigint REFERENCES event(id) ON DELETE SET NULL,
            created_by bigint,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_hitobito_event_rule_connection FOREIGN KEY (tenant_id, connection_id)
                REFERENCES integration_connection (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_hitobito_event_rule_creator FOREIGN KEY (tenant_id, created_by)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (created_by),
            CONSTRAINT uq_hitobito_event_rule_key UNIQUE (tenant_id, connection_id, match_key),
            CONSTRAINT uq_hitobito_event_rule_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT ck_hitobito_event_rule_key CHECK (char_length(match_key) BETWEEN 1 AND 300),
            CONSTRAINT ck_hitobito_event_rule_label CHECK (char_length(label) <= 200),
            CONSTRAINT ck_hitobito_event_rule_json CHECK (
                jsonb_typeof(field_map) = 'object' AND jsonb_typeof(role_map) = 'object'
                AND pg_column_size(field_map) + pg_column_size(role_map) <= 16384
            )
        )
        """
    )
    op.execute(f"CREATE POLICY tenant_isolation ON public.hitobito_event_rule FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.hitobito_event_rule ENABLE ROW LEVEL SECURITY")

    # --- Anlass ↔ Termin ---------------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE hitobito_event_link (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            connection_id uuid NOT NULL,
            external_id text NOT NULL,
            event_id bigint REFERENCES event(id) ON DELETE SET NULL,
            state text NOT NULL DEFAULT 'pending',
            remote_state text NOT NULL DEFAULT 'active',
            snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
            field_map jsonb NOT NULL DEFAULT '{}'::jsonb,
            role_map jsonb NOT NULL DEFAULT '{}'::jsonb,
            rule_id uuid,
            starts_on date,
            content_hash text,
            missing_runs smallint NOT NULL DEFAULT 0,
            decided_by bigint,
            decided_at timestamptz,
            last_synced_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_hitobito_event_link_connection FOREIGN KEY (tenant_id, connection_id)
                REFERENCES integration_connection (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_hitobito_event_link_rule FOREIGN KEY (tenant_id, rule_id)
                REFERENCES hitobito_event_rule (tenant_id, id) ON DELETE SET NULL (rule_id),
            CONSTRAINT fk_hitobito_event_link_decider FOREIGN KEY (tenant_id, decided_by)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (decided_by),
            CONSTRAINT uq_hitobito_event_link_external UNIQUE (tenant_id, connection_id, external_id),
            CONSTRAINT ck_hitobito_event_link_external CHECK (external_id ~ '^[0-9]{1,18}$'),
            CONSTRAINT ck_hitobito_event_link_state CHECK (state IN ('pending', 'linked', 'ignored', 'unlinked')),
            CONSTRAINT ck_hitobito_event_link_remote CHECK (remote_state IN ('active', 'cancelled', 'deleted')),
            CONSTRAINT ck_hitobito_event_link_event_state CHECK (state <> 'linked' OR event_id IS NOT NULL),
            CONSTRAINT ck_hitobito_event_link_json CHECK (
                jsonb_typeof(snapshot) = 'object' AND jsonb_typeof(field_map) = 'object' AND jsonb_typeof(role_map) = 'object'
                AND pg_column_size(snapshot) + pg_column_size(field_map) + pg_column_size(role_map) <= 32768
            ),
            CONSTRAINT ck_hitobito_event_link_missing CHECK (missing_runs >= 0)
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_hitobito_event_link_event ON hitobito_event_link (event_id) WHERE event_id IS NOT NULL")
    op.execute("CREATE INDEX idx_hitobito_event_link_state ON hitobito_event_link (tenant_id, connection_id, state, starts_on)")
    # Termin und Verknüpfung immer im selben Mandanten (Muster 0360); Termin gelöscht → ignoriert
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.hocx_hitobito_event_link_check() RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            BEGIN
                IF NEW.event_id IS NOT NULL
                   AND NOT EXISTS (SELECT 1 FROM event e WHERE e.id = NEW.event_id AND e.tenant_id = NEW.tenant_id) THEN
                    RAISE EXCEPTION 'hitobito_event_link: Termin gehört nicht zum Mandanten' USING ERRCODE = '23503';
                END IF;
                IF TG_OP = 'UPDATE' AND NEW.event_id IS NULL AND OLD.event_id IS NOT NULL AND NEW.state IN ('linked', 'unlinked') THEN
                    -- Termin in hocX gelöscht: der Anlass wird nicht neu angelegt und nicht mehr gemeldet
                    NEW.state := 'ignored';
                    NEW.updated_at := now();
                END IF;
                RETURN NEW;
            END;
            $$;
        """
    )
    op.execute(
        "CREATE TRIGGER trg_hitobito_event_link_check BEFORE INSERT OR UPDATE OF event_id, tenant_id, state "
        "ON hitobito_event_link FOR EACH ROW EXECUTE FUNCTION public.hocx_hitobito_event_link_check()"
    )
    op.execute("REVOKE ALL ON FUNCTION public.hocx_hitobito_event_link_check() FROM PUBLIC")
    op.execute(f"CREATE POLICY tenant_isolation ON public.hitobito_event_link FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.hitobito_event_link ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS hitobito_event_link")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_hitobito_event_link_check()")
    op.execute("DROP TABLE IF EXISTS hitobito_event_rule")
    op.execute("DROP TABLE IF EXISTS hitobito_event_sync")
    for index in (1, 2, 3):
        op.execute(f"ALTER TABLE event DROP CONSTRAINT IF EXISTS ck_event_spezial_count{index}")  # sql-ok: feste Namen
        op.execute(f"ALTER TABLE event DROP COLUMN IF EXISTS spezial_count{index}")  # sql-ok: feste Namen
