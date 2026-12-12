"""Berechtigungs-Konsistenz (Bericht 2026-12-04, Funde B-1, B-6, B-7, B-8, B-10).

Eine Liste oder Zusammenfassung darf nichts zeigen, was das anfragende Konto über die Einzelroute
nicht lesen dürfte:

- B-1: Claude-Benutzerliste/Suche (settings.manage) - Login-E-Mail und Suche nach E-Mail-Teilen nur
  mit access.manage (wie GET /users).
- B-7: Admin-Sicht fremder Claude-Verbindungen - Namen von Vorlagen, Alben und Abgaben nur nach den
  eigenen Leserechten, sonst nur die Anzahl.
- B-6: Termin je Foto über ein Protokoll nur aus lesbaren (abgeschlossenen) Protokollen.
- B-8: Zyklusjahre einer Zyklus-Konfiguration nur aus lesbaren Protokollen.
- B-10: eigene Bussen bleiben, Protokollangaben eines nicht lesbaren Protokolls werden geleert.
"""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import claude_access as claude_routes
from app.api.routes import cycle_configs as cycle_routes
from app.api.routes import fines as fine_routes
from app.claude_access import connections
from app.claude_access.config_schema import ConnectionConfig
from app.models import ClaudeConnection
from app.models.entities import (
    PhotoAlbum,
    Protocol,
    ProtocolImage,
    ResourceAssignment,
    StoredFile,
    SubmissionAssignment,
    Template,
    UserTemplateAccess,
)
from app.schemas.fines import AttendanceFineListItem
from tests.factories import (
    make_app_user,
    make_current_user,
    make_cycle_config,
    make_event,
    make_finance_account,
    make_fine,
    make_list_definition,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)
from tests.test_claude_access import (  # noqa: F401 - Fixtures club, connector_settings, jpeg
    BASE,
    CLIENT_ID,
    _call,
    _connection,
    _payload,
    club,
    connector_settings,
    jpeg,
)


# ── B-1: E-Mail in der Claude-Benutzerliste ─────────────────────────────────────────────────


def _users(db, user, q: str | None = None) -> dict[str, str | None]:
    if q is None:
        result = claude_routes.list_tenant_users(offset=0, limit=200, db=db, user=user)
    else:
        result = claude_routes.search_tenant_users(claude_routes.TenantUserSearch(q=q), db=db, user=user)
    return {item["display_name"]: item["email"] for item in result["items"]}


def test_b1_email_only_with_access_manage(db, club):
    settings_only = make_current_user(club["tenant"].id, permissions=frozenset({"settings.manage"}))
    listed = _users(db, settings_only)
    assert "Anna Muster" in listed and "Fritz Fremd" not in listed
    assert all(email is None for email in listed.values())
    # Suche nach einem E-Mail-Teil trifft ohne access.manage nichts, nach dem Namen schon
    assert _users(db, settings_only, "anna-claude") == {}
    assert _users(db, settings_only, "Muster") == {"Anna Muster": None}

    with_access = make_current_user(club["tenant"].id, permissions=frozenset({"settings.manage", "access.manage"}))
    assert _users(db, with_access)["Anna Muster"] == "anna-claude@example.com"
    assert _users(db, with_access, "anna-claude") == {"Anna Muster": "anna-claude@example.com"}
    # Fremder Mandant bleibt unsichtbar, auch über die E-Mail
    assert _users(db, with_access, "fremd-claude") == {}


def test_b1_state_change_answer_follows_the_same_rule(db, club):
    settings_only = make_current_user(club["tenant"].id, permissions=frozenset({"settings.manage"}), features=frozenset({"claude_access"}))
    result = claude_routes.put_tenant_user(club["anna"].public_id, claude_routes.UserStateUpdate(state="blocked"), db=db, user=settings_only)
    assert result["display_name"] == "Anna Muster" and result["email"] is None


def test_b1_requires_settings_manage(db, club):
    with pytest.raises(HTTPException) as exc:
        claude_routes.list_tenant_users(offset=0, limit=10, db=db, user=make_current_user(club["tenant"].id, permissions=frozenset({"access.manage"})))
    assert exc.value.status_code == 403


# ── B-7: Admin-Sicht fremder Verbindungen ───────────────────────────────────────────────────


@pytest.fixture
def b7(db, club):
    tenant_id = club["tenant"].id
    definition = make_list_definition(db, tenant_id, name="Lagerliste")
    assignment = SubmissionAssignment(tenant_id=tenant_id, title="Geheime Abgabe Lagerfotos", public_slug=f"b7-{uuid.uuid4().hex[:8]}",
                                      source_type="list", list_definition_id=definition.id, deadline=date(2026, 6, 1))
    db.add(assignment)
    db.flush()
    sub_album = PhotoAlbum(tenant_id=tenant_id, name="Geheime Abgabe Lagerfotos", kind="submission", submission_assignment_id=assignment.id)
    db.add(sub_album)
    db.flush()
    config = {
        "schema_version": 1,
        "protocols": {"template_ids": [str(club["template"].public_id)]},
        "photos": {"album_ids": [str(club["album"].id), str(sub_album.id)]},
        "submissions": {"assignment_ids": [str(assignment.public_id)]},
    }
    row = ClaudeConnection(tenant_id=tenant_id, user_id=club["anna"].id, name="Annas Verbindung", status="active",
                           config=ConnectionConfig.model_validate(config).model_dump(mode="json"),
                           expires_at=datetime.now(UTC) + timedelta(days=30), authorized_at=datetime.now(UTC),
                           client_id=CLIENT_ID, client_host="claude.ai", resource=f"{BASE}/mcp")
    db.add(row)
    db.flush()
    return {"assignment": assignment, "sub_album": sub_album, "row": row}


def _admin_summary(db, user, row) -> dict:
    items = claude_routes.list_tenant_connections(status=None, offset=0, limit=100, db=db, user=user)["items"]
    return next(item["summary"] for item in items if item["id"] == row.public_id)


def test_b7_settings_manage_alone_sees_only_counts(db, club, b7):
    admin = make_current_user(club["tenant"].id, permissions=frozenset({"settings.manage"}))
    summary = _admin_summary(db, admin, b7["row"])
    assert summary["protocols"]["templates"] == [] and summary["protocols"]["hidden_templates"] == 1
    assert summary["photos"]["albums"] == [] and summary["photos"]["hidden_albums"] == 2
    assert summary["submissions"]["assignments"] == [] and summary["submissions"]["hidden_assignments"] == 1
    assert "Geheime Abgabe Lagerfotos" not in str(summary) and "Vorstand" not in str(summary)


def test_b7_names_with_own_read_rights(db, club, b7):
    admin = make_current_user(club["tenant"].id, permissions=frozenset({"settings.manage", "meetings.read", "photos.read", "submissions.read"}))
    summary = _admin_summary(db, admin, b7["row"])
    assert summary["protocols"]["templates"] == ["Vorstand"] and summary["protocols"]["hidden_templates"] == 0
    assert sorted(summary["photos"]["albums"]) == ["Geheime Abgabe Lagerfotos", "Sommerlager"] and summary["photos"]["hidden_albums"] == 0
    assert summary["submissions"]["assignments"] == ["Geheime Abgabe Lagerfotos"] and summary["submissions"]["hidden_assignments"] == 0


def test_b7_assigned_only_submissions_and_restricted_templates(db, club, b7):
    tenant_id = club["tenant"].id
    account = make_app_user(db, "b7-pruefer@example.com", tenant_id=tenant_id, role_code="reader")
    # Eingeschränkter Leser: nur der Vorlage «Lagerleitung» zugeordnet
    db.add(UserTemplateAccess(user_id=account.id, tenant_id=tenant_id, template_id=club["template_b"].id))
    db.flush()
    scoped = dataclasses.replace(
        make_current_user(tenant_id, user_id=account.id, permissions=frozenset({"settings.manage", "meetings.read", "photos.read", "submissions.read"})),
        assigned_only=frozenset({"submissions.read"}),
    )
    summary = _admin_summary(db, scoped, b7["row"])
    assert summary["protocols"]["templates"] == [] and summary["protocols"]["hidden_templates"] == 1
    # Manuelles Album bleibt, das Album des nicht zugewiesenen Auftrags nicht
    assert summary["photos"]["albums"] == ["Sommerlager"] and summary["photos"]["hidden_albums"] == 1
    assert summary["submissions"]["assignments"] == [] and summary["submissions"]["hidden_assignments"] == 1
    # Als Prüfer zugewiesen: Titel sichtbar
    db.add(ResourceAssignment(tenant_id=tenant_id, resource_type="submission_assignment", resource_id=b7["assignment"].id, user_id=account.id))
    db.flush()
    summary = _admin_summary(db, scoped, b7["row"])
    assert summary["submissions"]["assignments"] == ["Geheime Abgabe Lagerfotos"]
    assert summary["photos"]["hidden_albums"] == 0


def test_b7_owner_summary_unchanged_and_foreign_admin_sees_nothing(db, club, b7):
    own = connections.summary(db, club["tenant"].id, b7["row"].config)
    assert own["protocols"]["templates"] == ["Vorstand"] and "hidden_templates" not in own["protocols"]
    assert own["submissions"]["assignments"] == ["Geheime Abgabe Lagerfotos"]
    foreign_admin = make_current_user(club["other"].id, permissions=frozenset({"settings.manage", "meetings.read", "photos.read", "submissions.read"}))
    items = claude_routes.list_tenant_connections(status=None, offset=0, limit=100, db=db, user=foreign_admin)["items"]
    assert all(item["id"] != b7["row"].public_id for item in items)


# ── B-6: Termin je Foto nur über lesbare Protokolle ─────────────────────────────────────────


def _image_in(db, protocol_id: int, stored: StoredFile, sort_index: int) -> None:
    element = make_protocol_element(db, protocol_id, section_name="Bilder", sort_index=sort_index)
    block = make_protocol_element_block(db, element.id, {}, element_type_code="image")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=stored.id))
    db.flush()


def test_b6_draft_protocol_event_not_attached_to_photo(db, club):
    from sqlalchemy import text

    db.execute(text("UPDATE claude_access_tenant SET area_events = true"))
    tenant_id = club["tenant"].id
    secret = make_event(db, tenant_id, "Geheimsitzung Vorstand", date(2026, 4, 1))
    public = make_event(db, tenant_id, "Hauptversammlung", date(2026, 3, 1))
    stored = StoredFile(tenant_id=tenant_id, original_name="b6.jpg", mime_type="image/jpeg", storage_path=f"uploads/{uuid.uuid4().hex}.jpg")
    db.add(stored)
    db.flush()
    # Dasselbe Bild im abgeschlossenen Protokoll (ohne Termin) und im Entwurf mit Termin
    _image_in(db, club["final"].id, stored, 21)
    _image_in(db, club["draft"].id, stored, 22)
    db.execute(Protocol.__table__.update().where(Protocol.id == club["draft"].id).values(event_id=secret.id))
    db.flush()
    _row, access, _ = _connection(db, club["anna"], {"photos": {"sources": ["protocol_image"]}})
    items = {item["dateiname"]: item for item in _payload(_call(db, access, "photos_search", {}))["fotos"]}
    # Seit 1.16 hat jedes Protokoll einen Termin: das lesbare, abgeschlossene darf seinen zeigen,
    # der Termin des Entwurfs nie
    assert items["b6.jpg"]["termin"] is None or items["b6.jpg"]["termin"]["titel"] != "Geheimsitzung Vorstand"
    assert _payload(_call(db, access, "photos_search", {"event": "Geheimsitzung"}))["fotos"] == []
    assert _payload(_call(db, access, "photos_search", {"event_id": str(secret.public_id)}))["fotos"] == []
    # Termin am abgeschlossenen Protokoll: weiterhin verknüpft
    db.execute(Protocol.__table__.update().where(Protocol.id == club["final"].id).values(event_id=public.id))
    db.flush()
    found = _payload(_call(db, access, "photos_search", {"event": "Hauptversammlung"}))["fotos"]
    assert [item["dateiname"] for item in found] == ["b6.jpg"]
    assert found[0]["termin"]["titel"] == "Hauptversammlung"


# ── B-8: Zyklusjahre nur aus lesbaren Protokollen ───────────────────────────────────────────


@pytest.fixture
def cycles(db):
    tenant = make_tenant(db, "Zyklusverein B8")
    other = make_tenant(db, "Fremdverein B8")
    config = make_cycle_config(db, tenant.id, name="Vereinsjahr")
    template = make_template(db, tenant.id, "Vorstand B8")
    db.execute(Template.__table__.update().where(Template.id == template.id).values(cycle_config_id=config.id))
    make_protocol(db, tenant.id, template.id, "V-1/2020", date(2020, 5, 1), status="abgeschlossen")
    draft = make_protocol(db, tenant.id, template.id, "V-1/2035", date(2035, 5, 1), status="geplant")
    db.flush()
    return {"tenant": tenant, "other": other, "config": config, "template": template, "draft": draft}


def _years(db, user, config) -> set[int]:
    return {info.cycle_year for info in cycle_routes.list_cycles(config.public_id, db=db, user=user)}


def test_b8_cycle_years_only_from_readable_protocols(db, cycles):
    reader = make_current_user(cycles["tenant"].id, permissions=frozenset({"meetings.read"}))
    years = _years(db, reader, cycles["config"])
    assert 2020 in years and 2035 not in years
    drafts = make_current_user(cycles["tenant"].id, permissions=frozenset({"meetings.read", "meetings.read_drafts"}))
    assert {2020, 2035} <= _years(db, drafts, cycles["config"])


def test_b8_restricted_reader_and_foreign_tenant(db, cycles):
    from app.models.entities import UserProtocolAccess

    tenant_id = cycles["tenant"].id
    account = make_app_user(db, "b8-leser@example.com", tenant_id=tenant_id)
    db.add(UserTemplateAccess(user_id=account.id, tenant_id=tenant_id, template_id=cycles["template"].id))
    db.add(UserProtocolAccess(user_id=account.id, tenant_id=tenant_id, protocol_id=cycles["draft"].id))
    db.flush()
    restricted = make_current_user(tenant_id, user_id=account.id, permissions=frozenset({"meetings.read"}))
    years = _years(db, restricted, cycles["config"])
    assert 2035 in years and 2020 not in years
    foreign = make_current_user(cycles["other"].id, permissions=frozenset({"meetings.read", "meetings.read_drafts"}))
    with pytest.raises(HTTPException) as exc:
        cycle_routes.list_cycles(cycles["config"].public_id, db=db, user=foreign)
    assert exc.value.status_code == 404


# ── B-10: eigene Bussen ohne Angaben nicht lesbarer Protokolle ──────────────────────────────


@pytest.fixture
def own_fines(db):
    tenant = make_tenant(db, "Bussenverein B10")
    template = make_template(db, tenant.id, "Training")
    draft = make_protocol(db, tenant.id, template.id, "P-2/2026", date(2026, 4, 1), status="durchgeführt")
    final = make_protocol(db, tenant.id, template.id, "P-1/2026", date(2026, 3, 1), status="abgeschlossen")
    account = make_finance_account(db, tenant.id)
    member = make_app_user(db, "b10-mitglied@example.com", tenant_id=tenant.id)
    fines = {}
    for protocol in (draft, final):
        fine = make_fine(db, protocol.id, account.id, amount=Decimal("5.00"), participant_name_snapshot="Mia Mitglied")
        fine.participant_id = member.id
        fines[protocol.id] = fine
    # Busse aus dem abgeschlossenen Protokoll, eingezogen im nicht lesbaren
    fines[final.id].closed_in_protocol_id = draft.id
    db.flush()
    other = make_tenant(db, "Fremdverein B10")
    return {"tenant": tenant, "draft": draft, "final": final, "member": member, "fines": fines, "other": other}


def _own(db, user) -> dict[uuid.UUID, AttendanceFineListItem]:
    return {item.id: item for item in fine_routes.list_fines(skip=0, limit=50, fine_status=None, db=db, user=user)}


def test_b10_own_fines_keep_amount_but_hide_unreadable_protocol(db, own_fines):
    member = make_current_user(own_fines["tenant"].id, user_id=own_fines["member"].id, permissions=frozenset({"meetings.read"}))
    items = _own(db, member)
    hidden = items[own_fines["fines"][own_fines["draft"].id].public_id]
    assert hidden.amount == Decimal("5.00")
    assert hidden.protocol_id is None and hidden.protocol_number is None and hidden.protocol_date is None
    visible = items[own_fines["fines"][own_fines["final"].id].public_id]
    assert visible.protocol_id == own_fines["final"].public_id and visible.protocol_number == "P-1/2026" and visible.protocol_date == "2026-03-01"
    assert visible.closed_in_protocol_id is None
    # Antwortmodell akzeptiert die geleerten Felder
    AttendanceFineListItem.model_validate(hidden.model_dump())


def test_b10_with_read_drafts_and_without_meetings_read(db, own_fines):
    drafts = make_current_user(own_fines["tenant"].id, user_id=own_fines["member"].id, permissions=frozenset({"meetings.read", "meetings.read_drafts"}))
    items = _own(db, drafts)
    assert {item.protocol_number for item in items.values()} == {"P-1/2026", "P-2/2026"}
    assert items[own_fines["fines"][own_fines["final"].id].public_id].closed_in_protocol_id == own_fines["draft"].public_id
    nothing = make_current_user(own_fines["tenant"].id, user_id=own_fines["member"].id, permissions=frozenset())
    items = _own(db, nothing)
    assert len(items) == 2 and all(item.protocol_id is None and item.protocol_number is None for item in items.values())


def test_b10_foreign_tenant_sees_no_fines(db, own_fines):
    stranger = make_current_user(own_fines["other"].id, user_id=own_fines["member"].id, permissions=frozenset({"meetings.read"}))
    assert _own(db, stranger) == {}
    assert db.scalar(select(Protocol.status).where(Protocol.id == own_fines["draft"].id)) == "durchgeführt"
