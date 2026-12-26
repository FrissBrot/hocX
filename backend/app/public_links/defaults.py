"""Standardfristen neuer öffentlicher Links (Privacy-Audit 2026-11-28, PBD-003 / ABG-002).

Ein neuer Link läuft ohne weitere Angabe nach ``DEFAULT_LINK_VALIDITY_DAYS`` Tagen ab;
«unbefristet» ist eine bewusste Wahl im Dialog (``unlimited`` im Request). Bestehende Links
bleiben, wie sie sind: es gibt keine Datenmigration der Fristen.

Entscheid je Link-Art der Registry (``providers.py``):

- ``share_link`` (Dateien, Alben): 90 Tage. Der Link zeigt Inhalte ohne Anmeldung, wird meist für
  einen Anlass verschickt und danach vergessen.
- ``submission_link`` (Abgabebox): 90 Tage für Links, die jemand im Dialog anlegt. Ein Link hängt
  an beliebig vielen Abgaben (n:m) und entsteht unabhängig von ihnen - ein Abgabedatum, an das sich
  die Frist hängen liesse, gibt es beim Anlegen nicht. Der Standard-Link, den das System für einen
  neuen Verein (oder beim Klonen/Importieren) anlegt, bleibt unbefristet: niemand trifft dort
  eine Wahl, und er ist für jede neue Abgabe vorausgewählt; die Frist lässt sich nachträglich setzen.
- ``calendar_feed`` (Kalender-Abos): keine Frist. Ein Abo, das nach 90 Tagen still leer bleibt,
  bemerkt niemand; es gehört einer Person, die es selbst erneuern oder widerrufen kann.
- ``account_link`` (Einladung, Passwort): hat bereits kurze Fristen und gilt nur einmal.
- ``submission_access`` (persönliche Abgabe-Links): läuft bereits zwingend ab (``expires_at NOT NULL``).
- ``album_partner``: kein Token, sondern eine Freigabe zwischen zwei Vereinen mit Annahme und
  Widerruf - keine Frist.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DEFAULT_LINK_VALIDITY_DAYS = 90
# Wie ShareLinkCreate: ein Datum gilt bis zum Ende dieses Tages in Schweizer Zeit.
LINK_EXPIRY_TZ = ZoneInfo("Europe/Zurich")


def end_of_swiss_day(day: date) -> datetime:
    return datetime.combine(day, time(23, 59, 59), tzinfo=LINK_EXPIRY_TZ)


def default_link_expiry(now: datetime | None = None) -> datetime:
    """Ende des Tages (Schweizer Zeit), der ``DEFAULT_LINK_VALIDITY_DAYS`` Tage nach ``now`` liegt."""
    moment = now or datetime.now(UTC)
    return end_of_swiss_day(moment.astimezone(LINK_EXPIRY_TZ).date() + timedelta(days=DEFAULT_LINK_VALIDITY_DAYS))


def resolve_new_link_expiry(expires_at: datetime | None, *, unlimited: bool, now: datetime | None = None) -> datetime | None:
    """Ablauf eines NEUEN Links: das gewählte Datum, sonst die Standardfrist; ``None`` nur bei
    ausdrücklich unbefristet."""
    if expires_at is not None:
        return expires_at
    return None if unlimited else default_link_expiry(now)


def ensure_storable_expiry(value: datetime | None) -> datetime | None:
    """Ablaufdatum, das sich als UTC-Zeitpunkt speichern und zurücklesen lässt. Ein Datum mit
    Zeitzonenversatz am Rand (``9999-12-31T23:59:59-12:00``, ``0001-01-01T00:00:00+14:00``) liegt in
    UTC ausserhalb von Jahr 1..9999: die Datenbank lehnte es mit DataError ab (500 + Fehlerprotokoll)."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    try:
        value.astimezone(UTC)
    except OverflowError:
        raise ValueError("Ablaufdatum liegt ausserhalb des gültigen Bereichs") from None
    return value
