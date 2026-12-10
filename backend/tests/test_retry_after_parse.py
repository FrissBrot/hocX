"""Retry-After kommt vom (bei WebDAV vom Verein gewählten) Server: jeder Wert ergibt eine Zahl, nie eine Ausnahme."""

from __future__ import annotations

import pytest

from app.services.cloud_import.http import RETRY_AFTER_DEFAULT, RETRY_AFTER_MAX, parse_retry_after


@pytest.mark.parametrize("value", ["²", "³", "9" * 5000, "Fri, 31 Dec 9999 23:59:59 GMT", "Mon, 01 Jan 0001 00:00:00 GMT"])
def test_retry_after_wirft_nie(value):
    result = parse_retry_after(value, now=1_700_000_000.0)
    assert 1 <= result <= RETRY_AFTER_MAX


def test_retry_after_gueltige_werte():
    assert parse_retry_after("30") == 30
    assert parse_retry_after(None) == RETRY_AFTER_DEFAULT
