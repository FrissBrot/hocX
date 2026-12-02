"""Nebenläufigkeit: Speicherkontingent eines Mandanten wird gleichzeitig neu berechnet.

``tenant.storage_quota_bytes`` = Speicher des Plans + gebuchte Speicherpakete; nach jeder Änderung
an Plan oder Paketen rechnet ``apply_effective_storage_quota`` es neu. Die Berechnung las Plan und
Pakete ohne Sperre und schrieb das Ergebnis erst beim Commit. Ändern zwei Plattform-Admins
gleichzeitig etwas (Pakete des Mandanten, Speicher des Plans), kann die Berechnung mit dem
älteren Lesestand zuletzt schreiben: das Kontingent passt dann dauerhaft nicht mehr zu Plan und
Paketen - der Verein hat weniger (oder mehr) Speicher als gebucht, bis jemand wieder etwas ändert.
Erwartet: Nach beiden Änderungen stimmt das Kontingent mit Plan + Paketen überein.

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite läuft in einem Thread.
"""
from __future__ import annotations

import threading

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Plan, StoragePackage, Tenant, TenantStoragePackage
from app.schemas.admin import AdminTenantStoragePackageItem
from app.services.admin_tenant_service import AdminTenantService
from tests.factories import make_tenant

PLAN = "quota_race_plan"
PACKAGE = "quota_race_pkg"
PACKAGE_BYTES = 10


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def tenant_id():
    session = _session()
    try:
        session.add(Plan(code=PLAN, name="Wettlauf-Plan", included_storage_bytes=100))
        session.add(StoragePackage(code=PACKAGE, name="Wettlauf-Paket", bytes=PACKAGE_BYTES, price_monthly_rp=100, price_yearly_rp=1000))
        session.flush()
        tenant = make_tenant(session, "Kontingent-Wettlauf Verein")
        tenant.plan_code = PLAN
        session.add(TenantStoragePackage(tenant_id=tenant.id, package_code=PACKAGE, quantity=1))
        # Stand vor der Neuberechnung: das eben gebuchte erste Paket ist noch nicht eingerechnet
        tenant.storage_quota_bytes = 100
        session.commit()
        value = tenant.id
    finally:
        _close(session)
    yield value
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": value})
        connection.execute(text("DELETE FROM storage_package WHERE code = :code"), {"code": PACKAGE})
        connection.execute(text("DELETE FROM plan WHERE code = :code"), {"code": PLAN})
        connection.commit()


def _book_three_packages_meanwhile(tenant_id: int, first: Session) -> None:
    """Während ``first`` gerechnet, aber noch nicht festgeschrieben hat, bucht ein zweiter
    Plattform-Admin drei Pakete (vollständiger Ablauf inkl. Neuberechnung). Danach schreibt
    ``first`` fest."""
    errors: list[BaseException] = []

    def book() -> None:
        second = _session()
        try:
            AdminTenantService().update_tenant_storage_packages(
                second, tenant_id, [AdminTenantStoragePackageItem(package_code=PACKAGE, quantity=3)], admin_id=None
            )
        except BaseException as exc:  # noqa: BLE001 - im Test sichtbar machen
            errors.append(exc)
        finally:
            _close(second)

    worker = threading.Thread(target=book)
    worker.start()
    # Ohne Sperre ist die zweite Änderung hier fertig; mit Sperre wartet ihre Neuberechnung.
    worker.join(timeout=3)
    first.commit()
    worker.join(timeout=30)
    assert not worker.is_alive()
    assert not errors, errors


def test_recompute_with_older_packages_does_not_win(tenant_id):
    first = _session()
    try:
        # Erste Neuberechnung (z. B. nach einer eigenen Paketänderung): hat mit 1 Paket gerechnet
        assert AdminTenantService().apply_effective_storage_quota(first, tenant_id)
        _book_three_packages_meanwhile(tenant_id, first)
    finally:
        _close(first)

    with Session(engine) as check:
        assert check.get(Tenant, tenant_id).storage_quota_bytes == 100 + 3 * PACKAGE_BYTES, "Kontingent passt nicht zu den gebuchten Paketen"


def test_plan_storage_change_and_package_booking_at_once(tenant_id):
    first = _session()
    try:
        # Plan bekommt mehr Speicher; die Kontingente seiner Mandanten werden nachgeführt (upsert_plan)
        first.get(Plan, PLAN).included_storage_bytes = 500
        first.flush()
        assert AdminTenantService().apply_effective_storage_quota(first, tenant_id)
        _book_three_packages_meanwhile(tenant_id, first)
    finally:
        _close(first)

    with Session(engine) as check:
        assert check.get(Tenant, tenant_id).storage_quota_bytes == 500 + 3 * PACKAGE_BYTES, "Kontingent passt nicht zu Plan und Paketen"
