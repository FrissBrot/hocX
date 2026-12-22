# Word-Import (entfernt)

Den bisherigen Word-Import-Assistenten für Altprotokolle gibt es seit hocX 1.17 nicht mehr. Er
erkannte nur Dokumente, die schon zu einer bestehenden Vorlage passten, und konnte Inhalte
unbemerkt auslassen. **Der Word-Import wird neu gebaut**: Altprotokolle sollen vollständig
übernommen werden, und aus dem eigenen Word-Dokument soll eine passende Protokollvorlage
entstehen.

Bis dahin legst du Altprotokolle als Datei ab: unter [Dateien](dateien.md) hochladen (einzeln
oder als ganzer Ordner). Ihr Text ist dort durchsuchbar.

## Was mit bisherigen Importen passiert ist

- **Bereits importierte Protokolle** sind normale Protokolle; ihr Inhalt bleibt unverändert.
- **Die Originaldatei eines importierten Protokolls** hängt jetzt an diesem Protokoll: im Abschnitt
  «Word-Original» am Ende, als Link zum Öffnen. Sie sehen genau die Personen, die das Protokoll lesen
  dürfen (auch bei einem Lesekreis). Im PDF des Protokolls erscheint der Abschnitt nicht. Unter
  [Dateien](dateien.md) bekommt die Originaldatei eine PDF-Ansicht und ist in der Suche auffindbar,
  mit denselben Leserechten.
- **Noch nicht importierte Originale** (aus der Warteschlange) liegen unter [Dateien](dateien.md),
  mit dem Tag «Word-Import» und als **vertraulich** eingestuft. Wer sie breiter zeigen will, stuft sie
  über die Klassifizierung herab.
- Alle Originale tragen den Tag «Word-Import». Der Claude-Zugriff und der KI-Assistent bekommen sie nie.
- Gelernte Zuordnungen und Analysen des Assistenten sind gelöscht.
