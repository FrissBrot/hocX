"""Budget-/Beschluss-/Vorlagenbeträge haben eine Obergrenze (sonst BIGINT-Überlauf → HTTP 500)."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.budget import BudgetLineWrite
from app.schemas.finance_decision import FinanceDecisionCreate, FinanceDecisionUpdate
from app.schemas.project_budget import ProjectBudgetLineWrite
from app.schemas.task_package_budget import TaskPackageBudgetLineWrite

TOO_BIG = 2**63  # grösser als BIGINT


def test_budget_lines_reject_overflow():
    for schema in (BudgetLineWrite, ProjectBudgetLineWrite, TaskPackageBudgetLineWrite):
        with pytest.raises(ValidationError):
            schema(amount_rappen=TOO_BIG)
    BudgetLineWrite(amount_rappen=10**12)
    # Projekt-/Aufgabenpaket-Budget: wie Rechnungen höchstens 999 999 999.99 (1.19)
    ProjectBudgetLineWrite(amount_rappen=99_999_999_999)
    TaskPackageBudgetLineWrite(amount_rappen=99_999_999_999)


def test_decision_rejects_overflow():
    import uuid

    with pytest.raises(ValidationError):
        FinanceDecisionCreate(element_id=uuid.uuid4(), account_id=uuid.uuid4(), title="x", amount_rappen=TOO_BIG)
    with pytest.raises(ValidationError):
        FinanceDecisionUpdate(amount_rappen=TOO_BIG)



def test_journal_lines_reject_overflow():
    import uuid

    from app.schemas.journal import JournalLineWrite, JournalTemplateLine

    acc = uuid.uuid4()
    for side in ("debit_rappen", "credit_rappen"):
        with pytest.raises(ValidationError):
            JournalLineWrite(account_id=acc, **{side: TOO_BIG})
    with pytest.raises(ValidationError):
        JournalTemplateLine(account_id=acc, side="debit", amount_rappen=TOO_BIG)
