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


def test_backup_target_values_with_trailing_newline_are_rejected(tmp_path):
    from app.backup.config import BackupConfigError
    from tests.backup_support import local_config

    local_config(tmp_path, repository_url_override=None, host="backup.example.test", user="u").validate(require_secrets=False)
    for overrides in (
        {"repository_url_override": None, "host": "backup.example.test\n", "user": "u"},
        {"repository_url_override": None, "host": "backup.example.test", "user": "u\n"},
        {"repository_url_override": None, "host": "backup.example.test", "user": "u", "repository_path": "repo\n"},
        {"compression": "lz4\n"},
    ):
        with pytest.raises(BackupConfigError):
            local_config(tmp_path, **overrides).validate(require_secrets=False)


def test_notification_patterns_reject_trailing_newline():
    from app.services import notification_settings_service as service

    assert service._EMAIL_PATTERN.fullmatch("absender@example.test")
    assert not service._EMAIL_PATTERN.fullmatch("absender@example.test\n")
    assert not service._HOST_PATTERN.fullmatch("smtp.example.test\n")
    assert not service._TOPIC_PATTERN.fullmatch("hocx-alarm\n")
