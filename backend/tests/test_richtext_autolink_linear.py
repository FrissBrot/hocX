"""Autolink darf nicht quadratisch laufen.

`\\b[A-Za-z0-9._%+-]+@…` suchte ab jedem «a.»-Wortanfang bis zum Ende der Zeichenfolge nach einem «@»
(100 000 Zeichen «a.a.a.…» = rund 15 s, 200 000 = rund 60 s, der Regex hält dabei die GIL), und
`_trim_link` zählte Klammern bei jedem abgeschnittenen Zeichen neu. Ein Protokolltext aus solchen
Folgen legte so den PDF-Export (und den Server) lahm."""
from __future__ import annotations

import time

import pytest

from app.documents.richtext import find_links, markdown_to_rich

LIMIT_SECONDS = 2.0


@pytest.mark.parametrize("text", [
    "a." * 100_000,
    "a-" * 100_000,
    "x@" + "a." * 100_000,
    "http://a" + ")" * 200_000,
    "http://a" + "." * 200_000,
    "www." + "a)" * 100_000,
])
def test_find_links_is_linear(text):
    started = time.perf_counter()
    find_links(text)
    assert time.perf_counter() - started < LIMIT_SECONDS


def test_markdown_with_long_dotted_text_is_fast():
    started = time.perf_counter()
    markdown_to_rich("a." * 100_000)
    assert time.perf_counter() - started < LIMIT_SECONDS


@pytest.mark.parametrize("text,expected", [
    ("Mail an max.muster@beispiel.ch.", ["mailto:max.muster@beispiel.ch"]),
    ("siehe https://de.wikipedia.org/wiki/Foo_(Bar).", ["https://de.wikipedia.org/wiki/Foo_(Bar)"]),
    ("(https://example.org/x)", ["https://example.org/x"]),
    ("www.beispiel.ch, weiter", ["https://www.beispiel.ch"]),
    ("a@b" + ".c" * 3 + ".ch", ["mailto:a@b.c.c.c.ch"]),
])
def test_find_links_keeps_behaviour(text, expected):
    assert [href for _start, _end, href in find_links(text)] == expected
