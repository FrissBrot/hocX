"""Design Nr. 85 (1.19): «nicht lesbar» im Dateien-Tab nennt nur feste Gründe, nie freie Fehlertexte."""

from app.models.document_entities import DocumentExtraction
from app.services.document_read_service import extraction_reason


def _extraction(status: str, error: str | None) -> DocumentExtraction:
    return DocumentExtraction(status=status, error=error)


def test_known_reason_for_unreadable_text() -> None:
    assert extraction_reason(_extraction("ocr_required", "too_many_pages_for_ocr")) == "too_many_pages_for_ocr"
    assert extraction_reason(_extraction("ocr_required", "image_too_large_for_ocr")) == "image_too_large_for_ocr"
    assert extraction_reason(_extraction("failed", "input_too_large")) == "input_too_large"


def test_free_error_text_stays_internal() -> None:
    assert extraction_reason(_extraction("failed", "Traceback: /srv/secret/path")) is None


def test_no_reason_without_problem() -> None:
    assert extraction_reason(None) is None
    assert extraction_reason(_extraction("ready", "too_many_pages_for_ocr")) is None
    assert extraction_reason(_extraction("empty", None)) is None
