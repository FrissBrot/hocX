"""Security-Audit 2026-11-28, M21/F-04: der Foto-Worker bekommt einen Nur-Lese-Schlüssel.

storage_active_config('photo-worker') liefert readonly_*, sobald gesetzt (Migration 0381), sonst wie
bisher den Hauptschlüssel. Backend und Abgabebox bleiben unverändert.
"""
from sqlalchemy import text

from app.core.config import settings
from app.models import StorageProfile, StorageState
from app.services import storage_profile_service


def _active_profile(db) -> StorageProfile:
    state = db.get(StorageState, 1)
    return db.get(StorageProfile, state.active_profile_id)


def _keys(db, service: str) -> tuple[str, str]:
    row = db.execute(text("SELECT access_key_enc, secret_key_enc FROM storage_active_config(:s)"), {"s": service}).one()
    return row.access_key_enc, row.secret_key_enc


def test_photo_worker_gets_read_only_key_when_configured(db):
    profile = _active_profile(db)
    main = (profile.access_key_enc, profile.secret_key_enc)
    profile.readonly_access_key_enc, profile.readonly_secret_key_enc = "ro-access-enc", "ro-secret-enc"
    db.flush()
    assert _keys(db, "photo-worker") == ("ro-access-enc", "ro-secret-enc")
    assert _keys(db, "backend") == main


def test_photo_worker_falls_back_to_main_key_without_read_only_key(db):
    profile = _active_profile(db)
    profile.readonly_access_key_enc = profile.readonly_secret_key_enc = None
    db.flush()
    assert _keys(db, "photo-worker") == (profile.access_key_enc, profile.secret_key_enc)


def test_builtin_profile_takes_the_read_only_key_from_the_environment(monkeypatch):
    monkeypatch.setattr(settings, "local_s3_photo_worker_access_key", "GK-photo")
    monkeypatch.setattr(settings, "local_s3_photo_worker_secret_key", "photo-secret")
    columns = dict(storage_profile_service._local_credentials())
    assert columns["readonly_access_key_enc"] == "GK-photo"
    assert columns["readonly_secret_key_enc"] == "photo-secret"


def test_admin_profile_credentials_accept_read_only_pair(db):
    profile = StorageProfile(name="ro-test", provider="s3_compatible", bucket="b", prefix="p", addressing_style="path")
    assert storage_profile_service._apply_credentials(profile, {"readonly_access_key": "GKro", "readonly_secret_key": "sec"})
    assert profile.readonly_access_key_enc and profile.readonly_secret_key_enc
    assert storage_profile_service._apply_credentials(profile, {"readonly_access_key": "", "readonly_secret_key": ""})
    assert profile.readonly_access_key_enc is None and profile.readonly_secret_key_enc is None


def test_update_rejects_half_a_read_only_pair(db):
    import pytest

    profile = _active_profile(db)
    profile.readonly_access_key_enc = profile.readonly_secret_key_enc = None
    db.flush()
    with pytest.raises(storage_profile_service.StorageProfileError, match="Nur-Lese"):
        storage_profile_service.update_profile(db, profile, {"readonly_access_key": "GKonly"}, actor_email="test@example.com")
