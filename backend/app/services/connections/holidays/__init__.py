"""Feiertage und Schulferien aus der OpenHolidays API als Termine (Plan 2026-11-29, hocX 1.9).

Schichten (docs-site/docs/technik/externe-quellen.md, Abschnitt «Feiertage und Schulferien»):

- ``api``: Abruf über ``SafeHttpClient`` (Host-Allowlist ``OPENHOLIDAYS_HOST``, kein Token),
  Antworten prüfen und begrenzen, Auswahllisten (Länder, Regionen, Schulgruppen) zwischenspeichern.
- ``normalize``: Antworten + Einstellung der Verbindung → ``HolidayRecord`` (Filter nach Art und
  Region, gleiche Tage mehrerer Regionen zusammengefasst, Namen in der Vereinssprache).
- ``sync``: Upsert in ``event`` über ``integration_event_link`` (Inhalts-Hash, manuell geänderte
  Termine bleiben, Tombstone nach zwei vollständigen Läufen), Job ``holiday_sync``.
- ``fake``: nachgebaute API mit aufgezeichneten Antworten (``fixtures/``) für Tests und E2E.
"""
