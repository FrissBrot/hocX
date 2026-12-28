"""Lieferantenrechnungen (Kreditoren, 1.19 GP6, Migration 2100).

Kopf ``supplier_invoice`` (brutto erfasst, Zahlungsangaben als Schnappschuss), Zeilen ``supplier_invoice_line``
(Aufwandkonto, Termin, Projekt, Vorsteuer) und Zahlungen ``supplier_invoice_payment`` (nur anhängen). Schreiben nur über
``services/supplier_invoice_service.py``; Invarianten zusätzlich als DB-Constraints/Trigger (Migration 2100).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, Date, DateTime, FetchedValue, ForeignKey, Integer, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

SUPPLIER_INVOICE_STATUSES = ("draft", "open", "partially_paid", "paid", "cancelled")
OPEN_STATUSES = ("open", "partially_paid")


class SupplierInvoice(Base):
    __tablename__ = "supplier_invoice"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    number: Mapped[str | None] = mapped_column(Text, server_default=FetchedValue(), server_onupdate=FetchedValue())
    number_year: Mapped[int | None] = mapped_column(Integer, server_default=FetchedValue(), server_onupdate=FetchedValue())
    number_seq: Mapped[int | None] = mapped_column(Integer, server_default=FetchedValue(), server_onupdate=FetchedValue())
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"), default="draft")
    partner_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    supplier_reference: Mapped[str | None] = mapped_column(Text)
    supplier_reference_key: Mapped[str | None] = mapped_column(Text)
    invoice_date: Mapped[date | None] = mapped_column(Date)
    # MWST-Datum (2260): Rechnungsdatum, oder - liegt es in einer gesperrten Periode (Jahresabschluss, «MWST abgerechnet
    # bis») - der erste offene Tag danach; massgebend für Aufwand-/Vorsteuerbuchung und Vorsteuer-Auswertung
    vat_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CHF'"), default="CHF")
    total_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    net_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    vat_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    paid_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    vat_breakdown: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    input_vat_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_account.id"))
    creditor_name: Mapped[str | None] = mapped_column(Text)
    creditor_street: Mapped[str | None] = mapped_column(Text)
    creditor_building: Mapped[str | None] = mapped_column(Text)
    creditor_postal_code: Mapped[str | None] = mapped_column(Text)
    creditor_town: Mapped[str | None] = mapped_column(Text)
    creditor_country: Mapped[str | None] = mapped_column(Text)
    creditor_iban: Mapped[str | None] = mapped_column(Text)
    address_protected: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    reference_type: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'NON'"), default="NON")
    reference: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    # 2150: «Vorsteuer laut Beleg» je Satz [{code, rate_bp, vat_rappen}] und Skonto-Bedingung (beides eingefroren)
    vat_declared: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    discount_bp: Mapped[int | None] = mapped_column(Integer)
    discount_until: Mapped[date | None] = mapped_column(Date)
    ledger_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id"))
    cancel_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id"))
    # 2190: Eröffnung des offenen Teils nach Kassenbuch → doppelt (finance_open_items); danach Kreditoren-Weg wie erfasst
    opening_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id"))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    cancelled_on: Mapped[date | None] = mapped_column(Date)
    cancelled_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    captured_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)
    # Wer den Entwurf angelegt oder bearbeitet hat (2440): von der Vier-Augen-Freigabe ausgeschlossen; nach dem Erfassen
    # eingefroren (Trigger trg_supplier_invoice_editors_frozen)
    draft_editor_ids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger), nullable=False, server_default=text("'{}'"), default=list)


class SupplierInvoiceLine(Base):
    __tablename__ = "supplier_invoice_line"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("supplier_invoice.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    net_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    vat_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    vat_code: Mapped[str | None] = mapped_column(Text)
    vat_rate_bp: Mapped[int | None] = mapped_column(Integer)
    expense_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ledger_account.id"), nullable=False)
    event_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("event.id", ondelete="SET NULL"))
    project_id: Mapped[int | None] = mapped_column(BigInteger)


class SupplierInvoicePayment(Base):
    __tablename__ = "supplier_invoice_payment"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("supplier_invoice.id", ondelete="CASCADE"), nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    finance_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("finance_account.id"))
    transaction_ids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger), nullable=False, server_default=text("'{}'"), default=list)
    booked_split: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    reversed_payment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("supplier_invoice_payment.id"))
    # 2150: payment (Geld) | discount (Skonto) | write_off (Abschreibung); Minderungen doppisch mit eigener Buchung
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'payment'"), default="payment")
    ledger_entry_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_entry.id"))
    vat_breakdown: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # Anteil einer Minderung an Aufwand je Zeile und Vorsteuer {"lines": [{position, rappen}], "vat_rappen"} (beide Methoden)
    reduction_split: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
