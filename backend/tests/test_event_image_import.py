"""Terminliste aus Bild/PDF (1.19 I3): Zeilen/Spalten aus Tesseract-TSV, Golden-Läufe mit lokal
gerenderten Listen (Tabelle, Text mit Monats-Überschriften, schräg, Foto mit Rand, Rauschen, PDF),
Härtung (Format, Grösse, Seiten, Landlock fail-closed) und die Route mit Rechten."""
from __future__ import annotations

import asyncio
import io
from datetime import date

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from starlette.datastructures import Headers

from app.api.routes import events as routes
from app.services import event_free_import, event_image_import as ei
from app.services.documents import landlock, ocr_layout
from app.services.documents.ocr import ocr_available
from tests import event_image_fixtures as fx
from tests.factories import make_app_user, make_current_user, make_tenant

needs_ocr = pytest.mark.skipif(not ocr_available() or not landlock.available(), reason="Tesseract/Poppler oder Landlock nicht verfügbar")
TODAY = date(2026, 12, 24)
COLUMNS = [80, 480, 900, 1280]


def _tsv(words: list[tuple[int, int, int, int, int, float, str]]) -> str:
    """Synthetische TSV-Ausgabe: (Zeile, links, oben, Breite, Höhe, Sicherheit, Text) je Wort."""
    lines = ["level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"]
    for index, (line, left, top, width, height, conf, text) in enumerate(words):
        lines.append(f"5\t1\t1\t1\t{line}\t{index}\t{left}\t{top}\t{width}\t{height}\t{conf}\t{text}")
    lines.append("4\t1\t1\t1\t9\t0\t0\t0\t10\t10\t-1\t")
    return "\n".join(lines)


def test_layout_splits_columns_by_gaps_and_aligns_them():
    words = ocr_layout.parse_tsv(_tsv([
        (1, 100, 100, 80, 30, 95, "Datum"), (1, 600, 100, 90, 30, 96, "Anlass"), (1, 1100, 100, 50, 30, 97, "Ort"),
        (2, 100, 160, 40, 30, 91, "Sa"), (2, 150, 160, 120, 30, 92, "13.03.2027"), (2, 600, 160, 100, 30, 94, "Waldtag"),
        (2, 1105, 160, 150, 30, 93, "Pfarreiheim"),
        (3, 100, 220, 40, 30, 90, "So"), (3, 150, 220, 120, 30, 30, "14.03.2027"), (3, 602, 220, 80, 30, 89, "Brunch"),
    ]))
    layout = ocr_layout.build_layout(words)
    assert layout.is_table
    assert layout.grid == [["Datum", "Anlass", "Ort"], ["Sa 13.03.2027", "Waldtag", "Pfarreiheim"], ["So 14.03.2027", "Brunch", ""]]
    # Ein Wort mit tiefer Sicherheit macht die ganze Zeile unsicher
    assert layout.low_confidence_rows() == {2}


def test_layout_merges_same_height_lines_and_keeps_free_text_as_lines():
    words = ocr_layout.parse_tsv(_tsv([
        (1, 100, 100, 200, 30, 95, "März"),
        (2, 100, 160, 40, 30, 95, "14."), (2, 150, 160, 220, 30, 95, "Waldweihnacht"),
        (3, 100, 220, 40, 30, 95, "21."), (3, 150, 220, 120, 30, 95, "Höck"),
    ]))
    layout = ocr_layout.build_layout(words)
    assert not layout.is_table
    assert layout.grid == [["März"], ["14. Waldweihnacht"], ["21. Höck"]]


def test_layout_ignores_garbage_lines_in_tsv():
    assert ocr_layout.parse_tsv("kopf\n5\tx\n5\t1\t1\t1\t1\t1\t1\t1\t1\t1\tnan\tA\n") == []
    assert ocr_layout.build_layout([]).grid == []


def _read(data: bytes, filename: str):
    reading = ei.read(data, filename)
    proposal = event_free_import.interpret(reading.layout.grid, source="image", today=TODAY)
    return reading, [
        (row.resolved_start.isoformat() if row.resolved_start else None, row.title,
         row.start_time.strftime("%H:%M") if row.start_time else None, row.end_time.strftime("%H:%M") if row.end_time else None,
         row.location)
        for row in proposal.rows
    ]


@needs_ocr
@pytest.mark.parametrize(("name", "make"), [
    ("gerade", lambda image: fx.png(image)),
    ("schraeg", lambda image: fx.png(fx.skew(image, 2.5))),
    ("foto", lambda image: fx.jpeg(fx.photo(image))),
    ("pdf", lambda image: fx.pdf(image)),
])
def test_golden_table_images(name, make):
    image = fx.render_table(fx.PROGRAM_TABLE, columns=COLUMNS, title="Programm 2027")
    reading, rows = _read(make(image), f"programm.{'pdf' if name == 'pdf' else 'png'}")
    assert rows == fx.PROGRAM_EXPECTED, name
    assert reading.layout.is_table and not reading.layout.low_confidence_rows()
    if name == "foto":
        assert reading.cropped is True


@needs_ocr
def test_golden_text_list_with_month_headings():
    reading, rows = _read(fx.png(fx.render_lines(fx.PROGRAM_LINES)), "programm.png")
    assert rows == fx.LINES_EXPECTED
    assert not reading.layout.is_table


@needs_ocr
def test_noisy_image_never_passes_as_certain():
    """Rauschen verfälscht Ziffern: jede Zeile ist «unsicher» (tiefe Sicherheit), keine gilt still als richtig."""
    image = fx.render_table(fx.PROGRAM_TABLE, columns=COLUMNS, title="Programm 2027")
    reading = ei.read(fx.jpeg(fx.noise(image, amount=0.08)), "rauschen.jpg")
    proposal = event_free_import.interpret(reading.layout.grid, source="image", today=TODAY)
    uncertain = {index + 1 for index in reading.layout.low_confidence_rows()}
    wrong = [row for row in proposal.rows if row.resolved_start and (row.resolved_start.isoformat(), row.title) not in {
        (expected[0], expected[1]) for expected in fx.PROGRAM_EXPECTED}]
    assert all(row.source_row in uncertain or row.uncertain or row.date_error for row in wrong)


@needs_ocr
def test_empty_image_reads_few_words():
    reading = ei.read(fx.png(Image.new("L", (800, 600), 255)), "leer.png")
    assert reading.summary()["few_words"] is True and reading.layout.grid == []


@needs_ocr
def test_pdf_with_too_many_pages_is_refused():
    page = fx.render_lines(["Seite"])
    with pytest.raises(ei.ImageImportError) as caught:
        ei.read(fx.pdf(page, page, page, page), "lang.pdf")
    assert caught.value.code == "free_import_pdf_too_many_pages"


@needs_ocr
def test_corrupt_image_reads_nothing():
    reading = ei.read(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "kaputt.png")
    assert reading.layout.grid == []


def test_rejects_unsupported_empty_and_large():
    for data, code in ((b"", "tabular_empty"), (b"GIF-not-really-text", "free_import_image_unsupported"),
                       (b"Datum;Titel\n", "free_import_image_unsupported")):
        with pytest.raises(ei.ImageImportError) as caught:
            ei.read(data, "x.png")
        assert caught.value.code == code
    with pytest.raises(ei.ImageImportError) as caught:
        ei.read(b"\x89PNG\r\n\x1a\n" + b"\x00" * (ei.MAX_IMAGE_BYTES + 1), "gross.png")
    assert caught.value.code == "free_import_image_too_large"


def test_fail_closed_without_landlock(monkeypatch):
    monkeypatch.setattr(ei.ocr, "ocr_available", lambda: True)
    monkeypatch.setattr(ei.landlock, "available", lambda: False)
    with pytest.raises(ei.ImageImportError) as caught:
        ei.read(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32, "bild.png")
    assert caught.value.code == "free_import_ocr_unavailable" and caught.value.status_code == 503


def _upload(data: bytes, filename: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=filename, headers=Headers({"content-type": "image/png"}))


@pytest.fixture
def _fixed_today(monkeypatch):
    monkeypatch.setattr("app.services.event_service.swiss_today", lambda: TODAY)


def _user(db, role: str = "writer"):
    tenant = make_tenant(db)
    person = make_app_user(db, email=f"img-{tenant.id}@example.com", tenant_id=tenant.id, role_code="writer")
    return make_current_user(tenant.id, role=role, user_id=person.id)


@needs_ocr
def test_route_returns_proposal_with_reading_and_low_confidence_notes(db, _fixed_today, monkeypatch):
    user = _user(db)
    image = fx.render_table(fx.PROGRAM_TABLE, columns=COLUMNS, title="Programm 2027")
    original = ocr_layout.Layout.low_confidence_rows
    # Zeile 4 (Velotour) als unsicher gelesen behandeln: die Vorschau trägt den Grund
    monkeypatch.setattr(ocr_layout.Layout, "low_confidence_rows", lambda self: original(self) | {4})
    analysis = asyncio.run(routes._analyze_free_events_image_impl(file=_upload(fx.png(image), "programm.png"), answers="", db=db, user=user))
    assert analysis["reading"]["is_table"] is True and analysis["reading"]["words"] > 20
    rows = analysis["preview"]["rows"]
    assert [row["title"] for row in rows] == [expected[1] for expected in fx.PROGRAM_EXPECTED]
    notes = {row["title"]: [note["code"] for note in row["notes"]] for row in rows}
    assert notes["Velotour"] == ["ocrLowConfidence"] and notes["Waldtag"] == []


def test_route_requires_permission(db):
    tenant = make_tenant(db)
    reader = make_current_user(tenant.id, role="reader")
    with pytest.raises(HTTPException) as caught:
        asyncio.run(routes._analyze_free_events_image_impl(file=_upload(b"x", "a.png"), answers="", db=db, user=reader))
    assert caught.value.status_code == 403


def test_route_rate_limit_per_person(db, monkeypatch):
    user = _user(db)
    calls: list[str] = []

    def fake_limit(key, **kwargs):
        calls.append(key)
        if key.startswith("event-image-import:"):
            raise HTTPException(status_code=429, detail={"code": "rate_limited"})

    monkeypatch.setattr("app.core.rate_limit.enforce_rate_limit", fake_limit)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(routes._analyze_free_events_image_impl(file=_upload(fx.png(Image.new("L", (10, 10), 255)), "a.png"), answers="", db=db, user=user))
    assert caught.value.status_code == 429 and any(key.startswith("event-image-import:") for key in calls)


def test_security_review_hardening():
    # Dateiname ohne Namen ist kein Serverfehler (Typ kommt aus dem Inhalt)
    assert ei.image_mime(b"%PDF-1.4\n%\xe2\xe3\n", "/") in (None, "application/pdf")
    assert ei.image_mime(b"%PDF-1.4\n", ".") in (None, "application/pdf")
    # Überlappung zweier Zeilen über sortierte Intervalle
    row = lambda *spans: ocr_layout.Row(page=1, words=[ocr_layout.Word(1, 1, 1, 1, left, 0, right - left, 10, 90, "x") for left, right in spans])  # noqa: E731
    assert ocr_layout._overlap_horizontally(row((0, 10), (50, 60)), row((20, 40))) is False
    assert ocr_layout._overlap_horizontally(row((0, 10), (50, 60)), row((55, 70))) is True
    assert ocr_layout._overlap_horizontally(row((0, 100)), row((20, 40))) is True
    assert ocr_layout.MAX_WORDS <= 5000


@needs_ocr
def test_huge_pdf_page_is_rendered_with_capped_size():
    """Seite von rund 5 m Kantenlänge: gerastert wird höchstens PDF_MAX_EDGE Pixel, schnell und ohne Fehler."""
    import time as clock

    buffer = io.BytesIO()
    Image.new("RGB", (400, 400), "white").save(buffer, format="PDF", resolution=2)
    started = clock.monotonic()
    reading = ei.read(buffer.getvalue(), "riesig.pdf")
    assert reading.layout.grid == [] and clock.monotonic() - started < 20
