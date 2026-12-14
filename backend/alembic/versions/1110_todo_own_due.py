"""Sammelpendenz: eigene Frist je Person (due_is_own)

hocX 1.16, Paket T1 (Entscheid 9 vom 12.12.2026): Bearbeitende geben einer Person einer manuellen
Sammelpendenz eine eigene Frist (nur ein Datum). ``due_is_own`` am Kind markiert sie; das Verteilen
der gemeinsamen Frist (todo_collective_service.propagate) überspringt diese Kinder. Busse und
Erinnerungen lesen die Frist des Kinds ohnehin schon (resolved_due_date), darum keine weitere
Änderung. Gesetzt wird sie nur an Kindern einer manuellen Sammelpendenz (Dienst); bewusst ohne
CHECK, weil der Abgleich einer Abgabe Kinder lösen kann (parent_id NULL) - das Kennzeichen ist dann
wirkungslos.

Bestand: keine Datenänderung (Vorgabe false). Rückbau entfernt die Spalte; die eigenen Daten
bleiben als Frist des Kinds stehen, bis die gemeinsame Frist das nächste Mal verteilt wird.

Revision ID: 1110_todo_own_due
Revises: 1100_protocol_classification
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision = "1110_todo_own_due"
down_revision = "1100_protocol_classification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "protocol_todo",
        sa.Column("due_is_own", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("protocol_todo", "due_is_own")
