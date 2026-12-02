"""Document Studio, Baustein «Bussen» ohne Protokollbezug (Bussenliste über einen Zeitraum):
wie GET /fines (Security-Review 1.5.2) erscheinen nur Bussen von Protokollen, die das Konto lesen
darf. Ein Konto mit reports.personal, aber ohne meetings.read_drafts (eigene Rolle, z. B.
«Revision»), bekam im Export auch die Bussen aus Entwürfen - mit Name, Betrag, Nummer und Datum
des Entwurfs; die API-Liste blendet genau diese aus."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.api.routes import fines as fines_routes
from app.documents.catalog import BlockSpec, FinesParams
from app.documents.context import BuildContext
from app.documents.providers.finance import provide_fines
from tests.factories import (
    make_current_user,
    make_finance_account,
    make_fine,
    make_participant,
    make_protocol,
    make_template,
    make_tenant,
)

AUDITOR = frozenset({"meetings.read", "finances.read", "reports.personal"})


def _names(blocks) -> list[str]:
    return sorted(row.cells[0].v for group in blocks[0].table.groups for row in group.rows)


def _setup(db):
    tenant = make_tenant(db, "Bussenliste Entwürfe")
    template = make_template(db, tenant.id)
    account = make_finance_account(db, tenant.id)
    final = make_protocol(db, tenant.id, template.id, protocol_number="P-1", protocol_date=date(2026, 3, 1), status="abgeschlossen")
    draft = make_protocol(db, tenant.id, template.id, protocol_number="P-2", protocol_date=date(2026, 4, 1))
    anna = make_participant(db, tenant.id, "Anna Abgeschlossen")
    otto = make_participant(db, tenant.id, "Otto Entwurf")
    for protocol, person in ((final, anna), (draft, otto)):
        fine = make_fine(db, protocol_id=protocol.id, account_id=account.id, amount=Decimal("5.00"), participant_name_snapshot=person.display_name)
        fine.participant_id = person.id
    db.flush()
    return tenant, anna, otto


def test_fines_block_hides_fines_of_unreadable_drafts_like_the_api(db):
    tenant, _anna, _otto = _setup(db)
    auditor_person = make_participant(db, tenant.id, "Rita Revision")
    auditor = make_current_user(tenant.id, role="reader", user_id=auditor_person.id, permissions=AUDITOR)

    listed = fines_routes.list_fines(skip=0, limit=50, fine_status=None, db=db, user=auditor)
    assert sorted(item.participant_name_snapshot for item in listed) == ["Anna Abgeschlossen"]  # Massstab: die API

    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=auditor)
    assert _names(provide_fines(ctx, BlockSpec(type="fines"), FinesParams())) == ["Anna Abgeschlossen"]


def test_fines_block_stays_complete_with_draft_access(db):
    tenant, _anna, _otto = _setup(db)
    cashier_person = make_participant(db, tenant.id, "Karl Kasse")
    cashier = make_current_user(tenant.id, role="kassier", user_id=cashier_person.id, permissions=AUDITOR | {"meetings.read_drafts"})

    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=cashier)
    assert _names(provide_fines(ctx, BlockSpec(type="fines"), FinesParams())) == ["Anna Abgeschlossen", "Otto Entwurf"]
    # Ohne Person (Auto-PDF, interne Aufrufe) bleibt alles sichtbar
    assert _names(provide_fines(BuildContext(db=db, tenant_id=tenant.id, language="de"), BlockSpec(type="fines"), FinesParams())) == ["Anna Abgeschlossen", "Otto Entwurf"]
