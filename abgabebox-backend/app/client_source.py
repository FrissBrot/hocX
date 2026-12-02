"""Quelle einer öffentlichen Anfrage für Grenzen je Besucher (wie backend app/core/client_ip.py).

X-Forwarded-For wird nur ausgewertet, wenn die Verbindung von einem vertrauenswürdigen Proxy kommt
(Traefik im Compose-Netz, ``trusted_proxy_cidrs``), und zwar von rechts: der erste Eintrag, der
nicht selbst ein vertrauenswürdiger Proxy ist. ``rate_limit_source`` zählt IPv4 je Adresse und
IPv6 je /64 - ein Anschluss hat ein ganzes /64, Grenzen je /128 liessen sich sonst mit jeder neuen
Adresse umgehen (gleiche Regel wie backend ``rate_limit_source``).

``trusted_proxy_hosts`` (Release: ``traefik``, M16/E-03) ersetzt die Netzbereiche durch die
aufgelösten Adressen dieser Namen - wie im Backend (app/core/client_ip.py), mit derselben
Zwischenspeicherung und demselben Verhalten bei einer gescheiterten Auflösung.
"""
from __future__ import annotations

import ipaddress
import socket
import threading
import time
from functools import lru_cache

from starlette.requests import HTTPConnection

from app.config import settings


@lru_cache(maxsize=8)
def _networks(raw: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    return tuple(ipaddress.ip_network(part.strip(), strict=False) for part in raw.split(",") if part.strip())


HOSTS_TTL_SECONDS = 30.0
EMPTY_RETRY_SECONDS = 2.0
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
    # Auflösung gescheitert: letzten bekannten Stand behalten (gilt erneut HOSTS_TTL_SECONDS). Gab es
    # noch nie einen Stand (z. B. Start vor Traefik), nur kurz merken - sonst erschienen alle Besucher
    # 30 s lang als Proxy-Adresse (eine Quelle für Grenzen und Captcha-Bindung).
    addresses = frozenset(found) if found or cached is None else cached[1]
    stamp = now if addresses else now - HOSTS_TTL_SECONDS + EMPTY_RETRY_SECONDS
    with _hosts_lock:
        _hosts_cache[raw] = (stamp, addresses)
    return addresses


def _is_trusted(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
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
    return hops[0] if hops else peer


def source_key(address: str | None) -> str:
    """IPv4 (auch IPv4-in-IPv6) je Adresse, IPv6 je /64, Unlesbares gekürzt als eigener Schlüssel."""
    try:
        ip = ipaddress.ip_address((address or "").strip())
    except ValueError:
        return f"x:{(address or 'unknown')[:64]}"
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.version == 4:
        return str(ip)
    return str(ipaddress.ip_network(f"{ip}/64", strict=False))


def rate_limit_source(request: HTTPConnection) -> str:
    return source_key(client_ip(request))
