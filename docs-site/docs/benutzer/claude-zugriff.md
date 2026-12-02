# Claude-Zugriff

Mit dem Claude-Zugriff gibst du deinem **persönlichen Claude** (claude.ai oder die Claude-App)
ausgewählte Vereinsdaten zum **Lesen** frei. Claude kann in hocX nichts ändern, nichts löschen
und sieht nie Finanzen, Bussen oder Entwürfe. Die Funktion ist ein eigenes Abo-Feature und
standardmässig überall ausgeschaltet.

!!! warning "Daten gehen an Anthropic (USA)"
    Was du freigibst, liest dein Claude-Konto bei Anthropic. hocX hat keinen Einfluss darauf, was
    dort damit geschieht. Gib nur frei, was du für deine Vereinsarbeit brauchst.

## Für Administratoren: freischalten

*Einstellungen › Organisation › Claude-Zugriff* (Recht «Einstellungen verwalten»). Oben steht der
Hauptschalter mit dem Zustand, der Connector-Adresse zum Kopieren und den Limits je Verbindung;
darunter die Reiter *Einstellungen*, *Mitglieder* und *Verbindungen*. Änderungen an den
Einstellungen sammelt eine Leiste unten (*Speichern* / *Verwerfen*); Ausschalten gilt sofort.

| Einstellung | Bedeutung |
|---|---|
| Claude-Zugriff erlauben | Hauptschalter des Vereins. Beim Einschalten bestätigst du den Hinweis zur Datenweitergabe. |
| Was Claude lesen darf | Obergrenze je Bereich: welche Bereiche Mitglieder überhaupt freigeben können: Protokolle, Fotos, Pendenzen, Termine, Dateien, Abgaben. Alles ist zuerst aus. |
| Originale erlauben | Fotos in voller Auflösung, ohne Standort, Seriennummer und Besitzer. Mitglieder schalten es je Verbindung zusätzlich ein. |
| Längste Laufzeit | Höchstens 365 Tage; neue Verbindungen laufen standardmässig 90 Tage. |
| Namen immer ausblenden | Mitglieder können die Namensmaskierung nicht abwählen. |
| Wer darf verbinden? | *Nur ausgewählte Mitglieder* (empfohlen, Standard) oder *Alle mit passender Rolle*. Eine Sperre gilt immer. |

Unter *Mitglieder* schaltest du Personen frei (*Freischalten*), sperrst sie (*Sperren*) oder lässt
sie dem Standard folgen. Unter *Verbindungen* (aktiv/beendet) öffnet ein Klick auf den Namen die
Details mit *Was Claude sieht* (Bereiche und Filter in Worten), Ablauf und letztem Zugriff; von
dort oder über das Listen-Symbol kommst du zum Zugriffsprotokoll (Zeitpunkt, Werkzeug, Anzahl) – aber keine einzelnen Inhalte. *Widerrufen*
beendet eine Verbindung sofort. Jede Verbindung erscheint auch unter *Zugangslinks*.

Fotos können Kinder und Jugendliche zeigen. Erlaube Fotos nur, wenn die Einverständnisse
geklärt sind, und empfiehl den Mitgliedern, einzelne Alben zu wählen. Abgaben enthalten
Einreichungen von Personen ausserhalb des Vereins; Mitglieder können sie nur einzeln freigeben.

Erreicht eine Verbindung ein **Tageslimit**, bekommen die Admins einmal pro Tag eine E-Mail
(abschaltbar im Profil unter *Benachrichtigungen › Claude-Zugriff (Verwaltung)*). Meist steckt
eine grössere Auswertung dahinter; bei ungewöhnlich vielen Abrufen das Zugriffsprotokoll prüfen.

## Für Mitglieder: Claude verbinden

Unter *Mein Profil › Verbindungen*, Block *Claude* (noch ohne Verbindung: *Einrichten*):

1. *Claude verbinden* wählen und der Verbindung einen Namen und eine Laufzeit geben.
2. Bereiche wählen (nur, was der Verein erlaubt).
3. Filter setzen:
    - **Protokolle:** immer nur abgeschlossene; Vorlagen und Zeitraum wählbar.
      *Personennamen ausblenden* ist standardmässig an. Strukturierte Namen (Anwesenheit,
      Zuständige, Ein- und Austritte) werden sicher entfernt; im Freitext werden bekannte Namen
      ersetzt, Spitznamen und Namen von Dritten können stehen bleiben. Kontaktangaben werden
      ebenfalls ausgeblendet: E-Mail-Adressen, Telefonnummern, IBAN und AHV-Nummern erscheinen als
      «[E-Mail]», «[Telefon]», «[IBAN]» bzw. «[AHV-Nr.]» (ungewöhnliche Schreibweisen wie
      «anna at beispiel punkt ch» erkennt die Maskierung nicht). Bei Pendenzen und Terminen ist der
      Tag-Filter von Claude mit Namensmaskierung nicht verfügbar; die Tags der Verbindung gelten weiter.
    - **Fotos:** Alben und/oder einzelne Fotos; Quelle, Tags und Zeitraum grenzen weiter ein.
      Claude bekommt verkleinerte Bilder (1024 px) ohne Standort und Kamera. Originale nur mit
      eigenem Schalter. Fotos aus Cloud-Importen (Google, Microsoft, Dropbox, WebDAV) sind
      standardmässig blockiert; Importe aus Microsoft, Dropbox und WebDAV lassen sich mit dem Schalter
      «Cloud-Importe (Microsoft, Dropbox, WebDAV) freigeben» ausdrücklich freigeben (seit 1.10.2, gilt als
      Erweitern). Importe aus Google Drive und Google Fotos sind nie dabei.
    - **Pendenzen:** standardmässig nur offene; wahlweise nur eigene und nach Tags. Bussen und
      Pendenzen aus Protokoll-Entwürfen sind nie dabei.
    - **Termine:** Zeitraum und Termin-Tags. Personenlisten (Leitung, Teilnehmende) gehen nie an
      Claude, nur ihre Anzahl.
    - **Dateien:** Quelle, Tags, Zeitraum und/oder einzelne Dateien. Claude bekommt nur den Text der
      Dokumente, nie die Originaldatei; Protokoll-PDFs sind nie dabei. Dateien aus Cloud-Importen sind
      standardmässig blockiert, Freigabe wie bei den Fotos.
    - **Abgaben:** nur einzeln gewählte Abgaben (es gibt kein «alle»). Fotos verkleinert,
      Dokumente als Text. Die Inhalte stammen oft von Personen ausserhalb des Vereins.
    - In allen Bereichen mit Texten ist *Personennamen ausblenden* standardmässig an.
4. In der Zusammenfassung zeigt die Vorschau, *was Claude sehen würde*. Hinweis lesen,
   bestätigen, Anmeldung bestätigen.
5. Die Verbindung ist **30 Minuten** bereit. In Claude unter *Einstellungen › Connectors* die
   angezeigte **Connector-Adresse** als eigenen Connector hinzufügen. Claude öffnet hocX:
   anmelden, Verbindung prüfen, *Verbinden*.

Du kannst höchstens drei Verbindungen gleichzeitig haben. *Ändern oder verlängern*,
*Zugriffe ansehen* (90 Tage) und *Widerrufen* stehen im Menü jeder Verbindung. Nach einem
Passwortwechsel oder «überall abmelden» musst du mit *Neu verbinden* neu bestätigen.

In Team- und Enterprise-Konten von Claude fügt ein Owner den Connector hinzu.

Du bekommst eine E-Mail, wenn in deinem Konto eine Verbindung angelegt oder erweitert wird, wenn
die Verwaltung sie widerruft (oder hocX sie aus Sicherheitsgründen beendet) und 7 Tage vor dem
Ablauf. Deine Verbindungen und dein Zugriffsprotokoll sind auch im Export deiner Daten enthalten.
