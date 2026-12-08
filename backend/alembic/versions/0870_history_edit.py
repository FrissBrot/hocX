"""Neues Recht «Abgeschlossene Daten ändern» (``history.edit``, hocX 1.13).

Gilt für Änderungen an abgeschlossenen bzw. eingefrorenen Daten, immer mit Pflicht-Begründung und
Audit-Eintrag:

- historische Listen-Schnappschüsse (``table_snapshot``) bearbeiten oder Zeilen entfernen - bisher
  reichte ``templates.manage`` mit ``confirm_historical_edit``;
- abgeschlossene Geschäftsjahre wiedereröffnen (Finanzen, 0860);
- abgeschlossene (eingefrorene) Protokolle wiedereröffnen - zusätzlich zu ``meetings.approve``.

Standard nur ``admin`` (hat immer alle Rechte, keine Zeilen). Keine andere Standardrolle bekommt das
Recht, ``hocx_seed_tenant_roles`` bleibt unverändert. Selbst erstellte Rollen bekommen es nicht
automatisch: das Recht verschärft bewusst (bisher genügten ``templates.manage`` bzw.
``meetings.approve``); ein Admin kann es einer Rolle gezielt geben.

Revision ID: 0870_history_edit
Revises: 0860_finance_ledger
Create Date: 2026-12-04
"""

from alembic import op

revision = "0870_history_edit"
down_revision = "0860_finance_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("INSERT INTO permission (key) VALUES ('history.edit') ON CONFLICT DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM tenant_role_permission WHERE permission_key = 'history.edit'")
    op.execute("DELETE FROM permission WHERE key = 'history.edit'")
