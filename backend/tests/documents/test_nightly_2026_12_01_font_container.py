"""Nachtlauf 2026-12-01 (dokumente/eingaben): Schrift-Upload nur als rohe TTF/OTF-Datei.

Die Art einer Schrift wurde nur an der Dateiendung geprüft, der Inhalt danach mit fontTools
gelesen. fontTools erkennt den Container aber selbst: eine WOFF-Datei mit der Endung «.ttf» wurde
angenommen und dabei jede gelesene Tabelle ohne Grenze mit zlib entpackt - im API-Prozess, vor
jeder weiteren Prüfung. Eine wenige Kilobyte grosse Datei, deren «name»-Tabelle auf viele
Megabyte (bei 20 MB Upload: viele Gigabyte) anwächst, kostete so den Speicher des Backends aller
Mandanten. Typst kann WOFF ausserdem gar nicht laden: die Schrift fehlte im PDF stillschweigend."""
from __future__ import annotations

import asyncio
import io
import zlib
from pathlib import Path

import pytest

from app import scanner
from app.documents import assets as asset_service
from tests.factories import make_tenant

FONT = Path(asset_service.__file__).parent / "fonts" / "Inter-Regular.ttf"
PADDING = 32 * 1024 * 1024


@pytest.fixture(autouse=True)
def _clean_scan(monkeypatch):
    async def clean(contents, **kwargs):
        return ["clean"] * len(contents)

    monkeypatch.setattr(scanner, "scan_many", clean)


def _woff(*, padding: int = 0) -> bytes:
    """Inter als WOFF; mit ``padding`` hängt an der «name»-Tabelle ein Block Nullen (entpackt
    ``padding`` Bytes, gepackt fast nichts)."""
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables.DefaultTable import DefaultTable

    font = TTFont(str(FONT))
    if padding:
        raw = DefaultTable("name")
        raw.data = font.reader["name"] + b"\x00" * padding
        font["name"] = raw
    font.flavor = "woff"
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def _upload(db, tenant_id: int, content: bytes, filename: str = "schrift.ttf"):
    return asyncio.run(asset_service.create_asset(db, tenant_id, kind="font", filename=filename, content=content, user_id=None, license_confirmed=True))


def test_raw_truetype_font_is_still_accepted(db):
    tenant = make_tenant(db, "Schrift roh")

    asset = _upload(db, tenant.id, FONT.read_bytes())

    assert asset.font_family == "Inter" and asset.mime_type == "font/ttf"


def test_woff_renamed_to_ttf_is_rejected(db):
    tenant = make_tenant(db, "Schrift WOFF")
    content = _woff()
    assert content[:4] == b"wOFF"

    with pytest.raises(asset_service.AssetValidationError, match="apiError.invalidFont"):
        _upload(db, tenant.id, content)


def test_compressed_font_is_never_inflated(db, monkeypatch):
    """Die Bombe: knapp 100 KB Upload, über 32 MB nach dem Entpacken einer einzigen Tabelle."""
    tenant = make_tenant(db, "Schrift Bombe")
    content = _woff(padding=PADDING)
    assert len(content) < 1024 * 1024
    inflated: list[int] = []
    real = zlib.decompress

    def counting(data, *args, **kwargs):
        result = real(data, *args, **kwargs)
        inflated.append(len(result))
        return result

    monkeypatch.setattr(zlib, "decompress", counting)

    with pytest.raises(asset_service.AssetValidationError, match="apiError.invalidFont"):
        _upload(db, tenant.id, content)

    assert inflated == []


@pytest.mark.parametrize("magic", [b"wOF2", b"ttcf", b"%PDF", b"PK\x03\x04"])
def test_other_containers_are_rejected_by_their_signature(db, magic):
    tenant = make_tenant(db, "Schrift Signatur")

    with pytest.raises(asset_service.AssetValidationError, match="apiError.invalidFont"):
        _upload(db, tenant.id, magic + FONT.read_bytes()[4:], filename="schrift.otf")
