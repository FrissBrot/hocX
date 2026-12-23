"""Termin-Import-Fundament (1.19 I1): Dubletten, Teilimport nach Wahl (E8), neue Kategorien nur nach
Rückfrage und Ort mit Vorschlag (E10), Stapel mit Audit und «Rückgängig» 30 Tage nur für unveränderte,
unverknüpfte Termine (E7), Import aus geprüften Zeilen."""
from __future__ import annotations

import asyncio
import io
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import select, text
from starlette.datastructures import Headers

from app.api.routes import events as routes
from app.models import Event, ImportBatch
from app.services import event_import_review
from app.services.event_import_review import normalize_text, titles_similar
from tests.factories import make_app_user, make_current_user, make_event, make_list_definition, make_list_entry, make_tenant


def _upload(content: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(content.encode()), filename="termine.csv", headers=Headers({"content-type": "text/csv"}))


def _setup(db, role: str = "writer"):
    tenant = make_tenant(db)
    person = make_app_user(db, email=f"imp-{tenant.id}@example.com", tenant_id=tenant.id, role_code="writer")
    user = make_current_user(tenant.id, role=role, user_id=person.id)
    return tenant, user


def _preview(db, user, csv_text: str) -> dict:
    result = asyncio.run(routes._preview_events_csv_impl(file=_upload(csv_text), column_map="", db=db, user=user))
    return result if isinstance(result, dict) else result.model_dump()


def _import(db, user, csv_text: str, options: dict | None = None):
    return asyncio.run(routes._import_events_csv_impl(
        file=_upload(csv_text), column_map="", options=json.dumps(options) if options is not None else "", db=db, user=user,
    ))


def _audit(db, action: str, tenant_id: int) -> list[dict]:
    return [row[0] for row in db.execute(
        text("SELECT details_json FROM audit_log WHERE action = :a AND tenant_id = :t ORDER BY id"), {"a": action, "t": tenant_id},
    ).all()]


CSV = (
    "Datum;Titel;Tag;Ort\n"
    "14.03.2027;Waldtag;Wölfe;pfarreiheim\n"
    "14.03.2027;Waldtag!;Wölfe;Pfarreiheim\n"
    "21.03.2027;Höck;Biber;\n"
    "31.02.2027;Kaputt;;\n"
    "28.03.2027;Elternabend;wölfe;\n"
)


def _with_existing(db, tenant_id: int) -> Event:
    existing = make_event(db, tenant_id, title="Elternabend", event_date=date(2027, 3, 28))
    existing.tag = "Wölfe"
    existing.location = "Pfarreiheim"
    db.flush()
    return existing


# ── Vergleich ────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("left", "right", "similar"), [
    ("Waldtag", "waldtag!", True),
    ("Höck", "Hock", True),
    ("Elternabend", "Elternabend 2027", False),
    ("Pfingstlager", "Pfingstlagr", True),
    ("Waldtag", "Wandertag", False),
    ("", "Waldtag", False),
])
def test_titles_similar(left, right, similar):
    assert titles_similar(normalize_text(left), normalize_text(right)) is similar


# ── Vorschau ─────────────────────────────────────────────────────────────────────────────────


def test_preview_marks_duplicates_new_tags_and_location_suggestions(db):
    tenant, user = _setup(db)
    existing = _with_existing(db, tenant.id)
    preview = _preview(db, user, CSV)
    rows = {row["row_number"]: row for row in preview["rows"]}

    assert rows[2]["status"] == "ready" and rows[2]["location_suggestion"] == "Pfarreiheim"
    assert rows[2]["tag"] == "Wölfe" and rows[2]["tag_new"] is False
    # Dublette innerhalb der Datei (Satzzeichen zählen nicht)
    assert rows[3]["status"] == "duplicate" and rows[3]["duplicate"] == {"kind": "file", "row_number": 2}
    assert rows[3]["location_suggestion"] is None  # schon richtig geschrieben
    # Neuer Tag braucht eine Entscheidung
    assert rows[4]["tag_new"] is True
    assert preview["new_tags"] == [{"key": "biber", "value": "Biber", "count": 1}]
    assert rows[5]["status"] == "error"
    # Bestehender Termin, Tag in der Schreibweise des Bestands
    assert rows[6]["status"] == "duplicate" and rows[6]["duplicate"]["kind"] == "existing"
    assert rows[6]["duplicate"]["event_id"] == str(existing.public_id)
    assert rows[6]["tag"] == "Wölfe"
    assert preview["duplicate_count"] == 2 and preview["known_tags"] == ["Wölfe"]


def test_preview_ignores_confidential_events_of_others(db):
    """Kein Orakel: einen vertraulichen Termin, den die Person nicht sieht, meldet die Vorschau nicht."""
    tenant, user = _setup(db)
    secret = make_event(db, tenant.id, title="Elternabend", event_date=date(2027, 3, 28))
    secret.classification = 2
    secret.tag = "Geheim"
    db.flush()
    rows = {row["row_number"]: row for row in _preview(db, user, CSV)["rows"]}
    assert rows[6]["status"] == "ready"
    assert "Geheim" not in _preview(db, user, CSV)["known_tags"]


def test_preview_does_not_see_other_tenant(db):
    tenant, user = _setup(db)
    other = make_tenant(db, "Fremd")
    _with_existing(db, other.id)
    rows = {row["row_number"]: row for row in _preview(db, user, CSV)["rows"]}
    assert rows[6]["status"] == "ready" and rows[2]["location_suggestion"] is None


# ── Übernehmen ───────────────────────────────────────────────────────────────────────────────


def test_partial_import_with_decisions_creates_batch_and_audit(db):
    tenant, user = _setup(db)
    _with_existing(db, tenant.id)
    result = _import(db, user, CSV, {
        "selected_rows": [2, 4],
        "tag_decisions": {"biber": {"action": "create"}},
    })
    assert result.created_count == 2 and result.skipped_count == 3
    titles = sorted((event.title, event.tag, event.location) for event in result.events)
    assert titles == [("Höck", "Biber", None), ("Waldtag", "Wölfe", "Pfarreiheim")]
    batch = db.scalar(select(ImportBatch).where(ImportBatch.public_id == result.batch_id))
    assert batch.tenant_id == tenant.id and batch.created_count == 2 and batch.skipped_count == 3 and batch.source == "file"
    assert {event.import_batch_id for event in db.scalars(select(Event).where(Event.title.in_(["Höck", "Waldtag"]), Event.tenant_id == tenant.id))} == {batch.id}
    [details] = _audit(db, "event.imported", tenant.id)
    assert details == {"batch_id": str(batch.public_id), "count": 2, "skipped": 3, "source": "file", "format": "csv"}


def test_location_suggestion_can_be_declined_and_tags_mapped_or_cleared(db):
    tenant, user = _setup(db)
    _with_existing(db, tenant.id)
    result = _import(db, user, CSV, {
        "selected_rows": [2, 4], "apply_location_suggestions": False, "tag_decisions": {"biber": {"action": "map", "tag": "wölfe"}},
    })
    assert sorted((e.title, e.tag, e.location) for e in result.events) == [("Höck", "Wölfe", None), ("Waldtag", "Wölfe", "pfarreiheim")]
    result = _import(db, user, CSV, {"selected_rows": [4], "allow_duplicate_rows": [4], "tag_decisions": {"biber": {"action": "clear"}}})
    assert [(e.title, e.tag) for e in result.events] == [("Höck", None)]


def _expect_400(db, monkeypatch, call) -> dict:
    monkeypatch.setattr(db, "rollback", db.expire_all)  # echtes Rollback verwürfe die Testtransaktion (conftest)
    with pytest.raises(HTTPException) as caught:
        call()
    assert caught.value.status_code == 400
    return caught.value.detail


def test_new_tag_without_decision_is_refused(db, monkeypatch):
    tenant, user = _setup(db)
    detail = _expect_400(db, monkeypatch, lambda: _import(db, user, CSV, {"selected_rows": [4]}))
    assert detail["code"] == "import_tag_decision_missing" and detail["params"] == {"tag": "Biber"}
    assert db.scalar(select(Event.id).where(Event.tenant_id == tenant.id)) is None


def test_map_to_unknown_tag_is_refused(db, monkeypatch):
    _tenant, user = _setup(db)
    detail = _expect_400(db, monkeypatch, lambda: _import(db, user, CSV, {"selected_rows": [4], "tag_decisions": {"biber": {"action": "map", "tag": "Gibtsnicht"}}}))
    assert detail["code"] == "import_tag_decision_invalid"


def test_selected_error_row_is_refused(db, monkeypatch):
    _tenant, user = _setup(db)
    detail = _expect_400(db, monkeypatch, lambda: _import(db, user, CSV, {"selected_rows": [2, 5]}))
    assert detail == {"code": "import_selected_row_invalid", "message": "import_selected_row_invalid", "params": {"row": 5}}


def test_without_selection_an_error_row_still_blocks_everything(db, monkeypatch):
    tenant, user = _setup(db)
    _expect_400(db, monkeypatch, lambda: _import(db, user, CSV))
    assert db.scalar(select(Event.id).where(Event.tenant_id == tenant.id)) is None


def test_duplicates_are_skipped_unless_allowed_and_rechecked_on_import(db):
    tenant, user = _setup(db)
    _with_existing(db, tenant.id)
    # Zeile 3 (Dublette von 2) und 6 (gibt es schon) gewählt, aber nicht ausdrücklich erlaubt
    result = _import(db, user, CSV, {"selected_rows": [2, 3, 6]})
    assert [e.title for e in result.events] == ["Waldtag"] and result.skipped_duplicate_rows == [3, 6]
    # Inzwischen gibt es Zeile 2 schon (erster Import): erneute Prüfung beim Übernehmen
    again = _import(db, user, CSV, {"selected_rows": [2]})
    assert again.created_count == 0 and again.skipped_duplicate_rows == [2] and again.batch_id is None
    allowed = _import(db, user, CSV, {"selected_rows": [2, 6], "allow_duplicate_rows": [2, 6]})
    assert sorted(e.title for e in allowed.events) == ["Elternabend", "Waldtag"]


def test_reader_cannot_import_or_list_batches(db):
    tenant = make_tenant(db)
    reader = make_current_user(tenant.id, role="reader")
    with pytest.raises(HTTPException) as caught:
        _import(db, reader, CSV, {"selected_rows": [2]})
    assert caught.value.status_code == 403
    with pytest.raises(HTTPException) as caught:
        routes.list_event_import_batches(db=db, user=reader)
    assert caught.value.status_code == 403


def test_invalid_options_are_a_400(db):
    _tenant, user = _setup(db)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(routes._import_events_csv_impl(
            file=_upload(CSV), column_map="", options='{"selected_rows": "x"}', db=db, user=user,
        ))
    assert caught.value.status_code == 400 and caught.value.detail["code"] == "import_options_invalid"


# ── Zeilen als Daten ─────────────────────────────────────────────────────────────────────────


def test_rows_route_requires_selection_and_imports_like_a_file(db):
    tenant, user = _setup(db)
    payload = routes.EventImportRowsRequest(
        headers=["Datum", "Titel", "Beginn"], rows=[["2027-05-01", "Maibummel", "14:00"], ["", "", ""]], source="text",
    )
    with pytest.raises(HTTPException) as caught:
        routes.import_events_rows(payload=payload, db=db, user=user)
    assert caught.value.detail["code"] == "import_selection_required"
    preview = routes.preview_events_rows(payload=payload, db=db, user=user)
    assert [row["status"] for row in preview["rows"]] == ["ready"]
    payload.options = event_import_review.EventImportOptions(selected_rows=[2])
    result = routes.import_events_rows(payload=payload, db=db, user=user)
    assert result.created_count == 1 and result.events[0].start_time.isoformat() == "14:00:00"
    batch = db.scalar(select(ImportBatch).where(ImportBatch.public_id == result.batch_id))
    assert batch.source == "text"


@pytest.mark.parametrize("payload", [
    {"headers": ["a"] * 51, "rows": []},
    {"headers": ["Datum"], "rows": [["x" * 1001]]},
    {"headers": ["Datum"], "rows": [["a\x00"]]},
    {"headers": ["Datum"], "rows": [["1"] * 51]},
    {"headers": ["Datum"], "rows": [["1"]] * 2001},
])
def test_rows_request_limits(payload):
    with pytest.raises(ValueError):
        routes.EventImportRowsRequest(**payload)


# ── Rückgängig ───────────────────────────────────────────────────────────────────────────────


def _imported(db, user, csv_text: str = "Datum;Titel\n01.05.2027;A\n02.05.2027;B\n03.05.2027;C\n04.05.2027;D\n05.05.2027;E\n"):
    result = _import(db, user, csv_text, {"selected_rows": [2, 3, 4, 5, 6]})
    return result.batch_id, {event.title: db.get(Event, db.scalar(select(Event.id).where(Event.public_id == event.id))) for event in result.events}


def test_undo_deletes_only_unchanged_unlinked_events(db, monkeypatch):
    monkeypatch.setattr(db, "rollback", db.expire_all)
    tenant, user = _setup(db)
    batch_id, events = _imported(db, user)
    # B geändert (jede Änderung erhöht lock_version), C in einer Liste verknüpft, D mit Rückmeldung,
    # E mit automatisch zugeordnetem Zyklus/Foto bleibt löschbar wie A
    events["B"].lock_version = 2
    definition = make_list_definition(db, tenant.id, first_type="event", second_title=None)
    make_list_entry(db, definition.id, first_value={"event_id": events["C"].id})
    db.execute(text(
        "INSERT INTO event_attendance (tenant_id, event_id, participant_name_snapshot, expected, rsvp) "
        "VALUES (:t, :e, 'X', 'expected', 'accepted')"
    ), {"t": tenant.id, "e": events["D"].id})
    db.execute(text(
        "INSERT INTO event_attendance (tenant_id, event_id, participant_name_snapshot, expected) VALUES (:t, :e, 'Y', 'expected')"
    ), {"t": tenant.id, "e": events["E"].id})
    db.flush()

    preview = routes.preview_event_import_undo(batch_id=batch_id, db=db, user=user)
    assert preview["status"] == "active" and preview["delete_count"] == 2 and preview["kept_count"] == 3
    assert sorted((item["title"], item["reason"]) for item in preview["kept"]) == [("B", "changed"), ("C", "linked"), ("D", "linked")]

    result = routes.undo_event_import(batch_id=batch_id, db=db, user=user)
    assert result["deleted_count"] == 2 and result["kept_count"] == 3
    remaining = sorted(db.scalars(select(Event.title).where(Event.tenant_id == tenant.id)).all())
    assert remaining == ["B", "C", "D"]
    batch = db.scalar(select(ImportBatch).where(ImportBatch.public_id == batch_id))
    assert batch.undone_count == 2 and batch.kept_count == 3 and batch.undone_by == user.user_id
    assert _audit(db, "event.import_undone", tenant.id) == [{"batch_id": str(batch_id), "deleted": 2, "kept": 3}]
    listed = routes.list_event_import_batches(db=db, user=user)
    assert [(item["status"], item["created_count"]) for item in listed] == [("undone", 5)]

    with pytest.raises(HTTPException) as caught:
        routes.undo_event_import(batch_id=batch_id, db=db, user=user)
    assert caught.value.status_code == 409 and caught.value.detail["code"] == "import_already_undone"


def test_undo_after_30_days_is_refused(db, monkeypatch):
    monkeypatch.setattr(db, "rollback", db.expire_all)
    _tenant, user = _setup(db)
    batch_id, _events = _imported(db, user)
    db.execute(text("UPDATE import_batch SET created_at = :at WHERE public_id = :p"), {"at": datetime.now(UTC) - timedelta(days=31), "p": batch_id})
    db.expire_all()
    assert routes.preview_event_import_undo(batch_id=batch_id, db=db, user=user)["status"] == "expired"
    with pytest.raises(HTTPException) as caught:
        routes.undo_event_import(batch_id=batch_id, db=db, user=user)
    assert caught.value.status_code == 409 and caught.value.detail["code"] == "import_undo_expired"


def test_undo_of_other_tenant_batch_is_404(db):
    _tenant, user = _setup(db)
    batch_id, _events = _imported(db, user)
    _other, stranger = _setup(db)
    for call in (routes.preview_event_import_undo, routes.undo_event_import):
        with pytest.raises(HTTPException) as caught:
            call(batch_id=batch_id, db=db, user=stranger)
        assert caught.value.status_code == 404
    assert routes.list_event_import_batches(db=db, user=stranger) == []


def test_tenant_export_import_drops_the_import_batch(db):
    """Der Stapel gehört zur Quelle: ein importierter Termin kommt ohne Stapel in die neue Organisation
    (sonst zeigte der mandantengleiche FK auf einen fremden Stapel und der Import schlüge fehl)."""
    from tests.test_tenant_export_import import _export_import

    tenant, user = _setup(db)
    _imported(db, user)
    new_tenant, _warnings = _export_import(db, tenant.id, "full")
    new_tenant_id = new_tenant.id
    rows = db.execute(select(Event.title, Event.import_batch_id).where(Event.tenant_id == new_tenant_id)).all()
    assert sorted(title for title, _ in rows) == ["A", "B", "C", "D", "E"]
    assert {batch for _, batch in rows} == {None}


def test_undo_keeps_events_referenced_in_protocol_blocks_and_hidden_events(db, monkeypatch):
    """Security-Review I1: Termin-Verweise in JSON (Formularzeilen eines Protokoll-Blocks, als Zahl
    oder public_id) zählen als Verknüpfung; Termine, die die Person nicht sieht, löscht sie nie."""
    from tests.factories import make_protocol, make_protocol_element, make_protocol_element_block, make_template

    monkeypatch.setattr(db, "rollback", db.expire_all)
    tenant, user = _setup(db)
    batch_id, events = _imported(db, user)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    element = make_protocol_element(db, protocol.id)
    make_protocol_element_block(db, element.id, {"rows": [{"event_id": events["A"].id}, {"label": "x"}]})
    make_protocol_element_block(db, element.id, {"columns": [{"row_values": {"r1": {"event_id": str(events["B"].public_id)}}}]}, sort_index=1)
    events["C"].classification = 2
    db.flush()
    reader_scope_user = make_current_user(tenant.id, role="writer", user_id=user.user_id, max_classification=1)

    preview = routes.preview_event_import_undo(batch_id=batch_id, db=db, user=reader_scope_user)
    assert preview["delete_count"] == 2 and preview["kept_count"] == 3 and preview["kept_hidden_count"] == 1
    assert sorted(item["title"] for item in preview["kept"]) == ["A", "B"]
    result = routes.undo_event_import(batch_id=batch_id, db=db, user=reader_scope_user)
    assert result["deleted_count"] == 2
    remaining = db.scalars(select(Event.title).where(Event.tenant_id == tenant.id, Event.title.in_(list(events)))).all()
    assert sorted(remaining) == ["A", "B", "C"]


def test_duplicate_check_stays_fast_for_many_long_titles_on_one_day(db):
    """Security-Review I1: 2000 verschiedene, lange Titel am selben Tag dürfen die Vorschau nicht
    stundenlang beschäftigen (Ähnlichkeit nur mit gekürzten Titeln und Deckel je Datum)."""
    import random
    import string
    import time as clock

    rng = random.Random(7)
    rows = [
        {"row_number": index + 2, "error": None, "event_date": "2027-03-14", "tag": None, "location": None,
         "title": "".join(rng.choice(string.ascii_lowercase + " ") for _ in range(1000))}
        for index in range(2000)
    ]
    tenant, user = _setup(db)
    from app.services.event_visibility import event_read_scope

    started = clock.monotonic()
    event_import_review.review_rows(db, rows, scope=event_read_scope(user))
    assert clock.monotonic() - started < 20


def test_tenant_clone_drops_the_import_batch(db):
    from app.services.tenant_clone_service import TenantCloneService

    tenant, user = _setup(db)
    _imported(db, user)
    cloned = TenantCloneService().clone_full(db, tenant.id, "Klon mit Import")
    rows = db.execute(select(Event.title, Event.import_batch_id).where(Event.tenant_id == cloned.id)).all()
    assert len(rows) == 5 and {batch for _, batch in rows} == {None}
