"""Passwörter der Datenbank-Laufzeitrollen mit der Konfiguration abgleichen (Security-Audit
2026-11-28, F-05; Versionsplan 1.9 «Rollenpasswörter bei jedem Deploy abgleichen»).

    python -m app.db_role_passwords sync

Bis 1.9.0 setzten nur die Anlage-Migrationen (0001, 0067, 0260) die Passwörter von ``hocx_app``,
``hocx_abgabebox``, ``hocx_photo_worker`` und ``hocx_geo`` (seit 1.9.1 auch ``hocx_connector``, 0371). Ein neues Passwort in der .env
erreichte die Datenbank nie: die Dienste starteten danach nicht mehr. ``deploy.sh`` ruft diesen
Abgleich jetzt nach jeder Migration im Einmal-Dienst ``migrate`` auf (Owner-URL, Rollenpasswörter
als Secret-Dateien) - eine Rotation braucht damit kein SQL von Hand (RUNBOOK «Secrets rotieren»).

- Nur bestehende Rollen; eine fehlende legt die Migration an. Leeres Passwort = Rolle unverändert.
- Das Passwort geht nie im Klartext an den Server: gesetzt wird ein SCRAM-SHA-256-Verifier, der
  hier berechnet wird (wie ``\\password`` in psql) - ``log_statement`` würde sonst den Klartext
  protokollieren. Stimmt der gespeicherte Verifier schon, passiert nichts.
- Ausgabe nur Rollennamen, nie Werte.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import sys

from sqlalchemy import create_engine, text

from app.backup.restore_core import APP_ROLE_PASSWORD_ENV, _env_secret
from app.core.config import settings

SCRAM_ITERATIONS = 4096


class RoleSyncError(RuntimeError):
    """Abgleich einer Rolle fehlgeschlagen; Text ohne SQL und ohne Verifier."""


def _scram_keys(password: str, salt: bytes, iterations: int) -> tuple[bytes, bytes]:
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    return stored_key, server_key


def scram_verifier(password: str, *, salt: bytes | None = None, iterations: int = SCRAM_ITERATIONS) -> str:
    """SCRAM-SHA-256-Verifier im Format von pg_authid.rolpassword (RFC 7677, PostgreSQL)."""
    salt = salt if salt is not None else secrets.token_bytes(16)
    stored_key, server_key = _scram_keys(password, salt, iterations)
    b64 = lambda raw: base64.b64encode(raw).decode("ascii")  # noqa: E731
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def verifier_matches(verifier: str | None, password: str) -> bool:
    """True, wenn der gespeicherte SCRAM-Verifier zum Passwort passt (MD5 oder leer: False)."""
    if not verifier or not verifier.startswith("SCRAM-SHA-256$"):
        return False
    try:
        head, keys = verifier[len("SCRAM-SHA-256$"):].split("$", 1)
        iterations_text, salt_b64 = head.split(":", 1)
        stored_b64, server_b64 = keys.split(":", 1)
        stored_key, server_key = _scram_keys(password, base64.b64decode(salt_b64), int(iterations_text))
        expected_stored, expected_server = base64.b64decode(stored_b64), base64.b64decode(server_b64)
    except (ValueError, TypeError):  # binascii.Error ist ein ValueError
        return False
    return hmac.compare_digest(stored_key, expected_stored) and hmac.compare_digest(server_key, expected_server)


def sync_role_passwords(connection, passwords: dict[str, str | None]) -> dict[str, str]:
    """Gleicht die Rollen ab; Ergebnis je Rolle: changed, unchanged, missing, skipped."""
    result: dict[str, str] = {}
    for role, password in passwords.items():
        if not password:
            result[role] = "skipped"
            continue
        row = connection.execute(
            text("SELECT rolpassword FROM pg_authid WHERE rolname = :role"), {"role": role}
        ).first()
        if row is None:
            result[role] = "missing"
            continue
        if verifier_matches(row.rolpassword, password):
            result[role] = "unchanged"
            continue
        # ALTER ROLE kennt an dieser Stelle keine gebundenen Parameter. Rollenname aus der festen Liste
        # APP_ROLE_PASSWORD_ENV, Verifier nur aus Base64-Zeichen, '$' und ':' (kein Anführungszeichen).
        # exec_driver_sql statt text(): text() hielte «:…» im Verifier für Bind-Parameter (Release-Probe
        # 1.9.1). Ohne Parameter ersetzt psycopg nichts. Fehlertexte enthielten das SQL samt Verifier -
        # daher nur Rolle und Fehlerart weitergeben.
        verifier = scram_verifier(password)
        try:
            connection.exec_driver_sql(f"ALTER ROLE {role} PASSWORD '{verifier}'")  # sql-ok: Rolle aus fester Liste, Verifier ohne Quote-Zeichen
        except Exception as exc:  # noqa: BLE001 - Meldung ohne SQL-Text (enthielte den Verifier)
            raise RoleSyncError(f"ALTER ROLE {role} failed ({type(exc).__name__})") from None
        result[role] = "changed"
    return result


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args != ["sync"]:
        print("Usage: python -m app.db_role_passwords sync", file=sys.stderr)
        return 1
    passwords = {role: _env_secret(env_name) for role, env_name in APP_ROLE_PASSWORD_ENV.items()}
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    try:
        with engine.begin() as connection:
            result = sync_role_passwords(connection, passwords)
    except RoleSyncError as exc:
        print(f"    FEHLER: {exc}", file=sys.stderr)
        return 1
    for role, state in result.items():
        label = {
            "changed": "Passwort neu gesetzt",
            "unchanged": "unverändert",
            "missing": "Rolle fehlt (legt die Migration an)",
            "skipped": "kein Passwort konfiguriert",
        }[state]
        print(f"    {role}: {label}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
