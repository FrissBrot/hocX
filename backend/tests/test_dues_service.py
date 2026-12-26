"""Beiträge/Rechnungslauf F5: Resolver, Vorschau+Hash, idempotentes Ausstellen, Doppelrechnungs-
Schutz, Mandanten-/Buch-Trennung - mit unabhängiger Nachrechnung (Qualitätsregel Finanzen 3).

Die Nachrechnung der Lauf-Summen (Anzahl Rechnungen, Gesamtsumme, Ausnahmen) erfolgt im Test gegen
eine zweite, unabhängig geschriebene Referenz (``_reference_plan``), direkt auf den Mitgliedern und
Beträgen - nicht über den Produktcode.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.swiss_date import swiss_today
from app.api.routes import finance_accounting as accounting_routes
from app.api.routes import finance_dues as routes
from app.models.entities import (
    AppUser,
    DuesRun,
    DuesRunItem,
    FiscalYear,
    Invoice,
    LedgerAccount,
    ListColumn,
    ListDefinition,
    ListEntry,
    PersonContact,
    TenantOrganizationDetails,
)
from app.schemas import finance_dues as sch
from app.schemas.accounting import AccountingSettingsWrite
from app.services import dues_service, finance_book_service, ledger_service
from tests.factories import (
    GRANDFATHERED_FEATURES,
    assign_roles,
    make_app_user,
    make_current_user,
    make_finance_account,
    make_tenant,
    system_role,
)

pytestmark = pytest.mark.serial

FEATURES = frozenset({"finance", "accounting", "invoicing"} | set(GRANDFATHERED_FEATURES))
QR_IBAN = "CH4431999123000889012"


def _setup(db, name: str):
    tenant = make_tenant(db, name, features=(*GRANDFATHERED_FEATURES, "finance", "accounting", "invoicing"))
    admin_user = make_app_user(db, email=f"admin-{name}@example.com", tenant_id=tenant.id, role_code="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=admin_user.id, features=FEATURES)
    bank = make_finance_account(db, tenant.id, "Bank")
    book = finance_book_service.ensure_default(db, tenant.id)
    ledger_service.ensure_chart(db, book.id)
    ledger_service.money_account_id(db, bank.id, book.id)
    numbers = {
        item.account_id: item.suggested_number
        for item in accounting_routes.get_accounting_settings(chart="jugendverein", db=db, user=admin).money_accounts
    }
    accounting_routes.put_accounting_settings(
        AccountingSettingsWrite(enabled=True, chart="jugendverein", money_account_numbers=numbers), db=db, user=admin
    )
    book = finance_book_service.ensure_default(db, tenant.id)
    book.qr_iban = QR_IBAN
    db.add(TenantOrganizationDetails(
        tenant_id=tenant.id, street="Rue du Lac", house_number="1268", postal_code="2501",
        city="Biel", country="CH", iban=QR_IBAN, bank_name="Testbank",
    ))
    db.flush()
    return tenant, book, admin


def _income_account(db, book_id: int) -> LedgerAccount:
    return db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == "member_fees"))


def _open_fiscal_year(db, tenant_id: int, book_id: int):
    year = swiss_today().year
    fy = FiscalYear(tenant_id=tenant_id, book_id=book_id, start_date=date(year, 1, 1), end_date=date(year, 12, 31),
                    label=str(year), status="open")
    db.add(fy)
    db.flush()
    return fy


def _member(db, tenant_id: int, name: str, *, email: str | None, role: str = "reader", address: bool = True) -> AppUser:
    user = make_app_user(db, email=(email or f"noemail-{name}@invalid.example"), tenant_id=tenant_id, first_name=name, last_name="X", role_code=role)
    if not email:
        # Mitglied ohne E-Mail hat keinen Login (ck_app_user_login_credentials).
        user.login_enabled = False
        user.email = None
    if address:
        db.add(PersonContact(tenant_id=tenant_id, user_id=user.id, street="Weg 1", zip="9000", town="St. Gallen"))
    db.flush()
    return user


def _make_role_type(db, tenant, book, admin, *, role: str, amount: int, priority: int = 0):
    income = _income_account(db, book.id)
    role_row = system_role(db, tenant.id, role)
    return dues_service.create_type(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, name=f"Beitrag {role}",
        amount_rappen=amount, income_account_public_id=income.public_id, assign_list_public_id=None,
        assign_role_public_id=role_row.public_id, priority=priority,
    )


def _make_list_with(db, tenant_id: int, members: list[AppUser]) -> ListDefinition:
    definition = ListDefinition(tenant_id=tenant_id, name="Beitragsliste")
    definition.columns = [ListColumn(key="k1", title="Person", value_type="participant", sort_index=10, legacy_key="column_one")]
    db.add(definition)
    db.flush()
    definition.responsible_column_id = definition.columns[0].id
    db.flush()
    for member in members:
        db.add(ListEntry(list_definition_id=definition.id, sort_index=0, values_json={"k1": {"participant_id": member.id}}))
    db.flush()
    return definition


# --- unabhängige Referenz ----------------------------------------------------------------------

def _reference_plan(members_amounts: dict[int, int]) -> tuple[int, int]:
    """Zweite, unabhängige Nachrechnung: (Anzahl Rechnungen, Gesamtsumme Rappen)."""
    return len(members_amounts), sum(members_amounts.values())


# --- Resolver ----------------------------------------------------------------------------------

def test_resolver_by_role(db):
    tenant, book, admin = _setup(db, "role-org")
    a = _member(db, tenant.id, "A", email="a@example.com", role="president")
    b = _member(db, tenant.id, "B", email="b@example.com", role="president")
    _member(db, tenant.id, "C", email="c@example.com", role="reader")  # andere Funktion
    dt = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    assert dues_service.resolve_type_users(db, tenant.id, dt) == {a.id, b.id}


def test_resolver_by_list(db):
    tenant, book, admin = _setup(db, "list-org")
    a = _member(db, tenant.id, "A", email="a@example.com")
    b = _member(db, tenant.id, "B", email="b@example.com")
    definition = _make_list_with(db, tenant.id, [a, b])
    income = _income_account(db, book.id)
    dt = dues_service.create_type(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, name="Listenbeitrag",
        amount_rappen=3000, income_account_public_id=income.public_id, assign_list_public_id=definition.public_id,
        assign_role_public_id=None, priority=0,
    )
    assert dues_service.resolve_type_users(db, tenant.id, dt) == {a.id, b.id}


def test_resolver_priority_highest_wins(db):
    tenant, book, admin = _setup(db, "prio-org")
    a = _member(db, tenant.id, "A", email="a@example.com", role="president")
    low = _make_role_type(db, tenant, book, admin, role="president", amount=2000, priority=1)
    high = _make_role_type(db, tenant, book, admin, role="president", amount=9000, priority=5)
    chosen = dues_service.resolve_run_members(db, tenant.id, [low, high])
    assert chosen[a.id].id == high.id


def test_resolver_excludes_left_members(db):
    tenant, book, admin = _setup(db, "left-org")
    a = _member(db, tenant.id, "A", email="a@example.com", role="president")
    gone = _member(db, tenant.id, "Gone", email="g@example.com", role="president")
    gone.left_at = swiss_today() - timedelta(days=5)
    db.flush()
    dt = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    assert dues_service.resolve_type_users(db, tenant.id, dt) == {a.id}


# --- Vorschau + Hash + unabhängige Nachrechnung ------------------------------------------------

def test_preview_counts_and_independent_sum(db):
    tenant, book, admin = _setup(db, "preview-org")
    a = _member(db, tenant.id, "A", email="a@example.com", address=True)
    b = _member(db, tenant.id, "B", email=None, address=True)     # nur Druck
    c = _member(db, tenant.id, "C", email=None, address=False)    # ohne Adresse und E-Mail
    for m in (a, b, c):
        assign_roles(db, m, "president")
    dt = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    fy = _open_fiscal_year(db, tenant.id, book.id)
    run = dues_service.create_run(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title="Jahresbeitrag",
        fiscal_year_public_id=fy.public_id, dues_type_public_ids=[dt.public_id], is_followup=False,
        issue_date=None, due_date=None,
    )
    db.commit()
    preview = run.preview_snapshot
    # unabhängige Referenz: 3 Mitglieder, je 5000 Rappen
    exp_count, exp_sum = _reference_plan({a.id: 5000, b.id: 5000, c.id: 5000})
    assert preview["count"] == exp_count == 3
    assert preview["sum_rappen"] == exp_sum == 15000
    assert preview["email"] == 1
    assert preview["print"] == 2
    assert preview["without_address_email"] == 1
    assert run.preview_hash and run.status == "ready"


def test_exclude_and_amount_change_hash(db):
    tenant, book, admin = _setup(db, "hash-org")
    a = _member(db, tenant.id, "A", email="a@example.com")
    b = _member(db, tenant.id, "B", email="b@example.com")
    for m in (a, b):
        assign_roles(db, m, "president")
    dt = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    fy = _open_fiscal_year(db, tenant.id, book.id)
    run = dues_service.create_run(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title="Lauf",
        fiscal_year_public_id=fy.public_id, dues_type_public_ids=[dt.public_id], is_followup=False,
        issue_date=None, due_date=None,
    )
    db.flush()
    hash0 = run.preview_hash
    item = db.scalar(select(DuesRunItem).where(DuesRunItem.run_id == run.id).limit(1))
    dues_service.set_item(db, run, item.public_id, actor_user_id=admin.user_id, amount_rappen=7000)
    assert run.preview_hash != hash0
    assert run.preview_snapshot["sum_rappen"] == 12000
    hash1 = run.preview_hash
    dues_service.set_item(db, run, item.public_id, actor_user_id=admin.user_id, excluded=True)
    assert run.preview_hash != hash1
    assert run.preview_snapshot["count"] == 1
    assert run.preview_snapshot["sum_rappen"] == 5000


def test_issue_requires_current_hash(db):
    tenant, book, admin = _setup(db, "stale-org")
    a = _member(db, tenant.id, "A", email="a@example.com")
    assign_roles(db, a, "president")
    dt = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    fy = _open_fiscal_year(db, tenant.id, book.id)
    run = dues_service.create_run(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title="Lauf",
        fiscal_year_public_id=fy.public_id, dues_type_public_ids=[dt.public_id], is_followup=False,
        issue_date=None, due_date=None,
    )
    db.flush()
    with pytest.raises(dues_service.DuesError) as exc:
        dues_service.request_issue(db, run, actor_user_id=admin.user_id, preview_hash="veraltet")
    assert exc.value.code == "preview_stale"
    # mit aktuellem Hash: ok
    dues_service.request_issue(db, run, actor_user_id=admin.user_id, preview_hash=run.preview_hash)
    assert run.status == "issuing"


# --- Ausstellen (Job) + Idempotenz + Doppelrechnung --------------------------------------------

def _fiscal_year(db, tenant_id: int, book_id: int) -> FiscalYear:
    existing = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book_id).limit(1))
    return existing if existing is not None else _open_fiscal_year(db, tenant_id, book_id)


def _run_and_issue(db, tenant, book, admin, members, amount=5000, is_followup=False, title="Lauf"):
    for m in members:
        assign_roles(db, m, "president")
    dt = _make_role_type(db, tenant, book, admin, role="president", amount=amount)
    fy = _fiscal_year(db, tenant.id, book.id)
    run = dues_service.create_run(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title=title,
        fiscal_year_public_id=fy.public_id, dues_type_public_ids=[dt.public_id], is_followup=is_followup,
        issue_date=None, due_date=None,
    )
    dues_service.request_issue(db, run, actor_user_id=admin.user_id, preview_hash=run.preview_hash)
    db.commit()
    dues_service.run_issue_job(db)
    return run


def test_issue_job_creates_invoices_with_independent_recompute(db):
    tenant, book, admin = _setup(db, "issue-org")
    members = [_member(db, tenant.id, n, email=f"{n}@example.com") for n in ("A", "B", "C")]
    run = _run_and_issue(db, tenant, book, admin, members, amount=5000)
    run = db.get(DuesRun, run.id)
    assert run.status == "issued"
    # unabhängige Nachrechnung: 3 Rechnungen, Summe 15000
    exp_count, exp_sum = _reference_plan({m.id: 5000 for m in members})
    invoices = list(db.scalars(select(Invoice).where(Invoice.tenant_id == tenant.id, Invoice.book_id == book.id)))
    assert len(invoices) == exp_count == 3
    assert sum(int(i.total_rappen) for i in invoices) == exp_sum == 15000
    # jede Zeile hat genau eine Rechnung
    items = list(db.scalars(select(DuesRunItem).where(DuesRunItem.run_id == run.id)))
    assert all(i.invoice_id is not None for i in items if not i.excluded)
    assert run.issued_count == 3


def test_issue_job_is_idempotent_on_resume(db):
    tenant, book, admin = _setup(db, "resume-org")
    members = [_member(db, tenant.id, n, email=f"{n}@example.com") for n in ("A", "B")]
    _run_and_issue(db, tenant, book, admin, members, amount=4200)
    count_after_first = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == tenant.id))
    # erneuter Joblauf darf keine zweite Rechnung erzeugen (alle Zeilen haben invoice_id)
    dues_service.run_issue_job(db)
    count_after_second = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == tenant.id))
    assert count_after_first == count_after_second == 2


def test_second_run_same_year_same_type_does_not_double_bill(db):
    tenant, book, admin = _setup(db, "double-org")
    members = [_member(db, tenant.id, n, email=f"{n}@example.com") for n in ("A", "B")]
    for m in members:
        assign_roles(db, m, "president")
    # EINE Beitragsart, zwei Läufe im selben Jahr (der Doppelrechnungs-Schutz kennt je Jahr genau eine
    # Rechnung je (Beitragsart, Person); eine andere Beitragsart dürfte dagegen zusätzlich laufen).
    dt = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    fy = _fiscal_year(db, tenant.id, book.id)
    run1 = dues_service.create_run(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title="Lauf 1",
        fiscal_year_public_id=fy.public_id, dues_type_public_ids=[dt.public_id], is_followup=False,
        issue_date=None, due_date=None,
    )
    dues_service.request_issue(db, run1, actor_user_id=admin.user_id, preview_hash=run1.preview_hash)
    db.commit()
    dues_service.run_issue_job(db)
    first_count = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == tenant.id))
    assert first_count == 2

    run2 = dues_service.create_run(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title="Lauf 2",
        fiscal_year_public_id=fy.public_id, dues_type_public_ids=[dt.public_id], is_followup=False,
        issue_date=None, due_date=None,
    )
    db.commit()
    items = list(db.scalars(select(DuesRunItem).where(DuesRunItem.run_id == run2.id)))
    assert items and all(i.excluded and i.exclude_reason == "already_invoiced" for i in items)


def test_two_runs_issued_before_completion_second_caught_by_index(db):
    """Beide Läufe gehen auf 'issuing', BEVOR einer ausgestellt ist (die Vorab-Ausschluss-Prüfung
    greift da noch nicht) - der zweite Lauf muss vom Teilindex abgefangen werden: keine zweite
    Rechnung, Zeile 'already_invoiced', Lauf wird 'issued' (nicht endlos 'issuing')."""
    tenant, book, admin = _setup(db, "race-org")
    members = [_member(db, tenant.id, n, email=f"{n}@example.com") for n in ("A", "B")]
    for m in members:
        assign_roles(db, m, "president")
    dt = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    fy = _fiscal_year(db, tenant.id, book.id)

    def _create(title):
        return dues_service.create_run(
            db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title=title,
            fiscal_year_public_id=fy.public_id, dues_type_public_ids=[dt.public_id], is_followup=False,
            issue_date=None, due_date=None,
        )

    run1 = _create("Lauf 1")
    run2 = _create("Lauf 2")  # noch kein Vorab-Ausschluss (run1 ist noch nicht ausgestellt)
    assert all(not i.excluded for i in db.scalars(select(DuesRunItem).where(DuesRunItem.run_id == run2.id)))
    dues_service.request_issue(db, run1, actor_user_id=admin.user_id, preview_hash=run1.preview_hash)
    dues_service.request_issue(db, run2, actor_user_id=admin.user_id, preview_hash=run2.preview_hash)
    db.commit()
    # ein Joblauf bearbeitet beide Läufe (RUNS_PER_TICK=5)
    dues_service.run_issue_job(db)

    # genau eine Rechnung je Mitglied (2 insgesamt), nicht vier
    invoices = list(db.scalars(select(Invoice).where(Invoice.tenant_id == tenant.id)))
    assert len(invoices) == 2
    run1 = db.get(DuesRun, run1.id)
    run2 = db.get(DuesRun, run2.id)
    assert run1.status == "issued" and run2.status == "issued"  # kein Lauf bleibt in 'issuing' stecken
    run2_items = list(db.scalars(select(DuesRunItem).where(DuesRunItem.run_id == run2.id)))
    assert all(i.invoice_id is None and i.excluded and i.exclude_reason == "already_invoiced" for i in run2_items)


def test_followup_run_can_rebill(db):
    tenant, book, admin = _setup(db, "followup-org")
    member = _member(db, tenant.id, "A", email="a@example.com")
    assign_roles(db, member, "president")
    dt = _make_role_type(db, tenant, book, admin, role="president", amount=5000)
    fy = _fiscal_year(db, tenant.id, book.id)

    def _issue(title: str, is_followup: bool):
        run = dues_service.create_run(
            db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, title=title,
            fiscal_year_public_id=fy.public_id, dues_type_public_ids=[dt.public_id], is_followup=is_followup,
            issue_date=None, due_date=None,
        )
        dues_service.request_issue(db, run, actor_user_id=admin.user_id, preview_hash=run.preview_hash)
        db.commit()
        dues_service.run_issue_job(db)
        return run

    _issue("Lauf 1", False)
    first = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == tenant.id))
    assert first == 1
    # Nachlauf (gleiche Beitragsart, gleiches Jahr) darf erneut ausstellen (umgeht den Jahr-Schutz)
    _issue("Nachlauf", True)
    second = db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == tenant.id))
    assert second == first + 1


def test_member_status(db):
    tenant, book, admin = _setup(db, "status-org")
    members = [_member(db, tenant.id, n, email=f"{n}@example.com") for n in ("A",)]
    _run_and_issue(db, tenant, book, admin, members, amount=5000)
    status = dues_service.member_status(db, tenant.id, [members[0].id])
    assert status[members[0].id] in ("open", "overdue")


# --- Mandanten-/Buch-Trennung ------------------------------------------------------------------

def test_foreign_run_is_404(db):
    tenant_a, book_a, admin_a = _setup(db, "scope-a")
    tenant_b, book_b, admin_b = _setup(db, "scope-b")
    a = _member(db, tenant_a.id, "A", email="a@example.com")
    assign_roles(db, a, "president")
    dt = _make_role_type(db, tenant_a, book_a, admin_a, role="president", amount=5000)
    fy = _open_fiscal_year(db, tenant_a.id, book_a.id)
    run = dues_service.create_run(
        db, tenant_id=tenant_a.id, book_id=book_a.id, actor_user_id=admin_a.user_id, title="Lauf",
        fiscal_year_public_id=fy.public_id, dues_type_public_ids=[dt.public_id], is_followup=False,
        issue_date=None, due_date=None,
    )
    db.commit()
    user_b = make_current_user(tenant_b.id, role="admin", user_id=admin_b.user_id, features=FEATURES)
    with pytest.raises(HTTPException) as exc:
        routes.get_dues_run(run.public_id, db=db, user=user_b)
    assert exc.value.status_code == 404
