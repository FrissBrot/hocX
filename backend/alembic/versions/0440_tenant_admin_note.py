"""Interne Notizen der Plattform-Admins je Mandant (hocX 1.10, Plan Admin-Panel §6.2).

- ``tenant_admin_note``: kurzer Text (höchstens 2000 Zeichen) mit Autor (Plattform-Admin, beim
  Löschen des Admin-Kontos NULL) und Zeitpunkten. Nur im Plattform-Adminportal sichtbar; die
  Mandanten-App liest die Tabelle nicht. ``billing_note`` am Mandanten bleibt die Abo-Notiz.
- Datenschutz: Notizen können Personen nennen. Sie hängen am Mandanten (Löschung über CASCADE,
  Aufbewahrung wie der Mandant), gehören zum Mandanten-Export, nie in einen CSV-Export.
- ``tenant_id`` + RLS wie jede Tabelle mit Mandantendaten (SECURITY-RULES 2.1); der Plattform-Admin
  arbeitet ohne gesetzten Mandanten und sieht darum alle Zeilen.

Revision ID: 0440_tenant_admin_note
Revises: 0432_dpa_change_summary
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0440_tenant_admin_note"
down_revision = "0432_dpa_change_summary"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE tenant_admin_note (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7() UNIQUE,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            body text NOT NULL,
            created_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            updated_by_admin_id bigint REFERENCES platform_admin(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_tenant_admin_note_body CHECK (char_length(btrim(body)) BETWEEN 1 AND 2000)
        )
        """
    )
    op.execute("CREATE INDEX idx_tenant_admin_note_tenant ON tenant_admin_note (tenant_id, created_at DESC)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.tenant_admin_note FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.tenant_admin_note ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tenant_admin_note")
