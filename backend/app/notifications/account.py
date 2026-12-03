"""Konto und Sicherheit (Benachrichtigungen Phase 3, docs/NOTIFICATIONS.md).

Einmal-Links («Passwort vergessen», Einladung):
- Anfrage bzw. Einladung legt eine Zeile `account_token` ohne Token an und veröffentlicht eine
  Benachrichtigung. Offene ältere Links derselben Art werden dabei widerrufen.
- Erst beim Versand (dispatch -> ``items_for``) entsteht das Token: zufällig, nur der SHA-256-Hash
  wird gespeichert, das Token selbst steht nur im URL-Fragment des Links in der Mail
  (``/auth/set-password#token=…``, SECURITY-RULES 3.2). Gültig ab Versand: Passwort 60 Minuten,
  Einladung 7 Tage. Einlösen ist einmalig.
- «Passwort vergessen» antwortet immer gleich, ob es das Konto gibt oder nicht (kein Orakel).
- Setzen des Passworts beendet alle Sitzungen (session_revoke_at). Ein eingerichteter zweiter
  Faktor bleibt bestehen und wird beim nächsten Login weiter verlangt.

Login-Adressen erst nach Bestätigung (1.10, Entscheid 30.11.2026): ob eine Adresse auf hocX schon
einen Login hat (Login-Adressen sind plattformweit eindeutig), darf ein Vereins-Admin nicht erfahren.
- Einladung: die Verwaltung bekommt immer dieselbe Antwort; ob die Adresse frei ist, prüft erst das
  Einlösen - nur die eingeladene Person sieht einen Konflikt, die Einladung bleibt offen.
- ``email_change``: eine neue Login-Adresse (durch die Verwaltung oder selbst im Profil) wird als
  ausstehend gespeichert (``account_token.new_email``) und erst mit dem Link an die neue Adresse
  wirksam (24 h). Die alte Adresse gilt bis dahin weiter und bekommt einen Hinweis.
- ``login_confirm``: ein Login mit von der Verwaltung gesetztem Passwort wird erst aktiv, wenn die
  Person die Adresse bestätigt (7 Tage, wie die Einladung).
Ohne eingerichteten Mailversand gibt es keinen Link; dann bleibt es beim direkten Weg mit sofortiger
Prüfung (``mail_configured``, Entscheid im Bericht 1.10).

Sicherheitshinweise (Passwort geändert, zweiter Faktor geändert/zurückgesetzt) gehen immer raus,
die Person kann sie nicht abschalten (Kategorie `account`, nicht wählbar).
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.password_policy import ensure_password_acceptable
from app.core.security import hash_password
from app.models import AccountToken, AppUser, Tenant
from app.notifications import publish
from app.services.audit_service import AuditService

PURPOSES = ("password_reset", "invite", "email_change", "login_confirm")
TOKEN_TTL = {
    "password_reset": timedelta(minutes=60), "invite": timedelta(days=7),
    "email_change": timedelta(hours=24), "login_confirm": timedelta(days=7),
}
KIND_BY_PURPOSE = {
    "password_reset": "account.password_reset", "invite": "account.invite",
    "email_change": "account.email_change", "login_confirm": "account.login_confirm",
}
# Zwecke, deren Konto (noch) keinen Login hat: der Link schaltet ihn erst frei
WITHOUT_LOGIN = frozenset({"invite", "login_confirm"})
SET_PASSWORD_PATH = "/auth/set-password"
CONFIRM_EMAIL_PATH = "/auth/confirm-email"
EMAIL_UNAVAILABLE = {
    "code": "login_email_unavailable",
    "message": "Diese E-Mail-Adresse kann für dieses Konto nicht verwendet werden. Bitte gib deiner Organisation eine andere Adresse an.",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _revoke_open(db: Session, user_id: int, purpose: str) -> None:
    db.execute(
        update(AccountToken)
        .where(AccountToken.user_id == user_id, AccountToken.purpose == purpose, AccountToken.used_at.is_(None), AccountToken.revoked_at.is_(None))
        .values(revoked_at=_now())
    )


def _lock_user(db: Session, user_id: int) -> None:
    """Konto-Zeile sperren (bis Commit/Rollback): zwei gleichzeitige Anfragen würden sonst beide die
    offenen Links widerrufen und je einen neuen anlegen - zwei gültige Links (Security-Review N1)."""
    db.execute(select(AppUser.id).where(AppUser.id == user_id).with_for_update())


def _issue(db: Session, user: AppUser, purpose: str, *, created_by_user_id: int | None, new_email: str | None = None) -> AccountToken:
    """Neuer Link (noch ohne Token) plus Benachrichtigung, ohne Commit."""
    _lock_user(db, user.id)
    _revoke_open(db, user.id, purpose)
    token = AccountToken(tenant_id=user.tenant_id, user_id=user.id, purpose=purpose, created_by_user_id=created_by_user_id, new_email=new_email)
    db.add(token)
    db.flush()
    publish(db, kind=KIND_BY_PURPOSE[purpose], tenant_id=user.tenant_id, recipient_ids=[user.id], subject_id=token.id)
    return token


# ── Passwort vergessen ──────────────────────────────────────────────────


def password_reset_account(db: Session, email: str) -> AppUser | None:
    """Konto, für das «Passwort vergessen» einen Link ausstellen würde (aktiv, Login erlaubt)."""
    normalized = (email or "").strip().lower()
    if not normalized:
        return None
    user = db.scalar(select(AppUser).where(AppUser.email == normalized, AppUser.login_enabled.is_(True)))
    if user is None or not user.is_active or user.has_left:
        return None
    return user


def request_password_reset(db: Session, email: str) -> None:
    """Legt für ein aktives Konto mit Login einen Link an. Ohne passendes Konto passiert nichts;
    der Aufrufer antwortet in beiden Fällen gleich."""
    user = password_reset_account(db, email)
    if user is None:
        return
    _issue(db, user, "password_reset", created_by_user_id=None)
    db.commit()
    AuditService().log(db, action="user.password_reset_requested", tenant_id=user.tenant_id, actor_user_id=user.id, entity_type="app_user", entity_id=user.id)
    from app.auth_security import events
    from app.auth_security.guard import count_reset_request

    count_reset_request(user.id)
    events.record(event_type="reset.request", outcome="info", user_id=user.id, tenant_id=user.tenant_id)


def issue_by_platform_admin(db: Session, user: AppUser) -> str:
    """Plattform-Admin (1.5.1, Plan §8.1 Nr. 6): statt ein Passwort zu setzen bekommt die Person
    einen Link - Konto mit Login: «Passwort zurücksetzen», ohne Login: Einladung. Prüfungen von
    Rolle, Bestätigung und Mailversand macht der Aufrufer. Mit Commit. Liefert den Zweck."""
    from app.services import user_limit_service
    from app.services.user_service import UserService

    if not user.is_active or user.has_left:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "inactive_person", "message": "Inaktive oder ausgetretene Konten bekommen keinen Link."})
    if not (user.email or "").strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "email_required", "message": "Für einen Link braucht das Konto eine E-Mail-Adresse."})
    if user.login_enabled:
        purpose = "password_reset"
    else:
        purpose = "invite"
        UserService().ensure_login_email_available(db, user.email, excluding_user_id=user.id)
        user_limit_service.ensure_login_capacity(db, user.tenant_id, for_user_id=user.id)
        # Eine offene Login-Bestätigung (Passwort der Verwaltung) gilt neben der Einladung nicht weiter
        _lock_user(db, user.id)
        _revoke_open(db, user.id, "login_confirm")
    _issue(db, user, purpose, created_by_user_id=None)
    db.commit()
    return purpose


# ── Einladung ───────────────────────────────────────────────────────────


def open_invite(db: Session, user_id: int) -> AccountToken | None:
    """Offene Einladung bzw. offene Login-Bestätigung (für die Verwaltung beides «eingeladen»)."""
    return db.scalar(
        select(AccountToken)
        .where(AccountToken.user_id == user_id, AccountToken.purpose.in_(WITHOUT_LOGIN), AccountToken.used_at.is_(None), AccountToken.revoked_at.is_(None))
        .order_by(AccountToken.id.desc())
        .limit(1)
    )


def invite(db: Session, user: AppUser, *, actor_user_id: int, commit: bool = True) -> AccountToken:
    """Einladung an ein Konto ohne Login (Prüfungen von Recht, Status und Limit im Aufrufer; ob die
    Adresse frei ist, prüft erst das Einlösen). Ersetzt eine offene Login-Bestätigung."""
    _revoke_open(db, user.id, "login_confirm")
    token = _issue(db, user, "invite", created_by_user_id=actor_user_id)
    if commit:
        db.commit()
    return token


def revoke_all_links(db: Session, user_id: int) -> None:
    """Ohne Commit: E-Mail, Passwort, Login oder Aktiv-Status haben sich geändert - ein Link an
    die alte Adresse bzw. für den alten Zustand darf danach nicht mehr funktionieren."""
    for purpose in PURPOSES:
        _revoke_open(db, user_id, purpose)


def revoke_invite(db: Session, user_id: int) -> None:
    _revoke_open(db, user_id, "invite")
    _revoke_open(db, user_id, "login_confirm")
    db.commit()


# ── Login-Adresse bestätigen (1.10) ─────────────────────────────────────


def mail_configured(db: Session) -> bool:
    """Ist der Mailversand eingerichtet? Ohne ihn erreicht kein Bestätigungslink die Person."""
    from app.models import PlatformNotificationSettings

    row = db.get(PlatformNotificationSettings, 1)
    return bool(row and row.email_enabled and row.smtp_host and row.email_from_address)


def login_email_available(db: Session, email: str, *, excluding_user_id: int | None) -> bool:
    """Ja/Nein: ist die Adresse plattformweit noch frei? Das Ergebnis geht NIE an eine Verwaltung,
    nur an die Person, die die Adresse per Link bestätigt hat (bzw. an den Plattform-Admin)."""
    from app.core.tenant_scope import tenant_scope_suspended

    statement = select(AppUser.id).where(AppUser.login_enabled.is_(True), AppUser.email == (email or "").strip().lower())
    if excluding_user_id is not None:
        statement = statement.where(AppUser.id != excluding_user_id)
    with tenant_scope_suspended(db):  # rls-ok: plattformweite Eindeutigkeit, liefert nur Ja/Nein
        return db.scalar(statement.limit(1)) is None


def limit_link_mails(actor_user_id: int | None, *, source: str | None = None, tenant_id: int | None = None) -> None:
    """Bestätigungslinks gehen an frei gewählte Adressen: höchstens 60 je Stunde und handelnder
    Person (wie die Einladung), damit niemand fremde Postfächer damit zuschüttet. Der automatische
    Abgleich aus hitobito (keine handelnde Person) hat ein eigenes Limit je Organisation
    (Security-Review 1.12: wer in hitobito Adressen ändert, löst sonst unbegrenzt Mails aus)."""
    from app.core.rate_limit import enforce_rate_limit

    if actor_user_id is None:
        if source == HITOBITO_SOURCE and tenant_id is not None:
            enforce_rate_limit(f"login-email-link:hitobito:{tenant_id}", limit=HITOBITO_LINKS_PER_HOUR, period_seconds=60 * 60)
        return
    enforce_rate_limit(f"login-email-link:{actor_user_id}", limit=60, period_seconds=60 * 60)


HITOBITO_SOURCE = "hitobito"
# Erstabgleich grosser Organisationen: viele Konten auf einmal, aber nicht unbegrenzt
HITOBITO_LINKS_PER_HOUR = 300


class EmailChangePending(ValueError):
    """Ein Adresswechsel, den die Person oder die Verwaltung angestossen hat, ist noch offen: der
    automatische Abgleich überschreibt ihn nicht (Security-Review 1.12)."""


def is_single_address(email: str) -> bool:
    """Genau eine einfache Adresse (addr-spec) - keine Listen, Anzeigenamen, Kommentare oder
    Steuerzeichen. Sonst ginge ein Bestätigungs- oder Reset-Link an mehrere Empfänger
    (Security-Review 1.10-Integration)."""
    value = (email or "").strip()
    if not value or len(value) > 254 or any(char in value for char in ',;<>"()[]\\') or any(ord(char) < 33 or ord(char) == 127 for char in value):
        return False
    local, sep, domain = value.rpartition("@")
    return bool(sep and local and domain and "@" not in local)


def request_email_change(
    db: Session, user: AppUser, new_email: str, *, actor_user_id: int | None, source: str | None = None,
) -> AccountToken | None:
    """Neue Login-Adresse als ausstehend speichern (ohne Commit): Link an die neue Adresse, Hinweis
    an die bisherige. Keine Prüfung, ob die Adresse frei ist - die Antwort an die Verwaltung ist für
    freie und vergebene Adressen gleich. Dieselbe Adresse wie bisher bricht eine offene Änderung ab.

    ``source="hitobito"`` (Datenhoheit 1.12): die Adresse kommt aus dem Mitglieder-Abgleich; der
    Hinweis an die bisherige Adresse sagt das und bittet, bei Unklarheit die Verwaltung zu
    informieren (wer in hitobito schreiben darf, könnte sonst die Login-Adresse umbiegen)."""
    new = (new_email or "").strip().lower()
    if not new:
        raise ValueError("Eine E-Mail-Adresse ist für einen Login erforderlich")
    if not is_single_address(new):
        raise ValueError("Ungültige E-Mail-Adresse")
    _lock_user(db, user.id)
    if actor_user_id is None and source == HITOBITO_SOURCE:
        # Automatischer Abgleich: einen offenen Wechsel anderen Ursprungs (Person selbst oder
        # Verwaltung, created_by gesetzt) nicht widerrufen; der Hinweis bleibt im Abgleich stehen.
        open_change = pending_email_change(db, user.id)
        if open_change is not None and open_change.created_by_user_id is not None:
            raise EmailChangePending("Ein anderer Adresswechsel ist noch offen")
    _revoke_open(db, user.id, "email_change")
    if new == (user.email or "").strip().lower():
        return None
    limit_link_mails(actor_user_id, source=source, tenant_id=user.tenant_id)
    token = _issue(db, user, "email_change", created_by_user_id=actor_user_id, new_email=new)
    by_admin = actor_user_id is None or actor_user_id != user.id
    payload: dict = {"at": _now().isoformat(), "by_admin": by_admin}
    details: dict = {"by_admin": by_admin}
    if source is not None:
        payload["source"] = details["source"] = source
    publish(db, kind="security.email_change_requested", tenant_id=user.tenant_id, recipient_ids=[user.id], payload=payload)
    AuditService().log(
        db, action="user.email_change_requested", tenant_id=user.tenant_id, actor_user_id=actor_user_id,
        entity_type="app_user", entity_id=user.id, details=details, commit=False,
    )
    from app.auth_security import events

    events.record(event_type="email_change.request", outcome="info", user_id=user.id, tenant_id=user.tenant_id, details={"by_admin": by_admin})
    return token


def cancel_email_change(db: Session, user_id: int) -> bool:
    """Offene Adressänderung abbrechen (ohne Commit). True, wenn es eine gab."""
    open_change = pending_email_change(db, user_id)
    _revoke_open(db, user_id, "email_change")
    return open_change is not None


def pending_email_change(db: Session, user_id: int) -> AccountToken | None:
    return pending_email_changes(db, [user_id]).get(user_id)


def pending_email_changes(db: Session, user_ids: list[int]) -> dict[int, AccountToken]:
    """Offene, nicht abgelaufene Adressänderungen je Konto (neueste)."""
    if not user_ids:
        return {}
    rows = db.scalars(
        select(AccountToken).where(
            AccountToken.user_id.in_(user_ids), AccountToken.purpose == "email_change",
            AccountToken.used_at.is_(None), AccountToken.revoked_at.is_(None),
            (AccountToken.expires_at.is_(None)) | (AccountToken.expires_at > _now()),
        ).order_by(AccountToken.id)
    ).all()
    return {row.user_id: row for row in rows}


def request_login_confirm(db: Session, user: AppUser, *, password_hash: str, actor_user_id: int | None) -> AccountToken:
    """Login mit von der Verwaltung gesetztem Passwort (ohne Commit): das Passwort wird gespeichert,
    der Login aber erst mit dem Link an die Adresse aktiv. Wie die Einladung ohne Prüfung, ob die
    Adresse frei ist."""
    if not is_single_address(user.email or ""):
        raise ValueError("Ungültige E-Mail-Adresse")
    limit_link_mails(actor_user_id)
    _lock_user(db, user.id)
    user.password_hash = password_hash
    _revoke_open(db, user.id, "invite")
    return _issue(db, user, "login_confirm", created_by_user_id=actor_user_id)


# ── Einlösen ────────────────────────────────────────────────────────────


def _valid_token(db: Session, token: str) -> tuple[AccountToken, AppUser] | None:
    if not token or len(token) > 200:
        return None
    row = db.scalar(select(AccountToken).where(AccountToken.token_hash == hash_token(token)))
    if row is None or row.used_at is not None or row.revoked_at is not None or row.expires_at is None or row.expires_at <= _now():
        return None
    user = db.get(AppUser, row.user_id)
    if user is None or user.tenant_id != row.tenant_id or not user.is_active or user.has_left or not (user.email or "").strip():
        return None
    if not _login_state_matches(row, user):
        return None
    if row.purpose == "login_confirm" and not user.password_hash:
        return None
    # Defense in depth (Security-Review N2): der Link gilt nur für die Adresse, an die er ging
    if row.sent_to and row.sent_to != _link_target(row, user):
        return None
    return row, user


def _link_target(row: AccountToken, user: AppUser) -> str:
    """Adresse, an die ein Link geht: die neue bei einer Adressänderung, sonst die des Kontos."""
    return ((row.new_email if row.purpose == "email_change" else user.email) or "").strip().lower()


def _login_state_matches(row: AccountToken, user: AppUser) -> bool:
    """Passwort zurücksetzen und Adresse ändern nur mit Login, Einladung und Login-Bestätigung nur
    ohne (danach hat das Konto einen Login)."""
    return (row.purpose in WITHOUT_LOGIN) != bool(user.login_enabled)


def preview(db: Session, token: str) -> dict | None:
    found = _valid_token(db, token)
    if found is None:
        return None
    row, user = found
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == user.tenant_id)) or ""
    email = row.new_email if row.purpose == "email_change" else user.email
    # Nur wer den Link aus der Mail an diese Adresse hat, erfährt hier, ob sie frei ist (1.10)
    available = True if row.purpose == "password_reset" else login_email_available(db, email, excluding_user_id=user.id)
    return {"purpose": row.purpose, "display_name": user.display_name, "email": email, "tenant_name": tenant_name, "email_available": available}


def complete(db: Session, token: str, password: str) -> str:
    """Setzt das Passwort (Einladung: dazu den Login) und verbraucht den Link. Liefert den Zweck."""
    return complete_for_user(db, token, password)[0]


def complete_for_user(db: Session, token: str, password: str) -> tuple[str, AppUser]:
    """Wie ``complete``, liefert zusätzlich das Konto (Erstlogin: danach folgt der zweite Faktor,
    siehe ``MfaService.start_invite_setup``). Das Passwort muss die Passwortregel erfüllen
    (app/core/password_policy.py, gleiche Regel wie die Anzeige auf /auth/set-password); ein zu
    schwaches Passwort verbraucht den Link nicht."""
    from app.services import user_limit_service
    found = _valid_token(db, token)
    if found is None or found[0].purpose not in ("password_reset", "invite"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "link_invalid", "message": "Der Link ist ungültig oder abgelaufen."})
    row, user = found
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == user.tenant_id))
    ensure_password_acceptable(password, personal=(user.first_name, user.last_name, user.display_name, user.email, tenant_name))
    # Gegen gleichzeitiges zweites Einlösen: Zeile sperren und erneut prüfen
    # populate_existing: row liegt schon in der Identity-Map; ohne die Option lieferte die Sperrabfrage
    # das veraltete Objekt (used_at=None) und zwei gleichzeitige Requests lösten denselben Link ein.
    locked = db.scalar(select(AccountToken).where(AccountToken.id == row.id).with_for_update().execution_options(populate_existing=True))
    if (
        locked is None or locked.used_at is not None or locked.revoked_at is not None
        or locked.expires_at is None or locked.expires_at <= _now()
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "link_invalid", "message": "Der Link ist ungültig oder abgelaufen."})
    now = _now()
    if row.purpose == "invite":
        # Erst hier (1.10): ist die Adresse schon vergeben, erfährt das nur die eingeladene Person;
        # die Einladung bleibt offen und läuft für die Verwaltung normal ab.
        _ensure_email_available_for_link(db, user, user.email, row.purpose)
        user_limit_service.ensure_login_capacity(db, user.tenant_id, for_user_id=user.id)
        user.email = user.email.strip().lower()
        user.login_enabled = True
    user.password_hash = hash_password(password)
    user.session_revoke_at = now
    locked.used_at = now
    _revoke_open(db, user.id, "password_reset")
    _revoke_open(db, user.id, "invite")
    _revoke_open(db, user.id, "login_confirm")
    if row.purpose == "password_reset":
        notify_security(db, user, "security.password_changed")
        # Passwort vergessen = mögliche Übernahme: alle Sessions und bekannten Geräte vergessen
        from app.auth_security import devices, sessions

        sessions.revoke_all(db, user.id, reason="password_reset")
        devices.revoke_all(db, user.id)
    _commit_login_email(db)
    from app.auth_security import events

    events.record(event_type="reset.complete", outcome="success", user_id=user.id, tenant_id=user.tenant_id, details={"purpose": row.purpose})
    AuditService().log(
        db, action="user.password_reset" if row.purpose == "password_reset" else "user.invite_accepted",
        tenant_id=user.tenant_id, actor_user_id=user.id, entity_type="app_user", entity_id=user.id,
    )
    return row.purpose, user


def _ensure_email_available_for_link(db: Session, user: AppUser, email: str, purpose: str) -> None:
    """Konflikt nur der Person melden, die den Link aus der Mail an diese Adresse eingelöst hat.
    Der Link bleibt offen (die Verwaltung sieht weiter «ausstehend», bis er abläuft); kein
    Audit-Eintrag im Verein, nur ein Sicherheitsereignis für den Plattform-Admin."""
    if login_email_available(db, email, excluding_user_id=user.id):
        return
    from app.auth_security import events

    events.record(event_type="account_link.email_unavailable", outcome="failure", user_id=user.id, tenant_id=user.tenant_id, details={"purpose": purpose})
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=EMAIL_UNAVAILABLE)


def _commit_login_email(db: Session) -> None:
    """Commit, der eine Login-Adresse setzen kann: verliert die Person das Rennen um die Adresse
    (uq_app_user_login_email), bekommt sie dieselbe Meldung wie bei einer vergebenen Adresse."""
    from sqlalchemy.exc import IntegrityError

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if "uq_app_user_login_email" not in str(exc.orig):
            raise
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=EMAIL_UNAVAILABLE) from exc


def confirm(db: Session, token: str) -> tuple[str, AppUser]:
    """Bestätigung einer Login-Adresse über den Link (``email_change`` bzw. ``login_confirm``).
    Erst hier wird geprüft, ob die Adresse frei ist; ein Konflikt geht nur an die bestätigende
    Person (409 ``login_email_unavailable``), der Link bleibt offen. Mit Commit."""
    from app.services import user_limit_service

    found = _valid_token(db, token)
    if found is None or found[0].purpose not in ("email_change", "login_confirm"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "link_invalid", "message": "Der Link ist ungültig oder abgelaufen."})
    row, user = found
    locked = db.scalar(select(AccountToken).where(AccountToken.id == row.id).with_for_update().execution_options(populate_existing=True))
    if (
        locked is None or locked.used_at is not None or locked.revoked_at is not None
        or locked.expires_at is None or locked.expires_at <= _now()
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "link_invalid", "message": "Der Link ist ungültig oder abgelaufen."})
    purpose = locked.purpose
    now = _now()
    by_admin = locked.created_by_user_id is not None and locked.created_by_user_id != user.id
    if purpose == "email_change":
        new_email = (locked.new_email or "").strip().lower()
        _ensure_email_available_for_link(db, user, new_email, purpose)
        old_email = user.email
        user.email = new_email
        locked.used_at = now
        # Offene Links an die alte Adresse gelten nicht mehr
        _revoke_open(db, user.id, "password_reset")
        _revoke_open(db, user.id, "email_change")
        # Neue Login-Adresse = neue Identität: bestehende Sitzungen enden (SECURITY-RULES 3.3,
        # Security-Review 1.10); danach mit der neuen Adresse anmelden
        user.session_revoke_at = now
        notify_email_changed(db, user, old_email, by_admin=by_admin)
        action = "user.email_change_confirmed"
    else:
        _ensure_email_available_for_link(db, user, user.email, purpose)
        user_limit_service.ensure_login_capacity(db, user.tenant_id, for_user_id=user.id)
        user.email = user.email.strip().lower()
        user.login_enabled = True
        user.session_revoke_at = now
        locked.used_at = now
        for other in PURPOSES:
            _revoke_open(db, user.id, other)
        action = "user.login_confirmed"
    _commit_login_email(db)
    from app.auth_security import events

    events.record(event_type="account_link.confirm", outcome="success", user_id=user.id, tenant_id=user.tenant_id, details={"purpose": purpose})
    AuditService().log(db, action=action, tenant_id=user.tenant_id, actor_user_id=user.id, entity_type="app_user", entity_id=user.id, details={"by_admin": by_admin})
    return purpose, user


# ── Sicherheitshinweise ─────────────────────────────────────────────────


def notify_security(db: Session, user: AppUser | None, kind: str, *, by_admin: bool = False) -> None:
    """Sicherheitshinweis an die Person selbst (ohne Commit, in der Transaktion des Aufrufers)."""
    if user is None or not user.login_enabled:
        return
    publish(db, kind=kind, tenant_id=user.tenant_id, recipient_ids=[user.id], payload={"at": _now().isoformat(), "by_admin": by_admin})


def notify_email_changed(db: Session, user: AppUser | None, old_email: str | None, *, by_admin: bool) -> None:
    """Hinweis «Deine Login-E-Mail wurde geändert» an die bisherige Adresse (ohne Links/Token).

    Wer eine fremde Adresse einträgt, übernimmt sonst still das Konto: die alte Adresse ist die
    einzige, die davon erfährt. Ohne Commit, in der Transaktion des Aufrufers."""
    old = (old_email or "").strip().lower()
    if user is None or not user.login_enabled or not old or old == (user.email or "").strip().lower():
        return
    publish(
        db, kind="security.email_changed", tenant_id=user.tenant_id, recipient_ids=[user.id],
        payload={"at": _now().isoformat(), "by_admin": by_admin, "old_email": old},
    )


# ── Versand (dispatch.ITEM_LOADERS) ─────────────────────────────────────


def link_items_for(db: Session, notifications: list, recipient_id: int, *, base_url: str | None = None) -> dict[int, dict]:
    """Erzeugt beim Versand das Token des neuesten offenen Links; alles andere ist überholt."""
    if not base_url:
        return {}
    items: dict[int, dict] = {}
    for notification in sorted(notifications, key=lambda n: n.id, reverse=True)[:1]:
        row = db.get(AccountToken, notification.subject_id) if notification.subject_id else None
        if row is None or row.user_id != recipient_id or row.tenant_id != notification.tenant_id or row.used_at or row.revoked_at:
            continue
        user = db.get(AppUser, recipient_id)
        if user is None or not _login_state_matches(row, user):
            continue
        token = secrets.token_urlsafe(32)
        now = _now()
        row.token_hash, row.sent_at, row.expires_at = hash_token(token), now, now + TOKEN_TTL[row.purpose]
        row.sent_to = _link_target(row, user)
        if row.purpose in ("email_change", "login_confirm"):
            link = f"{base_url}{CONFIRM_EMAIL_PATH}#token={token}"
        else:
            # kind=invite (nicht geheim) lässt die Seite bei einem abgelaufenen Link den richtigen
            # Ausweg zeigen: eine neue Einladung beim Verein statt «Passwort vergessen».
            link = f"{base_url}{SET_PASSWORD_PATH}#token={token}" + ("&kind=invite" if row.purpose == "invite" else "")
        items[notification.id] = {
            "kind": notification.kind,
            "link": link,
            "valid_hours": int(TOKEN_TTL[row.purpose].total_seconds() // 3600),
            "valid_minutes": int(TOKEN_TTL[row.purpose].total_seconds() // 60),
            "by_admin": row.created_by_user_id is not None and row.created_by_user_id != recipient_id,
        }
        if row.purpose == "email_change":
            # Der Bestätigungslink geht an die NEUE Adresse (``to``, dispatch)
            items[notification.id]["to"] = row.new_email
    return items


def security_items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    items: dict[int, dict] = {}
    for notification in notifications:
        at = notification.payload.get("at")
        items[notification.id] = {
            "kind": notification.kind,
            "at": datetime.fromisoformat(at) if at else notification.created_at,
            "by_admin": bool(notification.payload.get("by_admin")),
            "source": notification.payload.get("source") if notification.payload.get("source") == "hitobito" else None,
        }
    return items


def email_changed_items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    """Je Änderung eine Mail an die damals alte Adresse (``to`` überschreibt im Versand die
    aktuelle Adresse der Person)."""
    items = security_items_for(db, notifications, recipient_id)
    for notification in notifications:
        old_email = (notification.payload.get("old_email") or "").strip()
        if not old_email:
            items.pop(notification.id, None)
            continue
        items[notification.id]["to"] = old_email
    return items


def login_items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    """Anmeldeschutz (app/auth_security/notify.py): Zeitpunkt, Gerät (grob, «Firefox · Windows»),
    Gründe als Codes, Anzahl Fehlversuche. Keine IP, kein Ort (nicht gespeichert)."""
    items: dict[int, dict] = {}
    for notification in notifications:
        payload = notification.payload or {}
        at = payload.get("at")
        items[notification.id] = {
            "kind": notification.kind,
            "at": datetime.fromisoformat(at) if at else notification.created_at,
            "device": (payload.get("device") or "")[:64] or None,
            "reasons": [str(reason)[:32] for reason in payload.get("reasons") or []][:8],
            "count": int(payload.get("count") or 0),
            # Ländercode (notify._payload); render._render_login zeigt den übersetzten Namen
            "country": str(payload.get("country") or "")[:2] or None,
        }
    return items


def incident_notice_items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    """Sicherheitshinweis zu einem Vorfall (app/auth_security/incident_actions.py): nur Regel-Art,
    Zeitraum, Zahlen des eigenen Vereins und die Vorfall-Nummer - nichts aus anderen Vereinen."""
    items: dict[int, dict] = {}
    for notification in notifications:
        payload = notification.payload or {}
        try:
            start = datetime.fromisoformat(payload["start"])
            end = datetime.fromisoformat(payload["end"])
        except (KeyError, TypeError, ValueError):
            continue
        items[notification.id] = {
            "kind": notification.kind,
            "rule": str(payload.get("rule") or "")[:32],
            "start": start,
            "end": end,
            "failures": int(payload.get("failures") or 0),
            "accounts": int(payload.get("accounts") or 0),
            "incident": str(payload.get("incident") or "")[:16],
        }
    return items
