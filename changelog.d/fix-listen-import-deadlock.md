---
rubrik: Behoben
---
- **Listen-Import und gleichzeitiges Bearbeiten.** Aktualisierte ein Import über die Schlüsselspalte bestehende Einträge, während eine andere Person einen davon speicherte, konnten sich beide blockieren (Deadlock) oder die gespeicherte Zelle wurde mit dem alten Stand überschrieben. Der Import sperrt jetzt zuerst die Einträge, dann die Liste.
