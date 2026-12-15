"""Speicher des Abschluss-Checks (Migration 1690): Entscheide je Protokoll, Zähler und Modus je Regel.

Nur per SQL mit gebundenen Parametern (die Tabellen haben kein ORM-Modell, ``test_schema_drift``).

- ``protocol_check_decision``: Mandantendaten, RLS; ``tenant_id`` setzt der Trigger aus dem Protokoll.
- ``close_check_rule_stat``: nur über ``hocx_close_check_count`` (SECURITY DEFINER) - Regel-Codes und
  Ergebnis, nie Inhalt oder Mandant.
- ``close_check_rule_state``: Modus je Regel; ohne Zeile der Modus ab Werk (``rules.RULES``).
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.services import ui_preference_service
from app.services.close_check.rules import MODES, RULES

MUTED_KEY = "close_check.muted"
# Obergrenze gespeicherter Entscheide je Protokoll (alte Hashes bleiben liegen, bis das Protokoll weg ist)
MAX_DECISIONS_PER_PROTOCOL = 500


def modes(db: Session) -> dict[str, str]:
    """Modus je Regel: Zeile in ``close_check_rule_state`` oder ab Werk."""
    stored = {row.rule: row.mode for row in db.execute(text("SELECT rule, mode FROM close_check_rule_state"))}
    return {code: (stored.get(code) if stored.get(code) in MODES else rule.default_mode) for code, rule in RULES.items()}


def states(db: Session) -> dict[str, Any]:
    return {row.rule: row for row in db.execute(text(
        "SELECT rule, mode, mode_reason, changed_at, review_cases, review_ignored, reviewed_at FROM close_check_rule_state"
    ))}


def set_mode(db: Session, rule: str, mode: str, *, reason: str, cases: int | None = None, ignored: int | None = None) -> None:
    if rule not in RULES or mode not in MODES or reason not in ("auto", "console"):
        raise ValueError("invalid_rule_mode")
    db.execute(text(
        """
        INSERT INTO close_check_rule_state (rule, mode, mode_reason, changed_at, review_cases, review_ignored, reviewed_at)
        VALUES (:rule, :mode, :reason, now(), :cases, :ignored, CASE WHEN :reason = 'auto' THEN now() END)
        ON CONFLICT (rule) DO UPDATE SET mode = EXCLUDED.mode, mode_reason = EXCLUDED.mode_reason, changed_at = now(),
            review_cases = COALESCE(EXCLUDED.review_cases, close_check_rule_state.review_cases),
            review_ignored = COALESCE(EXCLUDED.review_ignored, close_check_rule_state.review_ignored),
            reviewed_at = COALESCE(EXCLUDED.reviewed_at, close_check_rule_state.reviewed_at)
        """
    ), {"rule": rule, "mode": mode, "reason": reason, "cases": cases, "ignored": ignored})


def note_review(db: Session, rule: str, *, cases: int, ignored: int) -> None:
    """Zahlen einer Auswertung ohne Moduswechsel festhalten (Zeile nur, wenn es sie schon gibt)."""
    db.execute(text(
        "UPDATE close_check_rule_state SET review_cases = :cases, review_ignored = :ignored, reviewed_at = now() WHERE rule = :rule"
    ), {"rule": rule, "cases": cases, "ignored": ignored})


def muted_rules(db: Session, user: CurrentUser) -> set[str]:
    """«Diese Art nicht mehr vorschlagen» der Person (UI-Einstellung, nur eigene Werte)."""
    value = ui_preference_service.load_all(db, user).get(MUTED_KEY) or {}
    return {rule for rule in value.get("rules", []) if rule in RULES}


def count(db: Session, rules: list[str], outcome: str, *, source: str = "local") -> None:
    """Zähler ohne Inhalt: je Regel und Ergebnis (``shown``/``accepted``/``ignored``/``shadow``)."""
    known = [rule for rule in rules if rule in RULES]
    if known:
        db.execute(text("SELECT public.hocx_close_check_count(CAST(:rules AS text[]), :source, :outcome)"),
                   {"rules": known, "source": source, "outcome": outcome})


def decisions(db: Session, protocol_id: int) -> dict[str, dict[str, Any]]:
    rows = db.execute(text(
        """
        SELECT d.finding_key, d.content_hash, d.decision, d.decided_at, u.public_id AS user_public_id,
               COALESCE(NULLIF(u.display_name, ''), btrim(concat_ws(' ', u.first_name, u.last_name))) AS user_name
          FROM protocol_check_decision d
          LEFT JOIN app_user u ON u.id = d.decided_by AND u.tenant_id = d.tenant_id
         WHERE d.protocol_id = :protocol
        """
    ), {"protocol": protocol_id}).all()
    return {
        row.finding_key: {
            "content_hash": row.content_hash,
            "decision": row.decision,
            "decided_at": row.decided_at.isoformat() if row.decided_at else None,
            "decided_by": {"id": str(row.user_public_id), "name": row.user_name} if row.user_public_id else None,
        }
        for row in rows
    }


class TooManyDecisions(ValueError):
    pass


def save_decision(db: Session, *, protocol_id: int, key: str, content_hash: str, decision: str, user_id: int) -> bool:
    """Entscheid speichern. True nur, wenn er neu ist oder sich geändert hat (anderer Entscheid oder
    Hash) - nur dann zählt er (sonst könnte eine Person den plattformweiten Zähler hochtreiben)."""
    previous = db.execute(text(
        "SELECT decision, content_hash FROM protocol_check_decision WHERE protocol_id = :protocol AND finding_key = :key"
    ), {"protocol": protocol_id, "key": key}).first()
    if previous is not None and previous.decision == decision and previous.content_hash == content_hash:
        return False
    if previous is None:
        existing = db.scalar(text("SELECT count(*) FROM protocol_check_decision WHERE protocol_id = :protocol"), {"protocol": protocol_id}) or 0
        if existing >= MAX_DECISIONS_PER_PROTOCOL:
            raise TooManyDecisions("too_many_decisions")
    # tenant_id setzt der Trigger aus dem Protokoll (Platzhalter 0 wird überschrieben)
    db.execute(text(
        """
        INSERT INTO protocol_check_decision (tenant_id, protocol_id, finding_key, content_hash, decision, decided_by, decided_at)
        VALUES (0, :protocol, :key, :hash, :decision, :user, now())
        ON CONFLICT (protocol_id, finding_key) DO UPDATE SET content_hash = EXCLUDED.content_hash, decision = EXCLUDED.decision,
            decided_by = EXCLUDED.decided_by, decided_at = now()
        """
    ), {"protocol": protocol_id, "key": key, "hash": content_hash, "decision": decision, "user": user_id})
    return True


def delete_decision(db: Session, *, protocol_id: int, key: str) -> str | None:
    """Entscheid zurücknehmen; liefert den bisherigen Entscheid oder None, wenn es keinen gab."""
    row = db.execute(text(
        "DELETE FROM protocol_check_decision WHERE protocol_id = :protocol AND finding_key = :key RETURNING finding_key, decision"
    ), {"protocol": protocol_id, "key": key}).first()
    return row.decision if row else None


def stats(db: Session, *, since: date, source: str = "local") -> dict[str, dict[str, int]]:
    """Summe je Regel und Ergebnis ab ``since`` (Konsole, Job)."""
    result: dict[str, dict[str, int]] = {}
    for row in db.execute(text(
        "SELECT rule, outcome, sum(count) AS total FROM close_check_rule_stat WHERE day >= :since AND source = :source GROUP BY rule, outcome"
    ), {"since": since, "source": source}):
        result.setdefault(row.rule, {})[row.outcome] = int(row.total)
    return result


def tenants_with_ignored(db: Session, rule: str, *, since: date) -> int:
    """Anzahl Organisationen (nur die Zahl, keine Kennung), die ``rule`` seit ``since`` ignoriert haben.
    Für den Job im Systemkontext: ein einzelner Mandant soll eine Regel nicht für alle abschalten."""
    return int(db.scalar(text(
        "SELECT count(DISTINCT tenant_id) FROM protocol_check_decision "
        "WHERE decision = 'ignored' AND decided_at >= :since AND split_part(finding_key, ':', 1) = :rule"
    ), {"rule": rule, "since": since}) or 0)


def window_start(days: int) -> date:
    return (datetime.now(UTC) - timedelta(days=days)).date()
