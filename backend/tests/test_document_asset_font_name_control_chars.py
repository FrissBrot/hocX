"""Nachtlauf 2026-12-17 (dokumente/fehlerbehandlung): Der Familienname einer hochgeladenen Schrift
stammt aus der Datei. Ein NUL-Zeichen im Namen (PostgreSQL speichert es nicht) liess das Anlegen
des Assets mit DataError (HTTP 500) scheitern statt die Schrift als ungültig abzuweisen."""

import asyncio
import io

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

from app import scanner
from app.documents import assets as asset_service
from tests.factories import make_tenant


@pytest.fixture(autouse=True)
def _clean_scan(monkeypatch):
    async def clean(contents, **kwargs):
        return ["clean"] * len(contents)

    monkeypatch.setattr(scanner, "scan_many", clean)


def _font(family: str) -> bytes:
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder([".notdef", "A"])
    builder.setupCharacterMap({65: "A"})
    pen = TTGlyphPen(None)
    pen.moveTo((0, 0)); pen.lineTo((0, 100)); pen.lineTo((100, 100)); pen.closePath()
    glyph = pen.glyph()
    builder.setupGlyf({".notdef": glyph, "A": glyph})
    builder.setupHorizontalMetrics({".notdef": (500, 0), "A": (500, 0)})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": family, "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    out = io.BytesIO()
    builder.save(out)
    return out.getvalue()


def test_font_family_with_nul_is_rejected_as_invalid_font(db):
    tenant = make_tenant(db, "Schrift NUL")
    content = _font("Evil\x00Sans")

    with pytest.raises(asset_service.AssetValidationError, match="apiError.invalidFont"):
        asyncio.run(asset_service.create_asset(
            db, tenant.id, kind="font", filename="evil.ttf", content=content, user_id=None, license_confirmed=True,
        ))
