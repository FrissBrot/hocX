# Finanz-Archiv

Viele Organisationen haben ihre Kasse früher in Excel geführt. Unter **Kasse › Archiv** lassen sich
solche alten Buchhaltungen als **Archiv** ablegen – für die Statistik über mehrere Jahre und für die
spätere Kontrolle, etwa durch die Revision. Archivdaten sind **nicht Teil der Buchhaltung**: Sie
verändern keine Salden, keinen Jahresabschluss, keine Budgets und keine Rechnungen, und sie erscheinen
nie im Journal. Überall, wo Archivzahlen stehen, sind sie als **Import/Archiv (ungeprüft)**
gekennzeichnet.

## Wer was darf {#rechte}

- Ansehen: wer Finanzen sehen darf (auch die Revision).
- Importieren, ersetzen und löschen: wer das Recht **Finanzen verwalten** hat.

Es gibt kein eigenes Recht für das Archiv; es gelten dieselben Rechte wie für die Kasse.

## Alte Buchhaltung importieren {#alte-buchhaltung-importieren}

1. **Kasse › Archiv** öffnen und **Alte Buchhaltung importieren** wählen.
2. Eine Excel-Datei (.xlsx) oder CSV-Datei wählen (höchstens 5 MB und 2000 Zeilen; grössere Dateien
   bitte aufteilen). Steht über der Tabelle eine Titelzeile, findet hocX die Kopfzeile selbst.
3. Die Spalten zuordnen: **Datum** (Pflicht), **Text**, entweder **Betrag (+ Einnahme, − Ausgabe)**
   oder getrennt **Einnahme** und **Ausgabe**, dazu optional **Kategorie**, **Saldo** und
   **Beleg-Nr.** Unter jeder Zuordnung steht ein Beispielwert aus der Datei. **Datumsformat** und
   **Dezimalzeichen** erkennt hocX; beides lässt sich ändern. Beträge wie «1’234.50», «1'234.50» oder
   «1.234,50» werden verstanden.
4. **Geschäftsjahr**: Standard ist **Aus dem Datum (je Jahr ein Import)** – eine Datei darf mehrere
   Jahre enthalten, je Geschäftsjahr entsteht ein eigener Import. Ein abweichendes Geschäftsjahr des
   Buchs (z. B. 01.08.–31.07.) wird berücksichtigt. Wird ein Jahr fest gewählt, kommen alle Zeilen in
   dieses Jahr; Daten ausserhalb werden markiert.
5. **Kategorie → Konto**: Die Kategorie bleibt als Text erhalten. hocX schlägt dazu ein Konto aus dem
   heutigen Kontenplan vor; den Vorschlag bestätigen oder **Kein Konto** wählen.
6. Die Vorschau prüfen. Jede Zeile wird übernommen – auch fehlerhafte. Auffälligkeiten stehen in der
   Spalte **Auffälligkeiten**, zum Beispiel «Betrag fehlt», «Betrag nicht lesbar», «Kategorie fehlt»,
   «Datum ungültig» oder «Saldo stimmt nicht». Was hocX nicht lesen kann, steht kursiv als Rohwert.
   Mit **Nur Auffällige** lassen sich die betroffenen Zeilen herausfiltern.
7. **Als Archiv importieren** wählen.

Zeilen wie «Total» oder «Saldovortrag» erkennt hocX als **Summenzeile** bzw. **Übertrag**: Sie
werden mit abgelegt, zählen aber nicht als Einnahme oder Ausgabe.

Gibt es für ein Geschäftsjahr schon einen Import, fragt hocX nach («Bisherigen Import ersetzen?»).
Ein neuer Import ersetzt den alten vollständig; dieselbe Datei ergibt dabei wieder genau dasselbe
Archiv. Gibt es für ein Jahr schon Buchungen in hocX, weist hocX darauf hin – das Archiv wird nie mit
ihnen verrechnet.

## Archiv ansehen {#archiv-ansehen}

Die Liste zeigt je Import das Geschäftsjahr, die Ursprungsdatei, wann und von wem importiert wurde,
die Zahl der Zeilen, die auffälligen Zeilen sowie Einnahmen und Ausgaben. Über das Menü lässt sich
ein Jahr **Öffnen**, **Ersetzen** oder **Löschen**.

Ein geöffnetes Archivjahr zeigt oben die Kennzeichnung **Import/Archiv (ungeprüft)** und die Herkunft
(Datei, Datum), darunter die **Summen je Kategorie** mit **Total (ungeprüft)** und alle Zeilen mit
Suche und dem Filter **Nur Auffällige**. Archivzeilen lassen sich nicht bearbeiten, nur als Ganzes
ersetzen oder löschen.

## Statistik und Assistent {#statistik}

In der [Statistik](statistik.md#jahresvergleich-uber-die-jahre) erscheinen Archivjahre im
**Jahresvergleich über die Jahre** schraffiert und als **Archiv, ungeprüft** bezeichnet; der Schalter
**Archiv-Jahre einbeziehen** blendet sie aus. Der KI-Assistent beantwortet Fragen wie «Was gaben wir
2019 für Material aus?» aus dem Archiv – immer mit dem Hinweis «Archiv, ungeprüft». Die Zahlen rechnet
hocX selbst.

## Export und Aufbewahrung {#aufbewahrung}

Der Export der Organisation und das Finanzarchiv vor einer Löschung der Organisation enthalten das Archiv als
eigene Tabelle «Finanz-Archiv (ungeprüft)». Unter den Datenschutz-Einstellungen schlägt hocX ein
Archivjahr zum Löschen vor, sobald dessen Ende länger zurückliegt als die Aufbewahrungsfrist für
Finanzdaten; gelöscht wird erst nach Bestätigung.
