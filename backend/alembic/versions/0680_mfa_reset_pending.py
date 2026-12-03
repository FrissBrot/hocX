"""MFA-Reset-Markierung (Nachtlauf 2026-12-03, Folgeauftrag 1.12).

``app_user.mfa_reset_pending_since``: ein Admin hat den Faktor zurückgesetzt. Bis das Konto
wieder einen Faktor einrichtet, gibt es keine 3-Tage-Frist - auch dann nicht, wenn die MFA-Pflicht
zwischendurch entfiel und wiederkommt (``forget_ended_grace`` löscht nur ``mfa_grace_until``).

Bestand: Bisher markierte ein Reset die Frist mit ``mfa_grace_until = session_revoke_at``. Konten
mit genau diesem Stand und ohne Faktor bekommen die Markierung nachgetragen.

Revision ID: 0680_mfa_reset_pending
Revises: 0600_user_dashboard_pref
Create Date: 2026-12-03
"""

from __future__ import annotations

from alembic import op

revision = "0680_mfa_reset_pending"
down_revision = "0600_user_dashboard_pref"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.app_user ADD COLUMN mfa_reset_pending_since timestamptz")
    op.execute(
        """
        UPDATE public.app_user u
           SET mfa_reset_pending_since = u.mfa_grace_until
         WHERE u.mfa_grace_until IS NOT NULL
           AND u.session_revoke_at IS NOT NULL
           AND u.mfa_grace_until = u.session_revoke_at
           AND NOT EXISTS (SELECT 1 FROM public.user_mfa_factor f WHERE f.user_id = u.id)
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE public.app_user DROP COLUMN IF EXISTS mfa_reset_pending_since")
