"""Abgabe-Bilder: Anzeigedatum aufs Termin-Datum (1.19 B++)

- ``stored_file.display_date``: weiches Anzeigedatum (reines Kalenderdatum), Vorrang nach dem von Hand
  korrigierten Aufnahmedatum und vor EXIF/Schätzung/Uploadtag (``services/capture_date.py``). Ändert die
  Bilddatei nie; hart geschrieben wird nur über die bestehende Aufnahmedatum-Korrektur.
- ``submission_upload_file.display_date_checked_at``: von ``submission_display_date_service`` schon
  geprüft. Bestehende Zeilen bleiben NULL - der Hintergrundlauf ``photo_album_sync`` behandelt den
  Bestand dadurch nach dem Update von selbst, in Portionen (keine Datenänderung in der Migration).
- ``submission_display_date_notice``: Hinweis im Upload-Verlauf je Einreichung (gesetzt auf welches
  Datum, wie viele Bilder, Stand offen/bestätigt/rückgängig/Aufnahmedatum geschrieben, wer, wann).
  ``tenant_id`` NOT NULL, RLS tenant_isolation, mandantengleiche Fremdschlüssel. Connector, Assistent,
  Abgabebox und Foto-Worker lesen ihn nicht (REVOKE ALL).

Revision ID: 2350_submission_display_date
Revises: 2340_lock_key_tenant_numbers
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op

revision = "2350_submission_display_date"
down_revision = "2340_lock_key_tenant_numbers"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"
_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker")


def upgrade() -> None:
    op.add_column("stored_file", sa.Column("display_date", sa.Date(), nullable=True))
    op.add_column("submission_upload_file", sa.Column("display_date_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "idx_submission_upload_file_display_date_open", "submission_upload_file", ["id"],
        postgresql_where=sa.text("display_date_checked_at IS NULL"),
    )
    op.execute(
        """
        CREATE TABLE public.submission_display_date_notice (
            id bigserial PRIMARY KEY,
            public_id uuid NOT NULL DEFAULT uuidv7(),
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            assignment_id bigint NOT NULL,
            upload_id bigint NOT NULL REFERENCES submission_upload(id) ON DELETE CASCADE,
            element_ref text NOT NULL,
            event_id bigint,
            target_date date NOT NULL,
            file_count integer NOT NULL DEFAULT 0,
            status text NOT NULL DEFAULT 'pending',
            failed_count integer NOT NULL DEFAULT 0,
            decided_at timestamptz,
            decided_by bigint REFERENCES app_user(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_submission_display_date_notice_public_id UNIQUE (public_id),
            CONSTRAINT uq_submission_display_date_notice_upload UNIQUE (upload_id),
            CONSTRAINT fk_submission_display_date_notice_assignment FOREIGN KEY (tenant_id, assignment_id)
                REFERENCES submission_assignment(tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_submission_display_date_notice_event FOREIGN KEY (tenant_id, event_id)
                REFERENCES event(tenant_id, id) ON DELETE SET NULL (event_id),
            CONSTRAINT ck_submission_display_date_notice_status
                CHECK (status IN ('pending', 'confirmed', 'undone', 'capture_written')),
            CONSTRAINT ck_submission_display_date_notice_counts CHECK (file_count >= 0 AND failed_count >= 0),
            CONSTRAINT ck_submission_display_date_notice_element_ref CHECK (char_length(element_ref) BETWEEN 1 AND 200)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_submission_display_date_notice_assignment "
        "ON public.submission_display_date_notice (tenant_id, assignment_id, element_ref)"
    )
    op.execute(
        f"CREATE POLICY tenant_isolation ON public.submission_display_date_notice FOR ALL USING {BASE} WITH CHECK {BASE}"
    )  # sql-ok: feste Policy, feste Tabelle
    op.execute("ALTER TABLE public.submission_display_date_notice ENABLE ROW LEVEL SECURITY")
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.submission_display_date_notice FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.submission_display_date_notice")
    op.drop_index("idx_submission_upload_file_display_date_open", table_name="submission_upload_file")
    op.drop_column("submission_upload_file", "display_date_checked_at")
    op.drop_column("stored_file", "display_date")
