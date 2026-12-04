"""Eigene Schriften: Lizenzbestätigung beim Hochladen (1.13, Erscheinungsbild).

Wer im Document Studio bzw. in der Einrichtung eine Schriftdatei hochlädt, bestätigt, dass die
Organisation sie in Dokumenten verwenden darf. ``document_asset`` hält fest, wann und von wem
(``license_confirmed_at``/``license_confirmed_by``); Bilder und ältere Schriften bleiben leer.
``document_asset`` hat tenant_id mit RLS, daran ändert sich nichts.

Revision ID: 0850_font_license_confirm
Revises: 0841_brand_name_follows_tenant
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "0850_font_license_confirm"
down_revision = "0841_brand_name_follows_tenant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_asset", sa.Column("license_confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "document_asset",
        sa.Column("license_confirmed_by", sa.BigInteger(), sa.ForeignKey("app_user.id", ondelete="SET NULL", name="fk_document_asset_license_confirmed_by"), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("document_asset", "license_confirmed_by")
    op.drop_column("document_asset", "license_confirmed_at")
