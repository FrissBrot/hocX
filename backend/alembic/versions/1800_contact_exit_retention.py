"""Löschfrist Kontaktdaten bei Austritt (P7)

Revision ID: 1800_contact_exit_retention
Revises: 1790_finance_retention
Create Date: 2026-12-17

Löschfrist für Kontaktdaten ausgetretener Personen (Personen-Abschlusscheck, Paket P7). Hat eine
Person die Organisation vor mehr als ``contact_exit_months`` Monaten verlassen, schlägt der Job
``retention_proposals`` vor, ihre Kontaktdaten (Adresse, Telefon, Geburtsdatum) samt Verlauf zu
löschen; mit ``auto_apply`` geschieht das direkt. Übername, Name, E-Mail und Journal bleiben. Diese
Migration:

* ``tenant_retention_policy.contact_exit_months`` (SMALLINT NULL, CHECK 1..600): NULL = aus (ab
  Werk). Wie die übrigen Löschregeln abschaltbar (anders als die Finanz-Pflichtfrist).
* Neue ``retention_proposal``-Art ``contact_exit`` (``subject_id`` = Personen-ID). Additiv zum
  bestehenden Satz inkl. ``finance_year`` (1790) - der CHECK wird vollständig neu gesetzt, ohne eine
  bestehende Art zu verlieren.
"""

from alembic import op

revision = "1800_contact_exit_retention"
down_revision = "1790_finance_retention"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Löschfrist Kontaktdaten Ausgetretener: NULL = aus (ab Werk), sonst 1..600 Monate.
    op.execute(
        "ALTER TABLE public.tenant_retention_policy "
        "ADD COLUMN contact_exit_months smallint "
        "CONSTRAINT ck_tenant_retention_contact_exit "
        "CHECK (contact_exit_months IS NULL OR contact_exit_months BETWEEN 1 AND 600)"
    )
    # Neue Vorschlagsart contact_exit - additiv zum bestehenden Satz inkl. finance_year (1790).
    op.execute("ALTER TABLE public.retention_proposal DROP CONSTRAINT ck_retention_proposal_kind")
    op.execute(
        "ALTER TABLE public.retention_proposal ADD CONSTRAINT ck_retention_proposal_kind "
        "CHECK (kind IN ('submission_upload', 'gallery_image', 'finance_year', 'contact_exit'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM public.retention_proposal WHERE kind = 'contact_exit'")
    op.execute("ALTER TABLE public.retention_proposal DROP CONSTRAINT ck_retention_proposal_kind")
    op.execute(
        "ALTER TABLE public.retention_proposal ADD CONSTRAINT ck_retention_proposal_kind "
        "CHECK (kind IN ('submission_upload', 'gallery_image', 'finance_year'))"
    )
    op.execute(
        "ALTER TABLE public.tenant_retention_policy "
        "DROP CONSTRAINT IF EXISTS ck_tenant_retention_contact_exit"
    )
    op.execute("ALTER TABLE public.tenant_retention_policy DROP COLUMN contact_exit_months")
