"""ORM-Modelle der Admin-Handaktionen (hocX 1.10, Plan Admin-Panel §6.2-6.4; Migrationen 0440-0442)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TenantAdminNote(Base):
    """Interne Notiz eines Plattform-Admins zu einem Mandanten (0440). Nur im Adminportal sichtbar,
    hängt am Mandanten (CASCADE) und gehört zu seinem Export, nie in einen CSV-Export."""

    __tablename__ = "tenant_admin_note"
    __table_args__ = (
        CheckConstraint("char_length(btrim(body)) BETWEEN 1 AND 2000", name="ck_tenant_admin_note_body"),
        Index("idx_tenant_admin_note_tenant", "tenant_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True, server_default=text("uuidv7()"))
    tenant_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tenant.id", ondelete="CASCADE"), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    updated_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))


class SystemErrorGroup(Base):
    """Fehlergruppe je Fingerabdruck (Typ + normalisierte Route) mit Status (0441). Angelegt und
    nachgeführt vom Trigger auf system_error_log; der Status kommt aus dem Adminportal."""

    __tablename__ = "system_error_group"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'resolved', 'ignored')", name="ck_system_error_group_status"),
        CheckConstraint("note IS NULL OR char_length(note) <= 500", name="ck_system_error_group_note"),
    )

    fingerprint: Mapped[str] = mapped_column(Text, primary_key=True)
    error_type: Mapped[str] = mapped_column(Text, nullable=False)
    route: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"))
    status_changed_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    regressed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)


class JobTrigger(Base):
    """Anforderung «Job jetzt ausführen» aus dem Adminportal (0442); picked_at NULL = offen."""

    __tablename__ = "job_trigger"

    job_name: Mapped[str] = mapped_column(Text, primary_key=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    requested_by_admin_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("platform_admin.id", ondelete="SET NULL"))
    picked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
