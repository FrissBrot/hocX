"""Zeiterfassung (1.19 P6): einziger Schreibweg für Tätigkeiten, Sätze, Zeiteinträge, Monatssperre und die
Rundungseinheit. Rechenregeln (Rundung, Betrag) nur in ``time_math``.

**Rechte** (Bau-Prüfung 2.5): ``time.track`` eigene Zeit, ``time.approve`` Freigabe nur in Projekten, die man
leitet oder stellvertritt, ``time.read_all`` (MFA) alle Zeiten sichtbarer Projekte, ``time.manage`` (MFA)
Tätigkeiten/Sätze/Rundung/Monatssperre. Projekte nur nach der Sichtregel des Projekt-Kerns
(``project_service.ProjectScope``: Recht ∧ Kreis ∧ Stufe) - kein zweiter Sichtweg.

**Wer sieht welchen Eintrag** (``EntryAccess``): die eigene Zeit immer (auch wenn das Projekt später nicht
mehr sichtbar ist), selbst für andere Erfasstes, als Projektleitung/Stellvertretung mit ``time.approve`` die Zeit
der eigenen, sichtbaren Projekte, mit ``time.read_all`` die Zeit aller sichtbaren Projekte. Sätze und Beträge
sehen nur Freigebende (eigene Projekte) und ``time.read_all`` - nie die erfassende Person allein (Satz je
Person ist Leistungsdaten-nah; Entscheid 8: es gibt keine internen Kostensätze). Fremde, unbekannte und nicht
sichtbare IDs ergeben dieselbe 404.

**Statusfluss:** Entwurf → eingereicht → freigegeben/zurückgewiesen → (verrechnet, P8). Zurückgewiesenes
wird geändert (→ Entwurf) und erneut eingereicht; Eingereichtes lässt sich zurückziehen. Projektarten ohne
«Freigabe nötig» geben beim Einreichen direkt frei (Annahme 4 der Bau-Prüfung: «eingereicht gilt als
freigegeben»). Freigegebenes ändert nur die Freigabe-Berechtigte mit Begründung (Korrektur), Verrechnetes
niemand. Der Satz wird bei jeder Änderung und **beim Freigeben** neu bestimmt und ist danach eingefroren.

**Offene Nutzerfrage Selbstfreigabe:** ``SELF_APPROVAL_ALLOWED`` (Standard aus) - eine Projektleitung gibt
weder die eigene Zeit frei noch Zeit, die sie selbst für jemanden erfasst hat (Vier-Augen-Prinzip).

**Guards** (Dienst + Datenbank ``hocx_time_entry_guard``): keine Erfassung/Änderung in gesperrten Monaten,
keine Änderung nach Freigabe ausser Korrektur, nur auf sichtbare, laufende Projekte (geplant/aktiv, nicht
archiviert) einer Projektart mit «Zeit an», kein Datum in der Zukunft.

Audit nur mit IDs, Zählern und Feldnamen (``time_entry.*``, ``time_period.*``, ``activity_type.*``), nie Texte.
"""
from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import and_, false, func, or_, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import AppUser
from app.models.partner_entities import BusinessPartner
from app.models.project_entities import ENDED_STATUSES, Project, ProjectType
from app.models.time_entities import EDITABLE_STATUSES, TIME_STATUSES, ActivityRate, ActivityType, TimeEntry, TimePeriodLock, TimeSettings
from app.services import project_service, public_id_service, time_math
from app.services.audit_service import AuditService

# Offene Nutzerfrage (Bericht P6): Darf die Projektleitung eigene bzw. selbst erfasste Zeit freigeben?
SELF_APPROVAL_ALLOWED = False
# Projekte, auf die Zeit erfasst werden darf
TRACKABLE_PROJECT_STATUSES = ("planned", "active")
LIST_LIMIT_MAX = 500
BATCH_MAX = 200
EXPORT_MAX_ROWS = 20_000
MAX_LENGTH = {"name": 100, "description": 2000, "reason": 1000}


class TimeError(ValueError):
    """Kuratierter Fachfehler (ValueError → keine Fehlerprotokoll-Zeile)."""

    def __init__(self, code: str, *, field: str | None = None, status: int = 422, params: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.field = field
        self.status = status
        self.params = params or {}

    def detail(self) -> dict[str, Any]:
        detail: dict[str, Any] = {"code": f"time_{self.code}", "message": "Ungültige Angabe"}
        params = dict(self.params)
        if self.field:
            params["field"] = self.field
        if params:
            detail["params"] = params
        return detail


def today() -> date:
    from app.services.todo_fine_service import today as swiss_today

    return swiss_today()


def _bad_char(char: str, *, multiline: bool) -> bool:
    category = unicodedata.category(char)
    if category in ("Cf", "Co", "Cs"):
        return True
    return category == "Cc" and not (multiline and char in "\n\t")


def clean_text(field_name: str, raw: Any, *, limit_key: str, required: bool = False, multiline: bool = False) -> str | None:
    value = "" if raw is None else (str(raw).strip() if multiline else " ".join(str(raw).split()))
    if not value:
        if required:
            raise TimeError("required", field=field_name)
        return None
    if any(_bad_char(char, multiline=multiline) for char in value):
        raise TimeError("invalid_characters", field=field_name)
    if len(value) > MAX_LENGTH[limit_key]:
        raise TimeError("too_long", field=field_name)
    return value


def _rate(field_name: str, raw: Any) -> int:
    if type(raw) is not int or not 0 <= raw <= time_math.MAX_RATE_RAPPEN:
        raise TimeError("rate_invalid", field=field_name)
    return raw


def _check_version(row: Any, lock_version: int | None) -> None:
    if lock_version is not None and int(lock_version) != int(row.lock_version):
        raise TimeError("conflict", status=409)


def month_start(value: date) -> date:
    return value.replace(day=1)


def _audit(db: Session, action: str, actor: CurrentUser | None, *, tenant_id: int, entity_type: str | None = None,
           entity_id: int | None = None, details: dict | None = None) -> None:
    AuditService().log(db, action=action, actor=actor, tenant_id=tenant_id, entity_type=entity_type, entity_id=entity_id,
                       details=details, commit=False)


# ── Einstellungen ────────────────────────────────────────────────────────


def settings_for(db: Session, tenant_id: int) -> TimeSettings:
    """Einstellungen (ohne Zeile: Vorgaben - 15 Minuten, Text freiwillig, Wochen-Erinnerung an - nicht gespeichert)."""
    row = db.get(TimeSettings, tenant_id)
    if row is None or row.tenant_id != tenant_id:
        return TimeSettings(tenant_id=tenant_id, rounding_unit=time_math.DEFAULT_ROUNDING_UNIT, text_required=False,
                            week_reminder=True, lock_version=0)
    return row


SETTING_FIELDS = ("rounding_unit", "text_required", "week_reminder")


def update_settings(db: Session, user: CurrentUser, *, lock_version: int | None, rounding_unit: int | None = None,
                    text_required: bool | None = None, week_reminder: bool | None = None) -> TimeSettings:
    """Rundungseinheit, «Text ist Pflicht» und Wochen-Erinnerung ändern (nur übergebene Felder). Die Rundung wirkt nur
    auf neu gespeicherte Einträge (Snapshot je Eintrag); «Text ist Pflicht» ab dem nächsten Speichern/Einreichen."""
    if rounding_unit is not None and rounding_unit not in time_math.ROUNDING_UNITS:
        raise TimeError("rounding_unit_invalid", field="rounding_unit")
    values = {key: value for key, value in (("rounding_unit", rounding_unit), ("text_required", text_required),
                                           ("week_reminder", week_reminder)) if value is not None}
    if not values:
        raise TimeError("required", field="rounding_unit")
    tenant_id = user.current_tenant_id
    row = db.get(TimeSettings, tenant_id)
    if row is None:
        if lock_version not in (None, 0):
            raise TimeError("conflict", status=409)
        current = settings_for(db, tenant_id)
        row = TimeSettings(tenant_id=tenant_id, rounding_unit=current.rounding_unit, text_required=current.text_required,
                           week_reminder=current.week_reminder, lock_version=1, updated_by=user.user_id)
        changed = [key for key, value in values.items() if getattr(row, key) != value]
        for key in changed:
            setattr(row, key, values[key])
        db.add(row)
    else:
        _check_version(row, lock_version)
        changed = [key for key, value in values.items() if getattr(row, key) != value]
        if changed:
            for key in changed:
                setattr(row, key, values[key])
            row.lock_version = int(row.lock_version) + 1
            row.updated_by = user.user_id
    db.flush()
    if changed:
        _audit(db, "time_settings.updated", user, tenant_id=tenant_id, details={key: values[key] for key in sorted(changed)})
    return row


# ── Tätigkeiten und Sätze ────────────────────────────────────────────────


def list_activities(db: Session, tenant_id: int, *, include_archived: bool = False) -> list[ActivityType]:
    statement = select(ActivityType).where(ActivityType.tenant_id == tenant_id)
    if not include_archived:
        statement = statement.where(ActivityType.archived_at.is_(None))
    return list(db.scalars(statement.order_by(ActivityType.sort_index, ActivityType.name, ActivityType.id)))


def get_activity(db: Session, tenant_id: int, public_id: uuid.UUID) -> ActivityType | None:
    return public_id_service.get_by_public_id(db, ActivityType, public_id, tenant_id=tenant_id)


def _apply_activity(row: ActivityType, values: dict[str, Any]) -> list[str]:
    clean: dict[str, Any] = {}
    for key, raw in values.items():
        if key == "name":
            clean[key] = clean_text("name", raw, limit_key="name", required=True)
        elif key == "billable_default":
            clean[key] = bool(raw)
        elif key == "rate_rappen":
            clean[key] = _rate("rate_rappen", raw)
        elif key == "income_account_id":
            # schon aufgelöst und geprüft (_resolve_account): interne ID oder None (= Konto der Verrechnung)
            clean[key] = raw
        elif key == "sort_index":
            value = 0 if raw is None else raw
            if type(value) is not int or not 0 <= value <= 10000:
                raise TimeError("out_of_range", field="sort_index")
            clean[key] = value
        else:
            raise TimeError("unknown_field", field=key)
    changed = [key for key, value in clean.items() if getattr(row, key) != value]
    for key in changed:
        setattr(row, key, clean[key])
    return changed


def _fixed_account_keys() -> tuple[str, ...]:
    """Feste Ertragskonten, die nie eine Position buchen (= invoice_service._resolve_income_account)."""
    from app.services.invoice_service import FEE_ACCOUNT_TEMPLATE_KEY
    from app.services.invoice_vat_service import ROUNDING_ACCOUNT_TEMPLATE_KEY

    return (ROUNDING_ACCOUNT_TEMPLATE_KEY, FEE_ACCOUNT_TEMPLATE_KEY)


def _resolve_account(db: Session, tenant_id: int, values: dict[str, Any], *, current: int | None = None) -> dict[str, Any]:
    """``income_account_id`` (öffentliche ID oder None) → interne ID. Nur Ertrags-/Durchlaufkonten des Mandanten,
    keine Gruppe, nicht archiviert, nicht «Rundungsdifferenzen»/«Mahngebühren» - dieselben Regeln wie eine
    Rechnungsposition (die Datenbank prüft es zusätzlich, Migration 2460). Fremd/unbekannt: dieselbe 404."""
    if "income_account_id" not in values:
        return values
    raw = values["income_account_id"]
    if raw is None:
        return values
    from app.models.entities import LedgerAccount

    account = public_id_service.get_by_public_id(db, LedgerAccount, raw, tenant_id=tenant_id)
    if account is None:
        raise TimeError("income_account_not_found", field="income_account_id", status=404)
    if current is None or account.id != current:
        # Nacharbeit K-a: Kontozeile ``FOR SHARE`` sperren und frisch lesen - ein gleichzeitiges Archivieren
        # (``ledger_service.ensure_not_activity_account``, ``FOR UPDATE``) wartet auf diese Zuweisung bzw. ist hier
        # schon sichtbar. Sonst konnte das Konto zwischen Prüfung und Speichern archiviert werden.
        account = db.scalar(select(LedgerAccount).where(LedgerAccount.id == account.id)
                            .with_for_update(read=True).execution_options(populate_existing=True))
        if account is None:
            raise TimeError("income_account_not_found", field="income_account_id", status=404)
    if current is not None and account.id == current:
        # Unverändert (die Oberfläche sendet das Feld mit, wer «Finanzen verwalten» hat): ein inzwischen archiviertes Konto sperrt das Ändern
        # von Name oder Satz nicht - die Verrechnung lehnt es weiterhin ab (Finanz-Review S4)
        return {**values, "income_account_id": account.id}
    if account.kind not in ("income", "clearing") or account.is_group or account.is_archived or account.template_key in _fixed_account_keys():
        raise TimeError("income_account_invalid", field="income_account_id")
    return {**values, "income_account_id": account.id}


def _name_taken(db: Session, tenant_id: int, name: str, own_id: int | None) -> bool:
    statement = select(func.count()).select_from(ActivityType).where(
        ActivityType.tenant_id == tenant_id, func.lower(ActivityType.name) == name.lower())
    if own_id is not None:
        statement = statement.where(ActivityType.id != own_id)
    return bool(db.scalar(statement))


def create_activity(db: Session, user: CurrentUser, values: dict[str, Any]) -> ActivityType:
    if "name" not in values:
        raise TimeError("required", field="name")
    row = ActivityType(tenant_id=user.current_tenant_id, created_by=user.user_id, updated_by=user.user_id, rate_rappen=0,
                       billable_default=True, sort_index=0, income_account_id=None)
    _apply_activity(row, _resolve_account(db, user.current_tenant_id, values))
    if _name_taken(db, row.tenant_id, row.name, None):
        raise TimeError("name_taken", field="name", status=409)
    db.add(row)
    db.flush()
    _audit(db, "activity_type.created", user, tenant_id=row.tenant_id, entity_type="activity_type", entity_id=row.id,
           details={"rate_rappen": row.rate_rappen, "income_account_id": row.income_account_id})
    return row


def update_activity(db: Session, user: CurrentUser, row: ActivityType, *, values: dict[str, Any], lock_version: int | None) -> list[str]:
    _check_version(row, lock_version)
    previous_rate = row.rate_rappen
    previous_account = row.income_account_id
    changed = _apply_activity(row, _resolve_account(db, row.tenant_id, values, current=row.income_account_id))
    if "name" in changed and _name_taken(db, row.tenant_id, row.name, row.id):
        raise TimeError("name_taken", field="name", status=409)
    if changed:
        row.lock_version = int(row.lock_version) + 1
        row.updated_by = user.user_id
        db.flush()
        details: dict[str, Any] = {"fields": sorted(changed)}
        if "rate_rappen" in changed:
            details["rate_from"] = previous_rate
            details["rate_to"] = row.rate_rappen
        if "income_account_id" in changed:
            details["income_account_from"] = previous_account
            details["income_account_to"] = row.income_account_id
        _audit(db, "activity_type.updated", user, tenant_id=row.tenant_id, entity_type="activity_type", entity_id=row.id, details=details)
    return changed


def set_activity_archived(db: Session, user: CurrentUser, row: ActivityType, archived: bool) -> None:
    if (row.archived_at is not None) == archived:
        return
    row.archived_at = datetime.now(UTC) if archived else None
    row.lock_version = int(row.lock_version) + 1
    row.updated_by = user.user_id
    db.flush()
    _audit(db, "activity_type.archived" if archived else "activity_type.restored", user, tenant_id=row.tenant_id,
           entity_type="activity_type", entity_id=row.id)


def delete_activity(db: Session, user: CurrentUser, row: ActivityType) -> None:
    """Nur ohne Zeiteinträge (sonst archivieren); Satz-Zeilen fallen mit (CASCADE)."""
    used = db.scalar(select(func.count()).select_from(TimeEntry).where(
        TimeEntry.tenant_id == row.tenant_id, TimeEntry.activity_type_id == row.id))
    if used:
        raise TimeError("activity_in_use", status=409)
    _audit(db, "activity_type.deleted", user, tenant_id=row.tenant_id, entity_type="activity_type", entity_id=row.id)
    db.delete(row)
    db.flush()


def list_rates(db: Session, activity: ActivityType) -> list[ActivityRate]:
    return list(db.scalars(select(ActivityRate).where(
        ActivityRate.tenant_id == activity.tenant_id, ActivityRate.activity_type_id == activity.id,
    ).order_by(ActivityRate.project_id.nulls_first(), ActivityRate.partner_id.nulls_first(), ActivityRate.valid_from)))


def create_rate(db: Session, user: CurrentUser, activity: ActivityType, *, valid_from: date, rate_rappen: int,
                project_public_id: uuid.UUID | None = None, partner_public_id: uuid.UUID | None = None) -> ActivityRate:
    """Satz ab Datum: ohne Bezug neuer Grundsatz, sonst Übersteuerung je Projekt ODER je Partner. Bereits
    freigegebene Einträge behalten ihren Satz (Snapshot); offene erhalten den neuen bei der nächsten Änderung
    bzw. beim Freigeben."""
    tenant_id = user.current_tenant_id
    rate = _rate("rate_rappen", rate_rappen)
    if not date(2000, 1, 1) <= valid_from <= date(2199, 12, 31):
        raise TimeError("out_of_range", field="valid_from")
    if project_public_id is not None and partner_public_id is not None:
        raise TimeError("rate_one_scope", field="partner_id")
    project_id = partner_id = None
    if project_public_id is not None:
        project = project_service.get_visible(db, user, project_public_id)
        if project is None:
            raise TimeError("project_not_found", field="project_id", status=404)
        project_id = project.id
    if partner_public_id is not None:
        if not (user.can(P.PARTNERS_READ) and user.has_feature("business_partners", write=False)):
            raise TimeError("partner_not_allowed", field="partner_id", status=403)
        partner = public_id_service.get_by_public_id(db, BusinessPartner, partner_public_id, tenant_id=tenant_id)
        if partner is None:
            raise TimeError("partner_not_found", field="partner_id", status=404)
        partner_id = partner.id
    same = select(func.count()).select_from(ActivityRate).where(
        ActivityRate.tenant_id == tenant_id, ActivityRate.activity_type_id == activity.id, ActivityRate.valid_from == valid_from,
        ActivityRate.project_id.is_(None) if project_id is None else ActivityRate.project_id == project_id,
        ActivityRate.partner_id.is_(None) if partner_id is None else ActivityRate.partner_id == partner_id)
    if db.scalar(same):
        # Gleichzeitige Doppelung fängt uq_activity_rate_scope (Commit → 409)
        raise TimeError("rate_exists", field="valid_from", status=409)
    row = ActivityRate(tenant_id=tenant_id, activity_type_id=activity.id, project_id=project_id, partner_id=partner_id,
                       valid_from=valid_from, rate_rappen=rate, created_by=user.user_id)
    db.add(row)
    db.flush()
    _audit(db, "activity_rate.created", user, tenant_id=tenant_id, entity_type="activity_type", entity_id=activity.id,
           details={"rate_id": row.id, "scope": "project" if project_id else "partner" if partner_id else "base",
                    "valid_from": valid_from.isoformat(), "rate_rappen": rate})
    return row


def delete_rate(db: Session, user: CurrentUser, row: ActivityRate) -> None:
    _audit(db, "activity_rate.deleted", user, tenant_id=row.tenant_id, entity_type="activity_type", entity_id=row.activity_type_id,
           details={"rate_id": row.id})
    db.delete(row)
    db.flush()


def resolve_rate(db: Session, activity: ActivityType, project: Project, on_date: date) -> int:
    """Gültiger Satz (Rappen je Stunde) am Datum: Projekt-Übersteuerung vor Partner-Übersteuerung (Partner des
    Projekts) vor Grundsatz-Historie vor dem Grundsatz der Tätigkeit. Je Stufe gilt die jüngste Zeile mit
    ``valid_from`` ≤ Datum."""
    rows = list(db.scalars(select(ActivityRate).where(
        ActivityRate.tenant_id == activity.tenant_id, ActivityRate.activity_type_id == activity.id,
        ActivityRate.valid_from <= on_date,
        or_(ActivityRate.project_id == project.id,
            ActivityRate.partner_id == project.partner_id if project.partner_id is not None else false(),
            and_(ActivityRate.project_id.is_(None), ActivityRate.partner_id.is_(None))),
    )))
    return pick_rate(rows, project_id=project.id, partner_id=project.partner_id, base_rate=activity.rate_rappen)


def pick_rate(rows: Iterable[Any], *, project_id: int, partner_id: int | None, base_rate: int) -> int:
    """Auswahlregel von ``resolve_rate`` ohne Datenbank (``rows`` schon auf ``valid_from ≤ Datum`` gefiltert)."""
    best: dict[int, tuple[date, int]] = {}
    for row in rows:
        if row.project_id is not None:
            level = 0 if row.project_id == project_id else None
        elif row.partner_id is not None:
            level = 1 if partner_id is not None and row.partner_id == partner_id else None
        else:
            level = 2
        if level is None:
            continue
        current = best.get(level)
        if current is None or row.valid_from > current[0]:
            best[level] = (row.valid_from, row.rate_rappen)
    for level in (0, 1, 2):
        if level in best:
            return best[level][1]
    return base_rate


# ── Sicht und Rechte je Eintrag ──────────────────────────────────────────


@dataclass(frozen=True)
class EntryAccess:
    user_id: int | None
    tenant_id: int | None
    scope: project_service.ProjectScope
    can_track: bool
    can_approve: bool
    read_all: bool

    def visible_projects(self):
        return select(Project.id).where(self.scope.condition(Project))

    def led_projects(self):
        return select(Project.id).where(self.scope.condition(Project),
                                        or_(Project.leader_user_id == self.user_id, Project.deputy_user_id == self.user_id))

    def condition(self):
        if self.tenant_id is None or self.user_id is None:
            return false()
        parts = [TimeEntry.person_user_id == self.user_id, TimeEntry.entered_by == self.user_id]
        if self.can_approve:
            parts.append(TimeEntry.project_id.in_(self.led_projects()))
        if self.read_all:
            parts.append(TimeEntry.project_id.in_(self.visible_projects()))
        return (TimeEntry.tenant_id == self.tenant_id) & or_(*parts)

    def leads(self, project: Project | None) -> bool:
        return (self.can_approve and project is not None and self.scope.allows(project)
                and self.user_id in (project.leader_user_id, project.deputy_user_id))

    def can_read(self, entry: TimeEntry, project: Project | None) -> bool:
        if entry.tenant_id != self.tenant_id or self.user_id is None:
            return False
        if self.user_id in (entry.person_user_id, entry.entered_by):
            return True
        if self.leads(project):
            return True
        return self.read_all and project is not None and self.scope.allows(project)

    def sees_amounts(self, project: Project | None) -> bool:
        """Satz und Betrag: nur Freigebende des Projekts und «Alle Zeiten ansehen»."""
        return self.leads(project) or (self.read_all and project is not None and self.scope.allows(project))


def access_for(db: Session, user: CurrentUser) -> EntryAccess:
    return EntryAccess(
        user_id=user.user_id, tenant_id=user.current_tenant_id, scope=project_service.scope_for(db, user),
        can_track=user.can(P.TIME_TRACK), can_approve=user.can(P.TIME_APPROVE), read_all=user.can(P.TIME_READ_ALL),
    )


def get_visible_entry(db: Session, user: CurrentUser, public_id: uuid.UUID, access: EntryAccess | None = None) -> TimeEntry | None:
    entry = public_id_service.get_by_public_id(db, TimeEntry, public_id, tenant_id=user.current_tenant_id)
    if entry is None:
        return None
    access = access or access_for(db, user)
    return entry if access.can_read(entry, db.get(Project, entry.project_id)) else None


# ── Prüfungen beim Schreiben ─────────────────────────────────────────────


def is_locked(db: Session, tenant_id: int, on_date: date) -> bool:
    return bool(db.scalar(select(func.count()).select_from(TimePeriodLock).where(
        TimePeriodLock.tenant_id == tenant_id, TimePeriodLock.month == month_start(on_date))))


def _check_open_month(db: Session, tenant_id: int, *dates: date) -> None:
    for value in dates:
        if is_locked(db, tenant_id, value):
            raise TimeError("period_locked", field="work_date", status=409, params={"month": month_start(value).isoformat()})


def _check_text(db: Session, tenant_id: int, description: str | None) -> None:
    """«Text ist Pflicht» (Einstellung der Organisation): ohne Text kein Speichern, Korrigieren oder Einreichen."""
    if not description and settings_for(db, tenant_id).text_required:
        raise TimeError("description_required", field="description")


def _lock_project(db: Session, project: Project) -> Project:
    """Projektzeile bis zum Ende der Transaktion teilen-sperren (``FOR SHARE``) und frisch lesen: ein gleichzeitiges
    Abschliessen (``project_service.close`` sperrt ``FOR UPDATE``) wartet auf diese Transaktion bzw. ist hier schon
    zu sehen. Ohne Sperre lasen Zeit und Abschluss je den alten Stand, und ein Entwurf blieb am abgeschlossenen
    Projekt zurück (Verdacht 28.12.2026; die Datenbank prüft es zusätzlich, Migration 2470)."""
    db.flush()
    row = db.execute(select(Project).where(Project.tenant_id == project.tenant_id, Project.id == project.id)
                     .with_for_update(read=True).execution_options(populate_existing=True)).scalar_one_or_none()
    if row is None:
        raise TimeError("project_not_found", field="project_id", status=404)
    return row


def _trackable_project(db: Session, access: EntryAccess, user: CurrentUser, public_id: uuid.UUID) -> Project:
    project = project_service.get_visible(db, user, public_id, access.scope)
    if project is None:
        raise TimeError("project_not_found", field="project_id", status=404)
    project = _lock_project(db, project)
    if project.archived_at is not None or project.status not in TRACKABLE_PROJECT_STATUSES:
        raise TimeError("project_not_open", field="project_id", status=409)
    project_type = db.get(ProjectType, project.project_type_id)
    if project_type is None or not project_type.time_enabled:
        raise TimeError("time_off_for_project", field="project_id", status=409)
    return project


def _activity_for(db: Session, tenant_id: int, public_id: uuid.UUID, *, current_id: int | None = None) -> ActivityType:
    row = get_activity(db, tenant_id, public_id)
    if row is None:
        raise TimeError("activity_not_found", field="activity_id", status=404)
    if row.archived_at is not None and row.id != current_id:
        raise TimeError("activity_archived", field="activity_id", status=409)
    return row


def _person_for(db: Session, user: CurrentUser, access: EntryAccess, project: Project, public_id: uuid.UUID | None) -> AppUser:
    """Für wen erfasst wird: sich selbst (``time.track``) oder - als Leitung des Projekts - für eine aktive Person
    ohne Login derselben Organisation (F6). Alles andere: dieselbe 404 wie unbekannt."""
    if public_id is None or public_id == getattr(db.get(AppUser, user.user_id), "public_id", None):
        if not access.can_track:
            raise TimeError("not_allowed", status=403)
        person = db.get(AppUser, user.user_id)
        if person is None or person.tenant_id != user.current_tenant_id:
            raise TimeError("person_not_found", field="person_id", status=404)
        return person
    person = public_id_service.get_by_public_id(db, AppUser, public_id, tenant_id=user.current_tenant_id)
    # Wer sich anmelden kann, erfasst selbst; Ausgetretene bekommen keine neue Zeit. Alles dieselbe 404, damit die
    # Auswahl kein Orakel über Konten ist (Security-Review P6 L5).
    if person is None or not access.leads(project) or person.login_enabled or not person.is_active or person.has_left:
        raise TimeError("person_not_found", field="person_id", status=404)
    return person


def _minutes(values: dict[str, Any]) -> tuple[int, time | None, time | None, int | None]:
    start, end, pause = values.get("start_time"), values.get("end_time"), values.get("break_minutes")
    minutes = values.get("minutes")
    if start is not None or end is not None:
        if start is None or end is None:
            raise TimeError("span_incomplete", field="end_time")
        if end <= start:
            raise TimeError("end_before_start", field="end_time")
        pause = 0 if pause is None else pause
        if type(pause) is not int or pause < 0:
            raise TimeError("out_of_range", field="break_minutes")
        span = (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute) - pause
        if start.second or end.second or start.microsecond or end.microsecond:
            raise TimeError("span_seconds", field="start_time")
        if minutes is not None and minutes != span:
            raise TimeError("span_mismatch", field="minutes")
        minutes = span
    elif pause is not None:
        raise TimeError("span_incomplete", field="start_time")
    if type(minutes) is not int or not 1 <= minutes <= time_math.MAX_ENTRY_MINUTES:
        raise TimeError("minutes_invalid", field="minutes")
    return minutes, start, end, (pause if start is not None else None)


def _work_date(raw: Any) -> date:
    if not isinstance(raw, date):
        raise TimeError("required", field="work_date")
    if raw > today():
        raise TimeError("date_in_future", field="work_date")
    if raw < date(2000, 1, 1):
        raise TimeError("out_of_range", field="work_date")
    return raw


@dataclass
class _Draft:
    project: Project
    activity: ActivityType
    work_date: date
    minutes: int
    start_time: time | None
    end_time: time | None
    break_minutes: int | None
    billable: bool
    description: str | None


_ENTRY_FIELDS = {"project_id", "activity_id", "work_date", "minutes", "start_time", "end_time", "break_minutes", "billable",
                 "description", "person_id"}


def _prepare(db: Session, user: CurrentUser, access: EntryAccess, values: dict[str, Any], entry: TimeEntry | None) -> _Draft:
    unknown = set(values) - _ENTRY_FIELDS
    if unknown:
        raise TimeError("unknown_field", field=sorted(unknown)[0])
    tenant_id = user.current_tenant_id
    if "project_id" in values:
        project = _trackable_project(db, access, user, values["project_id"])
    elif entry is not None:
        project = db.get(Project, entry.project_id)
        # Dieselben Regeln wie beim Wählen: nicht mehr sichtbare Projekte (Kreis, Stufe) nehmen keine Änderung an
        if project is None or not access.scope.allows(project):
            raise TimeError("project_not_found", field="project_id", status=404)
        project = _lock_project(db, project)
        if project.archived_at is not None or project.status not in TRACKABLE_PROJECT_STATUSES:
            raise TimeError("project_not_open", field="project_id", status=409)
        project_type = db.get(ProjectType, project.project_type_id)
        if project_type is None or not project_type.time_enabled:
            raise TimeError("time_off_for_project", field="project_id", status=409)
    else:
        raise TimeError("required", field="project_id")
    if "activity_id" in values:
        activity = _activity_for(db, tenant_id, values["activity_id"], current_id=entry.activity_type_id if entry else None)
    elif entry is not None:
        activity = db.get(ActivityType, entry.activity_type_id)
    else:
        raise TimeError("required", field="activity_id")
    merged = {
        "minutes": entry.minutes if entry else None, "start_time": entry.start_time if entry else None,
        "end_time": entry.end_time if entry else None, "break_minutes": entry.break_minutes if entry else None,
    }
    if {"start_time", "end_time", "break_minutes"} & set(values) and "minutes" not in values:
        merged["minutes"] = None
    if "minutes" in values and not {"start_time", "end_time"} & set(values):
        merged.update(start_time=None, end_time=None, break_minutes=None)
    merged.update({key: values[key] for key in ("minutes", "start_time", "end_time", "break_minutes") if key in values})
    minutes, start, end, pause = _minutes(merged)
    work_date = _work_date(values["work_date"] if "work_date" in values else (entry.work_date if entry else None))
    if "billable" in values:
        billable = bool(values["billable"])
    else:
        billable = entry.billable if entry is not None else activity.billable_default
    description = clean_text("description", values.get("description"), limit_key="description", multiline=True) \
        if "description" in values else (entry.description if entry else None)
    _check_text(db, tenant_id, description)
    return _Draft(project, activity, work_date, minutes, start, end, pause, billable, description)


_INPUT_FIELDS = ("project_id", "activity_type_id", "work_date", "minutes", "start_time", "end_time", "break_minutes", "billable",
                 "description")


def _apply_draft(db: Session, entry: TimeEntry, draft: _Draft, *, refresh_rate: bool = True) -> list[str]:
    """Eingaben übernehmen. Gibt nur geänderte **Eingabefelder** zurück (eine Änderung ohne neue Eingabe ist
    keine Änderung). Snapshot-Regel: Rundungseinheit und gerundete Minuten werden nur neu bestimmt, wenn sich die
    Minuten ändern (oder bei der Neuanlage) - eine spätere Umstellung der Einheit wirkt nie rückwirkend. Der Satz
    wird im Entwurf bei jeder Änderung neu bestimmt (``refresh_rate``), bei der Korrektur nur, wenn Projekt,
    Tätigkeit oder Datum wechseln."""
    target = {
        "project_id": draft.project.id, "activity_type_id": draft.activity.id, "work_date": draft.work_date,
        "minutes": draft.minutes, "start_time": draft.start_time, "end_time": draft.end_time,
        "break_minutes": draft.break_minutes, "billable": draft.billable, "description": draft.description,
    }
    changed = [key for key in _INPUT_FIELDS if getattr(entry, key) != target[key]]
    new_entry = entry.id is None
    if not new_entry and not changed:
        return []
    for key in changed:
        setattr(entry, key, target[key])
    if new_entry or "minutes" in changed:
        unit = int(settings_for(db, entry.tenant_id).rounding_unit)
        entry.rounding_unit = unit
        entry.rounded_minutes = time_math.round_minutes(draft.minutes, unit)
        if not new_entry:
            changed.append("rounded_minutes")
    if new_entry or refresh_rate or {"project_id", "activity_type_id", "work_date"} & set(changed):
        rate = resolve_rate(db, draft.activity, draft.project, draft.work_date)
        if not new_entry and rate != entry.rate_rappen:
            changed.append("rate_rappen")
        entry.rate_rappen = rate
    return changed


def _may_edit(access: EntryAccess, entry: TimeEntry, project: Project | None) -> bool:
    """Ändern im Entwurf/Zurückgewiesen: die Person selbst (mit ``time.track``) oder - bei Erfassung für eine Person
    ohne Login - nur wer den Eintrag erfasst hat, solange sie das Projekt leitet. Eine andere Leitung ändert ihn
    nicht (sonst könnte sie Werte setzen und danach selbst freigeben, Security-Review P6 M1)."""
    if entry.person_user_id is not None and entry.person_user_id == access.user_id:
        return access.can_track
    return entry.entered_by is not None and entry.entered_by == access.user_id and access.leads(project)


def _check_moved_proxy(access: EntryAccess, entry: TimeEntry, project: Project) -> None:
    """Zeit einer anderen Person (Erfassung für Personen ohne Login) bleibt in Projekten, die man leitet."""
    if entry.person_user_id != access.user_id and not access.leads(project):
        raise TimeError("project_not_found", field="project_id", status=404)


def create_entry(db: Session, user: CurrentUser, values: dict[str, Any]) -> TimeEntry:
    access = access_for(db, user)
    if not (access.can_track or access.can_approve):
        raise TimeError("not_allowed", status=403)
    draft = _prepare(db, user, access, values, None)
    person = _person_for(db, user, access, draft.project, values.get("person_id"))
    _check_open_month(db, user.current_tenant_id, draft.work_date)
    entry = TimeEntry(tenant_id=user.current_tenant_id, person_user_id=person.id, person_name=(person.display_name or "?")[:200],
                      entered_by=user.user_id, status="draft", lock_version=1)
    _apply_draft(db, entry, draft)
    db.add(entry)
    db.flush()
    _audit(db, "time_entry.created", user, tenant_id=entry.tenant_id, entity_type="time_entry", entity_id=entry.id,
           details={"project_id": entry.project_id, "minutes": entry.minutes, "for_other": person.id != user.user_id})
    return entry


def _project_of(db: Session, entry: TimeEntry) -> Project | None:
    return db.get(Project, entry.project_id)


def update_entry(db: Session, user: CurrentUser, entry: TimeEntry, *, values: dict[str, Any], lock_version: int | None) -> list[str]:
    access = access_for(db, user)
    if "person_id" in values:
        raise TimeError("unknown_field", field="person_id")
    if entry.status not in EDITABLE_STATUSES:
        raise TimeError("not_editable", status=409)
    if not _may_edit(access, entry, _project_of(db, entry)):
        raise TimeError("not_allowed", status=403)
    _check_version(entry, lock_version)
    previous_date = entry.work_date
    draft = _prepare(db, user, access, values, entry)
    _check_moved_proxy(access, entry, draft.project)
    _check_open_month(db, entry.tenant_id, previous_date, draft.work_date)
    changed = _apply_draft(db, entry, draft)
    if entry.status == "rejected" and changed:
        entry.status = "draft"
        entry.reject_reason = None
        entry.decided_at = None
        entry.decided_by = None
    if changed:
        entry.lock_version = int(entry.lock_version) + 1
        db.flush()
        _audit(db, "time_entry.updated", user, tenant_id=entry.tenant_id, entity_type="time_entry", entity_id=entry.id,
               details={"fields": sorted(changed)})
    return changed


def delete_entry(db: Session, user: CurrentUser, entry: TimeEntry) -> None:
    access = access_for(db, user)
    if entry.status not in EDITABLE_STATUSES:
        raise TimeError("not_editable", status=409)
    if not _may_edit(access, entry, _project_of(db, entry)):
        raise TimeError("not_allowed", status=403)
    _check_open_month(db, entry.tenant_id, entry.work_date)
    _audit(db, "time_entry.deleted", user, tenant_id=entry.tenant_id, entity_type="time_entry", entity_id=entry.id,
           details={"project_id": entry.project_id, "minutes": entry.minutes})
    db.delete(entry)
    db.flush()


def _load_batch(db: Session, user: CurrentUser, access: EntryAccess, ids: list[uuid.UUID]) -> list[tuple[TimeEntry, Project | None]]:
    unique = list(dict.fromkeys(ids))
    if not unique or len(unique) > BATCH_MAX:
        raise TimeError("batch_size", field="entry_ids")
    rows = {row.public_id: row for row in db.scalars(select(TimeEntry).where(
        TimeEntry.tenant_id == user.current_tenant_id, TimeEntry.public_id.in_(unique)).with_for_update())}
    result = []
    for public_id in unique:
        entry = rows.get(public_id)
        project = _project_of(db, entry) if entry is not None else None
        if entry is None or not access.can_read(entry, project):
            raise TimeError("entry_not_found", field="entry_ids", status=404)
        result.append((entry, project))
    return result


def _is_self(access: EntryAccess, entry: TimeEntry) -> bool:
    """Eigene Zeit: selbst die Person, selbst erfasst oder selbst eingereicht."""
    return access.user_id in (entry.person_user_id, entry.entered_by, entry.submitted_by)


def _approve(db: Session, entry: TimeEntry, project: Project, actor_id: int | None) -> None:
    """Freigeben: Satz endgültig bestimmen (Snapshot) und einfrieren."""
    activity = db.get(ActivityType, entry.activity_type_id)
    entry.rate_rappen = resolve_rate(db, activity, project, entry.work_date)
    entry.status = "approved"
    entry.decided_at = datetime.now(UTC)
    entry.decided_by = actor_id
    entry.reject_reason = None


@dataclass(frozen=True)
class EntryAbilities:
    """Was die aufrufende Person mit einem Eintrag tun darf - nur zur Benutzerführung (die Schreibwege prüfen
    dieselben Regeln selbst): ändern/löschen/einreichen, freigeben/zurückweisen, korrigieren."""

    can_edit: bool
    can_decide: bool
    can_correct: bool


def abilities(access: EntryAccess, entry: TimeEntry, project: Project | None) -> EntryAbilities:
    deciding = access.leads(project) and (SELF_APPROVAL_ALLOWED or not _is_self(access, entry))
    return EntryAbilities(
        can_edit=entry.status in EDITABLE_STATUSES and _may_edit(access, entry, project),
        can_decide=entry.status == "submitted" and deciding,
        can_correct=entry.status == "approved" and deciding,
    )


def submit(db: Session, user: CurrentUser, ids: list[uuid.UUID]) -> dict[str, int]:
    """Einreichen (alles oder nichts). Projektart ohne «Freigabe nötig»: gilt direkt als freigegeben."""
    access = access_for(db, user)
    batch = _load_batch(db, user, access, ids)
    now = datetime.now(UTC)
    counts = {"submitted": 0, "approved": 0}
    for entry, project in batch:
        if entry.status not in EDITABLE_STATUSES:
            raise TimeError("not_submittable", field="entry_ids", status=409)
        if not _may_edit(access, entry, project):
            raise TimeError("not_allowed", status=403)
        if project is None or not access.scope.allows(project):
            raise TimeError("entry_not_found", field="entry_ids", status=404)
        project = _lock_project(db, project)
        if project.archived_at is not None or project.status not in TRACKABLE_PROJECT_STATUSES:
            raise TimeError("project_not_open", field="entry_ids", status=409)
        _check_open_month(db, entry.tenant_id, entry.work_date)
        _check_text(db, entry.tenant_id, entry.description)
        entry.submitted_at = now
        entry.submitted_by = user.user_id
        entry.reject_reason = None
        project_type = db.get(ProjectType, project.project_type_id)
        if project_type is not None and not project_type.approval_required:
            _approve(db, entry, project, None)
            counts["approved"] += 1
        else:
            entry.status = "submitted"
            entry.decided_at = None
            entry.decided_by = None
            counts["submitted"] += 1
        entry.lock_version = int(entry.lock_version) + 1
    db.flush()
    for entry, _project in batch:
        _audit(db, "time_entry.submitted", user, tenant_id=entry.tenant_id, entity_type="time_entry", entity_id=entry.id,
               details={"auto_approved": entry.status == "approved"})
    return counts


def withdraw(db: Session, user: CurrentUser, ids: list[uuid.UUID]) -> int:
    """Eingereichtes zurückziehen (→ Entwurf), solange nicht entschieden."""
    access = access_for(db, user)
    batch = _load_batch(db, user, access, ids)
    for entry, project in batch:
        if entry.status != "submitted":
            raise TimeError("not_submitted", field="entry_ids", status=409)
        if not _may_edit(access, entry, project):
            raise TimeError("not_allowed", status=403)
        _check_open_month(db, entry.tenant_id, entry.work_date)
        entry.status = "draft"
        entry.submitted_at = None
        entry.submitted_by = None
        entry.lock_version = int(entry.lock_version) + 1
    db.flush()
    for entry, _project in batch:
        _audit(db, "time_entry.withdrawn", user, tenant_id=entry.tenant_id, entity_type="time_entry", entity_id=entry.id)
    return len(batch)


def _check_decider(access: EntryAccess, entry: TimeEntry, project: Project | None) -> None:
    if not access.leads(project):
        raise TimeError("not_allowed", status=403)
    if not SELF_APPROVAL_ALLOWED and _is_self(access, entry):
        raise TimeError("self_approval", field="entry_ids", status=409)


def decide(db: Session, user: CurrentUser, ids: list[uuid.UUID], *, approve: bool, reason: str | None = None) -> int:
    """Freigeben oder zurückweisen (Begründung Pflicht) - nur als Leitung/Stellvertretung des Projekts, nie
    die eigene oder selbst erfasste Zeit (``SELF_APPROVAL_ALLOWED``). Alles oder nichts."""
    access = access_for(db, user)
    text_reason = None if approve else clean_text("reason", reason, limit_key="reason", required=True, multiline=True)
    batch = _load_batch(db, user, access, ids)
    for entry, project in batch:
        if entry.status != "submitted":
            raise TimeError("not_submitted", field="entry_ids", status=409)
        _check_decider(access, entry, project)
        if project is None or project.archived_at is not None or project.status in ENDED_STATUSES:
            # Abgeschlossen oder abgebrochen (Fund BB 1.19): eingefroren wie beim Abschluss - weder freigeben noch
            # zurückweisen, erst nach dem Wiederöffnen
            raise TimeError("project_not_open", field="entry_ids", status=409)
        _check_open_month(db, entry.tenant_id, entry.work_date)
        if approve:
            _approve(db, entry, project, user.user_id)
        else:
            entry.status = "rejected"
            entry.reject_reason = text_reason
            entry.decided_at = datetime.now(UTC)
            entry.decided_by = user.user_id
        entry.lock_version = int(entry.lock_version) + 1
    db.flush()
    action = "time_entry.approved" if approve else "time_entry.rejected"
    for entry, _project in batch:
        _audit(db, action, user, tenant_id=entry.tenant_id, entity_type="time_entry", entity_id=entry.id,
               details={"rounded_minutes": entry.rounded_minutes} if approve else None)
    return len(batch)


def correct(db: Session, user: CurrentUser, entry: TimeEntry, *, values: dict[str, Any], reason: str | None,
            lock_version: int | None) -> list[str]:
    """Freigegebenen Eintrag korrigieren (nur Freigebende des Projekts, Begründung Pflicht, nicht verrechnet,
    nicht im gesperrten Monat). Der Satz wird neu bestimmt; der Eintrag bleibt freigegeben."""
    access = access_for(db, user)
    if entry.status != "approved":
        raise TimeError("not_correctable", status=409)
    project = _project_of(db, entry)
    _check_decider(access, entry, project)
    if project is None or project.archived_at is not None or project.status in ENDED_STATUSES:
        # Beendetes Projekt (Security-Review PR #777): eingefroren, auch nicht in ein offenes Projekt umhängen
        raise TimeError("project_not_open", field="project_id", status=409)
    _check_version(entry, lock_version)
    text_reason = clean_text("reason", reason, limit_key="reason", required=True, multiline=True)
    if "person_id" in values:
        raise TimeError("unknown_field", field="person_id")
    previous_date = entry.work_date
    draft = _prepare(db, user, access, values, entry)
    if not access.leads(draft.project):
        # Umhängen nur in ein Projekt, das die Korrigierende ebenfalls leitet
        raise TimeError("project_not_found", field="project_id", status=404)
    _check_open_month(db, entry.tenant_id, previous_date, draft.work_date)
    changed = _apply_draft(db, entry, draft, refresh_rate=False)
    if not changed:
        return []
    entry.corrected_at = datetime.now(UTC)
    entry.corrected_by = user.user_id
    entry.correction_reason = text_reason
    entry.lock_version = int(entry.lock_version) + 1
    db.flush()
    _audit(db, "time_entry.corrected", user, tenant_id=entry.tenant_id, entity_type="time_entry", entity_id=entry.id,
           details={"fields": sorted(changed)})
    return changed


# ── Monatssperre ─────────────────────────────────────────────────────────


def list_locks(db: Session, tenant_id: int) -> list[TimePeriodLock]:
    return list(db.scalars(select(TimePeriodLock).where(TimePeriodLock.tenant_id == tenant_id).order_by(TimePeriodLock.month.desc())))


def open_counts(db: Session, tenant_id: int, month: date) -> dict[str, int]:
    """Nicht abgeschlossene Einträge eines Monats je Status (nur Zähler)."""
    end = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
    rows = db.execute(select(TimeEntry.status, func.count()).where(
        TimeEntry.tenant_id == tenant_id, TimeEntry.work_date >= month, TimeEntry.work_date < end,
        TimeEntry.status.in_(("draft", "submitted", "rejected"))).group_by(TimeEntry.status)).all()
    return {status: int(count) for status, count in rows}


def lock_month(db: Session, user: CurrentUser, month: date, *, include_open: bool) -> TimePeriodLock:
    """Monat sperren. Offene Einträge (Entwurf, eingereicht, zurückgewiesen) verhindern die Sperre, ausser sie
    wird ausdrücklich trotzdem gesetzt (dann bleiben sie bis zum Entsperren eingefroren)."""
    if month.day != 1 or not date(2000, 1, 1) <= month <= date(2199, 12, 1):
        raise TimeError("month_invalid", field="month")
    tenant_id = user.current_tenant_id
    if is_locked(db, tenant_id, month):
        raise TimeError("period_locked", field="month", status=409, params={"month": month.isoformat()})
    counts = open_counts(db, tenant_id, month)
    if counts and not include_open:
        raise TimeError("period_has_open_entries", field="month", status=409, params={"open": sum(counts.values())})
    # Gleichzeitiges Sperren fängt uq_time_period_lock (Commit → 409)
    row = TimePeriodLock(tenant_id=tenant_id, month=month, locked_by=user.user_id)
    db.add(row)
    db.flush()
    _audit(db, "time_period.locked", user, tenant_id=tenant_id, entity_type="time_period_lock", entity_id=row.id,
           details={"month": month.isoformat(), "open_entries": sum(counts.values())})
    return row


def unlock_month(db: Session, user: CurrentUser, month: date) -> None:
    tenant_id = user.current_tenant_id
    row = db.scalar(select(TimePeriodLock).where(TimePeriodLock.tenant_id == tenant_id, TimePeriodLock.month == month))
    if row is None:
        raise TimeError("period_not_locked", field="month", status=404)
    _audit(db, "time_period.unlocked", user, tenant_id=tenant_id, entity_type="time_period_lock", entity_id=row.id,
           details={"month": month.isoformat()})
    db.delete(row)
    db.flush()


# ── Lesen, Auswertung, Export ────────────────────────────────────────────


@dataclass
class EntryFilter:
    date_from: date | None = None
    date_to: date | None = None
    project_id: int | None = None
    person_id: int | None = None
    statuses: tuple[str, ...] = ()
    mine: bool = False


def _filtered(access: EntryAccess, flt: EntryFilter):
    statement = select(TimeEntry).where(access.condition())
    if flt.mine:
        statement = statement.where(TimeEntry.person_user_id == access.user_id)
    if flt.date_from is not None:
        statement = statement.where(TimeEntry.work_date >= flt.date_from)
    if flt.date_to is not None:
        statement = statement.where(TimeEntry.work_date <= flt.date_to)
    if flt.project_id is not None:
        statement = statement.where(TimeEntry.project_id == flt.project_id)
    if flt.person_id is not None:
        statement = statement.where(TimeEntry.person_user_id == flt.person_id)
    if flt.statuses:
        if set(flt.statuses) - set(TIME_STATUSES):
            raise TimeError("status_invalid", field="status")
        statement = statement.where(TimeEntry.status.in_(flt.statuses))
    return statement


@dataclass
class EntryPage:
    items: list[TimeEntry]
    total: int
    projects: dict[int, Project]
    activities: dict[int, ActivityType]
    access: EntryAccess


def _projects(db: Session, tenant_id: int, ids: set[int]) -> dict[int, Project]:
    if not ids:
        return {}
    return {row.id: row for row in db.scalars(select(Project).where(Project.tenant_id == tenant_id, Project.id.in_(ids)))}


def _activities(db: Session, tenant_id: int, ids: set[int]) -> dict[int, ActivityType]:
    if not ids:
        return {}
    return {row.id: row for row in db.scalars(select(ActivityType).where(ActivityType.tenant_id == tenant_id, ActivityType.id.in_(ids)))}


def list_entries(db: Session, user: CurrentUser, flt: EntryFilter, *, limit: int = 100, offset: int = 0) -> EntryPage:
    access = access_for(db, user)
    statement = _filtered(access, flt)
    total = int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    limit = max(1, min(int(limit), LIST_LIMIT_MAX))
    items = list(db.scalars(statement.order_by(TimeEntry.work_date.desc(), TimeEntry.id.desc()).limit(limit).offset(max(0, int(offset)))))
    tenant_id = user.current_tenant_id
    return EntryPage(items=items, total=total, projects=_projects(db, tenant_id, {row.project_id for row in items}),
                     activities=_activities(db, tenant_id, {row.activity_type_id for row in items}), access=access)


@dataclass
class Report:
    summary: time_math.Summary
    amounts_visible: bool
    projects: dict[int, Project]
    activities: dict[int, ActivityType]
    people: dict[int, tuple[uuid.UUID | None, str]]
    scope: project_service.ProjectScope


# Standard der Auswertung: alles ausser Zurückgewiesenem
REPORT_DEFAULT_STATUSES = ("draft", "submitted", "approved", "billed")


def report(db: Session, user: CurrentUser, flt: EntryFilter, group_by: str) -> Report:
    """Summen je Projekt, Person oder Tätigkeit (``time_math.summarize``). Beträge nur, wenn die Person für JEDES
    einbezogene Projekt Sätze sehen darf, sonst nur Minuten."""
    if group_by not in time_math.GROUP_BY:
        raise TimeError("group_by_invalid", field="group_by")
    access = access_for(db, user)
    if not flt.statuses:
        flt = EntryFilter(**{**flt.__dict__, "statuses": REPORT_DEFAULT_STATUSES})
    entries = list(db.scalars(_filtered(access, flt).order_by(TimeEntry.work_date, TimeEntry.id).limit(EXPORT_MAX_ROWS + 1)))
    if len(entries) > EXPORT_MAX_ROWS:
        raise TimeError("too_many_rows", status=409, params={"max": EXPORT_MAX_ROWS})
    tenant_id = user.current_tenant_id
    projects = _projects(db, tenant_id, {row.project_id for row in entries})
    amounts_visible = all(access.sees_amounts(projects.get(row.project_id)) for row in entries)
    people: dict[int, tuple[uuid.UUID | None, str]] = {}
    person_rows = {row.id: row for row in db.scalars(select(AppUser).where(
        AppUser.tenant_id == tenant_id, AppUser.id.in_({row.person_user_id for row in entries if row.person_user_id is not None})))} \
        if entries else {}
    rows = []
    for row in entries:
        person_key = row.person_user_id if row.person_user_id is not None else -row.id
        if person_key not in people:
            person = person_rows.get(row.person_user_id) if row.person_user_id is not None else None
            people[person_key] = (person.public_id if person else None, row.person_name)
        rows.append(time_math.Row(project=row.project_id, activity=row.activity_type_id, person=person_key,
                                  minutes=int(row.rounded_minutes), rate_rappen=int(row.rate_rappen), billable=bool(row.billable)))
    summary = time_math.summarize(rows, group_by)
    return Report(summary=summary, amounts_visible=amounts_visible, projects=projects,
                  activities=_activities(db, tenant_id, {row.activity_type_id for row in entries}), people=people,
                  scope=access.scope)


def export_rows(db: Session, user: CurrentUser, flt: EntryFilter, strings: dict[str, str]) -> tuple[list[list[Any]], bool]:
    """Tabelle für den CSV-/Excel-Export (Kopfzeile + Zeilen). Die Satz-Spalte nur, wenn alle Zeilen sie zeigen
    dürfen. Bewusst ohne Betrag je Zeile: einzeln gerundete Beträge summierten sich anders als die Auswertung
    und die Rechnung (Rundung je Position, ``time_math``)."""
    access = access_for(db, user)
    entries = list(db.scalars(_filtered(access, flt).order_by(TimeEntry.work_date, TimeEntry.id).limit(EXPORT_MAX_ROWS + 1)))
    if len(entries) > EXPORT_MAX_ROWS:
        raise TimeError("too_many_rows", status=409, params={"max": EXPORT_MAX_ROWS})
    tenant_id = user.current_tenant_id
    projects = _projects(db, tenant_id, {row.project_id for row in entries})
    activities = _activities(db, tenant_id, {row.activity_type_id for row in entries})
    amounts = all(access.sees_amounts(projects.get(row.project_id)) for row in entries)

    def s(key: str) -> str:
        return strings.get(f"timeExport.{key}", key)

    header = [s("col.date"), s("col.person"), s("col.project_number"), s("col.project"), s("col.activity"), s("col.minutes"),
              s("col.rounded_minutes"), s("col.hours"), s("col.billable"), s("col.status"), s("col.description")]
    if amounts:
        header += [s("col.rate")]
    table: list[list[Any]] = [header]
    for row in entries:
        project = projects.get(row.project_id)
        activity = activities.get(row.activity_type_id)
        hundredths = time_math.hours_hundredths(int(row.rounded_minutes))
        visible = project is not None and access.scope.allows(project)
        line: list[Any] = [
            row.work_date.isoformat(), row.person_name, project.number if visible else "", project.title if visible else "",
            activity.name if activity else "", row.minutes, row.rounded_minutes, f"{hundredths // 100}.{hundredths % 100:02d}",
            s("yes") if row.billable else s("no"), s(f"status.{row.status}"), row.description or "",
        ]
        if amounts:
            line.append(f"{row.rate_rappen // 100}.{row.rate_rappen % 100:02d}")
        table.append(line)
    return table, amounts


# ── Querschnitt ──────────────────────────────────────────────────────────


def project_entry_count(db: Session, project: Project) -> int:
    """Für die Löschsperre der Projekte (project_service.references)."""
    return int(db.scalar(select(func.count()).select_from(TimeEntry).where(
        TimeEntry.tenant_id == project.tenant_id, TimeEntry.project_id == project.id)) or 0)


def person_rows(db: Session, tenant_id: int, user_id: int) -> list[dict[str, Any]]:
    """Für die Auskunft einer Person (data_export/personal.py): die eigenen Zeiteinträge mit Projekt und
    Tätigkeit, ohne Satz und Betrag (Organisationsdaten, keine Personendaten der Person) und ohne
    Begründungen Dritter."""
    entries = list(db.scalars(select(TimeEntry).where(TimeEntry.tenant_id == tenant_id, TimeEntry.person_user_id == user_id)
                              .order_by(TimeEntry.work_date, TimeEntry.id)))
    projects = _projects(db, tenant_id, {row.project_id for row in entries})
    activities = _activities(db, tenant_id, {row.activity_type_id for row in entries})
    rows = []
    for row in entries:
        project = projects.get(row.project_id)
        activity = activities.get(row.activity_type_id)
        rows.append({
            "date": row.work_date, "project": f"{project.number} {project.title}" if project else "",
            "activity": activity.name if activity else "", "minutes": row.minutes, "rounded_minutes": row.rounded_minutes,
            "billable": row.billable, "status": row.status, "description": row.description or "",
        })
    return rows


# ── Vorschläge aus Terminen (1.19 P7, Brief 74) ──────────────────────────

SUGGESTION_MAX_DAYS = 31


@dataclass
class Suggestion:
    event: Any
    project: Project
    minutes: int | None


def suggestions(db: Session, user: CurrentUser, date_from: date, date_to: date) -> list[Suggestion]:
    """Termine eines Projekts im Zeitraum, an denen die Person beteiligt war (Leitung, Organisation, Teilnehmende
    oder eingeladen ohne Absage), die sie sehen darf und deren Projekt sie bebuchen kann - als Vorschlag, nie als
    Eintrag. Schon erfasst gilt ein Termin, wenn die Person am Tag schon Zeit auf das Projekt hat. Dauer aus
    Beginn/Ende (eintägig), sonst leer."""
    from app.models.entities import Event, EventAttendance
    from app.services.event_visibility import event_read_scope

    if date_to < date_from or (date_to - date_from).days > SUGGESTION_MAX_DAYS:
        raise TimeError("out_of_range", field="date_to")
    access = access_for(db, user)
    # Termine sieht nur, wer die Terminliste sehen darf (wie GET /events, Security-Review P7)
    if not access.can_track or user.user_id is None or not user.can(P.MEETINGS_READ):
        return []
    tenant_id = user.current_tenant_id
    uid = int(user.user_id)
    invited = select(EventAttendance.event_id).where(
        EventAttendance.tenant_id == tenant_id, EventAttendance.participant_id == uid,
        or_(EventAttendance.rsvp.is_(None), EventAttendance.rsvp != "declined"),
        or_(EventAttendance.status.is_(None), EventAttendance.status.in_(("present", "late"))),
    )
    involved = or_(
        Event.participant_ids.contains([uid]), Event.organizer_ids.contains([uid]), Event.leadership_ids.contains([uid]),
        Event.id.in_(invited),
    )
    events = list(db.scalars(select(Event).where(
        event_read_scope(user).clause(), Event.project_id.is_not(None), Event.is_cancelled.is_(False),
        Event.is_session_marker.is_(False), Event.event_date >= date_from, Event.event_date <= min(date_to, today()), involved,
    ).order_by(Event.event_date, Event.start_time, Event.id).limit(200)))
    if not events:
        return []
    projects = _projects(db, tenant_id, {int(row.project_id) for row in events})
    types = {row.id: row for row in db.scalars(select(ProjectType).where(
        ProjectType.tenant_id == tenant_id, ProjectType.id.in_({p.project_type_id for p in projects.values()})))}
    recorded = set(db.execute(select(TimeEntry.project_id, TimeEntry.work_date).where(
        TimeEntry.tenant_id == tenant_id, TimeEntry.person_user_id == uid,
        TimeEntry.work_date >= date_from, TimeEntry.work_date <= date_to)).all())
    result = []
    for event in events:
        project = projects.get(int(event.project_id))
        if project is None or not access.scope.allows(project) or project.archived_at is not None:
            continue
        if project.status not in TRACKABLE_PROJECT_STATUSES or not getattr(types.get(project.project_type_id), "time_enabled", False):
            continue
        if (project.id, event.event_date) in recorded:
            continue
        minutes = None
        if event.start_time and event.end_time and (event.event_end_date is None or event.event_end_date == event.event_date):
            span = (event.end_time.hour * 60 + event.end_time.minute) - (event.start_time.hour * 60 + event.start_time.minute)
            minutes = span if 1 <= span <= time_math.MAX_ENTRY_MINUTES else None
        result.append(Suggestion(event=event, project=project, minutes=minutes))
    return result


# ── Stundennachweis aus der Zeiterfassung (1.19 P7, Brief 77) ────────────


def timesheet_entries(db: Session, user: CurrentUser, flt: EntryFilter) -> tuple[list[TimeEntry], dict[int, Project], dict[int, ActivityType], EntryAccess]:
    """Sichtbare Einträge für den Stundennachweis (dieselbe Sicht wie Liste und Auswertung), höchstens
    EXPORT_MAX_ROWS."""
    access = access_for(db, user)
    entries = list(db.scalars(_filtered(access, flt).order_by(TimeEntry.work_date, TimeEntry.id).limit(EXPORT_MAX_ROWS + 1)))
    if len(entries) > EXPORT_MAX_ROWS:
        raise TimeError("too_many_rows", status=409, params={"max": EXPORT_MAX_ROWS})
    tenant_id = user.current_tenant_id
    return (entries, _projects(db, tenant_id, {row.project_id for row in entries}),
            _activities(db, tenant_id, {row.activity_type_id for row in entries}), access)
