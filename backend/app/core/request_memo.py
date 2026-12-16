"""Zwischenspeicher für wiederholte, reine Lese-Abfragen innerhalb EINES gebündelten Aufrufs (1.17, TTFB).

``GET /api/dashboard`` ruft für jedes Widget die Fach-Routen auf; jede baut ihre Sichtbarkeit neu auf
(Lesekreise des Kontos, Abgabe-Aufträge über der Clearance) - dieselbe Abfrage bis zu zwölfmal je
Anfrage. ``request_memo(db)`` schaltet für die Dauer eines Blocks einen Zwischenspeicher auf der
Session ein; ``memoized`` liefert innerhalb des Blocks das erste Ergebnis erneut.

Bewusst eng:
- Nur aktiv, wo ein Aufrufer ihn ausdrücklich einschaltet (heute nur die Übersicht, eine reine
  Lese-Anfrage). Ausserhalb gilt immer die frische Abfrage - Schreibwege sehen nie einen alten Stand.
- Der Schlüssel enthält Konto und Mandant; die Werte sind unveränderlich (Aufrufer bekommen eine Kopie).
- Der Speicher hängt an der Session und endet mit dem Block (auch bei Fehlern).
"""
from __future__ import annotations

from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

from sqlalchemy.orm import Session

_MEMO_KEY = "hocx.request_memo"

T = TypeVar("T")


@contextmanager
def request_memo(db: Session) -> Iterator[None]:
    """Zwischenspeicher für den Block einschalten (verschachtelt: der äussere bleibt massgebend)."""
    if _MEMO_KEY in db.info:
        yield
        return
    db.info[_MEMO_KEY] = {}
    try:
        yield
    finally:
        db.info.pop(_MEMO_KEY, None)


def memoized(db: Session, key: tuple[Hashable, ...], compute: Callable[[], T]) -> T:
    """``compute()`` einmal je Schlüssel, solange ``request_memo`` aktiv ist; sonst immer frisch.
    ``compute`` muss einen unveränderlichen Wert liefern (tuple, frozenset, int …)."""
    memo: dict[tuple[Hashable, ...], Any] | None = db.info.get(_MEMO_KEY)
    if memo is None:
        return compute()
    if key not in memo:
        memo[key] = compute()
    return memo[key]
