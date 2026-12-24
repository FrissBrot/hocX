"""Schalter «Importe über den Assistenten» (1.19 I4)

Neue Spalte ``assistant_tenant.import_enabled`` (Standard aus): die Organisation erlaubt, dass Personen dem
Assistenten eine Datei oder einen Text geben und daraus einen lokal gedeuteten Importvorschlag erhalten.
Angelegt wird weiterhin nur über den normalen Import mit dem Recht der Person.

Revision ID: 2100_assistant_import_switch
Revises: 2090_event_import_batch
Create Date: 2026-12-24
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision = "2100_assistant_import_switch"
down_revision = "2090_event_import_batch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Schalter der Organisation «Dateien über den Assistenten importieren» (Konzept «Import über den
    # Assistenten», Entscheid E4): Standard aus. Bestehende Zeilen bleiben unverändert (aus).
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE public.assistant_tenant ADD COLUMN import_enabled boolean NOT NULL DEFAULT false")
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("ALTER TABLE public.assistant_tenant DROP COLUMN IF EXISTS import_enabled")
