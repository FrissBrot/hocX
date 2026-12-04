"""Tabellenblöcke mit verknüpfter Liste: Darstellung «Tabelle» oder «Zuordnung» (hocX 1.13)

Setzt ``linked_list_display`` in jeder Blockkonfiguration mit ``linked_list_id``, die den Wert
noch nicht hat: «assignment», wenn die Liste eine Personen-Spalte hat, sonst «table». Grundlage
sind die Spalten des eingefrorenen Listen-Snapshots eines Protokollblocks, sonst die Live-Liste.
So bleibt jede heutige Zuordnung gleich; nur Listen ohne Personen (z. B. Material) zeigen neu eine
Tabelle statt «0 von 5 besetzt». Die Logik steckt in app/services/list_display.py (getestet).

Betroffen: Bausteine, Vorlagen-Traktanden und -Blöcke, Blöcke nicht abgeschlossener Protokolle.
Abgeschlossene Protokolle bleiben unverändert (ohne Wert gilt beim Anzeigen dieselbe Regel,
ausgewertet am eingefrorenen Snapshot). Historische Listenstände (table_snapshot) sind nicht
betroffen. Der Änderungszähler der Protokoll-Blöcke (Trigger aus 0149) zählt nicht hoch.

Downgrade: entfernt den Schlüssel wieder - ältere Versionen kennen ihn nicht, und das Schema der
Blockkonfiguration lehnt unbekannte Schlüssel beim Speichern ab.

Revision ID: 0790_list_block_display
Revises: 0702_session_location
Create Date: 2026-12-04
"""
import json
import logging

import sqlalchemy as sa
from alembic import op

from app.services import list_display

revision = "0790_list_block_display"
down_revision = "0702_session_location"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

BATCH_SIZE = 500
_KEY = "linked_list_display"


def _batched(conn, query: str):
    """Zeilen (id, Wert) stapelweise nach id (feste Abfragen dieser Migration mit Spalte ``id``)."""
    after = -1
    while True:
        rows = conn.execute(
            sa.text(f"SELECT * FROM ({query}) AS q WHERE q.id > :after ORDER BY q.id LIMIT :size"),  # sql-ok: feste Abfragen dieser Migration
            {"after": after, "size": BATCH_SIZE},
        ).all()
        if not rows:
            return
        yield [(row[0], row[1]) for row in rows]
        after = rows[-1][0]


def _update(conn, table: str, column: str, row_id, value) -> None:
    conn.execute(
        sa.text(f"UPDATE public.{table} SET {column} = CAST(:value AS jsonb) WHERE id = :id"),  # sql-ok: feste Tabellen-/Spaltennamen
        {"value": json.dumps(value), "id": row_id},
    )


def _types_by_list(conn) -> dict:
    """Spaltentypen je Liste, erreichbar über interne id und public_id (Konfigurationen speichern
    je nach Alter das eine oder das andere)."""
    result: dict = {}
    for definition_id, public_id, value_type in conn.execute(
        sa.text(
            "SELECT d.id, d.public_id, c.value_type FROM public.list_definition d "
            "LEFT JOIN public.list_column c ON c.list_definition_id = d.id"
        )
    ):
        types = result.setdefault(definition_id, [])
        result[str(public_id).lower()] = types
        if value_type is not None:
            types.append(value_type)
    return result


def _lookup(types_by_list: dict, list_ref):
    if list_ref in (None, "") or isinstance(list_ref, bool):
        return None
    for candidate in (list_ref, str(list_ref).lower()):
        if candidate in types_by_list:
            return types_by_list[candidate]
    try:
        return types_by_list.get(int(list_ref))
    except (TypeError, ValueError):
        return None


def migrate_block(config, types_by_list: dict):
    if not isinstance(config, dict):
        return config
    return list_display.with_display(config, _lookup(types_by_list, config.get("linked_list_id")))


def migrate_element_definition(config, types_by_list: dict):
    if not isinstance(config, dict) or not isinstance(config.get("blocks"), list):
        return config
    blocks = []
    for block in config["blocks"]:
        if isinstance(block, dict) and isinstance(block.get("configuration_json"), dict):
            block = {**block, "configuration_json": migrate_block(block["configuration_json"], types_by_list)}
        blocks.append(block)
    return {**config, "blocks": blocks}


_TARGETS = (
    ("element_definition", "configuration_json", "SELECT id, configuration_json FROM public.element_definition", True),
    ("template_element", "configuration_json", "SELECT id, configuration_json FROM public.template_element", False),
    (
        "template_element_block", "configuration_override_json",
        "SELECT id, configuration_override_json FROM public.template_element_block WHERE configuration_override_json IS NOT NULL",
        False,
    ),
    (
        "protocol_element_block", "configuration_snapshot_json",
        "SELECT b.id, b.configuration_snapshot_json FROM public.protocol_element_block b "
        "JOIN public.protocol_element e ON e.id = b.protocol_element_id JOIN public.protocol p ON p.id = e.protocol_id "
        "WHERE p.status <> 'abgeschlossen' AND b.configuration_snapshot_json IS NOT NULL",
        False,
    ),
)


def upgrade() -> None:
    conn = op.get_bind()
    types_by_list = _types_by_list(conn)
    op.execute("ALTER TABLE public.protocol_element_block DISABLE TRIGGER trg_protocol_element_block_config_version")
    for table, column, query, nested in _TARGETS:
        changed = 0
        for rows in _batched(conn, query):
            for row_id, value in rows:
                new_value = migrate_element_definition(value, types_by_list) if nested else migrate_block(value, types_by_list)
                if new_value != value:
                    _update(conn, table, column, row_id, new_value)
                    changed += 1
        logger.info("0790 %s.%s: %s Konfigurationen mit Darstellung ergänzt", table, column, changed)
    op.execute("ALTER TABLE public.protocol_element_block ENABLE TRIGGER trg_protocol_element_block_config_version")


def _strip(value):
    if isinstance(value, dict):
        return {key: _strip(item) for key, item in value.items() if key != _KEY}
    if isinstance(value, list):
        return [_strip(item) for item in value]
    return value


def downgrade() -> None:
    conn = op.get_bind()
    op.execute("ALTER TABLE public.protocol_element_block DISABLE TRIGGER trg_protocol_element_block_config_version")
    for table, column, query, _nested in _TARGETS:
        for rows in _batched(conn, query.replace("WHERE p.status <> 'abgeschlossen' AND", "WHERE")):
            for row_id, value in rows:
                new_value = _strip(value)
                if new_value != value:
                    _update(conn, table, column, row_id, new_value)
    op.execute("ALTER TABLE public.protocol_element_block ENABLE TRIGGER trg_protocol_element_block_config_version")
