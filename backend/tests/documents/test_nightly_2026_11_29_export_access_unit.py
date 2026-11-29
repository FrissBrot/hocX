"""Nachtlauf 2026-11-29, Review: Datenrechte fremder Exporte ohne Datenbank (Bilder, Protokollbezug)."""
from __future__ import annotations

from app.documents.permissions import lacking_export_access, may_read_export, may_read_protocol_export
from tests.factories import make_current_user

FILES_ONLY = frozenset({"meetings.read", "files.read", "reports.personal"})
FILES_AND_PHOTOS = FILES_ONLY | {"photos.read"}


def test_images_need_the_matching_file_permission():
    kassier = make_current_user(1, role="kassier", user_id=2)
    assert {"files", "photos"} <= set(lacking_export_access(kassier))
    assert not may_read_export(kassier, ["photos"]) and not may_read_export(kassier, ["files"])
    files = make_current_user(1, user_id=3, permissions=FILES_ONLY)
    assert may_read_export(files, ["files"]) and not may_read_export(files, ["photos"])
    photos = make_current_user(1, user_id=4, permissions=FILES_AND_PHOTOS)
    assert may_read_export(photos, ["files", "photos"])
    assert may_read_export(make_current_user(1, role="admin", user_id=5), ["writer", "finance", "files", "photos"])


def test_legacy_exports_without_access_keep_the_old_rule():
    # Altbestand ohne Angabe: ohne Protokollbezug wie bisher «writer» + «finance», Bilder zählen nicht
    photos_missing = make_current_user(1, role="writer", user_id=2, permissions=frozenset({
        "meetings.read", "meetings.edit", "participants.contacts", "finances.read", "reports.personal",
    }))
    assert "photos" in lacking_export_access(photos_missing)
    assert may_read_export(photos_missing, None)


def test_protocol_exports_follow_stored_access_except_own_and_legacy():
    kassier = make_current_user(1, role="kassier", user_id=2)
    assert not may_read_protocol_export(kassier, {"access": ["writer"]}, created_by=7)
    assert not may_read_protocol_export(kassier, {"access": ["photos"]}, created_by=None)  # Auto-PDF
    assert may_read_protocol_export(kassier, {"access": ["finance"]}, created_by=7)
    assert may_read_protocol_export(kassier, {"access": ["writer"]}, created_by=2)  # eigener Export
    assert may_read_protocol_export(kassier, {"view": "full"}, created_by=7)  # Altbestand wie bisher
    assert may_read_protocol_export(kassier, None, created_by=7)
