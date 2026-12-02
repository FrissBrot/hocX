"""Nebenläufigkeit: zwei gleichzeitige ``traefik_config_service.regenerate``-Läufe.

``regenerate`` liest die aktiven Domains und schreibt daraus die Routing-Datei. Zwischen Lesen und
Schreiben lag keine Sperre: Liest Lauf A, ändert danach eine zweite Anfrage die Domains und
schreibt ihre (neuere) Datei, überschreibt A sie anschliessend mit seinem alten Stand. Die Datei
widerspricht dann der Datenbank, bis irgendwann wieder jemand eine Domain ändert oder das Backend
neu startet: eine gelöschte Domain wird weiter geroutet, eine frisch bestätigte gar nicht.
Erwartet: Der zuletzt fertige Lauf schreibt immer den neusten festgeschriebenen Stand.

Ohne ``db``-Fixture: echte, festgeschriebene Transaktionen in zwei Threads.
"""
from __future__ import annotations

import os
import threading

import pytest
import yaml
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import TenantDomain
from app.services import traefik_config_service
from tests.factories import grant_tenant_feature, make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def domains():
    session = _session()
    try:
        tenant = make_tenant(session, "Routing-Wettlauf Verein")
        grant_tenant_feature(session, tenant.id)
        removed = TenantDomain(tenant_id=tenant.id, purpose="app", domain="alt.wettlauf.example", verification_token="tok-" + os.urandom(4).hex(), status="active")
        added = TenantDomain(tenant_id=tenant.id, purpose="abgabebox", domain="neu.wettlauf.example", verification_token="tok-" + os.urandom(4).hex(), status="pending")
        session.add_all([removed, added])
        session.commit()
        values = (tenant.id, removed.id, added.id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def _routed_hosts(tmp_path) -> str:
    with open(tmp_path / "tenant-domains.yml", "r") as fh:
        config = yaml.safe_load(fh) or {}
    return " ".join(router["rule"] for router in (config.get("http") or {}).get("routers", {}).values())


def _race(monkeypatch, tmp_path, change) -> str:
    """Lauf A hat gelesen und steht kurz vor dem Schreiben; währenddessen schreibt eine zweite
    Anfrage ``change`` fest und erzeugt die Datei neu. Danach schreibt A zu Ende."""
    monkeypatch.setattr(traefik_config_service.settings, "traefik_dynamic_config_dir", str(tmp_path))
    slow_reached_write = threading.Event()
    release_slow = threading.Event()
    real_replace = os.replace
    errors: list[BaseException] = []

    def paused_replace(src, dst):
        if threading.current_thread().name == "regenerate-slow":
            slow_reached_write.set()
            release_slow.wait(timeout=30)
        return real_replace(src, dst)

    monkeypatch.setattr(traefik_config_service.os, "replace", paused_replace)

    def slow():
        session = _session()
        try:
            traefik_config_service.regenerate(session)
        except BaseException as exc:  # noqa: BLE001 - im Test sichtbar machen
            errors.append(exc)
        finally:
            _close(session)

    def fast():
        session = _session()
        try:
            change(session)
            session.commit()
            traefik_config_service.regenerate(session)
        except BaseException as exc:  # noqa: BLE001 - im Test sichtbar machen
            errors.append(exc)
        finally:
            _close(session)

    slow_thread = threading.Thread(target=slow, name="regenerate-slow")
    fast_thread = threading.Thread(target=fast, name="regenerate-fast")
    slow_thread.start()
    assert slow_reached_write.wait(timeout=30), "Lauf A hat das Schreiben nie erreicht"
    fast_thread.start()
    # Ohne Sperre ist die zweite Anfrage hier fertig; mit Sperre wartet sie auf Lauf A.
    fast_thread.join(timeout=3)
    release_slow.set()
    slow_thread.join(timeout=30)
    fast_thread.join(timeout=30)
    assert not slow_thread.is_alive() and not fast_thread.is_alive()
    assert not errors, errors
    return _routed_hosts(tmp_path)


def test_stale_regenerate_does_not_bring_back_a_deleted_domain(domains, monkeypatch, tmp_path):
    _tenant_id, removed_id, _added_id = domains

    def delete_domain(session: Session) -> None:
        session.delete(session.get(TenantDomain, removed_id))

    hosts = _race(monkeypatch, tmp_path, delete_domain)

    assert "alt.wettlauf.example" not in hosts, "gelöschte Domain wird weiter geroutet"


def test_stale_regenerate_does_not_drop_a_freshly_verified_domain(domains, monkeypatch, tmp_path):
    _tenant_id, _removed_id, added_id = domains

    def activate_domain(session: Session) -> None:
        session.get(TenantDomain, added_id).status = "active"

    hosts = _race(monkeypatch, tmp_path, activate_domain)

    assert "neu.wettlauf.example" in hosts, "bestätigte Domain fehlt im Routing"
