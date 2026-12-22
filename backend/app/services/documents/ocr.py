"""OCR-Fallback für gescannte PDFs: pdftoppm (Poppler) rendert Seiten als Graustufenbild,
Tesseract erkennt den Text. Beides läuft im Sandbox-Kindprozess. Fehlt eines der Programme,
liefert ocr_available() False und die Extraktion endet mit Status ocr_required."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.services.documents import sandbox
from app.services.documents.content import ParsedContent, paragraph

PREFERRED_LANGUAGES = ("deu", "eng", "fra", "ita")
RENDER_DPI = 200


def ocr_available() -> bool:
    return shutil.which("tesseract") is not None and shutil.which("pdftoppm") is not None


def _languages() -> str:
    try:
        output = subprocess.run(["tesseract", "--list-langs"], capture_output=True, timeout=20, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return "eng"
    installed = {line.strip() for line in output.decode("utf-8", "replace").splitlines()[1:]}
    selected = [lang for lang in PREFERRED_LANGUAGES if lang in installed]
    return "+".join(selected) if selected else "eng"


def tesseract_version() -> str:
    try:
        output = subprocess.run(["tesseract", "--version"], capture_output=True, timeout=20, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    first = output.decode("utf-8", "replace").splitlines()[:1]
    return first[0].replace("tesseract", "").strip() if first else "unknown"


def ocr_pdf(data: bytes, *, page_count: int, work_dir: Path, limits: sandbox.Limits) -> ParsedContent:
    source = work_dir / "input.pdf"
    source.write_bytes(data)
    pages_dir = work_dir / "pages"
    pages_dir.mkdir(exist_ok=True)
    sandbox.run(
        ["pdftoppm", "-r", str(RENDER_DPI), "-gray", "-f", "1", "-l", str(page_count), str(source), str(pages_dir / "page")],
        work_dir=work_dir, limits=limits, confine=sandbox.document_confinement(sandbox.TOOL_CONFINEMENT),
    )
    languages = _languages()
    blocks = []
    images = sorted(pages_dir.glob("page-*.pgm"), key=lambda path: int(re.search(r"-(\d+)\.pgm$", path.name).group(1)))
    for image in images:
        page_number = int(re.search(r"-(\d+)\.pgm$", image.name).group(1))
        result = sandbox.run(
            ["tesseract", str(image), "stdout", "-l", languages, "--psm", "3"],
            work_dir=work_dir, limits=limits, confine=sandbox.document_confinement(sandbox.TOOL_CONFINEMENT),
        )
        text = result.stdout.decode("utf-8", "replace")
        for part in re.split(r"\n[ \t]*\n", text):
            if part.strip():
                blocks.append(paragraph(part, page=page_number))
        image.unlink(missing_ok=True)
    return ParsedContent(
        parser="pdf+ocr",
        parser_version=f"tesseract-{tesseract_version()}",
        blocks=blocks,
        page_count=page_count,
        warnings=["ocr_text_unverified"],
        ocr_applied=True,
    )



@dataclass
class ImageOcrResult:
    parsed: ParsedContent
    # Zuschnitt (B+): erkannter Vorschlag und tatsächlich angewendete Ecken (relativ, 0..1)
    detected: dict | None = None
    applied: list | None = None
    # Vorschaubild des Zuschnitts (PNG) für die Anzeige, None ohne Zuschnitt
    preview_png: bytes | None = None


def ocr_image(data: bytes, *, work_dir: Path, limits: sandbox.Limits, crop_mode="auto") -> ParsedContent:
    return ocr_image_with_crop(data, work_dir=work_dir, limits=limits, crop_mode=crop_mode).parsed


def ocr_image_with_crop(data: bytes, *, work_dir: Path, limits: sandbox.Limits, crop_mode="auto") -> ImageOcrResult:
    """Texterkennung in einem Bild (1.19, Paket B: Dateien-/Abgabe-Uploads, nie die Foto-Galerie).
    Zwei Kindprozesse: Aufbereitung (Dekodieren inkl. HEIC, EXIF-Drehung, Graustufen, Verkleinern,
    B+: Rand erkennen, entzerren, zuschneiden; parsers/image.py unter PARSER_CONFINEMENT), danach
    Tesseract auf dem zugeschnittenen bzw. ganzen Bild. ``crop_mode``: ``"auto"``, ``"none"`` oder
    vier Ecken (siehe parsers/image.prepare_with_crop)."""
    source = work_dir / "input.img"
    source.write_bytes(data)
    mode_file = work_dir / "crop-mode.json"
    mode_file.write_text(json.dumps(crop_mode), encoding="utf-8")
    sandbox.run(
        sandbox.python_entry_args("prepare-image", str(source), str(work_dir), str(mode_file)),
        work_dir=work_dir, limits=limits, confine=sandbox.document_confinement(sandbox.PARSER_CONFINEMENT),
    )
    source.unlink(missing_ok=True)
    meta = json.loads((work_dir / "crop.json").read_text(encoding="utf-8"))
    cropped = work_dir / "cropped.png"
    target = cropped if cropped.exists() else work_dir / "prepared.png"
    result = sandbox.run(
        ["tesseract", str(target), "stdout", "-l", _languages(), "--psm", "3"],
        work_dir=work_dir, limits=limits, confine=sandbox.document_confinement(sandbox.TOOL_CONFINEMENT),
    )
    text = result.stdout.decode("utf-8", "replace")
    blocks = [paragraph(part, page=1) for part in re.split(r"\n[ \t]*\n", text) if part.strip()]
    preview_file = work_dir / "crop-preview.png"
    preview_png = preview_file.read_bytes() if preview_file.exists() else None
    for leftover in ("prepared.png", "cropped.png", "crop-preview.png"):
        (work_dir / leftover).unlink(missing_ok=True)
    warnings = ["ocr_text_unverified"] + (["auto_cropped"] if meta.get("applied") else [])
    parsed = ParsedContent(
        parser="image+ocr",
        parser_version=f"tesseract-{tesseract_version()}",
        blocks=blocks,
        page_count=1,
        warnings=warnings,
        ocr_applied=True,
    )
    return ImageOcrResult(parsed=parsed, detected=meta.get("detected"), applied=meta.get("applied"), preview_png=preview_png)
