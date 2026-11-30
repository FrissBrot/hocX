"""Verzeichnis der Datenschutzverletzungen (1.10, DSV Art. 15, DSGVO Art. 33 Abs. 5; RUNBOOK 28).

Plattform-Admin › Datenschutzverletzungen, nur Owner (Routen: api/routes/admin_privacy_breaches.py).
Jede Verletzung und jeder Verdacht bekommt einen Eintrag, auch wenn sich der Verdacht nicht
bestätigt (Status «kein Datenschutzfall»). Gelöscht wird nicht von Hand, nur durch die Aufbewahrung.

Regeln:
- Keine Personendaten der Betroffenen: nur Kategorien und Zahlen. Betroffene Vereine mit Namen
  (Abbild, bleibt nach der Löschung des Vereins).
- Fristen ab Entdeckung (``discovered_at``): Meldung an die betroffenen Vereine spätestens nach
  48 Stunden (AVV Ziffer 9.3, RUNBOOK 28.2). Die Meldung an den EDÖB bzw. die Aufsichtsbehörde
  entscheidet für Vereinsdaten der Verein; der Eintrag hält nur den Stand fest.
- Aufbewahrung: 5 Jahre ab dem letzten der Zeitpunkte Abschluss, Meldung an Behörde, Information
  der Betroffenen und Meldung an einen Verein (DSV Art. 15 Abs. 4 verlangt mindestens 2 Jahre ab
  der Meldung). Offene Einträge werden nie gelöscht. Job ``privacy_breach_retention`` (täglich).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from types import SimpleNamespace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.models import Tenant
from app.models.legal_entities import PrivacyBreach, PrivacyBreachTenant
from app.notifications import platform as platform_notices

_ZONE = ZoneInfo("Europe/Zurich")
TENANT_DEADLINE = timedelta(hours=48)
RETENTION_YEARS = 5
RETENTION = timedelta(days=365 * RETENTION_YEARS + 1)
MAX_TENANTS = 500

STATUSES = ("suspected", "confirmed", "contained", "closed", "dismissed")
CLOSED_STATUSES = frozenset({"closed", "dismissed"})
SOURCES = ("monitoring", "security_incident", "tenant", "data_subject", "subprocessor", "third_party", "internal", "other")
BREACH_TYPES = ("confidentiality", "integrity", "availability")
ROLES = ("processor", "controller", "both")
CATEGORIES = (
    "master_data", "contact", "protocol_content", "financial", "photos_location", "submissions", "credentials",
    "operator_customer", "other",
)
SENSITIVE = ("yes", "no", "unknown")
RISKS = ("unknown", "none", "low", "medium", "high")
AUTHORITY = ("open", "not_required", "notified")
SUBJECTS = ("open", "not_required", "tenant", "notified")

# Felder, die PATCH setzen darf (Freitexte, Codes, Zeitpunkte, Zahlen)
EDITABLE = (
    "title", "status", "discovered_at", "occurred_from", "occurred_until", "detection_source", "detection_note", "nature",
    "breach_types", "operator_role", "data_categories", "sensitive_data", "persons_estimate", "records_estimate", "cause",
    "risk_level", "risk_assessment", "immediate_measures", "preventive_measures", "authority_status", "authority_name",
    "authority_notified_at", "authority_note", "subjects_status", "subjects_notified_at", "subjects_note", "evidence_ref",
    "responsible",
)


class BreachError(ValueError):
    """Kuratierte, erwartete Ablehnung (Route antwortet 409/422 mit dem Text)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def now() -> datetime:
    return datetime.now(UTC)


def deadline(row: PrivacyBreach) -> datetime:
    return row.discovered_at + TENANT_DEADLINE


# ── Lesen ───────────────────────────────────────────────────────────────────────────────


def get(db: Session, public_id: uuid.UUID) -> PrivacyBreach | None:
    # Plattformdaten ohne Mandantenbezug: keine tenant_id zu prüfen
    return db.scalar(select(PrivacyBreach).where(PrivacyBreach.public_id == public_id))


def tenants_of(db: Session, breach_id: int) -> list[tuple[PrivacyBreachTenant, uuid.UUID | None]]:
    rows = db.execute(
        select(PrivacyBreachTenant, Tenant.public_id)
        .outerjoin(Tenant, Tenant.id == PrivacyBreachTenant.tenant_id)
        .where(PrivacyBreachTenant.breach_id == breach_id)
        .order_by(PrivacyBreachTenant.tenant_name, PrivacyBreachTenant.id)
    ).all()
    return [(row[0], row[1]) for row in rows]


@dataclass(frozen=True)
class TenantSummary:
    total: int
    notified: int
    pending: int


def _tenant_summaries(db: Session, breach_ids: list[int]) -> dict[int, TenantSummary]:
    if not breach_ids:
        return {}
    rows = db.execute(
        select(
            PrivacyBreachTenant.breach_id, func.count(),
            func.count().filter(PrivacyBreachTenant.notified_at.is_not(None)),
            func.count().filter(PrivacyBreachTenant.notified_at.is_(None) & PrivacyBreachTenant.tenant_id.is_not(None)),
        )
        .where(PrivacyBreachTenant.breach_id.in_(breach_ids))
        .group_by(PrivacyBreachTenant.breach_id)
    ).all()
    return {row[0]: TenantSummary(total=row[1], notified=row[2], pending=row[3]) for row in rows}


def is_overdue(row: PrivacyBreach, summary: TenantSummary | None, *, at: datetime | None = None) -> bool:
    """Frist gegenüber den Vereinen verpasst: Vereinsdaten betroffen, mindestens ein noch
    bestehender Verein ohne Meldung und 48 h seit der Entdeckung vorbei. Bei «kein
    Datenschutzfall» gibt es keine Frist."""
    if row.status == "dismissed" or row.operator_role == "controller" or summary is None or summary.pending == 0:
        return False
    return (at or now()) > deadline(row)


def list_breaches(db: Session, *, status: str = "all", offset: int = 0, limit: int = 50) -> dict:
    base = select(PrivacyBreach)
    if status == "open":
        base = base.where(PrivacyBreach.status.not_in(CLOSED_STATUSES))
    elif status != "all":
        base = base.where(PrivacyBreach.status == status)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(db.scalars(base.order_by(PrivacyBreach.discovered_at.desc(), PrivacyBreach.id.desc()).offset(offset).limit(limit)))
    summaries = _tenant_summaries(db, [row.id for row in rows])
    # Kennzahlen über alle Einträge, nicht nur die Auswahl (DESIGN.md Abschnitt 11)
    open_rows = list(db.scalars(select(PrivacyBreach).where(PrivacyBreach.status.not_in(CLOSED_STATUSES))))
    open_summaries = _tenant_summaries(db, [row.id for row in open_rows])
    year_start = datetime(now().astimezone(_ZONE).year, 1, 1, tzinfo=_ZONE)
    counts = {
        "total": db.scalar(select(func.count()).select_from(PrivacyBreach)) or 0,
        "open": len(open_rows),
        "overdue": sum(1 for row in open_rows if is_overdue(row, open_summaries.get(row.id))),
        "this_year": db.scalar(select(func.count()).select_from(PrivacyBreach).where(PrivacyBreach.discovered_at >= year_start)) or 0,
    }
    return {"rows": rows, "summaries": summaries, "total": int(total), "counts": counts}


# ── Schreiben ───────────────────────────────────────────────────────────────────────────


def _next_reference(db: Session, discovered_at: datetime) -> str:
    """Laufende Nummer je Jahr der Entdeckung (``2026-001``). Die Tabelle wird für die Vergabe kurz
    gesperrt: Einträge sind selten, zwei gleichzeitige Erfassungen bekommen so nie dieselbe Nummer."""
    db.execute(text("LOCK TABLE privacy_breach IN SHARE ROW EXCLUSIVE MODE"))
    year = discovered_at.astimezone(_ZONE).year
    existing = db.scalars(select(PrivacyBreach.reference).where(PrivacyBreach.reference.like(f"{year}-%")))
    highest = max((int(value.split("-", 1)[1]) for value in existing), default=0)
    return f"{year}-{highest + 1:03d}"


def _validate(row) -> None:
    if row.occurred_from and row.occurred_until and row.occurred_until < row.occurred_from:
        raise BreachError("period", "Das Ende des Zeitraums liegt vor dem Beginn.")
    if row.discovered_at > now() + timedelta(minutes=5):
        raise BreachError("discovered_future", "Der Zeitpunkt der Entdeckung liegt in der Zukunft.")
    if row.authority_status == "notified" and row.authority_notified_at is None:
        raise BreachError("authority_date", "Für die Meldung an die Behörde fehlt der Zeitpunkt.")
    if row.subjects_status == "notified" and row.subjects_notified_at is None:
        raise BreachError("subjects_date", "Für die Information der Betroffenen fehlt der Zeitpunkt.")


def _normalize(row) -> None:
    """Abhängige Felder konsistent halten (passt zu den CHECKs der Migration 0431)."""
    if row.authority_status != "notified":
        row.authority_notified_at = None
    if row.subjects_status != "notified":
        row.subjects_notified_at = None
    if row.status in CLOSED_STATUSES:
        row.closed_at = row.closed_at or now()
    else:
        row.closed_at = None
    row.breach_types = sorted(set(row.breach_types or []), key=BREACH_TYPES.index)
    row.data_categories = sorted(set(row.data_categories or []), key=CATEGORIES.index)


def create(db: Session, *, admin_id: int | None, **values) -> PrivacyBreach:
    discovered_at = values["discovered_at"]
    row = PrivacyBreach(reference=_next_reference(db, discovered_at), created_by_admin_id=admin_id)
    for field in EDITABLE:
        if field in values and values[field] is not None:
            setattr(row, field, values[field])
    row.breach_types = row.breach_types or []
    row.data_categories = row.data_categories or []
    row.status = row.status or "suspected"
    row.detection_source = row.detection_source or "other"
    row.operator_role = row.operator_role or "processor"
    row.sensitive_data = row.sensitive_data or "unknown"
    row.risk_level = row.risk_level or "unknown"
    row.authority_status = row.authority_status or "open"
    row.subjects_status = row.subjects_status or "open"
    _normalize(row)
    _validate(row)
    db.add(row)
    db.flush()
    return row


def update(db: Session, row: PrivacyBreach, changes: dict) -> list[str]:
    """Übernimmt die übergebenen Felder (None bei optionalen Feldern = leeren). Liefert die
    geänderten Feldnamen (für das Audit, ohne Inhalte). Geprüft wird zuerst an einer Vorschau:
    bei einer Ablehnung bleibt der Eintrag in der Session unverändert (kein Rollback nötig)."""
    wanted: dict = {}
    for field, value in changes.items():
        if field not in EDITABLE:
            continue
        if field in {"title", "discovered_at", "status"} and value is None:
            continue
        if field in {"breach_types", "data_categories"} and value is None:
            value = []
        if getattr(row, field) != value:
            wanted[field] = value
    if not wanted:
        return []
    preview = SimpleNamespace(**{field: getattr(row, field) for field in (*EDITABLE, "closed_at")})
    for field, value in wanted.items():
        setattr(preview, field, value)
    _normalize(preview)
    _validate(preview)
    for field in (*EDITABLE, "closed_at"):
        if getattr(row, field) != getattr(preview, field):
            setattr(row, field, getattr(preview, field))
    row.updated_at = now()
    db.flush()
    return list(wanted)


# ── Betroffene Vereine und Meldung ──────────────────────────────────────────────────────


def add_tenant(db: Session, row: PrivacyBreach, tenant_public_id: uuid.UUID, *, persons_estimate: int | None) -> PrivacyBreachTenant:
    tenant = db.scalar(select(Tenant).where(Tenant.public_id == tenant_public_id))  # nosemgrep: public-id-lookup-without-tenant -- Plattform-Admin (owner) wählt bewusst einen beliebigen Verein
    if tenant is None:
        raise BreachError("tenant_not_found", "Organisation nicht gefunden.")
    if db.scalar(select(PrivacyBreachTenant.id).where(PrivacyBreachTenant.breach_id == row.id, PrivacyBreachTenant.tenant_id == tenant.id)):
        raise BreachError("tenant_exists", "Diese Organisation ist bereits eingetragen.")
    if (db.scalar(select(func.count()).select_from(PrivacyBreachTenant).where(PrivacyBreachTenant.breach_id == row.id)) or 0) >= MAX_TENANTS:
        raise BreachError("too_many_tenants", f"Höchstens {MAX_TENANTS} Organisationen je Eintrag.")
    entry = PrivacyBreachTenant(breach_id=row.id, tenant_id=tenant.id, tenant_name=tenant.name[:300], persons_estimate=persons_estimate)
    db.add(entry)
    row.updated_at = now()
    db.flush()
    return entry


def tenant_entry(db: Session, row: PrivacyBreach, entry_id: int) -> PrivacyBreachTenant | None:
    return db.scalar(select(PrivacyBreachTenant).where(PrivacyBreachTenant.id == entry_id, PrivacyBreachTenant.breach_id == row.id))


def remove_tenant(db: Session, row: PrivacyBreach, entry: PrivacyBreachTenant) -> None:
    if entry.notified_at is not None:
        raise BreachError("tenant_notified", "Diese Organisation wurde bereits benachrichtigt; der Eintrag bleibt als Nachweis.")
    db.delete(entry)
    row.updated_at = now()
    db.flush()


def notify_tenants(db: Session, row: PrivacyBreach, entries: list[PrivacyBreachTenant], *, message: str) -> list[dict]:
    """Meldung an die Vereins-Admins der gewählten Vereine (je Verein eigene Mails, Pflichtmitteilung).
    Ein gelöschter Verein lässt sich nicht mehr benachrichtigen. Erstmeldung setzt ``notified_at``,
    Nachmeldungen lassen ihn stehen (die Frist bezieht sich auf die erste Meldung)."""
    if row.status == "dismissed":
        raise BreachError("dismissed", "Bei «kein Datenschutzfall» wird nichts gemeldet.")
    if not message.strip():
        raise BreachError("message_empty", "Der Text der Meldung fehlt.")
    if any(entry.tenant_id is None for entry in entries):
        raise BreachError("tenant_deleted", "Die Organisation existiert nicht mehr.")
    sent_at = now()
    managers = platform_notices.settings_managers_by_tenant(db)
    results = []
    for entry in entries:
        recipients = platform_notices.notify_privacy_breach(
            db, tenant_id=entry.tenant_id, reference=row.reference, message=message, sent_at=sent_at, managers=managers,
        )
        # Ohne Empfänger (kein aktives Konto mit settings.manage) gilt der Verein NICHT als gemeldet:
        # die Frist läuft weiter, der Betreiber muss ihn auf anderem Weg erreichen.
        if recipients:
            entry.notified_at = entry.notified_at or sent_at
            entry.notified_recipients = recipients
        results.append({"entry_id": entry.id, "tenant_id": entry.tenant_id, "recipients": recipients})
    row.updated_at = sent_at
    db.flush()
    return results


# ── Aufbewahrung ────────────────────────────────────────────────────────────────────────


def purge(db: Session, *, at: datetime | None = None) -> int:
    """Abgeschlossene Einträge 5 Jahre nach dem letzten relevanten Zeitpunkt löschen (samt
    betroffenen Vereinen, CASCADE). Offene Einträge bleiben immer."""
    cutoff = (at or now()) - RETENTION
    last_tenant_notice = (
        select(func.max(PrivacyBreachTenant.notified_at))
        .where(PrivacyBreachTenant.breach_id == PrivacyBreach.id)
        .correlate(PrivacyBreach)
        .scalar_subquery()
    )
    anchor = func.greatest(
        PrivacyBreach.closed_at, PrivacyBreach.authority_notified_at, PrivacyBreach.subjects_notified_at, last_tenant_notice,
    )
    result = db.execute(
        delete(PrivacyBreach).where(PrivacyBreach.closed_at.is_not(None), anchor < cutoff).execution_options(synchronize_session=False)
    )
    db.commit()
    return int(result.rowcount or 0)
