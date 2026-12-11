"""Nebenläufigkeit: Abgleich der Abgabe-Pendenzen nach Terminänderungen.

Jedes Anlegen/Ändern eines Termins gleicht alle Abgaben des Mandanten ab
(submission_service.sync_todos_for_event → sync_todos_if_tracked). Ändern zwei Personen
gleichzeitig Termine, legen beide Abgleiche dieselbe Pendenz an: der zweite scheiterte am
Unique-Index uix_protocol_todo_submission_element, rollte den Abgleich zurück und meldete einen
«unerwarteten Fehler» ins Fehlerprotokoll. Erwartet: der zweite wartet auf den ersten.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models.entities import ProtocolTodo, SubmissionAssignment, SystemErrorLog, Tenant
from app.schemas.submission import SubmissionAssignmentCreate, SubmissionLinkCreate
from app.services.submission_link_service import SubmissionLinkService
from app.services.submission_service import SubmissionService
from tests.factories import grant_tenant_feature, make_event, make_participant, make_tenant

service = SubmissionService()

# Kein Warten ohne Ende (Nachtlauf 2026-11-25): scheiterte ein Assert, solange `first` seine Sperren
# hielt, wartete der zweite Abgleich unbegrenzt - und mit ihm das Schliessen des ThreadPoolExecutor.
# Mit lock_timeout bricht er ab, der Test scheitert statt den ganzen Lauf anzuhalten.
LOCK_TIMEOUT = "30s"


def _session() -> Session:
    session = Session(engine)
    session.execute(text("SELECT set_config('lock_timeout', :value, true)"), {"value": LOCK_TIMEOUT})  # nur diese Transaktion, nicht für die Verbindung im Pool
    return session


def _wait_until_blocked(timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            waiting = probe.scalar(
                text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()")
            )
            if waiting:
                return True
            # pg_stat_activity ist je Transaktion ein fester Schnappschuss: ohne Abschluss sähe die
            # Probe nie eine neu wartende Sitzung und der Test liefe bis zum Timeout.
            probe.commit()
            time.sleep(0.05)
    return False


def test_parallel_submission_todo_syncs_do_not_collide():
    with _session() as setup:
        tenant = make_tenant(setup, "Abgabe parallel")
        anna = make_participant(setup, tenant.id, display_name="Anna Muster")
        event = make_event(setup, tenant.id, title="Badetag")
        event.tag = "lager"
        event.spezial1_ids = [anna.id]
        setup.flush()
        link = SubmissionLinkService().create_link(setup, SubmissionLinkCreate(name="Leiter"), tenant_id=tenant.id)
        created = service.create_assignment(
            setup,
            SubmissionAssignmentCreate(
                title="Berichte", public_slug="berichte-parallel", source_type="events", tag_filter="lager",
                link_ids=[link.id], responsible_participant_source="spezial1_ids",
            ),
            tenant_id=tenant.id,
        )
        setup.commit()
        tenant_id = tenant.id
        assignment_id = setup.scalar(select(SubmissionAssignment.id).where(SubmissionAssignment.public_id == created.id))
        # create_assignment gleicht schon ab: die Pendenz entfernen, damit beide Abgleiche sie anlegen wollen
        setup.execute(delete(ProtocolTodo).where(ProtocolTodo.submission_assignment_id == assignment_id))
        setup.commit()

    def second_request() -> bool:
        with _session() as db:
            return service.sync_todos_if_tracked(db, db.get(SubmissionAssignment, assignment_id))

    try:
        with _session() as first, ThreadPoolExecutor(1) as pool:
            # Erster Request: Abgleich hat die Pendenz angelegt, Transaktion noch offen.
            first_assignment = first.get(SubmissionAssignment, assignment_id)
            original_commit = first.commit
            first.commit = first.flush  # Commit am Ende von sync_submission_todos zurückhalten
            service.sync_submission_todos(first, first_assignment)
            first.commit = original_commit
            future = pool.submit(second_request)
            assert _wait_until_blocked(), "zweiter Abgleich wartet nicht auf den ersten"
            first.commit()
            ok = future.result(timeout=30)

        with _session() as check:
            todos = check.scalar(select(func.count()).select_from(ProtocolTodo).where(
                ProtocolTodo.submission_assignment_id == assignment_id, ProtocolTodo.element_ref.is_not(None),
            ))
            errors = check.scalar(select(func.count()).select_from(SystemErrorLog).where(SystemErrorLog.tenant_id == tenant_id))
        assert ok is True, "zweiter gleichzeitiger Abgleich scheitert"
        assert errors == 0
        assert todos == 1
    finally:
        with _session() as cleanup:
            cleanup.execute(delete(SystemErrorLog).where(SystemErrorLog.tenant_id == tenant_id))
            cleanup.execute(delete(ProtocolTodo).where(ProtocolTodo.tenant_id == tenant_id))
            cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
            cleanup.commit()


def test_tenant_sync_survives_assignment_deleted_by_parallel_request(monkeypatch):
    """Löscht eine andere Anfrage eine Abgabe, während der Abgleich eines Termins die Abgaben des
    Mandanten durchgeht, bleibt der Termin-Request ohne Fehler (vorher ObjectDeletedError → HTTP 500)."""
    with _session() as setup:
        tenant = make_tenant(setup, "Abgabe geloescht")
        ids = []
        for slug in ("a-erste", "b-zweite"):
            created = service.create_assignment(
                setup,
                SubmissionAssignmentCreate(title=slug, public_slug=f"{slug}-geloescht", source_type="events", tag_filter="lager"),
                tenant_id=tenant.id,
            )
            ids.append(setup.scalar(select(SubmissionAssignment.id).where(SubmissionAssignment.public_id == created.id)))
        setup.commit()
        tenant_id = tenant.id
        first_id, second_id = ids

    original = SubmissionService.sync_todos_if_tracked
    deleted = []

    def sync_and_delete_other(self, db, assignment, **kwargs):
        result = original(self, db, assignment, **kwargs)
        if not deleted:  # nach dem ersten Abgleich löscht eine «andere Anfrage» die zweite Abgabe
            with _session() as other:
                other.execute(delete(SubmissionAssignment).where(SubmissionAssignment.id == second_id))
                other.commit()
            deleted.append(second_id)
            db.commit()  # wie der Abgleich einer Abgabe mit Pendenzen: danach sind die übrigen Abgaben verfallen
        return result

    monkeypatch.setattr(SubmissionService, "sync_todos_if_tracked", sync_and_delete_other)
    try:
        with _session() as db:
            grant_tenant_feature(db, tenant_id, "abgabebox").access = "full"
            db.commit()
            service.sync_todos_for_tenant(db, tenant_id=tenant_id)  # darf nicht werfen
        assert deleted
    finally:
        with _session() as cleanup:
            cleanup.execute(delete(SystemErrorLog).where(SystemErrorLog.tenant_id == tenant_id))
            cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
            cleanup.commit()
