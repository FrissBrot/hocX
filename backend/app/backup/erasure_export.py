"""Löschjournal ausserhalb der Datenbank (Datenschutz-Audit 2026-11-28, DEL-01).

Problem: Das Löschjournal (app/services/erasure_journal.py) liegt nur in der Datenbank. Geht sie
verloren, kennt ein Katastrophen-Restore die Löschungen NACH dem Sicherungspunkt nicht mehr -
gelöschte Personen, Dateien und Mandanten kommen unbemerkt zurück.

Entwurf (bewusst die einfachste robuste Lösung):

- Ablageort ist das Borg-Repository selbst, als eigenes kleines Archiv ``hocx-erasure-<Zeit>`` mit
  einer Datei ``erasure/journal.jsonl``. Das Repository ist genau das, was ein Katastrophen-Restore
  ohnehin braucht (ausser Haus, verschlüsselt, mit dem Backup-Schlüssel nur anfügbar). Der
  Objektspeicher scheidet aus: das lokale S3 steht auf demselben Server wie die Datenbank und wäre
  im selben Schadensfall weg; ausserdem bräuchte es eigene Zugriffsregeln.
- Inhalt: nur Art, public_id, public_id des Mandanten und Zeitpunkt - dieselben Spalten wie die
  Tabelle, keine Namen, keine Inhalte. Zugriff hat nur, wer das Repository samt Passphrase lesen
  kann (Backup-Worker, Recovery-CLI), also derselbe Kreis wie für die Vollsicherungen.
- Fortlaufend: der Backup-Worker schreibt nach jedem Backup-Lauf und sonst alle
  ``EXPORT_INTERVAL``, sobald sich das Journal geändert hat (app/workers/backup_worker.py). Ein
  Lauf nur zum Sicherungszeitpunkt genügte nicht - dessen Einträge stecken schon im Dump.
- Monoton: jeder Export vereinigt die Einträge der Datenbank mit denen des letzten Archivs. So
  überlebt das externe Journal auch einen Restore, der es nicht angewendet hat (alter Dump über
  scripts/restore_db.sh, bewusst übersprungenes Replay) - das jeweils jüngste Archiv ist immer
  vollständig, und der Handgriff «Journal nachträglich anwenden» bleibt möglich.
- Aufbewahrung der Archive: die jüngsten ``KEEP_LATEST`` und je Tag das jüngste der letzten
  ``KEEP_DAILY_DAYS`` Tage (prune_archives, im Retention-Lauf). Einträge selbst fallen erst mit der
  Journal-Frist heraus (erasure_journal.retention_days).

Gelesen und angewendet wird es von der Recovery-CLI (``restore-full``, ``erasure-journal``).
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.backup.borg import Borg
from app.backup.tarstream import StreamBroken, TarStreamWriter
from app.services.erasure_journal import KINDS, ErasureEntry

_logger = logging.getLogger("hocx.backup.erasure_export")

FORMAT = "hocx-erasure-journal"
FORMAT_VERSION = 1
ARCHIVE_PREFIX = "hocx-erasure-"
ARCHIVE_NAME = re.compile(r"^hocx-erasure-(\d{8}T\d{6}Z)$")
JOURNAL_PATH = "erasure/journal.jsonl"
EXPORT_INTERVAL = timedelta(minutes=15)
KEEP_LATEST = 10
KEEP_DAILY_DAYS = 30
# Obergrenze beim Lesen: ein Eintrag hat rund 170 Bytes, das reicht für mehrere hunderttausend.
MAX_BYTES = 128 * 1024 * 1024


class ErasureJournalError(ValueError):
    """Journal-Datei aus dem Repository ist nicht lesbar oder hat ein unbekanntes Format."""


def archive_name(at: datetime) -> str:
    return f"{ARCHIVE_PREFIX}{at.astimezone(UTC):%Y%m%dT%H%M%SZ}"


def _key(entry: ErasureEntry) -> tuple[str, str, datetime]:
    return entry.kind, str(entry.subject_public_id), entry.created_at.astimezone(UTC)


def serialize(entries: list[ErasureEntry], *, exported_at: datetime) -> bytes:
    """JSON Lines: Kopfzeile, dann ein Eintrag je Zeile (nach Zeitpunkt sortiert, stabil)."""
    ordered = sorted(entries, key=lambda e: (e.created_at.astimezone(UTC), e.kind, str(e.subject_public_id)))
    lines = [json.dumps({"format": FORMAT, "version": FORMAT_VERSION, "exported_at": exported_at.astimezone(UTC).isoformat(),
                         "count": len(ordered)})]
    for entry in ordered:
        lines.append(json.dumps({
            "kind": entry.kind, "subject": str(entry.subject_public_id),
            "tenant": str(entry.tenant_public_id) if entry.tenant_public_id is not None else None,
            "at": entry.created_at.astimezone(UTC).isoformat(),
        }))
    return ("\n".join(lines) + "\n").encode("utf-8")


def parse(raw: bytes) -> list[ErasureEntry]:
    """Streng: unbekanntes Format, unbekannte Art oder eine abweichende Anzahl sind ein Fehler -
    ein halb gelesenes Journal würde Löschungen still auslassen."""
    if len(raw) > MAX_BYTES:
        raise ErasureJournalError("Löschjournal ist grösser als erlaubt")
    lines = [line for line in raw.decode("utf-8", errors="strict").splitlines() if line.strip()] if raw else []
    if not lines:
        raise ErasureJournalError("Löschjournal ist leer")
    try:
        header = json.loads(lines[0])
        if not isinstance(header, dict) or header.get("format") != FORMAT or header.get("version") != FORMAT_VERSION:
            raise ErasureJournalError("Unbekanntes Format des Löschjournals")
        entries: list[ErasureEntry] = []
        for line in lines[1:]:
            item = json.loads(line)
            if item["kind"] not in KINDS:
                raise ErasureJournalError(f"Unbekannte Art im Löschjournal: {str(item['kind'])[:40]}")
            at = datetime.fromisoformat(item["at"])
            if at.tzinfo is None:
                raise ErasureJournalError("Zeitpunkt ohne Zeitzone im Löschjournal")
            entries.append(ErasureEntry(item["kind"], uuid.UUID(item["subject"]),
                                        uuid.UUID(item["tenant"]) if item.get("tenant") else None, at))
    except ErasureJournalError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ErasureJournalError("Löschjournal ist beschädigt") from exc
    if header.get("count") != len(entries):
        raise ErasureJournalError("Löschjournal ist unvollständig (Anzahl weicht von der Kopfzeile ab)")
    return entries


def merge(current: list[ErasureEntry], previous: list[ErasureEntry], *, cutoff: datetime) -> list[ErasureEntry]:
    """Einträge der Datenbank plus jene des letzten Archivs, die die Datenbank nicht (mehr) kennt
    und die noch innerhalb der Journal-Frist liegen."""
    known = {_key(entry) for entry in current}
    merged = list(current)
    for entry in previous:
        key = _key(entry)
        if key not in known and entry.created_at >= cutoff:
            known.add(key)
            merged.append(entry)
    return merged


def since(entries: list[ErasureEntry], snapshot_at: datetime) -> list[ErasureEntry]:
    """Wie erasure_journal.entries_since, für ein aus dem Repository gelesenes Journal."""
    return sorted((entry for entry in entries if entry.created_at > snapshot_at), key=lambda e: e.created_at)


# --- Repository --------------------------------------------------------------------------------


def list_archives(borg: Borg) -> list[tuple[str, datetime]]:
    """Journal-Archive, neueste zuerst."""
    found = []
    for archive in borg.list_archives(glob=f"{ARCHIVE_PREFIX}*"):
        match = ARCHIVE_NAME.match(archive["name"])
        if match:
            found.append((archive["name"], datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)))
    return sorted(found, key=lambda item: item[1], reverse=True)


def read_archive(borg: Borg, name: str) -> list[ErasureEntry]:
    if not ARCHIVE_NAME.match(name):
        raise ErasureJournalError("Kein Journal-Archiv")
    with borg.extract_stream(name, JOURNAL_PATH) as stream:
        raw = stream.read(MAX_BYTES + 1)
    return parse(raw)


def read_latest(borg: Borg) -> tuple[str, list[ErasureEntry]] | None:
    """Jüngstes lesbares Journal-Archiv. Ein beschädigtes wird übersprungen (das nächstältere ist
    wegen des Vereinigens höchstens um die seither dazugekommenen Einträge ärmer) - aber gemeldet."""
    for name, _at in list_archives(borg):
        try:
            return name, read_archive(borg, name)
        except (ErasureJournalError, UnicodeDecodeError) as exc:
            _logger.error("Journal-Archiv %s ist nicht lesbar: %s", name, exc)
    return None


def write_archive(borg: Borg, entries: list[ErasureEntry], *, now: datetime) -> str:
    name = archive_name(now)
    process = borg.import_tar(name, comment="hocX Löschjournal")
    writer = TarStreamWriter(process.stdin)
    try:
        writer.add_bytes(JOURNAL_PATH, serialize(entries, exported_at=now))
        writer.close()
    except StreamBroken as exc:
        raise process.failure() from exc
    except BaseException:
        process.abort()
        raise
    process.finish(timeout=1800)
    return name


def export(borg: Borg, current: list[ErasureEntry], *, retention_days: int, now: datetime | None = None) -> dict[str, Any]:
    """Schreibt ein neues Journal-Archiv: ``current`` (alle Einträge der Datenbank) vereinigt mit dem
    letzten Archiv. Auch ein leeres Journal wird geschrieben: so unterscheidet der Restore «nichts
    gelöscht» von «Repository ohne Journal» (Sicherungen vor hocX 1.7, Export nie gelaufen)."""
    now = now or datetime.now(UTC)
    latest = read_latest(borg)
    previous = latest[1] if latest is not None else []
    merged = merge(current, previous, cutoff=now - timedelta(days=retention_days))
    if latest is not None and latest[0] == archive_name(now):
        # Zwei Exporte in derselben Sekunde (Tests, Neustart): das Archiv dieser Sekunde gibt es schon.
        now = now + timedelta(seconds=1)
    name = write_archive(borg, merged, now=now)
    return {"archive": name, "entries": len(merged), "carried_over": len(merged) - len(current)}


def select_prunable(archives: list[tuple[str, datetime]], *, now: datetime) -> list[str]:
    """Reine Funktion: welche Journal-Archive entfernt werden dürfen (siehe Modulkommentar)."""
    ordered = sorted(archives, key=lambda item: item[1], reverse=True)
    keep = {name for name, _at in ordered[:KEEP_LATEST]}
    days: set[Any] = set()
    for name, at in ordered:
        if now - at <= timedelta(days=KEEP_DAILY_DAYS) and at.date() not in days:
            days.add(at.date())
            keep.add(name)
    return [name for name, _at in ordered if name not in keep]


def prune_archives(borg: Borg, *, now: datetime | None = None) -> int:
    prunable = select_prunable(list_archives(borg), now=now or datetime.now(UTC))
    borg.delete_archives(prunable)
    return len(prunable)


__all__ = ["ARCHIVE_PREFIX", "EXPORT_INTERVAL", "ErasureJournalError", "export", "list_archives", "merge", "parse",
           "prune_archives", "read_archive", "read_latest", "select_prunable", "serialize", "since"]
