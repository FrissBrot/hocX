---
rubrik: Behoben
---
- **Banana-Export mit Sonderzeichen im Buchnamen.** Enthielt der Name des Kassenbuchs Zeichen ausserhalb von Latin-1 (z. B. «€» oder Emoji), brach der Banana-Export mit einem Serverfehler ab. Der Dateiname wird jetzt wie bei anderen Downloads als ASCII-Name plus `filename*` ausgeliefert.
