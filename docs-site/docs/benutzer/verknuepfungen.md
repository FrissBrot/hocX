# Verbindungen und Kalender-Abo

Unter *Mein Profil › Verbindungen* (Desktop: Klick auf den eigenen Namen, dann *Mein Profil*;
Handy: *Mehr › Konto › Mein Profil*) siehst du alles, was ausserhalb von hocX mit deinem Konto
auf Daten zugreift: **Kalender-Abos**, Geräte mit **Apple Erinnerungen** ([Anleitung](erinnerungen.md))
und **Claude** ([Anleitung](claude-zugriff.md)). Je Eintrag stehen die übertragenen Daten
(Umfang, Tags, Feiertage, Abhaken), wann zuletzt abgerufen wurde, und die Aktionen
*Widerrufen* sowie *Neue URL* bzw. *Neues Passwort*. Was noch nicht eingerichtet ist, steht als
kurze Zeile mit *Einrichten* darunter. Bis hocX 1.9.0 hiess die Seite *Verknüpfungen*
(Benutzermenü); die alte Adresse leitet weiter.

Mit dem Kalender-Abo lassen sich die eigenen Termine und Pendenzen als Kalender in
**Apple Kalender**, **Google Kalender** oder **Outlook** anzeigen. Auf den Seiten *Termine* und
*Pendenzen* führt ein kleiner Hinweis direkt dorthin.

## Was übertragen wird

| Kalender | Inhalt | Wer |
|---|---|---|
| Termine | Alle Termine des Mandanten als Ganztageseinträge, abgesagte als „abgesagt“ | Schreibende, Admins |
| Todos | Todos mit Fälligkeitsdatum als Ganztageseinträge (☐ offen, ✓ erledigt) – wahlweise nur die eigenen oder alle sichtbaren | alle Rollen |

Übertragen werden Einträge von etwa einem halben Jahr zurück bis zwei Jahre voraus. Mit
*Nur Titel und Datum übertragen* bleiben Beschreibung, Ort und Namen weg.

Vertrauliche Termine erscheinen immer nur als Block «Vertraulich – in hocX öffnen» mit Zeit, ohne
Titel, Beschreibung und Ort – im Kalender-Abo und in CalDAV, auch wenn sonst Details übertragen
werden. Termine über deiner eigenen Stufe fehlen ganz (siehe
[Stufe eines Termins](termine.md#stufe)).

## Tag-Filter {#tags}

Mit *Nur mit diesen Tags* kommt nur, was **mindestens einen** der gewählten Tags trägt (Termine:
das Feld *Tag*, Pendenzen: ihre Tags). Ohne Auswahl kommt alles. Die Vorschau zeigt, wie viele
Einträge gerade passen. Den Filter kannst du jederzeit ändern – die Abo-URL bleibt gleich.

Empfohlen für iPhone, iPad, Mac und Android ist seit hocX 1.10 die Einrichtung **auf dem Gerät**:
ein Konto mit den Terminen als Kalender und den Pendenzen als Liste in Erinnerungen, aktueller
als ein Abo – siehe [Termine und Pendenzen auf dem Gerät](erinnerungen.md). Den Abo-Link
brauchst du vor allem für **Google Kalender** und **Outlook**; er steht unter *Weitere
Möglichkeiten*.

## Einrichten

1. Bei *Kalender-Abos* *Einrichten* wählen, Optionen prüfen und *Abo erstellen*.
2. **Apple** (iPhone, iPad, Mac): *Apple Kalender* antippen und das Abo bestätigen.
3. **Google** / Android: *Google Kalender* öffnen und hinzufügen. Der Kalender erscheint danach
   auch in der Kalender-App auf Android-Handys.
4. **Outlook**: *Outlook* öffnen (Outlook im Web) oder in Outlook *Kalender hinzufügen › Aus dem
   Internet abonnieren* und die Abo-URL einfügen.

Das Abo funktioniert **nur in eine Richtung**: Änderungen werden in hocX gemacht.
Apple lädt etwa stündlich neu, Google nur alle paar Stunden.

## Sicherheit

Die Abo-URL ist geheim – wer sie kennt, kann den Kalender lesen. *Neue URL* macht die
alte sofort ungültig. Nach „überall abmelden“ oder einem Passwortwechsel wird die URL ebenfalls
ungültig und muss neu erzeugt werden. Deaktivierte Konten und geänderte Rechte wirken sofort.
