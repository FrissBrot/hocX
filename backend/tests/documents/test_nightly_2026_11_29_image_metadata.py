"""Nachtlauf 2026-11-29 (dokumente/datenschutz): Bilder in PDFs tragen keine Metadaten.

``_normalize_image`` kodiert jedes Bild neu, damit EXIF/GPS nicht ins PDF gelangen. Pillow
übernimmt beim Speichern aber einzelne Felder aus ``image.info`` von selbst (JPEG: XMP-Paket und
Kommentar) - im XMP stehen bei Kamera- und Handyfotos Standort, Urheber und Gerät."""
from __future__ import annotations

import io

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from app.documents.context import _normalize_image

XMP = (
    b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/">'
    b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
    b'xmlns:exif="http://ns.adobe.com/exif/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
    b'exif:GPSLatitude="47,22.614N" exif:GPSLongitude="8,32.5E" dc:creator="XMP-URHEBER-GEHEIM"/>'
    b"</rdf:RDF></x:xmpmeta><?xpacket end=\"w\"?>"
)


def _segment(marker: bytes, payload: bytes) -> bytes:
    return marker + (len(payload) + 2).to_bytes(2, "big") + payload


def _jpeg_with_metadata() -> bytes:
    exif = Image.Exif()
    exif[0x010F] = "EXIF-KAMERA-GEHEIM"
    exif[0x013B] = "EXIF-URHEBER-GEHEIM"
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buffer, format="JPEG", exif=exif)
    data = buffer.getvalue()
    assert data[:2] == b"\xff\xd8"
    # XMP-Paket (APP1) und Kommentar (COM) direkt hinter dem Dateianfang, wie Kameras sie schreiben
    extra = _segment(b"\xff\xe1", b"http://ns.adobe.com/xap/1.0/\x00" + XMP) + _segment(b"\xff\xfe", b"KOMMENTAR-GEHEIM")
    return data[:2] + extra + data[2:]


def _png_with_metadata() -> bytes:
    exif = Image.Exif()
    exif[0x013B] = "EXIF-URHEBER-GEHEIM"
    info = PngInfo()
    info.add_text("Author", "TEXT-URHEBER-GEHEIM")
    info.add_itxt("XML:com.adobe.xmp", XMP.decode())
    buffer = io.BytesIO()
    Image.new("RGBA", (40, 30), (255, 255, 255, 128)).save(buffer, format="PNG", exif=exif, pnginfo=info)
    return buffer.getvalue()


def _assert_clean(normalized: bytes) -> None:
    for marker in (b"GEHEIM", b"GPSLatitude", b"xmpmeta", b"47,22.614N"):
        assert marker not in normalized, marker


def test_source_images_really_carry_the_metadata():
    for data in (_jpeg_with_metadata(), _png_with_metadata()):
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            assert image.getexif()
        assert b"GPSLatitude" in data and b"GEHEIM" in data


def test_jpeg_in_pdf_carries_no_exif_xmp_or_comment():
    normalized, extension = _normalize_image(_jpeg_with_metadata())
    assert extension == "jpg"
    _assert_clean(normalized)
    with Image.open(io.BytesIO(normalized)) as image:
        assert not image.getexif() and "xmp" not in image.info and "comment" not in image.info


def test_png_in_pdf_carries_no_exif_xmp_or_text():
    normalized, extension = _normalize_image(_png_with_metadata())
    assert extension == "png"
    _assert_clean(normalized)
    with Image.open(io.BytesIO(normalized)) as image:
        image.load()
        assert not image.getexif() and not getattr(image, "text", {})
