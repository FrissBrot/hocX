"""Nebenläufigkeit: Kassenübergabe bestätigen, während sie neu berechnet wird.

``confirm``/``refresh_snapshot``/``cancel``/``update_note`` bekommen das Objekt ungesperrt geladen und
prüfen Status und Bestätigungen am gelesenen Stand. Berechnet eine zweite Anfrage den Snapshot neu
(setzt beide Bestätigungen zurück und schreibt neue Zeilen), während die andere Seite bestätigt,
rechnet die Bestätigung mit dem veralteten Stand («Gegenseite bestätigt») und läuft in die
CHECK-Regel ``ck_cash_handover_confirmed``: ``IntegrityError`` -> HTTP 500 + Fehlerprotokoll.
Erwartet: die Bestätigung sieht den frischen Stand (Gegenseite nicht mehr bestätigt), die Übergabe
bleibt offen, kein Fehler.

Ohne ``db``-Fixture: zwei echte, festgeschriebene Transaktionen.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models.entities import CashHandover
from app.services import finance_book_service, finance_handover_service
from app.services.event_service import swiss_today
from tests.factories import GRANDFATHERED_FEATURES, make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def handover_id():
    session = _session()
    try:
        tenant = make_tenant(session, "Übergabe-Wettlauf", features=GRANDFATHERED_FEATURES + ("finance",))
        book = finance_book_service.ensure_default(session, tenant.id)
        handover = finance_handover_service.create_handover(
            session, tenant.id, actor_user_id=1, book_public_id=book.public_id, as_of=swiss_today(),
            outgoing_person_id=None, incoming_person_id=None, outgoing_name="Aus", incoming_name="Ein", note=None,
        )
        session.commit()
        values = (tenant.id, handover.id)
    finally:
        _close(session)
    yield values[1]
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def test_confirm_sees_the_refreshed_handover(handover_id):
    # Die übergebende Seite hat bestätigt.
    first = _session()
    try:
        finance_handover_service.confirm(first, first.get(CashHandover, handover_id), side="outgoing", actor_user_id=1)
        first.commit()
    finally:
        _close(first)

    confirming = _session()
    try:
        # Die übernehmende Seite hat die Übergabe (mit bestätigter Gegenseite) bereits geladen ...
        loaded = confirming.get(CashHandover, handover_id)
        assert loaded.outgoing_confirmed_at is not None

        # ... da wird der Snapshot neu berechnet (Bestätigungen zurückgesetzt).
        refreshing = _session()
        try:
            finance_handover_service.refresh_snapshot(
                refreshing, refreshing.get(CashHandover, handover_id), actor_user_id=1
            )
            refreshing.commit()
        finally:
            _close(refreshing)

        # Erwartet: keine DB-Verletzung (HTTP 500), sondern der frische Stand wird bestätigt.
        finance_handover_service.confirm(confirming, loaded, side="incoming", actor_user_id=1)
        confirming.commit()
    finally:
        _close(confirming)

    with Session(engine) as check:
        row = check.get(CashHandover, handover_id)
        assert not (row.status == "confirmed" and row.outgoing_confirmed_at is None), (
            "Übergabe bestätigt, obwohl die übergebende Seite nicht bestätigt hat"
        )
