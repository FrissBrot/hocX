"""1.16: Standardmuster «Pro Vereinsjahr» für Nummer und Titel, Platzhalter {vorlage},
lesende Muster-Vorschau (Rechte, Mandant, Vereinsjahr-Fallback)."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.api.routes import templates as routes
from app.models import CycleConfig, Protocol, Template
from app.schemas.template import TemplateCreate, TemplateUpdate
from app.services.protocol_service import ProtocolService
from app.services.template_patterns import DEFAULT_PROTOCOL_NUMBER_PATTERN, DEFAULT_TITLE_PATTERN
from app.services.template_service import TemplateService
from tests.factories import make_current_user, make_protocol, make_template, make_tenant

DAY = date(2026, 12, 12)


def test_vorlage_token_follows_rename_and_both_bracket_forms(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id, name="Vorstand")
    counts = {"n": 1, "n_year": 1, "n_month": 1, "n_cycle": 3, "n_cycle_all": 3,
              "cycle_year_start": 2026, "cycle_year_end": 2026}
    service = ProtocolService()
    fmt = lambda p: service._format_pattern(p, counts=counts, protocol_date=DAY, template_name=template.name)
    assert fmt("{vorlage} {n_cycle}") == "Vorstand 3"
    assert fmt("[vorlage] {n_cycle}") == "Vorstand 3"
    template.name = "Vorstandssitzung"
    assert fmt("{vorlage}") == "Vorstandssitzung"
    # ein Name mit Platzhalter wird nicht weiter aufgelöst
    template.name = "A {n}"
    assert fmt("{vorlage}") == "A {n}"


def test_new_template_gets_default_patterns(db):
    tenant = make_tenant(db)
    service = TemplateService()
    created = service.create_template(db, TemplateCreate(name="Vorstandssitzung"), tenant_id=tenant.id, created_by=None)
    assert created.protocol_number_pattern == DEFAULT_PROTOCOL_NUMBER_PATTERN == "[cycle_yyyy_start]/[n_cycle]"
    assert created.title_pattern == DEFAULT_TITLE_PATTERN == "{vorlage} {n_cycle} – {date:DD.MM.YYYY}"
    own = service.create_template(
        db, TemplateCreate(name="X", protocol_number_pattern="P-[n]", title_pattern="T"),
        tenant_id=tenant.id, created_by=None)
    assert (own.protocol_number_pattern, own.title_pattern) == ("P-[n]", "T")
    names = ProtocolService().preview_names(db, tenant_id=tenant.id, template=created, protocol_date=DAY)
    assert names == {"protocol_number": "2026/1", "title": "Vorstandssitzung 1 – 12.12.2026"}


def test_duplicate_fills_empty_fields_but_keeps_set_values(db):
    tenant = make_tenant(db)
    service = TemplateService()
    empty = make_template(db, tenant.id, name="Alt")
    copy = service.duplicate_template(db, empty.id, new_name="Kopie", created_by=None)
    assert copy.protocol_number_pattern == DEFAULT_PROTOCOL_NUMBER_PATTERN
    custom = make_template(db, tenant.id, name="Eigen")
    custom.protocol_number_pattern = "E-[n]"
    custom.title_pattern = "Eigen [n]"
    db.flush()
    copy2 = service.duplicate_template(db, custom.id, new_name="Kopie 2", created_by=None)
    assert (copy2.protocol_number_pattern, copy2.title_pattern) == ("E-[n]", "Eigen [n]")


def test_update_does_not_touch_existing_empty_fields(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    service = TemplateService()
    service.update_template(db, template.id, TemplateUpdate(description="x"))
    assert template.protocol_number_pattern is None and template.title_pattern is None


def test_preset_template_gets_default_patterns(db):
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    created = routes.create_template_from_preset(routes.TemplatePresetCreate(), "vorstand", db=db, user=admin)
    assert created.protocol_number_pattern == DEFAULT_PROTOCOL_NUMBER_PATTERN
    assert created.title_pattern == DEFAULT_TITLE_PATTERN


def _preview(db, user, **kw):
    return routes.preview_template_patterns(
        template_id=kw.get("template_id"), name=kw.get("name"), cycle_config_id=kw.get("cycle_config_id"),
        protocol_number_pattern=kw.get("number"), title_pattern=kw.get("title"),
        protocol_date=kw.get("day", DAY), db=db, user=user)


def test_pattern_preview_counts_existing_protocols_read_only(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id, name="Vorstand")
    make_protocol(db, tenant.id, template.id, "A", date(2026, 3, 1))
    make_protocol(db, tenant.id, template.id, "B", date(2026, 6, 1))
    before = db.scalar(select(func.count()).select_from(Protocol))
    user = make_current_user(tenant.id, role="admin")
    result = _preview(db, user, template_id=template.public_id, number="Sitzung [n]", title="{vorlage} [n]")
    assert result.protocol_number == "Sitzung 3"
    assert result.title == "Vorstand 3"
    # Standardvorschlag: Muster und was es hier ergäbe
    assert result.suggested_protocol_number_pattern == DEFAULT_PROTOCOL_NUMBER_PATTERN
    assert result.suggested_title_pattern == DEFAULT_TITLE_PATTERN
    assert result.suggested_protocol_number == "2026/3"
    assert result.suggested_title == "Vorstand 3 – 12.12.2026"
    assert result.protocol_date == DAY
    # ungespeicherter Name überschreibt {vorlage}; leeres Muster ergibt nichts
    renamed = _preview(db, user, template_id=template.public_id, name="Vorstandssitzung", title="{vorlage}")
    assert renamed.title == "Vorstandssitzung" and renamed.protocol_number is None
    # nur lesend: keine neuen Protokolle, Vorlage unverändert
    assert db.scalar(select(func.count()).select_from(Protocol)) == before
    assert template.protocol_number_pattern is None and template.title_pattern is None
    assert not db.dirty and not db.new


def test_pattern_preview_without_cycle_falls_back_to_calendar_year(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="admin")
    result = _preview(db, user, number=DEFAULT_PROTOCOL_NUMBER_PATTERN, title=DEFAULT_TITLE_PATTERN, name="Neu")
    assert result.protocol_number == "2026/1"
    assert result.title == "Neu 1 – 12.12.2026"
    # Januar: neues Kalenderjahr, Zähler beginnt neu (kein Sprung auf das Vorjahr)
    assert _preview(db, user, number="[cycle_yyyy_start]/[n_cycle]", day=date(2027, 1, 5)).protocol_number == "2027/1"


def test_pattern_preview_uses_cycle_year_and_counts_across_cycle_templates(db):
    tenant = make_tenant(db)
    cfg = CycleConfig(tenant_id=tenant.id, name="Scharjahr", reset_month=7, reset_day=31)
    db.add(cfg)
    db.flush()
    user = make_current_user(tenant.id, role="admin")
    result = _preview(db, user, cycle_config_id=cfg.public_id, number="[cycle_yyyy_start]/[n_cycle]", day=date(2026, 3, 1))
    assert result.protocol_number == "2025/1"
    # Zwei Vorlagen im selben Zyklus zählen gemeinsam; die Vorschau rechnet mit dem im Dialog
    # gewählten (noch nicht gespeicherten) Zyklus
    hock = make_template(db, tenant.id, name="Hock")
    hock.cycle_config_id = cfg.id
    vorstand = make_template(db, tenant.id, name="Vorstand")
    db.flush()
    make_protocol(db, tenant.id, hock.id, "H1", date(2025, 9, 1))
    make_protocol(db, tenant.id, vorstand.id, "V1", date(2025, 10, 1))
    without = _preview(db, user, template_id=vorstand.public_id, number="[cycle_yyyy_start]/[n_cycle]", day=date(2026, 3, 1))
    assert without.protocol_number == "2026/1"  # ohne Zyklus: Kalenderjahr, nur eigene Protokolle
    with_cycle = _preview(db, user, template_id=vorstand.public_id, cycle_config_id=cfg.public_id,
                          number="[cycle_yyyy_start]/[n_cycle]", day=date(2026, 3, 1))
    assert with_cycle.protocol_number == "2025/3"  # H1 und V1: so zählt es nach dem Speichern
    assert vorstand.cycle_config_id is None


def test_pattern_preview_reports_tenant_exception_policy(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="admin")
    assert _preview(db, user).sensitive_internal_allowed is False
    tenant.classification_sensitive_internal_allowed = True
    db.flush()
    assert _preview(db, user).sensitive_internal_allowed is True


def test_pattern_preview_rights_and_tenant(db):
    tenant = make_tenant(db)
    other = make_tenant(db, name="Fremd")
    foreign = make_template(db, other.id)
    template = make_template(db, tenant.id)
    for role in ("reader", "writer"):
        with pytest.raises(HTTPException) as denied:
            _preview(db, make_current_user(tenant.id, role=role), template_id=template.public_id, number="[n]")
        assert denied.value.status_code == 403
    admin = make_current_user(tenant.id, role="admin")
    with pytest.raises(HTTPException) as missing:
        _preview(db, admin, template_id=foreign.public_id, number="[n]")
    assert missing.value.status_code == 404
    foreign_cfg = CycleConfig(tenant_id=other.id, name="F", reset_month=12, reset_day=31)
    db.add(foreign_cfg)
    db.flush()
    with pytest.raises(HTTPException) as cfg_missing:
        _preview(db, admin, cycle_config_id=foreign_cfg.public_id, number="[n]")
    assert cfg_missing.value.status_code == 404


def test_pattern_preview_lists_placeholder_examples(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id, name="Vorstand")
    make_protocol(db, tenant.id, template.id, "A", date(2026, 3, 1))
    user = make_current_user(tenant.id, role="admin")
    examples = _preview(db, user, template_id=template.public_id).placeholders
    assert examples["vorlage"] == "Vorstand"
    assert examples["n"] == "2" and examples["n_cycle"] == "2"
    assert examples["cycle_yyyy_start"] == "2026" and examples["cycle_yyyy_end"] == "2026"
    assert examples["date:DD.MM.YYYY"] == "12.12.2026" and examples["yy"] == "26" and examples["mm"] == "12"


def _fmt(pattern, name="Vorstand"):
    counts = {"n": 1, "n_year": 1, "n_month": 1, "n_cycle": 3, "n_cycle_all": 3,
              "cycle_year_start": 2026, "cycle_year_end": 2027}
    return ProtocolService()._format_pattern(pattern, counts=counts, protocol_date=DAY, template_name=name)


def test_placeholders_ignore_case_in_both_bracket_forms():
    # Fall aus dem Betrieb: «{date:dd.mm.yyyy}» stand wörtlich im Titel
    assert _fmt("1. Vorstandssitzung vom {date:dd.mm.yyyy}") == "1. Vorstandssitzung vom 12.12.2026"
    assert _fmt("[DD.MM.YYYY] {Date:DD.MM.yy} [N_CYCLE]/{Cycle_YYYY_End}") == "12.12.2026 12.12.26 3/2027"
    assert _fmt("{VORLAGE} [Vorlage]") == "Vorstand Vorstand"
    # Unbekanntes bleibt wörtlich, eingesetzte Werte werden nicht erneut aufgelöst
    assert _fmt("{datum} [n]", name="{n}") == "{datum} 1"
    assert _fmt("{vorlage}", name="[N]") == "[N]"


def test_unknown_placeholders_with_suggestion():
    from app.services.template_patterns import unknown_placeholders

    assert unknown_placeholders("{date:dd.mm.yyyy} [n] [Vorlage]") == []
    assert unknown_placeholders(None) == []
    found = unknown_placeholders("Sitzung {n_cylce} – [date:DD-MM-YYYY] {xyzzy} {n_cylce}")
    assert found == [
        {"token": "{n_cylce}", "suggestion": "{n_cycle}"},
        {"token": "[date:DD-MM-YYYY]", "suggestion": "[date:DD.MM.YYYY]"},
        {"token": "{xyzzy}", "suggestion": None},
    ]


def test_save_rejects_new_unknown_placeholder_but_keeps_stored_value(db):
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    with pytest.raises(HTTPException) as created:
        routes.create_template(TemplateCreate(name="X", title_pattern="Sitzung {datum}"), db=db, user=admin)
    assert created.value.status_code == 422
    assert created.value.detail["code"] == "unknown_placeholder"
    assert created.value.detail["token"] == "{datum}" and created.value.detail["field"] == "title_pattern"

    template = make_template(db, tenant.id, name="Alt")
    template.title_pattern = "Alt {unbekannt}"  # gespeicherter Altwert: keine Migration
    db.flush()
    with pytest.raises(HTTPException) as patched:
        routes.patch_template(template.public_id, TemplateUpdate(protocol_number_pattern="P-{nn}"), db=db, user=admin)
    assert patched.value.status_code == 422 and patched.value.detail["suggestion"] == "{n}"
    # unveränderter Altwert blockiert das Speichern anderer Felder nicht
    saved = routes.patch_template(template.public_id, TemplateUpdate(title_pattern="Alt {unbekannt}", description="neu"), db=db, user=admin)
    assert saved.description == "neu" and saved.title_pattern == "Alt {unbekannt}"


def test_pattern_preview_reports_unknown_placeholders(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="admin")
    result = _preview(db, user, number="[n] {DATE:DD.MM.YYYY}", title="{datum}")
    assert result.unknown_protocol_number_placeholders == []
    assert result.unknown_title_placeholders == [{"token": "{datum}", "suggestion": "{date:DD.MM.YYYY}"}]


def test_pattern_preview_default_day_is_swiss_today(db, monkeypatch):
    """Ohne protocol_date rechnet die Vorschau mit dem Schweizer «heute»: 00:30 am 1.1. ist in UTC
    noch der 31.12. (Vorjahr, falscher Zählerstand und Vereinsjahr)."""
    from datetime import UTC, datetime

    from app.core import swiss_date

    class _UtcDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 31)

    class _FixedNow(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 31, 23, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(routes, "date", _UtcDate)
    monkeypatch.setattr(swiss_date, "datetime", _FixedNow)
    tenant = make_tenant(db)
    result = routes.preview_template_patterns(
        template_id=None, name=None, cycle_config_id=None, protocol_number_pattern=None,
        title_pattern=None, protocol_date=None, db=db, user=make_current_user(tenant.id, role="admin"))
    assert result.protocol_date == date(2027, 1, 1)
