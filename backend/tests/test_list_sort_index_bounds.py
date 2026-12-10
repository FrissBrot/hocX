"""Listeneinträge: ein Sortierindex ausserhalb von INTEGER darf nicht erst in der Datenbank scheitern.

Ohne Grenze im Schema (``sort_index: int``) endete ein Wert über 2^31-1 als DataError: 400 mit
Eintrag im Fehlerprotokoll, obwohl nur die Eingabe ungültig war (Nachtlauf 2026-12-10)."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.api.routes import lists as lists_route
from app.schemas.list_definition import ListEntryCreate, ListEntryUpdate
from tests.factories import make_current_user, make_list_definition, make_list_entry, make_tenant

TOO_BIG = 3_000_000_000


def test_create_entry_rejects_sort_index_beyond_integer():
    with pytest.raises(ValidationError):
        ListEntryCreate(sort_index=TOO_BIG)
    with pytest.raises(ValidationError):
        ListEntryCreate(sort_index=-TOO_BIG)


def test_update_entry_rejects_sort_index_beyond_integer():
    with pytest.raises(ValidationError):
        ListEntryUpdate(sort_index=TOO_BIG)


def test_integer_limits_still_accepted(db):
    tenant = make_tenant(db, "Liste Sortindex")
    definition = make_list_definition(db, tenant.id)
    entry = make_list_entry(db, definition.id, first_value={"text_value": "A"})
    user = make_current_user(tenant.id)
    updated = lists_route.patch_entry(entry.public_id, ListEntryUpdate(sort_index=2_147_483_647), db=db, user=user)
    assert updated.sort_index == 2_147_483_647
