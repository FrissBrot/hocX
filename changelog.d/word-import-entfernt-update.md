---
rubrik: Wichtig beim Update
---
- **Word-Import entfernt (Migration `1650_remove_word_import`).** Läuft automatisch: das Original eines
  importierten Protokolls wird Anhang dieses Protokolls (Abschnitt «Word-Original», nie im PDF, Stufe
  des Protokolls, lesbar wie das Protokoll inkl. Lesekreis), seine erzeugten Fassungen räumt der Job
  `document_sync` ab; Originale ohne Protokoll werden vertrauliche Ablage-Dokumente. Der Kreis der
  Berechtigten erweitert sich nie. Anzahl je Weg als Hinweis (NOTICE) im Update-Log. Die Tabellen der
  Warteschlange, Lernprofile und Lernsignale werden gelöscht, Claude-Verbindungen ohne die Quelle
  «word_import» gespeichert. Die Traefik-Router `…-word-import` entfallen (Compose und eigene Domains,
  die Datei-Konfiguration wird beim Start neu geschrieben). Der Rückbau stellt nur das leere Schema her.
