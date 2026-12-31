# Protokolle

Ein Protokoll entsteht aus einer [Vorlage](vorlagen.md) und begleitet einen Hock von der
Vorbereitung bis zum unterschriebenen PDF. Die Protokollliste zeigt alle Protokolle nach
Jahr des [Jahreszyklus](zyklen.md) gruppiert, das aktuelle zuoberst.

## Protokoll erstellen {#erstellen}

In der Protokollliste **+ Neues Protokoll** wählen. Der Dialog **Neues Protokoll** führt von oben
nach unten:

1. **Vorlage** auswählen. Bis vier Vorlagen stehen als Karten nebeneinander, bei mehr Vorlagen als
   Liste mit **Vorlage suchen**: oben **Zuletzt verwendet**, darunter **Alle Vorlagen**. hocX merkt
   sich die zuletzt gewählte Vorlage (Hinweis «zuletzt verwendet»). Ohne Vorlage lässt sich kein
   Protokoll erstellen – die Vorlage legt Traktanden, Bausteine und Nummerierung fest. Pfeiltasten
   wechseln die Vorlage.
2. **Datum der Sitzung** setzen, von Hand oder mit der Schnellwahl **Heute** / **Morgen**. Ist in
   der Vorlage eine nächste Sitzung eingetragen (Block «Nächste Sitzung» im letzten Protokoll) und
   gibt es dafür noch kein Protokoll, steht dieses Datum schon im Feld, mit der Schnellwahl
   **Nächste Sitzung** und der Herkunft («Eingetragen im Protokoll vom … unter «Nächste Sitzung».»).
   Ein Wechsel der Vorlage setzt den Vorschlag neu, solange du das Datum nicht selbst gewählt hast.
3. **So wird es heissen** zeigt Nummer und Titel, die hocX aus dem Muster der Vorlage berechnet
   (z. B. `{cycle_year_start}-{n}`). Die laufende Nummer ergibt sich aus dem Rang des Datums im
   Zyklus. Vergibt die Vorlage Nummer oder Titel nicht automatisch, erscheinen darunter die Felder
   **Nummer** und **Titel** zum Ausfüllen. Ist eine eingetragene Nummer schon vergeben, sagt das
   der Dialog direkt am Feld.
4. **Protokoll erstellen** legt das Protokoll an und öffnet es.

Gibt es für das gewählte Datum schon ein Protokoll derselben Vorlage, weist der Dialog darauf hin
(«Für den … gibt es schon ein Protokoll dieser Vorlage.») und bietet **Öffnen** an; erstellen lässt
sich erst nach einem anderen Datum. Unten links führt **Word-Dokument importieren** zum
Word-Import. Auf dem Smartphone erscheint derselbe Dialog als Blatt von unten, die Vorlagen immer
als Liste.

Wird ein Protokoll mit einem früheren Datum nachträglich eingefügt (Rückdatierung), rücken die
Nummern der späteren, noch offenen Protokolle derselben Vorlage automatisch nach.
Abgeschlossene Protokolle werden nie umnummeriert.

Ältere Protokolle aus Word-Dateien legst du vorerst unter [Dateien](dateien.md) ab; der [Word-Import](word-import.md) wird neu gebaut.

!!! note "Jedes Protokoll gehört zu einem Termin"
    Seit 1.16 gehört jedes Protokoll zu genau einem [Termin](termine.md); höchstens ein Protokoll
    je Sitzungsvorlage und Termin. Wählst du beim Erstellen keinen Termin, legt hocX einen
    Sitzungstermin an (bzw. nimmt die «nächste Sitzung» der Vorlage am selben Datum). Verschiebst
    du das Datum des Protokolls, wandert ein Termin mit, der nur zu diesem Protokoll gehört. Der
    Block «Nächste Sitzung» legt sofort einen sichtbaren Termin an, damit sich die Eingeladenen
    abmelden können; gibt es am Datum schon einen Termin mit dem Tag der Sitzung, verwendet
    hocX diesen.

## Status und Arbeitsmodi {#status}

Ein Protokoll durchläuft vier Status: **In Vorbereitung**, **Sitzung**, **Nachbearbeitung** und **Abgeschlossen**. Der Knopf oben rechts im Editor führt jeweils zum nächsten:

```mermaid
stateDiagram-v2
    [*] --> InVorbereitung
    InVorbereitung --> Sitzung: Vorbereitung abschliessen
    Sitzung --> Nachbearbeitung: Sitzung abschliessen
    Nachbearbeitung --> Abgeschlossen: Protokoll abschliessen
    Abgeschlossen --> [*]
```

| Status | Arbeitsmodus | Wofür |
|---|---|---|
| **In Vorbereitung** | Vorbereitungsmodus | Traktanden, Termine, Listen und Teilnehmende vorbereiten. Auf Wunsch mit Änderungsnachverfolgung. |
| **Sitzung** | Sitzungsmodus | Während des Hocks mitschreiben: Anwesenheit, Notizen, Todos, Anliegen. |
| **Nachbearbeitung** | Nachbearbeitungsmodus | Nach dem Hock ergänzen und bereinigen. |
| **Abgeschlossen** | – | Eingefroren und schreibgeschützt, signiertes PDF. |

**Sitzung abschliessen** fragt nach. Wartende Anliegen für diesen Hock werden dabei fest ins
Protokoll übernommen.

**Protokoll abschliessen** fragt ebenfalls nach. Der Dialog zeigt die Folgen in drei Punkten:

- **Wird eingefroren** – danach lässt sich nichts mehr bearbeiten. Live-Werte (z. B.
  «Verantwortlich»-Namen aus einer Liste, Mitgliedschaften, Listenzeilen) werden endgültig
  festgehalten, der Stand aller Todos als Momentaufnahme gesichert. Die Todos selbst bleiben
  bearbeitbar, das Protokoll zeigt aber die Momentaufnahme.
- **Signiertes PDF** – hocX erstellt das PDF (Version `v1.x`) und legt es beim Protokoll ab.
- **E-Mails** – die Verantwortlichen der offenen Pendenzen erhalten ihre Benachrichtigung; der
  Dialog nennt die Anzahl Personen und Pendenzen (ohne offene Pendenzen: «Keine E-Mails»).

Über den Folgen steht, sofern hocX etwas gefunden hat, die Zeile **n Hinweise** (siehe [Abschluss-Check](#abschluss-check)); sie ist nur eine Empfehlung und blockiert das Abschliessen nie.

Darunter steht klein der Weg zurück (**Status zurücksetzen**). Haben andere das Protokoll gerade
offen, warnt der Dialog: Was sie noch nicht gespeichert haben, geht verloren.

Wurden im Protokoll Traktanden oder Blöcke hinzugefügt, umbenannt, ausgeblendet oder umsortiert,
zeigt der Dialog eingeklappt **Vorlage «…» anpassen?** mit der Anzahl Änderungen. Wer Vorlagen
bearbeiten darf, öffnet die Liste mit **Auswählen**: unter **In die Vorlage «…» übernehmen** stehen
die Änderungen nach Art gruppiert (z. B. «Neu nach «Anwesenheit»», «Umbenannt», «Blöcke»), mit
**Alle** und **Keine** je Gruppe. Vorausgewählt ist nichts – was du wählst, gilt ab dem nächsten
Protokoll, der Rest bleibt nur in diesem. Alle anderen sehen nur den Hinweis, dass ihnen das Recht
für die Vorlage fehlt. Das Abschliessen selbst hängt nicht davon ab (siehe
[Traktanden im Protokoll anpassen](#traktanden)).

Nach **Protokoll abschliessen** bleibt der Dialog offen und zeigt den Fortschritt: **Eingefroren**,
**E-Mails** und **PDF erstellt**. Das dauert meist wenige Sekunden; danach öffnet **PDF öffnen** das
fertige PDF, **Fertig** schliesst den Dialog (am Computer geht es danach zur Protokollliste). Kann der Dialog das PDF nicht abwarten (z. B. ohne
Exportrecht), erstellt hocX es im Hintergrund und legt es beim Protokoll ab. Auf dem Smartphone
erscheint derselbe Dialog als Blatt.

Vor dem Statuswechsel speichert der Editor alle noch ausstehenden Eingaben und wartet auf die
Bestätigung des Servers. Gelingt das nicht (z. B. ohne Verbindung), bleibt der Status unverändert
und eine Meldung erscheint. Erst nach erfolgreicher Speicherung erneut versuchen.

## Abgeschlossenes Protokoll korrigieren {#korrigieren}

Steht in einem abgeschlossenen Protokoll etwas Falsches (z. B. ein Name oder eine Angabe, die
entfernt werden muss), stuft eine Person mit den Rechten «Protokolle freigeben» und
«Abgeschlossene Daten ändern» (Standard: nur Admin) es in der Protokollliste über das
Drei-Punkte-Menü (**Zurück auf «Nachbearbeitung»**) zurück, korrigiert den Text und schliesst es
wieder ab. Beim Zurückstufen fragt hocX nach einer **Begründung**; sie steht mit dem Namen im
Verlauf der Organisation.

Beim Zurückstufen wird die Todo-Momentaufnahme verworfen: Das Protokoll zeigt danach die
aktuellen Todos, inklusive aller Änderungen seit dem Abschluss.

Beim erneuten Abschliessen

- verschwinden alle Änderungsmarkierungen samt der alten Fassung,
- werden die PDFs des früheren Abschlusses sofort gelöscht (nicht erst nach der
  Aufbewahrungsfrist),
- behält das Dokumentenregister für diese alten PDFs nur noch den Prüfwert, ohne Titel; die
  Prüfseite meldet sie als ersetzt, sobald das neue PDF erzeugt ist.

Bereits verschickte PDFs lassen sich so nicht zurückholen – Empfänger bei Bedarf informieren.
In die Dokumentenverwaltung übernommene Fassungen bleiben dort, bis sie dort gelöscht werden.

Solange ein Protokoll abgeschlossen ist, lassen sich weder Titel, Datum noch Sitzungsnotizen
ändern, und es kann nicht gelöscht werden. Dafür zuerst zurückstufen.

## Aufbau des Editors {#aufbau}

- **Kopf:** Status, Titel, Speicherstatus, wer gerade mitarbeitet, **Suchen**, **Exportieren** und
  der Knopf für den nächsten Schritt (z. B. «Vorbereitung abschliessen»). Darunter Nummer, Modus,
  Erstelldatum, Vorlagenversion, der Schalter **Nachverfolgen** und die vier Schritte des Ablaufs.
- **Gliederung** links: alle Punkte mit Nummer und Kurzinfo (z. B. «12/15 anwesend», «5 Pendenzen»).
  Ein Klick springt zum Punkt, der Punkt, den du gerade liest, ist hervorgehoben. In schmalen
  Fenstern (Tablet) blendet der Knopf **Gliederung** im Kopf sie ein und wieder aus.
- **Dokument** in der Mitte: alle Punkte untereinander. Texte, Aufzählungen und Pendenzen werden
  zum Lesen angezeigt; **Bearbeiten** (oder ein Klick in den Block) öffnet den Editor nur für
  diesen Block, **Fertig** oder **Esc** schliesst ihn wieder. Tabellen, Anwesenheit, Matrix,
  Termine, Bilder und Finanzen sind direkt bedienbar.
- **Dock** unten mit vier Schubladen: **Notizen**, **Pendenz**, **Anliegen** und **Status**.

## Schreiben, Speichern und Entwürfe {#speichern}

- Texte werden beim Tippen automatisch gespeichert (kurz nach der letzten Eingabe). Der
  Speicherstatus im Kopf zeigt «Speichert …», «Gespeichert», «Offline» mit der Zahl wartender
  Änderungen oder «Nicht gespeichert – zum Block»; ein Klick darauf springt zum betroffenen Block.
- Zusätzlich hält der Browser jeden noch nicht bestätigten Text als **lokalen Entwurf** fest.
  Stürzt der Browser ab oder bricht die Verbindung ab, stellt der Editor den Entwurf beim
  nächsten Öffnen wieder her.
- Ohne Verbindung arbeitet der Editor weiter; die Änderungen werden gespeichert, sobald die
  Verbindung zurück ist.
- **Bearbeitungskonflikt:** Hat jemand anderes dieselbe Stelle inzwischen gespeichert, meldet
  der Editor einen Konflikt und lädt die aktuelle Fassung. Die eigene Eingabe bleibt als lokaler
  Entwurf erhalten. Beim nächsten Öffnen wird ein solcher Entwurf nicht stillschweigend
  übernommen: Eine Meldung bietet **Meinen Entwurf übernehmen** an – nur dann ersetzt er die
  fremde Fassung.
- **Sitzungsnotizen** (Schublade **Notizen**) sind interne Notizen zum Hock. Im abgeschlossenen
  Protokoll lassen sie sich nur noch lesen. Sie werden ebenfalls
  automatisch gespeichert und erscheinen nie im PDF.
  Ist beim Öffnen der Notizen (**Strg+Alt+N** oder Knopf **Notizen** im Dock) Text im Protokoll
  markiert, hängt hocX ihn als neue Zeile ans Ende der Notizen an – Zeilenumbrüche werden zu
  Leerzeichen, Bestehendes bleibt stehen. Dieselbe Markierung wird nur einmal übernommen, auch wenn
  du die Notizen mehrmals öffnest. Ohne Markierung öffnen sich die Notizen wie bisher.

## Änderungen nachverfolgen {#nachverfolgen}

Der Schalter **Nachverfolgen** ist bei neuen Protokollen standardmässig aus; bei Bedarf schaltest du ihn im Protokoll-Kopf ein. Bereits bestehende Protokolle behalten ihre Einstellung. Im Status **In Vorbereitung** lässt sich «Änderungen nachverfolgen» einschalten. Geänderte Texte und
Einträge gegenüber dem letzten abgeschlossenen Protokoll derselben Vorlage werden dann rot
markiert, damit in der Sitzung sichtbar ist, was neu ist. Eine Markierung lässt sich pro Text
mit **Ausblenden** annehmen. Ab dem Sitzungsmodus werden keine neuen Änderungen mehr markiert,
bestehende Markierungen bleiben sichtbar. Beim Abschliessen verschwinden alle Markierungen.

## Anwesenheit, Todos und Anliegen {#sitzung}

- **Anwesenheit:** Ein Klick auf eine Person schaltet zum nächsten Status, langes Drücken öffnet
  die Auswahl. Mit Tab zur Person springen und mit den Tasten **1–4** den Status direkt setzen.
  «Übrige auf anwesend» setzt alle noch offenen Personen. Ist für unentschuldigtes Fehlen eine
  Busse hinterlegt, entsteht sie automatisch (siehe [Todos](todos.md) und
  [Finanzen](finanzen.md)). Die Liste gehört seit 1.16 zum **Termin** des Protokolls
  ([Anwesenheit am Termin](termine.md#anwesenheit)): Wer sich vorab abgemeldet hat, steht beim
  Öffnen schon als «entschuldigt» da, mit dem Vermerk «Abgemeldet am …» bzw. «Verspätet
  abgemeldet». Mehrere Anwesenheitsblöcke zeigen dieselbe Liste; eine eingebettete Anwesenheit
  in einer Matrix-Spalte mit genau einem Termin gehört zu diesem Termin.
- **Todos:** In Todo-Bausteinen (abhaken geht direkt, alles andere nach **Bearbeiten**) oder über
  die Schublade **Pendenz** – mit Punkt («Zu Punkt»), Verantwortlichen, Fälligkeit, Busse und
  optional Abgabe. Offene Todos werden beim Abschliessen gemeldet.
- **So sieht ein Pendenzen-Block aus** (seit 1.16): oben «X offen · Y erledigt», darunter je
  Pendenz ein Kreis zum Abhaken, die Aufgabe und zwei Chips – Person und Fälligkeit. Nach
  **Bearbeiten** wird die Aufgabe per Klick zum Textfeld; ein Klick auf die Person oder die
  Fälligkeit öffnet die Auswahl (das freie Datum steht im Fälligkeitsmenü). Überfällige Fälligkeiten
  sind rot, bald fällige gelb; erledigte zeigen «Erledigt TT.MM.». Das Papierkorb-Symbol
  (**Pendenz löschen**) und das ⋯-Menü (z. B. «Als Abgabe einsammeln») erscheinen beim Darüberfahren
  oder wenn du mit Tab in die Zeile kommst. **Pendenz hinzufügen** öffnet die Eingabezeile; Enter
  oder **Hinzufügen** legt an, die Zeile bleibt für die nächste offen. Sieht eine Person ihre
  Pendenzen erst nach dem Abschluss, steht das einmal unter der Liste (Uhr-Symbol), nicht in jeder
  Zeile.
- **Anliegen:** Über die Schublade **Anliegen** erfasst, erscheinen sie direkt unter dem gewählten
  Traktandum. Details: [Anliegen](anliegen.md).

## Suche und Tastenkürzel {#tastatur}

Auf dem Mac gilt ⌘ statt Strg und ⌥ statt Alt.

- **Strg+F** öffnet die Suche im Protokoll (oben, mit ↑ ↓ zum Auswählen und Enter zum Hinspringen)
  und springt zum Treffer; ein zweites **Strg+F** öffnet
  die Suche des Browsers. **Strg+K** bleibt die Suche in ganz hocX.
- **Strg+Enter** öffnet den nächsten Block zum Bearbeiten, **Strg+Umschalt+Enter** den vorherigen.
  Nach dem letzten Block bleibt der Editor dort; der Status ändert sich nie.
- **Esc** schliesst den aktiven Block, die Schublade oder einen Dialog.
- **Strg+Alt+N** Notizen, **Strg+Alt+T** oder **Strg+Alt+P** Pendenz, **Strg+Alt+A** Anliegen,
  **Strg+Alt+S** Status & Zusammenarbeit (öffnen und schliessen). Unter Ubuntu öffnet Strg+Alt+T das
  Terminal, dort Strg+Alt+P verwenden. Die Taste AltGr (z. B. für @ oder [) löst nie ein Kürzel aus.
- In der Gliederung verschiebt **Alt+Pfeil** den gewählten Punkt.
- Die Schublade **Status** listet alle Tastenkürzel.
- Die Suche in der Protokollliste durchsucht Nummer und Titel aller Protokolle, auch solcher,
  die noch nicht nachgeladen sind.

## Traktanden im Protokoll anpassen {#traktanden}

Im Editor lassen sich Traktanden direkt im Protokoll anpassen, solange es nicht abgeschlossen ist
(Recht «Sitzungen bearbeiten»):

- **Hinzufügen:** unter der Gliederung **Traktandum hinzufügen…** eintippen und Enter drücken. Der
  neue Punkt steht am Ende (vor den Sitzungsnotizen), hat einen leeren Textblock ohne eigenen Titel
  und gehört nur zu diesem Protokoll. Weitere Blöcke: siehe [Blöcke im Protokoll](#bloecke).
- **Titel direkt ändern:** ein Klick auf den Titel eines Traktandums oder eines Blocks (z. B. «Lokal»
  in einem Textblock) macht ihn zum Eingabefeld. Mit der Tastatur: Titel mit Tab ansteuern, dann
  **Enter** oder **F2**. **Enter** oder Verlassen des Felds speichert, **Esc** bricht ab. Ein leerer
  Titel wird nicht gespeichert, der bisherige bleibt. Die Gliederung zeigt den neuen Traktandumtitel
  sofort, andere offene Editoren ebenfalls. Bearbeitet gerade jemand anderes den Block, ist sein
  Titel gesperrt; in abgeschlossenen Protokollen und ohne «Sitzungen bearbeiten» bleibt der Titel
  reiner Text.
- **Umbenennen** und (im Vorbereitungsmodus) **Ausblenden/Einblenden** auch über das Menü «⋮» am Titel
  eines Punkts. Ausgeblendete Traktanden zeigt der Editor nur im Vorbereitungsmodus; im PDF
  erscheinen sie nicht.
- **Ausgeblendete Blöcke:** Ist ein Block in der Vorlage im Editor ausgeblendet, zeigt der
  Vorbereitungsmodus nur seine Kopfzeile mit «Ausgeblendet · im PDF» (bzw. «Ausgeblendet · nicht im
  PDF»), Typ, Titel und Anzahl (z. B. «8 Einträge», «3 Absätze»). Aufgeklappt steht «Hier nur zum
  Ansehen. So steht es im PDF.»; **Wieder einblenden** zeigt ihn in diesem Protokoll wieder im Editor.
- **Umsortieren:** in der Gliederung ziehen oder den Punkt wählen und **Alt+Pfeil** drücken. Die ganze
  Reihenfolge wird auf einmal gespeichert. Hat inzwischen jemand anderes umsortiert oder ein
  Traktandum hinzugefügt, übernimmt der Editor dessen Stand.

**Die Vorlage ändert sich dadurch nie.** Das nächste Protokoll entsteht wieder aus der Vorlage,
ein nur hier hinzugefügtes Traktandum erscheint dort also nicht. Beim **Protokoll abschliessen**
listet ein Dialog alle Abweichungen gruppiert auf; wer Vorlagen bearbeiten darf, kann einzelne davon in die
Vorlage übernehmen (neues Traktandum mit leerem Textblock, neuer Titel, Sichtbarkeit, Reihenfolge).
Ein Titel eines Bausteins, der auch in anderen Vorlagen oder in der Bibliothek steckt, wird dabei
nur für diese Vorlage geändert. Die Übernahme ist auch nach dem Abschliessen noch möglich.

Andere, die das Protokoll gleichzeitig offen haben, sehen die Änderungen sofort.

## Blöcke im Protokoll {#bloecke}

Auch die Blöcke eines Traktandums lassen sich direkt im Editor anpassen, solange das Protokoll nicht
abgeschlossen ist (Recht «Sitzungen bearbeiten»). Alles gilt nur in diesem Protokoll.

- **Block hinzufügen:** am Ende jedes Traktandums **Block hinzufügen** wählen, zwischen zwei Blöcken
  das **+** (erscheint beim Darüberfahren oder mit Tab), oder im leeren Text die Taste **/** drücken.
  Das Menü hat eine Suche und zwei Gruppen: «Inhalt» (**Text**, **Pendenzen**, **Bild**) und «Aus
  hocX» (**Termin verknüpfen**, **Terminliste**, **Liste anzeigen**, **Personen anzeigen**). Der neue Block trägt die Kennzeichnung «nur in diesem Protokoll». Text und
  Pendenzen öffnen sich gleich zum Schreiben, Bild, Terminliste und Personen anzeigen mit den Einstellungen. Anwesenheit,
  Sitzungsdatum, Tabelle, Formular, Finanzen, Bussen, Diagramm sowie Ein- und Austritte entstehen nur
  in der Vorlage («Vorlage öffnen»).
- **Termin verknüpfen:** zuerst den Termin wählen («Passend zum Traktandum» zuerst, dann «Nächste
  Termine», mit Suche; der Fuss zeigt «Schritt 1 von 2»), dann die Felder («Welche Felder im
  Protokoll stehen», gruppiert nach «Termin», «Personen» und «Weitere Felder (wie in den
  Einstellungen benannt)», je mit «x von y»; vorgewählt sind Datum, Beginn und Ende, Standort,
  Leitungsteam) und **Verknüpfen**. Der Block zeigt den Termin mit **Im Kalender
  öffnen**. Die Felder lassen sich direkt bearbeiten: «Änderungen an diesen Feldern gelten direkt für
  den Termin im Kalender.» – auch Verschiebungen samt Benachrichtigungen laufen wie im Kalender. Wer
  Termine nicht bearbeiten darf, sieht die Felder nur lesend. Zur Auswahl stehen nur Termine, die
  man selbst sieht und die nicht höher eingestuft sind als das Protokoll. In den Einstellungen:
  Termin **Wechseln**, Felder ein- und ausschalten, sortieren und eigen beschriften, **Felder im
  Protokoll bearbeitbar**. **Verknüpfung lösen** im Menü entfernt den Block; der Termin bleibt im
  Kalender. Beim Abschliessen wird ein verknüpfter Termin nicht in die Vorlage übernommen.
- **Neuen Termin erstellen:** fehlt der Termin, im ersten Schritt **Neuen Termin
  erstellen** wählen («Neuer Termin – Wird im Kalender angelegt und gleich verknüpft»). Der Titel
  ist mit dem Traktandum vorbelegt; Pflicht sind **Titel** und **Datum**, dazu optional **Tag** (aus den bestehenden Tags),
  **Beginn**, **Ende** und **Standort**. **Stufe** ist wie das Protokoll vorgewählt (ein Termin aus
  einem vertraulichen Protokoll wird «Vertraulich») und lässt sich auf «Intern» ändern; höher als
  das Protokoll oder als die eigene Rolle geht nicht. Anwesenheit, Einladungskreis und Abmeldefrist
  folgen wie im Kalender der Vorgabe des Tags und stehen nur als Hinweis im Formular; ändern lassen
  sie sich mit **Alle Felder im Kalender bearbeiten**. Gibt es am gewählten Tag schon einen ähnlichen
  Termin, erscheint «Gibt es schon: …» mit **Diesen verknüpfen**. Mit **Weiter** folgen die Felder,
  angelegt wird der Termin erst mit **Erstellen und verknüpfen** – wer vorher abbricht, hinterlässt
  keinen Termin. Danach erscheint «Termin angelegt und verknüpft» mit **Rückgängig**: das entfernt
  Block und Termin wieder, aber nur gleich danach (bis 10 Minuten), nur für die Person, die ihn
  angelegt hat, und nur, solange niemand den Termin geändert oder verwendet hat. Sonst bleibt der
  Termin im Kalender («Rückgängig ist nicht mehr möglich: der Termin bleibt im Kalender.»). Der
  Termin trägt im Kalender den Hinweis «Angelegt in Protokoll …».
- **Liste anzeigen:** eine Liste aus «Listen» wählen («Neue Liste unter «Listen» anlegen», falls sie
  fehlt). In den Einstellungen: **Liste**, **Darstellung** (Automatisch, Tabelle, Zuordnung),
  **Spalten** (ein-/ausschalten, sortieren), **Gruppieren nach**, **Sortieren nach**, **Filter:
  Spalte** mit «enthält» (bei einer Auswahl-Spalte stattdessen **Option**, bei Ja/Nein **Wert** mit
  «Nur Ja» bzw. «Nur Nein»), **Leere Felder hervorheben** und – wenn die Liste Zahl-Spalten hat –
  **Summe anzeigen** (Summenzeile je Zahl-Spalte im Protokoll und im PDF, bei Gruppierung im PDF
  die Summe je Gruppe). Zahlen stehen rechtsbündig im Schweizer Format, Ja/Nein als Haken; Sortieren
  folgt dem Typ (Zahlen der Grösse nach, Datum chronologisch, Auswahl in der Reihenfolge der
  Optionen). Einträge ändern sich in der Liste selbst – für alle Protokolle und unter «Listen». Ein
  abgeschlossenes Protokoll zeigt die Optionstexte vom Abschluss, auch wenn sie später umbenannt
  werden.
  Hat sich die Liste seit der Momentaufnahme im Block geändert, steht im Blockkopf «Liste geändert»
  mit **Daten aktualisieren**. Der Dialog «… aktualisieren?» zeigt vorher «Stand im Protokoll» und
  «Liste geändert» sowie je Eintrag die Änderung (Geändert, Neu, Entfernt) mit dem bisherigen und dem
  neuen Wert; **Änderung übernehmen** bzw. **Änderungen übernehmen** holt den neuen Stand, danach
  steht im Kopf «Aktualisiert» mit **Rückgängig**. **Abbrechen** ändert nichts.
- **Personen anzeigen:** zeigt Personen mit ihren Funktionen, zum Beispiel den Vorstand oder eine
  Adressliste für das Lager. In den Einstellungen unter **Wer**: «Alle aktiven Mitglieder»,
  «Teilnehmende dieser Sitzung», «Mitglieder eines Kreises» (nur für Personen, die Kreise verwalten)
  oder «Zugewiesen in einer Profil-Liste» (mit **Eintrag**, z. B. nur «Kassier»). Unter **Spalten**
  steht der **Name** immer, dazu wählbar **Übername**, je Profil-Liste deren Bezeichnungen (z. B.
  «Funktion: Kassier») und – nur mit dem Recht «Kontaktdaten ansehen» und angemeldet mit dem zweiten
  Faktor – **Adresse**, **Telefon** und **Geburtsdatum**. **Darstellung**: **Tabelle**, **Gruppen**
  oder **Namensliste** («Kassier: Anna Muster · Revision: Ben Keller, Cla Moser»); mit **Gruppieren
  nach** einer Profil-Liste steht eine Person in jeder ihrer Gruppen, Personen ohne Zuweisung unter
  «ohne», **Unbesetzte zeigen** ergänzt leere Einträge. **Sortieren** nach Nachname, Vorname oder
  einer gewählten Spalte. Zuweisungen gelten per Sitzungsdatum (nicht «heute»); liegt das Datum vor
  dem Beginn des Verlaufs, steht im Block «Zuweisungen sind erst ab … bekannt». **Daten
  aktualisieren** holt im offenen Protokoll den aktuellen Stand (mit **Rückgängig**), beim
  Abschliessen wird der Block eingefroren: spätere Wechsel, Umbenennungen oder Austritte ändern das
  abgeschlossene Protokoll nicht.
  **Kontaktdaten:** Mit Adresse, Telefon oder Geburtsdatum ist das Protokoll sofort
  **vertraulich** – schon das offene Protokoll, ohne Ausnahme der Organisation oder Vorlage. Der
  Dialog zeigt das beim Wählen: die Spalten tragen den Hinweis **vertraulich**, und die Warnung («Das
  Protokoll wird jetzt «vertraulich». Wegen «Telefon».») nennt bei einem Protokoll mit Lesekreis, wie
  viele Mitglieder es dann lesen können («4 von 11 im Lesekreis «Vorstand» haben einen zweiten Faktor
  eingerichtet»; gezählt wird, wer Freigabe «Vertraulich» und einen zweiten Faktor eingerichtet hat,
  nicht wer gerade damit angemeldet ist). Die Stufe im Protokollkopf trägt zuerst «eben geändert:
  Kontaktspalten», danach **enthält Kontaktdaten**. Ab dann sehen Personen ohne Freigabe «Vertraulich» das Protokoll nicht mehr – weder
  in der Liste noch in der Suche, im PDF, über die Claude-Verbindung oder den Assistenten; Hinweise
  im Postfach erscheinen ohne Titel. Entfernt man die Kontaktspalten wieder, fällt die Stufe zurück,
  ausser die gewählte Stufe, vertrauliche Bilder oder ein früherer Abschluss halten sie oben. Ein abgeschlossenes
  Protokoll behält die Kontaktdaten, auch wenn sie später geändert oder gelöscht werden. Wer das
  Recht nicht hat, sieht die Kontaktspalten in der Auswahl nicht; aktualisiert so jemand die Daten
  oder entsteht das Protokoll aus einer Vorlage mit Kontaktspalten, bleiben die bisherigen Werte
  stehen bzw. der Block zeigt «Spalte ausgeblendet». Über die Claude-Verbindung und den Assistenten
  erscheint der Block nur als Namensliste. Beim Abschliessen lässt sich der Block wie andere neue
  Blöcke in die Vorlage übernehmen.
- **Sortieren:** am Griff **⋮⋮** ziehen; mit der Tastatur den Griff ansteuern und **Alt+Pfeil
  hoch/runter** drücken, oder im Menü «Nach oben»/«Nach unten».
- **Block-Aktionen:** das Menü «⋮» rechts am Block bietet **Einstellungen**, **Titel ändern** (bzw.
  **Titel hinzufügen**), **Nach oben**, **Nach unten**, **Im PDF ausblenden** / **Im PDF ausgeben**
  und **Block löschen**. Löschen gibt es nur für Blöcke, die im Protokoll entstanden sind; die
  Rückfrage «Block «…» löschen?» warnt, dass der Inhalt verloren geht. Blöcke aus der Vorlage lassen
  sich stattdessen aus dem PDF nehmen.
- **Einstellungen:** öffnen sich als Seitenbereich rechts, das Protokoll bleibt daneben sichtbar;
  **Escape** oder ✕ schliesst ihn. Sie speichern sofort («Wird automatisch gespeichert»); der Fuss
  zeigt «Gespeichert» bzw. «Nicht gespeichert · **Nochmals**». Für alle Blöcke: **Titel**
  (leer lassen: ohne Überschrift), **Im PDF ausgeben** und **Titel im PDF als Untertitel**. Dazu bei
  Pendenzen **Fälligkeit: nur Termine mit Tag** und **Standardmässig zuweisen an** (neue Pendenzen
  im Block bekommen diese Person, solange keine andere gewählt ist), bei der Terminliste **Zeitraum**, **Tag enthält**,
  **Höchstens**, **Sortierung**, **Ferien und Feiertage zeigen** und die **Spalten** (als Chips zum
  An- und Abwählen). Bilder lädt,
  sortiert und beschriftet man direkt im Block.
- **Blöcke aus der Vorlage:** dieselben Einstellungen mit dem Hinweis «Aus der Vorlage. Änderungen
  hier gelten nur für dieses Protokoll.». Ein angepasster Block trägt «aus der Vorlage · angepasst»;
  **Auf Vorlage zurücksetzen** stellt Titel, Ausgabe und Einstellungen der Vorlage wieder her
  (Inhalte bleiben). «Elemente aus Vorlage neu laden» überschreibt angepasste Blöcke nicht und lässt
  Blöcke aus dem Protokoll stehen. Für Typen, die nur die Vorlage einstellt, zeigen die
  Einstellungen nur **In der Vorlage ändern** und die Ausgabe im PDF.
- **In die Vorlage übernehmen:** beim **Protokoll abschliessen** stehen neue Blöcke («Neu: Block …»)
  und angepasste Blöcke («Angepasst: …») in der Liste der Änderungen; wer Vorlagen bearbeiten darf,
  übernimmt sie einzeln. Übernommen werden nur Titel und Einstellungen, nie Inhalte.

Offene Pendenzen aus Pendenzen-Blöcken, die im Protokoll entstanden sind, gehen wie bei Blöcken der
Vorlage ins nächste Protokoll mit: in dasselbe Traktandum bzw. – wenn das Traktandum selbst nur im
Protokoll entstanden ist – in ein gleichnamiges Traktandum «nur in diesem Protokoll». In der
Gliederung tragen solche Traktanden «nur hier». Auf dem Smartphone gibt es je Traktandum **Block
hinzufügen** (Text, Pendenzen, Bild, Terminliste) und je Block das Menü mit «Nach oben», «Nach
unten», «Im PDF ausblenden» und «Block löschen»; Termin und Liste verknüpft man am Computer.

Ein Blocktitel, der gleich lautet wie das Traktandum, erscheint weder im Editor noch im PDF doppelt.
Stellt gerade jemand anderes einen Block ein, ist er für die anderen gesperrt; alle offenen Editoren
sehen neue, gelöschte und verschobene Blöcke sofort.

## Elemente aus der Vorlage neu laden {#vorlage-neu-laden}

Wurde die Vorlage geändert, nachdem ein Protokoll erstellt wurde (neue Elemente, andere
Texte, Filter oder Formularzeilen), lässt sich ein noch nicht abgeschlossenes Protokoll
nachziehen: in der Protokollliste im Drei-Punkte-Menü **Elemente aus Vorlage neu laden**.
Vorher zeigt eine Rückfrage, wie viele Elemente aktualisiert, neu angelegt oder entfernt
werden.

- Titel, Beschreibungen, Filter und Einstellungen kommen aus der aktuellen Vorlage.
- Erfasste Texte, Todos, Bilder, Formular- und Matrixwerte sowie Anwesenheiten bleiben
  erhalten. Unveränderte Vorgabetexte werden durch die neuen ersetzt.
- Elemente, die nicht mehr in der Vorlage sind, werden entfernt, wenn sie leer sind.
  Enthalten sie Daten, bleiben sie am Ende des Protokolls stehen.
- Im Protokoll angepasste Traktanden bleiben, wie sie sind: hinzugefügte werden nie entfernt
  (auch leer nicht) und bleiben an ihrem Platz, eigene Titel und eigene Sichtbarkeit bleiben, und
  eine eigene Reihenfolge bleibt bestehen (neue Elemente der Vorlage kommen hinter ihren Vorgänger
  aus der Vorlage).
- Wer das Protokoll gerade offen hat, bekommt einen Hinweis und die Ansicht lädt neu.

## Mehrbenutzer-Bearbeitung {#mehrbenutzer}

Mehrere Personen können gleichzeitig am selben Protokoll arbeiten. Wer gerade welches
Feld bzw. welche Tabellenzelle bearbeitet, wird live angezeigt (Sperre mit Zeitlimit),
damit sich Bearbeitungen nicht gegenseitig überschreiben. Die Schublade **Status &
Zusammenarbeit** (Schublade **Status**) zeigt, wer mitarbeitet und wo, ob die Live-Verbindung
steht und wie die Anwesenheit aussieht. Ist die Live-Verbindung unterbrochen («Abgleich
unterbrochen – wird neu verbunden»), wird trotzdem weiter gespeichert. Sobald die Verbindung wieder
steht, holt der Editor nach, was andere inzwischen geändert haben. Was du selbst gerade tippst und
noch nicht gespeichert ist, bleibt dabei stehen.

Unter jedem Blocktitel steht, wer den Block zuletzt geändert hat und wann («Zuletzt geändert von
Andrea, 14:32»). Auch Sitzungsnotizen und neu hinzugefügte oder entfernte Blöcke erscheinen bei den
anderen sofort.

**Derselbe Block in zwei Tabs oder Geräten:** Hast du einen Block schon in einem anderen Tab oder
auf einem anderen Gerät in Bearbeitung, steht dort «Von dir in einem anderen Tab oder Gerät in
Bearbeitung». Mit **Hier übernehmen** holst du die Bearbeitung in das aktuelle Fenster.

**Wenn zwei dasselbe ändern:** Ändern zwei Personen verschiedene Angaben derselben Pendenz, desselben
Anliegens oder Termins (zum Beispiel eine den Text, die andere das Datum), bleibt beides erhalten.
Ändern beide dieselbe Angabe, denselben Traktandentitel oder dieselbe Tabellenzelle, fragt hocX
nach und zeigt beide Fassungen: **Fassung von … behalten** oder **Meine übernehmen**. Vorgewählt
ist die Fassung der anderen Person: Enter oder Escape behalten sie. Deine eigene Fassung gilt nur,
wenn du **Meine übernehmen** ausdrücklich wählst. Das gilt auch in der Mobil-Ansicht, etwa beim
Abhaken einer Pendenz.

Jeder Statuswechsel fragt nach. Arbeiten andere mit, nennt dieselbe Rückfrage ihre Namen. Die
anderen sehen den neuen Status sofort. **Zurück auf …** in der Schublade **Status** setzt den
Status einen Schritt zurück (ein abgeschlossenes Protokoll nur mit den Rechten «Protokolle
freigeben» und «Abgeschlossene Daten ändern» und mit Begründung).
Der Editor zeigt ausserdem, **wo** die anderen gerade sind: welches Traktandum bzw. welchen Block
sie ansehen oder bearbeiten. Das sehen nur Personen, die dasselbe Protokoll offen haben.

Bildunterschriften lassen sich auch nach dem Hochladen direkt unter dem Bild ändern (höchstens 500
Zeichen), solange das Protokoll nicht abgeschlossen ist und niemand anderes den Bildblock gerade
bearbeitet.

## PDF-Export {#pdf}

Aus einem Protokoll lässt sich jederzeit ein PDF erzeugen (auch vor dem Abschluss). Der
Export liest ausschliesslich die im Protokoll gespeicherten Snapshot-Daten. Vor dem Abschluss
trägt das PDF das Wasserzeichen «Entwurf» und eine Version `v0.x`, danach `v1.x`. Je Protokollstand gibt es genau **ein PDF** für alle Leser; beim Abschliessen erstellt hocX es
vollständig. Das PDF eines offenen Protokolls (mit Aufdruck «Entwurf») erstellen nur Personen mit
Bearbeitungsrecht. Wer ein Dokument braucht, aber ein Datenrecht seines Inhalts nicht hat, bekommt
keine eingeschränkte Fassung, sondern eine Meldung (siehe
[«Alles oder nichts»](dokumente.md#alles-oder-nichts)). Details zu
Export-Dialog, Vorlagen und Echtheitsprüfung: [Dokumente & Document Studio](dokumente.md).

Was im Editor Inhalt hat, aber nicht ins PDF kommt, ist mit **Nicht im PDF** markiert, mit dem
Grund: Punkt oder Baustein in der Vorlage vom Export ausgenommen, Sitzungsnotizen, ein
Inhaltsfilter der PDF-Vorlage oder Bilder, die noch nicht geprüft sind.

## Einladung und Protokoll versenden {#versenden}

Im Protokoll öffnet **Export › Protokoll versenden** den Versand-Dialog; nach dem Abschliessen bietet
der Abschlussdialog **Jetzt versenden** an. hocX versendet nie automatisch. Die Einladung zu einer
Sitzung verschickst du im Termin mit **Einladung senden** (siehe [Termine](termine.md#einladung-senden)).

- **Empfänger** bestimmt hocX: beim Protokoll alle Personen der Organisation, die es lesen dürfen
  (Lesekreis, Stufe; ein noch nicht abgeschlossenes Protokoll nur an Personen, die Entwürfe lesen
  dürfen, als «Entwurf zur Durchsicht»). Im Reiter **Empfänger** wählst du einzelne ab. Frei
  eingetippte Adressen gibt es nicht. Personen ohne E-Mail-Adresse oder ohne Login sind
  ausgegraut und als «nicht erreichbar» markiert; wer E-Mails abgestellt hat, erhält es nur in hocX
  («App»). Mit **Person suchen** findest du jemanden in einer langen Liste.
- **Betreff** und **Text** (höchstens 4000 Zeichen, ohne Formatierung) gelten für alle; jede Person
  bekommt eine eigene E-Mail.
- Unter **Protokoll** wählst du **Als PDF anhängen** oder **Nur Link** (Anmeldung nötig). Als PDF geht nur bei abgeschlossenen Protokollen bis Stufe «intern» und
  wenn das PDF klein genug für eine E-Mail ist; sonst enthält die Mail nur den Link (Anmeldung nötig).
  Vertrauliche Protokolle gehen nie als Anhang und ohne Traktandentitel – nur ein Hinweis mit Link.
- **Test an mich senden** schickt die Nachricht nur an dich (höchstens fünf pro Stunde).
- Unter **Verlauf** steht jeder Versand («Protokoll gesendet» bzw. «Einladung gesendet», an wie viele
  Personen, wie viele fehlgeschlagen). Wurde schon gesendet, weist ein Hinweis darauf hin. Mit
  **Nochmals senden** geht er nur an die Fehlgeschlagenen erneut.
- Es gibt keine Lese- oder Öffnungsbestätigung. Jeder Versand mit PDF-Anhang wird ohne Inhalt
  protokolliert.

!!! info "Wer darf versenden?"
    Protokolle: Konten mit «Sitzungen bearbeiten», die das Protokoll selbst lesen dürfen.
    Einladungen: Konten mit «Sitzungen bearbeiten» und die Leitung des Termins.

## Design ändern {#design}

Im Kopf des Protokolls öffnet **Design ändern** einen Dialog mit der Vorschau der ersten Seite
dieses Protokolls (echte Daten, links) und rechts drei Einstellungen: **Stil** («Wie im Profil» oder ein Design wie
Alpin, Kreide, Signal), **Hauptfarbe** aus dem Erscheinungsbild und **Abschnitte** zum Ein- und
Ausblenden. Ausgeblendete Abschnitte erscheinen nicht im PDF. **So übernehmen** prüft und
veröffentlicht die Änderung sofort; neue PDFs verwenden sie, bestehende bleiben unverändert.
**Im Designer öffnen** (links im Fuss) führt zu allen weiteren Einstellungen; **Abbrechen** schliesst
ohne Änderung.

Die Änderung gilt nie nur für dieses eine Protokoll, sondern für die Gestaltung der Sitzungsvorlage
und damit für alle Protokolle damit:

- **Gehört die Gestaltung allein dieser Sitzungsvorlage**, steht im Panel «Gilt für die
  Sitzungsvorlage «…» – also für alle Protokolle damit.»
- **Verwenden sie auch andere Sitzungsvorlagen** (oder ist sie der Standard), nennt das Panel diese
  Vorlagen. Wer die Einstellungen verwalten darf, wählt unter **Wo soll die Änderung gelten?**
  zwischen **Für alle mit «…»** und **Nur für «…»**. Alle anderen ändern nur für diese
  Sitzungsvorlage: hocX legt dann eine eigene Kopie der Gestaltung an («Vorstand – Protokoll»).
  Dasselbe gilt für Vorlagen von hocX, die sich nicht direkt ändern lassen.
- **Offener Entwurf im Designer:** Dein eigener Entwurf ist schon in der Vorschau und wird mit
  veröffentlicht. Liegt ein Entwurf einer anderen Person vor, ist das Übernehmen für alle gesperrt,
  bis er im Designer veröffentlicht oder verworfen ist; nur für diese Sitzungsvorlage geht es weiterhin
  (die Kopie nimmt den veröffentlichten Stand, ohne den Entwurf).

Der Vermerk «Vertraulich» eines vertraulichen Protokolls (siehe [Klassifizierung](#klassifizierung))
gehört nicht zur Gestaltung: Er steht immer schwarz auf weiss oben rechts auf jeder Seite, über
Kopfzeile und Farbflächen, und lässt sich weder hier noch im Designer ausblenden.

Den Knopf sehen Personen mit «Vorlagen gestalten», wenn das Abo den Dokument-Designer enthält. Dieselbe
Gestaltung bearbeitet ihr auch in der Sitzungsvorlage unter **PDF** (siehe
[Dokumente](dokumente.md#sitzungsvorlage)).

## Abschluss-Check: Protokoll prüfen {#abschluss-check}

hocX prüft ein offenes Protokoll auf Unvollständiges und auf Dinge, die nur im Fliesstext stehen, aber nicht als hocX-Objekt angelegt sind. Das geschieht rein lokal auf dem Server, ohne KI. Die Hinweise sind **nur Empfehlungen**: Sie blockieren nie, **Protokoll abschliessen** bleibt immer möglich. Sie sehen nur Personen, die das Protokoll bearbeiten dürfen.

Zu sehen sind sie an zwei Orten:

- **Im Dialog «Protokoll abschliessen?»**: eine ruhige Zeile «3 Hinweise» über den Folgen, standardmässig zugeklappt. **Anzeigen** öffnet die Karten.
- **Im Editor** über das Menü **⋯ › Protokoll prüfen**: ein Seitenbereich ohne Abdunkelung, das Protokoll daneben bleibt bedienbar. **Nochmals prüfen** rechnet neu.

Die Karten stehen in zwei Gruppen. **Unvollständig** kommt aus den Daten: Pendenz ohne Frist oder ohne verantwortliche Person, Frist vorbei, verantwortliche Person ausgetreten oder abwesend, ähnliche Pendenz schon offen, fällige Pendenzen früherer Sitzungen nicht besprochen, Termin ohne Uhrzeit oder mit Überschneidung, Anwesenheit nicht erfasst, leeres Traktandum, Lesekreis ohne weitere Mitglieder, «siehe Anhang» ohne Anhang sowie Kontaktdaten im Fliesstext. **Vorschläge** deuten den Text: ein Termin im Text ohne verknüpften Termin (bei einem Termin am selben Tag: **Mit Termin verknüpfen**). Höchstens fünf Karten sind offen, der Rest steht hinter **weitere anzeigen**.

Jede Karte zeigt die Art, den Textausschnitt, einen Satz Begründung und einen Hauptknopf:

- **Als Termin anlegen** und **Als Pendenz anlegen** legen direkt aus der Karte an, mit dem Vorausgefüllten. **Bearbeiten** ändert Titel, Datum, Uhrzeit bzw. Pendenztext und Frist in der Karte; es öffnet sich kein zweiter Dialog. Ein angelegter Termin lässt sich über **Rückgängig** im Hinweis wieder entfernen, solange er niemand sonst verändert hat.
- **Protokoll vertraulich machen** hebt die Stufe an (bei Kontaktdaten im Text).
- **Zur Stelle springen** schliesst den Dialog, holt das Traktandum ins Bild und hebt den Block kurz hervor. Im Seitenbereich bleibt der Bereich am Computer offen, auf dem Smartphone schliesst er sich.
- **Ignorieren** blendet den Hinweis aus. Er erscheint unter der eingeklappten Zeile **n ignoriert** mit Name und Datum und **Rückgängig**. Ein ignorierter Hinweis kommt beim selben Protokoll nicht wieder, solange sich die Stelle nicht deutlich ändert.
- Im Menü der Karte steht **Diese Art nicht mehr vorschlagen**. Das gilt **nur für dich**, in allen Protokollen. Unter den Hinweisen stehen die für dich ausgeschalteten Arten mit **Wieder einschalten**.

Hinweise, die zu oft ignoriert werden, werden von hocX automatisch leiser und danach ausgeschaltet. Gezählt wird nur, wie oft eine Art angezeigt, übernommen oder ignoriert wird, nie der Inhalt. Die Betreiber der Plattform sehen die Zähler unter **Konsole › Assistent › Prüfregeln** und können den Modus je Regel setzen (aktiv, leise, Schatten, aus).

## Klassifizierung {#klassifizierung}

Im Kopf des Protokolls steht seine Stufe: **Intern** oder **Vertraulich**. Ein Klick darauf öffnet
den gemeinsamen Dialog **Stufe ändern** (siehe [Dateien](dateien.md#stufe-aendern)) mit Erklärung
und – für Personen mit «Sitzungen bearbeiten» im offenen Protokoll – den zwei Karten «Intern» und
«Vertraulich» und **Stufe speichern**; ohne dieses Recht nur mit **Schliessen**.

- Neue Protokolle übernehmen die Stufe der Sitzungsvorlage (Vorlage › Einstellungen,
  **Klassifizierung neuer Protokolle**).
- **Hochstufen** darf, wer das Protokoll bearbeitet – aber nur auf eine Stufe, die man selbst
  danach noch lesen darf.
- **Senken:** tiefere Karte wählen, **Begründung** eingeben und **Stufe speichern**; danach folgt bei
  Bedarf die Bestätigung mit dem zweiten Faktor. Die Begründung wird mit dem Namen gespeichert.
- **Mindeststufe aus dem Inhalt:** Enthält ein Protokoll Bussen (Bussenliste, Anwesenheits- oder
  Pendenzenbussen, nur mit eingeschaltetem Bussen-System) oder Ein- und Austritte, wird es beim
  Abschliessen mindestens «Vertraulich». Bis dahin zeigt der Dialog, was beim Abschluss gilt.
  Ausnahme: Die Organisation erlaubt unter Zugriff › Sicherheit, dass solche Protokolle «Intern»
  bleiben dürfen, und die Sitzungsvorlage schaltet **Protokolle dürfen trotz Bussen oder Ein- und
  Austritten «Intern» bleiben** ein.
- Ein abgeschlossenes Protokoll behält seine Stufe, denn sie steht im PDF. Zum Ändern das Protokoll
  wieder öffnen (zurückstufen) und erneut abschliessen.
- Protokolle aus der Zeit vor der Klassifizierung bleiben «Intern», auch wenn sie Bussen enthalten.

**Wer liest ein vertrauliches Protokoll?** Personen, deren Rolle «Vertraulich» sieht (Standard:
Administration, Präsidium, Kasse) und die mit dem zweiten Faktor angemeldet sind. Hat das Protokoll
einen [Lesekreis](rollen.md#lesekreise), lesen es zusätzlich die Mitglieder des Kreises mit
«Sitzungen bearbeiten» (Protokollführung), wenn sie mit dem zweiten Faktor angemeldet sind. Alle
anderen sehen das Protokoll nicht, auch nicht in Listen, Pendenzen, Suche oder Statistik; eine
kommende Sitzung erscheint ihnen nur als Termin. Das PDF eines vertraulichen Protokolls trägt auf
jeder Seite den Vermerk «Vertraulich». Ein Dokument mit vertraulichen Daten (z. B. Kassenbuch,
Mitgliederliste) entsteht nur für Personen, die «Vertraulich» sehen; sonst nennt die Meldung, was
fehlt.

Unter Zugriff › Sicherheit zeigt **Klassifizierungs-Abweichungen** alle abgeschlossenen Protokolle,
deren Inhalt eine höhere Stufe verlangt, als sie tragen.

## Historische Ansicht {#historisch}

Bausteine mit Listen oder Finanzdaten zeigen in Protokollen vergangener Zyklen den damals
eingefrorenen Stand (Snapshot). Fehlt ein Snapshot, füllt hocX ihn aus der aktuellen Liste vor
und bittet um Prüfung. **Bearbeitung freischalten** erlaubt Korrekturen an diesen historischen
Daten. Den Knopf sieht nur, wer das Recht «Abgeschlossene Daten ändern» hat (Standard: nur Admin);
hocX fragt beim Freischalten nach einer **Begründung**, die mit jeder Änderung im Verlauf steht.

## Löschen {#loeschen}

Nicht abgeschlossene Protokolle lassen sich im Drei-Punkte-Menü löschen. Im Löschdialog wird
gewählt, welche Bilder des Protokolls mitgelöscht werden; die übrigen bleiben in der Galerie.
Abgeschlossene Protokolle zuerst zurückstufen.

## Wer darf was? {#rechte}

| Aktion | Benötigtes Recht |
|---|---|
| Abgeschlossene Protokolle lesen | Sitzungen ansehen |
| Entwürfe (In Vorbereitung bis Nachbearbeitung) sehen | Entwürfe ansehen |
| Erstellen, bearbeiten, Status wechseln, zurückstufen, löschen | Sitzungen bearbeiten |
| Design ändern (Gestaltung allein dieser Sitzungsvorlage oder eigene Kopie) | Vorlagen gestalten (mit Dokument-Designer im Abo) |
| Design ändern für eine geteilte oder Standard-Gestaltung | zusätzlich Einstellungen verwalten |

Personen, die nur bestimmten Vorlagen zugeordnet sind, sehen nur deren Protokolle. Rollen und
Rechte: [Rollen](rollen.md).

Hat ein Protokoll einen [Lesekreis](rollen.md#lesekreise), lesen es nur dessen Mitglieder, und erst
wenn es abgeschlossen ist. Wer «Entwürfe ansehen» hat, sieht es weiterhin. Ein Mitglied des Kreises
liest das PDF des abgeschlossenen Protokolls auch mit dessen Bildern und Listen, ohne dafür eigene
Rechte zu brauchen. Für vertrauliche Protokolle gilt zusätzlich die
[Klassifizierung](#klassifizierung).

**Lesekreis wählen:** Im Kopf des Editors steht der Lesekreis als Chip neben der Klassifizierung
(Gruppe «Zugriff»), z. B. «Vorstand» oder «Kein Lesekreis». Ein Klick (oder Enter) öffnet die
Auswahl direkt darunter: «Kein Lesekreis» (bisherige Regel: alle mit «Sitzungen ansehen») und alle
Lesekreise mit Beschreibung und Anzahl Rollen und Personen. Archivierte Lesekreise stehen in der
Liste, lassen sich aber nicht neu wählen. Unter der Liste stehen die Mitglieder des gewählten
Kreises; fehlt einer Person das Recht «Sitzungen ansehen», steht der Hinweis «… liest erst mit dem
Recht «Sitzungen ansehen»». Jede Wahl speichert sofort («Lesekreis gespeichert»), Esc oder ein Klick
daneben schliesst die Auswahl. Mit «Lesekreise verwalten» geht es zur Verwaltung (nur mit diesem
Recht). Den Chip sehen nur Personen mit «Sitzungen bearbeiten».

Kommt der Lesekreis aus einer Liste ([Lesekreise aus Listen](rollen.md#lesekreise-aus-listen)),
steht im Chip und in der Auswahl der Zusatz «aus Liste», bei abgeschlossenen Protokollen «Stand vom
…». Wer die Liste bearbeitet, ändert damit, wer das Protokoll lesen darf.

### Lesekreis aus einer Liste: Stand beim Abschluss {#lesekreis-stand}

Kommen die Personen eines Lesekreises aus einer [Liste](rollen.md#lesekreise-aus-listen), hält
hocX beim **Abschluss** des Protokolls fest, wer zu diesem Zeitpunkt aus der Liste dazugehört
(«Stand vom …»). Spätere Änderungen an der Liste ändern nichts mehr an diesem Protokoll: Wer erst
später in die Gruppe kommt, liest es nicht; wer die Gruppe verlässt, liest es weiter.

- **Rollen und von Hand gewählte Personen** des Lesekreises gelten weiter lebend: Wer neu eine Rolle
  des Lesekreises bekommt oder von Hand hinzugefügt wird, liest auch die abgeschlossenen Protokolle.
  Das gilt auch, wenn die Liste vom Lesekreis gelöst wird und die Personen dabei als von Hand
  gewählte Mitglieder bleiben.
- Schliessen mehrere Protokolle mit demselben Stand ab, teilen sie sich diesen Stand.
- **Wiedereröffnen** setzt das Protokoll zurück auf den Lesekreis selbst; beim erneuten Abschliessen
  gilt der dann aktuelle Stand der Liste.
- Wer «Lesekreise verwalten» hat, kann eine Person einem Stand nachträglich zulassen oder sie daraus
  entfernen. Das gilt für alle Protokolle mit diesem Stand und wird protokolliert (Verlauf des
  Lesekreises). Die Bedienung dafür folgt in einem späteren Schritt.
- Lesekreise ohne Liste verhalten sich wie bisher; ein festgehaltener Stand lässt sich nicht als
  Lesekreis für ein anderes Protokoll wählen.
- Übernehmen aus dem letzten Protokoll (Inhalte, offene Pendenzen, Bussen im PDF) behandelt den
  festgehaltenen Stand wie den Lesekreis, aus dem er stammt.

### Matrix-Zeile steuert einen Lesekreis {#matrix-lesekreis}

Ist eine Personen-Zeile einer Matrix an einen Lesekreis gebunden
([Lesekreise aus Matrizen](rollen.md#lesekreise-aus-matrizen)), trägt sie im Editor das Kennzeichen
**steuert Lesekreis …**. Zellen dieser Zeile ändern nur Personen in einer Sitzung mit zweitem Faktor;
hocX fragt bei Bedarf nach einer erneuten Bestätigung. Sich selbst eintragen kann dort nur, wer
«Lesekreise verwalten» hat. Wirksam wird die Einteilung beim **Abschliessen**: hocX gleicht den
Lesekreis zuerst ab und hält dann seinen Stand fest – die neu Eingeteilten lesen also das Protokoll,
das sie eingeteilt hat. Bei mehr als 10 Neuen oder einem Selbsteintrag wartet der Abgleich auf die
Kreis-Verwaltenden; das Protokoll schliesst trotzdem ab.

## Häufige Fragen {#faq}

**Warum kann ich das PDF nicht erstellen?**
Ein PDF braucht alle Datenrechte, die sein Inhalt nutzt. Fehlt eines, nennt die Meldung das Recht und
den Baustein («Für dieses PDF fehlt dir: …»). Bitte eine Person mit diesem Recht, das PDF zu erstellen.

**Warum fehlt eine Pendenz aus dem letzten Protokoll?**
Beim Anlegen aus der Vorlage übernimmt hocX nur Pendenzen, die du sehen darfst
(siehe [Pendenzen](todos.md#sichtbarkeit)). Stattdessen steht am Block ein neutraler Hinweis.

**Warum sehe ich das Protokoll-PDF eines Entwurfs nicht?**
Das PDF eines offenen Protokolls erstellen nur Personen mit Bearbeitungsrecht.
