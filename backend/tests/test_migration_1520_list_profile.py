"""Deploy-naher Migrationstest für 1520_list_profile.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1100_protocol_classification),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.15.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1100_protocol_classification"
REVISION = "1520_list_profile"


def _seed(engine) -> dict:
    """Zwei Organisationen (Deutsch ohne Listen, Französisch mit gleichnamiger Liste und Person)."""
    with engine.begin() as conn:
        de = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1520 DE') RETURNING id")).scalar_one()
        fr = conn.execute(text("INSERT INTO tenant (name, default_language) VALUES ('Migration Org 1520 FR', 'fr') RETURNING id")).scalar_one()
        person = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Mitglied 1520', FALSE) RETURNING id"), {"t": fr}
        ).scalar_one()
        existing = conn.execute(text("INSERT INTO list_definition (tenant_id, name) VALUES (:t, 'Fonctions') RETURNING id"), {"t": fr}).scalar_one()
        conn.execute(text("INSERT INTO list_column (list_definition_id, title, value_type, sort_index) VALUES (:d, 'Titre', 'text', 10)"), {"d": existing})
    return {"de": de, "fr": fr, "person": person, "existing": existing}


def _system_list(conn, tenant_id: int):
    return conn.execute(text(
        "SELECT id, name, show_in_profile, profile_label, is_active, label_column_id, responsible_column_id, profile_config "
        "FROM list_definition WHERE tenant_id = :t AND system_key = 'function'"
    ), {"t": tenant_id}).all()


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        de_lists, fr_lists = _system_list(conn, ids["de"]), _system_list(conn, ids["fr"])
        assert len(de_lists) == 1 and len(fr_lists) == 1
        de_list, fr_list = de_lists[0], fr_lists[0]
        assert (de_list.name, de_list.profile_label, de_list.show_in_profile, de_list.is_active) == ("Funktionen", "Funktion", True, True)
        # Name gibt es schon: nichts wird zusammengelegt, die System-Liste heisst anders
        assert fr_list.name == "Fonctions (profil)" and fr_list.profile_label == "Fonction"
        columns = conn.execute(text(
            "SELECT id, key, title, value_type, is_required FROM list_column WHERE list_definition_id = :d ORDER BY sort_index"
        ), {"d": de_list.id}).all()
        assert [(c.title, c.value_type, c.is_required) for c in columns] == [
            ("Funktion", "text", True), ("Personen", "participants", False), ("Gremium", "choice", False), ("Seit", "date", False),
        ]
        assert de_list.label_column_id == columns[0].id and de_list.responsible_column_id == columns[1].id
        assert de_list.profile_config == {"person_columns": [columns[1].key], "since_column": columns[3].key}
        # Bestand: nicht im Profil (R2), unverändert
        existing = conn.execute(text("SELECT name, show_in_profile, system_key FROM list_definition WHERE id = :d"), {"d": ids["existing"]}).one()
        assert tuple(existing) == ("Fonctions", False, None)
        # Eine Funktions-Liste je Organisation (Teilindex) und immer im Profil (CHECK)
        for statement in (
            "INSERT INTO list_definition (tenant_id, name, system_key, show_in_profile) VALUES (:t, 'Zweite', 'function', TRUE)",
            "UPDATE list_definition SET show_in_profile = FALSE WHERE tenant_id = :t AND system_key = 'function'",
        ):
            failed = False
            try:
                with conn.begin_nested():
                    conn.execute(text(statement), {"t": ids["de"]})
            except Exception:  # noqa: BLE001 - erwartet: uq_list_definition_system_key bzw. ck_list_definition_system_profile
                failed = True
            assert failed, statement
        # Journal: RLS, kein GRANT für Connector/Abgabebox/Foto-Dienst, fällt mit der Person
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'list_assignment'")).scalar() is True
        for role in ("hocx_connector", "hocx_abgabebox", "hocx_photo_worker"):
            if conn.execute(text("SELECT count(*) FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
                assert conn.execute(text("SELECT has_table_privilege(:r, 'public.list_assignment', 'SELECT')"), {"r": role}).scalar() is False
        temp = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Wegwerf 1520', FALSE) RETURNING id"), {"t": ids["fr"]}
        ).scalar_one()
        conn.execute(text(
            "INSERT INTO list_assignment (tenant_id, list_definition_id, column_key, user_id, valid_from, label_text) "
            "VALUES (:t, :d, 'k', :p, DATE '2025-01-01', 'Caissier')"
        ), {"t": ids["fr"], "d": fr_list.id, "p": temp})
        conn.execute(text("DELETE FROM app_user WHERE id = :p"), {"p": temp})
        assert conn.execute(text("SELECT count(*) FROM list_assignment WHERE user_id = :p"), {"p": temp}).scalar() == 0
        # Fremder Mandant: Liste und Person müssen zum Mandanten der Zeile gehören
        failed = False
        try:
            with conn.begin_nested():
                conn.execute(text(
                    "INSERT INTO list_assignment (tenant_id, list_definition_id, column_key, user_id) VALUES (:t, :d, 'k', :p)"
                ), {"t": ids["de"], "d": fr_list.id, "p": ids["person"]})
        except Exception:  # noqa: BLE001 - erwartet: fk_list_assignment_list
            failed = True
        assert failed


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1520") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
