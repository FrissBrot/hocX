---
rubrik: Wichtig beim Update
---
- **Sammelpendenz (Migration `0960_todo_collective`).** Bestehende Pendenzen bleiben unverändert;
  Mehrfachzuweisungen bleiben «Gemeinsam eine Pendenz». Die Reihenfolge der Pendenzen im
  Protokollblock gilt neu nur für sichtbare Zeilen (eindeutiger Index statt Constraint), der Status
  einer Sammelpendenz folgt ihren Personen über einen Datenbank-Trigger. Fremde Exporte ohne
  Protokollbezug und die gemeinsame «volle» PDF-Fassung bekommen nur noch Personen mit «Alle
  Pendenzen sehen» (nach dem Update nur die Standardrolle Admin); andere Rollen erzeugen ihre eigene
  Fassung.
