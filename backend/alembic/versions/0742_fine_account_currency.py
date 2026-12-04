"""Bussen nur auf Konten in der Organisationswährung (hocX 1.13, Nutzer-Entscheid).

Ein Fremdwährungskonto (``finance_account.currency_label`` ≠ ``tenant.finance_currency``, seit 0741
möglich) darf kein Bussen-Standardkonto sein. Die App prüft das (``fine_account_guard``); diese
Migration setzt bestehende Verweise zurück: Mandanten-Tarif (``fine_tariff.account_id``),
Vorlagen-Tarif (``template.fine_account_id``) und Pendenzen-Regeln (``todo_fine_rule.account_id``).
Bis 0741 konnte es keine Fremdwährungskonten geben, die Updates treffen normalerweise nichts.
Ein Zähler je Mandant landet im Audit-Log (``finance.fine_account_reset``), falls etwas zurückgesetzt
wurde.

Revision ID: 0742_fine_account_currency
Revises: 0741_finance_followup
Create Date: 2026-12-04
"""

from __future__ import annotations

from alembic import op

revision = "0742_fine_account_currency"
down_revision = "0741_finance_followup"
branch_labels = None
depends_on = None

FOREIGN = (
    "SELECT fa.id FROM finance_account fa JOIN tenant t ON t.id = fa.tenant_id "
    "WHERE fa.currency_label IS DISTINCT FROM t.finance_currency"
)


def upgrade() -> None:
    op.execute(
        f"""
        WITH reset AS (
            UPDATE fine_tariff SET account_id = NULL WHERE account_id IN ({FOREIGN}) RETURNING tenant_id
        ), reset_template AS (
            UPDATE template SET fine_account_id = NULL WHERE fine_account_id IN ({FOREIGN}) RETURNING tenant_id
        ), reset_rule AS (
            UPDATE todo_fine_rule SET account_id = NULL WHERE account_id IN ({FOREIGN}) RETURNING tenant_id
        ), counts AS (
            SELECT tenant_id, count(*) AS n FROM (
                SELECT tenant_id FROM reset UNION ALL SELECT tenant_id FROM reset_template UNION ALL SELECT tenant_id FROM reset_rule
            ) x GROUP BY tenant_id
        )
        INSERT INTO audit_log (tenant_id, action, entity_type, details_json)
        SELECT tenant_id, 'finance.fine_account_reset', 'tenant',
               jsonb_build_object('migration', '0742_fine_account_currency', 'reset', n)
          FROM counts
        """  # sql-ok: feste Teilabfrage aus dieser Migration, keine Werte
    )


def downgrade() -> None:
    # Zurückgesetzte Verweise sind nicht gespeichert; nichts zu tun.
    pass
