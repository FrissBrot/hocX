"""Testmaterial für den Bild-/PDF-Import (1.19 I3): Terminlisten lokal gerendert (Pillow, nur in Tests),
in verschiedenen Layouts, schräg, mit Rauschen, als Foto auf dunklem Hintergrund und als PDF.
Keine echten Daten: Titel und Orte sind erfunden."""
from __future__ import annotations

import io
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import app.documents as _documents

FONT = Path(_documents.__file__).parent / "fonts" / "Inter-Regular.ttf"
FONT_BOLD = Path(_documents.__file__).parent / "fonts" / "Inter-Bold.ttf"


def _font(size: int, bold: bool = False):
    path = FONT_BOLD if bold and FONT_BOLD.exists() else FONT
    return ImageFont.truetype(str(path), size)


def render_table(rows: list[list[str]], *, columns: list[int], title: str | None = None, size: int = 30, width: int = 1800) -> Image.Image:
    """Tabelle: jede Zelle an der x-Position ihrer Spalte, Kopfzeile fett."""
    line_height = int(size * 1.9)
    height = 160 + line_height * (len(rows) + (2 if title else 0))
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    y = 80
    if title:
        draw.text((columns[0], y), title, font=_font(int(size * 1.3), True), fill=0)
        y += line_height * 2
    for index, row in enumerate(rows):
        for x, cell in zip(columns, row):
            draw.text((x, y), cell, font=_font(size, bold=index == 0), fill=0)
        y += line_height
    return image


def render_lines(lines: list[str], *, size: int = 30, width: int = 1600, indent: int = 80) -> Image.Image:
    line_height = int(size * 1.9)
    image = Image.new("L", (width, 160 + line_height * len(lines)), 255)
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        bold = bool(line) and line.isupper()
        draw.text((indent, 80 + index * line_height), line, font=_font(size, bold), fill=0)
    return image


def skew(image: Image.Image, degrees: float) -> Image.Image:
    return image.rotate(degrees, resample=Image.BICUBIC, expand=True, fillcolor=255)


def noise(image: Image.Image, *, amount: float = 0.04, seed: int = 7) -> Image.Image:
    rng = random.Random(seed)
    noisy = image.copy()
    pixels = noisy.load()
    width, height = noisy.size
    for _ in range(int(width * height * amount)):
        x, y = rng.randrange(width), rng.randrange(height)
        pixels[x, y] = rng.choice((0, 90, 180, 255))
    return noisy.filter(ImageFilter.GaussianBlur(0.6))


def photo(image: Image.Image, *, degrees: float = 4.0) -> Image.Image:
    """Wie ein Handyfoto eines Aushangs: Blatt leicht gedreht auf dunklem Hintergrund (Zuschnitt 1980)."""
    sheet = skew(image, degrees)
    background = Image.new("L", (sheet.width + 400, sheet.height + 400), 60)
    background.paste(sheet, (200, 200))
    return background


def png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def jpeg(image: Image.Image, quality: int = 80) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


def pdf(*pages: Image.Image) -> bytes:
    buffer = io.BytesIO()
    first, *rest = [page.convert("RGB") for page in pages]
    first.save(buffer, format="PDF", save_all=True, append_images=rest, resolution=150)
    return buffer.getvalue()


PROGRAM_TABLE = [
    ["Datum", "Anlass", "Zeit", "Ort"],
    ["Sa 13.03.2027", "Waldtag", "14:00-17:00", "Pfarreiheim"],
    ["Sa 27.03.2027", "Osterbasteln", "14:00-16:30", "Schulhaus"],
    ["Sa 24.04.2027", "Velotour", "09:00-16:00", "Bahnhof"],
    ["So 16.05.2027", "Familienbrunch", "10:00-13:00", "Turnhalle"],
    ["Sa 12.06.2027", "Elternabend", "19:30", "Pfarreiheim"],
]
PROGRAM_EXPECTED = [
    ("2027-03-13", "Waldtag", "14:00", "17:00", "Pfarreiheim"),
    ("2027-03-27", "Osterbasteln", "14:00", "16:30", "Schulhaus"),
    ("2027-04-24", "Velotour", "09:00", "16:00", "Bahnhof"),
    ("2027-05-16", "Familienbrunch", "10:00", "13:00", "Turnhalle"),
    ("2027-06-12", "Elternabend", "19:30", None, "Pfarreiheim"),
]
PROGRAM_LINES = [
    "JAHRESPROGRAMM 2027",
    "",
    "MÄRZ",
    "13. Waldtag 14-17 Uhr, Pfarreiheim",
    "27. Osterbasteln 14-16.30 Uhr, Schulhaus",
    "APRIL",
    "24. Velotour 9-16 Uhr, Bahnhof",
]
LINES_EXPECTED = [
    ("2027-03-13", "Waldtag", "14:00", "17:00", "Pfarreiheim"),
    ("2027-03-27", "Osterbasteln", "14:00", "16:30", "Schulhaus"),
    ("2027-04-24", "Velotour", "09:00", "16:00", "Bahnhof"),
]
