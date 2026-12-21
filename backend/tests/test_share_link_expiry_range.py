"""Nachtlauf 2026-12-21 (dateien-fotos/fehlerbehandlung): ein Ablaufdatum ausserhalb des
Datenbankbereichs (Jahr > 9999 bzw. < 1 nach Umrechnung in UTC) scheiterte erst beim INSERT
(DataError, 500 plus Fehlerprotokoll) statt als Eingabefehler (422)."""
import pytest
from pydantic import ValidationError

from app.schemas.files import ShareLinkCreate, ShareLinkExpiryUpdate


@pytest.mark.parametrize("value", ["9999-12-31T23:59:59-12:00", "0001-01-01T00:00:00+14:00", "9999-12-31", "1999-12-31T00:00:00Z", "2201-01-01T00:00:00Z"])
def test_extreme_expiry_is_an_input_error(value):
    with pytest.raises(ValidationError):
        ShareLinkCreate(name="X", expires_at=value)
    with pytest.raises(ValidationError):
        ShareLinkExpiryUpdate(expires_at=value)


def test_normal_expiry_is_accepted():
    assert ShareLinkCreate(name="X", expires_at="2031-05-01").expires_at.year == 2031
    assert ShareLinkExpiryUpdate(expires_at=None).expires_at is None
    assert ShareLinkExpiryUpdate(expires_at="2031-05-01T10:00:00Z").expires_at.year == 2031
