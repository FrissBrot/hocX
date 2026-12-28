"""Register-Betrieb 1.20: Offsite-Kopie der Siegel (TM-06) und Notfallübungen (H-01)

Revision ID: 3020_register_betrieb
Revises: 2410_billing_function_grants
Create Date: 2026-12-28

Zwei Plattform-Tabellen ohne Mandantendaten (``backend/rls_global_tables.json``):

- ``log_offsite_state`` (TM-06, ``app/services/log_offsite_service.py``): je Protokolltabelle der
  Stand der laufenden, signierten Kopie der Siegel ausserhalb des Servers (zuletzt kopiertes Siegel,
  Objektname, letzter Abgleich, letzter Fehlercode). Nur Zähler, Hashes und Zeitpunkte. Der Zustand
  ist kein Sicherheitsanker - der liegt im Offsite-Ziel selbst (signierte Objekte) -, er sagt dem Job
  nur, wo er weitermacht. Die Zeilen legt diese Migration an; ``hocx_app`` darf sie nur lesen und
  ändern (nicht anlegen oder löschen).
- ``backup_recovery_drill`` (H-01, ``app/services/recovery_time_service.py``): gemessene
  Notfallübungen (Szenario, Beginn, Ende, Dauer, Sicherungspunkt, Version, wer erfasst hat, Notiz).
  Erfasst über die CLI des backup-workers bzw. automatisch von ``deploy.sh --restore-from-backup``.
  ``hocx_app`` darf lesen und anfügen, nicht ändern oder löschen (Messwerte sind Verlauf).

Keine Datenänderung an bestehenden Tabellen (darum ohne Deploy-Test).
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op

revision = "3020_register_betrieb"
down_revision = "2410_billing_function_grants"
branch_labels = None
depends_on = None

_EXTERNAL_ROLES = ("hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker", "hocx_geo")


def _revoke_external(table: str) -> None:
    for role in _EXTERNAL_ROLES:
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"REVOKE ALL ON public.{table} FROM {role}; END IF; END $$"
        )  # sql-ok: feste Rollen- und Tabellennamen


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.log_offsite_state (
            table_name text PRIMARY KEY CHECK (table_name IN ('audit_log', 'auth_event', 'security_incident_activity')),
            exported_seq bigint NOT NULL DEFAULT 0 CHECK (exported_seq >= 0),
            exported_hash text CHECK (exported_hash IS NULL OR exported_hash ~ '^[0-9a-f]{64}$'),
            last_key text CHECK (last_key IS NULL OR length(last_key) <= 400),
            exported_at timestamptz,
            key_id text CHECK (key_id IS NULL OR key_id ~ '^[0-9a-f]{16}$'),
            compared_at timestamptz,
            compare_state text CHECK (compare_state IS NULL OR compare_state IN ('ok', 'mismatch', 'missing', 'bad_signature', 'skipped', 'branch')),
            error_code text CHECK (error_code IS NULL OR length(error_code) <= 60),
            error_at timestamptz,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "INSERT INTO public.log_offsite_state (table_name) VALUES ('audit_log'), ('auth_event'), ('security_incident_activity')"
    )
    op.execute(
        """
        CREATE TABLE public.backup_recovery_drill (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            scenario text NOT NULL CHECK (scenario IN ('new_server', 'database', 'full_restore', 'tenant_copy')),
            started_at timestamptz NOT NULL,
            finished_at timestamptz NOT NULL,
            duration_seconds integer NOT NULL CHECK (duration_seconds >= 0 AND duration_seconds <= 30 * 86400),
            succeeded boolean NOT NULL DEFAULT true,
            archive_name text CHECK (archive_name IS NULL OR length(archive_name) <= 200),
            app_version text CHECK (app_version IS NULL OR length(app_version) <= 80),
            recorded_by text CHECK (recorded_by IS NULL OR length(recorded_by) <= 200),
            source text NOT NULL DEFAULT 'cli' CHECK (source IN ('cli', 'deploy_restore')),
            note text CHECK (note IS NULL OR length(note) <= 500),
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_backup_recovery_drill_order CHECK (finished_at >= started_at)
        )
        """
    )
    op.execute("CREATE INDEX idx_backup_recovery_drill_finished ON public.backup_recovery_drill (finished_at DESC)")
    # Messwerte sind Verlauf: die Laufzeitrolle fügt an und liest, ändert und löscht nichts
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hocx_app') THEN "
        "REVOKE UPDATE, DELETE, TRUNCATE ON public.backup_recovery_drill FROM hocx_app; "
        "GRANT SELECT, INSERT ON public.backup_recovery_drill TO hocx_app; "
        "REVOKE INSERT, DELETE, TRUNCATE ON public.log_offsite_state FROM hocx_app; "
        "GRANT SELECT, UPDATE ON public.log_offsite_state TO hocx_app; END IF; END $$"
    )
    for table in ("log_offsite_state", "backup_recovery_drill"):
        _revoke_external(table)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.backup_recovery_drill")
    op.execute("DROP TABLE IF EXISTS public.log_offsite_state")
