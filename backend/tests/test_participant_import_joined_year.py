"""Import: zweistellige Jahreszahl im Eintrittsdatum («15.03.65») meint 1965, nicht 2065."""
from __future__ import annotations

from datetime import date

import pytest

from app.services.participant_service import _parse_joined_at


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("15.03.65", date(1965, 3, 15)),
        ("01.01.99", date(1999, 1, 1)),
        ("15.03.12", date(2012, 3, 15)),
        ("15.03.1965", date(1965, 3, 15)),
    ],
)
def test_two_digit_year_is_not_in_the_future(raw, expected):
    assert _parse_joined_at(raw) == expected
