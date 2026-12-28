---
rubrik: Behoben
---
- **Spalte umwandeln und gleichzeitiges Bearbeiten.** Wandelte jemand den Typ einer Listenspalte um, während eine andere Person einen Eintrag speicherte, konnte sich beides gegenseitig blockieren (Deadlock): die Umwandlung brach mit «Spalte konnte nicht gespeichert werden» ab oder das Speichern schlug fehl. Die Umwandlung sperrt jetzt zuerst die Einträge, dann die Liste.
