"""Härtungen aus den CodeQL-Funden (1.12.1, G-05): TLS-Untergrenze im Domain-Healthcheck und
E-Mail-Prüfung ohne polynomielles Backtracking in den Mail-Einstellungen."""

from __future__ import annotations

import ssl
import time

import pytest

from app.services import domain_health_check_service
from app.services.notification_settings_service import _EMAIL_PATTERN


def test_domain_health_tls_context_requires_tls12():
    context = domain_health_check_service._tls_context()
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("info@example.org", True),
        ("vor.name+tag@mail.example.co.uk", True),
        ("a@b", False),
        ("a@b..c", False),
        ("a@.example.org", False),
        ("a@example.org.", False),
        ("a b@example.org", False),
        ("<a@example.org>", False),
    ],
)
def test_email_pattern(value: str, valid: bool):
    assert bool(_EMAIL_PATTERN.match(value)) is valid


def test_email_pattern_linear_on_hostile_input():
    hostile = "!@" + "!." * 5000 + "@"
    started = time.perf_counter()
    assert _EMAIL_PATTERN.match(hostile) is None
    assert time.perf_counter() - started < 0.05
