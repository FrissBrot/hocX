"""Auftragsbearbeitungsvertrag (AVV): Versionen pflegen, veröffentlichen, je Verein annehmen.

Regeln (Privacy-Audit 2026-11-28, LEG-003):
- Vereine sehen nur veröffentlichte Versionen; «aktuell» ist die veröffentlichte Version mit dem
  jüngsten Gültig-ab, das nicht in der Zukunft liegt (bei Gleichstand die zuletzt veröffentlichte).
- Eine veröffentlichte Version ist unveränderlich (zusätzlich per Trigger in 0331), eine Annahme
  ebenso. Entwürfe lassen sich ändern und löschen.
- Annehmen ist keine Voraussetzung für irgendeine Funktion: eine neue Version erzeugt nur einen
  Hinweis (``pending``), nie eine Sperre.
- Gespeichert wird das annehmende Konto nur als ID; der Name wird beim Lesen aufgelöst und fällt
  mit dem Konto weg.
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AppUser, Tenant
from app.models.legal_entities import DpaVersion, TenantDpaAcceptance

_ZONE = ZoneInfo("Europe/Zurich")
ROLE_MAX = 200


class DpaError(ValueError):
    """Kuratierte, erwartete Ablehnung (Route antwortet 4xx mit dem Text)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def content_hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def today() -> date:
    return datetime.now(UTC).astimezone(_ZONE).date()


# ── Versionen (Plattform) ───────────────────────────────────────────────────────────────


def list_versions(db: Session) -> list[DpaVersion]:
    return list(db.scalars(select(DpaVersion).order_by(DpaVersion.valid_from.desc(), DpaVersion.id.desc())))


def get_version(db: Session, public_id: uuid.UUID) -> DpaVersion | None:
    # Plattformdaten ohne Mandantenbezug: keine tenant_id zu prüfen
    return db.scalar(select(DpaVersion).where(DpaVersion.public_id == public_id))


def create_version(
    db: Session, *, version: str, valid_from: date, title: str, body_markdown: str, source_ref: str | None, admin_id: int | None,
    change_summary: str | None = None,
) -> DpaVersion:
    if db.scalar(select(DpaVersion.id).where(func.lower(DpaVersion.version) == version.lower())) is not None:
        raise DpaError("version_exists", "Diese Versionsnummer gibt es bereits.")
    row = DpaVersion(
        version=version, valid_from=valid_from, title=title, body_markdown=body_markdown, source_ref=source_ref or None,
        content_sha256=content_hash(body_markdown), created_by_admin_id=admin_id, change_summary=(change_summary or "").strip() or None,
    )
    db.add(row)
    db.flush()
    return row


def update_draft(
    db: Session, row: DpaVersion, *, valid_from: date | None = None, title: str | None = None, body_markdown: str | None = None,
    source_ref: str | None = None, clear_source_ref: bool = False, change_summary: str | None = None,
) -> DpaVersion:
    if row.published_at is not None:
        raise DpaError("published_immutable", "Eine veröffentlichte Version lässt sich nicht mehr ändern. Lege eine neue Version an.")
    if valid_from is not None:
        row.valid_from = valid_from
    if title is not None:
        row.title = title
    if body_markdown is not None:
        row.body_markdown = body_markdown
        row.content_sha256 = content_hash(body_markdown)
    if change_summary is not None:
        # "" entfernt die Übersicht
        row.change_summary = change_summary.strip() or None
    if clear_source_ref:
        row.source_ref = None
    elif source_ref is not None:
        row.source_ref = source_ref
    row.updated_at = datetime.now(UTC)
    db.flush()
    return row


def delete_draft(db: Session, row: DpaVersion) -> None:
    if row.published_at is not None:
        raise DpaError("published_immutable", "Eine veröffentlichte Version lässt sich nicht löschen.")
    db.delete(row)
    db.flush()


def publish(db: Session, row: DpaVersion, *, admin_id: int | None) -> DpaVersion:
    """Ab jetzt wird die Version den Vereinen angeboten. Nicht umkehrbar: was angeboten und
    womöglich angenommen wurde, bleibt nachweisbar."""
    if row.published_at is not None:
        raise DpaError("already_published", "Diese Version ist bereits veröffentlicht.")
    row.published_at = datetime.now(UTC)
    row.published_by_admin_id = admin_id
    db.flush()
    return row


def current_version(db: Session, *, on: date | None = None) -> DpaVersion | None:
    return db.scalar(
        select(DpaVersion)
        .where(DpaVersion.published_at.is_not(None), DpaVersion.valid_from <= (on or today()))
        .order_by(DpaVersion.valid_from.desc(), DpaVersion.published_at.desc(), DpaVersion.id.desc())
        .limit(1)
    )


# ── Annahmen (Verein) ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AcceptanceRow:
    acceptance: TenantDpaAcceptance
    version: DpaVersion
    accepted_by_name: str | None


def acceptances_for_tenant(db: Session, tenant_id: int) -> list[AcceptanceRow]:
    rows = db.execute(
        select(TenantDpaAcceptance, DpaVersion, AppUser.display_name)
        .join(DpaVersion, DpaVersion.id == TenantDpaAcceptance.dpa_version_id)
        # Name nur von Konten des eigenen Mandanten (das Konto gehört ohnehin dazu)
        .outerjoin(AppUser, (AppUser.id == TenantDpaAcceptance.accepted_by_user_id) & (AppUser.tenant_id == tenant_id))
        .where(TenantDpaAcceptance.tenant_id == tenant_id)
        .order_by(TenantDpaAcceptance.accepted_at.desc(), TenantDpaAcceptance.id.desc())
    ).all()
    return [AcceptanceRow(acceptance=row[0], version=row[1], accepted_by_name=row[2]) for row in rows]


def has_accepted(db: Session, tenant_id: int, version_id: int) -> bool:
    return db.scalar(
        select(TenantDpaAcceptance.id).where(TenantDpaAcceptance.tenant_id == tenant_id, TenantDpaAcceptance.dpa_version_id == version_id)
    ) is not None


def published_version_for_tenant(db: Session, tenant_id: int, public_id: uuid.UUID) -> DpaVersion | None:
    """Version, die ein Verein ansehen/herunterladen darf: die aktuelle oder eine, die er selbst
    angenommen hat. Entwürfe und fremde ältere Versionen ergeben None (wie unbekannt)."""
    row = db.scalar(select(DpaVersion).where(DpaVersion.public_id == public_id, DpaVersion.published_at.is_not(None)))
    if row is None:
        return None
    current = current_version(db)
    if (current is not None and current.id == row.id) or has_accepted(db, tenant_id, row.id):
        return row
    return None


def accept(db: Session, *, tenant_id: int, version_public_id: uuid.UUID, user_id: int, role: str) -> TenantDpaAcceptance:
    """Nimmt die AKTUELLE Version an. Die ID kommt vom Client, damit niemand eine Version annimmt,
    die er nicht gesehen hat: stimmt sie nicht (mehr) mit der aktuellen überein, wird abgelehnt."""
    current = current_version(db)
    if current is None or current.public_id != version_public_id:
        raise DpaError("not_current", "Diese Version ist nicht (mehr) die aktuelle. Bitte lade die Seite neu.")
    if has_accepted(db, tenant_id, current.id):
        raise DpaError("already_accepted", "Diese Version wurde bereits angenommen.")
    row = TenantDpaAcceptance(
        tenant_id=tenant_id, dpa_version_id=current.id, accepted_by_user_id=user_id,
        accepted_role=(role.strip() or "-")[:ROLE_MAX], content_sha256=current.content_sha256,
    )
    db.add(row)
    db.flush()
    return row


# ── Übersicht (Plattform-Admin) ─────────────────────────────────────────────────────────


def overview(db: Session, *, status: str = "all", offset: int = 0, limit: int = 50) -> dict:
    """Je Verein die zuletzt angenommene Version; status: all | current | outdated | none
    (bezogen auf die aktuelle veröffentlichte Version). Keine Namen von Personen."""
    current = current_version(db)
    current_id = current.id if current is not None else None
    # Jüngste Annahme je Verein über die ID (fortlaufend vergeben): eindeutig, auch wenn zwei
    # Annahmen denselben Zeitstempel tragen (now() ist je Transaktion fest).
    latest = (
        select(
            TenantDpaAcceptance.tenant_id.label("tenant_id"),
            func.max(TenantDpaAcceptance.id).label("acceptance_id"),
        )
        .group_by(TenantDpaAcceptance.tenant_id)
        .subquery()
    )
    accepted_current = (
        select(TenantDpaAcceptance.tenant_id).where(TenantDpaAcceptance.dpa_version_id == current_id) if current_id is not None else None
    )
    base = (
        select(Tenant.public_id, Tenant.name, TenantDpaAcceptance.accepted_at, TenantDpaAcceptance.accepted_role, DpaVersion.version,
               DpaVersion.id.label("version_id"))
        .select_from(Tenant)
        .outerjoin(latest, latest.c.tenant_id == Tenant.id)
        .outerjoin(TenantDpaAcceptance, TenantDpaAcceptance.id == latest.c.acceptance_id)
        .outerjoin(DpaVersion, DpaVersion.id == TenantDpaAcceptance.dpa_version_id)
    )
    if status == "none":
        base = base.where(latest.c.tenant_id.is_(None))
    elif status == "current":
        base = base.where(Tenant.id.in_(accepted_current)) if accepted_current is not None else base.where(Tenant.id.is_(None))
    elif status == "outdated":
        base = base.where(latest.c.tenant_id.is_not(None))
        if accepted_current is not None:
            base = base.where(Tenant.id.not_in(accepted_current))
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(base.order_by(Tenant.name, Tenant.id).offset(offset).limit(limit)).all()
    counts = {
        "tenants": db.scalar(select(func.count()).select_from(Tenant)) or 0,
        "accepted_any": db.scalar(select(func.count(func.distinct(TenantDpaAcceptance.tenant_id)))) or 0,
        "accepted_current": (
            db.scalar(select(func.count()).select_from(TenantDpaAcceptance).where(TenantDpaAcceptance.dpa_version_id == current_id)) or 0
        ) if current_id is not None else 0,
    }
    return {
        "items": [
            {
                "tenant_id": row.public_id, "tenant_name": row.name, "version": row.version, "accepted_at": row.accepted_at,
                "accepted_role": row.accepted_role, "is_current": current_id is not None and row.version_id == current_id,
            }
            for row in rows
        ],
        "total": int(total), "offset": offset, "limit": limit, "counts": counts,
        "current_version": current.version if current is not None else None,
    }
