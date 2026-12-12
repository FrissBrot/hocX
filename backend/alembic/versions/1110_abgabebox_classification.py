"""Klassifizierung - Abgabebox zeigt nur Aufträge bis «intern» (hocX 1.16, Paket K5)

Mit K5 lässt sich die Stufe eines Abgabe-Auftrags setzen (``submission_assignment.classification``,
Spalten aus 1020). Ein Abgabebox-Link ist ein Weg ohne Anmeldung (Kanal share im Katalog,
höchstens «intern»): vertrauliche Aufträge dürfen dort weder mit Titel/Beschreibung erscheinen noch
Dateien annehmen. Die Abgabebox filtert das selbst (``abgabebox-backend/app/repository.py``,
``_shareable``); diese RESTRICTIVE-Policy erzwingt es zusätzlich in der Datenbank für die Rolle
``hocx_abgabebox`` - auch bei einem vergessenen Filter. Untertabellen (Uploads, Dateien, Protokoll
der Uploads, Link-Zuordnung) prüfen über ``submission_assignment`` und folgen damit automatisch:
ein Upload in einen vertraulichen Auftrag scheitert an WITH CHECK.

Keine Datenänderung (Bestand bleibt «intern», Spalten-Default aus 1020).

Revision ID: 1110_abgabebox_classification
Revises: 1100_protocol_classification
Create Date: 2026-12-12
"""

from alembic import op

revision = "1110_abgabebox_classification"
down_revision = "1100_protocol_classification"
branch_labels = None
depends_on = None

ROLE = "hocx_abgabebox"
POLICY = "abgabebox_classification"
# Stufe «intern» (permissions/catalog.json, classification.channels.share)
SHAREABLE_LEVEL = 1


def upgrade() -> None:
    op.execute(
        f"CREATE POLICY {POLICY} ON public.submission_assignment AS RESTRICTIVE FOR ALL TO {ROLE} "  # sql-ok: feste Bezeichner
        f"USING (GREATEST(classification, classification_min) <= {SHAREABLE_LEVEL}) "
        f"WITH CHECK (GREATEST(classification, classification_min) <= {SHAREABLE_LEVEL})"
    )


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {POLICY} ON public.submission_assignment")  # sql-ok: feste Bezeichner
