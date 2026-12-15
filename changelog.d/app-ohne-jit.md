---
rubrik: Geändert
---
- **Leistung: Datenbank ohne JIT.** Alle Verbindungen der App (Webseite, Hintergrund-Worker, Claude-Verbindung und Assistent) laufen ohne JIT-Übersetzung von PostgreSQL. Kurze Abfragen mit vielen Sichtbarkeitsbedingungen wurden sonst bei jedem Aufruf neu übersetzt und dadurch spürbar langsamer (z. B. die Übersicht). Bisher war JIT nur in der Übersicht abgeschaltet.
