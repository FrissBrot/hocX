"""«Angemeldete Geräte» auf einer Vereins-Domain (Domain-Bridge, Nachtlauf 2026-12-03).

Die Session auf der Vereins-Domain ist ein Kind der Anmeldung auf der Hauptdomain und lebt nur,
solange diese lebt (sessions.validate). In der Liste stand die Eltern-Session als weiteres Gerät
mit «Abmelden»: wer sie abmeldete («erkenne ich nicht»), meldete sich selbst ab.
"""
from __future__ import annotations

from app.api.routes.users import list_my_sessions, revoke_my_session
from app.auth_security import sessions
from app.core.security import build_current_user
from fastapi import Response
from tests.factories import make_app_user, make_tenant


def _bridge_login(db):
    tenant = make_tenant(db, "Bridge Liste")
    account = make_app_user(db, email="bridge-liste@example.com", tenant_id=tenant.id, role_code="reader")
    parent = sessions.create(db, user_id=account.id, tenant_id=tenant.id, mfa=False, amr=["pwd"], host="hocx.example")
    child = sessions.create(
        db, user_id=account.id, tenant_id=tenant.id, mfa=False, amr=["bridge"], parent_id=parent.id, host="verein.example",
        expires_at=parent.expires_at,
    )
    other = sessions.create(db, user_id=account.id, tenant_id=tenant.id, mfa=False, amr=["pwd"], host="hocx.example")
    db.flush()
    user = build_current_user(db, account)
    user.session_id = child.id
    return user, parent, child, other


def test_parent_of_the_current_bridge_session_counts_as_this_sign_in(db):
    user, parent, child, other = _bridge_login(db)

    listed = {row.id: row for row in list_my_sessions(db=db, user=user).sessions}

    assert listed[child.public_id].current is True
    # Gleiche Anmeldung, gleiches Gerät: kein «Abmelden» (die Oberfläche bietet es nur für nicht-aktuelle an)
    assert listed[parent.public_id].current is True
    assert listed[other.public_id].current is False


def test_revoking_the_parent_ends_the_current_session(db):
    """Warum die Eltern-Session nicht als fremdes Gerät angeboten werden darf."""
    user, parent, child, _other = _bridge_login(db)

    revoke_my_session(parent.public_id, Response(), db=db, user=user)

    assert sessions.validate(db, str(child.id), user.user_id) is None


def test_on_the_main_domain_the_child_session_stays_a_separate_entry(db):
    """Umgekehrt bleibt es beim Alten: von der Hauptdomain aus lässt sich die Sitzung auf der
    Vereins-Domain einzeln abmelden, ohne die eigene zu beenden."""
    user, parent, child, _other = _bridge_login(db)
    user.session_id = parent.id

    listed = {row.id: row for row in list_my_sessions(db=db, user=user).sessions}

    assert listed[parent.public_id].current is True
    assert listed[child.public_id].current is False
