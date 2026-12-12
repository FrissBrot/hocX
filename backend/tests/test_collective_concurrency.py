"""Nebenläufigkeit: Sammelpendenz – Personen gleichzeitig hinzufügen bzw. umwandeln.

``add_members`` liest die vorhandenen Personen und fügt dann je neue Person ein Kind ein; ``make_collective``
prüft ``ensure_convertible`` und legt die Kinder an. Es gibt weder eine Sperre noch einen UNIQUE-Schutz auf
(Eltern-Pendenz, Person). Zwei Personen, die im Editor gleichzeitig dieselbe Person hinzufügen (oder
gleichzeitig «In Sammelpendenz umwandeln» wählen), erzeugen zwei Kinder derselben Person: doppelte Pendenz,
doppelte Meldung, doppelte Zählung in Statistik und Bussen. Erwartet: je Person genau ein Kind.

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite läuft in einem Thread.
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import ProtocolTodo, TodoStatus
from app.repositories.protocol_todo_repository import ProtocolTodoRepository
from app.services import todo_collective_service
from tests.factories import make_participant, make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def ids():
    session = _session()
    try:
        tenant = make_tenant(session, "Sammelpendenz parallel")
        person = make_participant(session, tenant.id, "Lea Parallel")
        open_id = session.scalar(select(TodoStatus.id).where(TodoStatus.code == "open"))
        parent = ProtocolTodo(tenant_id=tenant.id, task="Kurs", todo_status_id=open_id, sort_index=0, completion_mode="individual")
        plain = ProtocolTodo(tenant_id=tenant.id, task="Gemeinsam", todo_status_id=open_id, sort_index=1)
        session.add_all([parent, plain])
        session.flush()
        values = (tenant.id, person.id, parent.id, plain.id)
        session.commit()
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def _race(first_action, second_action):
    errors: list[BaseException] = []
    first = _session()
    try:
        first_action(first)

        def run_second() -> None:
            second = _session()
            try:
                second_action(second)
            except todo_collective_service.CollectiveError:
                second.rollback()  # erwartete Ablehnung ist in Ordnung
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


def test_add_same_member_twice_at_once(ids):
    _tenant_id, person_id, parent_id, _plain_id = ids
    repo = ProtocolTodoRepository()

    def add(session: Session, commit: bool) -> None:
        parent = session.get(ProtocolTodo, parent_id)
        todo_collective_service.add_members(session, parent, [person_id], repository=repo, actor_user_id=None, commit=commit)

    _race(lambda s: add(s, False), lambda s: add(s, True))
    with Session(engine) as check:
        count = check.scalar(select(func.count(ProtocolTodo.id)).where(ProtocolTodo.parent_id == parent_id))
    assert count == 1


def test_convert_same_todo_twice_at_once(ids):
    _tenant_id, person_id, _parent_id, plain_id = ids
    repo = ProtocolTodoRepository()

    def convert(session: Session) -> None:
        todo = session.get(ProtocolTodo, plain_id)
        todo_collective_service.make_collective(session, todo, [person_id], repository=repo, actor_user_id=None)

    # Die erste Umwandlung hält ihre Transaktion offen, die zweite startet mit dem alten Stand
    first_started = threading.Event()
    errors: list[BaseException] = []
    first = _session()
    second = _session()
    try:
        stale = second.get(ProtocolTodo, plain_id)  # zweite Anfrage hat die Pendenz schon geladen
        todo = first.get(ProtocolTodo, plain_id)
        # Erste Anfrage: wie make_collective, aber noch nicht festgeschrieben

        def run_second() -> None:
            first_started.wait(5)
            try:
                todo_collective_service.make_collective(second, stale, [person_id], repository=repo, actor_user_id=None)
            except todo_collective_service.CollectiveError:
                second.rollback()
            except BaseException as exc:  # noqa: BLE001
                second.rollback()
                errors.append(exc)

        worker = threading.Thread(target=run_second)
        worker.start()
        original_commit = first.commit
        first.commit = lambda: None  # type: ignore[method-assign]  # make_collective committet selbst
        todo_collective_service.make_collective(first, todo, [person_id], repository=repo, actor_user_id=None)
        first.commit = original_commit  # type: ignore[method-assign]
        first_started.set()
        worker.join(timeout=2)
        first.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        _close(first)
        _close(second)
    assert not errors, errors
    with Session(engine) as check:
        count = check.scalar(select(func.count(ProtocolTodo.id)).where(ProtocolTodo.parent_id == plain_id))
    assert count == 1
