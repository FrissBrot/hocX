from __future__ import annotations

import ipaddress
import logging
import socket
import ssl
from datetime import datetime, timezone
from typing import Any

from cryptography import x509
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.core.error_log import record_system_error
from app.models import TenantDomain
from app.services import domain_verification_service, traefik_config_service

_logger = logging.getLogger(__name__)

# TLS-Handshake je Domain (1.10, Plan Admin-Panel §6.5): kurz, damit ein hängender Host den Job nicht aufhält.
TLS_TIMEOUT_SECONDS = 5.0
MAX_IPS_IN_DETAIL = 8


def _tls_context() -> ssl.SSLContext:
    """Standardkontext mit ausdrücklich TLS 1.2 als Untergrenze (CodeQL py/insecure-protocol):
    nicht vom Default der Python-/OpenSSL-Version abhängig. Ein Host, der nur TLS 1.0/1.1
    spricht, gilt damit als «tls_unreachable» - wie für jeden aktuellen Browser."""
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _read_certificate(ip: str, domain: str) -> tuple[datetime | None, str]:
    """Zertifikat, das ``ip`` für ``domain`` (SNI) ausliefert: (Ablauf, Code). Code «ok», wenn es
    gültig ist; «tls_invalid», wenn es nicht passt/abgelaufen ist (Ablauf dann aus dem ungeprüften
    Zertifikat); «tls_unreachable», wenn kein Handshake zustande kommt. Es wird nur der Handshake
    gemacht, keine Anfrage gesendet; ``acme.json`` (private Schlüssel) wird nie gelesen."""

    def handshake(context: ssl.SSLContext) -> bytes | None:
        with socket.create_connection((ip, 443), timeout=TLS_TIMEOUT_SECONDS) as raw:
            with context.wrap_socket(raw, server_hostname=domain) as tls:
                return tls.getpeercert(binary_form=True)

    code = "ok"
    try:
        der = handshake(_tls_context())
    except ssl.SSLCertVerificationError:
        code = "tls_invalid"
        unverified = _tls_context()
        unverified.check_hostname = False
        unverified.verify_mode = ssl.CERT_NONE
        try:
            der = handshake(unverified)
        except (OSError, ssl.SSLError, ValueError):
            return None, code
    except (OSError, ssl.SSLError, ValueError):
        # ValueError/UnicodeError: Name lässt sich nicht als SNI kodieren (IDNA)
        return None, "tls_unreachable"
    if not der:
        return None, "tls_unreachable"
    try:
        expires = x509.load_der_x509_certificate(der).not_valid_after_utc
    except ValueError:
        return None, "tls_invalid"
    return expires, code


def check_domain(row: TenantDomain, *, booked: bool, now: datetime | None = None, with_tls: bool = True) -> dict[str, Any]:
    """Prüft eine Domain und schreibt Ergebnis, Details und (bei aktiven Domains) ``is_healthy``
    an die Zeile (ohne Commit). Details nur aus öffentlichen DNS-Daten: erwartete und gefundene
    IP-Adressen und ein Code (``ok``, ``not_booked``, ``no_target``, ``dns_missing``,
    ``dns_mismatch``, ``tls_invalid``, ``tls_unreachable``)."""
    now = now or datetime.now(timezone.utc)
    target_host = traefik_config_service.target_host_for_purpose(row.purpose)
    expected = sorted(domain_verification_service._resolve_ips(target_host)) if target_host else []
    found = sorted(domain_verification_service._resolve_ips(row.domain))
    common = sorted(set(expected) & set(found))
    if not booked:
        code = "not_booked"
    elif not target_host or not expected:
        code = "no_target"
    elif not found:
        code = "dns_missing"
    elif not common:
        code = "dns_mismatch"
    else:
        code = "ok"
    routable = code == "ok"
    tls_code = None
    if routable and with_tls:
        # Nur an eine IP, die zu unserem Ziel gehört: so verbindet sich der Job nie mit einem
        # beliebigen Host, auf den ein Mandant seine Domain zeigen lässt (kein SSRF-Hebel).
        ip = common[0]
        address = ipaddress.ip_address(ip)
        if not (address.is_loopback or address.is_unspecified or address.is_link_local):
            expires, tls_code = _read_certificate(ip, row.domain)
            if expires is not None:
                row.cert_expires_at = expires
            if tls_code != "ok":
                code = tls_code
    row.last_check_detail = {
        "checked_at": now.isoformat(),
        "code": code,
        "expected_host": target_host or None,
        "expected_ips": expected[:MAX_IPS_IN_DETAIL],
        "found_ips": found[:MAX_IPS_IN_DETAIL],
        "tls": tls_code,
    }
    if row.status == "active":
        # Gesund heisst wie bisher: im Abo und DNS zeigt auf uns. Ein TLS-Problem allein macht die
        # Domain nicht «nicht erreichbar» (Hairpin-NAT im eigenen Netz kann den Handshake verhindern);
        # es steht im Detail und im Systemcheck «Zertifikate».
        row.is_healthy = routable
    row.last_checked_at = now
    return row.last_check_detail


def run_health_check(db: Session) -> None:
    """Re-checks that every active custom domain still resolves to us and updates is_healthy /
    last_checked_at accordingly. Does NOT touch Traefik routing - a domain flagged unhealthy
    stays routed (a DNS check can be a transient false negative; auto-unrouting on that signal
    risks the exact kind of instability this is meant to guard against). The flag only feeds
    visibility (admin/self-service UI) and gates the "auto-redirect to custom domain" bridge -
    explicitly set unhealthy here (security-audit FEAT-01, audit 08), so a domain whose tenant lost
    `custom_domain` stops being reported healthy and stops being offered by the bridge, even before the next
    regenerate() physically removes its Traefik router.

    Seit 1.10 zusätzlich: Ablauf des Zertifikats (TLS-Handshake) und Prüfdetails für den
    Admin-Drawer (check_domain)."""
    booked_ids = set(
        db.scalars(
            select(TenantDomain.id).where(TenantDomain.status == "active", traefik_config_service.domain_feature_booked())
        )
    )
    rows = db.query(TenantDomain).filter(TenantDomain.status == "active").all()
    now = datetime.now(timezone.utc)
    domain_ids = [row.id for row in rows]
    # Erst lesen und die Transaktion schliessen: DNS und TLS können je Domain Sekunden dauern, die
    # Session soll derweil nicht offen in einer Transaktion warten (idle_in_transaction, 0135).
    db.commit()
    for domain_id in domain_ids:
        row = db.get(TenantDomain, domain_id)
        if row is None or row.status != "active":
            continue
        # Vor der Prüfung merken: nach einem Rollback ist die Zeile abgelaufen, und wurde sie
        # inzwischen gelöscht, scheitert jeder Attributzugriff (ObjectDeletedError) - im
        # except-Block brach das den ganzen Lauf ab, die übrigen Domains blieben ungeprüft.
        tenant_id = row.tenant_id
        try:
            # Nicht (mehr) im Abo: Traefik bedient die Domain nicht - nicht weiter als gesund
            # ausweisen (Audit 08, 2026-11: blieb nach einem Downgrade grün «Verifiziert»).
            check_domain(row, booked=domain_id in booked_ids, now=now)
            db.commit()
        except StaleDataError:
            # Erwartet, kein Fehler: der Verein hat die Domain während DNS/TLS entfernt oder durch
            # eine neu bestätigte ersetzt - es gibt nichts mehr, woran das Ergebnis gehört.
            db.rollback()
            _logger.info("Domain %s wurde während der Prüfung entfernt", domain_id)
        except Exception as exc:  # eine Domain darf die übrigen nicht aufhalten
            db.rollback()
            _logger.exception("Domain-Prüfung für Domain %s fehlgeschlagen", domain_id)
            record_system_error(db, exc=exc, tenant_id=tenant_id)


def is_booked(db: Session, domain_id: int) -> bool:
    return db.scalar(
        select(TenantDomain.id).where(TenantDomain.id == domain_id, traefik_config_service.domain_feature_booked())
    ) is not None
