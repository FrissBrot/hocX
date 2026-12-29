"""Mitternachtsfenster: zwischen 00:00 und 01:00 (Sommer: 02:00) Schweizer Zeit ist es in UTC noch der Vortag.

Fachliches «heute» ist immer der Schweizer Kalendertag (``swiss_today()``). Diese Tests fixieren die Uhr (23:30 UTC =
00:30 Zürich im Winter, 22:30 UTC = 00:30 Zürich im Sommer), damit ein Rückfall auf ``date.today()``/``current_date``
nicht nur in diesem Fenster auffällt.
"""
from __future__ import annotations

import ast
import re
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import select, text

from app.core import swiss_date
from app.repositories import event_repository
from app.models import Event
from tests.factories import make_event, make_tenant

APP_ROOT = Path(__file__).resolve().parent.parent / "app"

# (Uhr in UTC, erwarteter Schweizer Kalendertag)
CLOCKS = [
    (datetime(2026, 1, 14, 23, 30, tzinfo=UTC), date(2026, 1, 15)),   # Winter: 00:30 MEZ
    (datetime(2026, 1, 14, 22, 59, tzinfo=UTC), date(2026, 1, 14)),   # 23:59 MEZ, noch Vortag
    (datetime(2026, 7, 14, 22, 30, tzinfo=UTC), date(2026, 7, 15)),   # Sommer: 00:30 MESZ
    (datetime(2026, 7, 14, 21, 59, tzinfo=UTC), date(2026, 7, 14)),   # 23:59 MESZ, noch Vortag
    (datetime(2026, 3, 28, 23, 30, tzinfo=UTC), date(2026, 3, 29)),   # Nacht der Umstellung auf Sommerzeit
    (datetime(2026, 12, 31, 23, 30, tzinfo=UTC), date(2027, 1, 1)),   # Jahreswechsel
]


class _FrozenDateTime(datetime):
    frozen: datetime = CLOCKS[0][0]

    @classmethod
    def now(cls, tz=None):
        return cls.frozen.astimezone(tz) if tz else cls.frozen.replace(tzinfo=None)


@pytest.fixture
def freeze(monkeypatch):
    def _set(moment: datetime) -> None:
        _FrozenDateTime.frozen = moment
        monkeypatch.setattr(swiss_date, "datetime", _FrozenDateTime)
        from app.services import todo_fine_service
        monkeypatch.setattr(todo_fine_service, "datetime", _FrozenDateTime)
    return _set


@pytest.mark.parametrize(("moment", "expected"), CLOCKS)
def test_swiss_today_follows_zurich_not_utc(freeze, moment, expected):
    freeze(moment)
    assert swiss_date.swiss_today() == expected
    from app.services.event_service import swiss_today as event_today
    from app.services.todo_fine_service import today
    from app.services.partner_payer_service import _today
    assert event_today() == today() == _today() == expected


def test_session_marker_visibility_uses_swiss_day(db, freeze):
    """«Nächste Sitzung» ohne Protokoll bleibt sichtbar, solange sie nicht vor dem Schweizer Heute liegt."""
    freeze(datetime(2026, 1, 14, 23, 30, tzinfo=UTC))  # UTC: 14., Zürich: 15.
    tenant = make_tenant(db)
    today_marker = make_event(db, tenant.id, title="Heute", event_date=date(2026, 1, 15))
    yesterday_marker = make_event(db, tenant.id, title="Gestern", event_date=date(2026, 1, 14))
    today_marker.is_session_marker = yesterday_marker.is_session_marker = True
    db.flush()
    visible = set(db.scalars(select(Event.id).where(Event.tenant_id == tenant.id, event_repository.visible_event_condition())))
    assert today_marker.id in visible
    assert yesterday_marker.id not in visible


def test_db_defaults_are_swiss_day(db):
    """Spaltenvorgaben mit Kalendertag rechnen in Europe/Zurich, unabhängig von der Sitzungszeitzone."""
    rows = dict(db.execute(text(
        "SELECT table_name, column_default FROM information_schema.columns WHERE table_schema = 'public' "
        "AND ((table_name = 'partner_payer_link' AND column_name = 'valid_from') "
        "OR (table_name = 'todo_fine_rule' AND column_name = 'applies_from'))")).all())
    assert len(rows) == 2
    assert all("Europe/Zurich" in value for value in rows.values()), rows


def test_no_utc_calendar_day_in_database_objects(db):
    """Keine Funktion/Ansicht/Vorgabe im Schema public rechnet mit ``current_date`` (UTC der Datenbank).

    Statt dessen ``(now() AT TIME ZONE 'Europe/Zurich')::date`` (Migration 2430)."""
    functions = db.execute(text(
        "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'public' AND p.prokind = 'f' AND p.prosrc ~* '\\mcurrent_date\\M'")).scalars().all()
    views = db.execute(text(
        "SELECT viewname FROM pg_views WHERE schemaname = 'public' AND definition ~* '\\mcurrent_date\\M'")).scalars().all()
    defaults = db.execute(text(
        "SELECT table_name || '.' || column_name FROM information_schema.columns WHERE table_schema = 'public' "
        "AND column_default ~* '\\mcurrent_date\\M'")).scalars().all()
    assert (functions, views, defaults) == ([], [], [])


# Bekannte, bewusst UTC-basierte Stellen (jeweils mit Grund); alles andere muss swiss_today() nehmen.
_ALLOWED = {
    "core/rls_unscoped_monitor.py": "Betriebsstatistik je UTC-Tag, rein technisch",
    "claude_access/metrics.py": "Kennzahlen je UTC-Tag, gruppiert in derselben Abfrage",
    "assistant/metrics.py": "Kennzahlen je UTC-Tag, gruppiert in derselben Abfrage",
    "services/cloud_import/providers/microsoft.py": "Stichtag des Anbieters (TEMPAUTH_END) in UTC",
}
_PATTERNS = [
    re.compile(r"\bdate\.today\b"),
    re.compile(r"\bdatetime\.date\.today\(\)"),
    re.compile(r"\butcnow\(\)\.date\(\)"),
    re.compile(r"datetime\.now\((?:UTC|timezone\.utc)\)\.date\(\)"),
    re.compile(r"func\.current_date\(\)"),
    re.compile(r"\bcurrent_date\b", re.IGNORECASE),
]


def _docstring_lines(tree: ast.AST) -> set[int]:
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                    and isinstance(body[0].value.value, str):
                lines.update(range(body[0].lineno, body[0].end_lineno + 1))
    return lines


def test_no_new_utc_calendar_day_in_app_code():
    """Neuer Code nimmt ``swiss_today()`` statt UTC-Tag (``date.today()`` im Container, ``current_date`` der DB)."""
    offenders = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        rel = path.relative_to(APP_ROOT).as_posix()
        if rel in _ALLOWED:
            continue
        source = path.read_text(encoding="utf-8")
        skip = _docstring_lines(ast.parse(source))
        for number, line in enumerate(source.splitlines(), 1):
            code = line.split("#", 1)[0]
            if number in skip:
                continue
            if any(pattern.search(code) for pattern in _PATTERNS):
                offenders.append(f"{rel}:{number}: {line.strip()}")
    assert not offenders, "UTC-Kalendertag statt swiss_today():\n" + "\n".join(offenders)


# --- Tests selbst: «heute» nur als Schweizer Tag ----------------------------------------------------------------------

TESTS_ROOT = Path(__file__).resolve().parent
# Bewusst UTC-basierte Stellen in Tests (mit Grund); alles andere nimmt swiss_today() bzw. in SQL
# ``(now() AT TIME ZONE 'Europe/Zurich')::date``.
_ALLOWED_TESTS = {
    "test_midnight_timezone.py": "Muster und Ausnahmeliste dieses Wächters",
    "conftest.py": "Mitternachts-Prüflauf: prüft, dass lokaler Tag und DB-Tag gerade vom Schweizer abweichen",
    "test_rls_unscoped_monitor.py": "Monitor zählt je UTC-Tag der Datenbank (core/rls_unscoped_monitor.py, Ausnahme oben)",
    "test_migration_2430_swiss_date_defaults.py": "sucht current_date im Schema (Prüfung der Migration)",
}


def test_no_utc_calendar_day_in_tests():
    """Tests vergleichen mit dem Schweizer Tag des Dienstes: kein ``date.today()``/``utcnow().date()``/
    ``datetime.now(UTC).date()``/``current_date`` (im Container und in der DB das UTC-Datum - zwischen 00:00 und
    01:00/02:00 Zürich der Vortag, CI-Lauf 28.12.2026)."""
    offenders = []
    for path in sorted(TESTS_ROOT.rglob("*.py")):
        rel = path.relative_to(TESTS_ROOT).as_posix()
        if rel in _ALLOWED_TESTS:
            continue
        source = path.read_text(encoding="utf-8")
        skip = _docstring_lines(ast.parse(source))
        for number, line in enumerate(source.splitlines(), 1):
            if number not in skip and any(pattern.search(line.split("#", 1)[0]) for pattern in _PATTERNS):
                offenders.append(f"tests/{rel}:{number}: {line.strip()}")
    assert not offenders, "UTC-Kalendertag in Tests statt swiss_today():\n" + "\n".join(offenders)


def test_day_constants_not_frozen_in_defaults_or_decorators():
    """Tageskonstanten (``TODAY = swiss_today()`` ...) folgen bei einem Lauf über Mitternacht dem neuen Tag
    (tests/_swiss_day.py). Vorgabewerte und Dekoratoren werden beim ``def`` ausgewertet und blieben beim alten Tag."""
    from tests._swiss_day import analyse

    offenders = []
    for path in sorted(TESTS_ROOT.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        names = analyse(source)[1]
        if not names:
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                bound = [*node.args.defaults, *(d for d in node.args.kw_defaults if d), *node.decorator_list]
                for expr in bound:
                    used = {n.id for n in ast.walk(expr) if isinstance(n, ast.Name)} & names
                    if used:
                        offenders.append(f"tests/{path.relative_to(TESTS_ROOT).as_posix()}:{expr.lineno}: {node.name} {sorted(used)}")
    assert not offenders, "Tageskonstante beim def gebunden (None als Vorgabe, Wert im Rumpf):\n" + "\n".join(offenders)


def test_day_constants_follow_a_day_change(monkeypatch):
    """Schweizer Tag wechselt während des Laufs: Konstanten, abgeleitete Werte und übernommene Namen folgen."""
    from datetime import timedelta

    from tests import _swiss_day
    from tests import test_bb119_supplier_discount_undo as importer
    from tests import test_vat_settled_until as vat

    real = swiss_date.swiss_today()
    _FrozenDateTime.frozen = datetime.combine(real + timedelta(days=1), datetime.min.time(), tzinfo=swiss_date.SWISS_TZ) \
        + timedelta(minutes=5)
    try:
        with monkeypatch.context() as patch:
            from app.services import todo_fine_service

            patch.setattr(swiss_date, "datetime", _FrozenDateTime)
            patch.setattr(todo_fine_service, "datetime", _FrozenDateTime)
            _swiss_day.refresh()
            assert vat.TODAY == real + timedelta(days=1)
            assert vat.LOCK == vat.TODAY - timedelta(days=10)
            assert importer.TODAY == real + timedelta(days=1)
    finally:
        _swiss_day.refresh()
    assert vat.TODAY == importer.TODAY == real
