# Claude-Zugriff

Mit dem Claude-Zugriff gibst du deinem **persönlichen Claude** (claude.ai oder die Claude-App)
ausgewählte Daten der Organisation zum **Lesen** frei. Claude kann in hocX nichts ändern, nichts löschen
und sieht nie Finanzen, Bussen oder Entwürfe. Vertrauliche Inhalte (Protokolle, Dateien, Fotos,
Termine und Abgaben mit der Stufe «vertraulich») gibt hocX nie an Claude weiter – auch nicht, wenn
deine Rolle sie sehen darf; sie erscheinen in keiner Liste. Die Funktion ist ein eigenes Abo-Feature und
standardmässig überall ausgeschaltet.

!!! warning "Daten gehen an Anthropic (USA)"
    Was du freigibst, liest dein Claude-Konto bei Anthropic. hocX hat keinen Einfluss darauf, was
    dort damit geschieht. Gib nur frei, was du für deine Arbeit in der Organisation brauchst.

## Für Administratoren: freischalten

*Einstellungen › Organisation › Claude-Zugriff* (Recht «Einstellungen verwalten»). Oben steht der
Hauptschalter mit dem Zustand, der Connector-Adresse zum Kopieren und den Limits je Verbindung;
darunter die Reiter *Einstellungen*, *Mitglieder* und *Verbindungen*. Änderungen an den
Einstellungen sammelt eine Leiste unten (*Speichern* / *Verwerfen*); Ausschalten gilt sofort.

| Einstellung | Bedeutung |
|---|---|
| Claude-Zugriff erlauben | Hauptschalter der Organisation. Beim Einschalten bestätigst du den Hinweis zur Datenweitergabe. |
| Was Claude lesen darf | Obergrenze je Bereich: welche Bereiche Mitglieder überhaupt freigeben können: Protokolle, Fotos, Pendenzen, Termine, Dateien, Abgaben. Alles ist zuerst aus. |
| Originale erlauben | Fotos in voller Auflösung, ohne Standort, Seriennummer und Besitzer – zum Ansehen und als unveränderte Originaldatei per Download-Link (siehe [Originale](#originale)). Mitglieder schalten es je Verbindung zusätzlich ein. |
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
Einreichungen von Personen ausserhalb der Organisation; Mitglieder können sie nur einzeln freigeben.

Erreicht eine Verbindung ein **Tageslimit**, bekommen die Admins einmal pro Tag eine E-Mail
(abschaltbar im Profil unter *Benachrichtigungen › Claude-Zugriff (Verwaltung)*). Meist steckt
eine grössere Auswertung dahinter; bei ungewöhnlich vielen Abrufen das Zugriffsprotokoll prüfen.

## Für Mitglieder: Claude verbinden

Unter *Mein Profil › Verbindungen*, Block *Claude* (noch ohne Verbindung: *Einrichten*):

1. *Claude verbinden* wählen und der Verbindung einen Namen und eine Laufzeit geben.
2. Bereiche wählen (nur, was die Organisation erlaubt).
3. Filter setzen:
    - **Protokolle:** immer nur abgeschlossene; Vorlagen und Zeitraum wählbar.
      *Personennamen ausblenden* ist standardmässig an. Strukturierte Namen (Anwesenheit,
      Zuständige, Ein- und Austritte) werden sicher entfernt; im Freitext werden bekannte Namen
      ersetzt, Spitznamen und Namen von Dritten können stehen bleiben. Kontaktangaben werden
      ebenfalls ausgeblendet: E-Mail-Adressen, Telefonnummern, IBAN und AHV-Nummern erscheinen als
      «[E-Mail]», «[Telefon]», «[IBAN]» bzw. «[AHV-Nr.]» (ungewöhnliche Schreibweisen wie
      «anna at beispiel punkt ch» erkennt die Maskierung nicht). Bei Pendenzen und Terminen ist der
      Tag-Filter von Claude mit Namensmaskierung nicht verfügbar; die Tags der Verbindung gelten weiter.
      Den Block «Personen anzeigen» sieht Claude nur als Namensliste, ohne Übernamen, Funktionen
      und Kontaktdaten; ein Protokoll mit Kontaktdaten ist vertraulich und erreicht Claude nie.
    - **Fotos:** Alben und/oder einzelne Fotos; Quelle, Tags und Zeitraum grenzen weiter ein.
      Claude bekommt verkleinerte Bilder (1024 px) ohne Standort und Kamera. Originale nur mit
      eigenem Schalter (siehe [Originale](#originale)). Fotos aus Cloud-Importen (Google, Microsoft,
      Dropbox, WebDAV) sind standardmässig blockiert; Importe aus Microsoft, Dropbox und WebDAV lassen
      sich mit dem Schalter «Cloud-Importe (Microsoft, Dropbox, WebDAV) freigeben» ausdrücklich
      freigeben (seit 1.10.2, gilt als Erweitern). Importe aus Google Drive und Google Fotos sind nie
      dabei. Ist ein Foto mit einem Termin verknüpft (beim Hochladen
      gewählt, per Aufnahmedatum zugeordnet, Abgabe zu einem Termin oder Protokoll zum Termin),
      bekommt Claude den Termin mit (Titel, Datum) und kann Fotos nach Termin suchen, z. B.
      «Fotos vom Schneetag». Das gibt keine weiteren Fotos frei und setzt den Bereich Termine
      nicht voraus. Termin-Angaben sieht Claude nur, wenn du Termine lesen darfst und die Organisation
      Termine für Claude erlaubt; enthält die Verbindung den Bereich Termine, nur die dort
      freigegebenen Termine.
    - **Pendenzen:** standardmässig nur offene; wahlweise nur eigene und nach Tags. Bussen und
      Pendenzen aus Protokoll-Entwürfen sind nie dabei.
    - **Termine:** Zeitraum und Termin-Tags. Personenlisten (Leitung, Teilnehmende) gehen nie an
      Claude, nur ihre Anzahl.
    - **Dateien:** Quelle, Tags, Zeitraum und/oder einzelne Dateien. Claude bekommt nur den Text der
      Dokumente, nie die Originaldatei; Protokoll-PDFs sind nie dabei. Seit 1.19 gehört dazu auch der
      per Texterkennung gelesene Text von Bildern, die über Dateien oder Abgaben hochgeladen wurden
      (nie das Bild selbst, nie Fotos der Galerie; nur mit dem Recht, Fotos zu sehen). Dateien aus Cloud-Importen sind
      standardmässig blockiert, Freigabe wie bei den Fotos.
    - **Abgaben:** nur einzeln gewählte Abgaben (es gibt kein «alle»). Fotos verkleinert,
      Dokumente als Text. Die Inhalte stammen oft von Personen ausserhalb der Organisation.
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

## Sichtbarkeit, Zahlen und Quellen {#sichtbarkeit}

Seit 1.16 hat Claude zusätzlich:

| Werkzeug | Wofür | Was Claude bekommt |
|---|---|---|
| `hocx_whoami` | «Warum sieht Claude das nicht?» | Je Bereich, ob er lesbar ist, und sonst den Grund: nicht in der Verbindung gewählt, von der Organisation nicht erlaubt, Leserecht fehlt deiner Rolle (mit Name des Rechts) oder in der Verbindung nichts ausgewählt. Dazu deine Leserechte über Claude, die Namensmaskierung je Bereich und die Obergrenze «intern». Keine Inhalte und keine Namen. |
| `todo_stats` | Fragen wie «Wie viele Pendenzen sind überfällig?» | Von hocX gerechnete Zahlen: gesamt, offen, in Arbeit, erledigt, abgebrochen, überfällig, ohne Fälligkeit, fällig in 7 und 30 Tagen, erledigt in den letzten 30 Tagen, wahlweise offene je Fälligkeitstag (bis 60 Tage). Gezählt wird genau, was die Pendenzenliste für Claude zeigen würde – mit denselben Filtern der Verbindung, ohne Entwürfe und ohne Vertrauliches. Keine Bussen. |

Seit 1.17 kommen Suche und Auswertungen dazu:

| Werkzeug | Wofür | Was Claude bekommt |
|---|---|---|
| `protocol_search` | «Was wurde zum Budget beschlossen?» | Volltextsuche in den Texten abgeschlossener Protokolle (Texte, Aufzählungen). Je Treffer die Fundstelle – Protokoll, Traktandum, Block – und ein kurzer Auszug. Es gilt dieselbe Leseregel wie für die Protokollliste: keine Entwürfe, kein Vertrauliches, Lesekreise und die Filter der Verbindung. Mit Namensmaskierung kann Claude nicht nach einem Namen suchen, nur nach einem Platzhalter wie «Person 3». |
| `file_text_search` | «In welchem Dokument steht etwas zum Lagerplatz?» | Volltextsuche im erkannten Text der Dokumente, die die Verbindung freigibt, mit kurzem Auszug. Stufe je Datei: höchstens «intern». Den ganzen Text liefert weiterhin `file_get_text`. |
| `attendance_stats` | «Wie viele haben fürs Lager zugesagt?» | Von hocX gerechnete Zahlen je Termin mit Anwesenheitserfassung (eingeladen, zugesagt, abgemeldet, offen, anwesend, verspätet, entschuldigt, abwesend) und die Summe über den Zeitraum. Keine Namen, keine Abmeldegründe. |
| `stats_overview` | «Wie war die Anwesenheit dieses Jahr?» | Anzahl abgeschlossener Protokolle und Anwesenheit aus den Anwesenheitsblöcken, gesamt und je Monat. Je Person nur deine eigene Zeile, ausser die Organisation zeigt die Statistik je Person allen. Keine Bussen, keine Finanzen. |

Die Terminliste lässt sich zusätzlich nach Kategorie filtern, abgesagte Termine ausblenden und –
nur ohne Namensmaskierung – nach einem Text im Titel durchsuchen (mit Maskierung wird die Suche wie
der Tag-Filter ignoriert, damit die Treffer keine Namen verraten).

Pendenzen, Termine und Protokolle tragen eine **Quelle** (Titel, Datum, Pfad in hocX), damit Claude
angeben kann, woher eine Aussage stammt. Der Pfad ist relativ, z. B. `/protocols/…` für ein
Protokoll, `/todos?todo=…` öffnet die Pendenz, `/events` die Terminliste; Titel sind wie die übrigen
Angaben maskiert.

## Originale {#originale}

Erlauben Organisation und Verbindung Originale, hat Claude zwei zusätzliche Werkzeuge:

| Werkzeug | Wofür | Was Claude bekommt |
|---|---|---|
| *Foto in voller Qualität* | Ansehen, Bildbeschreibung in hoher Qualität | Das Bild direkt, höchstens ca. 5 MB und 8000 px; grössere Fotos werden dafür verkleinert bzw. neu kodiert. |
| *Originaldatei herunterladen* | Layout, Druck, Weiterverarbeitung | Einen Download-Link zur **unveränderten** Datei (Pixel und Kodierung wie hochgeladen, bis 100 MB) plus Dateiname, Format, Grösse und Pixelmasse. |

In beiden Fällen fehlen Standort, Seriennummer, Kamera und Besitzer; bei der Originaldatei werden
nur diese Angaben entfernt, das Bild selbst wird nicht neu gespeichert. Unterstützt sind JPEG, PNG
und WebP; andere Formate (z. B. HEIC aus der Abgabebox) lassen sich nicht unverändert bereinigen
und gibt es nur über *Foto in voller Qualität*.
Es gelten dieselben Freigaben wie beim Ansehen: Fotos aus blockierten Cloud-Importen und aus Google
Drive oder Google Fotos gibt es weder in voller Qualität noch als Download-Link.

Der Download-Link gilt **10 Minuten** und **nur einmal**; Claude lädt ihn ohne Anmeldung (z. B. in
seiner Code-Umgebung). Jeder ausgegebene Link zählt zum Tageslimit für Originale; läuft er
ungenutzt ab, wird er zurückgebucht. Im Zugriffsprotokoll stehen Ausgabe, Download und Verfall.
Offene Links erscheinen unter *Zugangslinks*; ein Widerruf der Verbindung macht sie sofort
wertlos.
