import uuid
from datetime import date, datetime

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pydantic import BaseModel, Field
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status

from app.schemas.base import MAX_QUERY_OFFSET
from app.auth_security.action_confirm import ActionConfirmation, action_confirmation
from app.auth_security.step_up import ADMIN, require_recent_auth
from app.core.csv_limits import CsvTooManyRows
from app.core.db import get_db
from app.core.rate_limit import enforce_rate_limit
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_permission
from sqlalchemy import func, or_, select

from app.models.entities import AccountToken, FineTariffGroup, Participant, PlatformNotificationSettings, Protocol, Template
from app.models import AuthEvent
from app.notifications import account as account_links
from app.schemas.participant import (
    ParticipantInviteRead,
    ParticipantNameRead,
    ParticipantBulkDelete,
    ParticipantBulkInvite,
    ParticipantBulkResult,
    ParticipantBulkRoles,
    ParticipantBulkSkipped,
    ParticipantOverviewRead,
    ParticipantCreate,
    ParticipantImportPreview,
    ParticipantImportResult,
    ParticipantRead,
    ParticipantTemplateAssignmentUpdate,
    TemplateParticipantAssignment,
    TemplateParticipantAssignmentRead,
    ParticipantUpdate,
    TemplateParticipantAssignmentUpdate,
)
from app.services import public_id_service, role_service, tabular_import, user_limit_service
from app.services.tabular_import import MAX_TABULAR_IMPORT_BYTES, TabularImportError
from app.services.participant_service import ParticipantService
from app.services.setup import service as setup_service
from app.services.access_service import AccessService
from app.services.audit_service import AuditService
from app.services.template_service import TemplateService
from app.services.user_service import UserService, login_email_changes
from app.schemas.user import UserUpdate
from app.schemas.template import TemplateRead
from app.schemas.data_export import ProtectedExportRequest
from app.schemas.participant import ParticipantUpdatePreview, ParticipantUpdateResult
from app.schemas.participant_table import ParticipantExportRequest, ParticipantTableRead, TableColumnInfo, TableFilterSpec
from app.services.data_export import personal as personal_data
from app.services import participant_table_service, participant_export_service, participant_update_import
from app.core.offload import run_coroutine_in_thread

router = APIRouter()
participant_service = ParticipantService()
template_service = TemplateService()
access_service = AccessService()
audit = AuditService()


def _ensure_can_manage_login(db: Session, user: CurrentUser, participant: Participant) -> None:
    """Konten mit Login (E-Mail, Aktiv, Löschen) nur verwalten, wenn deren Berechtigungen eine
    Teilmenge der eigenen sind - wie über /users (RBAC-Schutzregel 1, keine Konto-Übernahme
    bzw. Entfernung Höherberechtigter über die Teilnehmer-Routen)."""
    if participant.id != user.user_id:
        role_service.ensure_can_manage_account(db, user, participant.id)


# Stabiler Code, damit das Frontend die Meldung übersetzt (security.apiErrors.own_account_delete)
_OWN_ACCOUNT_DELETE = {"code": "own_account_delete", "message": "Das eigene Konto kann nicht gelöscht werden."}

def _get_participant_or_404(db: Session, participant_id: uuid.UUID, user: CurrentUser) -> Participant:
    participant = public_id_service.get_by_public_id(db, Participant, participant_id, tenant_id=user.current_tenant_id)
    if participant is None:
        raise HTTPException(status_code=404, detail="Participant not found")
    return participant

# Participant CSV imports are small by nature (one row per person); there was no limit at all here before this fix - an arbitrarily large "CSV" body
# was read fully into memory (audit finding, 2026-08-25).
MAX_PARTICIPANT_CSV_BYTES = MAX_TABULAR_IMPORT_BYTES  # 5 MB (CSV und XLSX)


def _normalized_template_participant_assignments(
    db: Session, payload: TemplateParticipantAssignmentUpdate, *, tenant_id: int
) -> list[tuple[int, bool]]:
    raw_assignments = payload.participants or [
        TemplateParticipantAssignment(participant_id=participant_id)
        for participant_id in payload.participant_ids
    ]
    participant_public_ids = [assignment.participant_id for assignment in raw_assignments]
    id_map = public_id_service.resolve_internal_ids(db, Participant, participant_public_ids, tenant_id=tenant_id)
    assignments_by_participant_id: dict[int, bool] = {}
    for assignment in raw_assignments:
        internal_id = id_map.get(assignment.participant_id)
        if internal_id is None:
            raise HTTPException(status_code=400, detail="One or more participants do not belong to the current tenant")
        assignments_by_participant_id[internal_id] = bool(assignment.exclude_from_attendance)
    return sorted(assignments_by_participant_id.items())


def _pending_invite_user_ids(db: Session, tenant_id: int, user_ids: list[int]) -> set[int]:
    if not user_ids:
        return set()
    return set(db.scalars(
        select(AccountToken.user_id).where(
            AccountToken.tenant_id == tenant_id, AccountToken.purpose.in_(account_links.WITHOUT_LOGIN), AccountToken.user_id.in_(user_ids),
            AccountToken.used_at.is_(None), AccountToken.revoked_at.is_(None),
            or_(AccountToken.expires_at.is_(None), AccountToken.expires_at > func.now()),
        )
    ))


def _last_logins(db: Session, user: CurrentUser, user_ids: list[int]) -> dict[int, datetime]:
    """Letzte erfolgreiche Anmeldung je Konto aus dem Anmeldeprotokoll (wie im Plattform-Admin), nur
    Ereignisse des eigenen Mandanten (idx_auth_event_user_ts)."""
    if not user_ids:
        return {}
    return {
        actor_id: ts
        for actor_id, ts in db.execute(
            select(AuthEvent.actor_user_id, func.max(AuthEvent.ts))
            .where(
                AuthEvent.tenant_id == user.current_tenant_id,
                AuthEvent.event_type == "login.success",
                AuthEvent.actor_user_id.in_(user_ids),
            )
            .group_by(AuthEvent.actor_user_id)
        )
        if actor_id is not None and ts is not None
    }


def _overview_reads(db: Session, user: CurrentUser, participants: list[Participant], *, with_last_login: bool = False,
                    with_ownership_contact: bool = False) -> list[ParticipantOverviewRead]:
    """Mitgliederliste/Personenseite: Login-Status, Rollen und - nur mit finances.read - Tarif; die letzte
    Anmeldung (access.manage) nur auf Verlangen (Personenseite), nicht in der Liste (Abfragebudget)."""
    ids = [participant.id for participant in participants]
    # assignments_by_user statt roles_by_user: trägt das Ablaufdatum der Zuweisung mit (1.18, Paket 7).
    assignments = role_service.assignments_by_user(db, ids)
    invited = _pending_invite_user_ids(db, user.current_tenant_id, ids)
    pending_emails = account_links.pending_email_changes(db, ids) if user.can(P.ACCESS_MANAGE) or user.can(P.PARTICIPANTS_MANAGE) else {}
    tariffs: dict[int, uuid.UUID] = {}
    # Bussen-Tarif der Person nur mit wirksamen Bussen (core/fines_switch.py)
    if user.can(P.FINANCES_READ) and user.has_feature(F.FINES, write=False):
        tariffs = dict(db.execute(
            select(FineTariffGroup.id, FineTariffGroup.public_id).where(FineTariffGroup.tenant_id == user.current_tenant_id)
        ).all())
    last_logins = _last_logins(db, user, ids) if with_last_login and user.can(P.ACCESS_MANAGE) else {}
    ParticipantOverviewRead.prime_public_ids(db, participants)
    # Plan «Berechtigungen», Phase 3: Personen ansehen ohne Kontaktdaten (participants.read);
    # E-Mail nur mit participants.contacts, Login/Rollen nur für Verwaltende.
    show_contacts = user.can(P.PARTICIPANTS_CONTACTS)
    show_access = user.can(P.PARTICIPANTS_MANAGE) or user.can(P.ACCESS_MANAGE)
    from app.services.connections.hitobito import ownership
    from app.services.connections.hitobito.people import sources_for_people

    external = sources_for_people(db, user.current_tenant_id, ids)
    managed = ownership.managed_for(db, user.current_tenant_id, ids)
    # P6: die eingeschalteten Kontaktfelder der führenden Verbindung (Kennzeichnung der Kontaktkarte)
    # nur auf der Personenseite (``with_ownership_contact``); die Liste zeigt keine Kontaktkarte und
    # bleibt so im Abfragebudget. Wiederverwendung von ``managed`` (keine zweite Abfrage).
    contact_managed = ownership.managed_contact_fields_for(db, user.current_tenant_id, managed) if with_ownership_contact else {}
    result = []
    for participant in participants:
        read = ParticipantOverviewRead.model_validate(participant)
        if not show_contacts:
            read.email = None
        if show_access:
            # Ausgetretene können sich nie anmelden (Participant.has_left), auch mit login_enabled:
            # kein «Aktiv»-Badge (F-240 Rest, R-5). Wird der Austritt entfernt, gilt der Login wieder.
            if participant.login_enabled and not participant.has_left:
                read.login_status = "active"
            else:
                read.login_status = "invited" if participant.id in invited and not participant.has_left else "none"
            read.roles = [role_service.role_ref(role, exp) for role, exp in assignments.get(participant.id, [])]
            read.last_login_at = last_logins.get(participant.id)
            pending = pending_emails.get(participant.id)
            if pending is not None and show_contacts and pending.tenant_id == user.current_tenant_id:
                read.pending_email = pending.new_email
                read.pending_email_expires_at = pending.expires_at
        else:
            # Ohne Verwaltungsrecht nichts über den Zugang verraten (Security-Review Phase 3)
            read.login_enabled = False
            read.notify_without_login = False
        read.tariff_id = tariffs.get(participant.fine_tariff_group_id) if participant.fine_tariff_group_id else None
        source = external.get(participant.id)
        if source is not None:
            read.external_source, read.external_source_name = source
        owner = managed.get(participant.id)
        if owner is not None:
            read.external_managed_fields = list(ownership.MANAGED_FIELDS) + contact_managed.get(participant.id, [])
            read.external_url = owner.url
            read.external_pending_email = bool(
                read.pending_email and owner.email_requested and read.pending_email.strip().lower() == owner.email_requested
            )
            # Vorschlag nur für die Verwaltung des Zugangs (wie pending_email) und nur bei Konten mit Login
            if show_access and show_contacts and participant.login_enabled:
                read.external_email_suggestion = owner.email_suggested
                read.external_email_suggestion_hidden = owner.email_suggestion_hidden
        result.append(read)
    return result


@router.get("/participants", response_model=list[ParticipantOverviewRead])
def list_participants(
    active_only: bool = Query(default=False),
    # Ausgetretene Personen (Austrittsdatum vor heute) sind überall ausgeblendet, wo jemand
    # ausgewählt wird. Nur die Mitgliederverwaltung und Seiten mit Geschichte (Protokolle,
    # Importe, Listen mit Personenspalten) fragen sie ausdrücklich mit ab.
    include_former: bool = Query(default=False),
    skip: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    # Ceiling raised from 500 to 2000 (audit finding, 2026-08-25) - the templates/{id} and
    # elements admin pages fetch the full participant list for their picker UI with a
    # hardcoded limit=500 and no truncation warning, so a tenant with more than 500
    # participants silently lost entries from those pickers with zero indication. 2000
    # covers realistic association sizes; a tenant that still exceeds it would need actual
    # pagination in those picker components, not just a higher number here.
    limit: int = Query(default=100, ge=1, le=2000),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.PARTICIPANTS_READ)
    participants = participant_service.list_participants(
        db, tenant_id=user.current_tenant_id, active_only=active_only, include_former=include_former, skip=skip, limit=limit,
    )
    return _overview_reads(db, user, list(participants))


def _parse_table_filters(raw: str) -> list[TableFilterSpec]:
    """``filters`` kommt als JSON-Array im Query-Parameter (strukturiert, nie Werte in Spaltennamen).
    Leerer oder ungültiger Aufbau = 422 (Eingabefehler); unsichtbare Spalten prüft der Service (403)."""
    if not raw.strip():
        return []
    from pydantic import TypeAdapter, ValidationError

    try:
        return TypeAdapter(list[TableFilterSpec]).validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="Invalid filters") from exc


@router.get("/participants/table", response_model=ParticipantTableRead)
def participants_table(
    at: date | None = Query(default=None),
    columns: list[str] | None = Query(default=None),
    group_by: str | None = Query(default=None),
    status_filter: str = Query(default="all", alias="status"),
    filters: str = Query(default=""),
    skip: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    limit: int = Query(default=1000, ge=1, le=2000),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Mitgliederliste, im Server zusammengestellt (P8): gewählte Spalten, Filter je Spaltentyp und
    «Gruppieren nach» einer Profil-Liste zu einem Stichtag. Spalten/Filter/Gruppen, die die Person
    nicht sehen darf, fehlen ganz; ein unzulässiger Parameter ergibt 403 ohne Inhalt."""
    require_permission(user, P.PARTICIPANTS_READ)
    query = participant_table_service.make_query(
        at, columns, _parse_table_filters(filters), group_by, status_filter, skip, limit
    )
    return participant_table_service.build_table(db, user, query)


@router.get("/participants/table/columns", response_model=list[TableColumnInfo])
def participants_table_columns(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Die Spalten, die diese Person in der Mitgliederliste wählen darf (Spaltenwahl, «Gruppieren
    nach», Export). Nur sichtbare Spalten - kein Orakel."""
    require_permission(user, P.PARTICIPANTS_READ)
    return participant_table_service.available_columns(db, user)


@router.post("/participants/export")
def export_participants(
    payload: ParticipantExportRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Mitgliederliste exportieren (P8): gewählte und sichtbare Spalten als XLSX/CSV im
    passwortgeschützten ZIP (gleicher Baustein wie die Datenauskunft, SECURITY-RULES §4.4). Recht
    ``participants.export`` (MFA + Passkey) und frische Anmeldung. Audit mit Spaltennamen und Anzahl,
    nie Werten. Unsichtbare Spalten/Filter ergeben 403 ohne Inhalt (wie die Tabelle)."""
    from fastapi import Response

    require_permission(user, P.PARTICIPANTS_EXPORT)
    require_recent_auth(user, kind=ADMIN, action="participants.export")
    enforce_rate_limit(f"participant-export:{user.user_id}", limit=30, period_seconds=3600)
    query = participant_table_service.make_query(
        payload.at, payload.columns, payload.filters, payload.group_by, payload.status, skip=0, limit=2000
    )
    try:
        blob, filename, details = participant_export_service.build_export(db, user, query, fmt=payload.format, password=payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.log(db, action="participant.exported", actor=user, entity_type="participant",
              details={"format": payload.format, **details})
    return Response(content=blob, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/participants", response_model=ParticipantRead, status_code=status.HTTP_201_CREATED)
def create_participant(
    payload: ParticipantCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.PARTICIPANTS_MANAGE)
    try:
        return participant_service.create_participant(db, payload, tenant_id=user.current_tenant_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=account_links.input_error_detail(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Participant could not be created") from exc


@router.patch("/participants/{participant_id}", response_model=ParticipantRead)
def patch_participant(
    participant_id: uuid.UUID,
    payload: ParticipantUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("tenant.security_policy")),
    email_confirmation: ActionConfirmation = Depends(action_confirmation("user.email_change")),
):
    require_permission(user, P.PARTICIPANTS_MANAGE)
    participant = _get_participant_or_404(db, participant_id, user)
    weakening = False
    if "role_ids" in payload.model_fields_set and payload.role_ids is not None:
        # Rolle mit MFA-/Passkey-Pflicht entziehen = Bestätigung im Vorgang (1.13, TM-02)
        from app.services import role_service

        requested = role_service.resolve_roles(db, user.current_tenant_id, payload.role_ids)
        weakening = role_service.removes_security_role(db, participant.id, requested)
    foreign_login_email = (
        participant.login_enabled and participant.id != user.user_id
        and login_email_changes(participant.email, payload.model_dump(include={"email"}, exclude_unset=True))
    )
    # Mitteilungen an Personen ohne Login (Entscheid E10, F-183): Mails an eine frei eingetragene
    # Adresse sind Zugangsverwaltung - einschalten und eine neue Adresse, solange sie eingeschaltet
    # sind, nur mit access.manage (wie Login und Login-Adresse). Ausschalten bzw. Adresse leeren
    # schickt weniger Mails und bleibt bei participants.manage.
    notify_change = payload.notify_without_login is True and not participant.notify_without_login
    new_email = (payload.email or "").strip() if "email" in payload.model_fields_set else ""
    notify_address_change = (
        participant.notify_without_login and not participant.login_enabled and bool(new_email)
        and login_email_changes(participant.email, {"email": new_email})
    )
    if notify_change or notify_address_change:
        require_permission(user, P.ACCESS_MANAGE)
    # Ein Austrittsdatum sperrt den Login (has_left) wie Deaktivieren - gleiche Schutzregel.
    changes_exit = "left_at" in payload.model_fields_set and payload.left_at != participant.left_at
    if participant.login_enabled and (payload.model_fields_set & {"email", "is_active"} or changes_exit):
        require_permission(user, P.ACCESS_MANAGE)
        _ensure_can_manage_login(db, user, participant)
        from app.services.participant_service import _newly_returned

        if (payload.is_active is True and not participant.is_active) or _newly_returned(participant, payload.model_dump(include={"left_at"}, exclude_unset=True)):
            # Konto wieder aktivieren bzw. Wiedereintritt: wie «Login erlauben» frische Anmeldung (wie /users)
            require_recent_auth(user, kind=ADMIN, action="user.update_access")
        if login_email_changes(participant.email, payload.model_dump(include={"email"}, exclude_unset=True)):
            # Neue Login-Adresse = Konto-Übernahme über «Passwort vergessen» (wie /users, SEC-AUTH-010)
            require_recent_auth(user, kind=ADMIN, action="user.update_access")
            # Die eigene nur im Profil mit Bestätigung im Vorgang (1.13)
            from app.auth_security.action_confirm import ensure_own_login_email_via_profile

            ensure_own_login_email_via_profile(user, participant.id)
    # Bestätigung im Vorgang (1.13): Abschwächen über Rollen bzw. neue Login-Adresse eines fremden
    # Kontos (wie der eigene Wechsel) - ein Token gilt für genau diese Anfrage
    if weakening:
        confirmation.require(user)
    elif foreign_login_email:
        email_confirmation.require(user)
    try:
        if payload.model_fields_set & {"login_enabled", "password", "role_ids", "role_expirations"}:
            # role_expirations (1.18, Paket 7) ist eine Zugangsänderung und muss - auch allein, ohne
            # role_ids - über den Zugangs-Pfad laufen (access.manage + Step-up in UserService).
            require_permission(user, P.ACCESS_MANAGE)
            UserService().update_user(db, participant.id, UserUpdate(**payload.model_dump(exclude_unset=True)), user)
            updated = participant
        else:
            updated = participant_service.update_participant(db, participant.id, payload, tenant_id=user.current_tenant_id, actor=user)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=account_links.input_error_detail(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Participant could not be updated") from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Participant not found")
    return updated


@router.delete("/participants/{participant_id}", response_model=dict[str, str])
def delete_participant(
    participant_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.PARTICIPANTS_MANAGE)
    participant = _get_participant_or_404(db, participant_id, user)
    if participant.id == user.user_id:
        raise HTTPException(status_code=400, detail=_OWN_ACCOUNT_DELETE)
    if participant.login_enabled:
        require_permission(user, P.ACCESS_MANAGE)
        _ensure_can_manage_login(db, user, participant)
        # B-10 (1.19): eine Person MIT Konto löschen = Konto löschen -> frische Bestätigung
        require_recent_auth(user, kind=ADMIN, action="user.delete")
    try:
        deleted = participant_service.delete_participant(db, participant.id, tenant_id=user.current_tenant_id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Participant could not be deleted") from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Participant not found")
    # Audit S10, 2026-08-16: this route had no audit trail at all, unlike finance.py/
    # fines.py/users.py/protocols.py/todos.py.
    audit.log(db, action="participant.deleted", actor=user, entity_type="participant", entity_id=participant.id)
    return {"message": "Participant deleted"}


@router.post("/participants/{participant_id}/personal-data")
def export_participant_personal_data(
    participant_id: uuid.UUID,
    payload: ProtectedExportRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Datenauskunft für eine Person als passwortgeschütztes ZIP (DSG Art. 25, DSGVO Art. 15; PRIV-006).
    Nur mit data.export: die Auskunft enthält alle Daten der Person."""
    require_permission(user, P.PARTICIPANTS_EXPORT)
    require_recent_auth(user, kind=ADMIN, action="personal_data.export_admin")
    enforce_rate_limit(f"personal-data-export-admin:{user.user_id}", limit=30, period_seconds=3600)
    participant = _get_participant_or_404(db, participant_id, user)
    return personal_data.respond(db, participant, password=payload.password, actor=user, self_export=False)


def _import_http_error(db: Session, exc: Exception) -> HTTPException:
    """Erwartete Ablehnungen des Tabellen-Imports als 400/503 mit Code (common.csvImportErrors)."""
    db.rollback()
    if isinstance(exc, CsvTooManyRows):
        return HTTPException(status_code=400, detail=exc.detail())
    if isinstance(exc, TabularImportError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail())
    # ValueError ohne Code (z. B. Kodierung) - Eingabefehler; SQLAlchemyError wird über
    # «from exc» im Fehlerprotokoll erfasst.
    return HTTPException(status_code=400, detail="Import failed")


async def _read_import_table(db: Session, user: CurrentUser, file: UploadFile):  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    tabular_import.prepare_import(db, user)
    raw_bytes = await tabular_import.read_upload_limited(file, MAX_PARTICIPANT_CSV_BYTES)
    if raw_bytes is None:
        raise HTTPException(
            status_code=413,
            detail={
                "code": "tabular_too_large",
                "message": f"Datei zu gross. Maximum {MAX_PARTICIPANT_CSV_BYTES // 1024 // 1024} MB",
                "params": {"max_mb": MAX_PARTICIPANT_CSV_BYTES // 1024 // 1024},
            },
        )
    return tabular_import.parse_tabular(raw_bytes, file.filename)


@router.post("/participants/import/preview", response_model=ParticipantImportPreview)
async def preview_participant_import(
    file: UploadFile = File(...),
    column_map: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorschau eines Personen-Imports aus CSV oder XLSX (Zuordnung, Dubletten, Fehler je Zeile).
    Schreibt nichts; die Datei wird nicht gespeichert."""
    # Lesen (XLSX im Kindprozess) und DB-Abfragen im Worker-Thread (Concurrency-Audit CONC-001).
    return await run_coroutine_in_thread(_preview_participant_import_impl, file=file, column_map=column_map, db=db, user=user)


async def _preview_participant_import_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile, column_map: str, db: Session, user: CurrentUser
) -> ParticipantImportPreview:
    require_permission(user, P.PARTICIPANTS_MANAGE)
    # Auch die Vorschau verarbeitet Personendaten: erst nach angenommenem AVV (Einrichtung 1.11, E2)
    setup_service.ensure_dpa_accepted(db, user.current_tenant_id)
    try:
        mapping = tabular_import.parse_column_map(column_map)
        table = await _read_import_table(db, user, file)
        return participant_service.preview_rows(db, table, tenant_id=user.current_tenant_id, column_map=mapping)
    except (SQLAlchemyError, ValueError) as exc:
        raise _import_http_error(db, exc) from exc


@router.post("/participants/import", response_model=ParticipantImportResult, status_code=status.HTTP_200_OK)
async def import_participants(
    file: UploadFile = File(...),
    column_map: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Personen aus CSV oder XLSX anlegen; ``column_map`` (JSON Zielfeld → Spaltenkopf) aus der
    Vorschau, leer = automatische Zuordnung."""
    return await run_coroutine_in_thread(_import_participants_impl, file=file, column_map=column_map, db=db, user=user)


@router.post("/participants/import-csv", response_model=ParticipantImportResult, status_code=status.HTTP_200_OK)
async def import_participants_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Alias des bisherigen CSV-Imports (mobile Ansicht, Skripte): automatische Zuordnung."""
    # Ganze Verarbeitung im Worker-Thread (Concurrency-Audit CONC-001): sie mischt synchrone
    # DB-Zugriffe mit awaits und blockierte sonst den Event-Loop des ganzen Workers.
    return await run_coroutine_in_thread(_import_participants_csv_impl, file=file, db=db, user=user)


async def _import_participants_csv_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return await _import_participants_impl(file=file, column_map="", db=db, user=user)


async def _import_participants_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile, column_map: str, db: Session, user: CurrentUser
) -> ParticipantImportResult:
    require_permission(user, P.PARTICIPANTS_MANAGE)
    # Einrichtung 1.11 (Entscheid E2): neue Vereine importieren erst nach angenommenem AVV
    setup_service.ensure_dpa_accepted(db, user.current_tenant_id)
    try:
        mapping = tabular_import.parse_column_map(column_map)
        table = await _read_import_table(db, user, file)
        result = participant_service.import_rows(db, table, tenant_id=user.current_tenant_id, column_map=mapping)
    except (SQLAlchemyError, ValueError) as exc:
        raise _import_http_error(db, exc) from exc
    # Ohne Personendaten: nur Format und Zahlen.
    audit.log(
        db, action="participant.imported", actor=user, entity_type="participant",
        details={
            "format": table.format,
            "mapped": mapping is not None,
            "imported": len(result.imported),
            "duplicates": len(result.duplicates),
            "errors": len(result.errors),
            "skipped": len(result.skipped),
        },
    )
    return result


@router.post("/participants/import/preview-update", response_model=ParticipantUpdatePreview)
async def preview_participant_update(
    file: UploadFile = File(...),
    column_map: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorschau des Imports «Bestehende aktualisieren» (P8): je Zeile neu/aktualisiert/unverändert/
    unklar/Fehler und die betroffenen Felder. Schreibt nichts; die Datei wird nicht gespeichert."""
    return await run_coroutine_in_thread(_preview_participant_update_impl, file=file, column_map=column_map, db=db, user=user)


async def _preview_participant_update_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile, column_map: str, db: Session, user: CurrentUser
) -> ParticipantUpdatePreview:
    require_permission(user, P.PARTICIPANTS_MANAGE)
    setup_service.ensure_dpa_accepted(db, user.current_tenant_id)
    from app.services.person_contact_service import can_see_contact_details

    try:
        mapping = tabular_import.parse_column_map(column_map)
        table = await _read_import_table(db, user, file)
        return participant_update_import.preview(
            db, table, tenant_id=user.current_tenant_id, column_map=mapping, may_contact=can_see_contact_details(user),
            may_access=user.can(P.ACCESS_MANAGE),
        )
    except (SQLAlchemyError, ValueError) as exc:
        raise _import_http_error(db, exc) from exc


@router.post("/participants/import/update", response_model=ParticipantUpdateResult, status_code=status.HTTP_200_OK)
async def update_participants_from_import(
    file: UploadFile = File(...),
    column_map: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Import «Bestehende aktualisieren» (P8): bestehende Personen abgleichen und aktualisieren,
    neue anlegen. Kontaktfelder nur mit ``participants.contact_details`` (sonst ignoriert);
    hitobito-geführte Felder übersprungen und gezählt. Verlauf mit Quelle ``import``."""
    return await run_coroutine_in_thread(_update_participants_from_import_impl, file=file, column_map=column_map, db=db, user=user)


async def _update_participants_from_import_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile, column_map: str, db: Session, user: CurrentUser
) -> ParticipantUpdateResult:
    require_permission(user, P.PARTICIPANTS_MANAGE)
    setup_service.ensure_dpa_accepted(db, user.current_tenant_id)
    from app.services.person_contact_service import can_see_contact_details

    try:
        mapping = tabular_import.parse_column_map(column_map)
        table = await _read_import_table(db, user, file)
        result = participant_update_import.apply(
            db, participant_service, table, tenant_id=user.current_tenant_id, column_map=mapping, actor=user,
            may_contact=can_see_contact_details(user), may_access=user.can(P.ACCESS_MANAGE),
        )
    except (SQLAlchemyError, ValueError) as exc:
        raise _import_http_error(db, exc) from exc
    # Ohne Personendaten: nur Zahlen (SECURITY-RULES 4.3).
    audit.log(
        db, action="participant.import_updated", actor=user, entity_type="participant",
        details={
            "format": table.format, "created": len(result.created), "updated": result.updated_count,
            "unchanged": result.unchanged_count, "unclear": len(result.unclear), "errors": len(result.errors),
            "managed_skipped": len(result.managed_fields_skipped),
        },
    )
    return result


@router.delete("/participants", response_model=dict[str, int])
def bulk_delete_participants(
    payload: ParticipantBulkDelete,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.PARTICIPANTS_MANAGE)
    id_map = public_id_service.resolve_internal_ids(db, Participant, payload.participant_ids, tenant_id=user.current_tenant_id)
    with_login = False
    for participant in participant_service.load_many(db, list(id_map.values()), tenant_id=user.current_tenant_id):
        if participant.login_enabled:
            require_permission(user, P.ACCESS_MANAGE)
            _ensure_can_manage_login(db, user, participant)
            with_login = True
    if user.user_id in id_map.values():
        raise HTTPException(status_code=400, detail=_OWN_ACCOUNT_DELETE)
    if with_login:
        # B-10 (1.19): mindestens ein Konto dabei -> frische Bestätigung (wie Einzel-Löschen)
        require_recent_auth(user, kind=ADMIN, action="user.delete")
    try:
        deleted_count = participant_service.delete_participants(db, list(id_map.values()), tenant_id=user.current_tenant_id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Participants could not be deleted") from exc
    audit.log(
        db, action="participant.bulk_deleted", actor=user, entity_type="participant",
        details={"participant_ids": [str(i) for i in payload.participant_ids], "deleted_count": deleted_count},
    )
    return {"deleted_count": deleted_count}


@router.get("/templates/{template_id}/participants", response_model=list[TemplateParticipantAssignmentRead])
def list_template_participants(
    template_id: uuid.UUID,
    as_of: date | None = Query(default=None, description="Only include participants who were members on this date (joined_at/left_at)"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    # Was the read role - inconsistent with GET /participants (participants.manage) even
    # though this returns the same (or more) participant data (audit finding, 2026-08-25):
    # a reader/Kassier role could read full participant details here despite being denied
    # by the base list endpoint.
    require_permission(user, P.PARTICIPANTS_MANAGE)
    template = public_id_service.get_by_public_id(db, Template, template_id, tenant_id=user.current_tenant_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    access_service.ensure_can_read_template(db, user, template.id)
    return template_service.list_template_participants(db, template.id, as_of=as_of)


@router.get("/protocols/{protocol_id}/attendance-roster", response_model=list[ParticipantNameRead])
def list_protocol_attendance_roster(
    protocol_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Anwesenheitsliste eines Protokolls für alle, die das Protokoll lesen dürfen (1.12.2, A-1):
    die Personen der Vorlage am Sitzungsdatum, nur mit Namen. Die volle Liste mit Kontaktdaten
    (GET /templates/{id}/participants) bleibt participants.manage vorbehalten; ohne diese Liste
    zeigte die Anwesenheit Lesern «0 Teilnehmende»."""
    require_permission(user, P.MEETINGS_READ)
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None:
        raise HTTPException(status_code=404, detail="Protocol not found")
    # Gleiche Regel wie GET /protocols/{id}: nicht lesbare Entwürfe/fremde Protokolle = 404
    access_service.ensure_can_read_protocol(db, user, protocol.id)
    rows = template_service.repository.list_participant_assignments(db, protocol.template_id, as_of=protocol.protocol_date)
    return [
        ParticipantNameRead(
            id=participant.public_id, display_name=participant.display_name, first_name=participant.first_name,
            last_name=participant.last_name, exclude_from_attendance=exclude,
        )
        for participant, exclude in rows
        # Zusätzlich zur RLS: nur Personen des eigenen Mandanten (Security-Review 1.12.2, L-1)
        if participant.tenant_id == protocol.tenant_id
    ]


class AssignmentVisibilityRequest(BaseModel):
    """Warnung beim Zuweisen (Nutzerentscheid 1.12.2): Sieht die Person das Zugewiesene?"""

    kind: Literal["todo", "submission"]
    participant_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    # Pendenz: aus diesem Protokoll (ohne = Pendenz ohne Protokoll)
    protocol_id: uuid.UUID | None = None
    # Abgabe-Element: Auftrag (ohne = neuer Auftrag, nur das Recht zählt)
    submission_assignment_id: uuid.UUID | None = None


class AssignmentVisibilityRead(BaseModel):
    participant_id: uuid.UUID
    can_see: bool
    visible_after_close: bool = False
    # Nur mit access.manage: welches Recht fehlt (sonst immer None)
    missing_permission: str | None = None
    # Grund-Code, siehe assignment_visibility_service.Visibility (Gründe ausser draft_later nur mit access.manage)
    reason: str | None = None
    circle_name: str | None = None


@router.post("/participants/assignment-visibility", response_model=list[AssignmentVisibilityRead])
def check_assignment_visibility(
    payload: AssignmentVisibilityRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Für die Warnung im Zuweisungsdialog: je Person nur, ob sie das Zugewiesene mit ihren Rollen
    sieht (nichts wird gespeichert). Wer zuweist, braucht das passende Recht: Pendenzen meetings.edit,
    Abgaben submissions.manage. Fremde/unbekannte Personen fehlen in der Antwort; ein nicht lesbares
    Protokoll bzw. ein fremder Auftrag ist 404 wie unbekannt."""
    from app.models.entities import SubmissionAssignment
    from app.services import assignment_visibility_service

    require_any_permission(user, P.MEETINGS_EDIT, P.SUBMISSIONS_MANAGE)
    if payload.kind == "submission":
        require_permission(user, P.SUBMISSIONS_MANAGE)
    else:
        require_permission(user, P.MEETINGS_EDIT)
    protocol_internal = protocol_status = assignment_internal = None
    if payload.kind == "todo" and payload.protocol_id is not None:
        protocol = public_id_service.get_by_public_id(db, Protocol, payload.protocol_id, tenant_id=user.current_tenant_id)
        if protocol is None:
            raise HTTPException(status_code=404, detail="Protocol not found")
        access_service.ensure_can_read_protocol(db, user, protocol.id)
        protocol_internal, protocol_status = protocol.id, protocol.status
    if payload.kind == "submission" and payload.submission_assignment_id is not None:
        assignment = public_id_service.get_by_public_id(db, SubmissionAssignment, payload.submission_assignment_id, tenant_id=user.current_tenant_id)
        # Nur Aufträge, die der Aufrufer lesen darf (Reichweite «zugewiesene»): sonst 404 wie unbekannt
        from app.services import submission_reviewer_service

        visible = submission_reviewer_service.visible_assignment_ids(db, user) if assignment is not None else None
        if assignment is None or (visible is not None and assignment.id not in visible):
            raise HTTPException(status_code=404, detail="Submission assignment not found")
        assignment_internal = assignment.id
    result = assignment_visibility_service.visibility_for(
        db, user, payload.participant_ids, kind=payload.kind, protocol_id=protocol_internal,
        protocol_status=protocol_status, submission_assignment_id=assignment_internal,
    )
    return [
        AssignmentVisibilityRead(participant_id=public_id, can_see=item.can_see, visible_after_close=item.visible_after_close, missing_permission=item.missing_permission, reason=item.reason, circle_name=item.circle_name)
        for public_id, item in result.items()
    ]


@router.put("/templates/{template_id}/participants", response_model=list[TemplateParticipantAssignmentRead])
def replace_template_participants(
    template_id: uuid.UUID,
    payload: TemplateParticipantAssignmentUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.PARTICIPANTS_MANAGE)
    template = public_id_service.get_by_public_id(db, Template, template_id, tenant_id=user.current_tenant_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    # Schreiben ist nicht schwächer als Lesen (SECURITY-RULES 1.2): eine nicht lesbare Vorlage
    # (eingeschränkter Leser) weder ändern noch über die Antwort auslesen.
    access_service.ensure_can_read_template(db, user, template.id)

    # Raises 400 itself if a participant_id doesn't resolve within this tenant.
    assignments = _normalized_template_participant_assignments(db, payload, tenant_id=user.current_tenant_id)

    try:
        return template_service.replace_template_participants(db, template.id, assignments)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Template participants could not be updated") from exc


@router.get("/participants/{participant_id}/templates", response_model=list[TemplateRead])
def list_participant_templates(
    participant_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    # Deliberately meetings.read, not participants.manage (audit H6, 2026-08-12) - the
    # restricted-reader scoping below (a participant-linked reader only ever sees their
    # own template assignments, an unrestricted reader sees the full tenant list) is the
    # point of this endpoint; gating it behind participants.manage would make it unreachable
    # for the reader accounts it exists for. See test_audit_2026_08_12_high_fixes_B.py.
    require_permission(user, P.MEETINGS_READ)
    participant = _get_participant_or_404(db, participant_id, user)
    templates = participant_service.list_templates_for_participant(db, participant.id)
    if access_service.is_restricted_reader(db, user):
        return [template for template in templates if access_service.can_read_template(db, user, template.id)]
    return templates


@router.put("/participants/{participant_id}/templates", response_model=list[TemplateRead])
def replace_participant_templates(
    participant_id: uuid.UUID,
    payload: ParticipantTemplateAssignmentUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.PARTICIPANTS_MANAGE)
    participant = _get_participant_or_404(db, participant_id, user)
    template_id_map = public_id_service.resolve_internal_ids(db, Template, payload.template_ids, tenant_id=user.current_tenant_id)
    if len(template_id_map) != len(set(payload.template_ids)):
        raise HTTPException(status_code=400, detail="One or more templates do not belong to the current tenant")
    # Zuordnungen zu nicht lesbaren Vorlagen (eingeschränkter Leser) weder hinzufügen noch entfernen.
    current_ids = {template.id for template in participant_service.list_templates_for_participant(db, participant.id)}
    for changed_id in current_ids.symmetric_difference(template_id_map.values()):
        access_service.ensure_can_read_template(db, user, changed_id)
    try:
        return participant_service.replace_templates_for_participant(db, participant.id, sorted(set(template_id_map.values())))
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Participant templates could not be updated") from exc


# ── Einladung per E-Mail (Benachrichtigungen Phase 3, notifications/account.py) ──
# Statt ein Passwort zu setzen, bekommt die Person einen Einmal-Link und legt es selbst fest; der
# Login wird erst beim Einlösen aktiv (Benutzerlimit und E-Mail werden dann erneut geprüft).


def _invite_read(db: Session, token) -> ParticipantInviteRead:
    participant = db.get(Participant, token.user_id)
    return ParticipantInviteRead(participant_id=participant.public_id, created_at=token.created_at, sent_at=token.sent_at, expires_at=token.expires_at)


@router.get("/participants/invites", response_model=list[ParticipantInviteRead])
def list_participant_invites(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.ACCESS_MANAGE)
    rows = db.execute(
        select(AccountToken, Participant.public_id)
        .join(Participant, Participant.id == AccountToken.user_id)
        .where(
            AccountToken.tenant_id == user.current_tenant_id, AccountToken.purpose.in_(account_links.WITHOUT_LOGIN),
            AccountToken.used_at.is_(None), AccountToken.revoked_at.is_(None),
            or_(AccountToken.expires_at.is_(None), AccountToken.expires_at > func.now()),
        )
        .order_by(AccountToken.id)
    ).all()
    return [
        ParticipantInviteRead(participant_id=public_id, created_at=token.created_at, sent_at=token.sent_at, expires_at=token.expires_at)
        for token, public_id in rows
    ]


@router.post("/participants/{participant_id}/invite", response_model=ParticipantInviteRead, status_code=status.HTTP_201_CREATED)
def invite_participant(participant_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.PARTICIPANTS_MANAGE)
    require_permission(user, P.ACCESS_MANAGE)
    # Einrichtung 1.11 (Entscheid E2): neue Vereine laden erst nach angenommenem AVV ein
    setup_service.ensure_dpa_accepted(db, user.current_tenant_id)
    participant = _get_participant_or_404(db, participant_id, user)
    return _invite_read(db, _invite_one(db, user, participant))


def _invite_one(db: Session, user: CurrentUser, participant: Participant, *, count_rate_limit: bool = True):
    """Prüfungen und Versand einer Einladung (einzeln und als Mehrfachaktion). Aufrufer prüft
    participants.manage und access.manage. ``count_rate_limit=False``: der Aufrufer hat das
    Einladungs-Ratelimit für diese Person schon gezählt (Mehrfachaktion mit Rolle)."""
    _ensure_can_manage_login(db, user, participant)
    # Einladung eines Kontos mit Administrationsrechten = Rechtevergabe (SEC-AUTH-010)
    from app.core.permissions import requires_mfa
    from app.core.security import load_role_permissions

    if requires_mfa(load_role_permissions(db, participant.id)[0]):
        require_recent_auth(user, kind=ADMIN, action="participant.invite_admin")
    if count_rate_limit:
        _enforce_invite_rate_limit(user)
    _ensure_invitable(db, user, participant)
    token = account_links.invite(db, participant, actor_user_id=user.user_id)
    AuditService().log(db, action="user.invited", actor=user, entity_type="app_user", entity_id=participant.id)
    return token


def _invite_preflight(db: Session, user: CurrentUser, participant: Participant) -> None:
    """Step-up für Konten mit Administrationsrechten und Einladungs-Limit, ohne zu versenden -
    für Aufrufer, die vor dem Versand selbst etwas festhalten (Einrichtung «Team erinnern»)."""
    from app.core.permissions import requires_mfa
    from app.core.security import load_role_permissions

    if requires_mfa(load_role_permissions(db, participant.id)[0]):
        require_recent_auth(user, kind=ADMIN, action="participant.invite_admin")
    _enforce_invite_rate_limit(user)


def _enforce_invite_rate_limit(user: CurrentUser) -> None:
    enforce_rate_limit(f"participant-invite:{user.user_id}", limit=60, period_seconds=60 * 60)


# Fehler, die eine Mehrfachaktion als Ganzes abbrechen statt die Person zu überspringen: fehlender
# Mailversand und eine nötige Identitätsbestätigung (das Frontend fragt den Faktor ab und
# wiederholt die Anfrage; als «not_allowed» übersprungen scheiterte die Aktion sonst still).
_BULK_ABORT_CODES = {"email_not_configured", "step_up_required"}


def _aborts_bulk(exc: HTTPException) -> bool:
    return isinstance(exc.detail, dict) and exc.detail.get("code") in _BULK_ABORT_CODES


def _ensure_invitable(db: Session, user: CurrentUser, participant: Participant) -> None:
    """Prüfungen einer Einladung, die nicht von der Rolle der Person abhängen (Login, Status,
    E-Mail, Mailversand, Benutzerlimit). Die Mehrfachaktion ruft sie auch VOR dem Rollenwechsel
    auf, damit sich die Rolle nur ändert, wenn die Einladung danach auch rausgeht."""
    _ensure_can_manage_login(db, user, participant)
    if participant.login_enabled:
        raise HTTPException(status_code=409, detail={"code": "already_has_login", "message": "Diese Person hat bereits einen Login."})
    if not participant.is_active:
        raise HTTPException(status_code=409, detail={"code": "inactive_person", "message": "Inaktive Personen können nicht eingeladen werden."})
    if participant.has_left:
        raise HTTPException(status_code=409, detail={"code": "former_person", "message": "Ausgetretene Personen können nicht eingeladen werden."})
    if not (participant.email or "").strip():
        raise HTTPException(status_code=400, detail={"code": "email_required", "message": "Für eine Einladung braucht die Person eine E-Mail-Adresse."})
    if not account_links.is_single_address(participant.email):
        # Die Adresse einer Person ohne Login ist Freitext. Ohne diese Prüfung entstand die
        # Einladung («Eingeladen»), der Versand scheiterte aber erst im Hintergrund - die Einladung
        # blieb ohne Versanddatum offen und belegte einen Platz im Benutzerlimit.
        raise HTTPException(status_code=400, detail={"code": "email_invalid", "message": "Ungültige E-Mail-Adresse."})
    settings_row = db.get(PlatformNotificationSettings, 1)
    if not (settings_row and settings_row.email_enabled and settings_row.smtp_host and settings_row.email_from_address):
        raise HTTPException(status_code=409, detail={"code": "email_not_configured", "message": "Der E-Mail-Versand ist nicht eingerichtet."})
    # Ob die Adresse auf hocX schon einen Login hat, prüft erst das Einlösen (1.10): die Antwort an
    # die Verwaltung ist für freie und vergebene Adressen gleich.
    user_limit_service.ensure_login_capacity(db, participant.tenant_id, for_user_id=participant.id)


# Gründe für übersprungene Personen in Mehrfachaktionen (Codes aus den Einzelprüfungen)
_SKIP_REASONS = {"already_has_login": "has_login", "inactive_person": "inactive", "former_person": "former", "email_required": "no_email", "email_invalid": "invalid_email", "user_limit_reached": "user_limit", "login_email_taken": "email_taken"}


def _bulk_participants(db: Session, user: CurrentUser, public_ids: list[uuid.UUID]) -> tuple[list[Participant], list[ParticipantBulkSkipped]]:
    """Personen des eigenen Mandanten in der Reihenfolge der Anfrage; fremde/unbekannte IDs
    erscheinen wie nicht gefundene als «not_found» (kein Existenz-Orakel)."""
    id_map = public_id_service.resolve_internal_ids(db, Participant, public_ids, tenant_id=user.current_tenant_id)
    loaded = {p.id: p for p in participant_service.load_many(db, list(id_map.values()), tenant_id=user.current_tenant_id)}
    found, skipped = [], []
    for public_id in dict.fromkeys(public_ids):
        participant = loaded.get(id_map.get(public_id))
        if participant is None:
            skipped.append(ParticipantBulkSkipped(participant_id=public_id, reason="not_found"))
        else:
            found.append(participant)
    return found, skipped


def _skip_reason(exc: HTTPException) -> str:
    code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
    if code in _SKIP_REASONS:
        return _SKIP_REASONS[code]
    if exc.status_code == 403:
        return "not_allowed"
    if exc.status_code == 409:
        return "protected"  # Schutzregel aus role_service (letzter Admin, kein Selbstentzug)
    if exc.status_code == 429:
        return "rate_limited"
    return "failed"


@router.post("/participants/bulk-invite", response_model=ParticipantBulkResult)
def bulk_invite_participants(
    payload: ParticipantBulkInvite,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("tenant.security_policy")),
):
    """Mehrere Personen per E-Mail einladen (Mitgliederliste › Mehrfachauswahl). Personen mit
    Login, ohne E-Mail, inaktive und ausgetretene werden übersprungen; optional erhalten alle
    Eingeladenen eine Rolle (über role_service, mit dessen Schutzregeln)."""
    require_permission(user, P.PARTICIPANTS_MANAGE)
    require_permission(user, P.ACCESS_MANAGE)
    setup_service.ensure_dpa_accepted(db, user.current_tenant_id)  # Einrichtung 1.11, Entscheid E2
    invite_roles = role_service.resolve_roles(db, user.current_tenant_id, [payload.role_id]) if payload.role_id is not None else None
    if payload.role_id is not None:
        # Rollenwechsel verlangt eine frische Bestätigung (update_user): vor der Schleife fragen,
        # sonst stünde die erste Rolle schon fest, bevor der Abbruch kommt (Review 1.5.2, N3).
        require_recent_auth(user, kind=ADMIN, action="user.update_access")
    participants, skipped = _bulk_participants(db, user, payload.participant_ids)
    if invite_roles is not None and any(
        not participant.login_enabled and participant.is_active and not participant.has_left and (participant.email or "").strip()
        and role_service.removes_security_role(db, participant.id, invite_roles)
        for participant in participants
    ):
        # Die Rolle ersetzt die bisherigen Rollen: wie bei PATCH /participants die Bestätigung im
        # Vorgang, wenn dabei eine Rolle mit MFA-/Passkey-Pflicht wegfällt (einmal für die Anfrage).
        confirmation.require(user)
    done: list[uuid.UUID] = []
    for participant in participants:
        public_id = participant.public_id  # vor einem möglichen rollback lesen (Objekt danach abgelaufen)
        # Offensichtliche Fälle vor einer Rollenänderung überspringen (die Rolle soll nur ändern,
        # wer tatsächlich eingeladen wird); _invite_one prüft danach vollständig.
        reason = (
            "has_login" if participant.login_enabled
            else "inactive" if not participant.is_active
            else "former" if participant.has_left
            else "no_email" if not (participant.email or "").strip()
            else None
        )
        if reason is not None:
            skipped.append(ParticipantBulkSkipped(participant_id=public_id, reason=reason))
            continue
        try:
            if payload.role_id is not None:
                # Erst prüfen, ob die Einladung möglich ist: update_user committet den Rollenwechsel,
                # ein späteres Scheitern (Limit, E-Mail vergeben …) liesse sonst die neue Rolle stehen.
                # Auch das Ratelimit vorher: ein 429 nach dem Rollenwechsel liesse die Rolle stehen.
                _ensure_invitable(db, user, participant)
                _enforce_invite_rate_limit(user)
                UserService().update_user(db, participant.id, UserUpdate(role_ids=[payload.role_id]), user)
                _invite_one(db, user, participant, count_rate_limit=False)
            else:
                _invite_one(db, user, participant)
        except HTTPException as exc:
            db.rollback()
            if _aborts_bulk(exc):
                raise
            skipped.append(ParticipantBulkSkipped(participant_id=public_id, reason=_skip_reason(exc)))
            continue
        done.append(public_id)
    return ParticipantBulkResult(done=done, skipped=skipped)


@router.post("/participants/bulk-roles", response_model=ParticipantBulkResult)
def bulk_participant_roles(
    payload: ParticipantBulkRoles,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("tenant.security_policy")),
):
    """Rollen für mehrere Personen hinzufügen oder entfernen. Jede Änderung läuft einzeln über
    UserService/role_service (keine Rechteausweitung, letzter Admin, kein Selbstentzug); was eine
    Schutzregel verletzt oder keine Rolle übrig liesse, wird übersprungen."""
    require_permission(user, P.PARTICIPANTS_MANAGE)
    require_permission(user, P.ACCESS_MANAGE)
    requested = [role.public_id for role in role_service.resolve_roles(db, user.current_tenant_id, payload.role_ids)]
    participants, skipped = _bulk_participants(db, user, payload.participant_ids)
    current = role_service.roles_by_user(db, [participant.id for participant in participants])

    def target_ids(participant) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
        before = [role.public_id for role in current.get(participant.id, [])]
        after = list(dict.fromkeys(before + requested)) if payload.mode == "add" else [rid for rid in before if rid not in requested]
        return before, after

    if payload.mode == "remove":
        # Wie PATCH /participants und PUT /users/{id}/roles (role_service.removes_security_role):
        # Rolle mit MFA-/Passkey-Pflicht entziehen verlangt die Bestätigung im Vorgang (1.13, TM-02),
        # einmal für die Anfrage und nur für Personen, deren Rollen sich tatsächlich ändern.
        for participant in participants:
            before, after = target_ids(participant)
            kept = [role for role in current.get(participant.id, []) if role.public_id in after]
            if after and set(after) != set(before) and role_service.removes_security_role(db, participant.id, kept):
                confirmation.require(user)
                break
    done: list[uuid.UUID] = []
    for participant in participants:
        public_id = participant.public_id  # vor einem möglichen rollback lesen (Objekt danach abgelaufen)
        before, after = target_ids(participant)
        if set(after) == set(before):
            done.append(public_id)
            continue
        if not after:
            skipped.append(ParticipantBulkSkipped(participant_id=public_id, reason="no_roles_left"))
            continue
        try:
            UserService().update_user(db, participant.id, UserUpdate(role_ids=after), user)
        except (HTTPException, ValueError) as exc:
            db.rollback()
            if isinstance(exc, HTTPException) and _aborts_bulk(exc):
                raise
            reason = _skip_reason(exc) if isinstance(exc, HTTPException) else "failed"
            skipped.append(ParticipantBulkSkipped(participant_id=public_id, reason=reason))
            continue
        done.append(public_id)
    if done:
        audit.log(
            db, action="participant.bulk_roles_updated", actor=user, entity_type="participant",
            details={"mode": payload.mode, "role_ids": [str(r) for r in requested], "count": len(done)},
        )
    return ParticipantBulkResult(done=done, skipped=skipped)


@router.delete("/participants/{participant_id}/invite", response_model=dict[str, str])
def revoke_participant_invite(participant_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.PARTICIPANTS_MANAGE)
    require_permission(user, P.ACCESS_MANAGE)
    participant = _get_participant_or_404(db, participant_id, user)
    _ensure_can_manage_login(db, user, participant)
    account_links.revoke_invite(db, participant.id)
    return {"status": "revoked"}


@router.delete("/participants/{participant_id}/email-change", response_model=dict[str, str])
def cancel_participant_email_change(participant_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Ausstehende neue Login-Adresse verwerfen (1.10): der Bestätigungslink gilt nicht mehr, die
    bisherige Adresse bleibt. Antwort gleich, ob eine Änderung offen war oder nicht."""
    require_permission(user, P.PARTICIPANTS_MANAGE)
    require_permission(user, P.ACCESS_MANAGE)
    participant = _get_participant_or_404(db, participant_id, user)
    _ensure_can_manage_login(db, user, participant)
    if account_links.cancel_email_change(db, participant.id):
        audit.log(db, action="user.email_change_cancelled", actor=user, entity_type="app_user", entity_id=participant.id, commit=False)
    db.commit()
    return {"status": "cancelled"}


_SUGGESTION_MESSAGES = {
    "no_suggestion": "Kein Vorschlag aus der Mitgliederdatenbank vorhanden.",
    "email_not_configured": "Der E-Mail-Versand ist nicht eingerichtet.",
    "invalid_value": "Ungültige E-Mail-Adresse.",
}


def suggestion_failure(exc) -> HTTPException:
    """Kuratierte Antwort zu einem Login-Adress-Vorschlag aus hitobito (Code wird übersetzt)."""
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": _SUGGESTION_MESSAGES.get(exc.code, exc.code)})


@router.post("/participants/{participant_id}/hitobito-email/accept", response_model=dict[str, str])
def accept_participant_hitobito_email(
    participant_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("user.email_change")),
):
    """Vorschlag aus hitobito für die Login-Adresse übernehmen (1.12): startet den Bestätigungsweg
    (Link an die neue Adresse, Hinweis an die bisherige). Wie eine Änderung der Login-Adresse durch die
    Verwaltung: ``access.manage``, Schutzregel 1, frische Anmeldung. Fremde/unbekannte Person: 404."""
    from app.services.connections import sync as base_sync
    from app.services.connections.hitobito import people as hitobito_people

    require_permission(user, P.PARTICIPANTS_MANAGE)
    # Adresse ist eine Kontaktangabe: ohne Kontaktrecht weder sehen noch auslösen (Review I-2)
    require_permission(user, P.PARTICIPANTS_CONTACTS)
    require_permission(user, P.ACCESS_MANAGE)
    participant = _get_participant_or_404(db, participant_id, user)
    # Eigene Login-Adresse nur im Profil (Bestätigung im Vorgang, Abkühlung neuer Faktoren, 1.13)
    from app.auth_security.action_confirm import ensure_own_login_email_via_profile

    ensure_own_login_email_via_profile(user, participant.id)
    _ensure_can_manage_login(db, user, participant)
    require_recent_auth(user, kind=ADMIN, action="user.update_access")
    # Neue Login-Adresse eines fremden Kontos: Bestätigung im Vorgang wie beim eigenen Wechsel (1.13)
    confirmation.require(user)
    try:
        hitobito_people.accept_email_suggestion(db, participant, actor_user_id=user.user_id)
    except base_sync.SyncFailure as exc:
        raise suggestion_failure(exc) from None  # kuratiert, kein unerwarteter Fehler
    audit.log(db, action="user.hitobito_email_accepted", actor=user, entity_type="app_user", entity_id=participant.id, commit=False)
    db.commit()
    return {"status": "requested"}


@router.post("/participants/{participant_id}/hitobito-email/ignore", response_model=dict[str, str])
def ignore_participant_hitobito_email(participant_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Vorschlag aus hitobito für die Login-Adresse ignorieren (nur genau diese Adresse)."""
    from app.services.connections import sync as base_sync
    from app.services.connections.hitobito import people as hitobito_people

    require_permission(user, P.PARTICIPANTS_MANAGE)
    # Adresse ist eine Kontaktangabe: ohne Kontaktrecht weder sehen noch auslösen (Review I-2)
    require_permission(user, P.PARTICIPANTS_CONTACTS)
    require_permission(user, P.ACCESS_MANAGE)
    participant = _get_participant_or_404(db, participant_id, user)
    _ensure_can_manage_login(db, user, participant)
    try:
        hitobito_people.ignore_email_suggestion(db, participant)
    except base_sync.SyncFailure as exc:
        raise suggestion_failure(exc) from None  # kuratiert, kein unerwarteter Fehler
    audit.log(db, action="user.hitobito_email_ignored", actor=user, entity_type="app_user", entity_id=participant.id, commit=False)
    db.commit()
    return {"status": "ignored"}


# Nach /participants/invites: sonst fängt der UUID-Pfad diese Route ab (422).
@router.get("/participants/{participant_id}", response_model=ParticipantOverviewRead)
def get_participant(
    participant_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Personenseite /participants/[id]."""
    require_permission(user, P.PARTICIPANTS_READ)
    participant = _get_participant_or_404(db, participant_id, user)
    return _overview_reads(db, user, [participant], with_last_login=True, with_ownership_contact=True)[0]
