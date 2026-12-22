"""Welche Dateien sind Dokumente, was lässt sich konvertieren, womit wird extrahiert.

Grundlage ist ausschliesslich stored_file.mime_type: alle Uploadwege leiten ihn serverseitig aus
den Magic Bytes und einer festen Endungsliste ab (upload_pipeline._sniff_document_mime,
abgabebox-backend routes/public.py::_EXTENSION_MIME_MAP) und vertrauen nie dem Client.

Bewusst keine Dokumente: Bilder, Videos, ZIP-Archive und Apple-iWork-Dateien (Pages/Keynote/
Numbers - LibreOffice liest nur ältere Varianten zuverlässig). Sie bleiben normale Dateien ohne
Dokumentebene, damit sie nie wie Textdokumente verarbeitet werden.

Ausnahme seit 1.19 (Paket B, Texterkennung): Bilder aus Dateien-/Abgabe-Uploads (nie die
Foto-Galerie, siehe ``document_service.register_upload(include_images=True)``) bekommen eine
Dokumentebene nur für die Textschicht - Parser ``image`` (Aufbereitung im Sandbox-Kindprozess,
danach Tesseract), keine PDF-Darstellung.
"""

from __future__ import annotations

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOC = "application/msword"
ODT = "application/vnd.oasis.opendocument.text"
RTF = "application/rtf"
TXT = "text/plain"
MD = "text/markdown"
CSV = "text/csv"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
XLS = "application/vnd.ms-excel"
ODS = "application/vnd.oasis.opendocument.spreadsheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
PPT = "application/vnd.ms-powerpoint"
ODP = "application/vnd.oasis.opendocument.presentation"

TEXT_MIMES = frozenset({TXT, MD, CSV})

# MIME -> Dateiendung für die Konvertierung (LibreOffice wählt den Importfilter nach Endung).
CONVERTIBLE_TO_PDF: dict[str, str] = {
    DOCX: ".docx",
    DOC: ".doc",
    ODT: ".odt",
    RTF: ".rtf",
    TXT: ".txt",
    MD: ".txt",
    CSV: ".csv",
    XLSX: ".xlsx",
    XLS: ".xls",
    ODS: ".ods",
    PPTX: ".pptx",
    PPT: ".ppt",
    ODP: ".odp",
}

# MIME -> Parser der Textextraktion (Name = Modul in app.services.documents.parsers).
EXTRACTION_PARSERS: dict[str, str] = {
    PDF: "pdf",
    DOCX: "docx",
    DOC: "doc",
    ODT: "odt",
    RTF: "rtf",
    TXT: "text",
    MD: "markdown",
    CSV: "csv",
    XLSX: "xlsx",
}

DOCUMENT_MIMES = frozenset({PDF, *CONVERTIBLE_TO_PDF, *EXTRACTION_PARSERS})

# Bilder mit Texterkennung (1.19): Typen, die ingest_file/die Abgabebox serverseitig erkennt.
# HEIC/HEIF dekodiert der Sandbox-Kindprozess (pillow-heif) vor der Erkennung.
OCR_IMAGE_MIMES = frozenset({"image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"})


def is_document_mime(mime_type: str | None) -> bool:
    return mime_type in DOCUMENT_MIMES


def needs_conversion(mime_type: str | None) -> bool:
    return mime_type in CONVERTIBLE_TO_PDF


def is_ocr_image_mime(mime_type: str | None) -> bool:
    return mime_type in OCR_IMAGE_MIMES


def extraction_parser(mime_type: str | None) -> str | None:
    if mime_type in OCR_IMAGE_MIMES:
        return "image"
    return EXTRACTION_PARSERS.get(mime_type or "")
