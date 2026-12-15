"""Tägliche Abgleiche des KI-Assistenten mit dem Anbieter (B2, hocX 1.17; PRUEFUNG 4.5).

- **``assistant_reconcile``**: eigene Token-Summe (Zählzeilen ``assistant_question``, alle Stufen)
  gegen ``GET /1/ai/{product_id}/consumptions`` für den laufenden Monat bis gestern (UTC; am
  Monatsersten der ganze Vormonat). Weicht sie um mehr als 10 % ab (und mindestens
  ``MIN_DIFF_TOKENS``, damit wenige Testfragen keinen Alarm auslösen), entsteht ein Punkt unter
  «Braucht Aufmerksamkeit». Tragen die Einträge des Anbieters kein Datum, wird nicht verglichen
  (Status «Format unbekannt»).
- **``assistant_models_check``**: Modelltabelle (Modell und Ersatz je Stufe) gegen
  ``GET /1/ai/models``: Modell verschwunden, als Beta markiert oder Preis weicht vom
  Einkaufspreis der Tabelle ab -> Punkt unter «Braucht Aufmerksamkeit».

Ohne Zugangsdaten laufen beide still als «nicht eingerichtet». Ergebnis je Abgleich in
``assistant_check`` (nur Zahlen und Modellnamen der Konfiguration). Ein Punkt bleibt offen, bis
der Plattform-Admin ihn quittiert; geänderte Funde öffnen ihn erneut.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.assistant import infomaniak, settings_service
from app.models import AssistantCheck, AssistantQuestion

DEVIATION_LIMIT = 0.10
MIN_DIFF_TOKENS = 5_000
PRICE_TOLERANCE = 0.05
KINDS = ("consumptions", "models")


def _window(now: datetime) -> tuple[date, date]:
    """[Monatsanfang, heute) in UTC; am Monatsersten der ganze Vormonat."""
    today = now.astimezone(UTC).date()
    start = today.replace(day=1)
    if start == today:
        start = (today - timedelta(days=1)).replace(day=1)
    return start, today


def _own_tokens(db: Session, start: date, end: date) -> int:
    begin = datetime.combine(start, datetime.min.time(), UTC)
    stop = datetime.combine(end, datetime.min.time(), UTC)
    return int(db.scalar(
        select(func.coalesce(func.sum(AssistantQuestion.tokens_in + AssistantQuestion.tokens_out), 0))
        .where(AssistantQuestion.at >= begin, AssistantQuestion.at < stop)
    ) or 0)


def _store(db: Session, kind: str, *, status: str, findings: list[dict], numbers: dict[str, Any], now: datetime) -> AssistantCheck:
    row = db.get(AssistantCheck, kind)
    if row is None:
        row = AssistantCheck(kind=kind, findings=[], numbers={})
        db.add(row)
    if status == "attention":
        # Neue oder geänderte Funde öffnen den Punkt (erneut); gleiche Funde bleiben quittiert
        if not row.attention or row.findings != findings:
            row.acknowledged_at = None
            row.acknowledged_by_admin_id = None
        row.attention = True
    else:
        row.attention = False
    row.status = status
    row.findings = findings
    row.numbers = numbers
    row.checked_at = now
    db.flush()
    return row


def run_consumptions(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """Job ``assistant_reconcile`` (täglich). Idempotent."""
    now = now or datetime.now(UTC)
    start, end = _window(now)
    numbers: dict[str, Any] = {"from": start.isoformat(), "to": (end - timedelta(days=1)).isoformat()}
    if not infomaniak.configured():
        _store(db, "consumptions", status="not_configured", findings=[], numbers={}, now=now)
        db.commit()
        return {"status": "not_configured"}
    try:
        entries = infomaniak.consumptions()
    except infomaniak.NotConfigured:
        status, findings = "not_configured", []
    except (infomaniak.FormatUnknown, ValueError, OverflowError):
        status, findings = "format_unknown", []
    except infomaniak.InfomaniakError as exc:
        status, findings = "error", []
        numbers["code"] = exc.code
    else:
        dated = [entry for entry in entries if entry.day is not None]
        if not dated:
            status, findings = "format_unknown", []
        else:
            theirs = sum(entry.tokens for entry in dated if start <= entry.day < end)  # type: ignore[operator]
            ours = _own_tokens(db, start, end)
            diff = abs(theirs - ours)
            deviation = diff / max(theirs, 1)
            numbers.update({"own_tokens": ours, "provider_tokens": theirs, "deviation_percent": round(deviation * 100, 1)})
            if deviation > DEVIATION_LIMIT and diff >= MIN_DIFF_TOKENS:
                status, findings = "attention", [{"type": "deviation", "own_tokens": ours, "provider_tokens": theirs,
                                                  "deviation_percent": round(deviation * 100, 1)}]
            else:
                status, findings = "ok", []
    _store(db, "consumptions", status=status, findings=findings, numbers=numbers, now=now)
    db.commit()
    _invalidate()
    return {"status": status, **{key: value for key, value in numbers.items() if key != "code"}}


def _configured_models(platform: settings_service.Platform) -> dict[str, dict[str, Any]]:
    """Modellname -> Stufen und Einkaufspreise (Modell und Ersatz je Stufe)."""
    result: dict[str, dict[str, Any]] = {}
    for stage in settings_service.STAGES:
        row = getattr(platform.models, stage)
        for name, role in ((row.model, "model"), (row.fallback, "fallback")):
            if not name:
                continue
            entry = result.setdefault(name, {"stages": [], "price_in": row.price_in, "price_out": row.price_out})
            entry["stages"].append(f"{stage}:{role}")
    return result


def _price_differs(configured: float, provider: float | None) -> bool:
    if provider is None:
        return False
    return abs(provider - configured) > max(configured, provider) * PRICE_TOLERANCE + 1e-9


def run_models(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """Job ``assistant_models_check`` (täglich). Idempotent."""
    now = now or datetime.now(UTC)
    if not infomaniak.configured():
        _store(db, "models", status="not_configured", findings=[], numbers={}, now=now)
        db.commit()
        return {"status": "not_configured"}
    numbers: dict[str, Any] = {}
    findings: list[dict[str, Any]] = []
    try:
        listing = infomaniak.models()
    except infomaniak.NotConfigured:
        status = "not_configured"
    except (infomaniak.FormatUnknown, ValueError, OverflowError):
        status = "format_unknown"
    except infomaniak.InfomaniakError as exc:
        status = "error"
        numbers["code"] = exc.code
    else:
        configured = _configured_models(settings_service.platform(db))
        lowered = {name.lower(): info for name, info in listing.items()}
        for name, entry in sorted(configured.items()):
            info = listing.get(name) or lowered.get(name.lower())
            stages = sorted(entry["stages"])
            if info is None:
                findings.append({"type": "missing", "model": name, "stages": stages})
                continue
            if info.beta:
                findings.append({"type": "beta", "model": name, "stages": stages})
            for field, provider_price in (("price_in", info.price_in), ("price_out", info.price_out)):
                if _price_differs(float(entry[field]), provider_price):
                    findings.append({"type": "price", "model": name, "stages": stages, "field": field,
                                     "configured": float(entry[field]), "provider": provider_price})
        numbers.update({"models_checked": len(configured), "provider_models": len(listing)})
        status = "attention" if findings else "ok"
    _store(db, "models", status=status, findings=findings, numbers=numbers, now=now)
    db.commit()
    _invalidate()
    return {"status": status, "findings": len(findings)}


def open_count(db: Session) -> int:
    """Offene Punkte für «Braucht Aufmerksamkeit» (Funde, nicht quittiert)."""
    return int(db.scalar(select(func.count()).select_from(AssistantCheck).where(
        AssistantCheck.attention.is_(True), AssistantCheck.acknowledged_at.is_(None))) or 0)


def read_all(db: Session) -> dict[str, Any]:
    rows = {row.kind: row for row in db.scalars(select(AssistantCheck))}
    result: dict[str, Any] = {}
    for kind in KINDS:
        row = rows.get(kind)
        result[kind] = {
            "status": row.status if row else "not_configured", "checked_at": row.checked_at if row else None,
            "findings": list(row.findings) if row else [], "numbers": dict(row.numbers) if row else {},
            "open": bool(row and row.attention and row.acknowledged_at is None),
            "acknowledged_at": row.acknowledged_at if row else None,
        }
    return result


def acknowledge(db: Session, kind: str, *, admin_id: int | None) -> bool:
    row = db.get(AssistantCheck, kind)
    if row is None or not row.attention or row.acknowledged_at is not None:
        return False
    row.acknowledged_at = datetime.now(UTC)
    row.acknowledged_by_admin_id = admin_id
    db.flush()
    return True


def _invalidate() -> None:
    from app.services import admin_overview_service

    admin_overview_service.invalidate_nav_counts()
