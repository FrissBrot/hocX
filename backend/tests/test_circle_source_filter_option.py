"""Lesekreise aus Listen mit Filter über Auswahl-Option und Ja/Nein (1.17, Paket L3, Migration 1440).

- Filter bindet an die ID der Option, nicht an ihren Text: Umbenennen ändert nichts.
- Ja/Nein-Spalte als Filter (nur Ja bzw. nur Nein).
- Option fällt weg: Werte umgehängt → Bindung zieht mit; geleert/unbenutzt → «Quelle fehlt»
  (kein Abgleich, letzte Mitglieder bleiben), beides auditiert. Nie stilles Leeren.
- Umhängen, das Kreise erweitert, bleibt ohne Kreis-Recht durch Selbsteintrag-/Massenschutz begrenzt.
- Export/Import der Quelle mit Option bzw. Ja/Nein; bestehende Text-Filter unverändert.
"""
from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, text

from app.api.routes import lists as list_routes
from app.api.routes import reading_circles as routes
from app.core.permissions import P
from app.models import Circle, CircleMember, ListColumn
from app.models.entities import CircleSource
from app.schemas.circle_source import CircleSourceBind, CircleSourcePreviewRequest
from app.schemas.list_definition import ListColumnUpdate
from app.services import circle_source_service
from tests.factories import make_app_user, make_current_user, make_list_definition, make_list_entry, make_tenant

EDIT = frozenset({P.MEETINGS_READ, P.MEETINGS_EDIT})
MANAGE = EDIT | {P.READING_CIRCLES_MANAGE}
OPTIONS = [{"id": "optTech", "label": "Technik"}, {"id": "optLeit", "label": "Leitung"}, {"id": "optKueche", "label": "Küche"}]


def _proof(user):
    return dataclasses.replace(user, mfa_verified=True, auth_time=datetime.now(UTC))


def _code(exc) -> str:
    detail = exc.value.detail
    return detail.get("code") if isinstance(detail, dict) else str(detail)


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Kreis-Option-Organisation")
    people = {
        key: make_app_user(db, f"{key}-option@example.com", tenant_id=tenant.id, first_name=key.title(), last_name="Option", role_code=role)
        for key, role in (("anna", "reader"), ("beat", "reader"), ("cora", "writer"), ("verwalter", "admin"))
    }
    # Gruppen: Name (Text) · Mitglieder (Personen) · Bereich (Auswahl) · Aktiv (Ja/Nein)
    groups = make_list_definition(db, tenant.id, "Gruppen", first_title="Name", second_title="Mitglieder", second_type="participants")
    groups.columns.append(ListColumn(key="k3", title="Bereich", value_type="choice", sort_index=30, config_json={"options": OPTIONS}))
    groups.columns.append(ListColumn(key="k4", title="Aktiv", value_type="boolean", sort_index=40, config_json={}))
    db.flush()
    entries = {
        "tech": make_list_entry(db, groups.id, 10, values={"k1": {"text_value": "TK"}, "k2": {"participant_ids": [people["anna"].id]},
                                                            "k3": {"option_id": "optTech"}, "k4": {"bool_value": True}}),
        "leit": make_list_entry(db, groups.id, 20, values={"k1": {"text_value": "Leitung"}, "k2": {"participant_ids": [people["beat"].id]},
                                                            "k3": {"option_id": "optLeit"}}),
        "kueche": make_list_entry(db, groups.id, 30, values={"k1": {"text_value": "Küche"}, "k2": {"participant_ids": [people["cora"].id]},
                                                              "k3": {"option_id": "optKueche"}}),
    }
    circle = Circle(tenant_id=tenant.id, name="Technik")
    db.add(circle)
    db.flush()

    def user(key, permissions=EDIT):
        return _proof(make_current_user(tenant.id, user_id=people[key].id, permissions=frozenset(permissions)))

    return SimpleNamespace(tenant=tenant, people=people, groups=groups, entries=entries, circle=circle,
                           users={"cora": user("cora"), "verwalter": user("verwalter", MANAGE)})


def _members(db, circle_id):
    return set(db.scalars(select(CircleMember.user_id).where(
        CircleMember.circle_id == circle_id, CircleMember.kind == "user", CircleMember.source_id.is_not(None),
    )))


def _bind(db, org, **filter_):
    return routes.bind_reading_circle_source(
        circle_id=org.circle.public_id,
        payload=CircleSourceBind(list_id=org.groups.public_id, person_column="k2", **filter_),
        db=db, user=org.users["verwalter"],
    )


def _set_options(db, org, options, moves=None, user="verwalter"):
    return list_routes.patch_column(
        list_definition_id=org.groups.public_id, column_id="k3",
        payload=ListColumnUpdate(config={"options": options}, option_moves=moves),
        db=db, user=org.users[user],
    )


def _source(db, org) -> CircleSource:
    db.expire_all()
    circle = db.get(Circle, org.circle.id)
    return db.get(CircleSource, circle.source_id)


def _audits(db, tenant_id, action):
    return db.execute(text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"),
                      {"t": tenant_id, "a": action}).scalars().all()


def test_choice_filter_binds_to_option_id_and_survives_rename(db, org):
    read = _bind(db, org, filter_column="k3", filter_option_id="optTech")
    assert read.source.filter_option_id == "optTech" and read.source.filter_value is None and not read.source.filter_missing
    assert _members(db, org.circle.id) == {org.people["anna"].id}
    # Option umbenennen: gleiche ID, Kreis unverändert
    _set_options(db, org, [{"id": "optTech", "label": "Technik & Bau"}, *OPTIONS[1:]])
    circle_source_service.resync(db, org.users["verwalter"], _source(db, org))
    assert _members(db, org.circle.id) == {org.people["anna"].id}
    assert _audits(db, org.tenant.id, "circle.source_bound")[-1]["filter_type"] == "choice"


def test_yes_no_filter(db, org):
    _bind(db, org, filter_column="k4", filter_bool=True)
    assert _members(db, org.circle.id) == {org.people["anna"].id}
    _bind(db, org, filter_column="k4", filter_bool=False)
    assert _members(db, org.circle.id) == {org.people["beat"].id, org.people["cora"].id}


def test_preview_with_option_filter(db, org):
    preview = routes.preview_circle_source(
        payload=CircleSourcePreviewRequest(kind="list_column", list_id=org.groups.public_id, person_column="k2", filter_column="k3",
                                           filter_option_id="optLeit"),
        db=db, user=org.users["verwalter"],
    )
    assert preview.people_count == 1


@pytest.mark.parametrize("filter_", [
    {"filter_column": "k3", "filter_option_id": "unknown1"},  # Option nicht in der Spalte
    {"filter_column": "k3", "filter_value": "Technik"},  # Text auf Auswahl-Spalte
    {"filter_column": "k4", "filter_option_id": "optTech"},  # Option auf Ja/Nein-Spalte
    {"filter_column": "k1", "filter_bool": True},  # Ja/Nein auf Text-Spalte
    {"filter_column": "k2", "filter_value": "x"},  # Personen-Spalte ist kein Filter
])
def test_filter_must_match_column_type(db, org, filter_):
    with pytest.raises(HTTPException) as exc:
        _bind(db, org, **filter_)
    assert exc.value.status_code == 400


def test_schema_requires_exactly_one_filter_value():
    for bad in (
        {"filter_column": "k3"}, {"filter_option_id": "optTech"}, {"filter_column": "k3", "filter_option_id": "optTech", "filter_bool": True},
        {"filter_column": "k3", "filter_option_id": "kein gültiger"},
    ):
        with pytest.raises(ValidationError):
            CircleSourceBind(list_id="00000000-0000-0000-0000-000000000000", person_column="k2", **bad)


def test_text_filter_unchanged(db, org):
    read = _bind(db, org, filter_column="k1", filter_value="leitung")
    assert read.source.filter_value == "leitung" and read.source.filter_option_id is None
    assert _members(db, org.circle.id) == {org.people["beat"].id}


def test_moved_option_moves_the_binding(db, org):
    _bind(db, org, filter_column="k3", filter_option_id="optTech")
    # «Technik» fällt weg, Werte auf «Leitung» umgehängt: Kreis folgt der Option «Leitung»
    _set_options(db, org, OPTIONS[1:], moves={"optTech": "optLeit"})
    source = _source(db, org)
    assert source.filter_option_id == "optLeit"
    assert _members(db, org.circle.id) == {org.people["anna"].id, org.people["beat"].id}
    moved = _audits(db, org.tenant.id, "circle.source_filter_moved")
    assert moved and moved[-1]["option"] == "optTech" and moved[-1]["target"] == "optLeit"


def test_cleared_option_marks_source_missing_and_keeps_members(db, org):
    _bind(db, org, filter_column="k3", filter_option_id="optTech")
    _set_options(db, org, OPTIONS[1:], moves={"optTech": None})
    source = _source(db, org)
    assert source.filter_option_id == "optTech"  # bleibt stehen: «Quelle fehlt»
    read = circle_source_service.read_sources(db, org.tenant.id, [source])[0]
    assert read.filter_missing and not read.missing
    # Nie still leeren: weder beim Speichern noch beim Abgleich (auch nachts)
    assert _members(db, org.circle.id) == {org.people["anna"].id}
    circle_source_service.resync(db, org.users["verwalter"], source)
    circle_source_service.run_job(db)
    assert _members(db, org.circle.id) == {org.people["anna"].id}
    assert _audits(db, org.tenant.id, "circle.source_filter_missing")
    # Neu binden hebt den Zustand auf
    _bind(db, org, filter_column="k3", filter_option_id="optLeit")
    assert _members(db, org.circle.id) == {org.people["beat"].id}


def test_unused_bound_option_removed_marks_missing(db, org):
    _bind(db, org, filter_column="k3", filter_option_id="optKueche")
    org.entries["kueche"].values_json = {**org.entries["kueche"].values_json, "k3": {"option_id": "optLeit"}}
    db.flush()
    circle_source_service.resync(db, org.users["verwalter"], _source(db, org))
    _set_options(db, org, OPTIONS[:2])
    assert circle_source_service.read_sources(db, org.tenant.id, [_source(db, org)])[0].filter_missing


def test_moving_values_into_own_circle_needs_circle_right(db, org):
    """Cora (ohne Kreis-Recht) hängt «Küche» (ihr Eintrag) auf «Technik» um - der Kreis «Technik» bekäme
    sie selbst: 403 wie bei einer Eintragsänderung, nichts gespeichert."""
    _bind(db, org, filter_column="k3", filter_option_id="optTech")
    with pytest.raises(HTTPException) as exc:
        _set_options(db, org, OPTIONS[:2], moves={"optKueche": "optTech"}, user="cora")
    assert exc.value.status_code == 403 and _code(exc) == "circle_self_enrollment"


def test_export_and_restore_keep_option_and_yes_no_filter(db, org):
    _bind(db, org, filter_column="k3", filter_option_id="optLeit")
    rows = circle_source_service.export_rows(db, org.tenant.id)
    assert rows[0]["filter_option_id"] == "optLeit" and rows[0]["filter_bool"] is None
    tenant2 = make_tenant(db, "Kreis-Option-Ziel")
    copy = make_list_definition(db, tenant2.id, "Gruppen", first_title="Name", second_title="Mitglieder", second_type="participants")
    copy.columns.append(ListColumn(key="k3", title="Bereich", value_type="choice", sort_index=30, config_json={"options": OPTIONS}))
    copy.columns.append(ListColumn(key="k4", title="Aktiv", value_type="boolean", sort_index=40, config_json={}))
    db.flush()
    bool_row = {**rows[0], "id": 999, "filter_column_key": "k4", "filter_option_id": None, "filter_bool": False}
    bad_row = {**rows[0], "id": 998, "filter_option_id": None}  # Auswahl-Spalte ohne Option: Quelle fehlt
    source_map = circle_source_service.restore_sources(
        db, tenant2.id, [{**rows[0], "list_definition_id": rows[0]["list_definition_id"]}, bool_row, bad_row],
        list_map={rows[0]["list_definition_id"]: copy.id}, entry_map={}, circle_rows=[], circle_map={}, derived_members=[],
    )
    restored = {old: db.get(CircleSource, new) for old, new in source_map.items()}
    assert restored[rows[0]["id"]].filter_option_id == "optLeit"
    assert restored[999].filter_bool is False and restored[999].filter_option_id is None
    assert restored[998].list_definition_id is None and restored[998].filter_column_id is None


def test_database_check_allows_only_one_filter(db, org):
    k3 = next(c.id for c in org.groups.columns if c.key == "k3")
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(text(
            "INSERT INTO circle_source (tenant_id, kind, list_definition_id, person_column_id, filter_column_id, filter_option_id, filter_bool) "
            "VALUES (:t, 'list_column', :l, :p, :f, 'optTech', true)"
        ), {"t": org.tenant.id, "l": org.groups.id, "p": next(c.id for c in org.groups.columns if c.key == "k2"), "f": k3})
    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(text(
            "INSERT INTO circle_source (tenant_id, kind, list_definition_id, person_column_id, filter_column_id, filter_option_id) "
            "VALUES (:t, 'list_column', :l, :p, :f, 'x y')"
        ), {"t": org.tenant.id, "l": org.groups.id, "p": next(c.id for c in org.groups.columns if c.key == "k2"), "f": k3})


def test_guard_sees_new_option_when_values_move_onto_it(db, org):
    """Security-Review L3: Ziel-Option im selben Aufruf neu - der Schutz prüft gegen die NEUEN Optionen
    (sonst gälte sie als «fehlt», der Schutz sähe nichts und der Abgleich danach erweiterte ungeprüft)."""
    _bind(db, org, filter_column="k3", filter_option_id="optTech")
    definition = org.groups
    column = next(c for c in definition.columns if c.key == "k3")
    new_config = {"options": [{"id": "optLeit", "label": "Leitung"}, {"id": "optNeu1", "label": "Neu"}]}
    # Werte von Technik (Anna) und Küche (Cora) auf die neue Option, Bindung zieht von Technik mit
    db.execute(text("UPDATE list_entry SET values_json = jsonb_set(values_json, '{k3}', '{\"option_id\": \"optNeu1\"}') "
                    "WHERE list_definition_id = :d AND values_json->'k3'->>'option_id' IN ('optTech', 'optKueche')"), {"d": definition.id})
    with pytest.raises(HTTPException) as exc:
        circle_source_service.options_changed(db, org.users["cora"], definition, column, removed={"optTech", "optKueche"},
                                              moves={"optTech": "optNeu1", "optKueche": "optNeu1"}, new_config=new_config)
    assert exc.value.status_code == 403 and _code(exc) == "circle_self_enrollment"
