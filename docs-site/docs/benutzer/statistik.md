# Statistik

hocX zeigt auf zwei Seiten Kennzahlen: die **Übersicht** (Startseite) mit dem, was gerade
ansteht, und die **Statistiken** mit Auswertungen über längere Zeit. Beide lesen dieselben Daten
wie die übrigen Seiten. Es gibt keine eigene Erfassung.

## Übersicht {#dashboard}

Die Startseite besteht aus Widgets, die du anpassen kannst. Was sie zeigen und wie du sie einstellst,
steht unter [Übersicht (Startseite)](uebersicht.md).

## Statistiken {#statistiken}

*Statistiken* (neben dem Dashboard) zeigt:

| Bereich | Inhalt |
|---|---|
| **Kennzahlen** | Protokolle ab der Nachbearbeitung (Nachbearbeitung oder Abgeschlossen), aktive Mitglieder, Todos (davon offen), Anzahl und Summe der Bussen je Währung |
| **Gruppen** | Termine je Gruppe und durchschnittliche Teilnehmerzahl, siehe [unten](#gruppen) |
| **Zeitverlauf** | Anwesenheit je Monat oder je Person, Einnahmen und Ausgaben je Monat und Konto |
| **Übersicht** | Todos erledigt/offen, Bussen nach Art, Bussen je Person (Top 10) |

Die Zeitreihen lassen sich auf die letzten 3, 6 oder 12 Monate einschränken. Beträge erscheinen
in der Währung der Organisation ([Einstellungen](einstellungen.md#finanzen)).

### Woher die Zahlen kommen {#herkunft}

- **Anwesenheit** stammt aus den Anwesenheitsblöcken der Protokolle, die in der **Nachbearbeitung** oder
  **Abgeschlossen** sind. Protokolle in Vorbereitung oder Sitzung zählen noch nicht, weil sich die Anwesenheit bis
  zur Sitzung ändern kann. Wer im Anwesenheitsblock steht, aber keinen Status hat, zählt als
  abwesend – in der Statistik, in den Kennzahlen und in der Anwesenheitsmatrix im Document Studio.
  Seit 1.16 zählen zusätzlich **Termine ohne Protokoll**, deren Anwesenheit abgeschlossen ist
  ([Anwesenheit am Termin](termine.md#anwesenheit)); Gäste zählen dort nur, wenn sie einen Status
  haben. Abmeldegründe erscheinen in keiner Auswertung.
- **Protokolle** zählt ebenfalls nur Protokolle in der Nachbearbeitung und abgeschlossene Protokolle.
- Wer nicht das Recht «Entwürfe ansehen» hat, sieht in allen Zahlen (Protokolle, Anwesenheit,
  Jahre, Bussen-Summen, Pendenzen) nur abgeschlossene Protokolle; Personen, die nur bestimmten
  Sitzungen zugeordnet sind, nur diese. Bussen-Summen bleiben anonym.
- **Todos** umfasst Todos aus Protokollen, freie Todos und Todos aus Abgaben.
- **Bussen** sind die Anwesenheitsbussen aus den Protokollen; begründet gelöschte Bussen zählen
  nicht.
- **Finanzen** sind die Buchungen der Konten. Sie erscheinen nur mit dem Recht, Finanzen zu sehen.

## Finanz-Diagramme {#finanzdiagramme}

Mit dem Recht, Finanzen zu sehen, zeigt der Bereich **Finanzen** zusätzlich Diagramme: den
**Jahresvergleich je Gruppe** (laufendes Jahr gegen das Vorjahr), den **Monatsverlauf** des
Ergebnisses, eine **Hochrechnung** aufs Jahresende bei gleichem Tempo, die **offenen und
überfälligen Posten** nach Fälligkeitsmonat und den **Saldo je Geldkonto**. Führt die Organisation
mehrere Bücher, lässt sich oben das Buch wählen oder eine konsolidierte Sicht über die Bücher der
doppelten Buchhaltung anzeigen. Die Diagramme rechnen mit denselben Zahlen wie die
[Jahresrechnung](finanzen.md) und zeigen nur Summen – nie einzelne Personen. Dieselben Diagramme
stehen als Block im Protokoll und als Baustein im Document Studio zur Verfügung; im abgeschlossenen
Protokoll und im PDF sind die Werte eingefroren.

Unter jedem Diagramm lässt sich mit **Werte als Tabelle** die genaue Zahlenreihe aufklappen. Beim
Jahresvergleich steht dort auch die **Veränderung** gegenüber dem Vorjahr; eine deutliche Zu- oder
Abnahme ist als **auffällig** markiert.

Oben lassen sich die Diagramme eingrenzen: Mit **Gruppe** wird eine einzelne Ertrags- oder
Aufwandgruppe gewählt – der Jahresvergleich zeigt dann deren Unterkonten, und Monatsverlauf wie
Hochrechnung beziehen sich nur auf diese Gruppe. Mit **Zeitraum** lässt sich statt des ganzen Jahres
ein Quartal betrachten (der Saldo je Geldkonto gilt dann zum Quartalsende). hocX rechnet die Summen
je gewählter Gruppe und Periode selbst, damit nie falsche Teilzahlen erscheinen. Diese beiden Filter
gelten je Einzelbuch; in der konsolidierten Sicht bleibt die Übersicht über das ganze Jahr.

### Jahresvergleich über die Jahre {#jahresvergleich-uber-die-jahre}

Unter den Finanz-Diagrammen zeigt **Jahresvergleich über die Jahre** die Einnahmen und Ausgaben je
Geschäftsjahr des gewählten Buchs. Sind alte Buchhaltungen im [Finanz-Archiv](finanzarchiv.md)
abgelegt, erscheinen diese Jahre zusätzlich – **schraffiert**, mit gestricheltem Rand, in der
Beschriftung als «(Archiv)» und in der Legende als **Archiv, ungeprüft**. Sie werden nie mit den
Jahren der Buchhaltung zusammengerechnet, auch wenn ein Jahr in beiden vorkommt. Mit dem Schalter
**Archiv-Jahre einbeziehen** lassen sie sich ausblenden. In der konsolidierten Sicht über mehrere
Bücher erscheint dieser Vergleich nicht.

## Gruppen {#gruppen}

Gruppen sind die Einträge einer [Stammliste](listen.md#gruppen-statistik), die im Listenformular
als **Quelle der Gruppenstatistik** markiert ist (z. B. eine Liste mit Stufen oder Teams). Gezählt
werden Termine, deren **Tag** genau einem Eintrag dieser Liste entspricht, und zwar je Zyklus:

- *Termine je Gruppe*: alle Termine mit diesem Tag, davon jene mit erfasster Teilnehmerzahl.
- *Ø Teilnehmer*: durchschnittliche Teilnehmerzahl der Termine, bei denen eine Zahl erfasst ist.

Über die Zyklusauswahl beim Abschnitt lässt sich ein einzelner Zyklus anzeigen. Bleibt der
Abschnitt leer, fehlt entweder die markierte Liste oder es gibt noch keine Termine mit einem
passenden Tag. Der Hinweis auf der Seite sagt, was davon zutrifft.

## Wer was sieht {#sichtbarkeit}

- **Je Person** (Anwesenheit und Bussen je Person): Schreibende, Kassier und Admins sehen alle
  Personen. Mitglieder mit Leserecht sehen nur ihre eigenen Werte, ausser die Organisation gibt die
  Ranglisten unter *Einstellungen › Datenschutz* für alle frei. Ein Hinweis oben auf der Seite
  zeigt, wenn nur die eigenen Werte erscheinen.
- **Nur bestimmte Vorlagen**: Wer nur einzelnen Protokollvorlagen zugeordnet ist, sieht auch in
  der Statistik nur Zahlen aus diesen Vorlagen (Protokolle, Anwesenheit, Todos, Bussen). Gruppen
  und Mitgliederzahlen beruhen auf Terminen bzw. Mitgliedern und gelten für die ganze Organisation.
- Dieselben Regeln gelten für Diagramme und Tabellen in [Dokumenten](dokumente.md), die mit dem
  Document Studio erzeugt werden.
