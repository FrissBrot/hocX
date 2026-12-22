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

    extraction = extraction_for(db, document)
    state = dict(extraction.crop) if extraction is not None and extraction.crop else None
    if extraction is None or (state is None and action != "adjust"):
        raise CropDecisionError("no_proposal")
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
        if corners is None or not valid_corners(corners):
            raise CropDecisionError("invalid_corners")
        state["status"] = "adjusted"
        state["applied"] = [[round(x, 4), round(y, 4)] for x, y in order_corners(corners)]
        document_service.enqueue_job(db, version, JOB_KIND_EXTRACT, tenant_id=document.tenant_id, reset=True)
    else:
        raise CropDecisionError("unknown_action")
    extraction.crop = state
    db.flush()
    return state
