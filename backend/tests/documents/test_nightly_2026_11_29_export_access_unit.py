"""Nachtlauf 2026-11-29, Review: Datenrechte fremder Exporte ohne Datenbank (Bilder, Kontaktdaten,
Protokollbezug, Altbestand)."""
from __future__ import annotations

from app.documents.permissions import EXPORT_ACCESS_VERSION, export_access_tags, lacking_export_access, may_read_export, may_read_protocol_export
from tests.factories import make_current_user

FILES_ONLY = frozenset({"meetings.read", "files.read", "reports.personal"})
MINUTES = frozenset({"meetings.read", "meetings.read_drafts", "meetings.edit", "reports.personal"})


def _access(*tags: str) -> dict:
    return {"access": list(tags), "access_version": EXPORT_ACCESS_VERSION}


def test_image_marks_follow_the_embedding_rule():
    # Kasse: meetings.read_drafts liest jede Datei ohne Protokollbezug (Einbettungsregel)
    kassier = make_current_user(1, role="kassier", user_id=2)
    assert may_read_export(kassier, _access("photos", "files"))
    files = make_current_user(1, user_id=3, permissions=FILES_ONLY)
    assert may_read_export(files, _access("files")) and not may_read_export(files, _access("photos"))
    assert may_read_export(make_current_user(1, user_id=4, permissions=FILES_ONLY | {"photos.read"}), _access("photos"))


def test_writer_without_contacts_only_lacks_contacts():
    minutes = make_current_user(1, user_id=2, permissions=MINUTES)
    assert "writer" not in lacking_export_access(minutes) and "contacts" in lacking_export_access(minutes)
    assert may_read_export(minutes, _access("writer"))
    assert not may_read_export(minutes, _access("writer", "contacts"))
    # Vor access_version 2 schloss «writer» die E-Mail-Adressen ein
    assert export_access_tags({"access": ["writer"]}, protocol=True) == {"writer", "contacts"}
    # Ohne Protokollbezug vor access_version 3 zusätzlich «todos» (Pendenzen nicht markiert)
    assert export_access_tags({"access": ["writer"]}) == {"writer", "contacts", "todos"}
    assert export_access_tags({"access": ["writer"], "access_version": 2}) == {"writer", "todos"}
    assert not may_read_export(minutes, {"access": ["writer"]})
    # Rollen nur für Verwaltende
    assert not may_read_export(minutes, _access("writer", "roles"))
    assert may_read_export(make_current_user(1, role="writer", user_id=5), _access("writer", "contacts", "roles", "photos"))


def test_legacy_exports_without_access_keep_the_old_rule():
    photos_missing = make_current_user(1, user_id=2, permissions=frozenset({
        "meetings.read", "meetings.edit", "participants.contacts", "finances.read", "reports.personal", "todos.read_all",
    }))
    assert "photos" in lacking_export_access(photos_missing)
    assert may_read_export(photos_missing, None) and may_read_export(photos_missing, {"view": "full"})
    # Ohne «Alle Pendenzen sehen» nicht: Altbestand ohne Protokollbezug kann Pendenzen enthalten
    without_read_all = make_current_user(1, user_id=4, permissions=photos_missing.permissions - {"todos.read_all"})
    assert not may_read_export(without_read_all, None)
    # Mit Protokollbezug ebenso (Security-Review 9.12.2026, MEDIUM-1): eigene Protokollvorlagen konnten
    # vor Version 3 unmarkiert Pendenzen ohne Protokoll enthalten
    assert not may_read_protocol_export(without_read_all, {"access": ["writer", "contacts", "finance"]}, created_by=7)
    assert not may_read_protocol_export(without_read_all, {"view": "full"}, created_by=7)
    assert may_read_protocol_export(without_read_all, {"access": ["writer"], "access_version": EXPORT_ACCESS_VERSION}, created_by=7)
    assert may_read_protocol_export(photos_missing, {"view": "full"}, created_by=7)
    assert not may_read_export(make_current_user(1, user_id=3, permissions=MINUTES), None)


def test_protocol_exports_follow_stored_access_except_own_and_legacy():
    kassier = make_current_user(1, role="kassier", user_id=2)
    assert not may_read_protocol_export(kassier, _access("writer"), created_by=7)
    assert not may_read_protocol_export(kassier, _access("contacts"), created_by=None)  # Auto-PDF
    assert may_read_protocol_export(kassier, _access("finance", "photos"), created_by=7)
    assert may_read_protocol_export(kassier, _access("writer"), created_by=2)  # eigener Export
    # Altbestand wie bisher - ausser ohne «Alle Pendenzen sehen» ausserhalb der eigenen Sicht
    # (eigene Protokollvorlagen konnten vor 1.14 unmarkiert Pendenzen ohne Protokoll enthalten)
    kassier_all = make_current_user(1, user_id=2, permissions=kassier.permissions | {"todos.read_all"})
    assert may_read_protocol_export(kassier_all, {"view": "full"}, created_by=7)
    assert may_read_protocol_export(kassier_all, None, created_by=7)
    assert not may_read_protocol_export(kassier, {"view": "full"}, created_by=7)
    assert may_read_protocol_export(kassier, {"view": "user:2"}, created_by=7)
