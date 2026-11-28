"""Revision je Protokoll und Änderungsverlauf (Collaboration 1.7, Migrationen 0283/0284).

- Zurückgestellte Trigger erhöhen die Revision beim Commit, höchstens +1 je Transaktion
  (im Test per ``SET CONSTRAINTS ALL IMMEDIATE`` ausgelöst, die Testtransaktion committet nie).
- ``collab_events.note_change`` erhöht explizit im ``before_commit`` und schreibt den Verlauf.
- RLS: Revision und Verlauf eines fremden Mandanten sind unsichtbar und nicht beschreibbar.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.models import ProtocolChangeLog, ProtocolRevision
from app.services import collab_events
from tests.factories import (
    make_app_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_text,
    make_protocol_todo,
    make_template,
    make_tenant,
)
from tests.test_tenant_rls import as_app


def _protocol(db):
    tenant = make_tenant(db)
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={}, element_type_code="text")
    return tenant, protocol, element, block


def _revision(db, protocol_id: int) -> int:
    return int(db.scalar(text("SELECT coalesce(max(revision), 0) FROM protocol_revision WHERE protocol_id = :p"), {"p": protocol_id}))


def _fire_deferred(db) -> None:
    db.flush()
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def test_deferred_trigger_bumps_once_per_transaction(db):
    _, protocol, element, block = _protocol(db)
    make_protocol_text(db, block.id, content="eins")
    make_protocol_todo(db, block.id, task="Aufgabe")
    _fire_deferred(db)
    # Mehrere Zeilen in derselben Transaktion: genau +1
    assert _revision(db, protocol.id) == 1
    db.execute(text("UPDATE protocol_text SET content = 'zwei' WHERE protocol_element_block_id = :b"), {"b": block.id})
    _fire_deferred(db)
    assert _revision(db, protocol.id) == 1


def test_protocol_update_only_counts_visible_columns(db):
    _, protocol, _, _ = _protocol(db)
    _fire_deferred(db)
    before = _revision(db, protocol.id)
    db.execute(text("UPDATE protocol SET version_minor = version_minor + 1 WHERE id = :p"), {"p": protocol.id})
    _fire_deferred(db)
    assert _revision(db, protocol.id) == before


def test_note_change_bumps_and_logs_without_content(db):
    tenant, protocol, element, block = _protocol(db)
    actor = make_app_user(db, email="writer@collab.test", tenant_id=tenant.id)
    collab_events.note_change(db, protocol.id, "text", actor_user_id=actor.id, element_id=element.id, block_id=block.id)
    collab_events.note_change(db, protocol.id, "text", actor_user_id=actor.id, element_id=element.id, block_id=block.id)
    db.commit()
    revision = collab_events.committed_revision(db, protocol.id)
    assert revision == 1
    rows = db.scalars(select(ProtocolChangeLog).where(ProtocolChangeLog.protocol_id == protocol.id)).all()
    # gleiche Änderung derselben Transaktion nur einmal
    assert [(row.kind, row.revision, row.protocol_element_block_id, row.actor_user_id, row.tenant_id) for row in rows] == [
        ("text", 1, block.id, actor.id, tenant.id)
    ]
    columns = {column.name for column in ProtocolChangeLog.__table__.columns}
    assert not columns & {"content", "payload", "before", "after", "text_content"}

    collab_events.note_change(db, protocol.id, "config", actor_user_id=actor.id, block_id=block.id)
    db.commit()
    assert collab_events.committed_revision(db, protocol.id) == 2
    # Eine neue vorgemerkte Änderung verwirft die Revision des vorigen Commits
    collab_events.note_change(db, protocol.id, "notes", actor_user_id=actor.id)
    assert collab_events.committed_revision(db, protocol.id) is None


def test_note_change_rejects_unknown_kind(db):
    _, protocol, _, _ = _protocol(db)
    with pytest.raises(ValueError):
        collab_events.note_change(db, protocol.id, "beliebig", actor_user_id=None)


def test_rollback_forgets_pending_changes(db):
    from types import SimpleNamespace

    _, protocol, _, block = _protocol(db)
    collab_events.note_change(db, protocol.id, "text", actor_user_id=None, block_id=block.id)
    # Savepoint zurückgerollt: die äussere Transaktion bleibt, die Vormerkung auch
    collab_events._forget_on_rollback(db, SimpleNamespace(nested=True))
    assert db.info.get(collab_events._PENDING_KEY)
    collab_events._forget_on_rollback(db, SimpleNamespace(nested=False))
    db.commit()
    assert _revision(db, protocol.id) == 0


def test_account_deletion_anonymises_change_log(db):
    tenant, protocol, element, block = _protocol(db)
    actor = make_app_user(db, email="weg@collab.test", tenant_id=tenant.id)
    collab_events.note_change(db, protocol.id, "text", actor_user_id=actor.id, block_id=block.id)
    db.commit()
    from app.services.participant_service import ParticipantService

    assert ParticipantService().delete_participant(db, actor.id, tenant_id=tenant.id)
    row = db.scalar(select(ProtocolChangeLog).where(ProtocolChangeLog.protocol_id == protocol.id))
    db.refresh(row)
    assert row.actor_user_id is None
    assert row.kind == "text" and row.protocol_element_block_id == block.id


def test_revision_and_change_log_are_tenant_isolated(db):
    tenant_a, protocol_a, _, block_a = _protocol(db)
    tenant_b, protocol_b, _, _ = _protocol(db)
    collab_events.note_change(db, protocol_a.id, "text", actor_user_id=None, block_id=block_a.id)
    db.commit()
    protocol_a_id, protocol_b_id, tenant_a_id = protocol_a.id, protocol_b.id, tenant_a.id

    with as_app(db, tenant_b.id):
        assert db.scalars(select(ProtocolRevision.protocol_id).where(ProtocolRevision.protocol_id == protocol_a_id)).all() == []
        assert db.scalars(select(ProtocolChangeLog.id).where(ProtocolChangeLog.protocol_id == protocol_a_id)).all() == []
        updated = db.execute(text("UPDATE protocol_revision SET revision = 99 WHERE protocol_id = :p"), {"p": protocol_a_id}).rowcount
        assert updated == 0
    with as_app(db, tenant_a.id):
        assert db.scalar(select(ProtocolRevision.revision).where(ProtocolRevision.protocol_id == protocol_a_id)) == 1
        # Die App-Rolle darf die Revision erhöhen (before_commit), auch für das eigene Protokoll
        assert db.scalar(text("SELECT public.protocol_revision_bump(:p)"), {"p": protocol_a_id}) == 2
    assert _revision(db, protocol_b_id) == 0


def test_bump_functions_are_not_public(db):
    rights = db.execute(
        text(
            "SELECT has_function_privilege('hocx_abgabebox', 'public.protocol_revision_bump(bigint)', 'EXECUTE'),"
            " has_function_privilege('hocx_abgabebox', 'public.protocol_revision_bump_deferred(bigint)', 'EXECUTE'),"
            " has_function_privilege('hocx_app', 'public.protocol_revision_bump(bigint)', 'EXECUTE')"
        )
    ).one()
    assert tuple(rights) == (False, False, True)


TRIGGER_FUNCTIONS = (
    "protocol_element", "protocol_element_block", "protocol_text", "protocol_todo", "protocol_image", "agenda_item", "protocol",
)


def test_trigger_functions_are_not_public_but_triggers_still_fire(db):
    # Security-Review 1.7 (H1): SECURITY DEFINER-Triggerfunktionen ohne EXECUTE für PUBLIC ...
    for table in TRIGGER_FUNCTIONS:
        signature = f"public.{table}_bump_protocol_revision()"
        public_may = db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a"
                " WHERE p.oid = CAST(:f AS regprocedure) AND a.grantee = 0 AND a.privilege_type = 'EXECUTE')"
            ),
            {"f": signature},
        )
        assert public_may is False, signature
        for role in ("hocx_app", "hocx_abgabebox"):
            assert db.scalar(text("SELECT has_function_privilege(:r, :f, 'EXECUTE')"), {"r": role, "f": signature}) is False, (role, signature)
    # ... die Trigger selbst laufen weiter für die App-Rolle (EXECUTE wird beim Anlegen geprüft)
    tenant, protocol, _, block = _protocol(db)
    db.commit()
    protocol_id, block_id, tenant_id = protocol.id, block.id, tenant.id
    before = _revision(db, protocol_id)
    with as_app(db, tenant_id):
        db.execute(text("UPDATE protocol_element_block SET block_title_snapshot = 'neu' WHERE id = :b"), {"b": block_id})
        db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    assert _revision(db, protocol_id) == before + 1


def test_explicit_bump_respects_the_tenant_of_the_session(db):
    # Security-Review 1.7 (H1): protocol_revision_bump ist SECURITY DEFINER und umging die RLS -
    # mit Mandantenbindung der Sitzung zählt es nur noch Protokolle dieses Mandanten hoch.
    tenant_a, protocol_a, _, _ = _protocol(db)
    tenant_b, protocol_b, _, _ = _protocol(db)
    db.commit()
    a_id, b_id, tenant_a_id, tenant_b_id = protocol_a.id, protocol_b.id, tenant_a.id, tenant_b.id

    with as_app(db, tenant_b_id):
        assert db.scalar(text("SELECT public.protocol_revision_bump(:p)"), {"p": a_id}) is None
        assert db.scalar(text("SELECT public.protocol_revision_bump(:p)"), {"p": b_id}) == 1
    assert _revision(db, a_id) == 0
    with as_app(db, tenant_a_id):
        assert db.scalar(text("SELECT public.protocol_revision_bump(:p)"), {"p": a_id}) == 1
    # Ohne Mandantenbindung (Hintergrundjobs, Wartung): wie bisher jedes Protokoll
    assert db.scalar(text("SELECT public.protocol_revision_bump(:p)"), {"p": a_id}) == 2
    assert db.scalar(text("SELECT public.protocol_revision_bump(:p)"), {"p": b_id}) == 2


def test_change_log_rejects_rows_of_another_tenant(db):
    tenant_a, protocol_a, _, _ = _protocol(db)
    tenant_b = make_tenant(db)
    tenant_a_id, protocol_a_id = tenant_a.id, protocol_a.id
    with as_app(db, tenant_b.id):
        with pytest.raises(DBAPIError, match="row-level security"):
            with db.begin_nested():
                db.add(ProtocolChangeLog(tenant_id=tenant_a_id, protocol_id=protocol_a_id, revision=1, kind="text"))
                db.flush()
