"""Video-Rate-Limit im Freigabe-Link: grosse oder offene Ranges zählen als Start (Security-Review 1.10)."""
from __future__ import annotations

import pytest

from app.api.routes.public_share import VIDEO_FOLLOW_RANGE_MAX_BYTES, counts_as_video_start


@pytest.mark.parametrize("header", [None, "", "bytes=0-", "bytes=1-", "bytes=5000-", "bytes=0-1073741823", "bytes=-500", "bytes=0-1,5-9", "items=0-1"])
def test_whole_open_or_large_ranges_count_as_start(header):
    assert counts_as_video_start(header)


@pytest.mark.parametrize("header", ["bytes=0-1", "bytes=1048576-2097151", f"bytes=0-{VIDEO_FOLLOW_RANGE_MAX_BYTES - 1}"])
def test_small_follow_up_ranges_do_not(header):
    assert not counts_as_video_start(header)
