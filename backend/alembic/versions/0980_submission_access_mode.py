"""Abgabe «nur intern» oder «intern und über einen Link» (hocX 1.14, Plan Abgaben neu B5).

- ``submission_assignment.access_mode``: ``link`` (bisher, Standard für alle bestehenden Abgaben)
  oder ``internal``. Eine interne Abgabe hat keine Abgabe-Links: die Abgabebox findet sie nicht
  (ihr Link-Kontext läuft über ``submission_assignment_link``), eingereicht wird nur angemeldet aus
  der Pendenz (``POST /protocol-todos/{id}/submission-upload``).
- Datenbank-Regel als zweite Sperre neben dem Service: der Trigger
  ``trg_submission_assignment_link_internal`` weist eine Link-Zuordnung zu einer internen Abgabe
  ab, ``trg_submission_assignment_internal_links`` eine Umstellung auf «intern», solange noch
  Links zugeordnet sind (der Service entfernt sie im selben Schritt, P7). Kein persönlicher Link
  für interne Abgaben (``owner_access = 'off'``, Check-Constraint).

Revision ID: 0980_submission_access_mode
Revises: 0970_user_ui_preference
Create Date: 2026-12-10
"""

from alembic import op

revision = "0980_submission_access_mode"
down_revision = "0970_user_ui_preference"
branch_labels = None
depends_on = None


_LINK_GUARD = """
CREATE OR REPLACE FUNCTION public.submission_assignment_link_internal_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, public
AS $$
BEGIN
    -- Zeile der Abgabe sperren: eine gleichzeitige Umstellung auf «intern» (UPDATE) wartet bzw.
    -- diese Zuordnung sieht danach den neuen Stand (kein Write-Skew unter READ COMMITTED)
    PERFORM 1 FROM submission_assignment a WHERE a.id = NEW.assignment_id FOR SHARE;
    IF EXISTS (SELECT 1 FROM submission_assignment a WHERE a.id = NEW.assignment_id AND a.access_mode = 'internal') THEN
        RAISE EXCEPTION 'Interne Abgabe ohne Abgabe-Link' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
"""

_MODE_GUARD = """
CREATE OR REPLACE FUNCTION public.submission_assignment_internal_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, public
AS $$
BEGIN
    IF NEW.access_mode = 'internal' AND EXISTS (SELECT 1 FROM submission_assignment_link l WHERE l.assignment_id = NEW.id) THEN
        RAISE EXCEPTION 'Interne Abgabe ohne Abgabe-Link' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
"""


def upgrade() -> None:
    op.execute("ALTER TABLE public.submission_assignment ADD COLUMN access_mode TEXT NOT NULL DEFAULT 'link'")
    op.execute(
        "ALTER TABLE public.submission_assignment ADD CONSTRAINT ck_submission_assignment_access_mode "
        "CHECK (access_mode IN ('internal', 'link'))"
    )
    op.execute(
        "ALTER TABLE public.submission_assignment ADD CONSTRAINT ck_submission_assignment_internal_owner_access "
        "CHECK (access_mode = 'link' OR owner_access = 'off')"
    )
    op.execute(_LINK_GUARD)
    op.execute(_MODE_GUARD)
    op.execute(
        "CREATE TRIGGER trg_submission_assignment_link_internal BEFORE INSERT OR UPDATE ON public.submission_assignment_link "
        "FOR EACH ROW EXECUTE FUNCTION public.submission_assignment_link_internal_guard()"
    )
    op.execute(
        "CREATE TRIGGER trg_submission_assignment_internal_links BEFORE INSERT OR UPDATE OF access_mode ON public.submission_assignment "
        "FOR EACH ROW EXECUTE FUNCTION public.submission_assignment_internal_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_submission_assignment_internal_links ON public.submission_assignment")
    op.execute("DROP TRIGGER IF EXISTS trg_submission_assignment_link_internal ON public.submission_assignment_link")
    op.execute("DROP FUNCTION IF EXISTS public.submission_assignment_internal_guard()")
    op.execute("DROP FUNCTION IF EXISTS public.submission_assignment_link_internal_guard()")
    op.execute("ALTER TABLE public.submission_assignment DROP CONSTRAINT IF EXISTS ck_submission_assignment_internal_owner_access")
    op.execute("ALTER TABLE public.submission_assignment DROP CONSTRAINT IF EXISTS ck_submission_assignment_access_mode")
    # Interne Abgaben werden wieder Link-Abgaben ohne Link (vor 1.14: über keinen Link erreichbar)
    op.execute("ALTER TABLE public.submission_assignment DROP COLUMN IF EXISTS access_mode")
