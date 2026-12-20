"""Hitobito person fields

Revision ID: 1820_hitobito_person_fields
Revises: 1810_list_assignment_manual
Create Date: 2026-12-18
"""

import sqlalchemy as sa
from alembic import op

revision = "1820_hitobito_person_fields"
down_revision = "1810_list_assignment_manual"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # P6 (1.18): Herkunft eines Listeneintrags. NULL = in hocX gepflegt; 'hitobito' = aus einer
    # hitobito-Verbindung übernommen (Rollen → Funktion), dann in hocX gesperrt (entry_is_managed).
    # list_entry ist eine Untertabelle von list_definition (keine eigene tenant_id); die RLS-Policy
    # erbt über die Elterntabelle (0134_child_table_rls), darum hier keine neue Policy nötig.
    op.add_column("list_entry", sa.Column("source", sa.Text(), nullable=True))
    op.add_column("list_entry", sa.Column("source_key", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_list_entry_source", "list_entry", "source IS NULL OR source IN ('hitobito')",
    )
    # Je Verbindung und Rollentyp (bzw. zusammengelegtem Ziel) genau ein Eintrag je Liste.
    op.create_index(
        "uq_list_entry_source_key", "list_entry", ["list_definition_id", "source_key"],
        unique=True, postgresql_where=sa.text("source_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_list_entry_source_key", table_name="list_entry")
    op.drop_constraint("ck_list_entry_source", "list_entry", type_="check")
    op.drop_column("list_entry", "source_key")
    op.drop_column("list_entry", "source")
