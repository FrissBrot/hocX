---
rubrik: Behoben
---
- **Finanzen: Korrekturen aus der Fehlersuche vor 1.19.**
  - Ein schon heruntergeladener Zahlungsauftrag mit der Rückzahlung eines Guthabens lässt sich nur noch löschen, wenn bestätigt ist, dass die Datei nicht bei der Bank ausgeführt wurde (sonst drohte eine zweite Rückzahlung). Dasselbe gilt in der Oberfläche jetzt auch für Aufträge mit Lieferantenrechnungen.
  - Mahnschreiben: Sind nur noch Mahngebühren offen, nennen Vorschau, Liste und Zahlteil keine weitere Gebühr mehr.
  - Eine Gutschrift lässt sich nicht mehr vor das Rechnungsdatum, in die Zukunft oder in ein abgeschlossenes Geschäftsjahr legen; das Storno einer vorausdatierten Rechnung liegt nie vor dem Rechnungsdatum.
  - Kontoauszug als CSV: Buchungstexte über 140 Zeichen werden gekürzt statt den Import abzubrechen. Die Vollautomatik lässt Zeilen aus einem abgeschlossenen Jahr als Vorschlag stehen, statt den ganzen Import scheitern zu lassen.
  - Lieferantenrechnungen: Rückgängig eines Skontos im Kassenbuch löst keinen Fehlalarm im Tageslauf mehr aus.
  - Finanz-Archiv: Monats-, Seiten- und Währungstotale («Total Januar», «Übertrag Seite 2») sowie «Total» in der Datums- oder Belegspalte zählen nicht mehr als Einnahme oder Ausgabe; ein Datum mit vierstelligem Jahr wird auch im Format TT.MM.JJ gelesen.
