"""Listen: Feldtypen Zahl, Datum, Auswahl, Ja/Nein, Spalten-Einstellungen und Pflicht

- ``list_column.value_type`` erlaubt zusätzlich ``number``, ``date``, ``choice``, ``boolean``.
- ``list_column.config_json`` (Nachkommastellen, Einheit, Optionen), immer ein JSON-Objekt < 16 KB.
- ``list_column.is_required`` (Pflichtspalte; Bestand wird nur markiert, nie geändert).

Keine neue Tabelle: RLS (Policy über list_definition, 0186) und die Grants bleiben unverändert.
Werte liegen wie bisher in ``list_entry.values_json`` (``number_value``, ``date_value``,
``option_id``, ``bool_value``). Upgrade ändert keine Daten.

Revision ID: 1400_list_field_types
Revises: 1350_document_language_merge
Create Date: 2026-12-14
"""

import json
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision = "1400_list_field_types"
down_revision = "1350_document_language_merge"
branch_labels = None
depends_on = None

OLD_TYPES = ("text", "participant", "participants", "event")
NEW_TYPES = ("number", "date", "choice", "boolean")


def _type_check(types) -> str:
    return "value_type IN (" + ", ".join(f"'{t}'" for t in types) + ")"


def upgrade() -> None:
    op.execute("ALTER TABLE public.list_column ADD COLUMN config_json jsonb NOT NULL DEFAULT '{}'::jsonb")
    op.execute("ALTER TABLE public.list_column ADD COLUMN is_required boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE public.list_column DROP CONSTRAINT ck_list_column_value_type")
    op.execute(f"ALTER TABLE public.list_column ADD CONSTRAINT ck_list_column_value_type CHECK ({_type_check(OLD_TYPES + NEW_TYPES)})")  # sql-ok: feste Typnamen aus dem Code
    op.execute(
        "ALTER TABLE public.list_column ADD CONSTRAINT ck_list_column_config_json "
        "CHECK (jsonb_typeof(config_json) = 'object' AND pg_column_size(config_json) < 16384)"
    )


# ── Rückbau: typisierte Werte als formatierten Text behalten (eingefrorene Kopie der Formate) ──


def _frozen_text(value_type: str, config: dict, value: dict) -> str:
    if value_type == "number":
        raw = value.get("number_value")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return ""
        number = Decimal(repr(raw)) if isinstance(raw, float) else Decimal(raw)
        decimals = config.get("decimals")
        if isinstance(decimals, int) and 0 <= decimals <= 4:
            text = f"{number.quantize(Decimal(1).scaleb(-decimals)):,.{decimals}f}"
        else:
            text = f"{number.normalize():,f}"
        text = text.replace(",", "’")
        unit = config.get("unit")
        return f"{text} {unit}" if isinstance(unit, str) and unit else text
    if value_type == "date":
        try:
            return date.fromisoformat(str(value.get("date_value"))).strftime("%d.%m.%Y")
        except ValueError:
            return ""
    if value_type == "choice":
        options = config.get("options") if isinstance(config.get("options"), list) else []
        return next((str(o.get("label") or "") for o in options if isinstance(o, dict) and o.get("id") == value.get("option_id")), "")
    if value_type == "boolean":
        return "x" if value.get("bool_value") is True else ""
    return ""


def downgrade() -> None:
    bind = op.get_bind()
    columns = bind.execute(
        sa.text("SELECT id, list_definition_id, key, value_type, config_json FROM public.list_column WHERE value_type = ANY(:types)"),
        {"types": list(NEW_TYPES)},
    ).all()
    for column in columns:
        config = column.config_json if isinstance(column.config_json, dict) else {}
        rows = bind.execute(
            sa.text("SELECT id, values_json -> :key AS value FROM public.list_entry WHERE list_definition_id = :list AND values_json ? :key"),
            {"key": column.key, "list": column.list_definition_id},
        ).all()
        for row in rows:
            text = _frozen_text(column.value_type, config, row.value if isinstance(row.value, dict) else {})
            if text:
                bind.execute(
                    sa.text("UPDATE public.list_entry SET values_json = jsonb_set(values_json, ARRAY[:key], CAST(:value AS jsonb)) WHERE id = :id"),
                    {"key": column.key, "value": json.dumps({"text_value": text}), "id": row.id},
                )
            else:
                bind.execute(
                    sa.text("UPDATE public.list_entry SET values_json = values_json - :key WHERE id = :id"),
                    {"key": column.key, "id": row.id},
                )
        bind.execute(sa.text("UPDATE public.list_column SET value_type = 'text' WHERE id = :id"), {"id": column.id})
    op.execute("ALTER TABLE public.list_column DROP CONSTRAINT ck_list_column_config_json")
    op.execute("ALTER TABLE public.list_column DROP CONSTRAINT ck_list_column_value_type")
    op.execute(f"ALTER TABLE public.list_column ADD CONSTRAINT ck_list_column_value_type CHECK ({_type_check(OLD_TYPES)})")  # sql-ok: feste Typnamen aus dem Code
    op.execute("ALTER TABLE public.list_column DROP COLUMN is_required")
    op.execute("ALTER TABLE public.list_column DROP COLUMN config_json")
