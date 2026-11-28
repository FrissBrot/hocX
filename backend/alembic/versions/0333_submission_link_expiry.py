"""Ablaufdatum für Abgabe-Links (Privacy-Audit 2026-11-28, ABG-002 / PBD-003)

- ``submission_link.expires_at`` (NULL = unbefristet). Bestehende Links bleiben unbefristet: es
  gibt bewusst keinen Backfill; die Standardfrist gilt nur für neu angelegte Links
  (app/public_links/defaults.py).
- Durchgesetzt wird der Ablauf in der Datenbank, nicht im öffentlichen Dienst:
  ``hocx_rls_abgabebox_tenant()`` liefert für einen abgelaufenen Link keinen Mandanten mehr, und
  die Policy auf ``submission_link`` zeigt der Rolle ``hocx_abgabebox`` die Link-Zeile nur noch,
  solange der Link gilt. Damit sieht die Abgabebox bei einem abgelaufenen Token exakt dasselbe wie
  bei einem unbekannten (keine Zeile, kein Mandant, 404) - kein Orakel, und auch ein übernommener
  Dienst erreicht über ein abgelaufenes Token nichts. Die Rolle braucht dafür kein Leserecht auf
  ``expires_at``: die Policy prüft über die SECURITY-DEFINER-Funktion.

Revision ID: 0333_submission_link_expiry
Revises: 0330_reader_role_defaults
Create Date: 2026-11-28
"""

from __future__ import annotations

from alembic import op

revision = "0333_submission_link_expiry"
down_revision = "0330_reader_role_defaults"
branch_labels = None
depends_on = None

ROLE = "hocx_abgabebox"
POLICY = "tenant_isolation_abgabebox"
TOKEN = "NULLIF(current_setting('app.abgabebox_link', true), '')"


def upgrade() -> None:
    op.execute("ALTER TABLE submission_link ADD COLUMN expires_at TIMESTAMPTZ")
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION public.hocx_rls_abgabebox_tenant() RETURNS bigint
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
        AS $$
            SELECT tenant_id FROM submission_link
             WHERE token = {TOKEN}
               AND (expires_at IS NULL OR expires_at > now())
        $$
        """
    )
    # Der eigene Link, nicht die anderen Links desselben Mandanten - und nur, solange er gilt
    # (die Funktion liefert für einen abgelaufenen Link NULL, der Vergleich ist dann nie wahr).
    op.execute(f"DROP POLICY IF EXISTS {POLICY} ON public.submission_link")
    op.execute(
        f"CREATE POLICY {POLICY} ON public.submission_link FOR SELECT TO {ROLE} "
        f"USING (token = {TOKEN} AND tenant_id = (SELECT public.hocx_rls_abgabebox_tenant()))"
    )


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {POLICY} ON public.submission_link")
    op.execute(f"CREATE POLICY {POLICY} ON public.submission_link FOR SELECT TO {ROLE} USING (token = {TOKEN})")
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION public.hocx_rls_abgabebox_tenant() RETURNS bigint
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
        AS $$
            SELECT tenant_id FROM submission_link
             WHERE token = {TOKEN}
        $$
        """
    )
    op.execute("ALTER TABLE submission_link DROP COLUMN expires_at")
