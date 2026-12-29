"""Testlauf über Mitternacht (Schweizer Zeit): Tageskonstanten der Testmodule neu berechnen.

Viele Testmodule halten «heute» als Modulkonstante (``TODAY = swiss_today()``, ``LOCK = TODAY - ...``). pytest
importiert alle Module beim Sammeln; ein CI-Shard läuft bis ~30 Minuten. Beginnt er vor und endet er nach 00:00
Zürich, rechnet der Dienst (richtig) mit dem neuen Tag, die Konstante zeigt noch den alten - der Test schlägt fehl,
obwohl das Produkt stimmt (int-CI 28.12.2026, 22:50-23:19 UTC).

``refresh_if_day_changed()`` (autouse-Fixture in conftest.py) merkt sich den Schweizer Tag, für den die Konstanten
berechnet sind. Wechselt er, werden in allen geladenen Modulen unter ``tests/`` die Zuweisungen auf oberster Ebene
neu ausgeführt, die eine Uhr lesen (``swiss_today()``, ``date.today()``, ``datetime.now()``, ``utcnow()``) oder von
solchen Namen abhängen, dazu die ``from tests... import``-Zeilen (übernommene Konstanten). Funktionen lesen globale
Namen beim Aufruf und sehen damit den neuen Wert; Vorgabewerte von Parametern werden beim ``def`` gebunden und
dürfen deshalb keine solchen Konstanten enthalten (``tests/test_midnight_timezone.py`` prüft das).
"""
from __future__ import annotations

import ast
import sys
from datetime import date
from pathlib import Path
from types import CodeType, ModuleType

from app.core.swiss_date import swiss_today

TESTS_ROOT = Path(__file__).resolve().parent
_CLOCK_NAMES = {"swiss_today", "today_local"}
_CLOCK_ATTRS = {"today", "now", "utcnow"}

_day: date = swiss_today()
_plans: dict[str, tuple[CodeType, ...]] = {}


def _reads_clock(expr: ast.AST, marked: set[str]) -> bool:
    for node in ast.walk(expr):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _CLOCK_NAMES:
                return True
            if isinstance(func, ast.Attribute) and func.attr in _CLOCK_ATTRS:
                return True
        if isinstance(node, ast.Name) and node.id in marked:
            return True
    return False


def _names(target: ast.AST) -> set[str]:
    return {node.id for node in ast.walk(target) if isinstance(node, ast.Name)}


def _module_source(module_name: str) -> str | None:
    path = TESTS_ROOT.parent.joinpath(*module_name.split(".")).with_suffix(".py")
    return path.read_text(encoding="utf-8") if path.is_file() else None


_names_cache: dict[str, frozenset[str]] = {}


def _imported_day_names(module_name: str) -> frozenset[str]:
    if module_name not in _names_cache:
        _names_cache[module_name] = frozenset()  # Zyklen
        source = _module_source(module_name)
        _names_cache[module_name] = frozenset(analyse(source)[1]) if source else frozenset()
    return _names_cache[module_name]


def analyse(source: str) -> tuple[list[ast.stmt], set[str]]:
    """Anweisungen auf oberster Ebene, die bei einem Tageswechsel neu laufen (in Quelltextreihenfolge), und die
    Namen, die dadurch einen Tageswert tragen (auch aus ``from tests... import`` übernommene)."""
    marked: set[str] = set()
    statements: list[ast.stmt] = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and _reads_clock(node.value, marked):
            statements.append(node)
            for target in node.targets:
                marked |= _names(target)
        elif isinstance(node, ast.AnnAssign) and node.value is not None and _reads_clock(node.value, marked):
            statements.append(node)
            marked |= _names(node.target)
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "tests":
            day = {alias.asname or alias.name for alias in node.names if alias.name in _imported_day_names(node.module)}
            if day:
                statements.append(node)
                marked |= day
    return statements, marked


def day_statements(source: str) -> list[ast.stmt]:
    return analyse(source)[0]


def _plan(module: ModuleType) -> tuple[CodeType, ...]:
    path = module.__file__
    if path not in _plans:
        statements = day_statements(Path(path).read_text(encoding="utf-8"))
        _plans[path] = tuple(compile(ast.Module(body=[stmt], type_ignores=[]), path, "exec") for stmt in statements)
    return _plans[path]


def _test_modules() -> list[ModuleType]:
    modules = []
    for module in list(sys.modules.values()):
        path = getattr(module, "__file__", None)
        if not path or module.__name__ == __name__:
            continue
        try:
            Path(path).resolve().relative_to(TESTS_ROOT)
        except ValueError:
            continue
        modules.append(module)
    return modules


def refresh() -> None:
    """Tageskonstanten aller geladenen Testmodule neu berechnen. Zweimal: übernommene Konstanten
    (``from tests.x import TODAY``) sehen im zweiten Durchgang den neuen Wert der Quelle."""
    for _ in range(2):
        for module in _test_modules():
            for code in _plan(module):
                exec(code, module.__dict__)  # noqa: S102 - eigener Testquelltext, unverändert


def refresh_if_day_changed() -> None:
    global _day
    today = swiss_today()
    if today != _day:
        refresh()
        _day = today
