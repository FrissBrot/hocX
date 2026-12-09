"""hocX Nonprofit: Entwurf des Antrags je Organisation (1.14)

Der Antrag wird serverseitig als Entwurf zwischengespeichert (autosave), damit nichts verloren geht
und andere Administratoren der Organisation ihn weiterführen können. Eine Zeile je Mandant
(``tenant_id`` UNIQUE), dieselben Felder wie der Antrag, aber ohne Pflichtprüfung (alle Textfelder
leer erlaubt). Die zwei Bestätigungen werden bewusst nicht gespeichert. ``tenant_id`` NOT NULL und
RLS ``tenant_isolation`` wie nonprofit_application; der Claude-Connector bekommt keine Rechte.
Nur neue Tabelle, keine Datenänderung.

Revision ID: 0920_nonprofit_draft
Revises: 0910_dbsc_session_binding
Create Date: 2026-12-09
"""

from __future__ import annotations

from alembic import op

revision = "0920_nonprofit_draft"
down_revision = "0910_dbsc_session_binding"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.nonprofit_draft (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL UNIQUE REFERENCES tenant(id) ON DELETE CASCADE,
            legal_form text NOT NULL DEFAULT '',
            purpose text NOT NULL DEFAULT '',
            contribution text NOT NULL DEFAULT '',
            areas text[] NOT NULL DEFAULT '{}',
            website_url text NOT NULL DEFAULT '',
            evidence text NOT NULL DEFAULT '',
            contact_name text NOT NULL DEFAULT '',
            contact_role text NOT NULL DEFAULT '',
            updated_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_nonprofit_draft_lengths CHECK (
                char_length(legal_form) <= 40 AND char_length(purpose) <= 4000 AND char_length(contribution) <= 4000
                AND char_length(evidence) <= 2000 AND char_length(website_url) <= 500
                AND char_length(contact_name) <= 200 AND char_length(contact_role) <= 200
                AND cardinality(areas) <= 20
            )
        )
        """
    )
    op.execute(f"CREATE POLICY tenant_isolation ON public.nonprofit_draft FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.nonprofit_draft ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.nonprofit_draft")
