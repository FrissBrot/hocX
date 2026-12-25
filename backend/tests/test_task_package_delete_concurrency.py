"""Nebenläufigkeit: Aufgabenpaket löschen (bzw. Zyklus lösen) während ein Abgleich läuft.

``sync_package`` hält eine Advisory-Sperre je Paket, ``delete_package``/``unassign_cycle`` nicht. Läuft der
Abgleich (z. B. nach einer Terminänderung) gleichzeitig mit «Paket löschen, alle Pendenzen löschen», sieht
das Löschen die frisch angelegte Instanz nicht; beim Löschen des Pakets setzt der Fremdschlüssel
(ON DELETE SET NULL) ihren Paketbezug auf NULL: die Pendenz bleibt als normale Pendenz übrig, obwohl «alle»
gewählt war. Erwartet: das Löschen wartet auf den Abgleich und entfernt auch dessen Instanz.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import ProtocolTodo, TaskPackage, TaskPackageCycle, TaskPackageItem, Tenant
from app.services import task_package_service as packages
from tests.factories import make_cycle_config, make_event, make_tenant

TODAY = date(2026, 10, 12)
LOCK_TIMEOUT = "30s"


def _session() -> Session:
    session = Session(engine)
    session.execute(text("SELECT set_config('lock_timeout', :value, true)"), {"value": LOCK_TIMEOUT})
    return session


def _wait_until_blocked(pids: dict[str, int], future, timeout: float = 30.0) -> bool:
    """Wartet auf den Zustand «die Lösch-Sitzung wartet auf eine Sperre» statt auf ein Zeitfenster: genau deren Backend
    (``pids["delete"]``, vom Thread vor dem Löschen gemeldet), nicht irgendeine wartende Verbindung. Endet der Thread
    vorher (Fehler oder ohne zu warten fertig), sofort False. pg_stat_activity ist je Transaktion ein fester
    Schnappschuss - deshalb schliesst die Probe nach jeder Abfrage ihre Transaktion (sonst sähe sie den Wartezustand nie,
    wenn die erste Abfrage vor dem Blockieren kam: Ursache des Ausreissers auf int ea812d7e9)."""
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if future.done():
                return False
            pid = pids.get("delete")
            if pid is not None and probe.scalar(
                text("SELECT wait_event_type = 'Lock' FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}
            ):
                return True
            probe.rollback()
            time.sleep(0.05)
    return False


def test_delete_package_all_waits_for_running_sync():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Paket löschen parallel")
        cycle = make_cycle_config(setup, tenant.id, name="Scharjahr", reset_month=7, reset_day=31)
        package = TaskPackage(tenant_id=tenant.id, name="Lager")
        setup.add(package)
        setup.flush()
        item = TaskPackageItem(
            task_package_id=package.id, task="Lagerplatz reservieren", tags=[], responsible_json=[],
            recurrence_json={"type": "events", "event_tags": ["Lager"]}, due_rule_json={"type": "offset", "offset_days": -14},
        )
        setup.add_all([item, TaskPackageCycle(task_package_id=package.id, cycle_config_id=cycle.id, start_cycle_year=2026)])
        event = make_event(setup, tenant.id, title="Pfingstlager", event_date=date(2027, 5, 15))
        event.tag = "Lager"
        setup.commit()
        tenant_id, package_id = tenant.id, package.id

    pids: dict[str, int] = {}

    def delete_request() -> str | None:
        with _session() as db:
            pids["delete"] = db.scalar(text("SELECT pg_backend_pid()"))
            try:
                packages.delete_package(db, db.get(TaskPackage, package_id), mode="all", today=TODAY)
            except Exception as exc:  # Befund festhalten statt den Thread sterben zu lassen
                db.rollback()
                return type(exc).__name__
        return None

    try:
        with _session() as first, ThreadPoolExecutor(1) as pool:
            # Abgleich läuft (Transaktion offen, Instanz angelegt), das Löschen startet gleichzeitig
            packages.sync_package(first, first.get(TaskPackage, package_id), today=TODAY, commit=False)
            first.flush()
            future = pool.submit(delete_request)
            assert _wait_until_blocked(pids, future), f"Löschen wartet nicht auf den Abgleich ({future.done() and future.result()})"
            first.commit()
            error = future.result(timeout=30)

        assert error is None, f"Löschen scheitert mit {error}"
        with Session(engine) as check:
            left = check.scalar(select(func.count()).select_from(ProtocolTodo).where(ProtocolTodo.tenant_id == tenant_id))
            gone = check.get(TaskPackage, package_id) is None
        assert gone
        assert left == 0, "Instanz des Abgleichs bleibt trotz «alle löschen» als normale Pendenz übrig"
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(ProtocolTodo).where(ProtocolTodo.tenant_id == tenant_id))
            cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
            cleanup.commit()
