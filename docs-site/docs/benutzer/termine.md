# Termine

Termine sind die Anlässe deiner Organisation: Sitzungen, Trainings, Lager, Elternabende. Sie
erscheinen an mehreren Stellen:

- **Eigenständige Terminverwaltung** unter *Termine*, für den Gesamtüberblick.
- **In Protokollen**, z. B. als Terminliste-Block oder für Elemente/Blöcke, die sich
  "pro Termin" wiederholen (etwa ein Traktandum, das bei jedem Trainingstermin erneut
  auftaucht).
- **In der Abgabebox**, wenn eine Abgabe pro Termin gesammelt wird (siehe
  [Abgabebox](abgabebox.md)), sowie in Fotoalben und Statistiken.

Im Protokoll-Vorbereitungsmodus (Status **In Vorbereitung**) werden Termine über ein
Terminübersicht-Popup zugeordnet: bestehende Termine im Zyklus suchen und übernehmen,
oder direkt einen neuen Termin anlegen. Ein Filter-Tag am Block sorgt dafür, dass nur
passende Termine vorgeschlagen werden.

!!! info "Berechtigungen"
    Termine ansehen dürfen Konten mit «Sitzungen ansehen» (Standardrollen: alle). Ohne
    «Sitzungen bearbeiten» zeigt hocX die Termine nur zum Lesen an: ohne Anlegen, Löschen,
    CSV-Import und mit gesperrten Feldern. Siehe [Rollen & Berechtigungen](rollen.md).

## Termin anlegen und bearbeiten {#anlegen}

1. Klicke unter **Termine** auf **Neuer Termin** oder im Kalender auf einen freien Tag.
2. Pflicht sind **Startdatum** und **Titel**. Ein **Enddatum** setzt du nur bei mehrtägigen
   Terminen (z. B. Lager); es darf nicht vor dem Startdatum liegen.
3. Optional: genau ein [Tag](#tags), Beschreibung, Programm, Standort und die
   [Zyklus-Zuordnung](#zyklen). **Termin erstellen** (unten rechts) legt den Termin an; erst danach
   lassen sich die Reiter **Personen**, **Anwesenheit** und **Weitere Felder** öffnen – der Dialog
   bleibt dafür offen.

**Termin verschieben:** Öffne den Termin (Klick im Kalender oder in der Liste) und ändere **Startdatum**
(bei mehrtägigen Terminen auch **Enddatum**) sowie die Zeit; Änderungen an einem bestehenden Termin
werden automatisch gespeichert («Alle Änderungen gespeichert»). Das Enddatum darf nicht vor dem
Startdatum liegen. Dafür brauchst du das Recht «Sitzungen bearbeiten».

Der Termin-Dialog zeigt oben Datum, Titel, Zeit und Standort sowie Chips für Tag, Stufe und
«Abgesagt». Der Reiter **Übersicht** hat links **Beschreibung** und **Programm**, rechts die
Eckdaten (Zeitraum, Standort, Tag, Zyklus, **Teilnehmeranzahl**, Herkunft); auf dem Handy stehen
die Eckdaten oben. Die Reiter zeigen eine Zahl: Personen der Rolle Teilnehmer, Zusagen bzw.
Anwesende von Eingeladenen (oder «aus»), ausgefüllte weitere Felder.

Ist die [Anwesenheit](#anwesenheit) abgeschlossen, schlägt die Teilnehmeranzahl die Zahl der
Anwesenden vor («Aus der Anwesenheit: … anwesend. Von Hand überschreibbar.»); **… übernehmen**
setzt sie, sonst bleibt deine Zahl.

Ein bestehender Termin öffnet sich per Klick. Änderungen speichert hocX **automatisch**:
Text- und Zahlenfelder kurz nach der letzten Eingabe bzw. sobald du das Feld verlässt,
Auswahlfelder (Datum, Tag, Häkchen, Personen, Zyklen) sofort. Oben im Formular steht, ob
gerade gespeichert wird («Speichert…») oder alles gespeichert ist; bei «Nicht gespeichert»
sendet **Nochmals** die Änderung erneut. Schliesst du den Dialog
oder die Seite, während noch etwas offen ist, sendet hocX es vorher ab.

Termine lassen sich auch direkt im Protokoll anlegen («Termin verknüpfen» › **Neuen Termin
erstellen**, siehe [Protokolle](protokolle.md#bloecke)). Solche Termine zeigen im Dialog
«Angelegt in Protokoll …» mit Link zum Protokoll – den Titel und Link sieht nur, wer das Protokoll
lesen darf; alle anderen sehen «Angelegt in einem Protokoll». Wird das Protokoll gelöscht, bleibt
der Termin bestehen.

## Abrechnung {#abrechnung}

Wer die Kasse sehen darf, findet im Termin-Dialog den Knopf **Abrechnung**. Er öffnet die
Einnahmen, Ausgaben und Buchungen, die in der Kasse diesem Termin zugeordnet sind – siehe
[Abrechnung je Termin](finanzen.md#abrechnung-je-termin). Beim Löschen eines Termins bleiben
seine Buchungen erhalten, nur ohne Termin.

## Absagen und Löschen {#absagen-und-loeschen}

- **Absagen** (Menü **⋯** im Termin-Dialog › **Als abgesagt markieren** oder Menü der
  Terminzeile): Der Termin bleibt mit
  allem, was daran hängt, erhalten und wird durchgestrichen angezeigt. Das ist der richtige
  Weg, wenn ein Anlass einfach nicht stattfindet.
- **Löschen** entfernt den Termin endgültig und aus allen Protokollen. Ein Termin, zu dem ein
  Protokoll gehört, lässt sich erst löschen, wenn das Protokoll gelöscht ist. Dabei werden auch alle
  **Abgabe-Einreichungen zu diesem Termin samt ihren Dateien unwiderruflich gelöscht**. Die
  Rückfrage nennt die Anzahl der betroffenen Einreichungen und Dateien.

## Stufe eines Termins {#stufe}

Jeder Termin hat eine Stufe: **Intern** (Standard) oder **Vertraulich**. Abweichend vom Standard
steht die Stufe in der Terminliste neben dem Titel; im geöffneten Termin steht sie immer im Kopf.

- **Vertraulich** sehen nur Personen, deren Rolle «Vertraulich» sieht und die mit dem zweiten
  Faktor angemeldet sind – in der Terminliste, im Kalender, unter «Meine Termine», in der
  Übersicht, bei der Anwesenheit und in Auswahllisten (z. B. Buchung zu einem Termin). Für alle
  anderen gibt es den Termin nicht; das gilt auch für Eingeladene.
- **Ändern:** im Termin **⋯** › **Stufe ändern**. Hochstufen darf, wer Termine bearbeiten darf,
  höchstens bis zur eigenen Stufe. **Stufe senken** braucht eine Begründung und die Bestätigung
  mit dem zweiten Faktor; die Änderung wird protokolliert.
- **Kalender-Abo und CalDAV** zeigen einen vertraulichen Termin nur als Block «Vertraulich – in
  hocX öffnen» mit Zeit, ohne Titel, Beschreibung und Ort (siehe
  [Verbindungen und Kalender-Abo](verknuepfungen.md)).
- **Mitteilungen** zur Anwesenheit (Termin verschoben, Abmeldungen) nennen bei vertraulichen
  Terminen keinen Titel, kein Datum und keinen Namen, nur «Vertraulicher Termin» mit dem Link in
  hocX.
- Über die **Claude-Verbindung** und **Abgabe-Links** sind vertrauliche Termine nie sichtbar. In
  **Dokumenten** (Terminliste, Kalender, Jahresprogramm) fehlen sie; Abgaben und Fotos zu einem
  vertraulichen Termin erscheinen ohne dessen Titel.
- Bestehende Termine bleiben «Intern».

## Tags {#tags}

Ein Tag ordnet einen Termin einer Art zu (z. B. «Sitzung», «Training», «Lager»). Jeder Termin
hat höchstens einen Tag.

- **Farbe und «wichtig»**: In der Seitenleiste markiert der Stern einen Tag als wichtig (er
  steht dann zuoberst); die Farbe lässt sich im Tag-Feld ändern.
- **Filter**: Protokoll-Blöcke und Abgaben wählen Termine über einen Tag-Filter aus. Ein
  Filter trifft jeden Tag, der den Suchtext **enthält** («Training» trifft auch
  «Training U12»).
- **Umbenennen** (im Tag-Feld über das Stift-Symbol): ändert den Tag bei **allen** Terminen
  der Organisation und zieht die Filter der Abgaben mit. hocX fragt vorher nach und nennt die
  Anzahl der betroffenen Termine und Abgaben. Gibt es den neuen Namen schon, werden beide
  Tags **dauerhaft zusammengeführt** – auch darauf weist die Rückfrage hin.

## Zyklen {#zyklen}

Ein Termin gehört standardmässig zu dem [Zyklus](zyklen.md), in den sein Datum fällt (bei
mehreren Jahreszyklen zu je einem Jahr pro Jahreszyklus). Das gilt für neu angelegte, per
CSV importierte und – beim Anlegen eines neuen Zyklus – auch für bereits bestehende Termine.

Im Feld **Zyklen** des Termins kannst du die Zuordnung von Hand ändern, z. B. wenn ein
Anlass im August noch zum alten Scharjahr zählen soll. Eine manuelle Zuordnung bleibt auch
bei einer Datumsänderung bestehen; eine unveränderte Standard-Zuordnung wandert mit dem
Datum mit. Die Zuordnung bestimmt, in welchen Zyklusfiltern (Protokolle, Abgaben,
Fotoalben) der Termin erscheint.

## Import und Export (CSV/Excel) {#csv-import}

Über **Import (CSV/Excel)** lädst du eine ganze Jahresplanung auf einmal, über **Export** holst du
die Termine als CSV- oder Excel-Datei heraus. Beide sprechen **dasselbe Format**: exportieren, in
Excel bearbeiten und wieder importieren funktioniert ohne Umbenennen von Spalten. Im
Import-Dialog zeigt **Beispiel anzeigen** jederzeit alle Spalten mit Beschreibung, erlaubten
Werten und Pflicht sowie zwei Beispielzeilen (mit einem Tag, Standort und Namen aus deiner
Organisation, sonst neutralen Werten). Unter **Beispieldatei herunterladen** gibt es dieselbe
Vorlage als **Excel** oder **CSV** (ohne Personennamen).

| Spalte | Inhalt |
|---|---|
| Titel | Pflicht. |
| Startdatum | Pflicht. `29.04.2026`, `2026-04-29`, `29/04/2026` oder ein Excel-Datum. |
| Enddatum | Leer bei eintägigen Terminen. |
| Beginn, Ende | Uhrzeit, z. B. `19:30`, `19.30` oder `1930`. Leer = ganztägig. |
| Tag | Genau ein Tag; ein neuer Tag entsteht wie im Termin-Dialog. |
| Standort | Freier Text. |
| Beschreibung, Programm | Freier Text, Zeilenumbrüche bleiben erhalten. |
| Teilnehmerzahl | Ganze Zahl ab 0. |
| Abgesagt | «ja» für abgesagt, sonst leer. |
| Organisatoren, Leitungsteam, Teilnehmer (Namen), Spezial 1–3 | Namen oder E-Mail-Adressen, mehrere mit `;` getrennt. |
| Spezial Text 1–3, Spezial Zeit 1–2, Spezial Zahl 1–3 | Wie die Spezialfelder im Termin. |

- Spezialfelder heissen in Export, Beispieldatei und Import so, wie ihr sie unter
  [Rollen und Zusatzfelder](#rollen-und-zusatzfelder) benannt habt; ausgeblendete Spezialfelder
  fehlen.
- Die Spaltennamen müssen nicht exakt passen: erkannt werden auch Spaltennamen auf Englisch,
  Französisch und Italienisch und ältere Dateien (z. B. «Datum», «Teilnehmer»). Sonst ordnest du
  die Spalten in der Vorschau zu. Trennzeichen Komma, Semikolon oder Tab.
- **Personen** werden über Name (Anzeigename, «Vorname Nachname» oder «Nachname Vorname») oder
  E-Mail zugeordnet. Eingetragen wird nur, wer eindeutig gefunden wird; nicht gefundene oder
  mehrdeutige Namen zeigt die Vorschau als Hinweis, der Termin wird trotzdem importiert. Personen
  ordnet nur zu, wer das Recht «Mitglieder ansehen» hat, über die E-Mail-Adresse nur mit dem
  Recht «E-Mail-Adressen ansehen».
- Die Vorschau zeigt jede Zeile mit Status: **Gültig**, mit Fehler oder **Gibt es schon**. In der
  Spalte **Übernehmen** wählst du, welche Zeilen angelegt werden. Gewählt sind zuerst alle gültigen
  Zeilen; Zeilen mit Fehler lassen sich nicht wählen. Unten steht, wie viele gewählt sind und wie
  viele ausgelassen werden. Lässt du Zeilen aus, fragt hocX vor dem Anlegen nach
  («… Termine anlegen · … Zeilen werden ausgelassen»).
- Der Export ist standardmässig eine Excel-Datei mit Passwort. Für den Import die Datei zuerst
  ohne Passwort speichern. In Excel-Dateien liest der Import höchstens 1000 Zeichen pro Zelle; ein
  längerer Text wird gekürzt und in der Vorschau gemeldet.
- **Gibt es schon:** Hat ein bestehender Termin, den du siehst, dasselbe Startdatum und denselben
  oder einen sehr ähnlichen Titel, ist die Zeile abgewählt («Gibt es schon: …»). Dasselbe gilt für
  eine Zeile, die weiter oben in derselben Datei schon vorkommt («Wie Zeile …»). Du kannst sie
  trotzdem wählen. Beim Übernehmen prüft hocX nochmals: ist ein Termin inzwischen entstanden, wird
  die Zeile ausgelassen und gemeldet.
- **Neue Tags** legt der Import nur nach Rückfrage an: Unter **Vor dem Übernehmen** steht jeder
  Tag, den es noch nicht gibt («‹Biber› gibt es noch nicht»), mit der Wahl **Neu anlegen**,
  **Zuordnen zu ‹…›** (bestehender Tag) oder **Leer lassen**. Ein Tag, der sich nur in Gross- und
  Kleinschreibung unterscheidet, wird in der bestehenden Schreibweise übernommen.
- **Orte** bleiben freier Text. Entspricht ein Ort bis auf Schreibweise einem Ort, den es schon
  gibt, zeigt die Vorschau «Vorschlag: …»; mit **Schreibweise bestehender Orte übernehmen** (an)
  wird der bestehende Ort eingetragen. Neue Orte legt der Import nicht an.
- Importierte Termine werden ihrem Zyklus nach Datum zugeordnet.

### Liste ohne Vorlage {#freie-liste}

Hast du die Termine nicht im hocX-Format – etwa ein Jahresprogramm aus Word, eine Excel-Liste mit
eigenen Spalten oder Text aus einer Nachricht –, wähle im Import-Dialog **Liste frei deuten**.
Unter **Text einfügen** fügst du den Text ein (eine Zeile je Termin), unter **Datei** wählst du
eine Excel-, CSV- oder Textdatei – oder ein **Foto** (JPG, PNG, WebP, HEIC) bzw. ein **PDF** (bis
3 Seiten) einer Terminliste. **Vorschlag erstellen** zeigt die erkannten Termine; hocX liest
die Liste dabei selbst, ohne KI, und legt noch nichts an.

- **Datum:** Tag vor Monat, immer (`14.3.`, `14.03.2027`, `Sa 14.3.`, `14. März`, `14 mars`,
  `14 marzo`, `March 14`). Zeiträume wie `12.–18.7.` oder `28.2.–2.3.` werden mehrtägig.
  Amerikanische Schreibweisen wie `3/14` und unmögliche Daten wie `31.2.` sind Fehler.
- **Monats-Überschriften:** Steht «März» auf einer eigenen Zeile, gelten die Tage darunter
  («14. Waldweihnacht») für den März.
- **Uhrzeit:** `14–17 Uhr`, `19:30 – 22 h`, `ab 19 Uhr`, `dès 19h`, `dalle 14 alle 17`, `2pm`. Ohne
  Uhrzeit ist der Termin ganztägig. Endet ein Termin nach Mitternacht (`20–02 Uhr`), geht er bis
  zum Folgetag (Hinweis «Ende am Folgetag»).
- **Spalten:** In einer Tabelle erkennt hocX die Kopfzeile auch unter Titelzeilen und ordnet
  Spalten nach Kopf und Inhalt zu (Datum, Wochentag, Beginn, Ende, Titel, Ort, Tag, Bemerkung,
  Leitung).
- **Jahr:** Fehlt es, nimmt hocX in dieser Reihenfolge: das Jahr aus einer Überschrift oder dem
  Dateinamen («Jahresprogramm 2027», «2026/27»), das Jahr, zu dem alle Wochentage passen, sonst das
  nächste Vorkommen ab heute. Lag dieses erst vor Kurzem, fragt hocX nach («Welches Jahr?»). Fällt
  der Monat in der Liste (Dezember → Januar), zählt das Jahr hoch. Das Jahr steht über der
  Vorschau und lässt sich für alle Zeilen ändern.
- **Wiederholungen:** «jeden Dienstag bis 30.6.», «alle 2 Wochen», «14-täglich», «jeden ersten
  Montag im Monat», «chaque mardi», «ogni martedì», «every Tuesday» werden zu einzelnen Terminen bis
  zum Ende (höchstens 60). In der Vorschau stehen sie als **Wiederholung** beisammen; jeder Termin
  lässt sich einzeln abwählen. Fehlt das Ende (oder der Beginn), fragt hocX nach – es rät nicht.
- **Unsicher** markiert hocX Zeilen, deren Wochentag nicht zum Datum passt, deren Wochentag
  mehrdeutig ist, deren Datum sehr weit weg liegt oder bei denen offen ist, ob eine Zahl ein Datum
  oder eine Uhrzeit ist. Solche Zeilen sind abgewählt; du kannst sie wählen.
- **Foto und PDF:** hocX liest den Text selbst (Texterkennung auf dem Server, ohne KI, nichts wird
  gespeichert). Ein schräg fotografiertes Blatt wird vorher am Rand erkannt, entzerrt und
  zugeschnitten. Aus der Lage der Wörter entstehen Zeilen und Spalten. Zeilen, die hocX nur
  unsicher lesen konnte, sind als **unsicher gelesen** markiert und abgewählt; Daten und Uhrzeiten
  aus einem Bild bitte immer prüfen. Konnte hocX nur wenig lesen, sagt es das und schlägt vor, neu
  zu fotografieren oder die Liste als Text einzufügen. Handschrift liest die Texterkennung
  unzuverlässig. Höchstens 15 MB und 10 Bilder je Stunde.
- Danach gilt alles wie beim Datei-Import: **Gibt es schon**, neue Tags nur nach Rückfrage, Orte
  mit Vorschlag, Rückfrage vor dem Anlegen und **Rückgängig** 30 Tage lang.

### Import rückgängig machen {#import-rueckgaengig}

Jeder Import wird als Ganzes festgehalten (wer, wann, wie viele Termine, im Protokoll ohne
Inhalte). Nach dem Import bietet die Meldung **Rückgängig** an; später findest du alle Importe im
Import-Dialog unter **Frühere Importe** (Datum, Person, Herkunft, Anzahl, Status).

- **Rückgängig** geht 30 Tage lang und einmal je Import. hocX zeigt vorher, wie viele Termine
  gelöscht werden.
- Gelöscht werden nur Termine, die seither **nicht geändert** und **nicht verknüpft** wurden. Ein
  Termin bleibt, wenn er bearbeitet wurde, ein Protokoll, eine Abgabe, Anmeldungen, ein Budget,
  eine Rechnung oder Buchung, einen Listeneintrag oder ein von Hand zugeordnetes Foto hat; die
  Rückfrage zählt diese Termine auf. Automatisch nach Datum zugeordnete Fotos lösen sich einfach.
- Termine, die du nicht sehen darfst (z. B. inzwischen vertraulich), bleiben immer; die Rückfrage
  nennt nur ihre Anzahl.
- Rückgängig machen darf, wer Termine bearbeiten darf.

## Ansicht und Kalender {#ansicht}

- Die Liste zeigt Termine des **aktuellen und aller späteren Zyklen** (auch unter «Kommend» und
  «Alle»). Im Menü **Ansicht** schaltet **Auch frühere Zyklen anzeigen** die früheren Zyklen dazu
  (standardmässig aus); dort wählst du auch einen einzelnen Zyklus. Die Einstellung wird nicht gespeichert.
- Links filtern die Tags, oben Suche und «Kommend / Alle / Vergangen». Die Linie «Heute»
  trennt vergangene und kommende Termine.
- Geladen werden zuerst 100 Termine; weitere lädt die Liste beim Scrollen nach. Suche und
  Filter wirken nur auf geladene Termine – ist noch nicht alles geladen, weist ein Hinweis
  darauf hin und **Alle Termine laden** holt den Rest.
- **Kalender** zeigt Monat oder Jahr. Mit der Tastatur wanderst du mit den Pfeiltasten von
  Tag zu Tag.
- Termine lassen sich im eigenen Kalender abonnieren, siehe
  [Verbindungen und Kalender-Abo](verknuepfungen.md).

## Rollen und Zusatzfelder {#rollen-und-zusatzfelder}

Im Reiter **Personen** («Wer ist dabei») steht je Rolle eine Zeile: Organisatoren, Leitungsteam
und Teilnehmer, dazu drei frei verwendbare Personenfelder («Spezial 1–3»). **Bearbeiten** bzw.
**Hinzufügen** klappt die Auswahl in der Zeile auf, **Fertig** schliesst sie. Im Reiter
**Weitere Felder** stehen die freien Zeiten, Zahlen und Texte («Spezial Zeit 1–2», «Spezial
Zahl 1–3», «Spezial Text 1–3»), gruppiert nach Zeiten, Zahlen und Texte; ausgeblendete Felder
erscheinen nicht.
Wofür die Spezialfelder stehen, legt ihr selbst fest: Unter **Einstellungen › Termine**
([Einstellungen](einstellungen.md#termine)) lassen sie sich umbenennen (z. B. «Küche», «Material»)
oder ausblenden.

## Anwesenheit am Termin {#anwesenheit}

Seit 1.16 gehört die Anwesenheit zum **Termin**: Je eingeladene Person gibt es eine Zeile mit
ihrer **Rückmeldung** (offen · zugesagt · abgemeldet) und der festgestellten **Anwesenheit**
(anwesend · verspätet · entschuldigt · unentschuldigt). Ein Protokoll am Termin zeigt und
bearbeitet dieselben Zeilen; so funktioniert die Anwesenheit auch bei Trainings, Lagern und
Anlässen ohne Protokoll.

Im Termin öffnet der Reiter **Anwesenheit**. Ist sie aus, zeigt er den Schalter **Anwesenheit
erfassen** und die drei Schritte Einladen, Rückmeldungen und Erfassen. Ist sie an, steht oben eine
Zeile mit **Eingeladen**, **Abmelden bis** und **Vorgabe**; **Einstellungen** klappt sie auf
(«Einstellungen der Anwesenheit», «Gilt nur für diesen Termin.»). Darunter folgen die Zahlen mit
Balken, deine eigene Rückmeldung und die Liste mit Filter und **Person suchen**.

- **Anwesenheit erfassen** schaltet die Liste für diesen Termin ein. Die Vorgabe kommt bei
  Sitzungen aus der Sitzungsvorlage (siehe [Vorlagen](vorlagen.md#anwesenheit)), sonst aus dem
  Tag. «Als Vorgabe für den Tag «…» speichern» übernimmt die Einstellungen des Termins für neue
  Termine mit diesem Tag (Recht «Vorlagen verwalten»).
- **Eingeladen** wählt einen [Kreis](rollen.md#lesekreise) aus Rollen und Personen – derselbe
  Kreis wie beim Lesen von Protokollen, aber getrennt zugeordnet: Wer eingeladen ist, darf
  deshalb noch kein Protokoll lesen. Bei Sitzungen kommen die Teilnehmenden der Sitzungsvorlage
  dazu. Die Liste wird nachgeführt, solange der Termin offen ist (Eintritt, Austritt,
  Rollenwechsel). Wer herausfällt, nachdem er sich gemeldet hat, bleibt mit dem Vermerk «nicht
  mehr eingeladen» stehen.
- **Abmelden bis** legt die Frist fest («Bis zum Beginn», 12 Stunden vorher …); sie entscheidet nur,
  ob eine Abmeldung als «verspätet» gilt, und sperrt die Rückmeldung nicht.
- **Anmeldeschluss** (optional, Datum und Uhrzeit) sperrt das An- und Abmelden für die Eingeladenen:
  Nach dem Schluss können nur noch Leitungspersonen nachtragen. Ohne Uhrzeit gilt der Schluss bis
  zum Tagesende; ohne Datum gibt es keinen Schluss (Standard). In der Übersicht steht der Schluss
  wie eine Frist unter dem Termin, ab drei Tagen davor orange.
- **An-/Abmeldungen sichtbar** steuert, ob alle Eingeladenen sehen, wer zu- oder abgesagt hat. Ist
  der Schalter aus, sieht nur die Leitung die ganze Liste; die Eingeladenen sehen dann nur ihre
  eigene Antwort. Ohne Einstellung am Termin gilt die Vorgabe der Organisation.
- Die Zahlen zeigen vor dem Termin `12 zugesagt · 3 abgemeldet · 5 offen`, nach dem Abschluss
  `15/20 anwesend`. Dieselben Zahlen stehen in der Terminliste neben dem Termin, dazu deine
  eigene Rückmeldung.
- Im Menü einer Zeile lässt sich **stellvertretend zusagen** oder **abmelden** (Vermerk
  «erfasst von der Leitung»); **Gast hinzufügen** nimmt eine weitere Person auf.
- **Ohne Protokoll** setzt du die Anwesenheit ab Beginn des Termins direkt in der Liste: je Person
  vier Knöpfe Anwesend, Verspätet, Entschuldigt, Unentschuldigt (auf dem Handy als Kürzel). Mit der
  Tastatur ist jede Zeile ein Halt; die Pfeiltasten wandern zwischen den Knöpfen, Leertaste oder
  Enter setzt den Status, ein erneuter Druck auf den gewählten Knopf setzt ihn wieder auf offen.
  Abgemeldete sind nicht automatisch entschuldigt. **Übrige auf anwesend** setzt
  alle noch offenen Personen. **Anwesenheit abschliessen** sperrt die Liste; erst dann zählt
  der Termin in der [Statistik](statistik.md#herkunft) («Die Liste ändert sich nicht mehr und zählt
  in der Statistik.»). **Wieder öffnen** hebt das auf.
- **Mit Protokoll** wird die Anwesenheit im Anwesenheitsblock erfasst («Die Anwesenheit wird im
  Protokoll erfasst», mit Link); der Reiter zeigt dann nur die Rückmeldungen. Der Abschluss des
  Protokolls schliesst auch die Anwesenheit des Termins ab.

### Abmelden und Gründe {#abmelden}

Unter **Meine Termine** (Seitenleiste) stehen alle Termine, zu denen du eingeladen bist, mit
**Ich komme** und **Ich komme nicht**; dieselben Knöpfe zeigt die Übersicht bei der nächsten
Sitzung. Beim Abmelden wählst du per Knopf einen **Grund** (Ohne Angabe, Beruf/Schule, Ferien,
Krankheit/Unfall, Anderes) und kannst eine Notiz schreiben – bitte ohne Details zur Gesundheit.

- **In der Frist abgemeldet:** die Anwesenheit ist als «entschuldigt» vorbelegt. Die
  Protokollführung kann es ändern.
- **Nach der Frist:** Vermerk «verspätet abgemeldet», die Anwesenheit bleibt offen; die Leitung
  entscheidet. Eine Busse entsteht dabei nie automatisch.
- Ändern ist bis zum Beginn des Termins möglich.
- Den **Grund** sehen nur du und Konten mit «Anwesenheit erfassen» – nie im Protokoll, im
  PDF, in der Statistik, im Kalender, in Mitteilungen oder über die Claude-Verbindung. Die Notiz
  wird 90 Tage nach dem Termin automatisch gelöscht; die Kategorie bleibt.
- Ob Eingeladene sehen, wer sonst zu- oder abgesagt hat, stellt die Organisation unter
  Einstellungen › Datenschutz › Sichtbarkeit ein (Standard: ja, ohne Grund).
- Wird ein Termin **verschoben**, setzt hocX die Rückmeldungen zurück und meldet es den
  Betroffenen in hocX und per E-Mail (je nach [Benachrichtigungen](benachrichtigungen.md)). Die
  Leitung des Termins bekommt neue Abmeldungen gesammelt.

### Erinnerungen an Sitzungen {#erinnerungen}

Unter Einstellungen › Termine › **Erinnerungen an Sitzungen** schaltet die Organisation
Erinnerungen ein (**Erinnerungen senden**) und wählt bis zu drei **Zeitpunkte** in Tagen vor dem
Termin (Vorgabe «2 Tage vorher»). Nach dem Update auf 1.19 sind Erinnerungen ausgeschaltet.

- Erinnert werden Eingeladene eines Termins mit Anwesenheit – am gewählten Tag ab 07:00 Uhr, je
  Termin und Zeitpunkt einmal. Mehrere Termine am selben Morgen kommen in einer Nachricht. Unter
  **An wen** wählst du: **Alle Eingeladenen ausser Abgemeldeten** (Vorgabe, so war es bisher),
  **Nur wer noch nicht geantwortet hat** oder **Nur Angemeldete**. Wer sich abgemeldet hat, wird nie
  erinnert; bei «nur wer noch nicht geantwortet hat» fällt die Erinnerung weg, sobald jemand
  geantwortet hat.
- Die **Vorschau der Nachricht** unter der Karte zeigt Betreff und Aussehen der E-Mail – mit dem
  nächsten Termin mit Anwesenheit (sonst einem Beispiel). Die Knöpfe stehen nur da, wo der Link für
  den Termin erlaubt ist; vertrauliche Termine erscheinen nur als neutraler Hinweis. Die Vorschau
  legt keinen echten Link an.
- **Eigene Zeitpunkte je Sitzungsvorlage:** In den Vorlageneinstellungen (Bereich «Anwesenheit»)
  wählst du bei **Erinnerungen dieser Vorlage** zwischen **Vorgabe der Organisation verwenden** und
  **Eigene Zeitpunkte** (mit eigenem «An wen» oder «Wie die Organisation»). Es gilt: Schalter am
  Termin vor der Vorlage vor der Organisation. Der Schalter der Organisation bleibt der
  Hauptschalter – ist er aus, gibt es nirgends Erinnerungen.
- Keine Erinnerung für abgesagte Termine, abgeschlossene Anwesenheit und Personen, die nicht mehr
  eingeladen sind. Wird ein Termin verschoben, erinnert hocX zum neuen Datum neu. Wird ein Termin
  erst nach dem Erinnerungsmorgen angelegt, gibt es keine nachträgliche Erinnerung.
- Im Termin unter **Anwesenheit** schaltet der Schalter **Erinnerung** sie für diesen Termin ab
  («Für diesen Termin keine Erinnerung»); dort steht auch, wann die nächste Erinnerung kommt.
- Wer noch nicht geantwortet hat, findet in der E-Mail **Ich komme** und **Ich komme nicht** – wenn
  [An-/Abmelden per Link](#per-link) für den Termin erlaubt ist. Die Antwort wird erst auf der Seite
  bestätigt.
- Bei vertraulichen Terminen enthält die E-Mail weder Titel noch Ort, nur einen Hinweis mit Link.
- Ob per E-Mail oder nur in hocX, wählt jede Person unter [Benachrichtigungen](benachrichtigungen.md#kategorien)
  («Erinnerung an Sitzungen»).

### Einladung senden {#einladung-senden}

Im Termin öffnet **Einladung senden** den Versand-Dialog (mit «Sitzungen bearbeiten»). Empfänger sind
alle Eingeladenen des Termins; einzelne wählst du ab. Wahlweise hängt hocX die **Traktanden** der
Sitzung (bis Stufe «intern») und die **Kalenderdatei** an. Jede Person bekommt eine eigene E-Mail,
ohne Liste der anderen Empfänger. Bei vertraulichen Terminen geht nur ein Hinweis mit Link. Mehr
dazu unter [Einladung und Protokoll versenden](protokolle.md#versenden).

!!! info "Wer darf was?"
    Sich selbst an- oder abmelden darf jede eingeladene Person mit Login. Anwesenheit erfassen und
    stellvertretend melden dürfen Konten mit «Anwesenheit erfassen» (Standardrollen Schreiber,
    Präsident, Admin) und die am Termin eingetragene **Leitung** für ihren Termin; Abmeldegründe
    sehen nur Konten mit «Anwesenheit erfassen». Die Liste anderer folgt bei Sitzungen der
    Leseregel des Protokolls (Lesekreis, Stufe, Entwürfe). Im Protokoll bleibt das Erfassen an
    «Sitzungen bearbeiten» gebunden. In einer Matrix-Spalte wirkt die eingebettete Anwesenheit nur
    auf Termine, deren Anwesenheit eingeschaltet ist.

### An-/Abmelden per Link {#per-link}

Seit 1.19 können Eingeladene auch **ohne Anmeldung** zu- oder absagen: Erinnerung und Einladung
per E-Mail tragen die Knöpfe **Ich komme** und **Ich komme nicht**. Beide öffnen eine schlichte
Seite «An- oder abmelden» mit Organisation, deinem Vornamen, Titel, Datum, Zeit und Ort des
Termins. Das Öffnen allein ändert nichts: Erst **Zusage bestätigen** bzw. **Absage bestätigen**
speichert die Antwort. Beim Absagen wählst du einen **Grund (freiwillig)** aus derselben Liste wie
in der App; eine Notiz gibt es über den Link nicht. In der Liste des Termins steht bei solchen
Antworten «per Link».

- Der Link gilt für **eine Person und einen Termin** und gehört nur dir – auch Personen mit Login
  bekommen ihn. Antworten lässt sich bis zum **Anmeldeschluss** bzw. bis zum **Beginn** des
  Termins; danach zeigt die Seite «Rückmeldung nicht mehr möglich». **7 Tage nach dem Termin** ist
  der Link ungültig («Dieser Link ist nicht mehr gültig.»), ebenso, wenn du nicht mehr eingeladen
  bist oder die Leitung die Links zurückzieht. Abgesagte Termine zeigt die Seite als abgesagt.
- Im Termin › **Anwesenheit** › **Einstellungen** steht der Schalter **An-/Abmelden per Link
  erlauben** (Standard: an). Darunter siehst du, wie viele Links aktiv sind und wie viele Antworten
  per Link kamen; **Links zurückziehen** macht alle Links des Termins sofort ungültig – neue kommen
  mit der nächsten Erinnerung oder Einladung. Ausschalten zieht die Links ebenfalls zurück.
- **Vertrauliche Termine** lassen sich nie per Link beantworten; der Schalter ist dort gesperrt.
- Admins sehen die aktiven Links je Termin unter Einstellungen › **Zugangslinks**
  («Termin-Antwortlinks») und können sie dort ebenfalls zurückziehen.
- Den Schalter und «Links zurückziehen» bedienen Konten mit «Anwesenheit erfassen» und die
  Leitung des Termins.

## Pendenzen aus früherem Termin übernehmen {#pendenzen-uebernehmen}

Wiederholt sich ein Anlass (Leiteranlass, Sommerlager, Hauptversammlung), übernimmst du die Pendenzen
des letzten Mals, statt sie neu zu erfassen. Im Termin öffnet **Pendenzen aus früherem Termin
übernehmen …** (Menü «⋯») den Dialog **Pendenzen übernehmen**. Findet hocX einen passenden früheren
Termin, steht oben im Termin zusätzlich ein dezenter Hinweis «N Pendenzen aus ‹…› übernehmen?» mit
**Ansehen**; du kannst ihn ausblenden.

**Früherer Termin.** hocX schlägt Termine vor, die vor diesem Termin liegen und Pendenzen haben, die
du sehen darfst: zuerst solche mit **gleichem Tag**, dann mit **ähnlichem Titel** (Jahreszahlen zählen
nicht, «Leiteranlass 2025» passt zu «Leiteranlass 2027»), bei Gleichstand gleiche Kategorie und
Gruppe, der neueste zuerst. Jeden anderen früheren Termin wählst du über die Suche.

**Welche Pendenzen.** Pendenzen, die zum früheren Termin gehören (Frist «am Termin» oder selbst schon
übernommen), sind vorausgewählt. Pendenzen aus dem Protokoll des Termins, aus einem Aufgabenpaket oder
aus einer Abgabe erscheinen mit Hinweis («aus Protokoll», «aus Aufgabenpaket», «aus Abgabe») und sind
abgewählt, weil sie ihre eigene Quelle haben. Abgebrochene Pendenzen erscheinen nicht. Eine
**Sammelpendenz** bleibt eine Sammelpendenz (je Person eine eigene Pendenz). Bereits übernommene
Pendenzen sind als «bereits übernommen» markiert und lassen sich nicht ein zweites Mal übernehmen.

**Verantwortliche.** hocX schlägt vor, wer heute zuständig ist, und nennt den Grund:

- Hatte die frühere Person **zum Datum des früheren Termins** genau eine Funktion (Liste
  «Funktionen»), bekommt die Pendenz die **heutigen** Inhaber dieser Funktion («weil Funktion …»; ist
  die Funktion mehrfach besetzt, alle: «aktuelle …»).
- Hatte sie mehrere oder keine Funktion, oder ist die Funktion heute unbesetzt, bleibt es dieselbe
  Person, sofern sie noch aktiv ist («wie beim früheren Termin»).
- Sonst bleibt die Pendenz **offen** – hocX rät nie.

Den Namen der Funktion siehst du nur, wenn du die Funktions-Liste sehen darfst. Ohne das Recht, Personen
zu sehen, bleiben die übernommenen Pendenzen offen.

**Frist.** Die Frist wandert mit dem Termin: «am Termin» bleibt «am Termin», ein Datum behält den
Abstand zum Termin («21 Tage vor dem Termin»), «nächste Sitzung» bleibt. Liegt die neue Frist in der
Vergangenheit, steht «Frist in der Vergangenheit» dabei – hocX korrigiert sie nicht selbst.

Text, Verantwortliche und Frist änderst du je Zeile vor dem Übernehmen. **N Pendenzen übernehmen**
legt alle gewählten Pendenzen auf einmal an, immer mit Status «offen». Dateien der früheren Pendenz
werden nicht kopiert; die neue Pendenz zeigt unter «Herkunft» «Übernommen aus ‹…›». Notizen, Bussen
und Abgaben kommen nicht mit.

!!! info "Wer darf was?"
    Übernehmen darf, wer Pendenzen erfassen darf («Sitzungen bearbeiten»). Vorgeschlagen werden nur
    Termine und Pendenzen, die du selbst sehen darfst.

## Ferien & Feiertage {#ferien-feiertage}

Importierte Feiertage und Schulferien (Einstellungen › Externe Quellen) tragen das Kennzeichen
«Ferien & Feiertage». In der Seitenleiste lassen sie sich als eigener Eintrag filtern oder mit
dem Schalter «Ferien & Feiertage» unter der Tag-Liste ausblenden (Quelle und Lizenz stehen im
Info-Hinweis daneben). Schulferien heissen «Winterferien», «Sommerferien» usw.; bereits importierte
Termine werden beim nächsten Abgleich automatisch umbenannt. Ferien und Feiertage zählen nicht in Statistik, Anwesenheit und Bussen und
bekommen keine Fotos – Details unter [Feiertage und Schulferien](feiertage.md#kategorie).

## Mobil {#mobil}

Auf dem Smartphone zeigt hocX eine vereinfachte Terminliste mit Tag-Filter. Ein Tipp öffnet
die Details; mit Schreibrecht kannst du dort bearbeiten, absagen oder löschen und über den
runden Plus-Knopf neue Termine anlegen.
