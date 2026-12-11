"""Speicher des Parser-Dienstes (1.15): Budget nach geschätztem Dekodier-Speicher statt nach Bytes.

Vorfall (Test-Host, v1.14.0): «Container parser-worker was killed (out of memory)». Ein komprimiertes
JPEG, HEIC oder PNG ist klein, belegt dekodiert aber ein Vielfaches - gemessen (Kindprozess, über
dem Grundbedarf von ~90 MB): 48-MP-JPEG pHash +370 MB, 80-MP-PNG Vorschau +620 MB, 49-MP-PNG mit
Alphakanal pHash +750 MB. Das alte Budget (48 MB Eingabe-Bytes) liess zwei solche Aufgaben parallel
laufen, ``RLIMIT_AS`` (1536 MB) lag über dem Container-Limit: der cgroup-OOM schlug zu, bevor ein
Kind einen MemoryError bekam.

Darum (server.py):

1. Vor jeder Bildoperation liest das Kind mit ``probe`` nur den Kopf (Format, Abmessungen, Modus -
   kein Dekodieren, und nie im Dienst selbst). ``estimate`` rechnet daraus den Speicherbedarf
   (Bildpunkte nach draft-Verkleinerung bei JPEG x Bytes je Bildpunkt der Operation).
2. ``DecodeBudget`` lässt Aufgaben nur parallel laufen, solange ihre Schätzungen zusammen ins Budget
   passen; eine einzelne grössere Aufgabe läuft allein.
3. ``plan`` leitet Budget, Gleichzeitigkeit und ``RLIMIT_AS`` je Kind aus dem cgroup-Limit des
   Containers ab: ein Kind bekommt höchstens so viel Adressraum, wie neben Dienst und den übrigen
   Kindern frei ist - es scheitert also mit MemoryError («too_large»), bevor der Container voll ist.
4. Kinder, die nach einer Aufgabe mehr als ``CHILD_KEEP_BYTES`` belegen, werden sofort ersetzt statt
   bis zu ``CHILD_IDLE_SECONDS`` mit dem Restspeicher (glibc) im Leerlauf zu bleiben.

Nur Standardbibliothek; der Dienst dekodiert hier nichts.
"""

from __future__ import annotations

import collections
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


MB = 1024 * 1024

# Dienst (gemessen 30-115 MB, je nach gerade gehaltenen Eingaben), Healthcheck (eigener Python-Prozess,
# ~25 MB) und Reserve.
SERVICE_RESERVE_BYTES = 160 * MB
# Kind nach dem Laden der Bibliotheken ~80-95 MB; darüber wird es nach der Aufgabe ersetzt.
CHILD_KEEP_BYTES = 160 * MB
# Unter diesem Budget je zusätzlichem Platz lohnt Gleichzeitigkeit nicht (eine 48-MP-Aufgabe ~400 MB).
MIN_BUDGET_PER_SLOT = 192 * MB
# Ohne cgroup-Limit (Tests, Entwicklung ohne mem_limit)
DEFAULT_BUDGET_BYTES = 1024 * MB

CGROUP_V2_MAX = Path("/sys/fs/cgroup/memory.max")
CGROUP_V1_LIMIT = Path("/sys/fs/cgroup/memory/memory.limit_in_bytes")


def container_limit_bytes() -> int | None:
    """Speicherlimit des Containers (cgroup v2, sonst v1); None ohne Limit oder unlesbar."""
    for path in (CGROUP_V2_MAX, CGROUP_V1_LIMIT):
        try:
            raw = path.read_text(encoding="ascii").strip()
        except OSError:
            continue
        if raw == "max":
            return None
        try:
            value = int(raw)
        except ValueError:
            continue
        # cgroup v1 meldet «kein Limit» als sehr grosse Zahl
        return value if 0 < value < 1 << 50 else None
    return None


@dataclass(frozen=True)
class Plan:
    concurrency: int
    budget_bytes: int
    child_memory_bytes: int
    limit_bytes: int | None


def plan(concurrency: int, child_memory_bytes: int, limit_bytes: int | None) -> Plan:
    """Gleichzeitigkeit, Budget und RLIMIT_AS je Kind für ein Container-Limit.

    768 MB, 2 Plätze: 1 Platz, Budget 448 MB, RLIMIT_AS 608 MB (grosse Fotos: «too_large»).
    1536 MB (Release), 2 Plätze: 2 Plätze, Budget 1056 MB, RLIMIT_AS 1216 MB."""
    concurrency = max(1, concurrency)
    if limit_bytes is None:
        return Plan(concurrency, DEFAULT_BUDGET_BYTES, child_memory_bytes, None)
    usable = max(0, limit_bytes - SERVICE_RESERVE_BYTES)
    while concurrency > 1 and usable - concurrency * CHILD_KEEP_BYTES < concurrency * MIN_BUDGET_PER_SLOT:
        concurrency -= 1
    budget = max(64 * MB, usable - concurrency * CHILD_KEEP_BYTES)
    # Adressraum: alles, was neben Dienst und den übrigen (ruhenden) Kindern frei ist. Der virtuelle
    # Speicher eines Kindes liegt ~320 MB über dem belegten (Bibliotheken, gemessen 1.15) - belegt
    # bleibt es also deutlich darunter und bekommt MemoryError, bevor der Container voll ist.
    child_limit = max(256 * MB, usable - (concurrency - 1) * CHILD_KEEP_BYTES)
    return Plan(concurrency, budget, min(child_memory_bytes, child_limit), limit_bytes)


# ── Schätzung ───────────────────────────────────────────────────────────────────────────────────

# Operationen ohne Pixel-Dekodierung (Kopf/EXIF bzw. Prüfung): ohne probe, nach Bytes.
HEADER_ONLY_OPS = frozenset({"ping", "probe", "metadata", "asset_image"})
# Bildoperationen: Bytes je (wirksamem) Bildpunkt über dem Grundbedarf des Kindes, gemessen 1.15
# (Pillow 13, RGB-Bilder, Spitze ru_maxrss) plus ~20 % Reserve. Pillow hält RGB mit 4 Bytes je
# Bildpunkt; Drehen, Graustufen und Verkleinern legen Kopien an.
BYTES_PER_PIXEL: dict[str, float] = {
    "thumbnail": 9.5,  # PNG 80 MP: 7.7
    "phash": 9.5,  # JPEG 48 MP: 7.7
    "quality": 7.0,  # 5.8
    "duplicate_signature": 9.5,  # 7.7
    "display": 15.0,  # JPEG 48 MP nach draft: 12.5
    "decode_rgb": 14.0,  # JPEG 80 MP nach draft: 12
    "heic_to_jpeg": 10.0,  # HEIC 24 MP: 8
    "connector_preview": 12.0,
    "connector_original": 12.0,  # HEIC 24 MP: 9.9
    "sanitize": 16.0,
    "profile_image": 16.0,
    "website_logo": 16.0,
    "document_image": 16.0,
}
DEFAULT_BYTES_PER_PIXEL = 16.0
# Modi mit 1 bzw. 3 Kanälen; alle anderen (Alpha, Palette, 16/32 Bit) brauchen gemessen bis doppelt
# so viel (49-MP-PNG RGBA: pHash 15 Bytes je Bildpunkt).
_COMPACT_MODES = frozenset({"1", "L", "RGB", "YCbCr"})
# Feste Zuschläge: Bibliotheken/Puffer je Aufgabe; Nicht-Bild-Operationen (Word/PDF) nach Eingabe.
FIXED_BYTES = 16 * MB
DOCUMENT_BYTES_PER_INPUT_BYTE = 4

# draft() (JPEG): Zielbox je Operation - DCT-Verkleinerung um 1/2, 1/4 oder 1/8 beim Dekodieren.
_DRAFT_BOX = {
    "thumbnail": lambda params: (params.get("max_dimension", 480),) * 2,
    "display": lambda params: (params.get("width", 2048),) * 2,
    "decode_rgb": lambda params: (params.get("max_edge", 1600),) * 2,
    "connector_preview": lambda params: (1024, 1024),
    "website_logo": lambda params: (640, 128),
    "document_image": lambda params: (2400, 2400),
}


def _draft_scale(width: int, height: int, box: tuple[int, int]) -> int:
    """Wie Pillow JpegImageFile.draft: grösster Faktor 8/4/2/1, der die Box noch füllt."""
    try:
        box_width, box_height = (max(1, int(value)) for value in box)
    except (TypeError, ValueError):
        return 1
    scale = min(width // box_width, height // box_height)
    for factor in (8, 4, 2):
        if scale >= factor:
            return factor
    return 1


def estimate(op: str, params: dict[str, Any], header: dict[str, Any] | None, input_bytes: int) -> int:
    """Geschätzter Spitzenbedarf einer Aufgabe in Bytes (über dem Grundbedarf des Kindes).
    ``header``: Ergebnis von ``probe`` (format, width, height, mode) oder None (kein Bild/unlesbar).
    Die Eingabe zählt doppelt (im Dienst und im Kind)."""
    base = FIXED_BYTES + 2 * input_bytes
    if op in HEADER_ONLY_OPS:
        return base
    if not header:
        return base + DOCUMENT_BYTES_PER_INPUT_BYTE * input_bytes
    width, height = int(header.get("width") or 0), int(header.get("height") or 0)
    if width <= 0 or height <= 0:
        return base
    pixels = width * height
    box = _DRAFT_BOX.get(op)
    if box is not None and header.get("format") in ("JPEG", "MPO"):
        factor = _draft_scale(width, height, box(params))
        pixels = -(-width // factor) * -(-height // factor)
    per_pixel = BYTES_PER_PIXEL.get(op, DEFAULT_BYTES_PER_PIXEL)
    if header.get("mode") not in _COMPACT_MODES:
        per_pixel *= 2
    return base + int(pixels * per_pixel)


# ── Budget ──────────────────────────────────────────────────────────────────────────────────────


class DecodeBudget:
    """Laufende Aufgaben belegen ihre Schätzung; neue warten, bis sie hineinpassen. Eine Aufgabe
    über dem ganzen Budget läuft allein (``RLIMIT_AS`` des Kindes ist dann die Grenze). Wartende
    kommen der Reihe nach dran, damit kleine Aufgaben eine grosse nicht verdrängen."""

    def __init__(self, total_bytes: int) -> None:
        self.total = total_bytes
        self.used = 0
        self.running = 0
        self._waiting: collections.deque[object] = collections.deque()
        self._condition = threading.Condition()

    def acquire(self, amount: int, deadline: float) -> bool:
        ticket = object()
        with self._condition:
            self._waiting.append(ticket)
            try:
                while self._waiting[0] is not ticket or (self.running and self.used + amount > self.total):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    self._condition.wait(remaining)
                self.used += amount
                self.running += 1
                return True
            finally:
                self._waiting.remove(ticket)
                self._condition.notify_all()

    def release(self, amount: int) -> None:
        with self._condition:
            self.used -= amount
            self.running -= 1
            self._condition.notify_all()


def resident_bytes(pid: int) -> int | None:
    """Belegter, nicht freigebbarer Speicher eines Prozesses (RssAnon); None, wenn unlesbar."""
    try:
        with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as handle:
            for line in handle:
                if line.startswith("RssAnon:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None
