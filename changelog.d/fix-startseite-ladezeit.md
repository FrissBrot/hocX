---
rubrik: Geändert
---
- **Startseite lädt schneller.** Die Übersicht (`GET /api/dashboard`) lädt Lesekreise und Abgabe-Aufträge über der Klassifizierungsgrenze je Anfrage nur noch einmal statt in jedem Widget, rechnet ohne JIT-Übersetzung der Datenbank (die Sichtbarkeitsbedingungen der Klassifizierung lösten sie bei jedem Aufruf aus) und das Widget «Dateien» sowie die erste Seite «Neueste zuerst» der Dateiliste werten die Sichtbarkeit nur noch über die neuesten Dateien aus (gleiches Ergebnis, Rückfall auf die volle Abfrage). Gemessen mit 50 000 Dateien: Übersicht eines Schreibenden 2,8 s → 0,26 s, eines Admins 0,32 s → 0,26 s. Neuer Server-Timing-Header je Widget, in der Testhost-Abnahme (TH-22) ausgewiesen.
