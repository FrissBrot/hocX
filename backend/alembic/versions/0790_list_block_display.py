"""Tabellenblöcke mit verknüpfter Liste: Darstellung «Tabelle» oder «Zuordnung» (hocX 1.13)

Setzt ``linked_list_display`` in jeder Blockkonfiguration mit ``linked_list_id``, die den Wert
noch nicht hat: «assignment», wenn die Liste eine Personen-Spalte hat, sonst «table». Grundlage
sind die Spalten des eingefrorenen Listen-Snapshots eines Protokollblocks, sonst die Live-Liste.
So bleibt jede heutige Zuordnung gleich; nur Listen ohne Personen (z. B. Material) zeigen neu eine
Tabelle statt «0 von 5 besetzt». Die Regel ist eine eingefrorene Kopie von
app/services/list_display.py (Stand 1.13): Migrationen importieren keinen App-Code, damit eine
spätere Änderung am Dienst diese Migration nicht nachträglich verändert. Gleichlauf zum Stand
1.13 prüft tests/test_list_block_display.py.

Betroffen: Bausteine, Vorlagen-Traktanden und -Blöcke, Blöcke nicht abgeschlossener Protokolle.
Abgeschlossene Protokolle bleiben unverändert (ohne Wert gilt beim Anzeigen dieselbe Regel,
ausgewertet am eingefrorenen Snapshot). Historische Listenstände (table_snapshot) sind nicht
betroffen. Der Änderungszähler der Protokoll-Blöcke (Trigger aus 0149) zählt nicht hoch.

Deploy (1.13.1): alembic/env.py fährt alle Migrationen in EINER Transaktion. Jedes UPDATE auf
protocol_element_block reiht ein Ereignis des zurückgestellten Constraint-Triggers
trg_protocol_element_block_protocol_revision ein (0283, DEFERRABLE INITIALLY DEFERRED); solange es
aussteht, lehnt Postgres jedes ALTER TABLE auf die Tabelle ab («pending trigger events»). Darum
werden die ausstehenden Ereignisse vor DISABLE/ENABLE TRIGGER ausgeführt (SET CONSTRAINTS …
IMMEDIATE) und der Trigger danach wieder zurückgestellt - wie zuvor, für alle folgenden Migrationen.
Die Protokoll-Revision zählt damit für die geänderten Protokolle wie bei jeder anderen Änderung um 1
hoch (Clients laden neu).

Downgrade: entfernt den Schlüssel wieder - ältere Versionen kennen ihn nicht, und das Schema der
Blockkonfiguration lehnt unbekannte Schlüssel beim Speichern ab.

Revision ID: 0790_list_block_display
Revises: 0722_nonprofit_renewal
Create Date: 2026-12-04
"""
import json
import logging

import sqlalchemy as sa
from alembic import op

revision = "0790_list_block_display"
down_revision = "0722_nonprofit_renewal"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

BATCH_SIZE = 500
_KEY = "linked_list_display"

# ── Eingefrorene Kopie aus app/services/list_display.py (1.13) ─────────────────────────────
_DISPLAY_TABLE = "table"
_DISPLAY_ASSIGNMENT = "assignment"
_DISPLAY_VALUES = (_DISPLAY_TABLE, _DISPLAY_ASSIGNMENT)
_PERSON_TYPES = ("participant", "participants")


def _auto_display(value_types) -> str:
    """Zuordnung nur mit Personen-Spalte, sonst Tabelle."""
    return _DISPLAY_ASSIGNMENT if any(value_type in _PERSON_TYPES for value_type in value_types) else _DISPLAY_TABLE


def _snapshot_value_types(snapshot):
    """Spaltentypen eines Listen-Snapshots (v2: ``columns``); None ohne Spalten."""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("columns"), list):
        return None
    return [str(column.get("value_type") or "text") for column in snapshot["columns"] if isinstance(column, dict)]


def with_display(config, value_types):
    """Setzt ``linked_list_display`` in einer Blockkonfiguration mit verknüpfter Liste, falls noch
    nicht gesetzt (Snapshot-Spalten vor Live-Liste); ohne bekannte Spalten unverändert."""
    if not isinstance(config, dict) or config.get("linked_list_id") in (None, ""):
        return config
    if config.get(_KEY) in _DISPLAY_VALUES:
        return config
    types = _snapshot_value_types(config.get("list_snapshot"))
    if types is None:
        types = list(value_types) if value_types is not None else None
    if types is None:
        return config
    return {**config, _KEY: _auto_display(types)}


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
    return with_display(config, _lookup(types_by_list, config.get("linked_list_id")))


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


# Zurückgestellte Constraint-Trigger auf protocol_element_block (0283); alle INITIALLY DEFERRED.
_DEFERRED_TRIGGERS = ("public.trg_protocol_element_block_protocol_revision",)


def _config_version_trigger(enabled: bool) -> None:
    """DISABLE/ENABLE des Änderungszählers ohne «pending trigger events»: ausstehende Ereignisse der
    zurückgestellten Trigger zuerst ausführen, danach wieder zurückstellen (Ausgangszustand)."""
    names = ", ".join(_DEFERRED_TRIGGERS)
    op.execute(f"SET CONSTRAINTS {names} IMMEDIATE")  # sql-ok: feste Triggernamen aus dem Code
    action = "ENABLE" if enabled else "DISABLE"
    op.execute(f"ALTER TABLE public.protocol_element_block {action} TRIGGER trg_protocol_element_block_config_version")  # sql-ok: feste Werte
    op.execute(f"SET CONSTRAINTS {names} DEFERRED")  # sql-ok: feste Triggernamen aus dem Code


def upgrade() -> None:
    conn = op.get_bind()
    types_by_list = _types_by_list(conn)
    _config_version_trigger(False)
    for table, column, query, nested in _TARGETS:
        changed = 0
        for rows in _batched(conn, query):
            for row_id, value in rows:
                new_value = migrate_element_definition(value, types_by_list) if nested else migrate_block(value, types_by_list)
                if new_value != value:
                    _update(conn, table, column, row_id, new_value)
                    changed += 1
        logger.info("0790 %s.%s: %s Konfigurationen mit Darstellung ergänzt", table, column, changed)
    _config_version_trigger(True)


def _strip(value):
    if isinstance(value, dict):
        return {key: _strip(item) for key, item in value.items() if key != _KEY}
    if isinstance(value, list):
        return [_strip(item) for item in value]
    return value


def downgrade() -> None:
    conn = op.get_bind()
    _config_version_trigger(False)
    for table, column, query, _nested in _TARGETS:
        for rows in _batched(conn, query.replace("WHERE p.status <> 'abgeschlossen' AND", "WHERE")):
            for row_id, value in rows:
                new_value = _strip(value)
                if new_value != value:
                    _update(conn, table, column, row_id, new_value)
    _config_version_trigger(True)
