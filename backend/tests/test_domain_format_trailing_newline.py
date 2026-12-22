"""Domain-Format: ein angehängter Zeilenumbruch darf nicht als gültiger Hostname durchgehen
(``$`` in Python-Regex passt vor einem abschliessenden «\\n»)."""
import pytest

from app.services.domain_verification_service import is_valid_domain_format, normalize_domain


@pytest.mark.parametrize("raw", ["evil.example.ch\n.", "evil.example.ch\r\n."])
def test_trailing_newline_is_not_a_valid_domain(raw):
    assert not is_valid_domain_format(normalize_domain(raw))


def test_plain_domain_stays_valid():
    assert is_valid_domain_format(normalize_domain("  Verein.Example.CH. "))
