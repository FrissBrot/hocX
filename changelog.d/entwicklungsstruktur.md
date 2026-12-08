---
rubrik: Geändert
---
- **Entwicklungsstruktur (intern).** Changelog-Einträge liegen als Fragmente in `changelog.d/`, grosse
  Übersetzungsdateien sind nach Funktion in Ordner aufgeteilt (Keys unverändert), generierte Dateien
  entstehen nur noch per `scripts/regen-all.sh`, Migrationsnummern und Advisory-Lock-IDs kommen aus
  Skript bzw. zentralem Register. Keine Änderung für Anwenderinnen und Anwender.
