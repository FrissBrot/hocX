"""E-Mail-Schwärzung in linearer Zeit.

`[\\w.+-]+@…` ohne Anker suchte ab jeder Position bis zum Textende nach dem «@»: 100 000 Zeichen
brauchten 30-70 s (die GIL gehalten). Betroffen: Fehlerprotokoll (`redact`, auf dem vollen
Ausnahmetext vor dem Kürzen) und Selbstauskunft (`personal._redact`, Sätze aus Protokolltexten)."""
from __future__ import annotations

import re
import time

import pytest

from app.core.error_log import redact
from app.services.data_export import personal

LIMIT_SECONDS = 2.0
LONG_TEXTS = ["a." * 50_000, "5" * 100_000, "x" * 100_000]


@pytest.mark.parametrize("text", LONG_TEXTS)
def test_error_log_redact_is_linear(text):
    started = time.perf_counter()
    redact(text)
    assert time.perf_counter() - started < LIMIT_SECONDS


@pytest.mark.parametrize("text", LONG_TEXTS)
def test_personal_redact_is_linear(text):
    started = time.perf_counter()
    personal._redact("Anna Muster " + text, re.compile("Anna Muster"), None)
    assert time.perf_counter() - started < LIMIT_SECONDS


def test_email_is_still_redacted():
    assert redact("Fehler bei max.muster@beispiel.ch.") == "Fehler bei <email>."
    assert "max.muster@beispiel.ch" not in personal._redact("Anna Muster schrieb an max.muster@beispiel.ch", re.compile("Anna Muster"), None)
