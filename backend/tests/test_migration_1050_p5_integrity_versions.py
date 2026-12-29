"""Deploy-naher Migrationstest für 1050_p5_integrity_versions.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade.

Prüft: verwaiste Album-Einträge bereinigt und Trigger aktiv, genau ein empfohlener Plan, neue
Spalten (Anliegen-Herkunft, Versionsspalten) mit Standardwerten, Funktionen nach dem Update.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1050_p5_integrity_versions"


def _seed(engine) -> dict:
    """Daten auf dem Stand BASE_REVISION in allen berührten Tabellen: Album-Einträge (gültig für
    Ablage- und Abgabe-Datei, verwaist), zwei «empfohlene» Pläne, Anliegen, Termin, Buchung."""
    with engine.begin() as conn:
        q = lambda sql, **params: conn.execute(text(sql), params)  # noqa: E731
        tenant = q("INSERT INTO tenant (name) VALUES ('m1050') RETURNING id").scalar_one()
        stored = q("INSERT INTO stored_file (tenant_id, original_name, mime_type, storage_path) "
                   "VALUES (:t, 'a.jpg', 'image/jpeg', 'uploads/m1050/a.jpg') RETURNING id, public_id", t=tenant).one()
        sub_stored = q("INSERT INTO stored_file (tenant_id, original_name, mime_type, storage_path) "
                       "VALUES (:t, 'b.jpg', 'image/jpeg', 'uploads/m1050/b.jpg') RETURNING id", t=tenant).scalar_one()
        assignment = q("INSERT INTO submission_assignment (tenant_id, title, public_slug, source_type) "
                       "VALUES (:t, 'Abgabe', 'm1050-abgabe', 'manual') RETURNING id", t=tenant).scalar_one()
        upload = q("INSERT INTO submission_upload (assignment_id, status) VALUES (:a, 'submitted') RETURNING id", a=assignment).scalar_one()
        sub_file = q("INSERT INTO submission_upload_file (upload_id, stored_file_id, sort_index) VALUES (:u, :s, 0) RETURNING public_id",
                     u=upload, s=sub_stored).scalar_one()
        album = q("INSERT INTO photo_album (id, tenant_id, name) VALUES (gen_random_uuid(), :t, 'Lager') RETURNING id", t=tenant).scalar_one()
        orphan = uuid.uuid4()
        for file_id in (stored.public_id, sub_file, orphan):
            q("INSERT INTO photo_album_item (album_id, file_id) VALUES (:a, :f)", a=album, f=file_id)

        q("UPDATE plan SET is_featured = false WHERE is_featured")
        q("INSERT INTO plan (code, name, sort_order, is_featured) VALUES ('m1050_b', 'B', 1, true), ('m1050_a', 'A', 2, true)")

        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Sitzung') RETURNING id", t=tenant).scalar_one()
        agenda = q("INSERT INTO agenda_item (tenant_id, template_id, title, earliest_date) VALUES (:t, :tpl, 'Budget', (now() AT TIME ZONE 'Europe/Zurich')::date) RETURNING id",
                   t=tenant, tpl=template).scalar_one()
        event = q("INSERT INTO event (tenant_id, title, event_date, event_category_id) VALUES (:t, 'Lager', (now() AT TIME ZONE 'Europe/Zurich')::date, 1) RETURNING id",
                  t=tenant).scalar_one()
        account = q("INSERT INTO finance_account (tenant_id, name) VALUES (:t, 'Kasse') RETURNING id", t=tenant).scalar_one()
        transaction = q("INSERT INTO finance_transaction (account_id, amount, description, transaction_date) "
                        "VALUES (:a, 12.50, 'Znüni', (now() AT TIME ZONE 'Europe/Zurich')::date) RETURNING id", a=account).scalar_one()
    return {
        "tenant": tenant, "album": album, "kept": {stored.public_id, sub_file}, "stored": stored.id, "agenda": agenda,
        "event": event, "transaction": transaction,
    }


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        q = lambda sql, **params: conn.execute(text(sql), params)  # noqa: E731
        # Verwaister Eintrag entfernt, gültige bleiben
        assert set(q("SELECT file_id FROM photo_album_item WHERE album_id = :a", a=ids["album"]).scalars()) == ids["kept"]
        # Genau ein empfohlener Plan: kleinste Sortierung
        assert list(q("SELECT code FROM plan WHERE is_featured").scalars()) == ["m1050_b"]
        # Spalten für P3b mit Standardwerten
        assert q("SELECT origin FROM agenda_item WHERE id = :i", i=ids["agenda"]).scalar_one() == "submitted"
        assert q("SELECT lock_version FROM event WHERE id = :i", i=ids["event"]).scalar_one() == 1
        assert q("SELECT lock_version FROM finance_transaction WHERE id = :i", i=ids["transaction"]).scalar_one() == 1
        assert q("SELECT amount FROM finance_transaction WHERE id = :i", i=ids["transaction"]).scalar_one() == Decimal("12.50")
        # Trigger aktiv: verwaister Eintrag nicht mehr möglich
        conn.execute(text("SAVEPOINT m1050"))
        with pytest.raises(IntegrityError):
            q("INSERT INTO photo_album_item (album_id, file_id) VALUES (:a, :f)", a=ids["album"], f=uuid.uuid4())
        conn.execute(text("ROLLBACK TO SAVEPOINT m1050"))
        # Funktionen wie nach der Migration
        assert q("SELECT public.upload_path_referenced('uploads/m1050/a.jpg')").scalar_one() is False


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1050") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
