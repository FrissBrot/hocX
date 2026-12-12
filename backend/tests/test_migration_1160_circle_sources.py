"""Deploy-naher Migrationstest für 1160_circle_sources (Kreise aus Listen, 1.16 L1).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, die es dort schon gibt (Listen; circle/protocol
entstehen bzw. ändern sich erst in 1070), dann ``alembic upgrade head`` in einer Transaktion; danach
Rückbau mit abgeleiteten Mitgliedern und eingefrorenem Kreis (L2) auf die vorherige Revision, erneut Upgrade, Rückbau
auf den Release-Stand und erneut Upgrade.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1160_circle_sources"
PREVIOUS = "1150_finance_tx_event"


def _seed(engine) -> dict:
    """Mandant mit Gruppenliste (Text- und Personenspalte, ein Eintrag mit einer Person)."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1170') RETURNING id")).scalar_one()
        person = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Mitglied 1160', FALSE) RETURNING id"), {"t": tenant}
        ).scalar_one()
        definition = conn.execute(text("INSERT INTO list_definition (tenant_id, name) VALUES (:t, 'Gruppen') RETURNING id"), {"t": tenant}).scalar_one()
        columns = {
            key: conn.execute(
                text("INSERT INTO list_column (list_definition_id, key, title, value_type, sort_index) VALUES (:l, :k, :ti, :v, :s) RETURNING id"),
                {"l": definition, "k": key, "ti": title, "v": value_type, "s": sort},
            ).scalar_one()
            for key, title, value_type, sort in (("k1", "Name", "text", 10), ("k2", "Mitglieder", "participants", 20))
        }
        entry = conn.execute(
            text("INSERT INTO list_entry (list_definition_id, values_json) VALUES (:l, CAST(:v AS jsonb)) RETURNING id"),
            {"l": definition, "v": '{"k1": {"text_value": "TK"}, "k2": {"participant_ids": [%d]}}' % person},
        ).scalar_one()
    return {"tenant": tenant, "person": person, "list": definition, "columns": columns, "entry": entry}


def _assert_upgraded(engine, ids: dict) -> None:
    """Bestand unverändert (keine Quelle, kein eingefrorener Kreis), RLS und Schlüssel vorhanden."""
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM list_entry WHERE id = :id"), {"id": ids["entry"]}).scalar() == 1
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'circle_source'")).scalar() is True
        assert conn.execute(text("SELECT count(*) FROM pg_constraint WHERE conname = 'uq_list_definition_tenant_id'")).scalar() == 1
        assert conn.execute(text("SELECT count(*) FROM circle WHERE source_id IS NOT NULL OR frozen_from_id IS NOT NULL")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM circle_member WHERE source_id IS NOT NULL")).scalar() == 0


def _bind_and_freeze(engine, ids: dict) -> dict:
    """Quelle + Kreis mit abgeleitetem Mitglied, eingefrorene Kopie (L2) mit Protokoll darauf."""
    with engine.begin() as conn:
        t = ids["tenant"]
        source = conn.execute(
            text("INSERT INTO circle_source (tenant_id, kind, list_definition_id, person_column_id, label_column_id) "
                 "VALUES (:t, 'list_entries', :l, :p, :n) RETURNING id"),
            {"t": t, "l": ids["list"], "p": ids["columns"]["k2"], "n": ids["columns"]["k1"]},
        ).scalar_one()
        circle = conn.execute(
            text("INSERT INTO circle (tenant_id, name, source_id, source_entry_id) VALUES (:t, 'TK', :s, :e) RETURNING id"),
            {"t": t, "s": source, "e": ids["entry"]},
        ).scalar_one()
        conn.execute(text("INSERT INTO circle_member (tenant_id, circle_id, kind, user_id, source_id) VALUES (:t, :c, 'user', :u, :s)"),
                     {"t": t, "c": circle, "u": ids["person"], "s": source})
        frozen = conn.execute(
            text("INSERT INTO circle (tenant_id, name, frozen_from_id, frozen_at, member_hash) VALUES (:t, 'TK (Stand)', :c, now(), 'h') RETURNING id"),
            {"t": t, "c": circle},
        ).scalar_one()
        conn.execute(text("INSERT INTO circle_member (tenant_id, circle_id, kind, user_id) VALUES (:t, :c, 'user', :u)"),
                     {"t": t, "c": frozen, "u": ids["person"]})
        template = conn.execute(text("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorlage 1160') RETURNING id"), {"t": t}).scalar_one()
        protocol = conn.execute(
            text("INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date, status, reading_circle_id) "
                 "VALUES (:t, :tpl, 1, 'M-1160', DATE '2026-12-01', 'abgeschlossen', :c) RETURNING id"),
            {"t": t, "tpl": template, "c": frozen},
        ).scalar_one()
        # Gebundene Spalte/Liste lässt sich auch direkt nicht löschen
        failed = False
        try:
            with conn.begin_nested():
                conn.execute(text("DELETE FROM list_column WHERE id = :id"), {"id": ids["columns"]["k2"]})
        except Exception:  # noqa: BLE001 - erwartet: Fremdschlüssel
            failed = True
        assert failed
    return {"circle": circle, "frozen": frozen, "protocol": protocol}


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1170") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        bound = _bind_and_freeze(engine, ids)
        ok(alembic(url, "downgrade", PREVIOUS))
        assert version(engine) == PREVIOUS
        with engine.begin() as conn:
            # Abgeleitete Zeilen weg, Protokoll zurück auf den Ursprungskreis, eingefrorener Kreis entfernt
            assert conn.execute(text("SELECT count(*) FROM circle_member WHERE circle_id = :c"), {"c": bound["circle"]}).scalar() == 0
            assert conn.execute(text("SELECT reading_circle_id FROM protocol WHERE id = :p"), {"p": bound["protocol"]}).scalar() == bound["circle"]
            assert conn.execute(text("SELECT count(*) FROM circle WHERE id = :c"), {"c": bound["frozen"]}).scalar() == 0
            conn.execute(text("UPDATE protocol SET reading_circle_id = NULL WHERE id = :p"), {"p": bound["protocol"]})
            conn.execute(text("DELETE FROM circle WHERE id = :c"), {"c": bound["circle"]})

        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
