"""Regression tests for HOCH findings from the 2026-08-16 audit."""
import pytest

from app.models import Protocol
from tests.factories import (
    make_event,
    make_participant,
    make_protocol,
    make_tenant,
    make_template,
)


# --- S5: Exporte akzeptierten Layout-Vorlagen fremder Mandanten -------------------------
#
# Früher konnte template_id (Dokumentvorlage) eines fremden Mandanten das Layout liefern.
# Im Document Studio gilt das für Vorlagen und Brand-Profile: eine fremde ID ergibt «nicht
# gefunden», weder Vorschau noch Export verwenden fremde Vorlagen, Brand-Profile oder deren
# Logos/Schriften.


def _foreign_brand(db, tenant_id: int):
    from app.documents import brand_service

    return brand_service.create_brand(db, tenant_id, name="Fremd")


def test_document_preview_rejects_style_from_foreign_tenant(db):
    import asyncio

    from app.documents.context import DocumentNotFoundError
    from app.documents.service import DocumentRequest, preview

    tenant_a = make_tenant(db, "Tenant A (S5)")
    tenant_b = make_tenant(db, "Tenant B (S5)")
    protocol_a = make_protocol(db, tenant_a.id, make_template(db, tenant_a.id).id)
    brand_b = _foreign_brand(db, tenant_b.id)

    with pytest.raises(DocumentNotFoundError):
        asyncio.run(preview(db, None, tenant_a.id, DocumentRequest(protocol_id=protocol_a.public_id, brand_id=brand_b.public_id)))


def test_style_override_cannot_load_foreign_assets(db):
    """Ungespeicherte Brand-Tokens (Live-Vorschau im Brand Studio) mit Asset-IDs eines fremden
    Mandanten zeigen die fremden Bilder/Schriften nicht: Assets werden immer mandantengebunden
    aufgelöst."""
    from app.documents.brand import BrandTokens
    from app.documents.brand_service import resolve_brand
    from app.models import DocumentAsset

    tenant_a = make_tenant(db, "Tenant A (S5b)")
    tenant_b = make_tenant(db, "Tenant B (S5b)")
    asset_b = DocumentAsset(tenant_id=tenant_b.id, kind="image", name="Fremdes Logo", storage_path="document_assets/x.png")
    font_b = DocumentAsset(tenant_id=tenant_b.id, kind="font", category="font", name="Fremde Schrift", storage_path="document_assets/x.ttf", font_family="Geheim")
    db.add_all([asset_b, font_b])
    db.flush()
    tokens = BrandTokens.model_validate({"assets": {"logo": str(asset_b.public_id)}, "typography": {"body": {"builtin": None, "asset_ids": [str(font_b.public_id)]}}})
    resolved = resolve_brand(db, tenant_a.id, None, tokens=tokens)
    assert resolved.env["logo"] is None and resolved.files == {} and resolved.fonts == {}
    assert "Geheim" not in resolved.families


# --- D2: renumbering cascade ignored cross-template n_cycle_all siblings ------------------


def test_renumber_later_siblings_bumps_cross_template_n_cycle_all_sibling(db):
    from datetime import date

    from app.services.protocol_service import ProtocolService

    tenant = make_tenant(db, "Tenant (D2)")
    template_a = make_template(db, tenant.id, name="Template A (D2)")
    template_a.protocol_number_pattern = "{n_cycle_all}"
    template_b = make_template(db, tenant.id, name="Template B (D2)")
    template_b.protocol_number_pattern = "{n_cycle_all}"
    db.flush()

    # Sibling in template B already claimed n_cycle_all=1 for a later date.
    sibling = make_protocol(db, tenant.id, template_b.id, protocol_date=date(2026, 6, 1))
    sibling.protocol_number = "1"
    sibling.status = "geplant"
    db.flush()

    service = ProtocolService()
    service._renumber_later_siblings(
        db, tenant_id=tenant.id, template=template_a, protocol_date=date(2026, 3, 1), reset_month=12, reset_day=31
    )

    db.flush()
    refreshed = db.get(Protocol, sibling.id)
    assert refreshed.protocol_number == "2", (
        "cross-template sibling using {n_cycle_all} must be bumped when an earlier-dated "
        "protocol is inserted into a different template in the same cycle"
    )


def test_renumber_later_siblings_ignores_cross_template_sibling_not_using_n_cycle_all(db):
    from datetime import date

    from app.services.protocol_service import ProtocolService

    tenant = make_tenant(db, "Tenant (D2b)")
    template_a = make_template(db, tenant.id, name="Template A (D2b)")
    template_a.protocol_number_pattern = "{n_cycle_all}"
    template_b = make_template(db, tenant.id, name="Template B (D2b)")
    template_b.protocol_number_pattern = "{n}"  # per-template only, not cross-template
    db.flush()

    sibling = make_protocol(db, tenant.id, template_b.id, protocol_date=date(2026, 6, 1))
    sibling.protocol_number = "1"
    sibling.status = "geplant"
    db.flush()

    service = ProtocolService()
    service._renumber_later_siblings(
        db, tenant_id=tenant.id, template=template_a, protocol_date=date(2026, 3, 1), reset_month=12, reset_day=31
    )

    db.flush()
    refreshed = db.get(Protocol, sibling.id)
    assert refreshed.protocol_number == "1", "a template not using {n_cycle_all} must be left untouched"


# --- D5/D6: standalone-todo participant/event assignment ---------------------------------


def test_update_todo_on_standalone_todo_accepts_own_tenant_participant(db):
    from app.services.protocol_todo_service import ProtocolTodoService
    from app.schemas.protocol import ProtocolTodoCreate, ProtocolTodoUpdate

    tenant = make_tenant(db, "Tenant (D5)")
    participant = make_participant(db, tenant.id, "Standalone Assignee")

    service = ProtocolTodoService()
    todo = service.create_standalone_todo(
        db, tenant.id, ProtocolTodoCreate(task="Standalone Task", todo_status_id=1)
    )
    db.flush()

    updated = service.update_todo(db, todo.id, ProtocolTodoUpdate(assigned_participant_id=participant.public_id))
    # update_todo returns the raw ORM entity (internal ints), not a public schema.
    assert updated.assigned_participant_id == participant.id


def test_update_todo_on_standalone_todo_rejects_foreign_tenant_participant(db):
    from app.services.protocol_todo_service import ProtocolTodoService
    from app.schemas.protocol import ProtocolTodoCreate, ProtocolTodoUpdate

    tenant_a = make_tenant(db, "Tenant A (D5b)")
    tenant_b = make_tenant(db, "Tenant B (D5b)")
    foreign_participant = make_participant(db, tenant_b.id, "Foreign Assignee")

    service = ProtocolTodoService()
    todo = service.create_standalone_todo(
        db, tenant_a.id, ProtocolTodoCreate(task="Standalone Task", todo_status_id=1)
    )
    db.flush()

    with pytest.raises(ValueError, match="not available"):
        service.update_todo(db, todo.id, ProtocolTodoUpdate(assigned_participant_id=foreign_participant.public_id))


def test_create_standalone_todo_rejects_foreign_tenant_participant(db):
    from app.services.protocol_todo_service import ProtocolTodoService
    from app.schemas.protocol import ProtocolTodoCreate

    tenant_a = make_tenant(db, "Tenant A (D6)")
    tenant_b = make_tenant(db, "Tenant B (D6)")
    foreign_participant = make_participant(db, tenant_b.id, "Foreign Assignee (D6)")

    service = ProtocolTodoService()
    with pytest.raises(ValueError, match="not available"):
        service.create_standalone_todo(
            db, tenant_a.id,
            ProtocolTodoCreate(task="Task", todo_status_id=1, assigned_participant_id=foreign_participant.public_id),
        )


def test_create_standalone_todo_rejects_foreign_tenant_event(db):
    from app.services.protocol_todo_service import ProtocolTodoService
    from app.schemas.protocol import ProtocolTodoCreate

    tenant_a = make_tenant(db, "Tenant A (D6b)")
    tenant_b = make_tenant(db, "Tenant B (D6b)")
    foreign_event = make_event(db, tenant_b.id, title="Foreign Event (D6b)")

    service = ProtocolTodoService()
    with pytest.raises(ValueError, match="not available"):
        service.create_standalone_todo(
            db, tenant_a.id,
            ProtocolTodoCreate(task="Task", todo_status_id=1, due_event_id=foreign_event.public_id),
        )


# --- D9: fines-by-participant grouped by name snapshot instead of participant_id ---------


def _make_fine(db, *, protocol_id, account_id, participant_id, name_snapshot, amount):
    from app.models import AttendanceFine

    fine = AttendanceFine(
        protocol_id=protocol_id,
        account_id=account_id,
        participant_id=participant_id,
        participant_name_snapshot=name_snapshot,
        fine_type="late",
        amount=amount,
    )
    db.add(fine)
    db.flush()
    return fine


def test_fetch_fines_by_participant_does_not_merge_different_participants_with_colliding_name_snapshot(db):
    # Participant.display_name has a per-tenant UNIQUE constraint, so two *currently active*
    # participants can never literally share a display_name - but participant_name_snapshot
    # is a frozen copy on each fine, so two *different* participants can still end up with
    # the same snapshot text (one was renamed after an old fine was created; a different,
    # unrelated participant happens to be named that today). Grouping by the snapshot text
    # (pre-fix behaviour) would wrongly merge these into one row.
    from decimal import Decimal

    from app.services.statistics_common import fetch_fines_by_participant
    from tests.factories import make_finance_account

    tenant = make_tenant(db, "Tenant (D9)")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    account = make_finance_account(db, tenant.id)
    renamed_participant = make_participant(db, tenant.id, "New Name After Rename")
    other_participant = make_participant(db, tenant.id, "Same Name")

    _make_fine(db, protocol_id=protocol.id, account_id=account.id, participant_id=renamed_participant.id, name_snapshot="Same Name", amount=Decimal("5.00"))
    _make_fine(db, protocol_id=protocol.id, account_id=account.id, participant_id=other_participant.id, name_snapshot="Same Name", amount=Decimal("3.00"))

    rows = fetch_fines_by_participant(db, tenant.id)
    amounts = {r.amount for r in rows if r.name in ("Same Name", "New Name After Rename")}
    assert amounts == {Decimal("5.00"), Decimal("3.00")}, (
        "two different participant_ids whose fine snapshots happen to share the same name "
        "text must not be merged into one row"
    )


def test_fetch_fines_by_participant_merges_renamed_participant_into_one_row(db):
    from decimal import Decimal

    from app.services.statistics_common import fetch_fines_by_participant
    from tests.factories import make_finance_account

    tenant = make_tenant(db, "Tenant (D9b)")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    account = make_finance_account(db, tenant.id)
    participant = make_participant(db, tenant.id, "Current Name")

    # Two fines with different frozen name snapshots (participant was renamed between them),
    # but the same participant_id.
    # but the same participant_id (in two protocols, one fine per protocol/person/type).
    later_protocol = make_protocol(db, tenant.id, template.id, protocol_number="P-2")
    _make_fine(db, protocol_id=protocol.id, account_id=account.id, participant_id=participant.id, name_snapshot="Old Name", amount=Decimal("2.00"))
    _make_fine(db, protocol_id=later_protocol.id, account_id=account.id, participant_id=participant.id, name_snapshot="Current Name", amount=Decimal("4.00"))

    rows = fetch_fines_by_participant(db, tenant.id)
    matching = [r for r in rows if r.name == "Current Name"]
    assert len(matching) == 1, "a renamed participant's fines must be grouped into a single row"
    assert matching[0].amount == Decimal("6.00")
    assert matching[0].count == 2



