# Drittanbieter-Hinweise

hocX liefert folgende Fremdinhalte mit aus, die nicht über Paketmanager (npm, pip) eingebunden
sind. Abhängigkeiten aus `package-lock.json` und `requirements*.txt` stehen mit ihren Lizenzen
in den jeweiligen Paketen.

## Schriften der Dokument-Engine (`backend/app/documents/fonts/`)

Unverändert mitgeliefert, lokal gerendert (kein CDN). Quellen, Commits und Prüfsummen:
`backend/app/documents/fonts/README.md`; Lizenztexte `LICENSE-*.txt` im selben Ordner.

| Schrift | Lizenz |
|---|---|
| Inter | SIL Open Font License 1.1 |
| Liberation Sans, Liberation Serif | SIL Open Font License 1.1 |
| Noto Sans, Noto Color Emoji | SIL Open Font License 1.1 |
| Source Sans 3, Source Serif 4 (Adobe, Reserved Font Name «Source») | SIL Open Font License 1.1 |
| Lato (Reserved Font Name «Lato») | SIL Open Font License 1.1 |
| Merriweather (Reserved Font Name «Merriweather») | SIL Open Font License 1.1 |
| Montserrat | SIL Open Font License 1.1 |
| Open Sans | SIL Open Font License 1.1 |
| IBM Plex Sans, IBM Plex Serif (Reserved Font Name «Plex») | SIL Open Font License 1.1 |
| Roboto Slab | Apache License 2.0 |
| Work Sans | SIL Open Font License 1.1 |

## Schriften der Weboberfläche (`frontend/`, `abgabebox-frontend/`)

Über `next/font/google` beim Build geladen und vom eigenen Server ausgeliefert (selbst gehostet, zur Laufzeit
kein Request an Google-Server aus App, Abgabebox oder Website).

| Schrift | Verwendung | Lizenz |
|---|---|---|
| Inter | Fliesstext und Oberfläche | SIL Open Font License 1.1 |
| Source Serif 4 (Adobe, Reserved Font Name «Source») | Seitentitel (`.page-title`) und Überschriften der Abgabebox, seit 1.14 statt Canela | SIL Open Font License 1.1 |
