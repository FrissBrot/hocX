---
rubrik: Wichtig beim Update
---
- **Word-Import entfernt (Migration `1650_remove_word_import`).** Läuft automatisch: Originaldateien des
  Word-Imports werden Ablage-Dokumente (Tag «Word-Import», Stufe vertraulich), die Tabellen der
  Warteschlange, Lernprofile und Lernsignale werden gelöscht, Claude-Verbindungen ohne die Quelle
  «word_import» gespeichert. Die Traefik-Router `…-word-import` entfallen (Compose und eigene Domains,
  die Datei-Konfiguration wird beim Start neu geschrieben). Der Rückbau stellt nur das leere Schema her.
  Originale von Protokollen mit Lesekreis sind danach für alle mit «Dateien ansehen» und der Stufe
  «vertraulich» sichtbar, nicht mehr nur für den Lesekreis (Anzahl als Hinweis im Update-Log); bei
  Bedarf nach dem Update löschen.
