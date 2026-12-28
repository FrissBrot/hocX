"""Import-Stapel (1.19 I1, Migration 2090_event_import_batch).

Ein Eintrag je Importvorgang (Termine, seit 1.20 auch Mitglieder): wer, wann, Herkunft, Anzahl - nie Inhalte.
Termine tragen ``event.import_batch_id``, angelegte Personen ``app_user.import_batch_id``, Listen-Einträge
``list_entry.import_batch_id`` (Listen: ``services/list_import_batch_service.py``, Migration 3020; bei der Übernahme aus
«Dateien» hält der Stapel die Quelldatei ``source_stored_file_id`` - Verweis Datei <-> Liste, Entscheid O2). «Rückgängig» (30 Tage)
und Auflistung: ``services/event_import_batch_service.py`` bzw. ``services/member_import_batch_service.py``.
``ImportBatchChange`` hält je aktualisiertem Feld einer Person den alten und neuen Wert - nur für «Rückgängig»,
gelöscht danach bzw. nach Ablauf der Frist (Migration 3010_member_import_batch).
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Identity, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

IMPORT_BATCH_SOURCES = ("file", "text", "assistant", "image", "stored_file")


class ImportBatch(Base):
    __tablename__ = "import_batch"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_import_batch_tenant_id"),
        UniqueConstraint("id", "list_definition_id", name="uq_import_batch_id_list"),
        CheckConstraint("target IN ('event', 'participant', 'list')", name="ck_import_batch_target"),
        CheckConstraint("updated_count >= 0", name="ck_import_batch_updated"),
        CheckConstraint("source IN ('file', 'text', 'assistant', 'image', 'stored_file')", name="ck_import_batch_source"),
        CheckConstraint("(target = 'list') = (list_definition_id IS NOT NULL)", name="ck_import_batch_list_target"),
        ForeignKeyConstraint(["tenant_id", "list_definition_id"], ["list_definition.tenant_id", "list_definition.id"],
                             ondelete="CASCADE", name="fk_import_batch_list"),
        Index("idx_import_batch_list", "list_definition_id", text("created_at DESC"), postgresql_where=text("list_definition_id IS NOT NULL")),
        Index("idx_import_batch_source_file", "source_stored_file_id", postgresql_where=text("source_stored_file_id IS NOT NULL")),
        CheckConstraint("created_count >= 0 AND skipped_count >= 0", name="ck_import_batch_counts"),
        Index("idx_import_batch_tenant_created", "tenant_id", text("created_at DESC")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()")
    )
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    target: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'event'"), default="event")
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'file'"), default="file")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    # Mitglieder (1.20 I8): aktualisierte Personen; bei Terminen immer 0
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("app_user.id", ondelete="SET NULL"))
    undone_count: Mapped[int | None] = mapped_column(Integer)
    kept_count: Mapped[int | None] = mapped_column(Integer)
    # Listen (1.20, Migration 3020): Liste des Stapels und Quelldatei aus «Dateien»
    list_definition_id: Mapped[int | None] = mapped_column(BigInteger)
    source_stored_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("stored_file.id", ondelete="SET NULL"))


IMPORT_BATCH_CHANGE_FIELDS = ("first_name", "last_name", "display_name", "email", "joined_at", "nickname", "birthdate",
                              "phone_mobile", "street", "zip", "town", "address_extra", "country")


class ImportBatchChange(Base):
    """Alter und neuer Wert eines Felds, das ein Mitglieder-Import geändert hat (1.20 I8, nur für «Rückgängig»)."""

    __tablename__ = "import_batch_change"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "batch_id"], ["import_batch.tenant_id", "import_batch.id"], ondelete="CASCADE",
                             name="fk_import_batch_change_batch"),
        ForeignKeyConstraint(["tenant_id", "user_id"], ["app_user.tenant_id", "app_user.id"], ondelete="CASCADE",
                             name="fk_import_batch_change_user"),
        UniqueConstraint("batch_id", "user_id", "field", name="uq_import_batch_change_field"),
        CheckConstraint(
            "field IN (" + ", ".join(f"'{name}'" for name in IMPORT_BATCH_CHANGE_FIELDS) + ")", name="ck_import_batch_change_field",
        ),
        Index("idx_import_batch_change_user", "tenant_id", "user_id"),
        Index("idx_import_batch_change_age", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    batch_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    field: Mapped[str] = mapped_column(Text, nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
