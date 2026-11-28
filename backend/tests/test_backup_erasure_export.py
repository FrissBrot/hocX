"""Löschjournal im Borg-Repository (Datenschutz-Audit 2026-11-28, DEL-01): Format, Vereinigung,
Aufbewahrung der Archive und die Recovery-CLI - ohne Datenbank; die Repository-Tests brauchen nur
ein lokales Borg (Backend-Testimage)."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.backup import erasure_export
from app.backup.borg import Borg
from app.backup.erasure_export import ErasureJournalError
from app.backup.tarstream import TarStreamWriter
from app.services.erasure_journal import ErasureEntry
from tests.backup_support import local_config, requires_borg

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def _entry(kind: str = "app_user", *, days_ago: float = 1, tenant: bool = True) -> ErasureEntry:
    return ErasureEntry(kind, uuid.uuid4(), uuid.uuid4() if tenant else None, NOW - timedelta(days=days_ago))


def test_roundtrip_contains_only_kind_ids_and_time():
    entries = [_entry("stored_file", days_ago=2), _entry("tenant", days_ago=1, tenant=False)]

    raw = erasure_export.serialize(entries, exported_at=NOW)

    assert erasure_export.parse(raw) == entries
    header, *lines = [json.loads(line) for line in raw.decode().splitlines()]
    assert header == {"format": "hocx-erasure-journal", "version": 1, "exported_at": NOW.isoformat(), "count": 2}
    # Keine Inhalte, keine Namen: genau die Spalten der Tabelle.
    assert all(set(line) == {"kind", "subject", "tenant", "at"} for line in lines)


@pytest.mark.parametrize("raw", [
    b"",
    b'{"format": "etwas-anderes", "version": 1, "count": 0}\n',
    b'{"format": "hocx-erasure-journal", "version": 2, "count": 0}\n',
    b'{"format": "hocx-erasure-journal", "version": 1, "count": 2}\n',  # abgeschnitten
    b'{"format": "hocx-erasure-journal", "version": 1, "count": 1}\n{"kind": "audit_log", "subject": "x", "tenant": null, "at": "2026-01-01T00:00:00+00:00"}\n',
    b'{"format": "hocx-erasure-journal", "version": 1, "count": 1}\n{"kind": "app_user", "subject": "keine-uuid", "tenant": null, "at": "2026-01-01T00:00:00+00:00"}\n',
    b'{"format": "hocx-erasure-journal", "version": 1, "count": 1}\n{"kind": "app_user", "subject": "0193a5c0-0000-7000-8000-000000000001", "tenant": null, "at": "2026-01-01T00:00:00"}\n',
    b"\xff\xfe kein utf-8",
])
def test_damaged_or_foreign_journal_is_rejected(raw):
    with pytest.raises((ErasureJournalError, UnicodeDecodeError)):
        erasure_export.parse(raw)


def test_merge_keeps_entries_the_database_lost_within_the_retention():
    in_db = _entry(days_ago=1)
    lost = _entry("stored_file", days_ago=5)          # nach einem Restore ohne Replay nicht mehr in der DB
    expired = _entry("protocol", days_ago=500)        # älter als die Journal-Frist

    merged = erasure_export.merge([in_db], [in_db, lost, expired], cutoff=NOW - timedelta(days=400))

    assert merged == [in_db, lost]


def test_since_filters_by_the_restore_point():
    old, new = _entry(days_ago=3), _entry(days_ago=1)

    assert erasure_export.since([new, old], NOW - timedelta(days=2)) == [new]


def test_prune_keeps_the_latest_and_one_archive_per_day():
    archives = [(erasure_export.archive_name(NOW - timedelta(minutes=15 * n)), NOW - timedelta(minutes=15 * n)) for n in range(200)]
    archives += [(erasure_export.archive_name(NOW - timedelta(days=60)), NOW - timedelta(days=60))]

    prunable = set(erasure_export.select_prunable(archives, now=NOW))
    kept = [item for item in archives if item[0] not in prunable]

    assert [name for name, _ in kept[:erasure_export.KEEP_LATEST]] == [name for name, _ in archives[:erasure_export.KEEP_LATEST]]
    assert len({at.date() for _, at in kept}) == 3  # heute, gestern, vorgestern - je das jüngste bleibt
    assert len(kept) == erasure_export.KEEP_LATEST + 2
    assert archives[-1][0] in prunable  # älter als die Tagesaufbewahrung
    assert erasure_export.select_prunable(archives[:3], now=NOW) == []


# --- mit lokalem Borg-Repository -----------------------------------------------------------------


@pytest.fixture
def borg(tmp_path):
    instance = Borg(local_config(tmp_path))
    instance.init()
    yield instance
    instance.close()


@requires_borg
def test_export_writes_an_own_small_archive_and_merges_the_previous_one(borg):
    assert erasure_export.read_latest(borg) is None
    first, second = _entry(days_ago=3), _entry("stored_file", days_ago=2)

    result = erasure_export.export(borg, [first, second], retention_days=400, now=NOW)

    assert result == {"archive": "hocx-erasure-20261128T120000Z", "entries": 2, "carried_over": 0}
    assert [item["path"] for item in borg.iter_items(result["archive"])] == ["erasure/journal.jsonl"]
    # Datenbank nach einem Restore ohne Replay: «second» fehlt ihr, ein neuer Eintrag kam dazu.
    third = _entry("event", days_ago=0.1)
    later = erasure_export.export(borg, [first, third], retention_days=400, now=NOW + timedelta(minutes=15))

    assert later["entries"] == 3 and later["carried_over"] == 1
    name, entries = erasure_export.read_latest(borg)
    assert name == later["archive"] and set(entries) == {first, second, third}
    assert [name for name, _ in erasure_export.list_archives(borg)] == [later["archive"], result["archive"]]


@requires_borg
def test_an_empty_journal_is_exported_too_and_a_second_export_in_the_same_second_gets_its_own_archive(borg):
    assert erasure_export.export(borg, [], retention_days=400, now=NOW)["entries"] == 0
    assert erasure_export.export(borg, [], retention_days=400, now=NOW)["archive"] == "hocx-erasure-20261128T120001Z"
    assert erasure_export.read_latest(borg) == ("hocx-erasure-20261128T120001Z", [])


@requires_borg
def test_prune_removes_only_journal_archives(borg):
    for minutes in range(12):
        erasure_export.export(borg, [], retention_days=400, now=NOW - timedelta(days=40, minutes=minutes))
    other = borg.import_tar("hocx-pool-" + "0" * 32 + "-0000")
    writer = TarStreamWriter(other.stdin)
    writer.add_bytes("pool/00/" + "0" * 64, b"inhalt")
    writer.close()
    other.finish()

    removed = erasure_export.prune_archives(borg, now=NOW)

    names = [a["name"] for a in borg.list_archives()]
    assert removed == 2 and len([n for n in names if n.startswith("hocx-erasure-")]) == erasure_export.KEEP_LATEST
    assert "hocx-pool-" + "0" * 32 + "-0000" in names


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    config = local_config(tmp_path)
    for name, value in (("BACKUP_REPOSITORY_URL", config.repository_url), ("BACKUP_PASSPHRASE_FILE", str(config.passphrase_file)),
                        ("BACKUP_WORK_DIR", str(config.work_dir)), ("BACKUP_ENABLED", "true")):
        monkeypatch.setenv(name, value)
    instance = Borg(config)
    instance.init()
    yield instance
    instance.close()


@requires_borg
def test_cli_shows_the_journal_and_reports_a_repository_without_one(cli_env, capsys):
    from app.backup.cli import EXIT_NO_JOURNAL, main as cli_main

    assert cli_main(["erasure-journal", "show"]) == EXIT_NO_JOURNAL
    erasure_export.export(cli_env, [_entry(days_ago=2), _entry("stored_file", days_ago=1)], retention_days=400, now=NOW)
    capsys.readouterr()

    assert cli_main(["--json", "erasure-journal", "show"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert (shown["archive"], shown["entries"], shown["kinds"]) == ("hocx-erasure-20261128T120000Z", 2, {"app_user": 1, "stored_file": 1})


@requires_borg
def test_cli_apply_needs_a_point_in_time_with_timezone(cli_env):
    from app.backup.cli import main as cli_main

    for argv in (["erasure-journal", "apply"], ["erasure-journal", "apply", "--since", "2026-11-28T03:00:00"],
                 ["erasure-journal", "apply", "--since", "gestern"]):
        with pytest.raises(SystemExit):
            cli_main(argv)


def test_cli_skipping_the_replay_needs_a_reason():
    from app.backup.cli import main as cli_main

    base = ["restore-full", "--archive", "hocx-rp-20261128T000000Z-" + "0" * 32, "--target-db", "hocx_x", "--database-url",
            "postgresql://u@127.0.0.1:1/x", "--yes"]
    with pytest.raises(SystemExit, match="Begründung"):
        cli_main([*base, "--skip-erasure-replay"])
    with pytest.raises(SystemExit, match="Begründung"):
        cli_main([*base, "--skip-erasure-replay", "--skip-erasure-reason", "kurz"])
    with pytest.raises(SystemExit, match="nur zusammen"):
        cli_main([*base, "--skip-erasure-reason", "Begründung ohne Schalter"])


@requires_borg
def test_cli_restore_refuses_to_start_without_a_journal_unless_skipped(cli_env, monkeypatch, capsys):
    """Repository ohne Journal (Sicherungen vor 1.7): der Restore beginnt nicht stillschweigend ohne
    Replay - der Abbruch kommt, bevor Datenbank oder Speicher berührt werden."""
    from app.backup import cli

    monkeypatch.setattr(cli, "load_restore_point", lambda view, archive: {"snapshot_at": NOW.isoformat(), "alembic_revision": "x"})
    monkeypatch.setattr(cli, "ensure_s3_backup", lambda metadata: pytest.fail("darf ohne Journal nicht weiterlaufen"))

    rc = cli.main(["restore-full", "--archive", "hocx-rp-20261128T000000Z-" + "0" * 32, "--target-db", "hocx_x", "--database-url",
                   "postgresql://u@127.0.0.1:1/x", "--yes"])

    assert rc == 1
    err = capsys.readouterr().err
    # Die Meldung nennt den bewussten Weg für Sicherungen vor 1.7 vollständig.
    assert "vor hocX 1.7" in err and "--skip-erasure-replay --skip-erasure-reason" in err and "Audit-Log" in err
