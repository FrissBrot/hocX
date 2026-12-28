# Listen

Unter *Ablage → Listen* pflegt die Organisation frei aufgebaute Tabellen mit bis zu 20 Spalten,
z. B. eine Vorstandsliste (Funktion, Person), eine Funktionsliste oder ein Inventar. Die Seite steht
allen offen, die Protokolle bearbeiten dürfen.

## Liste anlegen {#anlegen}

*+ Neue Liste* → *Leere Liste* öffnet den Dialog (gibt es noch keine Liste, steht der Knopf
*+ Neue Liste* direkt auf der Seite): links Name, optional eine Beschreibung und die Spalten, rechts
eine Vorschau, wie die Liste in einem Tabellenblock aussieht, und die Einstellungen.

- **Spalten**: Titel eintippen und rechts daneben den Datentyp wählen. Das Menü zeigt zu jedem
  Typ ein Symbol und eine kurze Erklärung. Über *⋯* lässt sich eine Spalte nach oben oder unten
  verschieben oder entfernen; mit der Tastatur geht das auch mit Alt+Pfeil im Titelfeld.
- **Einstellungen**: *Aktiv* legt eine Liste still, ohne sie zu löschen.
  *Quelle der Gruppenstatistik* siehe [unten](#gruppen-statistik).
- **Erweitert: Rollen der Spalten** (eingeklappt): welche Spalte einen Eintrag benennt
  (*Bezeichnung*) und welche die zuständigen Personen enthält (*Verantwortliche*). Standard ist
  *Automatisch*: hocX nimmt die erste passende Spalte. Ändern muss man das nur, wenn hocX die
  falsche Spalte nimmt.

## Liste aus Datei anlegen {#aus-datei}

*+ Neue Liste* → *Aus Datei (CSV/Excel)* (ohne Listen direkt auf der Seite) legt aus einer
CSV-Datei (UTF-8 oder «CSV (Trennzeichen-getrennt)» aus Excel) oder einer Excel-Datei (.xlsx,
höchstens 5 MB, höchstens 2000 Zeilen) eine neue Liste an. Die erste Zeile enthält die
Spaltennamen. Das Recht dazu ist dasselbe wie für *Leere Liste*.

1. **Datei wählen.** Jede Spalte der Datei erscheint unter *Spalten* mit einem Vorschlag:
   - *Ein Teilnehmer* bzw. *Mehrere Teilnehmer*, wenn jeder Wert der Spalte genau einer Person
     entspricht (gesucht wie beim [Import](#import); nur mit dem Recht, Personen zu sehen). Ist
     auch nur ein Wert mehrdeutig oder unbekannt, schlägt hocX *Freier Text* vor.
   - *Ein Termin*, wenn jeder Wert im Format «TT.MM.JJJJ – Titel» genau einem Termin entspricht.
   - *Datum*, wenn jeder Wert ein Datum ist (TT.MM.JJJJ, T.M.JJ, JJJJ-MM-TT oder ein Excel-Datum).
   - *Zahl*, wenn jeder Wert eine Zahl ist (`12`, `12.5`, `12,5`, `1’234.50`). Werte mit führender
     Null (Postleitzahl, Telefon, Mitgliedernummer) und Spalten wie «PLZ», «Telefon» oder «Nr.»
     bleiben Text.
   - *Ja/Nein*, wenn jeder Wert Ja oder Nein ist (ja/nein, yes/no, oui/non, sì/no, x).
   - *Auswahl*, wenn die Spalte nur wenige verschiedene Werte hat (höchstens 12, bei mindestens
     6 gefüllten Zeilen); die Werte werden die Optionen.
   - sonst *Freier Text*.
2. Je Spalte lassen sich **Name** und **Typ** ändern und mit *Übernehmen* Spalten weglassen.
   Eine Liste hat höchstens 20 Spalten; leere Spalten und Spalten über 20 sind zuerst abgewählt.
3. **Name der Liste** – vorgeschlagen aus dem Dateinamen.
4. Die **Vorschau** zeigt jede Zeile wie beim Import: mehrdeutige oder nicht gefundene Personen
   und Termine lassen sich wählen, und mit dem Recht, Personen zu verwalten, gibt es *Nicht
   gefundene Personen anlegen*. Werte, die nicht zum gewählten Typ passen, bleiben leer und lassen
   sich als *Fehlerzeilen* herunterladen (siehe [Importieren](#fehlerzeilen)).
5. *Liste mit … Einträgen anlegen* legt die Liste an und füllt sie in einem Schritt. Scheitert
   dabei etwas, entsteht keine Liste – die Datei kann korrigiert und erneut gewählt werden.

Die Rollen *Bezeichnung* und *Verantwortliche* setzt hocX wie beim Anlegen automatisch; beides
lässt sich danach unter *Bearbeiten* ändern.

### Aus «Dateien» übernehmen {#aus-dateien}

Eine Excel- oder CSV-Datei, die schon unter [Dateien](dateien.md) liegt, muss nicht neu hochgeladen werden:
im Datei-Detail führt *In hocX übernehmen* zu *Neue Liste aus Datei* mit dieser Datei. hocX liest sie mit
deinen Rechten (wie beim Öffnen), in derselben abgeschotteten Umgebung und ohne KI. Auch ältere Formate
(.xls, .ods) gehen: hocX wandelt sie beim Hochladen in eine Tabelle um; bei älteren Dateien erscheint
einmal *wird umgewandelt …*, die Vorschau folgt dann von selbst.

- **Die Datei bleibt, wie sie ist.** Sie bekommt den Tag *In hocX übernommen* und unter
  *Verknüpfungen* die Liste. Die Liste zeigt neben ihrem Namen *Übernommen aus …*. Nach der Übernahme
  gilt die Liste; die Datei ist eine Momentaufnahme, nichts wird zurück in die Datei geschrieben.
- **Tabellenblatt** und **Kopfzeile ist Zeile**: Hat die Datei mehrere Blätter, wählst du eines (je
  Übernahme ein Blatt). Titel oder Stand-Angaben über der Tabelle überspringt hocX und schlägt die
  Kopfzeile vor; mit *Vorschlag Zeile … verwenden* kommst du zum Vorschlag zurück.
- **Das wird nicht übernommen**: hocX nennt Formeln (übernommen wird der berechnete Wert; Formeln ohne
  gespeichertes Ergebnis bleiben leer), verbundene Zellen (der Wert steht nur in der ersten Zeile),
  Prozent- und Währungsformate (als Zahl). Formatierung, Farben, Kommentare und Diagramme bleiben in der
  Datei.
- **Ziel:** Sieht die Tabelle wie eine Terminliste aus (Datum und Titel), schlägt hocX *Als Termine
  übernehmen* vor (der [Termin-Import](termine.md) mit derselben Datei). Bei Vorname/Nachname verweist
  hocX auf den Import unter *Mitglieder*, bei Buchhaltungsdaten auf *Finanzen*.
- **Schon übernommen:** Wurde die Datei schon in eine Liste übernommen, steht das oben mit *Einträge
  ergänzen* (der [Import](#import) in diese Liste) – oder du legst darunter eine weitere Liste an.
- **Einstufung:** Eine Liste aus einer vertraulichen Datei wird selbst vertraulich. In eine tiefer
  eingestufte Liste lassen sich Einträge aus einer vertraulichen Datei nicht ergänzen; *Fehlerzeilen*
  gibt es für vertrauliche Dateien nicht als Download.

Unter *Dateien* erscheint an einer Tabelle, die noch nicht übernommen ist, der Hinweis *Als
hocX-Liste übernehmen?*; *Nicht mehr anzeigen* stellt ihn für dich ab.

### Importe rückgängig machen {#import-rueckgaengig}

Jeder Import in eine Liste (neue Liste aus Datei, *Importieren*, über den Assistenten) wird als Import
festgehalten. Im Aktionsmenü der Liste zeigt *Importe* die letzten Importe mit Herkunft (bei einer Datei
aus *Dateien* mit ihrem Namen). Innerhalb von 30 Tagen macht *Rückgängig* einen Import rückgängig:
gelöscht werden nur angelegte Einträge, die seither nicht geändert und nicht verknüpft wurden (z. B. als
Verantwortliche in einem Protokoll). Über die Schlüsselspalte aktualisierte Einträge und neu angelegte
Personen bleiben; die Rückfrage nennt beides vorher.

## Datentypen {#datentypen}

Jede Spalte hat einen Datentyp. Das Menü zeigt sie in zwei Gruppen:

| Gruppe | Datentyp | Inhalt |
|---|---|---|
| Inhalt | **Freier Text** | freier Text, z. B. «Kassier» oder «Zelt 3» |
| Inhalt | **Zahl** | eine Zahl, z. B. Betrag oder Gewicht; mit *Nachkommastellen* und *Einheit* (z. B. «kg» oder «CHF») |
| Inhalt | **Datum** | ein Kalenderdatum im Format TT.MM.JJJJ |
| Inhalt | **Auswahl** | eine Option aus einer festen Liste, z. B. die Stufe |
| Inhalt | **Ja/Nein** | ein Häkchen; nicht angehakt gilt als Nein |
| Verknüpfung | **Ein Teilnehmer** | eine Person aus den Mitgliedern |
| Verknüpfung | **Mehrere Teilnehmer** | mehrere Personen aus den Mitgliedern |
| Verknüpfung | **Ein Termin** | ein Verweis auf einen Termin |

Zahlen und Daten stehen immer im Schweizer Format: `1’234.50` und `14.12.2026`. Eine Zahl lässt
sich mit Punkt oder Komma eingeben (`1234,5`, `1’234.50`, `1 234,50`); gespeichert wird beim
Verlassen des Felds oder mit Enter. Ungültiges (z. B. «12 kg» oder eine Telefonnummer mit
führender Null) markiert das Feld und wird nicht gespeichert. Die Einheit steht neben dem Feld.

Personen- und Termin-Spalten bleiben mit dem Mitglied bzw. Termin verbunden: eine
Namensänderung erscheint automatisch. Zeilen, in denen eine Person oder ein Termin noch fehlt,
zählt der Filter *… unbesetzt*.

### Spalte umwandeln {#umwandeln}

Wechselt eine Spalte von *Freier Text* zu *Zahl*, *Datum*, *Auswahl* oder *Ja/Nein* (oder von
einem dieser Typen zurück zu Text), wandelt hocX die bisherigen Werte um, statt sie zu leeren:

1. Im Dialog *Bearbeiten* den neuen Datentyp wählen. Unter der Spalte erscheint die Vorschau
   *Umwandeln in …*: wie viele Werte passen, wie viele nicht passen, wie viele Einträge leer sind,
   dazu Beispiele «vorher → nachher» und die Werte, die nicht passen. Bei *Auswahl* entstehen die
   Optionen aus den vorhandenen Werten (höchstens 50 verschiedene).
2. Beim Speichern fragt hocX nach: *Abbrechen* lässt alles, wie es ist; *Umwandeln und Unpassende
   leeren* wandelt um und leert nur die Werte, die nicht passen (passen alle: *Umwandeln*).

Zahlen mit führender Null (Postleitzahl, Telefon, Mitgliedernummer) passen nie zu *Zahl*.
Bestimmt die Spalte Mitglieder eines [Lesekreises](#lesekreise), ist das Umwandeln gesperrt.

Bestehende Text-Spalten bleiben Text, auch wenn sie nur Zahlen oder Daten enthalten. Der Dialog
zeigt dann nur den Hinweis *Diese Spalte sieht nach Zahlen aus – umwandeln?* bzw. *… nach Daten
aus …* mit dem Knopf *In Zahl umwandeln* bzw. *In Datum umwandeln*; geändert wird erst beim
Speichern.

Andere Wechsel (zum Beispiel zu oder von *Ein Teilnehmer* oder *Ein Termin*) leeren die bisherigen
Werte dieser Spalte, weil sie zum neuen Typ nicht passen. Der Dialog weist darauf hin und bietet
*Rückgängig* an; vor dem Speichern fragt hocX noch einmal nach.

### Optionen einer Auswahl {#optionen}

Unter der Spalte stehen ihre *Optionen*: *Option hinzufügen*, den Namen direkt ändern (die
Einträge zeigen sofort den neuen Namen) und mit den Pfeilen oder Alt+Pfeil im Namensfeld die
Reihenfolge ändern. Die Reihenfolge gilt auch für das Sortieren. Zwei Optionen dürfen nicht gleich
heissen; eine Liste hat höchstens 50 Optionen je Spalte.

Wird eine Option entfernt, die in Einträgen noch gewählt ist, zeigt der Dialog unter
*Entfernte Optionen, die noch gewählt sind* die Anzahl und fragt, was mit diesen Werten geschieht:
*Werte leeren* oder *Auf «…» umhängen* (auf eine andere, schon gespeicherte Option). Mit
*Rückgängig* kommt die Option zurück. Bei einem Pflichtfeld lassen sich die Werte nur umhängen.
Unbenutzte Optionen fallen beim Speichern still weg.

### Pflichtfelder {#pflicht}

Der Schalter *Pflichtfeld* unter einer Spalte (nicht bei Ja/Nein) verlangt für **neue** Einträge
einen Wert: eine neue Zeile wird erst gespeichert, wenn alle Pflichtfelder ausgefüllt sind (die
Tabelle nennt die fehlenden Felder), und ein gefüllter Pflichtwert lässt sich nicht mehr leeren.
Bestehende Einträge ohne Wert bleiben erhalten und änderbar; die Zelle ist markiert (*fehlt*), und
der Filter *… unvollständig* zeigt nur diese Einträge. Pflichtspalten tragen im Spaltenkopf
ein Sternchen.

### Summen, Sortieren und Filtern {#summen}

- **Summe:** Hat eine Liste Zahl-Spalten, zeigt die Fusszeile *Summe (… Einträge)* je Zahl-Spalte
  über die gerade sichtbaren Einträge (also auch nach Suche und Filter), in den Nachkommastellen
  und der Einheit der Spalte.
- **Sortieren:** Ein Klick auf einen Spaltenkopf sortiert aufsteigend, ein zweiter absteigend, ein
  dritter stellt die eigene Reihenfolge wieder her. Zahlen werden nach Wert sortiert, Daten nach
  Kalender, Auswahl in der Reihenfolge der Optionen, Ja vor Nein; leere Werte stehen immer am Ende.
- **Filtern:** Hat die Liste Auswahl- oder Ja/Nein-Spalten, filtert das Feld *Alle Einträge*
  nach einer Option bzw. nach Ja oder Nein. Die Suche findet auch Zahlen, Daten und Optionen in
  ihrer angezeigten Form.

Auf dem Smartphone gelten dieselben Regeln: *Speichern* bleibt gesperrt, solange ein
Pflichtfeld leer oder eine Zahl ungültig ist, und unter der Liste steht die Summe je Zahl-Spalte.

## In Vorlagen verknüpfen {#verknuepfen}

Eine Liste kann in Vorlagen auf zwei Arten eingebunden werden:

- **Ganze Liste gekoppelt** (Tabellenblock, Quelle *Globale Liste*): die komplette Liste
  erscheint live im Protokoll. Änderungen an der Liste wirken sich sofort aus. Wie sie erscheint,
  stellt der Block ein (siehe [Darstellung im Protokoll](#darstellung)).
- **Einzelne Zeile aus Liste**: eine Tabellenzeile in einer Vorlage wird fest mit einem
  Listeneintrag verknüpft. Pro Spalte lässt sich wählen, ob sie «fix» ist (übernimmt den Wert
  aus der Liste, mit optionalem Alias-Text) oder «variabel» (im Protokoll frei editierbar).

In beiden Fällen bleibt die Verknüpfung **live**, solange das Protokoll nicht abgeschlossen ist.
Ein abgeschlossenes Protokoll behält den Stand vom Abschluss.

## Darstellung im Protokoll {#darstellung}

Ein Tabellenblock mit einer Liste zeigt sie im Protokoll und im PDF auf eine von zwei Arten:

- **Zuordnung**: pro Eintrag, wer zuständig ist, mit «x von y besetzt» und offenen Einträgen.
  Gibt es nur, wenn die Liste eine Personen-Spalte hat; die Spalten dafür kommen aus den Rollen
  der Liste.
- **Tabelle**: alle Spalten nebeneinander, so wie in der Liste.

Standard ist automatisch: Listen mit Personen-Spalte erscheinen als Zuordnung, alle anderen (z. B.
ein Inventar) als Tabelle. Bei Listen mit Personen-Spalte wählt der kleine Umschalter
*Tabelle | Zuordnung* im Block die andere Darstellung. *Offene hervorheben* (standardmässig an)
markiert Einträge ohne Person bzw. leere Zellen. Sichtbare Spalten, Sortierung, Gruppierung und
Filter stehen eingeklappt unter *Weitere Anzeigeoptionen*; mit einer Gruppierung zeigt der Block
im Protokoll immer die Tabelle.

Filter und Summen nach Datentyp:

- *Nur Zeilen zeigen, deren Spalte …* filtert Text, Zahl, Datum, Personen und Termine über *… diesen
  Text enthält* (auf dem angezeigten Wert, z. B. «1’234»). Bei einer Auswahl-Spalte heisst das Feld
  *… diese Option hat*, bei einer Ja/Nein-Spalte *… diesen Wert hat* (Ja oder Nein). Der Filter merkt
  sich die Option selbst: Umbenennen ändert nichts.
- *Summe anzeigen* (nur bei Listen mit Zahl-Spalten) zeigt im Protokoll und im PDF eine Summenzeile je
  Zahl-Spalte über die angezeigten Einträge.

## Quelle für Abgaben und Aufgabenpakete {#abgaben}

Eine Liste kann Quelle einer [Abgabe](abgabebox.md#quelle) sein: Jede Zeile bekommt ein eigenes
Abgabefeld, die Person aus der Personenspalte wird verantwortlich. Neue, geänderte und gelöschte
Zeilen führen die Abgabe-Todos sofort nach.

## Historische Ansicht {#historisch}

Oben rechts lässt sich statt der aktuellen Liste der Stand eines früheren Zyklus anzeigen. Gibt
es für diesen Zyklus einen gespeicherten Stand, zeigt hocX ihn schreibgeschützt; nach einer
Rückfrage lässt er sich trotzdem korrigieren. Fehlt ein gespeicherter Stand, kann hocX ihn aus den
damaligen Protokollen **rekonstruieren**: die Vorschau zeigt die gefundenen Zeilen, gespeichert
wird erst nach der Bestätigung.

## Exportieren {#export}

Über das Aktionsmenü der Liste → *Exportieren* entsteht ein Dokument mit dem Inhalt der Liste,
gestaltet mit den Vorlagen aus dem [Document Studio](dokumente.md). Die Komponente «Liste» kennt
dieselben Filter (*Filter: Option*, *Filter: Ja/Nein*) und *Summe anzeigen*.

Im **CSV- und Excel-Export** behalten die Datentypen ihre Form: Zahlen als echte Zahl (CSV ohne
Tausendertrenner, z. B. `1234.50`; Excel als Zahlzelle mit den Nachkommastellen der Spalte), Datum als
Datum (CSV `TT.MM.JJJJ`, Excel als Datumszelle), Ja/Nein als «Ja»/«Nein» in der Sprache des Dokuments
und Auswahl als Text der Option. Zellen, die Excel als Formel lesen würde, bleiben wie bisher
geschützt.

## Importieren (CSV/Excel) {#import}

Über das Aktionsmenü der Liste → *Importieren (CSV/Excel)* lassen sich Einträge aus einer
CSV-Datei (UTF-8 oder «CSV (Trennzeichen-getrennt)» aus Excel) oder einer Excel-Datei (.xlsx,
höchstens 5 MB) übernehmen. Die erste Zeile enthält die Spaltennamen.

1. **Beispiel anzeigen** zeigt das aktuelle Format dieser Liste: je Spalte Feldtyp, erlaubte Werte
   und Pflicht, dazu zwei Beispielzeilen aus den bestehenden Einträgen (oder Platzhalter).
   *Beispieldatei herunterladen (Excel)* bzw. *(CSV)* liefert eine Datei mit den Spaltennamen der
   Liste und diesen Beispielzeilen.
2. **Datei wählen**: hocX ordnet die Spalten der Datei über ihre Namen den Spalten der Liste zu
   (Gross-/Kleinschreibung und Akzente egal). Unter *Spalten zuordnen* lässt sich jede Zuordnung
   ändern oder auf *– nicht zuordnen –* setzen.
3. Die **Vorschau** zeigt jede Zeile so, wie sie übernommen wird:
   - *Freier Text* bleibt, wie er ist. Ein Datum, das Excel als Datum gespeichert hat, erscheint als
     TT.MM.JJJJ.
   - *Personen* werden über «Vorname Nachname», «Nachname Vorname», «Nachname, Vorname», den
     Anzeigenamen (Spitzname), den Vornamen allein oder – mit dem Recht, Kontaktdaten zu sehen – die
     E-Mail gesucht. Mehrere Personen in einer Zelle trennt ein Komma, Semikolon oder Zeilenumbruch.
     Gibt es mehrere Treffer, steht *Mehrdeutig – bitte wählen*; bei *Nicht gefunden* lässt sich
     eine Person von Hand wählen. Personen ordnet nur zu, wer Personen sehen darf.
   - *Termine* werden über «TT.MM.JJJJ – Titel», nur das Datum oder nur den Titel gesucht.
   - *Zahl*: `12`, `12.5`, `12,5`, `1’234.50` oder eine Excel-Zahl; *Datum*: TT.MM.JJJJ,
     JJJJ-MM-TT oder ein Excel-Datum; *Ja/Nein*: ja/nein, yes/no, oui/non, sì/no oder x;
     *Auswahl*: der Text einer Option. Unbekannte Werte einer Auswahl werden als *Neue Option*
     angelegt (bis 50 Optionen).
   - Werte ohne Zuordnung bleiben leer; die Zusammenfassung zählt sie.
4. Optionen:
   - **Bestehende Einträge aktualisieren** mit einer *Schlüsselspalte* (Text, eine Person oder ein
     Termin): steht der Wert schon in der Liste, ändert die Zeile diesen Eintrag, sonst wird sie
     angehängt. Leere Zellen lassen den bisherigen Wert stehen.
   - **Nicht gefundene Personen anlegen** (nur mit dem Recht, Personen zu verwalten): Namen ohne
     Treffer werden als Person ohne Login angelegt, E-Mail-Adressen nie.
5. *Zeilen importieren* übernimmt die ganze Datei auf einmal; leere Zeilen werden übersprungen.

### Fehlerzeilen {#fehlerzeilen}

- Eine Zelle, die nicht zum Typ der Spalte passt (zum Beispiel «viel» in einer Zahl-Spalte), bleibt
  leer; die Vorschau zeigt den Grund (*Keine Zahl – bleibt leer*) und zählt sie.
- Fehlt einer neuen Zeile ein Wert in einem [Pflichtfeld](#pflicht), wird die Zeile ausgelassen
  (*Ausgelassen*). Alle anderen Zeilen werden importiert.
- *Fehlerzeilen: CSV* bzw. *Excel* in der Zusammenfassung lädt diese Zeilen herunter: Zeilennummer,
  alle Zellen der Datei unverändert und eine Spalte *Grund*. Die Datei lässt sich korrigieren und
  erneut importieren. Werte, die wie Formeln beginnen (`=`, `+`, `-`, `@`), werden geschützt
  ausgegeben.

**Export → bearbeiten → Import:** Der CSV- oder Excel-Export der Liste (Exportieren, ohne Passwort)
hat dasselbe Format und lässt sich nach dem Bearbeiten ohne Umbenennen wieder importieren – mit
*Bestehende Einträge aktualisieren* ohne doppelte Einträge. Eine Excel-Datei mit Passwort muss vor
dem Import ohne Passwort gespeichert werden.

## Gruppen für die Statistik {#gruppen-statistik}

Mit dem Schalter *Quelle der Gruppenstatistik* im Listenformular wird eine Liste zur Quelle der
Gruppen in der [Statistik](statistik.md#gruppen). Ihre Einträge (Text in einer der Spalten)
gelten dann als Gruppennamen; gezählt werden Termine, deren Tag einem Eintrag entspricht. Der Name
der Liste spielt keine Rolle mehr.

## Im Profil zeigen {#profil}

Im Listenformular steht unter **Profil** der Schalter **Im Profil zeigen** (ab Werk aus). Ist er an,
sehen alle Mitglieder auf der Personenseite unter [Funktionen und Zuweisungen](mitglieder.md#funktionen),
welchem Eintrag eine Person zugewiesen ist – nur die Bezeichnung, keine anderen Spalten.

- Die Liste braucht eine Textspalte als Bezeichnung und eine Personenspalte.
- **Bezeichnung im Profil**: Text vor dem Eintrag, z. B. «Kommission» für die Liste «Kommissionen»;
  leer = Listenname.
- **Zählt fürs Profil**: Bei mehreren Personenspalten die gewünschten ankreuzen. Ohne Wahl zählt die
  Spalte mit der Rolle «Verantwortliche». Zählen mehrere, steht der Spaltentitel in Klammern hinter dem
  Eintrag («Finanzen (Leitung)»).
- **Gültig seit**: Eine Datumsspalte, deren Datum als Beginn der Zuweisung gilt. So lässt sich
  rückdatieren («Kassier seit 01.01.2025»). Ohne Datum zählt der Tag der Änderung.
- Beim Einschalten gelten die schon eingetragenen Personen als «seit unbekannt».
- Ausschalten blendet die Liste im Profil aus; der Verlauf bleibt erhalten. Löschen der Liste löscht
  auch ihren Verlauf.

Die [Funktions-Liste](mitglieder.md#funktions-liste) erscheint immer im Profil.

## Nachfolge und Verlauf {#nachfolge-verlauf}

Bei einer Liste mit **Im Profil zeigen** stehen je Eintrag zwei Aktionen bereit (Recht «Sitzungen
bearbeiten»):

- **Nachfolge**: eine Person übergibt per Datum an eine andere. hocX trägt die neue Person im Eintrag
  ein und nimmt die bisherige heraus – über den normalen Weg, damit Lesekreise mitlaufen. Im Verlauf
  endet die bisherige Zuweisung am Vortag des Wechsels, die neue beginnt am Wechseldatum – so
  überschneiden sich die beiden Besetzungen nicht. Der Dialog zeigt dazu eine Vorschau («… endet
  am …, … beginnt am …»). Der Wechsel kann frühestens einen Tag nach dem Beginn der bisherigen
  Besetzung liegen. Steuert die Liste Lesekreise, verlangt die Nachfolge wie jede Änderung einen
  zweiten Faktor.
- **Verlauf**: zeigt alle bisherigen und laufenden Besetzungen dieses Eintrags mit Zeitraum. Von Hand
  nachgetragene Zeilen lassen sich hier löschen.

Datum korrigieren und frühere Funktionen nachtragen geht auf der Personenseite unter
[Funktionen und Zuweisungen](mitglieder.md#funktionen-verlauf).

## Klassifizierung {#klassifizierung}

Jede Liste hat eine Stufe: **Intern** (Standard) oder **Vertraulich**. Beim Anlegen stellst du sie im
Bereich **Klassifizierung** mit dem Schalter **Vertraulich** ein, bei einer bestehenden Liste über
**Stufe ändern**. Vertrauliche Listen tragen in der Übersicht und in der Auswahl «Liste anzeigen» im
Protokoll das Kennzeichen **Vertraulich**.

Eine vertrauliche Liste:

- sehen nur Personen, deren Rolle «Vertraulich» sieht und die mit dem zweiten Faktor angemeldet sind.
  Allen anderen fehlt sie ganz: in den Listen, im Profil, im Block «Personen anzeigen», in der Suche,
  im Document Studio, in der Statistik und in der historischen Ansicht.
- erreichen der KI-Assistent, der Claude-Connector und die Abgabebox nie. Der KI-Assistent liest sie
  nur in einer Frage, für die du vertrauliche Inhalte ausdrücklich bestätigt hast.
- lässt sich nicht als Quelle für **Verantwortliche**, für Abgaben, für Matrix-Spalten und für
  **Kreise aus Gruppenliste** wählen (sonst wären ihre Einträge über diese Wege sichtbar). Sie hat
  darum keine Spalte «Verantwortliche». Ein Lesekreis aus einer Personenspalte bleibt möglich.
- macht ein Protokoll **vertraulich**, sobald es einen Block aus der Liste enthält (Liste anzeigen,
  Zeile aus Liste oder «Personen anzeigen» mit Spalte, Gruppe oder Quelle aus der Liste) – schon im
  offenen Protokoll, ohne Ausnahme.
- macht ein Dokument aus dem Document Studio vertraulich, das die Liste enthält.

**Hochstufen** dürfen alle, die Listen bearbeiten. Dient die Liste noch als Quelle (Verantwortliche,
Abgabe, Matrix oder Kreis je Eintrag), lehnt hocX das ab und nennt die Verbindungen; zuerst diese
lösen. **Senken** darf nur, wer die Einstellungen verwaltet, mit Begründung und Bestätigung mit dem
zweiten Faktor. Jede Änderung wird protokolliert.

Bestehende Listen blieben beim Update auf diese Version **Intern**. Listen mit Spalten, deren Titel
auf heikle Angaben deutet (z. B. Telefon, Adresse, Geburtsdatum, Gesundheit, Allergie), tragen in der
Übersicht den Hinweis **Prüfen, ob vertraulich**. Ob die Liste vertraulich sein soll, entscheidest du.

## Listen, die Lesekreise steuern {#lesekreise}

Eine Liste kann bestimmen, wer Protokolle lesen darf: Unter **Zugriff → Lesekreise** lässt sich ein
Lesekreis an eine Personenspalte binden (**Mitglieder aus Liste**), oder **Kreise aus Gruppenliste**
macht aus jedem Eintrag einen eigenen Lesekreis (Details: [Lesekreise aus Listen](rollen.md#lesekreise-aus-listen)).

Eine solche Liste trägt oben das Kennzeichen **Steuert Lesekreise: …** mit den Namen der Lesekreise;
wer «Lesekreise verwalten» hat, sieht daneben den Link **Lesekreise verwalten**. Beim Bearbeiten der
Liste erinnert ein Hinweis daran, dass Änderungen ändern, wer Protokolle lesen darf.

- Einträge einer solchen Liste ändern, Spalten anpassen oder importieren geht nur in einer Sitzung
  mit zweitem Faktor; ist die letzte Bestätigung zu lange her, fragt hocX erneut nach (**Liste
  ändern, die Lesekreise steuert**).
- Eine Änderung, die dich selbst in einen Lesekreis brächte oder vielen Personen auf einmal Zugang
  gäbe, lehnt hocX ab, ausser du hast «Lesekreise verwalten».
- Die Liste und die Spalten, aus denen Lesekreise ihre Mitglieder beziehen, lassen sich nicht
  löschen. Zuerst die Bindung in der Lesekreis-Verwaltung lösen.

## Löschen {#loeschen}

Eine Liste lässt sich nur löschen, solange kein Baustein und kein Protokoll mehr auf sie
verweist. Die [Funktions-Liste](mitglieder.md#funktions-liste) lässt sich nie löschen. Sonst nennt hocX die betroffenen Bausteine und Protokolle. Dort die Verknüpfung
entfernen oder die Liste stattdessen auf *inaktiv* stellen. Inaktive Listen bleiben mit allen
Einträgen erhalten.
