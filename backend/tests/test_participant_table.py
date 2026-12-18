"""Server-seitige Mitgliederliste (hocX 1.18, P8): Sichtbarkeit (kein Orakel, 403 ohne Inhalt),
Filter, Gruppieren, Stichtag und Mandantentrennung."""
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from app.api.routes import participants
from app.models import ListAssignment, PersonContact
from tests.factories import make_current_user, make_list_definition, make_participant, make_tenant


def _profile_list(db, tenant_id, name="Gremien"):
    definition = make_list_definition(db, tenant_id, name=name, second_title="Personen", second_type="participants")
    definition.show_in_profile = True
    db.flush()
    return definition


def _assign(db, tenant_id, definition_id, user_id, label, *, valid_from=None, valid_to=None, column_key="k2"):
    row = ListAssignment(
        tenant_id=tenant_id, list_definition_id=definition_id, user_id=user_id, column_key=column_key,
        label_text=label, valid_from=valid_from, valid_to=valid_to, origin="sync",
    )
    db.add(row)
    db.flush()
    return row


def _table(db, user, **kwargs):
    kwargs.setdefault("at", None)
    kwargs.setdefault("columns", None)
    kwargs.setdefault("group_by", None)
    kwargs.setdefault("status_filter", "all")
    kwargs.setdefault("filters", "")
    kwargs.setdefault("skip", 0)
    kwargs.setdefault("limit", 1000)
    return participants.participants_table(db=db, user=user, **kwargs)


def test_basic_columns_for_admin(db):
    tenant = make_tenant(db)
    person = make_participant(db, tenant.id, "Alice")
    person.email = "alice@example.org"
    person.nickname = "Ali"
    db.flush()
    user = make_current_user(tenant.id, role="admin", user_id=person.id)
    result = _table(db, user, columns=["nickname", "email", "joined_at", "roles"])
    assert result.total == 1
    row = result.rows[0]
    assert row.display_name == "Alice"
    assert row.cells["nickname"] == "Ali"
    assert row.cells["email"] == "alice@example.org"
    assert isinstance(row.cells["roles"], list)


def test_email_column_without_contacts_is_403(db):
    tenant = make_tenant(db)
    make_participant(db, tenant.id, "Bob")
    user = make_current_user(tenant.id, permissions=frozenset({"participants.read"}))
    # Ohne participants.contacts fehlt die Spalte ganz: unzulässiger Parameter -> 403 ohne Inhalt.
    with pytest.raises(HTTPException) as exc:
        _table(db, user, columns=["email"])
    assert exc.value.status_code == 403
    # Ohne die Spalte liefert dieselbe Person normal (kein Leck, aber auch kein Totalausfall).
    assert _table(db, user, columns=["nickname"]).total == 1


@pytest.mark.parametrize("column", ["address", "phone", "birthdate", "age"])
def test_contact_detail_columns_need_right_and_mfa(db, column):
    tenant = make_tenant(db)
    make_participant(db, tenant.id, "Carla")
    # Recht, aber keine MFA-Sitzung: Kontaktdaten fehlen (403), kein Orakel.
    without_mfa = make_current_user(tenant.id, permissions=frozenset({"participants.read", "participants.contact_details"}))
    assert without_mfa.mfa_verified is False
    with pytest.raises(HTTPException) as exc:
        _table(db, without_mfa, columns=[column])
    assert exc.value.status_code == 403
    # Recht + MFA: erlaubt.
    with_mfa = make_current_user(tenant.id, permissions=frozenset({"participants.read", "participants.contact_details"}), max_classification=2)
    assert with_mfa.mfa_verified is True
    assert _table(db, with_mfa, columns=[column]).total == 1


def test_roles_column_needs_manage_or_access(db):
    tenant = make_tenant(db)
    make_participant(db, tenant.id, "Dora")
    reader = make_current_user(tenant.id, permissions=frozenset({"participants.read"}))
    with pytest.raises(HTTPException) as exc:
        _table(db, reader, columns=["roles"])
    assert exc.value.status_code == 403


def test_profile_list_column_and_group(db):
    tenant = make_tenant(db)
    definition = _profile_list(db, tenant.id)
    anna = make_participant(db, tenant.id, "Anna")
    ben = make_participant(db, tenant.id, "Ben")
    make_participant(db, tenant.id, "Chris")  # ohne Zuweisung -> Gruppe «ohne»
    _assign(db, tenant.id, definition.id, anna.id, "Vorstand")
    _assign(db, tenant.id, definition.id, ben.id, "Vorstand")
    _assign(db, tenant.id, definition.id, anna.id, "Revision")  # Anna in zwei Gruppen
    user = make_current_user(tenant.id, role="admin")
    key = f"list:{definition.public_id}"
    result = _table(db, user, columns=[key], group_by=key)
    anna_row = next(r for r in result.rows if r.display_name == "Anna")
    assert sorted(anna_row.cells[key]) == ["Revision", "Vorstand"]
    groups = {g.label: g.count for g in result.groups}
    assert groups["Vorstand"] == 2
    assert groups["Revision"] == 1
    assert groups[None] == 1  # Chris


def test_confidential_list_is_hidden_no_oracle(db):
    tenant = make_tenant(db)
    definition = _profile_list(db, tenant.id, name="Heikel")
    definition.classification = 2  # vertraulich
    db.flush()
    reader = make_current_user(tenant.id, permissions=frozenset({"participants.read"}))
    key = f"list:{definition.public_id}"
    with pytest.raises(HTTPException) as exc:
        _table(db, reader, columns=[key])
    assert exc.value.status_code == 403


def test_unknown_list_param_is_403(db):
    tenant = make_tenant(db)
    make_participant(db, tenant.id, "Eve")
    user = make_current_user(tenant.id, role="admin")
    import uuid

    with pytest.raises(HTTPException) as exc:
        _table(db, user, columns=[f"list:{uuid.uuid4()}"])
    assert exc.value.status_code == 403


def test_foreign_tenant_list_is_403(db):
    home = make_tenant(db)
    other = make_tenant(db, name="Other")
    foreign = _profile_list(db, other.id)
    make_participant(db, home.id, "Finn")
    user = make_current_user(home.id, role="admin")
    with pytest.raises(HTTPException) as exc:
        _table(db, user, columns=[f"list:{foreign.public_id}"])
    assert exc.value.status_code == 403


def test_tenant_isolation_rows(db):
    home = make_tenant(db)
    other = make_tenant(db, name="Other")
    make_participant(db, home.id, "Gil")
    make_participant(db, other.id, "Hank")
    user = make_current_user(home.id, role="admin")
    result = _table(db, user, columns=["nickname"])
    assert {r.display_name for r in result.rows} == {"Gil"}


def test_text_filter_contains(db):
    tenant = make_tenant(db)
    make_participant(db, tenant.id, "Ingrid")
    make_participant(db, tenant.id, "Jonas")
    user = make_current_user(tenant.id, role="admin")
    result = _table(db, user, columns=["nickname"], filters='[{"column":"display_name","op":"contains","value":"ngr"}]')
    assert {r.display_name for r in result.rows} == {"Ingrid"}


def test_date_filter_joined(db):
    tenant = make_tenant(db)
    old = make_participant(db, tenant.id, "Klaus")
    old.joined_at = date(2020, 1, 1)
    new = make_participant(db, tenant.id, "Lena")
    new.joined_at = date(2026, 1, 1)
    db.flush()
    user = make_current_user(tenant.id, role="admin")
    result = _table(db, user, columns=["joined_at"], filters='[{"column":"joined_at","op":"date","date_from":"2025-01-01"}]')
    assert {r.display_name for r in result.rows} == {"Lena"}


def test_list_filter_has_and_empty(db):
    tenant = make_tenant(db)
    definition = _profile_list(db, tenant.id)
    withgroup = make_participant(db, tenant.id, "Mara")
    make_participant(db, tenant.id, "Nils")  # ohne
    _assign(db, tenant.id, definition.id, withgroup.id, "Vorstand")
    user = make_current_user(tenant.id, role="admin")
    key = f"list:{definition.public_id}"
    has = _table(db, user, columns=["nickname"], filters=f'[{{"column":"{key}","op":"has"}}]')
    assert {r.display_name for r in has.rows} == {"Mara"}
    empty = _table(db, user, columns=["nickname"], filters=f'[{{"column":"{key}","op":"empty"}}]')
    assert {r.display_name for r in empty.rows} == {"Nils"}


def test_stichtag_excludes_ended_assignment(db):
    tenant = make_tenant(db)
    definition = _profile_list(db, tenant.id)
    person = make_participant(db, tenant.id, "Olga")
    past_from, past_to = date(2020, 1, 1), date(2021, 1, 1)
    _assign(db, tenant.id, definition.id, person.id, "Alt", valid_from=past_from, valid_to=past_to)
    user = make_current_user(tenant.id, role="admin")
    key = f"list:{definition.public_id}"
    # Heute: keine wirksame Zuweisung
    today_result = _table(db, user, columns=[key])
    assert today_result.rows[0].cells[key] == []
    # Stichtag innerhalb des Zeitraums: wirksam
    mid = _table(db, user, columns=[key], at=date(2020, 6, 1))
    assert mid.rows[0].cells[key] == ["Alt"]


def test_available_columns_gated(db):
    tenant = make_tenant(db)
    definition = _profile_list(db, tenant.id)
    make_participant(db, tenant.id, "Rita")
    admin = make_current_user(tenant.id, role="admin", max_classification=2)
    keys = {c.key for c in participants.participants_table_columns(db=db, user=admin)}
    assert "email" in keys and "birthdate" in keys and "roles" in keys and f"list:{definition.public_id}" in keys
    reader = make_current_user(tenant.id, permissions=frozenset({"participants.read"}))
    reader_keys = {c.key for c in participants.participants_table_columns(db=db, user=reader)}
    assert "email" not in reader_keys and "birthdate" not in reader_keys and "roles" not in reader_keys


def test_dues_column_gated_by_finances_and_feature(db):
    # P3-Nachschliff: Beitragsspalte nur mit finances.read UND Rechnungs-Feature (keine Leckage).
    tenant = make_tenant(db)
    make_participant(db, tenant.id, "Rita")
    without = make_current_user(tenant.id, permissions=frozenset({"participants.read", "finances.read"}),
                                features=frozenset({"finance"}))
    assert "dues" not in {c.key for c in participants.participants_table_columns(db=db, user=without)}
    with pytest.raises(HTTPException) as exc:
        _table(db, without, columns=["dues"])
    assert exc.value.status_code == 403
    allowed = make_current_user(tenant.id, permissions=frozenset({"participants.read", "finances.read"}),
                                features=frozenset({"finance", "invoicing"}))
    assert "dues" in {c.key for c in participants.participants_table_columns(db=db, user=allowed)}


def test_dues_column_shows_invoice_status(db):
    from app.models.entities import Invoice
    from app.services import finance_book_service

    tenant = make_tenant(db)
    person = make_participant(db, tenant.id, "Rita")
    book = finance_book_service.ensure_default(db, tenant.id)
    db.add(Invoice(
        tenant_id=tenant.id, book_id=book.id, status="issued", number="RB-1", number_year=2026, number_seq=1,
        recipient_user_id=person.id, recipient_snapshot={"name": "Rita"}, creditor_snapshot={"name": "Org"},
        currency="CHF", total_rappen=5000, paid_rappen=0, issue_date=date(2026, 1, 1),
        due_date=date(2026, 1, 31), reference_type="NON",
    ))
    db.flush()
    user = make_current_user(tenant.id, permissions=frozenset({"participants.read", "finances.read"}),
                             features=frozenset({"finance", "invoicing"}))
    result = _table(db, user, columns=["dues"])
    assert result.rows[0].cells["dues"] == "overdue"


def test_malformed_filters_is_422(db):
    tenant = make_tenant(db)
    make_participant(db, tenant.id, "Paul")
    user = make_current_user(tenant.id, role="admin")
    with pytest.raises(HTTPException) as exc:
        _table(db, user, columns=["nickname"], filters="{not json")
    assert exc.value.status_code == 422
