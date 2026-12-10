---
rubrik: Wichtig beim Update
---
- **Pendenzen-Sichtbarkeit und Sammelpendenz (Migrationen `0940_todos_read_all`, `0960_todo_collective`).**
  Das neue Recht «Alle Pendenzen sehen» hat nach dem Update nur die Standardrolle Admin. Alle anderen
  Rollen – auch Schreiber, Kasse und selbst erstellte Rollen – sehen danach weniger Pendenzen: von
  Pendenzen ohne Protokoll nur noch die eigenen, selbst erstellten und (mit dem passenden
  Verwaltungsrecht) die automatischen aus Abgaben bzw. Aufgabenpaketen. Sollen weitere Personen alle
  Pendenzen sehen, das Recht unter Einstellungen › Rollen gezielt zuweisen. Dokumente mit Pendenzen
  ohne Protokoll erstellen und öffnen danach nur Personen mit diesem Recht; eigene Exporte bleiben
  lesbar. Fremde Exporte ohne Protokollbezug aus der Zeit vor dem Update gelten vorsichtshalber als
  Pendenzen-Export (vorher waren Pendenzen darin nicht markiert). Bestehende Pendenzen bleiben
  unverändert, Mehrfachzuweisungen bleiben «Gemeinsam eine Pendenz»; die Reihenfolge im Protokollblock
  gilt neu nur für sichtbare Zeilen, der Status einer Sammelpendenz folgt ihren Personen über einen
  Datenbank-Trigger.
