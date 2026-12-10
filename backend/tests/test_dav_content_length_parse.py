"""WebDAV-Server des Vereins mit unlesbarem Content-Length («²», über 4300 Ziffern): kein ValueError.

`str.isdigit()` lässt «²» zu, `int()` wirft dann (und ab 4300 Ziffern ebenfalls); http.client reicht
den rohen Header-Wert durch. Der Wert wird wie ein fehlender Header behandelt (Grösse am Strom gemessen)."""

from __future__ import annotations

import pytest

from app.services.cloud_import import dav_http
from app.services.cloud_import.fake_http import FakeResponse
from tests.test_cloud_import_webdav import _fake_client, _multistatus

BAD = ["²", "9" * 5000]


@pytest.mark.parametrize("value", BAD)
def test_propfind_mit_unlesbarem_content_length(value):
    client, _ = _fake_client(lambda r: FakeResponse(207, {"Content-Length": value}, _multistatus(("/dav/", True))))
    client.propfind("", depth=0)


@pytest.mark.parametrize("value", BAD)
def test_download_mit_unlesbarem_content_length(value, tmp_path):
    client, _ = _fake_client(lambda r: FakeResponse(200, {"Content-Length": value}, b"abc"))
    client.download("a.bin", tmp_path / "a", 1000)
    assert (tmp_path / "a").read_bytes() == b"abc"


@pytest.mark.parametrize("value", BAD + [None])
def test_parse_int_wirft_nie(value):
    assert dav_http._parse_int(value) is None
