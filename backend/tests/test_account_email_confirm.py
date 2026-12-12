"""Login-Adressen erst nach Bestätigung (hocX 1.10, Entscheid 30.11.2026, Migration 0450).

Ob eine Adresse auf hocX schon einen Login hat (Login-Adressen sind plattformweit eindeutig), darf
eine Vereins-Verwaltung nicht erfahren - weder bei der Einladung noch beim Ändern der Login-Adresse
noch beim Einrichten eines Logins mit Passwort. Den Konflikt sieht nur die Person, die den Link aus
der Mail an diese Adresse einlöst. Der Plattform-Admin sieht ihn weiter direkt.
"""
from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.api.routes import auth, participants, users
from app.core.db import get_db
from app.core.security import get_current_user, verify_password
from app.models import AccountToken, AppUser, Notification
from app.notifications import account, dispatch, email_transport
from app.schemas.participant import ParticipantBulkInvite
from app.schemas.user import UserCreate, UserUpdate
from app.services.notification_settings_service import NotificationSettingsService
from app.services.user_service import UserService
from tests.factories import make_app_user, make_current_user, make_participant, make_tenant

PASSWORD = f"Kiesel-Tanne-Wolke-{secrets.randbelow(90) + 10}"
ADMIN_PASSWORD = f"Bergsee-Ahorn-Nebel-{secrets.randbelow(90) + 10}"


@pytest.fixture
def sent():
    mails: list = []
    email_transport.override_transport(lambda config, email: mails.append(email))
    yield mails
    email_transport.override_transport(None)


@pytest.fixture
def club(db, monkeypatch):
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = True
    row.smtp_host = "smtp.example.com"
    row.email_from_address = "noreply@example.com"
    row.email_link_base_url = "https://app.example.com"
    for module in (participants, users, auth):
        monkeypatch.setattr(module, "enforce_rate_limit", lambda *args, **kwargs: None)
    tenant = make_tenant(db, "Pfadi Bestätigung")
    anna = make_app_user(db, "anna@example.com", tenant_id=tenant.id, first_name="Anna", last_name="A", role_code="admin")
    # Login in einem ANDEREN Verein mit der Adresse, die gleich «vergeben» sein soll
    other = make_tenant(db, "Anderer Verein")
    make_app_user(db, "praesident@firma.example", tenant_id=other.id, role_code="admin")
    db.flush()
    actor = make_current_user(tenant.id, role="admin", user_id=anna.id)
    actor.current_tenant_public_id = tenant.public_id
    return {"tenant": tenant, "anna": anna, "actor": actor, "other": other}


@pytest.fixture(autouse=True)
def _no_hold(monkeypatch):
    """Diese Tests prüfen den Bestätigungsweg 1.10 (sofort wirksam). Haltefrist für Konten ohne
    zweiten Faktor (1.13): tests/test_email_change_hold.py."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "auth_email_change_hold_hours", 0)


def _client(db, actor, *, confirm_email: bool = False) -> TestClient:
    """``confirm_email``: Bestätigung im Vorgang für fremde Login-Adressen gilt als erbracht (1.13;
    die Bindung selbst prüft tests/test_action_confirm.py)."""
    app = FastAPI()
    if confirm_email:
        from app.auth_security.action_confirm import action_confirmation
        from tests.factories import confirmed

        app.dependency_overrides[action_confirmation("user.email_change")] = lambda: confirmed("user.email_change")
    app.include_router(auth.router, prefix="/api/auth")
    app.include_router(participants.router, prefix="/api")
    app.include_router(users.router, prefix="/api/users")
    app.dependency_overrides[get_db] = lambda: db
    if actor is not None:
        app.dependency_overrides[get_current_user] = lambda: actor
    return TestClient(app)


def _email_change(client: TestClient, me, email: str):
    """Eigene Adressänderung mit Faktor-Bestätigung im Vorgang (1.13): Token wie nach
    POST /api/auth/step-up mit binding (dort getestet in test_action_confirm.py)."""
    import hashlib
    import json

    from app.auth_security import action_confirm

    body = json.dumps({"email": email}).encode()
    binding = action_confirm.binding_for("POST", "/api/users/me/email-change", hashlib.sha256(body).hexdigest())
    token = action_confirm.issue(user_id=me.user_id, session_id=me.session_id, binding=binding, method="password")
    return client.post("/api/users/me/email-change", content=body, headers={"content-type": "application/json", "x-hocx-confirm": token})


def _deliver(db) -> None:
    db.execute(update(Notification).where(Notification.status == "pending").values(deliver_after=datetime.now(timezone.utc) - timedelta(hours=1)))
    db.flush()
    dispatch.run(db)


def _token(mail, path: str) -> str:
    match = re.search(re.escape(path) + r"#token=([A-Za-z0-9_\-]+)", mail.text)
    assert match, mail.text
    return match.group(1)


def _person(db, tenant, name: str, email: str):
    person = make_participant(db, tenant.id, name)
    person.email = email
    db.flush()
    return person


def _login_user(db, tenant, email: str) -> AppUser:
    return make_app_user(db, email, tenant_id=tenant.id, first_name="Berta", last_name="B", role_code="reader")


def _strip(body: dict, *keys: str) -> dict:
    return {key: value for key, value in body.items() if key not in keys}


# ── Einladung ─────────────────────────────────────────────────────────


def test_invite_answer_is_identical_for_free_and_taken_address(db, club, sent):
    client = _client(db, club["actor"])
    free = _person(db, club["tenant"], "Frei", "frei@example.com")
    taken = _person(db, club["tenant"], "Vergeben", "praesident@firma.example")
    first = client.post(f"/api/participants/{free.public_id}/invite")
    second = client.post(f"/api/participants/{taken.public_id}/invite")
    assert first.status_code == second.status_code == 201
    assert set(first.json()) == set(second.json())
    listed = {row["participant_id"] for row in client.get("/api/participants/invites").json()}
    assert listed == {str(free.public_id), str(taken.public_id)}
    # Mehrfach-Einladung: kein Grund «email_taken» mehr
    again = _person(db, club["tenant"], "Nochmal", "praesident@firma.example")
    bulk = client.post("/api/participants/bulk-invite", json={"participant_ids": [str(again.public_id)]})
    assert bulk.status_code == 200 and bulk.json() == {"done": [str(again.public_id)], "skipped": []}
    overview = {row["id"]: row["login_status"] for row in client.get("/api/participants").json()}
    assert overview[str(free.public_id)] == overview[str(taken.public_id)] == "invited"


def test_accepting_an_invite_for_a_taken_address_tells_only_the_invitee(db, club, sent):
    taken = _person(db, club["tenant"], "Vergeben", "praesident@firma.example")
    account.invite(db, taken, actor_user_id=club["anna"].id)
    _deliver(db)
    token = _token(sent[0], "/auth/set-password")
    public = _client(db, None)
    preview = public.post("/api/auth/account-link/preview", json={"token": token})
    assert preview.status_code == 200 and preview.json()["email_available"] is False
    accepted = public.post("/api/auth/account-link/complete", json={"token": token, "password": PASSWORD})
    assert accepted.status_code == 409
    assert accepted.json()["detail"]["code"] == "login_email_unavailable"
    db.refresh(taken)
    assert not taken.login_enabled and taken.password_hash is None
    # Für die Verwaltung bleibt die Einladung «ausstehend» (läuft normal ab)
    row = db.scalar(select(AccountToken).where(AccountToken.user_id == taken.id, AccountToken.purpose == "invite"))
    assert row.used_at is None and row.revoked_at is None
    admin = _client(db, club["actor"])
    assert [r["participant_id"] for r in admin.get("/api/participants/invites").json()] == [str(taken.public_id)]


def test_preview_of_a_free_invite_says_available(db, club, sent):
    free = _person(db, club["tenant"], "Frei", "frei@example.com")
    account.invite(db, free, actor_user_id=club["anna"].id)
    _deliver(db)
    assert account.preview(db, _token(sent[0], "/auth/set-password"))["email_available"] is True


# ── Login-Adresse ändern (Verwaltung) ─────────────────────────────────


def test_admin_email_change_answer_is_identical_for_free_and_taken_address(db, club, sent):
    client = _client(db, club["actor"], confirm_email=True)
    berta = _login_user(db, club["tenant"], "berta@example.com")
    carl = _login_user(db, club["tenant"], "carl@example.com")
    free = client.patch(f"/api/users/{berta.public_id}", json={"email": "neu-frei@example.com"})
    taken = client.patch(f"/api/users/{carl.public_id}", json={"email": "praesident@firma.example"})
    assert free.status_code == taken.status_code == 200
    assert free.json()["email"] == "berta@example.com" and taken.json()["email"] == "carl@example.com"
    assert free.json()["pending_email"] == "neu-frei@example.com"
    assert taken.json()["pending_email"] == "praesident@firma.example"
    volatile = ("id", "email", "pending_email", "pending_email_expires_at", "display_name", "created_at", "updated_at", "roles")
    assert _strip(free.json(), *volatile) == _strip(taken.json(), *volatile)
    # Über PATCH /participants ebenso
    dora = _login_user(db, club["tenant"], "dora@example.com")
    via_person = client.patch(f"/api/participants/{dora.public_id}", json={"email": "praesident@firma.example"})
    assert via_person.status_code == 200 and via_person.json()["email"] == "dora@example.com"
    detail = client.get(f"/api/participants/{dora.public_id}").json()
    assert detail["pending_email"] == "praesident@firma.example" and detail["pending_email_expires_at"] is None  # noch nicht versendet


def test_confirming_a_free_new_address_switches_the_login(db, club, sent):
    from app.auth_security import sessions

    berta = _login_user(db, club["tenant"], "berta@example.com")
    registered = sessions.create(db, user_id=berta.id, tenant_id=berta.tenant_id, mfa=False, amr=["pwd"])
    UserService().update_user(db, berta.id, UserUpdate(email="neu@example.com"), club["actor"])
    _deliver(db)
    confirm_mail = next(mail for mail in sent if mail.to == "neu@example.com")
    assert "/auth/confirm-email#token=" in confirm_mail.text and "?token" not in confirm_mail.text
    assert "24 Stunden" in confirm_mail.text
    token = _token(confirm_mail, "/auth/confirm-email")
    row = db.scalar(select(AccountToken).where(AccountToken.user_id == berta.id, AccountToken.purpose == "email_change"))
    assert row.token_hash == account.hash_token(token) and token not in (row.token_hash or "")
    assert row.expires_at - row.sent_at == timedelta(hours=24)
    public = _client(db, None)
    preview = public.post("/api/auth/account-link/preview", json={"token": token}).json()
    assert preview["purpose"] == "email_change" and preview["email"] == "neu@example.com" and preview["email_available"] is True
    done = public.post("/api/auth/account-link/confirm", json={"token": token})
    assert done.status_code == 200 and done.json() == {"purpose": "email_change", "email": "neu@example.com", "effective_at": None}
    db.refresh(berta)
    assert berta.email == "neu@example.com" and berta.login_enabled
    # Bestehende Sitzungen enden mit der neuen Login-Adresse (Security-Review 1.10)
    assert berta.session_revoke_at is not None
    # ... auch im Sitzungsregister (R-1): nicht mehr als aktive Sitzung gelistet
    db.refresh(registered)
    assert registered.revoked_at is not None and registered.revoked_reason == "email_change"
    # Einmal-Link
    assert public.post("/api/auth/account-link/confirm", json={"token": token}).status_code == 400


def test_confirming_a_taken_new_address_tells_only_the_confirmer(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    UserService().update_user(db, berta.id, UserUpdate(email="praesident@firma.example"), club["actor"])
    _deliver(db)
    token = _token(next(mail for mail in sent if mail.to == "praesident@firma.example"), "/auth/confirm-email")
    public = _client(db, None)
    assert public.post("/api/auth/account-link/preview", json={"token": token}).json()["email_available"] is False
    refused = public.post("/api/auth/account-link/confirm", json={"token": token})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "login_email_unavailable"
    db.refresh(berta)
    assert berta.email == "berta@example.com"
    # Die Verwaltung sieht weiter «ausstehend», wie bei einer nicht bestätigten freien Adresse
    admin = _client(db, club["actor"])
    assert admin.get(f"/api/users/{berta.public_id}").json()["pending_email"] == "praesident@firma.example"


def test_old_address_keeps_working_until_confirmation(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    UserService().update_user(db, berta.id, UserUpdate(email="neu@example.com"), club["actor"])
    db.refresh(berta)
    assert berta.email == "berta@example.com" and berta.login_enabled
    assert account.password_reset_account(db, "berta@example.com") is not None
    assert account.password_reset_account(db, "neu@example.com") is None


def test_expired_email_change_link_is_rejected(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    UserService().update_user(db, berta.id, UserUpdate(email="neu@example.com"), club["actor"])
    _deliver(db)
    token = _token(next(mail for mail in sent if mail.to == "neu@example.com"), "/auth/confirm-email")
    db.execute(update(AccountToken).where(AccountToken.purpose == "email_change").values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
    with pytest.raises(HTTPException) as expired:
        account.confirm(db, token)
    assert expired.value.status_code == 400
    assert UserService().get_user(db, berta.id, club["actor"]).pending_email is None


def test_admin_can_cancel_a_pending_change_and_foreign_tenant_cannot(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    UserService().update_user(db, berta.id, UserUpdate(email="neu@example.com"), club["actor"])
    _deliver(db)
    token = _token(next(mail for mail in sent if mail.to == "neu@example.com"), "/auth/confirm-email")
    stranger = make_app_user(db, "fremd@example.com", tenant_id=club["other"].id, role_code="admin")
    foreign = _client(db, make_current_user(club["other"].id, role="admin", user_id=stranger.id))
    assert foreign.delete(f"/api/participants/{berta.public_id}/email-change").status_code == 404
    writer = _client(db, make_current_user(club["tenant"].id, role="writer", user_id=club["anna"].id))
    assert writer.delete(f"/api/participants/{berta.public_id}/email-change").status_code == 403
    admin = _client(db, club["actor"])
    assert admin.delete(f"/api/participants/{berta.public_id}/email-change").status_code == 200
    assert admin.get(f"/api/participants/{berta.public_id}").json()["pending_email"] is None
    with pytest.raises(HTTPException):
        account.confirm(db, token)


def test_unchanged_email_in_a_form_save_keeps_the_pending_change(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    client = _client(db, club["actor"], confirm_email=True)
    client.patch(f"/api/participants/{berta.public_id}", json={"email": "neu@example.com"})
    client.patch(f"/api/participants/{berta.public_id}", json={"email": "berta@example.com", "display_name": "Berta Neu"})
    client.patch(f"/api/users/{berta.public_id}", json={"email": "berta@example.com", "first_name": "Berta"})
    assert client.get(f"/api/participants/{berta.public_id}").json()["pending_email"] == "neu@example.com"


# ── Login-Adresse selbst ändern (Profil) ──────────────────────────────


def test_self_service_email_change_is_pending_and_cancellable(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    me = make_current_user(club["tenant"].id, role="reader", user_id=berta.id)
    client = _client(db, me)
    free = _email_change(client, me, "Berta.Privat@example.com")
    taken = _email_change(client, me, "praesident@firma.example")
    assert free.status_code == taken.status_code == 200
    assert taken.json()["email"] == "berta@example.com" and taken.json()["pending_email"] == "praesident@firma.example"
    # Nur die neueste Änderung ist offen
    assert len(account.pending_email_changes(db, [berta.id])) == 1
    cancelled = client.delete("/api/users/me/email-change")
    assert cancelled.status_code == 200 and cancelled.json()["pending_email"] is None
    assert client.post("/api/users/me/email-change", json={"email": "kein-at"}).status_code == 400


def test_self_service_email_change_needs_confirmation_of_this_request(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    me = make_current_user(club["tenant"].id, role="reader", user_id=berta.id)
    # 1.13 (TM-02): auch eine eben angemeldete Sitzung braucht die Bestätigung im Vorgang
    response = _client(db, me).post("/api/users/me/email-change", json={"email": "neu@example.com"})
    assert response.status_code == 403 and response.json()["detail"]["code"] == "action_confirmation_required"
    assert account.pending_email_changes(db, [berta.id]) == {}


def test_old_address_gets_a_notice_when_a_change_is_requested(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    me = make_current_user(club["tenant"].id, role="reader", user_id=berta.id)
    assert _email_change(_client(db, me), me, "neu@example.com").status_code == 200
    _deliver(db)
    notice = next(mail for mail in sent if mail.to == "berta@example.com")
    assert "Neue Login-E-Mail beantragt" in notice.text and "neu@example.com" not in notice.text
    # 1.13: einziger Link ist «Das war ich nicht» (kein Bestätigungslink an die alte Adresse)
    assert "/auth/email-change-veto#token=" in notice.text and "/auth/confirm-email#token=" not in notice.text


# ── Login mit Passwort durch die Verwaltung ───────────────────────────


def test_admin_set_password_login_waits_for_confirmation_for_free_and_taken(db, club, sent):
    client = _client(db, club["actor"])
    free = _person(db, club["tenant"], "Frei", "frei@example.com")
    taken = _person(db, club["tenant"], "Vergeben", "praesident@firma.example")
    first = client.patch(f"/api/participants/{free.public_id}", json={"login_enabled": True, "password": ADMIN_PASSWORD})
    second = client.patch(f"/api/participants/{taken.public_id}", json={"login_enabled": True, "password": ADMIN_PASSWORD})
    assert first.status_code == second.status_code == 200
    overview = {row["id"]: (row["login_enabled"], row["login_status"]) for row in client.get("/api/participants").json()}
    assert overview[str(free.public_id)] == overview[str(taken.public_id)] == (False, "invited")
    _deliver(db)
    public = _client(db, None)
    free_token = _token(next(mail for mail in sent if mail.to == "frei@example.com"), "/auth/confirm-email")
    taken_token = _token(next(mail for mail in sent if mail.to == "praesident@firma.example"), "/auth/confirm-email")
    refused = public.post("/api/auth/account-link/confirm", json={"token": taken_token})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "login_email_unavailable"
    done = public.post("/api/auth/account-link/confirm", json={"token": free_token})
    assert done.status_code == 200 and done.json()["purpose"] == "login_confirm"
    db.refresh(free)
    db.refresh(taken)
    assert free.login_enabled and verify_password(ADMIN_PASSWORD, free.password_hash)
    assert not taken.login_enabled


def test_create_user_with_login_waits_for_confirmation(db, club, sent):
    created = UserService().create_user(
        db, UserCreate(display_name="Neu", email="praesident@firma.example", password=ADMIN_PASSWORD, login_enabled=True), club["actor"],
    )
    assert created.login_enabled is False
    created_free = UserService().create_user(
        db, UserCreate(display_name="Frei", email="frei-neu@example.com", password=ADMIN_PASSWORD, login_enabled=True), club["actor"],
    )
    assert created_free.login_enabled is False


# ── Plattform-Admin und Installation ohne Mailversand ─────────────────


def test_platform_admin_still_sees_a_taken_address_directly(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    with pytest.raises(HTTPException) as taken:
        UserService().admin_update_user(db, berta.id, UserUpdate(email="praesident@firma.example"))
    assert taken.value.status_code == 409 and taken.value.detail["code"] == "login_email_taken"
    assert UserService().admin_update_user(db, berta.id, UserUpdate(email="direkt@example.com")).email == "direkt@example.com"


def test_without_mail_the_direct_path_stays(db, sent):
    """Ohne Mailversand erreicht kein Link die Person: dann bleibt es beim bisherigen direkten Weg
    (Entscheid 1.10, Bericht)."""
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = False
    tenant = make_tenant(db, "Ohne Mail")
    anna = make_app_user(db, "anna-ohne@example.com", tenant_id=tenant.id, role_code="admin")
    berta = make_app_user(db, "berta-ohne@example.com", tenant_id=tenant.id, role_code="reader")
    actor = make_current_user(tenant.id, role="admin", user_id=anna.id)
    assert UserService().update_user(db, berta.id, UserUpdate(email="neu-ohne@example.com"), actor).email == "neu-ohne@example.com"


# ── Nachträge Security-Review (M1, N1, N2, H1, H4) ────────────────────


def test_parallel_requests_lock_the_account_and_leave_one_open_link(db, club, sent):
    """N1: zwei Anfragen hintereinander lassen nur einen offenen Link; die Konto-Zeile wird dabei
    gesperrt (FOR UPDATE), damit gleichzeitige Anfragen nicht beide einen Link anlegen."""
    from sqlalchemy import event

    berta = _login_user(db, club["tenant"], "berta@example.com")
    statements: list[str] = []
    bind = db.get_bind()
    listener = lambda conn, cursor, statement, *args: statements.append(statement)  # noqa: E731
    event.listen(bind, "before_cursor_execute", listener)
    try:
        account.request_email_change(db, berta, "eins@example.com", actor_user_id=club["anna"].id)
        account.request_email_change(db, berta, "zwei@example.com", actor_user_id=club["anna"].id)
    finally:
        event.remove(bind, "before_cursor_execute", listener)
    assert any("FROM app_user" in sql and "FOR UPDATE" in sql for sql in statements)
    open_rows = db.scalars(select(AccountToken).where(
        AccountToken.user_id == berta.id, AccountToken.purpose == "email_change", AccountToken.revoked_at.is_(None),
    )).all()
    assert [row.new_email for row in open_rows] == ["zwei@example.com"]


def test_link_only_works_for_the_address_it_was_sent_to(db, club, sent):
    """N2: ändert sich die Adresse des Kontos nach dem Versand (ohne dass der Link widerrufen
    wurde), gilt der Link nicht mehr."""
    neu = _person(db, club["tenant"], "Neu", "neu@example.com")
    account.invite(db, neu, actor_user_id=club["anna"].id)
    _deliver(db)
    token = _token(sent[0], "/auth/set-password")
    row = db.scalar(select(AccountToken).where(AccountToken.user_id == neu.id, AccountToken.purpose == "invite"))
    assert row.sent_to == "neu@example.com"
    db.execute(update(AppUser).where(AppUser.id == neu.id).values(email="anders@example.com"))
    db.expire_all()
    assert account.preview(db, token) is None


def test_email_change_mail_does_not_name_the_account(db, club, sent):
    """H1: die neue Adresse ist unbestätigt - die Mail nennt den Namen des Kontos nicht."""
    berta = _login_user(db, club["tenant"], "berta@example.com")
    UserService().update_user(db, berta.id, UserUpdate(email="neu@example.com"), club["actor"])
    _deliver(db)
    mail = next(mail for mail in sent if mail.to == "neu@example.com")
    assert "Berta" not in mail.text and "Berta" not in mail.html


def test_platform_admin_invite_revokes_an_open_login_confirm(db, club, sent):
    """H4: der Link des Plattform-Admins ersetzt eine offene Login-Bestätigung."""
    person = _person(db, club["tenant"], "Frei", "frei@example.com")
    UserService().update_user(db, person.id, UserUpdate(login_enabled=True, password=ADMIN_PASSWORD), club["actor"])
    assert account.issue_by_platform_admin(db, person) == "invite"
    open_rows = db.scalars(select(AccountToken.purpose).where(
        AccountToken.user_id == person.id, AccountToken.used_at.is_(None), AccountToken.revoked_at.is_(None),
    )).all()
    assert list(open_rows) == ["invite"]


def test_direct_path_without_mail_is_rate_limited_and_logged(db, monkeypatch):
    """M1: ohne Mailversand bleibt die direkte Prüfung (Rest-Orakel) - mit Rate-Limit je Person vor
    der Prüfung und einem Sicherheitsereignis für den Plattform-Admin."""
    from app.auth_security import events

    row = NotificationSettingsService().get_row(db)
    row.email_enabled = False
    recorded: list[dict] = []
    monkeypatch.setattr(events, "record", lambda **kwargs: recorded.append(kwargs))
    tenant = make_tenant(db, "Ohne Mail M1")
    other = make_tenant(db, "Anderer M1")
    make_app_user(db, "vergeben-m1@example.com", tenant_id=other.id)
    anna = make_app_user(db, "anna-m1@example.com", tenant_id=tenant.id, role_code="admin")
    berta = make_app_user(db, "berta-m1@example.com", tenant_id=tenant.id, role_code="reader")
    actor = make_current_user(tenant.id, role="admin", user_id=anna.id)
    with pytest.raises(HTTPException) as taken:
        UserService().update_user(db, berta.id, UserUpdate(email="vergeben-m1@example.com"), actor)
    assert taken.value.status_code == 409
    assert [entry["event_type"] for entry in recorded] == ["login_email.direct_conflict"]
    for _ in range(19):
        with pytest.raises(HTTPException):
            UserService().update_user(db, berta.id, UserUpdate(email="vergeben-m1@example.com"), actor)
    with pytest.raises(HTTPException) as limited:
        UserService().update_user(db, berta.id, UserUpdate(email="frei-m1@example.com"), actor)
    assert limited.value.status_code == 429
