"""Domains: Zertifikat und Prüfdetails (hocX 1.10, Plan Admin-Panel §6.5).

- ``tenant_domain.cert_expires_at``: Ablauf des Zertifikats, das die Domain ausliefert. Der
  Prüf-Job liest es per TLS-Handshake (nur wenn die Domain auf uns zeigt), nie aus Traefiks
  ``acme.json`` (enthält private Schlüssel).
- ``tenant_domain.last_check_detail``: Ergebnis der letzten Prüfung für den Drawer im Adminportal:
  erwartetes und gefundenes DNS-Ziel (IP-Adressen), Fehlercode. Öffentliche DNS-Daten, keine
  Personendaten.

Revision ID: 0443_domain_check_detail
Revises: 0442_job_trigger
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0443_domain_check_detail"
down_revision = "0442_job_trigger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenant_domain ADD COLUMN cert_expires_at timestamptz")
    op.execute("ALTER TABLE tenant_domain ADD COLUMN last_check_detail jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE tenant_domain DROP COLUMN IF EXISTS last_check_detail")
    op.execute("ALTER TABLE tenant_domain DROP COLUMN IF EXISTS cert_expires_at")
