"""Hauptzyklus je Mandant (1.11, Entscheid des Nutzers 2.12.2026, Jahreszyklen).

Genau ein Jahreszyklus (``cycle_config``) je Mandant ist der Hauptzyklus. Überall, wo ein Zyklus
gewählt wird (Vorlagen, Abgaben, Aufgabenpakete, Alben, Galerie-Upload, Dokumente,
Protokoll-Diagramme), ist er vorausgewählt; die Auswahl erscheint nur bei mehr als einem Zyklus.

- ``cycle_config.is_primary boolean NOT NULL DEFAULT false`` und ein eindeutiger Teilindex
  ``(tenant_id) WHERE is_primary``: höchstens ein Hauptzyklus je Mandant, auch bei gleichzeitigen
  Änderungen. «Genau einer» (sobald es Zyklen gibt) halten die Routen ein: der erste Zyklus wird
  Hauptzyklus, der Hauptzyklus lässt sich nicht löschen, solange es andere gibt.
- Bestand: hat ein Mandant genau einen Zyklus, wird dieser Hauptzyklus. Bei mehreren gewinnt der
  Zyklus, den die meisten Protokollvorlagen nutzen (er bestimmt heute schon die Nummerierung der
  meisten Protokolle, ist also fachlich «der» Vereinszyklus); bei Gleichstand der älteste
  (``created_at``, dann ``id``). Mandanten ohne Zyklus bekommen keinen.

Revision ID: 0511_cycle_primary
Revises: 0510_setup_progress
Create Date: 2026-12-02
"""

from __future__ import annotations

from alembic import op

revision = "0511_cycle_primary"
down_revision = "0510_setup_progress"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE cycle_config ADD COLUMN is_primary boolean NOT NULL DEFAULT false")
    op.execute(
        """
        WITH ranked AS (
            SELECT c.id,
                   row_number() OVER (
                       PARTITION BY c.tenant_id
                       ORDER BY (SELECT count(*) FROM template t WHERE t.cycle_config_id = c.id) DESC,
                                c.created_at, c.id
                   ) AS rn
            FROM cycle_config c
        )
        UPDATE cycle_config SET is_primary = true
        FROM ranked
        WHERE ranked.id = cycle_config.id AND ranked.rn = 1
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_cycle_config_primary ON cycle_config (tenant_id) WHERE is_primary")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_cycle_config_primary")
    op.execute("ALTER TABLE cycle_config DROP COLUMN IF EXISTS is_primary")
