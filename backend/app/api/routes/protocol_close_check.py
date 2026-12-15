"""Abschluss-Check eines Protokolls (hocX 1.18, D1/D2; ``app/services/close_check``).

- ``POST /protocols/{id}/close-check``: Prüfung starten; Hinweise im festen Format (Datenprüfungen
  und Textregeln Stufe 1), dazu die schon entschiedenen (eingeklappte Zeile «n ignoriert») und
  ``ignored_count``. POST, weil jede Prüfung Zähler ohne Inhalt schreibt (SECURITY-RULES 3.1).
- ``POST /protocols/{id}/close-check/decisions``: einen aktuellen Hinweis ignorieren bzw. als
  übernommen vermerken (nach dem Übernehmen über den vorhandenen Weg).
- ``DELETE /protocols/{id}/close-check/decisions/{key}``: Entscheid rückgängig machen.

Recht (Entscheid Auftrag 1.18): prüfen darf, wer das Protokoll bearbeiten darf - ``meetings.edit``
und Leserecht am Protokoll (sonst 404 wie unbekannt, kein Existenz-Orakel). Nur offene Protokolle
(abgeschlossen: 409). Zustandsänderungen nur per POST/DELETE. Der Check blockiert nie das Abschliessen;
er ist auch im Editor jederzeit aufrufbar (Menüpunkt «Protokoll prüfen», Entscheid 15).
"""
from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models.entities import Protocol
from app.services import public_id_service
from app.services.access_service import AccessService
from app.services.close_check import service, store

router = APIRouter()
access_service = AccessService()

CHECK_LIMIT_PER_MINUTE = 30
DECISION_LIMIT_PER_MINUTE = 30
KEY_PATTERN = r"^[a-z_]{1,48}:[0-9a-z:-]{1,160}$"


class CloseCheckRead(BaseModel):
    protocol_id: str
    checked_at: str
    findings: list[dict[str, Any]]
    decided: list[dict[str, Any]]
    ignored_count: int
    counts: dict[str, int]


class DecisionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=KEY_PATTERN, max_length=210)
    content_hash: str = Field(pattern=r"^[0-9a-f]{32}$")
    decision: Literal["ignored", "accepted"]


class DecisionRead(BaseModel):
    key: str
    decision: str


def _open_protocol(db: Session, user: CurrentUser, protocol_id: uuid.UUID, *, lock: bool = False) -> Protocol:
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None or not access_service.can_read_protocol(db, user, protocol.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Protocol not found")
    if lock:
        protocol = db.scalar(select(Protocol).where(Protocol.id == protocol.id).with_for_update().execution_options(populate_existing=True))
    if protocol.status == "abgeschlossen":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "protocol_closed", "message": "Protocol is already closed"})
    return protocol


@router.post("/protocols/{protocol_id}/close-check", response_model=CloseCheckRead)
def run_close_check(protocol_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    enforce_rate_limit(f"close-check:{user.user_id}", limit=CHECK_LIMIT_PER_MINUTE, period_seconds=60)
    protocol = _open_protocol(db, user, protocol_id)
    result = service.run(db, user, protocol)
    # Nur Zähler (Regel, Ergebnis), nie Inhalt
    db.commit()
    return result


@router.post("/protocols/{protocol_id}/close-check/decisions", response_model=DecisionRead, status_code=status.HTTP_201_CREATED)
def post_close_check_decision(
    protocol_id: uuid.UUID, payload: DecisionWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    enforce_rate_limit(f"close-check-decision:{user.user_id}", limit=DECISION_LIMIT_PER_MINUTE, period_seconds=60)
    protocol = _open_protocol(db, user, protocol_id)
    # Nur ein Hinweis, den die Prüfung gerade liefert, mit genau diesem Inhalt (kein Speichern beliebiger
    # Schlüssel). Gerechnet wird ohne Sperre; gesperrt wird nur für das Speichern (kurz).
    finding = service.find(db, user, protocol, payload.key)
    if finding is None or finding.content_hash != payload.content_hash:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "finding_changed", "message": "Finding no longer current"})
    protocol = _open_protocol(db, user, protocol_id, lock=True)
    try:
        changed = store.save_decision(
            db, protocol_id=protocol.id, key=payload.key, content_hash=payload.content_hash, decision=payload.decision, user_id=user.user_id,
        )
    except store.TooManyDecisions as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "too_many_decisions", "message": "Too many decisions"}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Decision could not be saved") from exc
    if changed:
        store.count(db, [finding.rule], payload.decision)
    db.commit()
    return DecisionRead(key=payload.key, decision=payload.decision)


@router.delete("/protocols/{protocol_id}/close-check/decisions/{key}", status_code=status.HTTP_204_NO_CONTENT)
def delete_close_check_decision(
    protocol_id: uuid.UUID,
    key: str = Path(pattern=KEY_PATTERN, max_length=210),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    enforce_rate_limit(f"close-check-decision:{user.user_id}", limit=DECISION_LIMIT_PER_MINUTE, period_seconds=60)
    protocol = _open_protocol(db, user, protocol_id, lock=True)
    if store.delete_decision(db, protocol_id=protocol.id, key=key) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Decision not found")
    db.commit()
