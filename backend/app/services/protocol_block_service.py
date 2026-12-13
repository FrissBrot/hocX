"""Blöcke im Protokoll-Editor (hocX 1.16, Design «Blöcke im Protokoll-Editor»).

Im Editor lassen sich Blöcke hinzufügen, löschen, sortieren und einstellen. Das ändert nur das
Protokoll, nie die Vorlage:

- ``origin = 'protocol'``: im Editor angelegt. Nur solche Blöcke lassen sich löschen; der
  Vorlagen-Abgleich behält sie, beim Abschliessen lassen sie sich in die Vorlage übernehmen
  (Abweichung ``block_added``, protocol_agenda_service).
- Vorlagen-Blöcke (``origin = 'template'``) lassen sich anpassen (Titel, im PDF, Einstellungen).
  Beim ersten Anpassen merkt sich der Block den Stand der Vorlage (``template_config_snapshot``)
  und gilt als angepasst (``config_customized``): der Abgleich überschreibt ihn nicht,
  «Auf Vorlage zurücksetzen» stellt den Stand wieder her, beim Abschliessen lässt sich die
  Anpassung übernehmen (Abweichung ``block_config``).

Einstellbar sind nur die Schlüssel aus ``SETTINGS_KEYS`` (Whitelist je Typ); Inhalte (Texte,
Pendenzen, Bilder, Listen-Momentaufnahmen) bleiben bei Zurücksetzen und Abgleich unangetastet.
Mandanten-, Rechte- und Statusprüfung machen die Routen; alle Schreibwege sperren die Zeilen bis
zum Commit.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.element_types import element_type_code, element_type_id_for_code, render_type_id
from app.documents.locking import lock_row
from app.models import Protocol, ProtocolElement, ProtocolElementBlock, ProtocolText
from app.services.element_config import EventDisplayMixin, EventFilterConfig

# Typen, die im Editor neu entstehen können (erster Schnitt; «Termin verknüpfen» und «Liste
# anzeigen» folgen). Aufzählung bleibt Teil des Textblocks.
EDITOR_BLOCK_TYPES: tuple[str, ...] = ("text", "todo", "image", "event_list")
# Typen mit Einstellungen im Editor (alle anderen: nur ein-/ausblenden und «Im PDF ausgeben»)
EDITOR_SETTINGS_TYPES: frozenset[str] = frozenset(EDITOR_BLOCK_TYPES)

# Anzeige-Schalter der Terminliste (Spalten, vergangene grau, abgesagte …)
EVENT_DISPLAY_KEYS: tuple[str, ...] = tuple(EventDisplayMixin.model_fields)

TITLE_MAX_LENGTH = 200
# Obergrenze Blöcke je Traktandum (Security-Review 1.16: kein unbegrenztes Wachstum)
MAX_BLOCKS_PER_ELEMENT = 200
_PARKED_SORT_INDEX = 1_000_000

# Einstellungs-Schlüssel der Konfiguration je Typ (alles andere ist Inhalt oder Vorlagensache)
_COMMON_SETTINGS = ("title_as_subtitle",)
SETTINGS_KEYS: dict[str, tuple[str, ...]] = {
    "text": _COMMON_SETTINGS,
    "image": _COMMON_SETTINGS,
    "todo": _COMMON_SETTINGS + ("todo_due_tag_filter",),
    "event_list": _COMMON_SETTINGS + ("event_filter",) + EVENT_DISPLAY_KEYS,
}


class BlockError(ValueError):
    """Erwartete, kuratierte Ablehnung (Route übersetzt den Code in 400/404/409/422)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class BlockOrderConflict(Exception):
    """Reihenfolge des Clients veraltet (409 order_conflict mit aktueller Reihenfolge)."""

    def __init__(self, current: list[uuid.UUID]) -> None:
        super().__init__("order_conflict")
        self.current = current


def settings_keys(code: str | None) -> tuple[str, ...]:
    return SETTINGS_KEYS.get(code or "", _COMMON_SETTINGS)


def clean_block_title(value: str | None) -> str:
    """Blocktitel: leer erlaubt (= ohne Überschrift), sonst getrimmt und begrenzt."""
    title = " ".join((value or "").split())
    if len(title) > TITLE_MAX_LENGTH:
        raise BlockError("title_too_long", f"Der Titel darf höchstens {TITLE_MAX_LENGTH} Zeichen lang sein")
    return title


def element_blocks(db: Session, element_id: int) -> list[ProtocolElementBlock]:
    return list(db.scalars(
        select(ProtocolElementBlock)
        .where(ProtocolElementBlock.protocol_element_id == element_id)
        .order_by(ProtocolElementBlock.sort_index.asc(), ProtocolElementBlock.id.asc())
    ))


def resequence_blocks(db: Session, blocks: list[ProtocolElementBlock]) -> None:
    """Blöcke eines Traktandums in dieser Reihenfolge auf 10, 20, … setzen
    (uq_protocol_element_block_sort: erst parken, dann neu nummerieren)."""
    for position, block in enumerate(blocks):
        block.sort_index = _PARKED_SORT_INDEX + position
    db.flush()
    for position, block in enumerate(blocks):
        block.sort_index = (position + 1) * 10
        block.render_order = block.sort_index
    db.flush()


def default_config(code: str) -> dict[str, Any]:
    """Konfiguration eines neuen Blocks (Standards wie ein neuer Baustein in der Vorlage)."""
    config: dict[str, Any] = {"title_as_subtitle": True}
    if code == "text":
        config["default_content"] = ""
    elif code == "todo":
        config["todo_due_tag_filter"] = ""
    elif code == "event_list":
        # Kommende Termine der nächsten 45 Tage, wie im Design («Nächste Termine»)
        config["event_filter"] = EventFilterConfig(range={"mode": "window", "start_days": 0, "end_days": 45}).model_dump()
        config.update({
            "event_gray_past": True, "event_show_date": True, "event_show_tag": True, "event_show_title": True,
            "event_show_description": False, "event_show_location": True,
        })
    return config


def template_state(block: ProtocolElementBlock) -> dict[str, Any]:
    """Was «Auf Vorlage zurücksetzen» wiederherstellt (Titel, im PDF, Einstellungen)."""
    code = element_type_code(block.element_type_id)
    config = block.configuration_snapshot_json or {}
    return {
        "title_snapshot": block.title_snapshot,
        "display_title_snapshot": block.display_title_snapshot,
        "block_title_snapshot": block.block_title_snapshot,
        "export_visible": block.export_visible_snapshot,
        "config": {key: config[key] for key in settings_keys(code) if key in config},
    }


class ProtocolBlockService:
    # ── Anlegen, löschen, sortieren ────────────────────────────────────────────────────────────

    def create_block(
        self, db: Session, protocol: Protocol, element: ProtocolElement, *, code: str, title: str | None,
        after_block_id: int | None,
    ) -> ProtocolElementBlock:
        """Neuer Block nur in diesem Protokoll. after_block_id (intern, als Block dieses Traktandums
        geprüft) = Vorgänger; None = am Ende."""
        if code not in EDITOR_BLOCK_TYPES:
            raise BlockError("block_type_not_allowed", "Dieser Blocktyp lässt sich nur in der Vorlage anlegen")
        if element.origin == "session":
            raise BlockError("session_element_fixed", "Die Sitzungsnotizen haben keine weiteren Blöcke")
        clean = clean_block_title(title)
        type_id = element_type_id_for_code(code)
        if type_id is None:
            raise BlockError("block_type_missing", "Blocktyp ist nicht konfiguriert")
        lock_row(db, protocol)
        blocks = element_blocks(db, element.id)
        if len(blocks) >= MAX_BLOCKS_PER_ELEMENT:
            raise BlockError("too_many_blocks", "Dieses Traktandum hat schon sehr viele Blöcke")
        if after_block_id is not None:
            anchor = next((block for block in blocks if block.id == after_block_id), None)
            if anchor is None:
                raise BlockError("anchor_not_found", "Protocol element block not found")
            position = blocks.index(anchor) + 1
        else:
            position = len(blocks)
        block = ProtocolElementBlock(
            protocol_element_id=element.id,
            template_element_block_id=None,
            element_definition_id=None,
            element_type_id=type_id,
            render_type_id=render_type_id(type_id),
            title_snapshot=clean,
            display_title_snapshot=None,
            block_title_snapshot=clean or None,
            is_editable_snapshot=True,
            allows_multiple_values_snapshot=False,
            sort_index=_PARKED_SORT_INDEX * 2,
            render_order=_PARKED_SORT_INDEX * 2,
            is_required_snapshot=False,
            is_visible_snapshot=True,
            export_visible_snapshot=True,
            configuration_snapshot_json=default_config(code),
            origin="protocol",
        )
        db.add(block)
        db.flush()
        if code == "text":
            db.add(ProtocolText(protocol_element_block_id=block.id, content=""))
        blocks.insert(position, block)
        resequence_blocks(db, blocks)
        return block

    def ensure_deletable(self, block: ProtocolElementBlock) -> None:
        """Löschen nur bei Blöcken aus dem Protokoll - und wie bisher bei Termin-Blöcken einer
        Wiederholung «Pro Termin» (Vertagen/Entfernen in der Terminkarte)."""
        config = block.configuration_snapshot_json or {}
        if config.get("repeat_source_type") == "event" and config.get("repeat_source_id") is not None:
            return
        if block.origin != "protocol":
            raise BlockError("template_block", "Blöcke aus der Vorlage lassen sich nur ausblenden")

    def reorder(
        self, db: Session, protocol: Protocol, element: ProtocolElement, *,
        block_ids: list[uuid.UUID], expected_block_ids: list[uuid.UUID],
    ) -> list[ProtocolElementBlock]:
        if len(set(block_ids)) != len(block_ids):
            raise BlockError("duplicate_ids", "Ein Block kommt mehrfach vor")
        lock_row(db, protocol)
        blocks = element_blocks(db, element.id)
        current = [block.public_id for block in blocks]
        if list(expected_block_ids) != current or set(block_ids) != set(current):
            raise BlockOrderConflict(current)
        by_public_id = {block.public_id: block for block in blocks}
        ordered = [by_public_id[public_id] for public_id in block_ids]
        if ordered != blocks:
            resequence_blocks(db, ordered)
        return ordered

    # ── Einstellen, Anpassung merken, zurücksetzen ─────────────────────────────────────────────

    def mark_customized(self, block: ProtocolElementBlock) -> None:
        """Vor einer Änderung an einem Vorlagen-Block aufrufen: merkt beim ersten Mal den Stand
        der Vorlage. Blöcke aus dem Protokoll haben keinen Vorlagenstand."""
        if block.origin != "template":
            return
        if not block.config_customized or block.template_config_snapshot is None:
            block.template_config_snapshot = template_state(block)
        block.config_customized = True

    def apply_settings(self, db: Session, block: ProtocolElementBlock, values: dict[str, Any]) -> bool:
        """Whitelist-Einstellungen setzen (bereits validiert). Gibt zurück, ob sich etwas änderte."""
        code = element_type_code(block.element_type_id)
        if code not in EDITOR_SETTINGS_TYPES:
            allowed_here = {"export_visible"}
        else:
            allowed_here = {"block_title", "export_visible"} | set(settings_keys(code))
        unknown = set(values) - allowed_here
        if unknown:
            raise BlockError("setting_not_allowed", f"Nicht im Editor einstellbar: {', '.join(sorted(unknown))}")
        before = template_state(block)
        config = dict(block.configuration_snapshot_json or {})
        new_title = before["title_snapshot"], before["display_title_snapshot"], before["block_title_snapshot"]
        if "block_title" in values:
            title = clean_block_title(values["block_title"])
            new_title = (title, None, title or None)
        export_visible = values.get("export_visible", block.export_visible_snapshot)
        for key in settings_keys(code):
            if key in values:
                config[key] = values[key]
        changed = (
            new_title != (before["title_snapshot"], before["display_title_snapshot"], before["block_title_snapshot"])
            or export_visible != block.export_visible_snapshot
            or config != (block.configuration_snapshot_json or {})
        )
        if not changed:
            return False
        self.mark_customized(block)
        block.title_snapshot, block.display_title_snapshot, block.block_title_snapshot = new_title
        block.export_visible_snapshot = bool(export_visible)
        block.configuration_snapshot_json = config
        db.add(block)
        db.flush()
        return True

    def reset_to_template(self, db: Session, block: ProtocolElementBlock) -> None:
        if block.origin != "template" or not block.config_customized or not block.template_config_snapshot:
            raise BlockError("not_customized", "Der Block entspricht der Vorlage")
        snapshot = block.template_config_snapshot
        code = element_type_code(block.element_type_id)
        config = dict(block.configuration_snapshot_json or {})
        stored = snapshot.get("config") or {}
        for key in settings_keys(code):
            if key in stored:
                config[key] = stored[key]
            else:
                config.pop(key, None)
        block.title_snapshot = snapshot.get("title_snapshot") or ""
        block.display_title_snapshot = snapshot.get("display_title_snapshot")
        block.block_title_snapshot = snapshot.get("block_title_snapshot")
        block.export_visible_snapshot = bool(snapshot.get("export_visible", True))
        block.configuration_snapshot_json = config
        block.config_customized = False
        block.template_config_snapshot = None
        db.add(block)
        db.flush()

    # ── Vorlagen-Abgleich ───────────────────────────────────────────────────────────────────────

    def keep_customization(self, old: ProtocolElementBlock, before: dict[str, Any]) -> None:
        """Nach dem Zusammenführen mit der frischen Vorlage (ProtocolService._merge_synced_block):
        angepasster Block behält Titel, im PDF und Einstellungen; der gemerkte Vorlagenstand folgt
        der aktuellen Vorlage (damit «zurücksetzen» den neuen Stand bringt)."""
        if not old.config_customized:
            return
        old.template_config_snapshot = template_state(old)
        code = element_type_code(old.element_type_id)
        config = dict(old.configuration_snapshot_json or {})
        for key in settings_keys(code):
            if key in before["config"]:
                config[key] = before["config"][key]
            else:
                config.pop(key, None)
        old.title_snapshot = before["title_snapshot"]
        old.display_title_snapshot = before["display_title_snapshot"]
        old.block_title_snapshot = before["block_title_snapshot"]
        old.export_visible_snapshot = before["export_visible"]
        old.configuration_snapshot_json = config

    @staticmethod
    def definition_block(block: ProtocolElementBlock, *, block_id: int) -> dict[str, Any]:
        """Baustein-Block (ElementDefinition.configuration_json["blocks"]) aus einem Protokollblock:
        nur Titel und Einstellungen, keine Inhalte und kein konkreter Termin."""
        code = element_type_code(block.element_type_id)
        config = block.configuration_snapshot_json or {}
        settings = {key: config[key] for key in settings_keys(code) if key in config and key != "title_as_subtitle"}
        return {
            "id": block_id,
            "title": block.title_snapshot or "",
            "description": None,
            "block_title": block.block_title_snapshot or None,
            "default_content": "",
            "copy_from_last_protocol": False,
            "title_as_subtitle": config.get("title_as_subtitle", True) is not False,
            "element_type_id": block.element_type_id,
            "render_type_id": block.render_type_id,
            "is_editable": True,
            "allows_multiple_values": False,
            "export_visible": block.export_visible_snapshot,
            "is_visible": True,
            "sort_index": block_id,
            "render_order": block_id,
            "configuration_json": settings,
        }
