"""Kennzahlen der Domain-Übersicht im Plattform-Admin (ohne Datenbank): Zuordnung von
(status, is_healthy) zu aktiv / ausstehend / nicht erreichbar."""

from __future__ import annotations

from app.services.admin_domain_service import summarize_domain_counts


def test_counts_by_derived_state():
    counts = summarize_domain_counts([("active", True, 5), ("active", False, 2), ("pending", True, 1), ("pending", False, 3)])
    assert counts.model_dump() == {"total": 11, "active": 5, "pending": 4, "unreachable": 2}


def test_pending_is_never_unreachable():
    # Eine ausstehende Domain wurde noch nicht geprüft; is_healthy sagt dort nichts aus.
    counts = summarize_domain_counts([("pending", False, 4)])
    assert counts.unreachable == 0
    assert counts.pending == 4


def test_empty():
    assert summarize_domain_counts([]).model_dump() == {"total": 0, "active": 0, "pending": 0, "unreachable": 0}
