# Pendenzen

Pendenzen (Aufgaben), die aus einem Protokoll heraus entstehen, lassen sich zentral unter
*Todos* verfolgen und im Protokoll wieder darstellen – Pendenzen-Blöcke können sich analog zu
Terminen auch «pro Pendenz» wiederholen. Daneben entstehen Pendenzen automatisch aus
[Aufgabenpaketen](aufgabenpakete.md) und aus der [Abgabebox](#abgabe-pendenzen).

## Neue Pendenz erstellen {#neue-pendenz}

Mit **+ Pendenz** öffnet sich der Dialog «Neue Pendenz»:

- **Zugewiesen an**: Gewählte Personen stehen als Chips mit × im Feld. Über «Person oder Gruppe …»
  wählst du weitere Personen oder eine **Gruppe**: eine Rolle (mit dem Recht «Teilnehmende verwalten»
  oder «Benutzer & Rollen verwalten») oder einen Lesekreis (mit dem Recht «Lesekreise verwalten»).
  Eine Gruppe fügt ihre heutigen Mitglieder einmalig als einzelne Personen ein, z. B. «8 Personen ·
  aus Gruppe «Leitung»». Spätere Änderungen an der Rolle oder am Kreis ändern die Pendenz nicht.
- Bei mehreren Personen wählst du **Jede Person einzeln** oder **Gemeinsam eine Pendenz**
  (siehe [Sammelpendenz](#sammelpendenz)).
- **Fällig** bzw. **Fällig für alle**: Datum eingeben oder die Schnellwahl **Nächste Sitzung**,
  **In 2 Wochen** oder **Ende** des nächsten Monats (z. B. «Ende Januar») nutzen.
- **Als Abgabe einsammeln** (mit dem Recht «Abgaben verwalten», für eine Person oder «Jede Person
  einzeln»): Jede Person bekommt ein Abgabefeld und lädt die Datei in ihrer Pendenz hoch; die
  Pendenz erledigt sich mit der Datei. Mit **Auch über einen Link, ohne Anmeldung** wird zusätzlich
  ein Link angeboten. Tastenkürzel Alt+A (Mac ⌥A).
- **Busse** (nur mit dem Recht «Bussen verwalten» und eingeschalteten Pendenzen-Bussen): Der Schalter
  «Busse bei verpasster Frist» ist an – die Busse richtet sich automatisch nach den Bussen-Regeln der
  Organisation. Ausgeschaltet bekommt die Pendenz keine Busse.
- **Weitere Angaben** (eingeklappt): Status, Dateien und die Zuordnung zu einem Protokoll.

Strg+Enter (Mac ⌘↩) erstellt die Pendenz aus jedem Feld. Kann die Abgabe oder die Busse nach dem
Erstellen nicht eingerichtet werden, bleibt die Pendenz bestehen und eine Meldung nennt, was fehlt.

## Status und Abhaken {#status}

Jede Pendenz hat einen Status:

| Status | Bedeutung |
|---|---|
| **Offen** | Noch nicht begonnen. |
| **In Arbeit** | Jemand ist daran. |
| **Erledigt** | Abgeschlossen. Das Erledigungsdatum wird gespeichert. |
| **Abgebrochen** | Wird nicht mehr gemacht. Gilt nicht als Verspätung. |

Den Status änderst du direkt in der Liste oder im Pendenz-Popup. Wer eine Pendenz erledigt,
hakt sie damit ab. Kann der Status nicht gespeichert werden (z. B. ohne Verbindung), springt er
zurück und eine Meldung «Status nicht gespeichert – «…» ist wieder offen.» bietet **Erneut
versuchen** an. Wird eine erledigte Pendenz später nochmals bearbeitet (z. B. eine Notiz
ergänzt), bleibt das Erledigungsdatum gleich.

## Ansichten: Liste, Board, Kalender {#ansichten}

Oben rechts wechselst du zwischen **Liste**, **Board** und **Kalender** (Pfeiltasten im
Umschalter). Die Liste gruppiert nach Fälligkeit, das Board zeigt die Pendenzen je Person, der
Kalender die Fälligkeiten und Termine eines Monats mit «Überfällig» und «Ohne festes Datum» daneben.
Suche und Tag gelten in allen drei Ansichten. Unter «Meine Aufgaben» gibt es Liste und Kalender,
ohne die Spalte «Zugewiesen». Während die Seite lädt, zeigt sie Platzhalter-Zeilen.

**Datei hochladen in der Liste:** Bei einer eigenen offenen Pendenz mit Abgabe steht in «Meine
Aufgaben» und in der Pendenzenliste statt des Abhak-Felds ein runder Upload-Knopf, in der Zeile
darunter der Link **Datei hochladen** mit dem Zusatz «oder hierher ziehen». Knopf und Link öffnen
die Pendenz mit der Ablage. Am Computer kannst du eine Datei auch direkt auf die Zeile ziehen: die
Zeile zeigt «Loslassen zum Hochladen», danach erscheint die Meldung «… hochgeladen». Es gelten
dieselben Regeln wie in der Ablage (Dateityp, Grösse, Anzahl, Virenprüfung); sobald die Datei
geprüft ist, ist die Pendenz erledigt. Auf dem Smartphone gibt es kein Ziehen, Knopf und Link
bleiben.

## Fälligkeit {#faelligkeit}

Über das Fälligkeitsmenü einer Pendenz wählst du:

- **Kein Enddatum**: Die Pendenz hat keine Fälligkeit.
- **Nächster Hock**: Ein Sitzungsmarker. Die Pendenz ist auf die nächste Sitzung fällig und
  rutscht automatisch mit, bis sie erledigt ist.
- **Schnellwahl**: «Ende Woche», «Ende Monat» oder «In 2 Wochen» – das berechnete Datum steht
  jeweils daneben.
- **Eigenes Datum**: ein beliebiges Datum (TT.MM.JJJJ).
- **Suche**: Im Feld «Datum oder Termin suchen …» findest du Daten wie «Morgen» oder «Ende
  nächster Monat» und **Termine**. Wählst du einen Termin, ist die Pendenz auf dessen Datum
  fällig und folgt ihm, wenn der Termin verschoben wird.

**Pendenzen desselben Termins.** Hängen zwei oder mehr Pendenzen am selben Termin, fasst die Liste
sie wie eine Sammelpendenz zusammen, auch in «Meine Aufgaben» und auf dem Smartphone: oben ein Kopf
mit dem Termin (Titel, Datum, «2 Pendenzen» und dem Fortschritt, z. B. «1 von 2»), darunter jede
Pendenz mit eigener Frist und eigener verantwortlicher Person. Mit dem Pfeil links klappst du die
Pendenzen ein und aus. Darfst du den Termin selbst nicht sehen, heisst der Kopf nur «Gemeinsamer
Termin», ohne Titel und Datum. Eine einzelne Pendenz eines Termins bleibt eine normale Zeile.

## Mehrere Verantwortliche {#verantwortliche}

Eine Pendenz kann eine oder mehrere verantwortliche Personen haben. Alle Verantwortlichen sehen
die Pendenz als ihre eigene, bekommen die [Erinnerungen](#erinnerungen) und werden bei einer
[Busse](#busse) je einzeln gebüsst.

## Wer sieht welche Pendenzen? {#sichtbarkeit}

Welche Pendenzen du siehst, hängt davon ab, ob sie zu einem Protokoll gehören.

**Pendenzen ohne Protokoll** (frei erstellt, aus Aufgabenpaketen oder aus Abgaben) sieht ohne das
Recht «Alle Pendenzen sehen» nur, wer

- sie trägt (Haupt- oder Mitverantwortung),
- sie erstellt hat,
- bei automatisch erzeugten Pendenzen ohne Ersteller: Abgaben bzw. Aufgabenpakete verwalten darf.

**Pendenzen aus einem Protokoll** folgen dem Protokoll: Personen ohne das Recht «Entwürfe ansehen»
sehen sie erst, wenn das Protokoll abgeschlossen ist – auch die eigenen. Wer Entwürfe sehen darf,
sieht sie sofort. Mails dazu gehen ebenfalls erst beim Abschluss hinaus.

Die Regel gilt überall: Pendenzenliste, «Meine Pendenzen», Übersicht, Kalender-Abo/CalDAV,
Statistik, Dokumente und den [Claude-Zugriff](claude-zugriff.md). Wer eine Pendenz nicht sieht,
kann sie auch nicht ändern. In der Bussenliste bleiben Bussen sichtbar (die Kasse muss sie
einkassieren); Aufgabe und Verweis einer nicht sichtbaren Pendenz erscheinen dort als «—».

Das Recht «Alle Pendenzen sehen» steht unter [Rollen & Berechtigungen](rollen.md#berechtigungen).
Nach dem Update auf 1.14 hat es nur die Standardrolle Admin; weitere Rollen vergibst du gezielt
unter Einstellungen › Rollen.

Ohne das Recht «Sitzungen ansehen» zeigt «Meine Aufgaben» nur die eigenen Pendenzen ohne Protokoll
(auch aus Abgaben), mit einem Hinweis, dass Pendenzen aus Protokollen dieses Recht brauchen.

Weist du eine Pendenz jemandem zu, der sie mit seinen Rollen nicht sehen kann (oder erst nach dem
Abschluss des Protokolls), erscheint im Dialog eine Warnung. Speichern geht trotzdem. Wer Rollen
verwalten darf, sieht das fehlende Recht und einen Link zu den Rollen und zur Person; alle anderen
informieren am besten eine Person mit Rollenverwaltung. Dasselbe gilt für Verantwortliche von
Abgabe-Elementen ohne das Recht «Abgaben ansehen».

Im Pendenzen-Block eines Protokoll-Entwurfs steht statt einer Warnung je Zeile einmal unter der
Liste ein Satz wie «Lea Huber sieht 2 Pendenzen, sobald das Protokoll abgeschlossen ist.» Ein kleines
Uhr-Symbol im Personen-Chip markiert die Person; sein Tooltip sagt zusätzlich: «Dann steht sie auch
unter «Meine Aufgaben».» Wie der Block sonst aussieht, steht unter
[Protokolle](protokolle.md#sitzung).

## Sammelpendenz: jede Person erledigt einzeln {#sammelpendenz}

Weist du eine Pendenz mehreren Personen zu, wählst du:

- **Gemeinsam eine Pendenz**: wie bisher. Erledigt eine Person die Pendenz, ist sie für alle erledigt.
- **Jede Person einzeln**: es entsteht eine **Sammelpendenz** mit einer eigenen Pendenz je Person.
  Aufgabe, Fälligkeit, Tags, Notizen und Busse gelten für alle; den Status setzt jede Person selbst.

In der Übersicht zeigt die Sammelpendenz den Fortschritt, z. B. «3 von 8 erledigt», mit den
Personen zum Aufklappen. Unter dem Namen steht, welches Abgabefeld gemeint ist (Termin, Listeneintrag
oder Feldbezeichnung); Personen mit mehreren Feldern stehen beieinander. Im Dialog der Sammelpendenz siehst du die Personen
mit **Frist** und **Status** («Offen», «Überfällig», bei Abgaben «Abgegeben» oder «Erlassen»). Unter dem Namen steht das
Abgabefeld (heisst es wie die Pendenz, entfällt die Zeile) und bei Termin- oder Listen-Abgaben der Anlass mit Datum. Ist
noch niemand zugewiesen, führt **Personen wählen** zur Personenauswahl. Du kannst:

- **Person hinzufügen** (sie bekommt ihre eigene Pendenz) oder eine Person entfernen,
- **Offene abbrechen und abschliessen**, um die Sammelpendenz zu beenden; offene Einzelpendenzen
  werden abgebrochen,
- die Herkunft der Pendenz ablesen.
- mit dem Zusatzmodul [Pendenzen-Bussen](bussen.md) und dem Recht «Finanzen verwalten» die **Busse**
  für alle Personen festlegen (Kasten «Busse» rechts); sie wird in die Pendenz jeder Person
  übernommen. In der Einzelpendenz ist sie gesperrt.

Eine bestehende gemeinsame Pendenz wandelst du im Pendenz-Dialog mit **Umwandeln** in eine
Sammelpendenz um; der heutige Status gilt dann für alle. Zuerst ungespeicherte Änderungen
speichern. Pendenzen aus Abgaben und Aufgabenpaketen sowie Pendenzen mit bereits vorhandenen
Bussen lassen sich nicht umwandeln.

**Wer sieht wen?** Wer nur seine eigene Pendenz trägt, sieht von den anderen nur die Zahl – keine
Namen und keinen Status, auch nicht über Kalender-Abo/CalDAV, Exporte, Statistik oder den
Claude-Zugriff. Kalender, Exporte, Statistik und Bussen führen eine Zeile je Person; die
Sammelpendenz selbst zählt nicht doppelt.

**Notizen.** Die Notizen einer Sammelpendenz sind «Für alle Personen sichtbar» (Hinweis unter
«Notizen für alle»). Bei einer gemeinsamen Pendenz mehrerer Verantwortlicher ändert die Notizen nur,
wer Pendenzen bearbeiten darf. Wer nur das Recht «Eigene Pendenzen erledigen» hat, öffnet seine eigene
Pendenz im eingeschränkten Dialog und ändert dort Status und **eigene Notizen**; Aufgabe,
Fälligkeit, Personen und Dateien bleiben dem Bearbeitungsrecht vorbehalten. Der eingeschränkte
Dialog öffnet sich auch aus Board und Kalender; auf dem Smartphone hat der Dialog ein Notizfeld.

**Erinnern.** Wer Pendenzen bearbeiten darf, erinnert offene Personen von Hand: in der
Sammelpendenz mit **Erinnern** in der Zeile einer offenen Person oder alle auf einmal mit **Alle
Offenen erinnern** (neben den Filtern), bei einer gewöhnlichen Pendenz im Pendenz-Dialog mit **Erinnern** (siehe
[Erinnern im Pendenz-Dialog](#erinnern-dialog)). Die Person
bekommt eine kurze Nachricht mit festem Text, ohne eigene Notiz und ohne Betrag. Es gelten ihre
[Benachrichtigungs-Einstellungen](benachrichtigungen.md#kategorien) («Erinnerungen an Aufgaben»). Je
Pendenz und Person geht höchstens eine Erinnerung pro Tag (24 Stunden) hinaus, je Organisation
höchstens 200 pro Tag; sonst nennt hocX, ab wann es wieder möglich ist. Erledigte Personen, die eigene
Person und Pendenzen aus einem Protokoll-Entwurf werden nicht erinnert. In der Personentabelle steht
danach z. B. «erinnert 12.12.2026 · Anna Muster».

## Erinnern im Pendenz-Dialog {#erinnern-dialog}

Im Pendenz-Dialog steht **Erinnern** im Feld «Fällig» neben dem Stand der Frist («Überfällig seit 46
Tagen», «in 5 Tagen»). Der Knopf öffnet **Erinnerung senden**:

- Die verantwortlichen Personen mit Häkchen. Neben dem Namen steht, wie die Erinnerung sie erreicht
  («E-Mail, App», nach ihren Benachrichtigungs-Einstellungen). Erhält jemand keine Erinnerungen,
  steht dort «Erhält keine Erinnerungen (eigene Einstellungen)» und die Person lässt sich nicht
  wählen. Dich selbst («(du)») erinnerst du nie. Angezeigt wird nur der Kanal, nie die Adresse.
- Unter **Diese Nachricht geht raus** steht der feste Text, z. B. «Erinnerung: «Hütte reservieren»
  war am 30.10.2026 fällig. Bitte erledigen oder melden.»
- **An 1 Person senden** schickt die Erinnerung an die gewählten Personen; danach meldet hocX z. B.
  «Erinnerung an Lukas Weber gesendet.».

Unter dem Knopf steht die letzte Erinnerung: «Erinnert heute 20:51 · Lukas Weber» bzw. «Zuletzt
erinnert am 05.11.2026». Sind alle Personen in den letzten 24 Stunden schon erinnert, heisst der
Knopf «Heute erinnert» und ist gesperrt; darunter steht z. B. «Heute 14:10 von dir erinnert · morgen
ab 14:10 wieder möglich». Bei einer erledigten Pendenz steht «Erledigt am …», Erinnern gibt es dann
nicht. Es gelten dieselben Regeln wie oben (fester Text, einmal pro Person und Tag, Grenze der
Organisation).

**Frist je Person.** In einer Sammelpendenz ohne Abgabe gibst du einer offenen Person über das
Aktionen-Menü mit **Frist ändern** eine **Eigene Frist** (nur ein Datum). Die Tabelle zeigt sie mit
«eigene Frist». Ändert sich später die gemeinsame Frist, bleibt die eigene bestehen; **Gemeinsame
Frist verwenden** setzt die Person zurück. Die eigene Frist ändert nur jemand anderes (oder wer Finanzen verwaltet). Busse und Erinnerungen richten sich nach der Frist der
Person. Eine Bussen-Aktion je Person gibt es nicht; die Busse legst du weiterhin für alle fest.

**Übernahme ins nächste Protokoll.** Offene Pendenzen, die ins nächste Protokoll übernommen werden,
behalten bei einer Sammelpendenz alle Personen samt Status und eigener Frist. Beim Anlegen eines Protokolls aus der
Vorlage übernimmt hocX nur Pendenzen, die du sehen darfst; sonst steht am Block ein neutraler Hinweis.

**Als Abgabe einsammeln.** Eine Sammelpendenz lässt sich **Als Abgabe einsammeln**: ein Abgabefeld
je Person, standardmässig nur intern (die Person lädt die Datei in ihrer Pendenz hoch), auf Wunsch
mit «Auch über einen Link, ohne Anmeldung – nur wer den Link bekommt». Bereits Erledigte bleiben
erledigt, eine neu hinzugefügte Person bekommt ihr eigenes Abgabefeld. Mehr in der
[Abgabebox](abgabebox.md#sammelpendenz-abgabe).

**Fristen bei einer Abgabe.** Kommt eine Sammelpendenz aus einer Abgabe (Termin- oder Listen-Abgabe
oder eingesammelt), hat jede Person die Frist ihres Abgabefelds – die Fristen können also
verschieden sein. Eine Sammelpendenz aus einer Termin- oder Listen-Abgabe steht in der Gruppe
«Schliesst mit Abgabe»; unter «Mit Abgabe» zeigt sie die früheste Frist der noch offenen Personen,
z. B. «Nächste Frist 23.01. · 1 überfällig», rot bzw. orange, wenn eine Frist verpasst ist oder bald
kommt. Eine **eingesammelte** Sammelpendenz mit gemeinsamer Frist steht dagegen nach Datum
einsortiert (z. B. unter «Später»), solange jede offene Person eine Frist hat; massgebend ist die
früheste offene Frist. Weicht die Frist einer Person ab, steht sie daneben, z. B. «31.01. · in 7
Wochen · Rahel bis 28.02.». Personen, deren Frist verpasst ist oder in den nächsten 14 Tagen kommt,
stehen bei einer Termin- oder Listen-Abgabe zusätzlich einzeln in «Überfällig» bzw. «Nächste 14
Tage» (Aufgabe, Person, Frist, «Aus Sammelpendenz «…» · erledigt sich mit der Datei»), ohne
Abhak-Feld – sie erledigen sich mit der Datei; ein Klick öffnet die Sammelpendenz. Das gilt auch auf
dem Smartphone. Aufgeklappt zeigt jede Person ihren Status («Offen», «In Arbeit», «Erledigt»,
«Abgebrochen»), «eingereicht …» bzw. «erledigt …», ihre Frist («Frist …», bald fällig mit «in …
Tagen») bzw. «seit … überfällig» und, wenn eine Busse läuft, «Busse läuft». Einzeln sieht diese Zeilen nur, wer die Sammelpendenz sieht; wer nur seine eigene
Pendenz trägt, sieht wie bisher nur diese.

**Anlass, «öffnet am» und laufende Busse je Person.** Bei einer Termin- oder Listen-Abgabe kennt jede
Person zusätzlich ihren Anlass (Termin mit Datum bzw. Listeneintrag) und, solange ihr Abgabefeld noch
nicht offen ist, das Datum «öffnet am». Läuft für eine Person eine Busse, ist das vermerkt («Busse
läuft»); der Betrag erscheint nur mit Kassen- oder Berichtsrecht. Ist der Bussen-Schalter der
Organisation aus, gibt es keinen Hinweis auf Bussen.

**Dialog der Sammelpendenz.** Oben stehen drei Kennzahlen: **Erledigt** (z. B. «1 von 9»),
**Überfällig** (mit «am längsten seit … Tagen») und **Nächste Frist** (Person und «in … Tagen»). Die
Personen filterst du nach Alle, Offen, **Überfällig**, **Öffnet später** (Abgabefeld noch nicht offen)
und Erledigt. Die Tabelle zeigt je Person **Anlass** (nur bei Termin- und Listen-Abgaben), Status,
**Frist** («seit … überfällig», «in … Tagen», «erledigt …» bzw. «eingereicht …») und mit Kassen- oder
Berichtsrecht die Spalte **Busse** («läuft · CHF …»); ohne dieses Recht steht beim Status nur
«Busse läuft». Das Menü **Aktionen für …** je Person bietet **Pendenz öffnen**, bei einer Abgabe
**Abgabefeld öffnen** und bei einer von Hand erfassten Sammelpendenz **… entfernen**.

Läuft eine Abgabe, zeigt der Kasten «Abgabe «…» läuft» die Zahl der Abgabefelder und **In Abgaben
öffnen**. Bei einer Sammelpendenz aus einer Termin- oder Listen-Abgabe gibt es kein «Offene
abbrechen und abschliessen»; Abgabefelder schliesst du in den Abgaben. «Fällig» heisst dort «Je
Person · Frist des Abgabefelds».

Mit dem Zusatzmodul [Pendenzen-Bussen](bussen.md) fasst eine Zeile die Busse in Klartext zusammen,
z. B. «Busse: Regel «Verspätet» (automatisch) · 2 laufen · 0 eingefroren». Mit Kassenrecht schaltet
**Busse bei verpasster Frist** zwischen automatisch nach Regeln und keiner Busse um (gilt nach
«Speichern»); Regel, fixer Betrag und Tarife stellst du wie bisher im Kasten «Busse» darunter ein.

**Die eigene Pendenz einer Sammelpendenz.** Öffnest du deine eigene Pendenz, steht oben
«Teil der Sammelpendenz» mit dem Fortschritt, z. B. «3 von 8 erledigt», und dem Hinweis «Wer sonst
dabei ist, siehst du nicht – nur die Zahl.». Rechts steht **Deine Frist** mit «in … Tagen» bzw.
«in … Wochen». Mit dem Zusatzmodul [Pendenzen-Bussen](bussen.md) zeigt der Kasten **Busse**, was
anfällt, z. B. «CHF 10.00, falls die Datei nach dem 31.01. fehlt» (bei einer Abgabe) bzw. «…, falls
die Pendenz nach dem 31.01. noch offen ist»; läuft die Busse schon, steht «Läuft · …». Ist das
Bussen-System ausgeschaltet, fehlt der Kasten. Mit **Als erledigt markieren** setzt du den Status
und speicherst in einem Schritt; eine Pendenz aus einer Abgabe erledigt sich dagegen mit der
hochgeladenen Datei.

**Auf dem Smartphone.** Eine Sammelpendenz klappst du in der Liste mit dem Pfeil links auf: zuerst
erscheinen fünf Personen mit Status, Frist und «Busse läuft», mit **Alle N Personen** die übrigen.
Ein Tipp auf eine Person öffnet ihre Pendenz. Die eigene Pendenz zeigt im Blatt «Teil einer
Sammelpendenz», den Fortschritt mit «Nur die Zahl – keine Namen.», **Deine Frist** und die Busse.

## Abgabe-Pendenzen {#abgabe-pendenzen}

Eine Abgabe in der [Abgabebox](abgabebox.md) kann für die verantwortlichen Personen
Pendenzen anlegen. Diese **Abgabe-Pendenzen** werden automatisch erledigt, sobald die passende
Einreichung eingegangen ist («Wird automatisch durch die Abgabe geschlossen»). Ihren Status
kannst du nicht von Hand ändern. Wird eine Abgabe-Pendenz durch eine Einreichung erledigt,
bekommen alle Verantwortlichen eine Mail.

## Erinnerungen {#erinnerungen}

hocX schickt zu offenen Pendenzen E-Mails (siehe [Benachrichtigungen](benachrichtigungen.md)):

- **Neu verantwortlich**: Bei Pendenzen ohne Protokoll (auch aus Aufgabenpaketen und der
  Abgabebox) beim Erstellen bzw. wenn jemand neu verantwortlich wird. Bei Pendenzen aus einem
  Protokoll erst, wenn das Protokoll **abgeschlossen** wird – dann alle offenen auf einmal.
- **Fällig in 3 Tagen**: drei Tage vor der Fälligkeit.
- **Überfällig**: am Tag nach der Fälligkeit.

Die Erinnerungen laufen einmal täglich ab 07:00 Uhr und kommen je Pendenz, Person und
Fälligkeit nur einmal. Wer sich selbst eine Pendenz gibt, bekommt dafür keine Mail. Erledigte
und abgebrochene Pendenzen lösen keine Erinnerung mehr aus.

## Notizen und Dateien

Ein Klick auf eine Pendenz in der Liste öffnet das Bearbeiten-Popup. Dort gibt es:

- **Notizen**: freier Text mit demselben Editor wie im Protokoll (fett, kursiv, Aufzählungen,
  nummerierte Listen). Markdown wird direkt formatiert angezeigt.
- **Dateien**: über das Suchfeld lassen sich bereits hochgeladene Dateien (Dateien- und
  Fotos-Seite) mit der Pendenz verknüpfen. Ein Klick auf eine Datei öffnet sie, das ✕ entfernt
  nur die Verknüpfung, nicht die Datei.

Änderungen werden mit «Speichern» übernommen. **Escape** bricht ab und verwirft die
ungespeicherten Änderungen. Notizen und Dateien sind nur in diesem Popup sichtbar, nicht in der
Liste, der Übersicht, im Protokoll oder in Exporten.

## Busse {#busse}

Mit dem Zusatzmodul [Pendenzen-Bussen](bussen.md) kostet eine zu spät erledigte Pendenz eine
Busse. Solange die Pendenz überfällig ist, läuft die Busse; beim Erledigen wird sie je Person
eingefroren und bleibt danach bestehen – auch wenn die Pendenz wieder geöffnet, verschoben oder
gelöscht wird (siehe [Wann eine Busse eingefroren wird](bussen.md#einfrieren)). Wer eine Busse
wieder entfernen darf, steht unter [Storno](bussen.md#storno).

Bei einer Sammelpendenz gilt die Busse-Einstellung der Sammelpendenz für alle Personen, auch für
Personen, die später dazukommen (z. B. ein neuer Termin einer Abgabe). Gebüsst wird jede Person nach
ihrer eigenen Frist und höchstens einmal.

Im Pendenz-Popup zeigt der Kasten **Busse** den aktuellen Stand. Wer «Finanzen verwalten» hat,
kann dort die Busse [von Hand festlegen](bussen.md#von-hand). Dieser Kasten speichert separat mit
**Übernehmen**, unabhängig vom Speichern der Pendenz.

## Häufige Fragen {#faq}

**Warum sehe ich eine Pendenz nicht?**
Pendenzen ohne Protokoll siehst du nur, wenn du sie trägst, erstellt hast oder das Recht «Alle
Pendenzen sehen» hast (siehe [Wer sieht welche Pendenzen?](#sichtbarkeit)). Pendenzen aus einem
Protokoll siehst du ohne «Entwürfe ansehen» erst nach dem Abschluss.

**Warum sehe ich bei einer Sammelpendenz nur eine Zahl?**
Wer nur seine eigene Pendenz trägt, sieht von den anderen nur die Anzahl, keine Namen.

**Warum kann ich eine Pendenz nicht umwandeln?**
Pendenzen aus Abgaben oder Aufgabenpaketen, solche mit vorhandenen Bussen und Pendenzen, die schon
zu einer Sammelpendenz gehören, lassen sich nicht umwandeln.

**Warum kann ich die Notizen nicht ändern?**
Bei gemeinsamen Pendenzen mehrerer Verantwortlicher ändert sie nur, wer Pendenzen bearbeiten darf.
Mit «Eigene Pendenzen erledigen» änderst du Status und eigene Notizen deiner eigenen Pendenz.
