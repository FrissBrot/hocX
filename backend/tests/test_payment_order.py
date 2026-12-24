"""Zahlungsaufträge (pain.001-Export, Paket 9): Dienstlogik, Validierung, Export-Gültigkeit und
Mandanten-/Buch-Isolation (RLS + Zeilen-Wächter).

Läuft in der äusseren Testtransaktion (conftest.db); RLS wird wie in test_tenant_rls per
``SET LOCAL ROLE hocx_app`` + ``bind_tenant_scope`` geprüft.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
from lxml import etree
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.tenant_scope import bind_tenant_scope
from app.models.entities import PaymentOrder, PaymentOrderLine
from app.schemas.payment_order import PaymentOrderCreate, PaymentOrderLineWrite, PaymentOrderUpdate
from app.services import finance_book_service, payment_order_service as svc
from tests.factories import make_tenant

_XSD = Path(__file__).parent / "fixtures" / "pain001" / "pain.001.001.09.xsd"
_QR_IBAN = "CH4431999123000889012"
_IBAN = "CH9300762011623852957"
_QRR = "210000000003139471430009017"
_SCOR = "RF18539007547034"


@contextmanager
def as_app(db: Session, tenant_id: int | None):
    db.flush()
    db.expire_all()
    db.execute(text("SET LOCAL ROLE hocx_app"))
    bind_tenant_scope(db, tenant_id)
    try:
        yield
    finally:
        bind_tenant_scope(db, None)
        db.execute(text("RESET ROLE"))
        db.expire_all()


def _line(iban=_IBAN, ref_type="NON", reference=None, message="Miete", amount=12000, name="Empfänger AG"):
    return PaymentOrderLineWrite(
        creditor_name=name, creditor_street="Weg", creditor_building="2",
        creditor_postal_code="3000", creditor_town="Bern", creditor_country="CH",
        creditor_iban=iban, amount_rappen=amount, reference_type=ref_type,
        reference=reference, message=message,
    )


def _create(db, tenant_id, lines=()):
    book = finance_book_service.ensure_default(db, tenant_id)
    payload = PaymentOrderCreate(title="Dezember", debtor_name="Musterverein",
                                 debtor_iban=_IBAN, execution_date=date(2026, 12, 31), lines=list(lines))
    return svc.create_order(db, tenant_id, book.id, payload, actor_user_id=None)


# --- Dienst / Validierung ----------------------------------------------------------------------

def test_create_order_with_lines(db):
    t = make_tenant(db, name="PO A").id
    order = _create(db, t, (
        _line(_QR_IBAN, "QRR", _QRR, None),
        _line(_IBAN, "SCOR", _SCOR, None),
        _line(_IBAN, "NON", None, "Saalmiete"),
    ))
    lines = svc.get_lines(db, order)
    assert [line.position for line in lines] == [1, 2, 3]
    total, count = svc.order_totals(db, order)
    assert count == 3 and total == 36000
    assert lines[0].reference == _QRR and lines[2].reference is None


def test_validate_line_rejections(db):
    with pytest.raises(svc.PaymentOrderError):
        svc.validate_line_fields(creditor_iban="CH0000000000000000000", reference_type="NON", reference=None, message=None)
    with pytest.raises(svc.PaymentOrderError):
        svc.validate_line_fields(creditor_iban=_IBAN, reference_type="QRR", reference=_QRR, message=None)  # QRR ohne QR-IBAN
    with pytest.raises(svc.PaymentOrderError):
        svc.validate_line_fields(creditor_iban=_QR_IBAN, reference_type="SCOR", reference=_SCOR, message=None)
    with pytest.raises(svc.PaymentOrderError):
        svc.validate_line_fields(creditor_iban=_QR_IBAN, reference_type="NON", reference=None, message=None)  # QR-IBAN braucht QRR
    # gültig:
    svc.validate_line_fields(creditor_iban=_QR_IBAN, reference_type="QRR", reference=_QRR, message=None)


def test_update_and_delete_line(db):
    t = make_tenant(db, name="PO B").id
    order = _create(db, t, (_line(),))
    line = svc.get_lines(db, order)[0]
    svc.update_line(db, order, line.public_id, _line(amount=9999, message="Neu"))
    assert svc.get_lines(db, order)[0].amount_rappen == 9999
    svc.delete_line(db, order, line.public_id)
    assert svc.order_totals(db, order)[1] == 0


def test_add_line_appends_position(db):
    t = make_tenant(db, name="PO C").id
    order = _create(db, t, (_line(),))
    svc.add_line(db, order, _line(amount=500))
    assert [line.position for line in svc.get_lines(db, order)] == [1, 2]


def test_create_rejects_debtor_qr_iban(db):
    t = make_tenant(db, name="PO QR").id
    book = finance_book_service.ensure_default(db, t)
    payload = PaymentOrderCreate(title="X", debtor_name="V", debtor_iban=_QR_IBAN, lines=[])
    with pytest.raises(svc.PaymentOrderError) as exc:
        svc.create_order(db, t, book.id, payload, actor_user_id=None)
    assert exc.value.code == "debtor_qr_iban"


def test_message_not_stored_for_structured_reference(db):
    t = make_tenant(db, name="PO Msg").id
    # QRR-Zeile mit zusätzlicher Mitteilung: die Mitteilung wird nicht gespeichert (würde beim Export
    # nicht ausgegeben), die QRR-Referenz bleibt.
    order = _create(db, t, (
        PaymentOrderLineWrite(creditor_name="A", creditor_postal_code="3000", creditor_town="Bern",
                              creditor_iban=_QR_IBAN, amount_rappen=100, reference_type="QRR",
                              reference=_QRR, message="sollte verschwinden"),
    ))
    line = svc.get_lines(db, order)[0]
    assert line.message is None and line.reference == _QRR


def test_update_order_bad_iban(db):
    t = make_tenant(db, name="PO D").id
    order = _create(db, t, (_line(),))
    with pytest.raises(svc.PaymentOrderError):
        # Längengültig, Prüfziffer falsch → erreicht die Mod-97-Prüfung im Dienst.
        svc.update_order(db, order, PaymentOrderUpdate(title="X", debtor_name="V", debtor_iban="CH0000000000000000000"), actor_user_id=None)


# --- Export: gültige pain.001 ------------------------------------------------------------------

def test_build_export_validates_against_xsd(db):
    t = make_tenant(db, name="PO E").id
    order = _create(db, t, (
        _line(_QR_IBAN, "QRR", _QRR, None),
        _line(_IBAN, "SCOR", _SCOR, None),
        _line(_IBAN, "NON", None, "Platzmiete"),
    ))
    filename, xml = svc.build_export(db, order)
    assert filename.endswith(".xml")
    schema = etree.XMLSchema(etree.parse(str(_XSD)))
    assert schema.validate(etree.fromstring(xml)), schema.error_log
    db.refresh(order)
    assert order.status == "exported" and order.exported_at is not None


def test_build_export_empty_rejected(db):
    t = make_tenant(db, name="PO F").id
    order = _create(db, t, ())
    with pytest.raises(svc.PaymentOrderError):
        svc.build_export(db, order)


# --- Mandanten-/Buch-Isolation (RLS + Zeilen-Wächter) ------------------------------------------

def test_rls_cross_tenant_isolation(db):
    a = make_tenant(db, name="PO RLS A").id
    b = make_tenant(db, name="PO RLS B").id
    order_a = _create(db, a, (_line(),))
    order_a_id = order_a.id
    line_a_id = svc.get_lines(db, order_a)[0].id
    db.flush()
    # Mandant B sieht die Zeilen von A nicht.
    with as_app(db, b):
        assert db.scalar(select(func.count()).select_from(PaymentOrder).where(PaymentOrder.id == order_a_id)) == 0
        assert db.scalar(select(func.count()).select_from(PaymentOrderLine).where(PaymentOrderLine.id == line_a_id)) == 0
    # Mandant A sieht sie.
    with as_app(db, a):
        assert db.scalar(select(func.count()).select_from(PaymentOrder).where(PaymentOrder.id == order_a_id)) == 1


def test_rls_rejects_write_into_other_tenant(db):
    a = make_tenant(db, name="PO RLS C").id
    b = make_tenant(db, name="PO RLS D").id
    book_a_id = finance_book_service.ensure_default(db, a).id
    db.flush()
    with as_app(db, b):
        with pytest.raises(DBAPIError):
            with db.begin_nested():
                db.execute(
                    text("INSERT INTO payment_order (tenant_id, book_id, title, debtor_name, debtor_iban) "
                         "VALUES (:t, :b, 'X', 'V', :iban)"),
                    {"t": a, "b": book_a_id, "iban": _IBAN},
                )


def test_line_tenant_guard_blocks_mismatch(db):
    a = make_tenant(db, name="PO G").id
    b = make_tenant(db, name="PO H").id
    order_a_id = _create(db, a, ()).id
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(
                text("INSERT INTO payment_order_line (tenant_id, order_id, position, creditor_name, "
                     "creditor_postal_code, creditor_town, creditor_iban, amount_rappen, reference_type) "
                     "VALUES (:t, :o, 1, 'X', '3000', 'Bern', :iban, 100, 'NON')"),
                {"t": b, "o": order_a_id, "iban": _IBAN},  # fremder tenant_id am Kind
            )


def test_export_ohne_ausfuehrungsdatum_nimmt_schweizer_datum(db, monkeypatch):
    """22.12. 23:30 UTC = 23.12. 00:30 Schweizer Zeit: ohne Ausführungsdatum gehört das Schweizer
    «heute» in die pain.001 (``date.today()`` liefert im Container UTC, also den Vortag - die Bank
    lehnt ein Datum in der Vergangenheit ab)."""
    import app.core.swiss_date as swiss_mod
    from datetime import UTC, datetime

    t = make_tenant(db, name="PO Mitternacht").id
    order = _create(db, t, (_line(),))
    order.execution_date = None
    db.flush()
    instant = datetime(2026, 12, 22, 23, 30, tzinfo=UTC)

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    monkeypatch.setattr(swiss_mod, "datetime", FrozenDatetime)
    _, xml = svc.build_export(db, order, mark_exported=False)
    assert b"<Dt>2026-12-23</Dt>" in xml
