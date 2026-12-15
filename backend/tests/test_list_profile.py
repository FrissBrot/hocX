"""Profil aus Listen, Zuweisungs-Journal und System-Liste «Funktionen» (hocX 1.17, P3).

- Journal ``list_assignment`` automatisch am Haken des Kreis-Abgleichs: Einschalten «seit unbekannt»,
  neue Zuweisung ab heute, Wegfall beendet (am selben Tag: keine Zeile), Rückdatieren über «Seit».
- «Im Profil zeigen» ab Werk aus; nur mit Text-Bezeichnung und Personenspalte.
- Funktions-Liste: eine je Organisation, nicht löschbar/deaktivierbar, Kernspalten geschützt,
  bestehende Liste übernehmbar (Kreise und Einträge bleiben).
- Profil-Rechte: participants.read, fremder Mandant 404, Höchststufe, nur Bezeichnung, Verweis nur mit
  meetings.edit; eigene Zuweisungen ohne Personen-ID.
- Auskunft, Export/Import, Klon, Nachtlauf.
"""
from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.api.routes import list_profiles as profile_routes
from app.api.routes import lists as list_routes
from app.core.permissions import P
from app.core.swiss_date import swiss_today
from app.models import Circle, CircleMember, ListAssignment, ListDefinition, ListEntry
from app.schemas.list_definition import ListColumnCreate, ListColumnUpdate, ListDefinitionUpdate, ListEntryCreate, ListEntryUpdate
from app.schemas.list_profile import FunctionListUpdate
from app.services import circle_source_service, list_profile_service
from tests.factories import make_app_user, make_current_user, make_list_definition, make_list_entry, make_participant, make_tenant

EDIT = frozenset({P.MEETINGS_READ, P.MEETINGS_EDIT, P.PARTICIPANTS_READ})
READ = frozenset({P.PARTICIPANTS_READ})


def _proof(user):
    return dataclasses.replace(user, mfa_verified=True, auth_time=datetime.now(UTC))


def _code(exc: pytest.ExceptionInfo) -> str:
    detail = exc.value.detail
    return detail.get("code") if isinstance(detail, dict) else str(detail)


def _people(*persons):
    return {"participant_ids": [str(p.public_id) for p in persons]}


def _rows(db, definition) -> list[ListAssignment]:
    return list(db.scalars(select(ListAssignment).where(ListAssignment.list_definition_id == definition.id).order_by(ListAssignment.id)))


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Profil-Organisation")
    anna = make_app_user(db, "anna-profil@example.com", tenant_id=tenant.id, first_name="Anna", last_name="Profil", role_code="reader")
    beat = make_participant(db, tenant.id, "Beat Profil")
    cora = make_app_user(db, "cora-profil@example.com", tenant_id=tenant.id, first_name="Cora", last_name="Profil", role_code="writer")
    # Kommissionen: Name (Text) · Leitung (Personen) · Notiz (Text, nie im Profil) · Seit (Datum)
    commissions = make_list_definition(db, tenant.id, "Kommissionen", second_title="Leitung", second_type="participants",
                                       extra_columns=[("Notiz", "text"), ("Ab", "date")])
    finance = make_list_entry(db, commissions.id, 10, values={"k1": {"text_value": "Finanzen"}, "k2": {"participant_ids": [anna.id]},
                                                             "k3": {"text_value": "geheime Notiz"}})
    function_list = list_profile_service.ensure_function_list(db, tenant.id)
    other = make_tenant(db, "Fremde Profil-Organisation")
    stranger = make_participant(db, other.id, "Fremde Person")
    db.commit()
    return SimpleNamespace(
        tenant=tenant, anna=anna, beat=beat, cora=cora, commissions=commissions, finance=finance, function_list=function_list,
        other=other, stranger=stranger,
        editor=_proof(make_current_user(tenant.id, user_id=cora.id, permissions=EDIT)),
        reader=make_current_user(tenant.id, user_id=anna.id, permissions=READ),
    )


def _enable(db, org, **extra):
    return list_routes.patch_definition(
        list_definition_id=org.commissions.public_id, payload=ListDefinitionUpdate(show_in_profile=True, profile_label="Kommission", **extra),
        db=db, user=org.editor,
    )


# ── Schalter und Journal ─────────────────────────────────────────────────────────────────────


def test_profile_off_by_default_and_no_journal_without_switch(db, org):
    assert org.commissions.show_in_profile is False
    list_routes.patch_entry(list_entry_id=org.finance.public_id, payload=ListEntryUpdate(values={"k2": _people(org.anna, org.beat)}),
                            db=db, user=org.editor)
    assert _rows(db, org.commissions) == []


def test_enable_backfills_running_assignments_since_unknown(db, org):
    read = _enable(db, org)
    assert read.show_in_profile and read.profile_label == "Kommission" and read.profile_person_columns == []
    rows = _rows(db, org.commissions)
    assert [(r.user_id, r.valid_from, r.valid_to, r.label_text) for r in rows] == [(org.anna.id, None, None, "Finanzen")]


def test_enable_requires_person_column(db, org):
    plain = make_list_definition(db, org.tenant.id, "Material", second_title="Anzahl", second_type="number")
    db.commit()
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_definition(list_definition_id=plain.public_id, payload=ListDefinitionUpdate(show_in_profile=True), db=db, user=org.editor)
    assert exc.value.status_code == 422 and _code(exc) == "list_profile_person_missing"


@pytest.mark.parametrize(("extra", "code"), [
    ({"profile_person_columns": ["k3"]}, "list_profile_column_invalid"),
    ({"since_column_id": "k3"}, "list_profile_since_invalid"),
])
def test_enable_rejects_wrong_column_roles(db, org, extra, code):
    with pytest.raises(HTTPException) as exc:
        _enable(db, org, **extra)
    assert exc.value.status_code == 422 and _code(exc) == code


def test_journal_follows_entry_changes_on_the_circle_hook(db, org):
    _enable(db, org)
    created = list_routes.create_entry(list_definition_id=org.commissions.public_id,
                                       payload=ListEntryCreate(values={"k1": {"text_value": "Lager"}, "k2": _people(org.beat)}), db=db, user=org.editor)
    today = swiss_today()
    lager = [r for r in _rows(db, org.commissions) if r.label_text == "Lager"]
    assert [(r.user_id, r.valid_from, r.valid_to) for r in lager] == [(org.beat.id, today, None)]
    # Kommt und geht am selben Tag: keine Zeile
    list_routes.patch_entry(list_entry_id=created.id, payload=ListEntryUpdate(values={"k2": _people(org.cora)}), db=db, user=org.editor)
    lager = [r for r in _rows(db, org.commissions) if r.label_text == "Lager"]
    assert [(r.user_id, r.valid_to) for r in lager] == [(org.cora.id, None)]
    # Umbenennen führt die Bezeichnung nach; Löschen beendet (Zeile bleibt lesbar)
    list_routes.patch_entry(list_entry_id=org.finance.public_id, payload=ListEntryUpdate(values={"k1": {"text_value": "Finanzen & Controlling"}}),
                            db=db, user=org.editor)
    list_routes.delete_entry(list_entry_id=org.finance.public_id, db=db, user=org.editor)
    finance_rows = [r for r in _rows(db, org.commissions) if r.user_id == org.anna.id]
    assert [(r.label_text, r.valid_to, r.list_entry_id) for r in finance_rows] == [("Finanzen & Controlling", today, None)]


def test_closing_after_a_day_keeps_history(db, org):
    _enable(db, org)
    tomorrow = swiss_today() + timedelta(days=1)
    entry = db.get(ListEntry, org.finance.id)
    entry.values_json = {"k1": {"text_value": "Finanzen"}, "k2": {"participant_ids": [org.beat.id]}}
    db.commit()
    result = list_profile_service.sync_definition(db, org.commissions, today=tomorrow)
    assert (result.opened, result.closed) == (1, 1)
    rows = {r.user_id: r for r in _rows(db, org.commissions)}
    assert (rows[org.anna.id].valid_from, rows[org.anna.id].valid_to) == (None, tomorrow)
    assert (rows[org.beat.id].valid_from, rows[org.beat.id].valid_to) == (tomorrow, None)
    # Idempotent
    assert list_profile_service.sync_definition(db, org.commissions, today=tomorrow).changed == 0


def test_since_column_backdates_running_assignment(db, org):
    _enable(db, org, since_column_id="k4")
    list_routes.patch_entry(list_entry_id=org.finance.public_id, payload=ListEntryUpdate(values={"k4": {"date_value": "2025-01-01"}}),
                            db=db, user=org.editor)
    row = _rows(db, org.commissions)[0]
    assert (row.valid_from, row.valid_to) == (date(2025, 1, 1), None)


def test_multiple_person_columns_show_column_title(db, org):
    list_routes.create_column(list_definition_id=org.commissions.public_id,
                              payload=ListColumnCreate(title="Mitglieder", value_type="participants"),
                              db=db, user=org.editor)
    db.refresh(org.commissions)
    members_key = next(c.key for c in org.commissions.columns if c.title == "Mitglieder")
    _enable(db, org, profile_person_columns=["k2", members_key])
    list_routes.patch_entry(list_entry_id=org.finance.public_id, payload=ListEntryUpdate(values={members_key: _people(org.anna)}),
                            db=db, user=org.editor)
    titles = sorted((r.user_id, r.column_title) for r in _rows(db, org.commissions) if r.valid_to is None)
    assert titles == [(org.anna.id, "Leitung"), (org.anna.id, "Mitglieder")]


def test_switching_off_keeps_journal_and_hides_list(db, org):
    _enable(db, org)
    list_routes.patch_definition(list_definition_id=org.commissions.public_id, payload=ListDefinitionUpdate(show_in_profile=False),
                                 db=db, user=org.editor)
    assert len(_rows(db, org.commissions)) == 1
    person_view = profile_routes.get_participant_assignments(participant_id=org.anna.public_id, history=True, db=db, user=org.editor)
    assert person_view == []


# ── Funktions-Liste ──────────────────────────────────────────────────────────────────────────


def test_function_list_exists_once_with_core_columns(db, org):
    definition = org.function_list
    assert list_profile_service.ensure_function_list(db, org.tenant.id).id == definition.id
    assert (definition.name, definition.profile_label, definition.show_in_profile, definition.system_key) == (
        "Funktionen", "Funktion", True, "function")
    assert [(c.title, c.value_type) for c in definition.columns] == [
        ("Funktion", "text"), ("Personen", "participants"), ("Gremium", "choice"), ("Seit", "date")]
    read = list_routes.list_definitions(db=db, user=org.editor)
    system = next(d for d in read if d.id == definition.public_id)
    assert system.system_key == "function" and len(system.protected_column_ids) == 2


def test_function_list_name_collision_gets_suffix(db):
    tenant = make_tenant(db, "Namensgleich")
    make_list_definition(db, tenant.id, "Funktionen")
    created = list_profile_service.ensure_function_list(db, tenant.id)
    assert created.name == "Funktionen (Profil)"


def test_function_list_is_protected(db, org):
    definition = org.function_list
    label_key, people_key = definition.columns[0].key, definition.columns[1].key
    with pytest.raises(HTTPException) as exc:
        list_routes.delete_definition(list_definition_id=definition.public_id, db=db, user=org.editor)
    assert exc.value.status_code == 409 and _code(exc) == "list_system_protected"
    for column_key in (label_key, people_key):
        with pytest.raises(HTTPException) as exc:
            list_routes.delete_column(list_definition_id=definition.public_id, column_id=column_key, db=db, user=org.editor)
        assert exc.value.status_code == 409 and _code(exc) == "list_system_column_protected"
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_column(list_definition_id=definition.public_id, column_id=label_key, payload=ListColumnUpdate(value_type="number"),
                                 db=db, user=org.editor)
    assert _code(exc) == "list_system_column_protected"
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_definition(list_definition_id=definition.public_id, payload=ListDefinitionUpdate(label_column_id=None),
                                     db=db, user=org.editor)
    assert exc.value.status_code == 409
    # Umbenennen und weitere Spalten bleiben erlaubt; «Seit» und «Gremium» sind frei
    renamed = list_routes.patch_definition(list_definition_id=definition.public_id, payload=ListDefinitionUpdate(name="Ämter"), db=db, user=org.editor)
    assert renamed.name == "Ämter"
    list_routes.delete_column(list_definition_id=definition.public_id, column_id=definition.columns[2].key, db=db, user=org.editor)


@pytest.mark.parametrize(("payload", "code"), [
    ({"is_active": False}, "list_system_active_required"),
    ({"show_in_profile": False}, "list_system_profile_required"),
])
def test_function_list_stays_active_and_in_profile(db, org, payload, code):
    with pytest.raises(HTTPException) as exc:
        list_routes.patch_definition(list_definition_id=org.function_list.public_id, payload=ListDefinitionUpdate(**payload), db=db, user=org.editor)
    assert exc.value.status_code == 422 and _code(exc) == code


def test_take_over_existing_list_keeps_circles_and_entries(db, org):
    circle = Circle(tenant_id=org.tenant.id, name="Kommissionsleitung")
    db.add(circle)
    db.flush()
    manager = _proof(make_current_user(org.tenant.id, user_id=org.cora.id, permissions=EDIT | {P.READING_CIRCLES_MANAGE}))
    circle_source_service.bind_column(db, manager, circle, list_id=org.commissions.public_id, person_column="k2", filter_column=None, filter_value=None)
    db.commit()
    members_before = set(db.scalars(select(CircleMember.user_id).where(CircleMember.circle_id == circle.id)))
    assert members_before == {org.anna.id}
    admin = _proof(make_current_user(org.tenant.id, user_id=org.cora.id, permissions=EDIT | {P.SETTINGS_MANAGE}))
    settings = profile_routes.put_function_list(payload=FunctionListUpdate(list_id=org.commissions.public_id), db=db, user=admin)
    assert settings.current.id == org.commissions.public_id and settings.current.entries == 1
    db.expire_all()
    old, new = db.get(ListDefinition, org.function_list.id), db.get(ListDefinition, org.commissions.id)
    assert old.system_key is None and old.show_in_profile is True
    assert (new.system_key, new.show_in_profile, new.profile_label) == ("function", True, "Funktion")
    assert set(db.scalars(select(CircleMember.user_id).where(CircleMember.circle_id == circle.id))) == members_before
    assert db.scalar(select(func.count()).select_from(ListEntry).where(ListEntry.list_definition_id == new.id)) == 1
    assert [(r.user_id, r.valid_from) for r in _rows(db, new)] == [(org.anna.id, None)]
    with pytest.raises(HTTPException) as exc:
        list_routes.delete_definition(list_definition_id=new.public_id, db=db, user=org.editor)
    assert exc.value.status_code == 409


def test_function_list_preview_counts_people_and_bound_circles_read_only(db, org):
    """1.18: Zahlen für die Rückfrage beim Wechsel; ändert nichts, fremde Listen wie unbekannte."""
    circle = Circle(tenant_id=org.tenant.id, name="Kommissionsleitung")
    db.add(circle)
    db.flush()
    manager = _proof(make_current_user(org.tenant.id, user_id=org.cora.id, permissions=EDIT | {P.READING_CIRCLES_MANAGE}))
    circle_source_service.bind_column(db, manager, circle, list_id=org.commissions.public_id, person_column="k2", filter_column=None, filter_value=None)
    db.commit()
    admin = _proof(make_current_user(org.tenant.id, user_id=org.cora.id, permissions=EDIT | {P.SETTINGS_MANAGE}))
    preview = profile_routes.get_function_list_preview(list_id=org.commissions.public_id, db=db, user=admin)
    assert (preview.entries, preview.people, preview.circles) == (1, 1, 1)
    db.expire_all()
    assert db.get(ListDefinition, org.commissions.id).system_key is None
    with pytest.raises(HTTPException) as exc:
        profile_routes.get_function_list_preview(list_id=org.commissions.public_id, db=db, user=org.editor)
    assert exc.value.status_code == 403
    foreign = make_list_definition(db, org.other.id, "Fremd", second_title="P", second_type="participants")
    db.commit()
    with pytest.raises(HTTPException) as exc:
        profile_routes.get_function_list_preview(list_id=foreign.public_id, db=db, user=admin)
    assert exc.value.status_code == 404


def test_function_list_setting_needs_settings_manage_and_own_tenant(db, org):
    with pytest.raises(HTTPException) as exc:
        profile_routes.get_function_list(db=db, user=org.editor)
    assert exc.value.status_code == 403
    # settings.manage allein genügt nicht: die Route liest und stellt Listen um (meetings.edit)
    settings_only = _proof(make_current_user(org.tenant.id, user_id=org.cora.id, permissions=frozenset({P.SETTINGS_MANAGE})))
    with pytest.raises(HTTPException) as exc:
        profile_routes.put_function_list(payload=FunctionListUpdate(list_id=org.commissions.public_id), db=db, user=settings_only)
    assert exc.value.status_code == 403
    foreign = make_list_definition(db, org.other.id, "Fremd", second_title="P", second_type="participants")
    db.commit()
    admin = _proof(make_current_user(org.tenant.id, user_id=org.cora.id, permissions=EDIT | {P.SETTINGS_MANAGE}))
    with pytest.raises(HTTPException) as exc:
        profile_routes.put_function_list(payload=FunctionListUpdate(list_id=foreign.public_id), db=db, user=admin)
    assert exc.value.status_code == 404
    unsuitable = make_list_definition(db, org.tenant.id, "Ohne Personen")
    db.commit()
    with pytest.raises(HTTPException) as exc:
        profile_routes.put_function_list(payload=FunctionListUpdate(list_id=unsuitable.public_id), db=db, user=admin)
    assert exc.value.status_code == 422


# ── Profil-Rechte ────────────────────────────────────────────────────────────────────────────


def test_profile_shows_only_label_and_respects_rights(db, org):
    _enable(db, org)
    rows = profile_routes.get_participant_assignments(participant_id=org.anna.public_id, history=False, db=db, user=org.reader)
    assert [(r["label"], r["value"], r["list_id"], r["valid_from"]) for r in rows] == [("Kommission", "Finanzen", None, None)]
    assert "geheime Notiz" not in str(rows)
    with_link = profile_routes.get_participant_assignments(participant_id=org.anna.public_id, history=False, db=db, user=org.editor)
    assert with_link[0]["list_id"] == org.commissions.public_id
    # Fremder Mandant: 404 wie unbekannt
    with pytest.raises(HTTPException) as exc:
        profile_routes.get_participant_assignments(participant_id=org.stranger.public_id, history=False, db=db, user=org.reader)
    assert exc.value.status_code == 404
    # Ohne participants.read: 403
    with pytest.raises(HTTPException) as exc:
        profile_routes.get_participant_assignments(participant_id=org.anna.public_id, history=False, db=db,
                                                   user=make_current_user(org.tenant.id, user_id=org.anna.id, permissions=frozenset()))
    assert exc.value.status_code == 403
    # Höchststufe unter «intern»: keine Profil-Listen (R6), die eigenen sieht man trotzdem
    public_only = make_current_user(org.tenant.id, user_id=org.cora.id, permissions=READ, max_classification=0)
    assert profile_routes.get_participant_assignments(participant_id=org.anna.public_id, history=False, db=db, user=public_only) == []
    own = make_current_user(org.tenant.id, user_id=org.anna.id, permissions=frozenset(), max_classification=0)
    assert [r["value"] for r in profile_routes.get_my_assignments(history=True, db=db, user=own)] == ["Finanzen"]


def test_history_only_on_request(db, org):
    _enable(db, org)
    tomorrow = swiss_today() + timedelta(days=1)
    entry = db.get(ListEntry, org.finance.id)
    entry.values_json = {"k1": {"text_value": "Finanzen"}}
    db.commit()
    list_profile_service.sync_definition(db, org.commissions, today=tomorrow)
    db.commit()
    assert profile_routes.get_participant_assignments(participant_id=org.anna.public_id, history=False, db=db, user=org.reader) == []
    past = profile_routes.get_participant_assignments(participant_id=org.anna.public_id, history=True, db=db, user=org.reader)
    assert [(r["value"], r["current"], r["valid_to"]) for r in past] == [("Finanzen", False, tomorrow)]


def test_get_routes_do_not_write(db, org):
    _enable(db, org)
    before = db.scalar(select(func.count()).select_from(ListAssignment))
    profile_routes.get_participant_assignments(participant_id=org.anna.public_id, history=True, db=db, user=org.reader)
    profile_routes.get_my_assignments(history=True, db=db, user=org.reader)
    assert not db.new and not db.dirty and db.scalar(select(func.count()).select_from(ListAssignment)) == before


# ── Nachtlauf, Auskunft, Export/Import, Klon ─────────────────────────────────────────────────


def test_nightly_job_corrects_deviation_and_creates_missing_function_list(db, org):
    _enable(db, org)
    db.execute(ListAssignment.__table__.delete().where(ListAssignment.list_definition_id == org.commissions.id))
    bare = make_tenant(db, "Ohne Funktions-Liste")
    db.commit()
    stats = list_profile_service.run_job(db)
    assert stats["failed"] == 0 and stats["deviations"] >= 1 and stats["created_function_lists"] >= 1
    assert list_profile_service.function_list(db, bare.id) is not None
    assert len(_rows(db, org.commissions)) == 1


def test_personal_export_contains_assignments(db, org):
    from app.services.data_export import personal

    _enable(db, org)
    data = personal.collect(db, org.anna)
    assert [(r["list"], r["label"], r["valid_to"]) for r in data["assignments"]] == [("Kommissionen", "Finanzen", None)]


def test_export_import_and_clone(db, org):
    from app.services.tenant_clone_service import TenantCloneService
    from tests.test_tenant_export_import import _export_import

    _enable(db, org, since_column_id="k4")
    # Konten mit Login gibt es auf dieser Installation schon (Import übernimmt sie nicht): Person ohne Login
    list_routes.patch_entry(list_entry_id=org.finance.public_id, payload=ListEntryUpdate(values={"k2": _people(org.beat)}), db=db, user=org.editor)
    imported, _warnings = _export_import(db, org.tenant.id, new_name="Profil (Import)")
    lists = {d.name: d for d in db.scalars(select(ListDefinition).where(ListDefinition.tenant_id == imported.id))}
    assert lists["Funktionen"].system_key == "function" and len([d for d in lists.values() if d.system_key]) == 1
    commissions = lists["Kommissionen"]
    assert commissions.show_in_profile and commissions.profile_label == "Kommission" and list_profile_service.since_column(commissions).key == "k4"
    journal = _rows(db, commissions)
    assert len(journal) == 1 and journal[0].tenant_id == imported.id and journal[0].label_text == "Finanzen"

    structure, _warnings = _export_import(db, org.tenant.id, scope="structure", new_name="Profil (Struktur)")
    assert db.scalar(select(func.count()).select_from(ListAssignment).where(ListAssignment.tenant_id == structure.id)) == 0
    assert list_profile_service.function_list(db, structure.id) is not None

    cloned = TenantCloneService().clone_full(db, org.tenant.id, "Profil (Kopie)")
    assert list_profile_service.function_list(db, cloned.id).name == "Funktionen"
    cloned_commissions = db.scalar(select(ListDefinition).where(ListDefinition.tenant_id == cloned.id, ListDefinition.name == "Kommissionen"))
    assert [(r.valid_from, r.valid_to) for r in _rows(db, cloned_commissions)] == [(None, None)]


def test_function_list_takeover_of_bound_list_needs_mfa_proof(db, org):
    circle = Circle(tenant_id=org.tenant.id, name="Gebunden")
    db.add(circle)
    db.flush()
    manager = _proof(make_current_user(org.tenant.id, user_id=org.cora.id, permissions=EDIT | {P.READING_CIRCLES_MANAGE}))
    circle_source_service.bind_column(db, manager, circle, list_id=org.commissions.public_id, person_column="k2", filter_column=None, filter_value=None)
    db.commit()
    without_mfa = make_current_user(org.tenant.id, user_id=org.cora.id, permissions=EDIT | {P.SETTINGS_MANAGE})
    with pytest.raises(HTTPException) as exc:
        profile_routes.put_function_list(payload=FunctionListUpdate(list_id=org.commissions.public_id), db=db, user=without_mfa)
    assert exc.value.status_code in (401, 403)
    assert db.get(ListDefinition, org.commissions.id).system_key is None


def test_import_drops_bad_profile_config_and_foreign_journal_rows(db, org):
    from tests.test_tenant_export_import import _export_import, _rewrite_manifest

    _enable(db, org)
    list_routes.patch_entry(list_entry_id=org.finance.public_id, payload=ListEntryUpdate(values={"k2": _people(org.beat)}), db=db, user=org.editor)

    def damage(manifest):
        for row in manifest["tables"]["list_definition"]:
            row["profile_config"] = {"person_columns": ["x" * 500] * 50, "since_column": "y" * 5000, "evil": "z" * 9000}
        journal = manifest["tables"]["list_assignment"]
        journal.append({**journal[0], "column_key": "unbekannt"})

    imported, _warnings = _export_import(db, org.tenant.id, new_name="Profil (Archiv)", before_import=lambda path: _rewrite_manifest(path, damage))
    commissions = db.scalar(select(ListDefinition).where(ListDefinition.tenant_id == imported.id, ListDefinition.name == "Kommissionen"))
    assert commissions.profile_config == {"person_columns": []}
    assert [r.column_key for r in _rows(db, commissions)] == ["k2"]


def test_import_keeps_only_one_function_list(db, org):
    from tests.test_tenant_export_import import _export_import, _rewrite_manifest

    def damage(manifest):
        for row in manifest["tables"]["list_definition"]:
            row["system_key"] = "function"

    imported, _warnings = _export_import(db, org.tenant.id, new_name="Profil (doppelt)", before_import=lambda path: _rewrite_manifest(path, damage))
    assert db.scalar(select(func.count()).select_from(ListDefinition).where(
        ListDefinition.tenant_id == imported.id, ListDefinition.system_key.is_not(None))) == 1
