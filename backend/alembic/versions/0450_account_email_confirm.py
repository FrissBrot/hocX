"""Login-Adressen erst nach Bestätigung (hocX 1.10, Entscheid 30.11.2026).

Ob eine Adresse auf hocX schon einen Login hat, darf ein Vereins-Admin nicht erfahren (Login-
Adressen sind plattformweit eindeutig). Neue Login-Adressen werden deshalb erst wirksam, wenn die
Person den Link an diese Adresse bestätigt; die Eindeutigkeit prüft erst die Bestätigung und nur
die bestätigende Person sieht einen Konflikt.

- ``account_token.purpose``: zusätzlich ``email_change`` (Login-Adresse ändern, die neue Adresse
  steht in ``new_email``) und ``login_confirm`` (Login mit von der Verwaltung gesetztem Passwort,
  wird erst mit der Bestätigung aktiv). Token wie bisher nur als SHA-256-Hash.
- ``account_token.sent_to``: Adresse, an die der Link beim Versand ging; ein Link gilt nur, solange
  das Konto (bzw. die ausstehende Änderung) noch diese Adresse hat (Security-Review N2).

Revision ID: 0450_account_email_confirm
Revises: 0444_charge_reminder
Create Date: 2026-11-30
"""

from alembic import op

revision = "0450_account_email_confirm"
down_revision = "0444_charge_reminder"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE account_token ADD COLUMN new_email text")
    op.execute("ALTER TABLE account_token ADD COLUMN sent_to text")
    op.execute("ALTER TABLE account_token DROP CONSTRAINT ck_account_token_purpose")
    op.execute(
        "ALTER TABLE account_token ADD CONSTRAINT ck_account_token_purpose "
        "CHECK (purpose IN ('password_reset', 'invite', 'email_change', 'login_confirm'))"
    )
    op.execute(
        "ALTER TABLE account_token ADD CONSTRAINT ck_account_token_new_email "
        "CHECK ((purpose = 'email_change') = (new_email IS NOT NULL AND new_email <> ''))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM account_token WHERE purpose IN ('email_change', 'login_confirm')")
    op.execute("ALTER TABLE account_token DROP CONSTRAINT ck_account_token_new_email")
    op.execute("ALTER TABLE account_token DROP CONSTRAINT ck_account_token_purpose")
    op.execute("ALTER TABLE account_token ADD CONSTRAINT ck_account_token_purpose CHECK (purpose IN ('password_reset', 'invite'))")
    op.execute("ALTER TABLE account_token DROP COLUMN sent_to")
    op.execute("ALTER TABLE account_token DROP COLUMN new_email")
