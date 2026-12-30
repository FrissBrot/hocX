"""Standardrolle «Leser» neuer Vereine (PBD-001, Migration 0330) - ohne Datenbank.

Katalog, generierte Konstanten und die Seed-Funktion der Migration müssen dieselbe Rollenzuordnung
tragen; die Wirkung in der Datenbank prüft test_reader_role_defaults_db.py."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from app.core.permissions import P, SYSTEM_ROLE_PERMISSIONS, expand
from tests.factories import LEGACY_READER_PERMISSIONS, make_current_user, system_role_permissions

BACKEND_ROOT = Path(__file__).resolve().parents[1]
CATALOG_CANDIDATES = (BACKEND_ROOT.parent / "permissions/catalog.json", Path("/repo/permissions/catalog.json"))
NO_LONGER_FOR_READERS = {"finances.read", "submissions.read"}
# Später allen Standardrollen gegeben (1170_assistant_a1, Entscheid 10.12.: «Assistent nutzen» für alle)
LATER_FOR_ALL = {"assistant.use", "assistant.data"}  # assistant.data: 1620_assistant_a2


# Geschäftspartner-Rechte kamen mit 1970_business_partner dazu (Vergleich in test_migration_1970_business_partner.py)
# Projekt-Rechte kamen mit 2000_project_core dazu (Vergleich in test_migration_2000_project_core.py)
# Zeit-Rechte kamen mit 2010_time_tracking dazu (Vergleich in test_time_tracking.py)
PARTNER_KEYS = {"partners.read", "partners.manage", "projects.read", "projects.manage", "time.track", "time.approve", "time.read_all", "time.manage"}
# Kassier/Leser: 2030_kassier_reader_rights (Vergleich in test_migration_2030_kassier_reader_rights.py)
LATER_2030 = {"kassier": {"participants.read", "participants.contact_details", "projects.read", "billing.manage"}, "reader": {"projects.read"},
              "president": {"billing.manage"}}  # 2030_kassier_reader_rights, 2390_project_billing (billing.manage)

# 3100_expense_claim (1.20 K13): Auslagen einreichen für alle Standardrollen, freigeben für die Kasse
for _role, _keys in {"president": {"expenses.submit"}, "writer": {"expenses.submit"}, "kassier": {"expenses.submit", "expenses.decide"},
                     "reader": {"expenses.submit"}}.items():
    LATER_2030[_role] = LATER_2030.get(_role, set()) | _keys


def _migration():
    spec = importlib.util.spec_from_file_location("migration_0330", BACKEND_ROOT / "alembic/versions/0330_reader_role_defaults.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reader_of_new_tenants_reads_neither_ledger_nor_submissions():
    reader = {key.value for key in SYSTEM_ROLE_PERMISSIONS["reader"]}
    # projects.read kam mit 2030_kassier_reader_rights dazu (Entscheid 22.12.2026)
    # expenses.submit kam mit 3100_expense_claim dazu (Entscheid E11 a, 28.12.2026): eigene Auslagen, liest keine Finanzen
    assert reader == {"meetings.read", "todos.complete_own", "projects.read", "expenses.submit"} | LATER_FOR_ALL
    assert not reader & NO_LONGER_FOR_READERS
    # auch nicht über Implikationen
    assert not {key.value for key in expand(SYSTEM_ROLE_PERMISSIONS["reader"])} & NO_LONGER_FOR_READERS


def test_writer_and_kassier_keep_their_rights():
    for role in ("writer", "kassier"):
        assert {P.FINANCES_READ, P.SUBMISSIONS_READ} <= SYSTEM_ROLE_PERMISSIONS[role]


def test_migration_seeds_exactly_the_generated_standard_roles():
    migration = _migration()
    later = {"writer": {"attendance.manage"}}  # 1200 (Anwesenheit pro Termin)
    for role in ("writer", "kassier", "reader"):
        assert set(migration.SYSTEM_ROLES[role]) == {key.value for key in SYSTEM_ROLE_PERMISSIONS[role]} - LATER_FOR_ALL - later.get(role, set()) - PARTNER_KEYS - LATER_2030.get(role, set()), role
    assert "admin" not in migration.SYSTEM_ROLES  # admin hat keine Zeilen = alle Rechte
    assert set(migration.REMOVED_FROM_READER) == NO_LONGER_FOR_READERS


def test_migration_matches_the_catalog_file_when_available():
    path = next((candidate for candidate in CATALOG_CANDIDATES if candidate.exists()), None)
    if path is None:  # Image ohne Repo-Wurzel: der Vergleich mit den generierten Konstanten oben genügt
        return
    catalog = {role["key"]: role for role in json.loads(path.read_text(encoding="utf-8"))["system_roles"]}
    migration = _migration()
    later = {"writer": {"attendance.manage"}, "president": {"attendance.manage"}}  # 1200 (Anwesenheit pro Termin)
    for role, keys in migration.SYSTEM_ROLES.items():
        assert set(keys) == set(catalog[role]["permissions"]) - LATER_FOR_ALL - later.get(role, set()) - PARTNER_KEYS - LATER_2030.get(role, set()), role


def test_migration_touches_only_the_seed_function():
    """Bestehende Vereine bleiben unverändert: kein UPDATE/DELETE/INSERT ausserhalb der Funktion."""
    migration = _migration()
    statements: list[str] = []
    migration.op = type("Op", (), {"execute": staticmethod(statements.append)})
    migration.upgrade()
    assert len(statements) == 1
    sql = statements[0]
    assert "CREATE OR REPLACE FUNCTION public.hocx_seed_tenant_roles" in sql
    assert "SECURITY DEFINER" not in sql and "SET search_path = public" in sql
    assert "('reader', 'finances.read')" not in sql and "('reader', 'submissions.read')" not in sql
    assert "('kassier', 'finances.read')" in sql and "('writer', 'submissions.read')" in sql
    assert "DELETE" not in sql.upper() and "UPDATE" not in sql.upper()

    statements.clear()
    migration.downgrade()
    assert "('reader', 'finances.read')" in statements[0] and "('reader', 'submissions.read')" in statements[0]


def test_factories_model_an_existing_tenant_unless_asked_otherwise():
    assert LEGACY_READER_PERMISSIONS == NO_LONGER_FOR_READERS
    assert NO_LONGER_FOR_READERS <= system_role_permissions("reader")
    assert not NO_LONGER_FOR_READERS & system_role_permissions("reader", legacy_reader=False)
    new_reader = make_current_user(1, permissions=system_role_permissions("reader", legacy_reader=False))
    assert not new_reader.can(P.FINANCES_READ) and not new_reader.can(P.SUBMISSIONS_READ)
    assert new_reader.can(P.MEETINGS_READ) and new_reader.can(P.TODOS_COMPLETE_OWN)
