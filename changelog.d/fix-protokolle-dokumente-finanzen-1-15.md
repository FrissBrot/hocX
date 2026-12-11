---
rubrik: Behoben
---
- **Bussenliste im PDF wie im Editor.** Das Protokoll-PDF zeigt jetzt auch die noch offenen Bussen früherer Protokolle, so wie der Editor sie unter «Offene Bussen aus früheren Protokollen» zeigt (gleiche Einstellungen für Konto, Zeitraum und «nur offene»). In abgeschlossenen Protokollen erscheinen in Editor und PDF nur Bussen aus abgeschlossenen Protokollen, und nur aus Protokollen, die man lesen darf.
- **Anwesenheit ohne Status zählt als abwesend** – in Statistik, Kennzahlen und neu auch in der Anwesenheitsmatrix und deren Quote. Fehlerhafte Anwesenheitseinträge werden beim Speichern abgelehnt und bringen die Statistik nicht mehr zum Scheitern.
- **Pendenzen:** Beim Anlegen nennt die Fehlermeldung den Grund (z. B. verantwortliche Person nicht mehr verfügbar) statt «Todo could not be created». Ältere Pendenzen und Aufgabenpaket-Aufgaben mit mehr als 50 Tags lassen sich wieder bearbeiten; die Höchstzahl gilt nur, wenn die Tags selbst geändert werden.
- **Neue Protokolle ohne anlegende Person** (Word-Import, automatisches Folgeprotokoll) übernehmen offene Pendenzen des Vorgängers nur, wenn alle künftigen Leser den Vorgänger lesen dürfen; sonst steht wie beim Anlegen ein neutraler Hinweis am Block.
- **Document Studio:** Beträge mit Währung bekommen im CSV kein vorangestelltes Apostroph mehr. Bedingungen «vorhanden/leer/Anzahl» behandeln Zahlenfelder als Anzahl (0 = leer). Dateinamen schreiben Umlaute und Akzente um («Praesenzliste» statt «Pr-senzliste»). Kontostand und Buchungsliste eines Dokuments beruhen auf demselben Stand. Protokoll-Finanzblöcke zeigen auch bei sehr vielen Buchungen alle gewählten Buchungen.
- **Word-Import:** Versionsnummern und dreistellige Zahlen werden nicht mehr als Datum gelesen.
- **Listen:** Namen und Spaltentitel aus Leerzeichen werden abgelehnt; ungültige Personen- oder Termin-IDs in Listenwerten ergeben eine verständliche Meldung. Der Name einer Busse hat eine Längengrenze.
- **PDF-Aufträge:** Ein als hängend neu gestarteter Auftrag wird nicht mehr vom verspäteten ersten Lauf überschrieben.
- **Echtheitsprüfung:** Nachricht und Begründung der Organisations-Bestätigung sehen nur Personen mit «Einstellungen verwalten», die übrigen Leser nur den Stand.
- **Datenauskunft:** Telefonnummern, Namen von Gästen ohne Eintrag in der Personenliste und Zellen von Tabellen werden in Erwähnungen geschwärzt bzw. einzeln ausgegeben; in der eigenen Auskunft fehlen Titel von Protokollen, die die Person noch nicht lesen darf.

Doku: Benutzerdoku Statistik, Vorlagen (Bussenliste), Echtheitsprüfung und Datenauskunft nachgeführt.
