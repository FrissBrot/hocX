---
rubrik: Behoben
---
- **Zusammenarbeit: tief verschachtelte Nachricht.** Ein WebSocket-Frame mit extrem tiefer Verschachtelung (`[[[[…`) landete als Serverfehler im Fehlerprotokoll und beendete die Verbindung; er wird jetzt wie jeder andere ungültige Frame ignoriert.
