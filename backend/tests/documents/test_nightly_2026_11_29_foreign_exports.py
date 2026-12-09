"""Nachtlauf 2026-11-29 (dokumente/datenschutz): fremde Exporte ohne Protokollbezug.

Beim Erzeugen filtert die Dokument-Engine nach den Rechten des Exportierenden (Mitgliederdaten,
Finanzen, Bussen anderer Personen). Das fertige PDF lag danach aber im gemeinsamen Exportverlauf
(``GET /documents/exports``) und war über ``/stored-files/{id}/content`` für jedes Konto mit
``meetings.read_drafts`` oder ``files.read`` abrufbar - auch ohne die Rechte, die der Inhalt
verlangt: die Standardrolle «Kasse» (keine Teilnehmerrechte) lud so die Mitgliederliste mit allen
E-Mail-Adressen, eine Rolle mit ``files.read`` ohne Finanzrecht den Kassenbericht. Für PDFs von
Protokollen gilt die Sicht des Exportierenden bereits (``protocol_export_view_allows``)."""
from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from app.api.routes.documents import list_document_exports
from app.documents import service
from app.documents.service import DocumentRequest
from app.models import DocumentExport
from app.services.access_service import AccessService
from tests.factories import make_current_user, make_finance_account, make_participant, make_tenant, system_role_permissions

# Vollständige Exporte brauchen seit 1.14 auch «Alle Pendenzen sehen» (nur Admin hat es von sich aus)
READ_ALL = frozenset({"todos.read_all"})

access = AccessService()


@pytest.fixture
def club(db):
    tenant = make_tenant(db, "Exportverlauf")
    people = {name: make_participant(db, tenant.id, name) for name in ("Admin", "Kasse", "Bearbeitung", "Ablage", "Protokoll")}
    people["Admin"].email = "admin@example.ch"
    make_finance_account(db, tenant.id)
    db.flush()
    users = {
        "admin": make_current_user(tenant.id, role="admin", user_id=people["Admin"].id),
        "kassier": make_current_user(tenant.id, user_id=people["Kasse"].id, permissions=system_role_permissions("kassier") | READ_ALL),
        "writer": make_current_user(tenant.id, user_id=people["Bearbeitung"].id, permissions=system_role_permissions("writer") | READ_ALL),
        # Eigene Rollen: Ablage lesen ohne Finanz-/Personenrechte; Protokollführung ohne Finanzen
        "files": make_current_user(tenant.id, user_id=people["Ablage"].id, permissions=frozenset({"meetings.read", "files.read"})),
        "minutes": make_current_user(
            tenant.id, user_id=people["Protokoll"].id,
            permissions=frozenset({"meetings.read", "meetings.read_drafts", "meetings.edit", "participants.read", "participants.contacts", "reports.personal"}) | READ_ALL,
        ),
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


def test_member_list_export_is_not_shared_with_roles_without_personal_data(db, club):
    tenant, users = club
    export = _export(db, tenant, users["admin"], "members")
    # Protokollführung: Kontaktrecht, aber keine Rollenverwaltung - die Standard-Mitgliederliste
    # enthält die Spalte «Rolle» (Review 9b725771: Marke «roles» wie sees_roles beim Erzeugen)
    for name in ("kassier", "files", "minutes"):
        assert not _can_download(db, users[name], export), name
        assert export.public_id not in _listed(db, users[name]), name
    # Gleiche Datenrechte: der gemeinsame Verlauf bleibt
    for name in ("admin", "writer"):
        assert _can_download(db, users[name], export), name
        assert export.public_id in _listed(db, users[name]), name
    assert (export.options_json or {}).get("access") == ["contacts", "roles", "writer"]


def test_finance_export_is_not_shared_with_roles_without_finance_permission(db, club):
    tenant, users = club
    export = _export(db, tenant, users["admin"], "finance")
    for name in ("files", "minutes"):
        assert not _can_download(db, users[name], export), name
        assert export.public_id not in _listed(db, users[name]), name
    for name in ("admin", "kassier", "writer"):
        assert _can_download(db, users[name], export), name
        assert export.public_id in _listed(db, users[name]), name
    assert "finance" in (export.options_json or {}).get("access")


def test_full_export_is_not_shared_with_an_incomplete_view(db, club):
    """Ohne reports.personal enthält der eigene Export nur die eigenen Bussen/die eigene Zeile -
    der vollständige Export einer anderen Person ist dann nicht abrufbar (wie bei Protokoll-PDFs)."""
    tenant, users = club
    export = _export(db, tenant, users["admin"], "events")
    assert not _can_download(db, users["files"], export)
    assert export.public_id not in _listed(db, users["files"])
    # Kasse (reports.personal): eigene Exporte wären vollständig, die Terminliste bleibt gemeinsam
    assert _can_download(db, users["kassier"], export)
    assert export.public_id in _listed(db, users["kassier"])
    assert (export.options_json or {}).get("access") == []


def test_own_export_stays_available_and_legacy_exports_need_all_data_permissions(db, club):
    tenant, users = club
    own = _export(db, tenant, users["files"], "events")
    assert _can_download(db, users["files"], own)
    assert own.public_id in _listed(db, users["files"])

    # Altbestand ohne gespeicherte Datenrechte: nur wer alle Datenrechte hat (oder selbst exportierte)
    legacy = _export(db, tenant, users["admin"], "events")
    legacy.options_json = {key: value for key, value in legacy.options_json.items() if key != "access"}
    db.flush()
    assert not _can_download(db, users["kassier"], legacy)
    assert legacy.public_id not in _listed(db, users["kassier"])
    assert _can_download(db, users["writer"], legacy) and legacy.public_id in _listed(db, users["writer"])
    assert _can_download(db, users["admin"], legacy) and legacy.public_id in _listed(db, users["admin"])
