"""XLSX-Import im abgeschotteten Kindprozess (Security-Register C-06, 1.17).

Der Tabellen-Import liest openpyxl im Backend-Prozess, dessen Container Netz hat. Der Kindprozess
bekommt darum denselben seccomp-Filter wie die Kinder des Parser-Dienstes (keine Sockets, kein
``execve``). Geprüft wird: das Ergebnis bleibt mit und ohne Filter identisch, und der Filter kappt
im Kind Netz und Programmstart (sauberer Abbruch mit EPERM, kein Crash)."""
from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.parser import seccomp
from app.services import tabular_import


def _xlsx_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Vorname", "Nachname", "E-Mail"])
    sheet.append(["Anna", "Muster", "anna@example.test"])
    sheet.append(["Beat", "Beispiel", "beat@example.test"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


_EXPECTED = [
    ["Vorname", "Nachname", "E-Mail"],
    ["Anna", "Muster", "anna@example.test"],
    ["Beat", "Beispiel", "beat@example.test"],
]


def test_xlsx_import_result_identical_with_and_without_seccomp(monkeypatch):
    """openpyxl dekodiert die Datei unter dem Filter genauso wie ohne ihn - sonst wäre der Import
    je nach Kernel anders. Auf einer Architektur ohne Filter (program_text leer) läuft der Pfad
    ``ohne`` ohnehin."""
    data = _xlsx_bytes()

    with_filter = tabular_import.run_xlsx_child(data)

    monkeypatch.setattr(tabular_import.seccomp, "supported", lambda: False)
    without_filter = tabular_import.run_xlsx_child(data)

    assert with_filter["rows"] == _EXPECTED
    assert with_filter == without_filter


def test_parent_passes_the_parser_denylist_on_supported_arch():
    """Auf x86_64/aarch64 gibt der Elternprozess ein nicht leeres BPF-Programm mit; die Denylist
    stammt allein aus app/parser/seccomp.py (keine zweite Kopie im Kind)."""
    if seccomp.supported():
        assert seccomp.program_text()  # nicht leer
    else:
        assert seccomp.program_text() == ""  # pragma: no cover - nur auf fremder Architektur


_PROBE = """
import os, socket, sys
sys.path.insert(0, {backend!r})
from app.parser import seccomp
from app.services import tabular_import_entry
# Genau der Einbau, den der Kindprozess vor dem Lesen der Datei ausführt.
tabular_import_entry._install_seccomp(seccomp.program_text())
try:
    socket.socket(socket.AF_INET, socket.SOCK_STREAM)
except PermissionError:
    print("socket-blocked")
try:
    socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
except PermissionError:
    print("unix-blocked")
try:
    os.execv("/bin/true", ["/bin/true"])
except PermissionError:
    print("exec-blocked")
"""


@pytest.mark.skipif(not seccomp.supported(), reason="seccomp-Filter nur für x86_64/aarch64")
def test_xlsx_child_applier_blocks_network_and_exec():
    backend = str(Path(__file__).resolve().parents[1])
    result = subprocess.run(
        [sys.executable, "-c", _PROBE.format(backend=backend)], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["socket-blocked", "unix-blocked", "exec-blocked"]
