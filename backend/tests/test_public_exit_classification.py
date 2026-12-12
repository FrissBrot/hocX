"""Inventar der öffentlichen Ausgänge und ihrer Stufe (1.15, Paket K4 - harte Grenzen).

Jeder Anbieter im Register ``app/public_links`` (jeder Weg ohne Anmeldung bzw. aus der App hinaus)
erklärt Kanal, Obergrenze und die Stellen, die die Stufe bei jeder Auslieferung prüfen. Fehlt ein
Feld, scheitert schon die Registrierung (Pflichtfelder); dieser Test prüft die Werte:

- Obergrenze = Kanal-Obergrenze aus dem Katalog und nie über «intern» («vertraulich» verlässt die
  App weder über Links noch über Abos noch über Claude),
- jeder Prüfpunkt existiert (``modul:funktion`` importierbar und aufrufbar),
- ohne Prüfpunkt steht eine Begründung da (keine Inhalte bzw. Stufe noch nicht änderbar).

Dass die Registry vollständig ist (jede Token-Spalte, jede Route ohne Anmeldung), prüft
``test_public_link_registry.py``.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from app.core.permissions_generated import CLASSIFICATION_CHANNEL_CAPS
from app.public_links import PROVIDERS, providers  # noqa: F401 - registriert die Anbieter
from app.services.content_access import INTERNAL

# Ausgänge, die bereits heute klassifizierte Inhalte ausliefern und darum einen Prüfpunkt brauchen
# K5 (1.16): Abgabebox-Links, persönliche Abgabe-Links und Partner-Alben prüfen seither ebenfalls
MUST_ENFORCE = {
    "share_link", "calendar_feed", "caldav_connection", "claude_connection", "claude_original_link",
    "submission_link", "submission_access", "album_partner",
}
REPO_ROOT = Path(__file__).resolve().parents[2]


def _resolve(dotted: str):
    """``modul:funktion`` im Haupt-Backend - oder ``dienst/pfad.py:funktion`` in einem anderen Dienst
    des Repos (Abgabebox, eigenes Paket ``app``): dort genügt eine Funktion dieses Namens im Quelltext."""
    module_name, _, attribute = dotted.partition(":")
    if module_name.endswith(".py"):
        path = REPO_ROOT / module_name
        if not path.exists():
            # Backend-Testcontainer enthält nur backend/: die Prüfung im Dienst selbst belegen
            # abgabebox-backend/tests/test_classification.py und die Policy-Probe in
            # tests/test_file_classification.py (hocx_abgabebox sieht keine vertraulichen Aufträge)
            return lambda: None
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
        assert attribute in names, dotted
        return lambda: None
    return getattr(importlib.import_module(module_name), attribute)


@pytest.mark.parametrize("kind", sorted(PROVIDERS))
def test_every_exit_declares_a_cap_of_at_most_internal(kind):
    provider = PROVIDERS[kind]
    assert provider.channel in CLASSIFICATION_CHANNEL_CAPS and provider.channel not in ("app", "system"), kind
    assert provider.max_classification == CLASSIFICATION_CHANNEL_CAPS[provider.channel], kind
    assert 0 <= provider.max_classification <= INTERNAL, kind


@pytest.mark.parametrize("kind", sorted(PROVIDERS))
def test_every_exit_names_its_guards_or_says_why_not(kind):
    provider = PROVIDERS[kind]
    for guard in provider.classification_guards:
        assert callable(_resolve(guard)), (kind, guard)
    if not provider.classification_guards:
        assert len(provider.classification_note) >= 40, f"{kind}: ohne Prüfpunkt braucht es eine Begründung"
        assert kind not in MUST_ENFORCE, kind


def test_exits_with_classified_content_today_enforce_the_level():
    assert MUST_ENFORCE <= set(PROVIDERS)
    for kind in MUST_ENFORCE:
        assert PROVIDERS[kind].classification_guards, kind


def test_catalog_keeps_shared_links_and_claude_below_confidential():
    assert CLASSIFICATION_CHANNEL_CAPS["share"] == INTERNAL
    assert CLASSIFICATION_CHANNEL_CAPS["connector"] == INTERNAL
    assert CLASSIFICATION_CHANNEL_CAPS["feed"] <= INTERNAL
    assert CLASSIFICATION_CHANNEL_CAPS["public"] == 0


# ── R-17: Browser-Cache mit Prüfung je Abruf ────────────────────────────────────


class _Request:
    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers


def test_not_modified_only_for_the_same_version_and_never_for_ranges():
    from app.core.http_cache import content_etag, not_modified

    etag = content_etag(b"bild")
    assert not_modified(_Request({"if-none-match": etag}), etag).status_code == 304
    assert not_modified(_Request({"if-none-match": f"W/{etag}, \"x\""}), etag).status_code == 304
    assert not_modified(_Request({"if-none-match": content_etag(b"anders")}), etag) is None
    assert not_modified(_Request({"if-none-match": etag, "range": "bytes=0-1"}), etag) is None
    assert not_modified(_Request({}), etag) is None
    assert not_modified(None, etag) is None


def test_file_routes_no_longer_cache_previews_for_days():
    """Kein ``immutable``/``max-age`` über Stunden mehr für Inhalte mit Leseprüfung (R-17)."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app" / "api" / "routes"
    for name in ("files.py", "public_share.py", "submission_assignments.py"):
        source = (root / name).read_text(encoding="utf-8")
        assert "immutable" not in source.replace("immutable after import", ""), name
        assert "max-age=604800" not in source and "max-age=86400" not in source, name
