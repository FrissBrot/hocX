"""KI-Deutung von Importen (1.19 I5)

- ``assistant_platform.import_ai_availability`` (``none``/``pilot``/``all``, Standard ``none``): eigener
  Plattform-Schalter für die KI-Deutung von Importdateien, wie die Datenfragen nur mit schriftlicher
  Bestätigung des Anbieters (CHECK). Ob die Bestätigung Datei-Text abdeckt, prüft der Betreiber (E12).
- ``assistant_tenant.import_ai_enabled`` (Standard aus): Schalter der Organisation «Bei Bedarf mit KI deuten»,
  nur zusammen mit «Importe über den Assistenten» (CHECK).
- ``assistant_question``: Zählzeile einer KI-Deutung ohne Inhalt (Pfad ``import``, Stufe ``I``).

Revision ID: 2360_assistant_import_ai
Revises: 2350_submission_display_date
Create Date: 2026-12-27
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision = "2360_assistant_import_ai"
down_revision = "2350_submission_display_date"
branch_labels = None
depends_on = None

_PATHS = "'rule', 'help', 'navigation', 'access', 'data', 'greeting', 'off_topic', 'unclear'"


def upgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    op.execute(
        "ALTER TABLE public.assistant_platform "
        "ADD COLUMN import_ai_availability text NOT NULL DEFAULT 'none', "
        "ADD CONSTRAINT ck_assistant_platform_import_ai_availability CHECK (import_ai_availability IN ('none', 'pilot', 'all')), "
        "ADD CONSTRAINT ck_assistant_platform_import_ai_confirmed CHECK (import_ai_availability = 'none' "
        "OR (provider_confirmed_on IS NOT NULL AND provider_confirmed_ref IS NOT NULL))"
    )
    op.execute(
        "ALTER TABLE public.assistant_tenant "
        "ADD COLUMN import_ai_enabled boolean NOT NULL DEFAULT false, "
        "ADD CONSTRAINT ck_assistant_tenant_import_ai CHECK (NOT import_ai_enabled OR import_enabled)"
    )
    op.execute("ALTER TABLE public.assistant_question DROP CONSTRAINT ck_assistant_question_path")
    op.execute(
        f"ALTER TABLE public.assistant_question ADD CONSTRAINT ck_assistant_question_path CHECK (path IN ({_PATHS}, 'import'))"  # sql-ok: feste Werte
    )
    op.execute("ALTER TABLE public.assistant_question DROP CONSTRAINT ck_assistant_question_stage")
    op.execute(
        "ALTER TABLE public.assistant_question ADD CONSTRAINT ck_assistant_question_stage CHECK (stage IS NULL OR stage IN ('S', 'M', 'L', 'I'))"
    )
    op.execute("SET CONSTRAINTS ALL DEFERRED")


def downgrade() -> None:
    op.execute("SET CONSTRAINTS ALL IMMEDIATE")
    # Zählzeilen der KI-Deutung haben im alten Stand keinen Platz (nur Zahlen, kein Inhalt)
    op.execute("DELETE FROM public.assistant_question WHERE path = 'import' OR stage = 'I'")
    op.execute("ALTER TABLE public.assistant_question DROP CONSTRAINT ck_assistant_question_stage")
    op.execute(
        "ALTER TABLE public.assistant_question ADD CONSTRAINT ck_assistant_question_stage CHECK (stage IS NULL OR stage IN ('S', 'M', 'L'))"
    )
    op.execute("ALTER TABLE public.assistant_question DROP CONSTRAINT ck_assistant_question_path")
    op.execute(f"ALTER TABLE public.assistant_question ADD CONSTRAINT ck_assistant_question_path CHECK (path IN ({_PATHS}))")  # sql-ok: feste Werte
    op.execute("ALTER TABLE public.assistant_tenant DROP CONSTRAINT IF EXISTS ck_assistant_tenant_import_ai, DROP COLUMN IF EXISTS import_ai_enabled")
    op.execute(
        "ALTER TABLE public.assistant_platform DROP CONSTRAINT IF EXISTS ck_assistant_platform_import_ai_confirmed, "
        "DROP CONSTRAINT IF EXISTS ck_assistant_platform_import_ai_availability, DROP COLUMN IF EXISTS import_ai_availability"
    )
    op.execute("SET CONSTRAINTS ALL DEFERRED")
