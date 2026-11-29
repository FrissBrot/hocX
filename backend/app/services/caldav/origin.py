"""Öffentliche Adresse für Profile, Links in den Pendenzen und die Anzeige «Server».

Nie aus einem frei wählbaren Header: im Betrieb die eigene App-Domain des Vereins (aktiv, gesund,
gebucht) oder die Hauptdomain. Nur ohne konfigurierte Hauptdomain (Entwicklung, E2E) gilt der Host
der Anfrage."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import settings


@dataclass(frozen=True)
class Origin:
    scheme: str
    host: str  # ohne Port
    port: int

    @property
    def base(self) -> str:
        default = 443 if self.scheme == "https" else 80
        return f"{self.scheme}://{self.host}" + ("" if self.port == default else f":{self.port}")


def _tenant_app_domain(db: Session, tenant_id: int) -> str | None:
    from app.models.entities import TenantDomain
    from app.services import traefik_config_service

    row = (
        db.query(TenantDomain)
        .filter(
            TenantDomain.tenant_id == tenant_id,
            TenantDomain.purpose == "app",
            TenantDomain.status == "active",
            TenantDomain.is_healthy.is_(True),
            TenantDomain.tenant_id.in_(traefik_config_service.tenant_ids_with_custom_domain_feature(db)),
        )
        .one_or_none()
    )
    return row.domain if row is not None else None


def public_origin(db: Session, tenant_id: int, *, request_host: str | None, request_scheme: str) -> Origin:
    if settings.traefik_domain:
        return Origin("https", _tenant_app_domain(db, tenant_id) or settings.traefik_domain, 443)
    host = (request_host or "localhost").split(",")[0].strip()
    name, _, port = host.rpartition(":") if host.count(":") == 1 else (host, "", "")
    scheme = "https" if request_scheme == "https" else "http"
    try:
        port_number = int(port) if port else (443 if scheme == "https" else 80)
    except ValueError:
        name, port_number = host, (443 if scheme == "https" else 80)
    return Origin(scheme, name or host, port_number)
