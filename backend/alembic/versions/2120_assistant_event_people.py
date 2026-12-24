"""KI-Assistent: Personen an Terminen (hocX 1.19, Entscheid A2 vom 24.12.2026)

Das Werkzeug ``event_get`` (Kanal assistant) zeigt Rückmeldung/Anwesenheit je Person als
ANON-Platzhalter - nur mit dem Recht «Anwesenheit führen» der vollen Rolle (Lesenachweis,
``assistant_context.ATTENDANCE_PROOFS``). Dafür liest die Werkzeug-Rolle ``hocx_assistant`` die Spalte
``event_attendance.participant_id`` (bisher nur die Zahlen-Spalten, 1610/1620). Nur Spaltenrecht, keine
Datenänderung; ``hocx_connector`` bekommt es bewusst nicht (der Connector gibt keine Personenlisten aus).
Abmeldegründe (``event_attendance_reason``) bleiben ohne Recht. Die Stufen-Policy
``event_attendance_assistant_level`` (1620) gilt unverändert.

Revision ID: 2120_assistant_event_people
Revises: 2110_assistant_import_switch
Create Date: 2026-12-24
"""

from alembic import op

revision = "2120_assistant_event_people"
down_revision = "2110_assistant_import_switch"
branch_labels = None
depends_on = None

ROLE = "hocx_assistant"


def _if_role(statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def upgrade() -> None:
    op.execute(_if_role(f"GRANT SELECT (participant_id) ON TABLE public.event_attendance TO {ROLE}"))  # sql-ok: feste Bezeichner


def downgrade() -> None:
    op.execute(_if_role(f"REVOKE SELECT (participant_id) ON TABLE public.event_attendance FROM {ROLE}"))  # sql-ok: feste Bezeichner
