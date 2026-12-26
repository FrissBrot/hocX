"""Deploy-naher Migrationstest für 2210_event_rsvp_token.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2210_event_rsvp_token"


def _seed(engine) -> dict:
    """Mandant mit Person, Terminen (mit und ohne Anwesenheit) und einer Rückmeldung auf dem Stand v1.18.0."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name) VALUES ('D1 Altdaten') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        person = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, first_name, email) VALUES (:t, 'Anna Muster', 'Anna', 'd1-anna@example.com') RETURNING id"
        ), {"t": t}).scalar_one()
        events = []
        for title, attendance in (("Höck", True), ("Waldtag", False)):
            events.append(conn.execute(text(
                "INSERT INTO event (tenant_id, event_date, event_category_id, title, attendance_enabled, start_time) "
                "VALUES (:t, DATE '2027-03-19', 1, :title, :a, '19:30') RETURNING id"
            ), {"t": t, "title": title, "a": attendance}).scalar_one())
        conn.execute(text(
            "INSERT INTO event_attendance (tenant_id, event_id, participant_id, participant_name_snapshot, rsvp, rsvp_channel) "
            "VALUES (:t, :e, :p, 'Anna Muster', 'accepted', 'app')"
        ), {"t": t, "e": events[0], "p": person})
    return {"tenant": t, "person": person, "events": events}


def _assert_upgraded(engine, ids: dict) -> None:
    t, person, events = ids["tenant"], ids["person"], ids["events"]
    with engine.begin() as conn:
        # Standard an (R1) für bestehende Termine, Rückmeldung unverändert
        assert conn.execute(text("SELECT bool_and(rsvp_link_enabled) FROM event WHERE tenant_id = :t"), {"t": t}).scalar_one() is True
        assert conn.execute(text("SELECT rsvp_channel FROM event_attendance WHERE tenant_id = :t"), {"t": t}).scalar_one() == "app"
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.event_rsvp_token'::regclass")).scalar_one() is True
        insert = text(
            "INSERT INTO event_rsvp_token (tenant_id, event_id, participant_id, token_hash, expires_at) "
            "VALUES (:t, :e, :p, :h, now() + interval '1 day') RETURNING id"
        )
        token = conn.execute(insert, {"t": t, "e": events[0], "p": person, "h": "a" * 64}).scalar_one()
        # Hash eindeutig und genau 64 Zeichen, Termin und Person mandantengleich
        for params in ({"h": "a" * 64}, {"h": "kurz"}):
            with pytest.raises(Exception):
                with conn.begin_nested():
                    conn.execute(insert, {"t": t, "e": events[0], "p": person, **params})
        other = conn.execute(text("INSERT INTO tenant (name) VALUES ('D1 Fremd') RETURNING id")).scalar_one()
        with pytest.raises(Exception):
            with conn.begin_nested():
                conn.execute(insert, {"t": other, "e": events[0], "p": person, "h": "b" * 64})
        # Für den Rückbau: Zustand wie nach dem Upgrade (keine Links)
        conn.execute(text("DELETE FROM event_rsvp_token WHERE id = :id"), {"id": token})
        conn.execute(text("DELETE FROM tenant WHERE id = :t"), {"t": other})


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2210") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
