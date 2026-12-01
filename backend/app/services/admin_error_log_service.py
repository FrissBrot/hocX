from __future__ import annotations

import hashlib
import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from sqlalchemy.orm import aliased

from app.models import AppUser, PlatformAdmin, SystemErrorGroup, SystemErrorLog, Tenant
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.schemas.admin import SystemErrorLogFilterOptions, SystemErrorLogGroup, SystemErrorLogPage, SystemErrorLogRead, SystemErrorLogSummary
from app.services import public_id_service

DEFAULT_PAGE_SIZE = 50
_TZ = ZoneInfo("Europe/Zurich")


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=_TZ)


_ID_SEGMENT = re.compile(r"/(?:\d+|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?=/|$)")
# Obergrenze der Rohzeilen (Typ × Methode × Pfad × Mandant), die für die Routen-Gruppen gelesen werden.
ROUTE_GROUP_SCAN_LIMIT = 20_000


def normalize_route(method: str | None, path: str | None) -> str | None:
    """«GET /api/protocols/123/export» -> «GET /api/protocols/{id}/export»: Kennungen (Zahlen, UUIDs)
    werden ersetzt, damit dieselbe Route eine Gruppe bildet. Der Pfad ist beim Schreiben schon von
    Link-Tokens befreit (core/error_log.redact_path)."""
    if not path:
        return None
    route = _ID_SEGMENT.sub("/{id}", path)
    return f"{method} {route}" if method else route


def merge_route_groups(rows: list[tuple[str, str | None, str | None, int | None, int, datetime, datetime]], limit: int = 100) -> list[SystemErrorLogGroup]:
    """Rohzeilen (Typ, Methode, Pfad, Mandant, Anzahl, erstmals, zuletzt) zu Gruppen je Typ und
    normalisierter Route; häufigste zuerst."""
    merged: dict[tuple[str, str | None], dict] = {}
    for error_type, method, path, tenant_id, count, first_at, last_at in rows:
        key = (error_type, normalize_route(method, path))
        group = merged.setdefault(key, {"count": 0, "tenants": set(), "first_at": first_at, "last_at": last_at})
        group["count"] += int(count)
        if tenant_id is not None:
            group["tenants"].add(tenant_id)
        group["first_at"] = min(group["first_at"], first_at)
        group["last_at"] = max(group["last_at"], last_at)
    groups = [
        SystemErrorLogGroup(error_type=error_type, route=route, count=group["count"], tenants=len(group["tenants"]), first_at=group["first_at"], last_at=group["last_at"])
        for (error_type, route), group in merged.items()
    ]
    groups.sort(key=lambda group: (-group.count, group.error_type, group.route or ""))
    return groups[:limit]


def fingerprint_for(error_type: str, method: str | None, path: str | None) -> str:
    """Wie die SQL-Funktion hocx_error_fingerprint (Migration 0441): MD5 aus Typ und Route."""
    return hashlib.md5(f"{error_type}\n{normalize_route(method, path) or ''}".encode(), usedforsecurity=False).hexdigest()


def not_ignored():
    """Bedingung: Eintrag gehört zu keiner ignorierten Gruppe (Kennzahlen, Monitoring)."""
    ignored = select(SystemErrorGroup.fingerprint).where(SystemErrorGroup.status == "ignored")
    return or_(SystemErrorLog.fingerprint.is_(None), SystemErrorLog.fingerprint.not_in(ignored))


def _status_filter(query, status: str | None):
    if status is None:
        return query
    in_status = select(SystemErrorGroup.fingerprint).where(SystemErrorGroup.status == status)
    return query.filter(SystemErrorLog.fingerprint.in_(in_status))


def _apply_filters(query, *, tenant_id, error_type, source, date_from: date | None, date_to: date | None, q: str | None = None):
    """Gemeinsame Filter für Liste und Gruppenansicht. Zeitraum in Schweizer Kalendertagen,
    ``date_to`` inklusive (Index idx_system_error_log_created). ``q`` sucht in Typ, Meldung und Pfad -
    alle drei sind beim Schreiben redigiert (core/error_log.redact); Traceback und Akteur bleiben aussen vor."""
    needle = (q or "").strip()
    if needle:
        pattern = contains_pattern(needle)
        query = query.filter(or_(*(
            column.ilike(pattern, escape=LIKE_ESCAPE)
            for column in (SystemErrorLog.error_type, SystemErrorLog.error_message, SystemErrorLog.request_path)
        )))
    if tenant_id is not None:
        query = query.filter(SystemErrorLog.tenant_id == tenant_id)
    if error_type is not None:
        query = query.filter(SystemErrorLog.error_type == error_type)
    if source is not None:
        query = query.filter(SystemErrorLog.source == source)
    if date_from is not None:
        query = query.filter(SystemErrorLog.created_at >= _day_start(date_from))
    if date_to is not None:
        query = query.filter(SystemErrorLog.created_at < _day_start(date_to + timedelta(days=1)))
    return query


class AdminErrorLogService:
    """Read access to system_error_log for the platform-admin panel - unscoped by design."""

    def list_errors(
        self,
        db: Session,
        *,
        tenant_id: int | None = None,
        error_type: str | None = None,
        source: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        q: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> SystemErrorLogPage:
        # Akteur über die ID auflösen (0139, PRIV-002): ist das Konto gelöscht, bleibt das Feld leer.
        actor_user = aliased(AppUser)
        actor_admin = aliased(PlatformAdmin)
        query = (
            db.query(SystemErrorLog, Tenant.name, actor_user.email, actor_admin.email)
            .outerjoin(Tenant, SystemErrorLog.tenant_id == Tenant.id)
            .outerjoin(actor_user, SystemErrorLog.actor_user_id == actor_user.id)
            .outerjoin(actor_admin, SystemErrorLog.actor_admin_id == actor_admin.id)
        )
        query = _apply_filters(query, tenant_id=tenant_id, error_type=error_type, source=source, date_from=date_from, date_to=date_to, q=q)

        total = query.count()
        rows = query.order_by(SystemErrorLog.created_at.desc()).limit(limit).offset(offset).all()
        items = [
            SystemErrorLogRead(
                id=entry.public_id,
                source=entry.source,
                tenant_id=public_id_service.resolve_public_id(db, Tenant, entry.tenant_id) if entry.tenant_id is not None else None,
                tenant_name=tenant_name,
                actor_email=user_email or admin_email or entry.actor_email,
                request_method=entry.request_method,
                request_path=entry.request_path,
                status_code=entry.status_code,
                error_type=entry.error_type,
                error_message=entry.error_message,
                traceback=entry.traceback,
                created_at=entry.created_at,
            )
            for entry, tenant_name, user_email, admin_email in rows
        ]
        return SystemErrorLogPage(items=items, total=total)

    def group_errors(
        self,
        db: Session,
        *,
        tenant_id: int | None = None,
        source: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        q: str | None = None,
        by_route: bool = False,
        status: str | None = None,
        limit: int = 100,
    ) -> list[SystemErrorLogGroup]:
        """Gruppenansicht: Fehlertyp (wahlweise × Route) × Anzahl × betroffene Mandanten × zuletzt -
        nur Zählwerte, keine Meldungen/Tracebacks."""
        if by_route:
            return self._route_groups(db, tenant_id=tenant_id, source=source, date_from=date_from, date_to=date_to, q=q, status=status, limit=limit)
        query = db.query(
            SystemErrorLog.error_type,
            func.count(SystemErrorLog.id),
            func.count(func.distinct(SystemErrorLog.tenant_id)),
            func.min(SystemErrorLog.created_at),
            func.max(SystemErrorLog.created_at),
        )
        query = _apply_filters(query, tenant_id=tenant_id, error_type=None, source=source, date_from=date_from, date_to=date_to, q=q)
        query = _status_filter(query, status)
        rows = query.group_by(SystemErrorLog.error_type).order_by(func.count(SystemErrorLog.id).desc(), SystemErrorLog.error_type).limit(limit).all()
        return [
            SystemErrorLogGroup(error_type=error_type, count=count, tenants=tenants, first_at=first_at, last_at=last_at)
            for error_type, count, tenants, first_at, last_at in rows
        ]

    def summary(self, db: Session, *, now: datetime | None = None) -> SystemErrorLogSummary:
        """Letzte 24 Stunden gegenüber den 24 Stunden davor, betroffene Mandanten und häufigster Typ."""
        now = now or datetime.now(UTC)
        day_ago, two_days_ago = now - timedelta(hours=24), now - timedelta(hours=48)
        last, previous, tenants = db.query(
            func.count(SystemErrorLog.id).filter(SystemErrorLog.created_at >= day_ago),
            func.count(SystemErrorLog.id).filter(SystemErrorLog.created_at < day_ago),
            func.count(func.distinct(SystemErrorLog.tenant_id)).filter(SystemErrorLog.created_at >= day_ago),
        ).filter(SystemErrorLog.created_at >= two_days_ago, SystemErrorLog.created_at <= now, not_ignored()).one()
        top = (
            db.query(SystemErrorLog.error_type, func.count(SystemErrorLog.id))
            .filter(SystemErrorLog.created_at >= day_ago, SystemErrorLog.created_at <= now, not_ignored())
            .group_by(SystemErrorLog.error_type)
            .order_by(func.count(SystemErrorLog.id).desc(), SystemErrorLog.error_type)
            .first()
        )
        return SystemErrorLogSummary(
            last_24h=int(last or 0), previous_24h=int(previous or 0), tenants_24h=int(tenants or 0),
            top_error_type=top[0] if top else None, top_error_count=int(top[1]) if top else 0,
            open_groups=int(db.scalar(select(func.count()).select_from(SystemErrorGroup).where(SystemErrorGroup.status == "open")) or 0),
        )

    def _route_groups(
        self, db: Session, *, tenant_id: int | None, source: str | None, date_from: date | None, date_to: date | None,
        q: str | None, status: str | None, limit: int,
    ) -> list[SystemErrorLogGroup]:
        """Gruppen je Fingerabdruck (Typ + normalisierte Route, Migration 0441) mit Status. Zählwerte
        aus den gefilterten Einträgen, Status aus system_error_group; häufigste zuerst."""
        raw = db.query(
            SystemErrorLog.fingerprint,
            func.count(SystemErrorLog.id),
            func.count(func.distinct(SystemErrorLog.tenant_id)),
            func.min(SystemErrorLog.created_at),
            func.max(SystemErrorLog.created_at),
        ).filter(SystemErrorLog.fingerprint.is_not(None))
        raw = _apply_filters(raw, tenant_id=tenant_id, error_type=None, source=source, date_from=date_from, date_to=date_to, q=q)
        raw = _status_filter(raw, status)
        counts = (
            raw.group_by(SystemErrorLog.fingerprint)
            .order_by(func.count(SystemErrorLog.id).desc(), SystemErrorLog.fingerprint)
            .limit(limit)
            .all()
        )
        if not counts:
            return []
        changed_by = aliased(PlatformAdmin)
        groups = {
            group.fingerprint: (group, admin_email)
            for group, admin_email in db.query(SystemErrorGroup, changed_by.email)
            .outerjoin(changed_by, SystemErrorGroup.status_changed_by_admin_id == changed_by.id)
            .filter(SystemErrorGroup.fingerprint.in_([row[0] for row in counts]))
        }
        result = []
        for fingerprint, count, tenants, first_at, last_at in counts:
            group, admin_email = groups.get(fingerprint, (None, None))
            result.append(SystemErrorLogGroup(
                error_type=group.error_type if group else "?", route=group.route if group else None, count=int(count), tenants=int(tenants),
                first_at=first_at, last_at=last_at, fingerprint=fingerprint,
                status=group.status if group else "open",
                status_changed_at=group.status_changed_at if group else None, status_changed_by=admin_email,
                regressed_at=group.regressed_at if group else None, note=group.note if group else None,
            ))
        return result

    def set_group_status(self, db: Session, fingerprint: str, *, status: str, note: str | None, admin_id: int) -> SystemErrorGroup | None:
        """Status einer Gruppe setzen (ohne Commit). Die Notiz bleibt, wenn keine neue kommt."""
        group = db.get(SystemErrorGroup, fingerprint)
        if group is None:
            return None
        if group.status != status:
            group.status = status
            group.status_changed_at = datetime.now(UTC)
            group.status_changed_by_admin_id = admin_id
        if note is not None:
            group.note = note.strip() or None
        db.flush()
        return group

    def filter_options(self, db: Session) -> SystemErrorLogFilterOptions:
        error_types = [row[0] for row in db.execute(select(SystemErrorLog.error_type).distinct().order_by(SystemErrorLog.error_type)).all()]
        sources = [row[0] for row in db.execute(select(SystemErrorLog.source).distinct().order_by(SystemErrorLog.source)).all()]
        return SystemErrorLogFilterOptions(error_types=error_types, sources=sources)

    def cleanup_old_entries(self, db: Session, *, retention_days: int) -> dict:
        """Periodic retention sweep (see main.py's log_cleanup_loop) - system_error_log had
        no cleanup at all before this (audit finding, 2026-08-26), so it grew unbounded
        forever."""
        cutoff = func.now() - timedelta(days=retention_days)
        deleted = db.query(SystemErrorLog).filter(SystemErrorLog.created_at < cutoff).delete(synchronize_session=False)
        # Gruppen ohne Einträge in der Frist: weg, ausser «ignoriert» (sonst käme der Fehler nach
        # der Frist als neue, offene Gruppe zurück, obwohl jemand ihn bewusst ausgeblendet hat).
        db.query(SystemErrorGroup).filter(SystemErrorGroup.last_seen < cutoff, SystemErrorGroup.status != "ignored").delete(synchronize_session=False)
        db.commit()
        return {"deleted": deleted}
