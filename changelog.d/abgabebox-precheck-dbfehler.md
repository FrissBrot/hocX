---
rubrik: Behoben
---
- **Abgabebox: Datenbankausfall beim Upload.** Fällt die Datenbank während der Vorabprüfung eines Uploads aus, antwortet die Abgabebox jetzt mit «ausgelastet, bitte erneut versuchen» (503 mit Wiederholhinweis) und protokolliert die Ursache, statt mit einem unbehandelten Fehler abzubrechen.
