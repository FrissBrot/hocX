"""Nebenläufigkeit: dieselbe Person wird einer Abgabe gleichzeitig zweimal als Prüfer zugewiesen.

``set_reviewers`` liest die aktuellen Prüfer und fügt die fehlenden ein. Speichern zwei Anfragen
den Abgabe-Dialog gleichzeitig (Doppelklick, zwei Admins), sehen beide die Person noch nicht; die
zweite scheitert an ``uq_resource_assignment``: die Abgabe ist schon gespeichert, die Antwort
lautet trotzdem «Abgabe konnte nicht aktualisiert werden» (400) und im Fehlerprotokoll steht ein
IntegrityError. Erwartet: beide gelingen, die Person ist einmal Prüfer, und nur die Anfrage, die
sie wirklich hinzugefügt hat, meldet sie als hinzugefügt (Audit).

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite wartet in einem Thread auf die erste.
"""

from __future__ import annotations

import threading
import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import ResourceAssignment, SubmissionAssignment
from app.services import submission_reviewer_service as reviewers
from tests.factories import make_app_user, make_current_user, make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def org():
    session = _session()
    try:
        tenant = make_tenant(session, "Prüfer parallel")
        suffix = uuid.uuid4().hex[:8]
        admin = make_app_user(session, f"admin-{suffix}@example.com", tenant_id=tenant.id, role_code="admin")
        reviewer = make_app_user(session, f"pruefer-{suffix}@example.com", tenant_id=tenant.id, role_code="reader")
        assignment = SubmissionAssignment(tenant_id=tenant.id, title="Berichte", public_slug=f"berichte-{suffix}", source_type="manual")
        session.add(assignment)
        session.commit()
        values = {"tenant_id": tenant.id, "admin_id": admin.id, "reviewer_id": reviewer.id, "assignment_id": assignment.id}
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values["tenant_id"]})
        connection.execute(text("DELETE FROM app_user WHERE id IN (:a, :b)"), {"a": values["admin_id"], "b": values["reviewer_id"]})
        connection.commit()


def test_same_reviewer_added_twice_at_once(org):
    actor = make_current_user(org["tenant_id"], role="admin", user_id=org["admin_id"])
    added: dict[str, list[int]] = {}
    errors: list[BaseException] = []

    def save(db: Session, name: str) -> None:
        assignment = db.get(SubmissionAssignment, org["assignment_id"])
        added[name], _removed = reviewers.set_reviewers(db, actor, assignment, {org["reviewer_id"]})

    first = _session()
    try:
        save(first, "first")  # geschrieben, noch nicht festgeschrieben

        def run_second() -> None:
            second = _session()
            try:
                save(second, "second")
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

    assert not errors, errors
    with Session(engine) as check:
        rows = check.scalar(
            select(func.count()).select_from(ResourceAssignment).where(ResourceAssignment.resource_id == org["assignment_id"])
        )
        assert rows == 1
    # Nur wer die Zeile wirklich angelegt hat, meldet «hinzugefügt» (sonst doppelter Audit-Eintrag)
    assert added["first"] == [org["reviewer_id"]]
    assert added["second"] == []
