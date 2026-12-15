---
rubrik: Behoben
---
- **Backup ohne Fehlerprotokoll-Eintrag «Abfrage ohne Mandantenkontext».** Der nächtliche Backup-Lauf bindet für seinen Datenbank-Snapshot den Systemkontext jetzt über den gemeinsamen Weg, statt ihn am Messsystem vorbei zu setzen; der tägliche Eintrag `RlsUnscopedQuery` des Backup-Workers entfällt. Zusätzlich prüft der Lauf, dass er unter der Row-Level-Security alle Organisationen sieht, und bricht sonst mit einer klaren Meldung ab, statt still eine unvollständige Sicherung zu schreiben.
