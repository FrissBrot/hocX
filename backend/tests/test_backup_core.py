"""Unit-Tests der Backup-Kernbibliothek: Manifest, Tar-Stream, Retention, Konfiguration."""

from __future__ import annotations

import io
import tarfile
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.backup.config import BackupConfigError
from app.backup.manifest import (
    ManifestEntry,
    ManifestError,
    ManifestWriter,
    parse_metadata,
    parse_rp_name,
    pool_archive_name,
    pool_path,
    read_manifest,
    rp_archive_name,
    sha_from_pool_path,
)
from app.backup.retention import RestorePoint, RetentionPolicy, select_retained
from app.backup.tarstream import ContentMismatch, TarStreamWriter
from tests.backup_support import local_config

SHA_A = "a" * 64
SHA_B = "b" * 64


def _pool() -> str:
    return pool_archive_name(uuid.uuid4(), 0)


def test_manifest_roundtrip_and_hash(tmp_path):
    backup_id = uuid.uuid4()
    path = tmp_path / "m.jsonl.gz"
    writer = ManifestWriter(path, backup_id=backup_id, generation=3)
    pool = _pool()
    writer.add(ManifestEntry("main", "uploads/tenant-1/a.jpg", 10, SHA_A, 1, pool))
    writer.add(ManifestEntry("abgabebox", "tenant-1/x/b.pdf", 0, SHA_B, 2, pool))
    sha = writer.close()
    import hashlib

    assert sha == hashlib.sha256(path.read_bytes()).hexdigest()
    with path.open("rb") as handle:
        header, entries = read_manifest(handle)
        items = list(entries)
    assert header["backup_id"] == str(backup_id) and header["generation"] == 3
    assert [e.key for e in items] == ["uploads/tenant-1/a.jpg", "tenant-1/x/b.pdf"]
    assert writer.count == 2 and writer.total_bytes == 10


@pytest.mark.parametrize("data", [
    {"ns": "main", "key": "../etc/passwd", "size": 1, "sha256": SHA_A, "version": 1, "pool": "hocx-pool-" + "0" * 32 + "-0000"},
    {"ns": "other", "key": "a", "size": 1, "sha256": SHA_A, "version": 1, "pool": "hocx-pool-" + "0" * 32 + "-0000"},
    {"ns": "main", "key": "a", "size": -1, "sha256": SHA_A, "version": 1, "pool": "hocx-pool-" + "0" * 32 + "-0000"},
    {"ns": "main", "key": "a", "size": 1, "sha256": "zz", "version": 1, "pool": "hocx-pool-" + "0" * 32 + "-0000"},
    {"ns": "main", "key": "a", "size": 1, "sha256": SHA_A, "version": 1, "pool": "../../x"},
])
def test_manifest_rejects_untrusted_entries(data):
    with pytest.raises(ManifestError):
        ManifestEntry.parse(data)


def test_manifest_rejects_duplicate_keys(tmp_path):
    path = tmp_path / "m.jsonl.gz"
    writer = ManifestWriter(path, backup_id=uuid.uuid4(), generation=1)
    pool = _pool()
    writer.add(ManifestEntry("main", "a/b", 1, SHA_A, 1, pool))
    writer.add(ManifestEntry("main", "a/b", 1, SHA_B, 2, pool))
    writer.close()
    with path.open("rb") as handle:
        _, entries = read_manifest(handle)
        with pytest.raises(ManifestError):
            list(entries)


def test_archive_names_and_pool_paths():
    backup_id = uuid.uuid4()
    when = datetime(2026, 10, 15, 6, 15, 3, tzinfo=UTC)
    name = rp_archive_name(when, backup_id)
    assert parse_rp_name(name) == (when, backup_id, False)
    assert parse_rp_name(name + ".invalid")[2] is True
    assert parse_rp_name("hocx-rp-evil") is None
    assert pool_path(SHA_A) == f"pool/aa/{SHA_A}"
    assert sha_from_pool_path(pool_path(SHA_A)) == SHA_A
    assert sha_from_pool_path(f"pool/bb/{SHA_A}") is None
    with pytest.raises(ManifestError):
        pool_path("../x")


def test_metadata_validation():
    with pytest.raises(ManifestError):
        parse_metadata(b'{"format": "something-else"}')
    with pytest.raises(ManifestError):
        parse_metadata(b'{"format": "hocx-backup", "format_version": 1}')


def test_tar_stream_is_readable_and_verifies(tmp_path):
    buffer = io.BytesIO()
    writer = TarStreamWriter(buffer)
    import hashlib

    data = b"x" * 1000
    writer.add_chunks("pool/aa/one", len(data), [data[:300], data[300:]], expected_sha256=hashlib.sha256(data).hexdigest())
    writer.add_bytes("hocx-backup.json", b"{}")
    writer.close()
    buffer.seek(0)
    with tarfile.open(fileobj=buffer, mode="r|") as tar:
        names = [(m.name, m.size) for m in tar]
    assert names == [("pool/aa/one", 1000), ("hocx-backup.json", 2)]


@pytest.mark.parametrize("chunks,reason", [([b"abc"], "size_smaller"), ([b"abcdefgh"], "size_larger")])
def test_tar_stream_detects_size_mismatch(chunks, reason):
    with pytest.raises(ContentMismatch) as info:
        TarStreamWriter(io.BytesIO()).add_chunks("x", 5, chunks)
    assert info.value.reason == reason


def test_tar_stream_detects_hash_mismatch():
    with pytest.raises(ContentMismatch) as info:
        TarStreamWriter(io.BytesIO()).add_chunks("x", 3, [b"abc"], expected_sha256="0" * 64)
    assert info.value.reason == "sha256"


# --- Retention --------------------------------------------------------------------------------


def _six_hourly(now: datetime, days: int) -> list[RestorePoint]:
    points = []
    at = now
    while at > now - timedelta(days=days):
        points.append(RestorePoint(at.isoformat(), at, "completed"))
        at -= timedelta(hours=6)
    return points


def test_retention_default_policy_keeps_expected_points():
    now = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)
    points = _six_hourly(now, 500)
    kept = select_retained(points, RetentionPolicy(), now)
    within = [p for p in points if p.at >= now - timedelta(days=14)]
    assert all(p.id in kept for p in within)  # alle 6-stündlichen der letzten 14 Tage
    weekly = {p.id for p in points if "weekly" in kept.get(p.id, [])}
    monthly = {p.id for p in points if "monthly" in kept.get(p.id, [])}
    daily = {p.id for p in points if "daily" in kept.get(p.id, [])}
    assert len(daily) == 14 and len(weekly) == 8 and len(monthly) == 12
    oldest_kept = min(p.at for p in points if p.id in kept)
    assert oldest_kept > now - timedelta(days=370)
    assert len(kept) < len(within) + 8 + 12 + 1


def test_retention_always_keeps_protected_and_latest_and_ignores_partial_for_periods():
    now = datetime(2026, 10, 15, tzinfo=UTC)
    old_protected = RestorePoint("rescue", now - timedelta(days=900), "completed", protected=True)
    old_partial = RestorePoint("partial", now - timedelta(days=70), "partial")
    latest = RestorePoint("latest", now - timedelta(days=60), "completed")
    kept = select_retained([old_protected, old_partial, latest], RetentionPolicy(keep_within_days=14, keep_daily=0, keep_weekly=0, keep_monthly=0), now)
    assert "rescue" in kept and "latest" in kept and "partial" not in kept


@pytest.mark.parametrize("keep_within_days", [0, 14])
def test_retention_never_removes_the_newest_usable_point_when_all_are_partial(keep_within_days):
    """BORG-001: gelingt jede Sicherung nur teilweise (z. B. ein dauerhaft fehlendes Objekt),
    darf die Retention trotzdem nie alle Punkte entfernen - auch nicht mit keep_within_days=0
    oder wenn der jüngste Punkt älter als das keep_within-Fenster ist."""
    now = datetime(2026, 10, 15, tzinfo=UTC)
    policy = RetentionPolicy(keep_within_days, 14, 8, 12)
    fresh = select_retained([RestorePoint("a", now - timedelta(hours=1), "partial")], policy, now)
    assert "a" in fresh
    old = [RestorePoint(f"p{i}", now - timedelta(days=30 + i), "partial") for i in range(10)]
    kept = select_retained(old, policy, now)
    assert set(kept) == {"p0"} and kept["p0"] == ["latest_usable"]


def test_retention_keeps_newest_partial_in_addition_to_newest_complete():
    now = datetime(2026, 10, 15, tzinfo=UTC)
    complete = RestorePoint("complete", now - timedelta(days=40), "completed")
    partial = RestorePoint("partial", now - timedelta(days=20), "partial")
    kept = select_retained([complete, partial], RetentionPolicy(0, 0, 0, 0), now)
    assert set(kept) == {"complete", "partial"}


def test_retention_rules_are_a_union():
    now = datetime(2026, 10, 15, tzinfo=UTC)
    points = _six_hourly(now, 100)
    only_daily = select_retained(points, RetentionPolicy(0, 14, 0, 0), now)
    only_monthly = select_retained(points, RetentionPolicy(0, 0, 0, 12), now)
    both = select_retained(points, RetentionPolicy(0, 14, 0, 12), now)
    assert set(both) == set(only_daily) | set(only_monthly)


def test_config_validation(tmp_path):
    config = local_config(tmp_path)
    config.validate()
    with pytest.raises(BackupConfigError):
        local_config(tmp_path, repository_url_override=None, host="evil host", user="u").validate(require_secrets=False)
    with pytest.raises(BackupConfigError):
        local_config(tmp_path, compression="zstd; rm -rf /").validate(require_secrets=False)
    remote = local_config(tmp_path, repository_url_override=None, host="u1.your-storagebox.de", user="u1", repository_path="hocx",
                          ssh_key_file=tmp_path / "missing")
    assert remote.repository_url == "ssh://u1@u1.your-storagebox.de:23/./hocx"
    with pytest.raises(BackupConfigError):
        remote.validate()
    assert "passphrase" not in str(remote.public_summary()).lower().replace("passphrase_configured", "")


# --- Schutz läuft ab (Datenschutz-Audit 2026-11-28, DEL-02) --------------------------------------


def test_protection_has_a_default_deadline_per_trigger():
    from app.backup.retention import PROTECT_MAX_DAYS, default_protected_until, protection_deadline

    start = datetime(2026, 11, 28, 12, tzinfo=UTC)
    assert default_protected_until("pre_deploy", start) == start + timedelta(days=30)
    assert default_protected_until("pre_restore", start) == start + timedelta(days=90)
    assert default_protected_until("cli", start) == default_protected_until(None, start) == start + timedelta(days=90)
    # Gewähltes Datum (ISO aus den Auftragsoptionen) gilt; Unbrauchbares fällt auf die Standardfrist zurück.
    chosen = start + timedelta(days=200)
    assert protection_deadline(chosen.isoformat(), "manual", start) == chosen
    assert protection_deadline("kein-datum", "pre_deploy", start) == start + timedelta(days=30)
    assert protection_deadline("2027-01-01T00:00:00", "pre_deploy", start) == start + timedelta(days=30)  # ohne Zeitzone
    assert protection_deadline((start + timedelta(days=9999)).isoformat(), "manual", start) == start + timedelta(days=PROTECT_MAX_DAYS)


def test_expired_protection_falls_back_to_the_normal_retention():
    from app.backup.retention import is_protected

    now = datetime(2026, 11, 28, tzinfo=UTC)
    snapshot = now - timedelta(days=200)
    policy = RetentionPolicy(keep_within_days=14, keep_daily=0, keep_weekly=0, keep_monthly=0)

    def point(name: str, until: datetime | None, trigger: str = "pre_deploy") -> RestorePoint:
        return RestorePoint(name, snapshot, "completed", protected=is_protected(True, until, trigger=trigger, snapshot_at=snapshot, now=now))

    latest = RestorePoint("latest", now - timedelta(hours=1), "completed")
    kept = select_retained([point("active", now + timedelta(days=1)), point("expired", now - timedelta(seconds=1)),
                            point("legacy-without-deadline", None), latest], policy, now)

    assert kept["active"] == ["protected"]
    assert "expired" not in kept and "legacy-without-deadline" not in kept
    assert is_protected(False, now + timedelta(days=1), trigger="manual", snapshot_at=snapshot, now=now) is False
    # Ohne Frist gilt die Standardfrist ab dem Sicherungszeitpunkt (vor Restore 90 Tage).
    assert is_protected(True, None, trigger="pre_restore", snapshot_at=now - timedelta(days=89), now=now) is True


def test_manual_protection_date_must_be_in_the_future_and_bounded():
    from datetime import date

    from app.services import backup_admin_service as svc

    now = datetime(2026, 11, 28, 10, tzinfo=UTC)
    deadline = svc.protection_deadline_from_date(date(2026, 12, 24), now=now)
    assert deadline.astimezone(svc._PROTECTION_TZ).strftime("%Y-%m-%d %H:%M:%S") == "2026-12-24 23:59:59"
    assert svc.protection_deadline_from_date(date(2026, 11, 28), now=now) > now  # heute: bis Tagesende
    for day, code in ((None, "protection_date_missing"), (date(2026, 11, 27), "protection_date_invalid"), (date(2040, 1, 1), "protection_date_invalid")):
        with pytest.raises(svc.BackupAdminError) as exc:
            svc.protection_deadline_from_date(day, now=now)
        assert exc.value.code == code


def test_cli_protect_options_carry_a_deadline_only_when_days_are_given():
    from app.backup.cli import _protect_options, build_parser

    parser = build_parser()
    assert _protect_options(parser.parse_args(["enqueue-backup"])) == {}
    default = _protect_options(parser.parse_args(["enqueue-backup", "--trigger", "pre_deploy", "--protect", "--reason", "Update"]))
    assert default == {"protected": True, "protected_reason": "Update"}  # Frist setzt der Worker: vor Deploy 30 Tage
    custom = _protect_options(parser.parse_args(["enqueue-backup", "--protect", "--protect-days", "7"]))
    remaining = datetime.fromisoformat(custom["protected_until"]) - datetime.now(UTC)
    assert timedelta(days=6, hours=23) < remaining <= timedelta(days=7)
    with pytest.raises(SystemExit):
        parser.parse_args(["enqueue-backup", "--protect", "--protect-days", "0"])


def test_lifting_or_shortening_an_active_protection_counts_as_reducing():
    """Aufheben und Verkürzen verlangen eine Passkey-Bestätigung, Schützen und Verlängern nicht."""
    from datetime import date
    from types import SimpleNamespace

    from app.services import backup_admin_service as svc

    now = datetime(2026, 11, 28, 10, tzinfo=UTC)

    def point(**values):
        return SimpleNamespace(**{"protected": True, "protected_until": svc.protection_deadline_from_date(date(2026, 12, 24), now=now),
                                  "trigger": "manual", "snapshot_at": now - timedelta(days=3), "state": "completed", **values})

    assert svc.reduces_protection(point(), protected=False, until=None, now=now) is True
    assert svc.reduces_protection(point(), protected=True, until=date(2026, 12, 23), now=now) is True
    assert svc.reduces_protection(point(), protected=True, until=date(2026, 12, 24), now=now) is False  # unverändert
    assert svc.reduces_protection(point(), protected=True, until=date(2027, 1, 31), now=now) is False
    # Nicht (mehr) wirksam geschützt: nichts, das geschwächt würde.
    assert svc.reduces_protection(point(protected=False), protected=False, until=None, now=now) is False
    assert svc.reduces_protection(point(protected_until=now - timedelta(days=1)), protected=True, until=date(2026, 11, 29), now=now) is False
    # Ohne Frist (älterer Worker) gilt die Standardfrist: vor Deploy 30 Tage ab Sicherungszeitpunkt.
    legacy = point(protected_until=None, trigger="pre_deploy")
    assert svc.reduces_protection(legacy, protected=True, until=date(2026, 12, 10), now=now) is True
    assert svc.reduces_protection(legacy, protected=True, until=date(2026, 12, 30), now=now) is False
    with pytest.raises(svc.BackupAdminError) as exc:
        # set_protection prüft gegen die echte Uhr: Schutz muss heute noch wirken (feste Frist 24.12.2026 lief ab)
        svc.set_protection(None, point(protected_until=datetime.now(UTC) + timedelta(days=30)), protected=False, until=None,
                           reason=None)
    assert exc.value.code == "protection_step_up_required"
