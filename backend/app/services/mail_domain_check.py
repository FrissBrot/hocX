"""Prüfung «Mail-Domain» (1.15, RUNBOOK 40): öffentliche DNS-Einträge der Absender-Domain.

Der Job ``mail_domain_check`` (Backend, täglich) fragt öffentliche DNS-Einträge ab - kein Postfach,
kein Secret, keine Daten von Organisationen - und legt das Ergebnis in Redis ab; der Systemmonitor
(``system_health_service._check_mail_domain``) liest es, /admin/system zeigt es, Abweichungen gehen
als Warnung über den bestehenden ntfy-Weg (system_alert_service, mit Entprellung).

Geprüft (Domain aus MAIL_DOMAIN_CHECK_DOMAIN, sonst die der Absenderadresse in /admin/notifications):
- SPF: genau ein ``v=spf1``-Eintrag, optional mit ``include:<MAIL_SPF_INCLUDE>`` (Versanddienst)
- DKIM: ``<MAIL_DKIM_SELECTOR>._domainkey.<domain>`` löst zu einem Schlüssel auf (ohne Selektor: nicht geprüft)
- DMARC: vorhanden und Stufe; ``p=none`` ist nur ein Hinweis («Beobachtungsmodus»), fehlend eine Warnung
- CAA: vorhanden
- MTA-STS und TLS-RPT: nur zur Information
DNS-Fehler (Zeitüberschreitung, kein Nameserver) sind keine Abweichung: der Check bleibt dann grau.
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import settings

_logger = logging.getLogger(__name__)

REDIS_KEY = "hocx:system:mail_domain_check"
# Ergebnis länger als die Überwachung des Jobs aufbewahren (überfällig meldet job_registry)
RESULT_TTL_SECONDS = 14 * 24 * 3600
# Älter = veraltet (grau); der Job läuft täglich, ein ausgefallener Lauf meldet /admin/jobs.
STALE_AFTER_SECONDS = 3 * 24 * 3600
DNS_LIFETIME_SECONDS = 5.0

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN = re.compile(rf"{_LABEL}(?:\.{_LABEL})+")
_SELECTOR = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")
_SPF_INCLUDE = re.compile(rf"{_LABEL}(?:\.{_LABEL})+")
_DMARC_POLICY = re.compile(r"(?:^|;)\s*p\s*=\s*([a-z]+)", re.IGNORECASE)
_DKIM_KEY = re.compile(r"(?:^|;)\s*p\s*=\s*([^;\s]*)", re.IGNORECASE)


class DnsLookupError(RuntimeError):
    """Abfrage nicht beantwortbar (Zeitüberschreitung, SERVFAIL) - nicht dasselbe wie «kein Eintrag»."""


# (name, typ) -> Texte der Einträge; leere Liste = kein Eintrag (NXDOMAIN/NoAnswer)
Resolver = Callable[[str, str], list[str]]


def _dns_resolve(name: str, record_type: str) -> list[str]:
    import dns.exception
    import dns.resolver

    try:
        answers = dns.resolver.resolve(name, record_type, lifetime=DNS_LIFETIME_SECONDS)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except dns.exception.DNSException as exc:
        raise DnsLookupError(type(exc).__name__) from exc
    if record_type == "TXT":
        # Lange TXT-Werte kommen in Stücken - zusammensetzen
        return [b"".join(record.strings).decode(errors="ignore") for record in answers]
    return [record.to_text() for record in answers]


def _normalize(value: str | None, pattern: re.Pattern[str]) -> str | None:
    cleaned = (value or "").strip().lower().rstrip(".")
    return cleaned if cleaned and len(cleaned) <= 253 and pattern.fullmatch(cleaned) else None


@dataclass(frozen=True)
class Target:
    domain: str | None
    selector: str | None
    spf_include: str | None


def target(db: Session | None) -> Target:
    """Was geprüft wird - nur aus der Konfiguration (Env bzw. Absenderadresse des Betreibers)."""
    domain = _normalize(settings.mail_domain_check_domain, _DOMAIN)
    if domain is None and db is not None:
        from app.models import PlatformNotificationSettings

        row = db.get(PlatformNotificationSettings, 1)
        if row is not None and row.email_from_address:
            domain = _normalize(row.email_from_address.rpartition("@")[2], _DOMAIN)
    return Target(domain, _normalize(settings.mail_dkim_selector, _SELECTOR), _normalize(settings.mail_spf_include, _SPF_INCLUDE))


def _lookup(resolve: Resolver, name: str, record_type: str) -> list[str] | None:
    try:
        return resolve(name, record_type)
    except DnsLookupError:
        return None


def _with_prefix(values: list[str] | None, prefix: str) -> list[str] | None:
    if values is None:
        return None
    return [value.strip() for value in values if value.strip().lower().startswith(prefix)]


def evaluate(spec: Target, resolve: Resolver = _dns_resolve) -> dict:
    """Alle Einträge abfragen und bewerten (ohne Speichern). Werte je Eintrag:
    spf ok|missing|multiple|include_missing|error · dkim ok|missing|not_configured|error ·
    dmarc reject|quarantine|none|invalid|missing|error · caa ok|missing|error ·
    mta_sts / tls_rpt present|absent|error."""
    domain = spec.domain
    assert domain is not None
    result: dict = {"domain": domain, "checked_at": int(time.time())}

    spf = _with_prefix(_lookup(resolve, domain, "TXT"), "v=spf1")
    if spf is None:
        result["spf"] = "error"
    elif not spf:
        result["spf"] = "missing"
    elif len(spf) > 1:
        result["spf"] = "multiple"  # RFC 7208: mehrere Einträge = permerror
    elif spec.spf_include and f"include:{spec.spf_include}" not in spf[0].lower().split():
        result["spf"] = "include_missing"
    else:
        result["spf"] = "ok"

    if not spec.selector:
        result["dkim"] = "not_configured"
    else:
        dkim = _lookup(resolve, f"{spec.selector}._domainkey.{domain}", "TXT")
        if dkim is None:
            result["dkim"] = "error"
        else:
            keys = [match.group(1) for value in dkim if (match := _DKIM_KEY.search(value))]
            # «p=» leer = widerrufener Schlüssel
            result["dkim"] = "ok" if any(keys) else "missing"

    dmarc = _with_prefix(_lookup(resolve, f"_dmarc.{domain}", "TXT"), "v=dmarc1")
    if dmarc is None:
        result["dmarc"] = "error"
    elif len(dmarc) != 1:
        result["dmarc"] = "missing" if not dmarc else "invalid"
    else:
        match = _DMARC_POLICY.search(dmarc[0])
        policy = match.group(1).lower() if match else ""
        result["dmarc"] = policy if policy in ("none", "quarantine", "reject") else "invalid"

    caa = _lookup(resolve, domain, "CAA")
    result["caa"] = "error" if caa is None else ("ok" if any(" issue" in f" {value.lower()}" for value in caa) else "missing")

    for key, name, prefix in (("mta_sts", f"_mta-sts.{domain}", "v=stsv1"), ("tls_rpt", f"_smtp._tls.{domain}", "v=tlsrptv1")):
        values = _with_prefix(_lookup(resolve, name, "TXT"), prefix)
        result[key] = "error" if values is None else ("present" if values else "absent")
    return result


def problems(result: dict) -> list[str]:
    """Abweichungen, die eine Warnung (und ntfy) auslösen, als Kurznamen der Einträge."""
    found = []
    if result.get("spf") in ("missing", "multiple", "include_missing"):
        found.append("SPF")
    if result.get("dkim") == "missing":
        found.append("DKIM")
    if result.get("dmarc") in ("missing", "invalid"):
        found.append("DMARC")
    if result.get("caa") == "missing":
        found.append("CAA")
    return found


def _redis():
    try:
        from app.core.redis_client import get_redis_sync

        return get_redis_sync()
    except Exception:  # noqa: BLE001 - ohne Redis kein Status (Check bleibt grau)
        return None


def save(result: dict) -> None:
    client = _redis()
    if client is not None:
        client.set(REDIS_KEY, json.dumps(result), ex=RESULT_TTL_SECONDS)


def load() -> dict | None:
    client = _redis()
    if client is None:
        return None
    raw = client.get(REDIS_KEY)
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def run_job(db: Session, resolve: Resolver = _dns_resolve) -> dict | None:
    """Tick des Jobs mail_domain_check. Ohne konfigurierte Domain: nichts zu prüfen (der Check zeigt
    «nicht eingerichtet»). Ein Redis-Fehler wirft - der Loop meldet den Lauf dann als fehlgeschlagen."""
    spec = target(db)
    if spec.domain is None:
        return None
    result = evaluate(spec, resolve)
    save(result)
    found = problems(result)
    if found:
        _logger.warning("Mail-Domain %s: Abweichung bei %s", spec.domain, ", ".join(found))
    return result
