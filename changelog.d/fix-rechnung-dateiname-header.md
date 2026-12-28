---
rubrik: Behoben
---
- **Rechnungs-PDF und Rechnungsversand mit Sonderzeichen im Nummern-Präfix.** Enthielt das Präfix der Rechnungsnummer Zeichen ausserhalb von Latin-1 (z. B. «€»), scheiterte der PDF-Abruf mit einem Serverfehler; Anführungszeichen und Zeilenumbrüche brachen den Dateinamen-Header auf, und ein Zeilenumbruch liess den Mailversand bei jedem Durchlauf neu scheitern. Das Präfix erlaubt keine Steuerzeichen mehr, Dateiname und Betreff sind abgesichert, der Mailtext wird maskiert. Doku: nicht nötig – Fehlerbehebung.
