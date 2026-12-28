"""Deploy-naher Migrationstest für 3000_member_import_batch (Mitglieder über den Assistenten, 1.20 I8).

Stand des letzten Release-Tags (1950_invoice_editor_v2) mit Personen und einem Termin-Stapel, dann ``upgrade head`` in
EINER Transaktion; danach Rückbau (Stapel der Mitglieder entfallen, Personen bleiben) und erneut Upgrade.
Geprüft: bestehende Personen und Termin-Stapel unverändert, neue Spalten leer, Ziel ``participant`` erlaubt, Journal
mit RLS, mandantengleichem FK und Löschen mit der Person.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

BASE_REVISION = "1950_invoice_editor_v2"
BEFORE = "2410_billing_function_grants"
REVISION = "3000_member_import_batch"

_SEED = SeedColumns()


def _seed_release(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name) VALUES ('I8 Release') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        conn.execute(text("INSERT INTO app_user (tenant_id, display_name, login_enabled) VALUES (:t, 'Anna Muster', false)"), {"t": t})
    return {"release_tenant": t}


def _seed(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name) VALUES ('I8 Altdaten') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        person = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, first_name, last_name, login_enabled) "
            "VALUES (:t, 'Ben Beispiel', 'Ben', 'Beispiel', false) RETURNING id"), {"t": t}).scalar_one()
        batch = conn.execute(text(
            "INSERT INTO import_batch (tenant_id, target, source, created_count) VALUES (:t, 'event', 'file', 1) RETURNING id"),
            {"t": t}).scalar_one()
        conn.execute(text("INSERT INTO event (tenant_id, event_date, event_category_id, title, import_batch_id) VALUES (:t, DATE '2027-03-14', 1, 'Waldtag', :b)"),
                     {"t": t, "b": batch})
    ids = {"t": t, "person": person, "batch": batch}
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


def _fingerprint(engine, ids: dict) -> dict:
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        return {
            "app_user": _SEED.row_hash(conn, "app_user", "SELECT * FROM app_user WHERE tenant_id = :t", p),
            "import_batch": _SEED.row_hash(conn, "import_batch", "SELECT * FROM import_batch WHERE tenant_id = :t", p),
            "event": _SEED.row_hash(conn, "event", "SELECT * FROM event WHERE tenant_id = :t", p),
        }


def _assert_upgraded(engine, ids: dict) -> None:
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM app_user WHERE tenant_id = :t AND import_batch_id IS NOT NULL"), p).scalar_one() == 0
        assert conn.execute(text("SELECT updated_count FROM import_batch WHERE tenant_id = :t"), p).scalar_one() == 0
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'import_batch_change'")).scalar_one() is True
    with engine.begin() as conn:
        batch = conn.execute(text(
            "INSERT INTO import_batch (tenant_id, target, source, created_count, updated_count) VALUES (:t, 'participant', 'assistant', 1, 1) "
            "RETURNING id"), p).scalar_one()
        new = conn.execute(text(
            "INSERT INTO app_user (tenant_id, display_name, login_enabled, import_batch_id) VALUES (:t, 'Cleo Neu', false, :b) RETURNING id"),
            {**p, "b": batch}).scalar_one()
        conn.execute(text(
            "INSERT INTO import_batch_change (tenant_id, batch_id, user_id, field, old_value, new_value) "
            "VALUES (:t, :b, :u, 'joined_at', NULL, '2020-01-01')"), {**p, "b": batch, "u": ids["person"]})
    # Unbekanntes Feld und fremder Mandant abgelehnt
    with pytest.raises(Exception, match="ck_import_batch_change_field"):
        with engine.begin() as bad:
            bad.execute(text("INSERT INTO import_batch_change (tenant_id, batch_id, user_id, field) VALUES (:t, :b, :u, 'password_hash')"),
                        {**p, "b": batch, "u": ids["person"]})
    with pytest.raises(Exception, match="fk_import_batch_change"):
        with engine.begin() as bad:
            other = bad.execute(text("INSERT INTO tenant (name) VALUES ('I8 Fremd') RETURNING id")).scalar_one()
            bad.execute(text("INSERT INTO import_batch_change (tenant_id, batch_id, user_id, field) VALUES (:o, :b, :u, 'zip')"),
                        {"o": other, "b": batch, "u": ids["person"]})
    # Löschen der Person löscht ihr Journal; Löschen des Stapels lässt die Person stehen
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": ids["person"]})
        assert conn.execute(text("SELECT count(*) FROM import_batch_change WHERE batch_id = :b"), {"b": batch}).scalar_one() == 0
        conn.execute(text("DELETE FROM import_batch WHERE id = :b"), {"b": batch})
        assert conn.execute(text("SELECT import_batch_id FROM app_user WHERE id = :u"), {"u": new}).scalar_one() is None
        raise _Rollback


class _Rollback(Exception):
    pass


def _check(engine, ids: dict) -> None:
    try:
        _assert_upgraded(engine, ids)
    except _Rollback:
        pass
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM app_user WHERE tenant_id = :t AND display_name = 'Cleo Neu'"), {"t": ids["t"]})
        conn.execute(text("DELETE FROM import_batch WHERE tenant_id = :t AND target = 'participant'"), {"t": ids["t"]})
    assert _fingerprint(engine, ids) == ids["fingerprint"]


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m3000") as (url, engine):
        head = version(engine)
        release = deploy_upgrade(url, engine, BASE_REVISION, _seed_release)
        assert version(engine) == head and release["release_tenant"]

        ids = deploy_upgrade(url, engine, BEFORE, _seed)
        _check(engine, ids)

        ok(alembic(url, "downgrade", BEFORE))
        assert version(engine) == BEFORE
        assert _fingerprint(engine, ids) == ids["fingerprint"]
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _check(engine, ids)
