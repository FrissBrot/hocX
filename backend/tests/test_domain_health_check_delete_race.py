"""Nebenläufigkeit: eine Domain wird gelöscht, während die Domain-Prüfung sie gerade prüft.

``run_health_check`` lädt jede aktive Domain, prüft DNS und Zertifikat (Sekunden, bei Timeouts
länger) und schreibt das Ergebnis an die Zeile. Entfernt der Verein die Domain in diesem Fenster
(oder ersetzt sie durch eine neu bestätigte), trifft das UPDATE keine Zeile mehr. Der Fehler wurde
zwar abgefangen, die Behandlung las danach aber ``row.tenant_id`` der gelöschten Zeile - das
schlägt erneut fehl, diesmal ausserhalb des ``try``: der Lauf bricht ab, alle weiteren Domains
bleiben ungeprüft, und im Fehlerprotokoll steht ein «Fehler», der keiner ist.
Erwartet: Die gelöschte Domain wird übersprungen, die übrigen werden geprüft.

Ohne ``db``-Fixture: echte, festgeschriebene Transaktionen.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import TenantDomain
from app.services import domain_health_check_service
from tests.factories import grant_tenant_feature, make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def tenant_id():
    session = _session()
    try:
        tenant = make_tenant(session, "Domainprüfung-Wettlauf Verein")
        grant_tenant_feature(session, tenant.id)
        for purpose, domain in (("app", "app.pruefung-wettlauf.example"), ("abgabebox", "box.pruefung-wettlauf.example")):
            session.add(TenantDomain(
                tenant_id=tenant.id, purpose=purpose, domain=domain, verification_token="tok-" + os.urandom(4).hex(), status="active", is_healthy=True,
            ))
        session.commit()
        value = tenant.id
    finally:
        _close(session)
    yield value
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM system_error_log WHERE tenant_id = :tid"), {"tid": value})
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": value})
        connection.commit()


def test_domain_deleted_during_its_check_does_not_stop_the_run(tenant_id, monkeypatch):
    deleted: list[int] = []

    def check_and_lose_the_first(row: TenantDomain, *, booked: bool, now: datetime | None = None, with_tls: bool = True) -> dict:
        if row.tenant_id == tenant_id and not deleted:
            # Während DNS/TLS der ersten Domain laufen, entfernt der Verein sie.
            with engine.connect() as connection:
                connection.execute(text("DELETE FROM tenant_domain WHERE id = :id"), {"id": row.id})
                connection.commit()
            deleted.append(row.id)
        row.is_healthy = True
        row.last_checked_at = now or datetime.now(timezone.utc)
        row.last_check_detail = {"code": "ok"}
        return row.last_check_detail

    monkeypatch.setattr(domain_health_check_service, "check_domain", check_and_lose_the_first)
    started = datetime.now(timezone.utc)

    session = _session()
    try:
        domain_health_check_service.run_health_check(session)
    finally:
        _close(session)

    assert len(deleted) == 1
    with Session(engine) as check:
        remaining = check.query(TenantDomain).filter(TenantDomain.tenant_id == tenant_id).all()
        assert [row.id for row in remaining if row.id not in deleted] == [row.id for row in remaining]
        assert len(remaining) == 1
        assert remaining[0].last_checked_at is not None and remaining[0].last_checked_at >= started, "übrige Domain wurde nicht mehr geprüft"
        logged = check.execute(text("SELECT count(*) FROM system_error_log WHERE tenant_id = :tid"), {"tid": tenant_id}).scalar()
        assert logged == 0, "gelöschte Domain steht als Fehler im Fehlerprotokoll"
