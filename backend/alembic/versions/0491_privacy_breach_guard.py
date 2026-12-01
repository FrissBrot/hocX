"""Verzeichnis der Datenschutzverletzungen für ``hocx_app`` nicht löschbar (hocX 1.10).

SECURITY-RULES 2.4: Sicherheitsprotokolle und Vorfälle sind für die Laufzeitrolle append-only,
Aufbewahrung läuft nur über schmale DEFINER-Funktionen (vgl. 0370 für ``security_incident``).
``0431_privacy_breach`` liess ``hocx_app`` über die Default-Rechte Einträge löschen; wer die App
übernimmt, hätte das Verzeichnis leeren können (Security-Review der 1.10-Integration).

- ``REVOKE DELETE, TRUNCATE`` auf ``privacy_breach`` für ``hocx_app``. Betroffene Vereine
  (``privacy_breach_tenant``) bleiben korrigierbar (Plattform-Admin entfernt einen falsch erfassten
  Verein, mit Passkey und Audit).
- ``hocx_privacy_breach_purge(p_cutoff)``: löscht nur abgeschlossene Einträge, deren letzter
  relevanter Zeitpunkt vor dem Stichtag liegt; der Stichtag ist nie jünger als 5 Jahre (1826 Tage).

Revision ID: 0491_privacy_breach_guard
Revises: 0490_connector_step2_grants
Create Date: 2026-12-01
"""

from __future__ import annotations

from alembic import op

revision = "0491_privacy_breach_guard"
down_revision = "0490_connector_step2_grants"
branch_labels = None
depends_on = None

MIN_DAYS = 1826  # 5 Jahre (privacy_breach_service.RETENTION)
SIGNATURE = "hocx_privacy_breach_purge(timestamptz)"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION public.hocx_privacy_breach_purge(p_cutoff timestamptz)
        RETURNS bigint
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            deleted bigint;
            cutoff timestamptz := LEAST(COALESCE(p_cutoff, now()), now() - make_interval(days => {MIN_DAYS}));
        BEGIN
            DELETE FROM public.privacy_breach b
            WHERE b.closed_at IS NOT NULL
              AND GREATEST(
                    b.closed_at, b.authority_notified_at, b.subjects_notified_at,
                    (SELECT max(t.notified_at) FROM public.privacy_breach_tenant t WHERE t.breach_id = b.id)
                  ) < cutoff;
            GET DIAGNOSTICS deleted = ROW_COUNT;
            RETURN deleted;
        END
        $$
        """  # sql-ok: feste Frist aus dem Code
    )
    op.execute(f"REVOKE ALL ON FUNCTION public.{SIGNATURE} FROM PUBLIC")  # sql-ok: feste Signatur
    op.execute(f"GRANT EXECUTE ON FUNCTION public.{SIGNATURE} TO hocx_app")  # sql-ok: feste Signatur
    op.execute("REVOKE DELETE, TRUNCATE ON public.privacy_breach FROM hocx_app")


def downgrade() -> None:
    op.execute("GRANT DELETE, TRUNCATE ON public.privacy_breach TO hocx_app")
    op.execute(f"DROP FUNCTION IF EXISTS public.{SIGNATURE}")  # sql-ok: feste Signatur
