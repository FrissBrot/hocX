"""Hash-Kette der Sicherheitsprotokolle (1.14, Register TM-06, Migration 0950_log_hash_chain).

``audit_log``, ``auth_event`` und ``security_incident_activity`` werden in Abschnitten versiegelt
(SQL-Funktionen der Migration, SECURITY DEFINER). Dieses Modul steuert sie:

- Job ``log_chain_seal`` (alle 5 min): ``hocx_log_seal()`` - neue Zeilen als Abschnitt, Altbestand
  (Zeilen von vor dem Update) in Stapeln, solange das Zeitbudget des Ticks reicht.
- Job ``log_chain_verify`` (alle 15 min, eigene Lock-ID): neue Abschnitte prüfen, einmal je
  ``log_chain_anchor_hours`` den Kopf-Hash jeder Kette an alle Plattform-Owner (Mail und ntfy,
  ``log_chain_notify``) - ein Anker ausserhalb des Servers -, danach alle
  ``log_chain_full_verify_days`` Tage die ganze Kette inkl. Grabsteinen. Geprüft wird in Stapeln
  (Migration 1010, ``hocx_log_verify(full, max_rows)``): jede Anweisung bleibt weit unter dem
  ``statement_timeout`` der Laufzeitrolle, der Fortschritt steht in ``log_chain_state``; ein voller
  Durchgang läuft über mehrere Ticks weiter. Inkrementelle Prüfung und Anker laufen auch dann, wenn
  die volle Prüfung scheitert (Querreview 1.14, Fund 3).
- Backup: der Kopf jeder Kette steht im Manifest jedes Wiederherstellungspunkts (``heads``); die
  Integritätsprüfung vergleicht ihn mit der Datenbank (``compare_anchor``).
- Abweichung (Prüfung oder Anker): Zustand rot (Systemstatus ``log_chain``), Sicherheitsvorfall
  (Regel ``log_chain``, kritisch) und sofortige Meldung an alle Owner. Rot bleibt, bis eine volle
  Prüfung wieder fehlerfrei ist; Vorfall und Meldung entstehen nur beim Wechsel von «ok» auf «Abweichung».

Grenze (Sicherheitsseite): wer das Backend kontrolliert, kann weiterhin falsche Einträge anfügen;
Einträge der letzten Minuten sind bis zur nächsten Versiegelung noch nicht geschützt; wer die
Datenbank als Eigentümerin übernimmt, kann die Kette neu berechnen - das fällt erst beim Abgleich
mit einem Anker ausserhalb auf (Mail, Backup-Manifest).
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings

_logger = logging.getLogger(__name__)

TABLES = ("audit_log", "auth_event", "security_incident_activity")
INCIDENT_RULE = "log_chain"
INCIDENT_KEY = "auth:log_chain"
INCIDENT_GROUP = "key:auth:log_chain"
_HASH = re.compile(r"^[0-9a-f]{64}$")
# Zeitbudget eines Versiegelungs-Ticks (Altbestand in Stapeln, danach im nächsten Tick weiter)
SEAL_TICK_SECONDS = 20.0
# Prüfung in Stapeln: Zeilen je Anweisung (mindestens ein ganzer Abschnitt, höchstens 50 000 Zeilen
# je Abschnitt; gemessen rund 0,1 ms je Zeile) und eigenes Limit je Stapel als Reserve für langsame
# Hosts - die Rolle hocx_app hat sonst 30 s.
VERIFY_BATCH_ROWS = 20_000
VERIFY_STATEMENT_TIMEOUT_MS = 120_000
# Zeitbudget je Tick: inkrementell bzw. voller Durchgang (danach im nächsten Tick weiter)
VERIFY_INCREMENTAL_SECONDS = 60.0
VERIFY_FULL_TICK_SECONDS = 180.0


# ── Versiegeln ────────────────────────────────────────────────────────────────────────────────


def seal(db: Session, *, budget_seconds: float = SEAL_TICK_SECONDS) -> dict[str, int]:
    """Neue Zeilen versiegeln und Altbestand stapelweise nachziehen. Committet je Stapel."""
    deadline = time.monotonic() + budget_seconds
    totals = {"regular": 0, "legacy": 0}
    while True:
        result = db.scalar(text("SELECT hocx_log_seal()")) or {}
        db.commit()
        legacy_pending = False
        for item in result.values():
            totals["regular"] += int(item.get("regular") or 0)
            totals["legacy"] += int(item.get("legacy") or 0)
            legacy_pending = legacy_pending or bool(item.get("legacy_pending"))
        if not legacy_pending or time.monotonic() >= deadline:
            return totals


def run_seal_tick(db: Session) -> None:
    seal(db)


# ── Zustand ───────────────────────────────────────────────────────────────────────────────────


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def status(db: Session) -> dict[str, dict[str, Any]]:
    """Zustand je Tabelle (Kopf, älteste unversiegelte Zeile, Altbestand, Prüfung, Anker)."""
    raw = db.scalar(text("SELECT hocx_log_chain_status()")) or {}
    result: dict[str, dict[str, Any]] = {}
    for table in TABLES:
        item = dict(raw.get(table) or {})
        for key in ("head_at", "oldest_unsealed_at", "problem_at", "verified_at", "full_verified_at", "full_started_at", "anchored_at"):
            item[key] = _parse_time(item.get(key))
        result[table] = item
    return result


def heads(db: Session) -> dict[str, dict[str, Any]]:
    """Kopf jeder Kette (Seq und Siegel-Hash) - für Backup-Manifest, Anker-Mail und admin_cli."""
    rows = db.execute(text(
        "SELECT DISTINCT ON (table_name) table_name, seq, seal_hash, created_at FROM log_seal ORDER BY table_name, seq DESC"
    )).all()
    found = {row.table_name: {"seq": int(row.seq), "hash": row.seal_hash, "at": row.created_at.isoformat()} for row in rows}
    return {table: found.get(table, {"seq": 0, "hash": None, "at": None}) for table in TABLES}


def open_incident(db: Session) -> bool:
    return bool(db.scalar(
        text("SELECT EXISTS (SELECT 1 FROM security_incident WHERE group_key = :group AND status IN ('new', 'in_progress'))"),
        {"group": INCIDENT_GROUP},
    ))


def sealed_until(db: Session) -> dict[str, Any]:
    """Für die Admin-Oberfläche des Audit-Logs: Zeitpunkt des letzten Siegels und ob Altbestand fehlt."""
    item = status(db)["audit_log"]
    return {"sealed_until": item.get("head_at"), "legacy_pending": bool(item.get("legacy_pending"))}


# ── Prüfen ────────────────────────────────────────────────────────────────────────────────────


def _verify_batch(db: Session, *, full: bool, max_rows: int | None) -> dict[str, Any]:
    """Ein Stapel (eine Anweisung, eigenes Limit nur für diese Transaktion). Committet."""
    db.execute(text("SELECT set_config('statement_timeout', :ms, true)"), {"ms": str(VERIFY_STATEMENT_TIMEOUT_MS)})
    result = db.scalar(text("SELECT hocx_log_verify(:full, :rows)"), {"full": full, "rows": max_rows}) or {}
    db.commit()
    return result


def verify(
    db: Session, *, full: bool = False, max_rows: int | None = VERIFY_BATCH_ROWS, budget_seconds: float | None = None,
) -> dict[str, Any]:
    """Kette in Stapeln prüfen, bis alles geprüft ist (``complete``) oder das Zeitbudget abläuft
    (``budget_seconds=None``: bis zum Ende). Die DEFINER-Funktion hält Ergebnis und Fortschritt in
    log_chain_state fest. Jede neue Abweichung meldet sofort (Vorfall und Meldung), nicht erst am
    Ende des Durchgangs. Committet je Stapel."""
    deadline = None if budget_seconds is None else time.monotonic() + budget_seconds
    known = _known_problems(db)
    problems: list[dict[str, Any]] = []
    was_ok: bool | None = None
    complete = False
    while True:
        result = _verify_batch(db, full=full, max_rows=max_rows)
        batch = list(result.get("problems") or [])
        batch_was_ok = bool(result.get("was_ok", True))
        was_ok = batch_was_ok if was_ok is None else was_ok
        complete = bool(result.get("complete", True))
        problems.extend(batch)
        # Melden beim Wechsel auf «Abweichung» und bei jeder neuen Abweichung (Tabelle, Siegel, Art) -
        # eine bekannte, weiterhin bestehende Abweichung meldet nicht alle 15 Minuten erneut
        fresh = [item for item in batch if _problem_key(item) not in known]
        if fresh or (batch and batch_was_ok):
            raise_alarm(db, fresh or batch, source="verify_full" if full else "verify")
        known.update(_problem_key(item) for item in batch)
        # Inkrementell meldet die Datenbank «complete», sobald nur noch Tabellen mit Abweichung offen sind
        if complete or max_rows is None:
            break
        if deadline is not None and time.monotonic() >= deadline:
            break
    return {"ok": not problems, "was_ok": bool(was_ok) if was_ok is not None else True, "full": full,
            "problems": problems, "complete": complete}


def _problem_key(item: dict[str, Any]) -> tuple:
    return (item.get("table"), item.get("seq"), item.get("problem"))


def _known_problems(db: Session) -> set[tuple]:
    return {_problem_key(item) for state in status(db).values() for item in (state.get("problems") or [])}


def full_due(state: dict[str, dict[str, Any]], now: datetime) -> bool:
    """Volle Prüfung fällig: ein Durchgang läuft noch, eine Tabelle war nie voll geprüft oder die
    letzte volle Prüfung ist älter als ``log_chain_full_verify_days``."""
    if any(item.get("full_next_seq") is not None for item in state.values()):
        return True
    last_full = min((item.get("full_verified_at") for item in state.values() if item.get("full_verified_at")), default=None)
    any_never = any(item.get("full_verified_at") is None for item in state.values())
    return any_never or last_full is None or now - last_full >= timedelta(days=settings.log_chain_full_verify_days)


def run_verify_tick(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """Ein Tick des Jobs log_chain_verify: inkrementell, danach ggf. der tägliche Anker, danach ein
    Stück des vollen Durchgangs. Ein Fehler in einem Schritt hält die anderen nicht auf; der erste
    Fehler wird am Ende weitergereicht (Job «fehlgeschlagen», Fehlerprotokoll), weitere protokolliert."""
    from app.core.error_log import record_system_error

    now = now or datetime.now(UTC)
    state = status(db)
    errors: list[Exception] = []

    def step(action):
        try:
            return action()
        except Exception as exc:  # noqa: BLE001 - die übrigen Schritte laufen weiter, Fehler unten gemeldet
            db.rollback()
            if errors:
                record_system_error(db, exc=exc)
            errors.append(exc)
            return None

    result = step(lambda: verify(db, full=False, budget_seconds=VERIFY_INCREMENTAL_SECONDS)) or {}
    last_anchor = min((item.get("anchored_at") for item in state.values() if item.get("anchored_at")), default=None)
    if last_anchor is None or any(item.get("anchored_at") is None for item in state.values()) or \
            now - last_anchor >= timedelta(hours=settings.log_chain_anchor_hours):
        step(lambda: send_anchor(db, now=now))
    if full_due(state, now):
        result = step(lambda: verify(db, full=True, budget_seconds=VERIFY_FULL_TICK_SECONDS)) or result
    if errors:
        raise errors[0]
    return result


def send_anchor(db: Session, *, now: datetime | None = None) -> bool:
    """Kopf-Hashes an alle Plattform-Owner (Anker ausserhalb des Servers). Gilt als erledigt, sobald
    die Meldung vorbereitet ist - Versandfehler landen im Fehlerprotokoll (Kanal-Checks im Status)."""
    from app.services import log_chain_notify

    sent = log_chain_notify.notify(db, "anchor", heads=heads(db), at=now)
    db.execute(text("SELECT hocx_log_chain_mark_anchor()"))
    db.commit()
    return sent


# ── Anker aus dem Backup ──────────────────────────────────────────────────────────────────────


def compare_anchor(db: Session, anchors: dict[str, Any] | None, *, snapshot_at: datetime | None, source: str) -> dict[str, Any]:
    """Kopf-Hashes aus einem Backup-Manifest mit der Datenbank vergleichen. Liefert
    ``{"state": "ok"|"mismatch"|"skipped", ...}``; bei einer Abweichung Alarm wie bei der Prüfung.

    Übersprungen: Manifest ohne Anker (vor 1.14) bzw. ein Restore-Siegel nach dem Sicherungspunkt
    (die Kette wurde danach bewusst auf einen älteren Stand gesetzt; ihr Verweis auf den bisherigen
    Kopf steht im Restore-Siegel)."""
    if not isinstance(anchors, dict) or not anchors:
        return {"state": "skipped", "reason": "no_anchor"}
    mismatches: list[dict[str, Any]] = []
    skipped: list[str] = []
    for table in TABLES:
        anchor = anchors.get(table)
        if not isinstance(anchor, dict):
            continue
        seq = anchor.get("seq")
        expected = anchor.get("hash")
        if not isinstance(seq, int) or seq <= 0:
            continue
        if not isinstance(expected, str) or not _HASH.match(expected):
            mismatches.append({"table": table, "seq": seq, "problem": "anchor_mismatch"})
            continue
        # Restore nach dem Sicherungspunkt: Siegel vor dem Restore-Siegel sind der wiederhergestellte
        # Anfang der Kette und bleiben vergleichbar; dahinter gilt der im Restore-Siegel festgehaltene
        # Kopf der ersetzten Live-Kette (Security-Review).
        restore = db.execute(text(
            "SELECT seq, info FROM log_seal WHERE table_name = :t AND kind = 'restore' AND created_at > :at ORDER BY seq LIMIT 1"
        ), {"t": table, "at": snapshot_at}).first() if snapshot_at is not None else None
        if restore is not None and seq >= int(restore.seq):
            info = restore.info or {}
            if info.get("live_head_seq") == seq and info.get("live_head_hash"):
                if info.get("live_head_hash") != expected:
                    mismatches.append({"table": table, "seq": seq, "problem": "anchor_mismatch"})
            else:
                skipped.append(table)
            continue
        actual = db.scalar(text("SELECT seal_hash FROM log_seal WHERE table_name = :t AND seq = :seq"), {"t": table, "seq": seq})
        if actual is None:
            mismatches.append({"table": table, "seq": seq, "problem": "anchor_missing"})
        elif actual != expected:
            mismatches.append({"table": table, "seq": seq, "problem": "anchor_mismatch"})
    if not mismatches:
        return {"state": "ok", "skipped": skipped} if skipped else {"state": "ok"}
    known = _known_problems(db)
    was_ok = all(item.get("ok", True) for item in status(db).values())
    for item in mismatches:
        db.execute(
            text("SELECT hocx_log_chain_report(:t, :p, CAST(:d AS jsonb))"),
            {"t": item["table"], "p": item["problem"], "d": json.dumps({"seq": item["seq"], "source": source})},
        )
    db.commit()
    if was_ok or any(_problem_key(item) not in known for item in mismatches):
        raise_alarm(db, mismatches, source=source)
    return {"state": "mismatch", "problems": mismatches}


# ── Alarm ─────────────────────────────────────────────────────────────────────────────────────


def raise_alarm(db: Session, problems: list[dict[str, Any]], *, source: str) -> None:
    """Sicherheitsvorfall (kritisch, ein offener je Gruppe) und sofortige Meldung an alle Owner.
    Fehler beim Melden landen im Fehlerprotokoll; der rote Zustand steht bereits in log_chain_state."""
    from app.core.error_log import record_system_error

    now = datetime.now(UTC)
    try:
        incident_id = db.scalar(
            text(
                "INSERT INTO security_incident (rule_key, group_key, rule, rules, subject, severity, first_seen_at, last_triggered_at, updated_at) "
                "VALUES (:key, :group, :rule, ARRAY[:rule], NULL, 'critical', :now, :now, :now) "
                "ON CONFLICT (group_key) WHERE status IN ('new', 'in_progress') DO NOTHING RETURNING id"
            ),
            {"key": INCIDENT_KEY, "group": INCIDENT_GROUP, "rule": INCIDENT_RULE, "now": now},
        )
        if incident_id is not None:
            db.execute(
                text("INSERT INTO security_incident_activity (incident_id, created_at, kind, to_value) VALUES (:id, :now, 'triggered', 'critical')"),
                {"id": incident_id, "now": now},
            )
        db.commit()
    except Exception as exc:  # noqa: BLE001 - Meldung an die Owner trotzdem versuchen
        db.rollback()
        _logger.exception("Vorfall zur Hash-Kette konnte nicht angelegt werden")
        record_system_error(db, exc=exc)
    from app.services import log_chain_notify

    log_chain_notify.notify(db, "broken", heads=heads(db), problems=problems, source=source, at=now)
