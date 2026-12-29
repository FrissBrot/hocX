"""Frische Passkey-Bestätigung (Step-up) für kritische Admin-Aktionen (Security-Review M2/L7).

Eine Admin-Session allein genügt für diese Aktionen nicht: Der Browser holt zuerst eine Challenge
(``POST /api/admin/mfa/step-up/start`` mit Zweck, Methode, Pfad und SHA-256 des Request-Bodys), lässt
sie vom Passkey signieren und schickt die Assertion im Header ``X-Hocx-Step-Up`` (base64url-JSON
``{"flow_token": ..., "credential": {...}}``) mit der eigentlichen Anfrage. Das Backend prüft

- Zweck und Konto (der Vorgang gehört zu diesem Admin und Zweck),
- die Bindung: Methode, Pfad und Body-Hash der tatsächlichen Anfrage müssen dem entsprechen, was beim
  Start angegeben wurde (eine Bestätigung für «Admin X anlegen» gilt nicht für «Admin Y löschen»),
- die Assertion selbst (Origin, RP-ID, UV, Signatur, Zähler) - einmalig.

``require_step_up(purpose)`` prüft sofort (als Dependency). Routen, die vorher fachlich prüfen
wollen (Backup-Restore: ein Tippfehler soll keine Bestätigung verbrauchen), nehmen
``step_up_proof(purpose)`` und rufen ``proof.verify(db, admin_id)`` selbst auf.
"""
from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from functools import cache
from typing import Any
from urllib.parse import unquote

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_write
from app.core.db import get_db

STEP_UP_HEADER = "x-hocx-step-up"
MAX_HEADER_BYTES = 16 * 1024

# Zwecke - jede Bestätigung gilt nur für genau einen.
PURPOSES = frozenset({
    "passkey-manage",
    "admin-manage",
    "tenant-delete",
    "tenant-export",
    "storage-destructive",
    "backup-restore",
    "backup-settings",
    "catalog-change",
    "user-mfa-reset",
    "user-manage",
    "platform-settings",
    # 1.5.1 (Plan §8.2): eigene Zwecke statt Sammelzwecke - eine Bestätigung für «Sperre setzen»
    # gilt so nie für «Export» oder «Person auflösen».
    "user-credentials",   # Zurücksetzungslink/Einladung senden (ersetzt das Passwort-Setzen)
    "tenant-import",      # Mandant aus Datei anlegen (bestätigt wird das Import-Ticket, s. admin.py)
    "security-block",     # Anmeldeschutz: manuell sperren/entsperren
    "security-export",    # Export von Anmeldeereignissen/Audit-Log
    "security-resolve",   # pseudonymisiertes Subjekt eines Ereignisses einer Person zuordnen
    "cloud-import-cancel",  # 1.6: Notfall-Abbruch eines Datei-Imports (Plattform-Admin › Datei-Importe)
    "security-incident",  # 1.6: Vorfall-Status, Zuständig und Notizen (Sicherheit › Vorfälle)
    "recovery-kit",       # 1.9.1: Skript der Notfallmappe anzeigen (Backups › Notfallmappe)
    "privacy-breach",     # 1.10: Verzeichnis der Datenschutzverletzungen (Erfassen, Ändern, Melden)
    # 1.10 Handaktionen (Plan Admin-Panel §6.1/6.4): eine Bestätigung je Sammelaktion bzw. Joblauf
    "tenant-bulk",        # Sammelaktion Mandanten: Plan ändern, Mitteilung an die Admins
    "charge-bulk",        # Sammelaktion Forderungen: bezahlt/erlassen
    "job-run",            # Job jetzt ausführen (Jobs)
    # 1.19 (Register B-08): Vertrauensaussage gegenüber Dritten - Organisation als verifiziert bzw.
    # Nonprofit bestätigen, verlängern oder entziehen. Ablehnen bleibt ohne (erteilt nichts).
    "tenant-verification",
    # 1.20 (RB3, TM-05): Vier-Augen-Antrag eines anderen Owners freigeben
    "approval-decide",
})


# Alle Zwecke ausser der eigenen Passkey-Verwaltung gehören zu Aktionen mit Recht aus dem Katalog: das Recht der Route wird geprüft,
# BEVOR die Bestätigung verbraucht wird (ein Support-Admin verbraucht so nichts).
SELF_SERVICE_PURPOSES = frozenset({"passkey-manage"})


def normalize_step_up_path(path: str) -> str:
    """Pfad prozent-dekodiert vergleichen: das Frontend kodiert Pfadteile mit encodeURIComponent, die
    Anfrage kommt je nach Weg kodiert an (raw_path) - beide Seiten werden gleich dekodiert."""
    return unquote(path)


def step_up_binding(method: str, path: str, body: bytes) -> str:
    return f"{method.upper()} {normalize_step_up_path(path)} {hashlib.sha256(body).hexdigest()}"


def _required(purpose: str) -> HTTPException:
    """403 mit dem Zweck: der zentrale API-Client des Admin-Panels (``frontend/lib/api/client.ts``)
    startet damit die Passkey-Abfrage und wiederholt die Anfrage - ohne Zweck in der Antwort müsste
    jeder Knopf ihn selbst kennen (1.17: Konsole › Assistent speicherte so ohne Passkey-Abfrage)."""
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "admin_step_up_required", "purpose": purpose,
                "message": "Diese Aktion muss mit einem Passkey bestätigt werden"},
    )


@dataclass
class StepUpProof:
    purpose: str
    flow_token: str
    credential: dict[str, Any]
    binding: str
    # Route laut Katalog («METHODE /api/admin/pfad») und Body: für das Vier-Augen-Prinzip (RB3)
    route_key: str | None = None
    body: bytes = b""

    def verify(self, db: Session, admin_id: int) -> None:
        """Passkey prüfen, danach Vier-Augen (services/admin_approval_service.py): eine Aktion aus
        ``FOUR_EYES`` läuft nur mit gültiger Freigabe derselben Anfrage, sonst entsteht ein Antrag (409)."""
        from app.services import admin_approval_service
        from app.services.admin_mfa_service import AdminMfaService

        AdminMfaService().verify_step_up(
            db, admin_id=admin_id, purpose=self.purpose, flow_token=self.flow_token,
            credential=self.credential, binding=self.binding,
        )
        if self.route_key is not None:
            admin_approval_service.enforce(db, admin_id=admin_id, route_key=self.route_key, binding=self.binding, body=self.body)


async def _read_proof(request: Request, purpose: str) -> StepUpProof:
    raw = request.headers.get(STEP_UP_HEADER)
    if not raw or len(raw) > MAX_HEADER_BYTES:
        raise _required(purpose)
    try:
        data = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        flow_token = data["flow_token"]
        credential = data["credential"]
    except (ValueError, KeyError, TypeError) as exc:
        raise _required(purpose) from exc
    if not isinstance(flow_token, str) or not isinstance(credential, dict):
        raise _required(purpose)
    body = await request.body()
    raw_path = request.scope.get("raw_path")
    path = raw_path.decode("latin-1") if raw_path else request.url.path
    from app.core import platform_authz

    route = request.scope.get("route")
    path_format = platform_authz.admin_path_format(getattr(route, "path", None), request.scope.get("path") or request.url.path)
    # Ohne Pfadmuster hat die zentrale Rechteprüfung die Anfrage schon abgelehnt (gleiche Berechnung)
    route_key = platform_authz.route_key(request.method, path_format or request.url.path)
    return StepUpProof(purpose, flow_token, credential, step_up_binding(request.method, path, body), route_key=route_key, body=body)


@cache  # je Zweck dieselbe Funktion: Tests können sie über dependency_overrides ersetzen
def step_up_proof(purpose: str):
    assert purpose in PURPOSES, purpose

    async def dependency(request: Request) -> StepUpProof:
        return await _read_proof(request, purpose)

    return dependency


@cache
def require_step_up(purpose: str):
    """Dependency: Admin mit frischer, an diese Anfrage gebundener Passkey-Bestätigung. Die Rolle
    (Owner, ausser bei der eigenen Passkey-Verwaltung) wird vor dem Verbrauch geprüft. Ein ungültiger
    Body fällt erst danach auf (FastAPI löst Dependencies vor der Body-Validierung auf) - dann muss
    nur neu bestätigt werden, es geschieht nichts."""
    assert purpose in PURPOSES, purpose

    role_dependency = get_current_admin if purpose in SELF_SERVICE_PURPOSES else require_admin_write

    async def dependency(
        request: Request,
        admin: CurrentAdmin = Depends(role_dependency),
        db: Session = Depends(get_db),
    ) -> CurrentAdmin:
        proof = await _read_proof(request, purpose)
        await run_in_threadpool(proof.verify, db, admin.admin_id)
        return admin

    return dependency
