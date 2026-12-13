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

Unter **Einstellungen** legt **Standard-Lesekreis** fest, welchen [Lesekreis](rollen.md#lesekreise)
neu erstellte Protokolle dieser Vorlage übernehmen.

### Anwesenheit an den Terminen {#anwesenheit}

Ebenfalls unter **Einstellungen**: **Anwesenheit erfassen, auch ohne Anwesenheitsblock**,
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
