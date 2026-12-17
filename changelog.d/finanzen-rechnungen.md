---
rubrik: Neu
---
- **Rechnungen mit QR-Zahlteil.** Mit dem Feature «Rechnungen» stellt die Kasse Rechnungen mit Schweizer QR-Zahlteil aus, verschickt sie per E-Mail mit PDF oder druckt sie, und erfasst Zahlungen. Jede Rechnung gehört zu einem Buch; QR-IBAN, Nummernkürzel und Zahlungsfrist werden je Buch eingestellt.
  - Der QR-Zahlteil wird nach den SIX-Richtlinien (IG 2.3) gebaut: nur strukturierte Adressen (Typ S), Referenz (QRR mit QR-IBAN, sonst SCOR) entsteht serverseitig.
  - Mit eingeschalteter Buchhaltung bucht das Ausstellen «Debitoren an Ertrag» und die Zahlung «Bank an Debitoren»; ohne Buchhaltung bucht erst die Zahlung «Bank an Ertrag». Gutschrift und Storno buchen spiegelbildlich.
  - Nach dem Ausstellen ist die Rechnung unveränderlich (Korrektur nur über Gutschrift oder Storno).
  - Jede Person sieht ihre eigenen Rechnungen unter «Meine Rechnungen» und lädt den QR-Einzahlschein als PDF.
  Doku: Benutzerdoku «Finanzen › Rechnungen».
  KI-Werkzeuge: geprüft – kein neuer Assistent-Zugriff (Finanzzahlen kommen mit Paket FK); Hilfe-Landkarte um die Rechnungsseiten ergänzt.
