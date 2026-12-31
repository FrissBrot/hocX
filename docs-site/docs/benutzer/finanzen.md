# Finanzen & Bussen

Unter **Finanzen** führt deine Organisation seine Kasse: ein oder mehrere **Konten** (z. B. «Kasse»,
«Bank»), darauf die **Buchungen** (Einnahmen und Ausgaben) mit laufendem Saldo. Unter
**Bussen** stehen die Präsenz-Bussen (zu spät, unentschuldigt abwesend) und – falls gebucht –
die Pendenzen-Bussen (Pendenz zu spät erledigt). Einkassierte Bussen landen automatisch als
Buchung auf dem Konto, das im Bussentarif hinterlegt ist.

Im Hintergrund führt hocX ein **Hauptbuch**: jede Buchung steht dort als Soll und Haben zwischen dem
Geldkonto (z. B. Kasse) und ihrer [Kategorie](#kategorien), Beträge genau auf den Rappen. Du
erfasst weiterhin einfach Einnahmen und Ausgaben; das Hauptbuch ist die Grundlage für den
Jahresabschluss und die spätere Buchhaltung.

!!! info "Was hocX nicht abbildet"
    Mitgliederbeiträge, Rechnungen und offene Forderungen gibt es in hocX nicht. Erfasse
    eingegangene Beiträge als gewöhnliche Einnahme (Kategorie «Mitgliederbeiträge»).

!!! info "Berechtigungen"
    Konten und Buchungen ansehen braucht «Kassenbuch ansehen» (Standardrollen: alle). Buchen,
    Konten anlegen und Bussen bearbeiten braucht «Finanzen verwalten» (Admin, Kassier). Die
    Bussen **aller** Mitglieder sieht nur, wer «Personenbezogene Daten aller» hat (Admin,
    Schreiber, Kassier) – alle anderen sehen nur ihre eigenen Bussen, auch in Exporten und im
    Dashboard. Siehe [Rollen & Berechtigungen](rollen.md).

## Konten {#konten}

- **Konto anlegen**: In *Finanzen* auf **Konto anlegen** (bzw. **+** neben «Konten»). Der Name
  ist Pflicht, die Beschreibung ist optional und lässt sich jederzeit wieder leeren.
- **Währung**: Standard ist die Währung der Organisation (für Konten und Bussen), festgelegt unter
  *Einstellungen › Finanzen* ([Einstellungen](einstellungen.md#finanzen)). Ein Konto kann beim
  Anlegen eine **andere Währung** bekommen, z. B. «EUR» für eine Lagerkasse im Ausland
  (**Fremdwährungskonto**). Ändern lässt sich die Währung eines Kontos nur, solange es keine
  Buchungen hat. Sie ist nur eine Beschriftung (z. B. «CHF», «EUR» oder «Fr.»): hocX rechnet nicht
  um. Fremdwährungskonten laufen in der [Auswertung](#geschaeftsjahr) separat. **Bussen** laufen
  immer über ein Konto in der Organisationswährung: Fremdwährungskonten stehen beim Bussentarif, bei
  Pendenzen-Regeln und beim Erfassen einer Busse nicht zur Wahl.
- **Konto löschen** geht nur, solange es keine Buchungen und keine Bussen hat. So geht keine
  Finanzhistorie verloren. Ein Konto mit Buchungen benennst du stattdessen um.

## Einnahmen und Ausgaben erfassen {#buchungen}

1. Konto links auswählen und **Buchung hinzufügen** klicken.
2. Oben **Einnahme** oder **Ausgabe** wählen, Betrag (immer positiv eingeben, höchstens 2 Nachkommastellen und höchstens 1 000 000), Beschreibung und
   Datum eintragen. **Heute** setzt das heutige Datum. Wähle eine **Kategorie**; ohne Auswahl
   zählt die Buchung zu «Übrige Einnahmen» bzw. «Übrige Ausgaben».
   Beträge mit mehr als 2 Nachkommastellen, Text oder über 1 000 000 lehnt hocX mit einer Meldung ab,
   statt still zu runden. Das gilt auch für Transaktionen im Protokoll, manuelle Bussen und Ausgaben.
3. **Hinzufügen** – die Buchung erscheint in der Liste, der Saldo wird neu berechnet.

Ändern und löschen geht über den Stift bzw. den Papierkorb in der Zeile – ausser bei
[gesperrten Buchungen](#buchungen-korrigieren).

## Buchung einem Termin zuordnen {#termin}

Im Feld **Termin** ordnest du eine Buchung beim Erfassen oder Bearbeiten einem Termin zu, zum
Beispiel einem Lager oder einem Fest. Die Auswahl sucht im Titel und zeigt nur Termine, die du
unter **Termine** sehen darfst. **Ohne Termin** löst die Zuordnung wieder. In der Liste steht der
Termin unter der Beschreibung; ein Klick darauf öffnet die [Abrechnung](#abrechnung-je-termin).
Siehst du einen Termin nicht, steht dort «Termin nicht sichtbar» – die Zuordnung bleibt beim
Bearbeiten erhalten.

Das Feld **Termin** gibt es auch am Smartphone beim Erfassen und Bearbeiten einer Buchung und in
der Erfassungszeile des Blocks «Transaktionen» im Protokoll. Dort ist der Termin vorbelegt, zu
dem das Protokoll gehört – sofern du ihn sehen darfst; du kannst ihn ändern oder **Ohne Termin**
wählen.

Über der Buchungsliste filtert **Termin** das Konto auf die Buchungen eines Termins. Die Summen
zeigen dann Einnahmen, Ausgaben und den **Saldo** dieses Termins; eine neue Buchung übernimmt
den gewählten Termin. Wird ein Termin gelöscht, bleiben seine Buchungen ohne Termin erhalten.
Ein [Storno](#storno) gehört zum selben Termin wie die stornierte Buchung. Wie alle Änderungen
geht die Zuordnung nur bei Buchungen, die nicht [gesperrt](#buchungen-korrigieren) sind.

## Abrechnung je Termin {#abrechnung-je-termin}

Die Abrechnung eines Termins öffnest du in der Kasse über **Abrechnung öffnen** (bei gesetztem
Filter «Termin») oder über den Termin in einer Buchungszeile, unter **Termine** im Termin-Dialog
über **Abrechnung**. Sie zeigt Einnahmen, Ausgaben und Saldo – bei Konten in anderen Währungen je
Währung, ohne Umrechnung – und darunter je Konto alle Buchungen des Termins mit Datum,
Beschreibung, Kategorie und Betrag. **Exportieren** öffnet das Document Studio mit den Buchungen
dieses Termins (PDF, CSV oder Excel; CSV und Excel wie jeder Tabellenexport standardmässig mit
Passwort).

Sehen und exportieren darf die Abrechnung, wer die Kasse sehen darf und den Termin sieht. Am
Smartphone ist sie nur lesend; die Kasse zeigt dort den Termin bei jeder Buchung.

## Belege {#belege}

An jede Buchung kannst du **Belege** hängen: eine oder mehrere Dateien, zum Beispiel die Quittung
als PDF oder als Foto (JPEG, PNG, WebP, GIF oder HEIC vom Smartphone, je höchstens 20 MB).

- **Beleg zuerst:** **Aus Beleg erfassen** neben **Buchung hinzufügen** öffnet die Dateiauswahl.
  Danach öffnet sich eine neue Buchung (vorbelegt als Ausgabe, mit dem Dateinamen als
  Beschreibung); Betrag, Datum, Kategorie und **Termin** ergänzt du wie gewohnt. Die Belege werden
  beim **Hinzufügen** hochgeladen.
- **Felder aus Beleg übernehmen:** Beim Erfassen aus einem Beleg-Foto oder -PDF liest hocX Betrag,
  Datum und Lieferant/Text **lokal auf dem Server** aus und trägt sie als Vorschlag ins Formular ein
  (keine externe KI, nichts verlässt den Server, nichts wird gespeichert). Die Werte sind nur ein
  Vorschlag: Du prüfst und korrigierst sie, rechnen und buchen tut hocX. Wird ein Feld nicht sicher
  erkannt, bleibt es leer – lieber nichts als ein falscher Wert. Schon ausgefüllte Felder werden
  nicht überschrieben.
- **Beim Erfassen oder Bearbeiten:** Unter «Belege» wählst du mit **Beleg hinzufügen** Dateien
  aus; am Smartphone oder Tablet fotografierst du die Quittung direkt mit **Foto aufnehmen**. An
  einer neuen Buchung werden die Belege beim Speichern hochgeladen, an einer bestehenden sofort.
- **In der Liste:** Das Belegsymbol in der Zeile zeigt die Anzahl Belege und öffnet sie. Ein Klick
  auf den Dateinamen öffnet die Vorschau, das Pfeilsymbol lädt die Datei herunter, der Papierkorb
  löscht sie (mit Rückfrage, endgültig).

Jede Datei durchläuft dieselbe Prüfung wie alle Uploads (Dateityp anhand des Inhalts,
Grösse, Virenprüfung, Speicherplatz der Organisation). Solange die Virenprüfung läuft, steht beim
Beleg «Virenprüfung läuft» und er lässt sich noch nicht öffnen. Aus Fotos entfernt hocX die
Standortdaten.

**Abrechnung je Termin:** Die Spalte «Belege» zeigt die Belege jeder Buchung. **Belege als ZIP**
lädt alle Belege des Termins in einer ZIP-Datei herunter, dazu ein Verzeichnis `belege.csv`
(Datum, Konto, Text, Betrag, Datei). Die ZIP-Datei ist mit einem Passwort verschlüsselt, das du
beim Herunterladen festlegst (mindestens 12 Zeichen); öffnen lässt sie sich mit 7-Zip, Keka oder
WinRAR. Vertrauliche Belege (siehe «Stufe eines Belegs») stehen nur in der ZIP-Datei, wenn du
sie selbst sehen darfst.

**Stufe eines Belegs:** Jeder Beleg ist zuerst «intern», wie die Buchung. Mit «Finanzen
verwalten» klickst du in der Belegliste auf das Stufen-Zeichen eines Belegs und wählst
**vertraulich**, zum Beispiel für eine Quittung mit Personendaten. Vertrauliche Belege zeigt hocX in
der Liste mit einem Zeichen; Vorschau, Download, Belegzähler und ZIP-Export zeigen sie nur
Personen, deren Rolle die Stufe «vertraulich» erlaubt und die mit zweitem Faktor angemeldet sind.
Alle anderen sehen den Beleg nicht, auch nicht als Zahl. Hochstufen darfst du höchstens bis zur
eigenen Stufe; **herabstufen** geht nur mit zweitem Faktor, erneuter Bestätigung und einer
Begründung. Jede Änderung steht im Protokoll der Organisation. Auch an gesperrten Buchungen lässt
sich die Stufe ändern.

**Gesperrte Buchungen:** An einer Buchung in einem abgeschlossenen Geschäftsjahr, einem
[Storno](#storno), einer stornierten Buchung oder einer Buchung eines abgeschlossenen Protokolls
kannst du Belege ergänzen, aber nicht löschen.

!!! info "Wer Belege sieht"
    Belege sieht, wer die Kasse sehen darf («Kassenbuch ansehen»); hochladen und löschen braucht
    «Finanzen verwalten». Belege erscheinen nicht unter **Dateien** oder **Fotos**, nicht in
    Freigabelinks und nicht in der Claude-Verbindung. Jeder Beleg ist zunächst «intern» und
    lässt sich auf «vertraulich» setzen; die Claude-Verbindung sieht Belege nie. Wird eine Buchung gelöscht, löscht hocX auch ihre
    Belege. Im Datenexport der Organisation stehen die Belege im Ordner «Belege» (mit Dateien) und
    in der Kassenliste als Dateinamen.

## Laufender und provisorischer Saldo {#provisorischer-saldo}

- **Saldo**: Summe aller Buchungen des Kontos. In der Liste zeigt jede Zeile den Saldo nach
  dieser Buchung (immer über die ganze Kontogeschichte, auch wenn du nach Jahr filterst).
- **Provisorisch**: Summe der noch **offenen** Bussen (Präsenz- und Pendenzen-Bussen), die auf
  dieses Konto gebucht werden, sobald sie einkassiert sind. Dieser Betrag ist noch nicht in der
  Kasse und deshalb nicht im Saldo enthalten.

## Jahressicht und Kassenbericht {#jahresabschluss}

Über die Jahresauswahl über der Buchungsliste zeigst du nur die Buchungen eines
[Geschäftsjahres](#geschaeftsjahr) (solange es noch keine Geschäftsjahre gibt: eines Kalenderjahres). Darüber
stehen Anfangssaldo, Einnahmen, Ausgaben und Endsaldo des Jahres – das ist die Grundlage für die
Jahresrechnung. **Exportieren** öffnet das Document Studio mit der Vorlage für Finanzen
(Kassenbericht als PDF, CSV oder Excel) für dieses Konto und Jahr.

## Kategorien {#kategorien}

Unter *Kasse › Jahre* stehen die Kategorien. Neue Organisationen starten mit einer Vorlage
(Mitgliederbeiträge, Spenden, Anlässe, Bussen, Material, Verwaltung, Gebühren, Übrige). **Vorlage
«Jugendorganisation» ergänzen** fügt Lager, J+S-Beiträge, Verpflegung, Transport, Miete und
Sponsoring hinzu. Eigene Kategorien legst du mit **Neue Kategorie** an; die Nummer (z. B. 410) ist
optional und dient später der Buchhaltung.

- **Bussen** buchen automatisch auf die Kategorie «Bussen».
- **Umbenennen** wirkt nur ab dem offenen Geschäftsjahr: abgeschlossene Jahre zeigen Namen und
  Nummern so, wie sie beim Abschluss waren.
- **Umbuchung zwischen Konten** (z. B. Bargeld auf die Bank) erfasst du als Ausgabe im einen und
  Einnahme im anderen Konto, beide mit der Kategorie «Umbuchung zwischen Konten».
- Eine Kategorie mit Buchungen lässt sich nicht löschen, nur **archivieren**: sie bleibt an den
  alten Buchungen, erscheint aber nicht mehr in der Auswahl.

## Geschäftsjahr abschliessen {#geschaeftsjahr}

Das **Geschäftsjahr** folgt dem Hauptzyklus der Organisation ([Jahreszyklen](zyklen.md#stichtag)),
ohne Hauptzyklus dem Kalenderjahr. Unter *Kasse › Jahre* siehst du alle Geschäftsjahre mit Status
und zu jedem Jahr die **Auswertung**: Einnahmen und Ausgaben je Kategorie, Ergebnis sowie Anfangs-
und Endbestand jedes Kontos.

- **Abschliessen** geht, sobald alle früheren Jahre abgeschlossen sind (Recht «Finanzen
  verwalten»), immer der Reihe nach. Danach lassen sich die Buchungen dieses Jahres nicht mehr
  ändern oder löschen – auch nicht durch das Wiedereröffnen einer Busse.
- **Vorzeitig abschliessen**: Du kannst ein Jahr schon vor seinem letzten Tag abschliessen, z. B.
  direkt nach der Generalversammlung. hocX fragt nach und nennt das Jahresende: bis dann ist
  danach alles gesperrt, auch Buchungen mit späterem Datum in diesem Jahr. Ein Storno landet dann
  im nächsten Geschäftsjahr. Wer doch noch etwas in diesem Zeitraum buchen muss, braucht das
  Wiedereröffnen (siehe unten).
- **Namen eingefroren**: beim Abschluss merkt sich hocX Namen und Nummern aller verwendeten
  Kategorien und Konten. Die Auswertung eines abgeschlossenen Jahres zeigt diese; Wiedereröffnen
  verwirft den Stand, der nächste Abschluss merkt ihn sich neu.
- **Andere Währungen**: Fremdwährungskonten zählen nicht zu den Summen in der Organisationswährung.
  Die Auswertung zeigt sie darunter in einem eigenen Abschnitt je Währung mit eigenen Summen.
- **«angenommen»**: Jahre, die hocX rückwirkend angelegt hat (z. B. für ältere Buchungen), nehmen
  den heutigen Stichtag an. Stimmt das nicht, korrigierst du Beginn und Ende über **Zeitraum
  anpassen**, solange das Jahr offen ist; das Vor- und Folgejahr passen sich an. Buchungen dürfen
  dabei nicht ausserhalb aller Geschäftsjahre fallen.
- **Wiedereröffnen** geht nur mit dem Recht «Abgeschlossene Daten ändern» (Standard: nur Admin),
  immer für das zuletzt abgeschlossene Jahr und mit **Begründung**. Die Begründung steht beim Jahr
  und im Verlauf der Organisation.
- Ändert die Organisation den **Stichtag** ihres Hauptzyklus, bleibt das laufende Geschäftsjahr wie
  es ist. Das nächste beginnt danach und endet am neuen Stichtag (kürzeres Übergangsjahr).

## Storno statt Löschen {#storno}

Eine Buchung in einem abgeschlossenen Geschäftsjahr (oder eines abgeschlossenen Protokolls)
korrigierst du mit **Stornieren** (Pfeil-Symbol in der Zeile, auf dem Handy: Buchung antippen): hocX
bucht heute (bzw. am ersten Tag des nächsten offenen Jahres) eine Gegenbuchung
mit umgekehrtem Betrag und derselben Kategorie und verweist auf das Original. Eine **Begründung**
ist Pflicht. Das Original bleibt unverändert und ist als «storniert» markiert; ein Storno lässt
sich weder ändern noch nochmals stornieren. Solange sein Jahr offen ist, macht **Löschen** des
Stornos es rückgängig. Im offenen Jahr kannst du Buchungen weiterhin direkt ändern oder löschen.

## Warum eine Buchung gesperrt ist {#buchungen-korrigieren}

Ein Schloss in der Zeile bedeutet: diese Buchung lässt sich nicht direkt ändern oder löschen.
Fahre mit der Maus darüber (oder tippe darauf), um den Grund zu sehen:

- **Gehört zu einer Busse** bzw. **Pendenzen-Busse**: Die Buchung ist beim Einkassieren
  entstanden. Willst du sie rückgängig machen, öffne unter *Bussen* die Busse wieder
  («Wiedereröffnen»). Dabei verschwindet auch die Buchung, Busse und Kasse bleiben stimmig.
  Geht das nicht mehr (Protokoll oder Geschäftsjahr abgeschlossen), hilft
  [Zurückerstatten](#bussen-zurueckerstatten).
- **Gehört zu einem abgeschlossenen Protokoll**: Abgeschlossene Protokolle sind eingefroren.
  Korrigiere einen Fehler mit einem [Storno](#storno).
- **Geschäftsjahr abgeschlossen**: Korrektur nur per [Storno](#storno).
- **Storniert** bzw. **Storno**: die Buchung ist schon korrigiert bzw. selbst die Gegenbuchung.
- **Zahlung einer Rechnung** bzw. **Zahlung einer Lieferantenrechnung**: Die Buchung ist beim Erfassen einer Zahlung
  entstanden (von Hand oder im Bankabgleich). Mache die Zahlung im Bankabgleich bzw. in der Rechnung rückgängig, dann
  bleiben Rechnung und Kasse stimmig.

## Bussen einkassieren, löschen, wiedereröffnen {#bussen-einkassieren}

Eine Busse durchläuft diese Stationen:

1. **Offen** – erfasst im Protokoll (Präsenz) oder automatisch bei einer verspäteten Pendenz.
   Offene Präsenz-Bussen werden ins nächste Protokoll mitgeführt, bis sie erledigt sind.
2. **Kassiert** – mit **Einkassieren** entsteht eine Buchung auf dem Bussenkonto. Datum ist der
   heutige Tag nach Schweizer Zeit.
3. **Wiedereröffnet** – solange das Protokoll, in dem kassiert wurde, offen ist, lässt sich das
   Einkassieren zurücknehmen; die Buchung wird dabei entfernt.
4. **Gelöscht** – im offenen Ursprungsprotokoll verschwindet eine Busse ganz. Später braucht das
   Löschen eine **Begründung**; die Busse bleibt dann durchgestrichen mit Begründung sichtbar
   und lässt sich wiederherstellen.
5. **Zurückerstattet** – siehe unten.

### Busse zurückerstatten {#bussen-zurueckerstatten}

Hat jemand eine Busse bezahlt, die nicht hätte sein sollen (oder doppelt), wählst du in *Kasse ›
Bussen* bei der kassierten Busse **Zurückerstatten** (auf dem Handy: Busse antippen) und gibst eine **Begründung** an. Dafür
brauchst du die Rechte «Bussen verwalten» und «Finanzen verwalten». hocX bucht den Betrag im
offenen Geschäftsjahr auf die Kategorie «Bussen» zurück und verweist auf die ursprüngliche
Buchung – auch wenn diese in einem abgeschlossenen Jahr liegt (die bleibt unverändert). Die Busse
steht danach auf «Zurückerstattet», zählt in den Statistiken nicht mehr als bezahlt und lässt sich
weder wiedereröffnen noch ein zweites Mal zurückerstatten.

## Bussen ein- und ausschalten {#bussen-schalter}

Bussen sind ein eigenes Modul («Bussen») und lassen sich unter **Einstellungen › Finanzen** ganz
ausschalten ([Bussen ein- und ausschalten](einstellungen.md#bussen)). Ausgeschaltet zeigt hocX
unter Finanzen nur Konten und Buchungen; die Bussen bleiben gespeichert, und einkassierte Bussen
bleiben als Einnahme in der Kasse.

## Bussentarif {#bussentarif}

Unter *Bussen → Einstellungen* legst du fest, auf welches Konto Bussen gebucht werden und wie
hoch die Beträge für «zu spät» und «unentschuldigt abwesend» sind. Einzelne Personen können
einen eigenen Tarif haben (z. B. 0 für Ehrenmitglieder).

## Pendenzen-Bussen {#pendenzen-bussen}

Mit dem Zusatzmodul «Pendenzen-Bussen» entsteht automatisch eine Busse, wenn eine Pendenz mit
Bussenregel zu spät erledigt wird. Die Regeln und Tarife pflegst du unter *Bussen →
Einstellungen*. Pendenzen-Bussen erscheinen in derselben Bussenliste und zählen ebenfalls zum
provisorischen Saldo.

## Nach einem Abo-Wechsel {#nur-lesen}

Ist das Modul Finanzen nicht mehr im Abo, bleiben alle Konten, Buchungen und Bussen erhalten und
lesbar («nur lesen»). Buchen, Einkassieren und Ändern sind dann gesperrt; hocX zeigt dazu einen
Hinweis oben auf der Seite.

## Häufige Fragen {#faq}

**Warum ist eine Buchung gesperrt?**
Siehe [Warum eine Buchung gesperrt ist](#buchungen-korrigieren): Sie gehört zu einer Busse, einem
abgeschlossenen Protokoll oder einem abgeschlossenen Geschäftsjahr. Korrigiert wird per
[Storno](#storno).

**Was bedeutet «Journalbuchung Nr. n» im Kassenbuch?**
Mit eingeschalteter Buchhaltung kannst du im Journal freie Buchungen mit mehreren Soll- und
Haben-Zeilen erfassen. Betrifft eine Zeile die Kasse oder die Bank, erscheint sie zusätzlich im
Kassenbuch – dort nur zum Lesen, mit der Nummer der Journalbuchung. Geändert oder storniert wird eine
solche Buchung nur im Journal. (Die Journal-Seite kommt mit der Buchhaltungs-Oberfläche.)

**Warum wird mein Betrag abgelehnt?**
Erlaubt sind höchstens 2 Nachkommastellen und höchstens 1 000 000. Text ist kein Betrag.

**Warum wähle ich ein Konto für eine Busse nicht?**
Bussen laufen nur über Konten in der Organisationswährung; Fremdwährungskonten stehen nicht zur Wahl.

## Buchhaltung einschalten {#buchhaltung-einschalten}

Für Organisationen, die eine Bilanz und eine Erfolgsrechnung brauchen, zum Beispiel für die Revision. Unter **Einstellungen › Finanzen › Buchhaltung** schaltest du die doppelte Buchhaltung ein. Der zweistufige Dialog fragt zuerst nach einem Kontenrahmen (Jugendorganisation oder Organisation allgemein) und danach nach den Kontonummern für deine Geldkonten aus dem Kassenbuch. Danach erscheinen unter **Kasse** die Reiter **Kontenplan**, **Journal** und **Berichte**. Das Kassenbuch bleibt unverändert; ausgeschaltet ändert sich nichts. Rechnungen werden mit Buchhaltung beim Ausstellen gebucht, nicht erst bei der Zahlung. Beim Einschalten bucht hocX offene Rechnungen aus der Kassenbuch-Zeit automatisch nach: Kundenrechnungen als **Debitoren**, Lieferantenrechnungen als **Kreditoren**, jeweils nur der noch offene Teil (was schon bezahlt ist, steht bereits als Ertrag bzw. Aufwand im Kassenbuch). Die Buchung heisst «Eröffnung Rechnung …» und trägt das Rechnungsdatum, solange dessen Geschäftsjahr noch offen ist. Liegt das Rechnungsdatum in einem abgeschlossenen Geschäftsjahr, trägt sie das Datum der Umstellung (bei Rechnungen, die erst später nachgebucht werden, den Tag der Nachbuchung bzw. das Datum der auslösenden Zahlung oder Gutschrift) – so fallen Ertrag, Aufwand und MWST nicht nachträglich in ein abgeschlossenes Jahr. Hast du unter **MWST abgerechnet bis** (siehe «Mehrwertsteuer») ein Datum festgehalten, gilt dasselbe für Rechnungen bis zu diesem Tag: Ihre Eröffnung trägt dann ebenfalls das Datum der Umstellung. Machst du danach eine Zahlung aus der Kassenbuch-Zeit rückgängig, wird die Rechnung wieder als offen gebucht («Wiedereröffnung Rechnung …»). Das Einschalten steht mit der Anzahl eröffneter Rechnungen im Audit-Log.

Im zweiten Schritt des Dialogs zeigt hocX eine **Vorschau der Eröffnungsbuchungen**: je offene Rechnung Datum, Beleg, Konto und Betrag im **Soll** und **Haben** – genau die Buchungen, die das Einschalten danach schreibt (hocX rechnet sie dafür zur Probe und verwirft das Ergebnis).

**Weitere Bücher umstellen:** Ist die Buchhaltung eingeschaltet, stellst du ein weiteres Buch, das als Kassenbuch geführt wird, unter **Einstellungen › Finanzen › Finanzbücher** im Menü des Buchs mit **Auf doppelte Buchhaltung umstellen** um. Der Dialog fragt nach dem Kontenrahmen und zeigt im Abschnitt **Eröffnungsbuchungen** dieselbe Vorschau; gibt es keine offenen Rechnungen, steht **Keine offenen Rechnungen**, eine widersprüchliche Rechnung meldet er als **Nicht eröffnet: [Nummer]** (sie lässt sich später von Hand eröffnen). **Umstellen** legt den Kontenplan an und eröffnet die offenen Rechnungen nach denselben Regeln. Bisherige Buchungen und abgeschlossene Jahre bleiben unverändert. Den Weg zurück beschreibt «Zurück zum Kassenbuch». Die Umstellung steht im Audit-Log.

### Zurück zum Kassenbuch {#zurueck-zum-kassenbuch}

Ein Buch mit doppelter Buchhaltung stellst du unter **Einstellungen › Finanzen › Finanzbücher** im Menü des Buchs mit **Auf Kassenbuch umstellen** zurück; beim Standard-Buch führt auch **Auf Kassenbuch umstellen** im Abschnitt **Buchhaltung** dorthin. Die Umstellung gilt immer ab dem **Beginn des laufenden Geschäftsjahrs**. Möglich ist sie nur, wenn alle früheren Geschäftsjahre abgeschlossen sind und das laufende Jahr noch keine Buchung der doppelten Buchhaltung enthält (nur Kassenbuch-Buchungen). Steht schon eine darin, ist der Wechsel erst auf ein späteres Jahr möglich: das Jahr abschliessen (auch vorzeitig) und zu Beginn des nächsten umstellen, bevor dort doppelt gebucht wird.

Die **Prüfliste** zeigt, was der Umstellung entgegensteht, und sperrt sie, bis alles erledigt ist: noch offene frühere Geschäftsjahre, offene Kundenrechnungen (Debitoren, inklusive Mahnungen), offene Mahngebühren, offene Lieferantenrechnungen (Kreditoren), offene Guthaben aus Überzahlungen und jedes Bilanzkonto mit einem Saldo ausser Geldkonten und Eigenkapital – etwa Abgrenzungen, Anlagen, MWST oder Darlehen. Offene Posten begleichst oder buchst du vorher aus, Salden gleichst du aus. Bestätigt wird mit dem Häkchen **Ich habe verstanden**.

**Nichts wird umgebucht.** Ab dem Stichtag führt das Buch ein einfaches Kassenbuch: Bilanz, Journal und Abgrenzungen entfallen für die kommenden Jahre, Rechnungen buchen erst die Zahlung. Abgeschlossene Jahre bleiben in ihrer Methode; Journal und Berichte der früheren Jahre bleiben lesbar, solange die Buchhaltung der Organisation eingeschaltet ist. Eine Journalbuchung ab dem Stichtag lehnt hocX ab, und Rechnungen sowie Lieferantenrechnungen aus der Zeit der doppelten Buchhaltung lassen sich danach nicht mehr ändern (Korrekturen als Buchung im Kassenbuch). Die Buchhaltung der Organisation lässt sich erst ausschalten, wenn kein Buch mehr doppelt geführt wird. Die Umstellung steht im Audit-Log.

## Kontenplan {#kontenplan}

Der Kontenplan (**Kasse › Kontenplan**) zeigt alle Konten der Buchhaltung nach Nummer, gegliedert in Gruppen (zum Beispiel 100 Aktiven, 300 Aufwand, 400 Ertrag). Jede Gruppe lässt sich auf- und zuklappen und zeigt ihre Summe. Mit «Konto hinzufügen» legst du ein Konto an (Nummer, Name, Art, Gruppe), mit «Gruppe hinzufügen» eine Gruppe, mit «Vorlage anwenden» ergänzt du einen fertigen Kontenrahmen. Die Kontonummer ist 1 bis 6 Ziffern lang und je Organisation eindeutig. Systemkonten (Debitoren, Kreditoren, Eigenkapital, Eröffnung, Umbuchung) kannst du nicht löschen; ein Konto mit Buchungen lässt sich nur archivieren. Im Kassenbuch wählst du weiter eine Kategorie – dafür musst du nichts ändern.

## Journal {#journal}

Das Journal (**Kasse › Journal**) listet alle Buchungen mit Nummer, Datum, Text, Soll- und Haben-Konto und Betrag. Sammelbuchungen mit mehr als zwei Zeilen kannst du aufklappen. Mit «Neue Buchung» öffnest du die Buchungsmaske: Jede Zeile hat ein Konto und einen Betrag auf der Soll- oder der Haben-Seite. **Soll** steht links (wohin das Geld fliesst), **Haben** rechts (woher es kommt). Die Summe Soll muss gleich der Summe Haben sein; erst dann lässt sich buchen. Vorlagen füllen häufige Buchungen vor, und du kannst Belege anhängen. Gebuchtes korrigierst du nur über einen **Storno mit Begründung** – Bearbeiten und Löschen gibt es nicht. In einem abgeschlossenen Geschäftsjahr sind alle Buchungen gesperrt.

## Abschreibungen {#abschreibungen}

Ist die doppelte Buchhaltung eingeschaltet, erscheint in der Kasse der Reiter **Abschreibungen**. Dort erfasst du **Anlagegüter**, die sich über mehrere Jahre abnutzen (zum Beispiel Zelte, Mobiliar oder ein Fahrzeug). Im Kassenbuch gibt es keine Abschreibung; der Reiter erscheint nur bei einem doppisch geführten Buch.

Mit «Neue Anlage» erfasst du die Bezeichnung, den **Anschaffungswert**, das **Anschaffungsdatum**, die **Nutzungsdauer in Jahren** sowie das **Anlagekonto** (ein Aktivkonto) und das **Abschreibungskonto** (ein Aufwandkonto). Für das **Anschaffungsjahr** wählst du «volle Jahresrate» oder «anteilig (pro rata temporis)»: anteilig schreibt im ersten Jahr nur die Monate ab dem Anschaffungsmonat ab und verschiebt den Rest in ein zusätzliches Schlussjahr.

hocX berechnet daraus den **linearen Abschreibungsplan**: Die jährliche Abschreibung ist der Anschaffungswert geteilt durch die Nutzungsdauer; der Rundungsrest fällt ins letzte Jahr, sodass der Restbuchwert genau auf null sinkt. Der Plan zeigt je Jahr die Abschreibung, den Restbuchwert und ob das Jahr schon gebucht ist.

Mit «Buchen» erfasst du die Abschreibung eines Jahres als Journalbuchung (**Soll Abschreibungsaufwand, Haben Anlagekonto**) auf den 31. Dezember des Jahres. «Alle fälligen buchen» holt alle vergangenen, noch offenen Jahre auf einmal nach. Jedes Jahr lässt sich nur **einmal** buchen; ein abgeschlossenes Geschäftsjahr ist gesperrt. Eine falsche Buchung korrigierst du mit **Stornieren** (Gegenbuchung mit Begründung) – danach ist das Jahr wieder buchbar. Solange für eine Anlage noch nicht abgeschrieben wurde, kannst du ihre Eckwerte ändern; danach sind Wert, Datum, Nutzungsdauer, Modus und Konten gesperrt, und du korrigierst nur noch über Storno.

## Berichte {#berichte}

Ist die doppelte Buchhaltung eingeschaltet, erscheint in der Kasse der Reiter **Berichte**. Oben wählst du **Geschäftsjahr** und **Stichtag**; darunter zeigen drei Kacheln die wichtigsten Kennzahlen: **Vermögen** (Total Aktiven am Stichtag), **Ergebnis** des Geschäftsjahres (mit Vorjahr) und **Liquidität** (alle Geldkonten zusammen). Alle Beträge rechnet hocX aus den Buchungen; sie sind dieselben wie in den Berichten darunter. Ist das gewählte Geschäftsjahr abgeschlossen, steht ein Hinweis **«Geschäftsjahr … ist abgeschlossen»** – Kontonamen und Beträge stehen dann so, wie sie beim Abschluss waren.

Die Berichte selbst haben vier Ansichten:

- **Bilanz.** Aktiven und Passiven zu einem Stichtag, mit Gruppen-Summen. Das Jahresergebnis und der Gewinn-/Verlustvortrag der Vorjahre stehen im Eigenkapital. Aktiven und Passiven stimmen immer überein; tun sie es ausnahmsweise nicht, zeigt hocX die Differenz als Hinweis.
- **Erfolgsrechnung.** Ertrag und Aufwand je Geschäftsjahr, mit Vorjahresspalte und Ergebnis.
- **Gruppen/Lager.** Die Konten einer Gruppe (zum Beispiel «Pfingstlager») mit ihrer Summe; so siehst du, was ein Lager gekostet und eingebracht hat.
- **Gesamtsicht** (ab dem zweiten Buch). Die Liquidität über alle Bücher und – über die doppelt geführten Bücher derselben Währung – eine konsolidierte Bilanz und eine konsolidierte Erfolgsrechnung (für die Erfolgsrechnung wählst du den Zeitraum mit **Von** und **Bis**). Diese Gesamtsicht ist ausdrücklich «konsolidiert, keine testierte Rechnung»; reine Kassenbücher stehen als Einnahmen-/Ausgaben-Summe daneben und werden nicht vermischt. Umbuchungen zwischen zwei konsolidierten Büchern (Innentransfers) heben sich dabei gegenseitig auf und schlagen sich nicht doppelt nieder; das eliminierte Volumen zeigt hocX in der konsolidierten Erfolgsrechnung als eigene Zeile **Innentransfers (herausgerechnet)** (das **?** daneben erklärt es). Die Kacheln **Ertrag**, **Aufwand** und **Ergebnis** nennen, über welche Bücher summiert wird; die Tabelle nennt je Buch die Methode und endet mit der Zeile **Total konsolidiert**. Mit **Vorjahr zeigen** kommt eine Spalte **Vorjahr** hinzu (gleicher Zeitraum ein Jahr früher). Gibt es im Zeitraum keine Buchungen, steht **Keine Buchungen im Zeitraum**.

Oben rechts stehen drei Aktionen:

- **Drucken / PDF** druckt den angezeigten Bericht oder speichert ihn als PDF (der Druck blendet die Navigation aus und zeigt nur Kennzahlen und Bericht).
- **Jahresrechnung erstellen** erzeugt die **Jahresrechnung** als PDF (Dokumentvorlage «Jahresrechnung» mit Titelblatt, Bilanz, Erfolgsrechnung und Unterschriftsfeld für die Revision). Vor dem Erstellen zeigt ein Dialog eine Seitenvorschau; bei einem abgeschlossenen Geschäftsjahr sind die Werte eingefroren.
- **Exportieren** öffnet einen Dialog mit zwei Formaten: **Excel** (Bilanz und Erfolgsrechnung je auf einem Blatt, nur Summen ohne Personennamen) und **CSV für Banana** (Kontenplan und Buchungen für **Banana Buchhaltung**). Der Banana-Export enthält Buchungstexte und ist darum vertraulich: hocX verschlüsselt die Datei mit einem Passwort, das du im Dialog vergibst.

Einen Kontenrahmen kannst du ausserdem aus einer CSV- oder Excel-Datei **importieren** (mit Vorschau und Eröffnungssaldo).

## Umbuchung zwischen Büchern {#umbuchung}

Führst du mehr als ein Buch (zum Beispiel eine Hauptkasse und eine Leiterkasse), kannst du Geld von einem Buch ins andere übertragen. In der Kasse erscheint dafür ab dem zweiten Buch der Knopf **Umbuchung zwischen Büchern**.

Im Dialog wählst du unter **Von** und **Nach** je das **Buch** und das **Geldkonto** (mit dem aktuellen Saldo darunter), dann Betrag, Datum und Text; der Kopf fasst die Richtung zusammen (zum Beispiel «Hauptkasse → Lagerkasse · CHF 500.00»). Wählst du zweimal dasselbe Buch, steht beim Nach-Buch «Wähle ein anderes Buch.». hocX erfasst daraus **zwei verknüpfte Buchungen** – eine Ausgabe im Von-Buch und eine Einnahme im Nach-Buch, beide über die Kategorie «Umbuchung zwischen Konten» und mit demselben Betrag. Beide Buchungen entstehen zusammen oder gar nicht; liegt in einem der beiden Bücher das Geschäftsjahr am gewählten Datum bereits abgeschlossen, ist die Umbuchung nicht möglich.

Eine solche Umbuchung lässt sich nicht einzeln ändern oder löschen. Zum Rückgängigmachen nutzt du bei einer der beiden Buchungen **Umbuchung stornieren**: hocX bucht in beiden Büchern eine Gegenbuchung, die ursprünglichen Buchungen bleiben erhalten. Das Stornieren verlangt eine frische Bestätigung mit dem zweiten Faktor.

Umbuchen darf, wer die Finanzen verwaltet (Recht «Finanzen verwalten»).

In der Kasse zeigt jede der beiden Buchungen die Gegenseite als Verweis **Innentransfer ↔ [Buch]**; ein Klick öffnet die Kasse des anderen Buchs. Im **Journal** tragen beide Buchungen das Kennzeichen **Innentransfer** und den Verweis **↔ [Buch]** ins Journal des anderen Buchs.

**Vorschlag beim Buchen von Hand:** Nennt der Text einer neuen Journalbuchung ein anderes Buch (zum Beispiel «An Lagerkasse»), fragt hocX **Als Umbuchung zwischen Büchern buchen?**. **Als Umbuchung buchen** öffnet den Umbuchungs-Dialog mit Buch, Betrag, Datum und Text vorbelegt; **Nein** blendet den Hinweis aus. hocX bucht dabei nie selbst um.

**Automatisch beim Kontoauszug-Abgleich:** Kommt eine Zahlung auf dem Bankkonto eines Buchs an, die Rechnung liegt aber in einem anderen Buch (Hinweis «anderes Buch» beim Vorschlag), bucht hocX die Zahlung im Buch der Rechnung und gleich danach eine Umbuchung zwischen Büchern über den ganzen Betrag auf das Bankkonto, auf dem das Geld angekommen ist. So stimmt das Bankkonto mit dem Kontoauszug überein, und in der Gesamtsicht zählt nichts doppelt. Ein Überzahlungs-Rest wird als Einnahme im Buch der Rechnung gebucht. Ist eines der beiden Bücher archiviert, das Geschäftsjahr abgeschlossen oder haben die Konten verschiedene Währungen, bucht hocX nichts und nennt den Grund. In der Liste der gebuchten Zeilen steht dazu «Zahlung im Buch der Rechnung gebucht, Umbuchung auf das Bankkonto automatisch» mit einem Verweis auf das Buch der Rechnung. **Rückgängig** beim Kontoauszug storniert Zahlung und Umbuchung zusammen; die Rückfrage nennt beide Buchungen und bestätigt mit **Beide stornieren**.

## Budget {#budget}

Ist die doppelte Buchhaltung eingeschaltet, erscheint in der Kasse der Reiter **Budget**. Dort planst du je Geschäftsjahr, wie viel du bei den Ertrags- und Aufwandkonten erwartest, und siehst daneben das **Ist** aus den gebuchten Beträgen. Das Budget gehört zum aktiven Buch und zum gewählten Geschäftsjahr.

**Budgetwert erfassen.** Mit **Budgetwert erfassen** wählst du ein Konto oder eine Gruppe und gibst den geplanten Betrag ein. Du kannst grob eine Gruppe (zum Beispiel «300 Aufwand») budgetieren und zusätzlich einzelne Konten darunter feiner planen. Ist eine Gruppe und ein Konto darunter budgetiert, zählt in den Summen nur die Gruppe, damit nichts doppelt gerechnet wird.

**Ist und Rest.** Je Zeile zeigt hocX Budget, Ist, den Rest (Budget minus Ist) und die Ausnutzung in Prozent. Das Ist ist dieselbe Zahl wie in der Erfolgsrechnung, je Buch und Geschäftsjahr.

**Überschreitung.** Gibt eine Organisation bei einem Aufwand mehr aus als budgetiert, markiert hocX die Zeile mit **über Budget** und zeigt oben einen Hinweis. Die Buchungen bleiben trotzdem möglich – hocX blockiert nichts. Für eine höhere Ausgabe braucht es einen Beschluss oder eine Erhöhung des Budgets.

Budget lesen darf, wer Finanzen sehen darf (Recht «Finanzen lesen»); Budgetwerte erfassen und ändern darf, wer die Finanzen verwaltet (Recht «Finanzen verwalten»).

## Finanzbeschluss {#finanzbeschluss}

Ein **Finanzbeschluss** hält im Protokoll fest, dass die Organisation für einen Zweck ein Budget beschliesst – und legt genau dieses Budget an. Du fügst in einem Protokoll den Block **Finanzbeschluss** hinzu und gibst einen Titel, ein Ertrags- oder Aufwandkonto (oder eine Gruppe) und den beschlossenen Betrag ein. hocX legt daraus die Budgetzeile für das Konto im gewählten Buch und Geschäftsjahr an; in der Budget-Ansicht ist sie als **aus Beschluss** gekennzeichnet und wird nur über den Beschluss geändert, nicht im manuellen Budget.

**Nachträge summieren.** Für dasselbe Konto und Geschäftsjahr sind mehrere Finanzbeschlüsse möglich (Nachtragskredit). Das beschlossene Budget des Kontos ist dann die **Summe aller Beschlüsse**. Der Block zeigt die einzelnen Nachträge und die Gesamtsumme; in der Budget-Ansicht steht beim Konto, aus wie vielen Beschlüssen die Summe stammt.

**Bestehendes manuelles Budget.** Hat das Konto schon ein von Hand erfasstes Budget, übernimmt der Beschluss es: Die Zeile wird zu **aus Beschluss**, und hocX zeigt den deutlichen Hinweis **«manuelles Budget durch Beschluss ersetzt»**. Es ändert sich nichts still.

**Ist gegen Beschluss.** Der Block zeigt neben dem beschlossenen Betrag (Gesamtsumme) das **Ist** aus den gebuchten Beträgen des Kontos – dieselbe Zahl wie im Budget und in der Erfolgsrechnung.

**Abschluss.** Mit dem Abschliessen des Protokolls friert der Finanzbeschluss ein, wie die übrigen Blöcke. Danach ist er unveränderlich; ein weiterer Beschluss in einem neuen Protokoll erhöht das Budget als Nachtrag.

**Ausgaben auf den Beschluss buchen.** Beim Erfassen einer Ausgabe kannst du einen Bezug zum Finanzbeschluss setzen. Übersteigt eine Ausgabe das beschlossene Budget ihres Aufwandkontos, zeigt hocX beim Buchen einen **Hinweis** mit dem Vermerk, dass ein Beschluss bzw. eine Erhöhung nötig ist. Die Buchung bleibt möglich – hocX blockiert nichts.

Finanzbeschlüsse lesen darf, wer Finanzen sehen darf (Recht «Finanzen lesen»); anlegen und ändern darf, wer die Finanzen verwaltet (Recht «Finanzen verwalten») und das Protokoll bearbeiten kann. Nur mit eingeschalteter Buchhaltung.

## Projektbudget {#projektbudget}

Neben dem Jahresbudget planst du ein Budget je **Projekt/Lager** – das ist ein Termin (Anlass), zum Beispiel ein J+S-Lager. Mit eingeschalteter Buchhaltung erscheint in der Kasse der Reiter **Projektbudget**.

**Übersicht.** Die Übersicht zeigt eine Zeile je Projekt/Lager mit Soll (Aufwandbudget), Ist (gebuchte Beträge dieses Anlasses) und Rest. Ist ein Projekt über dem Budget, steht in der Zeile **über Budget** und oben ein Hinweis. Mit **Projekt-/Lagerbudget hinzufügen** wählst du einen Termin aus; danach öffnet sich dessen Detail.

**Budget je Konto.** Im Detail eines Projekts/Lagers budgetierst du mit **Budgetwert erfassen** ein Ertrags- oder Aufwandkonto oder eine Gruppe und gibst den geplanten Betrag ein – gleich wie beim Jahresbudget. Steht eine Gruppe und ein Konto darunter, zählt in den Summen nur die Gruppe.

**Ist je Termin.** Das Ist zählt die Buchungen auf diesen Anlass – aus dem Kassenbuch (Termin an der Buchung) und aus dem Journal (Kostenstelle der Zeile) – je Buch und Geschäftsjahr, unabhängig nachgerechnet. Buchungen ohne Termin oder auf ein anderes Lager zählen nicht mit.

**Überschreitung.** Wie beim Jahresbudget markiert hocX eine überschrittene Aufwandzeile mit **über Budget** und zeigt oben einen Hinweis; die Buchungen bleiben möglich – hocX blockiert nichts.

Projektbudget lesen darf, wer Finanzen sehen darf (Recht «Finanzen lesen»); erfassen und ändern darf, wer die Finanzen verwaltet (Recht «Finanzen verwalten»). Es erscheinen nur Termine, die du sehen darfst; Termine fremder Organisationen sind nie wählbar. Nur mit eingeschalteter Buchhaltung.

## Aufgabenpaket-Budget {#aufgabenpaket-budget}

Neben dem Termin kannst du ein **Aufgabenpaket** als eigene Kostenstelle budgetieren – unabhängig vom Termin. Eine Buchung darf einen Termin **und/oder** ein Aufgabenpaket tragen; beide Achsen zählen getrennt. Mit eingeschalteter Buchhaltung erscheint in der Kasse der Reiter **Aufgabenpaket-Budget**.

**Beim Buchen.** In der Buchungsmaske (Kassenbuch und Journal) wählst du optional ein Aufgabenpaket. Es erscheinen nur Aufgabenpakete, die du sehen darfst.

**Übersicht.** Die Übersicht zeigt eine Zeile je Aufgabenpaket mit Soll (Aufwandbudget), Ist (gebuchte Beträge dieses Aufgabenpakets) und Rest. Ist ein Aufgabenpaket über dem Budget, steht in der Zeile **über Budget** und oben ein Hinweis. Mit **Aufgabenpaket-Budget hinzufügen** wählst du ein Aufgabenpaket aus; danach öffnet sich dessen Detail.

**Budget je Konto.** Im Detail eines Aufgabenpakets budgetierst du mit **Budgetwert erfassen** ein Ertrags- oder Aufwandkonto oder eine Gruppe und gibst den geplanten Betrag ein – gleich wie beim Jahres- und Projektbudget. Steht eine Gruppe und ein Konto darunter, zählt in den Summen nur die Gruppe.

**Ist je Aufgabenpaket.** Das Ist zählt die Buchungen auf dieses Aufgabenpaket – aus dem Kassenbuch und aus dem Journal – je Buch und Geschäftsjahr, unabhängig nachgerechnet. Buchungen ohne Aufgabenpaket oder auf ein anderes zählen nicht mit.

**Überschreitung.** Wie beim Jahresbudget markiert hocX eine überschrittene Aufwandzeile mit **über Budget** und zeigt oben einen Hinweis; die Buchungen bleiben möglich – hocX blockiert nichts.

Aufgabenpaket-Budget lesen darf, wer Finanzen sehen darf (Recht «Finanzen lesen»); erfassen und ändern darf, wer die Finanzen verwaltet (Recht «Finanzen verwalten»). Es erscheinen nur Aufgabenpakete, die du sehen darfst; Aufgabenpakete fremder Organisationen sind nie wählbar. Nur mit eingeschalteter Buchhaltung.

## Projekt als Kostenstelle {#projekt-kostenstelle}

Neben Termin und Aufgabenpaket kann eine Buchung ein **Projekt** tragen – eine dritte, eigene Kostenstelle. Das Feld erscheint nur, wenn deine Organisation Projekte gebucht hat und du Projekte sehen darfst (Recht «Projekte ansehen»).

**Beim Buchen.** In der Buchungsmaske der Kasse wählst du optional unter **Projekt** ein Projekt; die Suche findet es über den Titel oder die Projektnummer. Im Journal hat jede Zeile eine Spalte **Projekt**. Es erscheinen nur Projekte, die du sehen darfst und die nicht abgeschlossen oder abgebrochen sind; mit **Kein Projekt** löst du die Zuordnung. Ein Storno trägt automatisch dasselbe Projekt wie die Buchung, die es aufhebt.

**Vorschlag aus dem Termin.** Wählst du einen Termin, der zu einem Projekt gehört, und ist noch kein Projekt gewählt, schlägt hocX dessen Projekt vor («Vom Termin vorgeschlagen – wird mit der Buchung gespeichert.»). Du kannst den Vorschlag ändern oder entfernen. hocX rechnet eine Buchung nie still über den Termin einem Projekt zu: massgebend ist nur, was im Feld **Projekt** steht.

**Was zum Projekt zählt.** Zum Projekt zählen alle Ertrags- und Aufwandbuchungen mit diesem Projekt – aus dem Kassenbuch und aus dem Journal, je Buch und Geschäftsjahr. Eine Buchung mit Termin **und** Projekt zählt genau einmal. Buchungen auf einen Termin des Projekts ohne Projekt zählen nicht mit; hocX weist in der Projektrechnung darauf hin, ebenso auf Buchungen, deren Termin zu einem anderen Projekt gehört. Das Budget des Projekts ist die Summe der Projektbudgets seiner Termine plus das Budget, das am Projekt selbst erfasst ist.

**Sperren.** In einem abgeschlossenen Geschäftsjahr lässt sich das Projekt einer Buchung nicht mehr ändern, ebenso wenig an einer Journalbuchung (dort über ein Storno). Ein Projekt mit Buchungen oder Rechnungen lässt sich nicht löschen, nur abschliessen oder abbrechen.

## Projekte verrechnen {#projekte-verrechnen}

Mit dem Feature **Projekt-Verrechnung** verrechnest du freigegebene Zeit und Positionen von Hand eines Projekts als Rechnungsentwurf an den Kunden des Projekts. Die Seite **Kasse › Projekte verrechnen** sehen Personen mit «Verrechnung verwalten» oder «Finanzen ansehen»; verrechnen, Positionen erfassen und Leistungs-Zeilen entfernen dürfen nur Personen mit «Verrechnung verwalten» (Standard: Präsident und Kassier). **Ausstellen** bleibt bei der Kasse («Finanzen verwalten»). Verrechnet wird nur «nach Aufwand»: Das Projekt braucht einen Kunden (Geschäftspartner) und die Verrechnung «nach Aufwand». Eine Pauschale erfasst du als Position von Hand.

**Nachkalkulation.** Nach der Wahl eines Projekts zeigen die Kacheln **Stunden Ist / Soll**, **Noch nicht verrechnet**, **Im Rechnungsentwurf** und **Verrechnet** (Stunden und Beträge, von hocX gerechnet). Die Tabelle **Leistungen je Tätigkeit** zeigt je Tätigkeit die erfassten, wartenden, offenen, im Entwurf stehenden und verrechneten Stunden und den offenen Betrag. Darunter stehen die **Positionen von Hand** und die **Rechnungen des Projekts**. Die Nachkalkulation arbeitet ohne interne Kostensätze: Sie zeigt Stunden und Erlös, nicht die Lohnkosten; Budget und gebuchte Kosten findest du unter «Projekt als Kostenstelle».

**Positionen von Hand.** Mit **Position hinzufügen** erfasst du Material, Spesen oder eine Pauschale mit Datum, Einheit und Text. Bei Material und Spesen gibst du Menge und Einzelpreis ein, den **Betrag** rechnet hocX (Menge × Preis, auf den Rappen gerundet) und zeigt ihn gesperrt; eine Pauschale erfasst du direkt mit ihrem **Betrag**. Eine Menge von 0 meldet hocX am Feld. Mit **Verrechenbar** entscheidest du, ob die Position zur Verrechnung kommt. In der Liste steht jede Position mit Status: **Offen** lässt sich über das Menü bearbeiten oder löschen, **in Entwurf** ist gesperrt, bis der Entwurf gelöscht ist, **Verrechnet** führt zur Rechnung. Ist das Projekt abgeschlossen, gehen neue Positionen erst nach dem Wiederöffnen.

**Verrechnen.** **Verrechnen** führt in drei Schritten zum Entwurf (auf dem Smartphone als Vollbild mit Schrittanzeige):

1. **Leistungen:** «Leistungen bis und mit» begrenzt den Zeitraum. Unter **Zeit** steht je Tätigkeit und Satz eine Karte mit Stunden × Satz und Betrag; **Einträge zeigen** klappt die einzelnen Einträge mit Datum, Person, «Erfasst» und «Gerundet» auf. Wählbar sind nur freigegebene, verrechenbare Einträge (bei Projektarten ohne Freigabe: eingereichte) und offene **Positionen von Hand**. Nicht wählbare Einträge und Positionen bleiben gedämpft sichtbar, mit Grund (z. B. «noch nicht freigegeben», «schon in einem Entwurf»). Person und Text eines fremden Eintrags siehst du nur als Leitung des Projekts oder mit «Alle Zeiten ansehen». Unter **Konto und MWST** wählst du das **Ertragskonto** für Positionen von Hand und Tätigkeiten ohne eigenes Konto. Im Fuss steht das Total der Auswahl «exkl. MWST». Gibt es nichts zu verrechnen, sagt hocX, wie viele Stunden auf Freigabe warten (**Zu den Freigaben**); fehlt dem Projekt der Kunde, führt **Kunde wählen** zum Projekt. Ergäbe die Auswahl mehr als 200 Rechnungszeilen, wählst du einen kürzeren Zeitraum.
2. **Vorschau:** Empfänger, **Rechnungsdatum** (leer: Datum beim Ausstellen) und **Fällig am** (aus der Zahlungsfrist), je Tätigkeit und Satz eine Rechnungszeile (Stunden × Satz), Positionen einzeln, je Zeile MWST und Konto («Konto der Tätigkeit», wenn die Tätigkeit unter Einstellungen › Zeit ein eigenes **Ertragskonto** in diesem Buch hat), Zwischensumme, MWST, Total und die Rundungszeile. **Stundennachweis beilegen** legt die einzelnen Stunden als Beilage bei (ohne Personen). Ist die Adresse des Kunden unvollständig, entsteht der Entwurf trotzdem; ausstellen lässt er sich erst mit Strasse und Ort (**Partner ergänzen**). Gerundet wird je Eintrag auf die Einheit der Zeiterfassung (Viertelstunde oder 6 Minuten), schon beim Erfassen; die Rechnung zeigt dieselben Stunden wie die Zeitauswertung.
3. **Entwurf:** **Entwurf erstellen** legt den Entwurf an den Kunden des Projekts an; **Entwurf öffnen** führt in den Rechnungs-Editor, ausstellen kann die Kasse. Hat sich seit der Vorschau ein Satz oder eine Leistung geändert, meldet hocX «Vorschau veraltet» (**Neu laden**); ist eine Leistung inzwischen in einem anderen Entwurf, lädst du mit **Auswahl neu laden** die Auswahl neu.

**Im Rechnungs-Editor.** Ein Hinweis oben nennt das Projekt («Erstellt aus dem Projekt …») mit Stunden und Positionen; **Projektakte öffnen** führt zum Projekt. Zeilen aus der Verrechnung sind getönt und tragen das Schloss-Abzeichen «aus Zeit» bzw. «aus Position»; unter einer Zeitzeile stehen ihre Einträge (Datum, Person, Text, Stunden). Menge und Satz sind fest; Text, Ertragskonto und MWST lassen sich ändern, freie Zusatzzeilen sind wie immer möglich. Mit ✕ entfernst du eine Leistungs-Zeile, die Leistungen werden wieder zur Verrechnung frei. Sind alle Zeilen aus dem Projekt entfernt, weist hocX darauf hin («Keine Leistungen mehr in diesem Entwurf»). **Entwurf löschen** gibt alle Leistungen des Entwurfs frei; freie Zeilen gehen dabei verloren. Unter **Beilage «Stundennachweis»** wählst du, ob der Stundennachweis mit oder ohne Personen beiliegt oder nicht (Standard: ohne Personen); er geht mit der E-Mail an den Kunden, bei vertraulichen Projekten nie. Beim **Senden** einer Rechnung mit verrechneter Zeit zeigt der Dialog **Per E-Mail senden** die Anhänge: **Rechnung als PDF** immer, dazu **Stundennachweis beilegen** und **Personen in der Beilage zeigen**; hocX sendet nur an die Adresse des Empfängers. In der Rechnungsansicht lädst du den Stundennachweis über **Stundennachweis** als PDF («Stundennachweis zu …» mit Projekt, Kunde, Zeitraum, Stunden je Tätigkeit, Gesamt sowie erfassten und verrechneten Stunden); Personen und Texte darin siehst du nur, wenn du sie auch in der Zeiterfassung sehen darfst oder als Kasse die Beilage gewählt ist. Nach einem Storno sind die Leistungen wieder frei (**Neu verrechnen** führt zum Projekt); eine Gutschrift gibt keine Stunden frei.

**Storno und Gutschrift.** Ein **Storno** der Rechnung gibt die Leistungen wieder zur Verrechnung frei. Eine **Gutschrift** (auch über den ganzen Betrag) gibt nichts frei: die Leistungen bleiben verrechnet. Die Datenbank verhindert, dass eine Leistung zweimal verrechnet wird.

**Nach der Aufbewahrungsfrist.** Löscht hocX ausgestellte Rechnungen nach Ablauf der Aufbewahrungsfrist, bleiben die Leistungen verrechnet. Die Kachel **Verrechnet** zeigt den Betrag weiterhin (aus der Verrechnung, mit dem Hinweis «davon … aus gelöschten Rechnungen»); in den Rechnungen des Projekts stehen sie als **Rechnungen nach Ablauf der Aufbewahrungsfrist** mit «nicht mehr vorhanden» – Nummer, Datum und Zahlungen gibt es dann nicht mehr. Entwürfe ohne Rechnungsdatum (das geplante Datum im Editor zählt nicht) löscht die Aufbewahrung nicht. Trägt ein älterer Entwurf (etwa aus einem Import) ein Rechnungsdatum im gelöschten Geschäftsjahr, wird er mitgelöscht; seine Leistungen werden dabei wie bei **Entwurf löschen** wieder zur Verrechnung frei. Die Löschvorschau zählt solche Entwürfe mit.

## Rechnungen {#rechnungen}

Mit dem Feature **Rechnungen** stellst du in der Kasse Rechnungen mit Schweizer QR-Zahlteil aus. Die Rechnungen gehören zum aktiven Buch; QR-IBAN, Nummernkürzel und Zahlungsfrist stellst du je Buch unter **Rechnungen › Einstellungen** ein.

**Rechnung erstellen.** Unter **Rechnungen › Neue Rechnung** wählst du beim **Empfänger** einen von drei Wegen: **Mitglied** (eine Person der Organisation), **Geschäftspartner** (nur mit dem Recht «Geschäftspartner sehen»; aktive Partner mit Ort und Rolle, darunter **Partner öffnen**; fehlt die Adresse, warnt hocX «Für den QR-Zahlteil fehlt die Adresse» mit **Partner ergänzen**) oder **Adresse eingeben** (eine freie Adresse). Zahlt der Geschäftspartner bestätigt für Mitglieder (Zahler-Zuordnung), wählst du darunter **Betrifft Mitglied**: Die Rechnung zählt dann zum Beitragsstand dieses Mitglieds, und das Rechnungs-Detail zeigt «Betrifft: …». Nach dem Ausstellen sind Empfänger und «Betrifft» unveränderlich; die Rechnung behält die Adresse vom Ausstelltag. Bei einer Person zeigt hocX nur, ob eine Adresse und eine E-Mail hinterlegt sind; die Adresse selbst siehst du nur mit dem Recht «Kontaktdaten ansehen» und hocX setzt sie erst beim Ausstellen ein. Dasselbe gilt für eine frei erfasste Adresse, sobald die Rechnung gespeichert ist: Adresse, PDF und Sammeldruck zeigt hocX nur mit «Kontaktdaten ansehen» und zweitem Faktor (ausgenommen Firmen, die als Geschäftspartner erfasst sind); wer sie ansieht, wird ohne die Werte protokolliert. Unter **Daten** wählst du das **Rechnungsdatum**; **Fällig am** rechnet hocX aus der eingestellten Zahlungsfrist. Dazu erfasst du einen **Betreff** (steht im Brief und auf dem Zahlteil) und die Positionen (Bezeichnung, Menge, Einzelpreis, Ertragskonto). Der Abschnitt **Zahlungsangaben** zeigt Konto, Referenzart, Währung und die geplanten Erinnerungstermine. Rechts siehst du die **Vorschau · A4** mit Briefteil und QR-Zahlteil. Der Entwurf wird automatisch gespeichert; mit **Entwurf schliessen** gehst du zurück zur Liste.

**Ausstellen.** Beim Ausstellen vergibt hocX die Rechnungsnummer (fortlaufend je Jahr, mit deinem Kürzel) und die QR-Referenz. Fehlt eine IBAN in den Organisationsangaben, steht oben im Editor der Hinweis **IBAN fehlt in den Organisationsangaben**: Der Entwurf bleibt gespeichert und das Ausstellen geht erst, sobald die IBAN erfasst ist. Mit dem Recht, die Finanzen zu bearbeiten, öffnet **IBAN erfassen** die Rechnungs-Einstellungen direkt beim IBAN-Feld, ohne den Entwurf zu verlassen; ohne dieses Recht sagt der Hinweis, wer die IBAN erfassen kann. Ergibt die Summe der Positionen 0.00 (oder weniger), zeigt der Editor unter dem Total **Der Zahlbetrag ist …**: Eine Rechnung braucht einen positiven Betrag – für eine Gratis-Leistung stellst du keine Rechnung aus. Danach ist die Rechnung unveränderlich – korrigiert wird nur über eine **Gutschrift** oder, solange keine Zahlung erfasst ist, über ein **Storno** (je mit Grund).

**Liste.** Die Reiter (**Alle**, **Entwurf**, **Ausgestellt**, **Teilbezahlt**, **Bezahlt**, **Storniert/Gutgeschrieben**) zeigen die Anzahl je Zustand. Über **Nummer oder Person suchen** findest du einzelne Rechnungen; die Spalte **Versand** zeigt, ob eine Rechnung per E-Mail, als Druck oder in der App zugestellt wurde, und über das Menü **Aktionen** öffnest du eine Rechnung oder lädst ihr PDF herunter.

**Versenden und Drucken.** «Senden» stellt die Rechnung mit dem QR-PDF per E-Mail an die hinterlegte Adresse zu (Absender «Organisation via hocX»). Mehrere Rechnungen druckst du über den Sammeldruck in ein PDF (nur für die Kasse mit zweitem Faktor).

**Zahlungen.** «Als bezahlt» erfasst eine ganze oder eine Teilzahlung auf ein Geldkonto. Ist die Buchhaltung eingeschaltet, bucht das Ausstellen «Debitoren an Ertrag» und die Zahlung «Bank an Debitoren»; ohne Buchhaltung bucht erst die Zahlung «Bank an Ertrag».

**Meine Rechnungen.** Jede Person sieht unter **Meine Rechnungen** ihre eigenen Rechnungen mit Status, Betrag und Fälligkeit und lädt den QR-Einzahlschein als PDF. Jede Rechnung trägt ihre Bezeichnung (Titel des Beitragslaufs oder erste Position). Zahlt jemand anderes für sie (siehe «Zahler» unten), stehen diese Rechnungen im Abschnitt **Wird für dich bezahlt** nur mit Bezeichnung und dem Stand offen oder bezahlt – ohne Betrag, PDF und Name oder Adresse des Zahlers. Gibt es keine eigenen Rechnungen, steht dieser Abschnitt allein. Wer als Mitglied für andere zahlt, sieht diese Rechnungen vollständig.

### Mehrwertsteuer {#mwst}

Ist eure Organisation mehrwertsteuerpflichtig, schaltest du unter **Rechnungen › Einstellungen** im Abschnitt **Mehrwertsteuer** den Schalter **MWST-pflichtig: MWST auf Rechnungen ausweisen** ein. Die Einstellung gilt je Buch. hocX weist die MWST nur aus und bucht sie. Eine MWST-Abrechnung mit der Steuerverwaltung erstellt hocX nicht.

- **MWST-Nummer:** im Format CHE-123.456.789 MWST; hocX prüft das Format und die Prüfziffer. Sie steht auf jeder Rechnung des Buchs (auf französischen Rechnungen mit «TVA», auf italienischen mit «IVA», sonst «MWST»).
- **Steuerkonto:** das Passivkonto, auf das die Steuer gebucht wird. Wählst du keines, legt hocX das Konto «Geschuldete MWST» an. Dieses Konto lässt sich nicht löschen oder archivieren, solange das Buch MWST ausweist.
- **Steuer runden auf:** 1 Rappen oder 5 Rappen. Die Steuer je Satz wird kaufmännisch gerundet; der Zahlbetrag ist Netto plus Steuer, auf 5 Rappen gerundet (siehe unten).
- **Steuersätze:** Bezeichnung, Satz in % und **Gültig ab**. Mit **Schweizer Sätze übernehmen** erfasst hocX Normalsatz 8.1 %, reduzierten Satz 2.6 % und Beherbergung 3.8 % (gültig ab 1.1.2024); du kannst sie anpassen. Ein Satzwechsel ist eine neue Zeile mit gleicher Bezeichnung und neuem «Gültig ab». Ausgestellte Rechnungen behalten ihren Satz.

**Rechnung mit MWST.** Gib die Preise ohne MWST ein und wähle je Position den **MWST-Satz** (die Auswahl zeigt den Satz, der am Leistungsdatum bzw. Rechnungsdatum gilt) oder «Ohne MWST» (z. B. für Leistungen, die von der Steuer ausgenommen sind). hocX rechnet die Steuer je Satz auf das Total aller Positionen dieses Satzes (nicht je Position) und zeigt im Editor beim Speichern des Entwurfs **Total exkl. MWST**, **MWST … % auf …**, wenn nötig **Rundung auf 5 Rappen** und **Total inkl. MWST**.

**Leistungsdatum.** Im Abschnitt mit dem Rechnungsdatum kannst du ein **Leistungsdatum** eintragen (optional). Bei MWST richtet sich der Satz nach dem Leistungsdatum, weil steuerlich der Zeitpunkt der Leistung zählt; ohne Leistungsdatum gilt der Satz am Rechnungsdatum. Rechnest du also nach einem Satzwechsel eine Leistung von vorher ab, trägst du das Leistungsdatum ein und hocX nimmt den damals gültigen Satz aus deinen Steuersätzen. Das Leistungsdatum steht auf dem PDF, wenn es gesetzt ist. Beim Ausstellen friert hocX Leistungsdatum, Sätze, MWST-Nummer, Steuerkonto und Beträge ein.

**Zahlbetrag auf 5 Rappen.** Der Zahlbetrag jeder Rechnung (mit MWST: Netto plus Steuer; ohne MWST: Summe der Positionen) wird kaufmännisch auf 5 Rappen gerundet, damit er bar bezahlt werden kann: 1 und 2 Rappen werden abgerundet, 3 und 4 Rappen aufgerundet. Die Differenz steht als eigene Zeile **Rundung auf 5 Rappen** im Editor und auf dem PDF (ohne MWST mit **Total Positionen** darüber); der QR-Zahlteil enthält den gerundeten Betrag, die Steuer je Satz bleibt unverändert. Mit Buchhaltung bucht hocX die Differenz auf das Ertragskonto «Rundungsdifferenzen» (Nummer 480 oder die nächste freie), das beim ersten Mal angelegt wird; ohne Buchhaltung teilt hocX jede Zahlung anteilig auch auf dieses Konto auf. Bereits ausgestellte Rechnungen bleiben, wie sie sind.

**Zahlungen ohne Buchhaltung fortlaufend aufgeteilt.** Ohne Buchhaltung teilt hocX jede Zahlung so auf Ertragskonten, Steuerkonto und «Rundungsdifferenzen» auf, dass die Summe aller Zahlungen immer im Verhältnis der Rechnung steht. Machst du im Bankabgleich eine Zahlung rückgängig, die nicht die letzte war, bucht hocX zusätzlich eine **Neuaufteilung** (Summe 0, das Geldkonto ändert sich nicht). Ist die Rechnung ganz bezahlt, entsprechen Ertrag, Steuer und Rundung genau der Rechnung. Der tägliche Prüflauf meldet Abweichungen.

**PDF und QR-Zahlteil.** Das PDF zeigt je Position den Satz, darunter Total exkl. MWST, die Steuer je Satz, die Rundung auf 5 Rappen, Total inkl. MWST und die MWST-Nummer. Der QR-Zahlteil enthält das gerundete Total inkl. MWST.

**Buchungen.** Mit Buchhaltung bucht das Ausstellen «Debitoren (Total inkl. MWST) an Ertrag (netto) und Steuerkonto (MWST)»; die Zahlung bucht wie bisher «Bank an Debitoren». Ohne Buchhaltung teilt hocX jede Zahlung im Verhältnis der Rechnung auf Ertragskonten und Steuerkonto auf. Gutschrift und Storno mindern Ertrag und Steuer im gleichen Verhältnis. Teilzahlungen und Teilgutschriften rechnet hocX fortlaufend: Ist die Rechnung ganz beglichen, entspricht die gebuchte Steuer genau der Steuer der Rechnung. Ist die Rechnung einem Projekt zugeordnet, zählt das Projekt nur den Netto-Erlös; die Steuer gehört keinem Projekt und keinem Termin.

**MWST abgerechnet bis.** Hast du die MWST für eine Periode mit der ESTV abgerechnet, trägst du unter **Rechnungen › Einstellungen** im Abschnitt **Mehrwertsteuer** das Datum bei **MWST abgerechnet bis** ein (nicht in der Zukunft). Danach ändert sich die MWST dieses Zeitraums nicht mehr:

- Kundenrechnungen und Gutschriften mit einem Datum bis zu diesem Tag lehnt hocX ab («Die MWST-Periode dieses Datums ist schon abgerechnet. Wähle ein Datum nach «MWST abgerechnet bis».»).
- Lieferantenrechnungen mit einem Rechnungsdatum bis zu diesem Tag (z. B. eine verspätet eingetroffene Rechnung) erfasst hocX trotzdem: Das Rechnungsdatum bleibt, Aufwand und Vorsteuer zählen ab dem ersten Tag danach (**MWST-Datum**, siehe «Lieferantenrechnungen»). Skonto und Abschreibungen mit einem Datum in diesem Zeitraum bucht hocX ebenfalls am ersten Tag danach.
- Ein Storno oder die Rückbuchung eines Skontos mit einem Datum in diesem Zeitraum bucht hocX am ersten Tag danach; die MWST-Auswertung zählt es dann in der offenen Periode.
- Ein Skonto aus dem Bankabgleich mit Valuta in diesem Zeitraum bucht hocX ebenfalls am ersten Tag danach. Liegt dieser Tag noch in der Zukunft (abgerechnet bis heute), bleibt die Zeile ein Vorschlag.
- Beitragsläufe mit einem Rechnungsdatum bis zu diesem Tag lehnt hocX beim Anlegen und vor dem Ausstellen ab.
- Zahlungen sind keine MWST-Belege und bleiben möglich. Ausnahme Kassenbuch: Bucht die Zahlung einer Lieferantenrechnung Vorsteuer (Kassenbuch ohne Buchhaltung), lehnt hocX ein Zahlungsdatum bis zu diesem Tag ab – in «Zahlung erfassen» und im Bankabgleich – und nennt den ersten offenen Tag; der automatische Abgleich lässt solche Zeilen als Vorschlag stehen. Wähle ein Datum in einer offenen Periode oder erfasse die Korrektur in der nächsten MWST-Abrechnung. Die Rückbuchung einer solchen Zahlung bucht hocX am ersten Tag nach der Sperre.
- Die MWST-Auswertung zeigt das Datum an, und der KI-Assistent kennt es («Bis wann haben wir die MWST schon abgerechnet?»).

Ein späteres Datum kannst du jederzeit eintragen. Ein früheres Datum oder ein leeres Feld lockert die Sperre: Beim Speichern bestätigst du das erneut mit deinem zweiten Faktor. Jede Änderung steht im Audit-Log.

**MWST je Satz.** Unter **Rechnungen** zeigt der Reiter **MWST-Auswertung** (nur bei Büchern mit MWST) Umsatz netto, MWST und Total je Satz für ein **Quartal**, ein **Halbjahr**, ein **Jahr** oder einen frei gewählten **Zeitraum**. Oben stehen **Umsatz netto**, **Geschuldete MWST** und – mit Lieferantenrechnungen – **Vorsteuer** und **Differenz** (geschuldete MWST minus Vorsteuer; keine Abrechnung). Rechnungen zählen nach dem Rechnungsdatum, Gutschriften und Stornos nach ihrem Datum und werden abgezogen (Spalte **davon abgezogen**). Rundungen auf 5 Rappen sind kein Umsatz. Die Auswertung sehen alle mit Leserecht Finanzen. Ist «Fragen zu Finanzzahlen» eingeschaltet, beantwortet der KI-Assistent Fragen wie «Wie viel MWST im 1. Quartal?» aus denselben Zahlen (Beträge pseudonymisiert). hocX erstellt keine Abrechnung für die Steuerverwaltung.

Beitragsläufe erstellen ihre Positionen «Ohne MWST». Schaltest du die MWST aus, verlieren offene Entwürfe ihre Sätze beim nächsten Speichern oder Ausstellen; ausgestellte Rechnungen bleiben, wie sie sind.

## Beiträge {#beitraege}

Mit dem Feature **Rechnungen** stellst du in der Kasse unter **Beiträge** die Mitgliederbeiträge als Rechnungen aus. Beiträge und Läufe gehören zum aktiven Buch.

**Beitragsarten.** Eine Beitragsart hat einen Betrag und ein Ertragskonto. Gibt es im Buch noch keine Ertrags-Kategorie, steht unter dem Feld ein Hinweis mit **Kategorie anlegen**; lassen sich die Konten nicht laden, lädt **Neu laden** sie erneut, deine Eingaben bleiben. Wer den Beitrag erhält, legst du ohne einzelne Namen fest: entweder über eine **Liste** oder über eine **Funktion** (zum Beispiel «Aktivmitglied»). Erhält eine Person durch mehrere Beitragsarten einen Beitrag, gilt die mit der höchsten **Priorität**.

**Rechnungslauf.** Der Assistent führt in vier Schritten:

- **Was.** Titel, Geschäftsjahr und die Beitragsarten wählen. «Nachlauf» ankreuzen nur, wenn du im selben Jahr bewusst ein zweites Mal verrechnest.
- **Wer.** hocX löst die Mitglieder auf und zeigt eine Vorschau (zum Beispiel «42 Rechnungen, CHF 3 150; 3 ohne Adresse und ohne E-Mail; 5 nur Druck»). Die Spalte **Rechnung an** zeigt, ob die Rechnung an das Mitglied selbst («Mitglied selbst») oder an seinen Zahler geht (Name mit «Zahler»). Du kannst einzelne Personen ausschliessen oder ihren Betrag anpassen.
- **Prüfen.** Anzahl Rechnungen (davon an einen Zahler), Summe und Versand (E-Mail · Druck) auf einen Blick. Die Tabelle zeigt je Mitglied **Rechnung an** («selbst» oder den Zahler), den Versandweg (fehlt beim Zahler die E-Mail, steht «keine E-Mail beim Zahler») und den Betrag; **Nur umgeleitete** zeigt nur die Rechnungen an einen Zahler. Gibt es Umleitungen, ist das Häkchen **Ich habe die … umgeleiteten Empfänger geprüft** Pflicht vor **Weiter zum Ausstellen**. Sind noch Zahler-Vorschläge offen, weist ein Hinweis darauf hin; diese Mitglieder erhalten die Rechnung selbst.
- **Ausstellen und senden.** hocX erstellt die QR-Rechnungen im Hintergrund. Rechnungen mit E-Mail werden automatisch verschickt; der Fortschritt läuft mit.

Je Geschäftsjahr und Beitragsart erhält eine Person **höchstens eine** Rechnung – ein zweiter Lauf schliesst bereits verrechnete Personen automatisch aus (ausser im Nachlauf).

**Sammeldruck.** Für Mitglieder ohne E-Mail druckst du alle Rechnungen des Laufs in **ein PDF**. Der Sammeldruck ist nur für die Kasse mit zweitem Faktor; die Datei wird nach 24 Stunden vom Server gelöscht.

**Beitragsstatus.** In der Personenliste zeigt eine Spalte, ob der Beitrag einer Person bezahlt, offen oder überfällig ist (nur mit dem Recht «Finanzen lesen»). Dabei zählen auch Rechnungen, die ein Zahler für die Person erhält. Auf der Personenseite zeigt die Karte **Beiträge und Rechnungen** oben, wohin die Rechnungen gehen (**Rechnungen gehen an:** mit **Zahler ändern**), darunter die Rechnungen, die die Person betreffen – auch die an ihren Zahler – mit Status und unten **Offen gesamt**. Ohne das Recht «Finanzen lesen» fehlt die Karte.

**Zahler (z. B. Eltern).** Für ein Mitglied lässt sich ein Geschäftspartner als Zahler festlegen; ohne Zahler erhält das Mitglied die Rechnung selbst. Der Rechnungslauf schickt die Beitragsrechnung dann an den Zahler (dessen Adresse bzw. E-Mail entscheidet über den Versand) und nennt das Mitglied in der Position. Auch bei Geschwistern mit denselben Eltern entsteht je Kind eine eigene Rechnung; Betrag und Doppelrechnungs-Schutz bleiben beim Mitglied. Eine Zuordnung gilt erst, wenn die Kasse sie bestätigt hat (Rechte «Finanzen verwalten» und «Geschäftspartner ansehen»); Vorschläge, etwa aus einer Verbindung, wirken vorher nicht. Sind die Eltern nicht erfasst, legt hocX auf Wunsch einen Partner «Eltern von <Kind>» an der Adresse des Kindes an (dafür braucht es zusätzlich «Geschäftspartner verwalten» und «Kontaktdaten ansehen» mit zweitem Faktor). Ändert sich ein Zahler, nachdem du den Lauf geprüft hast, verlangt hocX vor dem Ausstellen eine neue Prüfung. Ein Geschäftspartner, der für Mitglieder zahlt, lässt sich erst archivieren oder löschen, wenn die Zuordnung beendet ist. Eltern ohne Rechnung löscht hocX automatisch 12 Monate, nachdem alle ihre Kinder ausgetreten sind. Die Auswahl des Zahlers in der Oberfläche folgt mit der Ansicht der Geschäftspartner.

## Bankabgleich {#bankabgleich}

Unter **Kasse › Bankabgleich** gleicht hocX die Zahlungen auf eurem Bankkonto mit den Rechnungen ab.

1. Ladet den Kontoauszug eurer Bank als Datei im Format **camt.053** oder **camt.054** herunter (im E-Banking, oft unter «Export» oder «Dokumente»).
2. Wählt bei **Geldkonto** das passende Konto, wählt die **Datei (camt.053/054)** und klickt **Importieren**. Die Datei wird nicht gespeichert, nur ausgewertet.
3. hocX zeigt die Buchungen in drei Spalten: **Eindeutig** (Referenz passt, Betrag stimmt), **Zu prüfen** (Vorschlag, aber nicht sicher) und **Ohne Zuordnung**.
4. Pro Zeile wählt ihr **Bestätigen** (Vorschlag übernehmen), **Andere Rechnung** (eine andere offene Rechnung zuordnen), **Als Buchung** (ohne Rechnung, mit Kategorie) oder **Ignorieren**. Mit **Alle n eindeutigen bestätigen** bucht ihr alle sicheren Treffer auf einmal.

**Ohne camt-Datei – CSV oder Excel:** Bietet eure Bank kein camt an, klickt ihr **CSV oder Excel einlesen** und wählt die Datei (CSV oder .xlsx; die Datei wird nicht gespeichert). hocX erkennt die Kopfzeile (auch nach einigen Info-Zeilen der Bank), schlägt die Zuordnung der Spalten vor – **Buchungsdatum** (Pflicht), **Valuta**, **Text**, **Betrag (mit Vorzeichen)** oder **Gutschrift** und **Belastung** getrennt, **Saldo**, **Referenz**, **Gegenpartei**, **IBAN der Gegenpartei** – und erkennt **Datumsformat** und **Dezimalzeichen** (beides änderbar). Die Vorschau zeigt die ersten Zeilen so, wie hocX sie liest, mit Fehlern je Zeile (z. B. «Datum ungültig», «Betrag unlesbar»; Beträge werden nie gerundet). Ist der Saldo zugeordnet, prüft hocX **Anfangssaldo + Bewegungen = Endsaldo**. Schon eingelesene Zeilen werden übersprungen (auch nach einer geänderten Zuordnung), zwei gleiche Buchungen am selben Tag bleiben zwei. Gibt es auf dem Konto schon eine Buchung mit gleichem Datum und Betrag aus einer anderen Quelle (z. B. camt), weist hocX auf ein mögliches Duplikat hin. Haben Zeilen Fehler (alle werden aufgeführt), geht die Saldo-Kontrolle nicht auf oder gibt es mögliche Duplikate, liest hocX erst nach dem Häkchen **Hinweise geprüft – trotzdem einlesen** ein; fehlerhafte Zeilen werden nie eingelesen. Gutschrift und Belastung gehören zusammen: eine Gutschrift mit Minus ist ein Fehler, eine Belastung zählt als Abgang, ob mit oder ohne Minus. Die Zuordnung steht als Tabelle je **Spalte in der Datei** mit **Beispiel** und **Feld in hocX**. Ein **Datum ohne Jahr** («4.1.», «Sa 3.1.») nimmt das Jahr aus dem Wochentag, wenn dieser eindeutig ein nahes Jahr ergibt; sonst wählt ihr in der Vorschau das **Jahr für Daten ohne Jahr** – ohne Wahl liest hocX nichts ein. Mit **Zuordnung für dieses Konto merken** (Standard an) ist die Zuordnung beim nächsten Mal schon gewählt. Danach läuft derselbe Abgleich wie bei camt.

Unter **Einstellungen** schaltet ihr je Buch die **Vollautomatik** ein: Beim Import bucht hocX dann die sicheren Treffer selbst. Jede automatische Buchung ist gekennzeichnet und lässt sich mit **Rückgängig** wieder stornieren (nur im offenen Geschäftsjahr).

## Überzahlungen und Guthaben {#guthaben}

Zahlt jemand mehr als offen ist, fragt hocX beim **Bestätigen** im Bankabgleich, was mit dem Rest geschehen soll (**Überzahlung bestätigen**):

- **Guthaben des Zahlers** (Vorschlag): Der Rest liegt auf dem Konto **Vorauszahlungen/Guthaben** (das Konto legt hocX beim ersten Mal an; es ist weder Ertrag noch Aufwand – auch im einfachen Kassenbuch). Bestätigt ihr mehrere Zeilen auf einmal, wählt hocX das Guthaben.
- **Rückzahlung**: Der Rest wird als Zeile in einen **Zahlungsauftrag** (Entwurf) übernommen, an die IBAN aus dem Kontoauszug; Name und Adresse kommen aus der Rechnung. Wird die Belastung später importiert, gleicht hocX sie über den Zahlungsauftrag selbst ab.
- **Einnahme behalten (Spende)**: Der Rest wird als Einnahme auf **Spenden** gebucht.

In den Einstellungen des Bankabgleichs legt ihr mit **Kleine Überzahlungen als Einnahme bis** fest, bis zu welchem Betrag hocX ohne Rückfrage eine Einnahme bucht (Standard: leer = immer fragen).

Im Reiter **Guthaben** unter **Kasse › Rechnungen** stehen alle offenen Guthaben mit der offenen Summe oben. Je Zeile steht die naheliegendste Aktion direkt (**Verrechnen**, wenn es eine offene Rechnung desselben Zahlers gibt, bzw. **Zurücknehmen** bei einer vorgesehenen Rückzahlung), der Rest im Menü. Je Guthaben wählt ihr **Guthaben verrechnen** (mit einer offenen Rechnung desselben Zahlers; zuerst werden Mahngebühren getilgt, ein Rest bleibt als Guthaben), **Zurückzahlen** (Zeile in einem Zahlungsauftrag; **Rückzahlung zurücknehmen**, solange der Auftrag nicht heruntergeladen ist) oder **Als Einnahme behalten** (mit Grund). Öffnet ihr eine Rechnung eines Zahlers mit Guthaben, zeigt hocX den Hinweis und den Knopf **Guthaben verrechnen**. Macht ihr im Bankabgleich die Zeile mit der Überzahlung rückgängig, fällt ein noch offenes Guthaben weg; ein bereits verwendetes müsst ihr zuerst zurücknehmen.

## Erinnerungen {#erinnerungen}

Im Reiter **Erinnerungen** unter **Kasse › Rechnungen** schlägt hocX für überfällige Rechnungen Zahlungserinnerungen vor. Ihr sendet einzelne mit **Ausgewählte senden** oder alle mit **Alle senden**; mit **Verwerfen** entfernt ihr einen Vorschlag.

In den Einstellungen des Bankabgleichs (**Bankabgleich und Erinnerungen**, Abschnitt **Erinnerungen**) legt ihr je Buch die **Anzahl Stufen** fest (1 bis 3). Je Stufe steht eine eigene Karte mit **Tage nach Fälligkeit** und **Gebühr (CHF)**; die Tage müssen von Stufe zu Stufe grösser werden, sonst nennt hocX die Stufe und speichert nicht. Die Stufen heissen: eine Stufe ist die **Zahlungserinnerung**, bei zwei Stufen folgt die **Letzte Mahnung**, bei drei Stufen **1. Mahnung** und **Letzte Mahnung**. Unter **Neue Zahlungsfrist je Mahnung (Tage)** (Standard 10) steht die Frist, die jede Erinnerung bzw. Mahnung nennt; die nächste Stufe kommt erst, wenn diese Frist abgelaufen ist. Ihr wählt auch, ob hocX sie automatisch per E-Mail versendet. hocX erinnert nicht, wenn gerade eine Zahlung zur Rechnung eingegangen ist oder ein offener Auszugsposten zur Referenz besteht.

**Mahnsperre:** Bei einer offenen Rechnung setzt ihr mit **Mahnsperre** einen Grund (z. B. vereinbarte Ratenzahlung) und optional ein Datum **Gesperrt bis und mit**; solange schlägt hocX für diese Rechnung keine Erinnerung vor und versendet keine. **Sperre aufheben** hebt sie wieder auf. Eine Sperre lässt sich auch für einen Geschäftspartner als Zahler setzen (Recht «Geschäftspartner verwalten»); sie gilt dann für alle seine Rechnungen, und die Rechnung zeigt «Mahnsperre über den Zahler». Gesperrte Vorschläge tragen in der Liste den Hinweis **gesperrt** (mit dem Grund), lassen sich nicht auswählen und werden nicht versendet. Hat ein Empfänger keine E-Mail-Adresse, haltet ihr mit **Per Post versendet** fest, dass ihr die Erinnerung per Brief geschickt habt; damit gilt die neue Frist und die nächste Stufe wird möglich.

**Mahngebühren:** Je Stufe könnt ihr in ihrer Karte unter **Gebühr (CHF)** einen festen Betrag in CHF eintragen (leer = keine Gebühr, das ist der Standard). Die Gebühr hat keine MWST und es gibt keinen Verzugszins. Sobald eine Stufe mit Gebühr versendet ist (per E-Mail, automatisch, mit **Per Post versendet** oder **Briefe drucken**), schlägt hocX sie auf die Rechnung: der offene Betrag steigt, und das Mahnschreiben nennt die Gebühr und den neuen offenen Betrag im QR-Zahlteil. In der Liste zeigt **+ Gebühr …**, welche Gebühr mit dem Versand dazukommt. Zahlungen tilgen zuerst die offenen Gebühren, dann die Rechnung (Art. 85 OR) – auch im Bankabgleich; zahlt jemand nur den ursprünglichen Rechnungsbetrag, schlägt hocX die Zeile unter **Zu prüfen** vor («Rechnungsbetrag ohne Mahngebühr bezahlt»), und es bleibt die Gebühr offen. Eine Gutschrift mindert nur die Rechnung, nie die Gebühren. Mit **Gebühren erlassen** in der Rechnung erlasst ihr die offenen Gebühren mit Grund; bezahlte Gebühren bleiben. Ein Storno erlässt offene Gebühren mit. Doppelte Buchhaltung: «Debitoren an Mahngebühren» beim Versand; einfaches Kassenbuch: Einnahme auf **Mahngebühren** erst bei der Zahlung. Das Konto **Mahngebühren** legt hocX beim ersten Mal selbst an.

**Als Verlust ausbuchen:** Ist die letzte Mahnstufe versendet und die Rechnung noch offen, bucht ihr den offenen Betrag (Rechnung und Mahngebühren) in der Rechnung mit **Als Verlust ausbuchen** aus – mit Grund und Bestätigung mit dem zweiten Faktor. Die Rechnung steht danach auf **Als Verlust ausgebucht**; Zahlungen, Gutschriften und Mahnungen sind nicht mehr möglich. Doppelte Buchhaltung: hocX bucht den Nettoanteil und die Gebühren auf **Debitorenverluste** (das Konto legt hocX beim ersten Mal an) und mindert die MWST anteilig (Entgeltsminderung, erscheint in der MWST-Auswertung im Datum der Ausbuchung); im einfachen Kassenbuch ändert sich nur der Status. In einer bereits abgerechneten MWST-Periode ist keine Ausbuchung möglich. Mit **Ausbuchung stornieren** (Grund, zweiter Faktor) ist die Rechnung wieder offen; alle Buchungen gehen spiegelbildlich zurück. Eine Zahlung lässt sich im Bankabgleich erst rückgängig machen, wenn die Ausbuchung storniert ist.

**Mahnschreiben:** Per E-Mail verschickt hocX ein eigenes **Schreiben** (Zahlungserinnerung, 1. Mahnung oder Letzte Mahnung) mit Rechnungsbetrag, allfälligen Mahngebühren, bereits bezahltem Betrag, **offenem Betrag** und der neuen Frist, mit QR-Zahlteil über den offenen Betrag; die Originalrechnung hängt an. Der Text richtet sich nach der Stufe; die letzte Mahnung bietet eine Ratenzahlung an. Im Reiter **Erinnerungen** zeigt jede Zeile die Stufe als farbiges Abzeichen, die Tage seit Fälligkeit und «ohne E-Mail, geht per Post». **Schreiben** öffnet das PDF; **Per Post versendet** und **Verwerfen** stehen im Menü der Zeile. **Alle … senden** und **… ausgewählte senden** fragen vorher nach (mit Liste und Zahl der Schreiben mit Mahngebühr); danach nennt hocX, was gesendet und was übersprungen wurde (z. B. Mahnsperre, ohne E-Mail). **Briefe drucken** erstellt für die Erinnerungen an Empfänger ohne E-Mail ein Sammel-PDF (je Schreiben und Originalrechnung) für den Briefversand – mit zweitem Faktor, wie der Sammeldruck der Rechnungen.

## Kassenübergabe {#kassenuebergabe}

Wenn der Kassier wechselt oder der Revisor die Kasse prüft, hält der **Kassenübergabe-Assistent** den Stand fest. Ihr findet ihn unter **Kasse › Kassenübergabe**.

Mit **Übergabe starten** wählt ihr den **Stichtag** und tragt die **übergebende** und die **übernehmende Person** ein. hocX rechnet daraufhin den Saldo jedes Geldkontos (Kasse, Bank) zum Stichtag unabhängig aus den Buchungen aus und **friert ihn ein**. Der Assistent führt euch durch drei Schritte: **Starten**, **Stand prüfen** und **Bestätigen**.

Im Schritt **Stand prüfen** seht ihr je Geldkonto den eingefrorenen Stand, den aktuellen Stand und die Abweichung. Weicht etwas ab (zum Beispiel wegen einer nachgetragenen Buchung), erscheint ein Hinweis und ihr berechnet den Stand mit **Stand neu berechnen** neu. Im Feld **Bemerkung** haltet ihr Differenzen oder Hinweise fest.

Im Schritt **Bestätigen** bestätigen **beide Seiten** den eingefrorenen Stand mit **Bestätigen**; hocX hält fest, wer wann bestätigt hat. Sobald beide bestätigt haben, ist die Übergabe **abgeschlossen und unveränderlich**. Eine noch offene Übergabe könnt ihr mit **Übergabe abbrechen** verwerfen. Die Kassenübergabe funktioniert für das einfache Kassenbuch und für die doppelte Buchhaltung.

## Lieferantenrechnungen (Kreditoren) {#lieferantenrechnungen}

Unter **Kasse › Lieferantenrechnungen** erfasst ihr Rechnungen, die eure Organisation von Lieferanten erhält, und führt sie als offene Posten, bis sie bezahlt sind. Der Reiter erscheint, wenn eure Organisation die Funktionen Finanzen und Geschäftspartner hat. Lesen dürfen alle mit «Finanzen ansehen», erfassen und bezahlen alle mit «Finanzen verwalten» (dazu «Geschäftspartner sehen», um den Lieferanten zu wählen).

**Lieferantenrechnung erfassen**

1. **Lieferantenrechnung erfassen** wählen. Links den Beleg in die Fläche ziehen, mit **Datei wählen** hochladen oder mit **Fotografieren** aufnehmen (PDF, JPG oder PNG). Auf dem Smartphone wechselt ihr oben zwischen **Beleg** und **Angaben**.
2. hocX liest den Beleg **lokal** (ohne externe KI) und schlägt Felder vor: Rechnungsnummer, Rechnungsdatum, Fälligkeit, Betrag sowie IBAN und Referenz aus dem QR-Zahlteil. Während der Beleg gelesen wird, könnt ihr schon ausfüllen; was ihr eingebt, wird nicht überschrieben. Vorgeschlagene Felder sind getönt und tragen die Markierung **Vorschlag**; mit **Vorschläge verwerfen** setzt ihr sie zurück. Passt die IBAN zu einem Lieferanten im Stammsatz, steht «Erkannt über IBAN». Erkennt hocX keinen Text, erfasst ihr die Angaben von Hand oder wählt **Nochmals lesen**.
3. Im Abschnitt **Lieferant** den Geschäftspartner wählen (Rolle Lieferant oder Kreditor). Fehlt er, legt ihr ihn über **Neuer Geschäftspartner** an.
4. Unter **Rechnung** Rechnungsnummer, Betrag, Rechnungsdatum und **Fällig am** prüfen, unter **Zahlungsangaben** IBAN, Referenz bzw. Mitteilung und eine allfällige Skonto-Bedingung.
5. Unter **Aufteilung** die Zeilen erfassen (Text, Betrag, Aufwandkonto, optional Termin und Projekt; ist das Buch MWST-pflichtig, auch den MWST-Satz). Die Kontrollzeile zeigt grün «Summe der Zeilen … · Rechnungsbetrag … ✓» oder rot den fehlenden Betrag («Es fehlen …»); bei einer Differenz ist **Erfassen** gesperrt.
6. Unter **Ablage** optional eine Notiz, dann **Als Entwurf speichern** oder **Erfassen**: Mit «Erfassen» wird die Rechnung zum offenen Posten.

Ist dieselbe Rechnung desselben Lieferanten schon erfasst, zeigt der Entwurf «Diese Rechnung ist wohl schon erfasst» mit Nummer und Erfassungsdatum; mit **Öffnen** seht ihr die bestehende Rechnung. Weicht die IBAN vom Stammsatz des Lieferanten ab, weist hocX darauf hin; für die Rechnung gilt die erfasste IBAN, der Stammsatz bleibt unverändert.

Beträge erfasst ihr **brutto**, so wie sie auf der Rechnung stehen. Bei einem MWST-pflichtigen Buch rechnet hocX die **Vorsteuer** je Satz aus dem Brutto-Betrag (Betrag × Satz / (100 % + Satz), auf den Rappen gerundet) und bucht sie auf das Konto «Vorsteuer». hocX erstellt keine MWST-Abrechnung.

Eine erfasste Rechnung ist **unveränderlich**. Ist etwas falsch, wählt ihr **Stornieren** (mit Grund) und erfasst die Rechnung neu. Dieselbe Rechnungsnummer desselben Lieferanten lässt sich nur einmal erfassen (Dubletten-Schutz); nach einem Storno ist sie wieder frei. Die Zahlungsangaben (Name, Adresse, IBAN) werden beim Erfassen in die Rechnung **kopiert** – eine spätere Änderung am Lieferanten ändert erfasste Rechnungen nicht.

**Buchung**

- Mit Buchhaltung (doppisch): beim Erfassen «Aufwand und Vorsteuer an Kreditoren», bei der Zahlung «Kreditoren an Bank».
- Ohne Buchhaltung (Kassenbuch): gebucht wird erst die Zahlung, aufgeteilt auf die Aufwandkonten der Zeilen (und die Vorsteuer). Teilzahlungen werden fortlaufend aufgeteilt; bei voller Zahlung stimmt jede Zeile auf den Rappen.

**Offene Posten**

Die Kacheln zeigen **Offen**, **Diese Woche fällig**, **Überfällig** und **Bezahlt** im laufenden Jahr. Die Reiter **Offen**, **Im Zahlungsauftrag**, **Bezahlt**, **Entwurf**, **Storniert** und **Alle** tragen die Anzahl Rechnungen des Buchs. Darunter sucht ihr nach Lieferant oder Nummer, filtert nach **Fälligkeit** (alle, überfällig, diese Woche) und schaltet zwischen **Liste** und **Je Lieferant** (mit offenem Betrag je Lieferant) um. Die Spalte **Fällig** nennt den Abstand in Worten: unter 7 Tagen gelb, überfällig rot; überfällige offene Rechnungen tragen den Status **Überfällig**. Unter der Tabelle steht das Total von Betrag und Offen.

Wer nur lesen darf, sieht den Hinweis «Nur Lesen» und alle Rechnungen und Belege, aber keine Auswahl und keine Aktionen.

Eine geöffnete Rechnung zeigt oben Nummer, Status und Betrag, Lieferant, Rechnungsdatum, Fälligkeit und IBAN, dazu die Knöpfe **Zur Zahlung übernehmen** und **Stornieren**. Der **Verlauf** listet Erfassen, Freigabe, Übernahme in einen Zahlungsauftrag, Zahlungen und Storno; «Bezahlt» bleibt offen, bis der Kontoauszug eingelesen oder eine Zahlung erfasst ist. **Stornieren** fragt nach einem Grund: Der offene Posten fällt weg, Beleg und Eintrag bleiben im Verlauf.

**Bezahlen**

- Rechnungen in der Liste anhaken (oder alle mit dem Kästchen im Tabellenkopf) und **Zur Zahlung übernehmen** wählen; **Auswahl aufheben** leert die Auswahl. Rechnungen, die schon in einem Auftrag stehen, lassen sich nicht nochmals wählen.
- Der Dialog hat drei Abschnitte: **Was** (die Rechnungen), **Wie** (**Belastungskonto**, Ausführungsdatum und **Neuer Auftrag** oder **Zu Entwurf hinzufügen**) und **Prüfen** (Anzahl Zahlungen und Summe). Auffälligkeiten (z. B. «IBAN fehlt», «Adresse unvollständig») stehen in der Zeile, mit **Partner ergänzen** direkt zum Geschäftspartner; solche Zeilen sind abgewählt und werden ausgelassen. Für einen neuen Auftrag erfasst ihr zusätzlich Bezeichnung, Auftraggeber und IBAN des Organisationskontos. Mit **Auftrag erstellen** übernimmt hocX die gewählten Rechnungen in den [Zahlungsauftrag](#zahlungsauftraege). Zeilen aus Lieferantenrechnungen sind im Zahlungsauftrag gesperrt; entfernen könnt ihr sie.
- hocX überweist nichts selbst. **Bezahlt** ist eine Rechnung erst, wenn der Kontoauszug im [Bankabgleich](#bankabgleich) die Belastung zeigt (hocX erkennt sie an der Zahlungsauftrag-Zeile, der Referenz oder an IBAN und Betrag) oder wenn ihr **Zahlung von Hand erfassen** wählt.
- Eine von Hand erfasste Zahlung macht ihr in der Rechnung mit **Rückgängig** rückgängig; Zahlungen aus dem Kontoauszug über den Bankabgleich. Die Buchungen einer Lieferantenzahlung lassen sich im Kassenbuch nicht direkt ändern.

**Vorsteuer laut Beleg**

hocX rechnet die Vorsteuer je Satz aus dem Brutto-Betrag. Steht auf dem Beleg ein leicht anderer Betrag (weil der Lieferant je Zeile oder auf 5 Rappen rundet), tragt ihr ihn unter **Vorsteuer laut Beleg** ein. Erlaubt sind wenige Rappen Abweichung: höchstens 5 Rappen oder 1 Rappen je Zeile dieses Satzes, wenn das mehr ist. Gebucht wird dann der Betrag laut Beleg.

**Skonto und Abschreibung**

- Unter **Skonto (%)** und **Skonto bis** haltet ihr die Skonto-Bedingung des Lieferanten fest (z. B. 2 % bis zehn Tage nach Rechnungsdatum). Übernehmt ihr die Rechnung bis zu diesem Tag in einen Zahlungsauftrag, zieht hocX das Skonto vom Zahlbetrag ab; der Bankabgleich bucht dann Zahlung und Skonto zusammen.
- Bei **Zahlung von Hand erfassen** könnt ihr ein **Skonto** angeben – nur zur Restzahlung (Zahlung + Skonto = offener Betrag).
- Mit **Rest abschreiben** (mit Grund) bucht ihr einen verbleibenden Restbetrag ohne Zahlung aus, etwa wenn der Lieferant auf einen Rest verzichtet.
- Skonto und Abschreibung mindern **Aufwand und Vorsteuer anteilig** (Vorsteuerkorrektur). Mit Buchhaltung bucht hocX «Kreditoren an Aufwand und Vorsteuer», ohne Buchhaltung wird die Aufteilung der Zahlungen angepasst. Beides lässt sich in der Rechnung mit **Rückgängig** zurücknehmen.

**Vorsteuer je Satz**

**MWST-Datum.** Liegt das Rechnungsdatum in einer abgeschlossenen bzw. abgerechneten Periode (abgeschlossenes Geschäftsjahr oder «MWST abgerechnet bis»), erfasst hocX die Rechnung trotzdem. Das Rechnungsdatum bleibt (Beleg, Fälligkeit, Anzeige); das MWST-Datum ist der erste offene Tag danach. Mit Buchhaltung bucht hocX Aufwand und Vorsteuer an diesem Tag; die Vorsteuer-Auswertung zählt die Rechnung an diesem Tag. Ohne Buchhaltung (Kassenbuch) bucht hocX wie bisher mit der Zahlung. Der Editor zeigt das beim Rechnungsdatum an, die Detailansicht nennt das **MWST-Datum**. Skonto und Abschreibungen mit einem Datum in einer solchen Periode bucht hocX ebenfalls am ersten offenen Tag danach.

Unter **Vorsteuer** seht ihr die Vorsteuer je Satz und Zeitraum: erfasste Lieferantenrechnungen nach MWST-Datum (sonst Rechnungsdatum), abzüglich Skonto, Abschreibungen und Stornos nach ihrem Datum. Ohne Buchhaltung (Kassenbuch) bucht hocX die Vorsteuer erst mit der Zahlung; die Auswertung zählt trotzdem nach MWST-Datum bzw. Rechnungsdatum. Eine MWST-Abrechnung erstellt hocX nicht.

**Vier-Augen-Prinzip**

Unter **Einstellungen** schaltet ihr das **Vier-Augen-Prinzip** je Buch ein (Standard aus; nur mit dem Recht «Einstellungen verwalten»). Dann gibt eine **andere** Person jede erfasste Rechnung mit **Freigeben** frei, bevor sie in einen Zahlungsauftrag darf.

**Privatpersonen als Lieferant**

Adresse und IBAN einer Privatperson sind Kontaktdaten: ihr seht sie nur mit dem Recht «Kontaktdaten ansehen» und zweitem Faktor. Ohne dieses Recht lässt sich eine solche Rechnung nicht in einen Zahlungsauftrag übernehmen.

## Zahlungsaufträge (pain.001) {#zahlungsauftraege}

Mit **Zahlungsaufträgen** stellt ihr ausgehende Zahlungen (z. B. an Lieferanten oder für Rückerstattungen) zusammen und ladet sie als **pain.001-Datei** (ISO 20022, Format der Banken) herunter. Ihr findet sie unter **Kasse › Zahlungsaufträge**.

hocX sendet **nichts** an die Bank: Die erzeugte Datei ladet ihr **selbst** in euer E-Banking hoch und gebt die Zahlungen dort frei.

So geht ihr vor:

1. **Neuer Zahlungsauftrag:** Bezeichnung, Auftraggeber (eure Organisation), IBAN des Organisationskontos und – wenn gewünscht – ein Ausführungsdatum erfassen. Optional könnt ihr ein Geldkonto zuordnen.
2. **Zahlung von Hand:** Je Empfänger Name und Adresse, IBAN oder QR-IBAN und den Betrag erfassen. Als **Referenz** wählt ihr:
   - **QR-Referenz (QRR)** mit einer QR-IBAN (die 27-stellige Referenz von der QR-Rechnung des Empfängers),
   - **Creditor Reference (SCOR)** mit einer normalen IBAN (die `RF…`-Referenz), oder
   - **Ohne Referenz / Mitteilung** mit einer freien Mitteilung.
3. **pain.001 herunterladen:** hocX erzeugt die Datei und ihr ladet sie im E-Banking hoch.

Ein geöffneter Auftrag zeigt unter dem Titel das Ausführungsdatum und das Geldkonto. Je Zahlung stehen Empfänger, **Herkunft** («aus Lieferantenrechnung» oder «von Hand»), IBAN und Betrag, darunter die Anzahl Zahlungen und die Summe. Zahlungen aus Lieferantenrechnungen öffnet ihr mit **Rechnung öffnen**; weitere Rechnungen holt ihr mit **Aus Lieferantenrechnungen hinzufügen**. Nach dem Herunterladen nennt der Hinweis Datum und Uhrzeit; die Zahlungen sind dann gesperrt und werden mit dem Kontoauszug «bezahlt» – die Datei holt ihr mit **Erneut herunterladen** nochmals.

hocX prüft dabei jede IBAN (Prüfziffer) und die Referenz; Beträge sind immer in Rappen genau. Für Release 1.18 sind Zahlungen in **CHF** mit IBAN/QR-IBAN aus der **Schweiz oder Liechtenstein** möglich.
