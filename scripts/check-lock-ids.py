#!/usr/bin/env python3
"""Prüft das Register der Postgres-Advisory-Lock-IDs (backend/app/core/lock_ids.py).

    python3 scripts/check-lock-ids.py

1. Keine doppelten Werte im Register (Namensräume 9091000xx und Ein-Schlüssel-IDs 2026000xx).
2. Keine Literal-Lock-IDs ausserhalb des Registers: Zahlen im Muster 9091xxxxx/2026xxxxx in
   Backend-/Abgabebox-/Worker-Code (Kommentare und Docstrings zählen nicht), ebenso Literale direkt in
   ``pg_advisory_*lock(<Zahl>)``. Ausnahmen: die in ``MIRRORED_CONSTANTS`` genannten Kopien (Dienste
   mit eigenem Build-Kontext) - dort muss der Wert dem Register entsprechen. Migrationen und Tests
   sind ausgenommen (Migrationen halten historische IDs fest).
Läuft ohne Backend-Abhängigkeiten (liest das Register per ast).
"""
from __future__ import annotations

import ast
import io
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTER = "backend/app/core/lock_ids.py"
CODE_ROOTS = ("backend/app", "abgabebox-backend/app", "photo-analysis-worker/app")
LOCK_NUMBER = re.compile(r"^(?:9091\d{5}|2026\d{5})$")
LITERAL_CALL = re.compile(r"pg_(?:try_)?advisory_(?:xact_)?(?:lock|unlock)(?:_shared)?\(\s*\d+\s*[,)]")


def load_register() -> dict:
    """Literale Werte des Registers (ohne es zu importieren): Konstanten und Dict-Inhalte."""
    tree = ast.parse((ROOT / REGISTER).read_text(encoding="utf-8"))
    constants: dict[str, int] = {}
    dicts: dict[str, dict] = {}

    def value_of(node: ast.expr):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name) and node.id in constants:
            return constants[node.id]
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in dicts:
            return dicts[node.value.id].get(getattr(node.slice, "value", None))
        if isinstance(node, ast.Dict):
            return {key.value: value_of(item) for key, item in zip(node.keys, node.values) if isinstance(key, ast.Constant)}
        return None

    for node in tree.body:
        target = node.targets[0] if isinstance(node, ast.Assign) else node.target if isinstance(node, ast.AnnAssign) else None
        if not isinstance(target, ast.Name) or getattr(node, "value", None) is None:
            continue
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, int):
            constants[target.id] = node.value.value
        elif isinstance(node.value, ast.Dict):
            dicts[target.id] = value_of(node.value)
    return {"constants": constants, "dicts": dicts}


def check_register(register: dict) -> tuple[list[str], set[int]]:
    problems: list[str] = []
    seen: dict[int, str] = {}
    for group in ("LOCK_NAMESPACES", "BACKGROUND_LOCK_IDS", "EXTERNAL_LOCK_IDS", "RESERVED_LOCK_IDS"):
        for name, value in register["dicts"].get(group, {}).items():
            if not isinstance(value, int):
                problems.append(f"{REGISTER}: {group}[{name!r}] ist kein Zahlenliteral/keine bekannte Konstante")
                continue
            if value in seen:
                problems.append(f"{REGISTER}: Wert {value} doppelt ({seen[value]} und {group}[{name!r}])")
            seen[value] = f"{group}[{name!r}]"
    return problems, set(seen)


def numbers_in_code(path: Path) -> list[tuple[int, int]]:
    """(Zeile, Wert) aller Zahlen im Lock-ID-Muster, Kommentare und Strings ausgenommen."""
    found = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(path.read_text(encoding="utf-8")).readline):
            if token.type == tokenize.NUMBER and LOCK_NUMBER.match(token.string.replace("_", "")):
                found.append((token.start[0], int(token.string.replace("_", ""))))
    except (tokenize.TokenError, SyntaxError, UnicodeDecodeError):
        pass
    return found


def check_code(register: dict, values: set[int]) -> list[str]:
    problems: list[str] = []
    mirrors: dict[str, dict[str, int]] = register["dicts"].get("MIRRORED_CONSTANTS", {})  # type: ignore[assignment]
    for root_name in CODE_ROOTS:
        for path in sorted((ROOT / root_name).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if rel == REGISTER or "/alembic/" in rel or "__pycache__" in rel:
                continue
            allowed_lines: set[int] = set()
            if rel in mirrors:
                tree = ast.parse(path.read_text(encoding="utf-8"))
                expected = mirrors[rel]
                present: set[str] = set()
                for node in tree.body:
                    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and node.targets[0].id in expected:
                        name = node.targets[0].id
                        present.add(name)
                        if not (isinstance(node.value, ast.Constant) and node.value.value == expected[name]):
                            problems.append(f"{rel}:{node.lineno}: {name} muss {expected[name]} sein (Register {REGISTER}, MIRRORED_CONSTANTS)")
                        allowed_lines.add(node.lineno)
                for name in sorted(set(expected) - present):
                    problems.append(f"{rel}: Konstante {name} aus MIRRORED_CONSTANTS fehlt")
            for line, value in numbers_in_code(path):
                if line in allowed_lines:
                    continue
                hint = "Wert steht im Register" if value in values else "nicht im Register"
                problems.append(f"{rel}:{line}: Literal-Lock-ID {value} ({hint}) - aus {REGISTER} importieren")
            source = path.read_text(encoding="utf-8")
            for match in LITERAL_CALL.finditer(source):
                line = source.count("\n", 0, match.start()) + 1
                problems.append(f"{rel}:{line}: Zahl direkt im Advisory-Lock-Aufruf - Konstante aus {REGISTER} als Parameter binden")
    return problems


def main() -> int:
    register = load_register()
    problems, values = check_register(register)
    problems += check_code(register, values)
    if problems:
        print("Lock-IDs: Funde", file=sys.stderr)
        for line in problems:
            print(f"  - {line}", file=sys.stderr)
        return 1
    total = sum(len(register["dicts"].get(g, {})) for g in ("LOCK_NAMESPACES", "BACKGROUND_LOCK_IDS", "EXTERNAL_LOCK_IDS", "RESERVED_LOCK_IDS"))
    print(f"Lock-IDs: ok ({total} Einträge im Register)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
