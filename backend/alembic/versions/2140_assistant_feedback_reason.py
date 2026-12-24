"""KI-Assistent: fester Grund zu Daumen runter (hocX 1.19, QW6, Analyse Q2/Entscheid A11 b)

``assistant_question.feedback_reason``: optionaler Grund-Code zu Daumen runter (``wrong``, ``incomplete``,
``nothing_found``, ``slow``) - nie Freitext, die Frage selbst bleibt ungespeichert. Die Plattform-Konsole wertet
Daumen und Gründe je Pfad, Ergebnis und Stufe aus (nur Zahlen). Keine Datenänderung (neue Spalte NULL).

Revision ID: 2140_assistant_feedback_reason
Revises: 2130_assistant_search_synonyms
Create Date: 2026-12-24
"""

from alembic import op

revision = "2140_assistant_feedback_reason"
down_revision = "2130_assistant_search_synonyms"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE assistant_question ADD COLUMN feedback_reason text")
    op.execute(
        "ALTER TABLE assistant_question ADD CONSTRAINT ck_assistant_question_feedback_reason CHECK ("
        "feedback_reason IS NULL OR (feedback = -1 AND feedback_reason IN ('wrong', 'incomplete', 'nothing_found', 'slow')))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE assistant_question DROP CONSTRAINT IF EXISTS ck_assistant_question_feedback_reason")
    op.execute("ALTER TABLE assistant_question DROP COLUMN IF EXISTS feedback_reason")
