"""Sprache der Organisation (Einrichtung 1.11, Migration 0505).

Eine Stelle für die Rückfälle, damit sie überall gleich gelten:

- ``tenant_default_language``: Sprache des Vereins, sonst die Standardsprache aus
  ``i18n/locales.json``. Standardsprache neuer Personen (``app_user.preferred_language`` ist
  NOT NULL, eine Person «ohne eigene Sprache» gibt es darum nur bis zu ihrem ersten Login).
- ``mail_language``: Mails an Personen, die hocX noch nie geöffnet haben (Einladung, Personen ohne
  Login), gehen in der Vereinssprache - ausser die Person hat ausdrücklich eine andere als die
  Standardsprache erhalten. Wer sich einmal angemeldet hat, bekommt immer seine eigene Sprache.
- ``tenant_document_language``: Sprache für Dokumente = Sprache der Organisation. Seit 1.16 gibt es
  keine eigene Dokumentsprache mehr; nur eine ältere, abweichende (``tenant.document_language``,
  Migration 1350) gilt als Ausnahme weiter, bis sie in den Einstellungen zurückgesetzt wird.
  Reihenfolge beim Export: feste Sprache der Vorlage, sonst Sprache aus dem Export-Dialog, sonst diese.

Der Kanton der Organisation (``region_code``) ist seit 1.12 entfernt (Migration 0620); Feiertags-
und Schulferienquellen speichern ihre Regionen selbst.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.locale_config_generated import DEFAULT_LOCALE, SUPPORTED_LOCALES
from app.models import Tenant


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
