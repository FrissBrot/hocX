"""Brand-Profil: Schema, Referenzen, Startprofile."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.documents.brand import BRAND_PRESETS, BrandTokens, color_references, preset_tokens, resolve_appearance, resolve_color
from app.documents.layout import DataBlockNode


def test_color_references_resolve():
    tokens = BrandTokens.model_validate({"colors": {"primary": "#112233", "custom": [{"key": "signal", "value": "#ff8800"}]}})
    assert resolve_color("$brand.primary", tokens) == "#112233"
    assert resolve_color("$brand.custom.signal", tokens) == "#FF8800"
    assert resolve_color("$brand.status.warning", tokens) == tokens.colors.warning.upper()
    assert resolve_color("#abcdef", tokens) == "#ABCDEF"
    assert resolve_color("$brand.custom.fehlt", tokens, default="#000000") == "#000000"
    assert resolve_color("$brand.custom", tokens) is None
    assert "$brand.custom.signal" in color_references(tokens) and "$brand.primary" in color_references(tokens)


def test_invalid_brand_values_are_rejected():
    for data in (
        {"colors": {"primary": "red"}},
        {"colors": {"custom": [{"key": "a", "value": "#000000"}, {"key": "a", "value": "#111111"}]}},
        {"colors": {"custom": [{"key": "Böse Taste", "value": "#000000"}]}},
        {"typography": {"base_size": 40}},
        {"typography": {"body": {"builtin": "comic_sans"}}},
        {"layout": {"table_style": "neon"}},
        {"unknown": True},
    ):
        with pytest.raises(ValidationError):
            BrandTokens.model_validate(data)


@pytest.mark.parametrize("key", sorted(BRAND_PRESETS))
def test_presets_are_valid(key):
    assert isinstance(preset_tokens(key), BrandTokens)


def test_asset_ids_cover_images_and_fonts():
    logo = "0192f0aa-0000-7000-8000-000000000001"
    font = "0192f0aa-0000-7000-8000-000000000002"
    tokens = BrandTokens.model_validate({"assets": {"logo": logo, "images": [{"key": "signet", "asset_id": logo}]}, "typography": {"heading": {"builtin": None, "asset_ids": [font]}}})
    assert {str(value) for value in tokens.asset_ids()} == {logo, font}


def test_template_overrides_win_over_brand():
    from app.documents.brand import apply_overrides
    from app.documents.layout import BrandOverrides

    tokens = BrandTokens.model_validate({"colors": {"primary": "#112233"}, "typography": {"body": {"builtin": None, "asset_ids": ["0192f0aa-0000-7000-8000-000000000002"]}}})
    assert apply_overrides(tokens, BrandOverrides()) is tokens
    merged = apply_overrides(tokens, BrandOverrides(primary="#FF0000", body_font="liberation_serif", base_size=12, logo_asset_id="0192f0aa-0000-7000-8000-000000000001"))
    assert merged.colors.primary == "#FF0000" and merged.colors.secondary == tokens.colors.secondary
    assert merged.typography.body.builtin == "liberation_serif" and merged.typography.body.asset_ids == []
    assert merged.typography.base_size == 12 and str(merged.assets.logo).endswith("0001")


# ── Erscheinungsbild: Grundstil → Brand-Übersteuerung → Block-Übersteuerung ──


def test_appearance_defaults_follow_base_and_layout():
    classic = resolve_appearance(BrandTokens())
    assert classic["session_date"] == {"variant": "line", "radius": 1.5}
    assert classic["table"]["variant"] == "lines"
    rounded = resolve_appearance(BrandTokens.model_validate({"appearance": {"base": "rounded"}, "layout": {"radius": 4, "table_style": "zebra"}}))
    assert rounded["session_date"] == {"variant": "box", "radius": 4}
    assert rounded["table"]["variant"] == "zebra"


def test_appearance_overrides_brand_then_block():
    tokens = BrandTokens.model_validate({"layout": {"radius": 0}, "appearance": {"elements": {"attendance": {"variant": "compact"}, "session_date": {"corners": "rounded"}}}})
    brand = resolve_appearance(tokens)
    assert brand["attendance"]["variant"] == "compact"
    assert brand["session_date"]["radius"] == 3.0  # abgerundet trotz eckigem Grundstil
    node = DataBlockNode(component="protocol_element", appearance={"attendance": {"variant": "table"}, "session_date": {"corners": "square"}})
    block = resolve_appearance(tokens, node.appearance)
    assert block["attendance"]["variant"] == "table"
    assert block["session_date"]["radius"] == 0


def test_appearance_rejects_unknown_values():
    with pytest.raises(ValidationError):
        BrandTokens.model_validate({"appearance": {"elements": {"attendance": {"variant": "pyramid"}}}})
    with pytest.raises(ValidationError):
        BrandTokens.model_validate({"appearance": {"elements": {"unknown": {"variant": "x"}}}})
    # Überschriften gelten global, nicht pro Block
    with pytest.raises(ValidationError):
        DataBlockNode(component="protocol_element", appearance={"heading": {"variant": "bar"}})
    # Leere Übersteuerungen werden nicht gespeichert
    assert BrandTokens.model_validate({"appearance": {"elements": {"form": {}}}}).appearance.elements == {}


def test_template_overrides_style_and_header_footer_without_touching_the_profile():
    """Einfach-Modus: Stil (Design) sowie Kopf- und Fusszeile gelten nur für diese Vorlage."""
    from app.documents.appearance import APPEARANCE_BASES
    from app.documents.brand import apply_overrides
    from app.documents.layout import BrandOverrides

    tokens = BrandTokens.model_validate({"appearance": {"elements": {"attendance": {"variant": "chips"}}}, "layout": {"header_footer": {"footer_text": "Profil"}}})
    merged = apply_overrides(tokens, BrandOverrides(appearance_base="signal", header_show_logo=False, footer_show_pages=False, footer_text="Vorlage"))
    assert merged.appearance.base == "signal"
    assert merged.layout.table_style == APPEARANCE_BASES["signal"]["layout"]["table_style"] and merged.layout.radius == 0
    assert merged.appearance.elements["attendance"].variant == "chips"
    resolved = resolve_appearance(merged)
    assert resolved["todo"]["variant"] == "status" and resolved["attendance"]["variant"] == "chips"
    footer = merged.layout.header_footer
    assert footer.header_show_logo is False and footer.header_show_title is True and footer.footer_show_pages is False and footer.footer_text == "Vorlage"
    # Das Profil selbst bleibt unverändert
    assert tokens.appearance.base == "classic" and tokens.layout.header_footer.footer_text == "Profil"
    with pytest.raises(ValidationError):
        BrandOverrides(appearance_base="neon")


def test_template_header_footer_keeps_only_own_fields_and_follows_the_profile_otherwise():
    """Studio P4 (Entscheid 9.12.2026): nur die in der Vorlage geänderten Felder bleiben fest,
    alle anderen übernehmen spätere Änderungen am Erscheinungsbild (inkl. A4-Fusszeile)."""
    from app.documents.brand import apply_overrides, footer_contact_lines
    from app.documents.layout import BrandOverrides

    overrides = BrandOverrides(header_line=False, footer_fields=["email", "email", "iban"])
    assert overrides.footer_fields == ["email", "iban"]
    before = BrandTokens.model_validate({"layout": {"header_footer": {"footer_contact": False, "header_show_date": True}}})
    after = BrandTokens.model_validate({
        "organization": {"email": "info@verein.example", "iban": "CH00 0000", "phone": "041 000 00 00"},
        "layout": {"header_footer": {"footer_contact": True, "header_show_date": False, "header_line": True}},
    })
    for tokens in (before, after):
        merged = apply_overrides(tokens, overrides).layout.header_footer
        assert merged.header_line is False and merged.footer_fields == ["email", "iban"]
        # Nicht übersteuert: folgt dem Profil
        assert merged.footer_contact == tokens.layout.header_footer.footer_contact
        assert merged.header_show_date == tokens.layout.header_footer.header_show_date
        assert merged.header_visible is True and merged.footer_visible is True
    contact, details = footer_contact_lines(apply_overrides(after, overrides))
    assert contact == "info@verein.example" and details == "CH00 0000"  # Telefon in der Vorlage aus


def test_template_can_hide_header_and_footer_and_switch_the_a4_footer():
    from app.documents.brand import apply_overrides
    from app.documents.brand_service import resolve_brand
    from app.documents.layout import BrandOverrides

    tokens = BrandTokens.model_validate({"organization": {"email": "info@verein.example"}})
    merged = apply_overrides(tokens, BrandOverrides(header_visible=False, footer_contact=True))
    assert merged.layout.header_footer.header_visible is False and merged.layout.header_footer.footer_contact is True

    class _NoDb:
        def get(self, *args, **kwargs):
            return None

        def scalars(self, *args, **kwargs):
            return []

    resolved = resolve_brand(_NoDb(), 1, None, tokens=merged)
    assert resolved.typst["header_visible"] is False and resolved.typst["footer_visible"] is True
    assert resolved.env["footer_contact"] is True
    with pytest.raises(ValidationError):
        BrandOverrides(footer_fields=["fax"])


def test_template_can_center_the_header_logo(monkeypatch):
    """«Logo mittig» (Designer D1, 1.15): die Zeile der Seitenvorlage verliert ihr Logo, main.typ
    setzt es mittig darüber. Ohne Logo bleibt alles aus."""
    from app.documents import brand_service
    from app.documents.brand import apply_overrides
    from app.documents.layout import BrandOverrides

    class _NoDb:
        def get(self, *args, **kwargs):
            return None

        def scalars(self, *args, **kwargs):
            return []

    tokens = BrandTokens.model_validate({})
    assert tokens.layout.header_footer.header_logo_position == "left"
    centered = apply_overrides(tokens, BrandOverrides(header_logo_position="center"))
    assert centered.layout.header_footer.header_logo_position == "center"

    resolved = brand_service.resolve_brand(_NoDb(), 1, None, tokens=centered)
    assert resolved.typst["header_logo_center"] is None and resolved.env["header_show_logo"] is False

    monkeypatch.setattr(brand_service, "_tenant_logo", lambda *args, **kwargs: "assets/logo.png")
    resolved = brand_service.resolve_brand(_NoDb(), 1, None, tokens=centered)
    assert resolved.typst["header_logo_center"] == "assets/logo.png"
    assert resolved.env["header_show_logo"] is False
    left = brand_service.resolve_brand(_NoDb(), 1, None, tokens=tokens)
    assert left.typst["header_logo_center"] is None and left.env["header_show_logo"] is True
    # Logo ganz aus: auch mittig kein Logo
    off = apply_overrides(tokens, BrandOverrides(header_logo_position="center", header_show_logo=False))
    assert brand_service.resolve_brand(_NoDb(), 1, None, tokens=off).typst["header_logo_center"] is None
    with pytest.raises(ValidationError):
        BrandOverrides(header_logo_position="right")


def test_template_can_size_the_header_logo():
    """Logogrösse (Designer D2, 1.15): Übersteuerung der Vorlage, als Faktor an Typst."""
    from app.documents import brand_service
    from app.documents.brand import HEADER_LOGO_SCALE, apply_overrides
    from app.documents.layout import BrandOverrides

    class _NoDb:
        def get(self, *args, **kwargs):
            return None

        def scalars(self, *args, **kwargs):
            return []

    tokens = BrandTokens.model_validate({})
    assert tokens.layout.header_footer.header_logo_size == "medium"
    assert brand_service.resolve_brand(_NoDb(), 1, None, tokens=tokens).typst["header_logo_scale"] == 1
    for size, scale in HEADER_LOGO_SCALE.items():
        sized = apply_overrides(tokens, BrandOverrides(header_logo_size=size))
        assert brand_service.resolve_brand(_NoDb(), 1, None, tokens=sized).typst["header_logo_scale"] == scale
    with pytest.raises(ValidationError):
        BrandOverrides(header_logo_size="huge")
