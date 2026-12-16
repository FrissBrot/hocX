---
rubrik: Neu
---
- **Buchhaltung: Journal (Soll/Haben-Buchungen).** Mit eingeschalteter Buchhaltung lassen sich freie Buchungen mit beliebig vielen Soll- und Haben-Zeilen erfassen (Schnittstelle, Datenmodell und Prüfungen; die Oberfläche «Journal» entsteht nach dem Mockup).
  - Jede Buchung gleicht sich aus (Soll = Haben), hat mindestens zwei Zeilen und eine laufende Buchungsnummer je Geschäftsjahr. Gruppen tragen keine Buchungen.
  - Eine Zeile auf Kasse oder Bank erscheint zusätzlich im Kassenbuch als «Journalbuchung Nr. n» und ist dort nur lesbar – Kassenbuch-Saldo und Hauptbuch bleiben so immer gleich.
  - Eröffnungsbilanz als eigene Buchung (Quelle «Eröffnung»); Saldovortrag ist nicht nötig, weil Bilanzkonten über die Jahre kumulativ sind.
  - Gebuchtes bleibt unveränderlich: korrigiert wird nur per Storno (Gegenbuchung mit vertauschten Seiten und Pflicht-Begründung; ein doppeltes Storno ist ausgeschlossen). Ein Storno in einem abgeschlossenen Geschäftsjahr ist nicht möglich.
  - Buchungsvorlagen für wiederkehrende Buchungen (z. B. «Umbuchung Bank → Kasse», «Rückstellung bilden»).
  - Belege (PDF oder Bild) lassen sich auch an Journalbuchungen hängen.
  - Die Sperre abgeschlossener Jahre gilt weiter (Fehlercode HX001).

  Doku: folgt mit der Oberfläche «Journal» (dieses Paket liefert Schnittstelle, Datenmodell und Rechte; die Seite entsteht nach den Mockups 28/29). Die Benutzerdoku «Finanzen» nennt das Journal bereits als kommende Funktion.
  KI-Werkzeuge: geprüft – keine neue Seite und kein neuer Hauptknopf (Hilfe-Landkarte folgt mit der Oberfläche); Finanzzahlen für den Assistenten kommen mit dem Paket FK, der Connector bleibt ohne Finanzen.
