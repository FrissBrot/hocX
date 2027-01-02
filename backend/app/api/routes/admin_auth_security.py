"""Plattform-Admin: Anmeldeschutz (Auth-Audit 2026-11-20) - Daten für das Sicherheits-Dashboard
(zweiter Schritt) und Verwaltung der IP-Sperren (Stufe 5, Entsperren).

1.5.1: Warnungen quittieren (Spalten an ``system_alert_state``, 0209), verschlüsselter Export von
Anmeldeereignissen und Audit-Log (Step-up ``security-export``) und Auflösung des pseudonymen
Subjekts eines Ereignisses zu einem Konto (Step-up ``security-resolve``, auditiert, nie die Adresse).

Lesen: nur owner (require_admin_owner; Anmeldeereignisse sind Personenbezug, Security-Review
Admin-Redesign M2). Sperren setzen/aufheben: require_admin_write, auditiert. Adressen
erscheinen nie im Klartext - nur gekürzte Pseudonyme; eine manuelle Sperre per IP wird beim Setzen
gehasht."""

from __future__ import annotations

import json
import tempfile
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.auth_security import admin_action_alert
from app.auth_security import blocks, event_query, incident_actions, incident_notice, incidents, read_service, situation
from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_owner, require_admin_write
from app.core.config import settings
from app.core.error_log import record_system_error
from app.core.admin_step_up import require_step_up
from app.core.date_bounds import MAX_FILTER_DATE, MIN_FILTER_DATE
from app.core.db import get_db, release_for_stream
from app.core.rate_limit import enforce_rate_limit
from app.services import export_crypto
from app.services.audit_service import AuditService

router = APIRouter(dependencies=[Depends(get_current_admin)])
audit = AuditService()


class BlockCreate(BaseModel):
    ip: str | None = Field(default=None, max_length=64)
    subject: str | None = Field(default=None, max_length=64, pattern=r"^[0-9a-f]{16,64}$")
    scope: Literal["source", "net"] = "source"
    minutes: int = Field(ge=1, le=blocks.MAX_MANUAL_MINUTES)
    reason: str = Field(min_length=3, max_length=200)


class BlockExtend(BaseModel):
    minutes: int = Field(ge=1, le=blocks.MAX_MANUAL_MINUTES)
    reason: str = Field(min_length=3, max_length=200)


@router.get("/auth-security/summary", dependencies=[Depends(require_admin_owner)])
def auth_security_summary(db: Session = Depends(get_db)):
    return read_service.platform_summary(db)


# ── Admin-Redesign Phase E: Sicherheits-Übersicht, Warnungen, Richtlinien (nur owner) ─────────

# Wirksame Anmeldeschutz-Einstellungen, die die Richtlinien-Seite zeigt. Bewusst eine feste Liste
# (kein Präfix-Filter über alle auth_*-Felder): neue Einstellungen erscheinen erst, wenn sie hier
# eingetragen sind, und Geheimnisse (auth_secret, auth_secret_previous, admin_auth_secret …) oder
# Cookie-Namen können nie versehentlich ausgeliefert werden (Test test_policy_has_no_secrets).
POLICY_SETTINGS: dict[str, tuple[str, ...]] = {
    "sessions": ("auth_session_ttl_hours", "auth_session_idle_minutes", "auth_session_absolute_hours", "auth_device_ttl_days",
                 "admin_session_ttl_hours", "auth_session_location_check", "auth_session_location_compare"),
    "limits": ("auth_ip_failures_soft", "auth_ip_failures_hard", "auth_net_failures_soft", "auth_net_failures_hard_hour",
               "auth_wide_failures_alert_hour", "auth_account_ip_failures", "auth_account_failures_challenge",
               "auth_account_failures_known_only", "auth_totp_account_limit", "auth_totp_drip_seconds", "auth_passkey_account_limit",
               "auth_ip_attempts_per_minute", "auth_ip_attempts_burst", "auth_net_attempts_per_minute", "auth_net_attempts_burst",
               "auth_net6_factor", "auth_wide_attempts_per_minute", "auth_wide_attempts_burst", "auth_emergency_ip_per_minute",
               "auth_emergency_account_per_minute"),
    "blocks": ("auth_block_strikes", "auth_block_minutes", "auth_critical_deny_minutes"),
    "risk": ("auth_risk_mode", "auth_risk_moderate", "auth_risk_high", "auth_risk_critical", "auth_global_attack_min",
             "auth_global_attack_factor", "auth_tenant_accounts_alert"),
    "step_up": ("auth_step_up_mfa_minutes", "auth_step_up_admin_minutes", "auth_email_code_ttl_minutes"),
    "alerts": ("auth_alert_stuffing_min", "auth_alert_stuffing_networks", "auth_alert_spraying_accounts", "auth_alert_account_failures",
               "auth_alert_account_networks", "auth_alert_admin_mfa_failures", "auth_alert_blocks_per_hour", "auth_alert_cross_tenant",
               "auth_alert_redis_memory_ratio"),
    "retention": ("auth_event_retention_days", "security_incident_retention_days"),
    # Leak-Prüfung neuer Passwörter (SEC-AUTH-015) und Länder-Geolocation (Signal «neues Land»)
    "passwords": ("password_leak_check", "password_leak_min_count", "password_leak_timeout_seconds", "geoip_auto_update"),
}


@router.get("/auth-security/overview")
def auth_security_overview(db: Session = Depends(get_db), _admin: CurrentAdmin = Depends(require_admin_owner)):
    """Kennzahlen 24 h, ausgelöste Warnungen, offene Vorfälle (1.6 statt Quittungen), aktive Sperren."""
    alerts = read_service.platform_alerts(db)
    stats = incidents.stats(db)
    return {
        **read_service.platform_counters(db),
        "active_alerts": len(alerts),
        "critical_alerts": sum(1 for alert in alerts if alert["severity"] == "critical"),
        "open_incidents": stats["open"],
        "new_incidents": stats["new"],
        "active_blocks": len(blocks.active_blocks()),
    }


# Regeln, deren Subjekt eine interne ID ist (kein Pseudonym): für die Anzeige auflösen (nur owner sieht
# die Warnungen). Konten-Pseudonyme bleiben Pseudonyme (Auflösung nur über resolve-subject).
_ADMIN_SUBJECT_RULES = frozenset({"admin_mfa", "admin_new_device"})
_TENANT_SUBJECT_RULES = frozenset({"tenant"})


def _subject_labels(db: Session, alerts: list[dict]) -> dict[str, str]:
    def ids(rules) -> list[int]:
        return [int(alert["subject"]) for alert in alerts if alert["rule"] in rules and str(alert["subject"] or "").isdigit()]

    labels: dict[str, str] = {}
    admin_ids, tenant_ids = ids(_ADMIN_SUBJECT_RULES), ids(_TENANT_SUBJECT_RULES)
    if admin_ids:
        for admin_id, name in db.execute(text("SELECT id, display_name FROM platform_admin WHERE id = ANY(:ids)"), {"ids": admin_ids}):
            labels[f"admin:{admin_id}"] = name
    if tenant_ids:
        for tenant_id, name in db.execute(text("SELECT id, name FROM tenant WHERE id = ANY(:ids)"), {"ids": tenant_ids}):
            labels[f"tenant:{tenant_id}"] = name
    return labels


def _alerts_with_incidents(db: Session) -> list[dict]:
    """Live-Alarmregeln plus zugehöriger Vorfall (1.6: Vorfall-Status ersetzt die Quittung aus 0209)."""
    alerts = read_service.platform_alerts(db)
    linked = incidents.open_incident_for_keys(db, [alert["key"] for alert in alerts])
    labels = _subject_labels(db, alerts)
    result = []
    for alert in alerts:
        kind = "admin" if alert["rule"] in _ADMIN_SUBJECT_RULES else "tenant" if alert["rule"] in _TENANT_SUBJECT_RULES else None
        result.append({
            **alert,
            "subject_label": labels.get(f"{kind}:{alert['subject']}") if kind else None,
            "incident": linked.get(alert["key"]),
        })
    return result


AlertRule = Literal["stuffing", "spraying", "account_attack", "admin_mfa", "admin_new_device", "blocks", "network", "cross_tenant", "tenant", "limiter",
                    "stepup_failures", "authz_probe", "enumeration", "rls_violation", "privileged_new_country", "session_location"]


@router.get("/auth-security/alert-rules")
def auth_security_alert_rules(db: Session = Depends(get_db), _admin: CurrentAdmin = Depends(require_admin_owner)):
    """Alle Alarmregeln mit Messwert gegen Schwelle (auch darunter, 30 s Cache wie die Warnungen),
    Auslösungen der letzten 30 Tage und wirksamen Einstellungen (nur lesen)."""
    return read_service.alert_rules(db)


@router.get("/auth-security/alert-rules/{rule}/series")
def auth_security_alert_rule_series(rule: AlertRule, db: Session = Depends(get_db), _admin: CurrentAdmin = Depends(require_admin_owner)):
    """Messwert einer Regel über 24 h (Abschnitt = Fenster der Regel, 60 s Cache)."""
    return read_service.alert_rule_series(db, rule)


@router.get("/auth-security/alerts")
def auth_security_alerts(db: Session = Depends(get_db), _admin: CurrentAdmin = Depends(require_admin_owner)):
    """Aktuell ausgelöste Alarmregeln (dieselben wie im Systemmonitor, nur Zahlen und Pseudonyme),
    mit dem zugehörigen Vorfall."""
    return _alerts_with_incidents(db)


def _invalidate_nav_counts() -> None:
    from app.services.admin_overview_service import invalidate_nav_counts

    invalidate_nav_counts()


@router.get("/auth-security/policy")
def auth_security_policy(_admin: CurrentAdmin = Depends(require_admin_owner)):
    """Wirksame Anmeldeschutz-Einstellungen (read-only, ohne Geheimnisse)."""
    return {group: {name: getattr(settings, name) for name in names} for group, names in POLICY_SETTINGS.items()}


# ── Ereignisse (1.6: Filter, Keyset, Gruppen, Histogramm, Detail, Quelle sperren) ─────────────

_HEX_PREFIX = r"^[0-9a-f]{4,32}$"


def event_filter(
    # Rechte zuerst: ein Support-Admin soll über die Mandanten-ID nichts erfahren (wie audit_filter)
    _owner: CurrentAdmin = Depends(require_admin_owner),
    db: Session = Depends(get_db),
    range_: Literal["1h", "24h", "7d", "14d"] = Query("24h", alias="range"),
    subject: str | None = Query(None, pattern=_HEX_PREFIX),
    net: str | None = Query(None, pattern=_HEX_PREFIX),
    device: str | None = Query(None, pattern=_HEX_PREFIX),
    country: str | None = Query(None, pattern=r"^[A-Z]{2}$"),
    event_type: str | None = Query(None, max_length=64),
    outcome: Literal["success", "failure", "blocked", "challenged", "info"] | None = None,
    tenant_id: uuid.UUID | None = None,
) -> event_query.EventFilter:
    """Filter der Ereignisseite: Zeitraum Pflicht (höchstens 14 Tage), Pseudonyme nur als Präfix
    der gekürzten Anzeige, Mandant über die öffentliche ID (TenantPicker)."""
    internal_tenant = None
    if tenant_id is not None:
        internal_tenant = db.scalar(text("SELECT id FROM tenant WHERE public_id = :id"), {"id": tenant_id})
        if internal_tenant is None:
            raise HTTPException(status_code=404, detail="Mandant nicht gefunden")
    result = event_query.EventFilter(
        range=range_, subject=subject, net=net, device=device, country=country, event_type=event_type, outcome=outcome,
        tenant_id=internal_tenant,
    )
    try:
        event_query.validate(result)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return result


@router.get("/auth-security/events", dependencies=[Depends(require_admin_owner)])
def auth_security_events(
    filters: event_query.EventFilter = Depends(event_filter),
    db: Session = Depends(get_db),
    cursor: str | None = Query(None, max_length=200),
    limit: int = Query(50, ge=1, le=200),
):
    """Anmeldeereignisse, neueste zuerst, mit Keyset-Pagination (``next_cursor``)."""
    try:
        return event_query.list_events(db, filters, cursor=cursor, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/auth-security/events/histogram", dependencies=[Depends(require_admin_owner)])
def auth_security_event_histogram(filters: event_query.EventFilter = Depends(event_filter), db: Session = Depends(get_db)):
    """Verlauf der gefilterten Ereignisse (48 Abschnitte) und Zähler je Ergebnis; 30 s Cache."""
    return event_query.histogram(db, filters)


@router.get("/auth-security/events/groups", dependencies=[Depends(require_admin_owner)])
def auth_security_event_groups(
    by: Literal["net", "subject"],
    filters: event_query.EventFilter = Depends(event_filter),
    db: Session = Depends(get_db),
):
    """Gefilterte Ereignisse gruppiert nach Netz oder Konto (höchstens 50, 30 s Cache)."""
    return event_query.groups(db, filters, by)


@router.get("/auth-security/events/{event_id}", dependencies=[Depends(require_admin_owner)])
def auth_security_event_detail(event_id: uuid.UUID, db: Session = Depends(get_db)):
    """Detail eines Ereignisses: Risiko mit Gewichten (ab 1.6), Felder, Zähler «Spur verfolgen»."""
    detail = event_query.event_detail(db, event_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Ereignis nicht gefunden")
    return detail


@router.post("/auth-security/events/{event_id}/block", status_code=201, dependencies=[Depends(require_step_up("security-block"))])
def block_event_source(event_id: uuid.UUID, payload: BlockExtend, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    """«Quelle sperren»: manuelle Sperre (Stufe 5) des Netz-Fingerprints des Ereignisses (/24 bzw.
    /48, User-Entscheid 2026-11-23). Ereignisse eines Plattform-Admins werden nicht gesperrt."""
    try:
        fingerprint, actor_kind = event_query.block_subject(db, event_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Ereignis nicht gefunden") from exc
    if actor_kind == "admin":
        raise HTTPException(status_code=422, detail={"code": "admin_source", "message": "Quellen von Plattform-Admins werden nicht gesperrt."})
    if not fingerprint:
        raise HTTPException(status_code=422, detail={"code": "no_network", "message": "Zu diesem Ereignis ist kein Netz bekannt."})
    try:
        block = blocks.set_manual(subject=fingerprint, scope="net_fp", minutes=payload.minutes, reason=payload.reason, admin_id=admin.admin_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    event_query.clear_cache()
    _block_audit(db, admin, "admin.auth_block_set", block, source="event", event_id=str(event_id))
    return {"subject": block.short, "until": block.until}


@router.get("/auth-security/blocks", dependencies=[Depends(require_admin_owner)])
def auth_security_blocks(db: Session = Depends(get_db)):
    """Aktive Sperren (1.6: mit Beginn, Dauer, Abgewiesen-Zähler und setzendem Admin)."""
    return read_service.active_blocks(db)


@router.get("/auth-security/blocks/ladder", dependencies=[Depends(require_admin_owner)])
def auth_security_block_ladder(db: Session = Depends(get_db)):
    """Abwehrleiter: Stufen 1-3 als Ereignisse der letzten 24 h (30 s zwischengespeichert), Stufen 4/5
    als aktive Sperren."""
    return read_service.defense_ladder(db)


@router.get("/auth-security/blocks/history", dependencies=[Depends(require_admin_owner)])
def auth_security_block_history(db: Session = Depends(get_db)):
    """Verlauf der Sperren der letzten 7 Tage (nur gekürzte Pseudonyme)."""
    return read_service.block_history(db)


# Schlüssel einer Sperre: Netz-Fingerprint (16) oder Zähler-Pseudonym (24 Hex-Zeichen)
_BLOCK_SUBJECT = r"^[0-9a-f]{16}([0-9a-f]{8})?$"


def _block_audit(db: Session, admin: CurrentAdmin, action: str, block: blocks.Block, **details) -> None:
    audit.log(
        db, action=action, actor_email=admin.email,
        details={"subject": block.short, "scope": block.scope, "minutes": block.minutes, "reason": block.reason, **details},
    )


@router.post("/auth-security/blocks", status_code=201, dependencies=[Depends(require_step_up("security-block"))])
def create_block(payload: BlockCreate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    if not payload.ip and not payload.subject:
        raise HTTPException(status_code=422, detail="ip oder subject angeben")
    try:
        block = blocks.set_manual(ip=payload.ip, subject=payload.subject, scope=payload.scope, minutes=payload.minutes, reason=payload.reason, admin_id=admin.admin_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _block_audit(db, admin, "admin.auth_block_set", block, source="manual")
    return {"subject": block.short, "until": block.until}


@router.post("/auth-security/blocks/{subject}/extend", dependencies=[Depends(require_step_up("security-block"))])
def extend_block(subject: Annotated[str, PathParam(pattern=_BLOCK_SUBJECT)], payload: BlockExtend, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    """Verlängern = manuelle Sperre Stufe 5 derselben Quelle (Begründung Pflicht, auditiert)."""
    if len(subject) > 64:
        raise HTTPException(status_code=404, detail="Sperre nicht gefunden")
    try:
        block = blocks.extend(subject, minutes=payload.minutes, reason=payload.reason, admin_id=admin.admin_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if block is None:
        raise HTTPException(status_code=404, detail="Sperre nicht gefunden")
    _block_audit(db, admin, "admin.auth_block_extended", block, added_minutes=payload.minutes)
    return {"subject": block.short, "until": block.until}


@router.delete("/auth-security/blocks/{subject}", status_code=204, dependencies=[Depends(require_step_up("security-block"))])
def delete_block(subject: Annotated[str, PathParam(pattern=_BLOCK_SUBJECT)], db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    if len(subject) > 64 or not blocks.clear(subject, admin_id=admin.admin_id):
        raise HTTPException(status_code=404, detail="Sperre nicht gefunden")
    audit.log(db, action="admin.auth_block_cleared", actor_email=admin.email, details={"subject": subject[:12]})
    return Response(status_code=204)


# ── Export (1.5.1, Plan §8.3 /security/export) ─────────────────────────────────────────────

EXPORT_MAX_DAYS = 92
EXPORT_MAX_ROWS = 500_000
_TZ = ZoneInfo("Europe/Zurich")


class SecurityExportRequest(BaseModel):
    kind: Literal["auth_events", "audit_log"]
    # Bereichsgrenze: «Enddatum + 1 Tag» läuft bei 9999-12-31 sonst in einen OverflowError (500)
    date_from: date = Field(ge=MIN_FILTER_DATE, le=MAX_FILTER_DATE)
    date_to: date = Field(ge=MIN_FILTER_DATE, le=MAX_FILTER_DATE)
    event_type: str | None = Field(default=None, max_length=64)
    outcome: Literal["success", "failure", "blocked", "challenged", "info"] | None = None
    action: str | None = Field(default=None, max_length=100)
    # Pflicht: der Export ist für Menschen bestimmt (Server-Schlüssel wäre nur auf dem Server lesbar)
    password: str = Field(min_length=export_crypto.MIN_PASSWORD_LENGTH, max_length=1024)


def _export_bounds(payload: SecurityExportRequest) -> tuple[datetime, datetime]:
    if payload.date_to < payload.date_from:
        raise HTTPException(status_code=422, detail={"code": "range_invalid", "message": "Das Enddatum liegt vor dem Startdatum."})
    if (payload.date_to - payload.date_from).days >= EXPORT_MAX_DAYS:
        raise HTTPException(status_code=422, detail={"code": "range_too_long", "message": f"Höchstens {EXPORT_MAX_DAYS} Tage pro Export."})
    start = datetime.combine(payload.date_from, time.min, tzinfo=_TZ)
    end = datetime.combine(payload.date_to + timedelta(days=1), time.min, tzinfo=_TZ)
    return start, end


def _json_value(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return str(value)


def _write_auth_events(db: Session, handle, start: datetime, end: datetime, payload: SecurityExportRequest) -> int:
    rows = db.execute(
        text(
            "SELECT event_id, ts, event_type, outcome, actor_kind, actor_user_id, platform_admin_id, tenant_id, subject_hash, "
            "src_net_hash, device_hash, session_id, request_id, risk_score, risk_reasons, enforcement, policy_version, endpoint, "
            "host_kind, user_agent_family, details FROM auth_event WHERE ts >= :start AND ts < :end "
            "AND (CAST(:event_type AS text) IS NULL OR event_type = :event_type) AND (CAST(:outcome AS text) IS NULL OR outcome = :outcome) "
            "ORDER BY ts LIMIT :limit"
        ),
        {"start": start, "end": end, "event_type": payload.event_type, "outcome": payload.outcome, "limit": EXPORT_MAX_ROWS},
        execution_options={"stream_results": True, "yield_per": 2000},
    ).mappings()
    count = 0
    for row in rows:
        item = dict(row)
        # Pseudonyme gekürzt wie in der Ansicht (keine Adressen, auch nicht gehasht in voller Länge)
        for key in ("subject_hash", "src_net_hash", "device_hash"):
            item[key] = item[key][:12] if item[key] else None
        handle.write(json.dumps(item, default=_json_value, ensure_ascii=False) + "\n")
        count += 1
    return count


def _write_audit_log(db: Session, handle, start: datetime, end: datetime, payload: SecurityExportRequest) -> int:
    from app.core.sql_like import prefix_pattern

    rows = db.execute(
        text(
            "SELECT l.id, l.created_at, l.action, l.outcome, t.public_id AS tenant_id, l.actor_email, l.ip_hash, l.entity_type, "
            "l.entity_id, l.details_json AS details FROM audit_log l LEFT JOIN tenant t ON t.id = l.tenant_id "
            "WHERE l.created_at >= :start AND l.created_at < :end "
            "AND (CAST(:action AS text) IS NULL OR l.action LIKE :action ESCAPE '\\') ORDER BY l.created_at, l.id LIMIT :limit"
        ),
        {"start": start, "end": end, "action": prefix_pattern(payload.action) if payload.action else None, "limit": EXPORT_MAX_ROWS},
        execution_options={"stream_results": True, "yield_per": 2000},
    ).mappings()
    count = 0
    for row in rows:
        item = dict(row)
        # wie in der Ansicht nur gekürzt (volles Pseudonym erlaubte Korrelation, Security-Review N2)
        item["ip_hash"] = item["ip_hash"][:12] if item["ip_hash"] else None
        handle.write(json.dumps(item, default=_json_value, ensure_ascii=False) + "\n")
        count += 1
    return count


@router.post("/auth-security/export", dependencies=[Depends(require_step_up("security-export"))])
def export_security_data(payload: SecurityExportRequest, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    """Anmeldeereignisse oder Audit-Log eines Zeitraums als JSONL, nur verschlüsselt (export_crypto,
    Passwort Pflicht). Höchstens 92 Tage und 500 000 Zeilen, 10 Exporte pro Stunde je Admin;
    auditiert (Zeitraum, Art, Anzahl - ohne Filterwerte mit Personenbezug)."""
    start, end = _export_bounds(payload)
    enforce_rate_limit(f"admin-security-export:{admin.admin_id}", limit=10, period_seconds=60 * 60)
    try:
        password = export_crypto.validate_password(payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    work_dir = Path(tempfile.mkdtemp(prefix="hocx-security-export-"))
    plain = work_dir / "export.jsonl"
    encrypted = work_dir / ("export.jsonl" + export_crypto.ENCRYPTED_SUFFIX)

    def cleanup() -> None:
        for path in (plain, encrypted):
            path.unlink(missing_ok=True)
        try:
            work_dir.rmdir()
        except OSError:
            pass

    try:
        with plain.open("w", encoding="utf-8") as handle:
            writer = _write_auth_events if payload.kind == "auth_events" else _write_audit_log
            rows = writer(db, handle, start, end, payload)
        export_crypto.encrypt_file(plain, encrypted, password=password)
        plain.unlink(missing_ok=True)
        audit.log(
            db, action="admin.security_exported", actor_email=admin.email,
            details={"kind": payload.kind, "from": payload.date_from.isoformat(), "to": payload.date_to.isoformat(), "rows": rows,
                     "truncated": rows >= EXPORT_MAX_ROWS},
        )
        admin_action_alert.alert(db, "security_events_exported", actor=admin)
        filename = f"hocx-{payload.kind.replace('_', '-')}-{payload.date_from.isoformat()}-{payload.date_to.isoformat()}.jsonl{export_crypto.ENCRYPTED_SUFFIX}"
        return release_for_stream(db, FileResponse(encrypted, filename=filename, media_type="application/octet-stream", background=BackgroundTask(cleanup)))
    except Exception:
        # Klartext und Verschlüsseltes nie liegen lassen (Security-Review N1); der Fehler läuft weiter
        # an den globalen Handler (Fehlerprotokoll).
        cleanup()
        raise


# ── Subjekt auflösen (1.5.1, Plan §8.3 resolve-subject) ─────────────────────────────────────

# Höchstens so viele Konten werden für die Hash-Suche (Fehlversuche ohne Kontobezug) gehasht.
RESOLVE_SCAN_LIMIT = 200_000


class ResolvedSubject(BaseModel):
    kind: Literal["user", "admin", "unknown"]
    via: Literal["event", "related_event", "hash", "none"]
    user_id: uuid.UUID | None = None
    admin_id: uuid.UUID | None = None
    display_name: str | None = None
    email: str | None = None
    tenant_id: uuid.UUID | None = None
    tenant_name: str | None = None
    login_enabled: bool | None = None
    is_active: bool | None = None


def _resolve_by_hash(db: Session, subject_hash: str, admin_first: bool) -> tuple[str, int] | None:
    """Fehlversuch ohne Kontobezug: das Pseudonym gegen die Login-Adressen rechnen (kein Umkehren -
    nur Vergleich). Adressen, die kein Konto haben, bleiben «unbekannt»."""
    from app.core.auth_pseudonym import subject_hash as hash_of

    # Nur Login-Adressen: nur sie kommen in Anmeldeversuchen vor und sind eindeutig (Personen ohne
    # Login dürfen dieselbe Adresse haben - sonst träfe die Suche eine unbeteiligte Person).
    sources = [("admin", "SELECT id, email FROM platform_admin"), ("user", "SELECT id, email FROM app_user WHERE email IS NOT NULL AND login_enabled")]
    if not admin_first:
        sources.reverse()
    for kind, sql in sources:
        rows = db.execute(text(sql + " ORDER BY id LIMIT :limit"), {"limit": RESOLVE_SCAN_LIMIT},  # sql-ok: feste Abfragen aus dieser Funktion
                          execution_options={"stream_results": True, "yield_per": 5000})
        try:
            for internal_id, email in rows:
                if email and hash_of(email) == subject_hash:
                    return kind, int(internal_id)
        finally:
            rows.close()
    return None


@router.post("/auth-security/events/{event_id}/resolve-subject", response_model=ResolvedSubject,
             dependencies=[Depends(require_step_up("security-resolve"))])
def resolve_event_subject(event_id: uuid.UUID, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    """Welches Konto steckt hinter dem Pseudonym eines Ereignisses? Nur Konto (Name, Login-Adresse,
    Mandant), nie Netz oder Adresse. Je Auflösung ein Audit-Eintrag (mit Mandant des Kontos, damit
    auch dessen Verlauf zeigt, dass aufgelöst wurde); höchstens 30 pro Stunde je Admin."""
    enforce_rate_limit(f"admin-security-resolve:{admin.admin_id}", limit=30, period_seconds=60 * 60)
    event = db.execute(
        text("SELECT actor_kind, actor_user_id, platform_admin_id, subject_hash FROM auth_event WHERE event_id = :id"),
        {"id": event_id},
    ).mappings().first()
    if event is None:
        raise HTTPException(status_code=404, detail="Ereignis nicht gefunden")
    found: tuple[str, int] | None = None
    via = "none"
    if event["platform_admin_id"] is not None:
        found, via = ("admin", int(event["platform_admin_id"])), "event"
    elif event["actor_user_id"] is not None:
        found, via = ("user", int(event["actor_user_id"])), "event"
    elif event["subject_hash"]:
        related = db.execute(
            text(
                "SELECT platform_admin_id, actor_user_id FROM auth_event WHERE subject_hash = :hash "
                "AND (platform_admin_id IS NOT NULL OR actor_user_id IS NOT NULL) ORDER BY ts DESC LIMIT 1"
            ),
            {"hash": event["subject_hash"]},
        ).first()
        if related is not None:
            found = ("admin", int(related[0])) if related[0] is not None else ("user", int(related[1]))
            via = "related_event"
        else:
            found = _resolve_by_hash(db, event["subject_hash"], admin_first=event["actor_kind"] == "admin")
            via = "hash" if found else "none"

    result = ResolvedSubject(kind="unknown", via=via)
    tenant_internal_id = None
    entity_type = None
    if found and found[0] == "admin":
        row = db.execute(text("SELECT public_id, display_name, email, is_active FROM platform_admin WHERE id = :id"), {"id": found[1]}).first()
        if row is not None:
            result = ResolvedSubject(kind="admin", via=via, admin_id=row.public_id, display_name=row.display_name, email=row.email, is_active=row.is_active)
            entity_type = "platform_admin"
    elif found:
        row = db.execute(
            text(
                "SELECT u.public_id, u.display_name, u.email, u.login_enabled, u.is_active, u.tenant_id, t.public_id AS tenant_public_id, "
                "t.name AS tenant_name FROM app_user u JOIN tenant t ON t.id = u.tenant_id WHERE u.id = :id"
            ),
            {"id": found[1]},
        ).first()
        if row is not None:
            result = ResolvedSubject(
                kind="user", via=via, user_id=row.public_id, display_name=row.display_name, email=row.email, tenant_id=row.tenant_public_id,
                tenant_name=row.tenant_name, login_enabled=row.login_enabled, is_active=row.is_active,
            )
            tenant_internal_id = row.tenant_id
            entity_type = "user"
    audit.log(
        db, action="admin.security_subject_resolved", actor_email=admin.email, tenant_id=tenant_internal_id,
        entity_type=entity_type, entity_id=found[1] if found and result.kind != "unknown" else None,
        details={"event_id": str(event_id), "kind": result.kind, "via": via},
    )
    return result


# ── Vorfälle und Lagebild (1.6, Migration 0282) ──────────────────────────────────────────────
# Lesen und Ändern nur owner (Pseudonyme sind Personenbezug), jede Änderung mit Audit-Eintrag.
# 1.12 (Nutzer-Entscheid 2026-12-03): Bearbeiten des Vorfalls selbst - Status, Zuständig/Übernehmen,
# Notizen, «Das war ich» - ohne erneute Passkey-Bestätigung (Owner-Session genügt, gedrosselt).
# Passkey bleibt für alles mit Wirkung auf Konten oder Zugänge (Sperre: security-block; Geräte/Passkeys
# widerrufen, Admin-Sessions beenden, Mandanten informieren: security-incident) und für das Kennzeichen
# «Datenschutzverletzung» (verkürzt beim Entfernen die Aufbewahrung). Notiztexte stehen nicht im Audit-Log.

IncidentStatus = Literal["new", "in_progress", "resolved", "false_positive"]
# Status, Zuständig und Notizen zusammen je Admin und Stunde (ohne Passkey seit 1.12: begrenzt, was eine
# übernommene Session in kurzer Zeit umstellen kann; normale Bearbeitung bleibt weit darunter). Redis weg:
# lokale Notgrenze, damit Vorfälle gerade während eines Angriffs bearbeitbar bleiben.
_EDIT_LIMIT = 120
_INCIDENT_ID = PathParam(ge=1, le=2**62)


def _incident_error(exc: Exception) -> HTTPException:
    if isinstance(exc, incidents.IncidentNotFound):
        return HTTPException(status_code=404, detail="Vorfall nicht gefunden")
    if isinstance(exc, incidents.IncidentConflict):
        return HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)})
    return HTTPException(status_code=422, detail=str(exc))


def _incident_changed() -> None:
    situation.clear_cache()
    _invalidate_nav_counts()


@router.get("/auth-security/situation", dependencies=[Depends(require_admin_owner)])
def auth_security_situation(range_: Literal["24h", "7d"] = Query("24h", alias="range"), db: Session = Depends(get_db)):
    """Lagebild: Lage-Stufe, Kennzahlen mit Vorperiode, Verlauf mit Vorfall-Markierungen, Wochenmuster,
    Herkunft nach Land und auffällige Netze (30 s Cache)."""
    return situation.situation(db, range_)


@router.get("/auth-security/incidents", dependencies=[Depends(require_admin_owner)])
def auth_security_incidents(
    status: Literal["open", "new", "in_progress", "closed", "all"] = "open",
    severity: Annotated[list[Literal["critical", "warning"]] | None, Query()] = None,
    assignee: Literal["all", "me", "none"] = "all",
    q: str | None = Query(None, max_length=40, pattern=r"^[A-Za-z0-9_#-]*$"),
    offset: int = Query(0, ge=0, le=100_000),
    limit: int = Query(50, ge=1, le=100),
    spark: bool = True,
    db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Vorfälle mit Filtern (Status-Gruppe, Schwere, Zuständig, Suche nach ID, Regel oder
    Pseudonym-Präfix), offene und kritische zuerst; Zähler je Status-Gruppe."""
    flt = incidents.IncidentFilter(status=status, severities=tuple(dict.fromkeys(severity or [])), assignee=assignee, q=q)
    # Board und Lagebild-Warteschlange brauchen keinen Mini-Verlauf (je Zeile eine Abfrage)
    return incidents.list_incidents(db, flt, admin_id=admin.admin_id, offset=offset, limit=limit, with_spark=spark)


@router.get("/auth-security/incidents/stats", dependencies=[Depends(require_admin_owner)])
def auth_security_incident_stats(db: Session = Depends(get_db)):
    return incidents.stats(db)


@router.get("/auth-security/incidents/{incident_id}")
def auth_security_incident_detail(
    incident_id: Annotated[int, _INCIDENT_ID], db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Vorfall mit Fakten, Zeitleiste, Beteiligten (gekürzte Pseudonyme), Gründen, Abwehrstufe und Notizen;
    ``me`` = eigene Admin-ID (für «Übernehmen»)."""
    try:
        data = incidents.detail(db, incident_id)
        actions = incident_actions.available(db, incidents._row(db, incident_id), admin_id=admin.admin_id)
    except incidents.IncidentNotFound as exc:
        raise _incident_error(exc) from exc
    return {**data, "me": admin.admin_public_id, "actions": actions}


class IncidentStatusChange(BaseModel):
    status: IncidentStatus
    note: str | None = Field(default=None, max_length=incidents.NOTE_MAX)


class IncidentAssign(BaseModel):
    # None = Zuständigkeit entfernen
    admin_id: uuid.UUID | None = None


class IncidentNote(BaseModel):
    note: str = Field(min_length=1, max_length=incidents.NOTE_MAX)


@router.post("/auth-security/incidents/{incident_id}/status")
def change_incident_status(
    incident_id: Annotated[int, _INCIDENT_ID], payload: IncidentStatusChange, background: BackgroundTasks, db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Status setzen (Neu, In Bearbeitung, Erledigt, Fehlalarm); Wiederöffnen nur, wenn zur Regel kein
    anderer Vorfall offen ist. Optional mit Notiz (Begründung). Ohne Passkey (1.12), gedrosselt."""
    _action_limit(admin, "edit", _EDIT_LIMIT, fail_open=True)
    note = (payload.note or "").strip() or None
    try:
        result = incidents.set_status(db, incident_id, payload.status, admin_id=admin.admin_id, note=note)
    except (incidents.IncidentNotFound, incidents.IncidentConflict) as exc:
        raise _incident_error(exc) from exc
    audit.log(db, action="admin.security_incident_status", actor_email=admin.email, entity_type="security_incident", entity_id=incident_id,
              details={"incident": incident_id, "from": result["from"], "to": result["to"], "with_note": note is not None})
    _incident_changed()
    # 1.12: Abschluss (Erledigt/Fehlalarm) ohne Passkey - die anderen Owner erfahren es (incident_notice)
    if result["from"] != result["to"]:
        incident_notice.schedule(db, background, incident_id=incident_id, status=result["to"], actor_admin_id=admin.admin_id,
                                 actor_name=admin.display_name or admin.email)
    return result


@router.post("/auth-security/incidents/{incident_id}/assign")
def assign_incident(
    incident_id: Annotated[int, _INCIDENT_ID], payload: IncidentAssign, db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Zuständig setzen (aktiver owner) oder entfernen; «Übernehmen» = eigene ID, setzt einen neuen
    Vorfall auf «In Bearbeitung». Ohne Passkey (1.12), gedrosselt."""
    _action_limit(admin, "edit", _EDIT_LIMIT, fail_open=True)
    try:
        result = incidents.assign(db, incident_id, payload.admin_id, admin_id=admin.admin_id)
    except (incidents.IncidentNotFound, incidents.IncidentConflict) as exc:
        raise _incident_error(exc) from exc
    audit.log(db, action="admin.security_incident_assigned", actor_email=admin.email, entity_type="security_incident", entity_id=incident_id,
              details={"incident": incident_id, "assignee": str(payload.admin_id) if payload.admin_id else None,
                       "status_changed": result["status_changed"]})
    _incident_changed()
    return result


class IncidentPrivacyBreach(BaseModel):
    privacy_breach: bool


@router.post("/auth-security/incidents/{incident_id}/privacy-breach", dependencies=[Depends(require_step_up("security-incident"))])
def mark_incident_privacy_breach(
    incident_id: Annotated[int, _INCIDENT_ID], payload: IncidentPrivacyBreach, db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Vorfall als «Datenschutzverletzung» kennzeichnen oder das Kennzeichen entfernen: gekennzeichnete
    Vorfälle bleiben mindestens 730 Tage erhalten (DSV Art. 15 Abs. 4), statt 365 Tage. Ablauf und
    Verzeichnis der Verletzungen: RUNBOOK, Abschnitt «Datenschutzverletzung»."""
    try:
        result = incidents.set_privacy_breach(db, incident_id, payload.privacy_breach)
    except (incidents.IncidentNotFound, incidents.IncidentConflict) as exc:
        raise _incident_error(exc) from exc
    audit.log(db, action="admin.security_incident_privacy_breach", actor_email=admin.email, entity_type="security_incident",
              entity_id=incident_id, details={"incident": incident_id, "privacy_breach": payload.privacy_breach})
    _incident_changed()
    return result


@router.post("/auth-security/incidents/{incident_id}/notes", status_code=201)
def add_incident_note(
    incident_id: Annotated[int, _INCIDENT_ID], payload: IncidentNote, db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Notiz zum Vorfall (ohne Personendaten, Hinweis in der Oberfläche); der Text steht nicht im Audit-Log.
    Ohne Passkey (1.12), gedrosselt."""
    _action_limit(admin, "edit", _EDIT_LIMIT, fail_open=True)
    note = payload.note.strip()
    if not note:
        raise HTTPException(status_code=422, detail="Notiz fehlt")
    try:
        result = incidents.add_note(db, incident_id, note, admin_id=admin.admin_id)
    except incidents.IncidentNotFound as exc:
        raise _incident_error(exc) from exc
    audit.log(db, action="admin.security_incident_note", actor_email=admin.email, entity_type="security_incident", entity_id=incident_id,
              details={"incident": incident_id, "length": len(note)})
    _incident_changed()
    return result


@router.post("/auth-security/incidents/{incident_id}/block", status_code=201, dependencies=[Depends(require_step_up("security-block"))])
def block_incident_network(
    incident_id: Annotated[int, _INCIDENT_ID], payload: BlockExtend, db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Netz des Vorfalls manuell sperren (Stufe 5, Netz-Fingerprint /24 bzw. /48 wie «Quelle sperren»);
    die Sperre trägt die Vorfall-Nummer, die Zeitleiste vermerkt sie."""
    try:
        fingerprint, short = incidents.block_target(db, incident_id)
    except (incidents.IncidentNotFound, incidents.IncidentConflict) as exc:
        raise _incident_error(exc) from exc
    try:
        block = blocks.set_manual(subject=fingerprint, scope="net_fp", minutes=payload.minutes, reason=payload.reason,
                                  admin_id=admin.admin_id, incident_id=incident_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # Audit sofort nach dem Setzen: die Sperre gilt ab hier, auch wenn der Zeitleisten-Eintrag scheitert
    _block_audit(db, admin, "admin.auth_block_set", block, source="incident", incident=incident_id)
    event_query.clear_cache()
    try:
        incidents.record_block(db, incident_id, short, admin_id=admin.admin_id)
    except Exception as exc:  # noqa: BLE001 - Sperre ist gesetzt und auditiert; Zeitleiste ist Beiwerk
        db.rollback()
        record_system_error(db, exc=exc, actor_email=admin.email)
    _incident_changed()
    return {"subject": block.short, "until": block.until}


# ── Aktionen im Vorfall (1.7, app/auth_security/incident_actions.py) ────────────────────────
# owner, Audit je Aktion; Rate-Limit gegen Massen-Mails/-Widerrufe. Passkey (Zweck security-incident)
# für Mandanten informieren, Gerät/Passkey widerrufen und Admin-Sessions beenden; «Das war ich» ohne (1.12).


class IncidentNotifyTenants(BaseModel):
    tenant_ids: list[uuid.UUID] = Field(min_length=1, max_length=incident_actions.TENANT_CANDIDATES)


class IncidentRevokeDevice(BaseModel):
    # None = alle Geräte des Kontos (nur bei Konto-Vorfällen); bei Admin-Vorfällen Pflicht (Passkey)
    device_id: uuid.UUID | None = None


def _action_limit(admin: CurrentAdmin, action: str, limit: int = 20, *, fail_open: bool = False) -> None:
    enforce_rate_limit(f"admin-incident-action:{action}:{admin.admin_id}", limit=limit, period_seconds=60 * 60, fail_open=fail_open)


@router.get("/auth-security/incidents/{incident_id}/devices")
def incident_devices(
    incident_id: Annotated[int, _INCIDENT_ID], db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Widerrufbare Geräte (Konto-Vorfall) bzw. Passkeys (Admin-Vorfall) des betroffenen Kontos -
    ohne Namen oder Adressen (das Konto wird nur intern aufgelöst). Die frei gewählte Bezeichnung
    eines Passkeys sieht nur sein Besitzer, andere Owner eine laufende Nummer."""
    try:
        return incident_actions.devices(db, incident_id, admin_id=admin.admin_id)
    except incidents.IncidentNotFound as exc:
        raise _incident_error(exc) from exc


@router.post("/auth-security/incidents/{incident_id}/notify-tenants", dependencies=[Depends(require_step_up("security-incident"))])
def notify_incident_tenants(
    incident_id: Annotated[int, _INCIDENT_ID], payload: IncidentNotifyTenants, db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Vereins-Admins der gewählten, am Vorfall beteiligten Mandanten per Mail informieren (nur deren
    eigene Zahlen). Je Mandant ein Audit-Eintrag mit dessen ID, damit auch sein Verlauf es zeigt."""
    _action_limit(admin, "notify", 10)
    try:
        results = incident_actions.notify_tenants(db, incident_id, payload.tenant_ids, admin_id=admin.admin_id)
    except (incidents.IncidentNotFound, incidents.IncidentConflict) as exc:
        raise _incident_error(exc) from exc
    for item in results:
        audit.log(db, action="admin.security_incident_tenants_notified", actor_email=admin.email, tenant_id=item["tenant_id"],
                  entity_type="security_incident", entity_id=incident_id,
                  details={"incident": incident_id, "recipients": item["recipients"], "created": item["created"]})
    _incident_changed()
    return {"tenants": [{"id": item["tenant"], "recipients": item["recipients"], "created": item["created"]} for item in results]}


@router.post("/auth-security/incidents/{incident_id}/revoke-device", dependencies=[Depends(require_step_up("security-incident"))])
def revoke_incident_device(
    incident_id: Annotated[int, _INCIDENT_ID], payload: IncidentRevokeDevice, db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Vertrauenswürdiges Gerät des betroffenen Kontos (oder alle) widerrufen, samt Sitzungen auf dem
    Gerät; bei Admin-Vorfällen einen Passkey des Plattform-Admins sperren."""
    _action_limit(admin, "revoke")
    try:
        result = incident_actions.revoke_device(db, incident_id, payload.device_id, admin_id=admin.admin_id)
    except (incidents.IncidentNotFound, incidents.IncidentConflict) as exc:
        raise _incident_error(exc) from exc
    if result["kind"] == "passkey":
        audit.log(db, action="admin.security_incident_device_revoked", actor_email=admin.email, entity_type="platform_admin",
                  entity_id=result["admin_id"], details={"incident": incident_id, "kind": "passkey", "count": 1})
    else:
        for tenant_id in result["tenant_ids"]:
            audit.log(db, action="admin.security_incident_device_revoked", actor_email=admin.email, tenant_id=tenant_id,
                      entity_type="security_incident", entity_id=incident_id,
                      details={"incident": incident_id, "kind": "device", "all": payload.device_id is None, "count": result["count"],
                               "sessions": result["sessions"]})
    _incident_changed()
    return {"kind": result["kind"], "count": result["count"]}


@router.post("/auth-security/incidents/{incident_id}/end-admin-sessions", dependencies=[Depends(require_step_up("security-incident"))])
def end_incident_admin_sessions(
    incident_id: Annotated[int, _INCIDENT_ID], db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Alle Sitzungen des betroffenen Plattform-Admins beenden (session_revoke_at)."""
    _action_limit(admin, "sessions")
    try:
        result = incident_actions.end_admin_sessions(db, incident_id, admin_id=admin.admin_id)
    except (incidents.IncidentNotFound, incidents.IncidentConflict) as exc:
        raise _incident_error(exc) from exc
    audit.log(db, action="admin.security_incident_admin_sessions_ended", actor_email=admin.email, entity_type="platform_admin",
              entity_id=result["admin_id"], details={"incident": incident_id, "self": result["self"]})
    _incident_changed()
    admin_action_alert.alert(db, "admin_sessions_ended", actor=admin,
                             target_admin=db.scalar(text("SELECT display_name FROM platform_admin WHERE id = :id"), {"id": result["admin_id"]}))
    return {"ended": True, "self": result["self"]}


@router.post("/auth-security/incidents/{incident_id}/self-confirm")
def self_confirm_incident(
    incident_id: Annotated[int, _INCIDENT_ID], background: BackgroundTasks, db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(require_admin_owner),
):
    """«Das war ich»: die eigene Anmeldung von einem neuen Gerät bestätigen. Enthält der Vorfall nur
    diese Regel, wird er als Fehlalarm abgeschlossen; sonst fällt nur sie weg und er bleibt offen.
    Ohne Passkey (1.12): wirkt nur auf den Vorfall (wie ein Statuswechsel), nicht auf Geräte oder Zugänge."""
    _action_limit(admin, "self-confirm")
    try:
        result = incident_actions.self_confirm(db, incident_id, admin_id=admin.admin_id)
    except (incidents.IncidentNotFound, incidents.IncidentConflict) as exc:
        raise _incident_error(exc) from exc
    audit.log(db, action="admin.security_incident_self_confirmed", actor_email=admin.email, entity_type="security_incident",
              entity_id=incident_id, details={"incident": incident_id, "from": result["from"], "to": result["to"], "rule": result["rule"], "closed": result["closed"]})
    _incident_changed()
    if result["closed"]:
        incident_notice.schedule(db, background, incident_id=incident_id, status=result["to"], actor_admin_id=admin.admin_id,
                                 actor_name=admin.display_name or admin.email)
    return result
