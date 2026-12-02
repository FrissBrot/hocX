from __future__ import annotations

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Protocol
from app.services import public_id_service
from app.core.sql_like import LIKE_ESCAPE, contains_pattern


class ProtocolRepository:
    def list(
        self,
        db: Session,
        *,
        tenant_id: int,
        query: str | None = None,
        status: str | None = None,
        protocol_ids: list[int] | None = None,
        skip: int = 0,
        limit: int = 100,
    ) -> list[Protocol]:
        statement = select(Protocol).where(Protocol.tenant_id == tenant_id)
        if protocol_ids is not None:
            if not protocol_ids:
                return []
            statement = statement.where(Protocol.id.in_(protocol_ids))
        if query:
            statement = statement.where(
                Protocol.protocol_number.ilike(contains_pattern(query), escape=LIKE_ESCAPE)
                | Protocol.title.ilike(contains_pattern(query), escape=LIKE_ESCAPE)
            )
        if status:
            statement = statement.where(Protocol.status == status)
        statement = statement.order_by(Protocol.id.desc()).offset(skip).limit(limit)
        return list(db.scalars(statement))

    def get(self, db: Session, protocol_id: int) -> Protocol | None:
        return db.get(Protocol, protocol_id)

    def get_by_public_id(self, db: Session, public_id: uuid.UUID, *, tenant_id: int) -> Protocol | None:
        return public_id_service.get_by_public_id(db, Protocol, public_id, tenant_id=tenant_id)

    def lock_shared(self, db: Session, protocol_id: int) -> Protocol | None:
        """Protokoll mit FOR SHARE laden, bevor sein Status für den Freeze-Schutz geprüft wird.

        Der Abschluss schreibt den Status und committet erst nach allen Abschluss-Hooks. Ohne
        Sperre sieht ein gleichzeitiger Request noch den alten Status und schreibt am Freeze-Schutz
        vorbei. FOR SHARE wartet auf einen laufenden Abschluss (und hält einen neuen bis zum
        eigenen Commit auf), blockiert andere Leser mit derselben Sperre aber nicht.
        populate_existing: ein schon geladenes Objekt bekommt den Stand nach dem Warten."""
        return db.execute(
            select(Protocol).where(Protocol.id == protocol_id).with_for_update(read=True).execution_options(populate_existing=True)
        ).scalar_one_or_none()

    def next_open(self, db: Session, *, tenant_id: int) -> Protocol | None:
        """The soonest-dated protocol that isn't finalized yet - the tenant's 'next session'."""
        statement = (
            select(Protocol)
            .where(Protocol.tenant_id == tenant_id, Protocol.status != "abgeschlossen")
            .order_by(Protocol.protocol_date.asc(), Protocol.id.asc())
            .limit(1)
        )
        return db.scalar(statement)

    def upcoming_open(self, db: Session, *, tenant_id: int, protocol_ids: list[int] | None = None) -> list[Protocol]:
        """Offene Sitzungen ab heute, unabhängig von Vorlage und Zyklus."""
        statement = select(Protocol).where(
            Protocol.tenant_id == tenant_id,
            Protocol.status.in_(("geplant", "vorbereitet")),
            Protocol.protocol_date >= datetime.now(ZoneInfo("Europe/Zurich")).date(),
        )
        if protocol_ids is not None:
            statement = statement.where(Protocol.id.in_(protocol_ids))
        return list(db.scalars(statement.order_by(Protocol.protocol_date.asc(), Protocol.id.asc())))

    def next_template_sequence(self, db: Session, *, tenant_id: int, template_id: int) -> int:
        statement = select(func.count(Protocol.id)).where(
            Protocol.tenant_id == tenant_id,
            Protocol.template_id == template_id,
        )
        return int(db.scalar(statement) or 0) + 1

    def update(self, db: Session, protocol: Protocol, values: dict, *, commit: bool = True) -> Protocol:
        for key, value in values.items():
            setattr(protocol, key, value)
        db.add(protocol)
        if commit:
            db.commit()
            db.refresh(protocol)
        else:
            db.flush()
        return protocol

    def delete(self, db: Session, protocol: Protocol) -> None:
        db.delete(protocol)
        db.commit()
