---
rubrik: Wichtig beim Update
---
- **Sammelpendenz (Migration `0960_todo_collective`).** Bestehende Pendenzen bleiben unverändert;
  Mehrfachzuweisungen bleiben «Gemeinsam eine Pendenz». Die Reihenfolge der Pendenzen im
  Protokollblock gilt neu nur für sichtbare Zeilen (eindeutiger Index statt Constraint), der Status
  einer Sammelpendenz folgt ihren Personen über einen Datenbank-Trigger. Fremde Exporte werden je
  Inhalt geprüft: wer ein Dokument mit Pendenzen ohne Protokoll öffnen will, braucht «Alle Pendenzen
  sehen» (nach dem Update nur die Standardrolle Admin), alle übrigen Exporte bleiben offen für alle,
  die den übrigen Inhalt lesen dürfen. Fremde Exporte aus der Zeit vor dem Update gelten dabei
  vorsichtshalber als Pendenzen-Export (vorher waren Pendenzen darin nicht markiert) - ausgenommen
  das finale PDF eines abgeschlossenen Protokolls.
