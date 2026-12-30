"""Notausgang für Plattform-Admins (RUNBOOK Abschnitt 22).

Admins melden sich nur mit Passwort + Passkey an. Diese Befehle laufen nur auf dem Host, im
Backend-Container - es gibt bewusst keine HTTP-Route dafür (wer sie ausführen kann, hat ohnehin
Zugriff auf den Server):

    docker compose -p <projekt> exec backend python -m app.admin_cli reset-passkeys --email admin@example.ch
    docker compose -p <projekt> exec backend python -m app.admin_cli reset-password --email admin@example.ch

reset-passkeys: löscht alle Passkeys des Kontos; beim nächsten Login richtet es nach dem Passwort einen
neuen ein (Trust on first use).
reset-password: setzt ein neues zufälliges Passwort und zeigt es genau einmal an.

create-user (1.5.1): legt ein Benutzerkonto mit Login in einem Mandanten an, Passwort von stdin
(nie als Argument: das stünde in der Prozessliste). Seit der Plattform-Admin im Panel keine
Passwörter mehr setzt, ist das der Weg für Testumgebungen (scripts/e2e.sh) und Notfälle; im Panel
gibt es dafür die Einladung. Existiert ein Konto mit Login unter der Adresse, ändert der Befehl nichts.

    printf '%s' "$PASSWORT" | docker compose -p <projekt> exec -T backend python -m app.admin_cli \
        create-user --tenant-name "Mein Verein" --email person@example.ch --role reader

allow-passkey-setup (1.9.1): gibt die Ersteinrichtung des Passkeys für ein Konto ohne Passkey erneut
frei (Frist ADMIN_PASSKEY_SETUP_HOURS ab jetzt, Audit B-02). Konten mit Passkey: nichts zu tun.
set-role / activate / deactivate (1.9.1, Audit B-07): Notausgang, falls kein aktives Owner-Konto mehr
übrig ist. Rollen seit 1.20 (RBAC Phase 1): owner, technical, customer_support, billing, readonly
(«support» gilt eine Version lang weiter als readonly). Dieselben Schutzregeln wie im Panel (mindestens ein aktives Konto bzw. ein aktiver Owner),
unter einer Sperre aller Admin-Zeilen; deactivate beendet die Sessions des Kontos.

    docker compose -p <projekt> exec backend python -m app.admin_cli set-role --email admin@example.ch --role owner

delete-tenant (1.13, TM-05): Organisation löschen. Im Adminportal wird nur noch zur Löschung
vorgemerkt (7 Tage gesperrt, dann löscht der Job tenant_deletion_purge). Hier ohne --immediately
ebenso; nur mit ausdrücklichem --immediately sofort und endgültig. Der Name muss zur Bestätigung
exakt angegeben werden. Beides löst den Admin-Alarm aus (alle aktiven Owner).

    docker compose -p <projekt> exec backend python -m app.admin_cli delete-tenant \
        --tenant <public_id> --confirm-name "Mein Verein" --immediately

rls-mode (1.14, Security-Audit A-03/M15): Schalter der Row-Level-Security anzeigen bzw. umschalten.
«enforce» (Standard): eine Session ohne Mandanten- und Systemkontext sieht keine Zeilen und kann nicht
schreiben. «open»: Notfall-Rückfall auf das Verhalten bis 1.13 (ohne Kontext alles sichtbar). Nur die
Eigentümerrolle darf umschalten - deshalb über den Einmal-Dienst migrate (Owner-URL), nie im Backend
(hocx_app liest nur). Jede Änderung schreibt per Trigger einen Audit-Eintrag mit Grund (auch direkt per SQL).

    $DC run --rm --no-deps migrate python -m app.admin_cli rls-mode                       # Stand
    $DC run --rm --no-deps migrate python -m app.admin_cli rls-mode --set open --reason "…"
    $DC run --rm --no-deps migrate python -m app.admin_cli rls-mode --set enforce --reason "…"

($DC wie in RUNBOOK Abschnitt 37: Release-Compose-Dateien mit --env-file .env.)

create-admin (1.20, RB3): Plattform-Admin-Konto anlegen, Passwort von stdin (z. B. zweiter Owner, damit
Freigaben im Panel möglich sind). Im Panel braucht das Anlegen selbst eine zweite Bestätigung.

    printf '%s' "$PASSWORT" | docker compose -p <projekt> exec -T backend python -m app.admin_cli \
        create-admin --email zweite@example.ch --display-name "Zweite Person" --role owner

approve (1.20, RBAC Phase 1 RB3, Vier-Augen): offene Anträge zeigen bzw. einen Antrag freigeben oder
ablehnen. Mit nur einem Owner ist das der einzige Weg zur zweiten Bestätigung (Entscheid R4).

    docker compose -p <projekt> exec backend python -m app.admin_cli approve
    docker compose -p <projekt> exec backend python -m app.admin_cli approve ABCD2345 --note "telefonisch bestätigt"
    docker compose -p <projekt> exec backend python -m app.admin_cli approve ABCD2345 --reject

log-chain (1.14, TM-06): Hash-Kette der Sicherheitsprotokolle. Ohne Option: Kopf-Hash (Seq + Hash)
jeder Kette und Zustand der Prüfung - zum Abgleich mit der täglichen Anker-Mail bzw. dem Backup-Manifest
(RUNBOOK «Hash-Kette»). --verify prüft die ganze Kette sofort. --acknowledge --reason "…" setzt einen
geklärten roten Zustand zurück (nur Eigentümerrolle, also über den Dienst migrate; Grund im Audit-Log).

    docker compose -p <projekt> exec backend python -m app.admin_cli log-chain
    docker compose -p <projekt> exec backend python -m app.admin_cli log-chain --verify
    $DC run --rm --no-deps migrate python -m app.admin_cli log-chain --acknowledge --reason "…"

reset-passkeys/reset-password beenden alle Sessions und offenen Login-Vorgänge (session_revoke_at), löschen die Sperrzähler
des Kontos und schreiben den Audit-Eintrag (actor «cli») in derselben Transaktion.
"""
from __future__ import annotations

import argparse
import secrets
import sys
from datetime import UTC, datetime

from app.auth_security import admin_action_alert
from app.auth_security import events as auth_events
# Plattform-Admin-Konten nur über die eigene Rolle (1.20, A-10); ohne PLATFORM_ADMIN_DATABASE_URL wie bisher
from app.core.db import AdminSessionLocal as SessionLocal
from app.core.tenant_scope import bind_system_scope
from app.core.security import hash_password
from app.models import PlatformAdmin
from app.services.admin_mfa_service import AdminMfaService, clear_admin_lockouts
from app.services.audit_service import AuditService

CLI_ACTOR = "cli"


def _admin(db, email: str) -> PlatformAdmin | None:
    admin = db.query(PlatformAdmin).filter(PlatformAdmin.email == email.strip()).with_for_update().one_or_none()
    if admin is None:
        print(f"Kein Plattform-Admin mit der E-Mail {email!r}.", file=sys.stderr)
    return admin


def reset_passkeys(email: str) -> int:
    with SessionLocal() as db:
        bind_system_scope(db, "cli:admin")
        admin = _admin(db, email)
        if admin is None:
            return 1
        removed = AdminMfaService().reset_passkeys(db, admin, commit=False)
        AuditService().log(
            db, action="admin.passkeys_reset", actor_email=CLI_ACTOR, entity_type="platform_admin", entity_id=admin.id,
            details={"admin_email": admin.email, "removed": removed}, commit=False,
        )
        db.commit()
        clear_admin_lockouts(admin)
        auth_events.record(event_type="admin.mfa.remove", outcome="success", platform_admin_id=admin.id, details={"factor": "passkey", "reason": "cli_reset", "count": removed})
        _alert(db, "admin_mfa_reset", admin)
        print(f"{removed} Passkey(s) von {admin.email} entfernt, Sessions beendet. "
              "Beim nächsten Login wird ein neuer Passkey eingerichtet - sofort selbst anmelden.")
        return 0


def reset_password(email: str) -> int:
    with SessionLocal() as db:
        bind_system_scope(db, "cli:admin")
        admin = _admin(db, email)
        if admin is None:
            return 1
        password = secrets.token_urlsafe(18)
        admin.password_hash = hash_password(password)
        admin.session_revoke_at = datetime.now(UTC)
        db.add(admin)
        AuditService().log(
            db, action="admin.password_reset", actor_email=CLI_ACTOR, entity_type="platform_admin", entity_id=admin.id,
            details={"admin_email": admin.email}, commit=False,
        )
        db.commit()
        clear_admin_lockouts(admin)
        _alert(db, "admin_password_reset", admin)
        print(f"Neues Passwort für {admin.email} (wird nur jetzt angezeigt, sofort ändern):")
        # Einmalpasswort bewusst genau einmal im Operator-Terminal (kein Log, kein Speicher); in Code
        # Scanning als «won't fix» verworfen (py/clear-text-logging-sensitive-data)
        print(password)
        return 0


def _alert(db, action: str, admin: PlatformAdmin, **facts) -> None:
    """Admin-Alarm an alle aktiven Owner (Akteur: Server-Konsole), synchron - der Prozess endet danach.
    Fehler lassen den Befehl nicht scheitern (Fehlerprotokoll)."""
    admin_action_alert.alert(db, action, actor=None, target_admin=admin.display_name, sync=True, **facts)


def _lock_all(db) -> None:
    """Sperre über alle Admin-Zeilen (wie PlatformAdminService.update_admin, Audit B-07)."""
    from sqlalchemy import select

    db.execute(select(PlatformAdmin.id).order_by(PlatformAdmin.id).with_for_update())


def _has_passkey(db, admin_id: int) -> bool:
    from app.services.admin_user_service import _has_passkey as has_passkey

    return has_passkey(db, admin_id)


def allow_passkey_setup(email: str) -> int:
    from app.services.admin_mfa_service import default_passkey_setup_until

    with SessionLocal() as db:
        bind_system_scope(db, "cli:admin")
        admin = _admin(db, email)
        if admin is None:
            return 1
        if _has_passkey(db, admin.id):
            print(f"{admin.email} hat bereits einen Passkey - nichts zu tun (verloren? reset-passkeys).")
            return 0
        admin.passkey_setup_until = default_passkey_setup_until()
        db.add(admin)
        AuditService().log(
            db, action="admin.passkey_setup_allowed", actor_email=CLI_ACTOR, entity_type="platform_admin", entity_id=admin.id,
            details={"admin_email": admin.email}, commit=False,
        )
        db.commit()
        _alert(db, "admin_passkey_setup_allowed", admin)
        print(f"Passkey-Einrichtung für {admin.email} freigegeben bis {admin.passkey_setup_until:%d.%m.%Y %H:%M} UTC - jetzt anmelden.")
        return 0


def _remaining(db, admin_id: int, *, owners: bool) -> int:
    query = db.query(PlatformAdmin).filter(PlatformAdmin.id != admin_id, PlatformAdmin.is_active.is_(True))
    if owners:
        from app.core import platform_authz

        query = query.filter(platform_authz.owner_condition())
    return query.count()


def _is_owner_account(db, admin_id: int) -> bool:
    from app.core import platform_authz

    return platform_authz.OWNER in platform_authz.load_roles(db, admin_id)


def set_role(email: str, role: str) -> int:
    with SessionLocal() as db:
        bind_system_scope(db, "cli:admin")
        _lock_all(db)
        admin = _admin(db, email)
        if admin is None:
            return 1
        from app.core import platform_authz

        role = platform_authz.normalize_role(role)
        if role != platform_authz.OWNER and _is_owner_account(db, admin.id) and _remaining(db, admin.id, owners=True) == 0:
            print("Mindestens ein aktives Owner-Konto ist nötig - zuerst ein anderes Konto zum Owner machen.", file=sys.stderr)
            return 1
        before, after = platform_authz.set_admin_role(db, admin.id, role, actor_email=CLI_ACTOR, actor_admin_id=None)
        previous, current = ",".join(before) or "-", ",".join(after)
        AuditService().log(
            db, action="admin.role_changed", actor_email=CLI_ACTOR, entity_type="platform_admin", entity_id=admin.id,
            details={"admin_email": admin.email, "from": previous, "to": current}, commit=False,
        )
        db.commit()
        if before != after:
            _alert(db, "admin_role_changed", admin, role=current)
        print(f"Rolle von {admin.email}: {previous} → {current}.")
        return 0


def set_active(email: str, active: bool) -> int:
    from app.services.admin_mfa_service import default_passkey_setup_until

    with SessionLocal() as db:
        bind_system_scope(db, "cli:admin")
        _lock_all(db)
        admin = _admin(db, email)
        if admin is None:
            return 1
        if not active and admin.is_active:
            if _remaining(db, admin.id, owners=False) == 0:
                print("Mindestens ein aktives Admin-Konto ist nötig.", file=sys.stderr)
                return 1
            if _is_owner_account(db, admin.id) and _remaining(db, admin.id, owners=True) == 0:
                print("Mindestens ein aktives Owner-Konto ist nötig.", file=sys.stderr)
                return 1
            admin.session_revoke_at = datetime.now(UTC)
        if active and not admin.is_active and not _has_passkey(db, admin.id):
            admin.passkey_setup_until = default_passkey_setup_until()
        changed = admin.is_active != active
        admin.is_active = active
        db.add(admin)
        AuditService().log(
            db, action="admin.activated" if active else "admin.deactivated", actor_email=CLI_ACTOR, entity_type="platform_admin",
            entity_id=admin.id, details={"admin_email": admin.email}, commit=False,
        )
        db.commit()
        if changed:
            _alert(db, "admin_status_changed", admin, active=active)
        print(f"{admin.email} ist jetzt {'aktiv' if active else 'deaktiviert (Sessions beendet)'}.")
        return 0


def create_user(tenant_name: str, email: str, role: str, display_name: str | None, password: str) -> int:
    from sqlalchemy import select

    from app.models import AppUser, Tenant
    from app.schemas.user import UserCreate
    from app.services.user_service import UserService

    normalized = email.strip().lower()
    with SessionLocal() as db:
        bind_system_scope(db, "cli:admin")
        if db.scalar(select(AppUser.id).where(AppUser.email == normalized, AppUser.login_enabled.is_(True))) is not None:
            print(f"Konto mit Login {normalized!r} existiert bereits - nichts geändert.")
            return 0
        tenant = db.scalar(select(Tenant).where(Tenant.name == tenant_name))
        if tenant is None:
            print(f"Kein Mandant mit dem Namen {tenant_name!r}.", file=sys.stderr)
            return 1
        try:
            created = UserService().admin_create_user(db, UserCreate(
                tenant_id=tenant.public_id, email=normalized, display_name=display_name or normalized, password=password,
                login_enabled=True, system_role=role,
            ))
        except Exception as exc:  # noqa: BLE001 - CLI: Meldung statt Traceback (Passwortregel, Kapazität ...)
            db.rollback()
            detail = getattr(exc, "detail", None) or str(exc)
            print(f"Konto nicht angelegt: {detail}", file=sys.stderr)
            return 1
        user_id = db.scalar(select(AppUser.id).where(AppUser.public_id == created.id))
        AuditService().log(db, action="admin.user_created", actor_email=CLI_ACTOR, tenant_id=tenant.id, entity_type="user",
                           entity_id=user_id, details={"via": "cli"})
        print(f"Konto {normalized} im Mandanten {tenant.name!r} angelegt (Rolle {role}).")
        return 0


def delete_tenant(tenant_public_id: str, confirm_name: str, *, immediately: bool) -> int:
    import uuid

    from sqlalchemy import select

    from app.models import Tenant
    from app.services import tenant_deletion_service

    try:
        public_id = uuid.UUID(tenant_public_id.strip())
    except ValueError:
        print("--tenant braucht die ID (public_id) der Organisation.", file=sys.stderr)
        return 2
    with SessionLocal() as db:
        bind_system_scope(db, "cli:admin")
        tenant = db.scalar(select(Tenant).where(Tenant.public_id == public_id))
        if tenant is None:
            print(f"Keine Organisation mit der ID {tenant_public_id!r}.", file=sys.stderr)
            return 1
        if confirm_name != tenant.name:
            print("Der Name stimmt nicht überein - nichts geändert.", file=sys.stderr)
            return 1
        tenant_id = tenant.id
        ref = admin_action_alert.tenant_ref(db, tenant_id)
        if not immediately:
            try:
                scheduled = tenant_deletion_service.schedule(db, tenant_id, admin_id=None)
            except tenant_deletion_service.DeletionStateError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            if scheduled is None:
                return 1
            AuditService().log(db, action="admin.tenant_deletion_scheduled", actor_email=CLI_ACTOR, tenant_id=tenant_id,
                               entity_type="tenant", entity_id=tenant_id, details={"due_at": scheduled.deletion_due_at.isoformat(), "via": "cli"})
            admin_action_alert.alert(db, "tenant_deletion_scheduled", actor=None, tenant=ref, due_at=scheduled.deletion_due_at, sync=True)
            print(f"{tenant.name!r} ist zur Löschung vorgemerkt (gesperrt) bis {scheduled.deletion_due_at.isoformat()}.")
            return 0
        report = tenant_deletion_service.delete_now(db, tenant_id)
        if report is None:
            return 1
        # tenant_id nicht setzen: die Organisation ist gelöscht (FK audit_log.tenant_id)
        AuditService().log(db, action="admin.tenant_deleted", actor_email=CLI_ACTOR, entity_type="tenant", entity_id=tenant_id,
                           details={"report": report, "via": "cli_immediately"})
        admin_action_alert.alert(db, "tenant_deleted", actor=None, tenant=ref, sync=True)
        print(f"{ref.name if ref else tenant_public_id!r} wurde sofort und endgültig gelöscht.")
        return 0


RLS_MODES = ("open", "enforce")


def rls_mode(mode: str | None, reason: str | None) -> int:
    """Schalter rls_enforcement (Migration 0900) anzeigen bzw. setzen. Schreiben kann nur die
    Eigentümerrolle (Dienst migrate); hocx_app bekommt eine verständliche Ablehnung."""
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    with SessionLocal() as db:
        bind_system_scope(db, "cli:rls_mode")
        row = db.execute(text("SELECT mode, changed_at, changed_by FROM rls_enforcement")).first()
        current = row.mode if row is not None else None
        if mode is None:
            if row is None:
                print("RLS-Schalter: keine Zeile - es gilt enforce (kein Kontext = keine Zeilen).")
            else:
                print(f"RLS-Schalter: {row.mode} (seit {row.changed_at.isoformat()}, {row.changed_by})")
            return 0
        if mode not in RLS_MODES:
            print(f"Modus muss {' oder '.join(RLS_MODES)} sein.", file=sys.stderr)
            return 2
        reason = (reason or "").strip()
        if not reason:
            print("--reason fehlt: kurz begründen, warum umgeschaltet wird (landet im Audit-Log).", file=sys.stderr)
            return 2
        if current == mode:
            print(f"RLS-Schalter steht bereits auf {mode} - nichts geändert.")
            return 0
        try:
            db.execute(
                text(
                    "INSERT INTO rls_enforcement (id, mode, changed_at, changed_by) VALUES (true, :mode, now(), :by) "
                    "ON CONFLICT (id) DO UPDATE SET mode = EXCLUDED.mode, changed_at = EXCLUDED.changed_at, changed_by = EXCLUDED.changed_by"
                ),
                {"mode": mode, "by": f"{CLI_ACTOR}: {reason}"[:300]},
            )
        except DBAPIError:
            db.rollback()
            print(
                "Keine Berechtigung: nur die Eigentümerrolle darf den RLS-Schalter ändern. Über den Dienst "
                "migrate ausführen (RUNBOOK Abschnitt 37), nicht im Backend-Container.",
                file=sys.stderr,
            )
            return 1
        # Audit-Eintrag (platform.rls_mode_changed, mit Grund in changed_by) schreibt der Trigger auf
        # rls_enforcement (Migration 0900) - auch bei einer Änderung direkt per SQL.
        db.commit()
        if mode == "open":
            print("RLS-Schalter: open - Notfall-Rückfall aktiv, Sessions ohne Kontext sehen wieder alles. "
                  "Ursache beheben und danach zurück auf enforce.")
        else:
            print("RLS-Schalter: enforce - kein Kontext = keine Zeilen.")
        return 0


def log_chain(verify: bool, acknowledge: bool, reason: str | None) -> int:
    """Kopf-Hashes und Zustand der Hash-Kette anzeigen, optional voll prüfen bzw. quittieren."""
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from app.services import log_chain_service

    with SessionLocal() as db:
        bind_system_scope(db, "cli:log_chain")
        if acknowledge:
            reason = (reason or "").strip()
            if len(reason) < 5:
                print("--reason fehlt: kurz begründen, warum der Zustand zurückgesetzt wird (landet im Audit-Log).", file=sys.stderr)
                return 2
            try:
                db.execute(text("SELECT hocx_log_chain_acknowledge(:reason)"), {"reason": reason})
            except DBAPIError:
                db.rollback()
                print("Keine Berechtigung: nur die Eigentümerrolle darf quittieren - über den Dienst migrate ausführen "
                      "(RUNBOOK «Hash-Kette»).", file=sys.stderr)
                return 1
            db.commit()
            print("Zustand zurückgesetzt; die nächste volle Prüfung läuft beim nächsten Tick von log_chain_verify.")
        if verify:
            result = log_chain_service.verify(db, full=True)
            print("Volle Prüfung: " + ("ok" if result.get("ok") else f"{len(result.get('problems') or [])} Abweichung(en)"))
            for problem in result.get("problems") or []:
                print(f"  {problem.get('table')} Siegel {problem.get('seq')}: {problem.get('problem')}")
        state = log_chain_service.status(db)
        for table, head in log_chain_service.heads(db).items():
            item = state.get(table, {})
            print(f"{table}: Siegel {head['seq']} {head['hash'] or '-'} ({head['at'] or 'noch kein Siegel'})")
            print(f"  Prüfung: {'ok' if item.get('ok', True) else 'ABWEICHUNG'}; zuletzt voll geprüft: "
                  f"{item.get('full_verified_at').isoformat() if item.get('full_verified_at') else '-'}; "
                  f"Altbestand {'in Arbeit' if item.get('legacy_pending') else 'versiegelt'}")
        return 0 if all(item.get("ok", True) for item in state.values()) else 3


def create_admin(email: str, display_name: str, role: str, password: str) -> int:
    """Plattform-Admin-Konto anlegen (1.20, RB3): der Weg ohne zweite Person im Panel, z. B. für den
    zweiten Owner einer frischen Installation oder Test-Stacks (scripts/e2e.sh). Wer ihn ausführt, hat
    Server-Zugang - dieselbe Stellung wie ``approve``. Passwort nur von stdin; Passkey richtet das Konto
    bei der ersten Anmeldung ein (Frist wie im Panel). Alarmiert alle aktiven Owner."""
    from fastapi import HTTPException

    from app.schemas.admin import PlatformAdminCreate
    from app.services.admin_user_service import PlatformAdminService

    with SessionLocal() as db:
        bind_system_scope(db, "cli:admin")
        if db.query(PlatformAdmin).filter(PlatformAdmin.email == email).first() is not None:
            print(f"{email} gibt es schon - nichts geändert.")
            return 0
        try:
            created = PlatformAdminService().create_admin(
                db, PlatformAdminCreate(email=email, display_name=display_name, password=password, role=role), actor_email=CLI_ACTOR,
            )
        except HTTPException as exc:
            print(f"Nicht angelegt: {exc.detail}", file=sys.stderr)
            return 1
        admin = db.query(PlatformAdmin).filter(PlatformAdmin.public_id == created.id).one()
        AuditService().log(
            db, action="admin.admin_created", actor_email=CLI_ACTOR, entity_type="platform_admin", entity_id=admin.id,
            details={"email": email, "roles": created.roles, "via": "cli"},
        )
        _alert(db, "admin_created", admin, role=",".join(created.roles))
        print(f"Plattform-Admin {email} angelegt (Rolle {','.join(created.roles)}); Passkey bei der ersten Anmeldung einrichten.")
        return 0


def approvals(code: str | None, *, approve: bool, note: str | None) -> int:
    """Vier-Augen (1.20, RB3, Entscheid R4): ohne Code die offenen Anträge zeigen, mit Code freigeben
    bzw. mit --reject ablehnen. Der Betreiber mit Server-Zugang ist die zweite Person - so genügt bei nur
    einem Owner ein übernommener Browser-Zugang nicht. Alarmiert alle aktiven Owner («Server-Konsole»)."""
    from app.services import admin_approval_service as service

    with SessionLocal() as db:
        bind_system_scope(db, "cli:admin")
        if not code:
            rows = [row for row in service.list_recent(db) if row["status"] == "pending"]
            if not rows:
                print("Keine offenen Anträge.")
            safe = service.safe_text
            for row in rows:
                print(f"{row['code']}  {row['group']:<20} {safe(row['method'])} {safe(row['path'])}  von {safe(row['requested_by']['name'] or '-')}"
                      f"  bis {row['expires_at']:%d.%m.%Y %H:%M} UTC")
                summary = row.get("summary") or {}
                for label in ("tenant", "admin"):
                    if summary.get(label):
                        print(f"    {label}: {safe(summary[label])}")
                for key, value in (summary.get("fields") or {}).items():
                    print(f"    {safe(key)}: {safe(value)}")
            return 0
        try:
            row = service.decide_on_console(db, code, approve=approve, note=note)
        except service.ApprovalError as exc:
            print(f"Nicht möglich: {exc}", file=sys.stderr)
            return 1
        if approve:
            print(f"Antrag {row.code} freigegeben. Ausführen bis {row.approved_until:%d.%m.%Y %H:%M} UTC (antragstellende Person, erneuter Passkey).")
        else:
            print(f"Antrag {row.code} abgelehnt.")
        return 0


def dbsc_readiness() -> int:
    """Auswertung der Messphase der Gerätebindung (1.20, TM-17): nur Zahlen und eine Empfehlung.
    Umgeschaltet wird nur über AUTH_DBSC in .env und deploy.sh (Betreiberentscheid)."""
    from app.auth_security import dbsc

    result = dbsc.readiness()
    print(
        f"Modus {dbsc.mode()}: Messtage {result['measuredDays']}/{result['requiredDays']}, gebunden {result['registered']}, "
        f"erneuert {result['refreshed']}, Erneuerung gescheitert {result['refreshFailed']}, wäre abgewiesen {result['wouldReject']}"
    )
    advice = {
        "ready": "Empfehlung: AUTH_DBSC=enforce setzen und deploy.sh ausführen (RUNBOOK «Gerätegebundene Sitzungen»).",
        "collecting": "Messphase läuft noch - noch nicht umschalten.",
        "too_little_data": "Zu wenige gebundene Sitzungen für eine Aussage - weiter messen.",
        "not_ready": "Zu viele «wäre abgewiesen» bzw. gescheiterte Erneuerungen - erst die Ursache klären (Sicherheitsprotokoll session.binding_failed).",
        "enforced": "Gerätebindung wird bereits erzwungen.",
        "off": "AUTH_DBSC=off - keine Messung. Auf monitor stellen.",
    }[str(result["verdict"])]
    print(advice)
    return 0 if result["verdict"] in ("ready", "enforced") else 3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.admin_cli", description="Notausgang Plattform-Admin")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("reset-passkeys", "Passkeys eines Admins löschen, Sessions beenden"),
        ("reset-password", "Neues zufälliges Passwort setzen, Sessions beenden"),
        ("allow-passkey-setup", "Ersteinrichtung des Passkeys erneut freigeben (Konto ohne Passkey)"),
        ("activate", "Admin-Konto aktivieren"),
        ("deactivate", "Admin-Konto deaktivieren, Sessions beenden"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--email", required=True, help="E-Mail des Plattform-Admins")
    role = commands.add_parser("set-role", help="Rolle eines Admin-Kontos setzen (owner, technical, customer_support, billing, readonly)")
    role.add_argument("--email", required=True, help="E-Mail des Plattform-Admins")
    # «support» (bis 1.19 = nur lesen) bleibt eine Version lang als Eingabe für «readonly»
    role.add_argument("--role", required=True, choices=["owner", "technical", "customer_support", "billing", "readonly", "support"])
    create = commands.add_parser("create-user", help="Benutzerkonto mit Login anlegen (Passwort von stdin)")
    create.add_argument("--tenant-name", required=True)
    create.add_argument("--email", required=True)
    create.add_argument("--role", choices=["admin", "president", "writer", "kassier", "reader"], default="reader")
    create.add_argument("--display-name")
    delete = commands.add_parser("delete-tenant", help="Organisation zur Löschung vormerken bzw. mit --immediately sofort löschen")
    delete.add_argument("--tenant", required=True, help="ID (public_id) der Organisation")
    delete.add_argument("--confirm-name", required=True, help="Name der Organisation zur Bestätigung (exakt)")
    delete.add_argument("--immediately", action="store_true", help="Sofort und endgültig löschen statt vormerken")
    rls = commands.add_parser("rls-mode", help="RLS-Schalter anzeigen bzw. setzen (nur Eigentümerrolle, Dienst migrate)")
    rls.add_argument("--set", dest="mode", choices=list(RLS_MODES), help="open (Notfall-Rückfall) oder enforce")
    rls.add_argument("--reason", help="Begründung (Pflicht beim Umschalten, landet im Audit-Log)")
    chain = commands.add_parser("log-chain", help="Hash-Kette der Sicherheitsprotokolle: Kopf-Hashes, Prüfung, Quittieren")
    chain.add_argument("--verify", action="store_true", help="Ganze Kette sofort prüfen")
    chain.add_argument("--acknowledge", action="store_true", help="Geklärten roten Zustand zurücksetzen (nur Dienst migrate)")
    chain.add_argument("--reason", help="Begründung (Pflicht mit --acknowledge, landet im Audit-Log)")
    commands.add_parser("dbsc-readiness", help="Gerätebindung: Auswertung der Messphase (Empfehlung zum Erzwingen)")
    new_admin = commands.add_parser("create-admin", help="Plattform-Admin anlegen (Passwort von stdin)")
    new_admin.add_argument("--email", required=True)
    new_admin.add_argument("--display-name", required=True)
    new_admin.add_argument("--role", required=True, choices=["owner", "technical", "customer_support", "billing", "readonly"])
    approve = commands.add_parser("approve", help="Vier-Augen-Antrag freigeben (ohne Code: offene Anträge zeigen)")
    approve.add_argument("code", nargs="?", help="Code des Antrags (8 Zeichen, im Panel und im Alarm)")
    approve.add_argument("--reject", action="store_true", help="Antrag ablehnen statt freigeben")
    approve.add_argument("--note", help="Notiz zum Entscheid (landet im Audit-Log)")
    args = parser.parse_args(argv)
    if args.command == "create-admin":
        password = sys.stdin.read().strip()
        if not password:
            print("Passwort fehlt (stdin).", file=sys.stderr)
            return 2
        return create_admin(args.email, args.display_name, args.role, password)
    if args.command == "approve":
        return approvals(args.code, approve=not args.reject, note=args.note)
    if args.command == "dbsc-readiness":
        return dbsc_readiness()
    if args.command == "log-chain":
        return log_chain(args.verify, args.acknowledge, args.reason)
    if args.command == "rls-mode":
        return rls_mode(args.mode, args.reason)
    if args.command == "delete-tenant":
        return delete_tenant(args.tenant, args.confirm_name, immediately=args.immediately)
    if args.command == "create-user":
        password = sys.stdin.read().strip()
        if not password:
            print("Passwort fehlt (stdin).", file=sys.stderr)
            return 2
        return create_user(args.tenant_name, args.email, args.role, args.display_name, password)
    if args.command == "reset-passkeys":
        return reset_passkeys(args.email)
    if args.command == "allow-passkey-setup":
        return allow_passkey_setup(args.email)
    if args.command == "set-role":
        return set_role(args.email, args.role)
    if args.command in ("activate", "deactivate"):
        return set_active(args.email, args.command == "activate")
    return reset_password(args.email)


if __name__ == "__main__":
    sys.exit(main())
