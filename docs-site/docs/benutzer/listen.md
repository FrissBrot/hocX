# Listen

Unter *Ablage → Listen* pflegt die Organisation frei aufgebaute Tabellen mit bis zu 20 Spalten,
z. B. eine Vorstandsliste (Funktion, Person), eine Ämtliliste oder ein Inventar. Die Seite steht
allen offen, die Protokolle bearbeiten dürfen.

## Liste anlegen {#anlegen}

*Neue Liste* öffnet den Dialog: links Name, optional eine Beschreibung und die Spalten, rechts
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

## Datentypen {#datentypen}

Jede Spalte hat einen von vier Datentypen:

| Datentyp | Inhalt |
|---|---|
| **Text** | freier Text, z. B. «Kassier» oder «Zelt 3» |
| **Eine Person** | eine Person aus den Mitgliedern |
| **Mehrere Personen** | mehrere Personen aus den Mitgliedern |
| **Termin** | ein Verweis auf einen Termin |

Personen- und Termin-Spalten bleiben mit dem Mitglied bzw. Termin verbunden: eine
Namensänderung erscheint automatisch. Zeilen, in denen eine Person oder ein Termin noch fehlt,
zählt der Filter *Nicht zugewiesen*.

Wird der Datentyp einer Spalte nachträglich geändert, leert hocX die bisherigen Werte dieser
Spalte, weil sie zum neuen Typ nicht mehr passen. Der Dialog weist darauf hin und bietet
*Rückgängig* an; vor dem Speichern fragt hocX noch einmal nach.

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
gestaltet mit den Vorlagen aus dem [Document Studio](dokumente.md).

## Gruppen für die Statistik {#gruppen-statistik}

Mit dem Schalter *Quelle der Gruppenstatistik* im Listenformular wird eine Liste zur Quelle der
Gruppen in der [Statistik](statistik.md#gruppen). Ihre Einträge (Text in einer der Spalten)
gelten dann als Gruppennamen; gezählt werden Termine, deren Tag einem Eintrag entspricht. Der Name
der Liste spielt keine Rolle mehr.

## Löschen {#loeschen}

Eine Liste lässt sich nur löschen, solange kein Baustein und kein Protokoll mehr auf sie
verweist. Sonst nennt hocX die betroffenen Bausteine und Protokolle. Dort die Verknüpfung
entfernen oder die Liste stattdessen auf *inaktiv* stellen. Inaktive Listen bleiben mit allen
Einträgen erhalten.
