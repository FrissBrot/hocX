---
rubrik: Neu
---
- **Systemstatus erkennt Speicher-Abstürze von Containern.** Wird ein Container wegen Speichermangel beendet und von Docker sofort neu gestartet, sah der Systemstatus ihn bisher wieder als gesund. Neu hält hocX solche Neustarts fest: die Prüfung «Container wegen Speichermangel beendet» (Adminportal › System) steht 24 Stunden lang auf kritisch und nennt die betroffenen Dienste, dazu kommt einmalig eine ntfy-Meldung über den bestehenden Alarmweg (Behoben-Meldung nach Ablauf). Beendet der Kernel nur einen Kindprozess (z. B. in der Datenbank), erkennt hocX das am OOM-Zähler des Containers. Der Docker-Socket-Proxy bekommt keine neuen Rechte.
