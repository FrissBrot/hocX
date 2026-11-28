"""Externe Quellen und Zeitmarker (Plan «Connections, externe Zeitmarker, eCamp3», hocX 1.7).

Schichten (docs-site/docs/technik/externe-quellen.md):

- ``providers``: Adapter je Anbieter (eCamp3), liefern normalisierte ``MarkerRecord``-Snapshots.
- ``sync``: generischer Abgleich (Lock je Verbindung, Upsert per externer ID, Inhalts-Hash,
  Tombstones erst nach zwei vollständigen Läufen ohne Eintrag, Backoff, Pause bei Anmeldefehler).
- ``markers``: Zeitmarker anlegen/ändern/löschen, CSV-Import.
- ``matching``: Foto ↔ Zeitmarker auf die Minute (Wanduhrzeit wie ``exif_taken_at``).
- ``secrets``: Verschlüsselung gespeicherter Zugänge (``CONNECTIONS_SECRET_KEY``).
"""
