"""Zeiterfassung (1.19 P6): Tätigkeiten, Sätze, Zeiteinträge, Freigabe, Monatssperre, Auswertung und
verschlüsselter Export - nur API, die Oberfläche folgt mit P7.

Rechte: ``time.track`` (eigene Zeit), ``time.approve`` (Freigabe in eigenen Projekten, Erfassung für Personen
ohne Login), ``time.read_all`` (alle Zeiten sichtbarer Projekte, MFA), ``time.manage`` (Einrichtung, MFA);
Feature ``time_tracking`` (Lesen ``write=False``). Rechte werden vor dem Laden geprüft; fremde, unbekannte und
nicht sichtbare IDs ergeben dieselbe 404 (kein Orakel). Sicht und Satz-Sichtbarkeit: ``time_service.EntryAccess``.
"""
from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_feature, require_permission
from app.models import AppUser
from app.models.project_entities import Project
from app.models.time_entities import ActivityRate, ActivityType, TimeEntry
from app.schemas import time_tracking as sch
from app.services import public_id_service, time_service as svc
from app.services.audit_service import AuditService

router = APIRouter()

_NOT_FOUND = "Time entry not found"
_ACTIVITY_NOT_FOUND = "Activity not found"


def _read_access(user: CurrentUser) -> None:
    require_any_permission(user, P.TIME_TRACK, P.TIME_APPROVE, P.TIME_READ_ALL, P.TIME_MANAGE)
    require_feature(user, F.TIME_TRACKING, write=False)


def _entry_write_access(user: CurrentUser) -> None:
    require_any_permission(user, P.TIME_TRACK, P.TIME_APPROVE)
    require_feature(user, F.TIME_TRACKING)


def _approve_access(user: CurrentUser) -> None:
    require_permission(user, P.TIME_APPROVE)
    require_feature(user, F.TIME_TRACKING)


def _manage_access(user: CurrentUser) -> None:
    require_permission(user, P.TIME_MANAGE)
    require_feature(user, F.TIME_TRACKING)


def _error(exc: svc.TimeError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail())


_DB_REJECT_CODES = ("HX006", "HX001")


def _db_code(exc: DBAPIError) -> str | None:
    return getattr(getattr(exc, "orig", None), "sqlstate", None)


def _db_error(exc: SQLAlchemyError, message: str) -> HTTPException:
    """Ablehnung der Datenbank als 409. Die Trigger aus Migration 2450 (HX006) greifen nur, wenn ein Weg die Sperre
    des Dienstes umgeht bzw. ein Rennen verliert: dieselbe Meldung wie die Prüfung im Dienst statt 500 (Review N1)."""
    text = str(getattr(exc, "orig", exc))
    if "time_project_ended" in text:
        return _error(svc.TimeError("project_not_open", field="project_id", status=409))
    return HTTPException(status_code=409, detail={"code": "time_db_conflict", "message": message})


def _commit(db: Session, message: str) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc, message) from exc


def _atomic(db: Session, action, message: str = "Time entry could not be saved"):
    """Dienstaufruf im Savepoint: ein Fachfehler mitten in einer Sammelaktion lässt nichts halb geändert zurück
    (kein ``db.rollback()`` der ganzen Sitzung)."""
    savepoint = db.begin_nested()
    try:
        result = action()
    except svc.TimeError as exc:
        savepoint.rollback()
        raise _error(exc) from exc
    except DBAPIError as exc:
        # Nur fachliche Ablehnungen der Datenbank (Trigger HX006/HX001 beim Flush im Dienst) als 409; alles andere
        # bleibt ein echter Fehler (500, Fehlerprotokoll)
        savepoint.rollback()
        if _db_code(exc) in _DB_REJECT_CODES:
            raise _db_error(exc, message) from exc
        raise
    savepoint.commit()
    return result


def _internal(db: Session, user: CurrentUser, model, public_id: uuid.UUID | None) -> int | None:
    """Filter-ID auflösen; fremd/unbekannt filtert auf nichts (-1) statt zu verraten, dass es sie gibt."""
    if public_id is None:
        return None
    row = public_id_service.get_by_public_id(db, model, public_id, tenant_id=user.current_tenant_id)
    return row.id if row is not None else -1


def _sees_base_rates(user: CurrentUser) -> bool:
    """Grundsätze nur für Einrichtung und «Alle Zeiten ansehen» (Freigebende sehen Sätze an den Einträgen ihrer
    Projekte, Security-Review P6 L3)."""
    return user.can(P.TIME_MANAGE) or user.can(P.TIME_READ_ALL)


# ── Einstellungen ────────────────────────────────────────────────────────


@router.get("/time/settings", response_model=sch.TimeSettingsRead)
def get_time_settings(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _read_access(user)
    return _settings_read(svc.settings_for(db, user.current_tenant_id))


def _settings_read(row) -> sch.TimeSettingsRead:
    return sch.TimeSettingsRead(rounding_unit=row.rounding_unit, text_required=bool(row.text_required),
                                week_reminder=bool(row.week_reminder), lock_version=row.lock_version)


@router.put("/time/settings", response_model=sch.TimeSettingsRead)
def update_time_settings(payload: sch.TimeSettingsUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Rundungseinheit (15 oder 6 Minuten, Entscheid 2; wirkt nur auf neu gespeicherte Einträge), «Text ist Pflicht»
    und Wochen-Erinnerung (Montag 07:00 für die Vorwoche). Nur übergebene Felder."""
    _manage_access(user)
    try:
        row = svc.update_settings(db, user, lock_version=payload.lock_version, rounding_unit=payload.rounding_unit,
                                  text_required=payload.text_required, week_reminder=payload.week_reminder)
    except svc.TimeError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Settings could not be saved")
    return _settings_read(row)


# ── Tätigkeiten und Sätze ────────────────────────────────────────────────


def _accounts(db: Session, tenant_id: int, rows) -> dict[int, sch.ActivityAccountRead]:
    """Ertragskonten der Tätigkeiten (Nummer, Name, Buch) - mandantenscharf."""
    from app.models.entities import FinanceBook, LedgerAccount

    ids = {row.income_account_id for row in rows if row.income_account_id is not None}
    if not ids:
        return {}
    result = {}
    for account, book_public_id in db.execute(select(LedgerAccount, FinanceBook.public_id).outerjoin(
            FinanceBook, FinanceBook.id == LedgerAccount.book_id).where(LedgerAccount.tenant_id == tenant_id, LedgerAccount.id.in_(ids))):
        result[account.id] = sch.ActivityAccountRead(id=account.public_id, number=account.number, name=account.name,
                                                     book_id=book_public_id)
    return result


def _activity_read(row: ActivityType, *, with_rate: bool, accounts: dict | None = None) -> sch.ActivityRead:
    account = (accounts or {}).get(row.income_account_id) if with_rate and row.income_account_id is not None else None
    return sch.ActivityRead(id=row.public_id, name=row.name, billable_default=row.billable_default,
                            rate_rappen=row.rate_rappen if with_rate else None, income_account=account,
                            has_income_account=with_rate and row.income_account_id is not None, sort_index=row.sort_index,
                            archived_at=row.archived_at, lock_version=row.lock_version)


def _account_write_access(user: CurrentUser, changes: dict) -> None:
    """Ertragskonto wählen verlangt zusätzlich «Finanzen verwalten» (bestimmt, auf welches Konto Erträge gebucht
    werden; Entscheid K3 28.12.2026). Sehen bleibt beim Leserecht Finanzen, Satz und Name bei «Zeiterfassung
    einrichten»; die Oberfläche sendet das Feld nur mit diesem Recht."""
    if "income_account_id" in changes:
        require_permission(user, P.FINANCES_MANAGE)
        # wie jede Finanz-Schreibroute: schreibgeschütztes/abgelaufenes Finanz-Abo sperrt die Kontowahl
        require_feature(user, F.FINANCE, write=True)


def _activity_or_404(db: Session, user: CurrentUser, activity_id: uuid.UUID) -> ActivityType:
    row = svc.get_activity(db, user.current_tenant_id, activity_id)
    if row is None:
        raise HTTPException(status_code=404, detail=_ACTIVITY_NOT_FOUND)
    return row


@router.get("/time/activities", response_model=list[sch.ActivityRead])
def list_activities(include_archived: bool = Query(default=False), db: Session = Depends(get_db),
                    user: CurrentUser = Depends(get_current_user)):
    """Tätigkeiten; den Grundsatz sehen nur «Alle Zeiten ansehen» und die Einrichtung."""
    _read_access(user)
    with_rate = _sees_base_rates(user)
    rows = svc.list_activities(db, user.current_tenant_id, include_archived=include_archived)
    # Konto (Nummer, Name, Buch) nur mit Leserecht Finanzen - sonst nur «Konto hinterlegt» ohne Einzelheiten
    accounts = _accounts(db, user.current_tenant_id, rows) if with_rate and user.can(P.FINANCES_READ) else {}
    return [_activity_read(row, with_rate=with_rate, accounts=accounts) for row in rows]


@router.post("/time/activities", response_model=sch.ActivityRead, status_code=201)
def create_activity(payload: sch.ActivityCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    _account_write_access(user, payload.changes())
    try:
        row = svc.create_activity(db, user, payload.changes())
    except svc.TimeError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Activity could not be saved")
    db.refresh(row)
    return _activity_read(row, with_rate=True, accounts=_accounts(db, user.current_tenant_id, [row]) if user.can(P.FINANCES_READ) else {})


@router.put("/time/activities/{activity_id}", response_model=sch.ActivityRead)
def update_activity(activity_id: uuid.UUID, payload: sch.ActivityUpdate, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    _account_write_access(user, payload.changes())
    row = _activity_or_404(db, user, activity_id)
    _atomic(db, lambda: svc.update_activity(db, user, row, values=payload.changes(), lock_version=payload.lock_version))
    _commit(db, "Activity could not be saved")
    db.refresh(row)
    return _activity_read(row, with_rate=True, accounts=_accounts(db, user.current_tenant_id, [row]) if user.can(P.FINANCES_READ) else {})


@router.post("/time/activities/{activity_id}/archive", response_model=sch.ActivityRead)
def archive_activity(activity_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    row = _activity_or_404(db, user, activity_id)
    svc.set_activity_archived(db, user, row, True)
    _commit(db, "Activity could not be archived")
    db.refresh(row)
    return _activity_read(row, with_rate=True)


@router.post("/time/activities/{activity_id}/restore", response_model=sch.ActivityRead)
def restore_activity(activity_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    row = _activity_or_404(db, user, activity_id)
    svc.set_activity_archived(db, user, row, False)
    _commit(db, "Activity could not be restored")
    db.refresh(row)
    return _activity_read(row, with_rate=True)


@router.delete("/time/activities/{activity_id}", status_code=204)
def delete_activity(activity_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Nur ohne Zeiteinträge (sonst archivieren)."""
    _manage_access(user)
    row = _activity_or_404(db, user, activity_id)
    try:
        svc.delete_activity(db, user, row)
    except svc.TimeError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Activity could not be deleted")
    return Response(status_code=204)


def _rate_read(db: Session, row: ActivityRate) -> sch.RateRead:
    from app.models.partner_entities import BusinessPartner

    project_public = public_id_service.resolve_public_id(db, Project, row.project_id) if row.project_id else None
    partner_public = public_id_service.resolve_public_id(db, BusinessPartner, row.partner_id) if row.partner_id else None
    scope = "project" if row.project_id else "partner" if row.partner_id else "base"
    return sch.RateRead(id=row.public_id, valid_from=row.valid_from, rate_rappen=row.rate_rappen, scope=scope,
                        project_id=project_public, partner_id=partner_public)


@router.get("/time/activities/{activity_id}/rates", response_model=list[sch.RateRead])
def list_rates(activity_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Satz-Historie und Übersteuerungen (nur Einrichtung). Übersteuerungen für nicht sichtbare Projekte bzw.
    ohne Partner-Recht erscheinen nicht."""
    _manage_access(user)
    from app.services import project_service

    activity = _activity_or_404(db, user, activity_id)
    scope = project_service.scope_for(db, user)
    see_partners = user.can(P.PARTNERS_READ) and user.has_feature(F.BUSINESS_PARTNERS, write=False)
    rows = []
    for row in svc.list_rates(db, activity):
        if row.project_id is not None and not scope.allows(db.get(Project, row.project_id)):
            continue
        if row.partner_id is not None and not see_partners:
            continue
        rows.append(_rate_read(db, row))
    return rows


@router.post("/time/activities/{activity_id}/rates", response_model=sch.RateRead, status_code=201)
def create_rate(activity_id: uuid.UUID, payload: sch.RateCreate, db: Session = Depends(get_db),
                user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    activity = _activity_or_404(db, user, activity_id)
    try:
        row = svc.create_rate(db, user, activity, valid_from=payload.valid_from, rate_rappen=payload.rate_rappen,
                              project_public_id=payload.project_id, partner_public_id=payload.partner_id)
    except svc.TimeError as exc:
        # Geprüft vor jedem Schreiben bzw. im Savepoint zurückgerollt
        raise _error(exc) from exc
    _commit(db, "Rate could not be saved")
    db.refresh(row)
    return _rate_read(db, row)


@router.delete("/time/activities/{activity_id}/rates/{rate_id}", status_code=204)
def delete_rate(activity_id: uuid.UUID, rate_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    activity = _activity_or_404(db, user, activity_id)
    row = public_id_service.get_by_public_id(db, ActivityRate, rate_id, tenant_id=user.current_tenant_id)
    if row is None or row.activity_type_id != activity.id:
        raise HTTPException(status_code=404, detail="Rate not found")
    if row.project_id is not None:
        from app.services import project_service

        if not project_service.scope_for(db, user).allows(db.get(Project, row.project_id)):
            raise HTTPException(status_code=404, detail="Rate not found")
    if row.partner_id is not None and not (user.can(P.PARTNERS_READ) and user.has_feature(F.BUSINESS_PARTNERS, write=False)):
        # Wie die Liste: Partner-Übersteuerungen nur mit Partner-Recht (Security-Review P6 L6)
        raise HTTPException(status_code=404, detail="Rate not found")
    svc.delete_rate(db, user, row)
    _commit(db, "Rate could not be deleted")
    return Response(status_code=204)


# ── Zeiteinträge ─────────────────────────────────────────────────────────


def _entry_read(db: Session, entry: TimeEntry, access: svc.EntryAccess, projects: dict | None = None,
                activities: dict | None = None) -> sch.EntryRead:
    project = (projects or {}).get(entry.project_id) or db.get(Project, entry.project_id)
    activity = (activities or {}).get(entry.activity_type_id) or db.get(ActivityType, entry.activity_type_id)
    amounts = access.sees_amounts(project)
    able = svc.abilities(access, entry, project)
    person_public = public_id_service.resolve_public_id(db, AppUser, entry.person_user_id) if entry.person_user_id else None
    return sch.EntryRead(
        id=entry.public_id, person=sch.Ref(id=person_public, name=entry.person_name),
        entered_by_other=entry.entered_by is not None and entry.entered_by != entry.person_user_id,
        project=sch.ProjectRef(id=project.public_id, number=project.number, title=project.title)
        if project is not None and access.scope.allows(project) else None,
        activity=sch.Ref(id=activity.public_id, name=activity.name) if activity else None,
        work_date=entry.work_date, start_time=entry.start_time, end_time=entry.end_time, break_minutes=entry.break_minutes,
        minutes=entry.minutes, rounded_minutes=entry.rounded_minutes, rounding_unit=entry.rounding_unit, billable=entry.billable,
        description=entry.description, status=entry.status, reject_reason=entry.reject_reason, submitted_at=entry.submitted_at,
        decided_at=entry.decided_at, corrected_at=entry.corrected_at, correction_reason=entry.correction_reason,
        rate_rappen=entry.rate_rappen if amounts else None,
        lock_version=entry.lock_version,
        can_edit=able.can_edit, can_decide=able.can_decide, can_correct=able.can_correct,
    )


def _entry_or_404(db: Session, user: CurrentUser, entry_id: uuid.UUID, access: svc.EntryAccess) -> TimeEntry:
    entry = svc.get_visible_entry(db, user, entry_id, access)
    if entry is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return entry


def _filter(db: Session, user: CurrentUser, *, date_from, date_to, project_id, person_id, status, mine=False) -> svc.EntryFilter:
    if date_from is not None and date_to is not None and date_to < date_from:
        raise HTTPException(status_code=422, detail={"code": "time_end_before_start", "message": "Ungültige Angabe"})
    return svc.EntryFilter(
        date_from=date_from, date_to=date_to, project_id=_internal(db, user, Project, project_id),
        person_id=_internal(db, user, AppUser, person_id), statuses=tuple(dict.fromkeys(status or ())), mine=mine,
    )


_STATUS_PATTERN = "^(draft|submitted|approved|rejected|billed)$"


@router.get("/time/entries", response_model=sch.EntryListResponse)
def list_entries(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    project_id: uuid.UUID | None = Query(default=None),
    person_id: uuid.UUID | None = Query(default=None),
    status: list[str] | None = Query(default=None, max_length=5),
    mine: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=svc.LIST_LIMIT_MAX),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Sichtbare Zeiteinträge (eigene, selbst erfasste, eigene Projekte als Leitung, mit «Alle Zeiten» alle)."""
    _read_access(user)
    flt = _filter(db, user, date_from=date_from, date_to=date_to, project_id=project_id, person_id=person_id, status=status, mine=mine)
    try:
        page = svc.list_entries(db, user, flt, limit=limit, offset=offset)
    except svc.TimeError as exc:
        raise _error(exc) from exc
    return sch.EntryListResponse(total=page.total, items=[_entry_read(db, row, page.access, page.projects, page.activities) for row in page.items])


@router.get("/time/entries/{entry_id}", response_model=sch.EntryRead)
def get_entry(entry_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _read_access(user)
    access = svc.access_for(db, user)
    return _entry_read(db, _entry_or_404(db, user, entry_id, access), access)


@router.post("/time/entries", response_model=sch.EntryRead, status_code=201)
def create_entry(payload: sch.EntryCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Zeit erfassen (Entwurf). Mit ``person_id`` für eine Person ohne Login - nur als Leitung des Projekts."""
    _entry_write_access(user)
    entry = _atomic(db, lambda: svc.create_entry(db, user, payload.changes()))
    _commit(db, "Time entry could not be saved")
    db.refresh(entry)
    return _entry_read(db, entry, svc.access_for(db, user))


@router.put("/time/entries/{entry_id}", response_model=sch.EntryRead)
def update_entry(entry_id: uuid.UUID, payload: sch.EntryUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _entry_write_access(user)
    access = svc.access_for(db, user)
    entry = _entry_or_404(db, user, entry_id, access)
    _atomic(db, lambda: svc.update_entry(db, user, entry, values=payload.changes(), lock_version=payload.lock_version))
    _commit(db, "Time entry could not be saved")
    db.refresh(entry)
    return _entry_read(db, entry, access)


@router.delete("/time/entries/{entry_id}", status_code=204)
def delete_entry(entry_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _entry_write_access(user)
    entry = _entry_or_404(db, user, entry_id, svc.access_for(db, user))
    try:
        svc.delete_entry(db, user, entry)
    except svc.TimeError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Time entry could not be deleted")
    return Response(status_code=204)


def _batch(db: Session, action, message: str):
    result = _atomic(db, action, message)
    _commit(db, message)
    return result


@router.post("/time/entries/submit", response_model=sch.BatchResult)
def submit_entries(payload: sch.BatchRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Einreichen (alles oder nichts). Projektart ohne «Freigabe nötig»: direkt freigegeben."""
    _entry_write_access(user)
    counts = _batch(db, lambda: svc.submit(db, user, payload.entry_ids), "Time entries could not be submitted")
    return sch.BatchResult(count=sum(counts.values()), **counts)


@router.post("/time/entries/withdraw", response_model=sch.BatchResult)
def withdraw_entries(payload: sch.BatchRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _entry_write_access(user)
    return sch.BatchResult(count=_batch(db, lambda: svc.withdraw(db, user, payload.entry_ids), "Time entries could not be withdrawn"))


@router.post("/time/entries/approve", response_model=sch.BatchResult)
def approve_entries(payload: sch.BatchRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Freigeben - nur als Leitung/Stellvertretung des Projekts, nie die eigene oder selbst erfasste Zeit."""
    _approve_access(user)
    return sch.BatchResult(count=_batch(db, lambda: svc.decide(db, user, payload.entry_ids, approve=True), "Time entries could not be approved"))


@router.post("/time/entries/reject", response_model=sch.BatchResult)
def reject_entries(payload: sch.RejectRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Zurückweisen mit Begründung (Pflicht)."""
    _approve_access(user)
    return sch.BatchResult(count=_batch(
        db, lambda: svc.decide(db, user, payload.entry_ids, approve=False, reason=payload.reason), "Time entries could not be rejected"))


@router.post("/time/entries/{entry_id}/correct", response_model=sch.EntryRead)
def correct_entry(entry_id: uuid.UUID, payload: sch.EntryCorrect, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(get_current_user)):
    """Freigegebenen Eintrag mit Begründung korrigieren (Freigebende des Projekts)."""
    _approve_access(user)
    access = svc.access_for(db, user)
    entry = _entry_or_404(db, user, entry_id, access)
    _atomic(db, lambda: svc.correct(db, user, entry, values=payload.changes(), reason=payload.reason, lock_version=payload.lock_version))
    _commit(db, "Time entry could not be corrected")
    db.refresh(entry)
    return _entry_read(db, entry, access)


# ── Auswertung und Export ────────────────────────────────────────────────


def _group_key(report: svc.Report, group_by: str, key) -> sch.Ref | sch.ProjectRef | None:
    if group_by == "project":
        project = report.projects.get(key)
        # Eigene Zeit auf einem nicht mehr sichtbaren Projekt: Minuten ja, Titel nein (kein zweiter Sichtweg)
        visible = project is not None and report.scope.allows(project)
        return sch.ProjectRef(id=project.public_id, number=project.number, title=project.title) if visible else None
    if group_by == "activity":
        activity = report.activities.get(key)
        return sch.Ref(id=activity.public_id, name=activity.name) if activity else None
    person_id, name = report.people.get(key, (None, ""))
    return sch.Ref(id=person_id, name=name)


@router.get("/time/report", response_model=sch.ReportResponse)
def time_report(
    group_by: sch.GroupBy = Query(default="project"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    project_id: uuid.UUID | None = Query(default=None),
    person_id: uuid.UUID | None = Query(default=None),
    status: list[str] | None = Query(default=None, max_length=5),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Summen je Projekt, Person oder Tätigkeit über die sichtbaren Einträge (gerundete Minuten). Betrag nach
    ``time_math`` (je Position Projekt × Tätigkeit × Satz kaufmännisch auf den Rappen) - nur, wenn die Person für
    alle einbezogenen Projekte Sätze sehen darf. Standard: alles ausser Zurückgewiesenem. Für Entwürfe und
    eingereichte Einträge ist der Satz vorläufig (er wird beim Freigeben endgültig bestimmt). Einen Betrag je
    Eintrag gibt es bewusst nicht: Beträge entstehen nur je Position, sonst wiche die Summe einzeln gerundeter
    Einträge von Auswertung und Rechnung ab."""
    _read_access(user)
    flt = _filter(db, user, date_from=date_from, date_to=date_to, project_id=project_id, person_id=person_id, status=status)
    try:
        result = svc.report(db, user, flt, group_by)
    except svc.TimeError as exc:
        raise _error(exc) from exc
    amounts = result.amounts_visible
    summary = result.summary
    return sch.ReportResponse(
        group_by=group_by, minutes=summary.minutes, billable_minutes=summary.billable_minutes, entries=summary.entries,
        amount_rappen=summary.amount_rappen if amounts else None,
        groups=[sch.ReportGroup(key=_group_key(result, group_by, group.key), minutes=group.minutes,
                                billable_minutes=group.billable_minutes, entries=group.entries,
                                amount_rappen=group.amount_rappen if amounts else None) for group in summary.groups],
    )


@router.post("/time/export")
def export_entries(payload: sch.ExportRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """CSV/Excel der sichtbaren Einträge - immer verschlüsselt (SECURITY-RULES 4.4, Personendaten): AES-ZIP mit
    CSV oder Excel mit Passwort. Nur Freigebende und «Alle Zeiten ansehen»; ohne Inhalt auditiert."""
    require_any_permission(user, P.TIME_APPROVE, P.TIME_READ_ALL)
    require_feature(user, F.TIME_TRACKING, write=False)
    from app.documents import exports as extra_formats
    from app.documents.strings import normalize_language, strings_for
    from app.services.data_export.archive import encrypt_single

    flt = _filter(db, user, date_from=payload.date_from, date_to=payload.date_to, project_id=payload.project_id,
                  person_id=payload.person_id, status=payload.status)
    strings = strings_for(normalize_language(user.preferred_language))
    try:
        table, amounts = svc.export_rows(db, user, flt, strings)
    except svc.TimeError as exc:
        raise _error(exc) from exc
    sheet = strings.get("timeExport.sheet", "Zeit")
    base = "".join(ch for ch in strings.get("timeExport.file", "zeiterfassung") if ch.isascii() and (ch.isalnum() or ch in "-_")) or "time"
    as_excel = payload.format == "xlsx" or payload.encryption == "excel"
    content = extra_formats.to_xlsx([(sheet, table)]) if as_excel else extra_formats.to_csv([(sheet, table)])
    try:
        if payload.encryption == "zip":
            content = encrypt_single(f"{base}.{'xlsx' if as_excel else 'csv'}", content, payload.password)
            filename, media_type = f"{base}.zip", "application/zip"
        else:
            content = extra_formats.encrypt_xlsx(content, payload.password)
            filename, media_type = f"{base}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "time_password_invalid", "message": "Ungültige Angabe"}) from exc
    AuditService().log(db, action="time_entry.exported", actor=user, tenant_id=user.current_tenant_id,
                       details={"rows": len(table) - 1, "encrypted": True, "encryption": payload.encryption, "amounts": amounts},
                       commit=False)
    _commit(db, "Export could not be logged")
    return Response(content=content, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.get("/time/suggestions", response_model=list[sch.SuggestionRead])
def time_suggestions(date_from: date = Query(), date_to: date = Query(), db: Session = Depends(get_db),
                     user: CurrentUser = Depends(get_current_user)):
    """Termine eines Projekts im Zeitraum (höchstens 31 Tage), an denen die Person beteiligt war und die sich als Zeit
    übernehmen lassen (Brief 74). Nur lesen: übernommen wird über POST /time/entries als Entwurf."""
    _entry_write_access(user)
    try:
        rows = svc.suggestions(db, user, date_from, date_to)
    except svc.TimeError as exc:
        raise _error(exc) from exc
    return [sch.SuggestionRead(event_id=row.event.public_id, title=row.event.title, work_date=row.event.event_date,
                               start_time=row.event.start_time, end_time=row.event.end_time, minutes=row.minutes,
                               project=sch.ProjectRef(id=row.project.public_id, number=row.project.number, title=row.project.title))
            for row in rows]


@router.post("/time/timesheet.pdf")
def timesheet_report_pdf(payload: sch.TimesheetRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Stundennachweis als PDF (Brief 77) über die sichtbaren Einträge (dieselbe Sicht wie Liste und Auswertung:
    eigene Zeit, als Leitung die eigenen Projekte, mit «Alle Zeiten ansehen» alle sichtbaren). Enthält Namen und
    Tätigkeitstexte, verlässt den Server darum nur verschlüsselt (SECURITY-RULES 4.4: AES-ZIP mit Passwort, wie der
    CSV-Export). Keine Sätze, keine Beträge, Projekttitel und Kunde nur sichtbarer Projekte. Gedrosselt (Typst),
    ohne Inhalt auditiert."""
    _read_access(user)
    from app.services.data_export.archive import encrypt_single

    enforce_rate_limit(f"time_timesheet:{user.user_id}", limit=20, period_seconds=600)
    from app.documents import timesheet_pdf as pdf_module
    from app.documents.strings import normalize_language
    from app.models import Tenant
    from app.models.partner_entities import BusinessPartner

    if (payload.date_to - payload.date_from).days > 366:
        raise HTTPException(status_code=422, detail={"code": "time_out_of_range", "message": "Ungültige Angabe"})
    flt = _filter(db, user, date_from=payload.date_from, date_to=payload.date_to, project_id=payload.project_id,
                  person_id=payload.person_id, status=payload.status, mine=payload.mine)
    try:
        entries, projects, activities, access = svc.timesheet_entries(db, user, flt)
    except svc.TimeError as exc:
        raise _error(exc) from exc
    visible = {pid for pid, project in projects.items() if access.scope.allows(project)}
    project = projects.get(flt.project_id) if flt.project_id and flt.project_id > 0 else None
    project_label = f"{project.number} · {project.title}" if project is not None and project.id in visible else None
    customer = None
    if project is not None and project.id in visible and project.partner_id and user.can(P.PARTNERS_READ) and user.has_feature(F.BUSINESS_PARTNERS, write=False):
        from app.services import business_partner_service

        partner = db.get(BusinessPartner, project.partner_id)
        if partner is not None and partner.tenant_id == user.current_tenant_id:
            members = business_partner_service.member_names(db, user.current_tenant_id, {partner.member_user_id} if partner.member_user_id else set())
            customer = business_partner_service.display_name(partner, members.get(partner.member_user_id)) or None
    people = {row.person_name for row in entries}
    person_label = next(iter(people)) if (flt.person_id or payload.mine) and len(people) == 1 else None
    tenant = db.get(Tenant, user.current_tenant_id)
    try:
        data = pdf_module.build_report_data(
            entries, projects, activities, lang=normalize_language(user.preferred_language), organisation=tenant.name if tenant else "",
            project_label=project_label, customer=customer, person_label=person_label, date_from=payload.date_from,
            date_to=payload.date_to, statuses=flt.statuses, visible_project_ids=visible, show_persons=payload.with_persons,
            show_texts=payload.with_texts, signatures=payload.with_signatures)
    except pdf_module.TimesheetError as exc:
        raise HTTPException(status_code=409, detail={"code": "time_no_entries", "message": "Keine Einträge"}) from exc
    pdf = pdf_module.compile_pdf(data)
    try:
        content = encrypt_single("Stundennachweis.pdf", pdf, payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "time_password_invalid", "message": "Ungültige Angabe"}) from exc
    AuditService().log(db, action="time_entry.timesheet_downloaded", actor=user, tenant_id=user.current_tenant_id,
                       details={"rows": len(entries), "persons": payload.with_persons, "texts": payload.with_texts,
                                "encrypted": True}, commit=False)
    _commit(db, "Timesheet could not be logged")
    return Response(content=content, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="Stundennachweis.zip"', "Cache-Control": "no-store"})


# ── Monatssperre ─────────────────────────────────────────────────────────


@router.get("/time/locks", response_model=list[sch.LockRead])
def list_locks(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _read_access(user)
    from app.services import business_partner_service

    rows = svc.list_locks(db, user.current_tenant_id)
    # Anzeigename der sperrenden Person, nur aus dem eigenen Mandanten
    names = business_partner_service.member_names(db, user.current_tenant_id, {row.locked_by for row in rows if row.locked_by})
    return [sch.LockRead(month=row.month, locked_at=row.locked_at,
                         locked_by=(names[row.locked_by].display_name or None) if row.locked_by in names else None) for row in rows]


@router.post("/time/locks", response_model=sch.LockRead, status_code=201)
def lock_month(payload: sch.LockRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Monat sperren (offene Einträge verhindern es, ausser ``include_open``)."""
    _manage_access(user)
    try:
        row = svc.lock_month(db, user, payload.month, include_open=payload.include_open)
    except svc.TimeError as exc:
        # Geprüft vor jedem Schreiben bzw. im Savepoint zurückgerollt
        raise _error(exc) from exc
    _commit(db, "Month could not be locked")
    db.refresh(row)
    return sch.LockRead(month=row.month, locked_at=row.locked_at)


@router.delete("/time/locks/{month}", status_code=204)
def unlock_month(month: date, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _manage_access(user)
    try:
        svc.unlock_month(db, user, month)
    except svc.TimeError as exc:
        raise _error(exc) from exc
    _commit(db, "Month could not be unlocked")
    return Response(status_code=204)
