"""Kindprozess des Parser-Dienstes: dekodiert Anfragen von der Standardeingabe, antwortet auf der
Standardausgabe (gleiche Rahmen wie der Socket, protocol.py). Gestartet vom parser-worker
(server.py) unter Landlock und rlimits; hier kommt nach dem Laden der Bibliotheken der seccomp-
Filter dazu. Bearbeitet mehrere Aufträge nacheinander und wird nach ``MAX_JOBS_PER_CHILD`` oder
nach dem ersten Fehler ersetzt.

    python -I child.py

Importiert nichts aus app.core.config, keine Datenbank, keine Secrets; die Umgebung ist bereinigt.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _load_app_package() -> None:
    """Paket ``app`` direkt aus seinem Ordner laden (wie services/documents/sandbox_entry.py): unter
    Landlock ist nur der Code-Ordner lesbar, nicht ``/app`` mit den Speicherpfaden."""
    import importlib.util

    package_dir = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("app", package_dir / "__init__.py", submodule_search_locations=[str(package_dir)])
    module = importlib.util.module_from_spec(spec)
    sys.modules["app"] = module
    spec.loader.exec_module(module)


def _preload() -> None:
    """Alles laden, was eine Operation braucht - danach öffnet der Prozess keine Bibliotheken mehr
    nach (seccomp verbietet z. B. execve, das ctypes.util.find_library nutzen würde)."""
    import imagehash  # noqa: F401
    import numpy  # noqa: F401
    import pdfplumber  # noqa: F401
    from docx import Document  # noqa: F401
    from PIL import Image
    from scipy import ndimage  # noqa: F401

    import app.parser.ops  # noqa: F401
    import app.parser.ops.documents  # noqa: F401
    import app.parser.ops.privacy  # noqa: F401

    Image.init()


def main() -> int:
    # Antworten gehen über einen eigenen Deskriptor; fd 1 zeigt auf stderr. So kann keine Bibliothek
    # (oder ein print) mit zufälliger Ausgabe den Antwortstrom verderben.
    protocol_out = os.fdopen(os.dup(1), "wb", buffering=0)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    _load_app_package()
    _preload()
    from app.parser import protocol, seccomp
    from app.parser.ops import run
    from app.parser.ops.images import OpError

    seccomp_active = False
    if os.environ.get("HOCX_PARSER_SECCOMP", "1") == "1":
        seccomp_active = seccomp.install()
    landlock_active = os.environ.get("HOCX_PARSER_LANDLOCK") == "1"

    stdin = sys.stdin.buffer
    stdout = protocol_out
    # Bereit: Bibliotheken geladen, Sandbox aktiv (erst danach läuft die Zeitgrenze eines Auftrags)
    stdout.write(protocol.encode_frame({"ok": True, "result": {"ready": True}}))
    while True:
        try:
            header, blobs = protocol.read_frame(stdin.read, max_header=protocol.MAX_REQUEST_HEADER_BYTES, max_blob_total=protocol.MAX_INPUT_BYTES)
        except protocol.ProtocolError:
            return 0  # Eingabe geschlossen: Dienst ersetzt bzw. beendet diesen Prozess
        try:
            op, params, data = protocol.check_request(header, blobs)
            if op == "ping":
                response = protocol.encode_frame(
                    {"ok": True, "result": {"version": protocol.PROTOCOL_VERSION, "landlock": landlock_active, "seccomp": seccomp_active}}
                )
            else:
                result, out_blobs = run(op, params, data)
                if sum(len(blob) for blob in out_blobs) > protocol.MAX_OUTPUT_BYTES:
                    raise OpError("too_large", "Ergebnis zu gross")
                protocol.validate_result(op, result, out_blobs)
                head = protocol.encode_head({"ok": True, "result": result}, [len(blob) for blob in out_blobs])
                if len(head) > protocol.MAX_RESPONSE_HEADER_BYTES:
                    raise OpError("too_large", "Ergebnis zu umfangreich")
                response = b"".join([head, *out_blobs])
        except OpError as exc:
            response = protocol.encode_frame({"ok": False, "error": exc.code if exc.code in protocol.ERROR_CODES else "internal", "message": str(exc)[:200]})
        except protocol.ProtocolError as exc:
            response = protocol.encode_frame({"ok": False, "error": "bad_request", "message": str(exc)[:200]})
        except Exception as exc:  # noqa: BLE001 - nur Fehlertyp, nie Dateiinhalt
            print(f"parser-child: {type(exc).__name__}", file=sys.stderr, flush=True)
            response = protocol.encode_frame({"ok": False, "error": "internal", "message": type(exc).__name__})
        view = memoryview(response)
        while view:
            written = stdout.write(view)
            view = view[written:]


if __name__ == "__main__":
    sys.exit(main())
