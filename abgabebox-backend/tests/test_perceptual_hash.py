"""Duplicate-check helpers added to routes/public.py for the tenant-wide image-similarity
warning. No DB fixture exists anywhere in this test suite yet (see test_upload_size_limits.py's
docstring) - list_checksums_for_element/list_assignment_image_hashes in repository.py are simple,
directly-mirrored SQLAlchemy Core selects following the exact join pattern already used (and
covered) by count_files_by_element, so this file focuses on the actually new logic: the
perceptual-hash computation and comparison, which is pure and needs no DB."""
from __future__ import annotations

import io

from PIL import Image, ImageDraw

from app.routes.public import _compute_perceptual_hash, _has_close_perceptual_match


def _png_bytes(color: tuple[int, int, int], size: tuple[int, int] = (64, 64)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color=color).save(buffer, format="PNG")
    return buffer.getvalue()


def _circle_png_bytes(size: tuple[int, int], cx: int, cy: int, r: int) -> bytes:
    """A flat-color image is a degenerate case for pHash (DCT of a constant image is always
    the same hash regardless of hue) - draw an actual shape so perceptual similarity/difference
    is meaningful."""
    image = Image.new("RGB", size, (20, 20, 20))
    ImageDraw.Draw(image).ellipse([cx - r, cy - r, cx + r, cy + r], fill=(220, 180, 60))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_compute_perceptual_hash_returns_none_for_non_image_mime():
    assert _compute_perceptual_hash(b"%PDF-1.4 ...", "application/pdf") is None


def test_compute_perceptual_hash_returns_none_for_undecodable_image_bytes():
    assert _compute_perceptual_hash(b"not a real image", "image/png") is None


def test_compute_perceptual_hash_returns_hash_for_real_image():
    assert _compute_perceptual_hash(_png_bytes((10, 20, 30)), "image/png") is not None


def test_has_close_perceptual_match_true_for_near_identical_images():
    a = _compute_perceptual_hash(_circle_png_bytes((200, 150), 100, 75, 50), "image/png")
    # Same picture, slightly resized/cropped.
    b = _compute_perceptual_hash(_circle_png_bytes((196, 148), 98, 74, 49), "image/png")

    assert _has_close_perceptual_match(a, [b])


def test_has_close_perceptual_match_false_for_different_images():
    a = _compute_perceptual_hash(_circle_png_bytes((200, 150), 100, 75, 50), "image/png")
    # Same canvas size, but a completely different composition (circle elsewhere in the frame).
    b = _compute_perceptual_hash(_circle_png_bytes((200, 150), 40, 110, 45), "image/png")

    assert not _has_close_perceptual_match(a, [b])


def test_has_close_perceptual_match_false_for_empty_candidates():
    a = _compute_perceptual_hash(_circle_png_bytes((200, 150), 100, 75, 50), "image/png")

    assert not _has_close_perceptual_match(a, [])


def _bomb_png(width: int, height: int) -> bytes:
    """Einfarbiges Bilevel-PNG: wenige KB Datei, dekodiert als Graustufen width*height Bytes."""
    buffer = io.BytesIO()
    Image.new("1", (width, height), 0).save(buffer, format="PNG")
    return buffer.getvalue()


BOMB = _bomb_png(9000, 9000)  # 81 MP > 80 MP, vor dem Spion erzeugt (save() lädt das Bild)


def test_compute_perceptual_hash_skips_images_over_the_pixel_limit(monkeypatch):
    """Security-Audit M3/C-02: Dekompressionsbombe über die öffentliche Abgabebox. Über dem Limit
    wird nicht dekodiert (kein load()), die Datei wird ohne pHash gespeichert."""
    from app import image_limits

    content = BOMB
    assert len(content) < 1_000_000
    decoded: list[bool] = []
    original_load = Image.Image.load

    def spy(self, *args, **kwargs):
        decoded.append(True)
        return original_load(self, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "load", spy)
    assert _compute_perceptual_hash(content, "image/png") is None
    assert decoded == []
    # Der Prozess hat die Pillow-Grenze auf den einheitlichen Wert gesetzt (Netz für alle Stellen)
    assert Image.MAX_IMAGE_PIXELS == image_limits.IMAGE_PIXEL_LIMIT


def test_compute_perceptual_hash_still_works_below_the_limit():
    assert _compute_perceptual_hash(_png_bytes((10, 200, 10), size=(800, 600)), "image/png") is not None


def test_compute_perceptual_hash_under_load_returns_none_within_budget(monkeypatch):
    """Security-Review M1 (1.17): sind alle Prozess-Plätze belegt, wartet der anonyme Upload nicht
    minutenlang (30 s Platz, 4 Versuche), sondern gibt nach dem kurzen Budget auf und speichert
    ohne pHash."""
    import time

    from app import parser_client, parser_protocol

    monkeypatch.setattr(parser_client, "report", lambda exc: None)
    taken = 0
    try:
        for _ in range(parser_protocol.CLIENT_CONCURRENCY):
            assert parser_protocol._client_slots.acquire(timeout=1)
            taken += 1
        started = time.monotonic()
        assert _compute_perceptual_hash(_circle_png_bytes((64, 64), 32, 32, 12), "image/png") is None
        elapsed = time.monotonic() - started
    finally:
        for _ in range(taken):
            parser_protocol._client_slots.release()
    assert elapsed <= parser_protocol.INTERACTIVE_BUDGET_SECONDS + 0.5


def test_metadata_extract_under_load_returns_without_status_within_budget(monkeypatch):
    """Metadaten derselben Anfrage: ebenfalls kurzes Budget; leer = Backfill des Backends."""
    import time

    from app import image_metadata, parser_client, parser_protocol

    monkeypatch.setattr(parser_client, "report", lambda exc: None)
    taken = 0
    try:
        for _ in range(parser_protocol.CLIENT_CONCURRENCY):
            assert parser_protocol._client_slots.acquire(timeout=1)
            taken += 1
        started = time.monotonic()
        assert image_metadata.extract(_png_bytes((10, 20, 30))) == {}
        elapsed = time.monotonic() - started
    finally:
        for _ in range(taken):
            parser_protocol._client_slots.release()
    assert elapsed <= parser_protocol.INTERACTIVE_BUDGET_SECONDS + 0.5
