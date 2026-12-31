"""Nebenläufigkeit: Komponente löschen, während ein Entwurf sie einbindet.

``delete_component`` prüft «nicht verwendet» per Zählung über die gespeicherten Revisionen. Ein
parallel gespeicherter, noch nicht festgeschriebener Entwurf mit ``component_ref`` ist dafür
unsichtbar: beide Anfragen gelingen, der Entwurf verweist danach auf eine gelöschte Komponente
(Dokument zeigt «Komponente nicht gefunden»). Erwartet: das Löschen wartet auf den Entwurf und
wird danach als «in Verwendung» abgelehnt.

Ohne ``db``-Fixture: zwei echte, festgeschriebene Transaktionen.
"""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.db import engine
from app.documents import template_service
from app.documents.layout import parse_content
from app.models import DocumentComponent, DocumentTemplate, DocumentTemplateRevision, Tenant
from tests.factories import make_tenant


def _content_with_ref(component_id: uuid.UUID):
    return parse_content({"body": [{"type": "component_ref", "component_id": str(component_id)}]})


def test_component_delete_does_not_orphan_a_concurrent_draft_reference():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Komponente parallel")
        template, _revision = template_service.create_template(setup, tenant.id, name="Vorlage", document_type="protocol")
        component = template_service.save_component(
            setup, tenant.id, component=None, name="Fusszeile", node={"type": "spacer"}
        )
        setup.commit()
        tenant_id, template_id, component_id, component_public = tenant.id, template.id, component.id, component.public_id

    def delete_in_other_request() -> str:
        with Session(engine) as db:
            try:
                template_service.delete_component(db, db.get(DocumentComponent, component_id))
                db.commit()
                return "deleted"
            except template_service.TemplateStateError:
                db.rollback()
                return "refused"

    try:
        with Session(engine) as editor, ThreadPoolExecutor(1) as pool:
            template = editor.get(DocumentTemplate, template_id)
            template_service.save_draft(
                editor, template, _content_with_ref(component_public), expected_lock_version=None, user_id=None
            )
            future = pool.submit(delete_in_other_request)
            try:
                future.result(timeout=1.5)  # ohne Sperre ist das Löschen sofort durch
            except FutureTimeout:
                pass
            editor.commit()
            future.result(timeout=30)

        with Session(engine) as check:
            referenced = check.scalar(
                select(DocumentTemplateRevision.id).where(DocumentTemplateRevision.template_id == template_id)
            )
            assert referenced is not None
            still_there = check.get(DocumentComponent, component_id) is not None
            assert still_there, "Entwurf verweist auf eine gelöschte Komponente"
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
            cleanup.commit()
