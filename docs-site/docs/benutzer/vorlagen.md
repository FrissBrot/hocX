# Zyklen & Vorlagen

## Jahreszyklus

Ein **Jahreszyklus** teilt die Zeit in Jahre (z. B. Scharjahr) und liefert
Platzhalter, die in Vorlagen verwendet werden können:

- `{cycle_name}`
- `{cycle_year_start}`
- `{cycle_year_end}`

Diese Platzhalter lassen sich in Elementtiteln und Blocktexten einsetzen (z. B.
`"SOLA {cycle_year_start}"`), sodass ein wiederkehrender Programmpunkt nicht jedes Jahr
neu angelegt werden muss – die Auflösung passiert automatisch beim Erstellen eines
Protokolls aus der Vorlage.

Eine neue Vorlage verwendet den [Hauptzyklus](zyklen.md#hauptzyklus). Die Auswahl erscheint nur,
wenn es mehr als einen Jahreszyklus gibt. Wie du einen Jahreszyklus mit einer Vorlage (Kalenderjahr,
Scharjahr, Saison, Geschäftsjahr) anlegst, steht unter [Jahreszyklus → Vorlagen](zyklen.md#vorlagen).

## Vorlagen {#vorlagen}

Eine **Vorlage** (`Templates`) definiert den Aufbau eines Protokolltyps:

- **Elemente** entsprechen Traktanden/Abschnitten.
- Jedes Element enthält **Blöcke**: Text, Tabelle (`form`), Matrix, Terminliste
  (`event_list`), Bilder, Todos, Anzeige-Inhalte.
- Elemente/Blöcke können sich **pro Termin** oder **pro Todo** wiederholen
  (`repeat_source`).
- Tabellenzeilen können optional fest mit einer Zeile aus einer zentralen [Stammliste](listen.md)
  verknüpft werden ("Zeile aus Liste", siehe [Listen](listen.md#verknuepfen)) – Änderungen an der Liste spiegeln sich dann live
  im Protokoll, solange es nicht abgeschlossen ist.

Änderungen an einer Vorlage wirken sich **nur auf künftig daraus erstellte Protokolle**
aus, nie rückwirkend auf bestehende (siehe [Snapshot-Prinzip](erste-schritte.md)).

### Vorlagen-Einstellungen {#einstellungen}

Der Knopf **Einstellungen** im Kopf einer Vorlage öffnet die **Vorlagen-Einstellungen** (nur mit
dem Recht, Vorlagen zu verwalten). Links stehen die Bereiche, jeweils mit einer kurzen
Zusammenfassung; auf dem Smartphone stehen sie als Reiter oben. Mit den Pfeiltasten wechselst du
zwischen den Bereichen.

- **Allgemein**: **Name der Vorlage**, **Beschreibung** und **Jahreszyklus** (erscheint nur bei
  mehr als einem Zyklus; ohne Zyklus gilt das Kalenderjahr).
- **Nummer & Titel**: die Muster für Protokollnummer und Titel, siehe
  [Nummer und Titel](#muster).
- **Zugriff**: **Standard-Lesekreis** (welchen [Lesekreis](rollen.md#lesekreise) neu erstellte
  Protokolle übernehmen), **Klassifizierung neuer Protokolle** («Intern» oder «Vertraulich») und
  **Trotzdem «Intern» lassen**. Erlaubt die Organisation diese Ausnahme nicht (Zugriff ›
  Sicherheit), ist der Schalter gesperrt. Tiefer einstufen oder die Ausnahme einschalten
  bestätigst du beim Speichern mit dem zweiten Faktor; das wird zuerst gespeichert, bricht man
  die Bestätigung ab, bleibt alles unverändert.
- **Pendenzen & Ablauf**: **Fälligkeit von Pendenzen** (nur Termine mit diesem Tag stehen zur
  Auswahl) und **Nächstes Protokoll automatisch erstellen**.
- **Anwesenheit**: siehe [Anwesenheit an den Terminen](#anwesenheit).

Geänderte Bereiche bekommen einen Punkt, unten steht «Alles gespeichert» oder wie viele Bereiche
geändert sind. **Speichern** speichert alle Bereiche zusammen. Schliesst du den Dialog mit
Änderungen (Abbrechen, ✕ oder Klick daneben), fragt hocX **Änderungen verwerfen?**; mit **Weiter
bearbeiten** bleibt der Entwurf erhalten.

### Nummer und Titel {#muster}

Neue Protokolle bekommen ihre Nummer und – wenn das Titelfeld beim Erstellen leer bleibt – ihren
Titel nach den Mustern der Vorlage. Ist die **Protokollnummer** leer, gibst du die Nummer beim
Erstellen selbst ein; ist der **Titel** leer, gilt das Sitzungsdatum.

**Neue Vorlagen** (neu angelegt, aus einem Startpunkt oder als Kopie einer Vorlage ohne Muster)
zählen pro Zyklus:

- Nummer `[cycle_yyyy_start]/[n_cycle]`, z. B. «2026/3»
- Titel `{vorlage} {n_cycle} – {date:DD.MM.YYYY}`, z. B. «Vorstandssitzung 3 – 12.12.2026»

Ohne Zyklus zählt hocX im Kalenderjahr (im Januar beginnt also «2027/1»). Bestehende Vorlagen
behalten ihre Muster. Ist ein Feld leer, zeigt der Dialog den Vorschlag und was er ergäbe; mit
**Übernehmen** setzt du ihn ein. Kopien und Importe übernehmen die Muster der Quelle.

Der Kasten **Nächstes Protokoll** und die Zeile «ergibt: …» unter jedem Feld zeigen live, was die
Muster für ein Protokoll mit heutigem Datum ergeben. Die Chips unter den Feldern fügen einen
Platzhalter an der Cursorposition ein; **Alle Platzhalter ansehen** zeigt die Liste mit
Beispielwerten.

| Platzhalter | Bedeutung |
|---|---|
| `[vorlage]` | Name der Vorlage (folgt Umbenennungen) |
| `[n]` | Alle Protokolle dieser Vorlage |
| `[n_year]` | Im Kalenderjahr |
| `[n_month]` | Im Monat |
| `[n_cycle]` | Im Zyklus, über alle Vorlagen des Zyklus |
| `[n_cycle_all]` | Im Zyklus, über alle Vorlagen |
| `[cycle_yyyy_start]` | Startjahr des Zyklus |
| `[cycle_yyyy_end]` | Endjahr des Zyklus |
| `[date:DD.MM.YYYY]` | Sitzungsdatum |
| `[date:DD.MM.YY]` | Sitzungsdatum, Jahr zweistellig |
| `[date:DD.MM]` | Tag und Monat |
| `[date:YYYY-MM-DD]` | Sitzungsdatum (JJJJ-MM-TT) |
| `[yyyy]`, `[yy]` | Jahr, Jahr zweistellig |
| `[mm]`, `[m]` | Monat zweistellig, Monat |
| `[dd]`, `[d]` | Tag zweistellig, Tag |

Eckige und geschweifte Klammern funktionieren beide, die Schreibweise ist egal
(`{date:dd.mm.yyyy}` wirkt wie `[date:DD.MM.YYYY]`). Ein unbekannter Platzhalter wird sofort
rot markiert («Unbekannter Platzhalter {datum}. Meinst du {date:DD.MM.YYYY}?»); **Ersetzen**
übernimmt den Vorschlag. Ein Muster mit unbekanntem Platzhalter lässt sich nicht speichern; ältere,
bereits gespeicherte Muster bleiben, wie sie sind.

### Anwesenheit an den Terminen {#anwesenheit}

Unter **Einstellungen**, Bereich **Anwesenheit**: **Anwesenheit erfassen, auch ohne Anwesenheitsblock**,
**Eingeladen (zusätzlich zu den Teilnehmenden)** und **Abmelden bis**. Sie gelten als Vorgabe
für die Termine der Protokolle dieser Vorlage und lassen sich am Termin ändern (siehe
[Anwesenheit am Termin](termine.md#anwesenheit)). Mit einem Anwesenheitsblock in der Vorlage
wird die Anwesenheit immer erfasst.

## Bausteinbibliothek {#bausteine}

Unter *Bausteine* liegen wiederverwendbare Elemente mit ihren Blöcken. Ein Baustein lässt sich in
mehrere Vorlagen einfügen; Änderungen am Baustein gelten für künftig erstellte Protokolle. Ist ein
Baustein mit einer [Stammliste](listen.md#verknuepfen) verknüpft, lässt sich diese Liste nicht
löschen, solange die Verknüpfung besteht.

## Bussenliste {#bussenliste}

Der Baustein **Bussenliste** zeigt im Protokoll und im PDF die Bussen aller Mitglieder. Anlegen,
einstellen (Konto, Zeitraum, nur offene, nach Person) oder als Baustein aus der Bibliothek in eine
Vorlage einfügen kann ihn deshalb nur, wer Zugriff auf die Finanzen hat (Berechtigung
«Kassenbuch ansehen»).
Titel und Darstellung ändern und den Baustein entfernen geht auch ohne.

Das PDF zeigt dieselben Bussen wie der Editor: die Bussen dieses Protokolls und – je nach
Einstellung «Offene Bussen aus früheren Protokollen» – die noch offenen Bussen früherer Protokolle
sowie die hier einkassierten oder gelöschten. Im PDF stehen sie in derselben Tabelle, die Spalte
«Protokoll» nennt jeweils das Protokoll, in dem die Busse entstand. Im PDF erscheinen nur Bussen
aus abgeschlossenen Protokollen, weil es alle Leser sehen. Wer Entwürfe sehen darf, sieht im Editor
eines offenen Protokolls zusätzlich Bussen aus noch nicht abgeschlossenen Protokollen; sie tragen
den Hinweis «nicht im PDF – aus einem Entwurf».

## Bussentarif {#bussentarif}

Über *Bussentarif* in der Vorlage legt man fest, welche Bussen die Anwesenheitsblöcke dieser
Vorlage verwenden: den Tarif der Organisation (*Finanzen › Bussen*) oder einen eigenen Tarif nur für
diese Vorlage. Änderungen gelten sofort für alle offenen Protokolle der Vorlage; bereits erfasste
Bussen behalten ihren Betrag. Mehr dazu unter [Finanzen & Bussen](finanzen.md).

## Anliegen und Traktanden {#anliegen}

Die sichtbaren Elemente einer Vorlage sind die Traktanden, unter die [Anliegen](anliegen.md)
eingeordnet werden. Die Vorlage braucht dafür keinen eigenen Block: Anliegen erscheinen
automatisch unter ihrem Traktandum, ohne Traktandum unter «Weitere Anliegen».

## Sitzungs-Design {#design}

Wie das PDF eines Protokolls aussieht (Titelseite, Kopf- und Fusszeile, Darstellung der Blöcke),
legt eine Dokumentvorlage im [Document Studio](dokumente.md#vorlagen) fest. Dort lässt sie sich im
[Visual Designer](dokumente.md#designer) in den Modi «Einfach», «Erweitert» oder «Experte»
anpassen.

## Teilnehmende einer Vorlage {#teilnehmende}

Über **Teilnehmende** in der Vorlage öffnet sich der Dialog **Teilnehmende wählen**. Wer hier
ausgewählt ist, steht in Protokollen dieser Vorlage zur Auswahl.

- **Suche:** «Name oder E-Mail suchen» findet Personen über Vor- und Nachname, Anzeigename oder
  E-Mail. Findet die Suche niemanden, steht «Niemand gefunden» mit dem Knopf «Suche zurücksetzen».
- **Filter:** «Alle», «Ausgewählt» und «Nicht ausgewählt», jeweils mit Anzahl.
- **Auswählen:** Haken in der Zeile. «Alle sichtbaren auswählen» und «Alle sichtbaren abwählen»
  wirken nur auf die Personen, die Suche und Filter gerade zeigen; ausgewählt werden dabei nur
  aktive Personen.
- **Anwesenheit:** Bei ausgewählten Personen schaltet der Knopf rechts zwischen «Anwesenheit» und
  «Ohne Anwesenheit». «Ohne Anwesenheit» heisst: die Person ist in Protokollen auswählbar, erscheint
  aber nicht in der Anwesenheitskontrolle.
- **Speichern:** Änderungen gelten erst mit «Speichern». Der Fuss zeigt, wie viele Personen
  ausgewählt sind, wie viele davon ohne Anwesenheit und wie viele Änderungen noch offen sind. Wer mit
  offenen Änderungen schliesst oder «Abbrechen» wählt, wird gefragt: «Änderungen verwerfen?» –
  «Weiter bearbeiten» kehrt zurück, «Verwerfen» behält die bisherige Auswahl.

Alles geht auch mit der Tastatur: Tab wechselt zwischen Suche, Filter, Massenaktionen und Zeilen,
die Pfeiltasten wählen den Filter, die Leertaste setzt den Haken, Enter schaltet die Anwesenheit um.
