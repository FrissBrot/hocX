"""Umschlüsseln (M5/F-05) und Abgleich der Rollenpasswörter - ohne Datenbank (Fake-Verbindung)."""
from __future__ import annotations

import ast
import base64
import hashlib
import hmac
import re
import secrets
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from app import db_role_passwords, secret_rotation_cli
from app.core import secret_crypto
from app.core.config import settings

APP_DIR = Path(__file__).resolve().parents[1] / "app"


def test_inventory_covers_every_encrypt_secret_column():
    """Jede Spalte, die encrypt_secret schreibt, muss rekey-data kennen - sonst bliebe sie nach einer
    Rotation mit dem alten Schlüssel zurück."""
    pattern = re.compile(r"""["']?(\w+_encrypted)["']?\s*[=:]\s*encrypt_secret\(""")
    written: set[str] = set()
    for path in APP_DIR.rglob("*.py"):
        written |= set(pattern.findall(path.read_text(encoding="utf-8")))
    known = {entry.column for entry in secret_rotation_cli.ENCRYPTED_COLUMNS}
    assert written and written <= known, written - known


def test_inventory_tables_exist_in_models():
    models = "\n".join(p.read_text(encoding="utf-8") for p in (APP_DIR / "models").glob("*.py"))
    for entry in secret_rotation_cli.ENCRYPTED_COLUMNS:
        assert f'__tablename__ = "{entry.table}"' in models, entry
        assert f"    {entry.column}:" in models, entry


class _FakeConnection:
    def __init__(self, rows):
        self.rows = {row.id: row.value for row in rows}
        self.updates = []

    def execute(self, statement, params=None):
        sql = str(statement)
        if sql.startswith("SELECT"):
            return SimpleNamespace(all=lambda: [SimpleNamespace(id=k, value=v) for k, v in self.rows.items()])
        assert sql.startswith("UPDATE") and ":new" in sql and ":old" in sql
        if self.rows.get(params["id"]) == params["old"]:
            self.rows[params["id"]] = params["new"]
            self.updates.append(params["id"])
            return SimpleNamespace(rowcount=1)
        return SimpleNamespace(rowcount=0)


def test_rekey_column(monkeypatch):
    old_key, new_key, foreign = (Fernet.generate_key().decode() for _ in range(3))
    monkeypatch.setattr(settings, "data_encryption_key", old_key)
    monkeypatch.setattr(settings, "data_encryption_key_previous", "")
    old_token = secret_crypto.encrypt_secret("a")
    monkeypatch.setattr(settings, "data_encryption_key", new_key)
    monkeypatch.setattr(settings, "data_encryption_key_previous", old_key)
    current_token = secret_crypto.encrypt_secret("b")
    unreadable = Fernet(foreign).encrypt(b"c").decode()
    rows = [SimpleNamespace(id=1, value=old_token), SimpleNamespace(id=2, value=current_token),
            SimpleNamespace(id=3, value=unreadable), SimpleNamespace(id=4, value="klartext")]
    entry = secret_rotation_cli.ENCRYPTED_COLUMNS[0]

    check = secret_rotation_cli.rekey_column(_FakeConnection(rows), entry, check_only=True)
    assert (check.rekeyed, check.pending, check.unreadable, check.plaintext, check.readable) == (0, 1, 1, 1, 2)

    connection = _FakeConnection(rows)
    report = secret_rotation_cli.rekey_column(connection, entry, check_only=False)
    assert (report.rekeyed, report.pending, report.unreadable, report.plaintext, report.readable) == (1, 0, 1, 1, 2)
    assert connection.updates == [1]
    assert Fernet(new_key).decrypt(connection.rows[1].encode()) == b"a"
    assert connection.rows[2] == current_token and connection.rows[3] == unreadable


def test_rekey_sql_only_uses_inventory_identifiers():
    source = (APP_DIR / "secret_rotation_cli.py").read_text(encoding="utf-8")
    for entry in secret_rotation_cli.ENCRYPTED_COLUMNS:
        assert re.fullmatch(r"[a-z_]+", entry.table) and re.fullmatch(r"[a-z_]+", entry.column)
    assert "sql-ok" in source


# --- Rollenpasswörter ------------------------------------------------------------------------------


def _postgres_style_verifier(password: str, salt: bytes, iterations: int = 4096) -> str:
    """Unabhängige Referenz nach RFC 5802/7677 (wie PostgreSQL scram_build_secret)."""
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    stored = hashlib.sha256(hmac.new(salted, b"Client Key", hashlib.sha256).digest()).digest()
    server = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    enc = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"SCRAM-SHA-256${iterations}:{enc(salt)}${enc(stored)}:{enc(server)}"


def test_scram_verifier_format_and_match():
    salt = secrets.token_bytes(16)
    password = secrets.token_hex(32)
    verifier = db_role_passwords.scram_verifier(password, salt=salt)
    assert verifier == _postgres_style_verifier(password, salt)
    assert "'" not in verifier
    assert db_role_passwords.verifier_matches(verifier, password)
    assert not db_role_passwords.verifier_matches(verifier, password + "x")
    assert not db_role_passwords.verifier_matches("md5abc", password)
    assert not db_role_passwords.verifier_matches(None, password)
    assert not db_role_passwords.verifier_matches("SCRAM-SHA-256$kaputt", password)


class _RoleConnection:
    def __init__(self, stored, fail=False):
        self.stored = stored
        self.altered = []
        self.fail = fail

    def execute(self, statement, params=None):
        sql = str(statement)
        if sql.startswith("SELECT rolpassword"):
            role = params["role"]
            return SimpleNamespace(first=lambda: SimpleNamespace(rolpassword=self.stored[role]) if role in self.stored else None)
        raise AssertionError(f"unerwartetes SQL über text(): {sql}")

    def exec_driver_sql(self, sql):
        # ALTER ROLE geht ohne SQLAlchemy-Bind-Verarbeitung an den Treiber (Verifier enthält «:»)
        match = re.fullmatch(r"ALTER ROLE (\w+) PASSWORD '([^']+)'", sql)
        assert match, sql
        if self.fail:
            raise RuntimeError(f"boom {sql}")
        self.altered.append(match.group(1))
        self.stored[match.group(1)] = match.group(2)
        return SimpleNamespace()


def test_sync_role_passwords_changes_only_what_differs():
    same, new = secrets.token_hex(32), secrets.token_hex(32)
    connection = _RoleConnection({
        "hocx_app": db_role_passwords.scram_verifier(same),
        "hocx_abgabebox": db_role_passwords.scram_verifier(secrets.token_hex(32)),
        "hocx_photo_worker": "md5deadbeef",
    })
    result = db_role_passwords.sync_role_passwords(connection, {
        "hocx_app": same, "hocx_abgabebox": new, "hocx_photo_worker": new, "hocx_geo": new, "hocx_x": None,
    })
    assert result == {"hocx_app": "unchanged", "hocx_abgabebox": "changed", "hocx_photo_worker": "changed",
                      "hocx_geo": "missing", "hocx_x": "skipped"}
    assert connection.altered == ["hocx_abgabebox", "hocx_photo_worker"]
    assert db_role_passwords.verifier_matches(connection.stored["hocx_abgabebox"], new)
    # zweiter Lauf: nichts mehr zu tun
    again = db_role_passwords.sync_role_passwords(connection, {"hocx_abgabebox": new})
    assert again == {"hocx_abgabebox": "unchanged"}


def test_role_names_come_from_the_fixed_list():
    from app.backup.restore_core import APP_ROLE_PASSWORD_ENV

    tree = ast.parse((APP_DIR / "db_role_passwords.py").read_text(encoding="utf-8"))
    assert any(isinstance(n, ast.ImportFrom) and any(a.name == "APP_ROLE_PASSWORD_ENV" for a in n.names) for n in ast.walk(tree))
    assert set(APP_ROLE_PASSWORD_ENV) == {"hocx_app", "hocx_abgabebox", "hocx_photo_worker", "hocx_geo", "hocx_connector", "hocx_platform_admin"}


@pytest.mark.parametrize("argv", [[], ["sync", "x"], ["foo"]])
def test_role_password_cli_usage(argv):
    assert db_role_passwords.main(argv) == 1


class _EngineFor:
    """Fake-Engine für rekey_data: eine Tabelle (die erste im Inventar) mit den gegebenen Werten."""

    def __init__(self, values):
        self.connection = _FakeConnection([SimpleNamespace(id=i, value=v) for i, v in enumerate(values)])
        table = secret_rotation_cli.ENCRYPTED_COLUMNS[0].table
        original = self.connection.execute

        def execute(statement, params=None):
            if "information_schema" in str(statement):
                return [(table,)]
            return original(statement, params)

        self.connection.execute = execute

    def begin(self):
        return self

    def __enter__(self):
        return self.connection

    def __exit__(self, *exc):
        return False


def test_rekey_data_exit_codes(monkeypatch):
    """0 = alles lesbar, 2 = einzelne unlesbar, 3 = nichts lesbar (falscher Schlüssel: Deploy bricht ab)."""
    key, other = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "data_encryption_key", key)
    monkeypatch.setattr(settings, "data_encryption_key_previous", "")
    good = Fernet(key).encrypt(b"a").decode()
    bad = Fernet(other).encrypt(b"b").decode()
    assert secret_rotation_cli.rekey_data(check_only=True, engine=_EngineFor([good, "klartext"])) == 0
    assert secret_rotation_cli.rekey_data(check_only=True, engine=_EngineFor([good, bad])) == 2
    assert secret_rotation_cli.rekey_data(check_only=True, engine=_EngineFor([bad, bad])) == 3
    assert secret_rotation_cli.rekey_data(check_only=True, engine=_EngineFor([])) == 0


def test_alter_role_error_hides_sql_and_verifier():
    connection = _RoleConnection({"hocx_app": "md5x"}, fail=True)
    with pytest.raises(db_role_passwords.RoleSyncError) as info:
        db_role_passwords.sync_role_passwords(connection, {"hocx_app": secrets.token_hex(32)})
    assert "SCRAM" not in str(info.value) and "hocx_app" in str(info.value)
    assert info.value.__cause__ is None


def test_alter_role_statement_survives_sqlalchemy_text_rules():
    """Release-Probe 1.9.1: über text() hielt SQLAlchemy «:…» im Verifier für Bind-Parameter."""
    from sqlalchemy import text

    verifier = db_role_passwords.scram_verifier(secrets.token_hex(32))
    assert ":" in verifier
    # text() liest «=:Wort» (StoredKey endet auf «=») als Bind-Parameter, aber nur wenn der ServerKey
    # mit einem Buchstaben beginnt - bei einem zufälligen Verifier also nur manchmal. Darum mit einem
    # festen Beispiel im selben Format prüfen, dass der alte Weg scheitern kann.
    sample = "SCRAM-SHA-256$4096:c2FsdA==$U3RvcmVkS2V5U3RvcmVkS2V5U3RvcmVkS2V5U3Q=:U2VydmVyS2V5"
    assert text(f"ALTER ROLE hocx_app PASSWORD '{sample}'").compile().params  # der alte Weg scheiterte
    source = (APP_DIR / "db_role_passwords.py").read_text(encoding="utf-8")
    assert 'connection.exec_driver_sql(f"ALTER ROLE' in source
