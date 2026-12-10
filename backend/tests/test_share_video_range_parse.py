"""Öffentlicher Videolink: ein unlesbarer Range-Header zählt als Videostart, statt 500 zu ergeben.

`str.isdigit()` lässt «²» und Co. zu (int() wirft), ab 4300 Ziffern wirft int() ebenfalls."""

from __future__ import annotations

import pytest

from app.api.routes.public_share import counts_as_video_start


@pytest.mark.parametrize("header", ["bytes=²-5", "bytes=0-³", "bytes=" + "9" * 5000 + "-" + "9" * 5000, "bytes=0-" + "9" * 5000])
def test_unlesbare_range_zaehlt_als_start(header):
    assert counts_as_video_start(header) is True


def test_kleine_folge_range_zaehlt_nicht():
    assert counts_as_video_start("bytes=100-199") is False
