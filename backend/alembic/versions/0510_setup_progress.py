"""Einrichtung 1.11 (E0): Fortschritt des Einrichtungs-Assistenten.

- ``tenant.setup_mode``: ``wizard`` (Assistent und Willkommen, neue Vereine), ``card`` (nur Karte
  mit offenen, aus Daten ableitbaren Schritten; Bestandsvereine) oder ``off`` (ausgeblendet).
  Standard der Spalte ist ``card``: nur ``AdminTenantService.create_tenant`` legt Vereine bewusst
  im Modus ``wizard`` an. So bekommen Kopien, Importe und Testdaten nie unbemerkt den Assistenten
  samt AVV-Sperre (Import und Einladung erst nach angenommenem AVV).
- ``tenant.setup_started_at``: Beginn der Einrichtung. Bestandsvereine erhalten den Zeitpunkt des
  Updates - Features, die später dazukommen, erscheinen als «Neu im Abo»; Konten, die später
  angelegt werden, bekommen ihren persönlichen Assistenten.
- ``setup_step_state``: nur von Hand gesetzte Status (erledigt, übersprungen, nicht nötig). Keine
  Zeile = offen bzw. aus den Daten abgeleitet. ``user_id`` NULL = Schritt des Vereins, sonst
  persönlicher Schritt. Die Schlüssel prüft der Code-Katalog (``services/setup/catalog.py``), nicht
  ein CHECK - neue Schritte brauchen keine Migration. ``choice`` hält nur gewählte Optionen
  (z. B. ``{"preset": "pfadijahr"}``), keine Personendaten.
- ``setup_person``: je Konto Willkommen gesehen, Assistent beendet, Karte ausgeblendet,
  Erinnerung durch die Verwaltung (Wochensperre in der Datenbank, übersteht Neustarts).
- Beide Tabellen: ``tenant_id NOT NULL`` und RLS. Konten nur aus demselben Mandanten
  (zusammengesetzter Fremdschlüssel auf ``app_user (tenant_id, id)``).

Revision ID: 0510_setup_progress
Revises: 0505_tenant_locale_region
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0510_setup_progress"
down_revision = "0505_tenant_locale_region"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    # Bestand: Kartenmodus, Beginn = Zeitpunkt des Updates (NOT NULL DEFAULT füllt alle Zeilen)
    op.execute("ALTER TABLE tenant ADD COLUMN setup_mode text NOT NULL DEFAULT 'card'")
    op.execute("ALTER TABLE tenant ADD CONSTRAINT ck_tenant_setup_mode CHECK (setup_mode IN ('wizard', 'card', 'off'))")
    op.execute("ALTER TABLE tenant ADD COLUMN setup_started_at timestamptz NOT NULL DEFAULT now()")

    op.execute(
        """
        CREATE TABLE setup_step_state (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            user_id bigint,
            step_key text NOT NULL,
            status text NOT NULL,
            choice jsonb NOT NULL DEFAULT '{}'::jsonb,
            set_by_user_id bigint,
            set_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_setup_step_state UNIQUE NULLS NOT DISTINCT (tenant_id, user_id, step_key),
            CONSTRAINT fk_setup_step_state_user FOREIGN KEY (tenant_id, user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_setup_step_state_set_by FOREIGN KEY (tenant_id, set_by_user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (set_by_user_id),
            CONSTRAINT ck_setup_step_state_status CHECK (status IN ('done', 'skipped', 'not_needed')),
            CONSTRAINT ck_setup_step_state_key CHECK (step_key ~ '^[a-z][a-z0-9_]{0,39}$'),
            CONSTRAINT ck_setup_step_state_choice CHECK (jsonb_typeof(choice) = 'object' AND pg_column_size(choice) <= 2048)
        )
        """
    )
    op.execute("CREATE INDEX idx_setup_step_state_user ON setup_step_state (user_id) WHERE user_id IS NOT NULL")
    op.execute("CREATE INDEX idx_setup_step_state_set_by ON setup_step_state (set_by_user_id) WHERE set_by_user_id IS NOT NULL")
    op.execute(f"CREATE POLICY tenant_isolation ON public.setup_step_state FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.setup_step_state ENABLE ROW LEVEL SECURITY")

    op.execute(
        """
        CREATE TABLE setup_person (
            user_id bigint PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            welcome_seen_at timestamptz,
            wizard_finished_at timestamptz,
            card_hidden_at timestamptz,
            card_hide_reminder_shown_at timestamptz,
            last_reminded_at timestamptz,
            reminder_count integer NOT NULL DEFAULT 0,
            desktop_link_sent_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_setup_person_user FOREIGN KEY (tenant_id, user_id)
                REFERENCES app_user (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_setup_person_reminder_count CHECK (reminder_count >= 0)
        )
        """
    )
    op.execute("CREATE INDEX idx_setup_person_tenant ON setup_person (tenant_id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.setup_person FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.setup_person ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS setup_person")
    op.execute("DROP TABLE IF EXISTS setup_step_state")
    op.execute("ALTER TABLE tenant DROP CONSTRAINT IF EXISTS ck_tenant_setup_mode")
    op.execute("ALTER TABLE tenant DROP COLUMN IF EXISTS setup_started_at")
    op.execute("ALTER TABLE tenant DROP COLUMN IF EXISTS setup_mode")
