# Termine

Termine sind die Anlässe deiner Organisation: Sitzungen, Trainings, Lager, Elternabende. Sie
erscheinen an mehreren Stellen:

- **Eigenständige Terminverwaltung** unter *Termine*, für den Gesamtüberblick.
- **In Protokollen**, z. B. als Terminliste-Block oder für Elemente/Blöcke, die sich
  "pro Termin" wiederholen (etwa ein Traktandum, das bei jedem Trainingstermin erneut
  auftaucht).
- **In der Abgabebox**, wenn eine Abgabe pro Termin gesammelt wird (siehe
  [Abgabebox](abgabebox.md)), sowie in Fotoalben und Statistiken.

Im Protokoll-Vorbereitungsmodus (Status *geplant*) werden Termine über ein
Terminübersicht-Popup zugeordnet: bestehende Termine im Zyklus suchen und übernehmen,
oder direkt einen neuen Termin anlegen. Ein Filter-Tag am Block sorgt dafür, dass nur
passende Termine vorgeschlagen werden.

!!! info "Berechtigungen"
    Termine ansehen dürfen Konten mit «Sitzungen ansehen» (Standardrollen: alle). Ohne
    «Sitzungen bearbeiten» zeigt hocX die Termine nur zum Lesen an: ohne Anlegen, Löschen,
    CSV-Import und mit gesperrten Feldern. Siehe [Rollen & Berechtigungen](rollen.md).

## Termin anlegen und bearbeiten {#anlegen}

1. Klicke unter **Termine** auf **Neuer Termin** oder im Kalender auf einen freien Tag.
2. Pflicht sind **Startdatum** und **Titel**. Ein **Enddatum** setzt du nur bei mehrtägigen
   Terminen (z. B. Lager); es darf nicht vor dem Startdatum liegen.
3. Optional: genau ein [Tag](#tags), Beschreibung, Standort, Teilnehmerzahl, Personen in den
   [Rollen](#rollen-und-zusatzfelder) und die [Zyklus-Zuordnung](#zyklen).

Ein bestehender Termin öffnet sich per Klick. Änderungen speichert hocX **automatisch**:
Text- und Zahlenfelder kurz nach der letzten Eingabe bzw. sobald du das Feld verlässt,
Auswahlfelder (Datum, Tag, Häkchen, Personen, Zyklen) sofort. Oben im Formular steht, ob
gerade gespeichert wird («Speichert…») oder alles gespeichert ist. Schliesst du den Dialog
oder die Seite, während noch etwas offen ist, sendet hocX es vorher ab.

## Abrechnung {#abrechnung}

Wer die Kasse sehen darf, findet im Termin-Dialog den Knopf **Abrechnung**. Er öffnet die
Einnahmen, Ausgaben und Buchungen, die in der Kasse diesem Termin zugeordnet sind – siehe
[Abrechnung je Termin](finanzen.md#abrechnung-je-termin). Beim Löschen eines Termins bleiben
seine Buchungen erhalten, nur ohne Termin.

## Absagen und Löschen {#absagen-und-loeschen}

- **Absagen** (Häkchen «Termin abgesagt» oder Menü der Terminzeile): Der Termin bleibt mit
  allem, was daran hängt, erhalten und wird durchgestrichen angezeigt. Das ist der richtige
  Weg, wenn ein Anlass einfach nicht stattfindet.
- **Löschen** entfernt den Termin endgültig und aus allen Protokollen. Dabei werden auch alle
  **Abgabe-Einreichungen zu diesem Termin samt ihren Dateien unwiderruflich gelöscht**. Die
  Rückfrage nennt die Anzahl der betroffenen Einreichungen und Dateien.

## Tags {#tags}

Ein Tag ordnet einen Termin einer Art zu (z. B. «Sitzung», «Training», «Lager»). Jeder Termin
hat höchstens einen Tag.

- **Farbe und «wichtig»**: In der Seitenleiste markiert der Stern einen Tag als wichtig (er
  steht dann zuoberst); die Farbe lässt sich im Tag-Feld ändern.
- **Filter**: Protokoll-Blöcke und Abgaben wählen Termine über einen Tag-Filter aus. Ein
  Filter trifft jeden Tag, der den Suchtext **enthält** («Training» trifft auch
  «Training U12»).
- **Umbenennen** (im Tag-Feld über das Stift-Symbol): ändert den Tag bei **allen** Terminen
  der Organisation und zieht die Filter der Abgaben mit. hocX fragt vorher nach und nennt die
  Anzahl der betroffenen Termine und Abgaben. Gibt es den neuen Namen schon, werden beide
  Tags **dauerhaft zusammengeführt** – auch darauf weist die Rückfrage hin.

## Zyklen {#zyklen}

Ein Termin gehört standardmässig zu dem [Zyklus](zyklen.md), in den sein Datum fällt (bei
mehreren Jahreszyklen zu je einem Jahr pro Jahreszyklus). Das gilt für neu angelegte, per
CSV importierte und – beim Anlegen eines neuen Zyklus – auch für bereits bestehende Termine.

Im Feld **Zyklen** des Termins kannst du die Zuordnung von Hand ändern, z. B. wenn ein
Anlass im August noch zum alten Scharjahr zählen soll. Eine manuelle Zuordnung bleibt auch
bei einer Datumsänderung bestehen; eine unveränderte Standard-Zuordnung wandert mit dem
Datum mit. Die Zuordnung bestimmt, in welchen Zyklusfiltern (Protokolle, Abgaben,
Fotoalben) der Termin erscheint.

## Import und Export (CSV/Excel) {#csv-import}

Über **Import (CSV/Excel)** lädst du eine ganze Jahresplanung auf einmal, über **Export** holst du
die Termine als CSV- oder Excel-Datei heraus. Beide sprechen **dasselbe Format**: exportieren, in
Excel bearbeiten und wieder importieren funktioniert ohne Umbenennen von Spalten. Im
Import-Dialog zeigt **Beispiel anzeigen** jederzeit alle Spalten mit Beschreibung, erlaubten
Werten und Pflicht sowie zwei Beispielzeilen (mit einem Tag, Standort und Namen aus deiner
Organisation, sonst neutralen Werten). Unter **Beispieldatei herunterladen** gibt es dieselbe
Vorlage als **Excel** oder **CSV** (ohne Personennamen).

| Spalte | Inhalt |
|---|---|
| Titel | Pflicht. |
| Startdatum | Pflicht. `29.04.2026`, `2026-04-29`, `29/04/2026` oder ein Excel-Datum. |
| Enddatum | Leer bei eintägigen Terminen. |
| Beginn, Ende | Uhrzeit, z. B. `19:30`, `19.30` oder `1930`. Leer = ganztägig. |
| Tag | Genau ein Tag; ein neuer Tag entsteht wie im Termin-Dialog. |
| Standort | Freier Text. |
| Beschreibung, Programm | Freier Text, Zeilenumbrüche bleiben erhalten. |
| Teilnehmerzahl | Ganze Zahl ab 0. |
| Abgesagt | «ja» für abgesagt, sonst leer. |
| Organisatoren, Leitungsteam, Teilnehmer (Namen), Spezial 1–3 | Namen oder E-Mail-Adressen, mehrere mit `;` getrennt. |
| Spezial Text 1–3, Spezial Zeit 1–2, Spezial Zahl 1–3 | Wie die Spezialfelder im Termin. |

- Spezialfelder heissen in Export, Beispieldatei und Import so, wie ihr sie unter
  [Rollen und Zusatzfelder](#rollen-und-zusatzfelder) benannt habt; ausgeblendete Spezialfelder
  fehlen.
- Die Spaltennamen müssen nicht exakt passen: erkannt werden auch Spaltennamen auf Englisch,
  Französisch und Italienisch und ältere Dateien (z. B. «Datum», «Teilnehmer»). Sonst ordnest du
  die Spalten in der Vorschau zu. Trennzeichen Komma, Semikolon oder Tab.
- **Personen** werden über Name (Anzeigename, «Vorname Nachname» oder «Nachname Vorname») oder
  E-Mail zugeordnet. Eingetragen wird nur, wer eindeutig gefunden wird; nicht gefundene oder
  mehrdeutige Namen zeigt die Vorschau als Hinweis, der Termin wird trotzdem importiert. Personen
  ordnet nur zu, wer das Recht «Mitglieder ansehen» hat, über die E-Mail-Adresse nur mit dem
  Recht «Kontaktdaten ansehen».
- Die Vorschau zeigt jede Zeile mit Fehlern an; importiert wird erst, wenn alle Zeilen gültig
  sind.
- Der Export ist standardmässig eine Excel-Datei mit Passwort. Für den Import die Datei zuerst
  ohne Passwort speichern. In Excel-Dateien liest der Import höchstens 1000 Zeichen pro Zelle; ein
  längerer Text wird gekürzt und in der Vorschau gemeldet.
- hocX prüft **keine Duplikate**: Wer dieselbe Datei zweimal importiert, hat die Termine
  doppelt.
- Importierte Termine werden ihrem Zyklus nach Datum zugeordnet.

## Ansicht und Kalender {#ansicht}

- Die Liste zeigt Termine des **aktuellen und aller späteren Zyklen** (auch unter «Kommend» und
  «Alle»). Im Menü **Ansicht** schaltet **Auch frühere Zyklen anzeigen** die früheren Zyklen dazu
  (standardmässig aus); dort wählst du auch einen einzelnen Zyklus. Die Einstellung wird nicht gespeichert.
- Links filtern die Tags, oben Suche und «Kommend / Alle / Vergangen». Die Linie «Heute»
  trennt vergangene und kommende Termine.
- Geladen werden zuerst 100 Termine; weitere lädt die Liste beim Scrollen nach. Suche und
  Filter wirken nur auf geladene Termine – ist noch nicht alles geladen, weist ein Hinweis
  darauf hin und **Alle Termine laden** holt den Rest.
- **Kalender** zeigt Monat oder Jahr. Mit der Tastatur wanderst du mit den Pfeiltasten von
  Tag zu Tag.
- Termine lassen sich im eigenen Kalender abonnieren, siehe
  [Verbindungen und Kalender-Abo](verknuepfungen.md).

## Rollen und Zusatzfelder {#rollen-und-zusatzfelder}

Im Reiter **Teilnehmer & Status** ordnest du Personen den Rollen Organisatoren, Leitungsteam
und Teilnehmer zu, dazu drei frei verwendbare Personenfelder («Spezial 1–3»). Im Reiter
**Weitere Felder** gibt es den Standort und drei freie Textfelder («Spezial Text 1–3»).
Wofür die Spezialfelder stehen, legt ihr selbst fest: Unter **Einstellungen › Termine**
([Einstellungen](einstellungen.md#termine)) lassen sie sich umbenennen (z. B. «Küche», «Material»)
oder ausblenden.

## Ferien & Feiertage {#ferien-feiertage}

Importierte Feiertage und Schulferien (Einstellungen › Externe Quellen) tragen das Kennzeichen
«Ferien & Feiertage». In der Seitenleiste lassen sie sich als eigener Eintrag filtern oder mit
dem Schalter «Ferien & Feiertage» unter der Tag-Liste ausblenden (Quelle und Lizenz stehen im
Info-Hinweis daneben). Schulferien heissen «Winterferien», «Sommerferien» usw.; bereits importierte
Termine werden beim nächsten Abgleich automatisch umbenannt. Ferien und Feiertage zählen nicht in Statistik, Anwesenheit und Bussen und
bekommen keine Fotos – Details unter [Feiertage und Schulferien](feiertage.md#kategorie).

## Mobil {#mobil}

Auf dem Smartphone zeigt hocX eine vereinfachte Terminliste mit Tag-Filter. Ein Tipp öffnet
die Details; mit Schreibrecht kannst du dort bearbeiten, absagen oder löschen und über den
runden Plus-Knopf neue Termine anlegen.
