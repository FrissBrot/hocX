---
rubrik: Neu
---
- **Pendenzen sieht, wer damit zu tun hat – neues Recht «Alle Pendenzen sehen» (`todos.read_all`).**
  Pendenzen ohne Protokoll (frei erstellt, aus Aufgabenpaketen oder Abgaben) sieht ohne das neue
  Recht nur, wer sie trägt (Haupt- oder Mitverantwortung), wer sie erstellt hat und – bei automatisch
  erzeugten Pendenzen ohne Ersteller – wer Abgaben bzw. Aufgabenpakete verwalten darf. Pendenzen aus
  Protokollen folgen wie bisher dem Protokoll (ohne «Entwürfe ansehen» erst nach dem Abschluss). Eine
  zentrale Regel (`app/services/todo_visibility.py`) gilt als SQL-Bedingung und als Einzelprüfung für
  Pendenzenliste, «Meine Aufgaben», Detail, Tag-Vorschläge, Kalender-Abo/ICS/CalDAV, Dashboard,
  Statistik (Zahlen und Cache je Person), Document Studio (Zeilen, Hinweis «eingeschränkt», Datenrecht
  «todos» für fremde Exporte mit Pendenzen ohne Protokoll) und den Claude-Zugriff (das Recht gilt
  dort als Leserecht). In der Bussenliste bleiben Bussen sichtbar (die Kasse muss sie einkassieren),
  Aufgabe und Verweis einer nicht sichtbaren Pendenz erscheinen aber als «—». Ändern bleibt strenger
  als Sehen: wer eine Pendenz nicht sieht, kann sie auch nicht ändern.
- **Gliederung im Protokoll-Editor ruhiger.** Die Pfeile zum Sortieren der Punkte stehen in einer
  eigenen rechten Spalte und überdecken den Titel nicht mehr; lange Titel enden mit «…» (voller
  Titel als Tooltip), Hover, Tastaturfokus und aktiver Punkt färben die ganze Zeile dezent. Auf
  Touch-Geräten bleiben die Pfeile sichtbar.
