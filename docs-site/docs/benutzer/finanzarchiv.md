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

Der Import führt in vier Schritten durch: **Datei**, **Zuordnung**, **Prüfen** und **Importieren**.

1. **Datei**: **Kasse › Archiv** öffnen, **Alte Buchhaltung importieren** wählen und eine Excel-Datei
   (.xlsx) oder CSV-Datei wählen (höchstens 5 MB und 2000 Zeilen; grössere Dateien bitte aufteilen).
   Steht über der Tabelle eine Titelzeile, findet hocX die Kopfzeile selbst. Jede Zeile kommt ins
   **Geschäftsjahr ihres Datums**; eine Datei darf mehrere Jahre füllen, auch bei einem abweichenden
   Geschäftsjahr des Buchs (z. B. 01.07.–30.06.). Je Geschäftsjahr entsteht ein eigener Import.
2. **Zuordnung**: Je **Spalte in der Datei** stehen ein **Beispiel** und das **Feld in hocX**:
   **Datum** (Pflicht), **Text**, entweder **Betrag (+ Einnahme, − Ausgabe)** oder getrennt
   **Einnahme** und **Ausgabe**, dazu optional **Kategorie**, **Saldo** und **Beleg-Nr.** – oder
   **nicht zuordnen**. Darunter steht, was hocX erkannt hat («Erkannt: Datum als …, Zahlen als …»);
   **Datumsformat** und **Dezimalzeichen** lassen sich ändern. Beträge wie «1’234.50», «1'234.50» oder
   «1.234,50» werden verstanden. Bei **Kategorie → Konto** bleibt die Kategorie als Text erhalten;
   hocX schlägt ein Konto aus dem heutigen Kontenplan vor – bestätigen oder **Kein Konto** wählen.
3. **Prüfen**: Oben stehen die Zahl der **Zeilen** (alle werden übernommen), der **auffälligen** und
   der Zeilen **ohne Hinweis**, darunter die **Aufteilung je Geschäftsjahr** mit Zeilen, Einnahmen und
   Ausgaben. Jede Zeile wird übernommen – auch fehlerhafte. Auffälligkeiten stehen in der Spalte
   **Auffälligkeiten**, zum Beispiel «Betrag fehlt», «Betrag nicht lesbar», «Kategorie fehlt», «Datum
   ungültig» oder «Saldo stimmt nicht». Was hocX nicht lesen kann, steht kursiv als Rohwert. Mit **Nur
   Auffällige** lassen sich die betroffenen Zeilen herausfiltern.
4. **Importieren**: Die Zusammenfassung zeigt Geschäftsjahre, Datei, Zeilen und die Kennzeichnung.
   **Als Archiv importieren** wählen.

**Datum ohne Jahr** («3.1.», «Sa 3.1.»): Ergibt der Wochentag eindeutig ein nahes Jahr, nimmt hocX
dieses (Hinweis «Jahr aus Wochentag»). Sonst – ohne Wochentag oder etwa beim «29.2.» ohne nahes
Schaltjahr – steht bei der Zeile «Jahr wählen», und im Schritt **Prüfen** wählt ihr das
**Geschäftsjahr für Daten ohne Jahr**. hocX legt solche Zeilen nie still in ein Jahr; weiter geht es
erst nach der Wahl.

Zeilen wie «Total» oder «Saldovortrag» erkennt hocX als **Summenzeile** bzw. **Übertrag**: Sie
werden mit abgelegt, zählen aber nicht als Einnahme oder Ausgabe.

Gibt es für ein Geschäftsjahr schon einen Import, fragt hocX nach («Bisherigen Import ersetzen?»).
Ein neuer Import ersetzt den alten vollständig; dieselbe Datei ergibt dabei wieder genau dasselbe
Archiv. Gibt es für ein Jahr schon Buchungen in hocX, weist hocX darauf hin – das Archiv wird nie mit
ihnen verrechnet.

## Archiv ansehen {#archiv-ansehen}

Die Liste zeigt je Import das Geschäftsjahr, das Buch, die Ursprungsdatei, wann und von wem
importiert wurde, die Zahl der Zeilen und die auffälligen Zeilen. **Öffnen** zeigt das Jahr; über das
Menü lässt es sich **Ersetzen** oder **Löschen** («Import löschen» – das Archivjahr verschwindet auch
aus der Statistik, die laufende Buchhaltung ist nicht betroffen).

Ein geöffnetes Archivjahr zeigt oben die Herkunft (Datei, Datum), die Kennzeichnung **Import/Archiv
(ungeprüft)** und – mit dem Recht **Finanzen verwalten** – **Ersetzen** und im Menü **Löschen**, sonst
**Nur Lesen**. Darunter stehen alle Zeilen mit Suche und dem Schalter **Nur Auffällige** und einer
Zeile **Total (ungeprüft)**, danach die **Summen je Kategorie**. Archivzeilen lassen sich nicht
bearbeiten, nur als Ganzes ersetzen oder löschen.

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
