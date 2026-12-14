"""Deploy-naher Migrationstest für 1400_list_field_types.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags
(1100_protocol_classification), Listen mit Spalten und Werten aller bisherigen Typen, dann
``alembic upgrade head`` in einer Transaktion. Danach: neue Typen mit Werten anlegen, Rückbau
(typisierte Werte werden formatierter Text, Spalten Text) und erneut Upgrade.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.15.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1100_protocol_classification"
REVISION = "1400_list_field_types"


def _seed(engine) -> dict:
    """Bestand: eine Liste mit Text-, Personen- und Termin-Spalte und Werten."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration 1400') RETURNING id")).scalar_one()
        definition = conn.execute(text("INSERT INTO list_definition (tenant_id, name) VALUES (:t, 'Ämtli') RETURNING id"), {"t": tenant}).scalar_one()
        for key, title, value_type, sort in (("t1", "Ämtli", "text", 10), ("p1", "Wer", "participants", 20), ("e1", "Termin", "event", 30)):
            conn.execute(
                text("INSERT INTO list_column (list_definition_id, key, title, value_type, sort_index) VALUES (:l, :k, :ti, :v, :s)"),
                {"l": definition, "k": key, "ti": title, "v": value_type, "s": sort},
            )
        entry = conn.execute(
            text("INSERT INTO list_entry (list_definition_id, sort_index, values_json) VALUES (:l, 10, CAST(:v AS jsonb)) RETURNING id"),
            {"l": definition, "v": json.dumps({"t1": {"text_value": "Kasse"}})},
        ).scalar_one()
    return {"tenant": tenant, "definition": definition, "entry": entry}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT key, value_type, config_json, is_required FROM list_column WHERE list_definition_id = :l ORDER BY sort_index"),
            {"l": ids["definition"]},
        ).all()
        assert [(r.key, r.value_type, r.config_json, r.is_required) for r in rows][:3] == [
            ("t1", "text", {}, False), ("p1", "participants", {}, False), ("e1", "event", {}, False),
        ]
        values = conn.execute(text("SELECT values_json FROM list_entry WHERE id = :id"), {"id": ids["entry"]}).scalar_one()
        assert values["t1"] == {"text_value": "Kasse"}


def _add_typed_data(engine, ids: dict) -> None:
    with engine.begin() as conn:
        for key, value_type, config, sort in (
            ("n1", "number", {"decimals": 2, "unit": "kg"}, 40),
            ("d1", "date", {}, 50),
            ("c1", "choice", {"options": [{"id": "abcd1", "label": "Pfadi"}]}, 60),
            ("b1", "boolean", {}, 70),
        ):
            conn.execute(
                text(
                    "INSERT INTO list_column (list_definition_id, key, title, value_type, sort_index, config_json, is_required) "
                    "VALUES (:l, :k, :k, :v, :s, CAST(:c AS jsonb), :r)"
                ),
                {"l": ids["definition"], "k": key, "v": value_type, "s": sort, "c": json.dumps(config), "r": value_type != "boolean"},
            )
        conn.execute(
            text("UPDATE list_entry SET values_json = values_json || CAST(:v AS jsonb) WHERE id = :id"),
            {"id": ids["entry"], "v": json.dumps({
                "n1": {"number_value": 1234.5}, "d1": {"date_value": "2026-12-14"}, "c1": {"option_id": "abcd1"}, "b1": {"bool_value": True},
            })},
        )
        # Die Datenbank schützt die Form der Einstellungen
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("UPDATE list_column SET config_json = '[]'::jsonb WHERE key = 'n1' AND list_definition_id = :l"), {"l": ids["definition"]})
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(text("UPDATE list_column SET value_type = 'zukunft' WHERE key = 'n1' AND list_definition_id = :l"), {"l": ids["definition"]})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1400") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)
        _add_typed_data(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.connect() as conn:
            types = dict(conn.execute(text("SELECT key, value_type FROM list_column WHERE list_definition_id = :l"), {"l": ids["definition"]}).all())
            values = conn.execute(text("SELECT values_json FROM list_entry WHERE id = :id"), {"id": ids["entry"]}).scalar_one()
        # Rückbau verliert nichts Lesbares: typisierte Werte werden formatierter Text
        assert {types[k] for k in ("n1", "d1", "c1", "b1")} == {"text"}
        assert values["n1"] == {"text_value": "1’234.50 kg"}
        assert values["d1"] == {"text_value": "14.12.2026"}
        assert values["c1"] == {"text_value": "Pfadi"}
        assert values["b1"] == {"text_value": "x"}
        assert values["t1"] == {"text_value": "Kasse"}

        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
