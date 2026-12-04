"""Mitgelieferte Schriften der Dokument-Engine (Dateien und Lizenzen in ``fonts/``, Quellen und
Prüfsummen in ``fonts/README.md``). Einzige Liste im Backend; das Frontend spiegelt sie in
``frontend/lib/documents/builtin-fonts.ts`` (ein Test vergleicht beide über den Studio-Katalog).

Schlüssel → (Familienname, Dateipräfix, Schnitte). Typst findet die Dateien über ``fonts/``
(renderer.FONTS_DIR), die Arbeitsfläche lädt sie über ``/api/document-studio/fonts/<datei>``.
"""
from __future__ import annotations

from typing import Literal, NamedTuple, get_args


class BuiltinFont(NamedTuple):
    family: str
    prefix: str
    variants: tuple[str, ...] = ("Regular", "Bold", "Italic", "BoldItalic")


BuiltinFontKey = Literal[
    "inter", "liberation_sans", "liberation_serif", "noto_sans",
    "source_sans_3", "source_serif_4", "lato", "merriweather", "montserrat",
    "open_sans", "ibm_plex_sans", "ibm_plex_serif", "roboto_slab", "work_sans",
]

BUILTIN_FONT_FILES: dict[str, BuiltinFont] = {
    "inter": BuiltinFont("Inter", "Inter"),
    "liberation_sans": BuiltinFont("Liberation Sans", "LiberationSans"),
    "liberation_serif": BuiltinFont("Liberation Serif", "LiberationSerif"),
    "noto_sans": BuiltinFont("Noto Sans", "NotoSans"),
    # 1.13: zusätzliche freie Schriften (SIL OFL 1.1, Roboto Slab Apache 2.0)
    "source_sans_3": BuiltinFont("Source Sans 3", "SourceSans3"),
    "source_serif_4": BuiltinFont("Source Serif 4", "SourceSerif4"),
    "lato": BuiltinFont("Lato", "Lato"),
    "merriweather": BuiltinFont("Merriweather", "Merriweather"),
    "montserrat": BuiltinFont("Montserrat", "Montserrat"),
    "open_sans": BuiltinFont("Open Sans", "OpenSans"),
    "ibm_plex_sans": BuiltinFont("IBM Plex Sans", "IBMPlexSans"),
    "ibm_plex_serif": BuiltinFont("IBM Plex Serif", "IBMPlexSerif"),
    "roboto_slab": BuiltinFont("Roboto Slab", "RobotoSlab", ("Regular", "Bold")),
    "work_sans": BuiltinFont("Work Sans", "WorkSans"),
}

assert set(get_args(BuiltinFontKey)) == set(BUILTIN_FONT_FILES)

# Schlüssel → Familienname (wie bisher brand.BUILTIN_FONTS)
BUILTIN_FONTS: dict[str, str] = {key: font.family for key, font in BUILTIN_FONT_FILES.items()}


def builtin_font_file_names() -> set[str]:
    """Dateinamen, die ``/api/document-studio/fonts/<datei>`` ausliefern darf."""
    return {f"{font.prefix}-{variant}.ttf" for font in BUILTIN_FONT_FILES.values() for variant in font.variants}
