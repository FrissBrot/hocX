"""Altbestand des entfernten Word-Imports (hocX 1.17, Migration 1650_remove_word_import).

Originale eines Protokolls sind seitdem Anhänge dieses Protokolls in einem eigenen Abschnitt
«Word-Original» (Herkunft ``import``, Bild-Baustein mit ``protocol_image``, nie im Export).
Claude-Connector und Assistent bekommen sie nie (``attachment_file_ids``) - wie vorher, als die Quelle «Word-Importe»
nur ausdrücklich wählbar war (Nutzerentscheid: der Kreis der Berechtigten erweitert sich nie).
Originale ohne Protokoll sind vertrauliche Ablage-Dokumente mit dem Tag «Word-Import».
"""
from __future__ import annotations

from sqlalchemy import and_, select

# Gleiche Werte wie Migration 1650_remove_word_import (Migrationen importieren keinen App-Code)
SECTION = "Word-Original"
TAG = "Word-Import"


def section_clause(element):
    """Abschnitt «Word-Original» eines Protokolls (ProtocolElement oder Alias)."""
    return and_(element.origin == "import", element.template_element_id.is_(None), element.section_name_snapshot == SECTION)


def attachment_file_ids():
    """stored_file-IDs der als Protokollanhang übernommenen Word-Originale - für den Ausschluss
    gegenüber Claude. Unveränderliches Merkmal (Security-Review 1.17): Protokollanhänge, die kein
    Foto/Video sind. Der normale Upload in einen Bild-Baustein nimmt nur Bilder an; Dokumente kommen
    dort nur aus dem früheren Word-Import (Migration 1650, Archiv-Import). Zusätzlich der Abschnitt
    «Word-Original», falls dort doch ein Bild liegt."""
    from sqlalchemy import or_

    from app.models import ProtocolElement, ProtocolElementBlock, ProtocolImage, StoredFile
    from app.services.media_kind import not_gallery_media_sql

    return (
        select(ProtocolImage.stored_file_id)
        .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolImage.protocol_element_block_id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .join(StoredFile, StoredFile.id == ProtocolImage.stored_file_id)
        .where(or_(section_clause(ProtocolElement), not_gallery_media_sql(StoredFile.mime_type)))
    )
