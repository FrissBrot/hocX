"""Buchungen mit Terminen verknüpfen und Abrechnung je Termin (1.16).

Prüft: Termin beim Erfassen/Bearbeiten/Storno, nur sichtbare Termine (Mandant, meetings.read,
Stufe) mit derselben 404 wie unbekannt, Filter «Termin» der Kasse, Abrechnung (Summen je Konto und
Währung), Löschen des Termins (SET NULL), Versionsprüfung und das Hauptbuch (unverändert)."""
from __future__ import annotations

from app.services import finance_book_service
import uuid
from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import finance as finance_routes
from app.models import Event, FinanceAccount, FinanceTransaction, LedgerEntry
from app.schemas.finance import FinanceTransactionCreate, FinanceTransactionReverse, FinanceTransactionUpdate
from tests.factories import make_current_user, make_event, make_finance_account, make_tenant


def _create(db, user, account, amount: str, *, event=None, description="Znüni", on=date(2026, 7, 10)):
    payload = FinanceTransactionCreate(
        amount=Decimal(amount), description=description, transaction_date=on,
        event_id=event.public_id if event is not None else None,
    )
    return finance_routes.create_transaction(account.public_id, payload, db=db, user=user)


def _setup(db, name: str):
    tenant = make_tenant(db, name)
    account = make_finance_account(db, tenant.id, name="Lagerkasse")
    camp = make_event(db, tenant.id, title="Sommerlager", event_date=date(2026, 7, 8), event_end_date=date(2026, 7, 18))
    kassier = make_current_user(tenant.id, role="kassier")
    return tenant, account, camp, kassier


def test_create_with_event_returns_label_and_settlement_sums(db):
    tenant, account, camp, kassier = _setup(db, "Termin Abrechnung")
    other = make_event(db, tenant.id, title="Herbstlager", event_date=date(2026, 10, 1))
    income = _create(db, kassier, account, "500.00", event=camp, description="Beiträge")
    _create(db, kassier, account, "-120.50", event=camp, description="Einkauf")
    _create(db, kassier, account, "-30.00", event=other)
    _create(db, kassier, account, "15.00")
    foreign = FinanceAccount(
        tenant_id=tenant.id, book_id=finance_book_service.ensure_default(db, tenant.id).id,
        name="Euro-Kasse", currency_label="EUR",
    )
    db.add(foreign)
    db.flush()
    _create(db, kassier, foreign, "-40.00", event=camp, description="Maut")

    assert income.event_id == camp.public_id
    assert income.event_title == "Sommerlager"
    assert income.event_date == date(2026, 7, 8)

    result = finance_routes.get_event_settlement(camp.public_id, db=db, user=kassier)
    assert result.event.title == "Sommerlager"
    assert result.transaction_count == 3
    by_account = {row.account_name: row for row in result.accounts}
    chf = by_account["Lagerkasse"]
    assert (chf.income, chf.expenses, chf.net) == (Decimal("500.00"), Decimal("-120.50"), Decimal("379.50"))
    # älteste zuerst, ohne laufenden Kontosaldo
    assert [tx.description for tx in chf.transactions] == ["Beiträge", "Einkauf"]
    assert all(tx.running_balance is None for tx in chf.transactions)
    totals = {row.currency_label: row for row in result.totals}
    assert totals["CHF"].net == Decimal("379.50")
    assert totals["EUR"].net == Decimal("-40.00")


def test_cash_book_filter_by_event(db):
    tenant, account, camp, kassier = _setup(db, "Termin Filter")
    _create(db, kassier, account, "80.00", event=camp)
    _create(db, kassier, account, "-20.00", event=camp)
    _create(db, kassier, account, "999.00")

    items = finance_routes.list_transactions(account.public_id, skip=0, limit=50, event_id=camp.public_id, db=db, user=kassier)
    assert len(items) == 2
    assert all(item.event_id == camp.public_id for item in items)
    summary = finance_routes.get_period_summary(account.public_id, event_id=camp.public_id, db=db, user=kassier)
    assert summary["income"] == Decimal("80.00")
    assert summary["expenses"] == Decimal("-20.00")
    assert summary["transaction_count"] == 2


def test_foreign_or_unknown_event_is_the_same_404_and_nothing_is_created(db):
    tenant, account, camp, kassier = _setup(db, "Termin Mandant A")
    other_tenant = make_tenant(db, "Termin Mandant B")
    foreign_event = make_event(db, other_tenant.id, title="Fremd")

    with pytest.raises(HTTPException) as unknown:
        finance_routes.create_transaction(
            account.public_id,
            FinanceTransactionCreate(amount=Decimal("1"), description="x", transaction_date=date(2026, 1, 1), event_id=uuid.uuid4()),
            db=db, user=kassier,
        )
    with pytest.raises(HTTPException) as foreign:
        _create(db, kassier, account, "1.00", event=foreign_event)
    assert unknown.value.status_code == foreign.value.status_code == 404
    assert unknown.value.detail == foreign.value.detail
    assert db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.account_id == account.id)) is None
    for call in (
        lambda: finance_routes.get_event_settlement(foreign_event.public_id, db=db, user=kassier),
        lambda: finance_routes.list_transactions(account.public_id, skip=0, limit=50, event_id=foreign_event.public_id, db=db, user=kassier),
    ):
        with pytest.raises(HTTPException) as hidden:
            call()
        assert hidden.value.status_code == 404


def test_event_visibility_needs_meetings_read_and_level(db):
    tenant, account, camp, kassier = _setup(db, "Termin Sichtbarkeit")
    secret = make_event(db, tenant.id, title="Vorstandsklausur")
    secret.classification = 2
    db.flush()
    no_meetings = make_current_user(tenant.id, permissions=frozenset({"finances.read", "finances.manage"}))
    internal_only = make_current_user(tenant.id, permissions=frozenset({"meetings.read", "finances.read", "finances.manage"}), max_classification=1)

    assert finance_routes.list_event_options(limit=30, q=None, event_id=None, db=db, user=no_meetings) == []
    titles = {option.title for option in finance_routes.list_event_options(limit=30, q=None, event_id=None, db=db, user=internal_only)}
    assert titles == {"Sommerlager"}
    with pytest.raises(HTTPException) as hidden:
        _create(db, internal_only, account, "5.00", event=secret)
    assert hidden.value.status_code == 404
    with pytest.raises(HTTPException):
        finance_routes.get_event_settlement(camp.public_id, db=db, user=no_meetings)

    # Buchung mit vertraulichem Termin (vom Kassier): die eingeschränkte Person sieht nur die ID
    linked = _create(db, kassier, account, "7.00", event=secret)
    items = finance_routes.list_transactions(account.public_id, skip=0, limit=50, db=db, user=internal_only)
    row = next(item for item in items if item.id == linked.id)
    assert row.event_id == secret.public_id
    assert row.event_title is None
    # und kann die Buchung trotzdem bearbeiten, ohne den Termin zu verlieren
    updated = finance_routes.update_transaction(
        linked.id, FinanceTransactionUpdate(description="Neu", event_id=secret.public_id, lock_version=linked.lock_version),
        db=db, user=internal_only,
    )
    assert updated.event_id == secret.public_id


def test_option_search_by_title(db):
    tenant, account, camp, kassier = _setup(db, "Termin Suche")
    make_event(db, tenant.id, title="Elternabend 100%")
    assert [option.title for option in finance_routes.list_event_options(limit=30, q="lager", event_id=None, db=db, user=kassier)] == ["Sommerlager"]
    assert [option.title for option in finance_routes.list_event_options(limit=30, q="100%", event_id=None, db=db, user=kassier)] == ["Elternabend 100%"]
    assert finance_routes.list_event_options(limit=30, q="_", event_id=None, db=db, user=kassier) == []


def test_update_sets_and_clears_event_with_lock_version(db):
    tenant, account, camp, kassier = _setup(db, "Termin Bearbeiten")
    created = _create(db, kassier, account, "-12.00")

    linked = finance_routes.update_transaction(
        created.id, FinanceTransactionUpdate(event_id=camp.public_id, lock_version=created.lock_version), db=db, user=kassier,
    )
    assert linked.event_id == camp.public_id
    assert linked.lock_version == created.lock_version + 1
    # veralteter Stand: 409 stale_version, Termin unverändert
    with pytest.raises(HTTPException) as stale:
        finance_routes.update_transaction(
            created.id, FinanceTransactionUpdate(event_id=None, lock_version=created.lock_version), db=db, user=kassier,
        )
    assert stale.value.status_code == 409
    # ohne event_id im Body bleibt der Termin
    kept = finance_routes.update_transaction(
        created.id, FinanceTransactionUpdate(description="Brot", lock_version=linked.lock_version), db=db, user=kassier,
    )
    assert kept.event_id == camp.public_id
    cleared = finance_routes.update_transaction(
        created.id, FinanceTransactionUpdate(event_id=None, lock_version=kept.lock_version), db=db, user=kassier,
    )
    assert cleared.event_id is None


def test_reversal_keeps_event_and_settles_to_zero(db):
    tenant, account, camp, kassier = _setup(db, "Termin Storno")
    created = _create(db, kassier, account, "-60.00", event=camp)

    reversal = finance_routes.reverse_transaction(created.id, FinanceTransactionReverse(reason="Doppelt erfasst"), db=db, user=kassier)
    assert reversal.event_id == camp.public_id
    result = finance_routes.get_event_settlement(camp.public_id, db=db, user=kassier)
    assert result.totals[0].net == Decimal("0")
    assert result.transaction_count == 2


def test_deleting_the_event_keeps_the_booking_and_the_ledger(db):
    tenant, account, camp, kassier = _setup(db, "Termin Löschen")
    created = _create(db, kassier, account, "25.00", event=camp)
    tx = db.scalar(select(FinanceTransaction).where(FinanceTransaction.public_id == created.id))
    entries_before = db.scalar(select(LedgerEntry.id).where(LedgerEntry.finance_transaction_id == tx.id))

    db.delete(db.get(Event, camp.id))
    db.flush()
    db.expire_all()

    tx = db.scalar(select(FinanceTransaction).where(FinanceTransaction.public_id == created.id))
    assert tx is not None and tx.event_id is None
    assert db.scalar(select(LedgerEntry.id).where(LedgerEntry.finance_transaction_id == tx.id)) == entries_before


def test_document_export_of_the_settlement_contains_only_event_bookings(db):
    from app.api.routes import documents as document_routes

    tenant, account, camp, kassier = _setup(db, "Termin Export")
    admin = make_current_user(tenant.id, role="admin")
    _create(db, kassier, account, "-33.30", event=camp, description="Lagerhaus")
    _create(db, kassier, account, "-44.40", description="Anderes")
    plain = document_routes.FormatExportRequest(
        document_type="transactions", format="csv", encrypt=False, params={"event_id": str(camp.public_id)},
    )
    # Abrechnung = mandantenweite Finanzdaten = «vertraulich»: nur verschlüsselt (K8)
    with pytest.raises(HTTPException) as unencrypted:
        document_routes.export_document_format(body=plain, db=db, user=admin)
    assert unencrypted.value.status_code == 409 and unencrypted.value.detail["code"] == "export_encryption_required"
    import io
    import uuid as _uuid

    import pyzipper

    password = "k8-" + _uuid.uuid4().hex
    body = plain.model_copy(update={"encrypt": True, "encryption": "zip", "password": password})
    response = document_routes.export_document_format(body=body, db=db, user=admin)
    with pyzipper.AESZipFile(io.BytesIO(response.body)) as archive:
        archive.setpassword(password.encode())
        content = archive.read(archive.namelist()[0]).decode("utf-8-sig")
    assert "Lagerhaus" in content
    assert "Anderes" not in content

    hidden = make_current_user(tenant.id, permissions=frozenset({"finances.read"}), max_classification=1)
    with pytest.raises(HTTPException) as caught:
        document_routes.export_document_format(body=body, db=db, user=hidden)
    assert caught.value.status_code in (403, 404)


def test_option_by_id_only_when_visible(db):
    tenant, account, camp, kassier = _setup(db, "Termin Vorbelegung")
    foreign = make_event(db, make_tenant(db, "Termin Vorbelegung B").id, title="Fremd")
    found = finance_routes.list_event_options(limit=30, q=None, event_id=camp.public_id, db=db, user=kassier)
    assert [option.title for option in found] == ["Sommerlager"]
    assert finance_routes.list_event_options(limit=30, q=None, event_id=foreign.public_id, db=db, user=kassier) == []
    assert finance_routes.list_event_options(limit=30, q=None, event_id=uuid.uuid4(), db=db, user=kassier) == []
