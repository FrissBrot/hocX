"""First end-to-end tests of WordImportService.commit() (previously only the private
list-grouping helpers were unit-tested, see test_word_import_service.py) - focused on
the C.9 (WordImportSuggestionOutcome logging) and A.4 (rejected_candidates negative
feedback) behavior, since those are the parts that specifically need a real commit()
round-trip against the DB to verify."""
from datetime import date

from sqlalchemy import select

from app.models import Participant, WordImportProfile, WordImportSuggestionOutcome
from app.schemas.word_import import (
    WordImportAttendanceCommit,
    WordImportCommit,
    WordImportEventCommit,
    WordImportEventIgnore,
    WordImportMatrixCellCommit,
)
from app.services.word_import_service import WordImportService, _normalize
from tests.factories import make_event, make_template, make_tenant
from tests.test_word_import_e2e import _build_template
from tests.word_import_fixtures import default_spec, render_docx


def _template_with_protocol_number(db, tenant):
    template = make_template(db, tenant.id)
    # create_from_template requires a protocol_number it can either be given directly
    # or derive from the template's own pattern - the bare factory leaves this None.
    template.protocol_number_pattern = "P-{n}"
    db.flush()
    return template


def _commit_events(db, *, tenant, template, events):
    service = WordImportService()
    payload = WordImportCommit(template_id=template.id, protocol_date=date(2026, 3, 1), events=events)
    return service.commit(db, tenant_id=tenant.id, user_id=1, payload=payload)


def test_logs_rejected_outcome_when_final_choice_differs_from_suggestion(db):
    tenant = make_tenant(db)
    template = _template_with_protocol_number(db, tenant)
    suggested_event = make_event(db, tenant.id, title="Elternabend", event_date=date(2026, 3, 1))
    actually_chosen_event = make_event(db, tenant.id, title="Vorstandssitzung", event_date=date(2026, 3, 2))

    _commit_events(
        db,
        tenant=tenant,
        template=template,
        events=[
            WordImportEventCommit(
                approved=True,
                linked_event_id=actually_chosen_event.id,
                final_title=actually_chosen_event.title,
                final_date=actually_chosen_event.event_date,
                raw_title=actually_chosen_event.title,
                raw_date=actually_chosen_event.event_date,
                originally_suggested_event_id=suggested_event.id,
                originally_suggested_score=0.82,
            )
        ],
    )

    outcomes = list(db.execute(select(WordImportSuggestionOutcome).where(WordImportSuggestionOutcome.tenant_id == tenant.id)).scalars())
    assert len(outcomes) == 1
    assert outcomes[0].signal_type == "event_match"
    assert outcomes[0].was_accepted is False
    assert outcomes[0].suggested_score == 0.82


def test_logs_accepted_outcome_when_final_choice_matches_suggestion(db):
    tenant = make_tenant(db)
    template = _template_with_protocol_number(db, tenant)
    event = make_event(db, tenant.id, title="Elternabend", event_date=date(2026, 3, 1))

    _commit_events(
        db,
        tenant=tenant,
        template=template,
        events=[
            WordImportEventCommit(
                approved=True,
                linked_event_id=event.id,
                final_title=event.title,
                final_date=event.event_date,
                raw_title=event.title,
                raw_date=event.event_date,
                originally_suggested_event_id=event.id,
                originally_suggested_score=0.95,
            )
        ],
    )

    outcomes = list(db.execute(select(WordImportSuggestionOutcome).where(WordImportSuggestionOutcome.tenant_id == tenant.id)).scalars())
    assert len(outcomes) == 1
    assert outcomes[0].was_accepted is True


def test_no_outcome_logged_when_nothing_was_originally_suggested(db):
    tenant = make_tenant(db)
    template = _template_with_protocol_number(db, tenant)
    event = make_event(db, tenant.id, title="Neuer Anlass", event_date=date(2026, 3, 1))

    _commit_events(
        db,
        tenant=tenant,
        template=template,
        events=[
            WordImportEventCommit(
                approved=True,
                linked_event_id=event.id,
                final_title=event.title,
                final_date=event.event_date,
                raw_title=event.title,
                raw_date=event.event_date,
                originally_suggested_event_id=None,
                originally_suggested_score=None,
            )
        ],
    )

    outcomes = list(db.execute(select(WordImportSuggestionOutcome).where(WordImportSuggestionOutcome.tenant_id == tenant.id)).scalars())
    assert outcomes == []


def test_rejection_is_recorded_in_profile_for_negative_feedback(db):
    tenant = make_tenant(db)
    template = _template_with_protocol_number(db, tenant)
    suggested_event = make_event(db, tenant.id, title="Elternabend", event_date=date(2026, 3, 1))
    actually_chosen_event = make_event(db, tenant.id, title="Vorstandssitzung", event_date=date(2026, 3, 2))

    _commit_events(
        db,
        tenant=tenant,
        template=template,
        events=[
            WordImportEventCommit(
                approved=True,
                linked_event_id=actually_chosen_event.id,
                final_title=actually_chosen_event.title,
                final_date=actually_chosen_event.event_date,
                raw_title=actually_chosen_event.title,
                raw_date=actually_chosen_event.event_date,
                originally_suggested_event_id=suggested_event.id,
                originally_suggested_score=0.82,
            )
        ],
    )

    profile = db.execute(
        select(WordImportProfile).where(WordImportProfile.tenant_id == tenant.id, WordImportProfile.template_id == template.id)
    ).scalar_one()
    key = f"event:{actually_chosen_event.event_date.isoformat()}|vorstandssitzung"
    rejected_entry = profile.mapping_config_json["rejected_candidates"][key]
    assert suggested_event.id in rejected_entry["rejected"]
    assert rejected_entry["chosen"] == actually_chosen_event.id


def test_event_conflict_resolution_is_remembered_and_reused_across_different_dates(db):
    """Timo's real complaint (confirmed against a real screenshot: "Bruderklausentag
    25.09.2024" in the document vs. an existing Event dated 25.09.2025) is a YEARLY-
    recurring Termin whose document mention always names a different/stale date - exact
    title match, only the date conflicts, and the raw date is never the same twice. A
    Termin whose document text conflicts with an already-existing Event's title/date
    (status "changed") must not force a fresh reviewer decision every single import that
    mentions it once the SAME (event, title) conflict has already been resolved once -
    even when the raw date itself differs every time (see _event_conflict_key, which is
    deliberately NOT keyed on raw_date for exactly this reason)."""
    tenant = make_tenant(db)
    template = _template_with_protocol_number(db, tenant)
    # Exact title match, date a year off the fixture's "Vorstandssitzung" row (25.10.2026)
    # - day_diff > 3 so only the title-exact-match fallback clears the assignment
    # threshold (see _score_event_candidate), landing this as "changed" (date conflicts)
    # rather than "matched", exactly like the real Bruderklausentag case.
    conflicting_event = make_event(db, tenant.id, title="Vorstandssitzung", event_date=date(2025, 10, 25))
    service = WordImportService()

    first_analysis = service.analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None,
        raw_bytes=render_docx(default_spec(protocol_date=date(2026, 10, 18))),
    )
    row = next(m for m in first_analysis.event_mappings if m.raw_title == "Vorstandssitzung")
    assert row.status == "changed"
    assert row.matched_event_id == conflicting_event.id
    assert row.raw_date == date(2026, 10, 25)
    assert row.remembered_title_source is None
    assert row.remembered_date_source is None

    # Reviewer resolves the conflict by keeping the EXISTING event's date (so the
    # mismatch, and thus the conflict, persists in the DB - simulating a real recurring
    # situation instead of one that fixes itself after the first import).
    service.commit(
        db, tenant_id=tenant.id, user_id=1,
        payload=WordImportCommit(
            template_id=template.id,
            protocol_date=date(2026, 10, 18),
            events=[
                WordImportEventCommit(
                    approved=True,
                    linked_event_id=conflicting_event.id,
                    final_title=conflicting_event.title,
                    final_date=conflicting_event.event_date,
                    raw_title=row.raw_title,
                    raw_date=row.raw_date,
                    originally_suggested_event_id=row.matched_event_id,
                    originally_suggested_score=(row.candidates[0].score if row.candidates else None),
                )
            ],
        ),
    )

    profile = db.execute(
        select(WordImportProfile).where(WordImportProfile.tenant_id == tenant.id, WordImportProfile.template_id == template.id)
    ).scalar_one()
    key = f"{conflicting_event.id}|vorstandssitzung"
    assert profile.mapping_config_json["event_conflict_resolutions"][key] == {
        "title_source": "doc", "date_source": "existing",
    }

    # A LATER import mentioning the same still-unresolved Event under the same title,
    # but with a DIFFERENT raw date (2027 instead of 2026) - the Event's date in the DB
    # never changed, so this is the exact same recurring conflict, just with this year's
    # stale date instead of last year's. Must surface the remembered decision instead of
    # a fresh, unresolved "changed" row.
    spec = default_spec(protocol_date=date(2026, 10, 18))
    spec.events.rows = [row if row[1] != "Vorstandssitzung" else ["25.10.2027", "Vorstandssitzung"] for row in spec.events.rows]
    second_analysis = service.analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None, raw_bytes=render_docx(spec),
    )
    second_row = next(m for m in second_analysis.event_mappings if m.raw_title == "Vorstandssitzung")
    assert second_row.status == "changed"
    assert second_row.raw_date == date(2027, 10, 25)
    assert second_row.remembered_title_source == "doc"
    assert second_row.remembered_date_source == "existing"


def test_new_event_link_resolution_is_remembered_and_reused_when_no_date_is_ever_found(db):
    """Timo's second real screenshot: a Termine row like "Scharanlässe Leiteranlässe
    Sonstiges" that never carries a date in the document at all. _score_event_candidate
    caps a dateless row's score at 0.2 * title_score against every existing Event (see
    its own docstring), which can never clear event_change_threshold - so such a row
    starts, and (without this memory) stays, "new" every single import no matter how
    well its title actually matches, forcing the reviewer to redo the identical manual
    "link to this Event" pick from the "Neu anlegen" dropdown forever."""
    tenant = make_tenant(db)
    template = _template_with_protocol_number(db, tenant)
    target_event = make_event(db, tenant.id, title="Scharanlässe Leiteranlässe Sonstiges", event_date=date(2025, 6, 1))
    service = WordImportService()

    spec = default_spec(protocol_date=date(2026, 10, 18))
    spec.events.rows = [*spec.events.rows, ["", "Scharanlässe Leiteranlässe Sonstiges"]]
    raw_bytes = render_docx(spec)

    first_analysis = service.analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None, raw_bytes=raw_bytes,
    )
    row = next(m for m in first_analysis.event_mappings if m.raw_title == "Scharanlässe Leiteranlässe Sonstiges")
    assert row.status == "new"
    assert row.raw_date is None
    assert row.matched_event_id is None

    # Reviewer manually links this dateless row to the real existing Event via the
    # "Neu anlegen" dropdown instead of leaving it to create a brand-new Termin.
    service.commit(
        db, tenant_id=tenant.id, user_id=1,
        payload=WordImportCommit(
            template_id=template.id,
            protocol_date=date(2026, 10, 18),
            events=[
                WordImportEventCommit(
                    approved=True,
                    linked_event_id=target_event.id,
                    final_title=target_event.title,
                    final_date=target_event.event_date,
                    raw_title=row.raw_title,
                    raw_date=row.raw_date,
                    originally_suggested_event_id=row.matched_event_id,
                    originally_suggested_score=None,
                )
            ],
        ),
    )

    profile = db.execute(
        select(WordImportProfile).where(WordImportProfile.tenant_id == tenant.id, WordImportProfile.template_id == template.id)
    ).scalar_one()
    assert profile.mapping_config_json["new_event_link_resolutions"][_normalize(row.raw_title)] == {
        "linked_event_id": target_event.id
    }

    # A LATER import mentioning the same still-dateless title must promote straight to
    # "changed" (pre-linked to the remembered Event, existing-wins default, reachable in
    # candidates) instead of asking the reviewer to redo the identical manual pick again.
    second_analysis = service.analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None, raw_bytes=raw_bytes,
    )
    second_row = next(m for m in second_analysis.event_mappings if m.raw_title == "Scharanlässe Leiteranlässe Sonstiges")
    assert second_row.status == "changed"
    assert second_row.matched_event_id == target_event.id
    assert any(candidate.event_id == target_event.id for candidate in second_row.candidates)


def test_event_ignore_is_remembered_and_reused_when_status_stays_new(db):
    """Timo's third real screenshot: the same kind of dateless, no-live-match Termine
    row as test_new_event_link_resolution_is_remembered_and_reused_when_no_date_is_ever_
    found above ("Scharanlässe Leiteranlässe Sonstiges (kein Datum)"), but here there is
    no real existing Event to link it to either - the reviewer's only real option is
    "Ignorieren". Without event_ignored_keys the reviewer would have to click
    "Ignorieren" on the same recurring non-Termin text on every single import."""
    ctx = _build_template(db)
    tenant, template = ctx["tenant"], ctx["template"]
    service = WordImportService()
    spec = default_spec(protocol_date=date(2026, 10, 18))
    spec.events.rows = [*spec.events.rows, ["", "Scharanlässe Leiteranlässe Sonstiges"]]
    raw_bytes = render_docx(spec)

    first_analysis = service.analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None, raw_bytes=raw_bytes,
    )
    row = next(m for m in first_analysis.event_mappings if m.raw_title == "Scharanlässe Leiteranlässe Sonstiges")
    assert row.status == "new"
    assert row.remembered_dismissed is False

    # Reviewer clicks "Ignorieren" - no entry in `events` at all, only in
    # `dismissed_events` (mirrors the wizard: an ignored row is never sent as approved).
    service.commit(
        db, tenant_id=tenant.id, user_id=1,
        payload=WordImportCommit(
            template_id=template.id,
            protocol_date=date(2026, 10, 18),
            dismissed_events=[WordImportEventIgnore(raw_title=row.raw_title)],
        ),
    )

    profile = db.execute(
        select(WordImportProfile).where(WordImportProfile.tenant_id == tenant.id, WordImportProfile.template_id == template.id)
    ).scalar_one()
    assert profile.mapping_config_json["event_ignored_keys"] == [_normalize(row.raw_title)]

    # A LATER import mentioning the same still-dateless title must default straight to
    # "Ignorieren" again instead of asking the reviewer to redismiss it every time.
    second_analysis = service.analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None, raw_bytes=raw_bytes,
    )
    second_row = next(m for m in second_analysis.event_mappings if m.raw_title == "Scharanlässe Leiteranlässe Sonstiges")
    assert second_row.status == "new"
    assert second_row.remembered_dismissed is True


def test_event_ignore_is_cleared_when_reviewer_later_approves_the_same_title(db):
    """Companion to test_event_ignore_is_remembered_and_reused_when_status_stays_new
    above: a title previously remembered as "Ignorieren" must not keep fighting a later,
    explicit decision to actually create that Termin - same rationale as no_link_set
    being dropped from name_map's keys in commit() below. Seeds event_ignored_keys
    directly (rather than via a real dismiss commit first) since
    test_protocol_number_cycle_rank.py's module docstring documents that calling
    create_from_template - and so WordImportService.commit() - twice against the same
    `db` fixture session trips an unrelated, pre-existing SQLAlchemy limitation."""
    ctx = _build_template(db)
    tenant, template = ctx["tenant"], ctx["template"]
    service = WordImportService()
    spec = default_spec(protocol_date=date(2026, 10, 18))
    spec.events.rows = [*spec.events.rows, ["", "Scharanlässe Leiteranlässe Sonstiges"]]
    raw_bytes = render_docx(spec)

    profile = WordImportProfile(
        tenant_id=tenant.id, template_id=template.id,
        mapping_config_json={"event_ignored_keys": [_normalize("Scharanlässe Leiteranlässe Sonstiges")]},
    )
    db.add(profile)
    db.flush()

    first_analysis = service.analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None, raw_bytes=raw_bytes,
    )
    row = next(m for m in first_analysis.event_mappings if m.raw_title == "Scharanlässe Leiteranlässe Sonstiges")
    assert row.remembered_dismissed is True

    # Reviewer changes their mind on THIS import and actually creates the Termin - the
    # stale "Ignorieren" memory must not keep fighting that explicit decision forever.
    service.commit(
        db, tenant_id=tenant.id, user_id=1,
        payload=WordImportCommit(
            template_id=template.id,
            protocol_date=date(2026, 10, 18),
            events=[
                WordImportEventCommit(
                    approved=True,
                    linked_event_id=None,
                    final_title=row.raw_title,
                    final_date=date(2026, 10, 18),
                    raw_title=row.raw_title,
                    raw_date=row.raw_date,
                    originally_suggested_event_id=None,
                    originally_suggested_score=None,
                )
            ],
        ),
    )
    db.flush()
    db.expire(profile)
    assert profile.mapping_config_json["event_ignored_keys"] == []


def test_no_link_attendance_name_is_remembered_and_reused(db):
    """Timo's follow-up (confirmed against a real screenshot: an Anwesenheit table's own
    "Total" footer row, never a real participant, stuck on "Keinen verknüpfen" every
    import): once a raw attendance name is explicitly resolved as "Keinen verknüpfen"
    in one commit, the identical raw name recurring in a later import must auto-resolve
    the same way instead of being re-flagged as an unmatched name every time."""
    ctx = _build_template(db)
    tenant, template = ctx["tenant"], ctx["template"]
    service = WordImportService()
    spec = default_spec(protocol_date=date(2026, 10, 18))
    spec.attendance.rows = [*spec.attendance.rows, ["Total", ""]]
    raw_bytes = render_docx(spec)

    first_analysis = service.analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None, raw_bytes=raw_bytes,
    )
    row = next(m for m in first_analysis.attendance_mappings if m.raw_name == "Total")
    assert row.suggested_participant_id is None
    assert row.remembered_no_link is False
    assert 'Kein passender Teilnehmer für "Total" gefunden.' in first_analysis.warnings

    # Reviewer explicitly resolves "Total" as "Keinen verknüpfen" - no other attendance
    # rows are needed for this commit to exercise the no-link bookkeeping in isolation.
    service.commit(
        db, tenant_id=tenant.id, user_id=1,
        payload=WordImportCommit(
            template_id=template.id,
            protocol_date=date(2026, 10, 18),
            attendance=[
                WordImportAttendanceCommit(
                    raw_name="Total", participant_id=None, participant_name="Total", status="present",
                    create_new=False, originally_suggested_participant_id=None, originally_suggested_score=None,
                )
            ],
        ),
    )

    profile = db.execute(
        select(WordImportProfile).where(WordImportProfile.tenant_id == tenant.id, WordImportProfile.template_id == template.id)
    ).scalar_one()
    assert profile.mapping_config_json["no_link_names"] == ["total"]

    # A LATER import mentioning the same raw name again must surface the remembered
    # decision instead of re-flagging it as an unmatched name.
    second_analysis = service.analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None, raw_bytes=raw_bytes,
    )
    second_row = next(m for m in second_analysis.attendance_mappings if m.raw_name == "Total")
    assert second_row.suggested_participant_id is None
    assert second_row.remembered_no_link is True
    assert 'Kein passender Teilnehmer für "Total" gefunden.' not in second_analysis.warnings


def test_analysis_warnings_carry_codes_and_params_for_translation(db):
    """Die Analysehinweise waren nur deutscher Fliesstext und erschienen so auch in der
    englischen/französischen/italienischen Oberfläche. Jeder Hinweis führt jetzt parallel einen
    Code mit Parametern (`warning_details`), den das Frontend übersetzt."""
    ctx = _build_template(db)
    tenant, template = ctx["tenant"], ctx["template"]
    spec = default_spec(protocol_date=date(2026, 10, 18))
    spec.attendance.rows = [*spec.attendance.rows, ["Total", ""]]
    analysis = WordImportService().analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None, raw_bytes=render_docx(spec),
    )
    assert len(analysis.warning_details) == len(analysis.warnings)
    index = analysis.warnings.index('Kein passender Teilnehmer für "Total" gefunden.')
    detail = analysis.warning_details[index]
    assert detail.code == "participantNotFound" and detail.params == {"name": "Total"}


def test_matrix_column_resolution_is_remembered_and_reused_when_no_candidate_matches(db):
    """Timo's screenshot: a Matrix's fixed "Ziel-Spalte" picker for a document column
    header ("Mega Rammer & Bigfoots") that doesn't resemble any configured column title
    well enough to auto-resolve. Unlike a corrected-but-still-suggested pick, analyze()
    found NO candidate confident enough to suggest here at all, so there's nothing to
    "reject" - without matrix_column_overrides the reviewer would have to make the exact
    same manual pick again on every later import of the same recurring document."""
    ctx = _build_template(db)
    tenant, template = ctx["tenant"], ctx["template"]
    service = WordImportService()
    spec = default_spec(protocol_date=date(2026, 10, 18))
    # "18.10.2026" (matching template column col1) is deliberately dropped from the
    # header row so col1 has no other claimant - isolates the override behavior from
    # the exclusivity solver fighting over col1 with a genuinely-matching document
    # column (see the "else" branch of analyze()'s column_resolution).
    spec.matrix.header_cells = ["", "Mega Rammer & Bigfoots", "25.10.2026"]
    spec.matrix.rows = [["Küchendienst", "Sandro Keller", "Nevio Muster, Sandro Keller"]]
    raw_bytes = render_docx(spec)

    first_analysis = service.analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None, raw_bytes=raw_bytes,
    )
    unresolved_rows = [m for m in first_analysis.matrix_mappings if m.column_label_raw == "Mega Rammer & Bigfoots"]
    assert unresolved_rows
    row = unresolved_rows[0]
    assert row.column_key is None

    # Reviewer manually picks "col1" ("18.10.2026") from the Ziel-Spalte dropdown for
    # this unmatched column - an arbitrary pick from the reviewer's own knowledge, not
    # something the text similarity could have suggested.
    service.commit(
        db, tenant_id=tenant.id, user_id=1,
        payload=WordImportCommit(
            template_id=template.id,
            protocol_date=date(2026, 10, 18),
            matrices=[
                WordImportMatrixCellCommit(
                    matrix_key=row.matrix_key,
                    row_id=row.row_id,
                    row_type=row.row_type,
                    column_key="col1",
                    column_label="18.10.2026",
                    column_label_raw=row.column_label_raw,
                    raw_value=row.raw_value,
                    names=row.names,
                    approved=True,
                    originally_suggested_column_key=row.column_key,
                    originally_suggested_score=(row.column_candidates[0].score if row.column_candidates else None),
                )
            ],
        ),
    )

    profile = db.execute(
        select(WordImportProfile).where(WordImportProfile.tenant_id == tenant.id, WordImportProfile.template_id == template.id)
    ).scalar_one()
    assert profile.mapping_config_json["matrix_column_overrides"][f"{row.matrix_key}:{_normalize('Mega Rammer & Bigfoots')}"] == "col1"

    # A LATER import of the same recurring layout must auto-resolve this column to the
    # remembered target instead of asking the reviewer to redo the identical manual pick
    # - and the genuinely-matching "25.10.2026" column must still resolve to col2 on its
    # own, unaffected by col1 now being claimed by the remembered override.
    second_analysis = service.analyze(
        db, tenant_id=tenant.id, template_id=template.id, protocol_date_hint=None, raw_bytes=raw_bytes,
    )
    second_row = next(m for m in second_analysis.matrix_mappings if m.column_label_raw == "Mega Rammer & Bigfoots")
    assert second_row.column_key == "col1"
    other_row = next(m for m in second_analysis.matrix_mappings if m.column_label_raw == "25.10.2026")
    assert other_row.column_key == "col2"


def test_attendance_in_a_current_protocol_does_not_revive_a_former_login(db):
    """Security-Review 1.5.2: der Word-Import verschiebt das Austrittsdatum auf das Protokolldatum.
    Bei einem ausgetretenen Konto mit Login wäre das ein Wiedereintritt (Login wieder gültig) ohne
    access.manage und Benutzerlimit - das Austrittsdatum bleibt deshalb."""
    from datetime import timedelta

    from app.services.todo_fine_service import today
    from tests.factories import make_app_user

    ctx = _build_template(db)
    tenant, template = ctx["tenant"], ctx["template"]
    former = make_app_user(db, "word-import-former@example.com", tenant_id=tenant.id, role_code="admin")
    former.left_at = today() - timedelta(days=30)
    db.flush()
    WordImportService().commit(
        db, tenant_id=tenant.id, user_id=1,
        payload=WordImportCommit(
            template_id=template.id,
            protocol_date=today(),
            attendance=[
                WordImportAttendanceCommit(
                    raw_name=former.display_name, participant_id=former.id, participant_name=former.display_name, status="present",
                    create_new=False, originally_suggested_participant_id=None, originally_suggested_score=None,
                )
            ],
        ),
    )
    db.refresh(former)
    assert former.has_left
    assert former.left_at == today() - timedelta(days=30)


def test_word_import_never_widens_join_or_leave_of_a_hitobito_managed_person(db, monkeypatch):
    """Datenhoheit hitobito 1.12 (connections/hitobito/ownership.py): Ein-/Austritt einer von
    hitobito geführten Person schreibt der Import nie; eine nicht verknüpfte Person im selben Import
    wird wie bisher auf das Protokolldatum erweitert. Die Sperre selbst (verknüpft + Verbindung
    aktiv) prüft test_hitobito_ownership.py."""
    from app.services.connections.hitobito import ownership

    ctx = _build_template(db)
    tenant, template = ctx["tenant"], ctx["template"]
    people = {p.display_name: p for p in db.scalars(select(Participant).where(Participant.tenant_id == tenant.id))}
    timo, nevio = people["Timo Weber"], people["Nevio Muster"]
    managed = ownership.Managed(link_id=None, connection_id=None, instance="jubla", url=None, source_name="jubla.db", email_requested=None)
    calls: list[int] = []

    def fake_is_managed(_db, tenant_id, user_id):
        assert tenant_id == tenant.id
        calls.append(user_id)
        return managed if user_id == timo.id else None

    monkeypatch.setattr(ownership, "is_managed", fake_is_managed)
    window = (date(2026, 6, 1), date(2026, 6, 30))
    for person in (timo, nevio):
        person.joined_at, person.left_at = window
    db.flush()

    # Protokoll nach dem Austritt: der Austritt würde auf das Protokolldatum verschoben
    WordImportService().commit(
        db, tenant_id=tenant.id, user_id=1,
        payload=WordImportCommit(
            template_id=template.id, protocol_date=date(2026, 10, 20),
            attendance=[
                WordImportAttendanceCommit(
                    raw_name=person.display_name, participant_id=person.id, participant_name=person.display_name, status="present",
                    create_new=False, originally_suggested_participant_id=None, originally_suggested_score=None,
                )
                for person in (timo, nevio)
            ],
        ),
    )
    db.refresh(timo)
    db.refresh(nevio)
    assert timo.id in calls
    assert (timo.joined_at, timo.left_at) == window
    assert (nevio.joined_at, nevio.left_at) == (date(2026, 6, 1), date(2026, 10, 20))
