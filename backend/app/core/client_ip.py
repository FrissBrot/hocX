"""Echte Client-IP hinter Traefik (MAIN-SEC-007).

Traefik vertraut ohne `forwardedHeaders.trustedIPs` keinen vom Client mitgeschickten
X-Forwarded-*-Headern und setzt X-Forwarded-For selbst auf die Quelladresse. Der Header wird
trotzdem nur ausgewertet, wenn die Verbindung von einem vertrauenswürdigen Proxy kommt
(`trusted_proxy_cidrs`, Default: private Netze, in denen Traefik im Compose-Netz liegt) - wer
das Backend direkt erreicht, kann seine Adresse so nicht fälschen. Ausgewertet wird von rechts:
der erste Eintrag, der nicht selbst ein vertrauenswürdiger Proxy ist.

Enger (Security-Audit 2026-11-28, M16/E-03): ``trusted_proxy_hosts`` (Release: ``traefik``) ersetzt
die Netzbereiche durch die Adressen, auf die diese Namen im Compose-Netz auflösen. Dann zählt nur
Traefik als Proxy, nicht jeder andere Container im selben Netz (Frontends, docs, Worker), der
sonst mit gefälschtem X-Forwarded-For Sperren und Zähler umgehen könnte. Die Auflösung gilt
``HOSTS_TTL_SECONDS``; scheitert sie, bleibt der letzte bekannte Stand (ein kurzer DNS-Aussetzer
macht nicht alle Nutzer zu einer Adresse). Ohne je eine Adresse gilt niemand als Proxy.
"""
from __future__ import annotations

import ipaddress
import socket
import threading
import time
from functools import lru_cache

from starlette.requests import HTTPConnection

from app.core.config import settings


@lru_cache(maxsize=8)
def _networks(raw: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    return tuple(ipaddress.ip_network(part.strip(), strict=False) for part in raw.split(",") if part.strip())


HOSTS_TTL_SECONDS = 30.0
_hosts_lock = threading.Lock()
_hosts_cache: dict[str, tuple[float, frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address]]] = {}


def _resolve(name: str) -> set[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    found: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    try:
        infos = socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return found
    for info in infos:
        try:
            found.add(ipaddress.ip_address(str(info[4][0]).split("%", 1)[0]))
        except ValueError:
            continue
    return found


def _host_addresses(raw: str) -> frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    now = time.monotonic()
    with _hosts_lock:
        cached = _hosts_cache.get(raw)
    if cached is not None and now - cached[0] < HOSTS_TTL_SECONDS:
        return cached[1]
    found: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    for name in (part.strip() for part in raw.split(",")):
        if name:
            found |= _resolve(name)
    # Auflösung gescheitert: letzten bekannten Stand behalten (gilt erneut HOSTS_TTL_SECONDS)
    addresses = frozenset(found) if found or cached is None else cached[1]
    with _hosts_lock:
        _hosts_cache[raw] = (now, addresses)
    return addresses


def _parse(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip


def address_in_hosts(address: str, raw_hosts: str) -> bool:
    """Ist ``address`` eine der Adressen, auf die die Namen in ``raw_hosts`` (Komma-Liste)
    auflösen? Gleiche Auflösung und gleicher Zwischenspeicher wie ``trusted_proxy_hosts``. Leere
    Liste = niemand. Für das Admin-Gate (``admin_frontend_hosts``), nicht für X-Forwarded-For."""
    ip = _parse(address)
    if ip is None or not raw_hosts.strip():
        return False
    return ip in _host_addresses(raw_hosts)


def _is_trusted(address: str) -> bool:
    ip = _parse(address)
    if ip is None:
        return False
    if settings.trusted_proxy_hosts.strip():
        return ip in _host_addresses(settings.trusted_proxy_hosts)
    return any(ip in network for network in _networks(settings.trusted_proxy_cidrs))


def client_ip(request: HTTPConnection) -> str:
    peer = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for")
    if not forwarded or not _is_trusted(peer):
        return peer
    hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
    for hop in reversed(hops):
        if not _is_trusted(hop):
            return hop
    # Alle Einträge im eigenen Netz (z. B. Zugriff aus dem LAN): ursprünglichster Eintrag.
    return hops[0] if hops else peer


def rate_limit_source(request: HTTPConnection) -> str:
    """Quelle für Ratelimit-Schlüssel: IPv4 je Adresse, IPv6 je /64 (SEC-AUTH-007, wie der Login).
    Ein Anschluss hat ein ganzes /64 - Grenzen je /128 liessen sich mit jeder neuen Adresse aus dem
    eigenen Netz umgehen. Für jeden IP-basierten Ratelimit-Schlüssel verwenden, nie ``client_ip``."""
    from app.core.auth_pseudonym import source_address  # spät: auth_pseudonym → audit_context → hier

    return source_address(client_ip(request)).exact
