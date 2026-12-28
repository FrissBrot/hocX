"""KI-Assistent: Themen-Code je Frage und Ergebnis «Rückfrage» (1.20, Analyse Q4/U2, Entscheid A11 b)

``assistant_question.topic``: fester Code aus der Einordnung (Gruppe einer Datenfrage wie ``todos``, ``people`` bzw.
der Pfad wie ``help``), nie Text der Frage - damit Lücken sichtbar werden, ohne Fragen zu speichern. Prüfung als
Muster wie ``area``. Das Ergebnis ``clarify`` (Rückfrage «Meinst du …?», ohne Abbuchung) kommt in die erlaubten
Werte von ``outcome``. Nur neue nullbare Spalte und eine erweiterte Prüfung, keine Datenänderung.

Revision ID: 3030_assistant_topic
Revises: 2410_billing_function_grants
Create Date: 2026-12-28
"""

import sqlalchemy as sa
from alembic import op

revision = "3030_assistant_topic"
down_revision = "2410_billing_function_grants"
branch_labels = None
depends_on = None

OUTCOMES = ("'answered', 'no_source', 'refused', 'greeting', 'data_later', 'error', 'data_off', 'data_unfinished', "
            "'cancelled'")


def upgrade() -> None:
    op.add_column("assistant_question", sa.Column("topic", sa.Text(), nullable=True))
    op.create_check_constraint("ck_assistant_question_topic", "assistant_question", "topic IS NULL OR topic ~ '^[a-z][a-z_]{0,31}$'")
    op.drop_constraint("ck_assistant_question_outcome", "assistant_question", type_="check")
    op.create_check_constraint("ck_assistant_question_outcome", "assistant_question", f"outcome IN ({OUTCOMES}, 'clarify')")


def downgrade() -> None:
    op.execute("DELETE FROM assistant_question WHERE outcome = 'clarify'")
    op.drop_constraint("ck_assistant_question_outcome", "assistant_question", type_="check")
    op.create_check_constraint("ck_assistant_question_outcome", "assistant_question", f"outcome IN ({OUTCOMES})")
    op.drop_constraint("ck_assistant_question_topic", "assistant_question", type_="check")
    op.drop_column("assistant_question", "topic")
