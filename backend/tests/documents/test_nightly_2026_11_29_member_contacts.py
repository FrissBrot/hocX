"""Nachtlauf 2026-11-29 (dokumente/datenschutz): Kontaktdaten und Rollen in Dokumenten.

``GET /participants`` zeigt E-Mail-Adressen nur mit ``participants.contacts`` und Rollen nur mit
``participants.manage``/``access.manage`` (Plan «Berechtigungen», Phase 3). Die Mitgliederliste
und der Platzhalter ``members.active`` des Document Studio prüften nur «Personendaten»
(``participants.manage`` oder ``meetings.edit``): eine eigene Rolle für die Protokollführung ohne
Kontaktrecht exportierte so alle E-Mail-Adressen und Rollen als PDF/CSV/Excel."""
from __future__ import annotations

import pytest

from app.documents import exports
from app.documents.bindings import BindingEnvironment, BindingResolver
from app.documents.catalog import BlockSpec
from app.documents.compiler import build_blocks
from app.documents.context import BuildContext
from app.documents.strings import strings_for
from tests.factories import make_current_user, make_participant, make_tenant

PROTOCOL_WRITER = frozenset({"meetings.read", "meetings.read_drafts", "meetings.edit"})


@pytest.fixture
def club(db):
    tenant = make_tenant(db, "Kontaktdaten")
    anna = make_participant(db, tenant.id, "Anna Muster")
    anna.email = "anna@example.ch"
    db.flush()
    return tenant


def _ctx(db, tenant, user) -> BuildContext:
    return BuildContext(db=db, tenant_id=tenant.id, language="de", user=user)


def _member_list(db, tenant, user, columns):
    ctx = _ctx(db, tenant, user)
    [block] = build_blocks(ctx, [BlockSpec(type="member_list", params={"columns": columns}, hide_if_empty=False)])
    rows = exports.table_rows(block.table, strings_for("de"))
    return ctx, block, rows


def test_member_list_hides_email_without_contacts_permission(db, club):
    user = make_current_user(club.id, permissions=PROTOCOL_WRITER)
    ctx, block, rows = _member_list(db, club, user, ["email", "joined_at"])
    assert any("Anna Muster" in row for row in rows)
    assert not any("anna@example.ch" in cell for row in rows for cell in row)
    assert [column.key for column in block.table.columns] == ["name", "joined_at"]
    # Nie stillschweigend: Platzhalter am Block, das Dokument ist eine eingeschränkte Fassung
    assert block.restricted and ctx.restrictions == ["contactsHidden"]


def test_member_list_hides_roles_without_management_permission(db, club):
    user = make_current_user(club.id, permissions=PROTOCOL_WRITER | {"participants.read", "participants.contacts"})
    ctx, block, rows = _member_list(db, club, user, ["email", "role"])
    assert [column.key for column in block.table.columns] == ["name", "email"]
    assert any("anna@example.ch" in row for row in rows)
    assert block.restricted and ctx.restrictions == ["rolesHidden"]


def test_member_list_stays_complete_for_standard_roles(db, club):
    for role in ("writer", "admin"):
        ctx, block, rows = _member_list(db, club, make_current_user(club.id, role=role), ["email", "role", "joined_at"])
        assert [column.key for column in block.table.columns] == ["name", "email", "role", "joined_at"]
        assert any("anna@example.ch" in row for row in rows)
        assert block.restricted is None and ctx.restrictions == []


def test_members_binding_hides_email_without_contacts_permission(db, club):
    ctx = _ctx(db, club, make_current_user(club.id, permissions=PROTOCOL_WRITER))
    resolver = BindingResolver(ctx, BindingEnvironment(), strings=strings_for("de"))
    assert [(item["name"], item["email"]) for item in resolver.resolve("members.active")] == [("Anna Muster", "")]
    assert ctx.restrictions == ["contactsHidden"]

    full = _ctx(db, club, make_current_user(club.id, role="writer"))
    resolver = BindingResolver(full, BindingEnvironment(), strings=strings_for("de"))
    assert [item["email"] for item in resolver.resolve("members.active")] == ["anna@example.ch"]
    assert full.restrictions == []
