"""Gemeinsamer Test-Helfer (Abgabebox, Foto-Worker): startet den echten Parser-Dienst
(backend/app/parser, 1.14, C-06) als Unterprozess, falls PARSER_SOCKET_PATH nicht schon auf einen
laufenden Dienst zeigt (docker-compose.tests.yml: parser-worker-test). Wird per Pfad geladen, weil
beide Dienste ein eigenes Paket ``app`` haben."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def start_parser_service(backend_dir: Path):
    """Gibt (Prozess oder None, Socket-Pfad) zurück; setzt PARSER_SOCKET_PATH für den Testprozess."""
    if os.environ.get("PARSER_SOCKET_PATH"):
        return None, os.environ["PARSER_SOCKET_PATH"]
    if not (backend_dir / "app" / "parser" / "server.py").is_file():
        return None, ""
    socket_path = str(Path(tempfile.mkdtemp(prefix="hocx-parser-test-")) / "parser.sock")
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": tempfile.gettempdir(),
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(backend_dir),
        "PARSER_SOCKET_PATH": socket_path,
        "HOCX_PROCESS_KIND": "parser-worker",
        "HOCX_ENVIRONMENT": "development",
    }
    process = subprocess.Popen([sys.executable, "-m", "app.workers.parser_worker"], cwd=backend_dir, env=env)
    deadline = time.monotonic() + 60
    while not Path(socket_path).exists():
        if process.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError("Parser-Dienst für die Tests startete nicht")
        time.sleep(0.1)
    os.environ["PARSER_SOCKET_PATH"] = socket_path
    return process, socket_path


def stop_parser_service(process) -> None:
    if process is None:
        return
    process.terminate()
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
