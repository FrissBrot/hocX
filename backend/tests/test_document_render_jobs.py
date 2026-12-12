"""PDF-Export als Auftrag (Concurrency-Audit Paket 10, Migration 0150): Anlegen, faire Vergabe,
ein laufender Auftrag je Protokoll, Zugriff nur auf eigene Aufträge, Auto-PDF nach dem
Abschliessen, Wiederholung bei vorübergehenden Renderfehlern."""

import asyncio
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.api.routes import documents as routes
from app.api.routes import protocols as protocol_routes
from app.documents.renderer import DocumentRenderError
from app.documents.service import DocumentRequest
from app.models.document_entities import DocumentRenderJob
from app.schemas.protocol import ProtocolUpdate
from app.services import document_render_jobs
from tests.factories import make_app_user, make_current_user, make_protocol, make_template, make_tenant


@pytest.fixture(autouse=True)
def _system_templates(db):
    """Systemvorlagen wie beim App-Start (wie tests/documents/conftest.py) - sonst hing der Test
    davon ab, dass ein früherer Test sie dauerhaft gespeichert hatte."""
    from app.documents.system_templates import sync_system_templates

    sync_system_templates(db)
    db.flush()


def _world(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    account = make_app_user(db, email=f"writer-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="writer")
    user = make_current_user(tenant.id, role="writer", user_id=account.id)
    return tenant, protocol, user


def _job(db, tenant_id, protocol_id=None, status="queued"):
    job = DocumentRenderJob(tenant_id=tenant_id, protocol_id=protocol_id, request_json={"n": uuid.uuid4().hex}, status=status)
    db.add(job)
    db.flush()
    return job


def test_render_route_enqueues_and_double_click_reuses_the_job(db):
    _tenant, protocol, user = _world(db)
    body = DocumentRequest(protocol_id=protocol.public_id)
    first = asyncio.run(routes.render_document(body, db=db, user=user))
    second = asyncio.run(routes.render_document(body, db=db, user=user))
    assert first.status == "queued"
    assert first.id == second.id


def test_render_route_rejects_foreign_protocol_immediately(db):
    _tenant, protocol, _user = _world(db)
    _other_tenant, _other_protocol, other_user = _world(db)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(routes.render_document(DocumentRequest(protocol_id=protocol.public_id), db=db, user=other_user))
    assert excinfo.value.status_code == 404
    assert db.scalar(text("SELECT count(*) FROM document_render_job WHERE tenant_id = :t"), {"t": other_user.current_tenant_id}) == 0


def test_job_status_is_only_visible_to_its_requester(db):
    tenant, protocol, user = _world(db)
    job = asyncio.run(routes.render_document(DocumentRequest(protocol_id=protocol.public_id), db=db, user=user))
    colleague = make_current_user(tenant.id, role="writer", user_id=make_app_user(db, email=f"c-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="writer").id)
    with pytest.raises(HTTPException) as excinfo:
        routes.get_render_job(job.id, db=db, user=colleague)
    assert excinfo.value.status_code == 404
    assert routes.get_render_job(job.id, db=db, user=user).status == "queued"


def test_claim_prefers_idle_tenants_and_never_runs_a_protocol_twice(db):
    db.execute(text("UPDATE document_render_job SET status = 'done' WHERE status IN ('queued', 'running')"))
    busy_tenant, busy_protocol, _ = _world(db)
    idle_tenant, idle_protocol, _ = _world(db)
    _job(db, busy_tenant.id, busy_protocol.id, status="running")
    same_protocol = _job(db, busy_tenant.id, busy_protocol.id)          # ältester, aber Protokoll läuft schon
    other_busy = _job(db, busy_tenant.id)                                # Mandant hat schon einen laufenden
    idle = _job(db, idle_tenant.id, idle_protocol.id)                    # jüngster, Mandant frei
    assert document_render_jobs.claim_next(db) == idle.id
    assert document_render_jobs.claim_next(db) == other_busy.id
    assert document_render_jobs.claim_next(db) is None                    # nur noch das laufende Protokoll
    assert db.get(DocumentRenderJob, same_protocol.id).status == "queued"


def test_busy_renderer_puts_the_job_back_into_the_queue(db, monkeypatch):
    _tenant, protocol, user = _world(db)
    job = asyncio.run(routes.render_document(DocumentRequest(protocol_id=protocol.public_id), db=db, user=user))

    async def busy(*args, **kwargs):
        raise DocumentRenderError("error.busy")

    monkeypatch.setattr("app.documents.service.render", busy)
    db.execute(text("UPDATE document_render_job SET status = 'running', attempts = 1 WHERE id = :id"), {"id": job.id})
    asyncio.run(document_render_jobs.run_job(job.id, db=db))
    assert db.get(DocumentRenderJob, job.id).status == "queued"

    db.execute(text("UPDATE document_render_job SET status = 'running', attempts = :n WHERE id = :id"), {"id": job.id, "n": document_render_jobs.MAX_ATTEMPTS})
    asyncio.run(document_render_jobs.run_job(job.id, db=db))
    refreshed = routes.get_render_job(job.id, db=db, user=user)
    assert refreshed.status == "failed" and refreshed.error_status == 503


def test_closing_a_protocol_queues_its_pdf(db):
    tenant, protocol, user = _world(db)
    protocol_routes.patch_protocol(protocol.public_id, ProtocolUpdate(status="abgeschlossen"), db=db, user=user)
    queued = db.scalar(text("SELECT count(*) FROM document_render_job WHERE protocol_id = :p AND requested_by IS NULL"), {"p": protocol.id})
    assert queued == 1


def test_jobs_of_blocked_accounts_are_not_rendered(db):
    """Security-Review Paket 10: ein nach dem Anlegen gesperrtes Konto rendert nicht mehr."""
    from app.models import AppUser

    _tenant, protocol, user = _world(db)
    job = asyncio.run(routes.render_document(DocumentRequest(protocol_id=protocol.public_id), db=db, user=user))
    db.get(AppUser, user.user_id).login_enabled = False
    db.flush()
    asyncio.run(document_render_jobs.run_job(job.id, db=db))
    stored = db.get(DocumentRenderJob, job.id)
    assert stored.status == "failed" and stored.error_status == 403 and stored.export_id is None


def test_finished_jobs_are_removed_by_retention(db):
    from app.services import retention_service

    assert any(rule.table == "document_render_job" for rule in retention_service.RULES)


def test_closed_protocol_with_final_pdf_is_done_immediately_without_worker(db):
    """«PDF öffnen» bei einem abgeschlossenen Protokoll: das finale PDF kommt in derselben Antwort
    (status done), kein Auftrag für den job-worker - vorher sah man bei jedem Öffnen die Ladeseite."""
    from app.documents.permissions import FULL_VIEW
    from app.services.protocol_service import ProtocolService
    from tests.test_closed_protocol_pdf_stable import _pdf

    tenant, protocol, user = _world(db)
    protocol.title = "Sitzung"  # finale PDFs tragen einen Titel im Register (_reuse_closed_export)
    ProtocolService().update_protocol(db, protocol.id, ProtocolUpdate(status="abgeschlossen"))
    # Nutzerentscheid 1.12.2: abgeschlossene Protokolle in der vollen Sicht für alle Leser
    final = _pdf(db, protocol, "abgeschlossen", view=FULL_VIEW)
    db.commit()

    job = asyncio.run(routes.render_document(DocumentRequest(protocol_id=protocol.public_id, document_type="protocol"), db=db, user=user))
    assert job.status == "done"
    assert job.export is not None and job.export.id == final.public_id
    assert db.scalar(text("SELECT count(*) FROM document_render_job WHERE tenant_id = :t AND status = 'queued'"), {"t": tenant.id}) == 0
    assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action = 'document.render' AND tenant_id = :t"), {"t": tenant.id}) == 1

    # Ein Konto ohne volle Rechte bekommt bei einem abgeschlossenen Protokoll dasselbe finale PDF
    # (Nutzerentscheid 1.12.2), ebenfalls sofort
    colleague = make_current_user(tenant.id, role="writer", user_id=make_app_user(db, email=f"o-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="writer").id)
    other = asyncio.run(routes.render_document(DocumentRequest(protocol_id=protocol.public_id, document_type="protocol"), db=db, user=colleague))
    assert other.status == "done" and other.export is not None and other.export.id == final.public_id

    # Ausdrücklich andere Sprache: neues PDF über den Worker
    french = asyncio.run(routes.render_document(DocumentRequest(protocol_id=protocol.public_id, document_type="protocol", language="fr"), db=db, user=user))
    assert french.status == "queued"


def test_late_result_of_a_recovered_job_does_not_overwrite_the_new_attempt(db):
    """F-147: ein als hängend zurückgestellter und neu gezogener Auftrag nimmt kein Ergebnis des alten Laufs an."""
    tenant, protocol, _user = _world(db)
    job = _job(db, tenant.id, protocol.id, status="running")
    db.execute(text("UPDATE document_render_job SET attempts = 2 WHERE id = :id"), {"id": job.id})

    assert document_render_jobs._finish(db, job.id, attempt=1, status="done", rollback=False) is False
    db.expire_all()
    assert db.get(DocumentRenderJob, job.id).status == "running"

    assert document_render_jobs._finish(db, job.id, attempt=2, status="done", rollback=False) is True
    db.expire_all()
    assert db.get(DocumentRenderJob, job.id).status == "done"
    # abgeschlossen bleibt abgeschlossen
    assert document_render_jobs._finish(db, job.id, attempt=2, status="failed", rollback=False) is False
