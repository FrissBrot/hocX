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

Kreise aus Matrizen (1.17, Paket L4, ``services/circle_source_matrix.py``): Auswahl, Vorschau, Binden,
Kreis-Sätze je Spalte und Übernehmen eines zurückgehaltenen Abgleichs nur mit ``reading_circles.manage``;
Kennzeichen (nur Kreisnamen) an gebundenen Zeilen für Protokoll-Bearbeitende bzw. Vorlagen-Bearbeitende.

Eingefrorene Stände (1.16, Paket L2, ``services/circle_freeze.py``): Stände eines Kreises ansehen und
Personen nachträglich zulassen/entfernen nur mit ``reading_circles.manage``; den Lesekreis eines
Protokolls samt «Stand vom» sieht, wer Kreise zur Auswahl sieht und das Protokoll lesen darf.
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
    CircleSourceCircleRef,
    CircleHistoryEntry,
    CircleMatrixPreviewRequest,
    CircleMatrixSetCreate,
    MatrixAnchor,
    MatrixCircleBinding,
    MatrixOptions,
    MatrixPreview,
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
    FrozenMemberAdmit,
    FrozenStateProtocol,
    FrozenStateRead,
    ProtocolReadingCircleRead,
    ReadingCircleAssignment,
)
from app.schemas.template import TemplateRead
from app.services import circle_freeze, circle_source_matrix, circle_source_service, public_id_service, reading_circle_service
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
                                                           "filter_column": None, "filter_value": None,
                                                           "filter_option_id": None, "filter_bool": None}) if circle.source else None,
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
        if payload.circle_id != current and not circle_freeze.is_origin_of(db, protocol.tenant_id, protocol.reading_circle_id, payload.circle_id):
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
    return circle_source_service.read_sources(db, user.current_tenant_id, viewer=user)


@router.post("/reading-circle-sources/preview", response_model=CircleSourcePreview)
def preview_circle_source(payload: CircleSourcePreviewRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Was eine Bindung heute ergäbe (Personen, ohne Leserecht, ohne Login, Listen-Bearbeitende).
    POST, weil die Auswahl im Body steht; schreibt nichts."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, payload.circle_id) if payload.circle_id else None
    return circle_source_service.preview(
        db, user.current_tenant_id, kind=payload.kind, list_id=payload.list_id, person_column=payload.person_column,
        label_column=payload.label_column, filter_column=payload.filter_column, filter_value=payload.filter_value, circle=circle,
        filter_option_id=payload.filter_option_id, filter_bool=payload.filter_bool, actor=user,
    )


@router.post("/reading-circle-sources", response_model=CircleSourceRead, status_code=status.HTTP_201_CREATED)
def create_circle_set(payload: CircleSetCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Kreise aus Gruppenliste»: je Eintrag ein Kreis."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    source = circle_source_service.create_set(
        db, user, list_id=payload.list_id, label_column=payload.label_column, person_column=payload.person_column,
    )
    return circle_source_service.read_sources(db, user.current_tenant_id, [source], viewer=user)[0]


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
        filter_column=payload.filter_column, filter_value=payload.filter_value, filter_option_id=payload.filter_option_id,
        filter_bool=payload.filter_bool,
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


# ── Kreise aus Matrizen (1.17, Paket L4) ──────────────────────────────────────────────────────


@router.get("/reading-circle-sources/matrix-options", response_model=MatrixOptions)
def list_matrix_options(template_id: uuid.UUID = Query(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Matrix-Blöcke einer Sitzungsvorlage mit Personen-Zeilen und Spalten (nur lesen)."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    return MatrixOptions(**circle_source_matrix.options(db, user.current_tenant_id, template_id))


@router.post("/reading-circle-sources/matrix-preview", response_model=MatrixPreview)
def preview_matrix_source(payload: CircleMatrixPreviewRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Was eine Matrix-Bindung heute ergäbe (Stand des jüngsten abgeschlossenen Protokolls). Schreibt nichts."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, payload.circle_id) if payload.circle_id else None
    return MatrixPreview(**circle_source_matrix.preview(
        db, user.current_tenant_id, kind=payload.kind, template_element_id=payload.template_element_id, block_key=payload.block_key,
        row_id=payload.row_id, column_id=payload.column_id if payload.kind == circle_source_matrix.KIND_ROW else None, circle=circle,
    ))


@router.post("/reading-circle-sources/matrix", response_model=CircleSourceRead, status_code=status.HTTP_201_CREATED)
def create_matrix_set(payload: CircleMatrixSetCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Kreise aus Matrix»: je Spalte ein Kreis."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    source = circle_source_matrix.create_column_set(
        db, user, template_element_id=payload.template_element_id, block_key=payload.block_key, row_id=payload.row_id,
        column_ids=payload.column_ids,
    )
    read = circle_source_service.read_sources(db, user.current_tenant_id, [source], viewer=user)[0]
    chosen = getattr(source, "_chosen_circles", None)
    if chosen:
        # Auswahl je Spalte: jeder Kreis hat eine eigene Quelle; die Antwort nennt alle angelegten Kreise
        read.circles = [CircleSourceCircleRef(id=circle.public_id, name=circle.name, column_id=circle.source_key) for circle in chosen]
    return read


@router.put("/reading-circles/{circle_id}/matrix-source", response_model=CircleRead)
def bind_reading_circle_matrix(circle_id: uuid.UUID, payload: MatrixAnchor, db: Session = Depends(get_db),
                               user: CurrentUser = Depends(get_current_user)):
    """Ein Kreis ← Personen-Zeile einer Matrix (alle Spalten oder eine); ersetzt eine bestehende Bindung."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, circle_id)
    circle = circle_source_matrix.bind_row(
        db, user, circle, template_element_id=payload.template_element_id, block_key=payload.block_key, row_id=payload.row_id,
        column_id=payload.column_id,
    )
    return reading_circle_service.read_circle(db, circle)


@router.post("/reading-circle-sources/{source_id}/apply-pending", response_model=CircleSourceSyncResult)
def apply_pending_matrix_sync(source_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Zurückgehaltenen Abgleich (über 10 Neue oder Selbsteintrag beim Abschluss) übernehmen."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    source = circle_source_service.get_source(db, user.current_tenant_id, source_id)
    return circle_source_matrix.apply_pending(db, user, source)


@router.get("/protocols/{protocol_id}/matrix-circle-bindings", response_model=list[MatrixCircleBinding])
def protocol_matrix_bindings(protocol_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Kennzeichen im Editor: welche Matrix-Zeile welche Lesekreise steuert (nur Namen). Nur lesend."""
    require_permission(user, P.MEETINGS_EDIT)
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Protocol not found")
    access_service.ensure_can_read_protocol(db, user, protocol.id)
    return [MatrixCircleBinding(**item) for item in circle_source_matrix.bindings_for_protocol(db, protocol)]


@router.get("/templates/{template_id}/matrix-circle-bindings", response_model=list[MatrixCircleBinding])
def template_matrix_bindings(template_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Kennzeichen in der Vorlage: gebundene Matrix-Zeilen (nur Kreisnamen). Nur lesend."""
    require_any_permission(user, P.TEMPLATES_EDIT, P.TEMPLATES_MANAGE, P.READING_CIRCLES_MANAGE)
    template = public_id_service.get_by_public_id(db, Template, template_id, tenant_id=user.current_tenant_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    return [MatrixCircleBinding(**item) for item in circle_source_matrix.bindings_for_template(db, user.current_tenant_id, template)]


@router.get("/reading-circles/{circle_id}/history", response_model=list[CircleHistoryEntry])
def reading_circle_history(circle_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Reiter «Verlauf»: Bindungen, Abgleiche (wer, + / −, Anlass), Archivieren - aus dem Audit-Log."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, circle_id)
    return circle_source_service.history(db, circle)


# ── Eingefrorene Stände (1.16, Paket L2) ──────────────────────────────────────────────────────


def _without_members(circle: CircleRead) -> CircleRead:
    return circle.model_copy(update={
        "members": [],
        "source": circle.source.model_copy(update={"circles": [], "person_column": None, "label_column": None,
                                                   "filter_column": None, "filter_value": None,
                                                   "filter_option_id": None, "filter_bool": None}) if circle.source else None,
    })


@router.get("/protocols/{protocol_id}/reading-circle", response_model=ProtocolReadingCircleRead)
def get_protocol_reading_circle(protocol_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Lesekreis eines Protokolls für den Protokoll-Kopf: bei einem abgeschlossenen Protokoll mit
    Liste der eingefrorene Stand («Stand vom …») und sein Ursprungskreis. Nur lesend; Mitglieder
    nur für Kreis-Verwaltende (wie die Kreisliste)."""
    require_any_permission(user, P.READING_CIRCLES_MANAGE, P.TEMPLATES_MANAGE, P.MEETINGS_EDIT)
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Protocol not found")
    access_service.ensure_can_read_protocol(db, user, protocol.id)
    circle = db.scalar(select(Circle).where(Circle.id == protocol.reading_circle_id, Circle.tenant_id == protocol.tenant_id)) \
        if protocol.reading_circle_id is not None else None
    if circle is None:
        return ProtocolReadingCircleRead()
    read = reading_circle_service.read_circle(db, circle)
    if not user.can(P.READING_CIRCLES_MANAGE):
        read = _without_members(read)
    origin = circle_freeze.origin_of(db, circle) or circle
    return ProtocolReadingCircleRead(
        circle=read, frozen=circle.frozen_from_id is not None, frozen_at=circle.frozen_at,
        origin_id=origin.public_id, origin_name=origin.name, origin_archived=origin.archived_at is not None,
    )


@router.get("/reading-circles/{circle_id}/frozen-states", response_model=list[FrozenStateRead])
def list_frozen_states(circle_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eingefrorene Stände eines Kreises (neueste zuerst) mit ihren Protokollen."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, circle_id)
    return [_state(db, state) for state in circle_freeze.frozen_states(db, circle)]


def _state(db: Session, state: Circle) -> FrozenStateRead:
    return FrozenStateRead(
        circle=reading_circle_service.read_circle(db, state),
        protocols=[FrozenStateProtocol(id=pid, protocol_number=number) for pid, number in circle_freeze.protocol_numbers(db, state)],
    )


@router.post("/reading-circles/{circle_id}/frozen-members", response_model=FrozenStateRead)
def admit_frozen_member(circle_id: uuid.UUID, payload: FrozenMemberAdmit, db: Session = Depends(get_db),
                        user: CurrentUser = Depends(get_current_user)):
    """Person nachträglich zu einem eingefrorenen Stand zulassen - gilt für alle Protokolle mit
    diesem Stand (die Antwort nennt sie); auditiert."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, circle_id)
    circle = circle_freeze.admit_member(db, user, circle, payload.person_id)
    return _state(db, circle)


@router.delete("/reading-circles/{circle_id}/frozen-members/{person_id}", response_model=FrozenStateRead)
def remove_frozen_member(circle_id: uuid.UUID, person_id: uuid.UUID, db: Session = Depends(get_db),
                         user: CurrentUser = Depends(get_current_user)):
    """Feste Person aus einem eingefrorenen Stand entfernen (auditiert). Von Hand im Ursprung
    eingetragene Personen: 409 ``circle_member_live`` (dort entfernen)."""
    require_permission(user, P.READING_CIRCLES_MANAGE)
    circle = reading_circle_service.get_circle(db, user.current_tenant_id, circle_id)
    circle = circle_freeze.remove_member(db, user, circle, person_id)
    return _state(db, circle)
