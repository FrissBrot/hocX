---
rubrik: Neu
---
- **Abgaben: offen, überfällig, öffnet später.** In der Abgabenliste (Reiter «Offen», Desktop und
  mobil) stehen unter dem Fortschritt je Auftrag kompakte Zähler für die noch nicht eingereichten
  Elemente: «3 offen» (Zeitfenster läuft oder keines), «2 überfällig» (Zeitfenster abgelaufen, in
  Warnfarbe) und «4 öffnen später (ab TT.MM.)». Nur Zustände mit mindestens einem Element, Tooltip
  und Screenreader-Text ausgeschrieben. Am Desktop filtert ein Klick (oder Tab + Enter) die
  Elementliste des Auftrags auf diesen Zustand (neue Filter «Offen», «Überfällig», «Öffnet später»).
  Ohne Zeitfenster bzw. mit «nach dem Ende offen halten» nie überfällig, Einzelabgaben je Element.
  Backend: Zusammenfassung um `outstanding` (`open`, `overdue`, `upcoming`, `next_opens_on`)
  ergänzt, gleiche Rechte und Reichweite wie der bisherige Fortschritt. Keine Migration.
