# Externe Quellen und Aktivitäten (eCamp)

hocX kann das Programm eines **eCamp-Lagers** holen und daraus **Aktivitäten** machen: Zeiträume mit
Titel, zum Beispiel «Geländespiel, 12.07. 14:00–16:30». Die Programmnummer aus eCamp (z. B. «7.1») steht nicht im Titel. Fotos werden über ihre Aufnahmezeit
automatisch einer Aktivität zugeordnet, ohne dass jemand bestätigen muss. Aktivitäten sind keine Termine: sie erscheinen
nicht in der Terminliste, in Protokollen oder Pendenzen.

Feiertage und Schulferien (OpenHolidays) kommen dagegen als **Termine** (Zeitraum je Verbindung einstellbar, Standard bis Ende übernächstes Jahr): siehe
[Feiertage und Schulferien](feiertage.md).

## Lager verbinden {#verbinden}

**Einstellungen › Externe Quellen › Quelle verbinden** (Recht «Externe Quellen verwalten»,
standardmässig nur Organisations-Admins). Der Dialog führt in Schritten durch das Verbinden:

1. **Weg:** «Mit eCamp-Anmeldung» (empfohlen) oder «Programmdatei hochladen» (ohne Passwort, siehe unten).
2. **Anmeldung:** E-Mail und Passwort deines eCamp-Kontos eingeben, dann «Meine Lager anzeigen».
3. **Lager:** Lager auswählen oder unter «Anderes Lager» die Adresse einfügen (Lager in eCamp öffnen,
   Adresse aus dem Browser kopieren). Den Namen in hocX kannst du anpassen.
4. **Abgleich:** Wählen, was mit dem Passwort geschieht:

| | Nur einmalig verwenden | Passwort in hocX merken |
|---|---|---|
| Passwort | wird nach dem Abruf sofort verworfen | verschlüsselt gespeichert, nie angezeigt |
| Abgleich | per Klick, jedes Mal neu anmelden | automatisch (stündlich bis täglich) |
| Zustimmung | nicht nötig | ausdrücklich nötig |

Das gespeicherte Passwort gilt für dein **ganzes** eCamp-Konto. hocX löscht es sofort, wenn du auf
«nur einmalig» wechselst, die Verbindung trennst, eCamp die Anmeldung ablehnt oder dein hocX-Konto
gelöscht wird bzw. das Recht verliert.

### Anmeldung über MiData, Google, cevi.db oder jubla.db {#ohne-passwort}

Solche eCamp-Konten haben kein Passwort. Zwei Wege:

- In eCamp über «Passwort vergessen» ein Passwort setzen und wie oben verbinden.
- **Programmdatei hochladen:** Im Browser bei eCamp anmelden, die Adresse
  `https://app.ecamp3.ch/api/camps/<Lager-ID>/activities.jsonhal` öffnen (die Lager-ID sind die
  12 Zeichen nach `/camps/` in der Lager-Adresse), die Seite als Datei speichern und in hocX unter
  «Programmdatei hochladen» auswählen. Optional dazu `…/api/camps/<Lager-ID>.jsonhal` (liefert den
  Lagernamen und die Perioden). Für einen neuen Stand lädst du die Datei erneut hoch.
  Die Anleitung steht auch im Dialog: Fügst du dort die Adresse des Lagers ein, erstellt hocX beide
  Links fertig zum Öffnen oder Kopieren.

Unter jeder Verbindung stehen ihre Lager mit einem Schalter «Im Abgleich»: ein ausgeschaltetes Lager
überspringt hocX beim Abgleich, seine Aktivitäten bleiben.

## Abgleich {#abgleich}

- Geänderte Aktivitäten werden aktualisiert, die Fotos neu zugeordnet.
- Eine in eCamp gelöschte Aktivität verschwindet in hocX erst, wenn sie in **zwei** vollständigen
  Abgleichen in Folge fehlt. Ein fehlgeschlagener Abruf löscht nie etwas.
- **Pausiert:** Lehnt eCamp die Anmeldung ab (z. B. Passwort geändert), pausiert hocX die Verbindung,
  löscht das gespeicherte Passwort und benachrichtigt dich. hocX versucht es nicht weiter. Unter
  «Einstellungen» der Verbindung das Passwort neu eingeben.
- Ist eCamp nicht erreichbar, versucht hocX es mit wachsendem Abstand erneut und pausiert nach
  mehreren Fehlschlägen (das Passwort bleibt dann gespeichert).

## Trennen {#trennen}

«Trennen» löscht Passwort und Sitzung sofort. Du wählst, ob die Aktivitäten als eigene Aktivitäten
bleiben (Fotos bleiben zugeordnet) oder gelöscht werden (die Fotos gehören dann zu einer anderen passenden Aktivität, falls es eine gibt). Fotos werden nie gelöscht.

## Aktivitäten {#aktivitaeten}

**Fotos › Aktivitäten** zeigt alle Aktivitäten mit Zeit, Ort, Quelle und Anzahl Fotos.

- **Neue Aktivität / CSV-Import** (Recht «Aktivitäten verwalten»): eigene Aktivitäten ohne eCamp. CSV mit den
  Spalten Titel, Start, Ende, Ort; nur ein Datum ergibt einen ganztägigen Zeitraum. Vor dem Einlesen
  siehst du eine Vorschau mit den fehlerhaften Zeilen.
- Aktivitäten aus eCamp werden in eCamp geändert und sind in hocX nur lesbar.
- Ein Klick auf die Fotozahl zeigt die Fotos der Aktivität. Gezählt werden nur Fotos, die dieser
  Aktivität zugeordnet sind: ein Lager zählt die Fotos, für die keine kleinere Aktivität passt.
- Auf dem Handy öffnest du die Aktivitäten über das Kalender-Symbol oben rechts in den Fotos.

### Suche {#suche}

Die Fotosuche findet Fotos auch über den Titel ihrer Aktivität: «Geländespiel» zeigt alle Fotos,
die dem Geländespiel zugeordnet sind. Tippfehler und Wortteile werden wie bei Tags und
Alben toleriert. Löschst du die Aktivität, findet die Suche das Foto über die Aktivität, der es
danach zugeordnet ist.

### Recht «Aktivitäten verwalten» {#recht}

Anlegen, Ändern und CSV-Import brauchen das Recht **Aktivitäten verwalten**. Fotos fest einer
Aktivität zuordnen (siehe unten) braucht wie beim Termin «Fotos verwalten». Admins und die Standardrolle «Schreiber» haben es; beim Update bekommt
es jede Rolle, die schon «Fotos verwalten» hatte. Unter Zugriff › Rollen lässt es
sich einzeln vergeben oder entziehen. Ansehen kann die Aktivitäten, wer Fotos ansehen darf.

### Zuordnung der Fotos {#zuordnung}

- Ein Foto gehört zur **kürzesten** Aktivität, in deren Zeitraum es aufgenommen wurde. Ein Foto vom
  15.07. um 11:00 gehört zu «Zaubertrank / Kräuterkunde» (10:00–12:00), nicht zum «Hauptlager»
  (07.–20.07.). Den übergeordneten Rahmen bildet wie bisher der Termin (nach Datum).
- **Parallele Programme:** Sind mehrere passende Aktivitäten gleich kurz (z. B. vier Gruppen auf der
  Zweitageswanderung, alle 09:00–11:00), gehört das Foto zu allen und zählt bei jeder. Die
  Foto-Ansicht zeigt eine Zeile mit dem gemeinsamen Anfang der Titel («Zweitageswanderung
  Knochenknacker» und «Zweitageswanderung Bigfoots» → «Zweitageswanderung»), sonst die Titel
  («Kochen, Basteln, +2»). Gehört das Foto zu einer bestimmten Gruppe, ordne es fest zu (siehe unten).
- Es zählt die Aufnahmezeit (eine Korrektur geht vor dem Wert der Kamera), nie das Upload-Datum.
  Fotos ohne Uhrzeit werden nur ganztägigen Zeiträumen (Lager, Lagertag) zugeordnet.
- Korrigierst du die Aufnahmezeit, wird die Zuordnung neu berechnet. Kommt eine kürzere Aktivität
  dazu, wechseln die Fotos dorthin; wird sie gelöscht oder verkürzt, gehören die Fotos wieder zur
  nächstgrösseren (z. B. zum Lager).
- In der Foto-Ansicht steht die Aktivität unter **Details**, gleich wie der Termin, mit einem Link auf
  die Aktivität. Bestätigen ist nicht nötig.
- **Fest zuordnen** wie beim Termin: Fotos auswählen, in der Leiste **Aktivität**, Aktivität wählen
  und «Fest zuordnen» (genau diese eine Aktivität; bleibt dann, auch wenn sich Zeiten ändern). «Automatisch nach Aufnahmezeit»
  gibt die Fotos an die Regel zurück. Die Schaltfläche erscheint, sobald es Aktivitäten gibt.
- Zeiten sind Ortszeit, so wie die Kamera sie aufzeichnet. Geht die Kamerauhr falsch, zuerst die
  Aufnahmezeit korrigieren (siehe [Upload-Verlauf](upload-verlauf.md)).

## Mitglieder aus MiData, jubla.db oder cevi.db {#hitobito}

Pflegt euer Verband die Mitglieder in einer Mitgliederdatenbank (Pfadi: MiData, db.scout.ch; Jubla: JublaDB, db.jubla.ch; Cevi: CeviDB, db.cevi.ch),
übernimmt hocX Namen, E-Mail sowie Ein- und Austritt automatisch. hocX liest nur und schreibt nie
zurück. Wer hocX «mit der JublaDB verbinden» will (oder mit MiData bzw. der CeviDB), richtet dafür die
Quelle **hitobito (MiData, jubla.db, cevi.db)** ein; alle drei Datenbanken laufen auf derselben
Software. Einrichten können Personen mit den Rechten «Externe Quellen verwalten» und «Personen
verwalten».

1. **Einstellungen › Externe Quellen › Quelle hinzufügen › hitobito (MiData, jubla.db, cevi.db).**
2. **Zugang:** Datenbank wählen und einen API-Schlüssel einfügen.
3. **Gruppen und Rollen:** Voreingestellt ist das Leitungsteam. Kinder schaltest du per Häkchen dazu.
   Austritte, Ehemalige und Versandadressen zählen nie.
4. **Vorschau:** hocX zeigt, wen es sicher zuordnet, was ein Vorschlag ist und wer neu angelegt wird.
   Du entscheidest je Person: verknüpfen, neu anlegen, später entscheiden oder ignorieren.
5. **Abgleich:** alle 6, 12 oder 24 Stunden, dazu jederzeit «Jetzt abgleichen».

### Jubla: API-Schlüssel in der Schar anlegen {#jubla-schluessel}

1. Auf db.jubla.ch anmelden und die Seite **deiner Schar** öffnen (nicht Region oder Kanton).
2. Pfeil neben «Bearbeiten» › «API-Keys» › «API-Key hinzufügen».
3. Name «hocX», Berechtigung «Leserechte auf dieser Ebene», Häkchen nur bei «Personen» und «Gruppen».
4. Speichern, Schlüssel kopieren und in hocX einfügen.

Den Menüpunkt sehen nur Scharleitung, Lagerleitung und Adressverwaltung der Schar. Der Schlüssel gilt,
bis ihn jemand in der jubla.db löscht.

### Was beim Abgleich passiert {#hitobito-abgleich}

Deine Mitgliederdatenbank führt die übernommenen Angaben (ab hocX 1.12): Vorname, Nachname, Anzeigename, E-Mail sowie
Ein- und Austritt verknüpfter Personen sind in hocX gesperrt und mit «Verwaltet über MiData»
(bzw. jubla.db oder cevi.db) gekennzeichnet. Ändern kannst du sie nur dort – der Link
«In jubla.db öffnen» führt direkt zur Person. Der nächste Abgleich übernimmt den Wert. Alle anderen
Angaben (Rollen, Login, Präsenzlisten, Tarif …) bearbeitest du weiterhin in hocX.

- Der Wert aus der Mitgliederdatenbank gilt immer; Rückfragen zu einzelnen Feldern gibt es nicht mehr. Ist ein Feld
  dort leer, bleibt der Wert in hocX stehen (gesperrt).
- Austritte trägt hocX automatisch ein. Nur bei Personen mit dem Recht «Zugänge verwalten» fragt hocX
  zuerst («Entscheidungen öffnen»), damit niemand die letzte Administration aussperrt. Einen
  Wiedereintritt von Personen mit Login bestätigst du dort ebenfalls (er schaltet den Login wieder frei). Personen
  werden nie gelöscht; Protokolle, Bussen und Pendenzen bleiben.
- **Login-Adresse:** Weicht die E-Mail aus der Mitgliederdatenbank von der Login-Adresse ab, ändert hocX die
  Login-Adresse nie von selbst und verschickt nichts. Die neue Adresse erscheint als Vorschlag: für die
  Person unter «Mein Konto», für die Verwaltung auf der Personenseite und unter «Entscheidungen öffnen».
  «Übernehmen» (die Person selbst oder jemand mit «Zugänge verwalten», mit erneuter Anmeldung) schickt
  einen Bestätigungslink an die neue Adresse; die bisherige bekommt einen Hinweis und gilt bis zur
  Bestätigung weiter. «Ignorieren» blendet den Hinweis für genau diese Adresse aus – übernehmen lässt
  sie sich weiterhin über «E-Mail aus … übernehmen». Wird die Adresse in der Mitgliederdatenbank wieder
  zurückgesetzt, verfallen Vorschlag und Link. Ohne eingerichteten E-Mail-Versand lässt sich der
  Vorschlag nicht übernehmen. Personen ohne Login übernehmen die E-Mail direkt.
- **Verknüpfung aufheben:** auf der Personenseite («Verknüpfung mit MiData aufheben» bzw. jubla.db oder cevi.db) oder unter
  **Verknüpfungen verwalten** in der Seitenleiste der Verbindung. Die Person bleibt mit ihren heutigen
  Angaben bestehen und ist wieder frei bearbeitbar; der Abgleich verknüpft sie nicht neu und legt sie
  nicht neu an. Unter «Nicht übernommen» kannst du sie **wieder verknüpfen** (mit dem bisherigen oder
  einem anderen Mitglied – die Felder sind dann wieder gesperrt) oder **neu zuordnen** (beim nächsten
  Abgleich wie eine neue Person).
- Ist die Verbindung pausiert oder getrennt, sind die Felder wieder bearbeitbar.
- Übername, Adresse, Telefon und Geburtsdatum übernimmt hocX nur, wenn du sie ausdrücklich zuschaltest
  (siehe «Kontaktangaben übernehmen»); ab Werk sind alle vier aus. J+S- und AHV-Nummer übernimmt hocX nie.
- **Trennen** beendet den Abgleich und löscht den gespeicherten Schlüssel. Die Personen bleiben.
  Lösche den Schlüssel auch in MiData, jubla.db oder cevi.db.

### Kontaktangaben übernehmen {#hitobito-kontaktangaben}

Unter **Einstellungen › Externe Quellen › (Verbindung) › Übernahme einstellen** legst du fest, welche
Kontaktangaben hocX aus der Mitgliederdatenbank übernimmt – je Feld einzeln und **ab Werk alle aus**:

- **Übername**, **Adresse** (Strasse, Hausnummer, PLZ, Ort, Land), **Telefon** (Mobile in «Mobil», die
  erste andere Nummer in «Weitere») und **Geburtsdatum**.

Eingeschaltete Felder gehören danach der Mitgliederdatenbank: Sie sind in hocX gesperrt, mit «Verwaltet
über MiData» (bzw. jubla.db oder cevi.db) gekennzeichnet und werden beim nächsten Abgleich übernommen.
Ein leeres Feld in der Mitgliederdatenbank überschreibt nie einen Wert in hocX. **Ausschalten** gibt
das Feld wieder frei und lässt den zuletzt übernommenen Wert stehen. Möchtest du einen gesperrten Wert
entfernen, kannst du ihn als Löschwunsch leeren – der nächste Abgleich übernimmt ihn jedoch neu, solange
das Feld eingeschaltet ist. Die vier Felder brauchen das Recht «Externe Quellen verwalten» und «Personen
verwalten»; die Änderung verlangt eine frische Anmeldung.

### Rollen als Funktion {#hitobito-rollen-funktion}

Ebenfalls unter **Übernahme einstellen** kannst du Rollen aus der Mitgliederdatenbank als Einträge der **Funktions-Liste**
führen (ab Werk aus). Dann entsteht je gezähltem Rollentyp ein Eintrag mit den Personen, die diese Rolle
aktuell haben, und dem Beginn («Seit») aus der Mitgliederdatenbank. Beendete Rollen fallen aus dem Eintrag;
der Verlauf bleibt im Journal (mit «bis»-Datum). In der Tabelle der Rollentypen wählst du je Typ, ob er
**zählt**, **ausgeschlossen** ist oder mit einem anderen Typ **zusammengelegt** wird. Solche Einträge sind
in hocX gesperrt (Hinweis «Verwaltet über …»); ändern lässt sich die Besetzung nur in der
Mitgliederdatenbank. Beim **Ausschalten** verlieren die Einträge ihre Herkunft und bleiben als gewöhnliche
Einträge stehen – wer sie loswerden will, löscht sie in der Liste.

Ist die Funktions-Liste an einen **Lesekreis** gebunden, folgt der Kreis dann der Mitgliederdatenbank:
Das Einschalten verlangt das Recht «Lesekreise verwalten» und die ausdrückliche Bestätigung, dass die
Leserechte dann der Datenbank folgen. Bringt ein einzelner Abgleich sehr viele neue Mitglieder in einen
Kreis, hält hocX den Abgleich für diesen Kreis zurück und meldet ihn der Kreis-Verwaltung; gleicht eine
Person mit dem Recht «Lesekreise verwalten» selbst ab, wird er übernommen.

## Anlässe und Lager aus MiData, jubla.db oder cevi.db {#hitobito-anlaesse}

Ist eine Verbindung zu MiData, jubla.db oder cevi.db eingerichtet, kann hocX auch die **Anlässe und Lager** eurer Ebene
übernehmen – nur lesend, nie umgekehrt.

1. Der API-Schlüssel braucht dafür zusätzlich die Bereiche **«Anlässe»** und **«Teilnehmende von
   Anlässen»**. In der Mitgliederdatenbank: Seite eurer Ebene › «API-Keys» › Schlüssel von hocX bearbeiten ›
   beide Häkchen setzen. Der Schlüssel selbst bleibt gleich. Fehlt ein Bereich, zeigt hocX das
   im Dialog mit dieser Anleitung an.
2. **Einstellungen › Externe Quellen ›** Verbindung zu MiData, jubla.db oder cevi.db öffnen **› Anlässe öffnen** und
   «Anlässe und Lager übernehmen» einschalten.
3. Neue Anlässe meldet die **Glocke** («Neue Anlässe aus MiData» bzw. jubla.db oder cevi.db, nur für Personen, die externe
   Quellen und Personen verwalten). Je Anlass entscheidest du:
   - **Neu in hocX erstellen**,
   - **mit einem bestehenden Termin verknüpfen** (hocX schlägt Termine mit gleichem oder nahem
     Datum und ähnlichem Titel vor, verknüpft aber nie von selbst) oder
   - **ignorieren** (später unter «Ignoriert» wieder aufnehmen).

Ein Lager wird **ein Termin von–bis** (Beginn und Ende aus der Mitgliederdatenbank).

### Zuordnung {#hitobito-anlaesse-zuordnung}

- **Angaben:** Titel, Datum und Uhrzeit, Ort, Beschreibung und «abgesagt» je einzeln übernehmen
  oder nicht. Motto und Kosten lassen sich auf ein Spezial-Textfeld legen, Beginn/Ende zusätzlich
  auf eine Spezial-Zeit (z. B. Besammlung). Beim Neu-Erstellen wählst du Kategorie und Tag.
- **Rollen:** Je Rollengruppe (Leitung, Helfende, Teilnehmende, Weitere) oder je einzelner Rolle
  wählst du ein **Personenfeld** (Leitung, Teilnehmende, Organisatoren, Spezial 1–3 mit euren
  Namen) und/oder eine **Anzahl** (Teilnehmende oder **Spezial Zahl 1–3**).
- **Personenfelder** enthalten nur Mitglieder, die über den Mitglieder-Abgleich mit der Mitgliederdatenbank
  verknüpft sind. Alle anderen erscheinen nur als Zahl mit einem Hinweis.
- **Anzahlen** zählen alle Teilnehmenden der Rolle in der Mitgliederdatenbank, auch nicht verknüpfte – z. B.
  «Anzahl Kinder» im Lager. hocX übernimmt dafür keine Namen und keine Angaben zu den Personen.

Die **Zahlen-Spezialfelder** (Spezial Zahl 1–3) benennst oder blendest du wie die übrigen
Spezialfelder unter **Einstellungen › Termine** um bzw. aus. Sie erscheinen im Termin
(«Weitere Felder»), in der Terminliste («Ansicht › Zahlen-Spezialfelder»), im Document Studio
(Terminliste und «Pro Termin») und im Widget **«Anzahlen je Termin»** der Übersicht.

### Verwaltet über MiData, jubla.db oder cevi.db {#hitobito-anlaesse-sperre}

Übernommene Felder sind im Termin gesperrt und mit **«Verwaltet über MiData»** (bzw. jubla.db oder cevi.db) markiert. Der
Abgleich führt sie im Takt der Verbindung nach (Personenlisten werden ersetzt). Programm, Tag und
alle nicht übernommenen Felder bleiben frei.

- **In der Mitgliederdatenbank abgesagt** (bei Kursen meldet sie den Zustand): der Termin wird als abgesagt
  markiert, wenn «abgesagt» übernommen wird, sonst erscheint ein Hinweis.
- **In der Mitgliederdatenbank gelöscht** oder nicht mehr sichtbar: hocX löscht den Termin nie, sondern zeigt
  einen Hinweis.
- **Verknüpfung aufheben** (im Termin): der Termin behält die letzten Werte, alles ist wieder frei,
  die Mitgliederdatenbank ändert ihn nicht mehr. «Wieder verknüpfen» stellt die Zuordnung wieder her.
- Löschst du den Termin in hocX, gilt der Anlass als ignoriert und wird nicht neu angelegt.

### Für das nächste Jahr {#hitobito-anlaesse-vorlage}

Die Zuordnung wird als **Vorlage** gespeichert (Art, Gruppe und Titel ohne Jahreszahl). Kommt im
Folgejahr ein ähnlicher Anlass (z. B. «Sommerlager 2028» nach «Sommerlager 2027»), ist der
Entscheid vorausgefüllt – inklusive Vorschlag zum Verknüpfen, falls der Termin in hocX schon
erfasst ist. Mit **«Künftig automatisch übernehmen»** erstellt hocX den Termin ohne Rückfrage,
sofern kein passender Termin existiert.
