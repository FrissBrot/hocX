"""Mitglieder aus hitobito (MiData, Jubla, Cevi) lesend abgleichen - hocX 1.11.0 (Plan 2026-11-29).

- ``integration_connection``: Anbieter ``hitobito``, Anmeldemodus ``token`` (Service-Token einer
  hitobito-Ebene, verschlüsselt in ``secret_encrypted`` wie das gemerkte eCamp-Passwort, nur mit
  Zustimmung ``consent_at``). Der Token-Modus gehört genau zu diesem Anbieter. Ist die einrichtende
  Person weg, löscht der bestehende Trigger den Token und die Verbindung wartet auf einen neuen.
- ``integration_source.mode`` ``people``: die Quelle (eine hitobito-Ebene, z. B. eine Schar) gleicht
  Personen ab statt Zeitmarker oder Termine.
- ``integration_person_link``: hitobito-Person (``external_id``) ↔ hocX-Person (``app_user_id``) je
  Verbindung. ``applied_values`` ist der zuletzt aus hitobito übernommene Stand je Feld (daraus
  folgt: still übernehmen, hocX-Änderung behalten oder Konflikt), ``overrides`` die Felder, die
  dauerhaft bei hocX bleiben, ``roles_json`` nur Gruppe, Rollentyp und Daten der gezählten Rollen.
  Wird die Person in hocX gelöscht (FK ``SET NULL``), setzt ein Trigger den Link auf ``ignored`` und
  leert alle Werte - es bleibt nur die hitobito-ID, damit der nächste Lauf sie nicht neu anlegt.
  ``pending``: neue hitobito-Person mit unsicherer Zuordnung, wartet auf eine Entscheidung
  (``pending_values`` = Name/E-Mail aus hitobito bis dahin).
- ``integration_conflict``: offene Entscheidungen je Link und Feld (Feldkonflikt, Austritt bzw.
  Wiedereintritt einer Person mit Login, Login-E-Mail, Zuordnung).

Alle neuen Tabellen: ``tenant_id NOT NULL``, mandantengleiche Fremdschlüssel, RLS-Policy
``tenant_isolation`` (SECURITY-RULES 2.1, Muster 0300/0360).

Hinweis Zusammenführung: down_revision vorläufig 0493_finance_tx_protocol_fk (Kopf von main bei
Beginn 1.11), Bereich 0520-0529; beim Integrieren umhängen.

Revision ID: 0520_hitobito_people
Revises: 0493_finance_tx_protocol_fk
Create Date: 2026-12-02
"""

from __future__ import annotations

from alembic import op

revision = "0520_hitobito_people"
down_revision = "0493_finance_tx_protocol_fk"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"

_CREATOR_GONE = """
CREATE OR REPLACE FUNCTION public.hocx_integration_connection_creator_gone() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
    BEGIN
        IF NEW.created_by IS NULL AND OLD.created_by IS NOT NULL THEN
            NEW.secret_encrypted := NULL;
            NEW.session_encrypted := NULL;
            NEW.session_expires_at := NULL;
            -- Anmeldeadresse des gelöschten Kontos (Personenbezug) nicht beim Verein belassen
            NEW.account_label := NULL;
            IF NEW.auth_mode = 'stored' THEN
                NEW.status := 'paused';
                NEW.paused_at := now();
                NEW.last_error_code := 'creator_removed';
                NEW.last_error_at := now();
            ELSIF NEW.auth_mode = 'token' THEN
                -- hitobito: ohne Token kein Abgleich, bis jemand mit Recht einen neuen einträgt
                NEW.status := 'needs_reauth';
                NEW.paused_at := now();
                NEW.next_sync_at := NULL;
                NEW.last_error_code := 'creator_removed';
                NEW.last_error_at := now();
            END IF;
        END IF;
        RETURN NEW;
    END;
    $$;
"""

_CREATOR_GONE_OLD = """
CREATE OR REPLACE FUNCTION public.hocx_integration_connection_creator_gone() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
    BEGIN
        IF NEW.created_by IS NULL AND OLD.created_by IS NOT NULL THEN
            NEW.secret_encrypted := NULL;
            NEW.session_encrypted := NULL;
            NEW.session_expires_at := NULL;
            NEW.account_label := NULL;
            IF NEW.auth_mode = 'stored' THEN
                NEW.status := 'paused';
                NEW.paused_at := now();
                NEW.last_error_code := 'creator_removed';
                NEW.last_error_at := now();
            END IF;
        END IF;
        RETURN NEW;
    END;
    $$;
"""


def upgrade() -> None:
    # --- Verbindung -------------------------------------------------------------------------------
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_provider")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_provider "
        "CHECK (provider IN ('ecamp3', 'openholidays', 'hitobito'))"
    )
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_auth_mode")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_auth_mode "
        "CHECK (auth_mode IN ('once', 'stored', 'file', 'none', 'token'))"
    )
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_secret_mode")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_secret_mode CHECK ("
        "auth_mode IN ('stored', 'token') OR (secret_encrypted IS NULL AND session_encrypted IS NULL))"
    )
    # Service-Token nur für hitobito, hitobito nur mit Service-Token (Entscheid E1a); nie eine Sitzung
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_token_mode "
        "CHECK ((auth_mode = 'token') = (provider = 'hitobito') AND (auth_mode <> 'token' OR session_encrypted IS NULL))"
    )
    op.execute(
        "CREATE INDEX idx_integration_connection_hitobito_due ON integration_connection (next_sync_at) "
        "WHERE provider = 'hitobito' AND status = 'active'"
    )
    op.execute(_CREATOR_GONE)
    op.execute("ALTER TABLE integration_source DROP CONSTRAINT ck_integration_source_mode")
    op.execute(
        "ALTER TABLE integration_source ADD CONSTRAINT ck_integration_source_mode "
        "CHECK (mode IN ('markers', 'projected', 'copied', 'events', 'people'))"
    )

    # --- Person ↔ hitobito-Person -----------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE integration_person_link (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            connection_id uuid NOT NULL,
            external_id text NOT NULL,
            app_user_id bigint,
            state text NOT NULL DEFAULT 'linked',
            match_method text,
            applied_values jsonb NOT NULL DEFAULT '{}'::jsonb,
            overrides jsonb NOT NULL DEFAULT '[]'::jsonb,
            roles_json jsonb NOT NULL DEFAULT '[]'::jsonb,
            pending_values jsonb,
            content_hash text,
            missing_count smallint NOT NULL DEFAULT 0,
            last_seen_on date,
            linked_at timestamptz NOT NULL DEFAULT now(),
            last_synced_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_integration_person_link_connection FOREIGN KEY (tenant_id, connection_id)
                REFERENCES integration_connection (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_integration_person_link_user FOREIGN KEY (tenant_id, app_user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (app_user_id),
            CONSTRAINT uq_integration_person_link_external UNIQUE (tenant_id, connection_id, external_id),
            CONSTRAINT uq_integration_person_link_user UNIQUE (tenant_id, connection_id, app_user_id),
            CONSTRAINT uq_integration_person_link_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT ck_integration_person_link_external CHECK (external_id ~ '^[0-9]{1,18}$'),
            CONSTRAINT ck_integration_person_link_state CHECK (state IN ('linked', 'ignored', 'pending')),
            CONSTRAINT ck_integration_person_link_method CHECK (
                match_method IS NULL OR match_method IN ('email', 'name', 'manual', 'created')
            ),
            CONSTRAINT ck_integration_person_link_user_state CHECK ((state = 'linked') = (app_user_id IS NOT NULL)),
            CONSTRAINT ck_integration_person_link_pending CHECK (state = 'pending' OR pending_values IS NULL),
            CONSTRAINT ck_integration_person_link_json CHECK (
                jsonb_typeof(applied_values) = 'object' AND jsonb_typeof(overrides) = 'array'
                AND jsonb_typeof(roles_json) = 'array'
                AND pg_column_size(applied_values) + pg_column_size(roles_json) + pg_column_size(overrides)
                    + coalesce(pg_column_size(pending_values), 0) <= 16384
            ),
            CONSTRAINT ck_integration_person_link_missing CHECK (missing_count >= 0)
        )
        """
    )
    op.execute("CREATE INDEX idx_integration_person_link_user ON integration_person_link (tenant_id, app_user_id) WHERE app_user_id IS NOT NULL")
    # Person in hocX gelöscht (FK setzt app_user_id auf NULL): nur die hitobito-ID bleibt, damit der
    # Abgleich sie nicht neu anlegt; keine Personendaten mehr am Link (Plan 4.2 «In hocX gelöscht»).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.hocx_integration_person_link_user_gone() RETURNS trigger
            LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
            BEGIN
                IF NEW.app_user_id IS NULL AND OLD.app_user_id IS NOT NULL THEN
                    -- offene Entscheidungen enthalten Namen/E-Mail der gelöschten Person
                    DELETE FROM integration_conflict WHERE tenant_id = NEW.tenant_id AND link_id = NEW.id;
                    NEW.state := 'ignored';
                    NEW.applied_values := '{}'::jsonb;
                    NEW.overrides := '[]'::jsonb;
                    NEW.roles_json := '[]'::jsonb;
                    NEW.pending_values := NULL;
                    NEW.content_hash := NULL;
                    NEW.updated_at := now();
                END IF;
                RETURN NEW;
            END;
            $$;
        """
    )
    op.execute(
        "CREATE TRIGGER trg_integration_person_link_user_gone BEFORE UPDATE OF app_user_id ON integration_person_link "
        "FOR EACH ROW EXECUTE FUNCTION public.hocx_integration_person_link_user_gone()"
    )
    op.execute(f"CREATE POLICY tenant_isolation ON public.integration_person_link FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.integration_person_link ENABLE ROW LEVEL SECURITY")

    # --- Offene Entscheidungen --------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE integration_conflict (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            connection_id uuid NOT NULL,
            link_id uuid NOT NULL,
            field text NOT NULL,
            kind text NOT NULL,
            hocx_value text,
            external_value text,
            candidate_user_id bigint,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_integration_conflict_connection FOREIGN KEY (tenant_id, connection_id)
                REFERENCES integration_connection (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_integration_conflict_link FOREIGN KEY (tenant_id, link_id)
                REFERENCES integration_person_link (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_integration_conflict_candidate FOREIGN KEY (tenant_id, candidate_user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (candidate_user_id),
            CONSTRAINT uq_integration_conflict_field UNIQUE (tenant_id, link_id, field),
            CONSTRAINT ck_integration_conflict_field CHECK (
                field IN ('first_name', 'last_name', 'display_name', 'email', 'joined_at', 'left_at', 'match')
            ),
            CONSTRAINT ck_integration_conflict_kind CHECK (kind IN ('field', 'exit', 'return', 'email_login', 'match')),
            CONSTRAINT ck_integration_conflict_values CHECK (
                coalesce(char_length(hocx_value), 0) <= 400 AND coalesce(char_length(external_value), 0) <= 400
            )
        )
        """
    )
    op.execute("CREATE INDEX idx_integration_conflict_connection ON integration_conflict (tenant_id, connection_id, created_at, id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.integration_conflict FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.integration_conflict ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS integration_conflict")
    op.execute("DROP TABLE IF EXISTS integration_person_link")
    op.execute("DROP FUNCTION IF EXISTS public.hocx_integration_person_link_user_gone()")
    op.execute("DELETE FROM integration_connection WHERE provider = 'hitobito'")
    op.execute("ALTER TABLE integration_source DROP CONSTRAINT ck_integration_source_mode")
    op.execute(
        "ALTER TABLE integration_source ADD CONSTRAINT ck_integration_source_mode "
        "CHECK (mode IN ('markers', 'projected', 'copied', 'events'))"
    )
    op.execute(_CREATOR_GONE_OLD)
    op.execute("DROP INDEX IF EXISTS idx_integration_connection_hitobito_due")
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT IF EXISTS ck_integration_connection_token_mode")
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_secret_mode")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_secret_mode CHECK ("
        "auth_mode = 'stored' OR (secret_encrypted IS NULL AND session_encrypted IS NULL))"
    )
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_auth_mode")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_auth_mode "
        "CHECK (auth_mode IN ('once', 'stored', 'file', 'none'))"
    )
    op.execute("ALTER TABLE integration_connection DROP CONSTRAINT ck_integration_connection_provider")
    op.execute(
        "ALTER TABLE integration_connection ADD CONSTRAINT ck_integration_connection_provider "
        "CHECK (provider IN ('ecamp3', 'openholidays'))"
    )
