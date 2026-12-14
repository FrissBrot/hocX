"""Exportsprache (1.16): ausdrückliche Wahl im Export-Dialog, sonst feste Sprache der Vorlage, sonst
Dokument- bzw. Organisationssprache. Die feste Sprache liefert die Vorlagenliste als Vorbelegung."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from app.api.routes import document_studio
from app.documents import service as document_service
from app.documents import template_service
from app.documents.service import DocumentRequest, document_language
from tests.factories import make_app_user, make_current_user, make_event, make_tenant


def test_order_dialog_then_template_then_organisation(db):
    tenant = make_tenant(db, "Sprach-Verein")
    tenant.document_language = "it"
    db.flush()
    # 3. Stufe: weder Dialog noch Vorlage -> Organisation
    assert document_language(None, None, tenant) == "it"
    # 2. Stufe: feste Sprache der Vorlage vor der Organisation
    assert document_language("fr", None, tenant) == "fr"
    # 1. Stufe: ausdrückliche Wahl im Dialog vor der festen Sprache der Vorlage
    assert document_language("fr", "en", tenant) == "en"
    assert document_language(None, "en", tenant) == "en"


def test_prepare_applies_all_three_stages(db, monkeypatch):
    tenant = make_tenant(db, "Termin-Sprachen")
    tenant.document_language = "it"
    make_event(db, tenant.id, title="Sommerlager", event_date=date(2099, 7, 4))
    reader = make_app_user(db, email="reader@sprache.example", tenant_id=tenant.id, role_code="reader")
    user = make_current_user(tenant.id, role="reader", user_id=reader.id)
    db.flush()
    fixed: dict[str, str | None] = {"language": None}
    original = template_service.revision_content

    # Veröffentlichte Revisionen sind unveränderlich (Trigger): die feste Sprache kommt über den Inhalt
    def content_with_language(revision):
        content = original(revision)
        return content.model_copy(update={"settings": content.settings.model_copy(update={"language": fixed["language"]})})

    monkeypatch.setattr(template_service, "revision_content", content_with_language)

    def language(requested: str | None = None) -> str:
        request = DocumentRequest(document_type="events", language=requested)
        return document_service.prepare(db, user, tenant.id, request).language

    assert language() == "it"  # Organisation
    fixed["language"] = "fr"
    assert language() == "fr"  # feste Sprache der Vorlage
    assert language("en") == "en"  # Wahl im Export-Dialog gewinnt


def test_template_list_reports_fixed_language_for_prefill():
    def revision(settings):
        return SimpleNamespace(content_json={"settings": settings} if settings is not None else {})

    assert document_studio._fixed_language(None) is None
    assert document_studio._fixed_language(revision(None)) is None
    assert document_studio._fixed_language(revision({"language": None})) is None
    assert document_studio._fixed_language(revision({"language": "fr"})) == "fr"
    assert document_studio._fixed_language(revision({"language": "FR "})) == "fr"


def test_variant_compares_with_language_without_dialog_choice(db):
    """Variante eines abgeschlossenen Protokolls: nur eine Sprache, die von der Sprache ohne Wahl
    (feste Sprache der Vorlage, sonst Organisation) abweicht."""
    tenant = make_tenant(db, "Varianten-Verein")
    tenant.document_language = "de"
    db.flush()
    reader = make_current_user(tenant.id, role="reader")
    protocol = SimpleNamespace(status="abgeschlossen", tenant_id=tenant.id, template_id=None)

    def prepared(fixed: str | None):
        content = SimpleNamespace(settings=SimpleNamespace(language=fixed))
        return SimpleNamespace(protocol=protocol, document_type="protocol", title_overridden=False, content=content, template=None)

    def variant(requested: str | None, fixed: str | None) -> bool:
        return document_service._is_variant(db, reader, DocumentRequest(document_type="protocol", language=requested), prepared(fixed))

    assert variant(None, "fr") is False
    assert variant("fr", "fr") is False  # Vorbelegung der Vorlage unverändert
    assert variant("de", "fr") is True  # Organisation statt fester Vorlagensprache
    assert variant("de", None) is False
    assert variant("en", None) is True
