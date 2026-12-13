---
rubrik: Behoben
---
- **Platzhalter in Klein- oder Grossschreibung.** Muster für Protokollnummer und Titel erkennen Platzhalter jetzt unabhängig von der Schreibweise: `{date:dd.mm.yyyy}` wirkt wie `{date:DD.MM.YYYY}`, `[N_CYCLE]` wie `[n_cycle]`. Vorher stand ein klein geschriebener Datumsplatzhalter wörtlich im Titel. Ein neu gespeichertes Muster mit einem unbekannten Platzhalter lehnt hocX ab und nennt ihn; bereits gespeicherte Muster bleiben unverändert.
