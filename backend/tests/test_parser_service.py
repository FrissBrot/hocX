"""Parser-Dienst (1.14, Security-Register C-06): echter Dienst mit Unix-Socket, Kindprozessen,
Landlock und seccomp - Belege für die Sicherheitsseite («Bilder und Dokumente in einem eigenen
Dienst ohne Netz, Datenbank und Zugangsdaten»)."""

from __future__ import annotations

import io
import os
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from PIL import Image

from app.parser import protocol, seccomp, server
from app.services.documents import landlock

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Parser-Dienst nur unter Linux")


def _jpeg(width: int = 64, height: int = 48, color=(200, 30, 30)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="JPEG")
    return buffer.getvalue()


@pytest.fixture(scope="module")
def parser_socket(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("parser") / "parser.sock")
    ready, stop = threading.Event(), threading.Event()
    thread = threading.Thread(target=server.serve, kwargs={"path": path, "ready": ready, "stop": stop}, daemon=True)
    thread.start()
    assert ready.wait(30)
    yield path
    stop.set()
    thread.join(30)


def test_ping_runs_child_with_sandbox(parser_socket):
    reply = protocol.call_socket("ping", b"\x00", path=parser_socket)
    assert reply.result["version"] == protocol.PROTOCOL_VERSION
    assert reply.result["landlock"] is landlock.available()
    assert reply.result["seccomp"] is seccomp.supported()


def test_thumbnail_and_metadata_roundtrip(parser_socket):
    reply = protocol.call_socket("thumbnail", _jpeg(1000, 500), {"max_dimension": 480, "quality": 78}, path=parser_socket)
    assert (reply.result["width"], reply.result["height"]) == (1000, 500)
    with Image.open(io.BytesIO(reply.blobs[0])) as thumb:
        assert thumb.format == "JPEG" and max(thumb.size) == 480
    meta = protocol.call_socket("metadata", _jpeg(), path=parser_socket)
    assert meta.result["width"] == 64 and meta.result["format"] == "JPEG"


def test_unreadable_file_is_rejected_not_failed(parser_socket):
    with pytest.raises(protocol.ParserRejected) as excinfo:
        protocol.call_socket("thumbnail", b"not an image at all", path=parser_socket)
    assert excinfo.value.code == "unreadable"


def test_pixel_limit_is_enforced_in_service(parser_socket):
    buffer = io.BytesIO()
    Image.new("1", (10_000, 9_000)).save(buffer, format="PNG")  # 90 MP, wenige KB
    with pytest.raises(protocol.ParserRejected) as excinfo:
        protocol.call_socket("thumbnail", buffer.getvalue(), path=parser_socket)
    assert excinfo.value.code == "too_large"


def test_word_import_returns_raw_structure(parser_socket):
    from docx import Document

    document = Document()
    document.add_heading("Traktanden", level=1)
    document.add_paragraph("Begrüssung")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Name"
    table.cell(1, 0).text = "Anna"
    buffer = io.BytesIO()
    document.save(buffer)
    reply = protocol.call_socket("word_import", buffer.getvalue(), path=parser_socket)
    assert reply.result["kind"] == "docx"
    kinds = [item["t"] for item in reply.result["items"]]
    assert kinds == ["p", "p", "table"]
    assert reply.result["items"][0]["style"].lower().startswith("heading")


def test_unknown_operation_and_oversized_header_are_refused(parser_socket):
    with pytest.raises(ValueError):
        protocol.call_socket("open_path", b"x", path=parser_socket)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.connect(parser_socket)
        connection.sendall(protocol.MAGIC + struct.pack(">I", protocol.MAX_REQUEST_HEADER_BYTES + 1))
        connection.shutdown(socket.SHUT_WR)
        header, _ = protocol.read_frame(connection.recv, max_header=protocol.MAX_RESPONSE_HEADER_BYTES, max_blob_total=0)
    assert header == {"ok": False, "error": "bad_request", "message": "Kopf zu gross", "blobs": []}


def test_paths_are_never_accepted_as_parameters(parser_socket):
    with pytest.raises(protocol.ProtocolError):
        protocol.validate_params({"path": "/" + "a" * 100})
    with pytest.raises(protocol.ProtocolError):
        protocol.validate_params({"nested": {"x": 1}})


def test_children_are_recycled(parser_socket, monkeypatch):
    monkeypatch.setattr(server, "MAX_JOBS_PER_CHILD", 1)
    for _ in range(3):
        assert protocol.call_socket("probe", _jpeg(), path=parser_socket).result["format"] == "JPEG"


def test_service_unavailable_is_reported_as_such(tmp_path):
    with pytest.raises(protocol.ParserUnavailable):
        protocol.call_socket("probe", _jpeg(), path=str(tmp_path / "missing.sock"))


def test_result_schema_is_validated():
    with pytest.raises(protocol.ProtocolError):
        protocol.validate_result("thumbnail", {"width": 10}, [b"x"])
    with pytest.raises(protocol.ProtocolError):
        protocol.validate_result("decode_rgb", {"width": 2, "height": 2}, [b"\x00" * 5])
    with pytest.raises(protocol.ProtocolError):
        protocol.validate_result("phash", {"hash": "../etc"}, [])


# ── Sandbox der Kindprozesse ────────────────────────────────────────────────────────────────────

_SECCOMP_PROBE = """
import os, socket, sys
sys.path.insert(0, {backend!r})
from app.parser import seccomp
assert seccomp.install()
try:
    socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
except PermissionError:
    print("socket-blocked")
try:
    os.execv("/bin/true", ["/bin/true"])
except PermissionError:
    print("exec-blocked")
"""


@pytest.mark.skipif(not seccomp.supported(), reason="seccomp-Filter nur für x86_64/aarch64")
def test_seccomp_blocks_sockets_and_exec():
    backend = str(Path(__file__).resolve().parents[1])
    result = subprocess.run([sys.executable, "-c", _SECCOMP_PROBE.format(backend=backend)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["socket-blocked", "exec-blocked"]


def test_seccomp_program_shape():
    for machine in ("x86_64", "aarch64"):
        program = seccomp.build_program(machine)
        assert program[-1][3] == seccomp._RET_ERRNO and program[-2][3] == seccomp._RET_ALLOW
        assert len(program) < 100


@pytest.mark.skipif(not landlock.available(), reason="Landlock im Kernel nicht verfügbar")
def test_child_cannot_read_outside_its_sandbox(tmp_path):
    """Ein Kind sieht weder Secrets noch Speicherpfade: derselbe Regelsatz wie für die Kinder des
    Dienstes erlaubt nur Systempfade, den Code und den eigenen Arbeitsordner, kein TCP."""
    secret = tmp_path / "secret.txt"
    secret.write_text("geheim")
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    fd = server.child_ruleset(work_dir)
    probe = (
        "import socket\n"
        f"try:\n    open({str(secret)!r}).read()\nexcept PermissionError:\n    print('file-blocked')\n"
        "try:\n    socket.create_connection(('127.0.0.1', 9), timeout=2)\n"
        "except PermissionError:\n    print('tcp-blocked')\nexcept OSError:\n    print('tcp-other')\n"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=30, cwd=work_dir,
            preexec_fn=lambda: landlock.restrict_self(fd), pass_fds=(fd,),
        )
    finally:
        os.close(fd)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.split()
    assert lines[0] == "file-blocked"
    if landlock.abi_version() >= 4:
        assert lines[1] == "tcp-blocked"


def test_minimal_environment_has_no_secrets(monkeypatch, tmp_path):
    from app.services.documents import sandbox

    monkeypatch.setenv("APP_DATABASE_URL", "postgresql://should-not-leak")
    env = sandbox.minimal_env(tmp_path)
    assert not any("DATABASE" in key or "SECRET" in key for key in env)
    assert os.environ["APP_DATABASE_URL"]


def test_idle_children_are_reaped(tmp_path, monkeypatch):
    pool = server.Pool(1, tmp_path)
    head = protocol.encode_head({"version": protocol.PROTOCOL_VERSION, "op": "ping", "params": {}}, [1])
    try:
        response = pool.handle("ping", [head, b"\x00"])
        assert b'"ok":true' in response
        child = pool.idle.queue[0]
        assert child is not None and child.process.poll() is None
        monkeypatch.setattr(server, "CHILD_IDLE_SECONDS", 0.0)
        pool.reap_idle()
        assert pool.idle.queue[0] is None
        assert child.process.poll() is not None
    finally:
        pool.close()
