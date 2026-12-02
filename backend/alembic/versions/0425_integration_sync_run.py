"""Verlauf der Abgleiche externer Quellen (eCamp, OpenHolidays) - hocX 1.10.0.

Tabelle ``integration_sync_run``: ein Eintrag je Abgleich einer Verbindung mit Zeitpunkt, Auslöser
(automatisch/manuell/Einrichtung/Datei), Ergebnis (ok/Fehler), Zählern (neu/geändert/entfernt/
unverändert/behalten, Quellen) und einem kuratierten Fehlercode. Keine Zugangsdaten, keine URLs,
keine Fehlertexte. Aufbewahrung: je Verbindung nur die letzten 50 Läufe (beim Schreiben getrimmt,
``app/services/connections/history.py``); fällt die Verbindung weg, löscht die Kaskade den Verlauf.

tenant_id NOT NULL, zusammengesetzter FK auf integration_connection (tenant_id, id) und RLS-Policy
im selben Change (SECURITY-RULES §2.1, Muster 0300).

Hinweis Zusammenführung: down_revision vorläufig 0360_openholidays, beim Integrieren umhängen.

Revision ID: 0425_integration_sync_run
Revises: 0410_abgabebox_videos
Create Date: 2026-11-30
"""

from __future__ import annotations

from alembic import op

revision = "0425_integration_sync_run"
down_revision = "0410_abgabebox_videos"
branch_labels = None
depends_on = None

SCOPE = "(SELECT public.hocx_rls_tenant())"
BASE = f"({SCOPE} IS NULL OR tenant_id = {SCOPE})"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE integration_sync_run (
            id bigserial PRIMARY KEY,
            tenant_id bigint NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
            connection_id uuid NOT NULL,
            trigger text NOT NULL,
            outcome text NOT NULL,
            error_code text,
            sources integer,
            created integer,
            updated integer,
            deleted integer,
            unchanged integer,
            kept integer,
            started_at timestamptz,
            finished_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_integration_sync_run_connection FOREIGN KEY (tenant_id, connection_id)
                REFERENCES integration_connection (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_integration_sync_run_trigger CHECK (trigger IN ('auto', 'manual', 'setup', 'upload')),
            CONSTRAINT ck_integration_sync_run_outcome CHECK (outcome IN ('ok', 'failed')),
            CONSTRAINT ck_integration_sync_run_error_code CHECK (error_code IS NULL OR length(error_code) <= 64)
        )
        """
    )
    op.execute("CREATE INDEX idx_integration_sync_run_connection ON integration_sync_run (connection_id, finished_at DESC, id DESC)")
    op.execute("CREATE INDEX idx_integration_sync_run_tenant ON integration_sync_run (tenant_id)")
    op.execute(f"CREATE POLICY tenant_isolation ON public.integration_sync_run FOR ALL USING {BASE} WITH CHECK {BASE}")  # sql-ok: feste Policy
    op.execute("ALTER TABLE public.integration_sync_run ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS integration_sync_run")
