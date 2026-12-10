#!/usr/bin/env python3
"""Inventar der Dekodierer (1.14, Security-Register C-06): nicht vertrauenswürdige Bilder und
Dokumente öffnet nur der Parser-Dienst (backend/app/parser, Dienst parser-worker ohne Netz, DB und
Secrets).

    python3 scripts/check-parser-boundary.py

Schlägt fehl, wenn im Code von Backend, Abgabebox oder Foto-Worker ausserhalb der erlaubten Stellen

- ``Image.open`` (Pillow), ``cv2.imdecode``/``cv2.imread`` (OpenCV) aufgerufen,
- ``pillow_heif``, ``docx`` (python-docx), ``pdfplumber`` oder ``pdfminer`` importiert oder
- ``app.parser.ops`` (die Implementierungen im Kindprozess) importiert wird.

Erlaubt (je mit Begründung in ``ALLOWED``): der Parser-Dienst selbst und die bereits eingegrenzten
Worker (document-worker: Parser im Landlock-Kindprozess; media-worker: von ffmpeg in der Sandbox
erzeugte Standbilder). Tests sind ausgenommen. Läuft ohne Abhängigkeiten (ast).
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE_ROOTS = ("backend/app", "abgabebox-backend/app", "photo-analysis-worker/app")

# Pfad (relativ zum Repo, Präfix) -> Begründung
ALLOWED: dict[str, str] = {
    "backend/app/parser/": "Parser-Dienst (parser-worker): Kindprozess mit Landlock, seccomp und rlimits",
    "backend/app/services/documents/parsers/": "document-worker: Parser laufen nur in sandbox_entry.py unter Landlock (sandbox.py)",
    "backend/app/services/documents/sandbox_entry.py": "document-worker: Einstieg des Landlock-Kindprozesses",
    "backend/app/services/media_processing_service.py": "media-worker: Standbild, das ffmpeg in der Sandbox erzeugt hat (kein Upload)",
    "backend/app/services/live_pair_check.py": "media-worker: Standbild, das ffmpeg in der Sandbox erzeugt hat (kein Upload)",
}

FORBIDDEN_IMPORTS = ("pillow_heif", "docx", "pdfplumber", "pdfminer")
FORBIDDEN_CALLS = {("Image", "open"), ("cv2", "imdecode"), ("cv2", "imread"), ("cv2", "imdecodemulti"), ("cv2", "imreadmulti")}


def _allowed(relative: str) -> bool:
    return any(relative == prefix or relative.startswith(prefix) for prefix in ALLOWED)


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def violations(path: Path, relative: str) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
    except SyntaxError as exc:
        return [f"{relative}:{exc.lineno}: nicht lesbar ({exc.msg})"]
    found: list[str] = []
    in_parser = relative.startswith("backend/app/parser/")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            names = []
        for name in names:
            root = name.split(".")[0]
            if root in FORBIDDEN_IMPORTS and not _allowed(relative):
                found.append(f"{relative}:{node.lineno}: import {name} - Dekodierung gehört in den Parser-Dienst (app/parser)")
            if (name == "app.parser.ops" or name.startswith("app.parser.ops.")) and not in_parser:
                found.append(f"{relative}:{node.lineno}: import {name} - ausserhalb des Parser-Dienstes app.parser.client verwenden")
        if isinstance(node, ast.ImportFrom) and node.module == "app.parser" and not in_parser:
            if any(alias.name == "ops" for alias in node.names):
                found.append(f"{relative}:{node.lineno}: from app.parser import ops - app.parser.client verwenden")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner = _dotted(node.func.value).split(".")[-1]
            if (owner, node.func.attr) in FORBIDDEN_CALLS and not _allowed(relative):
                found.append(f"{relative}:{node.lineno}: {owner}.{node.func.attr}(...) - Dekodierung gehört in den Parser-Dienst (app/parser)")
    return found


def main() -> int:
    problems: list[str] = []
    checked = 0
    for code_root in CODE_ROOTS:
        for path in sorted((ROOT / code_root).rglob("*.py")):
            relative = path.relative_to(ROOT).as_posix()
            if "/tests/" in relative:
                continue
            checked += 1
            problems.extend(violations(path, relative))
    if problems:
        print("Parser-Grenze verletzt (C-06):", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print(f"Parser-Grenze: ok ({checked} Dateien)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
