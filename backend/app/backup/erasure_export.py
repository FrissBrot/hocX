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
from app.services.erasure_journal import KINDS, ErasureEntry, entry_key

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


# Einträge dürfen höchstens so weit nach dem Zeitpunkt ihres Archivs liegen (Uhrenabweichung
# zwischen Datenbank und Worker). Ein Eintrag «aus der Zukunft» fiele nie aus der Journal-Frist und
# gälte für jeden künftigen Restore - ein solches Archiv wird als Ganzes abgelehnt.
MAX_FUTURE_SKEW = timedelta(minutes=5)


class ErasureJournalError(ValueError):
    """Journal-Datei aus dem Repository ist nicht lesbar oder hat ein unbekanntes Format."""


class LatestJournalUnreadable(ErasureJournalError):
    """Das jüngste Journal-Archiv ist nicht lesbar. Ein älteres stillschweigend zu nehmen, liesse
    die jüngsten Löschungen aus - der Aufrufer muss das ausdrücklich zulassen."""

    def __init__(self, name: str, cause: Exception) -> None:
        super().__init__(f"Das jüngste Journal-Archiv {name} ist nicht lesbar ({cause})")
        self.archive = name


def archive_name(at: datetime) -> str:
    return f"{ARCHIVE_PREFIX}{at.astimezone(UTC):%Y%m%dT%H%M%SZ}"


_key = entry_key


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
            # Nur bei verzichteten Einträgen (Restore ohne Replay): nie wieder anwenden.
            **({"waived_at": entry.waived_at.astimezone(UTC).isoformat(), "waived_reason": entry.waived_reason}
               if entry.waived_at is not None else {}),
        }))
    return ("\n".join(lines) + "\n").encode("utf-8")


def parse(raw: bytes, *, archive_at: datetime | None = None) -> list[ErasureEntry]:
    """Streng: unbekanntes Format, unbekannte Art oder eine abweichende Anzahl sind ein Fehler -
    ein halb gelesenes Journal würde Löschungen still auslassen. ``archive_at`` (Zeitpunkt des
    Archivs aus seinem Namen): Einträge danach werden abgelehnt (MAX_FUTURE_SKEW)."""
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
            if archive_at is not None and at > archive_at + MAX_FUTURE_SKEW:
                raise ErasureJournalError("Eintrag im Löschjournal liegt nach dem Zeitpunkt seines Archivs")
            waived_at = datetime.fromisoformat(item["waived_at"]) if item.get("waived_at") else None
            if waived_at is not None and waived_at.tzinfo is None:
                raise ErasureJournalError("Zeitpunkt ohne Zeitzone im Löschjournal")
            reason = item.get("waived_reason") if waived_at is not None else None
            if reason is not None and not isinstance(reason, str):
                raise ErasureJournalError("Löschjournal ist beschädigt")
            entries.append(ErasureEntry(item["kind"], uuid.UUID(item["subject"]),
                                        uuid.UUID(item["tenant"]) if item.get("tenant") else None, at,
                                        waived_at, reason[:500] if reason else None))
    except ErasureJournalError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ErasureJournalError("Löschjournal ist beschädigt") from exc
    if header.get("count") != len(entries):
        raise ErasureJournalError("Löschjournal ist unvollständig (Anzahl weicht von der Kopfzeile ab)")
    return entries


def merge(current: list[ErasureEntry], previous: list[ErasureEntry], *, cutoff: datetime) -> list[ErasureEntry]:
    """Einträge der Datenbank plus jene des letzten Archivs, die die Datenbank nicht (mehr) kennt
    und die noch innerhalb der Journal-Frist liegen. Ein Verzicht (waived_at) geht nie verloren: ist
    ein Eintrag im letzten Archiv verzichtet, bleibt er es, auch wenn die Datenbank ihn (nach einem
    Restore eines älteren Stands) wieder ohne Kennzeichen führt."""
    waived = {_key(entry): entry for entry in previous if entry.waived_at is not None}
    merged = [waived[_key(entry)] if entry.waived_at is None and _key(entry) in waived else entry for entry in current]
    known = {_key(entry) for entry in current}
    for entry in previous:
        key = _key(entry)
        if key not in known and entry.created_at >= cutoff:
            known.add(key)
            merged.append(entry)
    return merged


def since(entries: list[ErasureEntry], snapshot_at: datetime) -> list[ErasureEntry]:
    """Wie erasure_journal.entries_since, für ein aus dem Repository gelesenes Journal (auch
    verzichtete Einträge - die Auswahl trifft erasure_journal.pending)."""
    return sorted((entry for entry in entries if entry.created_at > snapshot_at), key=lambda e: e.created_at)


def archive_time(name: str) -> datetime:
    match = ARCHIVE_NAME.match(name)
    if not match:
        raise ErasureJournalError("Kein Journal-Archiv")
    return datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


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
    archive_at = archive_time(name)
    with borg.extract_stream(name, JOURNAL_PATH) as stream:
        raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            # Im Block werfen: extract_stream bricht borg dann ab, statt den Rest der übergrossen
            # Datei noch durchzulesen.
            raise ErasureJournalError("Löschjournal ist grösser als erlaubt")
    return parse(raw, archive_at=archive_at)


def read_latest(borg: Borg, *, strict: bool = True, skipped: list[str] | None = None) -> tuple[str, list[ErasureEntry]] | None:
    """Jüngstes Journal-Archiv. ``strict`` (Restore): ist es nicht lesbar, wird abgebrochen
    (LatestJournalUnreadable) - ein älteres Archiv kennt die jüngsten Löschungen nicht. Ohne
    ``strict`` (Export; Restore nach ausdrücklicher Bestätigung) wird das jüngste lesbare genommen,
    die übersprungenen Namen landen in ``skipped``."""
    for name, _at in list_archives(borg):
        try:
            return name, read_archive(borg, name)
        except (ErasureJournalError, UnicodeDecodeError) as exc:
            _logger.error("Journal-Archiv %s ist nicht lesbar: %s", name, exc)
            if strict:
                raise LatestJournalUnreadable(name, exc) from exc
            if skipped is not None:
                skipped.append(name)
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
    if any(entry.created_at > now + MAX_FUTURE_SKEW for entry in current):
        # Würde beim Lesen ohnehin abgelehnt (parse) - lieber hier sichtbar scheitern als ein Archiv
        # schreiben, das kein Restore annimmt.
        raise ErasureJournalError("Das Löschjournal enthält einen Eintrag in der Zukunft (Uhr der Datenbank prüfen)")
    # Nicht streng: ein beschädigtes letztes Archiv darf den Export nicht dauerhaft blockieren (der
    # Fehler steht im Log; der Restore verlangt dafür eine ausdrückliche Bestätigung).
    latest = read_latest(borg, strict=False)
    previous = [entry for entry in latest[1] if entry.created_at <= now + MAX_FUTURE_SKEW] if latest is not None else []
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


__all__ = ["ARCHIVE_PREFIX", "EXPORT_INTERVAL", "ErasureJournalError", "LatestJournalUnreadable", "archive_time", "export", "list_archives", "merge", "parse",
           "prune_archives", "read_archive", "read_latest", "select_prunable", "serialize", "since"]
