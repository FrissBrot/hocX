"""Liste der Unterauftragsbearbeiter (Privacy-Audit 2026-11-28, LEG-004)

- ``subprocessor`` (Plattformdaten, kein Mandantenbezug, keine Personendaten): Anbieter, Zweck,
  Staat, Datenkategorien, Reihenfolge. Der Plattform-Admin pflegt die Einträge in der Konsole; die
  öffentliche Seite «Unterauftragsbearbeiter» liest sie zur Laufzeit - ein Anbieterwechsel braucht
  keinen neuen Build.
- ``subprocessor_list_state`` (eine Zeile): Zeitpunkt der letzten Änderung der Liste (auch nach dem
  Löschen eines Eintrags), als «Stand» auf der öffentlichen Seite, und Zeitpunkt der letzten
  Information der Vereine («Vereine informieren»). Daraus leitet sich der Hinweis ab, dass die
  Liste seit der letzten Information geändert wurde.
- Keine vorbelegten Einträge: die Angaben liefert der Betreiber. Leere Liste = die Seite zeigt
  «wird ergänzt», der Systemstatus warnt (Check ``subprocessors``).

Revision ID: 0332_subprocessors
Revises: 0331_dpa_versions
Create Date: 2026-11-28
"""

from __future__ import annotations

from alembic import op

revision = "0332_subprocessors"
down_revision = "0331_dpa_versions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE subprocessor (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            public_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
            name text NOT NULL,
            purpose text NOT NULL,
            country text NOT NULL,
            data_categories text NOT NULL,
            sort_order integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_subprocessor_name CHECK (length(name) BETWEEN 1 AND 200),
            CONSTRAINT ck_subprocessor_purpose CHECK (length(purpose) BETWEEN 1 AND 500),
            CONSTRAINT ck_subprocessor_country CHECK (length(country) BETWEEN 1 AND 200),
            CONSTRAINT ck_subprocessor_data_categories CHECK (length(data_categories) BETWEEN 1 AND 500)
        )
        """
    )
    op.execute("CREATE INDEX idx_subprocessor_order ON subprocessor (sort_order, id)")
    op.execute(
        """
        CREATE TABLE subprocessor_list_state (
            id boolean PRIMARY KEY DEFAULT true,
            changed_at timestamptz,
            notified_at timestamptz,
            notified_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            CONSTRAINT ck_subprocessor_list_state_single CHECK (id)
        )
        """
    )
    op.execute("INSERT INTO subprocessor_list_state (id) VALUES (true)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS subprocessor_list_state")
    op.execute("DROP TABLE IF EXISTS subprocessor")
