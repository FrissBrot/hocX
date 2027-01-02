---
rubrik: Behoben
---
- **Datumsfilter an den Grenzen.** Ein Datum wie 9999-12-31 im Filter des Fehlerprotokolls, des Audit-Logs, der Zeitmarker oder im Sicherheitsexport der Plattform-Konsole löste einen Serverfehler (500) aus. Die Filter nehmen jetzt Daten von 2000 bis 2999 an und antworten sonst mit 422.
Doku: nicht nötig – reiner Fehlerfix.
