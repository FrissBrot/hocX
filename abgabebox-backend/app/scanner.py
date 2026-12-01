# GENERIERT aus backend/app/scanner.py - nicht von Hand bearbeiten, siehe scripts/sync-objstore-client.sh
from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path

_SCAN_CONCURRENCY = 4
# Höchstens so viele gleichzeitige ClamAV-Verbindungen je Prozess, über alle Requests und Jobs
# hinweg (Concurrency-Audit CONC-013). clamd hat MaxThreads 3/MaxQueue 32 für alle Dienste
# zusammen; 4 je Request und Batch liessen die Warteschlange im Upload-Sturm überlaufen.
PROCESS_SCAN_SLOTS = threading.BoundedSemaphore(2)
# Länger auf einen Slot zu warten lohnt nicht: die Datei bleibt dann "pending" (Quarantäne bzw.
# Nachscan durch upload_pipeline_rescan/abgabebox_rescan), statt einen Thread festzuhalten.
SLOT_WAIT_SECONDS = 120
MAX_SCAN_BYTES = 100 * 1024**2
# Galerie-Videos (1.8.0): bis 1 GiB, passend zu clamd StreamMaxLength 1100M (infra/clamav/clamd.conf).
MAX_LARGE_SCAN_BYTES = 1024**3
# Plattformweit höchstens ein grosser Scan zur Zeit (Postgres-Advisory-Lock, über alle Prozesse und
# Container): ein 1-GiB-Scan belegt einen der 3 clamd-Threads rund 45 s, Abgabebox- und Foto-Scans
# sollen daneben weiterlaufen. Kein Slot frei → "pending", der Nachscan holt es nach.
LARGE_SCAN_LOCK_NAMESPACE = 909100020
LARGE_SCAN_LOCK_KEY = 1
LARGE_SLOT_WAIT_SECONDS = 600
# INSTREAM-Blöcke: grössere Blöcke (1 MiB) bricht clamd mit Broken Pipe ab (WP0-Messung)
LARGE_SCAN_CHUNK_BYTES = 64 * 1024
_logger = logging.getLogger(__name__)


def _scan(content, *, host: str, port: int) -> str:
    if not PROCESS_SCAN_SLOTS.acquire(timeout=SLOT_WAIT_SECONDS):
        _logger.warning("Kein ClamAV-Slot frei nach %s s - Datei bleibt pending", SLOT_WAIT_SECONDS)
        return "pending"
    try:
        return _scan_unbounded(content, host=host, port=port)
    finally:
        PROCESS_SCAN_SLOTS.release()


def large_scan_timeout_seconds(size: int) -> float:
    """Socket-Timeout je nach Grösse: 60 s + 1 s je 10 MB (1 GiB → ~170 s)."""
    return 60 + size / (10 * 1024**2)


def _scan_unbounded(content, *, host: str, port: int, timeout: float = 60, chunk_size: int | None = None) -> str:
    import pyclamd
    try:
        client = pyclamd.ClamdNetworkSocket(host=host, port=port, timeout=timeout)
        result = client.scan_stream(content, chunk_size=chunk_size) if chunk_size else client.scan_stream(content)
        if result is None:
            return "clean"
        if any(status == "FOUND" and not reason.startswith("Heuristics.Limits.Exceeded") for status, reason in result.values()):
            return "infected"
        _logger.error("ClamAV konnte die Datei nicht prüfen: %s", result)
        return "error"
    except pyclamd.BufferTooLongError:
        return "error"
    except Exception:
        _logger.warning("ClamAV vorübergehend nicht erreichbar", exc_info=True)
        return "pending"


def scan_bytes(content: bytes, *, host: str, port: int = 3310) -> str:
    """Nur Verbindungsfehler bleiben pending; Scanfehler sind keine Virenfunde."""
    if len(content) > MAX_SCAN_BYTES:
        return "error"
    return _scan(content, host=host, port=port)


def scan_file(path: str | Path, *, host: str, port: int = 3310) -> str:
    try:
        path = Path(path)
        if path.stat().st_size > MAX_SCAN_BYTES:
            return "error"
        with path.open("rb") as source:
            return _scan(source, host=host, port=port)
    except OSError:
        return "error"


async def scan_many(contents: list[bytes], *, host: str, port: int = 3310) -> list[str]:
    semaphore = asyncio.Semaphore(_SCAN_CONCURRENCY)
    async def scan_one(content: bytes) -> str:
        async with semaphore:
            return await asyncio.to_thread(scan_bytes, content, host=host, port=port)
    return await asyncio.gather(*(scan_one(content) for content in contents))


def _try_large_slot(connection) -> bool:
    from sqlalchemy import text

    return bool(
        connection.execute(
            text("SELECT pg_try_advisory_lock(:ns, :key)"), {"ns": LARGE_SCAN_LOCK_NAMESPACE, "key": LARGE_SCAN_LOCK_KEY}
        ).scalar()
    )


def scan_large_file(
    path: str | Path, *, host: str, port: int = 3310, wait_seconds: float = LARGE_SLOT_WAIT_SECONDS, connect=None
) -> str:
    """Virenprüfung grosser Dateien (Galerie- und Abgabebox-Videos bis 1 GiB) vom Pfad, in Blöcken gestreamt.

    Bis 100 MB wie scan_file (Prozess-Slots). Darüber zusätzlich der plattformweite Einzel-Slot
    (eigene DB-Verbindung mit Session-Advisory-Lock, wird nach dem Scan wieder freigegeben) und ein
    grössenabhängiges Socket-Timeout. Ergebnis wie scan_file: clean/infected/error/pending.

    ``connect``: liefert die DB-Verbindung für den Slot (Standard: Engine des Backends). Die
    Abgabebox übergibt ihre eigene Engine (Kopie dieser Datei, importiert kein Backend)."""
    import time

    try:
        path = Path(path)
        size = path.stat().st_size
    except OSError:
        return "error"
    if size > MAX_LARGE_SCAN_BYTES:
        return "error"
    if size <= MAX_SCAN_BYTES:
        return scan_file(path, host=host, port=port)
    if connect is None:
        from app.core.db import engine

        connect = engine.connect
    try:
        connection = connect()
    except Exception:  # noqa: BLE001 - DB nicht erreichbar: später erneut (Nachscan)
        _logger.warning("Kein Slot für grosse Virenprüfung (DB nicht erreichbar) - Datei bleibt pending", exc_info=True)
        return "pending"
    try:
        deadline = time.monotonic() + wait_seconds
        while not _try_large_slot(connection):
            connection.rollback()
            if time.monotonic() >= deadline:
                _logger.warning("Kein Slot für grosse Virenprüfung nach %s s - Datei bleibt pending", int(wait_seconds))
                return "pending"
            time.sleep(2)
        try:
            connection.commit()
            if not PROCESS_SCAN_SLOTS.acquire(timeout=SLOT_WAIT_SECONDS):
                return "pending"
            try:
                with path.open("rb") as source:
                    return _scan_unbounded(
                        source, host=host, port=port, timeout=large_scan_timeout_seconds(size), chunk_size=LARGE_SCAN_CHUNK_BYTES
                    )
            finally:
                PROCESS_SCAN_SLOTS.release()
        finally:
            from sqlalchemy import text

            try:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:ns, :key)"), {"ns": LARGE_SCAN_LOCK_NAMESPACE, "key": LARGE_SCAN_LOCK_KEY}
                )
                connection.commit()
            except Exception:  # noqa: BLE001 - Verbindung verwerfen, damit der Lock nie im Pool hängen bleibt
                connection.invalidate()
    except OSError:
        return "error"
    finally:
        connection.close()
