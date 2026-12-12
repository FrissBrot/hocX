"""Deploy-naher Migrationstest für 1120_shared_draft.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1120_shared_draft"


def _seed(engine) -> dict:
    """Vorlage mit Entwurf (von A angelegt, von B zuletzt geändert), Entwurf einer Einzelperson und
    veröffentlichter Revision - die Migration ergänzt eine Spalte an document_template_revision."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1120') RETURNING id")).scalar_one()
        users = [
            conn.execute(text(
                "INSERT INTO app_user (tenant_id, first_name, last_name, display_name, email, password_hash) "
                "VALUES (:t, :f, 'Muster', :f, :e, 'x') RETURNING id"
            ), {"t": tenant, "f": n, "e": f"{n.lower()}-1120@example.com"}).scalar_one()
            for n in ("Anna", "Ben")
        ]
        revisions = {}
        for key, status, created, updated in (
            ("shared", "draft", users[0], users[1]),
            ("single", "draft", users[0], users[0]),
            ("published", "published", users[0], users[1]),
        ):
            template = conn.execute(text(
                "INSERT INTO document_template (tenant_id, name, document_type) VALUES (:t, :n, 'protocol') RETURNING id"
            ), {"t": tenant, "n": f"Vorlage {key}"}).scalar_one()
            revisions[key] = conn.execute(text(
                "INSERT INTO document_template_revision (template_id, revision_no, status, schema_version, content_json, content_hash, created_by, updated_by) "
                "VALUES (:tpl, 1, :s, 1, '{}'::jsonb, 'h', :c, :u) RETURNING id"
            ), {"tpl": template, "s": status, "c": created, "u": updated}).scalar_one()
    return {"tenant": tenant, "revisions": revisions}


def _assert_upgraded(engine, ids: dict) -> None:
    """Geänderter Entwurf gilt als geteilt, alle anderen Revisionen nicht."""
    with engine.begin() as conn:
        flags = {
            row.id: row.shared_draft
            for row in conn.execute(text("SELECT id, shared_draft FROM document_template_revision WHERE id = ANY(:ids)"), {"ids": list(ids["revisions"].values())})
        }
    assert flags[ids["revisions"]["shared"]] is True
    assert flags[ids["revisions"]["single"]] is False
    assert flags[ids["revisions"]["published"]] is False


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1120") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
