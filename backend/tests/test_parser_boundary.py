"""Parser-Grenze (1.14, Security-Register C-06): kein Dienst mit Netz, Datenbank oder Secrets öffnet
nicht vertrauenswürdige Bilder/Dokumente selbst - das Inventar (scripts/check-parser-boundary.py)
findet Image.open, cv2.imdecode/imread, pillow-heif, python-docx und pdfplumber ausserhalb des
Parser-Dienstes und der bereits eingegrenzten Worker."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(
    not (ROOT / "scripts" / "check-parser-boundary.py").is_file(), reason="nur mit ganzem Repository (CI), nicht im Test-Container"
)


def _checker():
    spec = importlib.util.spec_from_file_location("check_parser_boundary", ROOT / "scripts" / "check-parser-boundary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_decoder_outside_the_parser_service():
    assert _checker().main() == 0


def test_checker_finds_forbidden_decoders(tmp_path):
    checker = _checker()
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import pillow_heif\nfrom docx import Document\nimport cv2\nfrom PIL import Image\n"
        "Image.open(b'x')\ncv2.imdecode(b'x', 1)\nfrom app.parser.ops import images\n",
        encoding="utf-8",
    )
    problems = checker.violations(sample, "backend/app/services/sample.py")
    assert len(problems) == 5, problems
    assert checker.violations(sample, "backend/app/parser/ops/sample.py") == []
