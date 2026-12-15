---
rubrik: Neu
---
- **Buchhaltung: Kontenrahmen und Schalter (Grundlage).** Organisationen mit dem neuen Abo-Feature «Buchhaltung» können die doppelte Buchhaltung einschalten (Einstellungen › Finanzen, mit «Einstellungen verwalten» und «Finanzen verwalten»). Beim Einschalten legt hocX einen Kontenrahmen nach Vorlage an:
  - «Jugendorganisation» (Kontenrahmen einer Jungwacht): 100 Aktiven (111 Kasse, 112 Bank, 114 Debitoren, 130 Aktive Rechnungsabgrenzung), 200 Passiven (211 Kreditoren, 221 Eigenkapital, 230 Passive Rechnungsabgrenzung), 300 Aufwand (310 Material, 320 Lagerhaus und Miete, 330 Pfingstlager mit 331–335, 390 Übrige Ausgaben), 400 Ertrag (410 Mitgliederbeiträge, 420 Lagerbeiträge, 430 Spenden, 440 Bussen, 490 Übrige Einnahmen), 500 Eröffnung (501 Eröffnungsbilanz, 510 Umbuchung).
  - «Organisation allgemein»: Hauptgruppen und die wichtigsten Bilanzkonten.
  - Kategorien, die noch ihre Nummer ab Werk tragen, bekommen die Nummer des Kontenrahmens (z. B. Spenden 420 → 430). Kategorien ausserhalb des Rahmens, deren Nummer er braucht, rücken auf den nächsten freien Platz (z. B. Anlässe (Einnahmen) 430 → 450). Die Vorschau im Einschalten-Dialog zeigt jede Änderung. Selbst vergebene Nummern und eigene Kategorien bleiben unverändert.
  - Kasse und Bank bekommen auf Wunsch die Nummern 111 ff.
  - Konten lassen sich in Gruppen ordnen (höchstens zwei Ebenen); Gruppen tragen keine Buchungen. Ein Bestandskonto lässt sich nur ohne Saldo archivieren.
  - Einfache Buchungen dürfen auch ein Bilanzkonto als Gegenkonto haben (z. B. «Bank an Debitoren»).
  - Mit eingeschalteter Buchhaltung braucht das Abschliessen eines Geschäftsjahres das neue Recht «Geschäftsjahr abschliessen» (mit zweitem Faktor und Passkey; ab Werk nur die Administration, die es der Kassier-Rolle gezielt geben kann).
  - Ausgeschaltet bleibt das Kassenbuch genau wie bisher.
  - Kontonummern sind je Organisation eindeutig und haben 1–6 Ziffern (optional mit Punkt). Hatten beim Update zwei Konten dieselbe Nummer, verliert das zweite sie; der Kontenplan zeigt es als Hinweis.
  - Datenexport und -import übernehmen den ganzen Kontenrahmen.

  Doku: folgt mit der Oberfläche «Kontenplan» (dieses Paket liefert Schnittstelle, Datenmodell und Rechte; die Seite entsteht nach dem Mockup).
  KI-Werkzeuge: geprüft – keine neue Seite und kein neuer Hauptknopf (Hilfe-Landkarte folgt mit der Oberfläche); Finanzzahlen für den Assistenten kommen mit dem eigenen Paket FK, der Connector bleibt ohne Finanzen.
