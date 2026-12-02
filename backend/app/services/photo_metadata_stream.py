"""Foto-Metadaten verlustfrei entfernen, ohne die Datei ganz in den Speicher zu laden (hocX 1.11).

Gestreamte Fassung der verlustfreien Stufen aus ``photo_metadata_privacy`` (gleiche Regeln, gleiche
Whitelists): JPEG auf Segment-Ebene, PNG auf Chunk-Ebene, WebP auf Chunk-Ebene. Die Bilddaten
(Entropie-kodierte Scans, IDAT, VP8/VP8L, ALPH, Animationsframes) gehen Byte für Byte unverändert
durch - nichts wird dekodiert oder neu kodiert, deshalb gibt es hier auch keine Pixelgrenze.

Für JPEG und PNG liefert der Strom dieselben Bytes wie ``sanitize_image`` (Tests vergleichen beides);
Abweichung nur bei abgeschnittenen Dateien: ein angefangener Chunk bzw. Scan wird so ausgeliefert,
wie er im Original steht (nie ein Metadaten-Chunk). WebP braucht zwei Durchgänge, weil die
RIFF-Grösse im Kopf steht: der erste liest nur, was wegfällt, der zweite liefert aus.

Andere Formate (HEIC/HEIF, TIFF, GIF, BMP …) gehen hier bewusst NICHT durch: dort gibt es kein
verlustfreies Entfernen auf Blockebene (``sanitize_image`` kodiert HEIC neu) bzw. keine geprüfte
Whitelist - lieber kein Original als eines mit Standort (Aufrufer lehnen mit
``UnsupportedFormat`` ab).
"""
from __future__ import annotations

import struct
import zlib
from collections.abc import Callable, Iterable, Iterator

from app.services.photo_metadata_privacy import (
    _PNG_KEEP,
    _PNG_SIGNATURE,
    _VP8X_EXIF_FLAG,
    _VP8X_XMP_FLAG,
    _WEBP_KEEP,
    MetadataPolicy,
    _filter_exif_or_orientation,
)

STREAMABLE_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
# Ausgabe in Stücken dieser Grösse (wenige grosse statt vieler kleiner Schreibvorgänge)
_FLUSH_BYTES = 256 * 1024
# Metadaten-Blöcke, die gefiltert werden (EXIF), liest der Strom ganz; grössere fallen weg
_MAX_EXIF_BYTES = 4 * 1024 * 1024
# Höchstens ein gefiltertes EXIF je WebP und höchstens so gross (der Plan hält es bis zur Ausgabe)
_MAX_EXIF_KEPT_BYTES = 1024 * 1024
# WebP-Plan: höchstens so viele Chunks (Animationen mit tausenden Frames bleiben möglich, ein
# künstliches Gebilde aus Millionen leerer Chunks füllt den Speicher nicht)
_MAX_WEBP_CHUNKS = 100_000


class UnsupportedFormat(ValueError):
    """Für dieses Format gibt es kein verlustfreies, gestreamtes Entfernen der Metadaten."""


class _Source:
    """Liest aus einem Iterator von Byte-Stücken mit kleinem Puffer (nie die ganze Datei)."""

    def __init__(self, chunks: Iterable[bytes]) -> None:
        self._chunks = iter(chunks)
        self.buffer = bytearray()
        self.pos = 0
        self.eof = False

    def _compact(self) -> None:
        if self.pos > _FLUSH_BYTES:
            del self.buffer[: self.pos]
            self.pos = 0

    def fill(self, count: int) -> bool:
        """Mindestens ``count`` Bytes ab ``pos`` puffern; False, wenn die Datei vorher endet."""
        while len(self.buffer) - self.pos < count:
            if self.eof:
                return False
            self._compact()
            try:
                chunk = next(self._chunks)
            except StopIteration:
                self.eof = True
                return len(self.buffer) - self.pos >= count
            self.buffer += chunk
        return True

    def more(self) -> bool:
        """Ein weiteres Stück anhängen; False am Ende."""
        if self.eof:
            return False
        self._compact()
        try:
            self.buffer += next(self._chunks)
        except StopIteration:
            self.eof = True
            return False
        return True

    def read(self, count: int) -> bytes:
        self.fill(count)
        data = bytes(self.buffer[self.pos : self.pos + count])
        self.pos += len(data)
        return data

    def stream(self, count: int) -> Iterator[bytes]:
        """``count`` Bytes stückweise weiterreichen (endet früher, wenn die Datei endet)."""
        remaining = count
        while remaining > 0:
            if len(self.buffer) - self.pos == 0 and not self.more():
                return
            take = min(remaining, len(self.buffer) - self.pos)
            yield bytes(self.buffer[self.pos : self.pos + take])
            self.pos += take
            remaining -= take

    def skip(self, count: int) -> int:
        skipped = 0
        for piece in self.stream(count):
            skipped += len(piece)
        return skipped


class _Out:
    def __init__(self) -> None:
        self.buffer = bytearray()

    def add(self, data: bytes) -> Iterator[bytes]:
        self.buffer += data
        if len(self.buffer) >= _FLUSH_BYTES:
            yield from self.flush()

    def flush(self) -> Iterator[bytes]:
        if self.buffer:
            data = bytes(self.buffer)
            self.buffer.clear()
            yield data


# --- JPEG ---------------------------------------------------------------------------------

_SOS, _EOI, _APP1, _APP2 = 0xDA, 0xD9, 0xE1, 0xE2


def _jpeg_scan(source: _Source, out: _Out) -> Iterator[bytes]:
    """Entropie-kodierte Daten bis zur nächsten echten Marke durchreichen (nicht FF00, RSTn, FF FF).
    Danach steht ``source.pos`` auf dem FF der Marke. Endet die Datei mitten im Scan, wird wie in
    ``_sanitize_jpeg`` mit EOI abgeschlossen und ``_JpegDone`` geworfen."""
    while True:
        start = source.pos
        cursor = start
        while True:
            found = source.buffer.find(b"\xff", cursor)
            if found == -1 or found + 1 >= len(source.buffer):
                break
            following = source.buffer[found + 1]
            if following == 0x00 or 0xD0 <= following <= 0xD7:
                cursor = found + 2
                continue
            if following == 0xFF:
                cursor = found + 1
                continue
            # Echte Marke: alles davor gehört zum Scan
            yield from out.add(bytes(source.buffer[start:found]))
            source.pos = found
            return
        # Puffer ohne (vollständige) Marke: bis vor ein letztes FF ausgeben, dann nachladen
        end = len(source.buffer) if found == -1 else found
        yield from out.add(bytes(source.buffer[start:end]))
        source.pos = end
        if not source.more():
            # Abgeschnitten: ein einzelnes FF am Ende fällt weg, dann EOI (wie _sanitize_jpeg)
            yield from out.add(b"\xff\xd9")
            source.pos = len(source.buffer)
            raise _JpegDone


class _JpegDone(Exception):
    pass


def _iter_jpeg(chunks: Iterable[bytes], policy: MetadataPolicy) -> Iterator[bytes]:
    source = _Source(chunks)
    out = _Out()
    if source.read(2) != b"\xff\xd8":
        raise ValueError("kein JPEG")
    yield from out.add(b"\xff\xd8")
    try:
        while True:
            head = source.read(2)
            if len(head) < 2:
                raise ValueError("JPEG ohne EOI")
            if head[0] != 0xFF:
                raise ValueError("defektes JPEG-Segment")
            marker = head[1]
            while marker == 0xFF:
                following = source.read(1)
                if not following:
                    raise ValueError("JPEG ohne EOI")
                marker = following[0]
            if marker == _EOI:
                # Alles danach (MPF-Zusatzbilder, Trailer) fällt bewusst weg
                yield from out.add(b"\xff\xd9")
                break
            if 0xD0 <= marker <= 0xD7 or marker == 0x01:
                yield from out.add(bytes((0xFF, marker)))
                continue
            raw_length = source.read(2)
            if len(raw_length) < 2:
                raise ValueError("JPEG ohne EOI")
            (length,) = struct.unpack(">H", raw_length)
            if length < 2:
                raise ValueError("defektes JPEG-Segment")
            payload = source.read(length - 2)
            if len(payload) < length - 2:
                raise ValueError("JPEG ohne EOI")
            segment = bytes((0xFF, marker)) + raw_length + payload
            if marker == _SOS:
                yield from out.add(segment)
                yield from _jpeg_scan(source, out)
                continue
            if marker == _APP1 and payload.startswith(b"Exif\x00\x00"):
                filtered = _filter_exif_or_orientation(payload, policy)
                if filtered is not None and len(filtered) + 2 <= 0xFFFF:
                    yield from out.add(b"\xff\xe1" + struct.pack(">H", len(filtered) + 2) + filtered)
                continue
            if marker == _APP2 and not payload.startswith(b"ICC_PROFILE\x00"):
                continue  # MPF & Co.
            if 0xE1 <= marker <= 0xED or marker == 0xEF:
                continue  # XMP, IPTC/Photoshop, Herstellerblöcke; APP0 (JFIF) und APP14 (Adobe) bleiben
            if marker == 0xFE:
                continue  # Kommentar
            yield from out.add(segment)
    except _JpegDone:
        pass
    yield from out.flush()


# --- PNG ----------------------------------------------------------------------------------


# Nur Bilddaten dürfen gross sein und werden gestreamt; alle anderen erlaubten Chunks liest der Filter ganz
_PNG_STREAM_KINDS = frozenset({b"IDAT", b"fdAT"})


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)


def _iter_png(chunks: Iterable[bytes], policy: MetadataPolicy) -> Iterator[bytes]:
    source = _Source(chunks)
    out = _Out()
    if source.read(len(_PNG_SIGNATURE)) != _PNG_SIGNATURE:
        raise ValueError("kein PNG")
    yield from out.add(_PNG_SIGNATURE)
    seen_chunk = False
    while True:
        head = source.read(8)
        if len(head) < 8:
            if not seen_chunk:
                raise ValueError("PNG ohne IHDR")
            # Abgeschnitten oder ohne IEND: sauber abschliessen
            yield from out.add(_png_chunk(b"IEND", b""))
            break
        seen_chunk = True
        (length,) = struct.unpack(">I", head[:4])
        kind = head[4:8]
        if kind == b"eXIf":
            if length > _MAX_EXIF_BYTES:
                source.skip(length + 4)
                continue
            payload = source.read(length)
            source.read(4)
            filtered = _filter_exif_or_orientation(payload, policy)
            if filtered is not None:
                yield from out.add(_png_chunk(b"eXIf", filtered.removeprefix(b"Exif\x00\x00")))
            continue
        keep = kind in _PNG_KEEP or (kind == b"tIME" and policy.capture_date)
        if not keep:
            source.skip(length + 4)  # Texte (XMP, EXIF-Rohprofile), C2PA/JUMBF (caBX), unbekannte Chunks
            continue
        if length + 4 <= _FLUSH_BYTES:
            body = source.read(length + 4)
            if len(body) < length + 4:
                # Abgeschnitten: einen unvollständigen Chunk nie ausliefern (ausser Bilddaten unten)
                if kind in _PNG_STREAM_KINDS and len(body) > 0:
                    yield from out.add(_png_chunk(kind, body[:length]))
                yield from out.add(_png_chunk(b"IEND", b""))
                break
            yield from out.add(head + body)
        elif kind in _PNG_STREAM_KINDS:
            # Grosse Bilddaten-Chunks stückweise (ein abgeschnittener endet wie im Original)
            yield from out.add(head)
            yield from out.flush()
            yield from source.stream(length + 4)
        else:
            # Ein anderer «erlaubter» Chunk über 256 KB ist kein normales Bild (etwa eine
            # Längenangabe, die weitere Chunks überdeckt): weglassen statt ungeprüft durchreichen
            source.skip(length + 4)
            continue
        if kind == b"IEND":
            break
    yield from out.flush()


# --- WebP ---------------------------------------------------------------------------------


def _webp_plan(chunks: Iterable[bytes], policy: MetadataPolicy) -> tuple[list[tuple[bytes, int, bytes | None, bool]], int, bool]:
    """Erster Durchgang: je Chunk (Art, tatsächliche Länge, Ersatz-Payload, behalten?) und die
    Grösse des neuen RIFF-Körpers. Liest die Bilddaten nur durch, ohne sie zu behalten."""
    source = _Source(chunks)
    header = source.read(12)
    if header[:4] != b"RIFF" or header[8:12] != b"WEBP":
        raise ValueError("kein WebP")
    plan: list[tuple[bytes, int, bytes | None, bool]] = []
    while source.fill(8):
        if len(plan) >= _MAX_WEBP_CHUNKS:
            raise ValueError("WebP mit zu vielen Chunks")
        head = source.read(8)
        kind = head[:4]
        (length,) = struct.unpack("<I", head[4:8])
        if kind == b"EXIF":
            if length > _MAX_EXIF_BYTES or any(entry[0] == b"EXIF" and entry[3] for entry in plan):
                actual = source.skip(length)
                plan.append((kind, actual, None, False))
            else:
                payload = source.read(length)
                filtered = _filter_exif_or_orientation(payload, policy)
                replacement = filtered.removeprefix(b"Exif\x00\x00") if filtered is not None else None
                if replacement is not None and len(replacement) > _MAX_EXIF_KEPT_BYTES:
                    replacement = None  # gefiltertes EXIF bleibt klein; sonst lieber ganz weglassen
                plan.append((kind, len(payload), replacement, replacement is not None))
        else:
            if kind == b"VP8X" and length != 10:
                raise ValueError("VP8X-Chunk mit falscher Länge")
            actual = source.skip(length)
            keep = kind in _WEBP_KEEP
            # Feste bzw. kleine Längen (Spezifikation): grössere sind kein normales Bild und könnten
            # weitere Chunks überdecken - weglassen (Security-Review 1.11)
            if (kind == b"ANIM" and length != 6) or (kind == b"ICCP" and length > _MAX_EXIF_BYTES):
                keep = False
            plan.append((kind, actual, None, keep))
        source.skip(length & 1)
    has_exif = any(kind == b"EXIF" and keep for kind, _length, _replacement, keep in plan)
    body = 4  # "WEBP"
    for kind, length, replacement, keep in plan:
        if keep:
            size = len(replacement) if replacement is not None else length
            body += 8 + size + (size & 1)
    return plan, body, has_exif


def _iter_webp(open_chunks: Callable[[], Iterable[bytes]], policy: MetadataPolicy) -> Iterator[bytes]:
    plan, body_size, has_exif = _webp_plan(open_chunks(), policy)
    source = _Source(open_chunks())
    out = _Out()
    source.read(12)
    yield from out.add(b"RIFF" + struct.pack("<I", body_size) + b"WEBP")
    for kind, length, replacement, keep in plan:
        head = source.read(8)
        if head[:4] != kind:
            raise ValueError("WebP hat sich zwischen den Durchgängen geändert")
        (declared,) = struct.unpack("<I", head[4:8])
        if not keep:
            source.skip(length)
            source.skip(declared & 1)
            continue
        if replacement is not None:
            source.skip(length)
            payload_pieces: Iterable[bytes] = (replacement,)
            size = len(replacement)
        elif kind == b"VP8X":
            payload = source.read(length)
            if len(payload) < 10:
                raise ValueError("defekter VP8X-Chunk")
            flags = payload[0] & ~_VP8X_XMP_FLAG
            flags = flags | _VP8X_EXIF_FLAG if has_exif else flags & ~_VP8X_EXIF_FLAG
            payload_pieces = (bytes([flags]) + payload[1:],)
            size = length
        else:
            payload_pieces = None  # type: ignore[assignment]
            size = length
        yield from out.add(kind + struct.pack("<I", size))
        if payload_pieces is not None:
            for piece in payload_pieces:
                yield from out.add(piece)
        elif size <= _FLUSH_BYTES:
            yield from out.add(source.read(size))
        else:
            yield from out.flush()
            yield from source.stream(size)
        if size & 1:
            yield from out.add(b"\x00")
        source.skip(declared & 1)
    yield from out.flush()


def iter_sanitized(open_chunks: Callable[[], Iterable[bytes]], mime_type: str | None, policy: MetadataPolicy) -> Iterator[bytes]:
    """Gestreamtes, verlustfreies Entfernen der per ``policy`` ausgeschlossenen Metadaten.
    ``open_chunks`` liefert bei jedem Aufruf einen neuen Strom der Originaldatei (WebP liest
    zweimal). ``UnsupportedFormat`` für Formate ohne verlustfreien Weg, ``ValueError`` für
    defekte Dateien (kann auch erst mitten im Strom kommen)."""
    if mime_type == "image/jpeg":
        return _as_value_errors(_iter_jpeg(open_chunks(), policy))
    if mime_type == "image/png":
        return _as_value_errors(_iter_png(open_chunks(), policy))
    if mime_type == "image/webp":
        return _as_value_errors(_iter_webp(open_chunks, policy))
    raise UnsupportedFormat(mime_type or "")


def _as_value_errors(stream: Iterator[bytes]) -> Iterator[bytes]:
    """Lesefehler kaputter Dateien (Indexfehler, falsche Längen) einheitlich als ValueError."""
    try:
        yield from stream
    except (IndexError, struct.error, EOFError) as exc:
        raise ValueError("defekte Bilddatei") from exc
