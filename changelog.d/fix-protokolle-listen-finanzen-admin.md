---
rubrik: Behoben
---
- **Protokolle und Pendenzen.** Gleichzeitiges Arbeiten im selben Protokoll läuft sauber nacheinander: parallel angelegte (Schnell-)Pendenzen und gleichzeitig angehakte Termine gehen nicht mehr mit einem Fehler verloren, und Titel oder Datum lassen sich nicht mehr in ein gerade abgeschlossenes Protokoll schreiben. Pendenzen und Paket-Aufgaben ohne Text werden abgelehnt, Tags sind in Länge und Anzahl begrenzt.
- **Listen und Finanzen.** Listeneinträge mit zu grossem Sortierindex und Listen mit leeren Pflichtfeldern melden einen Eingabefehler. Buchungen, die auf Rappen gerundet 0 ergeben, werden abgelehnt. Bussen, Tarife und Konten verhalten sich bei gleichzeitigen Aktionen (Konto löschen, Tarif als Standard setzen) korrekt.
- **Datum in Schweizer Zeit.** Die Mail zum Claude-Zugriff, Dateiname und README von Datenauskunft und Organisationsexport sowie das Zyklusjahr bei Tabellen-Momentaufnahmen und Word-Import richten sich nach dem Schweizer Datum.
- **Verwaltung.** Domain prüfen, bestätigen oder entfernen meldet eine gleichzeitig entfernte Domain als nicht gefunden statt mit einem Serverfehler; das Zurückziehen eines Verifizierungsantrags überschreibt keine gleichzeitige Bestätigung mehr. Plattform-Mitteilungen gehen nur an Verwaltende, die sich anmelden können. Fehlerprotokoll-Einträge mit Sonderzeichen gehen nicht mehr verloren.
