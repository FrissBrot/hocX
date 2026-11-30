"""AVV-Version: kurze Änderungsübersicht «Was ist neu?» (1.10)

- ``dpa_version.change_summary`` (optional, bis 2000 Zeichen, Klartext): füllt der Plattform-Admin
  im Entwurf aus; Vereins-Admins sehen sie im Popup und in der Mail zur neuen Version sowie auf der
  Datenschutz-Seite. Bei der ersten Version leer. Einsprachig wie der Vertragstext selbst.
- Gehört zum veröffentlichten Stand: der Unveränderlichkeits-Trigger (0331) prüft die Spalte mit.

Revision ID: 0432_dpa_change_summary
Revises: 0431_privacy_breach
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0432_dpa_change_summary"
down_revision = "0431_privacy_breach"
branch_labels = None
depends_on = None

_TRIGGER = """
    CREATE OR REPLACE FUNCTION public.hocx_dpa_version_immutable() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = public
    AS $$
    BEGIN
        IF OLD.published_at IS NOT NULL THEN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Veröffentlichte AVV-Version ist unveränderlich' USING ERRCODE = 'check_violation';
            END IF;
            IF NEW.version IS DISTINCT FROM OLD.version OR NEW.valid_from IS DISTINCT FROM OLD.valid_from
               OR NEW.title IS DISTINCT FROM OLD.title OR NEW.body_markdown IS DISTINCT FROM OLD.body_markdown
               OR NEW.source_ref IS DISTINCT FROM OLD.source_ref OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
               OR NEW.published_at IS DISTINCT FROM OLD.published_at{extra} THEN
                RAISE EXCEPTION 'Veröffentlichte AVV-Version ist unveränderlich' USING ERRCODE = 'check_violation';
            END IF;
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END
    $$
"""


def upgrade() -> None:
    op.execute(
        "ALTER TABLE dpa_version ADD COLUMN change_summary text, "
        "ADD CONSTRAINT ck_dpa_version_change_summary CHECK (change_summary IS NULL OR length(change_summary) BETWEEN 1 AND 2000)"
    )
    op.execute(_TRIGGER.replace("{extra}", "\n               OR NEW.change_summary IS DISTINCT FROM OLD.change_summary"))


def downgrade() -> None:
    op.execute(_TRIGGER.replace("{extra}", ""))
    op.execute("ALTER TABLE dpa_version DROP CONSTRAINT IF EXISTS ck_dpa_version_change_summary, DROP COLUMN IF EXISTS change_summary")
