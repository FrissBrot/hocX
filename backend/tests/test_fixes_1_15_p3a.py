"""Fix-Paket P3a (1.15): Protokolle, Pendenzen, Dokumente, Finanzen - ohne Migration.

Je Fund ein kurzer Test am kleinsten Einstiegspunkt (Service, Schema oder Route direkt aufgerufen)."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.documents import conditions, exports
from app.documents import service as document_service
from app.documents.context import BuildContext
from app.documents.providers import finance as finance_provider
from app.models import FinanceTransaction
from app.schemas.fines import AttendanceFineCreate
from app.schemas.list_definition import ListColumnCreate, ListDefinitionCreate, ListDefinitionUpdate
from app.schemas.protocol import TODO_TAGS_MAX, ProtocolTodoCreate, ProtocolTodoUpdate
from app.services import statistics_common
from app.services.block_config_shape import BlockConfigShapeError, check_block_config_shape
from app.services.data_export import personal
from app.services.list_service import _uuid_or_error
from app.services.protocol_todo_service import ProtocolTodoService
from app.services.word_import_service import _extract_date
from tests.factories import (
    make_app_user,
    make_current_user,
    make_finance_account,
    make_fine,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_text,
    make_protocol_todo,
    make_template,
    make_tenant,
)


# ── F-340: Kleinkram Dokumente ────────────────────────────────────────────────────────────────


def test_csv_amounts_with_currency_get_no_apostrophe_but_formulas_still_do():
    assert exports._csv_cell("-12.50 CHF") == "-12.50 CHF"
    assert exports._csv_cell("+1'250.00 €") == "+1'250.00 €"
    assert exports._csv_cell("-2+3") == "'-2+3"
    assert exports._csv_cell("=SUM(A1)") == "'=SUM(A1)"


@pytest.mark.parametrize(
    ("op", "value", "expected"),
    [("exists", 0, False), ("empty", 0, True), ("exists", 3, True), ("exists", False, True)],
)
def test_exists_and_empty_treat_a_zero_count_as_empty(op, value, expected):
    condition = conditions.ExistsCondition(op=op, path="todos.open_count")
    assert conditions.evaluate(condition, lambda _path: value) is expected


def test_count_on_a_number_compares_the_number_itself():
    gt_zero = conditions.CountCondition(op="count", path="todos.open_count", cmp="gt", value=0)
    assert conditions.evaluate(gt_zero, lambda _path: 0) is False
    assert conditions.evaluate(gt_zero, lambda _path: 2) is True
    eq_two = conditions.CountCondition(op="count", path="todos.open", cmp="eq", value=2)
    assert conditions.evaluate(eq_two, lambda _path: ["a", "b"]) is True


def test_filename_transliterates_umlauts_and_accents_and_stays_ascii():
    assert document_service._filename("Präsenzliste Grössen", "v1.0") == "Praesenzliste Groessen-v1.0.pdf"
    assert document_service._filename("Clôture été", None) == "Cloture ete.pdf"
    assert document_service._filename("日本", None) == "dokument.pdf"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Sitzung vom 3.12.2026", date(2026, 12, 3)),
        ("Sitzung vom 3. 12. 26", date(2026, 12, 3)),
        ("Version 1.2.202", None),          # dreistelliges «Jahr» ist kein Datum
        ("Ziffer 11.12.2024.3", None),      # Teil einer längeren Nummer
    ],
)
def test_word_import_date_pattern_needs_whole_numbers(text, expected):
    assert _extract_date(text) == expected


# ── F-386: Markdown-Export ────────────────────────────────────────────────────────────────────


def test_markdown_export_neutralises_formatting_characters_in_values(monkeypatch):
    """F-386: Werte werden schon maskiert (todos.markdown::plain) - hier belegt."""
    from types import SimpleNamespace

    from app.documents.providers import todos
    from app.documents.strings import strings_for

    monkeypatch.setattr(todos, "task_text", lambda _row: "*fett* _kursiv_ ~weg~ `code`")
    monkeypatch.setattr(todos, "status_code", lambda _row: "open")
    monkeypatch.setattr(todos, "due_cell", lambda _row: SimpleNamespace(v="", note_key=None))
    monkeypatch.setattr(todos, "protocol_label", lambda _row: "")
    monkeypatch.setattr(todos, "todo_tags", lambda _row: [])
    monkeypatch.setattr(todos, "sort_rows", lambda rows: list(rows))
    text = todos.markdown([SimpleNamespace()], strings=strings_for("de"), title="Liste", group_by_person=False,
                          show_status=False, today=date(2026, 12, 1))
    task_line = next(line for line in text.splitlines() if line.startswith("1. "))
    assert task_line == "1. *∗fett∗ ‗kursiv‗ ∼weg∼ ´code´*"


# ── F-383, F-392: Eingaben ────────────────────────────────────────────────────────────────────


def test_fine_name_snapshot_is_limited():
    base = {"protocol_id": "00000000-0000-0000-0000-000000000001", "fine_type": "late", "amount": "5", "account_id": "00000000-0000-0000-0000-000000000002"}
    AttendanceFineCreate(**base, participant_name_snapshot="Anna")
    with pytest.raises(ValidationError):
        AttendanceFineCreate(**base, participant_name_snapshot="x" * 1001)
    with pytest.raises(ValidationError):
        AttendanceFineCreate(**base, participant_name_snapshot="")


def test_list_name_and_column_title_must_not_be_blank():
    with pytest.raises(ValidationError):
        ListDefinitionCreate(name="   ")
    with pytest.raises(ValidationError):
        ListDefinitionUpdate(name=" ")
    with pytest.raises(ValidationError):
        ListColumnCreate(title="  ")
    assert ListDefinitionCreate(name="  Ämtli ").name == "Ämtli"


def test_invalid_uuid_in_a_list_value_gives_the_curated_message():
    with pytest.raises(ValueError) as excinfo:
        _uuid_or_error("kein-uuid", "Participant not found")
    assert str(excinfo.value) == "Participant not found"


# ── Z-2 und E6: Anwesenheit ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("entry", [{"participant_name": 123}, {"participant_name": "Lea", "status": ["present"]}])
def test_attendance_entry_with_non_text_name_or_status_is_rejected(entry):
    with pytest.raises(BlockConfigShapeError):
        check_block_config_shape({"attendance_entries": [entry]})


def test_statistics_survive_stored_non_text_values_and_count_missing_status_as_absent():
    monthly, people = statistics_common.aggregate_attendance([
        (date(2026, 3, 1), {"attendance_entries": [
            {"participant_name": 123, "status": "present"},
            {"participant_id": 7, "participant_name": "Lea", "status": ["present"]},
            {"participant_id": 8, "participant_name": "Max"},
            "kein Objekt",
        ]}),
    ])
    assert monthly["2026-03"].present == 1 and monthly["2026-03"].absent == 2
    assert sorted(person.name for person in people) == ["Lea", "Max", "Unbekannt"]


def test_attendance_matrix_counts_missing_status_as_absent_like_statistics(db):
    from app.documents.catalog import AttendanceMatrixParams, BlockSpec
    from app.documents.providers import people as people_provider

    tenant = make_tenant(db, "Matrix E6")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    element = make_protocol_element(db, protocol.id)
    make_protocol_element_block(db, element.id, element_type_code="attendance", configuration_snapshot_json={"attendance_entries": [
        {"participant_name": "Anna", "status": "present"},
        {"participant_name": "Beat"},
    ]})
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    block = people_provider.provide_attendance_matrix(ctx, BlockSpec(type="attendance_matrix"), AttendanceMatrixParams(show_rates=True))[0]
    assert dict(zip(block.people, block.cells)) == {"Anna": ["present"], "Beat": ["absent"]}
    assert dict(zip(block.people, block.rates)) == {"Anna": "100%", "Beat": "0%"}


# ── E5 (F-336): Bussenliste im PDF wie im Editor ──────────────────────────────────────────────


def test_protocol_fine_list_shows_open_fines_of_earlier_protocols_like_the_editor(db):
    tenant = make_tenant(db, "Bussen E5")
    template = make_template(db, tenant.id)
    account = make_finance_account(db, tenant.id)
    earlier = make_protocol(db, tenant.id, template.id, protocol_number="P-1", protocol_date=date(2026, 3, 1), status="abgeschlossen")
    current = make_protocol(db, tenant.id, template.id, protocol_number="P-2", protocol_date=date(2026, 4, 1), status="durchgeführt")
    later = make_protocol(db, tenant.id, template.id, protocol_number="P-3", protocol_date=date(2026, 5, 1), status="geplant")
    make_fine(db, earlier.id, account.id, participant_name_snapshot="Offen Früher")
    make_fine(db, current.id, account.id, participant_name_snapshot="Eigene Busse")
    make_fine(db, later.id, account.id, participant_name_snapshot="Spätere Busse")
    other = make_tenant(db, "Fremd E5")
    other_template = make_template(db, other.id)
    other_protocol = make_protocol(db, other.id, other_template.id, protocol_date=date(2026, 1, 1), status="abgeschlossen")
    make_fine(db, other_protocol.id, make_finance_account(db, other.id).id, participant_name_snapshot="Fremder Verein")

    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    names = [row.cells[0].v for group in finance_provider.protocol_fines(ctx, current).groups for row in group.rows]
    assert names == ["Eigene Busse", "Offen Früher"]
    only_own = finance_provider.protocol_fines(ctx, current, {"fine_list_range": "this_protocol"})
    assert [row.cells[0].v for group in only_own.groups for row in group.rows] == ["Eigene Busse"]


# ── F-284 / F-362: Finanzen ───────────────────────────────────────────────────────────────────


def test_balance_and_transaction_list_use_one_snapshot_per_document(db):
    tenant = make_tenant(db, "Kasse F-284")
    account = make_finance_account(db, tenant.id)
    db.add(FinanceTransaction(account_id=account.id, transaction_date=date(2026, 1, 5), amount=Decimal("10.00"), description="A"))
    db.flush()
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    assert finance_provider.balance_line(ctx, account, None).amount == finance_provider.format_amount(Decimal("10.00"))
    # Buchung während des Aufbaus: Kontostand und Liste bleiben beim selben Stand
    db.add(FinanceTransaction(account_id=account.id, transaction_date=date(2026, 1, 6), amount=Decimal("5.00"), description="B"))
    db.flush()
    assert finance_provider.balance_line(ctx, account, None).amount == finance_provider.format_amount(Decimal("10.00"))
    assert [tx.description for tx in finance_provider.account_transactions(ctx, account)] == ["A"]


def test_finance_view_lists_exactly_the_wanted_transactions_without_a_cap(db):
    from app.repositories.finance_repository import FinanceRepository

    tenant = make_tenant(db, "Kasse F-362")
    account = make_finance_account(db, tenant.id)
    rows = [
        FinanceTransaction(account_id=account.id, transaction_date=date(2026, 1, 1) + timedelta(days=i), amount=Decimal("1.00"), description=f"T{i}")
        for i in range(3)
    ]
    db.add_all(rows)
    db.flush()
    items = FinanceRepository().list_transactions(db, account.id, skip=0, limit=None, only_ids={rows[0].id, rows[2].id})
    assert [item.description for item in items] == ["T2", "T0"]
    assert [float(item.running_balance) for item in items] == [3.0, 1.0]


# ── F-165 und E16: Pendenzen ──────────────────────────────────────────────────────────────────


def test_creating_a_todo_with_an_unavailable_assignee_returns_a_code(db):
    import uuid

    from app.api.routes import todos as todo_routes

    tenant = make_tenant(db, "Pendenz F-165")
    user = make_current_user(tenant.id, role="admin")
    with pytest.raises(HTTPException) as excinfo:
        todo_routes.create_standalone_todo(ProtocolTodoCreate(task="Aufgabe", assigned_user_id=uuid.uuid4()), db=db, user=user)
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail["code"] == "todo_assignee_unavailable"


def test_legacy_todo_with_more_than_the_tag_limit_stays_editable(db):
    tenant = make_tenant(db, "Pendenz E16")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="todo")
    todo = make_protocol_todo(db, block.id, task="Altdaten")
    legacy = [f"tag{i}" for i in range(TODO_TAGS_MAX + 5)]
    todo.tags = legacy
    db.flush()
    service = ProtocolTodoService()

    # andere Felder ändern, Tags unverändert mitgeschickt: geht
    service.update_todo(db, todo.id, ProtocolTodoUpdate(task="Altdaten neu", tags=legacy))
    assert db.get(type(todo), todo.id).task == "Altdaten neu"
    # Tags selbst ändern und über der Grenze: abgelehnt
    with pytest.raises(ValueError, match="Too many tags"):
        service.update_todo(db, todo.id, ProtocolTodoUpdate(tags=[*legacy, "neu"]))
    # Kürzen geht
    service.update_todo(db, todo.id, ProtocolTodoUpdate(tags=legacy[:3]))
    assert db.get(type(todo), todo.id).tags == legacy[:3]


def test_new_todos_still_respect_the_tag_limit():
    with pytest.raises(ValidationError):
        ProtocolTodoCreate(task="Neu", tags=[f"t{i}" for i in range(TODO_TAGS_MAX + 1)])


def test_task_package_item_tags_are_only_checked_when_changed():
    from app.schemas.task_package import check_item_tags_changed

    legacy = [f"t{i}" for i in range(TODO_TAGS_MAX + 2)]
    check_item_tags_changed(legacy, legacy)
    with pytest.raises(ValueError):
        check_item_tags_changed([*legacy, "neu"], legacy)


# ── E9 (F-44): Organisations-Bestätigung ──────────────────────────────────────────────────────


def test_readers_see_only_the_status_of_the_organisation_confirmation(db, monkeypatch):
    from app.api.routes import document_verification as routes

    tenant = make_tenant(db, "Bestätigung E9")
    monkeypatch.setattr(db, "rollback", lambda: None)
    admin = make_current_user(tenant.id, role="admin")
    routes.request_identity_verification(routes.VerificationRequestWrite(message="Interner Antragstext"), db=db, user=admin)

    reader = make_current_user(tenant.id, role="reader")
    seen = routes.get_document_verification(db=db, user=reader)
    assert seen.request.status == "pending"
    assert seen.request.message is None and seen.request.decision_note is None
    assert routes.get_document_verification(db=db, user=admin).request.message == "Interner Antragstext"


# ── R-13: Personen-Auskunft ───────────────────────────────────────────────────────────────────


def test_redaction_covers_phone_numbers_but_not_dates_or_amounts():
    own = personal._name_regex({"Anna Muster"})
    text = "Anna Muster ruft 079 123 45 67 bzw. +41 44 123 45 67 an, Sitzung 12.03.2026, Betrag 1250.50."
    assert personal._redact(text, own, None) == (
        "Anna Muster ruft [geschwärzt] bzw. [geschwärzt] an, Sitzung 12.03.2026, Betrag 1250.50."
    )


def test_markdown_table_rows_are_split_into_cells():
    content = "| Name | Telefon |\n| --- | --- |\n| Anna Muster | Ämtli Kasse |\n| Beat | Kuchen |"
    assert personal._sentences(content) == ["Name", "Telefon", "Anna Muster", "Ämtli Kasse", "Beat", "Kuchen"]


def test_names_without_an_account_are_redacted(db):
    tenant = make_tenant(db, "Auskunft R-13")
    anna = make_app_user(db, email="anna-r13@example.com", first_name="Anna", last_name="Muster", tenant_id=tenant.id)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")
    element = make_protocol_element(db, protocol.id)
    make_protocol_element_block(db, element.id, element_type_code="attendance", configuration_snapshot_json={"attendance_entries": [
        {"participant_name": "Gerda Gast", "status": "present"},
    ]})
    block = make_protocol_element_block(db, element.id, {}, sort_index=1, element_type_code="text")
    make_protocol_text(db, block.id, content="Anna Muster begrüsst Gerda Gast.")
    db.flush()

    mentions = personal.collect(db, anna, mentions=personal.FORMAL_REQUEST)["mentions"]
    assert [row["excerpt"] for row in mentions] == ["Anna Muster begrüsst [geschwärzt]."]


def test_self_service_omits_titles_of_protocols_the_person_cannot_read(db):
    tenant = make_tenant(db, "Auskunft Titel")
    anna = make_app_user(db, email="anna-titel@example.com", first_name="Anna", last_name="Titel", tenant_id=tenant.id)
    template = make_template(db, tenant.id)
    for number, status, title in (("D-1", "geplant", "Geheimer Entwurf"), ("F-1", "abgeschlossen", "Jahresversammlung")):
        protocol = make_protocol(db, tenant.id, template.id, protocol_number=number, status=status)
        protocol.title = title
        element = make_protocol_element(db, protocol.id)
        make_protocol_element_block(db, element.id, element_type_code="attendance", configuration_snapshot_json={"attendance_entries": [
            {"participant_id": anna.id, "participant_name": "Anna Titel", "status": "present"},
        ]})
    db.flush()

    own = personal.collect(db, anna, mentions=personal.MentionAccess(formal=False))
    assert {row["protocol"]: row["title"] for row in own["attendance"]} == {"D-1": None, "F-1": "Jahresversammlung"}
    formal = personal.collect(db, anna, mentions=personal.FORMAL_REQUEST)
    assert {row["protocol"]: row["title"] for row in formal["attendance"]} == {"D-1": "Geheimer Entwurf", "F-1": "Jahresversammlung"}


# ── F-338: Entwurfsversion unabhängig von der Sicht ───────────────────────────────────────────


def test_draft_hash_and_version_do_not_depend_on_who_exports(db):
    """F-338: der Inhalts-Hash eines Protokollstands ist ohne Person gebildet - wechseln Konten mit
    unterschiedlichen Rechten beim Export ab, steigt die Entwurfsversion nicht."""
    from app.documents.strings import strings_for
    from app.models import DocumentExport

    tenant = make_tenant(db, "Version F-338")
    template = make_template(db, tenant.id)
    account = make_finance_account(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    element = make_protocol_element(db, protocol.id)
    make_protocol_text(db, make_protocol_element_block(db, element.id, {}, element_type_code="text").id, "Inhalt")
    make_protocol_element_block(db, element.id, {}, sort_index=1, element_type_code="fine_list")
    make_fine(db, protocol.id, account.id, participant_name_snapshot="Gebüsste Person")
    db.flush()
    strings = strings_for("de")

    def digest(user):
        ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", user=user, protocol=protocol)
        return document_service.canonical_protocol_hash(ctx, protocol, strings, tenant.name)

    full = digest(make_current_user(tenant.id, role="admin"))
    limited = digest(make_current_user(tenant.id, permissions=frozenset({"meetings.read", "meetings.read_drafts"})))
    assert full == limited

    db.add(DocumentExport(tenant_id=tenant.id, protocol_id=protocol.id, document_type="protocol", title="P", language="de",
                          content_hash=full, design_hash="d", version_major=0, version_minor=protocol.version_minor))
    db.flush()
    assert document_service.next_version(db, protocol, limited) == (0, protocol.version_minor, protocol.version_final_minor)


def test_closed_protocol_fine_list_shows_no_open_fines_from_drafts(db):
    """E5: ein abgeschlossenes Protokoll sehen alle Leser - offene Bussen aus noch nicht
    abgeschlossenen früheren Protokollen erscheinen dort weder im PDF noch im Editor."""
    from app.repositories.fines_repository import FinesRepository

    tenant = make_tenant(db, "Bussen E5 Entwurf")
    template = make_template(db, tenant.id)
    account = make_finance_account(db, tenant.id)
    draft = make_protocol(db, tenant.id, template.id, protocol_number="E-1", protocol_date=date(2026, 3, 1), status="durchgeführt")
    closed = make_protocol(db, tenant.id, template.id, protocol_number="A-1", protocol_date=date(2026, 3, 8), status="abgeschlossen")
    current = make_protocol(db, tenant.id, template.id, protocol_number="A-2", protocol_date=date(2026, 4, 1), status="abgeschlossen")
    make_fine(db, draft.id, account.id, participant_name_snapshot="Aus Entwurf")
    make_fine(db, closed.id, account.id, participant_name_snapshot="Aus Abschluss")

    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de")
    names = [row.cells[0].v for group in finance_provider.protocol_fines(ctx, current).groups for row in group.rows]
    assert names == ["Aus Abschluss"]
    editor = FinesRepository().list_pending_fines_for_protocol(db, current.id, tenant.id)
    assert [item.participant_name_snapshot for item in editor] == ["Aus Abschluss"]
