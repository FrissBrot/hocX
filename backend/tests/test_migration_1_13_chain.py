"""Migrationskette 1.13 wie beim Deploy (scripts/deploy.sh: ``alembic upgrade head``).

alembic/env.py fährt alle ausstehenden Migrationen in EINER Transaktion. Beim Update 1.12.2 → 1.13.1
brach 0790_list_block_display auf dem Test-Host ab: ihre UPDATEs auf protocol_element_block
reihen Ereignisse des zurückgestellten Constraint-Triggers trg_protocol_element_block_protocol_revision
(0283, DEFERRABLE INITIALLY DEFERRED) ein, und das anschliessende
``ALTER TABLE protocol_element_block ENABLE TRIGGER …`` scheiterte mit «cannot ALTER TABLE
"protocol_element_block" because it has pending trigger events». Die Einzeltests der Migration
(Funktion direkt aufgerufen) sahen das nicht, weil dort keine Zeilen geändert wurden bzw. der
Trigger nie zur Anwendung kam.

Dieser Test baut den Deploy-Fall nach: Kopie der migrierten Test-Datenbank, Rückbau auf 0702
(Stand 1.12.2), realistische Daten (Tabellenblöcke in offenen und abgeschlossenen Protokollen mit
Listen-Snapshot bzw. Live-Liste, Bausteine, Vorlagen, Mandanten, Brands), dann
``alembic upgrade head`` als eigener Prozess - danach downgrade bis 0702 und erneut upgrade.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

BACKEND_ROOT = Path(__file__).resolve().parents[1]
BASE_REVISION = "0702_session_location"

pytestmark = pytest.mark.serial


def _libpq(url) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


@pytest.fixture
def chain_db():
    """Eigene Datenbank als Kopie der migrierten Test-Datenbank (pg_dump, die Vorlage bleibt offen)."""
    source = make_url(os.environ["DATABASE_URL"])
    name = f"hocx_mig113_{uuid.uuid4().hex[:8]}"
    target = source.set(database=name)
    admin = create_engine(source.set(database="postgres"), poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))  # sql-ok: Name aus fester Vorsilbe + uuid-Hex
    try:
        # Dump direkt in psql leiten (nicht im Speicher halten)
        dump = subprocess.Popen(["pg_dump", "--no-sync", _libpq(source)], stdout=subprocess.PIPE)
        restore = subprocess.run(
            ["psql", "-q", "-v", "ON_ERROR_STOP=1", _libpq(target)], stdin=dump.stdout, capture_output=True
        )
        dump.stdout.close()
        assert dump.wait() == 0 and restore.returncode == 0, restore.stderr[-2000:]
        engine = create_engine(target, poolclass=NullPool)
        try:
            yield target, engine
        finally:
            engine.dispose()
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))  # sql-ok: wie oben
        admin.dispose()


def _alembic(url, *args: str) -> subprocess.CompletedProcess:
    # Wie im Deploy-Container: alembic aus backend/, das Paket `app` importierbar (CI läuft ohne Container)
    python_path = os.pathsep.join(filter(None, [str(BACKEND_ROOT), os.environ.get("PYTHONPATH")]))
    env = {**os.environ, "DATABASE_URL": url.render_as_string(hide_password=False), "PYTHONPATH": python_path}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=BACKEND_ROOT, env=env, capture_output=True, text=True, timeout=600
    )


def _ok(result: subprocess.CompletedProcess) -> None:
    assert result.returncode == 0, (result.stdout + result.stderr)[-4000:]


def _version(engine) -> str:
    with engine.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def _seed_1_12(engine) -> dict:
    """Daten auf Schema-Stand 0702 (1.12.2): Listen, Bausteine, Vorlagen, Protokolle mit Tabellenblöcken."""
    ids: dict = {}
    with engine.begin() as conn:
        ed = conn.execute(
            text("SELECT id, tenant_id, element_type_id, render_type_id FROM element_definition ORDER BY id LIMIT 1")
        ).one()
        tenant_id = ed.tenant_id
        template = conn.execute(
            text("SELECT id, version FROM template WHERE tenant_id = :t ORDER BY id LIMIT 1"), {"t": tenant_id}
        ).one()

        def make_list(name, types):
            list_id, public_id = conn.execute(
                text("INSERT INTO list_definition (tenant_id, name) VALUES (:t, :n) RETURNING id, public_id"),
                {"t": tenant_id, "n": name},
            ).one()
            for index, value_type in enumerate(types):
                conn.execute(
                    text(
                        "INSERT INTO list_column (list_definition_id, title, value_type, sort_index) VALUES (:l, :ti, :v, :s)"
                    ),
                    {"l": list_id, "ti": f"Spalte {index}", "v": value_type, "s": index},
                )
            return list_id, str(public_id)

        people_id, people_public = make_list("Ämtli", ["participant", "text"])
        material_id, material_public = make_list("Material", ["text", "event"])
        ids.update(people=people_id, material=material_id)

        nested = {"blocks": [{"configuration_json": {"linked_list_id": people_id}}, {"configuration_json": {"linked_list_id": material_public}}]}
        ids["element_definition"] = conn.execute(
            text(
                "INSERT INTO element_definition (tenant_id, element_type_id, render_type_id, title, configuration_json) "
                "VALUES (:t, :et, :rt, 'Tabelle mit Liste', CAST(:c AS jsonb)) RETURNING id"
            ),
            {"t": tenant_id, "et": ed.element_type_id, "rt": ed.render_type_id, "c": json.dumps(nested)},
        ).scalar_one()
        ids["template_element"] = conn.execute(
            text(
                "INSERT INTO template_element (template_id, element_definition_id, sort_index, section_name, configuration_json) "
                "VALUES (:tpl, :ed, 90, 'Listen', CAST(:c AS jsonb)) RETURNING id"
            ),
            {"tpl": template.id, "ed": ids["element_definition"], "c": json.dumps({"linked_list_id": material_public})},
        ).scalar_one()
        ids["template_element_block"] = conn.execute(
            text(
                "INSERT INTO template_element_block (template_element_id, element_definition_id, sort_index, configuration_override_json) "
                "VALUES (:te, :ed, 0, CAST(:c AS jsonb)) RETURNING id"
            ),
            {"te": ids["template_element"], "ed": ids["element_definition"], "c": json.dumps({"linked_list_id": people_id})},
        ).scalar_one()

        snapshot_people = {"columns": [{"value_type": "participant"}, {"value_type": "text"}], "rows": []}
        snapshot_material = {"columns": [{"value_type": "text"}], "rows": []}
        blocks = {
            # wie auf dem Test-Host: vier Blöcke in nicht abgeschlossenen Protokollen
            "open_snapshot_people": ("geplant", {"linked_list_id": people_id, "list_snapshot": snapshot_people}),
            "open_snapshot_material": ("geplant", {"linked_list_id": material_id, "list_snapshot": snapshot_material}),
            "open_live_people": ("durchgeführt", {"linked_list_id": people_public}),
            "open_live_material": ("durchgeführt", {"linked_list_id": str(material_id)}),
            "closed_material": ("abgeschlossen", {"linked_list_id": material_id, "list_snapshot": snapshot_material}),
        }
        protocols: dict = {}
        for sort_index, (key, (status, config)) in enumerate(blocks.items()):
            if status not in protocols:
                protocol_id = conn.execute(
                    text(
                        "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date, status) "
                        "VALUES (:t, :tpl, :v, :n, (now() AT TIME ZONE 'Europe/Zurich')::date, :s) RETURNING id"
                    ),
                    {"t": tenant_id, "tpl": template.id, "v": template.version, "n": f"MIG-{status}", "s": status},
                ).scalar_one()
                element_id = conn.execute(
                    text(
                        "INSERT INTO protocol_element (protocol_id, sort_index, section_name_snapshot) VALUES (:p, 0, 'Listen') RETURNING id"
                    ),
                    {"p": protocol_id},
                ).scalar_one()
                protocols[status] = element_id
            ids[key] = conn.execute(
                text(
                    "INSERT INTO protocol_element_block (protocol_element_id, element_definition_id, element_type_id, render_type_id, "
                    "title_snapshot, is_editable_snapshot, sort_index, configuration_snapshot_json) "
                    "VALUES (:e, :ed, :et, :rt, :ti, true, :s, CAST(:c AS jsonb)) RETURNING id"
                ),
                {
                    "e": protocols[status], "ed": ids["element_definition"], "et": ed.element_type_id,
                    "rt": ed.render_type_id, "ti": key, "s": sort_index, "c": json.dumps(config),
                },
            ).scalar_one()

        # 0841: Standard-Brand mit dem Mandantennamen folgt künftig dem Namen
        conn.execute(
            text(
                "UPDATE document_brand b SET name = left(t.name, 120) FROM tenant t "
                "WHERE t.id = b.tenant_id AND b.is_default AND b.tenant_id = :t"
            ),
            {"t": tenant_id},
        )
        ids["tenant"] = tenant_id
    return ids


def _block(engine, block_id) -> tuple[dict, int]:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT configuration_snapshot_json, config_version FROM protocol_element_block WHERE id = :i"), {"i": block_id}
        ).one()
    return row[0], row[1]


def _assert_upgraded(engine, ids) -> None:
    assert _block(engine, ids["open_snapshot_people"]) [0]["linked_list_display"] == "assignment"
    assert _block(engine, ids["open_snapshot_material"])[0]["linked_list_display"] == "table"
    assert _block(engine, ids["open_live_people"])[0]["linked_list_display"] == "assignment"
    assert _block(engine, ids["open_live_material"])[0]["linked_list_display"] == "table"
    # abgeschlossene Protokolle bleiben unverändert, der Änderungszähler zählt nirgends hoch
    assert "linked_list_display" not in _block(engine, ids["closed_material"])[0]
    for key in ("open_snapshot_people", "open_snapshot_material", "open_live_people", "open_live_material", "closed_material"):
        assert _block(engine, ids[key])[1] == 0
    with engine.connect() as conn:
        nested = conn.execute(
            text("SELECT configuration_json FROM element_definition WHERE id = :i"), {"i": ids["element_definition"]}
        ).scalar_one()
        assert [b["configuration_json"]["linked_list_display"] for b in nested["blocks"]] == ["assignment", "table"]
        assert conn.execute(
            text("SELECT configuration_json ->> 'linked_list_display' FROM template_element WHERE id = :i"),
            {"i": ids["template_element"]},
        ).scalar_one() == "table"
        assert conn.execute(
            text("SELECT configuration_override_json ->> 'linked_list_display' FROM template_element_block WHERE id = :i"),
            {"i": ids["template_element_block"]},
        ).scalar_one() == "assignment"
        assert conn.execute(
            text("SELECT name_follows_tenant FROM document_brand WHERE tenant_id = :t AND is_default"), {"t": ids["tenant"]}
        ).scalar_one() is True
        # Trigger wieder aktiv: Änderungszähler und Revision zählen nach der Migration wie gewohnt
        trigger_state = dict(
            conn.execute(
                text(
                    "SELECT tgname, tgenabled FROM pg_trigger WHERE tgrelid = 'public.protocol_element_block'::regclass "
                    "AND tgname IN ('trg_protocol_element_block_config_version', 'trg_protocol_element_block_protocol_revision')"
                )
            ).all()
        )
        assert trigger_state == {
            "trg_protocol_element_block_config_version": "O",
            "trg_protocol_element_block_protocol_revision": "O",
        }


def test_deploy_upgrade_from_1_12_2_with_table_blocks_downgrade_and_upgrade_again(chain_db):
    url, engine = chain_db
    head = _version(engine)

    _ok(_alembic(url, "downgrade", BASE_REVISION))
    assert _version(engine) == BASE_REVISION
    ids = _seed_1_12(engine)

    # Deploy: alle ausstehenden Migrationen in einer Transaktion
    _ok(_alembic(url, "upgrade", "head"))
    assert _version(engine) == head
    _assert_upgraded(engine, ids)

    with engine.begin() as conn:
        # Trigger arbeiten nach der Migration wieder: eine Änderung zählt config_version hoch
        conn.execute(
            text(
                "UPDATE protocol_element_block SET configuration_snapshot_json = configuration_snapshot_json || '{\"x\": 1}' "
                "WHERE id = :i"
            ),
            {"i": ids["open_live_material"]},
        )
        # Daten der 1.13-Spalten, damit der Rückbau echte Werte entfernt (eine Lösch-Vormerkung
        # sperrt den Rückbau von 0810 bewusst - darum hier keine)
        conn.execute(
            text(
                "UPDATE tenant SET nonprofit_approved_at = now(), nonprofit_expires_at = now() + interval '24 months', "
                "require_passkey = true WHERE id = :t"
            ),
            {"t": ids["tenant"]},
        )
        conn.execute(
            text(
                "INSERT INTO nonprofit_application (tenant_id, tenant_name, legal_form, purpose, contribution, contact_name, "
                "contact_role, confirms_no_profit, confirms_volunteer_led) "
                "VALUES (:t, 'Verein', 'association', 'Zweck', 'Beitrag', 'Name', 'Präsidium', true, true)"
            ),
            {"t": ids["tenant"]},
        )
        conn.execute(text("UPDATE app_user SET passkey_grace_until = now(), sensitive_locked_until = now()"))
    assert _block(engine, ids["open_live_material"])[1] == 1

    _ok(_alembic(url, "downgrade", BASE_REVISION))
    assert _version(engine) == BASE_REVISION
    for key in ("open_snapshot_people", "open_live_people", "closed_material"):
        assert "linked_list_display" not in _block(engine, ids[key])[0]

    with engine.begin() as conn:
        # Tabellenblöcke ohne Darstellung wie auf 1.12.2 (für den zweiten Durchgang)
        conn.execute(
            text(
                "UPDATE protocol_element_block SET configuration_snapshot_json = configuration_snapshot_json - 'x' "
                "WHERE id = :i"
            ),
            {"i": ids["open_live_material"]},
        )
    _ok(_alembic(url, "upgrade", "head"))
    assert _version(engine) == head
    assert _block(engine, ids["open_live_material"])[0]["linked_list_display"] == "table"
    assert _block(engine, ids["open_snapshot_people"])[0]["linked_list_display"] == "assignment"
