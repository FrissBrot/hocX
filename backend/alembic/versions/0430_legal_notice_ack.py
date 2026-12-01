"""Rechtliches 1.10: Kenntnisnahme von Mitteilungen des Betreibers je Konto (einmaliges Popup)

Ändert der Betreiber die Liste der Unterauftragsbearbeiter und informiert die Vereine
(«Vereine informieren», notifications/platform.py), sehen die Vereins-Admins neben der Mail beim
nächsten Öffnen von hocX einmal ein Popup zur Kenntnis. ``legal_notice_ack`` hält fest, dass ein
Konto eine bestimmte Mitteilung gesehen hat, damit sie nicht erneut erscheint.

- ``notice_ref``: die Benachrichtigung (ID der ``notification``-Zeile des Kontos), auf die sich die
  Kenntnisnahme bezieht. Bewusst ohne Fremdschlüssel: Benachrichtigungen werden nach 90 Tagen
  gelöscht, die Kenntnisnahme bleibt bis zur Löschung des Kontos bzw. Vereins.
- Mandantendaten: ``tenant_id NOT NULL``, ``ON DELETE CASCADE`` und RLS wie alle Mandantentabellen.
- Der Auftragsbearbeitungsvertrag braucht keine Tabelle: sein Popup erscheint, bis der Verein die
  aktuelle Version angenommen hat (``tenant_dpa_acceptance``); «Später» gilt nur im Browser.

Revision ID: 0430_legal_notice_ack
Revises: 0425_integration_sync_run
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0430_legal_notice_ack"
down_revision = "0425_integration_sync_run"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE legal_notice_ack (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            user_id bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            kind text NOT NULL,
            notice_ref bigint NOT NULL,
            acknowledged_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_legal_notice_ack UNIQUE (tenant_id, user_id, kind, notice_ref),
            CONSTRAINT ck_legal_notice_ack_kind CHECK (kind IN ('subprocessors'))
        )
        """
    )
    op.execute("CREATE INDEX idx_legal_notice_ack_user ON legal_notice_ack (user_id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.legal_notice_ack FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.legal_notice_ack ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS legal_notice_ack")
