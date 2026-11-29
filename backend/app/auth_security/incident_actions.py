"""Aktionen im Vorfall (1.7, Plan 2026-11-23 Schritt 7, User-Entscheide 2026-11-27 F1 b / F2 a).

Alle nur für Plattform-Owner, mit Passkey (Zweck ``security-incident``) und Audit - die Routen stehen
in ``app/api/routes/admin_auth_security.py``. Je Aktion ein Zeitleisten-Eintrag (Migration 0292).

- **Mandanten informieren:** Mail (``security.incident_notice``, bestehender Versand über
  ``app.notifications``) an die Vereins-Admins der beteiligten Mandanten. Jeder Verein bekommt nur
  seine eigenen Zahlen (Fehlversuche, betroffene Konten) und den Zeitraum - keine Pseudonyme, keine
  Netze, keine anderen Vereine, kein Freitext. Einmal je Vorfall, Verein und Person (Dedupe).
- **Gerät widerrufen:** bei Konto-Vorfällen die vertrauenswürdigen Geräte des betroffenen Kontos
  (einzeln oder alle, samt Sitzungen auf diesem Gerät); bei Admin-Vorfällen einen Passkey des
  Plattform-Admins sperren (``locked_at``, wie bei einem zurückgelaufenen Zähler). Das Konto hinter
  einem Pseudonym wird nur intern aufgelöst, die Antwort enthält keine Namen oder Adressen.
- **Admin-Sessions beenden:** ``platform_admin.session_revoke_at`` des betroffenen Admins.
- **Das war ich:** eigener Admin-Vorfall → als Fehlalarm abschliessen.

SQL nur mit gebundenen Parametern; Bereichsbedingungen sind feste Fragmente aus ``incidents``.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth_security import incidents

TENANT_CANDIDATES = 20
MAX_RESOLVED_ACCOUNTS = 5
NOTICE_KIND = "security.incident_notice"
SELF_CONFIRM_NOTE = "Das war ich (eigene Aktion, als Fehlalarm abgeschlossen)"


def _admin_target(row) -> int | None:
    rules = incidents._rules(row)
    if any(rule in incidents.ADMIN_RULES for rule in rules) and str(row.subject or "").isdigit() and len(str(row.subject)) <= 18:
        return int(row.subject)
    return None


def _account_subject(row) -> str | None:
    if row.rule in incidents.ACCOUNT_RULES and incidents._is_hex(row.subject):
        return row.subject
    return None


# ── Mandanten informieren ─────────────────────────────────────────────────────────────────


def tenant_candidates(db: Session, row) -> list[dict]:
    """Beteiligte Mandanten mit ihren eigenen Zahlen im Bereich und Zeitraum des Vorfalls (höchstens
    20, meiste Fehlversuche zuerst), dazu ein direkt verknüpfter Mandant (Regel «tenant»)."""
    start, end = incidents._window(row)
    scope = incidents.scope_for(row.rule, row.subject)
    rows = db.execute(
        text(  # sql-ok: nur feste Fragmente aus incidents.scope_for, Werte gebunden
            "SELECT t.id, t.public_id, t.name, count(*) FILTER (WHERE e.outcome = 'failure') AS failures, "
            "count(DISTINCT e.subject_hash) AS accounts FROM auth_event e JOIN tenant t ON t.id = e.tenant_id "
            f"WHERE e.ts >= :start AND e.ts < :end AND {scope.sql} "  # sql-ok: feste Fragmente
            "GROUP BY t.id, t.public_id, t.name ORDER BY failures DESC, t.id LIMIT :limit"
        ),
        {**scope.params, "start": start, "end": end, "limit": TENANT_CANDIDATES},
    ).mappings().all()
    result = [dict(item) for item in rows]
    if row.tenant_id and all(item["id"] != row.tenant_id for item in result):
        linked = db.execute(text("SELECT id, public_id, name FROM tenant WHERE id = :id"), {"id": row.tenant_id}).mappings().first()
        if linked:
            result.append({**dict(linked), "failures": 0, "accounts": 0})
    notified = {
        item.to_value: item.created_at
        for item in db.execute(
            text("SELECT to_value, max(created_at) AS created_at FROM security_incident_activity "
                 "WHERE incident_id = :id AND kind = 'tenant_notified' GROUP BY to_value"),
            {"id": row.id},
        )
    }
    for item in result:
        item["notified_at"] = notified.get(str(item["public_id"]))
    return result


def _tenant_admin_ids(db: Session, tenant_id: int) -> list[int]:
    """Vereins-Admins: Standardrolle admin oder eigene Rolle mit access.manage/settings.manage (wie
    read_service, Security-Review N2); aktiv, mit Login und Adresse."""
    return [
        int(user_id)
        for user_id in db.scalars(
            text(
                "SELECT DISTINCT u.id FROM app_user u JOIN user_role ur ON ur.user_id = u.id AND ur.tenant_id = u.tenant_id "
                "JOIN tenant_role r ON r.id = ur.role_id AND r.tenant_id = u.tenant_id "
                "WHERE u.tenant_id = :tenant_id AND u.is_active AND u.login_enabled AND coalesce(btrim(u.email), '') <> '' "
                "AND (u.left_at IS NULL OR u.left_at >= (now() AT TIME ZONE 'Europe/Zurich')::date) "
                "AND (r.system_key = 'admin' OR EXISTS (SELECT 1 FROM tenant_role_permission p "  # rbac-ok: Standardrolle admin hat all_permissions ohne Einzelzeilen
                "WHERE p.role_id = r.id AND p.permission_key IN ('access.manage', 'settings.manage'))) ORDER BY u.id"
            ),
            {"tenant_id": tenant_id},
        )
    ]


def notify_tenants(db: Session, incident_id: int, tenant_public_ids: list[uuid.UUID], *, admin_id: int) -> list[dict]:
    """Mail an die Vereins-Admins der gewählten, am Vorfall beteiligten Mandanten (ohne Commit des
    Aufrufers - committet selbst). Liefert je Mandant interne ID, öffentliche ID und Empfängerzahl."""
    from app.notifications import publish

    row = incidents._row(db, incident_id, lock=True)
    candidates = {str(item["public_id"]): item for item in tenant_candidates(db, row)}
    wanted = list(dict.fromkeys(str(value) for value in tenant_public_ids))
    if not wanted:
        raise incidents.IncidentConflict("no_tenant", "Kein Mandant gewählt.")
    unknown = [value for value in wanted if value not in candidates]
    if unknown:
        # fremde oder unbeteiligte Mandanten: dieselbe Antwort, keine Auskunft über Existenz
        raise incidents.IncidentConflict("tenant_not_involved", "Der Mandant ist an diesem Vorfall nicht beteiligt.")
    start, end = incidents._window(row)
    now = datetime.now(UTC)
    results = []
    for public_id in wanted:
        item = candidates[public_id]
        recipients = _tenant_admin_ids(db, int(item["id"]))
        created = publish(
            db, kind=NOTICE_KIND, tenant_id=int(item["id"]), recipient_ids=recipients,
            payload={
                "at": now.isoformat(), "rule": row.rule, "start": start.isoformat(), "end": end.isoformat(),
                "failures": int(item["failures"] or 0), "accounts": int(item["accounts"] or 0),
                "incident": f"INC-{row.id:04d}",
            },
            dedupe=f"incident:{row.id}",
        )
        if created:
            # nur wenn wirklich jemand benachrichtigt wurde: sonst gälte der Verein als informiert,
            # obwohl er keinen Vereins-Admin mit Adresse hat oder die Mail schon früher ging
            incidents._activity(db, row.id, "tenant_notified", admin_id=admin_id, from_value=str(created), to_value=public_id)
        results.append({"tenant_id": int(item["id"]), "tenant": public_id, "name": item["name"], "recipients": len(recipients), "created": created})
    incidents._touch(db, row.id)
    db.commit()
    return results


# ── Gerät widerrufen ──────────────────────────────────────────────────────────────────────


def _resolve_account(db: Session, row) -> dict | None:
    """Konten hinter dem Pseudonym eines Konto-Vorfalls: ``{"users": [ids], "admin": id | None}``.
    Dieselbe Login-Adresse kann zugleich ein Vereinskonto und ein Plattform-Admin sein - dann beide
    (User-Entscheid 2026-11-28), sonst blieben die Geräte des einen Kontos unerreichbar.
    Zuerst über Ereignisse mit Kontobezug im Bereich (ohne Zeitgrenze innerhalb der Aufbewahrung),
    sonst das volle Pseudonym gegen die Login-Adressen rechnen (wie «Person auflösen»)."""
    subject = _account_subject(row)
    if subject is None:
        return None
    scope = incidents.scope_for(row.rule, subject)
    found = db.execute(
        text(  # sql-ok: nur feste Fragmente aus incidents.scope_for, Werte gebunden
            "SELECT array_remove(array_agg(DISTINCT e.actor_user_id), NULL) AS users, "
            "array_remove(array_agg(DISTINCT e.platform_admin_id), NULL) AS admins, max(e.subject_hash) AS full_hash "
            f"FROM auth_event e WHERE {scope.sql}"  # sql-ok: feste Fragmente
        ),
        scope.params,
    ).mappings().one()
    users = sorted(int(value) for value in found["users"] or [])[:MAX_RESOLVED_ACCOUNTS]
    admin = min(int(value) for value in found["admins"]) if found["admins"] else None
    if not users and admin is None and found["full_hash"]:
        from app.api.routes.admin_auth_security import _resolve_by_hash

        for admin_first in (False, True):
            hit = _resolve_by_hash(db, found["full_hash"], admin_first=admin_first)
            if hit and hit[0] == "user" and hit[1] not in users:
                users.append(hit[1])
            elif hit and hit[0] == "admin":
                admin = hit[1]
    if not users and admin is None:
        return None
    return {"users": users, "admin": admin}


def _device_cutoff() -> datetime:
    from app.core.config import settings

    return datetime.now(UTC) - timedelta(days=settings.auth_device_ttl_days)


def revoke_target(db: Session, row) -> dict | None:
    """``{"users": [ids], "admin": id | None}``: Admin-Vorfall → nur der Admin; Konto-Vorfall → die
    Vereinskonten hinter dem Pseudonym und, bei gleicher Login-Adresse, zusätzlich der Plattform-Admin."""
    admin = _admin_target(row)
    if admin is not None:
        return {"users": [], "admin": admin}
    return _resolve_account(db, row)


def _passkeys(db: Session, admin: int, *, viewer_admin_id: int | None) -> list[dict]:
    """Passkeys eines Plattform-Admins. Die frei gewählte Bezeichnung kann Namen oder Adressen
    enthalten (Security-Review 1.7, H2): Nur der Besitzer selbst bekommt sie, andere Owner sehen
    ``label = None`` und unterscheiden über die laufende Nummer (Reihenfolge der Einrichtung),
    Einrichtungsdatum und letzte Verwendung."""
    own = viewer_admin_id is not None and viewer_admin_id == admin
    return [
        {"id": item.public_id, "number": number, "label": item.label if own else None, "created_at": item.created_at,
         "last_used_at": item.last_used_at, "locked": item.locked_at is not None}
        for number, item in enumerate(db.execute(
            text("SELECT public_id, label, created_at, last_used_at, locked_at FROM user_mfa_factor "
                 "WHERE platform_admin_id = :admin AND factor_type = 'webauthn' ORDER BY created_at, id"),
            {"admin": admin},
        ), start=1)
    ]


def devices(db: Session, incident_id: int, *, admin_id: int | None = None) -> dict:
    """Widerrufbare Geräte bzw. Passkeys der betroffenen Konten, ohne Namen oder Adressen. ``items``
    gehört zu ``kind``; ``passkeys`` sind zusätzlich die Passkeys eines Plattform-Admins mit derselben
    Login-Adresse wie das Vereinskonto eines Konto-Vorfalls (sonst leer)."""
    row = incidents._row(db, incident_id)
    target = revoke_target(db, row)
    if target is None:
        return {"kind": None, "items": [], "passkeys": []}
    if not target["users"]:
        return {"kind": "passkey", "items": _passkeys(db, target["admin"], viewer_admin_id=admin_id), "passkeys": []}
    start, end = incidents._window(row)
    scope = incidents.scope_for(row.rule, row.subject)
    items = [
        {"id": item.public_id, "browser": item.user_agent_family, "country": item.last_country, "created_at": item.created_at,
         "last_seen_at": item.last_seen_at, "seen_in_incident": bool(item.seen)}
        for item in db.execute(
            text(  # sql-ok: nur feste Fragmente aus incidents.scope_for, Werte gebunden
                "SELECT d.public_id, d.user_agent_family, d.last_country, d.created_at, d.last_seen_at, "
                "EXISTS (SELECT 1 FROM auth_event e WHERE e.device_hash = d.device_hash AND e.ts >= :start AND e.ts < :end "
                f"AND {scope.sql}) AS seen "  # sql-ok: feste Fragmente
                "FROM auth_known_device d WHERE d.user_id = ANY(:users) AND d.revoked_at IS NULL AND d.last_seen_at >= :cutoff "
                "ORDER BY d.last_seen_at DESC LIMIT 50"
            ),
            {**scope.params, "start": start, "end": end, "users": target["users"], "cutoff": _device_cutoff()},
        )
    ]
    return {"kind": "device", "items": items, "passkeys": _passkeys(db, target["admin"], viewer_admin_id=admin_id) if target["admin"] is not None else []}


def _lock_passkey(db: Session, row, admin: int, device_id: uuid.UUID, *, admin_id: int, now: datetime) -> dict | None:
    """Passkey des Plattform-Admins sperren; None, wenn die ID keiner seiner Passkeys ist."""
    factor = db.execute(
        text("SELECT id, locked_at FROM user_mfa_factor WHERE public_id = :id AND platform_admin_id = :admin AND factor_type = 'webauthn' FOR UPDATE"),
        {"id": device_id, "admin": admin},
    ).first()
    if factor is None:
        return None
    if factor.locked_at is not None:
        raise incidents.IncidentConflict("already_revoked", "Dieser Passkey ist bereits gesperrt.")
    # Nie den letzten nutzbaren Passkey sperren: sonst sind Anmeldung und Step-up des Admins bis zum
    # CLI-Reset unmöglich (gleicher Schutz wie beim Entfernen, admin_mfa_service «last_passkey»).
    usable = [
        item.id for item in db.execute(
            text("SELECT id FROM user_mfa_factor WHERE platform_admin_id = :admin AND factor_type = 'webauthn' "
                 "AND locked_at IS NULL FOR UPDATE"),
            {"admin": admin},
        )
    ]
    if usable == [factor.id]:
        raise incidents.IncidentConflict("last_passkey", "Der letzte nutzbare Passkey lässt sich nicht sperren.")
    db.execute(text("UPDATE user_mfa_factor SET locked_at = :now, updated_at = :now WHERE id = :id"), {"id": factor.id, "now": now})
    incidents._activity(db, row.id, "device_revoked", admin_id=admin_id, from_value="passkey", to_value=str(device_id)[:8])
    incidents._touch(db, row.id)
    db.commit()
    return {"kind": "passkey", "count": 1, "admin_id": admin, "tenant_ids": []}


def revoke_device(db: Session, incident_id: int, device_id: uuid.UUID | None, *, admin_id: int) -> dict:
    """Ein Gerät (oder alle) des betroffenen Vereinskontos samt Sitzungen widerrufen bzw. einen Passkey
    des betroffenen Plattform-Admins sperren. Die ID wird nur unter den Konten dieses Vorfalls gesucht
    (fremde IDs: 404). «Alle» betrifft nur vertrauenswürdige Geräte, nie Passkeys. Liefert Art, Anzahl
    und betroffene Mandanten (für das Audit)."""
    from app.auth_security import sessions as auth_sessions

    row = incidents._row(db, incident_id, lock=True)
    target = revoke_target(db, row)
    if target is None:
        raise incidents.IncidentConflict("no_account", "Zu diesem Vorfall ist kein Konto bekannt.")
    users, admin = target["users"], target["admin"]
    now = datetime.now(UTC)
    if not users:
        if device_id is None:
            raise incidents.IncidentConflict("passkey_required", "Bitte einen Passkey wählen.")
        locked = _lock_passkey(db, row, admin, device_id, admin_id=admin_id, now=now)
        if locked is None:
            raise incidents.IncidentNotFound("passkey")
        return locked
    statement = "SELECT id, tenant_id FROM auth_known_device WHERE user_id = ANY(:users) AND revoked_at IS NULL"
    params: dict = {"users": users}
    if device_id is not None:
        statement += " AND public_id = :device"
        params["device"] = device_id
    found = db.execute(text(statement + " FOR UPDATE"), params).all()  # sql-ok: feste Fragmente aus dieser Funktion
    if not found and device_id is not None and admin is not None:
        # gleiche Login-Adresse auch als Plattform-Admin: die ID kann einer seiner Passkeys sein
        locked = _lock_passkey(db, row, admin, device_id, admin_id=admin_id, now=now)
        if locked is not None:
            return locked
    if not found:
        raise incidents.IncidentNotFound("device")
    device_ids = [item.id for item in found]
    db.execute(text("UPDATE auth_known_device SET revoked_at = :now WHERE id = ANY(:ids)"), {"ids": device_ids, "now": now})
    session_ids = list(db.scalars(text("SELECT id FROM auth_session WHERE device_id = ANY(:ids) AND revoked_at IS NULL"), {"ids": device_ids}))
    ended = auth_sessions.revoke(db, session_ids, reason="incident_device_revoked")
    incidents._activity(db, row.id, "device_revoked", admin_id=admin_id, from_value="device",
                        to_value="all" if device_id is None else str(device_id)[:8])
    incidents._touch(db, row.id)
    db.commit()
    return {"kind": "device", "count": len(device_ids), "sessions": ended, "tenant_ids": sorted({int(item.tenant_id) for item in found})}


# ── Admin-Sessions beenden, «Das war ich» ─────────────────────────────────────────────────


def end_admin_sessions(db: Session, incident_id: int, *, admin_id: int) -> dict:
    row = incidents._row(db, incident_id, lock=True)
    target = _admin_target(row)
    if target is None:
        raise incidents.IncidentConflict("no_admin", "Dieser Vorfall betrifft keinen Plattform-Admin.")
    updated = db.execute(text("UPDATE platform_admin SET session_revoke_at = now() WHERE id = :id RETURNING id"), {"id": target}).first()
    if updated is None:
        raise incidents.IncidentNotFound("admin")
    incidents._activity(db, row.id, "sessions_revoked", admin_id=admin_id)
    incidents._touch(db, row.id)
    db.commit()
    return {"admin_id": target, "self": target == admin_id}


SELF_CONFIRM_RULE = "admin_new_device"


def self_confirm(db: Session, incident_id: int, *, admin_id: int) -> dict:
    """«Das war ich»: der betroffene Admin bestätigt die eigene Anmeldung von einem neuen Gerät.
    Betrifft nur diese Regel (User-Entscheid 2026-11-28): Enthält der Vorfall nur sie, wird er als
    Fehlalarm abgeschlossen. Sind weitere Regeln gebündelt (z. B. fehlgeschlagene Admin-MFA), fällt
    nur die bestätigte Regel weg und der Vorfall bleibt offen."""
    key = incidents._row(db, incident_id).group_key
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": key})
    row = incidents._row(db, incident_id, lock=True)
    if _admin_target(row) != admin_id:
        raise incidents.IncidentConflict("not_own", "Nur der betroffene Admin kann das bestätigen.")
    if row.status not in incidents.OPEN_STATUSES:
        raise incidents.IncidentConflict("closed", "Der Vorfall ist bereits abgeschlossen.")
    rules = incidents._rules(row)
    if SELF_CONFIRM_RULE not in rules:
        raise incidents.IncidentConflict("not_confirmable", "Dieser Vorfall enthält keine Anmeldung von einem neuen Gerät.")
    remaining = [rule for rule in rules if rule != SELF_CONFIRM_RULE]
    if not remaining:
        result = incidents.set_status(db, incident_id, "false_positive", admin_id=admin_id, note=SELF_CONFIRM_NOTE)
        incidents._activity(db, incident_id, "self_confirmed", admin_id=admin_id)
        db.commit()
        return {**result, "closed": True, "rule": SELF_CONFIRM_RULE}
    # Titelregel und Regelschlüssel auf eine verbleibende Regel umhängen, falls sie die bestätigte waren
    lead = row.rule if row.rule in remaining else remaining[0]
    db.execute(
        text("UPDATE security_incident SET rules = :rules, rule = :rule, rule_key = :key, updated_at = now() WHERE id = :id"),
        {"id": row.id, "rules": remaining, "rule": lead, "key": f"auth:{lead}:{row.subject}"},
    )
    incidents._activity(db, row.id, "self_confirmed", admin_id=admin_id, to_value=SELF_CONFIRM_RULE)
    db.commit()
    return {"id": row.id, "from": row.status, "to": row.status, "closed": False, "rule": SELF_CONFIRM_RULE}


def available(db: Session, row, *, admin_id: int) -> dict:
    """Welche Aktionen die Oberfläche anbietet (die Routen prüfen dasselbe noch einmal)."""
    admin = _admin_target(row)
    open_ = row.status in incidents.OPEN_STATUSES
    return {
        "notify_tenants": [
            {"id": item["public_id"], "name": item["name"], "failures": int(item["failures"] or 0), "accounts": int(item["accounts"] or 0),
             "notified_at": item["notified_at"]}
            for item in tenant_candidates(db, row)
        ],
        "revoke_device": "passkey" if admin is not None else "device" if _account_subject(row) else None,
        "end_admin_sessions": admin is not None,
        # beendet der Owner damit die eigene Sitzung? (Hinweis vorher, danach zur Anmeldung)
        "end_admin_sessions_self": admin is not None and admin == admin_id,
        "self_confirm": admin is not None and admin == admin_id and open_ and SELF_CONFIRM_RULE in incidents._rules(row),
    }
