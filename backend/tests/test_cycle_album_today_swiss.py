"""Zyklus-Album ohne Aufnahmedatum: «heute» ist das Schweizer Datum, nicht UTC.

Zwischen 00:00 und 02:00 Schweizer Zeit ist UTC noch beim Vortag; am Stichtag landete ein Foto
ohne Aufnahmedatum dann in der Vorperiode."""
from __future__ import annotations

import uuid
from datetime import date
from types import SimpleNamespace

import pytest

from app.services import photo_album_service, todo_fine_service


class _Stop(Exception):
    pass


def test_cycle_album_without_capture_date_uses_swiss_today(monkeypatch):
    swiss = date(2026, 8, 1)
    seen: list[date] = []
    monkeypatch.setattr(todo_fine_service, "today", lambda: swiss)

    def capture(db, *, tenant_id, cycle_config, on_date):
        seen.append(on_date)
        raise _Stop

    monkeypatch.setattr(photo_album_service, "cycle_album_for_date", capture)
    with pytest.raises(_Stop):
        photo_album_service.assign_uploaded_files(
            None, None, tenant_id=1, stored_file_public_ids=[uuid.uuid4()], cycle_config=SimpleNamespace(), fallback_date=None
        )
    assert seen == [swiss]
