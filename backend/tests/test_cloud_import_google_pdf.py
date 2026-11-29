"""Datei-Import aus Google Drive: Option «PDF statt Office-Format» (1.7, Migration 0293, Plan §3.4)
gegen das nachgebaute Google. Standard bleibt DOCX/XLSX/PPTX (test_cloud_import_google.py)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text

from app.api.routes import cloud_import as routes
from app.models.entities import StoredFile
from app.models.import_entities import ImportJob
from app.services.cloud_import.providers import google_drive
from app.services.cloud_import.providers.base import ItemRef
from tests.factories import make_tenant
from tests.test_cloud_import_google import DRIVE, _admin, _connect, _drive_ctx, _isolated, _items, _run, fake  # noqa: F401 - Fixtures


def test_pdf_option_exports_google_documents_as_pdf(db, fake):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    job = routes.create_import_job(routes.ImportJobCreate(source=DRIVE, google_export_format="pdf"), db=db, user=user)
    assert job.google_export_format == "pdf"
    _connect(db, user, job.id)
    ids = ["docProtokoll", "sheetBudget1", "slidesJahr01", "pdfStatuten1"]
    fake.pick("anna", *ids)
    routes.set_cloud_selection(job.id, routes.SelectionIn(refs=ids), db=db, user=user)
    _run(db)
    assert set(_items(db, job.id)) == {"Protokoll GV.pdf", "Budget 2026.pdf", "Jahresrückblick.pdf", "Statuten.pdf"}
    routes.start_import_job(job.id, db=db, user=user)
    _run(db, rounds=12)
    final = routes.get_import_job(job.id, db=db, user=user)
    assert final.status == "done" and final.counts.get("imported") == 4, final
    stored = db.get(StoredFile, _items(db, job.id)["Protokoll GV.pdf"].stored_file_id)
    assert stored.original_name == "Protokoll GV.pdf"
    exports = [r for r in fake.requests if r.path.endswith("/export")]
    assert exports and {r.query["mimeType"] for r in exports} == {google_drive.PDF}


def test_option_defaults_to_office_and_only_applies_to_google_drive(db):
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    office = routes.create_import_job(routes.ImportJobCreate(source=DRIVE), db=db, user=user)
    assert office.google_export_format == "office"
    db.execute(ImportJob.__table__.update().where(ImportJob.id == office.id).values(status="cancelled"))
    zip_job = routes.create_import_job(routes.ImportJobCreate(source="zip", google_export_format="pdf"), db=db, user=user)
    assert db.scalar(select(ImportJob.google_export_format).where(ImportJob.id == zip_job.id)) == "office"
    with pytest.raises(ValidationError):
        routes.ImportJobCreate(source=DRIVE, google_export_format="odt")


def test_export_table_and_names(fake, tmp_path):
    assert google_drive.export_name("Notizen", "application/vnd.google-apps.document", "pdf") == "Notizen.pdf"
    assert google_drive.export_name("Notizen", "application/vnd.google-apps.document") == "Notizen.docx"
    # Zeichnungen in beiden Fällen PDF, Binärdateien unverändert
    assert google_drive.export_for("application/vnd.google-apps.drawing", "office")[0] == google_drive.PDF
    assert google_drive.export_for("image/jpeg", "pdf") is None
    provider, ctx = _drive_ctx(fake)
    ctx.export_format = "pdf"
    fake.pick("anna", "sheetBudget1")
    assert provider.get_node(ctx, "sheetBudget1").name == "Budget 2026.pdf"
    ref = ItemRef(item_id="sheetBudget1", drive_id=None, name="Budget 2026.pdf", mime="application/vnd.google-apps.spreadsheet")
    result = provider.download(ctx, ref, tmp_path / "b.bin", 1024**2)
    assert (tmp_path / "b.bin").read_bytes().startswith(b"%PDF") and result.size > 0


# --- Wahl in den Grundeinstellungen (Schritt «Regeln & Vorschau», Import-Assistent 1.7) ---------


def test_switched_export_path_swaps_the_suffix_once():
    from app.services.cloud_import import remote

    assert remote.switched_export_path("Ordner/Protokoll GV.docx", ".docx", ".pdf") == "Ordner/Protokoll GV.pdf"
    assert remote.switched_export_path("Budget 2026.pdf", ".pdf", ".xlsx") == "Budget 2026.xlsx"
    # wie export_name: ein Dokument, das schon «….pdf» heisst, bekommt die Endung nicht doppelt
    assert remote.switched_export_path("Bericht.pdf.docx", ".docx", ".pdf") == "Bericht.pdf"
    assert remote.switched_export_path("Ohne Endung", ".docx", ".pdf") == "Ohne Endung.pdf"
    assert remote._free_path("a/Statuten.pdf", ".pdf", {"a/statuten.pdf"}) == "a/Statuten (2).pdf"
    assert remote._free_path("a/Neu.pdf", ".pdf", {"a/statuten.pdf"}) == "a/Neu.pdf"
    assert remote._free_path("a/Statuten (2).pdf", ".pdf", {"a/statuten (2).pdf"}) == "a/Statuten (3).pdf"
    # Zähler gleichnamiger Einträge: immer vor der Endung, nie «X.docx (2).pdf»
    assert remote.switched_export_path("Protokoll.docx (2)", ".docx", ".pdf") == "Protokoll (2).pdf"
    assert remote.switched_export_path("Protokoll (2).docx", ".docx", ".pdf") == "Protokoll (2).pdf"
    assert remote.switched_export_path("Protokoll (2).pdf", ".pdf", ".docx") == "Protokoll (2).docx"
    assert remote.switched_export_path("a/Bericht.pdf.docx (3)", ".docx", ".pdf") == "a/Bericht.pdf (3).pdf"
    # ein Titel, der selbst auf «(2)» endet, ist kein Zähler hinter der Endung
    assert remote.switched_export_path("Plan (2)", ".docx", ".pdf") == "Plan (2).pdf"


def test_unique_puts_the_counter_before_the_extension():
    from app.services.cloud_import import remote

    used: list[str] = []
    assert remote._unique("Protokoll.docx", used, file=True) == "Protokoll.docx"
    assert remote._unique("protokoll.DOCX", used, file=True) == "protokoll (2).DOCX"
    assert remote._unique("Protokoll.docx", used, file=True) == "Protokoll (3).docx"
    assert remote._unique("Ohne Endung", used, file=True) == "Ohne Endung"
    assert remote._unique("Ohne Endung", used, file=True) == "Ohne Endung (2)"
    assert remote._unique(".versteckt", used, file=True) == ".versteckt"
    assert remote._unique(".versteckt", used, file=True) == ".versteckt (2)"
    # Ordner: Zähler am Ende, auch wenn der Name einen Punkt hat
    assert remote._unique("Lager v1.2", used) == "Lager v1.2"
    assert remote._unique("Lager v1.2", used) == "Lager v1.2 (2)"


def test_switching_keeps_the_counter_before_the_extension_and_swaps_freed_names(db, fake):
    """Zwei gleichnamige Google-Docs und eine echte PDF gleichen Namens: nach dem Wechsel auf PDF steht
    der Zähler vor der Endung, zurück auf Office gibt es wieder die Office-Endungen."""
    from app.models import ImportItem
    from app.services.cloud_import import remote

    tenant = make_tenant(db)
    user = _admin(db, tenant)
    job_read = routes.create_import_job(routes.ImportJobCreate(source=DRIVE), db=db, user=user)
    _connect(db, user, job_read.id)
    fake.pick("anna", "docProtokoll")
    routes.set_cloud_selection(job_read.id, routes.SelectionIn(refs=["docProtokoll"]), db=db, user=user)
    _run(db)
    job = db.get(ImportJob, job_read.id)
    doc = "application/vnd.google-apps.document"
    for path, mime, kind in (("Protokoll GV.docx (2)", doc, "other"), ("Protokoll GV.pdf", "application/pdf", "document")):
        db.add(ImportItem(tenant_id=job.tenant_id, job_id=job.id, path=path, kind=kind, provider_mime=mime, size_bytes=1))
    db.flush()
    assert remote.apply_export_format(db, job, "pdf") == 2
    db.flush()
    assert set(_items(db, job.id)) == {"Protokoll GV.pdf", "Protokoll GV (2).pdf", "Protokoll GV (3).pdf"}
    kinds = set(db.scalars(text("SELECT kind FROM import_item WHERE job_id = :id"), {"id": job.id}))
    assert kinds == {"document"}
    assert remote.apply_export_format(db, job, "office") == 2
    db.flush()
    assert set(_items(db, job.id)) == {"Protokoll GV.pdf", "Protokoll GV (2).docx", "Protokoll GV (3).docx"}


def test_preview_switches_export_format_after_listing(db, fake):
    """Der Auftrag entsteht mit dem Standard (Office); die Wahl «PDF» kommt erst mit der Vorschau.
    Die bereits aufgelisteten Google-Dokumente werden umbenannt und als PDF geholt."""
    tenant = make_tenant(db)
    user = _admin(db, tenant)
    job = routes.create_import_job(routes.ImportJobCreate(source=DRIVE), db=db, user=user)
    _connect(db, user, job.id)
    ids = ["docProtokoll", "sheetBudget1", "pdfStatuten1"]
    fake.pick("anna", *ids)
    routes.set_cloud_selection(job.id, routes.SelectionIn(refs=ids), db=db, user=user)
    _run(db)
    assert set(_items(db, job.id)) == {"Protokoll GV.docx", "Budget 2026.xlsx", "Statuten.pdf"}
    preview = routes.preview_import_job(job.id, routes.PreviewRequest(google_export_format="pdf"), db=db, user=user)
    assert preview.saved and {item.path for item in preview.items} == {"Protokoll GV.pdf", "Budget 2026.pdf", "Statuten.pdf"}
    assert routes.get_import_job(job.id, db=db, user=user).google_export_format == "pdf"
    # ohne Angabe bleibt die Wahl; zurück auf Office benennt wieder um
    routes.preview_import_job(job.id, routes.PreviewRequest(), db=db, user=user)
    assert set(_items(db, job.id)) == {"Protokoll GV.pdf", "Budget 2026.pdf", "Statuten.pdf"}
    routes.preview_import_job(job.id, routes.PreviewRequest(google_export_format="office"), db=db, user=user)
    assert set(_items(db, job.id)) == {"Protokoll GV.docx", "Budget 2026.xlsx", "Statuten.pdf"}
    routes.preview_import_job(job.id, routes.PreviewRequest(google_export_format="pdf"), db=db, user=user)
    routes.start_import_job(job.id, db=db, user=user)
    _run(db, rounds=12)
    final = routes.get_import_job(job.id, db=db, user=user)
    assert final.status == "done" and final.counts.get("imported") == 3, final
    exports = [r for r in fake.requests if r.path.endswith("/export")]
    assert exports and {r.query["mimeType"] for r in exports} == {google_drive.PDF}
