"""Mitglieder aus hitobito (MiData, Jubla, Cevi) unter Einstellungen › Externe Quellen (hocX 1.11).

Rechte: Einrichten, Vorschau, Konflikte und Einstellungen verlangen «Externe Quellen verwalten»
(integrations.manage) **und** «Personen verwalten» (participants.manage), Plan 5.5. E-Mail-Adressen
erscheinen nur mit «Kontaktdaten sehen» (participants.contacts). Austritt/Wiedereintritt einer
Person mit Login bestätigt nur, wer Zugänge verwalten darf (access.manage, wie in der
Personenverwaltung). Nur im eigenen Mandanten (fremde IDs: 404).

Der Service-Token kommt nur im Body (``SecretStr``), wird nie zurückgegeben, geloggt oder
auditiert und nur mit Zustimmung verschlüsselt gespeichert. Jede Anfrage an hitobito ist je
Person und Verein begrenzt. Abgleich («Jetzt abgleichen») und Trennen laufen über die
gemeinsamen Endpunkte in ``external_sources.py``. Fehler als detail={code, message}.
"""

from __future__ import annotations

import uuid
from typing import NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models.connection_entities import IntegrationConflict, IntegrationPersonLink
from app.models.entities import AppUser
from app.schemas.connections import ConnectionRead
from app.schemas.hitobito import (
    HitobitoConflictPage,
    HitobitoConflictRead,
    HitobitoConnectionCreate,
    HitobitoConnectionUpdate,
    HitobitoGroupRead,
    HitobitoInstanceRead,
    HitobitoInstances,
    HitobitoLayerRead,
    HitobitoLinkActionResult,
    HitobitoOptions,
    HitobitoOptionsRequest,
    HitobitoPersonFieldsUpdate,
    HitobitoPersonLinkPage,
    HitobitoPersonLinkRead,
    HitobitoPersonRef,
    HitobitoPreview,
    HitobitoPreviewRequest,
    HitobitoRelinkRequest,
    HitobitoResolveRequest,
    HitobitoResolveResult,
    HitobitoRolesToFunctionUpdate,
    HitobitoRoleTypeRead,
    HitobitoSelectionIn,
    HitobitoSyncResult,
)
from app.services import public_id_service
from app.services.audit_service import AuditService
from app.services.cloud_import.http import ProviderError, is_upstream_failure
from app.services.connections import history, providers, secrets, views
from app.services.connections import sync as base_sync
from app.services.connections.hitobito import api as hitobito_api
from app.services.connections.hitobito import instances, ownership
from app.services.connections.hitobito import people as hitobito
from app.services.connections.providers.base import InvalidSourceData
from app.services.setup import service as setup_service

router = APIRouter()

CONFLICT_PAGE_MAX = 200


def _tenant(user: CurrentUser) -> int:
    require_permission(user, P.INTEGRATIONS_MANAGE)
    require_permission(user, P.PARTICIPANTS_MANAGE)
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    return user.current_tenant_id


def _fail(code: str, status_code: int = 400) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": code})


def _raise_sync_failure(exc: base_sync.SyncFailure, cause: BaseException | None = None) -> NoReturn:
    """Kuratierte Fehler (4xx) sind erwartet; ein Ausfall von hitobito (5xx) landet mit Ursache im
    Fehlerprotokoll (CLAUDE.md, Zentrale Fehlererfassung)."""
    if is_upstream_failure(exc.status):
        # cause: die ursprüngliche Ausnahme (samt ProviderError in der Kette), wenn exc umgebaut wurde
        raise _fail(exc.code, exc.status) from (cause or exc)
    raise _fail(exc.code, exc.status) from None


def _api_rate_limit(user: CurrentUser, tenant_id: int) -> None:
    # Jede Anfrage mit Token geht an hitobito: gegen Missbrauch als Token-Prüfer und zum Schutz der Instanz
    enforce_rate_limit(f"hitobito-api-user:{user.user_id}", limit=30, period_seconds=600)
    enforce_rate_limit(f"hitobito-api-tenant:{tenant_id}", limit=120, period_seconds=3600)


def _token(value) -> str:
    try:
        return hitobito_api.check_token(value.get_secret_value())
    except InvalidSourceData as exc:
        raise _fail(exc.code) from None


def _selection(payload: HitobitoSelectionIn) -> hitobito.Selection:
    try:
        layer, groups, types = payload.cleaned()
    except ValueError:
        raise _fail("invalid_selection") from None
    return hitobito.Selection(layer, sorted(set(groups)), sorted(set(types)))


def _audit(db: Session, user: CurrentUser, action: str, connection_id: uuid.UUID | None, **details) -> None:
    AuditService().log(
        db, action=action, actor=user, entity_type="integration_connection",
        details={"connection_id": str(connection_id) if connection_id else None, "provider": hitobito.PROVIDER_KEY, **details},
        commit=False,
    )


def _read(db: Session, connection, user: CurrentUser) -> ConnectionRead:
    return views.connection_read(db, connection, viewer_id=user.user_id)


def _load(db: Session, tenant_id: int, connection_id: uuid.UUID, *, lock: bool = False):
    connection = hitobito.get_connection(db, tenant_id, connection_id, lock=lock)
    if connection is None:
        if lock and hitobito.get_connection(db, tenant_id, connection_id) is not None:
            raise _fail("sync_running", status.HTTP_409_CONFLICT)
        raise HTTPException(status_code=404, detail="Verbindung nicht gefunden")
    return connection


def _provider_failure(exc: Exception) -> NoReturn:
    """Erwartete Ursachen (Schlüssel, Zugriffsbereich, Auswahl) als kuratierter 4xx-Code ohne
    Fehlerprotokoll; Ausfälle und unerwartete Antworten von hitobito mit Ursache (``from exc``) ins
    Fehlerprotokoll. Nie 502: siehe ``hitobito_api.UPSTREAM_STATUS``."""
    if isinstance(exc, hitobito_api.TokenRejected):
        raise _fail(exc.reason) from None
    if isinstance(exc, ProviderError):
        raise _fail(base_sync._provider_code(exc), hitobito_api.UPSTREAM_STATUS) from exc
    if isinstance(exc, InvalidSourceData):
        raise _fail(exc.code) from None
    if isinstance(exc, base_sync.SyncFailure):
        _raise_sync_failure(exc)
    raise exc


@router.get("/integrations/hitobito/instances", response_model=HitobitoInstances)
def hitobito_instances(user: CurrentUser = Depends(get_current_user)):
    """Wählbare Instanzen (feste Liste plus Betreiber-Variable). Kein Abruf bei hitobito."""
    _tenant(user)
    return HitobitoInstances(
        enabled=providers.is_enabled(hitobito.PROVIDER_KEY), token_storage_available=secrets.is_configured(),
        instances=[
            HitobitoInstanceRead(host=host, key=instances.instance_key(host), profile=instances.profile_for(host).key,
                                 known=instances.profile_for(host).known)
            for host in instances.allowed_hosts()
        ],
        default_interval_minutes=hitobito.DEFAULT_INTERVAL_MINUTES, min_interval_minutes=hitobito.MIN_INTERVAL_MINUTES,
        max_interval_minutes=hitobito.MAX_INTERVAL_MINUTES,
    )


@router.post("/integrations/hitobito/options", response_model=HitobitoOptions)
def hitobito_options(payload: HitobitoOptionsRequest, user: CurrentUser = Depends(get_current_user)):
    """Ebenen, Gruppen und Rollentypen, die der Token sieht (ohne Personendaten). POST, weil der
    Token im Body steht."""
    tenant_id = _tenant(user)
    _api_rate_limit(user, tenant_id)
    token = _token(payload.token)
    try:
        found = hitobito.options(payload.host, token, payload.layer_group_id)
    except (ProviderError, InvalidSourceData, base_sync.SyncFailure) as exc:
        _provider_failure(exc)
    return _options_read(found)


@router.get("/integrations/hitobito/connections/{connection_id}/options", response_model=HitobitoOptions)
def hitobito_connection_options(connection_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Gruppen und Rollentypen der verbundenen Ebene mit dem gespeicherten Token (Auswahl ändern in
    den Einstellungen). Nur Lesen; ohne gespeicherten Token 409 «token_required»."""
    tenant_id = _tenant(user)
    connection = _load(db, tenant_id, connection_id)
    _api_rate_limit(user, tenant_id)
    token = _stored_token(connection)
    if not token or connection.status == "needs_reauth":
        raise _fail("token_required", status.HTTP_409_CONFLICT)
    layer = str((connection.config or {}).get("layer_group_id") or "") or None
    try:
        found = hitobito.options(connection.instance_host, token, layer)
    except (ProviderError, InvalidSourceData, base_sync.SyncFailure) as exc:
        _provider_failure(exc)
    return _options_read(found)


def _stored_token(connection) -> str | None:
    """Gespeicherter Token (nur für Abrufe, nie in Antworten); unlesbar = keiner."""
    if not connection.secret_encrypted:
        return None
    try:
        return (secrets.decrypt(connection.secret_encrypted) or {}).get("token")
    except secrets.SecretDecryptError:
        return None


def _options_read(found) -> HitobitoOptions:
    return HitobitoOptions(
        instance=found.instance, profile=found.profile,
        layers=[HitobitoLayerRead(id=layer.id, name=layer.name, type=layer.type, role_count=layer.role_count) for layer in found.layers],
        layer_group_id=found.layer.id if found.layer else None,
        groups=[HitobitoGroupRead(**group) for group in found.groups],
        role_types=[HitobitoRoleTypeRead(**row) for row in found.role_types],
        warnings=found.warnings,
    )


@router.post("/integrations/hitobito/preview", response_model=HitobitoPreview)
def hitobito_preview(payload: HitobitoPreviewRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Vorschau der Zuordnung ohne zu speichern (nur Vorname, Nachname, E-Mail aus hitobito)."""
    tenant_id = _tenant(user)
    # Personendaten erst nach angenommenem AVV (Einrichtung 1.11, Modus «wizard»): 409 dpa_required
    setup_service.ensure_dpa_accepted(db, tenant_id)
    _api_rate_limit(user, tenant_id)
    token = _token(payload.token)
    try:
        hitobito._ensure_enabled(payload.host)
        result = hitobito.preview(db, tenant_id, payload.host, token, _selection(payload.selection))
    except (ProviderError, InvalidSourceData, base_sync.SyncFailure) as exc:
        _provider_failure(exc)
    if not user.can(P.PARTICIPANTS_CONTACTS):
        for row in result["people"]:
            row["email"] = None
    return HitobitoPreview(**result)


def _ensure_may_link(db: Session, user: CurrentUser, person: AppUser) -> None:
    """Security-Review 1.11 (L1): eine Person mit Login (oder offener Bestätigung) von Hand mit
    hitobito verknüpfen übergibt Name/Anzeigename an die Quelle - nur mit Zugriffsrecht und nur für
    Konten, deren Rechte eine Teilmenge der eigenen sind (wie Austritt in ``resolve``)."""
    if not (person.login_enabled or hitobito.needs_confirmation(db, person)):
        return
    from app.services import role_service

    require_permission(user, P.ACCESS_MANAGE)
    if person.id != user.user_id:
        role_service.ensure_can_manage_account(db, user, person.id)


def _decisions(db: Session, tenant_id: int, payload: HitobitoConnectionCreate, user: CurrentUser) -> dict[str, hitobito.Decision]:
    decisions: dict[str, hitobito.Decision] = {}
    seen_people: set[int] = set()
    for item in payload.decisions:
        user_id = None
        if item.action == "link":
            if item.participant_id is None:
                raise _fail("participant_required")
            person = public_id_service.get_by_public_id(db, AppUser, item.participant_id, tenant_id=tenant_id)
            if person is None:
                raise HTTPException(status_code=404, detail="Person nicht gefunden")
            if person.id in seen_people:
                raise _fail("duplicate_link")
            _ensure_may_link(db, user, person)
            seen_people.add(person.id)
            user_id = person.id
        decisions[item.external_id] = hitobito.Decision(item.action, user_id)
    return decisions


@router.post("/integrations/hitobito/connections", response_model=HitobitoSyncResult, status_code=status.HTTP_201_CREATED)
def create_hitobito_connection(payload: HitobitoConnectionCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Einrichten: Token (mit Zustimmung) verschlüsselt speichern, Auswahl prüfen, erster Abgleich
    mit den Entscheidungen aus der Vorschau."""
    tenant_id = _tenant(user)
    setup_service.ensure_dpa_accepted(db, tenant_id)
    _api_rate_limit(user, tenant_id)
    if not payload.consent:
        raise _fail("consent_required")
    token = _token(payload.token)
    selection = _selection(payload.selection)
    decisions = _decisions(db, tenant_id, payload, user)
    try:
        # Savepoint: scheitert der erste Abgleich, verschwindet die angefangene Verbindung samt Token
        with hitobito.savepoint(db):
            connection, result = hitobito.create(
                db, tenant_id=tenant_id, user=user, host=payload.host, token=token, selection=selection, decisions=decisions,
                display_name=payload.display_name, interval_minutes=payload.sync_interval_minutes,
            )
            if connection.status != "active":
                # Token beim ersten Abruf abgelehnt: nichts anlegen
                raise base_sync.SyncFailure("token_rejected", 400)
    except base_sync.SyncFailure as exc:
        # Der Savepoint ist schon zurückgerollt (keine Verbindung, kein Token)
        code = "token_rejected" if exc.code == "token_rejected_paused" else exc.code
        _raise_sync_failure(base_sync.SyncFailure(code, 400 if code == "token_rejected" else exc.status), exc)
    except (ProviderError, InvalidSourceData) as exc:
        _provider_failure(exc)
    _audit(db, user, "integration.connection_created", connection.id, auth_mode="token", token_stored=True,
           instance=instances.instance_key(connection.instance_host), **result.as_dict())
    _audit(db, user, "integration.token_saved", connection.id)
    db.commit()
    history.record(db, tenant_id=tenant_id, connection_id=connection.id, trigger="setup", counts=result.history_counts())
    return HitobitoSyncResult(connection=_read(db, connection, user), **result.history_counts(), **{
        key: value for key, value in result.as_dict().items() if key in ("linked", "exited", "pending", "conflicts", "errors")
    })


@router.patch("/integrations/hitobito/connections/{connection_id}", response_model=ConnectionRead)
def update_hitobito_connection(
    connection_id: uuid.UUID, payload: HitobitoConnectionUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Name, Intervall, Auswahl, Pausieren/Fortsetzen, Token ersetzen. Ein neuer Token wird sofort
    geprüft (Abgleich); eine neue Auswahl gilt ab dem nächsten Abgleich (sofort fällig)."""
    tenant_id = _tenant(user)
    connection = _load(db, tenant_id, connection_id, lock=True)
    changes: dict[str, object] = {}
    if payload.display_name is not None:
        name = " ".join(payload.display_name.split())[:200]
        if not name:
            raise _fail("name_required")
        connection.display_name = name
        changes["name"] = True
    if payload.sync_interval_minutes is not None:
        connection.sync_interval_minutes = hitobito.interval(payload.sync_interval_minutes)
        changes["interval"] = connection.sync_interval_minutes
    token = _token(payload.token) if payload.token is not None else None
    if payload.selection is not None or token is not None or payload.paused is False:
        # Neuer Token (sofortiger Abgleich), neue Auswahl oder Fortsetzen holen Personendaten:
        # erst nach angenommenem AVV. Umbenennen, Intervall und Pausieren bleiben möglich.
        setup_service.ensure_dpa_accepted(db, tenant_id)
    if payload.selection is not None or token is not None:
        _api_rate_limit(user, tenant_id)
    if payload.selection is not None:
        check_token = token or _stored_token(connection)
        if not check_token:
            raise _fail("token_required", status.HTTP_409_CONFLICT)
        selection = _selection(payload.selection)
        try:
            found, selection = hitobito.validate_selection(connection.instance_host, check_token, selection)
        except (ProviderError, InvalidSourceData, base_sync.SyncFailure) as exc:
            _provider_failure(exc)
        config = dict(connection.config or {})
        config.update(selection.as_config(
            layer_name=found.layer.name if found.layer else selection.layer_group_id, profile=found.profile,
            role_types_hash=str(config.get("role_types_hash") or ""),
        ))
        connection.config = config
        connection.next_sync_at = hitobito._now()
        changes["selection"] = {"groups": len(selection.group_ids), "role_types": len(selection.role_types)}
    if token is not None:
        if not payload.consent:
            raise _fail("consent_required")
        if not secrets.is_configured():
            raise _fail("secret_storage_unavailable", status.HTTP_409_CONFLICT)
        changes["token_replaced"] = True
    if payload.paused is not None:
        if payload.paused:
            connection.status, connection.paused_at, connection.next_sync_at = "paused", hitobito._now(), None
        elif connection.status == "paused":
            connection.status, connection.paused_at = "active", None
            # Fortsetzen: gleich beim nächsten Durchgang des Jobs abgleichen
            connection.next_sync_at = hitobito._now() if connection.secret_encrypted is not None else None
        changes["paused"] = payload.paused
    connection.updated_at = hitobito._now()
    ran = None
    if token is not None:
        # Neuer Token wird sofort geprüft; abgelehnt: Savepoint zurück, der alte Zustand bleibt
        try:
            with hitobito.savepoint(db):
                hitobito.replace_token(db, connection, user=user, token=token)
                ran = hitobito.run(db, connection, actor=user)
        except base_sync.SyncFailure as exc:
            db.expire(connection)
            history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="manual", error_code=exc.code)
            code = "token_rejected" if exc.code == "token_rejected_paused" else exc.code
            _raise_sync_failure(base_sync.SyncFailure(code, 400 if code == "token_rejected" else exc.status), exc)
    elif connection.status == "active" and connection.next_sync_at is None:
        hitobito.schedule_next(connection)
    _audit(db, user, "integration.connection_updated", connection.id, **changes)
    if token is not None:
        _audit(db, user, "integration.token_saved", connection.id)
    db.commit()
    if ran is not None:
        history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="manual", counts=ran.history_counts())
    return _read(db, connection, user)


def _person_ref(person: AppUser | None, tenant_id: int) -> HitobitoPersonRef | None:
    if person is None or person.tenant_id != tenant_id:
        return None
    return HitobitoPersonRef(id=person.public_id, display_name=person.display_name, has_login=person.login_enabled)


@router.get("/integrations/hitobito/connections/{connection_id}/conflicts", response_model=HitobitoConflictPage)
def list_hitobito_conflicts(
    connection_id: uuid.UUID,
    offset: int = Query(default=0, ge=0, le=100_000),
    limit: int = Query(default=50, ge=1, le=CONFLICT_PAGE_MAX),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Offene Entscheidungen (Feldkonflikte, Austritte/Wiedereintritte mit Login, Login-E-Mail,
    Zuordnungen). E-Mail-Werte nur mit participants.contacts."""
    tenant_id = _tenant(user)
    setup_service.ensure_dpa_accepted(db, tenant_id)
    connection = _load(db, tenant_id, connection_id)
    base = select(IntegrationConflict).where(IntegrationConflict.tenant_id == tenant_id, IntegrationConflict.connection_id == connection.id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(base.order_by(IntegrationConflict.created_at, IntegrationConflict.id).offset(offset).limit(limit)).all()
    show_contacts = user.can(P.PARTICIPANTS_CONTACTS)
    items = []
    for conflict in rows:
        link = db.get(IntegrationPersonLink, conflict.link_id)
        person = db.get(AppUser, link.app_user_id) if link is not None and link.app_user_id else None
        candidate = db.get(AppUser, conflict.candidate_user_id) if conflict.candidate_user_id else None
        hidden = conflict.field in ("email", "email_login") and not show_contacts
        pending = (link.pending_values or {}) if link is not None else {}
        items.append(HitobitoConflictRead(
            id=conflict.id, kind=conflict.kind, field=conflict.field, person=_person_ref(person, tenant_id),
            external_name=conflict.external_value if conflict.kind == "match" else None,
            hocx_value=None if hidden else conflict.hocx_value,
            external_value=None if hidden or conflict.kind == "match" else conflict.external_value,
            shared_email=bool(pending.get("shared_email")), candidate=_person_ref(candidate, tenant_id), created_at=conflict.created_at,
        ))
    return HitobitoConflictPage(items=items, total=int(total))


@router.post("/integrations/hitobito/connections/{connection_id}/conflicts/resolve", response_model=HitobitoResolveResult)
def resolve_hitobito_conflicts(
    connection_id: uuid.UUID, payload: HitobitoResolveRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Entscheidungen lösen (Mehrfachauswahl). Jede in einem Savepoint; eine gescheiterte hält die
    anderen nicht auf. Antwort mit Zählern und kuratierten Codes."""
    tenant_id = _tenant(user)
    setup_service.ensure_dpa_accepted(db, tenant_id)
    connection = _load(db, tenant_id, connection_id, lock=True)
    participant_id = None
    if payload.participant_id is not None:
        person = public_id_service.get_by_public_id(db, AppUser, payload.participant_id, tenant_id=tenant_id)
        if person is None:
            raise HTTPException(status_code=404, detail="Person nicht gefunden")
        if payload.action == "link":
            _ensure_may_link(db, user, person)
        participant_id = person.id
    if payload.action == "link" and (participant_id is None or len(payload.ids) != 1):
        raise _fail("participant_required")
    if payload.action == "keep":
        # Datenhoheit 1.12: «hocX behalten» gibt es nicht mehr
        raise _fail("invalid_action")
    if payload.action == "take" and db.scalar(select(IntegrationConflict.id).where(
        IntegrationConflict.tenant_id == tenant_id, IntegrationConflict.connection_id == connection.id,
        IntegrationConflict.id.in_(payload.ids),
        # auch alte Feldkonflikte zur E-Mail laufen über den Login-Adress-Weg (Security-Review I-1)
        or_(IntegrationConflict.kind == "email_login", IntegrationConflict.field == "email"),
    ).limit(1)) is not None:
        # Bestätigungslink an eine Login-Adresse aus hitobito = Änderung der Login-Adresse durch die
        # Verwaltung: frische Anmeldung wie in der Personenverwaltung (SEC-AUTH-010)
        from app.auth_security.step_up import ADMIN, require_recent_auth

        require_recent_auth(user, kind=ADMIN, action="user.update_access")
    resolved, failed, codes = 0, 0, []
    for conflict_id in dict.fromkeys(payload.ids):
        conflict = db.scalar(select(IntegrationConflict).where(
            IntegrationConflict.id == conflict_id, IntegrationConflict.tenant_id == tenant_id,
            IntegrationConflict.connection_id == connection.id,
        ))
        if conflict is None:
            failed += 1
            codes.append("not_found")
            continue
        try:
            with hitobito.savepoint(db):
                codes.append(hitobito.resolve(db, connection, conflict, action=payload.action, user=user, participant_id=participant_id))
            resolved += 1
        except base_sync.SyncFailure as exc:
            failed += 1
            codes.append(exc.code)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_403_FORBIDDEN:
                failed += 1
                codes.append("access_manage_required")
                continue
            raise
    _audit(db, user, "integration.conflicts_resolved", connection.id, resolve_action=payload.action, resolved=resolved, failed=failed)
    db.commit()
    return HitobitoResolveResult(resolved=resolved, failed=failed, codes=sorted(set(codes))[:20], connection=_read(db, connection, user))


def _settings_step_up(user: CurrentUser) -> None:
    # Verbindungseinstellungen, die Datenhoheit/Lesekreise steuern: frische starke Anmeldung.
    from app.auth_security.step_up import ADMIN, require_recent_auth

    require_recent_auth(user, kind=ADMIN, action="integration.settings")


@router.put("/integrations/hitobito/connections/{connection_id}/person-fields", response_model=ConnectionRead)
def update_hitobito_person_fields(
    connection_id: uuid.UUID, payload: HitobitoPersonFieldsUpdate, db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """P6 (1.18): welche Kontaktfelder die Verbindung übernimmt (ab Werk alle aus). Eingeschaltete
    Felder gehören danach hitobito (in hocX gesperrt); Ausschalten gibt sie frei, lässt die Werte
    stehen. Beim nächsten Abgleich werden eingeschaltete Felder übernommen."""
    tenant_id = _tenant(user)
    setup_service.ensure_dpa_accepted(db, tenant_id)
    connection = _load(db, tenant_id, connection_id, lock=True)
    _settings_step_up(user)
    config = dict(connection.config or {})
    config["person_fields"] = {
        "nickname": payload.nickname, "address": payload.address, "phone": payload.phone, "birthdate": payload.birthdate,
    }
    connection.config = config
    if connection.status == "active" and connection.secret_encrypted is not None and any(config["person_fields"].values()):
        connection.next_sync_at = hitobito._now()
    connection.updated_at = hitobito._now()
    _audit(db, user, "integration.person_fields_set", connection.id,
           fields=sorted(field for field, on in config["person_fields"].items() if on))
    db.commit()
    db.refresh(connection)
    return _read(db, connection, user)


@router.put("/integrations/hitobito/connections/{connection_id}/roles-to-function", response_model=ConnectionRead)
def update_hitobito_roles_to_function(
    connection_id: uuid.UUID, payload: HitobitoRolesToFunctionUpdate, db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """P6 (1.18): Rollen → Funktion ein-/ausschalten, Rollentypen zählen/ausschliessen/zusammenlegen.
    Ist die Funktions-Liste kreisgebunden, verlangt das Einschalten ``reading_circles.manage`` und die
    Bestätigung «Leserechte folgen dann hitobito». Ausschalten gibt die Einträge frei (Herkunft NULL),
    lässt sie aber stehen (kein stilles Löschen)."""
    import re

    from app.services import circle_source_service, list_columns, list_profile_service
    from app.services.connections.hitobito import roles_to_function

    type_re = re.compile(r"^[A-Z][A-Za-z0-9]*(::[A-Z][A-Za-z0-9]*){1,4}$")

    def _valid_type(value: object) -> bool:
        return isinstance(value, str) and len(value) <= 120 and bool(type_re.match(value))

    tenant_id = _tenant(user)
    setup_service.ensure_dpa_accepted(db, tenant_id)
    connection = _load(db, tenant_id, connection_id, lock=True)
    _settings_step_up(user)
    was_enabled = roles_to_function.is_enabled(connection)
    function_list = list_profile_service.function_list(db, tenant_id)
    if payload.enabled:
        # Rollen → Funktion braucht die Funktions-Liste mit einer Mehrpersonen-Spalte (Bezeichnung +
        # Verantwortliche). Eine ungeeignete (z. B. Ein-Personen-)Liste nicht stillschweigend zulassen.
        if function_list is None:
            function_list = list_profile_service.ensure_function_list(db, tenant_id)
        responsible = list_columns.responsible_column(function_list)
        if responsible is None or responsible.value_type != "participants" or list_columns.label_column(function_list) is None:
            raise _fail("function_list_unsuitable", status.HTTP_409_CONFLICT)
        if circle_source_service.is_list_bound(db, tenant_id, function_list.id):
            require_permission(user, P.READING_CIRCLES_MANAGE)
            if not payload.confirm_circle:
                raise _fail("circle_confirmation_required", status.HTTP_409_CONFLICT)
            circle_source_service.require_bound_list_proof(db, user, function_list)
    # include UND merge (Quell- und Zieltyp) sind Rollentypen; beide gegen das Muster prüfen und begrenzen.
    include = [role_type for role_type in payload.include if _valid_type(role_type)]
    merge = {key: value for key, value in payload.merge.items() if _valid_type(key) and _valid_type(value)}
    config = dict(connection.config or {})
    config["roles_to_function"] = {"enabled": payload.enabled, "include": include[:200], "merge": dict(list(merge.items())[:200])}
    connection.config = config
    freed = 0
    if was_enabled and not payload.enabled and function_list is not None:
        freed = roles_to_function.release_entries(db, connection, function_list)
    elif payload.enabled and connection.status == "active" and connection.secret_encrypted is not None:
        connection.next_sync_at = hitobito._now()
    connection.updated_at = hitobito._now()
    _audit(db, user, "integration.roles_to_function_set", connection.id,
           enabled=payload.enabled, include=len(include), merge=len(merge), freed=freed)
    db.commit()
    db.refresh(connection)
    return _read(db, connection, user)


@router.post("/integrations/hitobito/connections/{connection_id}/ignored/reset", response_model=ConnectionRead)
def reset_hitobito_ignored(connection_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Ignorierte wieder aufnehmen»: beim nächsten Abgleich (sofort fällig) wieder zuordnen."""
    tenant_id = _tenant(user)
    connection = _load(db, tenant_id, connection_id, lock=True)
    count = hitobito.reset_ignored(db, connection)
    if connection.status == "active" and connection.secret_encrypted is not None:
        connection.next_sync_at = hitobito._now()
    _audit(db, user, "integration.ignored_reset", connection.id, count=count)
    db.commit()
    return _read(db, connection, user)


# --- Verknüpfungen (Datenhoheit 1.12) -------------------------------------------------------------

LINK_PAGE_MAX = 200
MISSING_PAGE_MAX = 50


def _link_read(db: Session, link: IntegrationPersonLink, host: str, tenant_id: int, *, connection=None) -> HitobitoPersonLinkRead:
    person_id = link.app_user_id if link.state == "linked" else link.unlinked_user_id
    person = db.get(AppUser, person_id) if person_id else None
    extra: dict = {}
    if connection is not None:
        # «Fehlen im letzten Abruf»: wie und wann der Austritt übernommen wird
        waiting = db.scalar(select(func.count()).select_from(IntegrationConflict).where(
            IntegrationConflict.tenant_id == tenant_id, IntegrationConflict.link_id == link.id, IntegrationConflict.field == "left_at",
        ))
        if waiting:
            exit_status = "confirmation"
        elif connection.status == "active" and connection.next_sync_at is not None:
            exit_status = "next_sync"
        else:
            exit_status = "paused"
        extra = {
            "last_seen_on": link.last_seen_on, "missing_runs": int(link.missing_count or 0), "exit_status": exit_status,
            "exit_expected_at": connection.next_sync_at if exit_status == "next_sync" else None,
        }
    return HitobitoPersonLinkRead(
        id=link.id, state=link.state, external_id=link.external_id, person=_person_ref(person, tenant_id),
        url=ownership.person_url(host, link.external_id), updated_at=link.updated_at, **extra,
    )


@router.get("/integrations/hitobito/connections/{connection_id}/people", response_model=HitobitoPersonLinkPage)
def list_hitobito_people(
    connection_id: uuid.UUID,
    state: str = Query(default="linked", pattern="^(linked|ignored|missing)$"),
    offset: int = Query(default=0, ge=0, le=100_000),
    limit: int = Query(default=50, ge=1, le=LINK_PAGE_MAX),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Verknüpfte bzw. nicht übernommene (ignorierte) hitobito-Personen der Verbindung. Nur
    Anzeigename des Mitglieds und die hitobito-Nummer, keine Werte aus hitobito.

    ``missing`` (1.13): verknüpfte Personen, die im letzten Abruf fehlten und deren Austritt noch
    nicht übernommen ist - mit «zuletzt gesehen» und wann der Austritt übernommen wird."""
    tenant_id = _tenant(user)
    setup_service.ensure_dpa_accepted(db, tenant_id)
    connection = _load(db, tenant_id, connection_id)
    base = select(IntegrationPersonLink).where(
        IntegrationPersonLink.tenant_id == tenant_id, IntegrationPersonLink.connection_id == connection.id,
        IntegrationPersonLink.state == ("linked" if state == "missing" else state),
    )
    if state == "missing":
        base = base.join(AppUser, (AppUser.id == IntegrationPersonLink.app_user_id) & (AppUser.tenant_id == tenant_id)).where(
            IntegrationPersonLink.missing_count > 0, AppUser.left_at.is_(None),
        )
        total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
        # Je Zeile zwei Einzelabfragen (_link_read): Seite auf MISSING_PAGE_MAX begrenzt (Security-Review)
        rows = db.scalars(base.order_by(AppUser.display_name, IntegrationPersonLink.id).offset(offset).limit(min(limit, MISSING_PAGE_MAX))).all()
        return HitobitoPersonLinkPage(
            items=[_link_read(db, link, connection.instance_host, tenant_id, connection=connection) for link in rows], total=int(total),
        )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    if state == "linked":
        ordered = base.outerjoin(AppUser, (AppUser.id == IntegrationPersonLink.app_user_id) & (AppUser.tenant_id == tenant_id)).order_by(
            AppUser.display_name, IntegrationPersonLink.id,
        )
    else:
        ordered = base.order_by(IntegrationPersonLink.updated_at.desc(), IntegrationPersonLink.id)
    rows = db.scalars(ordered.offset(offset).limit(limit)).all()
    return HitobitoPersonLinkPage(
        items=[_link_read(db, link, connection.instance_host, tenant_id) for link in rows], total=int(total),
    )


def _load_link(db: Session, tenant_id: int, connection, link_id: uuid.UUID) -> IntegrationPersonLink:
    link = db.scalar(select(IntegrationPersonLink).where(
        IntegrationPersonLink.id == link_id, IntegrationPersonLink.tenant_id == tenant_id,
        IntegrationPersonLink.connection_id == connection.id,
    ).with_for_update())
    if link is None:
        raise HTTPException(status_code=404, detail="Verknüpfung nicht gefunden")
    return link


@router.post("/integrations/hitobito/connections/{connection_id}/people/{link_id}/unlink", response_model=HitobitoLinkActionResult)
def unlink_hitobito_link(
    connection_id: uuid.UUID, link_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """«Verknüpfung mit hitobito aufheben»: das Mitglied bleibt mit seinen Werten, die Felder sind
    wieder frei; die hitobito-Person wird nicht neu verknüpft oder angelegt (ignoriert)."""
    tenant_id = _tenant(user)
    connection = _load(db, tenant_id, connection_id, lock=True)
    link = _load_link(db, tenant_id, connection, link_id)
    if link.state != "linked":
        raise _fail("invalid_action")
    person = db.get(AppUser, link.app_user_id) if link.app_user_id else None
    person = person if person is not None and person.tenant_id == tenant_id else None
    hitobito.unlink_link(db, link, person)
    _audit(db, user, "integration.person_unlinked", connection.id, participant_id=str(person.public_id) if person else None)
    db.commit()
    return HitobitoLinkActionResult(result="unlinked", connection=_read(db, connection, user))


@router.post("/integrations/hitobito/connections/{connection_id}/people/{link_id}/relink", response_model=HitobitoLinkActionResult)
def relink_hitobito_link(
    connection_id: uuid.UUID, link_id: uuid.UUID, payload: HitobitoRelinkRequest, db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Ignorierte hitobito-Person wieder verknüpfen (mit einem bestehenden Mitglied) oder beim
    nächsten Abgleich neu zuordnen bzw. anlegen. Wieder verknüpft sind die Felder sofort gesperrt."""
    tenant_id = _tenant(user)
    setup_service.ensure_dpa_accepted(db, tenant_id)
    connection = _load(db, tenant_id, connection_id, lock=True)
    link = _load_link(db, tenant_id, connection, link_id)
    person = None
    if payload.action == "link":
        if payload.participant_id is None:
            raise _fail("participant_required")
        person = public_id_service.get_by_public_id(db, AppUser, payload.participant_id, tenant_id=tenant_id)
        if person is None:
            raise HTTPException(status_code=404, detail="Person nicht gefunden")
        _ensure_may_link(db, user, person)
    try:
        result = hitobito.relink(db, connection, link, action=payload.action, person=person)
    except base_sync.SyncFailure as exc:
        _raise_sync_failure(exc)
    _audit(db, user, "integration.person_relinked", connection.id, relink_action=payload.action,
           participant_id=str(person.public_id) if person else None)
    db.commit()
    return HitobitoLinkActionResult(result=result, connection=_read(db, connection, user))


@router.post("/integrations/hitobito/people/{participant_id}/unlink", response_model=HitobitoLinkActionResult)
def unlink_hitobito_person(participant_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Verknüpfung mit hitobito aufheben» auf der Personenseite (Rechte wie die Verbindungsverwaltung)."""
    tenant_id = _tenant(user)
    person = public_id_service.get_by_public_id(db, AppUser, participant_id, tenant_id=tenant_id)
    if person is None:
        raise HTTPException(status_code=404, detail="Person nicht gefunden")
    link = hitobito.link_for_person(db, tenant_id, person.id, lock=True)
    if link is None:
        raise HTTPException(status_code=404, detail="Verknüpfung nicht gefunden")
    hitobito.unlink_link(db, link, person)
    _audit(db, user, "integration.person_unlinked", link.connection_id, participant_id=str(person.public_id))
    db.commit()
    return HitobitoLinkActionResult(result="unlinked")
