"""Kassenübergabe-Assistent (Paket 6, hocX 1.18) - Dienstlogik, Snapshot, Bestätigung, Routen.

Qualitätsregel Finanzen: Rappen-Ganzzahlen, **unabhängige Nachrechnung** des Saldo-Snapshots (zweite,
einfache Python-Summe direkt auf den Rohbuchungen), Property-Test über zufällige Buchungsfolgen,
Unveränderlichkeit nach der Bestätigung (DB-Trigger), fälschungssicherer Akteur (serverseitig),
Mandanten-/Buch-Isolation. Beträge nie Float.
"""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import text

from app.api.routes import finance_handover as routes
from app.models.entities import CashHandover, CashHandoverLine, FinanceTransaction
from app.schemas.finance_handover import HandoverConfirm, HandoverCreate, HandoverNoteUpdate
from app.services import finance_book_service, finance_handover_service, ledger_service
from app.services.event_service import swiss_today
from app.services.finance_handover_service import HandoverError
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_finance_account,
    make_participant,
    make_tenant,
)

TODAY = swiss_today()


def _flush_triggers(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _add_tx(db, account, amount: str, on: date, *, category_id: int | None = None) -> None:
    """Einfache Buchung (Kassenbuch-Stil) direkt anlegen; der Spiegel-Trigger bucht sie ins Hauptbuch.
    book_id explizit wie im Dienst (der Trigger füllt/prüft es zusätzlich)."""
    db.add(
        FinanceTransaction(
            account_id=account.id, book_id=account.book_id, amount=Decimal(amount),
            description="Buchung", transaction_date=on, category_id=category_id,
        )
    )
    db.flush()


def _setup(db, *, method: str = "cashbook", features=("finance",)):
    tenant = make_tenant(db, "Übergabe", features=GRANDFATHERED_FEATURES + features)
    admin = make_current_user(tenant.id, role="kassier", features=frozenset(DEFAULT_TEST_FEATURES | set(features)))
    book = finance_book_service.ensure_default(db, tenant.id)
    if method == "double":
        book.method, book.chart = "double", "jugendverein"
        ledger_service.ensure_chart(db, book.id)
        ledger_service.apply_template(db, book.id, "jugendverein")
        db.flush()
    return tenant, admin, book


def _independent_balance(db, account_id: int, as_of: date) -> int:
    """Zweite, unabhängige Nachrechnung in reinem Python: Summe der Rohbeträge (Decimal → Rappen) aller
    Buchungen des Kontos mit Datum <= Stichtag. Bewusst ohne SQL-SUM/ROUND des Produktcodes."""
    rows = db.execute(
        text("SELECT amount, transaction_date FROM finance_transaction WHERE account_id = :a"),
        {"a": account_id},
    ).all()
    total = 0
    for amount, tx_date in rows:
        if tx_date <= as_of:
            total += int((Decimal(amount) * 100).to_integral_value())
    return total


# ── Snapshot: unabhängige Nachrechnung ───────────────────────────────────────────

def test_snapshot_matches_independent_recompute_cashbook(db):
    tenant, admin, book = _setup(db)
    kasse = make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    bank = make_finance_account(db, tenant.id, "Bank", book_id=book.id)
    _add_tx(db, kasse, "500.00", date(TODAY.year, 1, 10))
    _add_tx(db, kasse, "-120.55", date(TODAY.year, 2, 1))
    _add_tx(db, kasse, "30.05", TODAY + timedelta(days=5))  # nach dem Stichtag: zählt nicht
    _add_tx(db, bank, "1000.00", date(TODAY.year, 1, 15))
    _add_tx(db, bank, "-1000.00", date(TODAY.year, 1, 20))  # «Storno»-artige Gegenbuchung
    _flush_triggers(db)

    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name="Alt", incoming_name="Neu", note=None,
    )
    _flush_triggers(db)
    by_account = {line.finance_account_id: line.balance_rappen for line in finance_handover_service.lines(db, handover)}
    assert by_account[kasse.id] == 50_000 - 12_055
    assert by_account[bank.id] == 0
    # gegen die unabhängige Nachrechnung UND gegen die SQL-Funktion des Dienstes
    assert by_account[kasse.id] == _independent_balance(db, kasse.id, TODAY)
    assert by_account[bank.id] == _independent_balance(db, bank.id, TODAY)
    live = finance_handover_service.money_account_balances(db, book.id, TODAY)
    assert live[kasse.id] == by_account[kasse.id]
    # Hauptbuch-Invarianten bleiben unberührt
    assert ledger_service.verify(db, tenant.id).ok


def test_snapshot_covers_all_money_accounts_including_zero(db):
    tenant, admin, book = _setup(db)
    make_finance_account(db, tenant.id, "Leer", book_id=book.id)
    used = make_finance_account(db, tenant.id, "Benutzt", book_id=book.id)
    _add_tx(db, used, "42.00", TODAY)
    _flush_triggers(db)
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
    )
    _flush_triggers(db)
    assert len(finance_handover_service.lines(db, handover)) == 2  # auch das leere Konto mit 0


def test_snapshot_works_for_double_book(db):
    tenant, admin, book = _setup(db, method="double", features=("finance", "accounting"))
    kasse = make_finance_account(db, tenant.id, "Kasse doppisch", book_id=book.id)
    _add_tx(db, kasse, "300.00", TODAY)
    _flush_triggers(db)
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
    )
    _flush_triggers(db)
    by_account = {line.finance_account_id: line.balance_rappen for line in finance_handover_service.lines(db, handover)}
    assert by_account[kasse.id] == 30_000 == _independent_balance(db, kasse.id, TODAY)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(
    entries=st.lists(
        st.tuples(
            st.integers(min_value=-500_000, max_value=500_000),  # Rappen
            st.integers(min_value=-40, max_value=40),  # Tage relativ zum Stichtag
        ),
        min_size=0, max_size=25,
    )
)
def test_property_snapshot_equals_independent_sum(db, entries):
    tenant, admin, book = _setup(db)
    kasse = make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    for rappen, day_offset in entries:
        amount = (Decimal(rappen) / Decimal(100)).quantize(Decimal("0.01"))
        _add_tx(db, kasse, str(amount), TODAY + timedelta(days=day_offset))
    _flush_triggers(db)
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
    )
    _flush_triggers(db)
    line = finance_handover_service.lines(db, handover)[0]
    assert line.balance_rappen == _independent_balance(db, kasse.id, TODAY)


# ── Bestätigung: beide Seiten, Akteur serverseitig ───────────────────────────────

def test_confirm_both_sides_freezes_and_stamps_actor(db):
    tenant, admin, book = _setup(db)
    make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    second_actor = make_participant(db, tenant.id, display_name="Neue Kassierin")
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name="Alt", incoming_name="Neu", note=None,
    )
    finance_handover_service.confirm(db, handover, side="outgoing", actor_user_id=admin.user_id)
    assert handover.status == "open"  # erst eine Seite
    assert handover.outgoing_confirmed_by == admin.user_id and handover.outgoing_confirmed_at is not None
    finance_handover_service.confirm(db, handover, side="incoming", actor_user_id=second_actor.id)
    assert handover.status == "confirmed"
    assert handover.incoming_confirmed_by == second_actor.id  # Akteur je Seite serverseitig gesetzt
    assert handover.confirmed_at is not None


def test_confirm_same_side_twice_rejected(db):
    tenant, admin, book = _setup(db)
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
    )
    finance_handover_service.confirm(db, handover, side="outgoing", actor_user_id=admin.user_id)
    with pytest.raises(HandoverError) as exc:
        finance_handover_service.confirm(db, handover, side="outgoing", actor_user_id=admin.user_id)
    assert exc.value.code == "already_confirmed"


# ── Unveränderlichkeit nach der Bestätigung (DB-Trigger) ─────────────────────────

def _confirm_both(db, handover, admin):
    finance_handover_service.confirm(db, handover, side="outgoing", actor_user_id=admin.user_id)
    finance_handover_service.confirm(db, handover, side="incoming", actor_user_id=admin.user_id)
    _flush_triggers(db)


def test_confirmed_handover_is_immutable(db):
    tenant, admin, book = _setup(db)
    make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
    )
    _confirm_both(db, handover, admin)
    handover.note = "nachträglich"
    with pytest.raises(Exception) as exc:  # noqa: PT011 - DB-Trigger HX027
        db.flush()
    assert "HX027" in str(exc.value)
    db.rollback()


def test_confirmed_snapshot_line_is_immutable(db):
    tenant, admin, book = _setup(db)
    make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
    )
    _confirm_both(db, handover, admin)
    line = finance_handover_service.lines(db, handover)[0]
    with pytest.raises(Exception) as exc:  # noqa: PT011 - DB-Trigger HX028 (Löschen einer eingefrorenen Zeile)
        db.execute(text("DELETE FROM cash_handover_line WHERE id = :i"), {"i": line.id})
        db.flush()
    assert "HX028" in str(exc.value)
    db.rollback()


# ── Neuberechnung / Abbrechen ────────────────────────────────────────────────────

def test_refresh_recomputes_and_clears_confirmations(db):
    tenant, admin, book = _setup(db)
    kasse = make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    _add_tx(db, kasse, "100.00", TODAY)
    _flush_triggers(db)
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
    )
    finance_handover_service.confirm(db, handover, side="outgoing", actor_user_id=admin.user_id)
    _flush_triggers(db)
    # rückdatierte Buchung → eingefrorener Snapshot driftet
    _add_tx(db, kasse, "50.00", TODAY)
    _flush_triggers(db)
    finance_handover_service.refresh_snapshot(db, handover, actor_user_id=admin.user_id)
    _flush_triggers(db)
    line = finance_handover_service.lines(db, handover)[0]
    assert line.balance_rappen == 15_000
    assert handover.outgoing_confirmed_at is None  # Bestätigung zurückgesetzt


def test_refresh_blocked_after_confirmation(db):
    tenant, admin, book = _setup(db)
    make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
    )
    _confirm_both(db, handover, admin)
    with pytest.raises(HandoverError) as exc:
        finance_handover_service.refresh_snapshot(db, handover, actor_user_id=admin.user_id)
    assert exc.value.code == "not_open"


def test_cancel_blocks_further_changes(db):
    tenant, admin, book = _setup(db)
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
    )
    finance_handover_service.cancel(db, handover, actor_user_id=admin.user_id)
    _flush_triggers(db)
    assert handover.status == "cancelled"
    with pytest.raises(HandoverError) as exc:
        finance_handover_service.confirm(db, handover, side="outgoing", actor_user_id=admin.user_id)
    assert exc.value.code == "not_open"


def test_party_name_frozen_from_person(db):
    tenant, admin, book = _setup(db)
    person = make_participant(db, tenant.id, display_name="Rita Kassier")
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=person.public_id, incoming_person_id=None, outgoing_name=None, incoming_name="Frei", note=None,
    )
    assert handover.outgoing_name == "Rita Kassier" and handover.outgoing_person_id == person.id
    assert handover.incoming_name == "Frei" and handover.incoming_person_id is None


# ── Mandanten-/Buch-Isolation ────────────────────────────────────────────────────

def test_cross_tenant_handover_not_visible(db):
    tenant_a, admin_a, book_a = _setup(db)
    handover = finance_handover_service.create_handover(
        db, tenant_a.id, actor_user_id=admin_a.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
    )
    tenant_b = make_tenant(db, "Fremd", features=GRANDFATHERED_FEATURES + ("finance",))
    assert finance_handover_service.get_handover(db, tenant_b.id, handover.public_id) is None
    assert finance_handover_service.get_handover(db, tenant_a.id, handover.public_id) is not None


def test_foreign_person_rejected(db):
    tenant_a, admin_a, book_a = _setup(db)
    tenant_b = make_tenant(db, "Fremd", features=GRANDFATHERED_FEATURES + ("finance",))
    foreign = make_participant(db, tenant_b.id, display_name="Fremd")
    with pytest.raises(HandoverError) as exc:
        finance_handover_service.create_handover(
            db, tenant_a.id, actor_user_id=admin_a.user_id, book_public_id=None, as_of=TODAY,
            outgoing_person_id=foreign.public_id, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
        )
    assert exc.value.code == "person_not_found"


def test_line_guard_rejects_account_from_other_book(db):
    tenant, admin, book = _setup(db)
    other = finance_book_service.create_book(
        db, tenant.id, name="Zweitbuch", method="cashbook", chart=None, currency=None, actor_user_id=admin.user_id
    )
    other_acc = make_finance_account(db, tenant.id, "Fremdkonto", book_id=other.id)
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=admin.user_id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=None, incoming_person_id=None, outgoing_name=None, incoming_name=None, note=None,
    )
    _flush_triggers(db)
    with pytest.raises(Exception) as exc:  # noqa: PT011 - DB-Trigger HX026
        db.add(CashHandoverLine(
            tenant_id=tenant.id, book_id=book.id, handover_id=handover.id,
            finance_account_id=other_acc.id, balance_rappen=0, account_name="x", currency="CHF",
        ))
        db.flush()
    assert "HX026" in str(exc.value)
    db.rollback()


# ── Routen: Rechte, Feature, Step-up ─────────────────────────────────────────────

def test_route_create_and_list_and_get(db):
    tenant, admin, book = _setup(db)
    make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    created = routes.create_handover(
        HandoverCreate(as_of_date=TODAY, outgoing_name="Alt", incoming_name="Neu"), book=None, db=db, user=admin
    )
    _flush_triggers(db)
    assert created.status == "open" and len(created.lines) == 1
    listing = routes.list_handovers(book=None, db=db, user=admin)
    assert any(item.id == created.id for item in listing)
    detail = routes.get_handover(created.id, db=db, user=admin)
    assert detail.id == created.id


def test_route_confirm_requires_fresh_auth(db):
    tenant, admin, book = _setup(db)
    make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    created = routes.create_handover(HandoverCreate(as_of_date=TODAY), book=None, db=db, user=admin)
    _flush_triggers(db)
    admin.auth_time = datetime.now(UTC) - timedelta(hours=6)  # Step-up abgelaufen
    with pytest.raises(HTTPException) as exc:
        routes.confirm_handover(created.id, HandoverConfirm(side="outgoing"), db=db, user=admin)
    assert exc.value.status_code == 403


def test_route_confirm_flow(db):
    tenant, admin, book = _setup(db)
    make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    created = routes.create_handover(HandoverCreate(as_of_date=TODAY), book=None, db=db, user=admin)
    _flush_triggers(db)
    routes.confirm_handover(created.id, HandoverConfirm(side="outgoing"), db=db, user=admin)
    _flush_triggers(db)
    result = routes.confirm_handover(created.id, HandoverConfirm(side="incoming"), db=db, user=admin)
    _flush_triggers(db)
    assert result.both_confirmed and result.status == "confirmed"


def test_route_requires_manage_permission(db):
    tenant, admin, book = _setup(db)
    reader = make_current_user(tenant.id, role="reader", features=frozenset({"finance"}))
    with pytest.raises(HTTPException) as exc:
        routes.create_handover(HandoverCreate(as_of_date=TODAY), book=None, db=db, user=reader)
    assert exc.value.status_code == 403


def test_route_note_update_only_open(db):
    tenant, admin, book = _setup(db)
    make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    created = routes.create_handover(HandoverCreate(as_of_date=TODAY), book=None, db=db, user=admin)
    _flush_triggers(db)
    updated = routes.update_note(created.id, HandoverNoteUpdate(note="Kassenstand geprüft"), db=db, user=admin)
    assert updated.note == "Kassenstand geprüft"


def test_handover_confirm_registered_as_stepup_action():
    from app.services import finance_confirm

    assert "finance.handover_confirm" in finance_confirm.ACTIONS


# ── Recht auf Vergessen: Person löschen trotz bestätigter Übergabe ───────────────

def test_deleting_a_confirming_person_nulls_the_reference_and_keeps_the_frozen_record(db):
    """Eine bestätigte Übergabe darf die Löschung der bestätigenden/erstellenden Person (Recht auf
    Vergessen) nicht blockieren: der Frozen-Guard ist spaltengenau, die FK werden SET NULL, der
    eingefrorene Beleg (Zeitstempel, Namen, Saldi) bleibt wahr."""
    tenant, admin, book = _setup(db)
    make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    person = make_participant(db, tenant.id, display_name="Rita Kassier")
    handover = finance_handover_service.create_handover(
        db, tenant.id, actor_user_id=person.id, book_public_id=None, as_of=TODAY,
        outgoing_person_id=person.public_id, incoming_person_id=None, outgoing_name=None, incoming_name="Neu", note=None,
    )
    finance_handover_service.confirm(db, handover, side="outgoing", actor_user_id=person.id)
    finance_handover_service.confirm(db, handover, side="incoming", actor_user_id=person.id)
    _flush_triggers(db)
    assert handover.status == "confirmed"
    confirmed_at = handover.confirmed_at
    frozen_name = handover.outgoing_name

    # Person hart löschen (wie participant_service.delete_participant); SET NULL feuert ein UPDATE auf
    # cash_handover - der spaltengenaue Frozen-Guard muss es durchlassen.
    db.delete(person)
    db.flush()
    db.refresh(handover)
    assert handover.status == "confirmed"  # Übergabe lebt weiter
    assert handover.outgoing_person_id is None
    assert handover.outgoing_confirmed_by is None
    assert handover.incoming_confirmed_by is None
    assert handover.created_by is None
    assert handover.confirmed_at == confirmed_at  # Zeitstempel bleibt
    assert handover.outgoing_name == frozen_name  # eingefrorener Name bleibt
    assert handover.outgoing_confirmed_at is not None


# ── Drift-Erkennung (Sicherheitsnetz vor dem Bestätigen) ─────────────────────────

def _tx_id(db, account_id: int) -> int:
    return int(db.scalar(text("SELECT id FROM finance_transaction WHERE account_id = :a ORDER BY id DESC LIMIT 1"), {"a": account_id}))


def test_drift_detected_when_a_pre_cutoff_booking_is_deleted_after_snapshot(db):
    tenant, admin, book = _setup(db)
    kasse = make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    _add_tx(db, kasse, "100.00", TODAY)
    _flush_triggers(db)
    created = routes.create_handover(HandoverCreate(as_of_date=TODAY), book=None, db=db, user=admin)
    _flush_triggers(db)
    assert created.has_drift is False
    tx_id = _tx_id(db, kasse.id)
    db.execute(text("DELETE FROM finance_transaction WHERE id = :i"), {"i": tx_id})
    _flush_triggers(db)
    fresh = routes.get_handover(created.id, db=db, user=admin)
    assert fresh.has_drift is True
    line = fresh.lines[0]
    assert line.balance_rappen == 10_000 and line.live_balance_rappen == 0 and line.drift_rappen == -10_000


def test_drift_detected_for_a_backdated_booking_on_an_account_added_after_snapshot(db):
    tenant, admin, book = _setup(db)
    kasse = make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    _add_tx(db, kasse, "100.00", TODAY)
    _flush_triggers(db)
    created = routes.create_handover(HandoverCreate(as_of_date=TODAY), book=None, db=db, user=admin)
    _flush_triggers(db)
    # neues Geldkonto mit rückdatierter Buchung (<= Stichtag), nach dem Einfrieren
    neu = make_finance_account(db, tenant.id, "Bank neu", book_id=book.id)
    _add_tx(db, neu, "250.00", TODAY)
    _flush_triggers(db)
    fresh = routes.get_handover(created.id, db=db, user=admin)
    assert fresh.has_drift is True


def test_route_read_only_finance_still_lists_and_reads_handovers(db):
    """Abo «nur noch lesend» (Downgrade): Lesen bleibt erlaubt (permissions/features.json), also auch
    die Übergabeliste und -details; Schreiben bleibt gesperrt."""
    import dataclasses

    tenant, admin, book = _setup(db)
    make_finance_account(db, tenant.id, "Kasse", book_id=book.id)
    created = routes.create_handover(HandoverCreate(as_of_date=TODAY), book=None, db=db, user=admin)
    _flush_triggers(db)
    read_only = dataclasses.replace(
        admin, current_tenant_features=frozenset(admin.current_tenant_features - {"finance"}),
        current_tenant_read_only_features=frozenset({"finance"}),
    )
    assert any(item.id == created.id for item in routes.list_handovers(book=None, db=db, user=read_only))
    assert routes.get_handover(created.id, db=db, user=read_only).id == created.id
    with pytest.raises(HTTPException) as blocked:
        routes.update_note(created.id, HandoverNoteUpdate(note="x"), db=db, user=read_only)
    assert blocked.value.status_code == 403
