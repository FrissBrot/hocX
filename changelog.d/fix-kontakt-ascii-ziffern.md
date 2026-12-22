---
rubrik: Behoben
---
- **Kontaktdaten: Telefon und Postleitzahl nur mit Ziffern 0–9.** Eine Telefonnummer mit anderen Ziffernzeichen (z. B. arabisch-indisch oder Vollbreite) ergab einen unübersetzten Datenbankfehler samt Fehlerprotokoll-Eintrag statt der Meldung «Ungültige Telefonnummer»; eine Schweizer Postleitzahl in solchen Ziffern wurde angenommen. Beides wird jetzt sauber abgelehnt.
