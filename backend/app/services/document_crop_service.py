"""Zuschnitt-Vorschlag für Beleg-/Dokumentbilder (hocX 1.19, Paket B+).

Der document-worker erkennt beim Bild-OCR den Rand (``documents/parsers/image.py``, OpenCV im
Sandbox-Kindprozess), entzerrt und schneidet zu und liest den Text aus dem Zuschnitt. Das ist nur
ein **Vorschlag**: das Original bleibt unverändert, das Bild des Zuschnitts ist eine erzeugte Datei
(Rolle ``preview``). Die Person kann ihn übernehmen, die Ecken anpassen oder ihn verwerfen; Anpassen
und Verwerfen lesen den Text neu (Extraktionsauftrag mit Vorrang 0).

Zustand in ``document_extraction.crop`` (Migration 1970)::

    {"status": "proposed|accepted|rejected|adjusted", "detected": {...} | null,
     "applied": [[x, y] x4] | null, "decided_at": "..." | null}
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.document_entities import JOB_KIND_EXTRACT, Document, DocumentExtraction, DocumentVersion
from app.services import document_service

DECIDED = ("accepted", "rejected", "adjusted")


def crop_mode(previous: dict[str, Any] | None):
    """Vorgabe für die Aufbereitung: verworfen -> ganzes Bild, angepasst -> diese Ecken, sonst Erkennung."""
    status = (previous or {}).get("status")
    if status == "rejected":
        return "none"
    if status == "adjusted" and (previous or {}).get("applied"):
        return previous["applied"]
    return "auto"


def next_state(previous: dict[str, Any] | None, *, detected: dict | None, applied: list | None) -> dict[str, Any] | None:
    """Zustand nach einem Lauf: eine Entscheidung der Person bleibt stehen; ohne Entscheidung und ohne
    erkannten Rand gibt es keinen Vorschlag (None)."""
    status = (previous or {}).get("status")
    if status in DECIDED:
        return {**previous, "detected": detected, "applied": applied}
    if applied is None:
        return None
    return {"status": "proposed", "detected": detected, "applied": applied, "decided_at": None}


def extraction_for(db: Session, document: Document) -> DocumentExtraction | None:
    if document.current_version_id is None:
        return None
    return db.scalar(select(DocumentExtraction).where(DocumentExtraction.document_version_id == document.current_version_id))


class CropDecisionError(ValueError):
    """Kein Vorschlag vorhanden bzw. ungültige Ecken (ValueError-Konvention: kein Fehlerprotokoll)."""


def decide(db: Session, document: Document, action: str, corners: list[list[float]] | None = None) -> dict[str, Any]:
    """``accept`` | ``reject`` | ``adjust`` (mit vier Ecken). Flusht, committet nicht."""
    from app.services.documents.parsers.image import order_corners, valid_corners

    from app.models.document_entities import DocumentJob
    from app.services import document_read_service
    from app.services.documents import formats

    extraction = extraction_for(db, document)
    original = document_read_service.original_of(db, document.current_version_id) if document.current_version_id else None
    # Nur Bilder mit Texterkennung haben einen Zuschnitt - sonst wie «kein Vorschlag» (Security-Review B+, M1)
    if extraction is None or original is None or not formats.is_ocr_image_mime(original.mime_type):
        raise CropDecisionError("no_proposal")
    state = dict(extraction.crop) if extraction.crop else None
    if state is None and action != "adjust":
        raise CropDecisionError("no_proposal")
    running = db.scalar(select(DocumentJob.id).where(
        DocumentJob.document_version_id == document.current_version_id, DocumentJob.kind == JOB_KIND_EXTRACT,
        DocumentJob.status == "running",
    ))
    if running is not None:
        # Der laufende Auftrag schriebe sonst seinen alten Stand über die Entscheidung (L3)
        raise CropDecisionError("busy")
    state = state or {"detected": None, "applied": None}
    state["decided_at"] = datetime.now(UTC).isoformat()
    version = db.get(DocumentVersion, document.current_version_id)
    if action == "accept":
        state["status"] = "accepted"
    elif action == "reject":
        state["status"] = "rejected"
        # Bild des Zuschnitts entfernen, Text aus dem ganzen Bild neu lesen
        document_service.remove_generated_files(db, version.id)
        document_service.enqueue_job(db, version, JOB_KIND_EXTRACT, tenant_id=document.tenant_id, reset=True)
    elif action == "adjust":
        ordered = order_corners(corners) if corners is not None and len(corners) == 4 else None
        # Erst ordnen, dann prüfen: bei 45° gedrehten Vierecken liefert das Ordnen sonst Doppelpunkte (L4)
        if ordered is None or not valid_corners(corners) or not valid_corners(ordered):
            raise CropDecisionError("invalid_corners")
        state["status"] = "adjusted"
        state["applied"] = [[round(x, 4), round(y, 4)] for x, y in ordered]
        document_service.enqueue_job(db, version, JOB_KIND_EXTRACT, tenant_id=document.tenant_id, reset=True)
    else:
        raise CropDecisionError("unknown_action")
    extraction.crop = state
    db.flush()
    return state
