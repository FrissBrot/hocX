---
rubrik: Behoben
---
- **Passwort-Mindestlänge mit Emoji.** Die Oberfläche zählte die Passwortlänge in UTF-16-Einheiten statt in Zeichen: ein Passwort aus sechs Emoji galt als 12 Zeichen lang und wurde erst vom Server abgelehnt. «Passwort ändern» und die Benutzerformulare zählen jetzt wie der Server.
