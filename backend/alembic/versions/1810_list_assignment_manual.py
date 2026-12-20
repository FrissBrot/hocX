"""Verlauf/Funktionszuweisung pflegen (P10)

Revision ID: 1810_list_assignment_manual
Revises: 1800_contact_exit_retention
Create Date: 2026-12-18

Pflegbarer Verlauf im Zuweisungs-Journal ``list_assignment`` (Personen-Abschlusscheck, Paket P10,
Spez §1-§3). Bisher war das Journal rein abgeleitet (``sync``); jetzt lassen sich Daten korrigieren,
frühere Besetzungen nachtragen und Nachfolgen erfassen. Diese Migration ergänzt nur Spalten an der
bestehenden Tabelle (RLS-Policy ``tenant_isolation`` und die Rechte-REVOKEs aus 1520 gelten weiter):

* ``public_id`` (uuidv7, eindeutig): stabiler, mandantensicherer Verweis für ``PATCH``/``DELETE``
  (bisher wurde das Journal nur gelesen und brauchte keinen öffentlichen Schlüssel). Für Bestandszeilen
  vergibt der Default je Zeile einen eigenen Wert (Tabelle wird neu geschrieben).
* ``origin`` (``sync`` | ``manual``, Default ``sync``): von Hand nachgetragene Zeilen sind ``manual``
  und werden vom Nachtlauf (``run_job``/``sync_definition``) nie angefasst. Laufende Zeilen bleiben
  ``sync``.
* ``manual_valid_from`` (date): korrigierter Beginn einer laufenden ``sync``-Zeile; hat in «Seit»
  Vorrang vor ``valid_from``, das der Abgleich weiter aus der Spalte «Seit» pflegt.
* ``edited_by`` (FK app_user, SET NULL), ``edited_at`` (timestamptz), ``note`` (<= 200 Zeichen):
  wer wann mit welcher Notiz zuletzt von Hand eingegriffen hat (Audit ``list_assignment.edited``).

Keine Datenänderung an anderen Tabellen; der Deploy-Test prüft Upgrade/Downgrade auch mit
``manual``-Zeilen (Nachtlauf-Idempotenz).
"""

from alembic import op

revision = "1810_list_assignment_manual"
down_revision = "1800_contact_exit_retention"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE public.list_assignment
            ADD COLUMN public_id uuid NOT NULL DEFAULT uuidv7(),
            ADD COLUMN origin text NOT NULL DEFAULT 'sync',
            ADD COLUMN manual_valid_from date,
            ADD COLUMN edited_by bigint,
            ADD COLUMN edited_at timestamptz,
            ADD COLUMN note text
        """
    )
    op.execute(
        "ALTER TABLE public.list_assignment "
        "ADD CONSTRAINT ck_list_assignment_origin CHECK (origin IN ('sync', 'manual'))"
    )
    op.execute(
        "ALTER TABLE public.list_assignment "
        "ADD CONSTRAINT ck_list_assignment_note CHECK (char_length(coalesce(note, '')) <= 200)"
    )
    op.execute(
        "ALTER TABLE public.list_assignment "
        "ADD CONSTRAINT fk_list_assignment_edited_by FOREIGN KEY (edited_by) "
        "REFERENCES public.app_user (id) ON DELETE SET NULL"
    )
    op.execute("CREATE UNIQUE INDEX uq_list_assignment_public_id ON public.list_assignment (public_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_list_assignment_public_id")
    op.execute("ALTER TABLE public.list_assignment DROP CONSTRAINT IF EXISTS fk_list_assignment_edited_by")
    op.execute("ALTER TABLE public.list_assignment DROP CONSTRAINT IF EXISTS ck_list_assignment_note")
    op.execute("ALTER TABLE public.list_assignment DROP CONSTRAINT IF EXISTS ck_list_assignment_origin")
    op.execute(
        """
        ALTER TABLE public.list_assignment
            DROP COLUMN IF EXISTS note,
            DROP COLUMN IF EXISTS edited_at,
            DROP COLUMN IF EXISTS edited_by,
            DROP COLUMN IF EXISTS manual_valid_from,
            DROP COLUMN IF EXISTS origin,
            DROP COLUMN IF EXISTS public_id
        """
    )
