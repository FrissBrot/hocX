"""Einstieg des isolierten Kindprozesses (siehe sandbox.py). Liest eine Eingabedatei, führt den
Parser aus und schreibt das normalisierte Inhaltsformat als JSON. Importiert bewusst nichts aus
app.core (keine Konfiguration, keine Datenbank, keine Secrets).

    python -I sandbox_entry.py extract <parser> <mime_type> <input> <output.json>
    python -I sandbox_entry.py prepare-image <input> <output.png>   (1.19, Texterkennung in Bildern)
    python -I sandbox_entry.py prepare-image <input> <work_dir> <mode.json>   (1.19 B+, mit Zuschnitt)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _load_app_package() -> None:
    """Paket ``app`` direkt aus seinem Ordner laden statt ``/app`` in sys.path aufzunehmen: unter
    Landlock (sandbox.PARSER_CONFINEMENT) ist nur der Code-Ordner lesbar, nicht ``/app`` mit den
    Speicherpfaden - der Import über sys.path müsste ``/app`` auflisten."""
    import importlib.util

    package_dir = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("app", package_dir / "__init__.py", submodule_search_locations=[str(package_dir)])
    module = importlib.util.module_from_spec(spec)
    sys.modules["app"] = module
    spec.loader.exec_module(module)


def main(argv: list[str]) -> int:
    _load_app_package()
    from app.services.documents.content import build_content
    from app.services.documents.parsers import get_parser

    if len(argv) in (4, 5) and argv[1] == "prepare-image":
        from app.services.documents.parsers.image import run_prepare

        run_prepare(argv[2:])
        return 0
    if len(argv) != 6 or argv[1] != "extract":
        print("usage: sandbox_entry.py extract <parser> <mime_type> <input> <output>", file=sys.stderr)
        return 2
    _, _, parser_name, mime_type, input_path, output_path = argv
    data = Path(input_path).read_bytes()
    parsed = get_parser(parser_name)(data)
    content = build_content(parsed, mime_type=mime_type)
    content["needs_ocr"] = parsed.needs_ocr
    Path(output_path).write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception as exc:  # noqa: BLE001 - Fehlertyp/-text für den Worker, ohne Dokumentinhalt
        print(f"{type(exc).__name__}: {str(exc)[:500]}", file=sys.stderr)
        sys.exit(1)
