"""Gekapertes Postfach (1.13, Bedrohungsmodell TM-03): «Das war ich nicht» und Haltefrist.

- Die Mail an die bisherige Adresse trägt einen Einmal-Link, der die Änderung abbricht und alle
  Sitzungen beendet (auch Umgehungsversuche: zweimal, ungültig, nach Wirksamwerden).
- Konto ohne zweiten Faktor: die bestätigte neue Adresse gilt erst nach der Haltefrist (Job
  email_change_apply, Zeitreise über effective_at); mit Faktor sofort.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text

from app.auth_security import sessions
from app.models import AccountToken, AppUser, AuthSession
from app.notifications import account
from app.schemas.user import UserUpdate
from app.services.user_service import UserService
from tests.factories import make_mfa_enrolled_user
from tests.test_account_email_confirm import _client, _deliver, _login_user, _token, club, sent  # noqa: F401 (Fixtures)


def _request_change(db, club, berta, new_email: str = "neu@example.com"):
    UserService().update_user(db, berta.id, UserUpdate(email=new_email), club["actor"])
    _deliver(db)


def _veto_token(sent, old: str) -> str:
    return _token(next(mail for mail in sent if mail.to == old and "/auth/email-change-veto" in mail.text), "/auth/email-change-veto")


def test_change_without_factor_is_held_until_the_job_applies_it(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    berta.first_login_at = datetime.now(UTC)
    _request_change(db, club, berta)
    token = _token(next(mail for mail in sent if mail.to == "neu@example.com"), "/auth/confirm-email")
    done = _client(db, None).post("/api/auth/account-link/confirm", json={"token": token})
    assert done.status_code == 200 and done.json()["purpose"] == "email_change_held" and done.json()["effective_at"]
    db.refresh(berta)
    assert berta.email == "berta@example.com"
    # Link verbraucht, Job vor Ablauf tut nichts
    assert _client(db, None).post("/api/auth/account-link/confirm", json={"token": token}).status_code == 400
    assert account.apply_held_email_changes(db) == {"applied": 0, "dropped": 0}
    # Profil zeigt «wirksam ab»
    assert account.pending_email_change(db, berta.id).effective_at is not None
    # Zeitreise
    row = account.pending_email_change(db, berta.id)
    row.effective_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    assert account.apply_held_email_changes(db)["applied"] == 1
    db.refresh(berta)
    assert berta.email == "neu@example.com" and berta.session_revoke_at is not None
    assert db.scalar(text("SELECT count(*) FROM auth_event WHERE actor_user_id = :u AND event_type = 'email_change.applied'"), {"u": berta.id}) == 1


def test_change_with_factor_applies_immediately(db, club, sent):
    berta, _ = make_mfa_enrolled_user(db, email="berta-mfa@example.com", tenant_id=club["tenant"].id, role_code="reader")
    _request_change(db, club, berta, "neu-mfa@example.com")
    token = _token(next(mail for mail in sent if mail.to == "neu-mfa@example.com"), "/auth/confirm-email")
    done = _client(db, None).post("/api/auth/account-link/confirm", json={"token": token})
    assert done.json()["purpose"] == "email_change"
    db.refresh(berta)
    assert berta.email == "neu-mfa@example.com"


def test_veto_cancels_the_change_and_ends_all_sessions(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    record = sessions.create(db, user_id=berta.id, tenant_id=berta.tenant_id, mfa=False, amr=["pwd"])
    _request_change(db, club, berta)
    veto = _veto_token(sent, "berta@example.com")
    stored = db.scalar(select(AccountToken).where(AccountToken.user_id == berta.id, AccountToken.purpose == "email_change"))
    assert stored.veto_token_hash == account.hash_token(veto) and veto not in stored.veto_token_hash
    public = _client(db, None)
    response = public.post("/api/auth/email-change/veto", json={"token": veto})
    assert response.status_code == 200 and response.json() == {"result": "cancelled"}
    db.refresh(berta)
    assert berta.email == "berta@example.com" and berta.session_revoke_at is not None
    assert account.pending_email_change(db, berta.id) is None
    assert db.get(AuthSession, record.id).revoked_at is not None
    # Bestätigungslink an die neue Adresse ist damit tot
    confirm = _token(next(mail for mail in sent if mail.to == "neu@example.com"), "/auth/confirm-email")
    assert public.post("/api/auth/account-link/confirm", json={"token": confirm}).status_code == 400
    # Einmalig
    assert public.post("/api/auth/email-change/veto", json={"token": veto}).status_code == 400
    assert db.scalar(text("SELECT count(*) FROM auth_event WHERE actor_user_id = :u AND event_type = 'email_change.veto'"), {"u": berta.id}) == 1
    assert db.scalar(text("SELECT count(*) FROM audit_log WHERE entity_id = :u AND action = 'user.email_change_vetoed'"), {"u": berta.id}) == 1


def test_veto_during_hold_stops_the_job(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    _request_change(db, club, berta)
    veto = _veto_token(sent, "berta@example.com")
    token = _token(next(mail for mail in sent if mail.to == "neu@example.com"), "/auth/confirm-email")
    assert _client(db, None).post("/api/auth/account-link/confirm", json={"token": token}).json()["purpose"] == "email_change_held"
    assert _client(db, None).post("/api/auth/email-change/veto", json={"token": veto}).json() == {"result": "cancelled"}
    db.execute(text("UPDATE account_token SET effective_at = now() - interval '1 minute' WHERE user_id = :u"), {"u": berta.id})
    assert account.apply_held_email_changes(db)["applied"] == 0
    db.refresh(berta)
    assert berta.email == "berta@example.com"


def test_veto_after_the_change_only_ends_sessions(db, club, sent):
    berta, _ = make_mfa_enrolled_user(db, email="berta-spaet@example.com", tenant_id=club["tenant"].id, role_code="reader")
    _request_change(db, club, berta, "spaet@example.com")
    veto = _veto_token(sent, "berta-spaet@example.com")
    token = _token(next(mail for mail in sent if mail.to == "spaet@example.com"), "/auth/confirm-email")
    _client(db, None).post("/api/auth/account-link/confirm", json={"token": token})
    response = _client(db, None).post("/api/auth/email-change/veto", json={"token": veto})
    assert response.json() == {"result": "already_applied"}
    db.refresh(berta)
    assert berta.email == "spaet@example.com"


def test_invalid_or_expired_veto_is_rejected(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    _request_change(db, club, berta)
    veto = _veto_token(sent, "berta@example.com")
    public = _client(db, None)
    assert public.post("/api/auth/email-change/veto", json={"token": "falsch-" + veto[:20]}).status_code == 400
    db.execute(text("UPDATE account_token SET veto_expires_at = now() - interval '1 minute' WHERE user_id = :u"), {"u": berta.id})
    assert public.post("/api/auth/email-change/veto", json={"token": veto}).status_code == 400
    db.refresh(berta)
    assert berta.session_revoke_at is None and account.pending_email_change(db, berta.id) is not None


def test_job_drops_a_held_change_when_the_address_was_taken_meanwhile(db, club, sent):
    berta = _login_user(db, club["tenant"], "berta@example.com")
    _request_change(db, club, berta, "frei-noch@example.com")
    token = _token(next(mail for mail in sent if mail.to == "frei-noch@example.com"), "/auth/confirm-email")
    _client(db, None).post("/api/auth/account-link/confirm", json={"token": token})
    # Inzwischen in einem anderen Mandanten vergeben
    other = db.scalar(select(AppUser).where(AppUser.email == "praesident@firma.example"))
    other.email = "frei-noch@example.com"
    db.flush()
    db.execute(text("UPDATE account_token SET effective_at = now() - interval '1 minute' WHERE user_id = :u"), {"u": berta.id})
    assert account.apply_held_email_changes(db) == {"applied": 0, "dropped": 1}
    db.refresh(berta)
    assert berta.email == "berta@example.com"
