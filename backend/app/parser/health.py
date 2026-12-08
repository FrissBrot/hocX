"""Healthcheck des parser-worker (Docker): ein ``ping`` über den Socket, der einen Kindprozess
startet - prüft also auch, dass die Sandbox (Landlock, seccomp, rlimits) Python und die Bibliotheken
laden lässt. Nur Standardbibliothek über protocol.py.

    python -m app.parser.health
"""

from __future__ import annotations

import sys

from app.parser.protocol import ParserError, call_socket


def main() -> int:
    try:
        reply = call_socket("ping", b"\x00", timeout=60.0)
    except ParserError as exc:
        print(f"parser-worker: {exc.code}", file=sys.stderr)
        return 1
    print(f"parser-worker: ok (landlock={reply.result['landlock']}, seccomp={reply.result['seccomp']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
