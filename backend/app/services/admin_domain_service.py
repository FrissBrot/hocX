from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models import Tenant, TenantDomain
from app.schemas.admin import AdminDomainCounts, AdminDomainDetail, AdminDomainPage, AdminDomainRead
from app.services import traefik_config_service
from app.core.sql_like import LIKE_ESCAPE, contains_pattern


class AdminDomainService:
    """Cross-tenant custom-domain overview for the platform-admin panel - unscoped by design."""

    def delete_domain(self, db: Session, domain_id: int) -> TenantDomain | None:
        """Removes a tenant's custom domain. Used by platform admins to clear a domain a
        tenant added but never got DNS-verified (see RUNBOOK.md ACME rate-limit warning) -
        tenants can otherwise only remove their own domains via the self-service flow, so
        an uncooperative/unreachable tenant would leave the platform stuck otherwise.
        Returns the deleted row (so the caller can log its domain/tenant before it's gone),
        or None if no such domain exists."""
        domain = db.get(TenantDomain, domain_id)
        if domain is None:
            return None
        # Mirrors TenantService.delete_domain's identical check (audit finding,
        # 2026-08-25) - this admin-panel path deleted the DB row but never regenerated
        # Traefik's config for an active domain, leaving its old route pointed at the
        # now-deleted tenant until some other, unrelated trigger happened to fix the file.
        # A different tenant claiming the freed-up domain in that window would have their
        # traffic routed to the wrong (stale) backend the whole time.
        was_active = domain.status == "active"
        # Sitzungen, die über diese Domain liefen, enden mit ihr (Nachtlauf 2026-12-03)
        from app.auth_security import sessions as session_register

        session_register.revoke_for_host(db, domain.tenant_id, domain.domain, reason="domain_removed")
        db.delete(domain)
        db.commit()
        if was_active:
            traefik_config_service.regenerate(db)
        return domain

    def list_domains(
        self, db: Session, *, limit: int | None = None, offset: int = 0, q: str | None = None, tenant_id: int | None = None,
        purpose: str | None = None, state: str | None = None,
    ) -> AdminDomainPage:
        query = (
            db.query(TenantDomain, Tenant)
            .join(Tenant, TenantDomain.tenant_id == Tenant.id)
            .order_by(Tenant.name.asc(), TenantDomain.purpose.asc())
        )
        # Applied before the offset/limit slice (audit A1, 2026-08-16) - see the identical
        # fix in AdminTenantService.list_tenants/AdminUserService.list_users.
        if q and q.strip():
            like = contains_pattern(q.strip())
            query = query.filter(or_(TenantDomain.domain.ilike(like, escape=LIKE_ESCAPE), Tenant.name.ilike(like, escape=LIKE_ESCAPE)))
        # Tab «Domains» der Mandanten-Detailseite
        if tenant_id is not None:
            query = query.filter(TenantDomain.tenant_id == tenant_id)
        # Kennzahlen über der Tabelle: zählen unabhängig von Suche und Filtern (aber innerhalb des
        # Mandanten, falls eingeschränkt), damit die Kacheln beim Filtern nicht mitspringen.
        counts = self.count_domains(db, tenant_id=tenant_id)
        if purpose is not None:
            query = query.filter(TenantDomain.purpose == purpose)
        # Abgeleiteter Zustand wie in der Oberfläche: ausstehend / aktiv (erreichbar) / nicht erreichbar.
        if state == "pending":
            query = query.filter(TenantDomain.status == "pending")
        elif state == "active":
            query = query.filter(TenantDomain.status == "active", TenantDomain.is_healthy.is_(True))
        elif state == "unreachable":
            query = query.filter(TenantDomain.status == "active", TenantDomain.is_healthy.is_(False))
        total = query.count()
        query = query.offset(offset)
        if limit is not None:
            query = query.limit(limit)
        rows = query.all()
        items = [domain_read(domain, tenant) for domain, tenant in rows]
        return AdminDomainPage(items=items, total=total, counts=counts)

    def count_domains(self, db: Session, *, tenant_id: int | None = None) -> AdminDomainCounts:
        query = db.query(TenantDomain.status, TenantDomain.is_healthy, func.count()).group_by(TenantDomain.status, TenantDomain.is_healthy)
        if tenant_id is not None:
            query = query.filter(TenantDomain.tenant_id == tenant_id)
        return summarize_domain_counts(query.all())


def domain_read(domain: TenantDomain, tenant: Tenant) -> AdminDomainRead:
    return AdminDomainRead(
        id=domain.public_id,
        tenant_id=tenant.public_id,
        tenant_name=tenant.name,
        purpose=domain.purpose,
        domain=domain.domain,
        status=domain.status,
        is_healthy=domain.is_healthy,
        last_checked_at=domain.last_checked_at,
        verified_at=domain.verified_at,
        created_at=domain.created_at,
        cert_expires_at=domain.cert_expires_at,
        check_code=(domain.last_check_detail or {}).get("code"),
    )


def domain_detail(domain: TenantDomain, tenant: Tenant) -> AdminDomainDetail:
    detail = domain.last_check_detail or {}
    checked_at = None
    try:
        checked_at = datetime.fromisoformat(detail["checked_at"]) if detail.get("checked_at") else None
    except (TypeError, ValueError):
        checked_at = None
    return AdminDomainDetail(
        **domain_read(domain, tenant).model_dump(),
        expected_host=detail.get("expected_host"),
        expected_ips=[str(ip) for ip in detail.get("expected_ips") or []],
        found_ips=[str(ip) for ip in detail.get("found_ips") or []],
        tls=detail.get("tls"),
        detail_checked_at=checked_at,
    )


def summarize_domain_counts(rows: list[tuple[str, bool, int]]) -> AdminDomainCounts:
    """(status, is_healthy, Anzahl) -> Kennzahlen. Eine ausstehende Domain zählt nie als «nicht
    erreichbar»: sie wurde noch gar nicht geprüft."""
    counts = AdminDomainCounts()
    for status, is_healthy, count in rows:
        counts.total += count
        if status == "pending":
            counts.pending += count
        elif is_healthy:
            counts.active += count
        else:
            counts.unreachable += count
    return counts
