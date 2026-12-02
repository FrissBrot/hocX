"""Nebenläufigkeit: zwei gleichzeitige ``PATCH /tag-config``.

Die Tag-Einstellungen (Farbe, «wichtig») aller Tags liegen in einem JSON-Feld am Mandanten. Die
Route las das Feld ohne Sperre, mischte ihren Tag hinein und schrieb das ganze Feld zurück. Die
Oberfläche schickt je Klick ein eigenes PATCH und wartet nicht auf das vorherige
(``use-tag-config.ts``): wer kurz nacheinander zwei Tags einfärbt - oder zwei Personen
gleichzeitig -, verliert eine der beiden Änderungen, ohne Fehlermeldung. Erwartet: Beide bleiben.

Ohne ``db``-Fixture: zwei echte, festgeschriebene Transaktionen.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.routes.tag_config import patch_tag_config
from app.core.db import engine
from app.models import Tenant
from app.schemas.tag_config import TagConfigPatch
from tests.factories import make_current_user, make_tenant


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
        tenant = make_tenant(session, "Tag-Wettlauf Verein")
        tenant.tag_config_json = {"Probe": {"color": "#111111"}}
        session.commit()
        value = tenant.id
    finally:
        _close(session)
    yield value
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": value})
        connection.commit()


def test_concurrent_patches_of_different_tags_both_survive(tenant_id):
    user = make_current_user(tenant_id, role="admin")
    first = _session()
    try:
        # Erste Anfrage hat den Mandanten bereits gelesen ...
        loaded = first.get(Tenant, tenant_id)  # Referenz halten: die Identity-Map hält nur schwach

        # ... da speichert die zweite ihre Änderung vollständig.
        second = _session()
        try:
            patch_tag_config(TagConfigPatch({"Konzert": {"color": "#00AA00"}}), db=second, user=user)
        finally:
            _close(second)

        # Die erste Anfrage schreibt zu Ende.
        result = patch_tag_config(TagConfigPatch({"Probe": {"important": True}}), db=first, user=user)
        assert loaded.id == tenant_id
    finally:
        _close(first)

    expected = {"Probe": {"color": "#111111", "important": True}, "Konzert": {"color": "#00AA00"}}
    assert result == expected
    with Session(engine) as check:
        assert check.get(Tenant, tenant_id).tag_config_json == expected, "Farbe von «Konzert» ging verloren"
