"""API-Schemas der logischen Dokumente (siehe app/services/document_read_service.py)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

DocumentStatus = Literal["processing", "ready", "partial", "failed"]
JobStatus = Literal["queued", "running", "done", "failed", "blocked", "none"]


class DocumentJobState(BaseModel):
    status: JobStatus
    # Fachliches Ergebnis (converted, already_pdf, unsupported, extracted, ocr_required, ...).
    result: str | None = None
    attempts: int = 0


class DocumentFileRead(BaseModel):
    name: str
    mime_type: str | None
    size_bytes: int | None
    url: str
    download_url: str


class DocumentExtractionRead(BaseModel):
    status: str
    parser: str | None
    parser_version: str | None
    schema_version: int
    page_count: int | None
    char_count: int | None
    ocr_applied: bool
    warnings: list[str]
    # Nur ein Code/Fehlertyp, nie Dokumentinhalt.
    error: str | None
    text_url: str | None


class DocumentVersionRead(BaseModel):
    id: uuid.UUID
    version_number: int
    label: str | None
    created_at: datetime
    is_current: bool
    original: DocumentFileRead | None
    pdf: DocumentFileRead | None
    # Bild der ersten PDF-Seite (Vorschau im Dateien-Tab).
    preview: DocumentFileRead | None = None
    pdf_job: DocumentJobState
    extract_job: DocumentJobState
    extraction: DocumentExtractionRead | None
    # Wer die Version hochgeladen hat (Anzeigename im Mandanten); None bei anonymen Abgaben.
    created_by_name: str | None = None


class DocumentSummary(BaseModel):
    """Kurzform für den Dateien-Tab (FileOverviewItem.document)."""

    id: uuid.UUID
    status: DocumentStatus
    # Nur während der Verarbeitung: Virenprüfung, PDF-Ansicht oder Textextraktion.
    processing_stage: Literal["scan", "pdf", "text"] | None = None
    pdf_status: JobStatus
    extraction_status: str | None
    # Grund, warum der Text nicht lesbar ist (feste Codes aus EXTRACTION_REASONS, 1.19 Design Nr. 85);
    # nie ein freier Fehlertext.
    extraction_reason: str | None = None
    pdf_url: str | None
    pdf_download_url: str | None
    preview_url: str | None = None
    version_count: int
    current_version_number: int | None
    current_version_label: str | None
    detail_url: str
    # Export in einer anderen Sicht bzw. mit Daten, die diese Person nicht sehen darf (z. B. das
    # Auto-PDF mit allen Bussen): Datei-URLs leer, die Oberfläche erklärt das (1.12.2)
    view_restricted: bool = False


class DocumentDetail(BaseModel):
    id: uuid.UUID
    display_name: str
    source_kind: Literal["upload", "protocol_export"]
    status: DocumentStatus
    created_at: datetime
    updated_at: datetime
    current_version_id: uuid.UUID | None
    versions: list[DocumentVersionRead]
    can_reprocess: bool
    # Aktuelle Version für diese Person nicht sichtbar (Protokollexport einer anderen Sicht,
    # version_view_allowed): keine Versionen, die Oberfläche erklärt das statt «fehlgeschlagen» (1.12.2)
    view_restricted: bool = False


class DocumentText(BaseModel):
    format: Literal["plain", "markdown", "json"]
    status: str
    text: str | None = None
    content: dict | None = None


class DocumentReprocessResult(BaseModel):
    requeued: int


class DocumentCropRead(BaseModel):
    """Zuschnitt-Vorschlag eines Bildes mit Texterkennung (1.19 B+, document_crop_service)."""

    status: Literal["proposed", "accepted", "rejected", "adjusted"]
    # Ecken im Uhrzeigersinn ab oben links, relativ zur (gedrehten) Bildgrösse 0..1
    corners: list[list[float]] | None = None
    confidence: float | None = None
    preview_url: str | None = None
    # Neuer Text wird gerade gelesen (nach Anpassen/Verwerfen)
    processing: bool = False


class DocumentCropDecision(BaseModel):
    action: Literal["accept", "reject", "adjust"]
    corners: list[Annotated[list[Annotated[float, Field(ge=0, le=1)]], Field(min_length=2, max_length=2)]] | None = Field(
        default=None, min_length=4, max_length=4
    )
