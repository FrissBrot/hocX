"""Vereinssprache und Kanton (Einrichtung 1.11, Migration 0505).

Eine Stelle für die Rückfälle, damit sie überall gleich gelten:

- ``tenant_default_language``: Sprache des Vereins, sonst die Standardsprache aus
  ``i18n/locales.json``. Standardsprache neuer Personen (``app_user.preferred_language`` ist
  NOT NULL, eine Person «ohne eigene Sprache» gibt es darum nur bis zu ihrem ersten Login).
- ``mail_language``: Mails an Personen, die hocX noch nie geöffnet haben (Einladung, Personen ohne
  Login), gehen in der Vereinssprache - ausser die Person hat ausdrücklich eine andere als die
  Standardsprache erhalten. Wer sich einmal angemeldet hat, bekommt immer seine eigene Sprache.
- ``tenant_document_language``: Dokumentsprache, sonst Vereinssprache, sonst Standard.

Der Kanton (``region_code``, ISO 3166-2) wird gegen die Regionen der OpenHolidays API geprüft
(Antwort 24 h zwischengespeichert). Ist die API nicht erreichbar oder abgeschaltet, gilt nur die
Formatprüfung - der Kanton dient bloss als Vorschlag für Feiertage und Schulferien.
"""
from __future__ import annotations

import logging
import re

from sqlalchemy.orm import Session

from app.core.locale_config_generated import DEFAULT_LOCALE, SUPPORTED_LOCALES
from app.models import Tenant

_logger = logging.getLogger(__name__)

REGION_RE = re.compile(r"^[A-Z]{2}-[A-Z0-9]{1,12}$")


class TenantLocaleError(ValueError):
    """Kuratierter Eingabefehler (Route antwortet 422 mit ``code``)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def tenant_default_language(tenant: Tenant | None) -> str:
    value = tenant.default_language if tenant is not None else None
    return value if value in SUPPORTED_LOCALES else DEFAULT_LOCALE


def default_language_for(db: Session, tenant_id: int | None) -> str:
    return tenant_default_language(db.get(Tenant, tenant_id) if tenant_id is not None else None)


def tenant_document_language(tenant: Tenant | None) -> str:
    if tenant is not None and tenant.document_language in SUPPORTED_LOCALES:
        return tenant.document_language
    return tenant_default_language(tenant)


def document_language_for(db: Session, tenant_id: int | None) -> str:
    return tenant_document_language(db.get(Tenant, tenant_id) if tenant_id is not None else None)


def mail_language(db: Session, person) -> str:
    """Sprache einer Mail an ``person`` (app_user)."""
    own = person.preferred_language if person.preferred_language in SUPPORTED_LOCALES else DEFAULT_LOCALE
    if person.first_login_at is not None or own != DEFAULT_LOCALE:
        return own
    tenant = db.get(Tenant, person.tenant_id)
    if tenant is None or tenant.default_language not in SUPPORTED_LOCALES:
        return own
    return tenant.default_language


def normalize_default_language(value: str | None) -> str | None:
    """Leer = Standard (NULL). Unbekannte Sprache -> ``unsupported_language``."""
    cleaned = (value or "").strip().lower()
    if not cleaned:
        return None
    if cleaned not in SUPPORTED_LOCALES:
        raise TenantLocaleError("unsupported_language")
    return cleaned


def normalize_region_code(value: str | None) -> str | None:
    """Leer = kein Kanton (NULL). Format ISO 3166-2, danach Abgleich mit der OpenHolidays API."""
    cleaned = (value or "").strip().upper()
    if not cleaned:
        return None
    if not REGION_RE.match(cleaned):
        raise TenantLocaleError("invalid_region")
    known = _known_regions(cleaned[:2])
    if known is not None and cleaned not in known:
        raise TenantLocaleError("invalid_region")
    return cleaned


def _known_regions(country: str) -> set[str] | None:
    """Regionen der ersten Ebene (Kantone) eines Landes oder ``None``, wenn die API nicht
    verfügbar ist (dann nur Formatprüfung). Ein unbekanntes Land ergibt eine leere Menge."""
    from app.services.cloud_import.http import ProviderError
    from app.services.connections import providers
    from app.services.connections import sync as base_sync
    from app.services.connections.holidays import api as holiday_api
    from app.services.connections.holidays import sync as holiday_sync
    from app.services.connections.providers.base import InvalidSourceData

    try:
        found = holiday_sync.provider()
    except base_sync.SyncFailure:
        return None
    client = providers.client_for(found)
    try:
        countries = {str(item.get("isoCode") or "").upper() for item in found.countries(client)}
        if country not in countries:
            return set()
        items = holiday_api.flatten_subdivisions(found.subdivisions(client, country), None, max_depth=1)
    except (ProviderError, InvalidSourceData):
        # Erwarteter Ausfall eines externen Dienstes: Formatprüfung genügt (Vorschlagswert)
        _logger.info("OpenHolidays nicht erreichbar, Kanton nur im Format geprüft")
        return None
    return {item["code"] for item in items if item["level"] == 1}
