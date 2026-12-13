"""Protokollvorlagen-Presets für den Einrichtungs-Assistenten und die Vorlagenseite (1.11, E3).

Ein Preset legt in einem Zug (eine Transaktion) eine Sitzungsvorlage mit ihren Traktanden an:
je Traktandum eine eigene Elementdefinition (``is_library=False``, wie ein in der Vorlage neu
angelegtes Traktandum) mit genau einem Block. Titel kommen in der Vereinssprache aus
``documentPdf.json`` (``setupPresets.<preset>.*``, Sync nach ``app/documents/i18n``).

Die Blöcke tragen nur ``block_kind``/``repeat_source``; alles Weitere ergänzen die Vorgaben der
Konfigurationsmodelle (``element_config.py``) - dieselbe Normalisierung wie beim Anlegen über die
API (``ElementDefinitionService._normalize_blocks``).
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.element_types import element_type_id_for_code
from app.documents.strings import text
from app.models import CycleConfig, ElementDefinition, Template, TemplateElement
from app.services.element_definition_service import ElementDefinitionService
from app.services.template_patterns import DEFAULT_PROTOCOL_NUMBER_PATTERN, DEFAULT_TITLE_PATTERN
from app.services.tenant_locale import default_language_for


@dataclass(frozen=True)
class PresetItem:
    key: str
    element_type: str  # Code aus element_types (text, attendance, todo, event_list …)


PRESETS: dict[str, tuple[PresetItem, ...]] = {
    "leitersitzung": (
        PresetItem("attendance", "attendance"),
        PresetItem("lastMinutes", "text"),
        PresetItem("events", "event_list"),
        PresetItem("activities", "text"),
        PresetItem("todos", "todo"),
        PresetItem("misc", "text"),
    ),
    "vorstand": (
        PresetItem("attendance", "attendance"),
        PresetItem("lastMinutes", "text"),
        PresetItem("announcements", "text"),
        PresetItem("finances", "text"),
        PresetItem("business", "text"),
        PresetItem("todos", "todo"),
        PresetItem("events", "event_list"),
        PresetItem("misc", "text"),
    ),
    "gv": (
        PresetItem("welcome", "text"),
        PresetItem("attendance", "attendance"),
        PresetItem("scrutineers", "text"),
        PresetItem("lastMinutes", "text"),
        PresetItem("annualReport", "text"),
        PresetItem("accounts", "text"),
        PresetItem("budget", "text"),
        PresetItem("elections", "text"),
        PresetItem("motions", "text"),
        PresetItem("misc", "text"),
    ),
    "leer": (),
}

_element_definitions = ElementDefinitionService()


def preset_name(preset: str, language: str) -> str:
    return text(language, f"setupPresets.{preset}.name")


def create_from_preset(
    db: Session,
    preset: str,
    *,
    tenant_id: int,
    created_by: int | None,
    name: str | None = None,
    cycle_config_id: int | None = None,
) -> Template:
    """Legt die Vorlage samt Traktanden an und committet einmal. ``cycle_config_id`` (intern,
    bereits auf den Mandanten geprüft) oder ohne Angabe der Hauptzyklus des Mandanten."""
    items = PRESETS.get(preset)
    if items is None:
        raise ValueError("Unknown preset")
    language = default_language_for(db, tenant_id)
    if cycle_config_id is None:
        cycle_config_id = db.scalar(
            select(CycleConfig.id).where(CycleConfig.tenant_id == tenant_id, CycleConfig.is_primary.is_(True))
        )
    template = Template(
        tenant_id=tenant_id,
        name=(name or "").strip() or preset_name(preset, language),
        cycle_config_id=cycle_config_id,
        protocol_number_pattern=DEFAULT_PROTOCOL_NUMBER_PATTERN,
        title_pattern=DEFAULT_TITLE_PATTERN,
        created_by=created_by,
        status="active",
        version=1,
    )
    db.add(template)
    db.flush()
    for index, item in enumerate(items, start=1):
        title = text(language, f"setupPresets.items.{item.key}")
        type_id = element_type_id_for_code(item.element_type)
        if type_id is None:  # pragma: no cover - Codes oben sind fest
            raise ValueError("Unknown element type")
        blocks = _element_definitions._normalize_blocks(
            db,
            [{
                "id": 1, "title": "", "block_title": "", "description": "", "default_content": "",
                "element_type_id": type_id, "sort_index": 1,
                "configuration_json": {"block_kind": item.element_type, "repeat_source": "none"},
            }],
            tenant_id=tenant_id,
        )
        definition = ElementDefinition(
            tenant_id=tenant_id,
            element_type_id=1,
            render_type_id=2,
            title=title,
            display_title=title,
            is_editable=False,
            allows_multiple_values=False,
            export_visible=True,
            configuration_json={"blocks": blocks},
            is_active=True,
            is_library=False,
        )
        db.add(definition)
        db.flush()
        db.add(TemplateElement(
            template_id=template.id,
            element_definition_id=definition.id,
            sort_index=index * 10,
            section_name=title,
            section_order=index * 10,
            is_required=False,
            is_visible=True,
            export_visible=True,
            configuration_json={},
        ))
    db.commit()
    db.refresh(template)
    return template
