---
rubrik: Behoben
---
- **Fotos und geteilte Alben.** Gleichzeitige Aktionen in Alben laufen sauber nacheinander: Sammel-Tags gehen nicht mehr verloren, ein manuell gesetzter «Beste»-Stern bleibt erhalten, und Änderungen an einer Album-Freigabe (annehmen, beenden, Einstellungen) bleiben auch bei gleichzeitigem Zugriff konsistent.
- **Downloads und Cloud-Import.** Ungewöhnliche Range-, Retry-After- und Content-Length-Angaben führen nicht mehr zu einem Serverfehler; Listen mit sehr grossem Versatz melden einen Eingabefehler.
- **Eingaben und Datum.** Tag-Farben, Bucket-Namen sowie Admin-Angaben (Backup-Ziel, Absenderadresse) lehnen ein angehängtes Zeilenende ab. Fotos ohne Aufnahmedatum landen um Mitternacht im Zyklus-Album nach Schweizer Datum. Eine Mandanten-Kopie übernimmt die Dateizuordnung der Quelle nicht mehr.
