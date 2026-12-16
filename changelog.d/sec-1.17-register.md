---
rubrik: Sicherheit
---
- **Neutrale Fehlermeldungen mit Fehler-ID.** Unerwartete Fehler nennen dem Client nur noch eine neutrale Meldung und eine kurze Fehler-ID; die internen Einzelheiten (Stacktrace, SQL, Pfade) stehen vollständig nur im Fehlerprotokoll, über die Fehler-ID auffindbar (Register X-02).
- **Erkennung von Enumeration nach der Anmeldung.** Zusätzlich zur Häufung abgelehnter Zugriffe erkennt hocX jetzt, wenn ein angemeldetes Konto in kurzer Zeit viele *verschiedene* Objekte erfolglos anfragt (systematisches Durchprobieren von IDs), und löst ein Sicherheitsereignis aus (Register D-01).
- **Zusätzliche Datenbank-Grenze für die Claude-Verbindung.** Auch der aus Dateien erkannte Text folgt in der Datenbank der Stufe der Datei: die nur lesende Rolle der Claude-Verbindung (und die Werkzeug-Phase des Assistenten) liest keinen Text aus Dateien über «intern» (Register K8-O1).
- **Zusätzliche Grenze für Lesekreise aus Listen.** Ein einzelner Abgleich aus einer Liste oder Matrix kann einem Lesekreis nicht mehr auf einen Schlag sehr viele Personen geben – auch nicht über einen automatischen Weg ohne handelnde Person (Register L1-O1).
