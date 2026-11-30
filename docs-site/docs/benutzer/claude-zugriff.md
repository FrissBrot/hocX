# Claude-Zugriff

Mit dem Claude-Zugriff gibst du deinem **persönlichen Claude** (claude.ai oder die Claude-App)
ausgewählte Vereinsdaten zum **Lesen** frei. Claude kann in hocX nichts ändern, nichts löschen
und sieht nie Finanzen, Bussen oder Entwürfe. Die Funktion ist ein eigenes Abo-Feature und
standardmässig überall ausgeschaltet.

!!! warning "Daten gehen an Anthropic (USA)"
    Was du freigibst, liest dein Claude-Konto bei Anthropic. hocX hat keinen Einfluss darauf, was
    dort damit geschieht. Gib nur frei, was du für deine Vereinsarbeit brauchst.

## Für Administratoren: freischalten

*Einstellungen › Organisation › Claude-Zugriff* (Recht «Einstellungen verwalten»):

| Einstellung | Bedeutung |
|---|---|
| Claude-Zugriff erlauben | Hauptschalter des Vereins. Beim Einschalten bestätigst du den Hinweis zur Datenweitergabe. |
| Obergrenze je Bereich | Welche Bereiche Mitglieder überhaupt freigeben können (zurzeit Protokolle und Fotos). Alles ist zuerst aus. |
| Originale erlauben | Fotos in voller Auflösung, ohne Standort, Seriennummer und Besitzer. Mitglieder schalten es je Verbindung zusätzlich ein. |
| Längste Laufzeit | Höchstens 365 Tage; neue Verbindungen laufen standardmässig 90 Tage. |
| Namen immer ausblenden | Mitglieder können die Namensmaskierung nicht abwählen. |
| Wer darf verbinden? | *Nur ausgewählte Mitglieder* (empfohlen, Standard) oder *Alle mit passender Rolle*. Eine Sperre gilt immer. |

Unter *Mitglieder* schaltest du Personen frei oder sperrst sie. Unter *Verbindungen* siehst du
für jede Verbindung Bereiche, Filter in Worten, Ablauf, letzten Zugriff und das
Zugriffsprotokoll (Zeitpunkt, Werkzeug, Anzahl) – aber keine einzelnen Inhalte. *Widerrufen*
beendet eine Verbindung sofort. Jede Verbindung erscheint auch unter *Zugangslinks*.

Fotos können Kinder und Jugendliche zeigen. Erlaube Fotos nur, wenn die Einverständnisse
geklärt sind, und empfiehl den Mitgliedern, einzelne Alben zu wählen.

## Für Mitglieder: Claude verbinden

Unter *Mein Profil › Verbindungen*, Block *Claude* (noch ohne Verbindung: *Einrichten*):

1. *Claude verbinden* wählen und der Verbindung einen Namen und eine Laufzeit geben.
2. Bereiche wählen (nur, was der Verein erlaubt).
3. Filter setzen:
    - **Protokolle:** immer nur abgeschlossene; Vorlagen und Zeitraum wählbar.
      *Personennamen ausblenden* ist standardmässig an. Strukturierte Namen (Anwesenheit,
      Zuständige, Ein- und Austritte) werden sicher entfernt; im Freitext werden bekannte Namen
      ersetzt, Spitznamen und Namen von Dritten können stehen bleiben.
    - **Fotos:** Alben und/oder einzelne Fotos; Quelle, Tags und Zeitraum grenzen weiter ein.
      Claude bekommt verkleinerte Bilder (1024 px) ohne Standort und Kamera. Originale nur mit
      eigenem Schalter.
4. In der Zusammenfassung zeigt die Vorschau, *was Claude sehen würde*. Hinweis lesen,
   bestätigen, Anmeldung bestätigen.
5. Die Verbindung ist **30 Minuten** bereit. In Claude unter *Einstellungen › Connectors* die
   angezeigte **Connector-Adresse** als eigenen Connector hinzufügen. Claude öffnet hocX:
   anmelden, Verbindung prüfen, *Verbinden*.

Du kannst höchstens drei Verbindungen gleichzeitig haben. *Ändern oder verlängern*,
*Zugriffe ansehen* (90 Tage) und *Widerrufen* stehen im Menü jeder Verbindung. Nach einem
Passwortwechsel oder «überall abmelden» musst du mit *Neu verbinden* neu bestätigen.

In Team- und Enterprise-Konten von Claude fügt ein Owner den Connector hinzu.
