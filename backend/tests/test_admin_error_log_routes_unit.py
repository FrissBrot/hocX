"""Fehlerprotokoll im Plattform-Admin (ohne Datenbank): Routen normalisieren und Gruppen zusammenführen."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.services.admin_error_log_service import merge_route_groups, normalize_route

T0 = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)


def test_normalize_route_replaces_numeric_and_uuid_segments():
    assert normalize_route("GET", "/api/protocols/123/export") == "GET /api/protocols/{id}/export"
    assert normalize_route("GET", "/api/photos/0193a1b2-0000-7000-8000-000000000001") == "GET /api/photos/{id}"
    assert normalize_route("POST", "/api/a/1/b/2") == "POST /api/a/{id}/b/{id}"
    # Versionsteile und Wörter mit Ziffern bleiben stehen.
    assert normalize_route("GET", "/api/v2/oauth2/callback") == "GET /api/v2/oauth2/callback"
    assert normalize_route(None, "/api/x/5") == "/api/x/{id}"
    assert normalize_route("GET", None) is None


def test_merge_sums_counts_and_counts_distinct_tenants():
    groups = merge_route_groups([
        ("TimeoutError", "GET", "/api/photos/1", 10, 3, T0, T0 + timedelta(hours=1)),
        ("TimeoutError", "GET", "/api/photos/2", 10, 2, T0 - timedelta(hours=2), T0),
        ("TimeoutError", "GET", "/api/photos/3", 11, 1, T0, T0 + timedelta(hours=5)),
        ("TimeoutError", "GET", "/api/photos/4", None, 1, T0, T0),
        ("KeyError", "GET", "/api/photos/1", 10, 6, T0, T0),
        ("KeyError", None, None, None, 1, T0, T0),
    ])
    assert [(group.error_type, group.route, group.count, group.tenants) for group in groups] == [
        ("TimeoutError", "GET /api/photos/{id}", 7, 2),
        ("KeyError", "GET /api/photos/{id}", 6, 1),
        ("KeyError", None, 1, 0),
    ]
    assert groups[0].first_at == T0 - timedelta(hours=2)
    assert groups[0].last_at == T0 + timedelta(hours=5)
    assert len(merge_route_groups([("E", "GET", f"/x/{index}/y{index}", None, 1, T0, T0) for index in range(5)], limit=3)) == 3
