"""«Verbindung jetzt prüfen» (Backup 1.7, Migration 0291).

Das Backend vermerkt nur die Anfrage (``backup_target.probe_requested_at``, je Ziel seit 0920); der backup-worker
führt die Prüfung beim nächsten Durchlauf unter seinem Repository-Lock aus (keine Überschneidung mit
einem Backup, einer Prüfung oder einem Restore) und schreibt das Ergebnis nach ``probe_result``:

- **Lesen:** ``borg info`` - Storage Box erreichbar, Schlüssel und Passphrase passen,
  Repository-ID wie gepinnt, Verschlüsselung aktiv (dieselbe Prüfung wie die halbstündliche Probe,
  aktualisiert auch den Repository-Status).
- **Sperren** und **Schreiben:** ``borg with-lock`` holt die exklusive Sperre des Repositories. Dafür
  legt borg auf der Storage Box Sperrdateien an und entfernt sie danach wieder - das gelingt nur mit
  Schreibrecht. Ein ``LockTimeout`` heisst: eine andere Sitzung hält die Sperre (Schreiben dann
  unbestimmt), ``LockFailed`` bzw. ein Berechtigungsfehler: Schreiben scheitert.
- Beide Schritte warten höchstens ``PROBE_LOCK_WAIT_SECONDS`` auf eine fremde Sperre. Auch ``borg
  info`` nimmt die (geteilte) Sperre: hält eine andere Sitzung sie exklusiv, läuft schon das Lesen in
  die Frist. Dann gelten Lesen und Schreiben als «nicht geprüft» und Sperren als ``borg_lock_timeout``
  - der Repository-Status bleibt dabei unverändert.

Ins Ergebnis kommen nur Codes (``borg_<code>``), keine Rohfehlermeldungen mit Hosts oder Pfaden -
so darf auch Support (nur lesen) es sehen. Keine Abhängigkeit von app.core.db (siehe Paketdoku).
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.backup.borg import BorgError
from app.backup.status import env_target_id, target_row

# Kurze Wartezeit auf die Sperre: der Worker selbst hält sie während der Probe nicht, eine fremde
# Sitzung (Wartung mit dem Wartungsschlüssel) soll die Probe nicht minutenlang blockieren.
PROBE_LOCK_WAIT_SECONDS = 30
PROBE_TIMEOUT_SECONDS = 300
_PERMISSION_HINTS = ("LockFailed", "PermissionError", "Permission denied", "Read-only file system", "append-only")


def pending(row: Any) -> bool:
    """Offene Anfrage: angefordert und noch kein Ergebnis zu genau dieser Anfrage."""
    if row.probe_requested_at is None:
        return False
    result = row.probe_result or {}
    return result.get("requested_at") != row.probe_requested_at.isoformat()


def _step(state: str, code: str | None = None) -> dict[str, Any]:
    return {"state": state, "code": code}


def _write_failure(exc: BorgError) -> bool:
    text = " ".join([str(exc), *exc.msgids])
    return any(hint in text for hint in _PERMISSION_HINTS)


def run(env: Any, db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """Prüfung ausführen und speichern. Der Aufrufer hält den Repository-Lock des Workers."""
    from app.backup.run_backup import preflight_repository
    from app.backup import jobs

    target_id = env_target_id(env)
    row = target_row(db, target_id)
    requested_at = row.probe_requested_at
    started = now or datetime.now(UTC)
    steps: dict[str, dict[str, Any]] = {}
    locked = False
    try:
        # auch ``borg info`` braucht die (geteilte) Sperre: ohne kurze Frist wartete schon dieser Schritt
        # BACKUP_LOCK_WAIT_SECONDS (Standard 10 Minuten) auf eine fremde Sitzung
        preflight_repository(env, db, lock_wait=PROBE_LOCK_WAIT_SECONDS)
        steps["read"] = _step("ok")
    except BorgError as exc:
        db.rollback()
        locked = exc.code == "lock_timeout" and not _write_failure(exc)
        steps["read"] = _step("skipped") if locked else _step("failed", f"borg_{exc.code}")
    except jobs.JobFailure as exc:
        db.rollback()
        steps["read"] = _step("failed", exc.code)
    if locked:
        # eine andere Sitzung hält die Sperre: Lesen und Schreiben bleiben unbestimmt
        steps["write"] = _step("skipped")
        steps["lock"] = _step("failed", "borg_lock_timeout")
    elif steps["read"]["state"] != "ok":
        steps["write"] = _step("skipped")
        steps["lock"] = _step("skipped")
    else:
        try:
            env.borg.with_lock(lock_wait=PROBE_LOCK_WAIT_SECONDS, timeout=PROBE_TIMEOUT_SECONDS)
            steps["write"] = _step("ok")
            steps["lock"] = _step("ok")
        except BorgError as exc:
            if exc.code == "lock_timeout" and not _write_failure(exc):
                steps["write"] = _step("skipped")
                steps["lock"] = _step("failed", "borg_lock_timeout")
            elif _write_failure(exc):
                steps["write"] = _step("failed", "borg_write_denied")
                steps["lock"] = _step("failed", "borg_write_denied")
            else:
                steps["write"] = _step("failed", f"borg_{exc.code}")
                steps["lock"] = _step("failed", f"borg_{exc.code}")
    result = {
        "requested_at": requested_at.isoformat() if requested_at else None,
        "requested_by_email": row.probe_requested_by_email,
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "ok": all(step["state"] == "ok" for step in steps.values()),
        "steps": steps,
    }
    row = target_row(db, target_id)
    row.probe_result = result
    db.commit()
    return result
