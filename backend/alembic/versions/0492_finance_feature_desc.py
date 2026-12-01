"""Beschreibung des Features «finance» ohne «Beiträge» (1.10).

0084_tenant_feature legte das Feature mit «Kassenbuch, Beiträge und Bussen» an; Mitgliederbeiträge
gibt es in hocX aber nicht. Die Oberfläche übersetzt über common.featureDescriptions.finance, die
DB-Beschreibung ist der Rückfall (Adminportal, ältere Clients). Nur geändert, solange der Text noch
der ursprüngliche ist - eine im Adminportal angepasste Beschreibung bleibt.

Revision ID: 0492_finance_feature_desc
Revises: 0491_privacy_breach_guard
Create Date: 2026-12-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0492_finance_feature_desc"
down_revision = "0491_privacy_breach_guard"
branch_labels = None
depends_on = None

OLD = "Kassenbuch, Beiträge und Bussen"
NEW = "Kassenbuch und Bussen"


def upgrade() -> None:
    op.execute(
        sa.text("UPDATE feature SET description = :new WHERE code = 'finance' AND description = :old").bindparams(new=NEW, old=OLD)
    )


def downgrade() -> None:
    op.execute(
        sa.text("UPDATE feature SET description = :old WHERE code = 'finance' AND description = :new").bindparams(new=NEW, old=OLD)
    )
