"""Rechtliches 1.10 ohne Datenbank: Mailtexte (AVV veröffentlicht, Meldung einer Verletzung),
Katalog, Schemas des Verzeichnisses der Datenschutzverletzungen, Job-Registrierung."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.api.routes import admin_dpa, admin_privacy_breaches
from app.core.admin_step_up import PURPOSES
from app.core.background_loops import BACKGROUND_LOCK_IDS
from app.core.job_registry import JOB_DEFINITIONS
from app.core.locale_config_generated import SUPPORTED_LOCALES
from app.models.legal_entities import PrivacyBreach
from app.notifications import platform as platform_notices
from app.notifications import render
from app.notifications.catalog import CATEGORIES, KINDS
from app.notifications.dispatch import ITEM_LOADERS
from app.services import privacy_breach_service as service


@pytest.mark.parametrize("kind", [platform_notices.KIND_DPA, platform_notices.KIND_BREACH])
def test_new_kinds_are_mandatory_mails_for_settings_managers(kind):
    spec = KINDS[kind]
    category = CATEGORIES[spec.category]
    assert category.configurable is False and category.permission == "settings.manage"
    assert spec.delay.total_seconds() == 0
    assert spec.group in ITEM_LOADERS and spec.group in render.FINE_RENDERERS


@pytest.mark.parametrize("lang", sorted(SUPPORTED_LOCALES))
def test_dpa_mail_renders_in_every_language(lang):
    common = dict(lang=lang, recipient_name="Anna", tenant_name="Pfadi <Muster>", base_url="https://app.example.ch", can_login=True)
    item = {"kind": platform_notices.KIND_DPA, "version": "2.0", "valid_from": "2027-01-01", "previous": "1.0",
            "change_summary": "Neuer <Speicherort>\nKürzere Frist"}
    mail = render.render(group="platform.dpa", items=[item], **common)
    assert "2.0" in mail.subject and "email.platform" not in mail.subject
    assert "01.01.2027" in mail.text and "1.0" in mail.text
    assert "https://app.example.ch/tenant-settings/privacy?dpa=review" in mail.text
    assert "<Muster>" not in mail.html
    assert "Kürzere Frist" in mail.text and "&lt;Speicherort&gt;<br>Kürzere Frist" in mail.html


def test_dpa_mail_without_login_or_previous_version_has_no_link():
    mail = render.render(
        group="platform.dpa", items=[{"kind": platform_notices.KIND_DPA, "version": "1.0", "valid_from": "kaputt", "previous": None}],
        lang="de", recipient_name="Anna", tenant_name="Pfadi", base_url="https://app.example.ch", can_login=False,
    )
    assert "/tenant-settings" not in mail.text and "Gültig ab" not in mail.text
    assert "noch keine Version angenommen" in mail.text


@pytest.mark.parametrize("lang", sorted(SUPPORTED_LOCALES))
def test_breach_mail_escapes_the_operator_text_and_keeps_paragraphs(lang):
    item = {"kind": platform_notices.KIND_BREACH, "reference": "2026-001", "message": "Absatz <b>eins</b>\nZeile\n\nAbsatz zwei"}
    mail = render.render(group="platform.privacy_breach", items=[item], lang=lang, recipient_name="Anna", tenant_name="Pfadi",
                         base_url="https://app.example.ch", can_login=True)
    assert "2026-001" in mail.subject and "Pfadi" in mail.subject
    assert "<b>eins</b>" not in mail.html and "&lt;b&gt;eins&lt;/b&gt;<br>Zeile" in mail.html
    assert "Absatz zwei" in mail.html and "Absatz <b>eins</b>" in mail.text


def test_publish_schema_defaults_to_notify_and_rejects_unknown_fields():
    assert admin_dpa.AdminDpaPublish().notify is True
    with pytest.raises(ValidationError):
        admin_dpa.AdminDpaPublish(tenants=[1])


def test_breach_schemas_validate_codes_lengths_and_timezones():
    now = datetime.now(UTC)
    created = admin_privacy_breaches.BreachCreate(title="  Fehlversand  ", discovered_at=now, data_categories=["contact"])
    assert created.title == "Fehlversand"
    with pytest.raises(ValidationError):
        admin_privacy_breaches.BreachCreate(title="x", discovered_at=now.replace(tzinfo=None))  # ohne Zeitzone
    with pytest.raises(ValidationError):
        admin_privacy_breaches.BreachCreate(title="x", discovered_at=now, data_categories=["gesundheit"])
    with pytest.raises(ValidationError):
        admin_privacy_breaches.BreachCreate(title="x", discovered_at=now, nature="x" * 5001)
    with pytest.raises(ValidationError):
        admin_privacy_breaches.BreachUpdate(tenant_id=1)
    with pytest.raises(ValidationError):
        admin_privacy_breaches.BreachNotify(entry_ids=[], message="x")


def _row(**values) -> PrivacyBreach:
    base = dict(status="confirmed", operator_role="processor", discovered_at=datetime.now(UTC) - timedelta(hours=50))
    base.update(values)
    return PrivacyBreach(**base)


def test_overdue_only_for_processor_breaches_with_unnotified_tenants_after_48_hours():
    pending = service.TenantSummary(total=2, notified=1, pending=1)
    done = service.TenantSummary(total=2, notified=2, pending=0)
    assert service.is_overdue(_row(), pending) is True
    assert service.is_overdue(_row(), done) is False
    assert service.is_overdue(_row(discovered_at=datetime.now(UTC) - timedelta(hours=47)), pending) is False
    assert service.is_overdue(_row(status="dismissed"), pending) is False
    assert service.is_overdue(_row(operator_role="controller"), pending) is False
    assert service.is_overdue(_row(), None) is False


def test_step_up_purpose_job_and_lock_are_registered():
    assert "privacy-breach" in PURPOSES
    assert "privacy_breach_retention" in BACKGROUND_LOCK_IDS
    assert any(job.name == "privacy_breach_retention" for job in JOB_DEFINITIONS)
    assert service.RETENTION_YEARS >= 2  # DSV Art. 15 Abs. 4: mindestens 2 Jahre


def test_bundled_breach_notices_all_reach_the_recipient():
    """Security-Review 1.10: Erst- und Nachmeldung in einer Mail - beide Texte müssen drinstehen."""
    items = [
        {"kind": platform_notices.KIND_BREACH, "reference": "2026-001", "message": "Erstmeldung A"},
        {"kind": platform_notices.KIND_BREACH, "reference": "2026-001", "message": "Nachmeldung A"},
        {"kind": platform_notices.KIND_BREACH, "reference": "2026-002", "message": "Erstmeldung B"},
    ]
    mail = render.render(group="platform.privacy_breach", items=items, lang="de", recipient_name="Anna", tenant_name="Pfadi",
                         base_url=None, can_login=True)
    for message in ("Erstmeldung A", "Nachmeldung A", "Erstmeldung B"):
        assert message in mail.text and message in mail.html
    assert "2026-001, 2026-002" in mail.subject
