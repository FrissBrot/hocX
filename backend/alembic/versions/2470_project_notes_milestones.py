"""Projektakte: Notizen und Meilensteine (1.19)

Revision ID: 2470_project_notes_milestones
Revises: 2460_activity_income_account
Create Date: 2026-12-28

Briefs 65/66 (Projektakte «Übersicht» mit Meilenstein-Zeitstrahl, Reiter «Pendenzen» mit Gruppe «Meilensteine»,
Reiter «Verlauf» mit Notizen), Nutzer-Entscheid 28.12.2026 «Reste noch in 1.19». Kein Geld.

* ``protocol_todo.is_milestone`` (``boolean NOT NULL DEFAULT false``): Markierung «Meilenstein» an der Pendenz
  (Bau-Prüfung Migration A, «protocol_todo (+ Meilenstein-Markierung)»). Bestehende Pendenzen bleiben ohne
  Markierung; PostgreSQL legt die Spalte mit konstantem Standard ohne Umschreiben der Tabelle an.
* ``project_note``: Notizen der Projektakte (Datum, Text, Verfasser). ``tenant_id`` NOT NULL, RLS
  ``tenant_isolation``; Projekt mandantengleich (``FOREIGN KEY (tenant_id, project_id) REFERENCES project
  (tenant_id, id) ON DELETE CASCADE`` - ein Projekt lässt sich ohnehin nur ohne Verknüpfungen löschen, die Notizen
  gehören zur Akte), Verfasser mandantengleich mit ``SET NULL (author_user_id)``. Text 1–4000 Zeichen (CHECK).
  Connector, Assistent, Abgabebox und Foto-Dienst bekommen keine Rechte (REVOKE): Notizen sind freier Text wie
  Kundennotizen und gehen nicht an den Assistenten (Bau-Prüfung 2.6).
"""

from __future__ import annotations

from alembic import op

revision = "2470_project_notes_milestones"
down_revision = "2460_activity_income_account"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")


def upgrade() -> None:
    # Deploy fährt mehrere Migrationen in EINER Transaktion (ALTER TABLE auf Tabellen mit zurückgestellten Triggern)
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("ALTER TABLE public.protocol_todo ADD COLUMN is_milestone boolean NOT NULL DEFAULT false")
    op.execute(
        """
        CREATE TABLE public.project_note (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7() UNIQUE,
            tenant_id bigint NOT NULL REFERENCES public.tenant (id) ON DELETE CASCADE,
            project_id bigint NOT NULL,
            body text NOT NULL,
            author_user_id bigint,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_project_note_project FOREIGN KEY (tenant_id, project_id)
                REFERENCES public.project (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_project_note_author FOREIGN KEY (tenant_id, author_user_id)
                REFERENCES public.app_user (tenant_id, id) ON DELETE SET NULL (author_user_id),
            CONSTRAINT ck_project_note_body CHECK (char_length(body) BETWEEN 1 AND 4000)
        )
        """
    )
    op.execute("CREATE INDEX idx_project_note_project ON public.project_note (project_id, created_at)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.project_note FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.project_note ENABLE ROW LEVEL SECURITY")
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.project_note FROM {role}; "
            f"REVOKE ALL ON SEQUENCE public.project_note_id_seq FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute("DROP TABLE IF EXISTS public.project_note")
    op.execute("ALTER TABLE public.protocol_todo DROP COLUMN IF EXISTS is_milestone")
    op.execute("SET CONSTRAINTS ALL DEFERRED")
