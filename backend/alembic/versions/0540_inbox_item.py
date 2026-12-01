"""Benachrichtigungen in der App (hocX 1.11, Glocke und Seite «Benachrichtigungen»).

Eine Quelle: jede Benachrichtigung entsteht weiter über ``app.notifications.publish``; dieselbe
Veröffentlichung legt neben der Mail-Warteschlange (``notification``) einen Eintrag in der App an.

- ``inbox_item``: ein Eintrag je Person und Subjekt (``subject_type`` + ``subject_ref``, z. B.
  ``todo`` + public_id). Gleiche Ereignisse zum selben Subjekt landen, solange der Eintrag offen
  (ungelesen, nicht erledigt) ist, im selben Eintrag (``bundle_key``, ``event_count``: «3 neue
  Abgaben zu Lagerbudget»). ``read_at``: gelesen (von Hand oder automatisch, wenn die Person das
  Subjekt öffnet bzw. die passende Aktion ausführt); ``resolved_at``: das Subjekt ist
  gegenstandslos (Pendenz von jemand anderem erledigt, gelöscht, Busse storniert). ``title`` und
  ``params`` enthalten nur Titel/Nötigstes, keine Personendaten Dritter. Aufbewahrung 90 Tage
  (Job ``inbox_maintenance``).
- Zähler: ein Teilindex über offene Einträge je Person (``idx_inbox_item_open``), zugleich die
  Eindeutigkeit der Bündelung.
- ``notification_preference.app_enabled``: Kanal «In hocX» je Kategorie. Bestandsschutz: ``enabled``
  (E-Mail) bleibt unverändert, App ist für alle standardmässig an.
- ``tenant_id`` + RLS wie jede Tabelle mit Mandantendaten (SECURITY-RULES 2.1); dass nur die eigene
  Person ihre Einträge sieht, prüfen die Abfragen (``user_id``) - RLS kennt nur den Mandanten.
  Der Claude-Connector (``hocx_connector``) bekommt keine Rechte auf die Tabelle.

Revision ID: 0540_inbox_item
Revises: 0491_privacy_breach_guard
Create Date: 2026-12-01
"""

from __future__ import annotations

from alembic import op

revision = "0540_inbox_item"
down_revision = "0491_privacy_breach_guard"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE inbox_item (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7() UNIQUE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            category text NOT NULL,
            kind text NOT NULL,
            subject_type text NOT NULL,
            subject_ref text NOT NULL,
            bundle_key text NOT NULL,
            title text NOT NULL DEFAULT '',
            params jsonb NOT NULL DEFAULT '{}'::jsonb,
            event_count integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            read_at timestamptz,
            resolved_at timestamptz,
            CONSTRAINT ck_inbox_item_title CHECK (char_length(title) <= 300),
            CONSTRAINT ck_inbox_item_params CHECK (jsonb_typeof(params) = 'object'),
            CONSTRAINT ck_inbox_item_count CHECK (event_count >= 1),
            CONSTRAINT ck_inbox_item_subject CHECK (char_length(subject_type) BETWEEN 1 AND 40 AND char_length(subject_ref) BETWEEN 1 AND 80)
        )
        """
    )
    # Zähler und Bündelung: offene Einträge je Person (ein Teilindex für beides)
    op.execute(
        "CREATE UNIQUE INDEX idx_inbox_item_open ON inbox_item (user_id, bundle_key) "
        "WHERE read_at IS NULL AND resolved_at IS NULL"
    )
    # Liste (neueste zuerst) und Auto-gelesen je Subjekt
    op.execute("CREATE INDEX idx_inbox_item_user ON inbox_item (user_id, updated_at DESC, id DESC)")
    op.execute("CREATE INDEX idx_inbox_item_subject ON inbox_item (subject_type, subject_ref) WHERE read_at IS NULL AND resolved_at IS NULL")
    op.execute("CREATE INDEX idx_inbox_item_tenant ON inbox_item (tenant_id)")
    op.execute("CREATE INDEX idx_inbox_item_created ON inbox_item (created_at)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.inbox_item FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.inbox_item ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE notification_preference ADD COLUMN app_enabled boolean NOT NULL DEFAULT true")


def downgrade() -> None:
    op.execute("ALTER TABLE notification_preference DROP COLUMN IF EXISTS app_enabled")
    op.execute("DROP TABLE IF EXISTS inbox_item")
