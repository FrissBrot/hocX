"""Datenhoheit hitobito (hocX 1.12): «Verknüpfung aufheben» und Abgleich der Altbestände.

- ``integration_person_link.unlinked_user_id``: bisheriges Mitglied eines Links, dessen Verknüpfung
  von Hand aufgehoben wurde (Zustand ``ignored``), für «wieder verknüpfen». Verweis im selben
  Mandanten (zusammengesetzter FK wie ``app_user_id``); wird das Mitglied gelöscht, fällt er weg.
- Übersteuerungen («hocX behalten») und Feldkonflikte entfallen mit der Datenhoheit. Aufgelöst
  werden sie beim nächsten Abgleich (Zähler ``ownership_resolved`` im Audit
  ``integration.people_sync``, keine Namen); dafür werden aktive hitobito-Verbindungen sofort fällig.

Revision ID: 0640_hitobito_ownership
Revises: 0600_user_dashboard_pref
Create Date: 2026-12-03
"""

from __future__ import annotations

from alembic import op

revision = "0640_hitobito_ownership"
down_revision = "0600_user_dashboard_pref"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE integration_person_link ADD COLUMN unlinked_user_id bigint")
    op.execute(
        "ALTER TABLE integration_person_link ADD CONSTRAINT fk_integration_person_link_unlinked_user "
        "FOREIGN KEY (tenant_id, unlinked_user_id) REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (unlinked_user_id)"
    )
    op.execute(
        "ALTER TABLE integration_person_link ADD CONSTRAINT ck_integration_person_link_unlinked "
        "CHECK (unlinked_user_id IS NULL OR state = 'ignored')"
    )
    op.execute(
        "CREATE INDEX idx_integration_person_link_unlinked ON integration_person_link (tenant_id, unlinked_user_id) "
        "WHERE unlinked_user_id IS NOT NULL"
    )
    # Altbestand: beim nächsten Lauf des Jobs abgleichen (hitobito-Wert gilt, Konflikte entfallen)
    op.execute(
        "UPDATE integration_connection SET next_sync_at = now() "
        "WHERE provider = 'hitobito' AND status = 'active' AND secret_encrypted IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_integration_person_link_unlinked")
    op.execute("ALTER TABLE integration_person_link DROP CONSTRAINT IF EXISTS ck_integration_person_link_unlinked")
    op.execute("ALTER TABLE integration_person_link DROP CONSTRAINT IF EXISTS fk_integration_person_link_unlinked_user")
    op.execute("ALTER TABLE integration_person_link DROP COLUMN IF EXISTS unlinked_user_id")
