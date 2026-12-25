---
rubrik: Sicherheit
---
- **Login-Sperren überleben Neustart und Update.** Automatische und manuelle Sperren des Anmeldeschutzes sowie die Zahl ihrer Wiederholungen (längere Sperre bei erneutem Angriff innert 7 Tagen) lagen nur im flüchtigen Zwischenspeicher und gingen bei jedem Neustart bzw. Update verloren. Sie werden jetzt zusätzlich in der Datenbank gehalten (nur Pseudonyme, keine Adressen) und nach einem Neustart automatisch wieder aktiv; Aufheben wirkt sofort überall, abgelaufene Einträge räumt der Wartungsjob des Anmeldeschutzes auf.
