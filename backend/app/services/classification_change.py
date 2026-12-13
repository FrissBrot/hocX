"""Herabstufen - eine Regel für alle Objektarten (hocX 1.16, Paket K8).

Bestand aus K3 (Protokoll), K5 (Dateien, Alben, Abgabe-Aufträge) und K6 (Termine), hier
vereinheitlicht. Für jede Objektart gilt beim **Senken** der Stufe in derselben Reihenfolge:

1. **Recht:** das Bearbeiten-Recht der Art prüft die Route vorher (meetings.edit für Protokolle und
   Termine, files.manage/photos.manage für Dateien und Alben, submissions.manage für Aufträge);
   wählbar ist höchstens die eigene Clearance (``file_classification.ensure_may_change`` bzw.
   ``protocol_classification.change``).
2. **Begründung:** mindestens ``MIN_REASON_LENGTH`` Zeichen (422 ``classification_reason_required``)
   - vor dem Step-up, damit niemand den zweiten Faktor bestätigt und danach an der Begründung
   scheitert.
3. **Sitzung mit MFA-Nachweis** (403 ``classification_mfa_required``) und **frische Bestätigung**
   mit dem zweiten Faktor (Step-up, 403 ``step_up_required``).
4. **Audit** ``<art>.classification_lowered`` mit vorher/nachher und Begründung
   (``audit_action``/``audit_details``), Hochstufen als ``<art>.classification_raised``.

Ausnahme mit Absicht: die Standardstufe einer Sitzungsvorlage (``templates.py``) ist eine
Einstellung für künftige Protokolle, kein Inhalt - dort Step-up und Audit, aber keine Begründung.

Nicht wiederhergestellt beim Senken: Postfach-Kopien, die beim Hochstufen neutralisiert wurden
(``notification_classification.neutralize_*``), bleiben neutral; das nächste Ereignis schreibt
wieder einen vollständigen Eintrag (Entscheid K7/K8, Benutzerdoku «Stufe senken»).
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status

from app.core.security import CurrentUser

MIN_REASON_LENGTH = 3


def ensure_lowering_allowed(user: CurrentUser, *, action: str, reason: str | None) -> str:
    """Vorbedingungen fürs Herabstufen (Schritte 2 und 3). Liefert die bereinigte Begründung."""
    from app.auth_security.step_up import MFA, require_recent_auth

    cleaned = (reason or "").strip()
    if len(cleaned) < MIN_REASON_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "classification_reason_required", "message": "classification_reason_required"},
        )
    if not user.mfa_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "classification_mfa_required", "message": "Herabstufen nur mit zweitem Faktor"},
        )
    require_recent_auth(user, kind=MFA, action=action)
    return cleaned


def audit_action(kind: str, lowering: bool) -> str:
    return f"{kind}.classification_{'lowered' if lowering else 'raised'}"


def audit_details(before: Any, after: Any, *, lowering: bool, reason: str | None, **extra: Any) -> dict[str, Any]:
    details: dict[str, Any] = {**extra}
    if before is not None:
        details["from"] = before
    details["to"] = after
    if lowering:
        details["reason"] = (reason or "").strip()
    return details
