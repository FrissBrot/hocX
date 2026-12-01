"""Landlock-Eingrenzung der Dokument-Kindprozesse (document-worker, Security-Audit 2026-11-28 C-01).

Läuft gegen die echten Programme aus dem Backend-Image; ohne Landlock im Kernel (oder ausserhalb
des Images) werden die Tests übersprungen."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from app.core.config import settings
from app.services import document_processing_service as processing
from app.services.documents import formats, landlock, sandbox
from app.services.documents.convert import convert, soffice_binary

FIXTURES = Path(__file__).parent / "fixtures" / "documents"
MB = 1024 * 1024
LIMITS = sandbox.Limits(timeout_seconds=60, memory_bytes=512 * MB)

pytestmark = pytest.mark.skipif(not landlock.available(), reason="Landlock nicht verfügbar")


@pytest.fixture
def layout(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "database_url"
    secret.write_text("postgresql://geheim")
    return work, secret


@pytest.mark.parametrize(
    "confinement", [sandbox.TOOL_CONFINEMENT, sandbox.OFFICE_CONFINEMENT, sandbox.PARSER_CONFINEMENT], ids=["tool", "office", "parser"]
)
def test_confined_child_cannot_read_outside_work_dir(layout, confinement):
    work, secret = layout
    (work / "input.txt").write_text("ok")
    result = sandbox.run(["cat", "input.txt"], work_dir=work, limits=LIMITS, confine=confinement)
    assert result.stdout == b"ok"
    with pytest.raises(sandbox.SandboxError):
        sandbox.run(["cat", str(secret)], work_dir=work, limits=LIMITS, confine=confinement)


def test_office_confinement_allows_sockets_in_tmp_but_no_file_access(layout):
    work, _secret = layout
    planted = Path("/tmp") / f"hocx-landlock-test-{work.parent.name}"
    planted.write_text("fremd")
    try:
        with pytest.raises(sandbox.SandboxError):
            sandbox.run(["cat", str(planted)], work_dir=work, limits=LIMITS, confine=sandbox.OFFICE_CONFINEMENT)
        with pytest.raises(sandbox.SandboxError):
            sandbox.run(["sh", "-c", f"echo x > {planted}"], work_dir=work, limits=LIMITS, confine=sandbox.OFFICE_CONFINEMENT)
        assert planted.read_text() == "fremd"
    finally:
        planted.unlink(missing_ok=True)


def test_parser_confinement_reads_only_the_code_package(layout):
    work, _secret = layout
    code = sandbox.APP_PACKAGE_DIR / "services" / "documents" / "formats.py"
    result = sandbox.run(["cat", str(code)], work_dir=work, limits=LIMITS, confine=sandbox.PARSER_CONFINEMENT)
    assert b"def " in result.stdout
    # Der Ordner darüber (/app im Image: Speicherpfade, alembic, ...) bleibt gesperrt.
    with pytest.raises(sandbox.SandboxError):
        sandbox.run(["ls", str(sandbox.APP_PACKAGE_DIR.parent)], work_dir=work, limits=LIMITS, confine=sandbox.PARSER_CONFINEMENT)


def test_confined_child_cannot_open_tcp_connections(layout):
    if landlock.abi_version() < 4:
        pytest.skip("Landlock ohne Netzregeln (ABI < 4)")
    work, _secret = layout
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        probe = f"import socket; socket.create_connection(('127.0.0.1', {port}), timeout=5)"
        sandbox.run(["python3", "-I", "-c", probe], work_dir=work, limits=LIMITS)
        with pytest.raises(sandbox.SandboxError, match="PermissionError"):
            sandbox.run(["python3", "-I", "-c", probe], work_dir=work, limits=LIMITS, confine=sandbox.TOOL_CONFINEMENT)


def test_document_calls_are_confined(monkeypatch, tmp_path):
    """convert/ocr/preview/Parser geben eine Eingrenzung mit; ohne Landlock fallen sie auf den Stand
    vor 1.9.1 zurück (keine Eingrenzung statt Ausfall)."""
    assert sandbox.document_confinement(sandbox.OFFICE_CONFINEMENT) is sandbox.OFFICE_CONFINEMENT
    monkeypatch.setattr(landlock, "available", lambda: False)
    assert sandbox.document_confinement(sandbox.OFFICE_CONFINEMENT) is False


def test_parser_runs_confined(tmp_path):
    data = (FIXTURES / "sample.docx").read_bytes()
    content = processing._run_parser_sandboxed("docx", formats.DOCX, data, tmp_path)
    assert content["blocks"]


@pytest.mark.skipif(soffice_binary() is None, reason="LibreOffice nicht installiert")
def test_libreoffice_converts_confined(tmp_path):
    pdf = convert(
        (FIXTURES / "sample.docx").read_bytes(), formats.DOCX, target="pdf", work_dir=tmp_path,
        limits=sandbox.Limits(timeout_seconds=120, memory_bytes=3072 * MB),
    )
    assert pdf.startswith(b"%PDF-")


def test_interpreter_outside_usr_is_executable_but_never_the_app_dir(monkeypatch):
    """CI-Runner: Python liegt unter /opt/hostedtoolcache - der Parser braucht die Installation
    (lesen + ausführen). Systempfade, die Wurzel und Vorfahren des Code-Ordners (/app mit den
    Speicherpfaden) kommen nie dazu."""
    monkeypatch.setattr("sys.base_prefix", "/opt/hostedtoolcache/Python/3.14.10/x64")
    monkeypatch.setattr("sys.prefix", str(sandbox.APP_PACKAGE_DIR.parent))
    assert sandbox._interpreter_paths() == ("/opt/hostedtoolcache/Python/3.14.10/x64",)
    monkeypatch.setattr("sys.base_prefix", "/usr/local")
    monkeypatch.setattr("sys.prefix", "/")
    assert sandbox._interpreter_paths() == ()
    # Speicherwurzel unterhalb der Python-Installation: nie freigeben
    monkeypatch.setattr("sys.base_prefix", "/srv/py")
    monkeypatch.setattr(settings, "storage_work_root", "/srv/py/work")
    assert sandbox._interpreter_paths() == ()
