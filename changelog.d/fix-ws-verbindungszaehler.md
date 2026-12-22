---
rubrik: Behoben
---
- **Live-Bearbeitung: Verbindungszähler.** Die Obergrenze gleichzeitiger Live-Verbindungen je Konto galt bei vielen gleichzeitig geöffneten Verbindungen nicht, und eine am Redis-Abo gescheiterte Verbindung blieb im Zähler stehen, bis der Server neu startete. Der Platz wird jetzt vor dem Verbindungsaufbau belegt und bei jedem Abbruch freigegeben.
