"""Nutzerentscheid 9.12.2026 (Sammelpendenz-Folge): fremde Exporte je Inhalt prüfen.

#281 verlangte für jeden fremden Export ohne Protokollbezug (und für die gemeinsame «volle»
PDF-Sicht) pauschal «Alle Pendenzen sehen» (todos.read_all) - damit öffneten nur noch Admins
fremde Exporte. Neu verlangt nur ein Export, der Pendenzen ohne Protokoll enthält (Datenrecht
«todos», ab access_version 3), dieses Recht; alle übrigen Exporte sind für alle offen, die den
übrigen Inhalt lesen dürfen. Altbestand ohne Protokollbezug (vor 1.14 nicht markiert) verlangt es
weiterhin. Fremde Mandanten sehen nie etwas."""
from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from app.api.routes.documents import list_document_exports
from app.documents import service
from app.documents.permissions import EXPORT_ACCESS_VERSION
from app.documents.service import DocumentRequest
from app.models import DocumentExport
from app.services.access_service import AccessService
from tests.factories import (
    make_current_user,
    make_finance_account,
    make_participant,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
    system_role_permissions,
)

access = AccessService()
# Alle Rechte ausser «Alle Pendenzen sehen»: Personen-, Kontakt-, Finanz- und Dateirechte vollständig
NO_READ_ALL = system_role_permissions("admin") - {"todos.read_all"}


@pytest.fixture
def club(db):
    tenant = make_tenant(db, "Pendenzen-Export")
    people = {name: make_participant(db, tenant.id, name) for name in ("Admin", "Ohne", "Mit", "Fremd")}
    make_finance_account(db, tenant.id)
    db.flush()
    other = make_tenant(db, "Anderer Verein")
    outsider = make_participant(db, other.id, "Aussen")
    db.flush()
    users = {
        "admin": make_current_user(tenant.id, role="admin", user_id=people["Admin"].id),
        "ohne": make_current_user(tenant.id, user_id=people["Ohne"].id, permissions=NO_READ_ALL),
        "mit": make_current_user(tenant.id, user_id=people["Mit"].id, permissions=NO_READ_ALL | {"todos.read_all"}),
        "ohne2": make_current_user(tenant.id, user_id=people["Fremd"].id, permissions=NO_READ_ALL),
        # Konto eines anderen Mandanten mit allen Rechten
        "fremd": make_current_user(other.id, role="admin", user_id=outsider.id),
    }
    return tenant, users


def _export(db, tenant, user, document_type: str) -> DocumentExport:
    return asyncio.run(service.render(db, user, tenant.id, DocumentRequest(document_type=document_type))).export


def _can_download(db, user, export: DocumentExport) -> bool:
    try:
        access.ensure_can_read_stored_file(db, user, export.stored_file_id)
    except HTTPException as exc:
        assert exc.status_code == 404  # wie unbekannt, kein Existenz-Orakel
        return False
    return True


def _listed(db, user) -> set:
    rows = list_document_exports(protocol_id=None, document_type=None, limit=100, offset=0, db=db, user=user)
    return {row.id for row in rows}


def _visible(db, user, export) -> bool:
    downloadable = _can_download(db, user, export)
    assert downloadable is (export.public_id in _listed(db, user))  # Liste und Download gleich
    return downloadable


def _standalone_todo(db, tenant, task="Ohne Protokoll"):
    return make_protocol_todo(db, None, task=task, tenant_id=tenant.id)


def _protocol_todo(db, tenant, task="Aus Protokoll"):
    template = make_template(db, tenant.id, "Vorstand")
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, {}, element_type_code="todo")
    return make_protocol_todo(db, block.id, task=task)


def test_export_without_todos_is_open_to_everyone_with_the_other_rights(db, club):
    tenant, users = club
    _standalone_todo(db, tenant)  # es gibt Pendenzen ohne Protokoll, der Export enthält aber keine
    export = _export(db, tenant, users["admin"], "events")
    assert "todos" not in export.options_json["access"]
    assert export.options_json["access_version"] == EXPORT_ACCESS_VERSION
    assert export.options_json["view"] == service.FULL_VIEW
    assert _visible(db, users["ohne"], export)
    assert _visible(db, users["mit"], export)
    assert not _visible(db, users["fremd"], export)


def test_export_with_standalone_todos_needs_read_all(db, club):
    tenant, users = club
    _standalone_todo(db, tenant)
    export = _export(db, tenant, users["admin"], "todos")
    assert "todos" in export.options_json["access"]
    assert not _visible(db, users["ohne"], export)
    assert _visible(db, users["mit"], export)
    assert _visible(db, users["admin"], export)
    assert not _visible(db, users["fremd"], export)


def test_todo_export_with_only_protocol_todos_is_not_marked(db, club):
    tenant, users = club
    _protocol_todo(db, tenant)
    export = _export(db, tenant, users["admin"], "todos")
    assert "todos" not in export.options_json["access"]
    assert _visible(db, users["ohne"], export)
    assert not _visible(db, users["fremd"], export)


def test_export_without_read_all_is_refused_when_todos_are_missing(db, club):
    """1.14 (alles oder nichts): fehlen dem Exportierenden Pendenzen (fremde Pendenz ohne Protokoll),
    entsteht kein eingeschränktes Dokument, sondern 403 mit «Alle Pendenzen sehen». Wer alle sieht,
    exportiert; Fremde lesen das Ergebnis nur mit demselben Recht."""
    from app.documents.context import DocumentAccessMissing

    tenant, users = club
    _standalone_todo(db, tenant)
    own = _standalone_todo(db, tenant, task="Eigene")
    own.assigned_participant_id = users["ohne"].user_id
    db.flush()
    with pytest.raises(DocumentAccessMissing) as missing:
        _export(db, tenant, users["ohne"], "todos")
    assert "todos" in {entry.tag for entry in missing.value.missing}
    export = _export(db, tenant, users["mit"], "todos")
    assert "todos" in export.options_json["access"] and "restricted" not in export.options_json
    assert _visible(db, users["mit"], export)
    assert not _visible(db, users["ohne"], export)


def test_legacy_export_without_protocol_needs_read_all(db, club):
    """Vor access_version 3 waren Pendenzen ohne Protokoll nicht markiert."""
    tenant, users = club
    export = _export(db, tenant, users["admin"], "events")
    export.options_json = {**export.options_json, "access_version": 2}
    db.flush()
    assert not _visible(db, users["ohne"], export)
    assert _visible(db, users["mit"], export)
    assert not _visible(db, users["fremd"], export)


def test_export_completeness_ignores_read_all_but_the_dialog_names_it(db, club):
    _tenant, users = club
    assert service.exports_are_complete(db, users["ohne"])
    assert service.missing_export_permissions(db, users["ohne"]) == ["todos.read_all"]
    assert service.missing_export_permissions(db, users["mit"]) == []
