"""Nebenläufigkeit: die Kontext-Freigabe einer Abgabe wird zum ersten Mal gesetzt - zweimal gleichzeitig.

``context_visibility`` hat je Abgabe-Auftrag (und je Modul-Standard) erst nach dem ersten Speichern
eine Zeile. ``_upsert`` prüfte «gibt es die Zeile?» und fügte sonst ein. Speichern zwei Anfragen
gleichzeitig (Doppelklick im Abgabe-Dialog, zwei Admins), sehen beide «keine Zeile»; die zweite
scheitert an ``uq_context_visibility``: die Abgabe ist schon gespeichert, die Antwort lautet
trotzdem «Abgabe konnte nicht aktualisiert werden» (400) und im Fehlerprotokoll steht ein
IntegrityError. Erwartet: beide gelingen, der spätere Wert gilt.

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite wartet in einem Thread auf die erste.
"""

from __future__ import annotations

import threading
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import ContextVisibility, SubmissionAssignment
from app.services import context_visibility_service as visibility
from tests.factories import make_current_user, make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def assignment_ids():
    session = _session()
    try:
        tenant = make_tenant(session, "Freigabe parallel")
        assignment = SubmissionAssignment(
            tenant_id=tenant.id, title="Berichte", public_slug=f"berichte-{uuid.uuid4().hex[:8]}", source_type="manual"
        )
        session.add(assignment)
        session.commit()
        values = (tenant.id, assignment.id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def _second_while_first_is_open(first_write, second_write) -> list[BaseException]:
    """``first_write`` hat geschrieben, aber noch nicht festgeschrieben; ``second_write`` läuft
    parallel dazu in einer eigenen Transaktion. Rückgabe: Fehler der zweiten Anfrage."""
    errors: list[BaseException] = []
    first = _session()
    try:
        first_write(first)

        def run_second() -> None:
            second = _session()
            try:
                second_write(second)
                second.commit()
            except BaseException as exc:  # noqa: BLE001 - im Test sichtbar machen
                second.rollback()
                errors.append(exc)
            finally:
                _close(second)

        worker = threading.Thread(target=run_second)
        worker.start()
        worker.join(timeout=2)
        first.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        _close(first)
    return errors


def test_first_assignment_override_saved_twice_at_once(assignment_ids):
    tenant_id, assignment_id = assignment_ids
    user = make_current_user(tenant_id, role="admin")

    def write(rule: visibility.Rule):
        def run(db: Session) -> None:
            visibility.set_assignment_override(db, user, db.get(SubmissionAssignment, assignment_id), rule)

        return run

    errors = _second_while_first_is_open(
        write(visibility.Rule("all_participants", "images")), write(visibility.Rule("own_submissions", "all"))
    )

    assert not errors, errors
    with Session(engine) as check:
        rows = check.scalars(select(ContextVisibility).where(ContextVisibility.context_id == assignment_id)).all()
        assert [(row.audience, row.file_filter) for row in rows] == [("own_submissions", "all")]


def test_first_module_default_saved_twice_at_once(assignment_ids):
    tenant_id, _assignment_id = assignment_ids
    user = make_current_user(tenant_id, role="admin")
    with engine.connect() as connection:
        # Neuer Mandant ohne Zeile für den Modul-Standard (der Seed aus 0196 galt dem Bestand)
        connection.execute(
            text("DELETE FROM context_visibility WHERE tenant_id = :tid AND module = 'album' AND context_id IS NULL"), {"tid": tenant_id}
        )
        connection.commit()

    errors = _second_while_first_is_open(
        lambda db: visibility.set_module_rule(db, user, "album", visibility.Rule("all_participants", "images")),
        lambda db: visibility.set_module_rule(db, user, "album", visibility.Rule("all_participants", "all")),
    )

    assert not errors, errors
    with Session(engine) as check:
        rows = check.scalars(
            select(ContextVisibility).where(
                ContextVisibility.tenant_id == tenant_id, ContextVisibility.module == "album", ContextVisibility.context_id.is_(None)
            )
        ).all()
        assert [(row.audience, row.file_filter) for row in rows] == [("all_participants", "all")]
