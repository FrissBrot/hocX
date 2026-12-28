"""Catches the exact drift class that produced migration 0040 (see its docstring): a
production database that picked up a table/column outside Alembic (pre-Alembic era code, a
manual hotfix, a migration that only touched the DB and never the model, ...) so
`alembic upgrade head` alone stays green while the migrated schema quietly diverges from what
the ORM models declare - previously only caught by someone manually running compare_metadata
against a scratch database. This runs that same check as a regular test, against whatever
database the CI/dev alembic upgrade head already migrated.

Only add_table/remove_table/add_column/remove_column diffs are checked. compare_metadata's
other diff categories (indexes, constraints, column type/default/identity rendering) produce
a large amount of noise on this schema unrelated to real drift - unnamed UniqueConstraints get
re-derived names every call, Postgres reports IDENTITY columns differently from how SQLAlchemy
renders a matching server_default, VARCHAR/TEXT affinity differs cosmetically, etc. Properly
silencing all of that needs real Alembic comparator tuning (naming_convention, compare_type,
render_item) which is out of scope here; table/column existence is the category that actually
matches the 0040 incident and is cheap to check without that tuning.
"""
from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app.db.base import Base
from app.models import *  # noqa: F401,F403  (registers every model onto Base.metadata, same as alembic/env.py)

# Investigated and confirmed harmless (see audit finding F-Niedrig-3):
#  - audit_log: deliberately has no ORM model (AuditService writes it via raw SQL only, see
#    its docstring/module) - not missing from a migration, just never meant to be ORM-mapped.
_KNOWN_UNMAPPED_TABLES = {
    "audit_log",
    # Löschjournal (0144): Plattformtabelle, nur per SQL geschrieben/gelesen (services/erasure_journal.py)
    "erasure_journal",
    # Messphase M15 (0701, 1.12.1): nur per SQL (core/rls_unscoped_monitor.py)
    "rls_unscoped_query",
    # RLS-Schalter (0900, 1.14): eine Zeile, nur per SQL (admin_cli rls-mode, hocx_rls_tenant())
    "rls_enforcement",
    # Archiv der Migration 0118 (STUDIO-008), nur für den Downgrade
    "document_style_legacy",
    "document_recipe_legacy",
    "document_studio_legacy_ref",
    # Kennzahlen-Aggregation (0208): nur per SQL (services/metrics_rollup_service.py, admin_analytics)
    "platform_metric_daily",
    "tenant_metric_daily",
    "system_metric_sample",
    # Speichermessung (0530): nur per SQL (services/storage_usage_history_service.py)
    "tenant_storage_sample",
    "tenant_storage_month_source",
    "platform_storage_sample",
    "platform_storage_settings",
    # Foto-Standorte (0260): Ortsdaten-Ausgaben und Import-Zwischenablage nur über SQL
    # (services/geo_places.py, Rolle hocx_geo, hocx_geo_import_apply), ohne ORM-Modell
    "geo_dataset",
    "geo_place_import",
    # Hash-Kette der Sicherheitsprotokolle (0950, 1.14): nur per SQL (DEFINER-Funktionen, services/log_chain_service.py)
    "log_seal",
    "log_chain_state",
    "log_chain_tombstone",
    # Register-Betrieb 1.20 (3050): nur per SQL (services/log_offsite_service.py, recovery_time_service.py)
    "log_offsite_state",
    "backup_recovery_drill",
    # Abschluss-Check (1690, 1.18): nur per SQL (services/close_check/store.py)
    "protocol_check_decision",
    "close_check_rule_stat",
    "close_check_rule_state",
}
# Feste Listenspalten vor 0186: bleiben in der Datenbank (nullable, ohne Dual-Write), damit der
# Downgrade von 0186 sie aus den ersten zwei Spalten wieder füllen kann; das Modell kennt sie nicht
# mehr (Semgrep no-legacy-list-columns). Entfallen mit der Aufräum-Migration (R2).
_KNOWN_UNMAPPED_COLUMNS: set[tuple[str, str]] = {
    ("list_definition", "column_one_title"),
    ("list_definition", "column_one_value_type"),
    ("list_definition", "column_two_title"),
    ("list_definition", "column_two_value_type"),
    ("list_entry", "column_one_value_json"),
    ("list_entry", "column_two_value_json"),
    # Backup-Zustand je Ziel (0920): seit 1.14 in backup_target; die Spalten bleiben stehen, damit der
    # Worker des alten Release während des Deploys nicht scheitert (Entfernen frühestens 1.15).
    ("backup_settings", "repository_status"),
    ("backup_settings", "repository_checked_at"),
    ("backup_settings", "worker_config"),
    ("backup_settings", "probe_requested_at"),
    ("backup_settings", "probe_requested_by_email"),
    ("backup_settings", "probe_result"),
    # Siegel-Spalten der Hash-Kette (0950): setzt nur hocx_log_seal, das ORM schreibt sie nie
    ("auth_event", "seal_id"),
    ("auth_event", "seal_salts"),
    ("auth_event", "seal_parts"),
    ("security_incident_activity", "seal_id"),
    ("security_incident_activity", "seal_salts"),
    ("security_incident_activity", "seal_parts"),
}


def test_migrated_schema_matches_orm_models(db):
    migration_context = MigrationContext.configure(db.connection())
    diff = compare_metadata(migration_context, Base.metadata)

    structural = []
    for entry in diff:
        if not isinstance(entry, tuple) or not entry:
            continue
        op = entry[0]
        if op in ("add_table", "remove_table"):
            table_name = entry[1].name
            if table_name in _KNOWN_UNMAPPED_TABLES:
                continue
            structural.append(entry)
        elif op in ("add_column", "remove_column"):
            table_name, column = entry[2], entry[3]
            if (table_name, column.name) in _KNOWN_UNMAPPED_COLUMNS:
                continue
            structural.append(entry)

    assert structural == [], (
        "alembic upgrade head no longer produces the tables/columns the ORM models expect - "
        f"either a migration is missing or a model is out of sync: {structural}"
    )
