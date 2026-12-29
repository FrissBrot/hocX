"""Deploy-naher Migrationstest für 1060_protocol_writer.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1060_protocol_writer"


def _seed(engine) -> dict:
    """Protokolle mit Verfasser, mit Änderungsverlauf (Inhalt, nur Status, gelöschte Person) und
    eines ohne beides; eine zweite Organisation zur Kontrolle der Mandantenzuordnung."""
    with engine.begin() as conn:
        q = lambda sql, **params: conn.execute(text(sql), params)  # noqa: E731
        tenant = q("INSERT INTO tenant (name) VALUES ('m1060') RETURNING id").scalar_one()
        users = {
            name: q("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, :n, :e) RETURNING id",
                    t=tenant, n=name, e=f"m1060-{name}@example.com").scalar_one()
            for name in ("author", "writer", "status")
        }
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Sitzung') RETURNING id", t=tenant).scalar_one()
        protocol = lambda number, created_by: q(  # noqa: E731
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date, status, created_by) "
            "VALUES (:t, :tpl, 1, :n, (now() AT TIME ZONE 'Europe/Zurich')::date, 'durchgeführt', :c) RETURNING id",
            t=tenant, tpl=template, n=number, c=created_by,
        ).scalar_one()
        with_log = protocol("M-1", users["author"])
        plain = protocol("M-2", None)
        for kind, actor in (("text", users["writer"]), ("text", users["writer"]), ("status", users["status"]), ("notes", None)):
            q("INSERT INTO protocol_change_log (tenant_id, protocol_id, revision, kind, actor_user_id) VALUES (:t, :p, 1, :k, :a)",
              t=tenant, p=with_log, k=kind, a=actor)
        other = q("INSERT INTO tenant (name) VALUES ('m1060-b') RETURNING id").scalar_one()
        other_template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Andere') RETURNING id", t=other).scalar_one()
        other_user = q("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'B', 'm1060-b@example.com') RETURNING id",
                       t=other).scalar_one()
        other_protocol = q(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date, created_by) "
            "VALUES (:t, :tpl, 1, 'B-1', (now() AT TIME ZONE 'Europe/Zurich')::date, :c) RETURNING id", t=other, tpl=other_template, c=other_user,
        ).scalar_one()
    return {"tenant": tenant, "users": users, "with_log": with_log, "plain": plain, "other": other,
            "other_protocol": other_protocol, "other_user": other_user}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        rows = conn.execute(text(
            "SELECT protocol_id, user_id, tenant_id FROM protocol_writer WHERE protocol_id IN (:a, :b, :c)"
        ), {"a": ids["with_log"], "b": ids["plain"], "c": ids["other_protocol"]}).all()
        users = ids["users"]
        # Verfasser und Inhalt-Schreibende, ohne reine Statuswechsel, je einmal, im Mandanten des Protokolls
        assert sorted(rows) == sorted([
            (ids["with_log"], users["author"], ids["tenant"]),
            (ids["with_log"], users["writer"], ids["tenant"]),
            (ids["other_protocol"], ids["other_user"], ids["other"]),
        ])
        assert conn.execute(text(
            "SELECT relrowsecurity FROM pg_class WHERE relname = 'protocol_writer'"
        )).scalar_one() is True


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1060") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
