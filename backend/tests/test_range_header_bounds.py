"""Range-Header mit extrem langer Zahl: kein 500, sondern wie ein unlesbarer Header behandelt.

Ursache: `_RANGE` erlaubt beliebig viele Ziffern, `int()` bricht ab 4300 Ziffern mit ValueError ab
(Python-Grenze), die Route antwortete 500 und schrieb einen Eintrag ins Fehlerprotokoll."""

from __future__ import annotations

import uuid

import pytest

from app.core.storage import MAIN, get_object_store, object_response


class _Req:
    def __init__(self, range_header: str) -> None:
        self.headers = {"range": range_header}


@pytest.mark.parametrize("header", ["bytes=" + "9" * 5000 + "-", "bytes=-" + "9" * 5000, "bytes=0-" + "9" * 5000])
def test_range_mit_riesiger_zahl_ergibt_kein_500(db, header):
    key = f"uploads/r-{uuid.uuid4().hex}.txt"
    get_object_store().put_bytes(db, MAIN, key, b"abcdef")
    response = object_response(_Req(header), MAIN, key, media_type="text/plain")
    assert response.status_code in (200, 206, 416)
