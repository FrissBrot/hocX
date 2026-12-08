"""parser-worker (1.14, Security-Register C-06): der einzige Dienst, der nicht vertrauenswürdige
Bilder und Dokumente dekodiert (app/parser/). Ohne Netz (network_mode: none), ohne Datenbank, ohne
Secrets; erreichbar nur über den Unix-Socket ``PARSER_SOCKET_PATH`` im gemeinsamen Verzeichnis.
Meldet sich nicht über /admin/jobs (keine Datenbank) - die Erreichbarkeit prüft das Backend in
/admin/system (Prüfung ``parser_service``) und Docker über den Healthcheck (``app.parser.health``)."""

from __future__ import annotations

import logging

from app.parser.server import serve


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    serve()


if __name__ == "__main__":
    main()
