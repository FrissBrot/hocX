"""Bussen-Regel mit doppeltem Tarif in den Sätzen (Bug-Bounty 2026-12-20, pendenzen-bussen/fehlerbehandlung).

`_resolve_all` entfernt doppelte IDs, `_apply_rule` kombinierte die verkürzte ID-Liste aber mit der
vollen Satzliste (zip): ab dem Duplikat bekam jeder Tarif den Betrag seines Nachbarn - ohne Fehlermeldung."""
from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.api.routes import todo_fines as route
from app.schemas.todo_fines import TodoFineRuleRateWrite, TodoFineRuleWrite
from tests.test_todo_fines import TODAY, setup  # noqa: F401 - setup ist ein Fixture


def test_rule_with_duplicate_tariff_rate_is_rejected_not_shifted(db, setup):
    s = setup
    payload = TodoFineRuleWrite(
        name="Doppelt", applies_from=TODAY, account_id=s["account"].public_id,
        rates=[
            TodoFineRuleRateWrite(tariff_group_id=s["learners"].id, base_amount=Decimal("1")),
            TodoFineRuleRateWrite(tariff_group_id=s["learners"].id, base_amount=Decimal("2")),
            TodoFineRuleRateWrite(tariff_group_id=s["earners"].id, base_amount=Decimal("5")),
        ],
    )
    try:
        rule = route.create_rule(payload, db=db, user=s["manager"])
    except HTTPException as exc:
        assert exc.status_code in (400, 422)
        return
    amounts = {r.tariff_group_id: r.base_amount for r in rule.rates}
    # Vollverdiener muss 5 bekommen (nicht den Betrag des doppelten Lernenden-Satzes)
    assert amounts[s["earners"].id] == Decimal("5")
