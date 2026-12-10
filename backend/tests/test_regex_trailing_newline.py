"""Regex-Prüfungen mit `$` lassen ein angehängtes «\\n» durch (re.match). Eingaben der Organisation
bzw. des Plattform-Admins dürfen keinen Zeilenumbruch enthalten."""
import pytest
from pydantic import ValidationError

from app.schemas.tag_config import TagConfigEntry
from app.services import storage_profile_service


def test_tag_color_with_trailing_newline_is_rejected():
    with pytest.raises(ValidationError):
        TagConfigEntry(color="#aabbcc\n")
    assert TagConfigEntry(color="#aabbcc").color == "#aabbcc"


def test_bucket_name_with_trailing_newline_is_rejected():
    with pytest.raises(storage_profile_service.StorageProfileError):
        storage_profile_service._validate_bucket("hocx-bucket\n", field="bucket")
    assert storage_profile_service._validate_bucket("hocx-bucket", field="bucket") == "hocx-bucket"
