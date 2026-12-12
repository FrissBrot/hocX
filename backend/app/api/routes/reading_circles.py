"""Kreise / Lesekreise (hocX 1.15, Paket K2).

- Kreise verwalten (anlegen, Mitglieder, archivieren, löschen): ``reading_circles.manage``
  (MFA-pflichtig wie die übrigen Verwaltungsrechte).
- Kreise auflisten (zur Auswahl in Vorlage und Protokoll): zusätzlich mit ``templates.manage``
  oder ``meetings.edit``.
- Standard-Lesekreis einer Sitzungsvorlage: ``templates.manage``.
- Lesekreis eines Protokolls übernehmen/ändern: ``meetings.edit`` und das Protokoll lesbar; den Kreis
  eines abgeschlossenen Protokolls entfernen oder tauschen zusätzlich ``reading_circles.manage``.

Wirkung auf das Lesen: ``services/protocol_read_scope.py``; Daten und Regeln:
``services/reading_circle_service.py``.

Kreise aus Listen (1.16, Paket L1, ``services/circle_source_service.py``): Binden, Lösen, Kreis-Sätze
aus Gruppenlisten, Vorschau, Abgleich und Verlauf nur mit ``reading_circles.manage`` (MFA-pflichtig).
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_permission
from app.models import Circle, Protocol, Template
from app.schemas.circle_source import (
    CircleHistoryEntry,
    CircleSetCreate,
    CircleSourceBind,
    CircleSourcePreview,
    CircleSourcePreviewRequest,
    CircleSourceRead,
    CircleSourceSyncResult,
)
from app.schemas.protocol import ProtocolRead
from app.schemas.reading_circle import (
    CircleCreate,
    CircleMemberOptions,
    CircleMembersUpdate,
    CircleRead,
    CircleUpdate,
    ReadingCircleAssignment,
)
from app.schemas.template import TemplateRead
from app.services import circle_source_service, public_id_service, reading_circle_service
from app.services.access_service import FINAL_PROTOCOL_STATUS, AccessService

router = APIRouter()
access_service = AccessService()


@router.get("/reading-circles", response_model=list[CircleRead])
def list_reading_circles(
    include_archived: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_any_permission(user, P.READING_CIRCLES_MANAGE, P.TEMPLATES_MANAGE, P.MEETINGS_EDIT)
    circles = reading_circle_service.list_circles(db, user.current_tenant_id, include_archived=include_archived)
    if not user.can(P.READING_CIRCLES_MANAGE):
        # Zur Auswahl in Vorlage/Protokoll genügen Name und Status - Mitglieder und deren Rechte
        # sieht nur, wer Kreise verwaltet; von der Quelle nur «aus Liste» und der Listenname
        circles = [
            circle.model_copy(update={
                "members": [],
                "source": circle.source.model_copy(update={"circles": [], "person_column": None, "label_column": None,
                                                           "filter_column": None, "filter_value": None}) if circle.source else None,
            })
            for circle in circles
        ]
    return circles


@router.get("/reading-circles/member-options", response_model=CircleMemberOptions)
def list_reading_circle_member_options(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.READING_CIRCLES_MANAGE)
    return reading_circle_service.member_options(db, user.current_tenant_id)


@router.post("/reading-circles", response_model=CircleRead, status_code=status.HTTP_201_CREATED)
def create_reading_circle(payload: CircleCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.create_circle(db, user, name=payload.name, description=payload.description, members=payload.members)
    return reading_circle_service.read_circle(db, circle)


@router.patch("/reading-circles/{circle_id}", response_model=CircleRead)
def update_reading_circle(circle_id: uuid.UUID, payload: CircleUpdate, db: Session = Depends(get_db),
                          user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, circle_id)
    circle = reading_circle_service.update_circle(
        db, user, circle, fields=set(payload.model_fields_set), name=payload.name, description=payload.description, archived=payload.archived,
    )
    return reading_circle_service.read_circle(db, circle)


@router.put("/reading-circles/{circle_id}/members", response_model=CircleRead)
def replace_reading_circle_members(circle_id: uuid.UUID, payload: CircleMembersUpdate, db: Session = Depends(get_db),
                                   user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, circle_id)
    circle = reading_circle_service.replace_members(db, user, circle, payload.members)
    return reading_circle_service.read_circle(db, circle)


@router.delete("/reading-circles/{circle_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_reading_circle(circle_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, circle_id)
    reading_circle_service.delete_circle(db, user, circle)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/protocols/{protocol_id}/reading-circle", response_model=ProtocolRead)
def set_protocol_reading_circle(protocol_id: uuid.UUID, payload: ReadingCircleAssignment, db: Session = Depends(get_db),
                                user: CurrentUser = Depends(get_current_user)):
    """Lesekreis eines Protokolls (auch abgeschlossener: der Kreis ist Zugriff, kein Inhalt).
    Schreiben ist strenger als Lesen: «Sitzungen bearbeiten» und das Protokoll lesbar."""
    require_permission(user, P.MEETINGS_EDIT)
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Protocol not found")
    access_service.ensure_can_read_protocol(db, user, protocol.id)
    if protocol.status == FINAL_PROTOCOL_STATUS and protocol.reading_circle_id is not None:
        current = db.scalar(select(Circle.public_id).where(Circle.id == protocol.reading_circle_id, Circle.tenant_id == protocol.tenant_id))
        if payload.circle_id != current:
            # Den Kreis eines abgeschlossenen Protokolls entfernen oder tauschen kann den Leserkreis
            # erweitern: nur wer Kreise verwaltet (MFA), nicht jede Protokollführung
            require_permission(user, P.READING_CIRCLES_MANAGE)
    protocol = reading_circle_service.set_protocol_circle(db, user, protocol, payload.circle_id)
    return ProtocolRead.model_validate(protocol)


@router.put("/templates/{template_id}/reading-circle", response_model=TemplateRead)
def set_template_reading_circle(template_id: uuid.UUID, payload: ReadingCircleAssignment, db: Session = Depends(get_db),
                                user: CurrentUser = Depends(get_current_user)):
    """Standard-Lesekreis einer Sitzungsvorlage - gilt für neu angelegte Protokolle."""
    require_permission(user, P.TEMPLATES_MANAGE)
    template = public_id_service.get_by_public_id(db, Template, template_id, tenant_id=user.current_tenant_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    template = reading_circle_service.set_template_circle(db, user, template, payload.circle_id)
    return TemplateRead.model_validate(template)


# ── Kreise aus Listen (1.16, Paket L1) ────────────────────────────────────────────────────────


@router.get("/reading-circle-sources", response_model=list[CircleSourceRead])
def list_circle_sources(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Alle Quellen (Personenspalten und Kreis-Sätze aus Gruppenlisten) mit ihren Kreisen."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    return circle_source_service.read_sources(db, user.current_tenant_id)


@router.post("/reading-circle-sources/preview", response_model=CircleSourcePreview)
def preview_circle_source(payload: CircleSourcePreviewRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Was eine Bindung heute ergäbe (Personen, ohne Leserecht, ohne Login, Listen-Bearbeitende).
    POST, weil die Auswahl im Body steht; schreibt nichts."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, payload.circle_id) if payload.circle_id else None
    return circle_source_service.preview(
        db, user.current_tenant_id, kind=payload.kind, list_id=payload.list_id, person_column=payload.person_column,
        label_column=payload.label_column, filter_column=payload.filter_column, filter_value=payload.filter_value, circle=circle,
    )


@router.post("/reading-circle-sources", response_model=CircleSourceRead, status_code=status.HTTP_201_CREATED)
def create_circle_set(payload: CircleSetCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Kreise aus Gruppenliste»: je Eintrag ein Kreis."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    source = circle_source_service.create_set(
        db, user, list_id=payload.list_id, label_column=payload.label_column, person_column=payload.person_column,
    )
    return circle_source_service.read_sources(db, user.current_tenant_id, [source])[0]


@router.post("/reading-circle-sources/{source_id}/sync", response_model=CircleSourceSyncResult)
def sync_circle_source(source_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.READING_CIRCLES_MANAGE)
    source = circle_source_service.get_source(db, user.current_tenant_id, source_id)
    return circle_source_service.resync(db, user, source)


@router.delete("/reading-circle-sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_circle_source(
    source_id: uuid.UUID, keep_members: bool = Query(default=False), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Quelle lösen (Kreis-Satz oder Personenspalte): die Kreise bleiben; ``keep_members`` behält die
    Personen als von Hand gesetzte Mitglieder, sonst fallen sie weg."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    source = circle_source_service.get_source(db, user.current_tenant_id, source_id)
    circle_source_service.delete_set(db, user, source, keep_members=keep_members)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/reading-circles/{circle_id}/source", response_model=CircleRead)
def bind_reading_circle_source(circle_id: uuid.UUID, payload: CircleSourceBind, db: Session = Depends(get_db),
                               user: CurrentUser = Depends(get_current_user)):
    """Ein Kreis ← Personenspalte einer Liste (optional gefiltert); ersetzt eine bestehende Bindung."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, circle_id)
    circle = circle_source_service.bind_column(
        db, user, circle, list_id=payload.list_id, person_column=payload.person_column,
        filter_column=payload.filter_column, filter_value=payload.filter_value,
    )
    return reading_circle_service.read_circle(db, circle)


@router.delete("/reading-circles/{circle_id}/source", response_model=CircleRead)
def unbind_reading_circle_source(
    circle_id: uuid.UUID, keep_members: bool = Query(default=False), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, circle_id)
    circle = circle_source_service.unbind(db, user, circle, keep_members=keep_members)
    return reading_circle_service.read_circle(db, circle)


@router.get("/reading-circles/{circle_id}/history", response_model=list[CircleHistoryEntry])
def reading_circle_history(circle_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Reiter «Verlauf»: Bindungen, Abgleiche (wer, + / −, Anlass), Archivieren - aus dem Audit-Log."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, circle_id)
    return circle_source_service.history(db, circle)
