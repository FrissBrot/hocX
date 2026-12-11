"""Vorgemerkte Freigaben (release_safely) gehen nicht verloren: eine ID, die erst während einer
laufenden Änderung vorgemerkt wird, bleibt vorgemerkt, bis sie wirklich gespeichert entfernt ist."""
from app.upload_registry import UploadRegistry


def test_pending_id_added_meanwhile_is_kept(tmp_path, monkeypatch):
    registry = UploadRegistry(tmp_path, max_age_seconds=60)
    first = registry.register("a", per_source_max=None)
    late = registry.register("b", per_source_max=None)
    original_save = UploadRegistry._save

    def save_and_mark_late(self, entries):
        # Ein anderer Thread merkt während dieser Änderung eine Freigabe vor
        self._pending_release.add(late)
        original_save(self, entries)

    monkeypatch.setattr(UploadRegistry, "_save", save_and_mark_late)
    registry.release(first)
    monkeypatch.setattr(UploadRegistry, "_save", original_save)

    assert late in registry._pending_release
    registry.release("unbekannt")
    assert registry._pending_release == set()
    assert registry.active_entries() == 0


def test_failed_write_keeps_the_id_for_the_next_change(tmp_path, monkeypatch):
    registry = UploadRegistry(tmp_path, max_age_seconds=60)
    entry = registry.register("a", per_source_max=None)
    original_save = UploadRegistry._save

    def broken(self, entries):
        raise OSError("voll")

    monkeypatch.setattr(UploadRegistry, "_save", broken)
    try:
        registry.release_safely(entry)
    except OSError:
        pass
    monkeypatch.setattr(UploadRegistry, "_save", original_save)
    assert entry in registry._pending_release
    assert registry.register("c", per_source_max=None) is not None
    assert entry not in registry._pending_release
    assert registry.active_entries() == 1  # nur «c»
