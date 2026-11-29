"""Observability der Live-Zusammenarbeit (Collaboration 1.7, P2-4): Kennzahlen der Backend-Prozesse
(runtime_metrics, collab_*) erscheinen als Prüfung «collaboration» im Systemstatus."""
from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy import text

from app.services import system_alert_service, system_health_service


def _report(db, metrics: dict) -> None:
    db.execute(
        text("SELECT record_runtime_metrics(:instance, 'backend', CAST(:metrics AS jsonb))"),
        {"instance": f"collab-test-{datetime.now(UTC).timestamp()}", "metrics": json.dumps(metrics)},
    )


def test_collaboration_check_sums_process_counters(db):
    db.execute(text("DELETE FROM system_runtime_metric"))
    _report(db, {"collab_ws_open_max": 40, "collab_ws_connects": 5, "collab_publish_failed": 0})
    _report(db, {"collab_ws_open_max": 12, "collab_ws_connects": 1})
    check = system_health_service._check_collaboration(db, datetime.now(UTC))
    assert check.status == "ok"
    assert check.params["open"] == 52 and check.params["connects"] == 6 and check.params["instances"] == 2

    _report(db, {"collab_publish_failed": 3, "collab_pubsub_reconnects": 1})
    check = system_health_service._check_collaboration(db, datetime.now(UTC))
    assert check.status == "warning" and check.params["publishFailed"] == 3
    assert "collaboration" in system_alert_service._CHECK_TITLES_DE


def test_collaboration_is_part_of_the_collected_checks(db):
    keys = {check.key for check in system_health_service.collect_checks(db, datetime.now(UTC))}
    assert "collaboration" in keys
