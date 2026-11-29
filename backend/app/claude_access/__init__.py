"""Claude-Zugriff: MCP-Connector, nur lesend (hocX 1.8.0).

Aufbau (Plan audit-reports/plans/2026-11-28-claude-zugriff-mcp-plan.md):

- ``constants``     Bereiche, Lese-Allowlist, Grenzwerte
- ``config_schema`` validierte Konfiguration einer Verbindung (Filter je Bereich)
- ``settings_service`` Freigabe des Vereins, Benutzerzustand, globaler Notschalter
- ``connections``   Verbindungen anlegen/ändern/widerrufen (REST-API der Haupt-App)
- ``tokens``        Zugriffs-/Refresh-Tokens (nur Hash), Rotation, Wiederverwendung
- ``policy``        Durchsetzung je Aufruf: Token → Verbindung → Konto → Schalter → RLS → Rechte
- ``limits``        Mengenlimits je Verbindung (Redis)
- ``access_log``    datensparsames Zugriffsprotokoll
- ``oauth`` / ``cimd`` / ``consent`` OAuth-Server (Metadaten, Authorize, Token, Widerruf)
- ``connector_app`` eigene FastAPI-App des Containers ``claude-connector`` (nur OAuth + /mcp)
- ``mcp_server``    MCP-SDK (Streamable HTTP, zustandslos) und Werkzeug-Registry
- ``tools/``        Werkzeuge: kein eigenes SQL, keine Modelle (AST-Test), Ausgabe nur über ``policy.emit``
- ``sources/``      Datenzugriff der Werkzeuge über bestehende Services
- ``render``        Protokoll als Markdown aus ``element_blocks`` (Finanzen/Bussen fest ausgeschlossen)
- ``masking``       Namensmaskierung

Die Haupt-App bindet nur die REST-Routen (``app/api/routes/claude_access.py``) ein; OAuth- und
MCP-Endpunkte gibt es ausschliesslich im eigenen Container.
"""
