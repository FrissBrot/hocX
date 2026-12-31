"""Texterkennung für Bilder aus Dateien/Abgaben, Bestand (Backfill), Suchindex und Volltext in der
globalen Suche (hocX 1.19, Paket B)."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update

from app.api.routes import search as route
from app.core.config import settings
from app.models import GalleryImage, StoredFile
from app.models.document_entities import Document, DocumentExtraction, DocumentJob
from app.schemas.search import GlobalSearchQuery
from app.services import document_service, document_sync_service, document_text_search
from app.services.documents import formats, ocr, sandbox
from tests.document_support import document_storage, gallery_document, submission_document  # noqa: F401
from tests.factories import make_current_user, make_tenant

PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    monkeypatch.setattr(route, "enforce_rate_limit", lambda *args, **kwargs: None)


def _text_png(words: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("L", (1400, 260), 255)
    ImageDraw.Draw(image).text((40, 80), words, fill=0, font=ImageFont.load_default(size=72))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _age(db, stored_file: StoredFile, *, days: int = 3) -> None:
    db.execute(update(StoredFile).where(StoredFile.id == stored_file.id).values(created_at=datetime.now(UTC) - timedelta(days=days)))
    db.flush()
    db.refresh(stored_file)


def _gallery_photo(db, tenant_id: int, name: str = "lager.png") -> StoredFile:
    photo = gallery_document(db, tenant_id, name, PNG)
    photo.storage_path = f"uploads/tenant-{tenant_id}/gallery/{name}"
    db.flush()
    return photo


def _extraction(db, document: Document) -> DocumentExtraction:
    return db.scalar(select(DocumentExtraction).where(DocumentExtraction.document_version_id == document.current_version_id))


def _with_text(db, stored_file: StoredFile, body: str) -> Document:
    """Dokument mit fertiger Extraktion (ohne Worker)."""
    document = document_service.register_upload(db, stored_file, include_images=True)
    extraction = _extraction(db, document)
    if extraction is None:
        extraction = DocumentExtraction(document_version_id=document.current_version_id, status="ready", warnings=[])
        db.add(extraction)
    extraction.status, extraction.plain_text = "ready", body
    db.flush()
    return document


# ── Formate und Anlage ────────────────────────────────────────────────────────


def test_images_get_the_image_parser_but_stay_non_documents():
    for mime in ("image/jpeg", "image/png", "image/webp", "image/heic"):
        assert formats.extraction_parser(mime) == "image"
        assert not formats.is_document_mime(mime)
    assert formats.extraction_parser("image/gif") is None and formats.extraction_parser("video/mp4") is None


def test_image_document_only_with_include_images_and_only_an_extract_job(db, document_storage):
    tenant = make_tenant(db)
    stored_file = gallery_document(db, tenant.id, "beleg.png", PNG)
    assert document_service.register_upload(db, stored_file) is None
    document = document_service.register_upload(db, stored_file, include_images=True)
    jobs = {job.kind: job for job in db.scalars(select(DocumentJob).where(DocumentJob.document_version_id == document.current_version_id))}
    assert set(jobs) == {"extract"} and jobs["extract"].priority == 0


# ── Bestand ───────────────────────────────────────────────────────────────────


def test_backfill_registers_file_and_submission_images_but_never_gallery_photos(db, document_storage):
    tenant = make_tenant(db)
    file_image = gallery_document(db, tenant.id, "quittung.png", PNG)  # Dokument-Uploadweg (.../documents/)
    _a, _u, submission_image = submission_document(db, tenant.id, "abgabe.png", PNG)
    assigned = _gallery_photo(db, tenant.id, "element.png")
    db.execute(update(GalleryImage).where(GalleryImage.stored_file_id == assigned.id).values(submission_assignment_id=_a.id))
    photo = _gallery_photo(db, tenant.id)
    trashed = gallery_document(db, tenant.id, "papierkorb.png", PNG)
    trashed.deleted_at = datetime.now(UTC)
    for item in (file_image, submission_image, assigned, photo, trashed):
        _age(db, item)

    document_sync_service.register_missing_image_documents(db, limit=100)
    document_sync_service.register_missing_image_documents(db, limit=100)  # wiederholbar

    registered = {f.id: document_service.document_for_original(db, f.id) for f in (file_image, submission_image, assigned, photo, trashed)}
    assert registered[file_image.id] and registered[submission_image.id] and registered[assigned.id]
    assert registered[photo.id] is None and registered[trashed.id] is None
    priorities = set(db.scalars(select(DocumentJob.priority).where(DocumentJob.tenant_id == tenant.id)))
    assert priorities == {1}


def test_backfill_is_throttled_but_fresh_submission_images_are_not(db, document_storage, monkeypatch):
    monkeypatch.setattr(settings, "document_ocr_backfill_max_queued", 2)
    tenant = make_tenant(db)
    old = [gallery_document(db, tenant.id, f"alt-{i}.png", PNG) for i in range(4)]
    for item in old:
        _age(db, item)
    _a, _u, fresh = submission_document(db, tenant.id, "neu.png", PNG)

    document_sync_service.register_missing_image_documents(db, limit=100)
    assert sum(document_service.document_for_original(db, item.id) is not None for item in old) == 2
    fresh_document = document_service.document_for_original(db, fresh.id)
    assert fresh_document is not None
    assert db.scalar(select(DocumentJob.priority).where(DocumentJob.document_version_id == fresh_document.current_version_id)) == 0

    # Volle Warteschlange: nichts Neues aus dem Bestand, bis Aufträge erledigt sind
    document_sync_service.register_missing_image_documents(db, limit=100)
    assert sum(document_service.document_for_original(db, item.id) is not None for item in old) == 2
    db.execute(update(DocumentJob).where(DocumentJob.tenant_id == tenant.id).values(status="done"))
    document_sync_service.register_missing_image_documents(db, limit=100)
    assert all(document_service.document_for_original(db, item.id) is not None for item in old)


def test_worker_takes_new_uploads_before_backfill(db, document_storage):
    from app.services import document_processing_service as processing

    tenant = make_tenant(db)
    db.execute(update(DocumentJob).where(DocumentJob.status == "queued").values(run_after=datetime.now(UTC) + timedelta(days=1)))
    old = gallery_document(db, tenant.id, "alt.png", PNG)
    backlog = document_service.register_upload(db, old, include_images=True, priority=1)
    db.execute(update(DocumentJob).where(DocumentJob.document_version_id == backlog.current_version_id)
               .values(run_after=datetime.now(UTC) - timedelta(days=1)))
    new = document_service.register_upload(db, gallery_document(db, tenant.id, "neu.png", PNG), include_images=True)
    db.flush()
    claimed = processing.claim_next_job(db, "test-worker")
    assert db.get(DocumentJob, claimed).document_version_id == new.current_version_id


# ── Suchindex ─────────────────────────────────────────────────────────────────


def test_trigger_indexes_text_and_backfill_catches_up_old_rows(db, document_storage):
    tenant = make_tenant(db)
    document = _with_text(db, gallery_document(db, tenant.id, "brief.md", b"x"), "Elternbrief Sommerlager")
    extraction = _extraction(db, document)
    assert db.scalar(text("SELECT search_vector IS NOT NULL FROM document_extraction WHERE id = :id"), {"id": extraction.id})
    # Bestand von vor 1.19: ohne Index
    db.execute(text("UPDATE document_extraction SET search_indexed_at = NULL WHERE id = :id"), {"id": extraction.id})
    db.execute(text("ALTER TABLE document_extraction DISABLE TRIGGER trg_document_extraction_search_vector"))
    db.execute(text("UPDATE document_extraction SET search_vector = NULL WHERE id = :id"), {"id": extraction.id})
    db.execute(text("ALTER TABLE document_extraction ENABLE TRIGGER trg_document_extraction_search_vector"))
    assert document_sync_service.index_missing_search_vectors(db, limit=10_000) >= 1
    assert db.scalar(text(
        "SELECT search_vector @@ to_tsquery('simple', 'sommer:*') AND search_indexed_at IS NOT NULL FROM document_extraction WHERE id = :id"
    ), {"id": extraction.id})


def test_query_terms_never_pass_tsquery_operators(db):
    words = document_text_search.query_terms("Rechnung & !(Strom) | a:* 'x' 2026")
    assert words == ["Rechnung", "Strom", "2026"]
    assert document_text_search.folded_terms(db, words) == ["rechnung", "strom", "2026"]
    assert document_text_search.tsquery_text(["rechnung", "strom"]) == "rechnung:* & strom:*"
    assert document_text_search.tsquery_text([]) is None
    # unaccent macht aus diesen Zeichen Satzzeichen (⑴ -> «(1)», ː -> «:», ʼ -> «'») - Security-Review B
    assert document_text_search.folded_terms(db, document_text_search.query_terms("abc⑴ abːx deʼf Müller")) == [
        "abc1", "abx", "def", "muller"]


@pytest.mark.parametrize("query", ["ab⑴", "abːx", "abːa", "deʼf", "x⑴y⑵z", "ab"])
def test_odd_characters_never_break_the_search(db, document_storage, query):
    tenant = make_tenant(db)
    _with_text(db, gallery_document(db, tenant.id, "plan.md", b"x"), "abc def")
    assert isinstance(_search(db, make_current_user(tenant.id, role="admin"), query), list)


# ── Globale Suche ─────────────────────────────────────────────────────────────


def _search(db, user, q: str):
    return route.global_search(GlobalSearchQuery.model_construct(q=q), db=db, user=user).file_texts


def test_global_search_finds_text_by_prefix_only_in_own_tenant(db, document_storage):
    own, other = make_tenant(db), make_tenant(db)
    _with_text(db, gallery_document(db, own.id, "reglement.md", b"x"), "Im Lager gilt ab 22 Uhr Nachtruhe für alle Stufen.")
    _with_text(db, gallery_document(db, other.id, "fremd.md", b"x"), "Nachtruhe im fremden Lager")
    admin = make_current_user(own.id, role="admin")

    hits = _search(db, admin, "nachtr")
    assert [hit.name for hit in hits] == ["reglement.md"]
    assert "Nachtruhe" in hits[0].excerpt
    assert _search(db, admin, "Nachtruhe Zelt") == []  # alle Wörter müssen vorkommen
    assert _search(db, make_current_user(other.id, role="admin"), "nachtruhe")[0].name == "fremd.md"


def test_global_search_hit_carries_date_level_and_ocr(db, document_storage):
    """Design Nr. 84: Treffer im Inhalt mit Datum, Stufe und «aus Texterkennung»."""
    tenant = make_tenant(db)
    document = _with_text(db, gallery_document(db, tenant.id, "scan.png", PNG), "Haftpflichtversicherung Mieter")
    _extraction(db, document).ocr_applied = True
    db.flush()
    hit = _search(db, make_current_user(tenant.id, role="admin"), "haftpflicht")[0]
    assert hit.ocr is True and hit.classification == 1 and hit.created_at is not None


def test_global_search_respects_file_rights(db, document_storage):
    tenant = make_tenant(db)
    _with_text(db, gallery_document(db, tenant.id, "plan.md", b"x"), "Packliste Schlafsack")
    image = gallery_document(db, tenant.id, "beleg.png", PNG)
    _with_text(db, image, "Quittung Schlafsack")
    trashed = gallery_document(db, tenant.id, "alt.md", b"x")
    _with_text(db, trashed, "Schlafsack im Papierkorb")
    trashed.deleted_at = datetime.now(UTC)
    db.flush()

    admin = make_current_user(tenant.id, role="admin")
    assert sorted(hit.name for hit in _search(db, admin, "schlafsack")) == ["beleg.png", "plan.md"]
    only_files = make_current_user(tenant.id, permissions=frozenset({"files.read"}))
    assert [hit.name for hit in _search(db, only_files, "schlafsack")] == ["plan.md"]
    only_photos = make_current_user(tenant.id, permissions=frozenset({"photos.read"}))
    assert [hit.name for hit in _search(db, only_photos, "schlafsack")] == ["beleg.png"]
    nothing = make_current_user(tenant.id, permissions=frozenset({"participants.read"}))
    assert _search(db, nothing, "schlafsack") == []


def test_global_search_hides_files_above_the_clearance(db, document_storage):
    tenant = make_tenant(db)
    secret = gallery_document(db, tenant.id, "vertraulich.md", b"x")
    _with_text(db, secret, "Budget Vorstand geheim")
    secret.classification = 2
    db.flush()
    reader = make_current_user(tenant.id, role="admin", max_classification=1)
    assert _search(db, reader, "budget") == []
    assert [hit.name for hit in _search(db, make_current_user(tenant.id, role="admin", max_classification=2), "budget")] == ["vertraulich.md"]


# ── Texterkennung im Bild (echtes Tesseract, Sandbox) ─────────────────────────


def test_image_ocr_recognizes_text_in_the_sandbox(tmp_path):
    if not ocr.ocr_available():
        pytest.skip("Tesseract nicht installiert")
    parsed = ocr.ocr_image(_text_png("Quittung Zeltmiete"), work_dir=tmp_path,
                           limits=sandbox.Limits(timeout_seconds=60, memory_bytes=1024 * 1024 * 1024))
    joined = " ".join(block["text"] for block in parsed.blocks)
    assert "Zeltmiete" in joined and parsed.ocr_applied and parsed.parser == "image+ocr"


def test_corrupt_image_fails_in_the_sandbox_not_in_the_worker(tmp_path):
    with pytest.raises(sandbox.SandboxError):
        ocr.ocr_image(PNG + b"kaputt", work_dir=tmp_path, limits=sandbox.Limits(timeout_seconds=30, memory_bytes=512 * 1024 * 1024))


def test_too_large_image_is_skipped_without_reading_it(db, document_storage, monkeypatch):
    from app.services import document_processing_service as processing

    monkeypatch.setattr(settings, "document_ocr_image_max_mb", 0)
    monkeypatch.setattr(ocr, "ocr_available", lambda: True)
    tenant = make_tenant(db)
    stored_file = gallery_document(db, tenant.id, "gross.png", _text_png("Gross"))
    status, content, error = processing._extract_image(db, stored_file, document_storage)
    assert (status, content, error) == ("ocr_required", None, "image_too_large_for_ocr")



# ── Teilwörter und Umlaute (1.19, Dateisuche) ─────────────────────────────────


def test_term_groups_spell_umlauts_like_the_name_search(db):
    groups = document_text_search.term_groups(db, document_text_search.query_terms("Müller Mueller weekend ab"))
    assert groups == [["muller", "mueller"], ["mueller", "muller"], ["weekend"]]
    assert document_text_search.tsquery_groups(groups[:1] + groups[2:]) == "(muller:* | mueller:*) & weekend:*"
    assert document_text_search.tsquery_groups([]) is None


@pytest.mark.parametrize(("body", "query"), [
    ("Leitung: Jürg Müller", "Mueller"),
    ("Leitung: Juerg Mueller", "Müller"),
    ("Leitung: Jürg Müller", "muller"),
])
def test_global_search_umlaut_spellings_find_each_other(db, document_storage, body, query):
    tenant = make_tenant(db)
    _with_text(db, gallery_document(db, tenant.id, "leitung.md", b"x"), body)
    assert [hit.name for hit in _search(db, make_current_user(tenant.id, role="admin"), query)] == ["leitung.md"]


def test_global_search_finds_part_of_a_word_only_without_prefix_hits(db, document_storage):
    tenant = make_tenant(db)
    _with_text(db, gallery_document(db, tenant.id, "protokoll.md", b"x"), "Protokoll Arbeitsweekend 2026: Gruppen und Ämtli")
    admin = make_current_user(tenant.id, role="admin")
    hits = _search(db, admin, "weekend")
    assert [hit.name for hit in hits] == ["protokoll.md"] and "Arbeitsweekend" in hits[0].excerpt
    assert [hit.name for hit in _search(db, admin, "weekend gruppen")] == ["protokoll.md"]
    assert _search(db, admin, "weekend zelt") == []  # alle Wörter müssen vorkommen
    # Gibt es Präfix-Treffer, bleibt es dabei (keine zusätzlichen Teilwort-Treffer)
    _with_text(db, gallery_document(db, tenant.id, "weekend.md", b"x"), "Weekendplan")
    assert [hit.name for hit in _search(db, admin, "weekend")] == ["weekend.md"]


def test_part_of_word_search_keeps_clearance_and_tenant(db, document_storage):
    own, other = make_tenant(db), make_tenant(db)
    secret = gallery_document(db, own.id, "vertraulich.md", b"x")
    _with_text(db, secret, "Vorstandsbudgetplanung")
    secret.classification = 2
    _with_text(db, gallery_document(db, other.id, "fremd.md", b"x"), "Fremdbudgetplanung")
    db.flush()
    assert _search(db, make_current_user(own.id, role="admin", max_classification=1), "budget") == []
    assert [hit.name for hit in _search(db, make_current_user(own.id, role="admin", max_classification=2), "budget")] == ["vertraulich.md"]


def test_part_of_word_search_gives_up_after_the_time_limit(db, document_storage, monkeypatch):
    tenant = make_tenant(db)
    _with_text(db, gallery_document(db, tenant.id, "plan.md", b"x"), "Arbeitsweekend")
    monkeypatch.setattr(document_text_search, "INFIX_TIMEOUT_MS", 1)
    original = document_text_search.text

    build = document_text_search._text_hits_sql

    def slow(tsquery, fold):
        sql = build(tsquery, fold)
        return sql if tsquery else sql + ", pg_sleep(0.05)"  # nur der Teilwort-Rückfall wird langsam

    monkeypatch.setattr(document_text_search, "_text_hits_sql", slow)
    assert _search(db, make_current_user(tenant.id, role="admin"), "weekend") == []
    # Die Sitzung bleibt nutzbar (Savepoint statt abgebrochener Transaktion)
    assert db.execute(original("SELECT 1")).scalar() == 1


def test_hidden_prefix_hit_does_not_suppress_visible_part_of_word_hit(db, document_storage):
    """Security-Review 1.19: der Teilwort-Rückfall entscheidet nach der Rechteprüfung - ein verborgener
    Präfix-Treffer (vertraulich) darf nicht verraten, dass ein Wort mit diesem Anfang existiert."""
    tenant = make_tenant(db)
    _with_text(db, gallery_document(db, tenant.id, "sichtbar.md", b"x"), "Arbeitsweekend im Herbst")
    secret = gallery_document(db, tenant.id, "geheim.md", b"x")
    _with_text(db, secret, "Weekendkasse Vorstand")
    secret.classification = 2
    db.flush()
    reader = make_current_user(tenant.id, role="admin", max_classification=1)
    assert [hit.name for hit in _search(db, reader, "weekend")] == ["sichtbar.md"]
    # Wer «vertraulich» sieht, bekommt den Präfix-Treffer (kein Rückfall nötig)
    assert [hit.name for hit in _search(db, make_current_user(tenant.id, role="admin", max_classification=2), "weekend")] == ["geheim.md"]


# ── Rechte vor dem Kürzen (EN-03, 1.19) ──────────────────────────────────────


def _hidden_many(db, tenant_id: int, body: str, count: int, *, level: int = 2) -> None:
    """``count`` neuere, für Stufe «intern» unsichtbare Treffer (vertraulich)."""
    for number in range(count):
        hidden = gallery_document(db, tenant_id, f"geheim-{number}.md", b"x")
        _with_text(db, hidden, body)
        hidden.classification = level
    db.flush()


def test_many_hidden_prefix_hits_do_not_crowd_out_visible_ones(db, document_storage):
    """Mehr verborgene Treffer als eine Kandidaten-Portion, alle neuer als die sichtbaren: die sichtbaren
    kommen vollständig (früher: Kürzen vor der Rechteprüfung, EN-03)."""
    tenant, other = make_tenant(db), make_tenant(db)
    visible = []
    for number in range(3):
        item = gallery_document(db, tenant.id, f"sichtbar-{number}.md", b"x")
        _with_text(db, item, "Hüttenreglement Nachtruhe")
        _age(db, item, days=10 + number)
        visible.append(item.original_name)
    _hidden_many(db, tenant.id, "Hüttenreglement Vorstand", document_text_search.CANDIDATES + 20)
    # Fremder Mandant mit vielen Treffern zählt nie mit
    for number in range(document_text_search.CANDIDATES + 5):
        _with_text(db, gallery_document(db, other.id, f"fremd-{number}.md", b"x"), "Hüttenreglement fremd")
    reader = make_current_user(tenant.id, role="admin", max_classification=1)
    assert sorted(hit.name for hit in _search(db, reader, "hüttenregl")) == sorted(visible)
    assert all(hit.name.startswith("sichtbar-") for hit in _search(db, reader, "huettenreglement"))
    # Wer «vertraulich» sieht, bekommt die volle Seite (5) aus dem eigenen Mandanten
    confidential = make_current_user(tenant.id, role="admin", max_classification=2)
    hits = _search(db, confidential, "hüttenregl")
    assert len(hits) == 5 and not any(hit.name.startswith("fremd-") for hit in hits)


def test_many_hidden_part_of_word_hits_do_not_crowd_out_visible_ones(db, document_storage):
    tenant = make_tenant(db)
    item = gallery_document(db, tenant.id, "sichtbar.md", b"x")
    _with_text(db, item, "Arbeitsweekend im Herbst")
    _age(db, item, days=30)
    _hidden_many(db, tenant.id, "Vorstandsweekend geheim", document_text_search.CANDIDATES + 10)
    reader = make_current_user(tenant.id, role="admin", max_classification=1)
    assert [hit.name for hit in _search(db, reader, "weekend")] == ["sichtbar.md"]


def test_submission_files_need_submissions_read_before_the_cut(db, document_storage):
    """Abgabe-Dateien ohne submissions.read fallen schon in der Abfrage weg (Stufe 3 im SQL)."""
    tenant = make_tenant(db)
    item = gallery_document(db, tenant.id, "plan.md", b"x")
    _with_text(db, item, "Zeltplan Sommerlager")
    _age(db, item, days=30)
    for number in range(document_text_search.CANDIDATES + 5):
        _with_text(db, submission_document(db, tenant.id, f"abgabe-{number}.md", b"x")[2], "Zeltplan Abgabe")
    reader = make_current_user(tenant.id, permissions=frozenset({"files.read"}))
    assert [hit.name for hit in _search(db, reader, "zeltplan")] == ["plan.md"]


def test_text_hits_function_only_answers_for_the_bound_tenant(db, document_storage):
    """hocx_document_text_hits (SECURITY DEFINER, Migration 2070) liefert nur IDs des Mandanten, an den
    die Session gebunden ist - ein fremder Mandant als Argument ergibt nichts."""
    own, other = make_tenant(db), make_tenant(db)
    mine = gallery_document(db, own.id, "eigen.md", b"x")
    _with_text(db, mine, "Zeltplatzreservation")
    _with_text(db, gallery_document(db, other.id, "fremd.md", b"x"), "Zeltplatzreservation")
    db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(own.id)})
    assert document_text_search.text_hit_ids(db, own.id, groups=[["platzreserv"]]) == [mine.id]
    assert document_text_search.text_hit_ids(db, own.id, tsquery_text="zeltplatz:*") == [mine.id]
    assert document_text_search.text_hit_ids(db, other.id, groups=[["platzreserv"]]) == []
    assert document_text_search.text_hit_ids(db, other.id, tsquery_text="zeltplatz:*") == []


@pytest.mark.parametrize("role", ["hocx_app", "hocx_connector", "hocx_assistant"])
def test_text_hits_function_runs_for_the_runtime_roles_under_rls(db, document_storage, role):
    tenant = make_tenant(db)
    mine = gallery_document(db, tenant.id, "eigen.md", b"x")
    _with_text(db, mine, "Zeltplatzreservation")
    db.execute(text("SAVEPOINT role_check"))
    try:
        db.execute(text(f"SET LOCAL ROLE {role}"))  # sql-ok: feste Rollennamen aus dem Test
        db.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant.id)})
        assert document_text_search.text_hit_ids(db, tenant.id, groups=[["platzreserv"]]) == [mine.id]
    finally:
        db.execute(text("ROLLBACK TO SAVEPOINT role_check"))
