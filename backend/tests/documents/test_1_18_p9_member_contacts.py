"""1.18 P9 - Document Studio: Kontaktdaten, Adressblock und Verzeichnis nach Funktion.

- Übername (nickname) ist für alle sichtbar; Adresse, Telefon und Geburtsdatum nur mit
  ``participants.contact_details`` **und** MFA-Nachweis (sonst Platzhalter, nie stillschweigend).
- Enthaltene Kontaktdaten tragen die Marke «contact_details» (vertraulicher Export).
- Der Adressblock kommt aus ``services/person_address.py`` (Schweizer Form).
- ``member_directory`` gruppiert nach Funktion (Profil-Liste, Standard Funktions-Liste) zum
  Stichtag; eine vertrauliche Liste macht den Export vertraulich bzw. fehlt ganz ohne Stufe.
"""
from __future__ import annotations

from datetime import date

import pytest

from app.documents import exports
from app.documents.catalog import BlockSpec
from app.documents.compiler import build_blocks
from app.documents.context import BuildContext
from app.documents.strings import strings_for
from app.models import ListAssignment, PersonContact
from tests.factories import make_current_user, make_list_definition, make_participant, make_tenant

PROTOCOL_WRITER = frozenset({"meetings.read", "meetings.read_drafts", "meetings.edit"})
WITH_CONTACTS = PROTOCOL_WRITER | {"participants.read", "participants.contacts"}
WITH_DETAILS = WITH_CONTACTS | {"participants.contact_details"}


def _contact(db, participant, **fields):
    db.add(PersonContact(tenant_id=participant.tenant_id, user_id=participant.id, **fields))
    db.flush()


@pytest.fixture
def club(db):
    tenant = make_tenant(db, "P9")
    anna = make_participant(db, tenant.id, "Anna Muster")
    anna.email = "anna@example.ch"
    anna.nickname = "Nane"
    db.flush()
    _contact(db, anna, street="Musterstrasse 1", zip="8000", town="Zürich", country="CH",
             phone_mobile="+41791112233", birthdate=date(1990, 5, 1))
    return tenant, anna


def _detail_user(tenant_id):
    # Kontaktdaten brauchen das Recht UND MFA-Nachweis (max_classification=2 → mfa_verified)
    return make_current_user(tenant_id, permissions=WITH_DETAILS, max_classification=2)


def _member_list(db, tenant, user, columns):
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=user)
    [block] = build_blocks(ctx, [BlockSpec(type="member_list", params={"columns": columns}, hide_if_empty=False)])
    rows = exports.table_rows(block.table, strings_for("de"))
    return ctx, block, rows


def test_nickname_visible_without_contact_right(db, club):
    tenant, _ = club
    user = make_current_user(tenant.id, permissions=PROTOCOL_WRITER)
    ctx, block, rows = _member_list(db, tenant, user, ["nickname"])
    assert [column.key for column in block.table.columns] == ["name", "nickname"]
    assert any("Nane" in row for row in rows)
    assert block.restricted is None and ctx.restrictions == []


def test_contact_columns_hidden_without_details(db, club):
    tenant, _ = club
    # Recht da, aber keine MFA-Sitzung (level 1) → keine Kontaktdaten
    user = make_current_user(tenant.id, permissions=WITH_DETAILS, max_classification=1)
    ctx, block, rows = _member_list(db, tenant, user, ["address_block", "phone_mobile", "birthdate"])
    assert [column.key for column in block.table.columns] == ["name"]
    assert not any("Musterstrasse" in cell for row in rows for cell in row)
    assert block.restricted and ctx.restrictions == ["contactDetailsHidden"]
    assert "contact_details" not in ctx.used_access


def test_contact_columns_and_address_block_with_details(db, club):
    tenant, _ = club
    ctx, block, rows = _member_list(db, tenant, _detail_user(tenant.id), ["address_block", "phone_mobile", "birthdate"])
    assert [column.key for column in block.table.columns] == ["name", "address_block", "phone_mobile", "birthdate"]
    flat = "\n".join(cell for row in rows for cell in row)
    assert "Anna Muster\nMusterstrasse 1\n8000 Zürich" in flat
    assert "+41791112233" in flat
    # Kontaktdaten im Dokument → Marke contact_details (vertraulicher Export)
    assert "contact_details" in ctx.used_access
    assert block.restricted is None


def test_directory_groups_by_function_at_date(db, club):
    tenant, anna = club
    beat = make_participant(db, tenant.id, "Beat Berg")
    functions = make_list_definition(db, tenant.id, "Funktionen", second_title="Person", second_type="participants")
    functions.show_in_profile = True
    db.flush()
    db.add(ListAssignment(tenant_id=tenant.id, list_definition_id=functions.id, column_key="k2",
                          user_id=anna.id, label_text="Präsidium", valid_from=date(2024, 1, 1)))
    # Beats Amt endet vor dem Stichtag → am Stichtag nicht mehr dabei
    db.add(ListAssignment(tenant_id=tenant.id, list_definition_id=functions.id, column_key="k2",
                          user_id=beat.id, label_text="Kasse", valid_from=date(2024, 1, 1), valid_to=date(2024, 6, 30)))
    db.flush()
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=_detail_user(tenant.id))
    [block] = build_blocks(ctx, [BlockSpec(
        type="member_directory",
        params={"list_id": str(functions.public_id), "at": "2025-01-01"},
        hide_if_empty=False,
    )])
    labels = [group.label for group in block.table.groups]
    assert labels == ["Präsidium"]
    assert any("Anna Muster" in cell.v for group in block.table.groups for row in group.rows for cell in row.cells)


def test_directory_confidential_list_marks_and_hides(db, club):
    tenant, anna = club
    secret = make_list_definition(db, tenant.id, "Geheim", second_title="Person", second_type="participants")
    secret.show_in_profile = True
    secret.classification = 2  # vertraulich (P5)
    db.flush()
    db.add(ListAssignment(tenant_id=tenant.id, list_definition_id=secret.id, column_key="k2",
                          user_id=anna.id, label_text="Vertrauensperson", valid_from=date(2024, 1, 1)))
    db.flush()
    spec = BlockSpec(type="member_directory", params={"list_id": str(secret.public_id)}, hide_if_empty=False)

    # Mit Stufe 2 + MFA sichtbar und als vertraulich markiert
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=_detail_user(tenant.id))
    [block] = build_blocks(ctx, [spec])
    assert "confidential_list" in ctx.used_access
    assert block.table.groups

    # Ohne Stufe fehlt die Liste ganz (404)
    from app.documents.context import DocumentNotFoundError

    low = make_current_user(tenant.id, permissions=WITH_DETAILS, max_classification=1)
    ctx_low = BuildContext(db=db, tenant_id=tenant.id, language="de", user=low)
    with pytest.raises(DocumentNotFoundError):
        build_blocks(ctx_low, [spec])
