---
rubrik: Sicherheit
---
- **Bankimport: Buchungsdaten nur über den internen Datenkanal.** Der isolierte camt-Leseprozess gibt die geparsten Buchungen (IBAN, Namen, Beträge) ausschliesslich über seinen Datenkanal an hocX zurück und nie an eine Logging-Senke; Fehlermeldungen enthalten weiterhin nur Fehlercode und -typ. Doku: nicht nötig – interne Härtung.
