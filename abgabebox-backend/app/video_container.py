# GENERIERT aus backend/app/services/video_container.py - nicht von Hand bearbeiten, siehe scripts/sync-objstore-client.sh
"""Begrenzter Box-Parser für MP4/MOV (ISO-BMFF/QuickTime) - reines Python, nur Standardbibliothek.

Wird beim Upload eines Galerie-Videos im job-worker aufgerufen, also auf nicht vertrauenswürdigen
Dateien bis 1 GiB. Deshalb:

- liest nur Box-Köpfe auf oberster Ebene (Seek, nie ``mdat``) und ``moov`` höchstens bis
  ``MAX_MOOV_BYTES`` in den Speicher,
- begrenzt Verschachtelungstiefe, Anzahl Boxen und Länge einzelner Werte,
- bricht bei kaputten Grössen (0/1/64-Bit, über das Elternende hinaus) ab, statt zu raten.

Liefert, was die Galerie sofort braucht (Aufnahmedatum mit Offset, Dauer, Abmessungen nach Drehung,
Kamera, Standort), ob Telemetrie-/Text-Spuren vorhanden sind, und die **Byte-Bereiche** der
Standortwerte (``©xyz``, ``com.apple.quicktime.location.ISO6709``). Diese Bereiche überschreibt
``strip_location_in_place`` an Ort und Stelle mit gleicher Länge; alle Offsets bleiben gültig, es wird
nichts neu kodiert. ffprobe im Media-Worker füllt nur Lücken.

Für öffentliche Links (1.10) zusätzlich die Bereiche von Datum (Zeitstempel in mvhd/tkhd/mdhd,
``©day``, ``creationdate``) und Kamera (Hersteller, Modell, Software, Objektiv): ``overlay_patches`` + ``patch_chunks``
blenden sie beim Ausliefern aus, ohne Kopie und Range-tauglich.
"""

from __future__ import annotations

import base64
import io
import os
import re
import struct
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

MAX_MOOV_BYTES = 64 * 1024 * 1024
MAX_BOXES = 20_000
MAX_TOP_LEVEL_BOXES = 4_096
MAX_DEPTH = 12
MAX_VALUE_BYTES = 4_096
SNIFF_BYTES = 64 * 1024

# Ab hier gilt ein Datum als ungültig (Kameras ohne Uhr schreiben 0 = 1904 bzw. 1970)
_MIN_VALID_YEAR = 1990
_MAC_EPOCH = datetime(1904, 1, 1, tzinfo=UTC)
# Gleiche Annahme wie Takeout und Uploadtag: UTC-Zeiten ohne Offset gelten in Zürich
_FALLBACK_ZONE = ZoneInfo("Europe/Zurich")

# ftyp-Marken: MP4 (ISO-BMFF) bzw. QuickTime. HEIF-Marken (Bilder) gehören nicht dazu.
_MP4_BRANDS = frozenset(
    {b"isom", b"iso2", b"iso3", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"M4VH", b"M4VP", b"mmp4", b"MSNV",
     b"3gp4", b"3gp5", b"3gp6", b"3g2a", b"XAVC", b"dby1"}
)
_QT_BRANDS = frozenset({b"qt  "})
# Alte QuickTime-Dateien ohne ftyp beginnen mit einer dieser Boxen
_QT_LEADING_BOXES = frozenset({b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot"})
_CONTAINER_BOXES = frozenset({b"moov", b"trak", b"mdia", b"minf", b"stbl", b"udta", b"edts", b"dinf"})
_TEXT_HANDLERS = frozenset({b"text", b"sbtl", b"subt", b"clcp"})
_DATA_HANDLERS = frozenset({b"meta", b"camm", b"tmcd"})
# Telemetrie-Codecs (GoPro GPMF, Kamera-Bewegung/GPS, Sony Echtzeit-Metadaten)
_TELEMETRY_CODECS = frozenset({b"gpmd", b"camm", b"rtmd", b"mett", b"metx", b"tx3g", b"text", b"wvtt", b"stpp", b"c608"})

_UNHANDLED_LOCATION_BOXES = frozenset({b"loci", b"XMP_", b"uuid"})
_TOP_LEVEL_METADATA = frozenset({b"uuid", b"meta", b"udta", b"XMP_"})
_APPLE_LOCATION_KEYS = frozenset({"com.apple.quicktime.location.ISO6709"})
# QuickTime-Texte, die Gerät oder Software nennen (Link-Policy «Kamera»)
_CAMERA_TEXT_ATOMS = frozenset({b"\xa9mak", b"\xa9mod", b"\xa9swr", b"\xa9too", b"\xa9fmt", b"\xa9inf"})
# udta-Kinder, die der Parser selbst auswertet oder die nichts Persönliches enthalten
_KNOWN_UDTA_BOXES = frozenset({b"meta", b"hnti", b"name", b"chpl", b"free", b"skip", b"\x00\x00\x00\x00"})


# Genauigkeit der Ortung (Zahl, kein Ort) - alle anderen location.*-Schlüssel (Name, Text,
# Rolle …) gelten als Standort und erzwingen die bereinigte Fassung
_LOCATION_ACCURACY_KEYS = frozenset({"com.apple.quicktime.location.accuracy.horizontal", "com.apple.quicktime.location.accuracy.vertical"})
_HARMLESS_KEYS = frozenset({
    "com.apple.quicktime.content.identifier", "com.apple.quicktime.live-photo.auto", "com.apple.quicktime.live-photo.vitality-score",
    "com.apple.quicktime.live-photo.vitality-scoring-version", "com.apple.quicktime.full-frame-rate-playback-intent",
})


def _overlay_group(key: str) -> str | None:
    """Datum, Kamera oder (Standort/unbedenklich) None für einen mdta-Schlüssel (Apple, Android)."""
    lowered = key.lower()
    if key in _APPLE_LOCATION_KEYS:
        return None
    if lowered.startswith("com.apple.quicktime.location.") and lowered not in _LOCATION_ACCURACY_KEYS:
        return "location"
    if lowered.endswith("creationdate") or lowered.endswith(".date") or "datetime" in lowered:
        return "date"
    if lowered.startswith("com.apple.quicktime.location.") or lowered in _HARMLESS_KEYS:
        return None
    if any(part in lowered for part in ("make", "model", "software", "camera", "lens", "serial", "manufacturer", "version", "device")):
        return "camera"
    # Unbekannter Schlüssel: vorsichtshalber wie Kamera behandeln (beim Ausblenden mit weg)
    return "camera"
_ISO6709 = re.compile(r"^\s*([+-]\d{1,2}(?:\.\d+)?)([+-]\d{1,3}(?:\.\d+)?)([+-]\d+(?:\.\d+)?)?")
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?$")


class ContainerError(ValueError):
    """Datei ist kein lesbares MP4/MOV (Grenzen überschritten oder Struktur kaputt)."""


@dataclass
class Region:
    """Ein Standortwert in der Datei: absolute Position, Länge, ursprüngliche Bytes."""

    offset: int
    length: int
    original: bytes

    def as_json(self, *, keep_original: bool) -> dict:
        data: dict = {"offset": self.offset, "length": self.length}
        if keep_original:
            data["original"] = base64.b64encode(self.original).decode("ascii")
        return data


@dataclass
class OverlayRegion:
    """Ein Datums- oder Kamerawert, den ein öffentlicher Link ausblenden kann (1.10, WP6b): absolute
    Position, Länge, Füllung (``z`` = Nullbytes für Zeitstempel, ``s`` = Leerzeichen für Text)."""

    offset: int
    length: int
    fill: str = "z"

    def as_json(self) -> list:
        return [self.offset, self.length, self.fill]


@dataclass
class VideoContainerInfo:
    mime_type: str
    brand: str | None = None
    duration_ms: int | None = None
    width: int | None = None
    height: int | None = None
    rotation: int | None = None
    taken_at: datetime | None = None  # «floating» Ortszeit, ohne tzinfo (Konvention exif_taken_at)
    taken_offset: str | None = None  # "+02:00"
    camera_make: str | None = None
    camera_model: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    altitude_m: float | None = None
    # Apple-Kennung eines Live-Photo-Clips (com.apple.quicktime.content.identifier); das Standbild
    # trägt dieselbe in der MakerNote (apple_media.image_content_identifier)
    content_identifier: str | None = None
    has_telemetry: bool = False
    has_video_track: bool = False
    location_regions: list[Region] = field(default_factory=list)
    # Öffentliche Links (WP6b): wo Datum und Kamera stehen. overlay_complete=False heisst, die Datei
    # hat Metadaten, die der Parser nicht einordnet - ein Link, der etwas ausblendet, liefert dann die
    # bereinigte Fassung (ohne alle Metadaten) statt des überlagerten Originals.
    date_regions: list[OverlayRegion] = field(default_factory=list)
    camera_regions: list[OverlayRegion] = field(default_factory=list)
    overlay_complete: bool = True

    def overlay_json(self) -> dict:
        return {
            "date": [region.as_json() for region in self.date_regions],
            "camera": [region.as_json() for region in self.camera_regions],
            "complete": self.overlay_complete,
        }


# ── Erkennen ─────────────────────────────────────────────────────────────────────────────────


def sniff_video_mime(head: bytes) -> str | None:
    """MIME-Typ nach Signatur (nie Dateiname/Content-Type): video/mp4, video/quicktime oder None."""
    if len(head) < 12:
        return None
    kind = head[4:8]
    if kind == b"ftyp":
        major = head[8:12]
        if major in _QT_BRANDS:
            return "video/quicktime"
        if major in _MP4_BRANDS:
            return "video/mp4"
        return None
    if kind in _QT_LEADING_BOXES:
        size = struct.unpack(">I", head[:4])[0]
        if size in (0, 1) or size >= 8:
            return "video/quicktime"
    return None


def sniff_video_file(path: Path) -> str | None:
    with path.open("rb") as handle:
        return sniff_video_mime(handle.read(SNIFF_BYTES))


# ── Box-Walk ─────────────────────────────────────────────────────────────────────────────────


class _Budget:
    def __init__(self) -> None:
        self.boxes = 0

    def tick(self) -> None:
        self.boxes += 1
        if self.boxes > MAX_BOXES:
            raise ContainerError("zu viele Boxen")


def _iter_boxes(buffer: bytes | memoryview, start: int, end: int, budget: _Budget):
    """(Typ, Inhaltsanfang, Boxende) der Kinder in buffer[start:end]."""
    position = start
    while position + 8 <= end:
        budget.tick()
        size, kind = struct.unpack_from(">I4s", buffer, position)
        header = 8
        if size == 1:
            if position + 16 > end:
                raise ContainerError("64-Bit-Grösse abgeschnitten")
            size = struct.unpack_from(">Q", buffer, position + 8)[0]
            header = 16
        elif size == 0:
            size = end - position
        if size < header or position + size > end:
            raise ContainerError("Boxgrösse ausserhalb der Elternbox")
        yield kind, position + header, position + size
        position += size


def _top_level(handle, file_size: int):
    """Box-Köpfe auf oberster Ebene, per Seek - ``mdat`` wird nie gelesen."""
    position = 0
    count = 0
    while position + 8 <= file_size:
        count += 1
        if count > MAX_TOP_LEVEL_BOXES:
            raise ContainerError("zu viele Boxen auf oberster Ebene")
        handle.seek(position)
        header = handle.read(16)
        if len(header) < 8:
            break
        size, kind = struct.unpack_from(">I4s", header, 0)
        header_size = 8
        if size == 1:
            if len(header) < 16:
                raise ContainerError("64-Bit-Grösse abgeschnitten")
            size = struct.unpack_from(">Q", header, 8)[0]
            header_size = 16
        elif size == 0:
            size = file_size - position
        if size < header_size or position + size > file_size:
            # Abgeschnittene letzte Box (z. B. unvollständiger Upload): nicht weiterlesen
            raise ContainerError("Boxgrösse ausserhalb der Datei")
        yield kind, position, header_size, size
        position += size


def _fixed_16_16(value: int) -> float:
    if value & 0x80000000:
        value -= 1 << 32
    return value / 65536.0


def _rotation_from_matrix(a: float, b: float, c: float, d: float) -> int:
    if abs(a) < 0.01 and abs(d) < 0.01:
        if b > 0 and c < 0:
            return 90
        if b < 0 and c > 0:
            return 270
    if a < 0 and d < 0:
        return 180
    return 0


def _parse_iso6709(text: str) -> tuple[float, float, float | None] | None:
    match = _ISO6709.match(text)
    if not match:
        return None
    try:
        lat, lon = float(match.group(1)), float(match.group(2))
        alt = float(match.group(3)) if match.group(3) else None
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return lat, lon, alt


def _parse_local_datetime(text: str) -> tuple[datetime, str | None] | None:
    """ISO-Datum mit optionalem Offset → (floating Ortszeit, "+HH:MM" oder None)."""
    match = _ISO_DATE.match(text.strip())
    if not match:
        return None
    try:
        local = datetime(*(int(match.group(i)) for i in range(1, 6)), int(match.group(6) or 0))
    except ValueError:
        return None
    zone = match.group(7)
    offset = None
    if zone == "Z":
        utc = local.replace(tzinfo=UTC)
        local_zurich = utc.astimezone(_FALLBACK_ZONE)
        return local_zurich.replace(tzinfo=None), _format_offset(local_zurich.utcoffset())
    if zone:
        digits = zone.replace(":", "")
        offset = f"{digits[0]}{digits[1:3]}:{digits[3:5]}"
    return local, offset


def _format_offset(delta: timedelta | None) -> str | None:
    if delta is None:
        return None
    total = int(delta.total_seconds() // 60)
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return f"{sign}{total // 60:02d}:{total % 60:02d}"


def _valid(local: datetime) -> bool:
    return _MIN_VALID_YEAR <= local.year and local <= datetime.now() + timedelta(days=2)


class _MoovParser:
    def __init__(self, buffer: bytes, base_offset: int, info: VideoContainerInfo) -> None:
        self.buffer = buffer
        self.base = base_offset  # absolute Dateiposition von buffer[0]
        self.info = info
        self.budget = _Budget()
        self.mvhd_created: datetime | None = None
        self.apple_date: tuple[datetime, str | None] | None = None
        self.qt_date: tuple[datetime, str | None] | None = None
        self.keys: list[str] = []
        self.video_dims: tuple[int, int, int] | None = None

    def parse(self, start: int, end: int) -> None:
        self._walk(start, end, depth=0, path=())

    def _walk(self, start: int, end: int, *, depth: int, path: tuple[bytes, ...]) -> None:
        if depth > MAX_DEPTH:
            raise ContainerError("zu tief verschachtelt")
        for kind, body, box_end in _iter_boxes(self.buffer, start, end, self.budget):
            if kind == b"mvhd":
                self._mvhd(body, box_end)
            elif kind == b"trak":
                self._trak(body, box_end, depth=depth + 1)
            elif kind == b"udta":
                self._walk(body, box_end, depth=depth + 1, path=(*path, kind))
            elif kind == b"meta":
                self._meta(body, box_end, depth=depth + 1)
            elif kind in (b"\xa9xyz",) and path and path[-1] == b"udta":
                self._qt_text_location(body, box_end)
            elif kind in (b"\xa9day", b"\xa9mak", b"\xa9mod") and path and path[-1] == b"udta":
                self._qt_text(kind, body, box_end)
            elif kind[:1] == b"\xa9" and path and path[-1] == b"udta":
                # Weitere QuickTime-Texte (Software, Encoder, Titel): beim Ausblenden der Kamera mit weg
                if kind in _CAMERA_TEXT_ATOMS:
                    self._qt_overlay("camera", body, box_end)
            elif path and path[-1] == b"udta" and kind not in _KNOWN_UDTA_BOXES and kind not in _UNHANDLED_LOCATION_BOXES:
                # Herstellerspezifische Box (Samsung, Xtra, …): nicht eingeordnet
                self.info.overlay_complete = False
            elif kind in _UNHANDLED_LOCATION_BOXES:
                # Standort in einem Format, das hier nicht an Ort und Stelle entfernt wird (3GPP
                # loci, XMP): wie eine Telemetriespur behandeln - ohne Standortrecht gibt es dann
                # nur die bereinigte Fassung (-map_metadata -1)
                self.info.has_telemetry = True

    def _mvhd(self, body: int, end: int) -> None:
        if body + 4 > end:
            return
        version = self.buffer[body]
        if version == 1 and body + 32 <= end:
            created, _modified, timescale, duration = struct.unpack_from(">QQIQ", self.buffer, body + 4)
        elif body + 20 <= end:
            created, _modified, timescale, duration = struct.unpack_from(">IIII", self.buffer, body + 4)
        else:
            return
        self._record_timestamps(body, version)
        if timescale > 0 and 0 < duration < (1 << 62):
            self.info.duration_ms = int(duration * 1000 // timescale)
        if created:
            try:
                moment = _MAC_EPOCH + timedelta(seconds=created)
            except OverflowError:
                moment = None
            if moment is not None:
                self.mvhd_created = moment

    def _record_timestamps(self, body: int, version: int) -> None:
        """Erstellungs- und Änderungszeit einer FullBox (mvhd/tkhd/mdhd) als Datumsbereich."""
        self.info.date_regions.append(OverlayRegion(self.base + body + 4, 16 if version == 1 else 8, "z"))

    def _timestamps_box(self, body: int, end: int) -> None:
        if body + 4 > end:
            return
        version = self.buffer[body]
        if body + 4 + (16 if version == 1 else 8) <= end:
            self._record_timestamps(body, version)

    def _overlay_value(self, group: str, start: int, stop: int) -> None:
        if stop <= start:
            return
        target = self.info.date_regions if group == "date" else self.info.camera_regions
        target.append(OverlayRegion(self.base + start, stop - start, "s"))

    def _trak(self, body: int, end: int, *, depth: int) -> None:
        if depth > MAX_DEPTH:
            raise ContainerError("zu tief verschachtelt")
        handler: bytes | None = None
        codec: bytes | None = None
        dims: tuple[int, int, int] | None = None
        stack = [(body, end, depth, b"trak")]
        while stack:
            start, stop, level, parent = stack.pop()
            if level > MAX_DEPTH:
                raise ContainerError("zu tief verschachtelt")
            for kind, child, child_end in _iter_boxes(self.buffer, start, stop, self.budget):
                if kind == b"tkhd":
                    dims = self._tkhd(child, child_end)
                    self._timestamps_box(child, child_end)
                elif kind == b"mdhd":
                    self._timestamps_box(child, child_end)
                elif kind == b"hdlr" and parent == b"mdia" and child + 12 <= child_end:
                    # Nur der Medien-Handler (QuickTime hat in minf zusätzlich einen Daten-Handler)
                    handler = bytes(self.buffer[child + 8:child + 12])
                elif kind == b"stsd" and child + 16 <= child_end:
                    codec = bytes(self.buffer[child + 12:child + 16])
                elif kind in (b"mdia", b"minf", b"stbl", b"edts"):
                    stack.append((child, child_end, level + 1, kind))
                elif kind in (b"udta", b"meta") and parent == b"trak":
                    # Metadaten auf Spurebene werden nicht ausgewertet: bereinigte Fassung erzwingen
                    self.info.has_telemetry = True
        if handler == b"vide":
            self.info.has_video_track = True
            if dims is not None and self.video_dims is None:
                self.video_dims = dims
        elif handler in _TEXT_HANDLERS or handler in _DATA_HANDLERS or (codec is not None and codec in _TELEMETRY_CODECS):
            if handler != b"tmcd":  # Zeitcode-Spur enthält keinen Standort
                self.info.has_telemetry = True

    def _tkhd(self, body: int, end: int) -> tuple[int, int, int] | None:
        if body + 4 > end:
            return None
        version = self.buffer[body]
        matrix_at = body + (52 if version == 1 else 40)
        if matrix_at + 44 > end:
            return None
        a, b, _u, c, d = struct.unpack_from(">iiiii", self.buffer, matrix_at)
        width_raw, height_raw = struct.unpack_from(">II", self.buffer, matrix_at + 36)
        width, height = int(width_raw >> 16), int(height_raw >> 16)
        if width <= 0 or height <= 0 or width > 16384 or height > 16384:
            return None
        rotation = _rotation_from_matrix(_fixed_16_16(a), _fixed_16_16(b), _fixed_16_16(c), _fixed_16_16(d))
        return width, height, rotation

    def _qt_overlay(self, group: str, body: int, end: int) -> None:
        found = self._qt_string(body, end)
        if found is None:
            self.info.overlay_complete = False
            return
        start = found[0]
        if start == body + 4:
            stop = start + struct.unpack_from(">H", self.buffer, body)[0]
            if stop < end:
                # Weitere Sprachfassungen im selben Atom: nicht abgedeckt
                self.info.overlay_complete = False
        else:
            start, stop = self._data_span(body, end)
        self._overlay_value(group, start, stop)

    def _qt_text(self, kind: bytes, body: int, end: int) -> None:
        self._qt_overlay("date" if kind == b"\xa9day" else "camera", body, end)
        value = self._qt_string(body, end)
        if value is None:
            return
        text = value[1]
        if kind == b"\xa9day":
            parsed = _parse_local_datetime(text)
            if parsed is not None:
                self.qt_date = parsed
        elif kind == b"\xa9mak":
            self.info.camera_make = self.info.camera_make or text.strip()[:200] or None
        elif kind == b"\xa9mod":
            self.info.camera_model = self.info.camera_model or text.strip()[:200] or None

    def _qt_string(self, body: int, end: int) -> tuple[int, str] | None:
        """QuickTime-udta-Text: Länge (2) + Sprache (2) + Text. Gibt (Position, Text) zurück."""
        if body + 4 > end:
            return None
        length = struct.unpack_from(">H", self.buffer, body)[0]
        start = body + 4
        if length == 0 or length > MAX_VALUE_BYTES or start + length > end:
            # iTunes-Stil: data-Box im ©-Atom
            return self._data_box_string(body, end)
        return start, bytes(self.buffer[start:start + length]).decode("utf-8", "replace")

    def _data_box_string(self, body: int, end: int) -> tuple[int, str] | None:
        for kind, child, child_end in _iter_boxes(self.buffer, body, end, self.budget):
            if kind == b"data" and child + 8 <= child_end:
                start = child + 8
                length = child_end - start
                if 0 < length <= MAX_VALUE_BYTES:
                    return start, bytes(self.buffer[start:child_end]).decode("utf-8", "replace")
        return None

    def _qt_text_location(self, body: int, end: int) -> None:
        found = self._qt_string(body, end)
        if found is None:
            # Standort nicht vollständig lesbar (z. B. Wert über MAX_VALUE_BYTES, keine data-Box):
            # nie stehen lassen - nur die bereinigte Fassung (Security-Review 1.10)
            self.info.has_telemetry = True
            return
        start, text = found
        length = struct.unpack_from(">H", self.buffer, body)[0]
        # Klassisch: Länge aus dem Kopf; iTunes-Stil (data-Box): bis zum Ende der Box
        stop = start + length if start == body + 4 else self._data_end(body, end)
        if start != body + 4 and sum(1 for kind, _c, _e in _iter_boxes(self.buffer, body, end, self.budget) if kind == b"data") != 1:
            # Mehrere data-Boxen: nur die erste wird erfasst → bereinigte Fassung
            self.info.has_telemetry = True
        self._record_location(text, start, stop)

    def _record_location(self, text: str, start: int, stop: int) -> None:
        if stop <= start:
            return
        parsed = _parse_iso6709(text)
        if parsed is not None and self.info.latitude is None:
            self.info.latitude, self.info.longitude, self.info.altitude_m = parsed
        # Bereich immer erfassen, auch wenn der Wert nicht lesbar ist (sicher ist sicher)
        self.info.location_regions.append(
            Region(offset=self.base + start, length=stop - start, original=bytes(self.buffer[start:stop]))
        )

    def _meta(self, body: int, end: int, *, depth: int) -> None:
        """QuickTime-mdta-Metadaten (Apple): keys + ilst. MP4-«meta» (FullBox) hat 4 Byte Kopf."""
        if depth > MAX_DEPTH:
            raise ContainerError("zu tief verschachtelt")
        # QuickTime: Kinder beginnen direkt; MP4/iTunes: FullBox mit 4 Byte Version/Flags davor
        start = body
        if body + 12 <= end and self.buffer[body + 4:body + 8] != b"hdlr" and (
            self.buffer[body + 8:body + 12] == b"hdlr" or self.buffer[body:body + 4] == b"\x00\x00\x00\x00"
        ):
            start = body + 4
        keys: list[str] = []
        ilst: tuple[int, int] | None = None
        for kind, child, child_end in _iter_boxes(self.buffer, start, end, self.budget):
            if kind == b"keys" and child + 8 <= child_end:
                count = struct.unpack_from(">I", self.buffer, child + 4)[0]
                position = child + 8
                for _ in range(min(count, 512)):
                    if position + 8 > child_end:
                        break
                    size = struct.unpack_from(">I", self.buffer, position)[0]
                    if size < 8 or position + size > child_end:
                        break
                    keys.append(bytes(self.buffer[position + 8:position + size]).decode("utf-8", "replace"))
                    position += size
            elif kind == b"ilst":
                ilst = (child, child_end)
            elif kind not in (b"hdlr", b"free", b"skip", b"pitm"):
                # xml/bxml (z. B. Sony NonRealTimeMeta), ID32, idat/iloc: nicht ausgewertet, kann
                # Datum, Gerät oder Standort enthalten → nur die bereinigte Fassung (Review 1.10 M1)
                self.info.has_telemetry = True
        if ilst is None:
            return
        for kind, child, child_end in _iter_boxes(self.buffer, ilst[0], ilst[1], self.budget):
            index = struct.unpack(">I", kind)[0]
            key = keys[index - 1] if 0 < index <= len(keys) else None
            if kind in (b"\xa9xyz", b"\xa9day", b"\xa9mak", b"\xa9mod"):
                key = {b"\xa9xyz": "com.apple.quicktime.location.ISO6709", b"\xa9day": "com.apple.quicktime.creationdate",
                       b"\xa9mak": "com.apple.quicktime.make", b"\xa9mod": "com.apple.quicktime.model"}[kind]
            if key is None and kind[:1] == b"\xa9":
                if kind in _CAMERA_TEXT_ATOMS:
                    self._overlay_value("camera", *self._data_span(child, child_end))
                continue
            if key is None:
                self.info.overlay_complete = False
                continue
            group = _overlay_group(key)
            if group == "location":
                self.info.has_telemetry = True
            elif group is not None:
                self._overlay_value(group, *self._data_span(child, child_end))
            value = self._data_box_string(child, child_end)
            if value is None:
                continue
            value_start, text = value
            value_end = self._data_end(child, child_end)
            if key in _APPLE_LOCATION_KEYS:
                self._record_location(text, value_start, value_end)
            elif key == "com.apple.quicktime.creationdate":
                parsed = _parse_local_datetime(text)
                if parsed is not None:
                    self.apple_date = parsed
            elif key == "com.apple.quicktime.make":
                self.info.camera_make = text.strip()[:200] or self.info.camera_make
            elif key == "com.apple.quicktime.model":
                self.info.camera_model = text.strip()[:200] or self.info.camera_model
            elif key == "com.apple.quicktime.content.identifier":
                self.info.content_identifier = text.strip()[:128] or None

    def _data_span(self, body: int, end: int) -> tuple[int, int]:
        """Wertebereich der data-Box (nach Typ und Locale) - (0, 0), wenn keine da ist. Mehrere
        Werte (weitere data-Boxen, Sprachen) deckt die Überlagerung nicht ab: dann unvollständig."""
        span = (0, 0)
        for kind, child, child_end in _iter_boxes(self.buffer, body, end, self.budget):
            if kind == b"data" and child + 8 <= child_end and span == (0, 0):
                span = (child + 8, child_end)
            elif kind not in (b"mean", b"name"):
                self.info.overlay_complete = False
        return span

    def _data_end(self, body: int, end: int) -> int:
        for kind, child, child_end in _iter_boxes(self.buffer, body, end, self.budget):
            if kind == b"data":
                return child_end
        return end

    def finish(self) -> None:
        if self.video_dims is not None:
            width, height, rotation = self.video_dims
            self.info.rotation = rotation
            if rotation in (90, 270):
                width, height = height, width
            self.info.width, self.info.height = width, height
        # Datumsregeln: Apple-Erstellungsdatum (mit Offset) → ©day → mvhd (UTC, nach Zürich)
        for candidate in (self.apple_date, self.qt_date):
            if candidate is not None and _valid(candidate[0]):
                self.info.taken_at, self.info.taken_offset = candidate
                return
        if self.mvhd_created is not None:
            local = self.mvhd_created.astimezone(_FALLBACK_ZONE)
            floating = local.replace(tzinfo=None)
            if _valid(floating):
                self.info.taken_at = floating
                self.info.taken_offset = _format_offset(local.utcoffset())


def parse_video_file(path: Path) -> VideoContainerInfo:
    """Liest die Metadaten eines MP4/MOV. Wirft ContainerError bei nicht lesbaren Dateien."""
    with path.open("rb") as handle:
        return _parse_video_handle(handle, path.stat().st_size)


def parse_video_bytes(content: bytes) -> VideoContainerInfo:
    """Wie parse_video_file für einen Clip im Speicher (Live-Photo-Clips aus ZIPs, max. 30 MB)."""
    return _parse_video_handle(io.BytesIO(content), len(content))


def clip_content_identifier(source: bytes | Path) -> str | None:
    """Apple-Kennung eines Live-Photo-Clips, None ohne Kennung oder bei unlesbarer Datei."""
    try:
        info = parse_video_bytes(source) if isinstance(source, bytes) else parse_video_file(source)
    except (ContainerError, OSError):
        return None
    return info.content_identifier


def _parse_video_handle(handle, file_size: int) -> VideoContainerInfo:
    mime = sniff_video_mime(handle.read(SNIFF_BYTES))
    if mime is None:
        raise ContainerError("kein MP4/MOV")
    info = VideoContainerInfo(mime_type=mime)
    moov: tuple[int, int, int] | None = None
    extra_metadata = False
    for kind, position, header_size, size in _top_level(handle, file_size):
        if kind == b"ftyp" and size >= header_size + 4:
            handle.seek(position + header_size)
            info.brand = handle.read(4).decode("latin-1", "replace")
        elif kind == b"moov":
            if size > MAX_MOOV_BYTES:
                raise ContainerError("moov zu gross")
            if moov is not None:
                raise ContainerError("mehrere moov-Boxen")
            moov = (position, header_size, size)
        elif kind in _TOP_LEVEL_METADATA:
            # XMP-uuid, meta/udta ausserhalb von moov: nicht ausgewertet → bereinigte Fassung
            extra_metadata = True
    if moov is None:
        raise ContainerError("keine moov-Box")
    position, header_size, size = moov
    handle.seek(position)
    buffer = handle.read(size)
    if len(buffer) != size:
        raise ContainerError("moov abgeschnitten")
    parser = _MoovParser(buffer, position, info)
    try:
        parser.parse(header_size, size)
        parser.finish()
    except (OverflowError, ValueError, IndexError, struct.error) as exc:
        # Extremwerte (Datum im Jahr 9999, kaputte Felder): nicht lesbar statt Abbruch des Jobs
        raise ContainerError("Metadaten nicht lesbar") from exc
    if extra_metadata:
        info.has_telemetry = True
    if not info.has_video_track:
        raise ContainerError("keine Videospur")
    return info


# ── Standort entfernen und wieder einsetzen ─────────────────────────────────────────────────


def strip_location_in_place(path: Path, regions: list[Region]) -> None:
    """Überschreibt die Standortwerte mit Leerzeichen (gleiche Länge). Prüft vorher, dass an der
    Stelle noch genau die erfassten Bytes stehen - sonst wird nichts geschrieben."""
    if not regions:
        return
    with path.open("r+b") as handle:
        for region in regions:
            handle.seek(region.offset)
            if handle.read(region.length) != region.original:
                raise ContainerError("Standortbereich hat sich verändert")
        for region in regions:
            handle.seek(region.offset)
            handle.write(b" " * region.length)
        handle.flush()
        os.fsync(handle.fileno())


def regions_from_json(data: list[dict] | None) -> list[tuple[int, bytes]]:
    """(Offset, ursprüngliche Bytes) aus video_asset.meta_regions['location'] - nur Einträge mit
    gespeichertem Original (ohne include_gps wird kein Original aufbewahrt)."""
    patches: list[tuple[int, bytes]] = []
    for entry in data or []:
        original = entry.get("original")
        offset = entry.get("offset")
        length = entry.get("length")
        if not isinstance(original, str) or not isinstance(offset, int) or not isinstance(length, int) or offset < 0:
            continue
        try:
            raw = base64.b64decode(original, validate=True)
        except ValueError:
            continue
        if len(raw) == length:
            patches.append((offset, raw))
    return sorted(patches)


def patch_chunks(chunks, start: int, patches: list[tuple[int, bytes]]):
    """Strom von Bytes ab Dateiposition ``start`` mit eingesetzten Originalbytes (Range-tauglich:
    nur die Bytes in den gespeicherten Bereichen ändern sich, die Länge bleibt gleich)."""
    position = start
    for chunk in chunks:
        if patches:
            chunk_end = position + len(chunk)
            buffer = None
            for offset, raw in patches:
                if offset >= chunk_end or offset + len(raw) <= position:
                    continue
                if buffer is None:
                    buffer = bytearray(chunk)
                begin = max(offset, position)
                finish = min(offset + len(raw), chunk_end)
                buffer[begin - position:finish - position] = raw[begin - offset:finish - offset]
            if buffer is not None:
                chunk = bytes(buffer)
        position += len(chunk)
        yield chunk


def overlay_patches(data: dict | None, *, hide_date: bool, hide_camera: bool) -> list[tuple[int, bytes]] | None:
    """Ersatzbytes für einen öffentlichen Link aus video_asset.meta_regions['overlay']. None: die
    Datei lässt sich nicht sicher überlagern (vor 1.10 gespeichert oder nicht eingeordnete
    Metadaten) - dann die bereinigte Fassung ausliefern."""
    # Erst die Vollständigkeit: nicht eingeordnete Metadaten (können einen Ort enthalten) gehen nie
    # unbereinigt an einen Link, auch wenn er Datum und Kamera teilt (Review 1.10 M1)
    if not isinstance(data, dict) or data.get("complete") is not True:
        return None
    if not (hide_date or hide_camera):
        return []
    patches: list[tuple[int, bytes]] = []
    for group, wanted in (("date", hide_date), ("camera", hide_camera)):
        if not wanted:
            continue
        entries = data.get(group)
        if not isinstance(entries, list):
            return None
        for entry in entries:
            if not (isinstance(entry, list) and len(entry) == 3):
                return None
            offset, length, fill = entry
            if not (isinstance(offset, int) and isinstance(length, int) and 0 <= offset and 0 < length <= MAX_VALUE_BYTES):
                return None
            patches.append((offset, (b" " if fill == "s" else b"\x00") * length))
    return sorted(patches)
