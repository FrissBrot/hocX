"""Backups an mehrere Orte (1.14, Register H-08): Tabelle backup_target, target_id an den Backup-Tabellen

Revision ID: 0920_backup_targets
Revises: 0910_dbsc_session_binding
Create Date: 2026-12-09

- ``backup_target``: ein Eintrag je Backup-Ziel (Borg über SSH). Ziel 1 ist das bisherige Repository
  (BACKUP_* in .env), weitere Ziele kommen aus BACKUP_TARGET<n>_* und werden vom backup-worker beim
  Start eingetragen. Die Tabelle hält nur Anzeige, Zeitplan-/Aufbewahrungs-Abweichungen, das Kennzeichen
  «unveränderlich» und den vom Worker gemeldeten Zustand - keine Adressen-Secrets, keine Schlüssel.
  Ziele lassen sich NICHT im Adminportal anlegen (eine übernommene Admin-Sitzung soll Backups nicht
  umleiten können).
- Repository-Zustand, Worker-Konfiguration und «Verbindung jetzt prüfen» ziehen von backup_settings
  nach backup_target (je Ziel). Die alten Spalten in backup_settings bleiben stehen, damit der noch
  laufende Worker des alten Release während des Deploys nicht scheitert; sie werden nicht mehr gelesen
  (Entfernen frühestens in 1.15).
- ``target_id`` (Default 1) an backup_set, backup_job, backup_restore_job, backup_pool_archive und
  backup_content; eindeutige Schlüssel gelten je Ziel (der Inhaltsindex ist je Repository ein anderer).
  Bestehende Zeilen gehören zu Ziel 1 - bisherige Sicherungspunkte bleiben dort.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0920_backup_targets"
down_revision = "0910_dbsc_session_binding"
branch_labels = None
depends_on = None

OPEN_JOB_STATES = "'queued', 'preparing', 'running', 'verifying'"
TARGET_TABLES = ("backup_set", "backup_job", "backup_restore_job", "backup_pool_archive", "backup_content")
MOVED_COLUMNS = ("repository_status", "repository_checked_at", "worker_config", "probe_requested_at", "probe_requested_by_email", "probe_result")


def upgrade() -> None:
    op.create_table(
        "backup_target",
        sa.Column("id", sa.SmallInteger(), primary_key=True, autoincrement=False),
        # Anzeigename aus BACKUP_TARGET<n>_NAME (leer: «Ziel <n>» in der Oberfläche)
        sa.Column("name", sa.Text(), nullable=True),
        # In der Worker-Konfiguration vorhanden (false: aus .env entfernt, Historie bleibt sichtbar)
        sa.Column("configured", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        # hocX entfernt dort nie selbst Sicherungspunkte (keine Retention/Bereinigung)
        sa.Column("immutable", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        # Abweichungen vom Zeitplan/der Aufbewahrung in backup_settings (NULL = wie dort)
        sa.Column("interval_hours", sa.Integer(), nullable=True),
        sa.Column("schedule_offset_minutes", sa.Integer(), nullable=True),
        sa.Column("keep_within_days", sa.Integer(), nullable=True),
        sa.Column("keep_daily", sa.Integer(), nullable=True),
        sa.Column("keep_weekly", sa.Integer(), nullable=True),
        sa.Column("keep_monthly", sa.Integer(), nullable=True),
        # SHA-256 über die nicht geheimen Kennzeichen des Ziels (Adresse, gepinnte Repository-ID und
        # Host-Key, unveränderlich): ändert er sich beim Start des Workers, geht ein Admin-Alarm hinaus.
        sa.Column("config_fingerprint", sa.Text(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("repository_status", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("repository_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("worker_config", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("probe_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("probe_requested_by_email", sa.Text(), nullable=True),
        sa.Column("probe_result", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.CheckConstraint("id BETWEEN 1 AND 9", name="ck_backup_target_id"),
        sa.CheckConstraint("interval_hours IS NULL OR interval_hours BETWEEN 1 AND 168", name="ck_backup_target_interval"),
        sa.CheckConstraint("schedule_offset_minutes IS NULL OR schedule_offset_minutes BETWEEN 0 AND 1439", name="ck_backup_target_offset"),
        sa.CheckConstraint(
            "(keep_within_days IS NULL OR keep_within_days BETWEEN 0 AND 3650) AND (keep_daily IS NULL OR keep_daily BETWEEN 0 AND 3650) "
            "AND (keep_weekly IS NULL OR keep_weekly BETWEEN 0 AND 520) AND (keep_monthly IS NULL OR keep_monthly BETWEEN 0 AND 240)",
            name="ck_backup_target_retention",
        ),
    )
    # Ziel 1 = bisheriges Repository, Zustand aus backup_settings übernehmen
    op.execute(f"""
        INSERT INTO backup_target (id, {", ".join(MOVED_COLUMNS)}, first_seen_at)
        SELECT 1, {", ".join(MOVED_COLUMNS)}, NOW() FROM backup_settings WHERE id = 1
    """)
    op.execute("INSERT INTO backup_target (id, first_seen_at) VALUES (1, NOW()) ON CONFLICT (id) DO NOTHING")

    for table in TARGET_TABLES:
        op.add_column(table, sa.Column("target_id", sa.SmallInteger(), nullable=False, server_default=sa.text("1")))
        op.create_foreign_key(f"fk_{table}_target", table, "backup_target", ["target_id"], ["id"])

    # Sicherungspunkte: Archivname eindeutig je Ziel (eine Repository-Kopie trägt dieselben Namen)
    op.drop_constraint("backup_set_archive_name_key", "backup_set", type_="unique")
    op.create_unique_constraint("uq_backup_set_target_archive", "backup_set", ["target_id", "archive_name"])
    op.create_index("idx_backup_set_target_snapshot", "backup_set", ["target_id", "snapshot_at"])

    # Höchstens ein offener Auftrag je Art UND Ziel
    op.execute("DROP INDEX uq_backup_job_open_kind")
    op.execute(f"CREATE UNIQUE INDEX uq_backup_job_open_kind ON backup_job (target_id, kind) WHERE state IN ({OPEN_JOB_STATES})")

    # Inhaltsindex je Repository: Pool-Archive und Inhalte je Ziel
    op.drop_constraint("backup_content_pool_archive_fkey", "backup_content", type_="foreignkey")
    op.drop_constraint("backup_content_pkey", "backup_content", type_="primary")
    op.drop_constraint("backup_pool_archive_pkey", "backup_pool_archive", type_="primary")
    op.create_primary_key("backup_pool_archive_pkey", "backup_pool_archive", ["target_id", "name"])
    op.create_primary_key("backup_content_pkey", "backup_content", ["target_id", "sha256"])
    op.create_foreign_key("backup_content_pool_archive_fkey", "backup_content", "backup_pool_archive",
                          ["target_id", "pool_archive"], ["target_id", "name"], ondelete="CASCADE")
    op.drop_index("idx_backup_content_pool", table_name="backup_content")
    op.create_index("idx_backup_content_pool", "backup_content", ["target_id", "pool_archive"])


def downgrade() -> None:
    # Zurück auf genau ein Repository: Zustand von Ziel 1 nach backup_settings, Zeilen anderer Ziele
    # entfallen (ihre Sicherungspunkte liegen weiter in den Repositories und lassen sich nach einem
    # erneuten Upgrade aus dem Repository rekonstruieren).
    op.execute(f"""
        UPDATE backup_settings s SET {", ".join(f"{c} = t.{c}" for c in MOVED_COLUMNS)}
        FROM backup_target t WHERE s.id = 1 AND t.id = 1
    """)
    op.execute("DELETE FROM backup_event WHERE job_id IN (SELECT id FROM backup_job WHERE target_id <> 1) "
               "OR restore_job_id IN (SELECT id FROM backup_restore_job WHERE target_id <> 1)")
    op.execute("UPDATE backup_set SET job_id = NULL WHERE target_id <> 1")
    for table in ("backup_content", "backup_pool_archive", "backup_restore_job", "backup_job", "backup_set"):
        op.execute(f"DELETE FROM {table} WHERE target_id <> 1")  # sql-ok: feste Tabellennamen

    op.drop_index("idx_backup_content_pool", table_name="backup_content")
    op.drop_constraint("backup_content_pool_archive_fkey", "backup_content", type_="foreignkey")
    op.drop_constraint("backup_content_pkey", "backup_content", type_="primary")
    op.drop_constraint("backup_pool_archive_pkey", "backup_pool_archive", type_="primary")
    op.create_primary_key("backup_pool_archive_pkey", "backup_pool_archive", ["name"])
    op.create_primary_key("backup_content_pkey", "backup_content", ["sha256"])
    op.create_foreign_key("backup_content_pool_archive_fkey", "backup_content", "backup_pool_archive",
                          ["pool_archive"], ["name"], ondelete="CASCADE")
    op.create_index("idx_backup_content_pool", "backup_content", ["pool_archive"])

    op.execute("DROP INDEX uq_backup_job_open_kind")
    op.execute(f"CREATE UNIQUE INDEX uq_backup_job_open_kind ON backup_job (kind) WHERE state IN ({OPEN_JOB_STATES})")

    op.drop_index("idx_backup_set_target_snapshot", table_name="backup_set")
    op.drop_constraint("uq_backup_set_target_archive", "backup_set", type_="unique")
    op.create_unique_constraint("backup_set_archive_name_key", "backup_set", ["archive_name"])

    for table in TARGET_TABLES:
        op.drop_constraint(f"fk_{table}_target", table, type_="foreignkey")
        op.drop_column(table, "target_id")
    op.drop_table("backup_target")
