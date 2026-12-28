"""Umschlüsseln gespeicherter Geheimnisse nach einer Rotation von DATA_ENCRYPTION_KEY bzw.
STORAGE_CREDENTIALS_KEY (Security-Audit 2026-11-28, M5/F-03/F-05; RUNBOOK «Secrets rotieren»).

    python -m app.secret_rotation_cli rekey-data [--check]
    python -m app.secret_rotation_cli rekey-storage [--check]

``rekey-storage`` (1.20, Register F-05): Zugangsdaten der Speicherprofile (``storage_profile.*_enc``),
die noch mit STORAGE_CREDENTIALS_KEY_PREVIOUS verschlüsselt sind, auf STORAGE_CREDENTIALS_KEY
umschlüsseln. Gleiche Exit-Codes wie ``rekey-data``.

Läuft im Einmal-Dienst ``migrate`` (Owner-URL, sieht alle Mandanten ohne Row-Level-Security;
deploy.sh ruft ihn nach der Migration auf, solange DATA_ENCRYPTION_KEY_PREVIOUS gesetzt ist).
Jeder Wert, der noch mit DATA_ENCRYPTION_KEY_PREVIOUS verschlüsselt ist, wird mit
DATA_ENCRYPTION_KEY neu verschlüsselt (bedingtes UPDATE: ein gleichzeitig geänderter Wert bleibt
unangetastet und wird beim nächsten Lauf erfasst). ``--check`` zählt nur.

Ausgabe nur Tabellen, Spalten und Anzahlen, nie Werte. Exit-Code 0 = alles mit dem aktuellen
Schlüssel lesbar; 2 = einzelne Werte, die keiner der Schlüssel öffnet, oder (mit --check) noch
umzuschlüsselnde Werte; 3 = es gibt verschlüsselte Werte, aber keiner ist lesbar - der konfigurierte
Schlüssel ist falsch (deploy.sh bricht dann vor dem Start der Dienste ab).
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass

from sqlalchemy import create_engine, text

from app.core.config import settings
from app.core.objstore_client import StorageConfigError, credential_needs_rekey, rekey_credential
from app.core.secret_crypto import SecretDecryptionError, looks_encrypted, needs_rekey, rekey_secret


@dataclass(frozen=True)
class EncryptedColumn:
    table: str
    column: str


# Alle Spalten, die app/core/secret_crypto.encrypt_secret schreibt.
# tests/test_secret_rotation_cli.py prüft, dass jede encrypt_secret-Zuweisung im Code hier steht.
ENCRYPTED_COLUMNS: tuple[EncryptedColumn, ...] = (
    EncryptedColumn("user_mfa_factor", "secret_encrypted"),
    EncryptedColumn("calendar_feed", "token_encrypted"),
    EncryptedColumn("tenant_data_export", "password_encrypted"),
    EncryptedColumn("finance_archive_export", "password_encrypted"),
    EncryptedColumn("caldav_profile_ticket", "secret_encrypted"),
    EncryptedColumn("platform_notification_settings", "ntfy_token_encrypted"),
    EncryptedColumn("platform_notification_settings", "status_token_encrypted"),
    EncryptedColumn("platform_notification_settings", "smtp_password_encrypted"),
)


@dataclass
class ColumnReport:
    rekeyed: int = 0
    pending: int = 0
    unreadable: int = 0
    plaintext: int = 0
    readable: int = 0


def rekey_column(connection, entry: EncryptedColumn, *, check_only: bool) -> ColumnReport:
    report = ColumnReport()
    rows = connection.execute(
        text(f"SELECT id, {entry.column} AS value FROM public.{entry.table} WHERE {entry.column} IS NOT NULL")  # sql-ok: Tabelle/Spalte aus ENCRYPTED_COLUMNS
    ).all()
    for row in rows:
        if not looks_encrypted(row.value):
            report.plaintext += 1
            continue
        if not needs_rekey(row.value):
            report.readable += 1
            continue
        try:
            new_value = rekey_secret(row.value)
        except SecretDecryptionError:
            report.unreadable += 1
            continue
        report.readable += 1
        if check_only:
            report.pending += 1
            continue
        result = connection.execute(
            text(f"UPDATE public.{entry.table} SET {entry.column} = :new WHERE id = :id AND {entry.column} = :old"),  # sql-ok: Tabelle/Spalte aus ENCRYPTED_COLUMNS
            {"new": new_value, "id": row.id, "old": row.value},
        )
        report.rekeyed += result.rowcount
    return report


def rekey_data(*, check_only: bool, engine=None) -> int:
    if not settings.data_encryption_key.strip():
        print("DATA_ENCRYPTION_KEY fehlt in diesem Prozess.", file=sys.stderr)
        return 2
    engine = engine or create_engine(settings.database_url, pool_pre_ping=True)
    problems = unreadable = readable = 0
    with engine.begin() as connection:
        existing = {
            name for (name,) in connection.execute(
                text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
            )
        }
        for entry in ENCRYPTED_COLUMNS:
            if entry.table not in existing:
                continue
            report = rekey_column(connection, entry, check_only=check_only)
            print(
                f"{entry.table}.{entry.column}: umgeschlüsselt {report.rekeyed}, offen {report.pending}, "
                f"unlesbar {report.unreadable}, unverschlüsselt {report.plaintext}"
            )
            problems += report.unreadable + report.pending
            unreadable += report.unreadable
            readable += report.readable
    if unreadable and not readable:
        print(
            "Kein gespeichertes Geheimnis ist mit DATA_ENCRYPTION_KEY/_PREVIOUS lesbar - falscher Schlüssel in .env?",
            file=sys.stderr,
        )
        return 3
    if problems:
        print(
            "Nicht alles ist mit DATA_ENCRYPTION_KEY lesbar - DATA_ENCRYPTION_KEY_PREVIOUS noch nicht leeren.",
            file=sys.stderr,
        )
        return 2
    print("Alle gespeicherten Geheimnisse sind mit DATA_ENCRYPTION_KEY verschlüsselt.")
    return 0


# Spalten mit Zugangsdaten der Speicherprofile (objstore_client.encrypt_credential, STORAGE_CREDENTIALS_KEY)
STORAGE_COLUMNS: tuple[str, ...] = (
    "access_key_enc", "secret_key_enc", "restricted_access_key_enc", "restricted_secret_key_enc",
    "readonly_access_key_enc", "readonly_secret_key_enc",
)


def rekey_storage(*, check_only: bool, engine=None) -> int:
    current = settings.storage_credentials_key
    previous = settings.storage_credentials_key_previous or None
    if not current or len(current) < 32:
        print("STORAGE_CREDENTIALS_KEY fehlt in diesem Prozess.", file=sys.stderr)
        return 2
    engine = engine or create_engine(settings.database_url, pool_pre_ping=True)
    totals = {"rekeyed": 0, "pending": 0, "unreadable": 0, "readable": 0}
    with engine.begin() as connection:
        rows = connection.execute(text(f"SELECT id, {', '.join(STORAGE_COLUMNS)} FROM public.storage_profile")).all()  # sql-ok: feste Spaltenliste
        for row in rows:
            for column in STORAGE_COLUMNS:
                value = getattr(row, column)
                if not value:
                    continue
                if not credential_needs_rekey(value, current):
                    totals["readable"] += 1
                    continue
                try:
                    new_value = rekey_credential(value, current, previous)
                except StorageConfigError:
                    totals["unreadable"] += 1
                    continue
                totals["readable"] += 1
                if check_only:
                    totals["pending"] += 1
                    continue
                result = connection.execute(
                    text(f"UPDATE public.storage_profile SET {column} = :new, updated_at = now() WHERE id = :id AND {column} = :old"),  # sql-ok: Spalte aus STORAGE_COLUMNS
                    {"new": new_value, "id": row.id, "old": value},
                )
                totals["rekeyed"] += result.rowcount
    print(
        f"storage_profile: umgeschlüsselt {totals['rekeyed']}, offen {totals['pending']}, unlesbar {totals['unreadable']}"
    )
    if totals["unreadable"] and not totals["readable"]:
        print("Keine Zugangsdaten sind mit STORAGE_CREDENTIALS_KEY/_PREVIOUS lesbar - falscher Schlüssel in .env?", file=sys.stderr)
        return 3
    if totals["unreadable"] or totals["pending"]:
        print("Nicht alles ist mit STORAGE_CREDENTIALS_KEY lesbar - STORAGE_CREDENTIALS_KEY_PREVIOUS noch nicht leeren.", file=sys.stderr)
        return 2
    print("Alle Zugangsdaten der Speicherprofile sind mit STORAGE_CREDENTIALS_KEY verschlüsselt.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.secret_rotation_cli")
    sub = parser.add_subparsers(dest="command", required=True)
    rekey = sub.add_parser("rekey-data", help="Gespeicherte Geheimnisse auf DATA_ENCRYPTION_KEY umschlüsseln")
    rekey.add_argument("--check", action="store_true", help="nur zählen, nichts ändern")
    storage = sub.add_parser("rekey-storage", help="Zugangsdaten der Speicherprofile auf STORAGE_CREDENTIALS_KEY umschlüsseln")
    storage.add_argument("--check", action="store_true", help="nur zählen, nichts ändern")
    args = parser.parse_args(argv)
    if args.command == "rekey-data":
        return rekey_data(check_only=args.check)
    if args.command == "rekey-storage":
        return rekey_storage(check_only=args.check)
    return 1


if __name__ == "__main__":
    sys.exit(main())
