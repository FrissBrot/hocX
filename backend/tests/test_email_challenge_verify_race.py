"""E-Mail-Code beim Anmelden: ein gleichzeitig falsch abgeschickter Code darf ein bereits
verbrauchtes Ticket nicht wieder anlegen (sonst gälte derselbe Code ein zweites Mal)."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from app.auth_security import email_challenge, guard
from app.core.redis_client import get_redis_sync
from tests.test_mail_outage import _clean, _login, _risky_user, smtp  # noqa: F401 - Fixtures/Helfer

pytestmark = pytest.mark.owner_setup(reason="Vorbereitung ändert auth_event (append-only für hocx_app, 0370)")

CODE = "123456"


def test_wrong_code_overlapping_success_does_not_resurrect_ticket(db, smtp, monkeypatch):  # noqa: F811
    user = _risky_user(db, "verify-race@example.com")
    ticket = _login(db, user.email).mfa.ticket
    key = f"{email_challenge.FLOW_PREFIX}{ticket}"
    client = get_redis_sync()
    data = json.loads(client.get(key))
    data["code_hash"] = email_challenge._code_hash(ticket, CODE)
    client.set(key, json.dumps(data), ex=300)

    real_consume = guard.consume_factor_attempt
    state = {"nested": False}

    def consume_with_overlap(*args, **kwargs):
        result = real_consume(*args, **kwargs)
        if not state["nested"]:
            state["nested"] = True
            # Zweite Anfrage mit dem richtigen Code läuft dazwischen durch und verbraucht das Ticket
            email_challenge.verify(db, ticket=ticket, code=CODE)
        return result

    monkeypatch.setattr(guard, "consume_factor_attempt", consume_with_overlap)
    with pytest.raises(HTTPException):
        email_challenge.verify(db, ticket=ticket, code="000000")  # falscher Code, startet vor dem richtigen

    assert client.get(key) is None, "verbrauchtes Ticket wurde vom Fehlversuch wieder angelegt"
    with pytest.raises(HTTPException):
        email_challenge.verify(db, ticket=ticket, code=CODE)
