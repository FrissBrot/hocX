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

Gekapertes Postfach (1.13, Bedrohungsmodell TM-03):
- Der Hinweis an die bisherige Adresse trägt einen «Das war ich nicht»-Link (``veto``, 7 Tage, nur
  der Hash in ``account_token.veto_token_hash``): er bricht die Änderung ab, beendet alle Sitzungen
  und erzeugt ein Sicherheitsereignis. Ist die Änderung schon wirksam, beendet er nur die Sitzungen.
- Konten ohne zweiten Faktor: die bestätigte neue Adresse wird erst nach der Haltefrist
  (``auth_email_change_hold_hours`` ab Antrag) wirksam (``confirmed_at``/``effective_at``, Job
  ``email_change_apply``). Mit Faktor bestätigt die Person die Änderung im Vorgang
  (``auth_security/action_confirm.py``), dann gilt sie sofort mit dem Link.
- Nach «Passwort vergessen» ohne zweiten Faktor sind sensible Aktionen ``auth_reset_cooldown_hours``
  gesperrt (``app_user.sensitive_locked_until``).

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

# passkey_reset (1.15, Notweg der Passkey-Pflicht, services/passkey_reset_service.py): nach dem
# Zurücksetzen der Passkeys richtet die Person den neuen nur mit diesem Link UND dem Passwort ein
PURPOSES = ("password_reset", "invite", "email_change", "login_confirm", "passkey_reset")
TOKEN_TTL = {
    "password_reset": timedelta(minutes=60), "invite": timedelta(days=7),
    "email_change": timedelta(hours=24), "login_confirm": timedelta(days=7),
    "passkey_reset": timedelta(hours=24),
}
KIND_BY_PURPOSE = {
    "password_reset": "account.password_reset", "invite": "account.invite",
    "email_change": "account.email_change", "login_confirm": "account.login_confirm",
    "passkey_reset": "account.passkey_reset",
}
# Einrichtungslink nach dem Zurücksetzen der Passkeys: Token im Fragment der Anmeldeseite
PASSKEY_RESET_PATH = "/login"
# Zwecke, deren Konto (noch) keinen Login hat: der Link schaltet ihn erst frei
WITHOUT_LOGIN = frozenset({"invite", "login_confirm"})
SET_PASSWORD_PATH = "/auth/set-password"
CONFIRM_EMAIL_PATH = "/auth/confirm-email"
# «Das war ich nicht» (1.13, TM-03): Link in der Mail an die bisherige Adresse
VETO_EMAIL_PATH = "/auth/email-change-veto"
# «Das war ich nicht» zu einem neuen zweiten Faktor (1.13, TM-14)
VETO_FACTOR_PATH = "/auth/factor-veto"
VETO_TTL = timedelta(days=7)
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


def limit_link_mails(actor_user_id: int | None) -> None:
    """Bestätigungslinks gehen an frei gewählte Adressen: höchstens 60 je Stunde und handelnder
    Person (wie die Einladung), damit niemand fremde Postfächer damit zuschüttet. Seit 1.12 löst auch
    eine Adresse aus hitobito einen Link nur noch durch eine handelnde Person aus («Übernehmen»)."""
    if actor_user_id is None:
        return
    from app.core.rate_limit import enforce_rate_limit

    enforce_rate_limit(f"login-email-link:{actor_user_id}", limit=60, period_seconds=60 * 60)


class AccountInputError(ValueError):
    """Kuratierter Eingabefehler mit stabilem Code (F-291): bleibt ein ValueError (Aufrufer wie der
    hitobito-Abgleich fangen ihn so), die Routen geben ``detail`` mit Code weiter
    (``input_error_detail``); das Frontend übersetzt security.apiErrors.<code>."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.detail = {"code": code, "message": message}


def input_error_detail(exc: ValueError) -> dict | str:
    """``detail`` für eine HTTPException aus einem kuratierten ValueError: mit Code, falls vorhanden."""
    return exc.detail if isinstance(exc, AccountInputError) else str(exc)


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
    source_name: str | None = None,
) -> AccountToken | None:
    """Neue Login-Adresse als ausstehend speichern (ohne Commit): Link an die neue Adresse, Hinweis
    an die bisherige. Keine Prüfung, ob die Adresse frei ist - die Antwort an die Verwaltung ist für
    freie und vergebene Adressen gleich. Dieselbe Adresse wie bisher bricht eine offene Änderung ab.

    ``source="hitobito"`` (Datenhoheit 1.12): die Adresse kommt aus dem Mitglieder-Abgleich und wurde
    von der Person bzw. der Verwaltung übernommen (nie automatisch, Nutzer-Entscheid 03.12.2026); der
    Hinweis an die bisherige Adresse sagt das und bittet, bei Unklarheit die Verwaltung zu
    informieren (wer in hitobito schreiben darf, könnte sonst die Login-Adresse umbiegen).
    ``source_name``: Name der Datenbank für den Hinweis (MiData, jubla.db, cevi.db bzw. Verbindungsname)."""
    new = (new_email or "").strip().lower()
    if not new:
        raise AccountInputError("login_email_required", "Eine E-Mail-Adresse ist für einen Login erforderlich")
    if not is_single_address(new):
        raise AccountInputError("email_invalid", "Ungültige E-Mail-Adresse.")
    _lock_user(db, user.id)
    _revoke_open(db, user.id, "email_change")
    if new == (user.email or "").strip().lower():
        return None
    limit_link_mails(actor_user_id)
    token = _issue(db, user, "email_change", created_by_user_id=actor_user_id, new_email=new)
    # Haltefrist beim Antrag festlegen (1.13): ein erst danach eingerichteter Faktor hebt sie nicht auf
    planned_hold = _planned_hold(db, user)
    if planned_hold is not None:
        token.effective_at = planned_hold
    by_admin = actor_user_id is None or actor_user_id != user.id
    payload: dict = {"at": _now().isoformat(), "by_admin": by_admin, "token_id": token.id}
    details: dict = {"by_admin": by_admin}
    if source is not None:
        payload["source"] = details["source"] = source
        if source_name:
            payload["source_name"] = source_name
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
        raise AccountInputError("email_invalid", "Ungültige E-Mail-Adresse.")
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
    """Vorschau der Link-Seiten (Passwort setzen, Adresse bestätigen); Einrichtungslinks der
    Passkey-Pflicht (``passkey_reset``) haben keine Vorschau."""
    found = _valid_token(db, token)
    if found is not None and found[0].purpose == "passkey_reset":
        return None
    return _preview(db, token)


def _preview(db: Session, token: str) -> dict | None:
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
        # Reset als Reaktion auf eine fremde Adressänderung (1.13): offene bzw. gehaltene Änderung endet
        _revoke_open(db, user.id, "email_change")
        notify_security(db, user, "security.password_changed")
        # Passwort vergessen = mögliche Übernahme: alle Sessions und bekannten Geräte vergessen
        from app.auth_security import devices, sessions

        sessions.revoke_all(db, user.id, reason="password_reset")
        devices.revoke_all(db, user.id)
        _start_reset_cooldown(db, user, now)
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
    held_until = None
    if purpose == "email_change":
        new_email = (locked.new_email or "").strip().lower()
        _ensure_email_available_for_link(db, user, new_email, purpose)
        held_until = _hold_until(db, user, locked, now)
        if held_until is not None:
            # Konto ohne zweiten Faktor (1.13): bestätigt, aber erst nach der Haltefrist wirksam.
            # Der Link ist damit verbraucht; Abbruch per «Das war ich nicht» oder im Profil.
            locked.confirmed_at, locked.effective_at = now, held_until
            locked.token_hash = None
            locked.expires_at = held_until + timedelta(days=7)
            action = "user.email_change_held"
        else:
            _apply_email_change(db, user, locked, now, by_admin=by_admin)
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

    events.record(event_type="account_link.confirm", outcome="success", user_id=user.id, tenant_id=user.tenant_id,
                  details={"purpose": purpose, "mode": "held" if held_until else "direct"})
    AuditService().log(db, action=action, tenant_id=user.tenant_id, actor_user_id=user.id, entity_type="app_user", entity_id=user.id, details={"by_admin": by_admin})
    return ("email_change_held" if held_until else purpose), user


def _apply_email_change(db: Session, user: AppUser, token: AccountToken, now: datetime, *, by_admin: bool) -> None:
    """Neue Login-Adresse wirksam machen (ohne Commit): Link bzw. Haltefrist sind erledigt."""
    old_email = user.email
    user.email = (token.new_email or "").strip().lower()
    token.used_at = now
    # Offene Links an die alte Adresse gelten nicht mehr
    _revoke_open(db, user.id, "password_reset")
    _revoke_open(db, user.id, "email_change")
    # Neue Login-Adresse = neue Identität: bestehende Sitzungen enden (SECURITY-RULES 3.3,
    # Security-Review 1.10); danach mit der neuen Adresse anmelden. Auch im Sitzungsregister
    # beenden (R-1, 1.15): sonst standen sie in «Aktive Sitzungen» und in der Sicherheitsübersicht
    # weiter als offen, obwohl session_revoke_at sie schon ungültig machte.
    user.session_revoke_at = now
    from app.auth_security import sessions

    sessions.revoke_all(db, user.id, reason="email_change")
    notify_email_changed(db, user, old_email, by_admin=by_admin)


def _has_second_factor(db: Session, user_id: int) -> bool:
    from app.models import UserMfaFactor

    return db.scalar(select(UserMfaFactor.id).where(UserMfaFactor.user_id == user_id).limit(1)) is not None


def _hold_until(db: Session, user: AppUser, token: AccountToken, now: datetime) -> datetime | None:
    """Haltefrist (1.13): Konten ohne zweiten Faktor bekommen die neue Adresse erst
    ``auth_email_change_hold_hours`` nach dem Antrag. None = sofort wirksam."""
    from app.core.config import settings

    # Beim Antrag festgelegt (_planned_hold): gilt auch, wenn inzwischen ein Faktor dazukam
    planned = token.effective_at
    if planned is not None:
        planned = planned if planned.tzinfo else planned.replace(tzinfo=timezone.utc)
        return planned if planned > now else None
    hours = settings.auth_email_change_hold_hours
    if hours <= 0 or _has_second_factor(db, user.id):
        return None
    created = token.created_at if token.created_at.tzinfo else token.created_at.replace(tzinfo=timezone.utc)
    effective = created + timedelta(hours=hours)
    return effective if effective > now else None


def _planned_hold(db: Session, user: AppUser) -> datetime | None:
    """Haltefrist ab Antrag für ein Konto, das beim Antrag keinen zweiten Faktor hat (sonst None)."""
    from app.core.config import settings

    hours = settings.auth_email_change_hold_hours
    if hours <= 0 or _has_second_factor(db, user.id):
        return None
    return _now() + timedelta(hours=hours)


def _start_reset_cooldown(db: Session, user: AppUser, now: datetime) -> None:
    """Sperrfrist nach «Passwort vergessen» ohne zweiten Faktor (1.13, TM-03; ohne Commit)."""
    from app.core.config import settings

    hours = settings.auth_reset_cooldown_hours
    if hours > 0 and not _has_second_factor(db, user.id):
        user.sensitive_locked_until = now + timedelta(hours=hours)


def apply_held_email_changes(db: Session) -> dict[str, int]:
    """Job ``email_change_apply`` (1.13): bestätigte Adressänderungen nach Ablauf der Haltefrist
    wirksam machen. Ist die Adresse inzwischen vergeben, verfällt die Änderung (nur Ereignis)."""
    from app.auth_security import events
    from app.core.tenant_scope import tenant_scope

    applied = dropped = 0
    now = _now()
    due = db.execute(
        select(AccountToken.id, AccountToken.tenant_id).where(
            AccountToken.purpose == "email_change", AccountToken.confirmed_at.is_not(None), AccountToken.used_at.is_(None),
            AccountToken.revoked_at.is_(None), AccountToken.effective_at <= now,
        ).order_by(AccountToken.effective_at).limit(200)
    ).all()
    for token_id, tenant_id in due:
        with tenant_scope(db, tenant_id):
            token = db.scalar(select(AccountToken).where(AccountToken.id == token_id).with_for_update().execution_options(populate_existing=True))
            if token is None or token.used_at is not None or token.revoked_at is not None:
                db.rollback()
                continue
            user = db.get(AppUser, token.user_id)
            new_email = (token.new_email or "").strip().lower()
            if (
                user is None or user.tenant_id != token.tenant_id or not user.is_active or user.has_left or not user.login_enabled
                or not login_email_available(db, new_email, excluding_user_id=user.id)
            ):
                token.revoked_at = now
                db.commit()
                if user is not None:
                    events.record(event_type="account_link.email_unavailable", outcome="failure", user_id=user.id, tenant_id=user.tenant_id,
                                  details={"purpose": "email_change", "mode": "held"})
                dropped += 1
                continue
            by_admin = token.created_by_user_id is not None and token.created_by_user_id != user.id
            _apply_email_change(db, user, token, now, by_admin=by_admin)
            try:
                _commit_login_email(db)
            except HTTPException:
                # Adresse im Rennen vergeben: Änderung verfällt (nicht später doch noch wirksam)
                db.execute(update(AccountToken).where(AccountToken.id == token_id).values(revoked_at=now))
                db.commit()
                dropped += 1
                continue
            events.record(event_type="email_change.applied", outcome="success", user_id=user.id, tenant_id=user.tenant_id, details={"mode": "held"})
            AuditService().log(db, action="user.email_change_confirmed", tenant_id=user.tenant_id, actor_user_id=None, entity_type="app_user",
                               entity_id=user.id, details={"by_admin": by_admin, "held": True})
            applied += 1
    return {"applied": applied, "dropped": dropped}


def veto_email_change(db: Session, token: str) -> str:
    """«Das war ich nicht» aus der Mail an die bisherige Adresse (1.13, TM-03). Offene Änderung:
    abbrechen. In jedem Fall alle Sitzungen und bekannten Geräte beenden, Sicherheitsereignis und
    Audit. Einmalig. Liefert ``cancelled`` bzw. ``already_applied``; ungültig → 400 ``link_invalid``."""
    from app.auth_security import devices, events, sessions

    invalid = HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "link_invalid", "message": "Der Link ist ungültig oder abgelaufen."})
    if not token or len(token) > 200:
        raise invalid
    row = db.scalar(
        select(AccountToken).where(AccountToken.veto_token_hash == hash_token(token), AccountToken.purpose == "email_change")
        .with_for_update().execution_options(populate_existing=True)
    )
    now = _now()
    if row is None or row.veto_expires_at is None or row.veto_expires_at <= now:
        raise invalid
    user = db.get(AppUser, row.user_id)
    if user is None or user.tenant_id != row.tenant_id:
        raise invalid
    row.veto_token_hash = None
    if row.used_at is None and row.revoked_at is None:
        row.revoked_at = now
        result = "cancelled"
    else:
        result = "already_applied" if row.used_at is not None else "cancelled"
    user.session_revoke_at = now
    sessions.revoke_all(db, user.id, reason="email_change_veto")
    devices.revoke_all(db, user.id)
    db.commit()
    events.record(event_type="email_change.veto", outcome="blocked" if result == "cancelled" else "info", user_id=user.id,
                  tenant_id=user.tenant_id, details={"reason": result})
    AuditService().log(db, action="user.email_change_vetoed", tenant_id=user.tenant_id, actor_user_id=None, entity_type="app_user",
                       entity_id=user.id, details={"result": result})
    return result


# ── Sicherheitshinweise ─────────────────────────────────────────────────


def notify_security(db: Session, user: AppUser | None, kind: str, *, by_admin: bool = False, extra: dict | None = None) -> None:
    """Sicherheitshinweis an die Person selbst (ohne Commit, in der Transaktion des Aufrufers).
    ``extra``: z. B. ``factor_id`` für den «Das war ich nicht»-Link zu einem neuen Faktor (1.13)."""
    if user is None or not user.login_enabled:
        return
    publish(db, kind=kind, tenant_id=user.tenant_id, recipient_ids=[user.id],
            payload={"at": _now().isoformat(), "by_admin": by_admin, **(extra or {})})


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
        elif row.purpose == "passkey_reset":
            link = f"{base_url}{PASSKEY_RESET_PATH}#passkey-reset={token}"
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


def _veto_link(db: Session, notification, recipient_id: int, base_url: str | None) -> str | None:
    """«Das war ich nicht»-Link (1.13) zum Hinweis «neue Login-Adresse beantragt» bzw. «neuer Faktor»:
    Token erst beim Versand, nur der Hash wird gespeichert, das Token steht nur im URL-Fragment."""
    if not base_url:
        return None
    if notification.kind == "security.mfa_added":
        return _factor_veto_link(db, notification, recipient_id, base_url)
    if notification.kind != "security.email_change_requested":
        return None
    token_id = (notification.payload or {}).get("token_id")
    row = db.get(AccountToken, int(token_id)) if isinstance(token_id, int) else None
    if row is None or row.user_id != recipient_id or row.purpose != "email_change" or row.used_at or row.revoked_at:
        return None
    token = secrets.token_urlsafe(32)
    row.veto_token_hash, row.veto_expires_at = hash_token(token), _now() + VETO_TTL
    return f"{base_url}{VETO_EMAIL_PATH}#token={token}"


def _factor_veto_link(db: Session, notification, recipient_id: int, base_url: str) -> str | None:
    from app.models import UserMfaFactor

    payload = notification.payload or {}
    factor_id = payload.get("factor_id")
    # Nur für einen weiteren Faktor (Konto hatte schon einen): beim ersten Faktor würde ein
    # gekapertes Postfach sonst den einzigen Faktor entfernen (Security-Review 1.13)
    if not payload.get("veto"):
        return None
    factor = db.get(UserMfaFactor, int(factor_id)) if isinstance(factor_id, int) else None
    if factor is None or factor.user_id != recipient_id or factor.veto_token_hash is not None:
        return None
    token = secrets.token_urlsafe(32)
    factor.veto_token_hash, factor.veto_expires_at = hash_token(token), _now() + VETO_TTL
    return f"{base_url}{VETO_FACTOR_PATH}#token={token}"


def veto_new_factor(db: Session, token: str) -> str:
    """«Das war ich nicht» aus dem Hinweis «Neuer zweiter Faktor» (1.13, TM-14; Link nur für einen
    weiteren Faktor): entfernt genau diesen Faktor, solange ein älterer bleibt (``removed``), sonst nur
    die Sitzungen (``sessions_ended``). In jedem Fall alle Sitzungen und bekannten Geräte beendet,
    Sperrfrist für sensible Aktionen, Sicherheitsereignis und Audit. Einmalig; ungültig → 400."""
    from app.auth_security import devices, events, sessions
    from app.models import UserMfaFactor

    invalid = HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "link_invalid", "message": "Der Link ist ungültig oder abgelaufen."})
    if not token or len(token) > 200:
        raise invalid
    found = db.scalar(select(UserMfaFactor.user_id).where(UserMfaFactor.veto_token_hash == hash_token(token)))
    if found is None:
        raise invalid
    # Konto zuerst sperren (gleiche Reihenfolge wie delete_self_factor), dann den Faktor
    user = db.scalar(select(AppUser).where(AppUser.id == found).with_for_update().execution_options(populate_existing=True))
    factor = db.scalar(
        select(UserMfaFactor).where(UserMfaFactor.veto_token_hash == hash_token(token)).with_for_update().execution_options(populate_existing=True)
    )
    now = _now()
    if user is None or factor is None or factor.user_id != user.id or factor.veto_expires_at is None or factor.veto_expires_at <= now:
        raise invalid
    factor_type = factor.factor_type
    factor_id = factor.id
    # Nur entfernen, solange ein älterer Faktor bleibt - nie den letzten (sonst genügte ein gekapertes
    # Postfach, um den zweiten Faktor auszuhebeln). Sonst nur Sitzungen beenden und melden.
    older = db.scalar(select(UserMfaFactor.id).where(
        UserMfaFactor.user_id == user.id, UserMfaFactor.id < factor.id,
    ).limit(1))
    removed = older is not None
    if removed:
        db.delete(factor)
    else:
        factor.veto_token_hash = None
    db.flush()
    user.session_revoke_at = now
    # Wie nach einem Reset ohne Faktor: sensible Aktionen vorübergehend gesperrt
    from app.core.config import settings

    if settings.auth_reset_cooldown_hours > 0:
        user.sensitive_locked_until = max(user.sensitive_locked_until or now, now + timedelta(hours=settings.auth_reset_cooldown_hours))
    sessions.revoke_all(db, user.id, reason="factor_veto")
    devices.revoke_all(db, user.id)
    if removed:
        notify_security(db, user, "security.mfa_removed")
    db.commit()
    if removed:
        from app.services.mfa_service import MfaService

        service = MfaService()
        service._sync_preferred_factor_type(db, user, service._list_factors(db, user.id))
    events.record(event_type="mfa.remove", outcome="blocked" if removed else "info", user_id=user.id, tenant_id=user.tenant_id,
                  details={"factor": "passkey" if factor_type == "webauthn" else factor_type, "reason": "factor_veto"})
    AuditService().log(db, action="user.mfa_factor_vetoed", tenant_id=user.tenant_id, actor_user_id=None, entity_type="user_mfa_factor",
                       entity_id=factor_id, details={"factor": factor_type, "removed": removed})
    return "removed" if removed else "sessions_ended"


def security_items_for(db: Session, notifications: list, recipient_id: int, base_url: str | None = None, **_) -> dict[int, dict]:
    items: dict[int, dict] = {}
    for notification in notifications:
        at = notification.payload.get("at")
        items[notification.id] = {
            "veto_link": _veto_link(db, notification, recipient_id, base_url),
            "kind": notification.kind,
            "at": datetime.fromisoformat(at) if at else notification.created_at,
            "by_admin": bool(notification.payload.get("by_admin")),
            "source": notification.payload.get("source") if notification.payload.get("source") == "hitobito" else None,
            "source_name": str(notification.payload.get("source_name") or "") if notification.payload.get("source") == "hitobito" else "",
        }
        if notification.kind == "security.passkey_reset_notice":
            # Passkey-Pflicht (1.15): Variante und Namen (Person, Handelnde) aus dem payload
            items[notification.id].update({
                "source": str(notification.payload.get("variant") or "reset"),
                "person": str(notification.payload.get("person") or ""),
                "actor": str(notification.payload.get("actor") or ""),
            })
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
