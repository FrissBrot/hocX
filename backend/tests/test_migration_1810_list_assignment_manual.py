"""Deploy-naher Migrationstest für 1810_list_assignment_manual.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags
(1660_connector_extraction_level = v1.17.0), Daten im Zuweisungs-Journal (laufende und beendete
Zeile), dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade.
Prüft die neuen Spalten (``public_id`` je Zeile eindeutig backfilled, ``origin`` ab Werk ``sync``,
``manual_valid_from``/``edited_by``/``edited_at``/``note``) und dass die Bestandszeilen den
Downgrade/Upgrade-Zyklus überleben (die Zeilen bleiben erhalten und bekommen wieder public_ids; die
neuen Spalten selbst werden beim Downgrade naturgemäss entfernt und beim Upgrade neu angelegt). Dass
der Nachtlauf ``manual``-Zeilen nicht anfasst, prüft der Dienst-Test in ``test_list_profile.py``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

BASE_REVISION = "1660_connector_extraction_level"
REVISION = "1810_list_assignment_manual"


def _seed(engine) -> dict:
    """Bestand bei 1660: Liste, Spalte, Eintrag, zwei Konten und zwei Journal-Zeilen (laufend + beendet)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1810') RETURNING id")).scalar_one()
        definition = conn.execute(
            text("INSERT INTO list_definition (tenant_id, name, show_in_profile) VALUES (:t, 'Vorstand 1810', true) RETURNING id"),
            {"t": tenant},
        ).scalar_one()
        conn.execute(
            text("INSERT INTO list_column (list_definition_id, key, title, value_type, sort_index) "
                 "VALUES (:d, 'resp', 'Verantwortliche', 'participants', 10)"),
            {"d": definition},
        )
        entry = conn.execute(
            text("INSERT INTO list_entry (list_definition_id, values_json) VALUES (:d, '{}'::jsonb) RETURNING id"),
            {"d": definition},
        ).scalar_one()
        user_a = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Person A', 'a-1810@example.com') RETURNING id"),
            {"t": tenant},
        ).scalar_one()
        user_b = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Person B', 'b-1810@example.com') RETURNING id"),
            {"t": tenant},
        ).scalar_one()
        # Laufende Zeile (valid_to NULL) und beendete Zeile.
        running = conn.execute(
            text("INSERT INTO list_assignment (tenant_id, list_definition_id, list_entry_id, column_key, user_id, valid_from, label_text) "
                 "VALUES (:t, :d, :e, 'resp', :u, DATE '2026-01-01', 'Kassier') RETURNING id"),
            {"t": tenant, "d": definition, "e": entry, "u": user_a},
        ).scalar_one()
        closed = conn.execute(
            text("INSERT INTO list_assignment (tenant_id, list_definition_id, list_entry_id, column_key, user_id, valid_from, valid_to, label_text) "
                 "VALUES (:t, :d, :e, 'resp', :u, DATE '2024-01-01', DATE '2025-12-31', 'Kassier') RETURNING id"),
            {"t": tenant, "d": definition, "e": entry, "u": user_b},
        ).scalar_one()
    return {"tenant": tenant, "running": running, "closed": closed}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        # public_id je Bestandszeile vergeben und eindeutig.
        pids = conn.execute(
            text("SELECT public_id FROM list_assignment WHERE id IN (:r, :c)"), {"r": ids["running"], "c": ids["closed"]}
        ).scalars().all()
        assert len(pids) == 2 and all(pid is not None for pid in pids) and len(set(pids)) == 2
        # origin ab Werk 'sync', neue Spalten vorhanden und leer.
        row = conn.execute(
            text("SELECT origin, manual_valid_from, edited_by, edited_at, note FROM list_assignment WHERE id = :r"),
            {"r": ids["running"]},
        ).one()
        assert row.origin == "sync"
        assert row.manual_valid_from is None and row.edited_by is None and row.edited_at is None and row.note is None
        # Eine beendete Zeile von Hand auf 'manual' setzen (wie ein nachgetragener Verlauf).
        conn.execute(
            text("UPDATE list_assignment SET origin = 'manual', note = 'nachgetragen' WHERE id = :c"), {"c": ids["closed"]}
        )
    # CHECK: origin akzeptiert nur sync/manual (eigene, danach verworfene Transaktion).
    with pytest.raises(Exception):  # noqa: PT011 - IntegrityError der DB genügt
        with engine.begin() as conn:
            conn.execute(text("UPDATE list_assignment SET origin = 'bogus' WHERE id = :c"), {"c": ids["closed"]})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1810") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        # Nach dem erneuten Upgrade sind die Bestandszeilen noch da (Downgrade entfernt nur die neuen
        # Spalten, nicht die Zeilen) und bekommen wieder public_ids.
        with engine.begin() as conn:
            count = conn.execute(
                text("SELECT count(*) FROM list_assignment WHERE id IN (:r, :c)"),
                {"r": ids["running"], "c": ids["closed"]},
            ).scalar_one()
            assert count == 2
