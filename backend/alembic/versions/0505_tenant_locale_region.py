"""Einrichtung 1.11 (E1): Vereinssprache und Kanton beim Verein.

- ``tenant.default_language``: Sprache des Vereins. Rückfall für Mails an Personen, die hocX noch
  nie selbst geöffnet haben (Einladung, Personen ohne Login), Standardsprache neuer Personen und
  Rückfall für die Dokumentsprache (``document_language``). ``NULL`` = Standard aus
  ``i18n/locales.json``. Ob die Sprache unterstützt ist, prüft die Anwendung gegen die generierte
  Locale-Konfiguration (eine Sprachliste gehört nicht in die Datenbank); der CHECK hält nur das
  Format fest.
- ``tenant.region_code``: Kanton bzw. Region nach ISO 3166-2 (``CH-BE``), geprüft gegen die
  Regionen der OpenHolidays API. Vorschlag für Feiertage und Schulferien (Externe Quellen).

Revision ID: 0505_tenant_locale_region
Revises: 0493_finance_tx_protocol_fk
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0505_tenant_locale_region"
down_revision = "0493_finance_tx_protocol_fk"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenant ADD COLUMN default_language text")
    op.execute("ALTER TABLE tenant ADD COLUMN region_code text")
    op.execute(
        "ALTER TABLE tenant ADD CONSTRAINT ck_tenant_default_language "
        "CHECK (default_language IS NULL OR default_language ~ '^[a-z]{2,3}$')"
    )
    op.execute(
        "ALTER TABLE tenant ADD CONSTRAINT ck_tenant_region_code "
        "CHECK (region_code IS NULL OR region_code ~ '^[A-Z]{2}-[A-Z0-9]{1,12}$')"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE tenant DROP CONSTRAINT IF EXISTS ck_tenant_region_code")
    op.execute("ALTER TABLE tenant DROP CONSTRAINT IF EXISTS ck_tenant_default_language")
    op.execute("ALTER TABLE tenant DROP COLUMN IF EXISTS region_code")
    op.execute("ALTER TABLE tenant DROP COLUMN IF EXISTS default_language")
