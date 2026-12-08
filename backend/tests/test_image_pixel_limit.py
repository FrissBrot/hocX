"""Security-Audit 2026-11-28, M3/C-02: einheitliches Pixel-Limit vor jeder Bilddekodierung.

Ein einfarbiges PNG mit 81 MP ist wenige KB gross, dekodiert aber mehrere hundert MB. Über dem
Limit (80 MP) wird nicht dekodiert: pHash/Vorschaubild/Qualitätswerte fehlen (die Datei wird trotzdem
gespeichert), im Dokument erscheint das Bild als «fehlt», HEIC wird nicht umgewandelt.
"""
import io

import pytest
from PIL import Image

from app.core import image_limits
from app.documents import context as document_context
from app.services import photo_quality, upload_pipeline


def _bomb_png(width: int = 9000, height: int = 9000) -> bytes:
    buffer = io.BytesIO()
    Image.new("1", (width, height), 0).save(buffer, format="PNG")
    return buffer.getvalue()


BOMB = _bomb_png()


@pytest.fixture
def no_decode(monkeypatch):
    decoded: list[bool] = []
    original_load = Image.Image.load

    def spy(self, *args, **kwargs):
        decoded.append(True)
        return original_load(self, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "load", spy)
    return decoded


def test_process_wide_pillow_limit_is_the_unified_value():
    assert Image.MAX_IMAGE_PIXELS == image_limits.IMAGE_PIXEL_LIMIT


def test_upload_pipeline_skips_phash_and_thumbnail(no_decode):
    content = BOMB
    assert len(content) < 1_000_000
    assert upload_pipeline._compute_perceptual_hash(content, "image/png") is None
    assert upload_pipeline.generate_thumbnail_bytes(content) is None
    assert photo_quality.compute_quality_scores(content) == (None, None)
    assert no_decode == []


def test_document_image_over_the_limit_is_not_decoded(no_decode):
    from app.parser.client import ParserRejected

    # Dekodiert wird im Parser-Dienst (C-06): über dem Limit lehnt er ab, ohne zu dekodieren
    with pytest.raises(ParserRejected) as excinfo:
        document_context._normalize_image(BOMB)
    assert excinfo.value.code == "too_large"
    assert no_decode == []


def test_images_below_the_limit_still_work():
    buffer = io.BytesIO()
    Image.new("RGB", (1200, 800), (20, 120, 200)).save(buffer, format="PNG")
    content = buffer.getvalue()
    assert upload_pipeline._compute_perceptual_hash(content, "image/png") is not None
    assert upload_pipeline.generate_thumbnail_bytes(content) is not None


def test_limit_helper():
    assert not image_limits.exceeds_pixel_limit(8000, 6000)  # 48 MP
    assert image_limits.exceeds_pixel_limit(9000, 9000)
