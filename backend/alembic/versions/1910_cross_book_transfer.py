"""Buchübergreifende Umbuchung / Innentransfer (Paket 5, hocX 1.18).

Geld von einem Buch ins andere ist **eine Umbuchung je Buch** (zwei verknüpfte Buchungen, Entscheid
16.12.: «buchübergreifende Umbuchung = zwei verknüpfte Buchungen»). Beide einfachen Buchungen
(``finance_transaction``) laufen über das System-Umbuchungskonto («transfer», ``clearing``) ihres
Buchs und tragen dieselbe neue Referenz ``transfer_group`` (UUID). So bleibt jede Buchung in ihrem
Buch sauber (Soll=Haben im gespiegelten Hauptbucheintrag, Jahressperre je Buch) und die
Konsolidierung erkennt die Gegenpositionen über ``transfer_group`` und eliminiert sie
(``accounting_reports``), damit ein Innentransfer sich in der konsolidierten Bilanz/ER nicht doppelt
niederschlägt.

Nur eine neue Spalte auf der bestehenden, bereits je Mandant (RLS ``tenant_isolation``) geschützten
Tabelle ``finance_transaction`` plus Index - keine neue Tabelle, keine neue DB-Funktion/Trigger (die
Gruppen-Invariante «Summe über die Gruppe = 0, genau zwei Bücher» ist zeilen-/tabellenübergreifend und
wird - wie die Journal-Geld-Konsistenz - vom Dienst atomar hergestellt und vom täglichen
Integritätsjob geprüft, nicht per Trigger). Tabellen-Leserechte (``hocx_app``/``hocx_connector``/
``hocx_assistant``) decken die neue Spalte ab; keine neue Freigabe nötig.

Revision ID: 1910_cross_book_transfer
Revises: 1900_finance_asset_depreciation
Create Date: 2026-12-19
"""

from alembic import op

revision = "1910_cross_book_transfer"
down_revision = "1900_finance_asset_depreciation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.finance_transaction ADD COLUMN transfer_group uuid")
    # Beide Beine eines Innentransfers teilen dieselbe transfer_group; der Index trägt die Paar-/
    # Gruppensuche (Storno beider Beine, Elimination in der Konsolidierung).
    op.execute(
        "CREATE INDEX idx_finance_transaction_transfer_group ON public.finance_transaction "
        "(transfer_group) WHERE transfer_group IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_finance_transaction_transfer_group")
    op.execute("ALTER TABLE public.finance_transaction DROP COLUMN IF EXISTS transfer_group")
