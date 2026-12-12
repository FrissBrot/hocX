"""Buchung mit Termin verknüpfen (1.16)

Optionaler Verweis ``finance_transaction.event_id`` auf den Termin, analog zu ``protocol_id``:
Löschen des Termins setzt ihn auf NULL, die Buchung bleibt. Reine Verknüpfung - die Trigger des
Hauptbuchs (0860, ``hocx_finance_tx_ledger``/``hocx_finance_tx_guard``) vergleichen nur Betrag,
Datum, Konto, Text, Kategorie und Storno und lassen eine Änderung von ``event_id`` durch, auch in
abgeschlossenen Geschäftsjahren (wie ``protocol_id`` beim Löschen eines Protokolls).

Zukunft (Projekt-Konzept 2026-12-11): Buchungen zählen über den Termin zum Projekt
(``event.project_id``); deshalb hier kein eigenes Projektfeld.

Revision ID: 1150_finance_tx_event
Revises: 1120_shared_draft
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision = "1150_finance_tx_event"
down_revision = "1120_shared_draft"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable ohne Default: nur Katalogänderung, kein Umschreiben der Tabelle
    op.add_column(
        "finance_transaction",
        sa.Column("event_id", sa.BigInteger(), sa.ForeignKey("event.id", ondelete="SET NULL"), nullable=True),
    )
    # Abrechnung je Termin und Filter «Termin» in der Kasse; teilweise, weil die meisten Buchungen
    # keinen Termin haben. Auch für ON DELETE SET NULL beim Löschen eines Termins.
    op.create_index(
        "idx_finance_transaction_event",
        "finance_transaction",
        ["event_id", "transaction_date"],
        postgresql_where=sa.text("event_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_finance_transaction_event", table_name="finance_transaction")
    op.drop_column("finance_transaction", "event_id")
