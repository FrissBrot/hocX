"""Job ``close_check_rule_review`` (täglich, Lock 202601690): Selbstkorrektur der Regeln (Konzept §8).

Liegt eine angezeigte Regel bei mehr als ``REVIEW_IGNORED_SHARE`` ignoriert über mindestens
``REVIEW_MIN_CASES`` Fälle (Fall = übernommen oder ignoriert, nur Stufe 1 ``local``) aus mindestens
``REVIEW_MIN_TENANTS`` Organisationen, wird sie
plattformweit leiser (``quiet``: nur noch in der eingeklappten Gruppe). Bleibt sie danach ein zweites
Mal über der Schwelle - gezählt nur ab dem Wechsel -, wird sie ``off``. Regeln, die die Konsole von
Hand gesetzt hat (``mode_reason = 'console'``), fasst der Job nie an. Jeder Wechsel steht mit Zahlen
in ``close_check_rule_state`` (Konsole) und im Fehler-/Ereignisprotokoll als Warnung.

Idempotent: ein zweiter Lauf am selben Tag sieht nach einem Wechsel nur die Fälle ab dem Wechsel.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.services.close_check import store
from app.services.close_check.rules import REVIEW_IGNORED_SHARE, REVIEW_MIN_CASES, REVIEW_MIN_TENANTS, RULES

logger = logging.getLogger(__name__)
# Fenster für die erste Auswertung (aktive Regel)
WINDOW_DAYS = 90


def _over(db: Session, rule: str, numbers: dict[str, int], since: date) -> tuple[bool, int, int]:
    accepted, ignored = numbers.get("accepted", 0), numbers.get("ignored", 0)
    cases = accepted + ignored
    over = cases >= REVIEW_MIN_CASES and ignored / cases > REVIEW_IGNORED_SHARE
    # Mehrere Organisationen müssen ignoriert haben (eine allein schaltet keine Regel für alle ab)
    return over and store.tenants_with_ignored(db, rule, since=since) >= REVIEW_MIN_TENANTS, cases, ignored


def run(db: Session) -> dict[str, Any]:
    modes = store.modes(db)
    states = store.states(db)
    window_since = store.window_start(WINDOW_DAYS)
    window = store.stats(db, since=window_since)
    changed: list[dict[str, Any]] = []
    for rule in RULES:
        mode = modes[rule]
        state = states.get(rule)
        if state is not None and state.mode_reason == "console":
            continue
        if mode == "active":
            over, cases, ignored = _over(db, rule, window.get(rule, {}), window_since)
            if over:
                store.set_mode(db, rule, "quiet", reason="auto", cases=cases, ignored=ignored)
                changed.append({"rule": rule, "mode": "quiet", "cases": cases, "ignored": ignored})
            elif state is not None:
                store.note_review(db, rule, cases=cases, ignored=ignored)
        elif mode == "quiet" and state is not None:
            # Nur volle Tage nach dem Wechsel (ein zweiter Lauf am selben Tag wechselt nie gleich weiter)
            since: date = state.changed_at.date() + timedelta(days=1)
            over, cases, ignored = _over(db, rule, store.stats(db, since=since).get(rule, {}), since)
            if over:
                store.set_mode(db, rule, "off", reason="auto", cases=cases, ignored=ignored)
                changed.append({"rule": rule, "mode": "off", "cases": cases, "ignored": ignored})
            else:
                store.note_review(db, rule, cases=cases, ignored=ignored)
    db.commit()
    for item in changed:
        # Meldung an die Plattform: erscheint im Log und in der Konsole (Modus mit Grund «auto»)
        logger.warning("close_check_rule_review: Regel %s -> %s (%s von %s Fällen ignoriert)", item["rule"], item["mode"], item["ignored"], item["cases"])
    return {"changed": changed}
