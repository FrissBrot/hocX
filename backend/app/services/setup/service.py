"""Einrichtungs-Assistent (hocX 1.11, Plan 2026-11-30 §1-§3, §6): Zustand je Konto berechnen,
Schritte von Hand setzen, Karte, Modus, Team-Ansicht, Erinnern und die AVV-Sperre.

Gesamtstatus eines Schritts: aus den Daten erledigt > von Hand gesetzt > offen. Die Datenlage
überstimmt «übersprungen» und «nicht nötig».

Modi (``tenant.setup_mode``):
- ``wizard``: neue Vereine. Willkommen, Assistent, Karte; harte AVV-Sperre für Import/Einladung.
- ``card``: Bestandsvereine. Kein Willkommen; Karte nur für Konten mit ``settings.manage``, für
  andere nur bei offener MFA-Pflicht (E9). Schritte ohne Ableitung gelten als erledigt. Konten, die
  nach dem Update angelegt wurden, bekommen ihren persönlichen Assistenten trotzdem (E5).
- ``off``: ausgeblendet; die Seite bleibt erreichbar (Suche).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.mfa_policy import account_requires_mfa
from app.core.permissions import P
from app.core.security import CurrentUser, load_role_permissions
from app.models import AccountToken, AppUser, SetupPerson, SetupStepState, Tenant, TenantFeature
from app.services import dpa_service
from app.services.audit_service import AuditService
from app.services.setup import catalog, derive
from app.services.setup.catalog import SetupContext, Step

MODES = ("wizard", "card", "off")
CARD_REMINDER_AFTER = timedelta(days=14)
REMIND_INTERVAL = timedelta(days=7)
NEXT_STEPS_ADMIN = 3
NEXT_STEPS_MEMBER = 2

audit = AuditService()


def _now() -> datetime:
    return datetime.now(UTC)


# ── Kontext ────────────────────────────────────────────────────────────────────────────


@dataclass
class _Tenant:
    row: Tenant
    enabled_at: dict[str, datetime]


def _tenant(db: Session, tenant_id: int) -> _Tenant:
    row = db.get(Tenant, tenant_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")
    enabled = dict(db.execute(select(TenantFeature.feature_code, TenantFeature.enabled_at).where(TenantFeature.tenant_id == tenant_id)).all())
    return _Tenant(row=row, enabled_at=enabled)


def context_for_user(db: Session, user: CurrentUser) -> SetupContext:
    return SetupContext(
        permissions=frozenset(user.permissions), features_full=frozenset(user.current_tenant_features),
        features_read_only=frozenset(user.current_tenant_read_only_features),
        mfa_required=account_requires_mfa(db, user.user_id, permissions=user.permissions, tenant_id=user.current_tenant_id),
    )


def context_for_account(db: Session, tenant_id: int, user_id: int, features_full: frozenset[str], features_read_only: frozenset[str]) -> SetupContext:
    permissions = load_role_permissions(db, user_id)[0]
    return SetupContext(
        permissions=permissions, features_full=features_full, features_read_only=features_read_only,
        mfa_required=account_requires_mfa(db, user_id, permissions=permissions, tenant_id=tenant_id),
    )


def _is_new_account(db: Session, tenant: Tenant, user_id: int) -> bool:
    """Konto nach dem Beginn der Einrichtung angelegt (Entscheid E5: persönlicher Assistent auch in
    Bestandsvereinen)."""
    created = db.scalar(select(AppUser.created_at).where(AppUser.id == user_id, AppUser.tenant_id == tenant.id))
    return created is not None and created > tenant.setup_started_at


def _manual_rows(db: Session, tenant_id: int, user_id: int | None) -> dict[tuple[str, bool], SetupStepState]:
    """Von Hand gesetzte Status: Vereinsschritte (user_id NULL) und die des Kontos."""
    conditions = [SetupStepState.user_id.is_(None)]
    if user_id is not None:
        conditions.append(SetupStepState.user_id == user_id)
    rows = db.scalars(select(SetupStepState).where(SetupStepState.tenant_id == tenant_id, or_(*conditions))).all()
    return {(row.step_key, row.user_id is not None): row for row in rows}


def _names(db: Session, tenant_id: int, user_ids: set[int]) -> dict[int, str]:
    if not user_ids:
        return {}
    return dict(db.execute(select(AppUser.id, AppUser.display_name).where(AppUser.tenant_id == tenant_id, AppUser.id.in_(user_ids))).all())


# ── Zustand eines Schritts ───────────────────────────────────────────────────────────────


def _feature_state(step: Step, ctx: SetupContext, tenant: _Tenant, open_: bool) -> str | None:
    """included | locked | new; None = ausblenden (Downgrade und noch nicht erledigt)."""
    if step.feature is None:
        return "included"
    if step.feature in ctx.features_full:
        enabled = tenant.enabled_at.get(step.feature)
        if open_ and enabled is not None and enabled > tenant.row.setup_started_at:
            return "new"
        return "included"
    if step.feature in ctx.features_read_only:
        return None if open_ else "included"
    return "locked"


def _evaluate(
    step: Step, *, ctx: SetupContext, tenant: _Tenant, derived: tuple[bool, dict | None], manual: SetupStepState | None,
    legacy: bool, statuses: dict[str, str], names: dict[int, str],
) -> dict[str, Any] | None:
    done, detail = derived
    if done:
        status_, source = "done", "derived"
    elif manual is not None:
        status_, source = manual.status, "manual"
    elif legacy and (step.manual_only or step.legacy_done_without_data):
        # Bestandsverein: was sich nicht ableiten lässt, gilt als erledigt (Plan §6)
        status_, source = "done", "legacy"
    else:
        status_, source = "open", None
    open_ = status_ in ("open", "skipped")
    feature_state = _feature_state(step, ctx, tenant, open_)
    if feature_state is None:
        return None
    required = step.required(ctx)
    missing = [permission for permission in step.permissions if not ctx.can(permission)]
    permitted = not missing and (step.feature is None or step.feature in ctx.features_full)
    if step.scope == "tenant":
        permitted = permitted and ctx.manages_settings
    blockers = [key for key in step.blocked_by if tenant.row.setup_mode == "wizard" and statuses.get(key) != "done"]
    return {
        "key": step.key, "group": step.group, "scope": step.scope, "status": status_, "source": source,
        "detail": detail, "set_by": names.get(manual.set_by_user_id) if manual is not None and manual.set_by_user_id else None,
        "set_at": manual.set_at if manual is not None and source == "manual" else None,
        "choice": dict(manual.choice or {}) if manual is not None else {},
        "feature": step.feature, "feature_state": feature_state, "required": required,
        "can_skip": not required and not step.derived_only, "can_mark_not_needed": step.not_needed_allowed and not required,
        "blocked_by": list(step.blocked_by), "blocked": bool(blockers), "permitted": permitted,
        "missing_permissions": missing, "desktop_preferred": step.desktop_preferred, "minutes": step.minutes,
        "derivable": not step.manual_only,
    }


def evaluate_steps(
    db: Session, *, tenant: _Tenant, user_id: int, ctx: SetupContext, include_tenant: bool,
    tenant_facts: dict[str, Any] | None = None, person_facts: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    row = tenant.row
    manual = _manual_rows(db, row.id, user_id)
    names = _names(db, row.id, {state.set_by_user_id for state in manual.values() if state.set_by_user_id})
    tenant_legacy = row.setup_mode == "card"
    person_legacy = tenant_legacy and not _is_new_account(db, row, user_id)
    steps: list[dict[str, Any]] = []
    statuses: dict[str, str] = {}
    if include_tenant:
        facts = tenant_facts if tenant_facts is not None else derive.tenant_facts(db, row, user_id)
        for step in catalog.TENANT_STEPS:
            item = _evaluate(
                step, ctx=ctx, tenant=tenant, derived=derive.tenant_step_done(step.key, facts), manual=manual.get((step.key, False)),
                legacy=tenant_legacy, statuses=statuses, names=names,
            )
            if item is not None:
                statuses[step.key] = item["status"]
                steps.append(item)
    pfacts = person_facts if person_facts is not None else derive.person_facts(db, row.id, [user_id]).get(user_id, {})
    for step in catalog.PERSON_STEPS:
        if not step.applies(ctx):
            continue
        item = _evaluate(
            step, ctx=ctx, tenant=tenant, derived=(derive.person_step_done(step.key, pfacts), None), manual=manual.get((step.key, True)),
            legacy=person_legacy, statuses=statuses, names=names,
        )
        if item is not None:
            steps.append(item)
    return steps


def _progress(steps: list[dict[str, Any]]) -> dict[str, int]:
    counted = [step for step in steps if step["feature_state"] != "locked"]
    done = sum(1 for step in counted if step["status"] in ("done", "not_needed"))
    open_ = sum(1 for step in counted if step["status"] in ("open", "skipped"))
    return {"done": done, "total": len(counted), "open": open_}


def _next_steps(steps: list[dict[str, Any]], *, limit: int, derivable_only: bool) -> list[str]:
    candidates = [
        step for step in steps
        if step["feature_state"] != "locked" and step["status"] in ("open", "skipped") and (step["derivable"] or not derivable_only)
    ]
    # «Neu im Abo» zuerst, dann offen vor übersprungen, sonst Katalogreihenfolge
    candidates.sort(key=lambda step: (step["feature_state"] != "new", step["status"] != "open"))
    return [step["key"] for step in candidates[:limit]]


def _person(db: Session, user_id: int) -> SetupPerson | None:
    return db.get(SetupPerson, user_id)


def _card(
    *, row: Tenant, person: SetupPerson | None, ctx: SetupContext, steps: list[dict[str, Any]], is_new: bool,
) -> dict[str, Any]:
    open_steps = [step for step in steps if step["feature_state"] != "locked" and step["status"] in ("open", "skipped")]
    if row.setup_mode == "off":
        relevant = False
    elif row.setup_mode == "wizard" or ctx.manages_settings or is_new:
        relevant = True
    else:
        # Kartenmodus, Mitglied: nur bei offener MFA-Pflicht (Entscheid E9)
        relevant = any(step["key"] == "security" and step["required"] for step in open_steps)
    hidden = person is not None and person.card_hidden_at is not None
    reminder_due = bool(
        relevant and hidden and open_steps and person.card_hide_reminder_shown_at is None
        and person.card_hidden_at <= _now() - CARD_REMINDER_AFTER
    )
    return {"visible": bool(relevant and open_steps and (not hidden or reminder_due)), "hidden": hidden, "reminder_due": reminder_due}


def state(db: Session, user: CurrentUser) -> dict[str, Any]:
    """``GET /api/setup``: alles, was Assistent, Karte und Einstellungsseite brauchen."""
    tenant = _tenant(db, user.current_tenant_id)
    row = tenant.row
    ctx = context_for_user(db, user)
    steps = evaluate_steps(db, tenant=tenant, user_id=user.user_id, ctx=ctx, include_tenant=ctx.manages_settings)
    person = _person(db, user.user_id)
    is_new = _is_new_account(db, row, user.user_id)
    legacy_admin_card = row.setup_mode == "card" and not is_new
    welcome_pending = row.setup_mode != "off" and (person is None or person.welcome_seen_at is None) and (row.setup_mode == "wizard" or is_new)
    limit = NEXT_STEPS_ADMIN if ctx.manages_settings else NEXT_STEPS_MEMBER
    return {
        "mode": row.setup_mode,
        "started_at": row.setup_started_at,
        "steps": steps,
        "progress": _progress(steps),
        "next": _next_steps(steps, limit=limit, derivable_only=legacy_admin_card),
        "card": _card(row=row, person=person, ctx=ctx, steps=steps, is_new=is_new),
        "welcome_pending": welcome_pending,
        "wizard_finished": person is not None and person.wizard_finished_at is not None,
        "can_manage": ctx.manages_settings,
    }


def summary(db: Session, user: CurrentUser) -> dict[str, Any]:
    full = state(db, user)
    titles = {step["key"]: step for step in full["steps"]}
    return {
        "mode": full["mode"], "progress": full["progress"], "card": full["card"], "welcome_pending": full["welcome_pending"],
        "next": [{"key": key, "group": titles[key]["group"], "feature_state": titles[key]["feature_state"]} for key in full["next"]],
    }


# ── Schritt von Hand setzen ─────────────────────────────────────────────────────────────


def _step_error(status_code: int, code: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": code})


def set_step(db: Session, user: CurrentUser, key: str, new_status: str, choice: dict[str, Any] | None) -> dict[str, Any]:
    from app.core.security import require_feature, require_permission

    step = catalog.get(key)
    if step is None:
        raise _step_error(status.HTTP_404_NOT_FOUND, "unknown_step")
    ctx = context_for_user(db, user)
    if step.scope == "tenant":
        require_permission(user, P.SETTINGS_MANAGE)
        for permission in step.permissions:
            require_permission(user, permission)
        if step.feature is not None:
            require_feature(user, step.feature)
        owner_id = None
    else:
        if not step.applies(ctx):
            raise _step_error(status.HTTP_404_NOT_FOUND, "unknown_step")
        owner_id = user.user_id
    required = step.required(ctx)
    if step.derived_only and new_status != "open":
        # AVV gilt nur mit echter Annahme (POST /dpa/accept), nie von Hand
        raise _step_error(status.HTTP_422_UNPROCESSABLE_CONTENT, "derived_only")
    if new_status == "not_needed" and (required or not step.not_needed_allowed):
        raise _step_error(status.HTTP_422_UNPROCESSABLE_CONTENT, "not_needed_not_allowed")
    if new_status == "skipped" and required:
        raise _step_error(status.HTTP_422_UNPROCESSABLE_CONTENT, "skip_not_allowed")
    tenant_id = user.current_tenant_id
    owner_filter = SetupStepState.user_id.is_(None) if owner_id is None else SetupStepState.user_id == owner_id
    before = db.scalar(select(SetupStepState.status).where(SetupStepState.tenant_id == tenant_id, owner_filter, SetupStepState.step_key == key))
    if new_status == "open":
        db.execute(delete(SetupStepState).where(SetupStepState.tenant_id == tenant_id, owner_filter, SetupStepState.step_key == key))
    else:
        values = {
            "tenant_id": tenant_id, "user_id": owner_id, "step_key": key, "status": new_status, "choice": choice or {},
            "set_by_user_id": user.user_id, "set_at": func.now(),
        }
        db.execute(
            insert(SetupStepState).values(**values).on_conflict_do_update(
                constraint="uq_setup_step_state",
                set_={"status": new_status, "choice": choice or {}, "set_by_user_id": user.user_id, "set_at": func.now()},
            )
        )
    if (before or "open") != new_status:
        audit.log(
            db, action="setup.step_status_changed", actor=user, entity_type="setup_step", commit=False,
            details={"step": key, "scope": step.scope, "before": before or "open", "after": new_status},
        )
    db.commit()
    tenant = _tenant(db, tenant_id)
    steps = evaluate_steps(db, tenant=tenant, user_id=user.user_id, ctx=ctx, include_tenant=step.scope == "tenant")
    return next(item for item in steps if item["key"] == key)


# ── Konto: Willkommen, Abschluss, Karte ─────────────────────────────────────────────────


def _upsert_person(db: Session, user: CurrentUser, values: dict[str, Any], on_update: dict[str, Any] | None = None) -> None:
    statement = insert(SetupPerson).values(tenant_id=user.current_tenant_id, user_id=user.user_id, **values)
    db.execute(statement.on_conflict_do_update(
        index_elements=[SetupPerson.user_id],
        # Nur die eigene Zeile im eigenen Mandanten (Primärschlüssel ist das Konto)
        set_={**(on_update if on_update is not None else values), "updated_at": func.now()},
        where=SetupPerson.tenant_id == user.current_tenant_id,
    ))


def mark_welcome_seen(db: Session, user: CurrentUser) -> None:
    _upsert_person(db, user, {"welcome_seen_at": func.now()}, {"welcome_seen_at": func.coalesce(SetupPerson.welcome_seen_at, func.now())})
    db.commit()


def mark_finished(db: Session, user: CurrentUser) -> None:
    _upsert_person(
        db, user, {"welcome_seen_at": func.now(), "wizard_finished_at": func.now()},
        {"welcome_seen_at": func.coalesce(SetupPerson.welcome_seen_at, func.now()), "wizard_finished_at": func.now()},
    )
    db.commit()


def set_card(db: Session, user: CurrentUser, *, hidden: bool, reminder_shown: bool) -> None:
    values: dict[str, Any] = {"card_hidden_at": func.now() if hidden else None}
    if hidden:
        # Neu ausgeblendet: die Erinnerung nach 14 Tagen gilt wieder (einmal)
        values["card_hide_reminder_shown_at"] = None
    if reminder_shown:
        values = {"card_hide_reminder_shown_at": func.now()}
    _upsert_person(db, user, values)
    if hidden and not reminder_shown:
        audit.log(db, action="setup.card_hidden", actor=user, entity_type="setup_person", commit=False)
    db.commit()


def set_mode(db: Session, user: CurrentUser, mode: str) -> str:
    from app.core.security import require_permission

    require_permission(user, P.SETTINGS_MANAGE)
    row = db.get(Tenant, user.current_tenant_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")
    if row.setup_mode == "wizard" and mode != "wizard" and dpa_block_active(db, row.id):
        # Die AVV-Sperre hängt am Assistenten-Modus: verlassen erst nach der Annahme (Security-Review)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "dpa_required", "message": "Bitte zuerst den Auftragsbearbeitungsvertrag annehmen."},
        )
    if row.setup_mode != mode:
        audit.log(db, action="setup.mode_changed", actor=user, entity_type="tenant", commit=False, details={"before": row.setup_mode, "after": mode})
        row.setup_mode = mode
    db.commit()
    return row.setup_mode


# ── AVV-Sperre (Entscheid E2: nur im Modus «wizard») ──────────────────────────────────────


def dpa_block_active(db: Session, tenant_id: int) -> bool:
    mode = db.scalar(select(Tenant.setup_mode).where(Tenant.id == tenant_id))
    if mode != "wizard":
        return False
    current = dpa_service.current_version(db)
    return current is not None and not dpa_service.has_accepted(db, tenant_id, current.id)


def ensure_dpa_accepted(db: Session, tenant_id: int) -> None:
    """Import und Einladung erst nach angenommenem AVV - nur für Vereine im Assistenten-Modus.
    Antwort 409 ``dpa_required`` (das Frontend führt zum Schritt «Vertrag & Datenschutz»)."""
    if dpa_block_active(db, tenant_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "dpa_required", "message": "Bitte zuerst den Auftragsbearbeitungsvertrag annehmen."},
        )


# ── Team-Ansicht und Erinnern ───────────────────────────────────────────────────────────


def _open_invites(db: Session, tenant_id: int) -> set[int]:
    return set(db.scalars(
        select(AccountToken.user_id).where(
            AccountToken.tenant_id == tenant_id, AccountToken.purpose.in_(derive.INVITE_PURPOSES),
            AccountToken.used_at.is_(None), AccountToken.revoked_at.is_(None),
            or_(AccountToken.expires_at.is_(None), AccountToken.expires_at > func.now()),
        )
    ))


def _team_accounts(db: Session, tenant_id: int) -> tuple[list[AppUser], set[int]]:
    """Aktive, nicht ausgetretene Konten mit Login oder offener Einladung."""
    invited = _open_invites(db, tenant_id)
    candidates = db.scalars(
        select(AppUser).where(AppUser.tenant_id == tenant_id, AppUser.is_active.is_(True), or_(AppUser.login_enabled.is_(True), AppUser.id.in_(invited or {0})))
        .order_by(AppUser.display_name, AppUser.id)
    ).all()
    return [account for account in candidates if not account.has_left], invited


def _remind_from(person: SetupPerson | None) -> datetime | None:
    if person is None or person.last_reminded_at is None:
        return None
    available = person.last_reminded_at + REMIND_INTERVAL
    return available if available > _now() else None


def team(db: Session, user: CurrentUser) -> dict[str, Any]:
    """Je Konto: Einladung angenommen/ausstehend (neutral), zweiter Faktor ja/nein, Kalender
    ja/nein (keine Gerätedaten), erledigte persönliche Schritte, ab wann erinnert werden kann."""
    from app.core.security import require_permission

    require_permission(user, P.SETTINGS_MANAGE)
    require_permission(user, P.ACCESS_MANAGE)
    tenant = _tenant(db, user.current_tenant_id)
    accounts, invited = _team_accounts(db, tenant.row.id)
    ids = [account.id for account in accounts]
    facts = derive.person_facts(db, tenant.row.id, ids)
    persons = {row.user_id: row for row in db.scalars(select(SetupPerson).where(SetupPerson.tenant_id == tenant.row.id, SetupPerson.user_id.in_(ids or [0])))}
    full, read_only = frozenset(user.current_tenant_features), frozenset(user.current_tenant_read_only_features)
    rows = []
    for account in accounts:
        pfacts = facts.get(account.id, {})
        accepted = bool(account.login_enabled)
        done = total = 0
        if accepted:
            ctx = context_for_account(db, tenant.row.id, account.id, full, read_only)
            steps = evaluate_steps(db, tenant=tenant, user_id=account.id, ctx=ctx, include_tenant=False, person_facts=pfacts)
            progress = _progress(steps)
            done, total = progress["done"], progress["total"]
        rows.append({
            "person_id": account.public_id, "display_name": account.display_name,
            "invite": "accepted" if accepted else "pending",
            "mfa": derive.person_step_done("security", pfacts), "calendar": derive.person_step_done("mobile", pfacts),
            "steps_done": done, "steps_total": total, "can_remind_from": _remind_from(persons.get(account.id)),
            "is_self": account.id == user.user_id,
        })
    return {"people": rows, "pending_invites": sum(1 for row in rows if row["invite"] == "pending")}


def claim_reminder_slot(db: Session, tenant_id: int, user_id: int) -> bool:
    """Wochensperre in der Datenbank (übersteht Neustarts, gilt über alle Worker): setzt
    ``last_reminded_at`` nur, wenn die letzte Erinnerung mindestens sieben Tage her ist."""
    db.execute(insert(SetupPerson).values(tenant_id=tenant_id, user_id=user_id).on_conflict_do_nothing(index_elements=[SetupPerson.user_id]))
    claimed = db.execute(
        update(SetupPerson)
        .where(
            SetupPerson.user_id == user_id, SetupPerson.tenant_id == tenant_id,
            or_(SetupPerson.last_reminded_at.is_(None), SetupPerson.last_reminded_at <= func.now() - REMIND_INTERVAL),
        )
        .values(last_reminded_at=func.now(), reminder_count=SetupPerson.reminder_count + 1, updated_at=func.now())
        .returning(SetupPerson.user_id)
    ).first()
    return claimed is not None


REMIND_LIMIT_REQUESTS_PER_HOUR = 20
REMIND_LIMIT_ACTOR_PER_HOUR = 30
REMIND_LIMIT_TENANT_PER_DAY = 100
REMINDER_KIND = "setup.reminder"


def remind(db: Session, user: CurrentUser, person_ids: list) -> list[dict[str, Any]]:
    """«Team erinnern»: je Person ``sent`` / ``too_soon`` / ``not_eligible``.

    - Konten mit Login und offenen persönlichen Schritten: Mail «Einrichtung abschliessen»
      (Kategorie ``setup_reminders``, abschaltbar; abgemeldet = ``not_eligible``).
    - Offene Einladung: die Einladung wird über den bestehenden neutralen Weg erneut gesendet
      (Entscheid E3), mit derselben Wochensperre.
    - Ausgetretene, inaktive, Personen ohne Login und ohne Einladung, das eigene Konto sowie
      fremde und unbekannte IDs: ``not_eligible`` (kein Existenz-Orakel).
    Wochensperre je Person in der Datenbank; dazu Rate-Limits je handelnder Person und je Verein.
    """
    from app.api.routes.participants import _ensure_invitable, _invite_one, _invite_preflight
    from app.core.rate_limit import enforce_rate_limit
    from app.core.security import require_permission
    from app.notifications import publish
    from app.notifications.dispatch import preference_enabled
    from app.services import public_id_service

    require_permission(user, P.SETTINGS_MANAGE)
    require_permission(user, P.ACCESS_MANAGE)
    # Kosten je Anfrage begrenzen (auch nicht berechtigte IDs kosten Abfragen)
    enforce_rate_limit(f"setup-remind-request:{user.user_id}", limit=REMIND_LIMIT_REQUESTS_PER_HOUR, period_seconds=3600)
    tenant_id = user.current_tenant_id
    tenant = _tenant(db, tenant_id)
    id_map = public_id_service.resolve_internal_ids(db, AppUser, person_ids, tenant_id=tenant_id)
    invited = _open_invites(db, tenant_id)
    full, read_only = frozenset(user.current_tenant_features), frozenset(user.current_tenant_read_only_features)
    results: list[dict[str, Any]] = []
    sent: list[int] = []
    for public_id in dict.fromkeys(person_ids):
        account = db.get(AppUser, id_map[public_id]) if public_id in id_map else None
        outcome = "not_eligible"
        if account is not None and account.tenant_id == tenant_id and account.id != user.user_id and account.is_active and not account.has_left:
            pending_invite = not account.login_enabled and account.id in invited
            eligible = False
            if account.login_enabled and (account.email or "").strip() and preference_enabled(db, account.id, "setup_reminders"):
                ctx = context_for_account(db, tenant_id, account.id, full, read_only)
                steps = evaluate_steps(db, tenant=tenant, user_id=account.id, ctx=ctx, include_tenant=False)
                eligible = _progress(steps)["open"] > 0
            elif pending_invite and user.can(P.PARTICIPANTS_MANAGE) and not dpa_block_active(db, tenant_id):
                try:
                    _ensure_invitable(db, user, account)  # prüft nur, schreibt nichts
                    eligible = True
                except HTTPException as exc:
                    if isinstance(exc.detail, dict) and exc.detail.get("code") == "email_not_configured":
                        raise
            if eligible:
                enforce_rate_limit(f"setup-remind-actor:{user.user_id}", limit=REMIND_LIMIT_ACTOR_PER_HOUR, period_seconds=3600)
                enforce_rate_limit(f"setup-remind-tenant:{tenant_id}", limit=REMIND_LIMIT_TENANT_PER_DAY, period_seconds=86400)
                if pending_invite:
                    # Step-up und Einladungs-Limit VOR der Wochensperre, sonst wäre die Woche verbraucht
                    _invite_preflight(db, user, account)
                if not claim_reminder_slot(db, tenant_id, account.id):
                    outcome = "too_soon"
                elif pending_invite:
                    db.commit()  # Sperre festhalten, auch wenn der Versand danach scheitert
                    try:
                        _invite_one(db, user, account, count_rate_limit=False)  # neutraler Weg wie «Erneut einladen»
                        outcome = "sent"
                    except HTTPException as exc:
                        if exc.status_code == 429 or (isinstance(exc.detail, dict) and exc.detail.get("code") in ("step_up_required", "email_not_configured")):
                            raise
                else:
                    publish(db, kind=REMINDER_KIND, tenant_id=tenant_id, recipient_ids=[account.id], dedupe=_now().date().isoformat())
                    outcome = "sent"
                db.commit()
            if outcome == "sent":
                sent.append(account.id)
        results.append({"person_id": public_id, "result": outcome})
    if sent:
        audit.log(db, action="setup.reminder_sent", actor=user, entity_type="setup_person", details={"user_ids": sent, "count": len(sent)})
    return results


DESKTOP_LINK_KIND = "setup.desktop_link"
DESKTOP_LINK_LIMIT_PER_HOUR = 3


def send_desktop_link(db: Session, user: CurrentUser, step: str | None) -> None:
    """«Link an meine E-Mail» (mobil): Mail an die eigene Login-Adresse mit ``/setup?step=<key>``,
    ohne Token. Höchstens dreimal pro Stunde je Konto. Ein unbekannter Schritt wird verworfen."""
    from app.core.rate_limit import enforce_rate_limit
    from app.notifications import publish

    if step is not None and catalog.get(step) is None:
        raise _step_error(422, "unknown_step")
    account = db.get(AppUser, user.user_id)
    if account is None or not (account.email or "").strip():
        raise _step_error(409, "no_email")
    enforce_rate_limit(f"setup-desktop-link:{user.user_id}", limit=DESKTOP_LINK_LIMIT_PER_HOUR, period_seconds=3600)
    publish(db, kind=DESKTOP_LINK_KIND, tenant_id=user.current_tenant_id, recipient_ids=[user.user_id], payload={"step": step or ""})
    _upsert_person(db, user, {"desktop_link_sent_at": _now()}, {"desktop_link_sent_at": _now()})
    db.commit()
