---
rubrik: Behoben
---
- **Abgabebox: Dateizähler nach erneut abgegebener Datei.** Wurde eine bereits eingereichte Datei noch einmal gesendet (der Server verwirft sie still), zählte das Formular sie trotzdem mit: «Bereits n Dateien hochgeladen» stimmte nicht mehr, bei begrenzter Dateizahl sperrte die Auswahl zu früh und «Weitere Datei hochladen» fehlte. Nach jeder Abgabe übernimmt das Formular jetzt den Stand des Servers.
