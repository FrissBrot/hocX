"""Finanz-Archiv (1.19 B0): alte Buchhaltungen aus Excel/CSV als read-only Ablage neben der Buchhaltung.

``finance_archive_batch`` = ein Import-Stapel je (Buch, Geschäftsjahr) mit Ursprungsdatei, Zeitpunkt und Person;
``finance_archive_entry`` = die Zeilen dieses Stapels (Rohwerte, Rappen wo lesbar, Auffälligkeiten). Beide tragen
``tenant_id`` (RLS ``tenant_isolation``) und ``source='import'``. Zeilen sind unveränderlich (Trigger
``hocx_finance_archive_guard``, Migration finance_archive): ersetzen heisst Stapel löschen und neu importieren. Das
Archiv bucht nie ins Journal und wirkt nie auf Salden, Abschluss, Budgets oder Rechnungen. Schreiben nur über
``services/finance_archive_service.py``.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class FinanceArchiveBatch(Base):
    __tablename__ = "finance_archive_batch"
    __table_args__ = (
        UniqueConstraint("book_id", "year_start", name="uq_finance_archive_batch_year"),
        Index("idx_finance_archive_batch_tenant", "tenant_id", "book_id", "year_start"),
        CheckConstraint("source = 'import'", name="ck_finance_archive_batch_source"),
        CheckConstraint("year_start <= year_end", name="ck_finance_archive_batch_range"),
        CheckConstraint("source_format IN ('csv', 'xlsx')", name="ck_finance_archive_batch_format"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'import'"), default="import")
    year_label: Mapped[str] = mapped_column(Text, nullable=False)
    year_start: Mapped[date] = mapped_column(Date, nullable=False)
    year_end: Mapped[date] = mapped_column(Date, nullable=False)
    source_filename: Mapped[str] = mapped_column(Text, nullable=False)
    source_format: Mapped[str] = mapped_column(Text, nullable=False)
    # Zuordnung Zielfeld -> Spaltenkopf und Optionen (Datumsformat, Dezimalzeichen) - zur Nachvollziehbarkeit
    column_map: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    imported_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))


class FinanceArchiveEntry(Base):
    __tablename__ = "finance_archive_entry"
    __table_args__ = (
        Index("idx_finance_archive_entry_batch", "batch_id", "row_number"),
        Index("idx_finance_archive_entry_tenant", "tenant_id"),
        Index("idx_finance_archive_entry_account", "account_id", postgresql_where=text("account_id IS NOT NULL")),
        CheckConstraint("source = 'import'", name="ck_finance_archive_entry_source"),
        CheckConstraint("kind IN ('entry', 'sum', 'carry')", name="ck_finance_archive_entry_kind"),
        CheckConstraint("amount_rappen IS NULL OR abs(amount_rappen) <= 10000000000000", name="ck_finance_archive_entry_amount"),
        CheckConstraint("balance_rappen IS NULL OR abs(balance_rappen) <= 10000000000000", name="ck_finance_archive_entry_balance"),
        CheckConstraint(
            "char_length(description) <= 500 AND char_length(category) <= 200 AND char_length(date_raw) <= 100 "
            "AND char_length(amount_raw) <= 100 AND char_length(balance_raw) <= 100 AND char_length(receipt) <= 60",
            name="ck_finance_archive_entry_lengths",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    book_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_book.id"), nullable=False)
    batch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("finance_archive_batch.id", ondelete="CASCADE"), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'import'"), default="import")
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_date: Mapped[date | None] = mapped_column(Date)
    date_raw: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    category: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    # Kontovorschlag aus dem heutigen Kontenplan, beim Import bestätigt oder leer (nur Ertrag/Aufwand dieses Buchs)
    account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ledger_account.id", ondelete="SET NULL"))
    amount_rappen: Mapped[int | None] = mapped_column(BigInteger)
    amount_raw: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    balance_rappen: Mapped[int | None] = mapped_column(BigInteger)
    balance_raw: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    receipt: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"), default="")
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'entry'"), default="entry")
    warnings: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"), default=list)
