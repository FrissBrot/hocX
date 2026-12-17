# Dokumente & Document Studio

Alle PDFs in hocX entstehen über denselben Weg: Daten aus hocX + eine **Vorlage** + das
**Corporate Design** der Organisation. Gestaltet wird im **Document Studio** (Navigation
**Dokumente**), exportiert wird überall mit demselben Dialog.

```mermaid
flowchart LR
    A[Corporate Design<br/>Farben, Schriften, Logo] --> C[PDF]
    B[Vorlage<br/>Aufbau, Inhalte, Datenfelder] --> C
    D[Daten aus hocX<br/>Protokoll, Todos, Termine …] --> C
```

Das Document Studio hat fünf Bereiche:

| Bereich | Wofür | Wer |
|---|---|---|
| **Vorlagen** | Vorlagen ansehen, anpassen, neu anlegen, übernehmen | alle sehen; bearbeiten ab Rolle «Schreiben»; übernehmen Admins |
| **Corporate Design** (Brand Studio) | Farben, Schriften, Logos, Seitenaufbau, Angaben zur Organisation | Admins |
| **Bilder und Schriften** | Logos, Grafiken und Schriftdateien hochladen | Admins |
| **Komponenten** | Wiederverwendbare Bausteine verwalten | ab Rolle «Schreiben» |
| **Export-Verlauf** | Alle erzeugten PDFs mit Vorlage und Prüf-ID | alle |

Das Document Studio ist für den Computer gedacht. Am Smartphone erscheint ein Hinweis mit einem
Link, den du dir zuschicken kannst. Exportieren funktioniert auch am Smartphone.

## Exportieren {#exportieren}

Der Button **Export** bzw. **Exportieren** steht beim Protokoll, bei Todos, Terminen, Listen und
in der Statistik. Er öffnet den Export-Dialog:

1. **Vorlage wählen.** Vorgewählt ist die Standardvorlage für dieses Dokument. Es erscheinen nur
   aktive Vorlagen.
2. **Vorschau prüfen.** Rechts siehst du die ersten Seiten mit den echten Daten. Die aktiven
   Filter der Seite (z. B. «nur offene Todos») gelten auch im Dokument.
3. **Optionen** (falls nötig): Sprache des Dokuments, Corporate Design, eigener Titel,
   Wasserzeichen «Entwurf» (automatisch bei Entwürfen, immer oder nie).
   - **Sprache des Dokuments:** Hat die Vorlage eine feste Sprache, ist sie vorbelegt
     («Französisch (Sprache der Vorlage)»). Ohne feste Sprache steht hier «Standardsprache der
     Organisation». Wählst du eine Sprache aus, gilt sie für diesen Export – auch vor der festen
     Sprache der Vorlage. Reihenfolge: deine Wahl im Export-Dialog, sonst die feste Sprache der
     Vorlage, sonst die Sprache der Organisation.
4. **PDF erstellen.** Das PDF öffnet sich in einem neuen Tab. Je nach Dokument gibt es zusätzlich
   **CSV**, **Excel**, **Kalender (ICS)** oder **Text (Markdown)**. Diese Formate enthalten
   dieselben Daten, aber kein Layout.
   - **CSV und Excel** enthalten fast immer Personendaten (Namen in Pendenzen, Bussen,
     Anwesenheit, Organisatoren). Standardmässig ist deshalb **Datei verschlüsseln** an: du legst
     im Dialog ein Passwort mit mindestens 12 Zeichen fest und bekommst eine **Excel-Datei mit
     Passwort** – auch bei CSV, weil eine CSV-Datei kein Passwort tragen kann. Excel, Numbers und
     LibreOffice fragen beim Öffnen nach dem Passwort, zusätzliche Software braucht es nicht.
   - Unter **Art der Verschlüsselung** gibt es alternativ eine **ZIP-Datei (AES-256)**: Die CSV
     bleibt dann eine CSV-Datei. Öffnen lässt sich die ZIP aber nur mit 7-Zip (Windows), Keka
     (macOS) oder WinRAR – der Explorer von Windows und das Archivprogramm von macOS können
     AES-verschlüsselte ZIP-Dateien nicht öffnen.
   - Wer die Datei unverschlüsselt braucht (z. B. als CSV für ein anderes Programm), nimmt den
     Haken bei **Datei verschlüsseln** weg. Der Export wird dann als unverschlüsselt protokolliert;
     gib die Datei nur an Personen weiter, die die Daten sehen dürfen.
   - **Kalender (ICS)** enthält nur Titel, Datum, Ort und Beschreibung der Termine und bleibt
     unverschlüsselt. **Text (Markdown)** wird nur in die Zwischenablage kopiert.

Welche Vorlage vorgewählt ist, entscheidet hocX in dieser Reihenfolge:

1. die im Dialog gewählte Vorlage
2. die Vorlage, die einer **Protokollvorlage** zugewiesen ist (z. B. eine eigene Vorlage nur für
   Generalversammlungen)
3. die **Standardvorlage** der Organisation für diesen Dokumenttyp
4. die mitgelieferte Standardvorlage von hocX

Siehst du ein Datenfeld nicht (z. B. Finanzen), fehlt dir das Recht dazu. Der Export bricht dann
mit einem Hinweis ab, statt still Daten wegzulassen.

### Alles oder nichts {#alles-oder-nichts}

Ein Dokument (PDF, Einladung, Statistik, Listen, Kassenbuch, CSV/Excel, Kalender, Text) erstellt nur,
wer **alle** Datenrechte hat, die sein Inhalt braucht. Fehlt eines, entsteht keine eingeschränkte
Fassung, sondern eine Meldung, die das fehlende Recht und den betroffenen Baustein nennt, etwa «Für
dieses PDF fehlt dir: Kassenbuch ansehen (Bussen)». Die Vorschau im Export-Dialog zeigt dasselbe
vorab. Pendenzen ohne Protokoll zählen dabei zum Datenrecht «Alle Pendenzen sehen»; wer es nicht hat,
bekommt im Export-Dialog einen Hinweis. Je Protokollstand gibt es genau ein PDF für alle Leser.

PDFs, die vor 1.14 als eingeschränkte oder persönliche Fassung erstellt wurden, liefert hocX nicht
mehr aus; «PDF öffnen» erstellt bei Bedarf das vollständige PDF. Einträge im Dokumentenregister
bleiben prüfbar.

**Entwürfe.** Das PDF eines offenen Protokolls erstellen nur Personen mit Bearbeitungsrecht. Es trägt
den Aufdruck «Entwurf». Dasselbe gilt für «PDF herunterladen» im Studio, solange es offene Änderungen
gibt (siehe [Arbeitsfläche](#arbeitsflaeche)).

## Vorlagen {#vorlagen}

Unter **Dokumente → Vorlagen** stehen alle Vorlagen, gruppiert nach Dokumenttyp (Protokoll,
Einladung, Traktandenliste, Anwesenheitsliste, Präsenzliste, Mitgliederliste, Pendenzenliste,
Terminplan, Kalender, Finanzbericht, Buchungsliste, Bussenübersicht, Statistikbericht, Liste,
Formular, freies Dokument). Suche und Kategorien helfen beim Finden. Ein Klick auf das
Vorschaubild zeigt die Vorlage gross mit Beispieldaten.

Es gibt drei Arten:

- **Mitgeliefert:** Vorlagen von hocX, für jeden Dokumenttyp mindestens eine, für Protokolle
  mehrere (Standard, formell, kompakt, Kurzprotokoll, Beschlussprotokoll). Sie lassen sich nicht
  ändern, aber mit **Anpassen (Kopie erstellen)** als eigene Kopie übernehmen.
- **Eigene:** neu angelegte Vorlagen (**Neue Vorlage**, leer oder auf Basis einer bestehenden).
- **Kopie:** angepasste Kopie einer mitgelieferten Vorlage.

**Neue Vorlage** öffnet eine Galerie: oben wählt ihr den Dokumenttyp (Protokoll, Einladung,
Pendenzenliste …), darunter steht **Leere Vorlage** («von Grund auf») und daneben je eine
Vorschaukarte pro Design bzw. mitgelieferter Vorlage. Ein Klick auf eine Karte wählt sie aus
(Tastatur: Pfeiltasten), unten steht die Zusammenfassung, z. B. «Alpin · Protokoll ·
Erscheinungsbild «…»», und der Knopf **Mit Alpin starten** (bzw. **Leer starten**) legt die
Vorlage an und öffnet den Designer. Der Name wird vorgeschlagen. Unter **Weitere
Möglichkeiten** lassen sich der Name ändern, eine eigene Vorlage desselben Typs kopieren
(**Mit der Kopie starten**) und ein anderes Erscheinungsbild wählen.

**Neue Vorlage** und **Katalog** zeigen die mitgelieferten **Designs** (Alpin, Kreide, Signal,
Fokus, Siegel, Atlas, je für alle Dokumenttypen) und Vorlagen. Ein Design gestaltet das ganze
Dokument einheitlich: Titelseite, Kopf- und Fusszeile, Überschriften, Tabellen und alle
Elemente. Vorschaubilder und Vorschau erscheinen bereits **im Erscheinungsbild eurer
Organisation**: mit eurem Logo, euren Farben und Schriften, eurem Namen, der A4-Fusszeile und
dem Briefpapier aus dem Brand Studio. Die Beispielinhalte (Traktanden, Termine …) bleiben
Beispiele. Übernommen wird die Vorlage genau so; sie folgt dem Standard-Erscheinungsbild (oder
dem im Dialog gewählten Profil). Wer das Beispiel-CD eines Designs (Beispielfarben, -logo,
-adresse) trotzdem möchte, wählt unter **Weitere Möglichkeiten › Erscheinungsbild** «Erscheinungsbild des Designs (neu)».
**Leere Vorlage** startet ohne Design, «Weitere Möglichkeiten» mit einer Kopie einer bestehenden Vorlage.

Im Menü (⋮) einer Vorlage: Vorschau, Bearbeiten, Duplizieren, Umbenennen, Versionen, **Als
Standard festlegen**, Archivieren, Löschen. Über **Standardvorlagen** legen Admins für jeden
Dokumenttyp und jede Protokollvorlage fest, welche Vorlage und welches Corporate Design gelten.

### Gestaltung einer Sitzungsvorlage {#sitzungsvorlage}

Welche Gestaltung das Protokoll-PDF einer Sitzung verwendet, legt die Sitzungsvorlage fest (Vorlage
› **PDF** bzw. **Einladung**): ihre eigene Zuweisung, sonst der Standard der Organisation, sonst die
Vorlage von hocX. Dort steht auch, welche anderen Sitzungsvorlagen dieselbe Gestaltung verwenden.
**Nur hier anpassen** legt eine eigene Kopie für diese Sitzungsvorlage an (ein offener Entwurf im
Designer geht dabei nicht mit, die Kopie nimmt den aktiven Stand); ein doppelter Klick legt keine
zweite Kopie an. Stil, Hauptfarbe und Abschnitte lassen sich auch direkt im Protokoll mit
[Design ändern](protokolle.md#design) anpassen – mit denselben Regeln und Hinweisen.

### Entwurf und aktive Fassung

- Änderungen landen immer in einem **Entwurf** (Status «Entwurf»). Exporte verwenden weiterhin die
  aktive Fassung (Status «Aktiv»). «In Gebrauch» erscheint zusätzlich, wenn die Vorlage
  Standardvorlage ist oder einer Sitzungsvorlage zugewiesen ist.
- **So übernehmen** (Admins) prüft die Vorlage und macht den Entwurf zur aktiven Fassung. Fehler
  (z. B. ein Datenfeld, das es nicht gibt) verhindern das Übernehmen, das betroffene Element wird
  markiert.
- Jede übernommene Fassung bleibt unverändert erhalten. Unter **Versionen** lassen sich zwei
  Fassungen vergleichen und eine alte Fassung als neuer Entwurf wiederherstellen.
- **Archivierte** Vorlagen erscheinen nicht mehr im Export-Dialog, bleiben aber für bestehende
  Exporte erhalten.

## Visual Designer {#designer}

Ein Klick auf **Bearbeiten** öffnet den Designer. Er startet im Modus **Einfach**; wer kein
Corporate Design verwaltet, startet immer dort. Zwischen **Einfach** und **Erweitert** wechselst du
oben in der Mitte der Werkzeugleiste.

### Modus «Einfach» {#modus-einfach}

Links stehen die drei Reiter **Design**, **Inhalt** und **Seite**, rechts die PDF-Vorschau. Die
Vorschau ist hier die Arbeitsfläche («Element im Dokument anklicken, um es zu gestalten»): Ein Klick
auf einen Bereich im PDF öffnet direkt darüber eine **Kontextleiste** mit den wichtigsten
Einstellungen genau dieses Elements. Zwischen den Reitern wechselst du auch mit den Pfeiltasten.

| Element | In der Kontextleiste |
|---|---|
| Titel, Untertitel | Ausrichtung (Linksbündig, Zentriert), Grösse (Gross, Mittel, Klein), Farbe |
| Pendenzen | Darstellung, Spalten, Nur offene |
| Teilnehmende, Nächste Sitzung, Kontostände, Kennzahlen | Darstellung |
| Baustein im Protokollinhalt (z. B. die Pendenzen eines Traktandums) | Darstellung |
| Logo in der Kopfzeile | Ersetzen, Aus dem Profil, Logogrösse (Gross, Mittel, Klein), Logo ausblenden |
| Kopf- und Fusszeile, Titelseite | Mehr |

Mittel heisst: Grösse wie im Erscheinungsbild. Ein Klick auf die Darstellung, die der Stil ohnehin
vorgibt, nimmt eine eigene Wahl wieder zurück. **Ausblenden** (Auge) schaltet den Abschnitt aus;
der Reiter «Inhalt» zeigt ihn danach mit seinem Schalter zum Wiedereinblenden. **Mehr** öffnet alle
Einstellungen des Elements im Reiter «Inhalt» (bei Titelseite, Kopf- und Fusszeile im Reiter
«Seite»). Die Logogrösse gilt für das Logo in Kopf- und Fusszeile dieser Vorlage.

Ohne Maus: Mit Tab erreichst du die Bereiche der Vorschau, Enter öffnet die Leiste und setzt den
Fokus hinein. Die Pfeiltasten wandern zwischen den Knöpfen der Leiste, **Esc** schliesst sie, der
Fokus springt zurück auf das Element.

- **Design:** Stil als Bildkarten (die Designs Alpin, Kreide, Signal, Fokus, Siegel, Atlas oder
  «Wie im Profil»), Hauptfarbe als Farbkreise aus dem Erscheinungsbild oder eine eigene Farbe
  (**+**), Schrift und Logo (**Ersetzen**). Das gilt nur für diese Vorlage; das Corporate Design
  selbst bleibt unverändert.
- **Inhalt:** Unter **Abschnitte** die Bausteine von oben nach unten, mit Schalter zum Ein- und
  Ausblenden. Zum Umsortieren ziehst du einen Abschnitt an seinem Griff an die neue Stelle; ohne
  Maus verschiebt Alt+Pfeil nach oben/unten auf dem Namen den Abschnitt, ebenso die Pfeilknöpfe,
  die beim Überfahren bzw. mit dem Fokus erscheinen. Ein Klick auf den Namen öffnet die
  Einstellungen in Alltagssprache, zum Beispiel «Nur zeigen, wenn es Einträge gibt» oder die
  Darstellung der Pendenzen. **Baustein hinzufügen** zeigt häufige Bausteine als Kacheln (Text,
  Zwischentitel, Termine, Kontostände, Bild, Trennlinie, Unterschriften, neue Seite): ein Klick
  fügt den Baustein nach dem gewählten Abschnitt ein, mit der Maus lässt er sich auch in die Liste
  ziehen. Bereiche, die jemand frei gestaltet hat, erscheinen als «Eigener Bereich»: ein- und
  ausblenden und verschieben geht, alles Weitere im Modus «Erweitert».
- **Seite:** Format (Hoch- oder Querformat), eigene Titelseite, Kopf- und Fusszeile (siehe unten)
  und **Ränder** (Schmal, Normal, Breit) - ebenfalls nur für diese Vorlage. Eigene Ränder aus dem
  Modus «Erweitert» bleiben, bis du hier eine Stufe wählst.

### Kopf- und Fusszeile je Vorlage {#kopf-fusszeile}

Kopf- und Fusszeile kommen standardmässig aus dem Erscheinungsbild, inklusive der A4-Fusszeile
mit den Angaben der Organisation. Für jede Vorlage wählst du je Bereich («Kopfzeile auf jeder
Seite», «Fusszeile auf jeder Seite») eine Variante als Karte. Die Einstellung steht im Modus
«Einfach» unter **Seite** und im Modus «Erweitert» rechts in der Gruppe **Kopf- und Fusszeile**.

- **Wie im Erscheinungsbild:** Die Vorlage übernimmt die Einstellungen aus dem Erscheinungsbild,
  auch spätere Änderungen dort.
- **Fertige Varianten:** in der Kopfzeile «Logo links, Datum rechts», «Logo mittig» (das Logo steht
  zentriert über Titel und Datum) und «Nur Titel»; in der Fusszeile «Nummer · Seite x von y»,
  «Nur Seitenzahl» und «A4-Fusszeile mit den Angaben der Organisation». Eine Variante legt nur ihre
  eigenen Angaben fest; Linien, der Text in der Fusszeile und alles Weitere übernehmen weiter
  Änderungen aus dem Erscheinungsbild.
- **Angepasst:** Schalter für Logo bzw. Organisation, Titel des Dokuments, Datum und die Linie
  unter der Kopfzeile, dazu die **Logo-Position** (Links oder Mittig), in der Fusszeile für Seitenzahl, Dokumentnummer, die Linie über der
  Fusszeile, die «A4-Fusszeile mit den Angaben der Organisation» mit ihren Feldern und den Text
  in der Fusszeile. Nur die Angaben, die du hier änderst, gelten fest für diese Vorlage; sie
  sind mit «Angepasst» markiert und lassen sich einzeln mit **Wie im Erscheinungsbild**
  zurücksetzen. Alles andere übernimmt weiter Änderungen aus dem Erscheinungsbild. Die Angaben
  der A4-Fusszeile selbst (Adresse, Telefon usw.) pflegst du in den
  [Kontakt- und Rechnungsangaben](einstellungen.md#kontakt) der Organisation.
- **Ohne Kopfzeile** bzw. **Ohne Fusszeile:** Diese Vorlage hat keine Kopf- bzw. Fusszeile.

**Erweitert öffnen** wechselt zur freien Gestaltung unten; beide Modi bearbeiten dieselbe
Vorlage, nichts geht verloren.

### Modus «Erweitert» und «Experte» {#modus-erweitert}

| Bereich | Inhalt |
|---|---|
| Oben | Zurück, Name, Status, Speicherstatus, Modus Einfach/Erweitert, Ansicht, Rückgängig/Wiederholen, Leisten, Menü ⋯, Speichern, So übernehmen, PDF herunterladen |
| Links | **Elemente** (Bibliothek), **Struktur** (alle Elemente als Baum), **Daten** (Datenfelder aus hocX), **Eigene** (wiederverwendbare Komponenten) |
| Mitte | **Arbeitsfläche** mit Kopfzeile, Inhalt und Fusszeile und/oder die **PDF-Vorschau** |
| Rechts | **Eigenschaften** des gewählten Elements, ohne Auswahl die Einstellungen des ganzen Dokuments |

**Ansichten:** «Gestalten» zeigt nur die Arbeitsfläche, «Geteilt» Arbeitsfläche und Vorschau
nebeneinander, «PDF-Vorschau» nur die Vorschau. Die Arbeitsfläche ist eine schnelle Annäherung.
Verbindlich ist die PDF-Vorschau, sie entsteht mit derselben Technik wie der echte Export. In der
Vorschau lässt sich zwischen **Beispieldaten** und **echten Daten** (z. B. eines bestimmten
Protokolls) wechseln. Hinweise wie «Unbekanntes Datenfeld» erscheinen in der Vorschau und am
Element. Ein Klick darauf wählt das Element aus.

**Elemente einfügen:** Element aus der Bibliothek auf die Arbeitsfläche ziehen (die blaue Linie
zeigt, wo es landet) oder anklicken: Es wird nach dem gewählten Element bzw. am Ende des
gewählten Bereichs eingefügt. Die Bereichsknöpfe links neben der Seite (Kopfzeile, Inhalt,
Fusszeile) wählen, wohin neue Elemente kommen.

**Datenfelder:** Im Tab **Daten** stehen alle Felder, die hocX füllen kann (Organisation,
Dokument, Protokoll, Pendenzen, Termine, Mitglieder, Finanzen, Statistik). Ein Feld einfügen
ergibt einen Text mit Platzhalter, eine Liste (z. B. «Aktive Mitglieder») eine Tabelle mit einer
Zeile pro Eintrag. In Texten lassen sich Datenfelder mit festem Text mischen, mit Format (z. B.
Datum lang oder kurz) und einem Ersatztext, falls das Feld leer ist.

**Fachkomponenten** wie Anwesenheit, Pendenzen, Kontostände, Diagramme oder
Unterschriftsfelder haben eigene Einstellungen (Zeitraum, Spalten, Filter, Gruppierung) im
Eigenschaftenbereich.

**Kontaktdaten der Mitglieder:** Die Mitgliederliste und das Feld «Aktive Mitglieder» kennen
neben Name, E-Mail und Rollen auch den Übername, die Mobilnummer, das Geburtsdatum und einen
mehrzeiligen **Adressblock** in Schweizer Form (Name, Strasse, PLZ und Ort, Land nur ausserhalb
der Schweiz) – gut für Serienbriefe und Rechnungen. Adresse, Telefon und Geburtsdatum erscheinen
nur, wenn du das Recht **Kontaktdaten ansehen** und einen zweiten Faktor hast; sonst bleibt die
Spalte mit einem Hinweis leer. Ein Dokument mit diesen Angaben ist **vertraulich** und verlässt
hocX nur verschlüsselt. Der Übername ist für alle sichtbar, die Mitglieder sehen.

Das Verzeichnis **Funktionen** gruppiert die Mitglieder nach ihrer Funktion (aus der
Funktions-Liste der Organisation, Stand wählbar). Eine als vertraulich eingestufte Liste bleibt
auch hier für Unberechtigte unsichtbar. Die Beispielvorlagen **Adressliste** und **Funktionen**
sind damit bereits vorbereitet.

### Modi {#modi}

| Modus | Was du einstellen kannst |
|---|---|
| **Einfach** | Inhalte, Bilder, Datenfelder, Schrift, Farben aus dem Corporate Design, Abschnitte ein-/ausschalten |
| **Erweitert** | zusätzlich Abstände, Rahmen, Hintergründe, Breiten, Spalten, Bedingungen («nur anzeigen, wenn …»), Wiederholen pro Eintrag, Seitenumbruch-Verhalten, eigene Komponenten |
| **Experte** | zusätzlich Übersetzungen pro Text und Sprache, Masse in Millimetern, freie Positionierung |

Alle Modi bearbeiten dieselbe Vorlage. Beim Wechseln geht nichts verloren, Einstellungen aus
einem höheren Modus bleiben erhalten und wirken weiter.

### Darstellung der Elemente und Bausteine

Wie Pendenzen, Anwesenheit, Matrix, Texte, Bilder und die übrigen Elemente aussehen, gibt das
**Design** des Brand-Profils vor (siehe Corporate Design). Davon abweichen lässt sich auf zwei
Ebenen, jeweils in der Gruppe **Darstellung** der Eigenschaften:

- **Ein Element im Dokument**, z. B. der Knoten «Protokollinhalt»: gilt für alle Pendenzen,
  Tabellen usw. darin.
- **Ein einzelner Baustein** eines Protokolls: Gehört die PDF-Gestaltung einer Sitzungsvorlage
  (im Vorlagen-Editor unter **PDF**), zeigt der Designer deren Traktanden und Bausteine in der
  **Struktur** unter «Protokollinhalt» und in dessen Eigenschaften unter **Bausteine einzeln
  gestalten**. Ein Klick auf einen Baustein öffnet seine Darstellung. Leer heisst «wie der
  Protokollinhalt», **Zurücksetzen** entfernt die eigene Einstellung. Bausteine mit eigener
  Darstellung tragen ein ◆.

Wie alles im Designer wird die Darstellung erst mit **So übernehmen** für Exporte wirksam.

### Bedingungen und Wiederholen

- **Sichtbarkeit** (Erweitert): Ein Element erscheint nur, wenn eine Bedingung zutrifft, z. B.
  «Offene Pendenzen ist nicht leer» oder «Anzahl Abwesende grösser als 0». Mehrere Bedingungen
  lassen sich mit «alle» oder «mindestens eine» verknüpfen.
- **Wiederholen** (Erweitert): Ein Element wird für jeden Eintrag einer Liste wiederholt. Darin
  stehen die Felder des Eintrags zur Verfügung (z. B. Name und E-Mail jedes Mitglieds).

### Seiten

Ohne Auswahl zeigt der rechte Bereich das Dokument: Abschnitte ein- und ausschalten und
umsortieren, Corporate Design wählen und einzelne Farben, Logo oder Schriften nur für diese
Vorlage überschreiben, Seitenformat (A4, A5, A3, Letter, Legal oder eigenes), Ausrichtung, Ränder,
Textspalten, Titelseite, Seitenvorlagen (z. B. ein Anhang im Querformat, eine andere erste
Seite), Nummerierung der Überschriften, feste Sprache (im Export-Dialog vorbelegt und dort
änderbar) und Prüfvermerk.

Mit **Änderungen am Profil** legst du fest, ob eine aktive Vorlage spätere Änderungen am
Corporate Design übernimmt («Mitgehen») oder den Stand beim Übernehmen behält («Beim
Übernehmen festhalten»).

### Arbeitsfläche, Menü und Übernehmen {#arbeitsflaeche}

- **Leisten.** Links stehen senkrechte Reiter *Elemente*, *Struktur*, *Daten* und *Eigene*. Die
  Struktur zeigt die Anzahl und eine Legende (bedingt, wiederholt, ausgeblendet, Hinweis, gesperrt)
  und lässt sich mit den Pfeiltasten durchgehen. Die linke und die rechte Leiste klappst du einzeln auf
  eine Symbolschiene ein; sind beide eingeklappt, entsteht **Fokus** (Standard auf Laptops bis 1300
  Pixel Breite). Der Zustand gilt für alle Vorlagen und folgt dir auf jedes Gerät. Die App-Navigation
  ist im Studio immer eine Symbolschiene.
- **Werkzeugleiste.** Brotkrumen «Bibliothek › Name», Status («Entwurf», «Aktiv», «Noch nicht aktiv»,
  dazu «In Gebrauch»), in der Mitte der Modus Einfach/Erweitert und im Modus «Erweitert» die Ansicht
  Gestalten/Geteilt/Vorschau, rechts Rückgängig/Wiederholen, Schalter für die Leisten, Menü ⋯,
  Speichern, **So übernehmen** und als Hauptaktion **PDF herunterladen**.
  Seitenformat und Ausrichtung stehen unter «Dokument › Seite», der Zoom (mit «An Breite anpassen»)
  in der Leiste unten. Die rechte Leiste zeigt «Dokument» bzw. das gewählte Element.
- **Menü ⋯.** Revisionen, «Standardvorlagen und Zuweisungen», Bilder und
  Schriften, Als Vorlage duplizieren, Tastenkürzel (?), Hilfe und Entwurf verwerfen.
- **So übernehmen.** Der Dialog zeigt die Wirkung (Standardvorlage, Protokollvorlagen), die Zahl der
  Änderungen gegenüber der aktiven Fassung und ein Feld für eine Notiz, die in den Revisionen
  erscheint. Bei Fehlern erscheint «Übernehmen blockiert» mit den Fehlern und «Zeigen»; Hinweise
  blockieren nicht. Ein Fehlerzähler steht in der Werkzeugleiste.
- **PDF herunterladen.** Gibt es keine offenen Änderungen (Status «Aktiv», alles gespeichert) und
  zeigt die Vorschau echte Daten eines gewählten Protokolls, erstellt der Knopf den normalen Export
  der aktiven Fassung (mit Eintrag im Register). Sonst lädt er die Vorschau als PDF: mit
  Beispieldaten frei, mit echten Daten nur mit Export-Recht, immer mit Aufdruck «Entwurf», ohne
  Eintrag im Register.
- **PDF-Vorschau.** Sie trennt Fehler und Hinweise.
- **Revisionen.** Zwei Revisionen markieren und vergleichen; der Vergleich zeigt Alt- und Neuwerte
  («Breite 32mm → 44mm») und beim Verschieben den neuen Platz.
- **Datenfelder.** Im Text öffnet **{** eine Suche über die Datenfelder (↑↓ wählen, Enter einfügen, Esc
  schliessen). Die Datenliste nennt den Feldtyp und Rechtehinweise.
- **Komponenten.** Eigene Komponenten zeigen, in wie vielen Vorlagen sie stecken (Entwürfe mitgezählt),
  auch vor dem Ändern.

### Speichern und Tastatur

Der Designer speichert automatisch kurz nach jeder Änderung. Arbeiten zwei Personen gleichzeitig
an derselben Vorlage, erscheint ein Hinweis: **Neuen Stand laden** übernimmt die Änderungen der
anderen Person, **Meinen Stand speichern** überschreibt sie. Der Dialog nennt Person und Zeit der anderen
Änderung («Anna Meier, vor 3 Minuten»; den Namen sehen nur Personen derselben Organisation mit
Studio-Zugriff), die Werkzeugleiste zeigt «Konflikt · nicht gespeichert».

| Taste | Wirkung |
|---|---|
| Strg + Z / Strg + Y | Rückgängig / Wiederholen |
| Strg + S | Sofort speichern |
| Entf | Gewähltes Element löschen |
| Strg + D | Duplizieren |
| Alt + ↑ / ↓ | Element nach oben / unten verschieben |
| Esc | Auswahl aufheben |

Elemente einer mitgelieferten Struktur, die für die Vorlage nötig sind, sind gesperrt und lassen
sich nicht löschen.

## Corporate Design (Brand Studio) {#corporate-design}

Unter **Dokumente → Corporate Design** legen Admins fest, wie die Dokumente der Organisation aussehen.
Es kann mehrere **Profile** geben (z. B. «Standard» und «Jubiläum»), eines ist der **Standard**.

Pro Profil: Farben (Haupt-, Zweit- und Akzentfarbe, Text, Überschriften, Linien, Tabellen,
Statusfarben und eigene Farben), Schriften (mitgelieferte oder hochgeladene Schriftdateien, Grössen,
Zeilenabstand), Bilder (Hintergrund, Wasserzeichen, Fussbild, eigene Bilder), Seitenaufbau
(Standardformat, Ränder, Abstände, Stil von Überschriften und Tabellen), Standards für neue
Dokumente, Kopf- und Fusszeile, Angaben zur Organisation (Name, Kontakt, Ort) und welche Angaben
der Prüfvermerk zeigt. Dazu vier Abschnitte, die es gleich auch in der Einrichtung gibt:

- **Farben (Schriftfarbe, Textfarbe ändern):** Unter **Farben** stehen **Hauptfarbe** und
  **Zweitfarbe**. Solange **Übrige Farben automatisch ableiten** an ist, leitet hocX daraus alle
  anderen Farben ab, auch die Schriftfarbe: **Text** ist ein sehr dunkler Ton der Hauptfarbe und
  **Text gedämpft** ein helleres Grau für Nebentext (Untertitel, Hinweise, Datumszeilen).
  Deshalb wirkt der Text im PDF-Export eines Protokolls oft grau statt schwarz. Zum Ändern
  öffnest du **Dokumente → Corporate Design** (Admins), dann **Erweiterte Optionen → Alle Farben**
  und stellst **Text** (Fliesstext), bei Bedarf auch **Text gedämpft** und **Überschriften**, auf
  Schwarz (z. B. #000000), per Farbwähler oder Hex-Wert. Wer dort eine abgeleitete Farbe ändert,
  schaltet die automatische Ableitung aus. Die Farbe gilt für alle Dokumente und Protokolle mit
  diesem Erscheinungsbild; neue PDFs verwenden sie, bestehende bleiben unverändert. Der Dialog
  **Design ändern** im Protokoll und die Kontextleiste im Designer ändern nur die Hauptfarbe
  bzw. die Farbe von Titel und Untertitel, nicht die Textfarbe.
- **Logos:** Hauptlogo (helle Flächen), Logo für dunkle Flächen (hell/weiss) und ein quadratisches
  Signet. Die Vorlagen wählen selbst: auf farbigen Titelbändern das Logo für dunkle Flächen, in
  kleinen Kopfzeilen das Signet. Ohne eigenes Bild folgen Hauptlogo und Signet dem Logo der
  Organisation (Hinweis «Folgt dem Logo der Organisation.» mit Link **Logo ändern**); ein eigenes
  Bild setzt **Wie Organisation** wieder zurück. Fehlt eine Variante, erscheint das Hauptlogo.
  Das Logo der Organisation liegt auch unter **Bilder und Schriften** (Kategorie Logos, Markierung
  «Logo der Organisation») und folgt dort jeder Änderung im Profil.
- **Schriften:** Titel- und Textschrift aus 14 mitgelieferten Schriften (u. a. Inter, Source Sans 3,
  Source Serif 4, Lato, Merriweather, Montserrat, Open Sans, IBM Plex, Roboto Slab, Work Sans,
  Liberation, Noto Sans; alle bei hocX gespeichert, nichts wird aus dem Internet geladen, eine
  Schriftprobe zeigt die Wahl)
  oder eine eigene Schriftdatei (WOFF2, WOFF, TTF, OTF bis 8 MB). Beim Hochladen bestätigt ihr,
  dass eure Organisation die Schrift verwenden darf. Fehlende Zeichen ergänzt Noto Sans.
- **Fusszeile A4:** Adresse, Telefon, E-Mail, Website, Bank / IBAN, UID / Handelsregister und
  ein freier Text. Die Werte kommen aus den [Kontakt- und Rechnungsangaben](einstellungen.md#kontakt)
  der Organisation (Link **Organisationsangaben bearbeiten**). Je Angabe gibt es den Schalter
  **Anzeigen** und **Übersteuern**: Eine übersteuerte Angabe gilt nur für dieses Erscheinungsbild
  (die Adresse dann in Teilen), **Wie Organisation** stellt sie wieder auf die Organisationswerte
  zurück. Die Adresse steht wahlweise **Einzeilig** («Strasse Nr., PLZ Ort», Standard) oder
  **Mehrzeilig**. Der Schalter «A4-Fusszeile mit den Angaben der Organisation» blendet die
  Fusszeile in allen Vorlagen mit Fusszeile ein.
- **Briefpapier:** euer Briefpapier als PDF oder Bild für Seite 1 und für die Folgeseiten (ein
  zweiseitiges PDF liefert beide). Es liegt ganzseitig unter dem Inhalt; der Satzspiegel (Ränder,
  zusätzlicher Abstand oben auf Seite 1) und das Ausblenden der Kopf-/Fusszeile der Vorlage sind
  einstellbar. Ein PDF wird beim Hochladen in ein Bild umgewandelt.

Das **Design** (Alpin, Kreide, Signal, Fokus, Siegel, Atlas oder Klassisch) gibt allen Elementen
eine Darstellung vor: Überschriften, Tabellen, Abschnittsnummern, Pendenzen, Anwesenheit,
Matrix, Kennzahlen, Texte, Aufzählungen, Bilder, Diagramme und mehr. Unter **Erweiterte
Optionen** lässt sich jede Elementart abweichend darstellen. Profile mit einem früheren
Grundstil (Abgerundet, Kräftig, Schlicht) behalten ihn, bis ein Design gewählt wird.

Rechts zeigt eine Vorschau sofort, wie eine Vorlage mit den ungespeicherten Werten aussieht.
**Speichern** erzeugt eine neue Version des Profils. Frühere Versionen lassen sich unter
**Versionen** wiederherstellen. Neue Profile starten von einem Ausgangspunkt (Klassisch Blau,
Graphit, Wald, Bordeaux, Kompakt).

Die Sprache der Dokumente ist die **Sprache der Organisation** (Einstellungen › Organisation ›
Profil, siehe [Einstellungen](einstellungen.md)). Beim Export gilt: deine Wahl im Export-Dialog, sonst
die feste Sprache der Vorlage, sonst die Sprache der Organisation. Datumsangaben erscheinen immer
als `TT.MM.JJJJ`, Beträge mit `'` als Tausendertrennzeichen.

## Bilder, Schriften und Komponenten

- **Bilder und Schriften:** PNG, JPG und WebP, Briefpapier auch als PDF, sowie Schriftdateien
  (WOFF2, WOFF, TTF, OTF, mit Lizenzbestätigung). Jede Datei wird auf
  Viren geprüft. **Verwendung anzeigen** listet, in welchen Profilen, Vorlagen und Komponenten
  eine Datei steckt. Verwendete Dateien lassen sich nicht löschen.
- **Komponenten:** Im Designer ein Element wählen und **Als wiederverwendbare Komponente
  speichern** (★). Die Komponente erscheint im Tab **Eigene** und lässt sich in jede Vorlage
  einfügen. Änderungen an einer Komponente wirken in allen Vorlagen, die sie verwenden.

## Versionen und Echtheit

- Protokoll-PDFs tragen eine Version: `v0.x` vor dem Abschluss, `v1.x` danach. Die Version
  steigt nur, wenn sich der **Inhalt** geändert hat. Eine andere Vorlage, ein anderes Corporate
  Design oder eine andere Sprache erzeugt keine neue Version.
- Jedes PDF ist ein PDF/A-Dokument (Langzeitarchiv) und wird bei hocX **registriert**. Der
  Prüfvermerk mit Prüfadresse, kurzer Dokument-ID und QR-Code steht am Ende des Dokuments, je nach
  Vorlage auch in der Fusszeile. Wer die Datei erhält, kann damit prüfen, ob sie unverändert aus
  hocX stammt, siehe [Echtheit prüfen](echtheit.md). Welche Angaben der Prüfvermerk zeigt, legt
  das Corporate Design fest (Abschnitt «Echtheitsprüfung»); eine einzelne Vorlage kann davon
  abweichen (siehe [Prüfvermerk einer Vorlage](#pruefvermerk)).
- Der **Export-Verlauf** zeigt jedes erzeugte PDF mit Vorlage, Dokument-ID und Prüfsumme der
  Gestaltung.

### Prüfvermerk einer Vorlage {#pruefvermerk}

Enthält eine Vorlage keinen eigenen Baustein «Prüfvermerk», ergänzt hocX ihn automatisch am Ende
der letzten Seite (Dokument › Erweitert › **Prüfvermerk am Dokumentende**). Im Designer klickst du
ihn auf der Arbeitsfläche an (oder wählst ihn mit Tab und Enter); rechts erscheinen seine Optionen:

- **Link anzeigen**, **ID anzeigen**, **QR-Code anzeigen**.

Dieselben Optionen stehen eingerückt unter «Prüfvermerk am Dokumentende», solange der Vermerk
eingeschaltet ist. Sie gelten nur für diese Vorlage. Solange du nichts änderst, steht dort «Wie im
Erscheinungsbild» und es gilt das Corporate Design; nach einer Änderung steht «Für diese Vorlage
angepasst», und der Knopf **Wie im Erscheinungsbild** setzt die Vorlage wieder zurück.

Ohne QR-Code steht der Text bündig links, ohne leere Box. Link oder QR-Code bleibt immer an: ist nur
noch eines davon eingeschaltet, lässt es sich nicht ausschalten («Link oder QR-Code bleibt an,
sonst lässt sich die Echtheit nicht prüfen.»). Die Optionen ändern nur die Darstellung;
Echtheitsprüfung, Dokument-ID und Prüfsumme bleiben gleich. Dieselbe Regel gilt für den Baustein
«Prüfvermerk», den du selbst platzierst.

## Häufige Fragen {#faq}

**Warum bekomme ich eine Meldung statt eines PDFs?**
Dir fehlt ein Datenrecht, das der Inhalt braucht – die Meldung nennt es. Siehe
[Alles oder nichts](#alles-oder-nichts).

**Warum steht «Entwurf» auf dem PDF?**
Das Protokoll ist noch offen, oder es ist eine Vorschau aus dem Studio.

**Warum lässt sich die Vorlage nicht übernehmen?**
Mit Fehlern erscheint «Übernehmen blockiert»; «Zeigen» springt zum betroffenen Element.

**Warum fehlt mir ein Datenfeld?**
Die Datenliste nennt Rechtehinweise, etwa «Nur mit Zugriff auf Finanzen gefüllt».
