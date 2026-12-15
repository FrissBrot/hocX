"""Paket-Anfragen der Organisation (hocX 1.17, KI-Assistent B2, Migration 1640).

Entscheid Nutzer 14.12.2026 Punkt 8: Knopf «Paket anfragen» für Konten mit «Einstellungen
verwalten», derselbe Weg für Assistent- und Speicherpakete. Die Organisation fragt an (Paket aus
dem buchbaren Katalog, Menge), der Plattform-Admin bucht über den bestehenden Weg (Zuweisung mit
Menge wie in der Konsole) oder lehnt ab; die Organisation bekommt eine Mitteilung in der App.

- Höchstens eine offene Anfrage je Organisation und Art (Teilindex ``uq_package_request_open``).
- Kein Freitext: nur Katalog-Code, Name zum Zeitpunkt der Anfrage, Menge.
- Mandantenseitig nur über ``user.current_tenant_id``; die Plattformseite arbeitet im
  Systemkontext des Admin-Routers.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.assistant import packages as assistant_packages
from app.models import PackageRequest, StoragePackage, Tenant, TenantStoragePackage
from app.services.audit_service import AuditService

KINDS = ("assistant", "storage")
MAX_QUANTITY = 20
KIND_BOOKED = "platform.package_booked"
KIND_REJECTED = "platform.package_rejected"
audit = AuditService()


class RequestError(ValueError):
    """Kuratierter Fehler mit Code (``package_unknown``, ``request_open_exists``, ``request_not_open``)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _storage_catalog(db: Session) -> list[dict]:
    return [
        {"code": row.code, "name": row.name, "bytes": int(row.bytes), "price_monthly_rp": row.price_monthly_rp,
         "price_yearly_rp": row.price_yearly_rp}
        for row in db.scalars(select(StoragePackage).where(StoragePackage.is_bookable.is_(True)).order_by(StoragePackage.sort_order, StoragePackage.code))
    ]


def options(db: Session) -> dict[str, list[dict]]:
    """Buchbare Pakete beider Arten für den Dialog «Paket anfragen» (Katalog ist für alle gleich)."""
    return {
        "assistant": [{key: item[key] for key in ("code", "name", "credits", "price_monthly_rp", "price_yearly_rp")}
                      for item in assistant_packages.catalog(db, bookable_only=True)],
        "storage": _storage_catalog(db),
    }


def _package_name(db: Session, kind: str, code: str, *, bookable_only: bool) -> str | None:
    if kind == "assistant":
        row = assistant_packages.get(db, code)
        return row.name if row is not None and (row.is_bookable or not bookable_only) else None
    row = db.get(StoragePackage, code)
    return row.name if row is not None and (row.is_bookable or not bookable_only) else None


def read(row: PackageRequest) -> dict:
    return {"id": str(row.public_id), "kind": row.kind, "package_code": row.package_code, "package_name": row.package_name,
            "quantity": row.quantity, "status": row.status, "requested_at": row.requested_at, "decided_at": row.decided_at}


def list_for_tenant(db: Session, tenant_id: int, *, limit: int = 10) -> list[dict]:
    rows = db.scalars(
        select(PackageRequest).where(PackageRequest.tenant_id == tenant_id).order_by(PackageRequest.requested_at.desc(), PackageRequest.id.desc()).limit(limit)
    )
    return [read(row) for row in rows]


def open_request(db: Session, tenant_id: int, kind: str) -> dict | None:
    row = db.scalar(select(PackageRequest).where(PackageRequest.tenant_id == tenant_id, PackageRequest.kind == kind,
                                                 PackageRequest.status == "open"))
    return read(row) if row is not None else None


def create(db: Session, *, tenant_id: int, user_id: int, kind: str, package_code: str, quantity: int) -> PackageRequest:
    """Neue Anfrage (Commit beim Aufrufer). Nur buchbare Pakete, höchstens eine offene je Art."""
    if kind not in KINDS or not 1 <= quantity <= MAX_QUANTITY:
        raise RequestError("package_unknown")
    name = _package_name(db, kind, package_code, bookable_only=True)
    if name is None:
        raise RequestError("package_unknown")
    if open_request(db, tenant_id, kind) is not None:
        raise RequestError("request_open_exists")
    row = PackageRequest(tenant_id=tenant_id, kind=kind, package_code=package_code, package_name=name, quantity=quantity,
                         requested_by_user_id=user_id)
    # Gleichzeitige zweite Anfrage: der Teilindex lehnt ab, nur der Savepoint wird zurückgerollt
    savepoint = db.begin_nested()
    try:
        db.add(row)
        db.flush()
    except IntegrityError as exc:
        savepoint.rollback()
        raise RequestError("request_open_exists") from exc
    savepoint.commit()
    return row


def withdraw(db: Session, *, tenant_id: int, public_id: uuid.UUID) -> PackageRequest | None:
    """Offene Anfrage der eigenen Organisation zurückziehen. None = nicht gefunden (auch fremd)."""
    row = db.scalar(select(PackageRequest).where(PackageRequest.public_id == public_id, PackageRequest.tenant_id == tenant_id)
                    .with_for_update())
    if row is None:
        return None
    if row.status != "open":
        raise RequestError("request_not_open")
    row.status = "withdrawn"
    row.decided_at = datetime.now(UTC)
    db.flush()
    return row


# ── Plattform-Admin (Systemkontext) ─────────────────────────────────────────────────────────


def open_count(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(PackageRequest).where(PackageRequest.status == "open")) or 0)


def admin_list(db: Session, *, status: str | None = None, limit: int = 200) -> list[dict]:
    query = (
        select(PackageRequest, Tenant.public_id, Tenant.name)
        .join(Tenant, Tenant.id == PackageRequest.tenant_id)
        .order_by((PackageRequest.status == "open").desc(), PackageRequest.requested_at.desc(), PackageRequest.id.desc())
        .limit(limit)
    )
    if status is not None:
        query = query.where(PackageRequest.status == status)
    result = []
    for row, tenant_public_id, tenant_name in db.execute(query).all():
        item = read(row)
        item.update({"tenant_id": str(tenant_public_id), "tenant_name": tenant_name,
                     "current_quantity": _current_quantity(db, row.tenant_id, row.kind, row.package_code)})
        result.append(item)
    return result


def _current_quantity(db: Session, tenant_id: int, kind: str, code: str) -> int:
    from app.models import TenantAssistantCreditPackage

    if kind == "assistant":
        value = db.scalar(select(TenantAssistantCreditPackage.quantity).where(
            TenantAssistantCreditPackage.tenant_id == tenant_id, TenantAssistantCreditPackage.package_code == code))
    else:
        value = db.scalar(select(TenantStoragePackage.quantity).where(
            TenantStoragePackage.tenant_id == tenant_id, TenantStoragePackage.package_code == code))
    return int(value or 0)


def _lock_open(db: Session, public_id: uuid.UUID) -> PackageRequest:
    row = db.scalar(select(PackageRequest).where(PackageRequest.public_id == public_id).with_for_update())
    if row is None:
        raise LookupError(str(public_id))
    if row.status != "open":
        raise RequestError("request_not_open")
    return row


def _notify(db: Session, row: PackageRequest, kind: str) -> int:
    from app.notifications import publish
    from app.notifications.platform import settings_managers_by_tenant

    recipients = settings_managers_by_tenant(db).get(row.tenant_id, [])
    if not recipients:
        return 0
    return publish(db, kind=kind, tenant_id=row.tenant_id, recipient_ids=recipients,
                   payload={"area": row.kind, "package": row.package_name[:120], "quantity": row.quantity},
                   dedupe=str(row.public_id))


def book(db: Session, public_id: uuid.UUID, *, admin_id: int | None, actor_email: str | None) -> PackageRequest:
    """Anfrage buchen: Paket mit der angefragten Menge zuweisen (wie die Zuweisung in der Konsole,
    beim Speicher inkl. neu berechnetem Kontingent), Status ``booked``, Mitteilung an die
    Organisation. Ohne Commit."""
    row = _lock_open(db, public_id)
    if _package_name(db, row.kind, row.package_code, bookable_only=False) is None:
        raise RequestError("package_unknown")
    if row.kind == "assistant":
        new_quantity = assistant_packages.add_quantity(db, row.tenant_id, row.package_code, row.quantity, admin_id=admin_id)
    else:
        from app.services.admin_tenant_service import AdminTenantService

        # Upsert statt Lesen-dann-Schreiben: eine gleichzeitige Zuweisung in der Konsole führt nicht zu einem Fehler
        table = TenantStoragePackage.__table__
        stmt = pg_insert(TenantStoragePackage).values(tenant_id=row.tenant_id, package_code=row.package_code, quantity=row.quantity,
                                                      added_by_admin_id=admin_id)
        new_quantity = int(db.scalar(stmt.on_conflict_do_update(
            constraint="uq_tenant_storage_package_tenant_code",
            set_={"quantity": func.least(table.c.quantity + stmt.excluded.quantity, 1000)},
        ).returning(TenantStoragePackage.quantity)))
        AdminTenantService().apply_effective_storage_quota(db, row.tenant_id)
    row.status = "booked"
    row.decided_at = datetime.now(UTC)
    row.decided_by_admin_id = admin_id
    db.flush()
    audit.log(db, action="admin.package_request_booked", actor_email=actor_email, tenant_id=row.tenant_id, entity_type="package_request",
              entity_id=row.id, details={"kind": row.kind, "package_code": row.package_code, "quantity": row.quantity,
                                         "new_quantity": new_quantity}, commit=False)
    _notify(db, row, KIND_BOOKED)
    return row


def reject(db: Session, public_id: uuid.UUID, *, admin_id: int | None, actor_email: str | None) -> PackageRequest:
    """Anfrage ablehnen, Mitteilung an die Organisation. Ohne Commit."""
    row = _lock_open(db, public_id)
    row.status = "rejected"
    row.decided_at = datetime.now(UTC)
    row.decided_by_admin_id = admin_id
    db.flush()
    audit.log(db, action="admin.package_request_rejected", actor_email=actor_email, tenant_id=row.tenant_id, entity_type="package_request",
              entity_id=row.id, details={"kind": row.kind, "package_code": row.package_code, "quantity": row.quantity}, commit=False)
    _notify(db, row, KIND_REJECTED)
    return row
