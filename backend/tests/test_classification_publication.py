"""Veröffentlichen - Kanal ``public`` und CMS-Schnittstelle (hocX 1.16, Paket K9).

- Kanal ``public``: nur Stufe 0 UND veröffentlicht (``Clearance``, ``public_clause``,
  ``public_stored_file_clause``); Arten ohne Veröffentlichung nie.
- Veröffentlichen: Bearbeiten-Recht + sharing.public, Senken nach der einen Regel (Begründung, MFA,
  Step-up), Mindeststufe/Zusammenhang verhindern es, Audit.
- Zurückziehen leert ``published_at``; Hochstufen zieht immer zurück (Trigger).
- Inventar: jede Veröffentlichungs-Route nutzt ``services/publication.py``; ein Ausgang im Kanal
  ``public`` muss «veröffentlicht» prüfen.
"""
from __future__ import annotations

import dataclasses
import inspect
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import classification as classification_routes
from app.api.routes import events as event_routes
from app.api.routes import files as files_routes
from app.api.routes import submission_assignments as submission_routes
from app.core.permissions import P
from app.models import Event, Template
from app.models.entities import ProtocolImage, StoredFile
from app.public_links import Provider, register
from app.schemas.classification import PublicationRequest
from app.services import content_access, publication
from app.services.content_access import Clearance, public_clause, public_stored_file_clause
from tests.factories import (
    make_app_user,
    make_current_user,
    make_event,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)
from tests.test_share_link_routes import _isolated_storage_root, _make_file  # noqa: F401 - Fixture

PUBLIC, INTERNAL, CONFIDENTIAL = 0, 1, 2


def _writer(db, tenant_id: int, **changes):
    # Rolle in der DB mit sharing.public: Hinweise der Kategorie «Veröffentlichen» erreichen das Konto
    account = make_app_user(db, f"pub-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant_id, role_code="admin")
    user = make_current_user(tenant_id, "writer", user_id=account.id)
    # Veröffentlichen verlangt eine Sitzung mit MFA-Nachweis
    return dataclasses.replace(user, mfa_verified=True, **changes)


def _actions(db, entity_type: str) -> list[str]:
    return [row.action for row in db.execute(text(
        "SELECT action FROM audit_log WHERE entity_type = :t ORDER BY id"), {"t": entity_type})]


# ── Kanal public ───────────────────────────────────────────────────────────────


class _Obj:
    tenant_id = 7
    classification = 0
    classification_min = 0
    published_at = None


def test_public_channel_needs_level_zero_and_publication():
    clearance = Clearance.public(7)
    assert not clearance.can_see(PUBLIC, tenant_id=7)
    assert clearance.can_see(PUBLIC, tenant_id=7, published=True)
    assert not clearance.can_see(INTERNAL, tenant_id=7, published=True)
    obj = _Obj()
    assert not clearance.can_see_object(obj)
    obj.published_at = datetime.now(UTC)
    assert clearance.can_see_object(obj)
    obj.tenant_id = 8
    assert not clearance.can_see_object(obj)
    # Andere Kanäle unverändert: «veröffentlicht» spielt dort keine Rolle
    assert Clearance.share(7).can_see(INTERNAL, tenant_id=7)


def test_public_clause_hides_unpublished_and_kinds_without_publication(db):
    tenant = make_tenant(db, "Öffentlich K9")
    shown = make_event(db, tenant.id, "Sommerfest")
    hidden = make_event(db, tenant.id, "Nur intern")
    shown.classification, hidden.classification = PUBLIC, PUBLIC
    shown.published_at = datetime.now(UTC)
    db.flush()
    ids = set(db.scalars(select(Event.id).where(public_clause(Event, tenant.id))))
    assert shown.id in ids and hidden.id not in ids
    # Fremder Mandant: nie
    assert not set(db.scalars(select(Event.id).where(public_clause(Event, make_tenant(db, "Fremd K9").id))))
    # Vorlagen haben keine Veröffentlichung: der Kanal zeigt sie nie
    make_template(db, tenant.id)
    assert not list(db.scalars(select(Template.id).where(public_clause(Template, tenant.id))))


def test_raising_the_level_always_withdraws(db):
    tenant = make_tenant(db, "Trigger K9")
    event = make_event(db, tenant.id, "Fest")
    event.classification = PUBLIC
    event.published_at = datetime.now(UTC)
    db.flush()
    db.execute(text("UPDATE event SET classification_min = 1 WHERE id = :id"), {"id": event.id})
    db.execute(text("UPDATE event SET classification_min = 0 WHERE id = :id"), {"id": event.id})
    db.refresh(event)
    # Senken veröffentlicht nie still wieder
    assert event.published_at is None and event.published_by is None
    # Auch direkt geschrieben: über Stufe 0 bleibt nichts veröffentlicht
    db.execute(text("UPDATE event SET published_at = now() WHERE id = :id"), {"id": event.id})
    db.execute(text("UPDATE event SET classification = 1 WHERE id = :id"), {"id": event.id})
    db.refresh(event)
    assert event.published_at is None


# ── Veröffentlichen / Zurückziehen ───────────────────────────────────────────────


def test_publish_event_lowers_with_the_one_rule_and_withdraw_keeps_the_level(db):
    tenant = make_tenant(db, "Termin K9")
    event = make_event(db, tenant.id, "Sommerfest")
    writer = _writer(db, tenant.id)
    with pytest.raises(HTTPException) as no_reason:
        event_routes.publish_event(event.public_id, PublicationRequest(), db=db, user=writer)
    assert no_reason.value.status_code == 422  # intern -> öffentlich ist ein Herabstufen
    without_mfa = dataclasses.replace(writer, mfa_verified=False)
    with pytest.raises(HTTPException) as no_mfa:
        event_routes.publish_event(event.public_id, PublicationRequest(reason="Für die Website"), db=db, user=without_mfa)
    assert no_mfa.value.detail["code"] == "classification_mfa_required"
    stale = dataclasses.replace(writer, auth_time=datetime.now(UTC) - timedelta(days=1))
    with pytest.raises(HTTPException) as step_up:
        event_routes.publish_event(event.public_id, PublicationRequest(reason="Für die Website"), db=db, user=stale)
    assert step_up.value.detail["code"] == "step_up_required"

    result = event_routes.publish_event(event.public_id, PublicationRequest(reason="Für die Website"), db=db, user=writer)
    assert result.published and result.classification == PUBLIC
    db.refresh(event)
    assert event.published_by == writer.user_id
    assert Clearance.public(tenant.id).can_see_object(event)

    withdrawn = event_routes.withdraw_event(event.public_id, db=db, user=writer)
    assert not withdrawn.published and withdrawn.classification == PUBLIC
    assert not Clearance.public(tenant.id).can_see_object(event)
    actions = _actions(db, "event")
    assert "event.published" in actions and "event.unpublished" in actions


def test_publish_needs_sharing_public_and_hides_foreign_objects(db):
    tenant = make_tenant(db, "Rechte K9")
    event = make_event(db, tenant.id, "Fest")
    writer = _writer(db, tenant.id)
    no_sharing = dataclasses.replace(writer, permissions=writer.permissions - {P.SHARING_PUBLIC})
    with pytest.raises(HTTPException) as denied:
        event_routes.publish_event(event.public_id, PublicationRequest(reason="Website"), db=db, user=no_sharing)
    assert denied.value.status_code == 403
    other = make_tenant(db, "Fremd K9 Rechte")
    foreign = _writer(db, other.id)
    with pytest.raises(HTTPException) as unknown:
        event_routes.publish_event(event.public_id, PublicationRequest(reason="Website"), db=db, user=foreign)
    assert unknown.value.status_code == 404
    with pytest.raises(HTTPException) as unknown_withdraw:
        event_routes.withdraw_event(event.public_id, db=db, user=foreign)
    assert unknown_withdraw.value.status_code == 404


def test_content_minimum_blocks_publication(db):
    tenant = make_tenant(db, "Inhalt K9")
    event = make_event(db, tenant.id, "Personalgespräch")
    event.classification_min = INTERNAL
    db.flush()
    with pytest.raises(HTTPException) as blocked:
        event_routes.publish_event(event.public_id, PublicationRequest(reason="Website"), db=db, user=_writer(db, tenant.id))
    assert blocked.value.status_code == 409 and blocked.value.detail["code"] == "publication_blocked_by_content"


def test_protocol_publication_and_final_protocols_keep_their_level(db):
    from app.models import Protocol

    tenant = make_tenant(db, "Protokoll K9")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    writer = _writer(db, tenant.id)
    result = classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Jahresbericht"), db=db, user=writer)
    assert result.published
    # Offen: der Kanal public zeigt es noch nicht (Mindeststufe kommt erst mit dem Abschluss)
    assert not Clearance.public(tenant.id).can_see_object(protocol)
    assert protocol.id not in set(db.scalars(select(Protocol.id).where(public_clause(Protocol, tenant.id))))
    protocol.status = "abgeschlossen"
    db.flush()
    assert Clearance.public(tenant.id).can_see_object(protocol)
    assert protocol.id in set(db.scalars(select(Protocol.id).where(public_clause(Protocol, tenant.id))))
    classification_routes.withdraw_protocol(protocol.public_id, db=db, user=writer)
    # Abgeschlossen mit Inhaltsstufe über «öffentlich» (beim Abschluss festgehalten): nie
    final = make_protocol(db, tenant.id, template.id, protocol_number="P-2", status="abgeschlossen")
    final.classification_content = CONFIDENTIAL
    db.flush()
    with pytest.raises(HTTPException) as blocked:
        classification_routes.publish_protocol(final.public_id, PublicationRequest(reason="Jahresbericht"), db=db, user=writer)
    assert blocked.value.detail["code"] == "publication_blocked_by_content"
    assert db.scalar(select(Protocol.published_at).where(Protocol.id == final.id)) is None


def test_file_in_an_internal_protocol_cannot_be_published(db, _isolated_storage_root):
    tenant = make_tenant(db, "Datei K9")
    writer = _writer(db, tenant.id)
    free = _make_file(db, tenant.id, "plakat.png")
    result = files_routes.publish_stored_file(free.public_id, PublicationRequest(reason="Plakat"), db=db, user=writer)
    assert result.published
    assert free.id in set(db.scalars(select(StoredFile.id).where(public_stored_file_clause(tenant.id))))

    image = _make_file(db, tenant.id, "sitzung.png")
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="image")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=image.id))
    db.flush()
    with pytest.raises(HTTPException) as context:
        files_routes.publish_stored_file(image.public_id, PublicationRequest(reason="Plakat"), db=db, user=writer)
    assert context.value.status_code in (404, 409)
    assert db.scalar(select(StoredFile.published_at).where(StoredFile.id == image.id)) is None
    # Ein veröffentlichtes Bild verschwindet aus dem Kanal, sobald sein Zusammenhang nicht öffentlich ist
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=free.id, sort_index=1))
    db.flush()
    assert free.id not in set(db.scalars(select(StoredFile.id).where(public_stored_file_clause(tenant.id))))


def test_import_and_clone_never_bring_a_publication():
    from app.services.tenant_clone_service import _copy_row
    from app.services.tenant_transfer_common import build_row

    row = build_row(Event, {"tenant_id": 1, "title": "x", "classification": 0, "published_at": "2026-01-01T00:00:00+00:00", "published_by": 5})
    assert row.published_at is None and row.published_by is None
    source = Event(tenant_id=1, title="x", classification=0, published_at=datetime.now(UTC), published_by=5)
    copy = _copy_row(source)
    assert copy.published_at is None and copy.published_by is None


# ── Inventar ─────────────────────────────────────────────────────────────────────


PUBLICATION_ROUTES = [
    (classification_routes.publish_protocol, "protocol", True),
    (classification_routes.withdraw_protocol, "protocol", False),
    (event_routes.publish_event, "event", True),
    (event_routes.withdraw_event, "event", False),
    (files_routes.publish_stored_file, "file", True),
    (files_routes.withdraw_stored_file, "file", False),
    (files_routes.publish_album, "album", True),
    (files_routes.withdraw_album, "album", False),
    (submission_routes.publish_assignment, "submission_assignment", True),
    (submission_routes.withdraw_assignment, "submission_assignment", False),
]


@pytest.mark.parametrize(("route", "kind", "publishing"), PUBLICATION_ROUTES, ids=[r.__name__ for r, _, _ in PUBLICATION_ROUTES])
def test_every_publication_route_uses_the_one_rule(route, kind, publishing):
    source = inspect.getsource(route)
    if publishing:
        assert f'publication.publish(db, user, "{kind}",' in source
        assert "P.SHARING_PUBLIC" in source
    else:
        assert f'publication.withdraw(db, user, "{kind}",' in source
    assert kind in publication.KINDS


def test_no_other_code_writes_published_columns():
    """published_at/published_by der Inhaltsarten setzt nur services/publication.py (und der Trigger)."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app"
    allowed = {"services/publication.py", "services/tenant_clone_service.py", "services/tenant_transfer_common.py"}
    offenders = []
    for path in root.rglob("*.py"):
        rel = path.relative_to(root).as_posix()
        if rel in allowed:
            continue
        source = path.read_text(encoding="utf-8")
        for needle in (".published_at = ", ".published_by = "):
            if needle in source:
                offenders.append((rel, needle))
    # Bestehende, andere Veröffentlichungen (AVV, Dokumentvorlagen) sind keine Inhaltsarten
    assert {rel for rel, _ in offenders} <= {"services/dpa_service.py", "documents/template_service.py"}, offenders


def test_a_public_channel_exit_must_check_publication():
    for guards in (("app.services.content_access:effective_level",), ()):
        with pytest.raises(ValueError):
            register(Provider(
                kind=f"cms-test-{uuid.uuid4().hex[:6]}", token_columns=(), public_routes=(), collect=lambda db, tenant_id: [],
                channel="public", max_classification=PUBLIC, classification_guards=guards, classification_note="x" * 40,
            ))
    for guard in content_access.PUBLIC_CHANNEL_GUARDS:
        module, _, name = guard.partition(":")
        assert callable(getattr(__import__(module, fromlist=[name]), name))


def test_export_file_follows_the_current_level_of_its_protocol(db, _isolated_storage_root):
    from app.models.entities import DocumentExport

    tenant = make_tenant(db, "Export K9")
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    protocol.classification = PUBLIC
    stored = _make_file(db, tenant.id, "protokoll.pdf")
    stored.classification = PUBLIC
    db.flush()
    db.add(DocumentExport(tenant_id=tenant.id, document_type="protocol", protocol_id=protocol.id, stored_file_id=stored.id, classification=PUBLIC))
    db.flush()
    within = content_access.stored_file_within(PUBLIC, include_own=False)
    assert db.scalar(select(StoredFile.id).where(StoredFile.id == stored.id, within)) == stored.id
    protocol.classification = INTERNAL
    db.flush()
    assert db.scalar(select(StoredFile.id).where(StoredFile.id == stored.id, within)) is None


# ── K9-Zusatz: abgeschlossene Protokolle, Prüfung beim Abschluss ───────────────────


def _closed_protocol(db, name: str):
    from datetime import date

    from app.schemas.protocol import ProtocolUpdate
    from app.services.protocol_service import ProtocolService

    tenant = make_tenant(db, name)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="Z-1", protocol_date=date(2026, 3, 1), status="durchgeführt")
    protocol.title = "Sitzung"
    db.flush()
    ProtocolService().update_protocol(db, protocol.id, ProtocolUpdate(status="abgeschlossen"))
    db.refresh(protocol)
    return tenant, protocol


def test_publishing_a_closed_protocol_needs_the_same_rights_and_queues_a_new_pdf(db, monkeypatch):
    from app.services import document_render_jobs

    queued: list[int] = []
    monkeypatch.setattr(document_render_jobs, "enqueue_protocol_pdf", lambda db, protocol, after_change=False: queued.append((protocol.id, after_change)))
    tenant, protocol = _closed_protocol(db, "Abgeschlossen K9Z")
    writer = _writer(db, tenant.id)
    # Rechte wie in K9: sharing.public, Begründung beim Senken, MFA, Step-up
    no_sharing = dataclasses.replace(writer, permissions=writer.permissions - {P.SHARING_PUBLIC})
    with pytest.raises(HTTPException) as denied:
        classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Website"), db=db, user=no_sharing)
    assert denied.value.status_code == 403
    no_edit = dataclasses.replace(writer, permissions=writer.permissions - {P.MEETINGS_EDIT})
    with pytest.raises(HTTPException) as no_edit_denied:
        classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Website"), db=db, user=no_edit)
    assert no_edit_denied.value.status_code == 403
    with pytest.raises(HTTPException) as no_reason:
        classification_routes.publish_protocol(protocol.public_id, PublicationRequest(), db=db, user=writer)
    assert no_reason.value.status_code == 422
    without_mfa = dataclasses.replace(writer, mfa_verified=False)
    with pytest.raises(HTTPException) as no_mfa:
        classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Website"), db=db, user=without_mfa)
    assert no_mfa.value.detail["code"] == "classification_mfa_required"
    stale = dataclasses.replace(writer, auth_time=datetime.now(UTC) - timedelta(days=1))
    with pytest.raises(HTTPException) as step_up:
        classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Website"), db=db, user=stale)
    assert step_up.value.detail["code"] == "step_up_required"
    assert queued == []

    result = classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Jahresbericht"), db=db, user=writer)
    assert result.published and result.classification == PUBLIC
    assert queued == [(protocol.id, True)]
    assert Clearance.public(tenant.id).can_see_object(protocol)
    assert "protocol.published" in _actions(db, "protocol")
    # Zurückziehen: Stufe bleibt «öffentlich», kein neues PDF nötig (der Vermerk nennt die Stufe)
    withdrawn = classification_routes.withdraw_protocol(protocol.public_id, db=db, user=writer)
    assert not withdrawn.published and withdrawn.classification == PUBLIC
    assert queued == [(protocol.id, True)]
    # Fremde Organisation: 404, nichts veröffentlicht
    with pytest.raises(HTTPException) as foreign:
        classification_routes.publish_protocol(
            protocol.public_id, PublicationRequest(reason="Website"), db=db, user=_writer(db, make_tenant(db, "Fremd K9Z").id))
    assert foreign.value.status_code == 404


def test_closed_protocol_with_a_non_public_image_cannot_be_published(db, monkeypatch, _isolated_storage_root):
    from app.models import Protocol
    from app.services import document_render_jobs

    monkeypatch.setattr(document_render_jobs, "enqueue_protocol_pdf", lambda db, protocol, after_change=False: None)
    tenant, protocol = _closed_protocol(db, "Bild K9Z")
    image = _make_file(db, tenant.id, "vertraulich.png")
    # «intern» folgt seit 1.17 dem Protokoll (wird mitveröffentlicht, test_publication_context.py);
    # ein vertrauliches Bild verhindert das Veröffentlichen weiter
    image.classification = CONFIDENTIAL
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="image")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=image.id))
    db.flush()
    with pytest.raises(HTTPException) as blocked:
        classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Website"), db=db, user=_writer(db, tenant.id))
    assert blocked.value.detail["code"] == "publication_blocked_by_content"
    assert db.scalar(select(Protocol.published_at).where(Protocol.id == protocol.id)) is None


def test_closed_protocol_gets_a_new_public_pdf_and_the_old_one_stays_verifiable(db, monkeypatch, _isolated_storage_root):
    import asyncio
    from pathlib import Path

    from app.documents import service as document_service
    from app.models import DocumentExport, DocumentRegistry
    from app.services import document_render_jobs

    from app.core.config import settings

    monkeypatch.setattr(document_render_jobs, "enqueue_protocol_pdf", lambda db, protocol, after_change=False: None)
    monkeypatch.setattr(settings, "export_root", str(Path(settings.storage_root) / "exports"))
    tenant, protocol = _closed_protocol(db, "Fassung K9Z")
    request = document_service.DocumentRequest(protocol_id=protocol.public_id, document_type="protocol")
    first = asyncio.run(document_service.render(db, None, tenant.id, request)).export
    assert not (first.options_json or {}).get("public_mark")
    # Ohne Veröffentlichung: immer dasselbe finale PDF
    assert asyncio.run(document_service.render(db, None, tenant.id, request)).export.id == first.id

    classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Jahresbericht"), db=db, user=_writer(db, tenant.id))
    prepared = document_service.prepare(db, None, tenant.id, request)
    assert prepared.public_mark
    assert prepared.compiled.data["flags"]["classification"] == "Öffentlich"
    second = asyncio.run(document_service.render(db, None, tenant.id, request)).export
    assert second.id != first.id and second.options_json.get("public_mark") is True
    assert (second.version_major, second.version_minor) == (1, (first.version_minor or 0) + 1)
    # Danach bleibt es bei der neuen Fassung
    assert asyncio.run(document_service.render(db, None, tenant.id, request)).export.id == second.id
    # Die alte Fassung: Export, Register (mit Titel und Hash) und Datei als Version im Verlauf
    db.refresh(first)
    old_entry = db.scalar(select(DocumentRegistry).where(DocumentRegistry.public_id == first.public_id))
    assert old_entry is not None and old_entry.title is not None and old_entry.sha256
    assert first.stored_file_id is not None
    assert db.scalar(select(StoredFile.id).where(StoredFile.id == first.stored_file_id)) is not None
    assert db.scalar(select(DocumentExport.id).where(DocumentExport.id == first.id)) == first.id


def _actor_notice(db, user_id: int):
    from app.models import InboxItem

    return db.scalar(select(InboxItem).where(InboxItem.user_id == user_id, InboxItem.kind == "protocol.unpublished"))


def test_closing_withdraws_a_publication_when_the_content_is_not_public(db):
    """Bestand vor 1.15 (keine automatische Mindeststufe): beim Abschluss den Inhalt neu prüfen."""
    from datetime import date

    from app.models import Protocol
    from app.schemas.protocol import ProtocolUpdate
    from app.services.protocol_service import ProtocolService

    tenant = make_tenant(db, "Bestand K9Z")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="B-1", protocol_date=date(2026, 3, 1), status="vorbereitet")
    protocol.title = "Geheime Sitzung"
    protocol.classification_auto = False
    db.flush()
    writer = _writer(db, tenant.id)
    classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Website"), db=db, user=writer)
    db.refresh(protocol)
    assert protocol.published_at is not None
    # Später kommen Personaldaten (Ein-/Austritte) dazu
    element = make_protocol_element(db, protocol.id)
    make_protocol_element_block(db, element.id, {}, element_type_code="entry_exit")
    db.flush()

    ProtocolService().update_protocol(db, protocol.id, ProtocolUpdate(status="abgeschlossen"), actor_user_id=writer.user_id)
    db.refresh(protocol)
    assert protocol.published_at is None and protocol.published_by is None
    assert not Clearance.public(tenant.id).can_see_object(protocol)
    assert protocol.id not in set(db.scalars(select(Protocol.id).where(public_clause(Protocol, tenant.id))))
    row = db.execute(text(
        "SELECT details_json FROM audit_log WHERE action = 'protocol.unpublished' AND entity_id = :id"), {"id": protocol.id}).one()
    assert row.details_json["reason"] == "content_min_level" and row.details_json["automatic"] is True
    # Hinweis an die Person, die veröffentlicht hat: Inhalt «vertraulich» -> ohne Titel (K7)
    notice = _actor_notice(db, writer.user_id)
    assert notice is not None and notice.title == "" and notice.params.get("confidential") == "yes"
    assert notice.subject_type == "protocol" and notice.subject_ref == str(protocol.public_id)


def test_status_steps_towards_closing_check_every_protocol(db):
    """Eine Regel für alle Protokolle: auch Zwischenschritte (vorbereitet -> durchgeführt) prüfen,
    sauberer Inhalt bleibt veröffentlicht."""
    from datetime import date

    from app.schemas.protocol import ProtocolUpdate
    from app.services.protocol_service import ProtocolService

    tenant = make_tenant(db, "Schritte K9Z")
    template = make_template(db, tenant.id)
    clean = make_protocol(db, tenant.id, template.id, protocol_number="S-1", protocol_date=date(2026, 3, 1), status="vorbereitet")
    risky = make_protocol(db, tenant.id, template.id, protocol_number="S-2", protocol_date=date(2026, 3, 2), status="vorbereitet")
    writer = _writer(db, tenant.id)
    for protocol in (clean, risky):
        classification_routes.publish_protocol(protocol.public_id, PublicationRequest(reason="Website"), db=db, user=writer)
    element = make_protocol_element(db, risky.id)
    make_protocol_element_block(db, element.id, {}, element_type_code="entry_exit")
    db.flush()
    service = ProtocolService()
    for protocol in (clean, risky):
        service.update_protocol(db, protocol.id, ProtocolUpdate(status="durchgeführt"), actor_user_id=writer.user_id)
        db.refresh(protocol)
    assert clean.published_at is not None
    assert risky.published_at is None
    service.update_protocol(db, clean.id, ProtocolUpdate(status="abgeschlossen"), actor_user_id=writer.user_id)
    db.refresh(clean)
    assert clean.published_at is not None and Clearance.public(tenant.id).can_see_object(clean)
    assert _actor_notice(db, writer.user_id).subject_ref == str(risky.public_id)


def test_withdrawal_notice_is_app_only_for_people_with_sharing_public():
    """Die Kategorie «Veröffentlichen» verlangt sharing.public; nur in hocX (keine Mail)."""
    from app.notifications.catalog import CATEGORIES, KINDS

    assert KINDS["protocol.unpublished"].category == "publication" and not KINDS["protocol.unpublished"].mail
    assert CATEGORIES["publication"].permission == "sharing.public"


def test_new_version_after_publishing_does_not_reuse_a_running_job(db):
    from app.models.document_entities import DocumentRenderJob
    from app.services import document_render_jobs

    tenant, protocol = _closed_protocol(db, "Auftrag K9Z")
    request_json = {"protocol_id": str(protocol.public_id), "document_type": "protocol"}
    db.query(DocumentRenderJob).filter(DocumentRenderJob.protocol_id == protocol.id).delete()
    running = DocumentRenderJob(tenant_id=tenant.id, requested_by=None, protocol_id=protocol.id, request_json=request_json, status="running")
    db.add(running)
    db.flush()
    document_render_jobs.enqueue_protocol_pdf(db, protocol=protocol)
    assert db.query(DocumentRenderJob).filter(DocumentRenderJob.protocol_id == protocol.id).count() == 1
    document_render_jobs.enqueue_protocol_pdf(db, protocol=protocol, after_change=True)
    jobs = db.query(DocumentRenderJob).filter(DocumentRenderJob.protocol_id == protocol.id).all()
    assert len(jobs) == 2 and {job.status for job in jobs} == {"running", "queued"}
