"""Filter einer Claude-Verbindung für die Files-Overview (app/claude_access/sources/photos.py, files.py)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.core.permissions_generated import CLASSIFICATION_CHANNEL_CAPS, CLASSIFICATION_LEVELS

# Harte Grenze (1.15, K4): Claude bekommt höchstens diese Stufe («intern»)
CONNECTOR_MAX_LEVEL: int = CLASSIFICATION_CHANNEL_CAPS["connector"]  # type: ignore[assignment]
# Harte Grenze je Kanal für die Files-Overview (1.19): der Connector immer «intern»; der KI-Assistent
# höchstens «vertraulich» - und das nur, wenn ``AssistantPrincipal.clearance`` es für eine bestätigte Frage
# (Opt-in der Organisation, App-Stufe mit MFA-Nachweis) schon so liefert; ohne Bestätigung ist dessen
# Stufe «intern». Unbekannter Kanal: wie der Connector (fail closed).
CHANNEL_MAX_LEVEL: dict[str, int] = {"connector": CONNECTOR_MAX_LEVEL, "assistant": CLASSIFICATION_LEVELS.index("confidential")}


# Google Drive und Google Fotos gehen nie an Claude, auch nicht mit freigegebenen Cloud-Importen
# (Nutzer-Entscheid 1.10.2: Google API Services User Data Policy, «Limited Use»).
NEVER_RELEASED_IMPORT_SOURCES: tuple[str, ...] = ("google_drive", "google_photos")


@dataclass(frozen=True)
class ConnectorPhotoScope:
    # Quellen der Overview (gallery_upload, protocol_image, submission_upload)
    sources: tuple[str, ...]
    # Tags mit ODER (leer = keine Einschränkung)
    tags_any: tuple[str, ...] = ()
    # Alben und Einzelfotos mit ODER. Beide leer: nur mit ``unrestricted`` (Freigabe «alle») alles,
    # sonst nichts (1.11 Default-Deny, Security-Review 1.11 L2 - scheitert geschlossen, auch wenn ein
    # künftiger Aufrufer die Freigabe nicht vorher prüft)
    album_ids: tuple[uuid.UUID, ...] = ()
    file_ids: tuple[uuid.UUID, ...] = ()
    unrestricted: bool = False
    # Aus Cloud-Diensten (Google, Microsoft, Dropbox, WebDAV) importierte Dateien ausschliessen:
    # Standard blockiert; die Verbindung kann sie ausdrücklich freigeben (Fotos/Dateien, 1.10.2;
    # Datenschutzerklärung, Google API Limited Use). ZIP-/Ordner-Importe sind eigene Uploads.
    exclude_cloud_imports: bool = True
    # Höchste Stufe (K4): Datei selbst und - bei Protokollbildern/-exporten - das Protokoll.
    # Standard ist die Obergrenze des Kanals; ein Aufrufer kann nur enger werden (min).
    max_level: int = CONNECTOR_MAX_LEVEL
    # Kanal des Aufrufers (``ToolContext.channel``) - bestimmt die harte Obergrenze (``ceiling``)
    channel: str = "connector"

    @property
    def ceiling(self) -> int:
        """Höchste Stufe dieser Abfrage: die Stufe des Aufrufers, nie über der Grenze seines Kanals."""
        return min(self.max_level, CHANNEL_MAX_LEVEL.get(self.channel, CONNECTOR_MAX_LEVEL))

    def blocked_import_sources(self) -> tuple[str, ...]:
        """Import-Quellen, deren Dateien nie hinausgehen: Google immer (Nutzer-Entscheid 1.10.2, Google API
        Limited Use), die übrigen Cloud-Anbieter, solange die Verbindung sie nicht freigibt."""
        from app.models.import_entities import IMPORT_PROVIDERS

        return IMPORT_PROVIDERS if self.exclude_cloud_imports else NEVER_RELEASED_IMPORT_SOURCES
    # Quelle «Abgabebox» nur aus diesen Aufträgen (interne IDs; die einzeln gewählten Abgaben der
    # Verbindung, Security-Review 1.10 M2). None = keine zusätzliche Einschränkung.
    submission_assignment_ids: tuple[int, ...] | None = None
