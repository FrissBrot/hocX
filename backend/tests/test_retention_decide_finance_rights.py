"""Aufbewahrung umsetzen (settings.manage) löscht für Vorschläge der Art «finance_year» die
Finanzdaten eines abgeschlossenen Geschäftsjahres endgültig (Rechnungen, Zahlungen, Bankzeilen,
Belege samt Dateien). Das ist Löschen von Finanzdaten: wer die Kasse nicht verwalten darf (eigene
Rolle mit settings.manage ohne finances.manage), darf sie nicht über die Aufbewahrung löschen."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import retention as route
from app.models import RetentionProposal
from app.models.entities import Invoice
from app.services import tenant_retention_service as retention
from tests.factories import make_current_user
from tests.test_finance_retention import OLD, _setup_tenant_with_old_year


def _proposal(db, tenant_id):
    retention.save_policy(db, tenant_id, {"finance_years": 10})
    retention.refresh_proposals(db, tenant_id)
    db.commit()
    return db.scalar(select(RetentionProposal).where(RetentionProposal.tenant_id == tenant_id, RetentionProposal.kind == "finance_year"))


def _decide(db, user, proposal, action):
    return route.decide_retention_proposals(route.RetentionDecision(ids=[proposal.id], action=action), db=db, user=user)


def test_finance_year_deletion_needs_finance_rights(db):
    tenant, *_ = _setup_tenant_with_old_year(db, "Aufbewahrung Rechte")
    proposal = _proposal(db, tenant.id)
    proposal_id = proposal.id
    settings_only = make_current_user(tenant.id, role="writer", permissions=frozenset({"settings.manage"}), features=frozenset({"finance"}))

    with pytest.raises(HTTPException) as exc_info:
        _decide(db, settings_only, proposal, "apply")
    assert exc_info.value.status_code == 403
    assert db.scalar(select(Invoice).where(Invoice.tenant_id == tenant.id, Invoice.number == f"R{OLD}-1")) is not None
    assert db.get(RetentionProposal, proposal_id).status == "open"


def test_finance_year_dismiss_needs_no_finance_rights(db):
    tenant, *_ = _setup_tenant_with_old_year(db, "Aufbewahrung verwerfen")
    proposal = _proposal(db, tenant.id)
    settings_only = make_current_user(tenant.id, role="writer", permissions=frozenset({"settings.manage"}), features=frozenset({"finance"}))
    assert _decide(db, settings_only, proposal, "dismiss").dismissed == 1
