"""Deploy-naher Migrationstest für 2210_assistant_models_gemma.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
gespeicherte bisherige Standardtabelle in ``assistant_platform.models``, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Dazu die Regel «nur eine unveränderte Standardtabelle wechselt»
direkt mit dem Umstellschritt der Migration (angepasste, leere und bereits neue Tabelle bleiben).
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from sqlalchemy import text

from app.assistant import settings_service
from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2210_assistant_models_gemma"


def _migration():
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{REVISION}.py"
    spec = importlib.util.spec_from_file_location("m2210", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M = _migration()


def _models(conn) -> dict:
    return conn.execute(text("SELECT models FROM assistant_platform WHERE id")).scalar_one()


def test_new_default_matches_code_and_old_defaults_differ():
    """Die Tabelle der Migration ist genau der Standard im Code; die alten Standards sind gültige Tabellen."""
    # Die Import-Stufe I (1.19 I5) kam später dazu; gespeicherte Tabellen ohne I bekommen sie als Standardzeile
    assert M.NEW_DEFAULT == {stage: row for stage, row in settings_service.DEFAULT_MODELS.model_dump().items() if stage != "I"}
    for old in M.OLD_DEFAULTS:
        assert settings_service.ModelTable.model_validate(old) != settings_service.DEFAULT_MODELS
        assert old["M"]["model"] == M._MISTRAL_SMALL
    assert {stage: row["tariff"] for stage, row in M.NEW_DEFAULT.items()} == {"R": 0, "S": 1, "M": 5, "L": 25}


@pytest.mark.parametrize(("stored", "switched"), [
    (M.OLD_DEFAULTS[0], True),          # wie von 1170/1600 angelegt (R 200)
    (M.OLD_DEFAULTS[1], True),          # über die Konsole gespeicherter Code-Standard (R 400)
    ({**M.OLD_DEFAULTS[1], "M": {**M.OLD_DEFAULTS[1]["M"], "tariff": 6}}, False),       # Tarif angepasst
    ({**M.OLD_DEFAULTS[1], "L": {**M.OLD_DEFAULTS[1]["L"], "fallback": M._GEMMA}}, False),  # Rückfall gewählt
    ({}, False),                         # nie gespeichert: Standard kommt ohnehin aus dem Code
    (M.NEW_DEFAULT, False),              # schon neu (zweiter Lauf)
])
def test_only_unchanged_old_default_switches(db, stored, switched):
    db.execute(text("INSERT INTO assistant_platform (id, models) VALUES (true, CAST(:m AS jsonb)) "
                    "ON CONFLICT (id) DO UPDATE SET models = EXCLUDED.models"), {"m": json.dumps(stored)})
    conn = db.connection()
    changed = M.switch(conn, M.OLD_DEFAULTS, M.NEW_DEFAULT)
    assert changed == (1 if switched else 0)
    assert _models(conn) == (M.NEW_DEFAULT if switched else stored)
    # Idempotent: ein zweiter Lauf ändert nichts mehr
    assert M.switch(conn, M.OLD_DEFAULTS, M.NEW_DEFAULT) == 0
    if switched:
        assert settings_service.platform(db).models == settings_service.DEFAULT_MODELS
        assert settings_service.platform(db).models_fallback is False


def _seed(engine) -> dict:
    """Stand v1.18.0: die von 1170/1600 angelegte Standardtabelle, Konsole zuletzt von niemandem gespeichert."""
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO assistant_platform (id, models, availability) VALUES (true, CAST(:m AS jsonb), 'pilot') "
                          "ON CONFLICT (id) DO UPDATE SET models = EXCLUDED.models, availability = 'pilot'"),
                     {"m": json.dumps(M.OLD_DEFAULTS[0])})
    return {}


def _assert_platform(engine, models: dict) -> None:
    with engine.connect() as conn:
        assert _models(conn) == models
        # Übrige Einstellungen der Plattform bleiben unberührt
        assert conn.execute(text("SELECT availability FROM assistant_platform WHERE id")).scalar_one() == "pilot"


@pytest.mark.serial
def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2210") as (url, engine):
        head = version(engine)
        deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_platform(engine, M.NEW_DEFAULT)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        _assert_platform(engine, M.PREVIOUS_DEFAULT)
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_platform(engine, M.NEW_DEFAULT)
