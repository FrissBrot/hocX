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


# --- Security-Review 1.7: M2 (Verzicht), N3 (Zukunft), N4 (Lücken), H4 (Grössenlimit) -------------


def test_waived_entries_survive_roundtrip_and_merge():
    waived = ErasureEntry("tenant", uuid.uuid4(), None, NOW - timedelta(days=2), NOW - timedelta(days=1), "Irrtum, Mandant bleibt")
    plain = _entry(days_ago=3)

    raw = erasure_export.serialize([waived, plain], exported_at=NOW)

    assert erasure_export.parse(raw, archive_at=NOW) == [plain, waived]
    lines = [json.loads(line) for line in raw.decode().splitlines()[1:]]
    assert "waived_at" not in lines[0] and lines[1]["waived_reason"] == "Irrtum, Mandant bleibt"
    # Die Datenbank führt den Eintrag (nach einem Restore eines älteren Stands) wieder ohne Kennzeichen:
    # der Verzicht aus dem letzten Archiv bleibt.
    unmarked = ErasureEntry(waived.kind, waived.subject_public_id, None, waived.created_at)
    merged = erasure_export.merge([unmarked, plain], [waived], cutoff=NOW - timedelta(days=400))
    assert merged == [waived, plain]
    # ... und geht auch nicht verloren, wenn die Datenbank den Eintrag gar nicht mehr kennt.
    assert erasure_export.merge([plain], [waived], cutoff=NOW - timedelta(days=400)) == [plain, waived]


def test_entries_after_the_time_of_their_archive_are_rejected():
    future = ErasureEntry("tenant", uuid.uuid4(), None, NOW + timedelta(days=3650))
    raw = erasure_export.serialize([future], exported_at=NOW)

    assert erasure_export.parse(raw) == [future]  # ohne Bezug zum Archiv nur Formatprüfung
    with pytest.raises(ErasureJournalError, match="nach dem Zeitpunkt"):
        erasure_export.parse(raw, archive_at=NOW)
    # Kleine Uhrenabweichung zwischen Datenbank und Worker ist kein Fehler.
    near = ErasureEntry("app_user", uuid.uuid4(), None, NOW + timedelta(minutes=2))
    assert erasure_export.parse(erasure_export.serialize([near], exported_at=NOW), archive_at=NOW) == [near]


def _write_raw(borg, name: str, data: bytes) -> None:
    process = borg.import_tar(name)
    writer = TarStreamWriter(process.stdin)
    writer.add_bytes(erasure_export.JOURNAL_PATH, data)
    writer.close()
    process.finish()


@requires_borg
def test_export_refuses_future_entries_and_reading_rejects_a_forged_archive(borg):
    future = ErasureEntry("tenant", uuid.uuid4(), None, NOW + timedelta(days=30))
    with pytest.raises(ErasureJournalError, match="Zukunft"):
        erasure_export.export(borg, [future], retention_days=400, now=NOW)
    assert erasure_export.list_archives(borg) == []
    # Von Hand angefügtes Archiv mit einem Eintrag in der Zukunft: wird als Ganzes abgelehnt.
    _write_raw(borg, erasure_export.archive_name(NOW), erasure_export.serialize([future], exported_at=NOW))
    with pytest.raises(ErasureJournalError, match="nach dem Zeitpunkt"):
        erasure_export.read_archive(borg, erasure_export.archive_name(NOW))


@requires_borg
def test_unreadable_latest_archive_is_not_skipped_silently(borg):
    good = _entry(days_ago=2)
    erasure_export.export(borg, [good], retention_days=400, now=NOW - timedelta(hours=1))
    broken = erasure_export.archive_name(NOW)
    _write_raw(borg, broken, b"kein journal\n")

    with pytest.raises(erasure_export.LatestJournalUnreadable) as exc:
        erasure_export.read_latest(borg)
    assert exc.value.archive == broken
    skipped: list[str] = []
    name, entries = erasure_export.read_latest(borg, strict=False, skipped=skipped)
    assert entries == [good] and skipped == [broken] and name != broken
    # Der Export selbst bleibt möglich (sonst bliebe das Repository für immer ohne frische Kopie).
    later = erasure_export.export(borg, [good, _entry(days_ago=0.5)], retention_days=400, now=NOW + timedelta(minutes=15))
    assert later["entries"] == 2 and erasure_export.read_latest(borg)[0] == later["archive"]


@requires_borg
def test_cli_refuses_a_journal_gap_without_an_explicit_reason(cli_env, capsys):
    from app.backup import cli

    good = _entry(days_ago=2)
    erasure_export.export(cli_env, [good], retention_days=400, now=NOW - timedelta(hours=1))
    # 1. Journal älter als der Punkt, der wiederhergestellt wird
    with pytest.raises(cli._JournalGap, match="älter als der Punkt"):
        cli._load_journal(cli_env, None, point_at=NOW, gap_reason=None)
    journal, gap = cli._load_journal(cli_env, None, point_at=NOW, gap_reason="Export stand seit einer Stunde")
    assert journal[1] == [good] and gap == {"older_than_point": True, "reason": "Export stand seit einer Stunde"}
    assert cli._load_journal(cli_env, None, point_at=NOW - timedelta(hours=2), gap_reason=None) == (journal, None)
    # Wird das Replay ohnehin (mit Begründung) übersprungen, ist die Lücke kein Hindernis.
    assert cli._load_journal(cli_env, None, point_at=NOW, gap_reason=None, needed=False)[1]["older_than_point"] is True
    # 2. jüngstes Archiv unlesbar
    broken = erasure_export.archive_name(NOW + timedelta(hours=1))
    _write_raw(cli_env, broken, b"kein journal\n")
    with pytest.raises(cli._JournalGap, match="nicht lesbar"):
        cli._load_journal(cli_env, None, point_at=NOW - timedelta(hours=2), gap_reason=None)
    journal, gap = cli._load_journal(cli_env, None, point_at=NOW - timedelta(hours=2), gap_reason="Archiv beschädigt, älteres genügt")
    assert journal[1] == [good] and gap["unreadable"] == [broken]
    capsys.readouterr()
    # Befehle: Abbruch mit dem Hinweis auf den ausdrücklichen Weg; zu kurze Begründung wird abgelehnt.
    assert cli.main(["erasure-journal", "show"]) == 1
    assert "--accept-journal-gap-reason" in capsys.readouterr().err
    assert cli.main(["erasure-journal", "show", "--archive", journal[0]]) == 0
    with pytest.raises(SystemExit, match="mindestens 10"):
        cli.main(["erasure-journal", "show", "--accept-journal-gap-reason", "kurz"])


@requires_borg
def test_cli_restore_stops_before_any_change_when_the_journal_is_older_than_the_point(cli_env, monkeypatch, capsys):
    from app.backup import cli

    erasure_export.export(cli_env, [], retention_days=400, now=NOW - timedelta(hours=1))
    monkeypatch.setattr(cli, "load_restore_point", lambda view, archive: {"snapshot_at": NOW.isoformat(), "alembic_revision": "x"})
    monkeypatch.setattr(cli, "ensure_s3_backup", lambda metadata: pytest.fail("darf mit Journal-Lücke nicht weiterlaufen"))

    rc = cli.main(["restore-full", "--archive", "hocx-rp-20261128T000000Z-" + "0" * 32, "--target-db", "hocx_x", "--database-url",
                   "postgresql://u@127.0.0.1:1/x", "--yes"])

    err = capsys.readouterr().err
    assert rc == 1 and "älter als der Punkt" in err and "--accept-journal-gap-reason" in err


@requires_borg
def test_oversized_journal_is_rejected_and_borg_is_stopped(borg, monkeypatch):
    erasure_export.export(borg, [_entry(days_ago=n + 1) for n in range(20)], retention_days=400, now=NOW)
    monkeypatch.setattr(erasure_export, "MAX_BYTES", 200)

    with pytest.raises(ErasureJournalError, match="grösser als erlaubt"):
        erasure_export.read_archive(borg, erasure_export.archive_name(NOW))


def test_extract_stream_never_reads_the_remainder_into_memory(tmp_path, monkeypatch):
    """H4: nach dem with-Block wird der Rest nur in Stücken verworfen; wirft der Aufrufer im Block
    (Grössenlimit), wird borg abgebrochen und gar nicht weitergelesen."""
    borg = Borg(local_config(tmp_path))
    reads: list[int] = []

    class _Stdout:
        def __init__(self) -> None:
            self.left = 5 * 1024 * 1024

        def read(self, size: int = -1) -> bytes:
            reads.append(size)
            assert size is not None and size > 0, "unbegrenztes read() liest den ganzen Rest in den Speicher"
            chunk = min(size, self.left)
            self.left -= chunk
            return b"x" * chunk

    class _Process:
        def __init__(self) -> None:
            self.stdout = _Stdout()
            self.killed = False

        def kill(self) -> None:
            self.killed = True

        def wait(self, timeout=None) -> int:
            return 0

    process = _Process()
    monkeypatch.setattr(borg, "_popen", lambda *args, **kwargs: (process, None))
    monkeypatch.setattr(Borg, "_finish", staticmethod(lambda process, collector, **kwargs: None))

    with borg.extract_stream("hocx-erasure-20261128T120000Z", erasure_export.JOURNAL_PATH) as stream:
        assert len(stream.read(1024)) == 1024
    assert process.stdout.left == 0 and max(reads) <= 1024 * 1024 and not process.killed

    process = _Process()
    with pytest.raises(RuntimeError), borg.extract_stream("hocx-erasure-20261128T120000Z", erasure_export.JOURNAL_PATH) as stream:
        stream.read(1024)
        raise RuntimeError("Limit")
    assert process.killed and process.stdout.left == 5 * 1024 * 1024 - 1024
    borg.close()
