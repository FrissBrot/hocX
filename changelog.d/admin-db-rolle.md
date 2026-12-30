---
rubrik: Sicherheit
---
- **Plattform-Admin: eigene Datenbankrolle.** Die Admin-Konsole verbindet sich über einen eigenen Pool mit einer eigenen Datenbankrolle. Die Mandanten-API kann Admin-Konten, Admin-Rollen und Vier-Augen-Anträge nicht mehr ändern und Passwort-Hashes von Admins nicht lesen. Ein Fehler in einer Route einer Organisation erreicht die Konten der Plattform-Admins damit nicht mehr.
