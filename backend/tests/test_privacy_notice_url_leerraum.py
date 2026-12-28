"""Datenschutz-Link: «nur Leerraum» soll den Link entfernen wie «» (steht so im Schema-Kommentar),
nicht als «   » gespeichert werden."""
from __future__ import annotations

import pytest

from app.api.routes.privacy_settings import PrivacySettingsWrite


@pytest.mark.parametrize("raw", ["", " ", "   ", "\t"])
def test_leerraum_wird_zu_leerem_wert_normalisiert(raw):
    assert PrivacySettingsWrite(privacy_notice_url=raw).privacy_notice_url == ""


def test_https_link_wird_getrimmt():
    assert PrivacySettingsWrite(privacy_notice_url="  https://example.org/p ").privacy_notice_url == "https://example.org/p"
