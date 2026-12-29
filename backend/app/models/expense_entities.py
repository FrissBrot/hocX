"""Auslagen (1.20 K13 FU4, Migration 3070_expense_claim, ``services/expense_service.py``).

``expense_claim`` = eigene Ausgaben einer Person zur Rückerstattung; ``expense_claim_line`` = Positionen;
``expense_claim_file`` = Belege. Entschieden wird über «Anfrage mit Entscheid» (``approval_request``, Art
``expense_claim``); bei der Freigabe entsteht eine erfasste Lieferantenrechnung (``supplier_invoice_id``).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

EXPENSE_STATUSES = ("draft", "submitted", "changes_requested", "approved", "rejected", "withdrawn")
EDITABLE_STATUSES = ("draft", "changes_requested")


class ExpenseClaim(Base):
    __tablename__ = "expense_claim"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    requested_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'"), default="draft")
    title: Mapped[str] = mapped_column(Text, nullable=False)
    project_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("project.id", ondelete="SET NULL"))
    payee_iban: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'CHF'"), default="CHF")
    total_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"), default=0)
    supplier_invoice_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("supplier_invoice.id"))
    # über einen persönlichen Auslagen-Link eingereicht (FU5)
    via_link_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("expense_link_token.id", ondelete="SET NULL"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), default=1)


class ExpenseClaimLine(Base):
    __tablename__ = "expense_claim_line"
    __table_args__ = (UniqueConstraint("claim_id", "position", name="uq_expense_claim_line_position"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    claim_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("expense_claim.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    spent_on: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    amount_rappen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expense_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_account.id"))


class ExpenseClaimFile(Base):
    __tablename__ = "expense_claim_file"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    claim_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("expense_claim.id", ondelete="CASCADE"), nullable=False)
    line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("expense_claim_line.id", ondelete="SET NULL"))
    stored_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="CASCADE"), nullable=False, unique=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ExpenseLinkToken(Base):
    """Persönlicher Auslagen-Link (1.20 K13 FU5, Migration 3050): nur der Hash des Tokens."""

    __tablename__ = "expense_link_token"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
