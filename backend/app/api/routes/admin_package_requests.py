"""Plattform-Konsole › Organisationen › Paket-Anfragen (hocX 1.17, KI-Assistent B2).

Anfragen der Organisationen nach Assistent- oder Speicherpaketen. Lesen dürfen alle Admins
(``support`` nur lesend), Buchen und Ablehnen nur ``owner`` (``require_admin_write``). Gebucht wird
über denselben Weg wie die Zuweisung in der Konsole (Paket mit Menge); die Organisation bekommt
eine Mitteilung in der App. Rechnung stellt der Betreiber wie bisher.
"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_write
from app.core.db import get_db
from app.services import admin_overview_service, package_request_service as pkg_requests

router = APIRouter(dependencies=[Depends(get_current_admin)])

_MESSAGES = {
    "request_not_open": "Die Anfrage ist nicht mehr offen.",
    "package_unknown": "Das Paket gibt es nicht mehr.",
}


def _error(exc: pkg_requests.RequestError) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": exc.code, "message": _MESSAGES.get(exc.code, exc.code), "params": {}})


@router.get("/package-requests")
def list_package_requests(status: Literal["open", "booked", "rejected", "withdrawn"] | None = Query(default=None),
                          db: Session = Depends(get_db), admin: CurrentAdmin = Depends(get_current_admin)):
    return {"items": pkg_requests.admin_list(db, status=status), "open": pkg_requests.open_count(db)}


def _decide(action: str, public_id: uuid.UUID, db: Session, admin: CurrentAdmin) -> dict:
    try:
        if action == "book":
            pkg_requests.book(db, public_id, admin_id=admin.admin_id, actor_email=admin.email)
        else:
            pkg_requests.reject(db, public_id, admin_id=admin.admin_id, actor_email=admin.email)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Nicht gefunden.", "params": {}}) from exc
    except pkg_requests.RequestError as exc:
        raise _error(exc) from exc
    db.commit()
    admin_overview_service.invalidate_nav_counts()
    return {"items": pkg_requests.admin_list(db), "open": pkg_requests.open_count(db)}


@router.post("/package-requests/{request_id}/book")
def book_package_request(request_id: uuid.UUID, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    return _decide("book", request_id, db, admin)


@router.post("/package-requests/{request_id}/reject")
def reject_package_request(request_id: uuid.UUID, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    return _decide("reject", request_id, db, admin)
