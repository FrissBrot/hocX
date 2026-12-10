"""Pendenzen-Bussen: Person und Betrag sehen Bussen-Berechtigte immer, die Aufgabe nur, wenn die
Pendenz für sie sichtbar ist - in der Bussenliste UND im Buchungstext (Querreview 1.14, 10.12.2026).

Neue Buchungen tragen die Aufgabe nicht mehr; ältere Buchungen («… - <Aufgabe>») maskiert die
Anzeige (API, Kassenbuch-PDF) für Personen, die die Pendenz nicht sehen."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.api.routes import finance as finance_route
from app.api.routes import todo_fines as route
from app.core.permissions import P
from app.documents.context import BuildContext
from app.documents.providers.finance import masked_fine_tasks, transactions_table
from app.models import FinanceTransaction, ProtocolTodo, TodoFine, TodoStatus
from app.schemas.protocol import ProtocolTodoUpdate
from app.schemas.todo_fines import FineTariffGroupWrite, TodoFineRuleFilter, TodoFineRuleRateWrite, TodoFineRuleWrite
from app.services import todo_fine_service as fines
from app.services.fine_name_masking import HIDDEN_TASK, mask_task
from app.services.protocol_todo_service import ProtocolTodoService
from app.services.task_package_service import set_todo_assignees
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_app_user,
    make_current_user,
    make_finance_account,
    make_participant,
    make_protocol_todo,
    make_tenant,
)

FEATURES = DEFAULT_TEST_FEATURES | {"todo_fines", "finance"}
TASK = "Geheime Aufgabe"


@pytest.fixture
def s(db):
    tenant = make_tenant(db, "Bussen Aufgabe", features=GRANDFATHERED_FEATURES + ("finance", "todo_fines"))
    account = make_finance_account(db, tenant.id, "Bussenkasse")
    ben = make_participant(db, tenant.id, "Ben")
    admin_row = make_app_user(db, "admin-busse@example.com", tenant_id=tenant.id)
    cashier_row = make_app_user(db, "kasse-busse@example.com", tenant_id=tenant.id)
    manager = make_current_user(tenant.id, role="admin", user_id=admin_row.id, features=FEATURES)
    # Kasse: Bussen und Finanzen, aber nicht «Alle Pendenzen sehen»
    cashier = make_current_user(tenant.id, user_id=cashier_row.id, features=FEATURES, permissions=frozenset({
        P.MEETINGS_READ, P.REPORTS_PERSONAL, P.FINES_MANAGE, P.FINANCES_READ,
    }))
    tariff = route.create_tariff(FineTariffGroupWrite(name="Alle"), db=db, user=manager)
    route.create_rule(
        TodoFineRuleWrite(
            name="Pendenzen", applies_from=fines.today() - timedelta(days=3650), interval_days=1, split_mode="each",
            account_id=account.public_id, filter=TodoFineRuleFilter(tags=[]),
            rates=[TodoFineRuleRateWrite(tariff_group_id=tariff.id, base_amount=Decimal("5"), interval_amount=Decimal("1"))],
        ),
        db=db, user=manager,
    )
    # Pendenz ohne Protokoll, die die Kasse nicht sieht (weder zugewiesen noch selbst erstellt)
    todo = make_protocol_todo(db, None, task=TASK, tenant_id=tenant.id)
    todo.created_by = admin_row.id
    todo.due_date = fines.today() - timedelta(days=2)
    set_todo_assignees(db, todo, [ben.id])
    db.flush()
    done = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "done"))
    ProtocolTodoService().update_todo(db, todo.id, ProtocolTodoUpdate(todo_status_id=done))
    fine = db.scalar(select(TodoFine).where(TodoFine.protocol_todo_id == todo.id))
    return type("S", (), dict(tenant=tenant, account=account, todo=todo, fine=fine, manager=manager, cashier=cashier))


def test_new_booking_has_no_task(db, s):
    route.collect_todo_fine(s.fine.public_id, db=db, user=s.manager)
    tx = db.scalar(select(FinanceTransaction).where(FinanceTransaction.account_id == s.account.id))
    assert tx.description == "Busse Pendenz: Ben"
    assert TASK not in tx.description


def test_fine_list_shows_person_and_amount_but_task_only_when_visible(db, s):
    cashier_items = [item for item in route.list_todo_fines(db=db, user=s.cashier) if item.participant_name == "Ben"]
    assert cashier_items and all(item.task == HIDDEN_TASK and item.todo_id is None and item.amount > 0 for item in cashier_items)
    manager_items = [item for item in route.list_todo_fines(db=db, user=s.manager) if item.participant_name == "Ben"]
    assert manager_items and all(item.task == TASK for item in manager_items)


def _legacy_booking(db, s) -> FinanceTransaction:
    """Ältere Buchung mit Aufgabe im Text (vor 1.14)."""
    route.collect_todo_fine(s.fine.public_id, db=db, user=s.manager)
    tx = db.scalar(select(FinanceTransaction).where(FinanceTransaction.account_id == s.account.id))
    tx.description = f"Busse Pendenz: Ben - {TASK}"
    db.flush()
    return tx


def test_stored_task_is_masked_in_api_for_invisible_todo(db, s):
    _legacy_booking(db, s)
    cashier_view = finance_route.list_transactions(s.account.public_id, db=db, user=s.cashier, skip=0, limit=50, year=None, fiscal_year_id=None)
    assert [item.description for item in cashier_view] == [f"Busse Pendenz: Ben - {HIDDEN_TASK}"]
    manager_view = finance_route.list_transactions(s.account.public_id, db=db, user=s.manager, skip=0, limit=50, year=None, fiscal_year_id=None)
    assert [item.description for item in manager_view] == [f"Busse Pendenz: Ben - {TASK}"]


def test_stored_task_becomes_visible_when_todo_is_visible(db, s):
    _legacy_booking(db, s)
    # Die Kasse wird verantwortlich: die Pendenz ist für sie sichtbar, die Aufgabe auch
    db.get(ProtocolTodo, s.todo.id).created_by = s.cashier.user_id
    db.flush()
    view = finance_route.list_transactions(s.account.public_id, db=db, user=s.cashier, skip=0, limit=50, year=None, fiscal_year_id=None)
    assert [item.description for item in view] == [f"Busse Pendenz: Ben - {TASK}"]


def test_stored_task_is_masked_in_pdf(db, s):
    tx = _legacy_booking(db, s)
    for user, expected in ((s.cashier, f"Busse Pendenz: Ben - {HIDDEN_TASK}"), (s.manager, f"Busse Pendenz: Ben - {TASK}"), (None, f"Busse Pendenz: Ben - {TASK}")):
        ctx = BuildContext(db=db, tenant_id=s.tenant.id, language="de", user=user)
        table = transactions_table(s.account, [tx], hidden_tasks=masked_fine_tasks(ctx, [tx]))
        assert expected in str(table.model_dump())


def test_foreign_tenant_sees_no_fine_task_links(db, s):
    _legacy_booking(db, s)
    other = make_tenant(db, "Fremd Bussen Aufgabe")
    foreign = make_current_user(other.id, user_id=10**8, features=FEATURES, permissions=frozenset({P.FINANCES_READ}))
    ctx = BuildContext(db=db, tenant_id=other.id, language="de", user=foreign)
    tx = db.scalar(select(FinanceTransaction).where(FinanceTransaction.account_id == s.account.id))
    # Fremder Mandant: keine Verknüpfung zur Busse auflösbar - nichts zu maskieren, nichts verraten
    assert masked_fine_tasks(ctx, [tx]) is None


@pytest.mark.parametrize(("text", "task", "expected"), [
    ("Busse Pendenz: Ben - Bericht", "Bericht", f"Busse Pendenz: Ben - {HIDDEN_TASK}"),
    ("Rückerstattung: Busse Pendenz: Ben - Bericht", "Bericht", f"Rückerstattung: Busse Pendenz: Ben - {HIDDEN_TASK}"),
    ("Busse Pendenz: Ben - Lange Aufg", "Lange Aufgabe", f"Busse Pendenz: Ben - {HIDDEN_TASK}"),  # gekürzt
    ("Busse Pendenz: Bena", "a", "Busse Pendenz: Bena"),  # neues Format: nichts zu ersetzen
])
def test_mask_task_only_replaces_the_task_tail(text, task, expected):
    assert mask_task(text, task) == expected
