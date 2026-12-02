"""finance_transaction.protocol_id: ON DELETE SET NULL statt CASCADE.

Die Baseline legte den Fremdschlüssel mit ON DELETE CASCADE an, das Modell
(FinanceTransaction.protocol_id) beschreibt SET NULL. Wer ein Protokoll löschte (meetings.edit),
löschte damit dessen Buchungen aus der Kasse - ohne finances.manage, ohne Audit und mit verändertem
Kontostand. Buchungen gehören zum Konto; der Protokollbezug ist nur ein Verweis und fällt beim
Löschen des Protokolls weg.

Revision ID: 0493_finance_tx_protocol_fk
Revises: 0492_finance_feature_desc
Create Date: 2026-12-02
"""

from __future__ import annotations

from alembic import op

revision = "0493_finance_tx_protocol_fk"
down_revision = "0492_finance_feature_desc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE finance_transaction DROP CONSTRAINT IF EXISTS finance_transaction_protocol_id_fkey")
    op.execute(
        "ALTER TABLE finance_transaction ADD CONSTRAINT finance_transaction_protocol_id_fkey "
        "FOREIGN KEY (protocol_id) REFERENCES protocol(id) ON DELETE SET NULL"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE finance_transaction DROP CONSTRAINT IF EXISTS finance_transaction_protocol_id_fkey")
    op.execute(
        "ALTER TABLE finance_transaction ADD CONSTRAINT finance_transaction_protocol_id_fkey "
        "FOREIGN KEY (protocol_id) REFERENCES protocol(id) ON DELETE CASCADE"
    )
