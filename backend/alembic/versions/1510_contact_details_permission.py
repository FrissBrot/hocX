"""Neues Recht «Kontaktdaten ansehen» (``participants.contact_details``, hocX 1.17, P1, Entscheid R3).

Adresse, Telefon und Geburtsdatum anderer Personen sehen (``person_contact``, Migration 1500).
Verlangt den zweiten Faktor (``requires_mfa`` und, nach der Regel seit 1.15, ``requires_passkey``): eine Rolle mit diesem Recht wird
MFA-pflichtig, die Routen verlangen zusätzlich den MFA-Nachweis der Sitzung. Bearbeiten fremder
Kontaktdaten braucht ``participants.manage`` **und** dieses Recht; ``participants.manage`` schliesst es
bewusst nicht ein (sonst sähe die Protokollführung nach dem Update alles).

Ab Werk nur ``admin`` (hat immer alle Rechte, keine Zeilen). Keine andere Standardrolle bekommt das
Recht, ``hocx_seed_tenant_roles`` bleibt unverändert. Das bestehende ``participants.contacts`` heisst in
der Anzeige neu «E-Mail-Adressen ansehen» (nur Übersetzungen, Schlüssel und Wirkung unverändert).

Revision ID: 1510_contact_details_permission
Revises: 1500_person_contact
Create Date: 2026-12-14
"""

from alembic import op

revision = "1510_contact_details_permission"
down_revision = "1500_person_contact"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("INSERT INTO permission (key) VALUES ('participants.contact_details') ON CONFLICT DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM tenant_role_permission WHERE permission_key = 'participants.contact_details'")
    op.execute("DELETE FROM permission WHERE key = 'participants.contact_details'")
