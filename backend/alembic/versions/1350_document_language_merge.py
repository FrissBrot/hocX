"""Dokumentsprache in die Sprache der Organisation zusammenführen

Revision ID: 1350_document_language_merge
Revises: 1320_protocol_block_origin
Create Date: 2026-12-13
"""

import sqlalchemy as sa
from alembic import op

# Standardsprache wie zur Laufzeit (i18n/locales.json); eingefroren, damit die Migration stabil bleibt
DEFAULT_LOCALE = "de"

revision = "1350_document_language_merge"
down_revision = "1320_protocol_block_origin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Seit 1.16 gilt für Dokumente die Sprache der Organisation (tenant.default_language). Eine
    # abweichende Dokumentsprache bleibt als Ausnahme stehen (Einstellungen › Organisation zeigt sie
    # mit «Zurücksetzen»); eine gleiche fällt einmalig weg. NULL in default_language heisst
    # Standardsprache (services/tenant_locale.py), darum wird dagegen verglichen.
    # Die Spalte bleibt vorerst (Entfernen in einer späteren Version).
    op.execute(
        sa.text(
            "UPDATE tenant SET document_language = NULL "
            "WHERE document_language IS NOT NULL "
            "AND document_language = COALESCE(default_language, :default_locale)"
        ).bindparams(default_locale=DEFAULT_LOCALE)
    )


def downgrade() -> None:
    # Gelöschte gleiche Werte waren gleichbedeutend mit NULL (Rückfall auf die Organisationssprache).
    pass
