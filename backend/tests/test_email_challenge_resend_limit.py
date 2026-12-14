"""E-Mail-Code beim Anmelden: die Grenze für den Neuversand (MAX_SENDS) wird auch bei
überlappenden Anforderungen eingehalten."""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.auth_security import email_challenge
from tests.test_mail_outage import _clean, _login, _risky_user, smtp  # noqa: F401 - Fixtures/Helfer

pytestmark = pytest.mark.owner_setup(reason="Vorbereitung ändert auth_event (append-only für hocx_app, 0370)")


def test_resend_limit_holds_for_overlapping_requests(db, smtp, monkeypatch):  # noqa: F811
    user = _risky_user(db, "resend-limit@example.com")
    ticket = _login(db, user.email).mfa.ticket
    assert len(smtp.sent) == 1
    email_challenge.resend(db, ticket)  # zweiter Code, Zähler 2 von 3

    real_send = email_challenge._send
    nested = {"done": False}

    def send_with_overlapping_request(db_, user_, code):
        # Zweite Anforderung, während die erste noch sendet
        if not nested["done"]:
            nested["done"] = True
            email_challenge.resend(db_, ticket)
        real_send(db_, user_, code)

    monkeypatch.setattr(email_challenge, "_send", send_with_overlapping_request)
    try:
        email_challenge.resend(db, ticket)
    except HTTPException:
        pass
    monkeypatch.setattr(email_challenge, "_send", real_send)
    with pytest.raises(HTTPException):
        email_challenge.resend(db, ticket)
    assert len(smtp.sent) <= email_challenge.MAX_SENDS


def test_resend_limit_uses_stored_count_without_counter(db, smtp):  # noqa: F811
    """Ticket ohne eigenen Zähler (vor dem Update angelegt): es gilt der im Ticket gespeicherte Stand."""
    from app.core.redis_client import get_redis_sync

    user = _risky_user(db, "resend-stored@example.com")
    ticket = _login(db, user.email).mfa.ticket
    email_challenge.resend(db, ticket)  # 2 von 3
    get_redis_sync().delete(email_challenge._sends_key(ticket))
    email_challenge.resend(db, ticket)  # 3 von 3
    with pytest.raises(HTTPException):
        email_challenge.resend(db, ticket)
    assert len(smtp.sent) == email_challenge.MAX_SENDS
