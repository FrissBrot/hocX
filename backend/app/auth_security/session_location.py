"""Sitzungsnutzung überwachen (1.12.1, Nutzer-Entscheid gegen Cookie-Diebstahl).

Jede Sitzung (``auth_session``) kennt Land (``country``) und, falls eine ASN-Datei vorliegt,
Netzbetreiber (``asn``) der Anmeldung bzw. der letzten Bestätigung. Wird die Sitzung plötzlich aus
einem anderen Land oder Netz genutzt, ist das ein starkes Zeichen für ein gestohlenes Cookie:

- ``session.location_changed`` als Sicherheitsereignis (einmal je Wechsel) - die Alarmregel
  ``session_location`` (threats.py) macht daraus eine Warnung bzw. einen Vorfall je Konto, wie die
  übrigen Kontoregeln.
- ``auth_session_location_check = step_up`` (Standard): bis zur erneuten Bestätigung (Step-up mit
  Passkey/TOTP bzw. Passwort, je nach Konto, ``POST /api/auth/step-up``) antwortet jede
  angemeldete Anfrage mit 403 ``step_up_required`` (``reason: location_changed``); der Browser
  öffnet den Bestätigungsdialog von selbst. Danach gelten Land und Netz der Bestätigung als neue
  Grundlage (``sessions.mark_strong_auth``). ``monitor``: nur das Ereignis. ``off``: nichts.

Kein Alarm bei blossem IP-Wechsel im selben Land/Netz (Mobilfunk, DSL-Zwangstrennung). Verglichen
wird nur, was auf beiden Seiten bekannt ist: private Adressen (z. B. serverseitige Aufrufe des
Frontends), fehlende GeoIP-/ASN-Daten oder Sitzungen ohne Grundlage ergeben nie einen Wechsel.
``auth_session_location_compare = country`` vergleicht nur das Land (z. B. bei häufigem Wechsel
zwischen WLAN und Mobilfunk). Gespeichert werden nur Ländercode und ASN-Nummer, nie die Adresse.

Plattform-Admins haben eigene, zustandslose Sitzungen mit Passkey-Step-up je Aktion
(``admin_step_up.py``) und sind hier nicht erfasst.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.config import settings

REASON = "location_changed"

# Ohne Bestätigung erreichbar: Sitzung lesen, Bestätigung abfragen/abschicken, abmelden.
ALLOWED_PATHS = frozenset({
    "/api/auth/session",
    "/api/auth/step-up",
    "/api/auth/step-up/passkey/start",
    "/api/auth/logout",
})


@dataclass(frozen=True)
class Observation:
    country: str | None
    asn: int | None


def observe(ip: str | None) -> Observation:
    from app.core import geoip

    return Observation(country=geoip.country_for(ip), asn=geoip.asn_for(ip))


def changed(record, seen: Observation) -> bool:
    """True, wenn Land bzw. (mit ASN-Vergleich) Netz der Anfrage von der Grundlage abweicht."""
    if record.country and seen.country and record.country != seen.country:
        return True
    if settings.auth_session_location_compare == "asn" and record.asn and seen.asn and record.asn != seen.asn:
        return True
    return False


def check(db: Session, record, *, user_id: int, tenant_id: int, email: str, ip: str | None) -> bool:
    """Prüft die Sitzung einer angemeldeten Anfrage. True = Bestätigung ausstehend (Anfrage
    sperren, ausser Pfaden aus ALLOWED_PATHS). Schreibt nur bei einem neuen Wechsel bzw. einer
    fehlenden Grundlage."""
    mode = settings.auth_session_location_check
    if mode == "off" or record is None:
        return False
    if record.location_reconfirm_at is not None:
        return mode == "step_up"
    seen = observe(ip)
    if seen.country is None and seen.asn is None:
        return False
    if changed(record, seen):
        previous_country = record.country
        asn_changed = bool(record.asn and seen.asn and record.asn != seen.asn)
        try:
            record.location_reconfirm_at = datetime.now(UTC)
            db.commit()
            _record_event(record, user_id=user_id, tenant_id=tenant_id, email=email, previous_country=previous_country,
                          asn_changed=asn_changed, mode=mode)
        except Exception as exc:  # noqa: BLE001 - Speichern gescheitert: trotzdem sperren (fail closed), kein 500
            _record_error(db, exc, tenant_id=tenant_id, user_id=user_id)
        return mode == "step_up"
    # Grundlage nachtragen (Sitzungen von vor 1.12.1, ASN-Datei neu abgelegt)
    if (record.country is None and seen.country) or (record.asn is None and seen.asn):
        try:
            record.country = record.country or seen.country
            record.asn = record.asn or seen.asn
            db.commit()
        except Exception as exc:  # noqa: BLE001 - Grundlage wird beim nächsten Mal gelernt
            _record_error(db, exc, tenant_id=tenant_id, user_id=user_id)
    return False


def _record_error(db: Session, exc: Exception, *, tenant_id: int, user_id: int) -> None:
    from app.core.error_log import record_system_error

    try:
        db.rollback()
    except Exception:  # noqa: BLE001
        pass
    record_system_error(db, exc=exc, tenant_id=tenant_id, actor_user_id=user_id)


def confirmed(record, ip: str | None) -> None:
    """Nach bestandener Bestätigung: Ort und Netz dieser Anfrage sind die neue Grundlage (ohne
    Commit, sessions.mark_strong_auth)."""
    seen = observe(ip)
    record.location_reconfirm_at = None
    if seen.country:
        record.country = seen.country
    if seen.asn:
        record.asn = seen.asn


def _record_event(record, *, user_id: int, tenant_id: int, email: str, previous_country: str | None, asn_changed: bool, mode: str) -> None:
    from app.auth_security import events
    from app.core.auth_pseudonym import subject_hash

    events.record(
        event_type="session.location_changed", outcome="challenged" if mode == "step_up" else "info",
        user_id=user_id, tenant_id=tenant_id, subject_hash=subject_hash(email), session_id=record.id,
        details={"previous_country": previous_country, "asn_changed": asn_changed, "mode": mode},
    )


def step_up_required_detail() -> dict:
    return {
        "code": "step_up_required",
        "reason": REASON,
        "message": "Deine Sitzung wird von einem anderen Ort oder Netz genutzt. Bitte bestätige deine Identität.",
        "max_age_minutes": 0,
    }
