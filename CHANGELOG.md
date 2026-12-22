# Changelog

Format angelehnt an [Keep a Changelog](https://keepachangelog.com/de/1.0.0/),
Versionierung nach [SemVer](https://semver.org/lang/de/). Die Beta-Historie
(`v0.1.0-beta.1` bis `v0.1.1.1-beta.9.9`) wird hier nicht rekonstruiert; 1.0.0
ist der erste offiziell unterstützte Stand und muss keine älteren
Installationen aktualisieren können.

## [Unveröffentlicht]

<!-- Einträge liegen als Fragmente in changelog.d/ (Format: changelog.d/README.md), nicht hier. Vorschau: python3 scripts/changelog-assemble.py --preview -->

## [1.18.0] - 2026-12-20

### Neu

- **Abschreibungen für Anlagegüter.** In der doppelten Buchhaltung gibt es in der Kasse den neuen Reiter **Abschreibungen**: Anlagegüter (z. B. Zelte, Mobiliar, Fahrzeug) mit Anschaffungswert, Datum, Nutzungsdauer sowie Anlage- und Abschreibungskonto erfassen. hocX berechnet den linearen Abschreibungsplan (jährlich = Anschaffungswert ÷ Nutzungsdauer, Rundungsrest im letzten Jahr, Restbuchwert genau bis null); das Anschaffungsjahr wahlweise voll oder anteilig (pro rata temporis). Die Jahres-Abschreibung buchst du als Journalbuchung (Soll Abschreibungsaufwand, Haben Anlagekonto) – je Anlage und Jahr nur einmal, abgeschlossene Jahre gesperrt, Korrektur per Storno. «Alle fälligen buchen» holt vergangene Jahre nach.

- **Berichte: Kennzahlen, Drucken/PDF, Jahresrechnung und Export-Dialog.** Die Berichtsseite der Kasse hat oben eine gemeinsame Wahl von Geschäftsjahr und Stichtag, drei Kennzahl-Kacheln (Vermögen, Ergebnis mit Vorjahr, Liquidität) und – bei einem abgeschlossenen Geschäftsjahr – einen deutlichen Hinweis «Jahr abgeschlossen».
  - **Drucken / PDF** druckt den angezeigten Bericht oder speichert ihn als PDF (Navigation ausgeblendet, nur Kennzahlen und Bericht).
  - **Jahresrechnung erstellen** erzeugt das Dokument «Jahresrechnung» (Titelblatt, Bilanz, Erfolgsrechnung, Unterschriftsfeld Revision) als PDF über die bestehende Document-Engine; bei abgeschlossenem Jahr sind die Werte eingefroren.
  - **Exportieren** bündelt die Finanz-Exporte des Buchs/Geschäftsjahres in einem Dialog: **Excel** (Bilanz und Erfolgsrechnung, reine Summen ohne Personennamen) und **CSV für Banana** (Kontenplan und Buchungen; enthält Buchungstexte, darum verschlüsselt mit Passwort).
  - Die Kennzahlen kommen aus denselben geprüften Aggregaten wie die Berichte (Rappen-Ganzzahlen, keine Doppelzählung mit der Innentransfer-Elimination, keine Personendaten); Golden-Test rechnet sie unabhängig nach. Lesen mit «Finanzen lesen», nur mit Feature «Buchhaltung»; Mandanten- und Buch-Isolation über Row-Level-Security.
  - KI-Werkzeuge: geprüft – Benutzerdoku «Finanzen» ergänzt; die Finanzzahlen für den Assistenten kommen mit dem Paket «Finanz-KI», der Connector bleibt ohne Finanzen (Regel «kein Claude in Prod»).

- **Finanz-Diagramme: Gruppe und Zeitraum wählen.** Auf der Statistikseite lassen sich die Finanz-Diagramme jetzt auf eine einzelne Ertrags- oder Aufwandgruppe einschränken (der Jahresvergleich zeigt dann deren Unterkonten) und auf ein Quartal statt des ganzen Jahres. Die passenden Summen rechnet hocX je gewählter Gruppe und Periode auf dem Server – nie werden falsche Teilzahlen aus einer blossen Anzeige-Filterung gezeigt. Der Filter gilt je Einzelbuch; die konsolidierte Übersicht bleibt das ganze Jahr über alle Bücher.

- **Finanz-Diagramme.** Die Statistikseite zeigt im Bereich Finanzen neue Diagramme: Jahresvergleich je Gruppe (laufendes Jahr gegen Vorjahr), Monatsverlauf des Ergebnisses, Hochrechnung aufs Jahresende, offene und überfällige Posten nach Fälligkeitsmonat und den Saldo je Geldkonto. Bei mehreren Büchern lässt sich das Buch wählen oder eine konsolidierte Sicht anzeigen. Dieselben Diagramme stehen als Block im Protokoll und als Baustein im Document Studio für PDF-Exporte zur Verfügung; im abgeschlossenen Protokoll und im PDF sind die Werte eingefroren. Die Diagramme zeigen nur Summen, nie einzelne Personen, und heben ein Protokoll mindestens auf die Stufe «intern». Nur mit dem Recht, Finanzen zu sehen.

- **Finanz-Diagramme: Werte als Tabelle.** Unter jedem Finanz-Diagramm auf der Statistikseite lässt sich jetzt die genaue Zahlenreihe als Tabelle aufklappen. Beim Jahresvergleich je Gruppe steht dort auch die Veränderung gegenüber dem Vorjahr; eine deutliche Zu- oder Abnahme ist als auffällig markiert. Nur Darstellung – es rechnen dieselben Summen wie in den Diagrammen, nie einzelne Personen.

- **Finanzbeschluss: Nachträge summieren und manuelles Budget übernehmen.** Für dasselbe Konto und Geschäftsjahr sind jetzt mehrere Finanzbeschlüsse möglich; das beschlossene Budget des Kontos ist die Summe aller Beschlüsse (Nachtragskredit).
  - Jeder Beschluss bleibt ein eigener Block mit eigenem Verlauf. Der Beschluss-Block und die Budget-Ansicht zeigen die einzelnen Nachträge und die Gesamtsumme; die Budget-Warnung beim Buchen rechnet mit der Gesamtsumme.
  - Legst du einen Beschluss auf ein Konto, das bereits ein **manuelles** Budget hat, übernimmt der Beschluss dieses Budget (die Zeile wird «aus Beschluss») – mit deutlichem Hinweis «manuelles Budget durch Beschluss ersetzt», nie still.
  - Rappen-Ganzzahlen, Summe unabhängig nachgerechnet; Mandanten- und Buch-Isolation über Row-Level-Security und Datenbank-Prüfungen unverändert.

- **Finanzbeschluss im Protokoll → Budget → Ausgaben.** Ein Beschluss im Protokoll («Finanzbeschluss») legt ein Budget für ein Ertrags-/Aufwandkonto oder eine -Gruppe fest; Ausgaben lassen sich darauf buchen, und die Budget-/Beschlussansicht zeigt das Ist gegen den beschlossenen Betrag.
  - Der Finanzbeschluss ist ein eigener Protokoll-Block (Buch und Geschäftsjahr wie in der Kasse): Titel, Konto und beschlossener Betrag. Beim Speichern entsteht die passende Budgetzeile (als «aus Beschluss» gekennzeichnet); sie wird nur über den Beschluss geändert, nicht im manuellen Budget.
  - Mit dem Abschluss des Protokolls friert der Beschluss ein, wie andere Blöcke – danach unveränderlich.
  - Eine Ausgabe kann einen Bezug auf den Finanzbeschluss tragen. Übersteigt eine Ausgabe das beschlossene/budgetierte Jahresbudget ihres Aufwandkontos, zeigt hocX beim Buchen einen deutlichen Hinweis mit dem Vermerk, dass ein Beschluss bzw. eine Erhöhung nötig ist – die Buchung bleibt möglich, hocX blockiert nichts (Entscheid 18.12.).
  - Das Ist ist dieselbe Zahl wie in der Erfolgsrechnung und im Budget, je Buch und Jahr unabhängig nachgerechnet (Rappen-Ganzzahlen, keine Personendaten in den Zahlen).
  - Lesen mit «Finanzen lesen», erfassen/ändern mit «Finanzen verwalten» und nur an einem offenen, lesbaren Protokoll; nur mit Feature «Buchhaltung». Mandanten- und Buch-Isolation über Row-Level-Security und Datenbank-Prüfungen.
  - KI-Werkzeuge: geprüft – Benutzerdoku «Finanzen» ergänzt; die Finanzzahlen für den Assistenten kommen mit dem Paket «Finanz-KI», der Connector bleibt ohne Finanzen (Regel «kein Claude in Prod»).

- **Finanzzahlen im KI-Assistenten.** Der Assistent kann Fragen zu Finanzkennzahlen beantworten – aber nur, wenn die Organisation das eigens einschaltet (Assistent › Daten › «Fragen zu Finanzzahlen», Standard aus, nur zusammen mit «vertraulich» und nur für Personen mit Leserecht Finanzen). Geantwortet wird ausschliesslich mit von hocX gerechneten Summen und Anzahlen – je Buch und Geschäftsjahr Ergebnis, Ertrag und Aufwand, offene und überfällige Rechnungen (Anzahl und Betrag), bezahlte Beiträge je Lauf, Kontoauszüge offen zur Prüfung und der Saldo je Geldkonto. Jeder Geldbetrag geht nur als Platzhalter an den KI-Anbieter und wird erst in der Antwort wieder eingesetzt; Einzelbuchungen, Namen, Rechnungsnummern und IBAN bleiben immer in hocX. Der Claude-Connector erhält keine Finanzdaten.
  Doku: Assistent › Fragen zu euren Daten (Finanzzahlen).

- **Aufbewahrung der Finanzdaten und Finanzarchiv.** Rechnungen, Zahlungen, Kontoauszüge und Belege eines abgeschlossenen Geschäftsjahres bewahrt hocX zehn Jahre auf (gesetzliche Pflicht) und schlägt sie erst danach unter Einstellungen › Aufbewahrung zum Löschen vor – über alle Bücher, immer als Vorschlag, nie automatisch. Die Frist lässt sich verlängern, aber nie unter zehn Jahre senken. Vor dem Löschen einer Organisation kann ein verschlüsseltes **Finanzarchiv** (Buchhaltung, Jahresrechnungen, Rechnungen als PDF und Belege aller Bücher) heruntergeladen werden. In der persönlichen Datenauskunft stehen neu die eigenen Rechnungen, Zahlungen und Zahlungserinnerungen.

- **Umbuchung zwischen Büchern (Innentransfer).** Wer mehr als ein Finanzbuch führt (zum Beispiel Vereinskasse und Leiterkasse), kann Geld von einem Buch ins andere übertragen. Über den Knopf **Umbuchung zwischen Büchern** in der Kasse wählst du Betrag, Von-Buch/Konto, Nach-Buch/Konto, Datum und Text; hocX erfasst daraus zwei verknüpfte Buchungen (eine je Buch), beide mit demselben Betrag und über die Kategorie «Umbuchung zwischen Konten». Rückgängig machst du die Umbuchung über **Umbuchung stornieren** – hocX storniert beide Buchungen zusammen. In der konsolidierten Bilanz und Erfolgsrechnung heben sich solche Innentransfers gegenseitig auf und schlagen sich nicht doppelt nieder. Die **Gesamtsicht** der Berichte zeigt neu auch eine konsolidierte Erfolgsrechnung über die doppelt geführten Bücher einer Währung.

- **Kassenübergabe-Assistent.** In der Kasse gibt es den neuen Reiter **Kassenübergabe** (Kasse › Kassenübergabe). Beim Wechsel des Kassiers oder zur Prüfung durch den Revisor führt euch ein Assistent in drei Schritten: **Starten** (Stichtag und beteiligte Personen), **Stand prüfen** und **Bestätigen**. hocX rechnet den Saldo jedes Geldkontos zum Stichtag unabhängig aus den Buchungen aus und **friert ihn ein**; weicht der aktuelle Stand ab (z. B. wegen einer nachgetragenen Buchung), warnt der Assistent und ihr berechnet neu. Beide Seiten bestätigen den Stand mit dem zweiten Faktor; hocX hält fest, wer wann bestätigt hat. Nach der beidseitigen Bestätigung ist die Übergabe **unveränderlich**. Funktioniert für das einfache Kassenbuch und die doppelte Buchhaltung.

- **Felder aus Beleg übernehmen (lokale Belegerkennung).** Beim Erfassen einer Buchung aus einem Beleg-Foto oder -PDF liest hocX Betrag, Datum und Text jetzt **lokal auf dem Server** aus und schlägt sie im Formular vor – du prüfst, korrigierst und buchst. Es wird keine externe KI eingesetzt, und nichts verlässt den Server; die Erkennung läuft in einem abgeschotteten Prozess, und die Vorschläge werden nicht gespeichert.

- **Verlauf der Funktionen und Zuweisungen pflegen.** Auf der Personenseite lässt sich unter «Funktionen und Zuweisungen» jetzt das **Datum korrigieren** (laufende Zuweisung: nur der Beginn, mit Vorrang in «seit»; beendete: Von und Bis), eine **frühere Funktion nachtragen** (Liste oder freie Bezeichnung, Person, Von–Bis in der Vergangenheit) und eine von Hand nachgetragene Zeile wieder **löschen**. In der Liste erfasst man je Eintrag eine **Nachfolge** (eine Person übergibt per Datum an eine andere – die Liste und die Lesekreise laufen mit, bei gebundenen Listen mit zweitem Faktor) und sieht den **Verlauf** eines Eintrags. Der Nachtlauf lässt von Hand nachgetragene Zeilen unangetastet.

- **hitobito: Kontaktangaben und Funktionen übernehmen.** Eine hitobito-Verbindung kann jetzt – je Feld einzeln zuschaltbar und ab Werk aus – Übername, Adresse, Telefonnummer und Geburtsdatum der verknüpften Personen übernehmen; übernommene Felder gehören dann hitobito und werden in hocX nur noch angezeigt (geändert wird in hitobito). Zusätzlich lassen sich hitobito-Rollen als Einträge der Funktions-Liste führen: je Rollentyp ein Eintrag mit den aktuellen Personen und dem Beginn aus hitobito, zum Zählen, Ausschliessen oder Zusammenlegen in den Einstellungen der Verbindung. Ist die Funktions-Liste an einen Lesekreis gebunden, folgt der Kreis hitobito erst nach ausdrücklicher Bestätigung.

- **Löschfrist für Kontaktdaten bei Austritt.** Eine Organisation kann unter Einstellungen › Datenschutz › Aufbewahrung festlegen, dass hocX die Kontaktdaten (Adresse, Telefon, Geburtsdatum) ausgetretener Personen nach einer selbst gewählten Zahl von Monaten samt Verlauf löscht – Übername, Name, E-Mail und Protokolle bleiben. Ab Werk ist die Frist aus. Die fälligen Personen erscheinen als Vorschlag («N Personen, ausgetreten vor mehr als X Monaten») und werden mit der Automatik direkt gelöscht; Personen mit offenen Rechnungen sind ausgenommen, und ein Wiedereintritt zieht den Vorschlag zurück.

- **Mitgliederliste mit frei wählbaren Spalten, Filtern, Gruppen und Export.** Die Mitgliederliste hat eine neue Tabellenansicht: Spalten frei wählen (Übername, E-Mail, Adresse, Telefon, Geburtsdatum/Alter, Ein-/Austritt, Rollen, Tarifgruppe und je sichtbarer Profil-Liste eine Spalte), je Spalte filtern (mit/ohne Eintrag, Datum von–bis, Text enthält), nach einer Profil-Liste gruppieren und zwischen «Stand heute» und einem frei wählbaren Stichtag umschalten. Kontaktdaten erscheinen nur mit dem passenden Recht und zweitem Faktor; vertrauliche Listen bleiben unsichtbar. Die gewählten Spalten lassen sich als Excel oder CSV in einem passwortgeschützten ZIP exportieren – Mitgliederlisten verlassen hocX nur verschlüsselt. Der Import kennt neu den Modus «Bestehende aktualisieren»: er gleicht die Datei über E-Mail und Name mit bestehenden Personen ab (Mehrdeutiges wird nie geraten), zeigt je Zeile neu/aktualisiert/unverändert/unklar, lässt leere Zellen unverändert und überspringt von der verbundenen Mitgliederdatenbank geführte Felder.

- **Zahlungsaufträge mit pain.001-Export.** Unter **Kasse › Zahlungsaufträge** stellt ihr ausgehende Zahlungen (Empfänger, IBAN/QR-IBAN, Betrag, QR-/SCOR-Referenz oder Mitteilung) zusammen und ladet sie als **pain.001.001.09**-Datei (ISO 20022 / Swiss Payment Standards) herunter, die ihr selbst in euer E-Banking hochladet. hocX prüft dabei jede IBAN und Referenz und sendet nichts direkt an die Bank. Release 1.18: Zahlungen in CHF mit IBAN/QR-IBAN aus der Schweiz oder Liechtenstein.

- **Beitragsspalte, Herkunfts-Kennzeichen und Import-Hilfen bei Personen.** Die Mitgliederliste kann neu die Spalte **Beitrag** einblenden (mit der Berechtigung «Finanzen ansehen» und dem Rechnungs-Abo): je Person **bezahlt**, **offen** oder **überfällig** aus den Rechnungen, ohne Beträge, auch im Export. Auf der Personenseite tragen Funktionen aus einer verbundenen Mitgliederdatenbank das Kennzeichen «Verwaltet über …» und sind in hocX gesperrt (geändert wird dort). Beim Import zeigt der Zuordnungsschritt zu jeder Spalte einen **Beispielwert** aus der Datei, und abgewiesene Zeilen lassen sich über **Fehlerzeilen herunterladen** als CSV mit Grund speichern.

- **Abschluss-Check für Protokolle.** hocX prüft ein offenes Protokoll auf Unvollständiges und auf Dinge, die im Fliesstext stehen statt als hocX-Objekt – rein lokal, ohne KI. Im Dialog «Protokoll abschliessen» steht über den Folgen eine ruhige Zeile «n Hinweise» (zugeklappt, nur Empfehlungen, das Abschliessen geht immer); im Editor öffnet «⋯ › Protokoll prüfen» dieselben Hinweise in einem Seitenbereich, ohne das Schreiben zu stören. Karten in den Gruppen «Unvollständig» und «Vorschläge» (höchstens fünf offen), mit «Als Termin anlegen», «Als Pendenz anlegen», «Mit Termin verknüpfen», «Protokoll vertraulich machen» und «Zur Stelle springen» direkt aus der Karte, «Ignorieren» mit «Rückgängig» und «Diese Art nicht mehr vorschlagen» (gilt nur für dich). Betreiber setzen den Modus je Regel (aktiv, leise, Schatten, aus) in der Konsole unter Assistent › Prüfregeln. Datenprüfungen: Pendenzen ohne Frist, ohne verantwortliche Person oder mit vergangener Frist, verantwortliche Person ausgetreten oder an der Sitzung abwesend, ähnliche offene Pendenz schon vorhanden, fällige Pendenzen früherer Sitzungen nicht besprochen, im Protokoll angelegter Termin ohne Uhrzeit oder mit Überschneidung, Anwesenheit nicht erfasst, leeres Traktandum, Lesekreis ohne weitere Mitglieder, «siehe Anhang» ohne Anhang. Textvorschläge (Deutsch): Termin im Text ohne verknüpften Termin («Als Termin anlegen» bzw. «verknüpfen») und Kontaktdaten im Freitext eines internen Protokolls. Weitere Regeln (Pendenz im Text, Vertrauliches, Platzhalter) laufen vorerst nur im Hintergrund mit, bis sie genau genug sind. Ein ignorierter Hinweis kommt beim selben Protokoll nicht wieder, solange sich der Inhalt nicht wesentlich ändert, und bleibt mit Person und Zeitpunkt nachvollziehbar. Gezählt wird nur, wie oft eine Regel angezeigt, übernommen oder ignoriert wird, nie der Inhalt; eine zu oft ignorierte Regel wird automatisch leiser und danach ausgeschaltet. Neuer Hintergrundjob «Abschluss-Check: Regeln nachführen».
  Doku: Protokolle › Abschluss-Check: Protokoll prüfen.

- **Abschluss-Check: Nachfrage vor dem Mitprüfen vertraulicher Blöcke.** Wenn die genauere Prüfung mit KI vertrauliche Blöcke eines Protokolls berühren würde, lässt der Abschluss-Check sie standardmässig weg und fragt zuerst nach: eine ruhige Karte «Auch vertrauliche Blöcke prüfen?» mit «Nicht prüfen» und «Mit vertraulichen Blöcken prüfen». Die Bestätigung gilt nur für diese eine Prüfung; die Auszüge gehen – wie bei allen Daten-Fragen – anonymisiert an den KI-Anbieter und werden protokolliert. Sichtbar nur für Personen mit der nötigen Freigabe; ohne Bestätigung bleiben die vertraulichen Blöcke still aussen vor.
  Doku: nicht nötig – gehört zum Abschluss-Check (Protokolle › Abschluss-Check); die KI-Stufe ist noch nicht aktiv.

- **Buchhaltung: Journal (Soll/Haben-Buchungen).** Mit eingeschalteter Buchhaltung lassen sich freie Buchungen mit beliebig vielen Soll- und Haben-Zeilen erfassen (Schnittstelle, Datenmodell und Prüfungen; die Oberfläche «Journal» entsteht nach dem Mockup).
  - Jede Buchung gleicht sich aus (Soll = Haben), hat mindestens zwei Zeilen und eine laufende Buchungsnummer je Geschäftsjahr. Gruppen tragen keine Buchungen.
  - Eine Zeile auf Kasse oder Bank erscheint zusätzlich im Kassenbuch als «Journalbuchung Nr. n» und ist dort nur lesbar – Kassenbuch-Saldo und Hauptbuch bleiben so immer gleich.
  - Eröffnungsbilanz als eigene Buchung (Quelle «Eröffnung»); Saldovortrag ist nicht nötig, weil Bilanzkonten über die Jahre kumulativ sind.
  - Gebuchtes bleibt unveränderlich: korrigiert wird nur per Storno (Gegenbuchung mit vertauschten Seiten und Pflicht-Begründung; ein doppeltes Storno ist ausgeschlossen). Ein Storno in einem abgeschlossenen Geschäftsjahr ist nicht möglich.
  - Buchungsvorlagen für wiederkehrende Buchungen (z. B. «Umbuchung Bank → Kasse», «Rückstellung bilden»).
  - Belege (PDF oder Bild) lassen sich auch an Journalbuchungen hängen.
  - Die Sperre abgeschlossener Jahre gilt weiter (Fehlercode HX001).

  Doku: folgt mit der Oberfläche «Journal» (dieses Paket liefert Schnittstelle, Datenmodell und Rechte; die Seite entsteht nach den Mockups 28/29). Die Benutzerdoku «Finanzen» nennt das Journal bereits als kommende Funktion.
  KI-Werkzeuge: geprüft – keine neue Seite und kein neuer Hauptknopf (Hilfe-Landkarte folgt mit der Oberfläche); Finanzzahlen für den Assistenten kommen mit dem Paket FK, der Connector bleibt ohne Finanzen.

- **Buchhaltung: Kontenrahmen und Schalter (Grundlage).** Organisationen mit dem neuen Abo-Feature «Buchhaltung» können die doppelte Buchhaltung einschalten (Einstellungen › Finanzen, mit «Einstellungen verwalten» und «Finanzen verwalten»). Beim Einschalten legt hocX einen Kontenrahmen nach Vorlage an:
  - «Jugendorganisation» (Kontenrahmen einer Jungwacht): 100 Aktiven (111 Kasse, 112 Bank, 114 Debitoren, 130 Aktive Rechnungsabgrenzung), 200 Passiven (211 Kreditoren, 221 Eigenkapital, 230 Passive Rechnungsabgrenzung), 300 Aufwand (310 Material, 320 Lagerhaus und Miete, 330 Pfingstlager mit 331–335, 390 Übrige Ausgaben), 400 Ertrag (410 Mitgliederbeiträge, 420 Lagerbeiträge, 430 Spenden, 440 Bussen, 490 Übrige Einnahmen), 500 Eröffnung (501 Eröffnungsbilanz, 510 Umbuchung).
  - «Organisation allgemein»: Hauptgruppen und die wichtigsten Bilanzkonten.
  - Kategorien, die noch ihre Nummer ab Werk tragen, bekommen die Nummer des Kontenrahmens (z. B. Spenden 420 → 430). Kategorien ausserhalb des Rahmens, deren Nummer er braucht, rücken auf den nächsten freien Platz (z. B. Anlässe (Einnahmen) 430 → 450). Die Vorschau im Einschalten-Dialog zeigt jede Änderung. Selbst vergebene Nummern und eigene Kategorien bleiben unverändert.
  - Kasse und Bank bekommen auf Wunsch die Nummern 111 ff.
  - Konten lassen sich in Gruppen ordnen (höchstens zwei Ebenen); Gruppen tragen keine Buchungen. Ein Bestandskonto lässt sich nur ohne Saldo archivieren.
  - Einfache Buchungen dürfen auch ein Bilanzkonto als Gegenkonto haben (z. B. «Bank an Debitoren»).
  - Mit eingeschalteter Buchhaltung braucht das Abschliessen eines Geschäftsjahres das neue Recht «Geschäftsjahr abschliessen» (mit zweitem Faktor und Passkey; ab Werk nur die Administration, die es der Kassier-Rolle gezielt geben kann).
  - Ausgeschaltet bleibt das Kassenbuch genau wie bisher.
  - Kontonummern sind je Organisation eindeutig und haben 1–6 Ziffern (optional mit Punkt). Hatten beim Update zwei Konten dieselbe Nummer, verliert das zweite sie; der Kontenplan zeigt es als Hinweis.
  - Datenexport und -import übernehmen den ganzen Kontenrahmen.

  Doku: folgt mit der Oberfläche «Kontenplan» (dieses Paket liefert Schnittstelle, Datenmodell und Rechte; die Seite entsteht nach dem Mockup).
  KI-Werkzeuge: geprüft – keine neue Seite und kein neuer Hauptknopf (Hilfe-Landkarte folgt mit der Oberfläche); Finanzzahlen für den Assistenten kommen mit dem eigenen Paket FK, der Connector bleibt ohne Finanzen.

- **Buchhaltung: Kontenplan, Journal und Buchungsmaske.** Die doppelte Buchhaltung bekommt ihre Oberfläche (Mockups 26–29). Mit eingeschalteter Buchhaltung erscheinen unter «Kasse» für ein doppisches Buch die Reiter **Kontenplan**, **Journal** und **Berichte**.
  - **Buchhaltung einschalten** (Einstellungen › Finanzen): ein zweistufiger Dialog wählt einen Kontenrahmen (Jugendorganisation oder Organisation allgemein) und nummeriert die Geldkonten aus dem Kassenbuch. Das Kassenbuch bleibt unverändert; ausgeschaltet ändert sich nichts.
  - **Kontenplan**: alle Konten nach Nummer, gegliedert in auf- und zuklappbare Gruppen mit Summe; Konten anlegen, umbenennen, archivieren, löschen (nur ohne Buchungen) und eine Vorlage anwenden. Systemkonten und Geldkonten bleiben geschützt.
  - **Journal** und **Buchungsmaske**: alle Buchungen mit Soll- und Haben-Konto, Filter nach Jahr, Konto, Termin, Text und Quelle, Sammelbuchungen aufklappbar. Neue Buchungen im Zeilen-Editor mit Live-Prüfung «Soll = Haben» (Buchen erst bei Ausgleich), Vorlagen, Belegen und kurzen Erklärungen zu Soll und Haben für Laien. Korrigiert wird nur per Storno mit Begründung.

- **Adressen und Kontaktdaten im Document Studio.** Mitgliederlisten und Serienbriefe kennen jetzt Übername, Mobilnummer, Geburtsdatum und einen mehrzeiligen Adressblock in Schweizer Form (auch für Rechnungen und Briefe nutzbar). Neu gibt es das Verzeichnis «Funktionen», das die Mitglieder nach ihrer Funktion gruppiert (Stand wählbar), sowie die Beispielvorlagen «Adressliste» und «Funktionen». Adresse, Telefon und Geburtsdatum erscheinen nur für Berechtigte mit dem Recht «Kontaktdaten ansehen» und zweitem Faktor; solche Exporte sind vertraulich. Eine vertrauliche Liste bleibt auch hier für Unberechtigte unsichtbar.

- **Buchhaltung: Budget je Aufgabenpaket.** Zusätzlich zum Jahresbudget und zum Projekt-/Lagerbudget (Termin) planst du ein Budget je **Aufgabenpaket** – eine eigene Kostenstelle neben dem Termin – und siehst daneben das Ist aus den gebuchten Beträgen dieses Aufgabenpakets (neuer Reiter «Aufgabenpaket-Budget» in der Kasse).
  - Beim Buchen wählst du optional ein Aufgabenpaket als Kostenstelle, unabhängig vom Termin – eine Buchung kann einen Termin UND/ODER ein Aufgabenpaket tragen.
  - Übersicht mit einer Zeile je Aufgabenpaket (Soll, Ist, Rest) und ein Detail je Aufgabenpaket mit Budget je Ertrags-/Aufwandkonto **oder** -Gruppe (wie beim Jahresbudget; steht beides, zählt in den Summen nur die Gruppe).
  - Das Ist zählt die Buchungen auf dieses Aufgabenpaket – Kassenbuch und Journal – je Buch und Geschäftsjahr unabhängig nachgerechnet (Rappen-Ganzzahlen, keine Personendaten in den Zahlen).
  - Überschreitung bei einem Aufwand wird deutlich markiert («über Budget») und oben als Hinweis gezeigt – die Buchungen bleiben möglich, hocX blockiert nichts; für eine höhere Ausgabe braucht es einen Beschluss oder eine Budget-Erhöhung.
  - Lesen mit «Finanzen lesen», erfassen/ändern mit «Finanzen verwalten»; nur mit Feature «Buchhaltung». Aufgabenpakete werden wie an der Buchung aufgelöst – nur Aufgabenpakete, die du sehen darfst (keine Pakete fremder Organisationen, kein Name an Personen ohne Zugriff auf Aufgabenpakete).
  - KI-Werkzeuge: geprüft – Hilfe-Landkarte und Benutzerdoku «Finanzen» ergänzt; Budget-Zahlen für den Assistenten kommen mit dem Paket «Finanz-KI», der Connector bleibt ohne Finanzen (Regel «kein Claude in Prod»).

- **Bankabgleich und Zahlungserinnerungen.** Mit der Buchhaltung importiert die Kasse unter «Kasse › Bankabgleich» den Kontoauszug der Bank (camt.053/054) und ordnet die Zahlungen den offenen Rechnungen zu.
  - Der Abgleich zeigt die Buchungen in drei Spalten «Eindeutig · Zu prüfen · Ohne Zuordnung». hocX schlägt je Zeile eine offene Rechnung (über die QR-Referenz oder Name und Betrag) oder eine einfache Buchung mit Kategorie vor. Je Zeile: Bestätigen, Andere Rechnung, Als Buchung oder Ignorieren; mit einem Klick lassen sich alle eindeutigen Treffer gesammelt bestätigen.
  - **Vollautomatik je Buch** (abschaltbar, Standard aus): nur eindeutige Treffer werden beim Import automatisch gebucht, alles andere kommt zur Kasse. Jede Auto-Buchung ist gekennzeichnet, protokolliert und mit «Rückgängig» stornierbar (nur im offenen Geschäftsjahr). Die hochgeladene Datei wird nie gespeichert.
  - **Erinnerungen** als Reiter unter «Kasse › Rechnungen»: hocX schlägt für überfällige Rechnungen Zahlungserinnerungen vor (erste nach 10, zweite nach 30 Tagen, einstellbar, zweite abschaltbar – **ohne Gebühren**). Die Kasse sendet sie einzeln oder gesammelt; wahlweise versendet hocX sie automatisch. Keine Erinnerung nach einer frisch eingegangenen Zahlung oder bei einem offenen Auszugsposten zur Referenz.
  - Auszüge, Zeilen und der Abgleich gehören zum Buch des Geldkontos. Passt eine Zahlung nur zu einer Rechnung in einem anderen Buch, bietet hocX sie als Vorschlag an und bucht sie im Buch der Rechnung (kein automatischer Innentransfer).
  Doku: Benutzerdoku «Finanzen › Bankabgleich» und «Erinnerungen».
  KI-Werkzeuge: geprüft – kein neuer Assistent-Zugriff; Hilfe-Landkarte um die Bankabgleich-Seite, den Import, die Einstellungen und das Senden der Erinnerungen ergänzt.

- **Beiträge und Rechnungslauf.** Mit dem Feature «Rechnungen» legt die Kasse Beitragsarten an (Betrag, Ertragskonto) und stellt mit einem Rechnungslauf die Mitgliederbeiträge als Rechnungen aus. Beiträge und Läufe gehören zu einem Buch; das Geschäftsjahr ist je Buch.
  - Zuordnung ohne Personenfelder: eine Beitragsart gilt für alle Personen einer **Liste** oder alle mit einer **Funktion**; bei mehreren Treffern entscheidet die Priorität. Die betroffenen Mitglieder werden erst beim Lauf live aufgelöst (ausgetretene bleiben aussen vor).
  - Der Lauf-Assistent führt durch «Was → Wer → Prüfen → Ausstellen und senden»: Vorschau mit Anzahl, Summe und Ausnahmen (ohne Adresse/E-Mail, nur Druck); Personen ausschliessen oder Betrag anpassen. Ausgestellt wird nur mit der zuletzt geprüften Vorschau; ändern sich die Daten, verlangt hocX eine neue Prüfung.
  - Das Ausstellen läuft im Hintergrund in Portionen und erzeugt je Mitglied eine QR-Rechnung (F4), idempotent und ohne Doppelrechnung: je Geschäftsjahr und Beitragsart erhält eine Person höchstens eine Rechnung, ausser in einem ausdrücklichen **Nachlauf**. Rechnungen mit E-Mail werden automatisch versandt, die übrigen über den **Sammeldruck** (ein PDF, nur für die Kasse mit zweitem Faktor; die Datei wird nach 24 Stunden gelöscht).
  - In der **Personenliste** zeigt eine Spalte den Beitragsstatus (bezahlt/offen/überfällig), nur mit dem Recht «Finanzen lesen».
  Doku: Benutzerdoku «Finanzen › Beiträge».
  KI-Werkzeuge: geprüft – kein neuer Assistent-Zugriff (Finanzzahlen kommen mit Paket FK); Hilfe-Landkarte um die Beitragsseite ergänzt.

- **Finanzberichte: Bilanz, Erfolgsrechnung und Gesamtsicht.** Mit eingeschalteter Buchhaltung zeigt die Kasse unter «Berichte» die Bilanz zu einem Stichtag (Aktiven = Passiven inklusive Jahresergebnis), die Erfolgsrechnung je Geschäftsjahr mit Vorjahresspalte und eine Auswertung je Gruppe oder Lager. Führt eine Organisation mehrere Bücher, kommt eine Gesamtsicht dazu: die Liquidität über alle Bücher und – über die doppelt geführten Bücher derselben Währung – eine konsolidierte Bilanz, deutlich als «konsolidiert, keine testierte Rechnung» gekennzeichnet; Kassenbücher stehen als Einnahmen-/Ausgaben-Summe daneben. Dazu der Kontenrahmen-Import aus CSV/Excel (mit Vorschau und Eröffnungssaldo) und ein verschlüsselter Export der Buchungen für Banana Buchhaltung. Alle Beträge rappengenau; jeder Bericht ist im Test unabhängig nachgerechnet.
  Doku: Finanzen › Berichte.

- **Buchhaltung: Budget mit Ist-Abgleich.** Mit eingeschalteter Buchhaltung planst du je Buch und Geschäftsjahr ein Budget und siehst daneben das Ist aus den gebuchten Beträgen (neuer Reiter «Budget» in der Kasse).
  - Budget je Ertrags-/Aufwandkonto **oder** -Gruppe: grob eine Gruppe (z. B. «300 Aufwand») und optional feiner einzelne Konten darunter. Steht beides, zählt in den Summen nur die Gruppe (keine Doppelzählung).
  - Das Ist ist dieselbe Zahl wie in der Erfolgsrechnung, je Buch und Jahr unabhängig nachgerechnet (Rappen-Ganzzahlen, keine Personendaten in den Zahlen).
  - Überschreitung bei einem Aufwand wird deutlich markiert («über Budget») und oben als Hinweis gezeigt – die Buchungen bleiben möglich, hocX blockiert nichts; für eine höhere Ausgabe braucht es einen Beschluss oder eine Budget-Erhöhung.
  - Lesen mit «Finanzen lesen», erfassen/ändern mit «Finanzen verwalten»; nur mit Feature «Buchhaltung». Das Modell ist das Fundament für die folgenden Finanzfunktionen (Finanzbeschluss → Budget → Ausgaben, Projekt-/Lagerbudgets).
  - KI-Werkzeuge: geprüft – Hilfe-Landkarte und Benutzerdoku «Finanzen» ergänzt; Budget-Zahlen für den Assistenten kommen mit dem Paket «Finanz-KI», der Connector bleibt ohne Finanzen (Regel «kein Claude in Prod»).

- **Mehrere Finanzbücher je Organisation.** Eine Organisation führt neben der Vereinskasse beliebig viele weitere, unabhängige Bücher (Kassen) – zum Beispiel eine Leiterkasse als einfaches Kassenbuch neben der Vereinskasse als doppelter Buchhaltung. Jedes Buch hat eine eigene Methode (Kassenbuch oder doppelte Buchhaltung mit Kontenrahmen), eine eigene Kategorienliste bzw. einen eigenen Kontenrahmen, eigene Geschäftsjahre mit eigenem Abschluss und einen eigenen Bericht. Verwaltet werden die Bücher unter Einstellungen › Finanzen › Finanzbücher (anlegen mit Methode und Kontenrahmen, umbenennen, Standard-Buch setzen, archivieren); ein Buch-Umschalter im Kopf der Kasse erscheint, sobald es mehr als ein Buch gibt. Bestehende Organisationen behalten genau ein Buch «Hauptbuch», das beim Update automatisch aus dem heutigen Finanzstand entsteht – es ändert sich nichts Sichtbares, bis ein zweites Buch angelegt wird. Die Rechte bleiben organisationsweit (das Buch ist ein fachlicher Filter, keine eigene Zugriffsstufe).
  Doku: Finanzen › Finanzbücher.

- **Buchhaltung: Projekt-/Lagerbudget je Termin.** Zusätzlich zum Jahresbudget planst du ein Budget je Projekt/Lager – das ist ein Termin (Anlass), z. B. ein J+S-Lager – und siehst daneben das Ist aus den gebuchten Beträgen dieses Anlasses (neuer Reiter «Projektbudget» in der Kasse).
  - Übersicht mit einer Zeile je Projekt/Lager (Soll, Ist, Rest) und ein Detail je Anlass mit Budget je Ertrags-/Aufwandkonto **oder** -Gruppe (wie beim Jahresbudget; steht beides, zählt in den Summen nur die Gruppe).
  - Das Ist zählt die Buchungen auf diesen Anlass – Kassenbuch und Journal – je Buch und Geschäftsjahr unabhängig nachgerechnet (Rappen-Ganzzahlen, keine Personendaten in den Zahlen).
  - Überschreitung bei einem Aufwand wird deutlich markiert («über Budget») und oben als Hinweis gezeigt – die Buchungen bleiben möglich, hocX blockiert nichts; für eine höhere Ausgabe braucht es einen Beschluss oder eine Budget-Erhöhung.
  - Lesen mit «Finanzen lesen», erfassen/ändern mit «Finanzen verwalten»; nur mit Feature «Buchhaltung». Termine werden wie an der Buchung aufgelöst – nur Termine, die du sehen darfst (keine Termine fremder Organisationen).
  - KI-Werkzeuge: geprüft – Hilfe-Landkarte und Benutzerdoku «Finanzen» ergänzt; Budget-Zahlen für den Assistenten kommen mit dem Paket «Finanz-KI», der Connector bleibt ohne Finanzen (Regel «kein Claude in Prod»).

- **Rechnungen mit QR-Zahlteil.** Mit dem Feature «Rechnungen» stellt die Kasse Rechnungen mit Schweizer QR-Zahlteil aus, verschickt sie per E-Mail mit PDF oder druckt sie, und erfasst Zahlungen. Jede Rechnung gehört zu einem Buch; QR-IBAN, Nummernkürzel und Zahlungsfrist werden je Buch eingestellt.
  - Der QR-Zahlteil wird nach den SIX-Richtlinien (IG 2.3) gebaut: nur strukturierte Adressen (Typ S), Referenz (QRR mit QR-IBAN, sonst SCOR) entsteht serverseitig.
  - Mit eingeschalteter Buchhaltung bucht das Ausstellen «Debitoren an Ertrag» und die Zahlung «Bank an Debitoren»; ohne Buchhaltung bucht erst die Zahlung «Bank an Ertrag». Gutschrift und Storno buchen spiegelbildlich.
  - Nach dem Ausstellen ist die Rechnung unveränderlich (Korrektur nur über Gutschrift oder Storno).
  - Jede Person sieht ihre eigenen Rechnungen unter «Meine Rechnungen» und lädt den QR-Einzahlschein als PDF.
  Doku: Benutzerdoku «Finanzen › Rechnungen».
  KI-Werkzeuge: geprüft – kein neuer Assistent-Zugriff (Finanzzahlen kommen mit Paket FK); Hilfe-Landkarte um die Rechnungsseiten ergänzt.

- **Listen intern oder vertraulich.** Jede Liste hat eine Stufe (Liste bearbeiten › Klassifizierung). Eine vertrauliche Liste sehen nur Personen mit der Stufe «Vertraulich» und zweitem Faktor; allen anderen fehlt sie in Listen, Profil, Suche, Document Studio, Statistik und historischer Ansicht. KI-Assistent (nur mit Bestätigung je Frage), Claude-Connector und Abgabebox erreichen sie nicht – auch in der Datenbank gesperrt. Als Quelle für Verantwortliche, Abgaben, Matrix-Spalten und Kreise je Eintrag ist sie gesperrt; ein Protokoll mit einem Block aus ihr wird sofort vertraulich. Senken nur mit Einstellungs-Recht, Begründung und zweitem Faktor. Bestehende Listen bleiben «Intern»; Listen mit heiklen Spaltentiteln tragen den Hinweis «Prüfen, ob vertraulich».

- **Pendenzen desselben Termins gruppiert.** In der Pendenzenliste, in «Meine Aufgaben» und auf dem Smartphone stehen Pendenzen, die am selben Termin hängen, wie eine Sammelpendenz unter einem Kopf mit dem Termin (Titel, Datum, Fortschritt); darunter jede Pendenz mit eigener Frist und Person. Wer den Termin nicht sehen darf, sieht einen neutralen Kopf ohne Termindetails.

- **Revisor-Recht mit Ablaufdatum.** Eine zugewiesene eigene Rolle (z. B. «Revisor») kann jetzt ein optionales Ablaufdatum tragen: Nach dem Datum erlischt der Zugriff automatisch – serverseitig erzwungen, nicht nur in der Anzeige. Das Erteilen und Verlängern verlangt wie jede Rollenänderung eine frische Anmeldung mit dem zweiten Faktor. Standardrollen bleiben unbefristet.

### Geändert

- **An- und Abmelden direkt in der Übersicht.** Termine mit «Anmeldung erforderlich» erscheinen jetzt als Aufgabe zuoberst in «Meine Pendenzen»: «Ich komme» / «Ich komme nicht» mit freiwilligem Grund, der Anmeldeschluss steht wie eine Frist darunter (ab drei Tagen davor orange). Nach der Antwort verschwindet die Aufgabe, lässt sich aber gleich wieder rückgängig machen. In «Termine & Fristen» zeigt jeder betroffene Termin den eigenen Antwortstatus (Antwort offen, angemeldet, abgemeldet, geschlossen). Das eigene Menü «Meine Termine» entfällt dadurch. Neu lässt sich pro Termin ein **Anmeldeschluss** (Datum/Zeit) wählen: danach können sich nur noch Leitungspersonen an- oder abmelden. Ebenfalls pro Termin wählbar ist, ob die **An-/Abmeldungen für alle Eingeladenen sichtbar** sind oder nur für die Leitung.

- **Ansprechperson nach dem Anmeldeschluss.** In der An-/Abmelde-Ansicht eines Termins steht nach dem Anmeldeschluss statt der Knöpfe die Zeile «Rückmeldung nicht mehr möglich · Anmeldeschluss war … · Fragen an …» mit der Leitung des Termins – gleich wie die Aufgabe in «Meine Pendenzen».

- **Rechnungs-Editor überarbeitet.** Der Editor für Rechnungsentwürfe zeigt jetzt das Rechnungsdatum mit berechnetem Fälligkeitsdatum, die Zahlungsangaben (Konto, Referenzart, Währung, geplante Erinnerungen) und eine A4-Vorschau mit Briefteil und QR-Zahlteil. Empfänger-Personen wählst du über eine Suche; hocX zeigt dabei nur, ob Adresse und E-Mail vorhanden sind (die Adresse selbst bleibt dem Recht «Kontaktdaten ansehen» vorbehalten und wird erst beim Ausstellen eingesetzt). Der Entwurf wird automatisch gespeichert, und **Ausstellen** vergibt Nummer und QR-Referenz direkt aus dem Editor.
  - In der Rechnungsliste zeigen die Reiter jetzt die Anzahl je Zustand, eine Suche findet Rechnungen nach Nummer oder Person, eine Spalte **Versand** zeigt den Zustellweg (E-Mail/Druck/App) und ein Aktionen-Menü öffnet die Rechnung oder lädt das PDF.
  KI-Werkzeuge: geprüft – kein neuer Assistent-Zugriff (nur Editor-/Listen-Feinschliff einer bestehenden Funktion).

- **Abgaben auf dem Handy: klarere Liste.** In der Abgaben-Liste auf dem Smartphone steht nun vor jeder Abgabe eine kleine Symbolkachel, die zeigt, wofür gesammelt wird (je Anlass, je Listeneintrag oder einmal für alle). Reine Darstellung, keine neuen Angaben.

Doku: nicht nötig – reine UI-Politur, keine neue Funktion oder Bedienung.

- **KI-Assistent: verlässlichere Antworten auf Datenfragen.** Quellen-Chips setzt hocX jetzt selbst aus den Werkzeugergebnissen, auf die sich die Antwort stützt (Titel oder Datum einer Sitzung bzw. eines Termins in der Antwort, sonst die Fundstellen der letzten Abfrage) – eine Antwort fällt nicht mehr weg, nur weil das Modell die Quelle nicht nennt; ohne jedes Werkzeugergebnis bleibt es bei «nichts gefunden». Bei Zählfragen kommen Zahlen nur noch aus hocX: eine frei geschriebene Zahl ersetzt hocX durch den passenden Wert oder entfernt den Satz, die Zahlen-Karte wählt hocX bei Bedarf selbst (Kalenderdaten, Uhrzeiten, Traktanden- und Sitzungsnummern bleiben). «Überfällig», «in den nächsten/letzten n Tagen» rechnet hocX über neue Filter der Werkzeuge (Pendenzen `overdue`, `due_within_days`, `completed_within_days`, Zählung `window_days`, Termine `upcoming_days`/`past_days`, Statistik `past_days`). Der Assistent sieht immer alle freigegebenen Werkzeuge mit kurzen Beschreibungen und Beispielen; die Protokoll- und Dateisuche sucht einzeln weiter, wenn alle Wörter zusammen nichts finden. Antwortet das Modell zuerst ohne Werkzeug, schickt hocX es einmal zu den Werkzeugen zurück; liefert es kein gültiges JSON, versucht hocX einmal das Ersatzmodell, ohne zusätzliche Abbuchung. Die Anonymisierung bleibt unverändert.

- **Einstellungen › Assistent in drei klaren Schritten.** Die Freigaben für den KI-Assistenten sind neu als aufeinander aufbauende Schritte gegliedert, mit dem Leitsatz «Alles ist ab Werk aus. Jeder Schritt baut auf dem vorigen auf.»: zuerst den Assistenten für die Organisation einschalten, dann «Fragen zu euren Daten» erlauben (mit den freigegebenen Bereichen Protokolle, Pendenzen, Termine und Dateien), zuletzt «Vertrauliche Inhalte mit Bestätigung je Frage» samt Verlauf. Neu lässt sich im dritten Schritt zusätzlich «Fragen zu Finanzzahlen» erlauben (Standard aus, nur zusammen mit vertraulichen Inhalten; an den KI-Anbieter gehen nur anonymisierte Summen und Anzahlen – Einzelheiten siehe Einstellungen › Finanzen).

- **Finanzarchiv vor der Löschung läuft im Hintergrund.** Das verschlüsselte Finanzarchiv (Buchhaltung, Rechnungen und Belege aller Bücher) wird nicht mehr synchron erzeugt, sondern als Hintergrundauftrag gebaut und anschliessend zum Download bereitgestellt. Das Anstossen blockiert den Löschablauf nicht mehr, auch bei vielen Belegen.

- **KI-Assistent: Oberflächen überarbeitet.** Im Assistenten ist «Mit vertraulichen Inhalten fragen?» jetzt eine eigene Entscheidungskarte mit Schloss und einem Hauptknopf (die betroffenen Objekte klappen auf, auf dem Smartphone bleibt der Knopf über der Eingabezeile), Hinweise wie «Markierte Stellen …» stehen als ruhige Zeilen, und ab 80 % zeigt eine Zeile das Restkontingent. Einstellungen › Assistent gliedern sich in nummerierte Schritte mit «Standard aus» und «Braucht Schritt 1»; Abo & Nutzung zeigt zusätzlich «Verfällt am» und den Tarif je Stufe, «Paket anfragen» bietet die Pakete als Karten an. In der Konsole hat die Konfiguration oben die Anbieter-Bestätigung mit «Bestätigt am …», ein Kartenraster und einen Speichern-Knopf, die Pakete zeigen Katalog und Zuweisung nebeneinander (Formular «Paket speichern» unter dem Katalog), und die Abrechnung warnt bei negativer Marge. In der Kopfzeile heisst der Knopf jetzt «Fragen», ist gleich hoch wie die Suche und trägt das Symbol und die Farbe des Assistenten.

- **hocX Nonprofit an die neuen Mockups angeglichen.** Der Reiter «Nonprofit» unter Abo & Nutzung zeigt je Zustand (kein Antrag, Entwurf, in Prüfung, zugelassen, abgelehnt, entzogen) eine Übersichtskarte mit Titel, kurzem Text und den passenden Eckdaten; der Antrag und die Bestätigung öffnen weiterhin im Popup, mit «Später weitermachen» und einem Speicherhinweis zum Entwurf. Im Entwurf steht jetzt der Fortschritt «N von 6 Pflichtangaben · es fehlen …». Die Nonprofit-Abos erscheinen als Karten mit Preis, Benutzer- und Speicherlimit aus dem Preiskatalog. Auf der öffentlichen Seite «hocX Nonprofit» beschreibt «So läuft die Anfrage» die drei Schritte Anfrage senden, persönliche Prüfung und Nonprofit-Abo.

- **Erinnern im Pendenz-Dialog mit Auswahl.** «Erinnern» steht jetzt neben dem Stand der Frist und öffnet «Erinnerung senden»: die Personen mit ihren Kanälen (E-Mail, App), die feste Nachricht und «An N Personen senden». Darunter steht, wann und an wen zuletzt erinnert wurde; sind alle schon erinnert, zeigt der Knopf «Heute erinnert» und wann es wieder möglich ist.

- **Personen-Oberflächen überarbeitet.** Im Block «Personen anzeigen» tragen Adresse, Telefon und Geburtsdatum den Hinweis «vertraulich»; die Warnung sagt, wer das Protokoll dann noch lesen kann («4 von 11 im Lesekreis «Vorstand» haben einen zweiten Faktor eingerichtet»), und der Protokollkopf zeigt «eben geändert: Kontaktspalten». «Lesekreise aus Matrix»: je Zustand genau ein Hinweis (Abgleich wartet mit Knopf «Abgleich übernehmen», noch kein abgeschlossenes Protokoll, Vorlage ohne Matrix), die Mitglieder zeigen ihre Herkunft («Matrix» oder «von Hand»), «Matrix lösen» fragt nach, und «Kreise aus Matrix» hat ein Häkchen je Spalte mit Personenzahl; gibt es den Kreisnamen schon, entsteht «Name (2)» und der bestehende Kreis bleibt unberührt. Einstellungen › Personen erklärt, was beim Wechsel der Funktions-Liste geschieht, und nennt in der Rückfrage Zahlen (Einträge, Lesekreise, Personen im Profil). «Mein Profil» heisst bei den Kontaktdaten «Meine Kontaktdaten», erklärt die eigene Sicht und zeigt ohne zweiten Faktor einen Hinweis mit Bestätigung statt eines Fehlers.

### Behoben

- **Nachfolge: Vorgänger endet am Vortag.** Bei «Nachfolge erfassen» endet die bisherige Person jetzt am Tag vor dem Wechsel und die neue beginnt am Wechseldatum. So zeigt die «von–bis»-Anzeige keine scheinbare Doppelbesetzung am Wechseltag mehr. Der Nachfolge-Dialog zeigt dazu eine Vorschau, und der Wechsel kann frühestens einen Tag nach dem Beginn der bisherigen Besetzung liegen.

- **Finanzbücher: Geldkonten bleiben fest ihrem Buch zugeordnet; Bankabgleich stellt Rückgängig genau auf die eigenen Buchungen.** Ein Geldkonto kann nach dem Anlegen nicht mehr in ein anderes Buch wechseln (hält Kassenbuch und Hauptbuch je Konto synchron). Beim Bankabgleich merkt sich hocX jetzt genau die beim Bestätigen erzeugten Buchungen – auch alle Teilbuchungen im Kassenbuch und einen Überzahlungs-Rest –, sodass «Rückgängig» nie eine gleichzeitig erfasste fremde Zahlung auf demselben Geldkonto storniert.
  Doku: nicht nötig – interne Integritätshärtung ohne sichtbare Änderung an Bedienung oder Oberfläche.

- **Umbuchung zwischen Büchern: nie im falschen Buch.** Wird im Umbuchungs-Formular das Buch gewechselt, wird das gewählte Konto jetzt sofort geleert und das Absenden gesperrt, solange die neue Kontoliste lädt oder nicht geladen werden kann – so wird nie mehr ein stehengebliebenes Konto gesendet. Zusätzlich lehnt hocX serverseitig jede Umbuchung ab, deren Konto nicht zum angegebenen Buch gehört. Damit kann eine Buchung nicht mehr versehentlich im falschen Buch landen.
Doku: nicht nötig – Fehlerbehebung ohne sichtbare neue Funktion.

- **Assistent: Datenfragen sauberer beantwortet.** Mehrere Mängel aus dem echten Betrieb behoben: (1) Eingesetzte Angaben (Namen, Beträge) sind in der Antwort nur noch dezent hervorgehoben und einmal in der Fussnote erklärt – der Zusatz «(von hocX eingesetzt)» klebt nicht mehr hinter jedem Namen (barrierefrei über Titel/Beschreibung, hell und dunkel). (2) Auf «Was wurde an der Sitzung besprochen?» fasst der Assistent jetzt Traktanden, Beschlüsse und wichtigste Punkte zusammen und nennt die Anwesenheit nur knapp als Zahl, statt die ganze Teilnehmerliste aufzuzählen. (3) «Welches ist das älteste Protokoll?» wird korrekt beantwortet (Protokolle lassen sich jetzt älteste zuerst auflisten). (4) Pendenzen lassen sich nach einem Stichwort im Aufgabentext durchsuchen («Wurde die Hütte reserviert?»); die Suche ist wie bei Protokollen auch unter Namensschutz sicher (Platzhalter werden aufgelöst, geratene Klarnamen nicht).

- **Storno einer Buchung ohne Kategorie im Hauptbuch.** Ein Storno bucht jetzt auf dasselbe Gegenkonto wie die stornierte Buchung. Bisher landete der Storno einer Ausgabe ohne Kategorie unter «Übrige Einnahmen» statt «Übrige Ausgaben», so dass Einnahmen und Ausgaben in der Auswertung je um den Betrag zu hoch waren (Ergebnis und Kassenbestand stimmten). Bestehende Stornos in offenen Geschäftsjahren korrigiert das Update automatisch; abgeschlossene Jahre bleiben unverändert. Fehler seit 1.13.

- **Gerätebindung: ungültiger Sitzungswert.** Ein ungültiger (Nicht-ASCII-)Sitzungswert in der Erneuerungsanfrage führt nicht mehr zu einem Serverfehler, sondern beendet nur die veraltete Browser-Sitzung.

- **fontTools-Aktualisierung (4.69.1) zurückgestellt.** Die neue Version bringt einen strengeren Schutz gegen überdimensionierte, komprimierte Schriften (WOFF-Dekompressions-Verhältnis); hocX bleibt vorerst auf der bewährten Version. Übernahme samt angepasster Prüfung ist für 1.19 vorgesehen.

- **Protokollnummern nach Datumsänderung.** Wird das Datum eines offenen Protokolls nach hinten verschoben, rücken die Protokolle dazwischen nach vorn und spätere werden nicht mehr um eins zu hoch nummeriert; das verschobene Protokoll behielt bisher oft seine alte Nummer.

- **Speicher-Migration: gleichzeitige Profiländerung.** Wurde das Zielprofil geändert (z. B. neue Zugangsdaten), während eine Migration angelegt wurde, merkte sich die Migration den alten Profilstand und brach beim Start mit «Profil geändert» ab. Die Anlage sperrt jetzt die beteiligten Profile und übernimmt den Stand nach der Änderung bzw. verlangt den neuen Verbindungstest.

- **Passkey-Notweg: Ausgetretene zählen nicht als weitere Person mit Rechteverwaltung.** Der hocX-Support konnte eine Rücksetzung nicht planen, solange ein ausgetretener Administrator mit aktivem Login-Schalter existierte; Hinweise gingen zudem an Ausgetretene.

### Sicherheit

- **Bankimport: Buchungsdaten nur über den internen Datenkanal.** Der isolierte camt-Leseprozess gibt die geparsten Buchungen (IBAN, Namen, Beträge) ausschliesslich über seinen Datenkanal an hocX zurück und nie an eine Logging-Senke; Fehlermeldungen enthalten weiterhin nur Fehlercode und -typ.

- **KI-Assistent, Zahlenprüfung gegen ReDoS gehärtet.** Die Erkennung freistehender Zahlen im Modelltext verarbeitet auch sehr lange Ziffernfolgen in linearer Zeit, statt in seltenen Fällen stark zu bremsen.

- **Abhängigkeitsprüfung.** Gemeldete Pillow-Schwachstelle ohne verfügbaren Fix (ImageMath-Division) begründet ausgenommen: hocX nutzt die betroffene Funktion nicht. Die Ausnahme fällt mit der nächsten Pillow-Version weg.

## [1.17.0] - 2026-12-16

### Wichtig beim Update

- **KI-Assistent: eigene Datenbankrolle für Datenfragen.** Die Migration `1620_assistant_a2` legt die nur lesende Rolle `hocx_assistant` an (ohne Anmeldung, kein neues Secret) und gibt allen Rollen mit «Assistent nutzen» das neue Recht «Assistent: Fragen zu Daten». Datenfragen bleiben auf der Plattform bei «niemand», bis in der Konsole Datum und Referenz der schriftlichen Bestätigung des Anbieters eingetragen sind.

- **Migrationen 1400–1660 in einem Durchgang.** Das Update fährt alle Migrationen von 1.17 in einer Transaktion. Daten ändern ausser 1620 (Rolle, Recht) und 1650 (Word-Import, je eigener Punkt) nur diese: `1520_list_profile` legt je Organisation die System-Liste «Funktionen» an (bestehende Listen bleiben unverändert und erscheinen nicht im Profil), `1510_contact_details_permission` führt das Recht «Kontaktdaten ansehen» ein (ab Werk nur Administration; eine Rolle, die es bekommt, wird MFA-pflichtig).
- **Neue Hintergrundjobs (laufen automatisch im job-worker, nichts einzurichten):** `list_assignment_sync` (täglich, Profil-Listen abgleichen), `publication_consistency` (täglich; der erste Lauf prüft alle bestehenden Veröffentlichungen und zieht zurück, was nicht mehr zum Zusammenhang passt – mit Audit-Eintrag und Hinweis an die Person, die veröffentlicht hat), `assistant_credits` (alle 5 Minuten), `assistant_reconcile` und `assistant_models_check` (täglich; ohne Zugangsdaten des Anbieters «nicht eingerichtet»), `contact_history_purge` (täglich; ohne gewählte Frist löscht er nichts).
- **Neue, optionale Einstellung `ASSISTANT_GLOBAL_DATA_CONCURRENCY`** (Standard 6): gleichzeitige Datenfragen des KI-Assistenten über alle Backend-Prozesse; eine Organisation belegt höchstens die Hälfte. Jede Datenfrage hält bis zu drei Datenbankverbindungen, darum nur zusammen mit dem Verbindungs-Pool erhöhen (RUNBOOK Abschnitt 17).
- **Datenbank ohne JIT:** die App setzt `jit=off` je Verbindung selbst; an der PostgreSQL-Konfiguration ist nichts zu ändern.
- **Datenbankrollen gelten für den ganzen PostgreSQL-Cluster.** Die neue Rolle `hocx_assistant` und die geänderte Mitgliedschaft von `hocx_app` betreffen jede Datenbank im selben Cluster. Mit `deploy.sh` hat jede Instanz ihren eigenen Datenbank-Container; Zusatzdatenbanken entstehen dort nur beim Restore-Test und beim Wiederherstellen in eine neue Datenbank, beide mit demselben Stand. Eigene Installationen, die mehrere hocX-Datenbanken in einem Cluster betreiben, aktualisieren alle Instanzen gemeinsam. Bei einem Rollback auf 1.16 bleibt die Rolle bestehen; sie wirkt dort nicht.

- **Word-Import entfernt (Migration `1650_remove_word_import`).** Läuft automatisch: das Original eines
  importierten Protokolls wird Anhang dieses Protokolls (Abschnitt «Word-Original», nie im PDF, Stufe
  des Protokolls, lesbar wie das Protokoll inkl. Lesekreis), seine erzeugten Fassungen räumt der Job
  `document_sync` ab; Originale ohne Protokoll werden vertrauliche Ablage-Dokumente. Der Kreis der
  Berechtigten erweitert sich nie. Anzahl je Weg als Hinweis (NOTICE) im Update-Log. Die Tabellen der
  Warteschlange, Lernprofile und Lernsignale werden gelöscht, Claude-Verbindungen ohne die Quelle
  «word_import» gespeichert. Die Traefik-Router `…-word-import` entfallen (Compose und eigene Domains,
  die Datei-Konfiguration wird beim Start neu geschrieben). Der Rückbau stellt nur das leere Schema her.

### Neu

- **KI-Assistent: Fragen zu euren Daten.** Neben der Hilfe zur Bedienung beantwortet der Assistent neu Fragen wie «Welche Pendenzen sind überfällig?» oder «Was wurde zum Budget beschlossen?». Er liest dafür Pendenzen, abgeschlossene Protokolle, Termine und Anwesenheit, Listen, Statistiken und Dateitexte – immer mit den Rechten der fragenden Person und höchstens bis «intern». Namen, Kontaktangaben, Beträge und Kennnummern gehen nur als Platzhalter an den KI-Anbieter und werden in der Antwort markiert wieder eingesetzt. Antworten nennen ihre Quellen mit Link in hocX; Zahlen rechnet hocX selbst (Zahlen-Karte mit «Gefilterte Liste öffnen»). Während der Antwort zeigt der Assistent die Schritte und lässt sich abbrechen; wird er auf der Standardstufe nicht fertig, prüft er automatisch gründlicher und nennt den Tarif. Vertrauliche Inhalte nur, wenn die Organisation es erlaubt und die Person es je Frage bestätigt (protokolliert). Eigener Schalter «Fragen zu euren Daten» unter Einstellungen › Assistent (Standard aus, Bereiche einzeln wählbar) und eigenes Recht «Assistent: Fragen zu Daten» (beim Update alle Rollen mit «Assistent nutzen»). Datenfragen werden erst freigegeben, wenn die schriftliche Bestätigung des Anbieters vorliegt.

- **KI-Assistent: «Gründlicher» und Quellen geschärft, Evaluation mit Testmandant.** Die Stufe «Gründlicher» liest Listen bis 30 Zeilen (Standardstufe 15) und läuft auch ohne Reservierung, wenn sie nichts kostet; der Hinweis «zählt wie 25 Fragen» erscheint nur noch, wenn tatsächlich abgebucht wird. Antworten aus Listen (`lists_search`, `list_get` mit Zahl «Einträge») und aus Dateitexten (`file_text_search`, `file_get_text`) tragen jetzt einen Quellen-Chip – vorher fielen sie unter die Quellenpflicht. Listenspalten mit Kennnummern (Mitglieder-, Kunden-, Lizenz-Nr. u. ä.) gehen wie Kontaktspalten nie an den Assistenten. Für die Entwicklung: synthetischer Testmandant, Testset mit rund 200 Fragen (de/fr/it/en, inkl. Prompt-Injection, Klarnamen, vertraulich, fremde Organisation) und Lauf-Werkzeug `backend/scripts/assistant_eval.py` (offline in der CI, echter Lauf nur auf dem Testhost, RUNBOOK 51). Pendenzen lassen sich neu nach Text durchsuchen (Aufgabe, Beschreibung, Tags) und nach der zuständigen Person filtern – im Assistenten nur über den Platzhalter der Frage («[Person 3]»), den hocX selbst auflöst; dazu zählt hocX alle Treffer («insgesamt»). Die Statistik aus Protokollen liefert die eigene Anwesenheit («ich») sowie die Zahlen je Person und je Monat als von hocX gerechnete Zahlen, so dass Fragen wie «Wie oft war ich anwesend?» mit Zahlen-Karte beantwortet werden; die Anwesenheit je Termin zusätzlich je Monat.

- **KI-Assistent: Kontingent je Organisation.** Jedes Abo kann ein monatliches Kontingent an «Fragen» für den Assistenten enthalten (Plattform-Admin › Preise). Eine Hilfe-Frage zählt wie 1 Frage, eine Frage zu euren Daten wie 5, eine gründliche Auswertung wie 25; gezählt werden nur Antworten mit Quelle. Unter *Einstellungen › Assistent* zeigt hocX Verbrauch und Rest des Monats sowie die letzten Monate. Ist das Kontingent leer, sind Datenfragen bis zum Monatswechsel pausiert, Hilfe-Fragen gehen mit einem Tageslimit je Person weiter – ohne Mehrkosten. Die Plattform-Konsole zeigt den Verbrauch je Organisation, die Modelltabelle hat neu die Stufen Daten und Gründlich mit Tarif und Einkaufspreis, und ein Monatsbudget für den Einkauf setzt bei Erreichen automatisch den Notschalter (im neuen Monat wieder gelöst).

- **KI-Assistent: Monatsgrenze je Organisation.** Neben dem Kontingent hat jede Organisation einen Kostendeckel je Monat (intern gemessen, Gratis-Hilfe zählt mit). Ist er erreicht, pausiert der Assistent nur für diese Organisation bis Monatsende; *Einstellungen › Assistent* zeigt das an. Den Standardwert legt das Abo fest (Plattform-Admin › Preise), in der Plattform-Konsole › Assistent lässt er sich je Organisation abweichend setzen (mit Audit). Das Tageslimit der Gratis-Hilfe je Person wird neu atomar gezählt: auch gleichzeitig abgeschickte Fragen überschreiten es nicht.

- **Paket anfragen und Reiter «Assistent» in Abo & Nutzung.** Personen mit «Einstellungen verwalten» fragen unter *Abo & Nutzung* mit **Paket anfragen** zusätzliche Pakete an – im Reiter *Assistent* Pakete mit mehr Fragen je Monat, im Reiter *Speicher* Speicherpakete. Die Anfrage bucht noch nichts: Der Betreiber bucht oder lehnt ab, die Organisation bekommt eine Mitteilung. Der neue Reiter *Assistent* zeigt «x von y Fragen», die Zusammensetzung des Kontingents (Abo plus Pakete), die Aufteilung Hilfe/Daten/Gründlich, die letzten sechs Monate und die offene Anfrage – ohne Aufschlüsselung je Person. In der Plattform-Konsole erscheinen offene Anfragen unter «Braucht Aufmerksamkeit» (neue Seite *Paket-Anfragen*); *Konsole › Assistent* hat neu die Reiter *Abrechnung* (Kontingent, Verbrauch in %, Einkauf, Erlös und Marge je Organisation, Aufteilung nach Stufe, Werkzeugaufrufen und Platzhaltern, CSV nur mit Zahlen) und *Pakete* (Katalog und Zuweisung). Ein täglicher Abgleich vergleicht die eigene Token-Summe mit dem Verbrauch beim Anbieter und die Modelltabelle mit dessen Modellliste (Preis, Beta, verschwundene Modelle); Auffälligkeiten erscheinen unter «Braucht Aufmerksamkeit».

- **KI-Assistent: Verlauf auf Wunsch.** Unter Einstellungen › Assistent › Verlauf wählt die Organisation «Kein Verlauf» (Standard), «7 Tage» oder «30 Tage»; hocX kann eine kürzere Obergrenze setzen (Konsole › Assistent, «Verlauf höchstens»). Mit Verlauf speichert hocX Frage und angezeigte Antwort, nur für die Person selbst: Knöpfe «Verlauf» und «Neue Unterhaltung» im Assistenten, Unterhaltungen einzeln oder ganz löschbar. Folgefragen schicken die letzten drei Paare der Unterhaltung als Zusammenhang mit, immer mit Platzhaltern statt Namen; Antworten mit vertraulichen Inhalten nur nach erneuter Bestätigung. Beim Öffnen prüft hocX die Quellen jeder Antwort erneut (Rechte, Stufe, gelöscht) und zeigt sonst «nicht mehr verfügbar». Der Verlauf steht in der eigenen Datenauskunft, nicht im Export der Organisation; der tägliche Aufräumjob löscht nach Ablauf, Verkürzen oder Ausschalten löscht sofort.

- **Claude-Verbindung: Suche in Protokollen und Dateien, Anwesenheit und Statistik.** Claude kann neu in den Texten abgeschlossener Protokolle suchen und bekommt je Treffer die Fundstelle (Protokoll, Traktandum, Block, kurzer Auszug), ebenso im erkannten Text freigegebener Dokumente. Dazu kommen von hocX gerechnete Zahlen zur Anwesenheit je Termin (Zu- und Absagen, festgestellte Anwesenheit) und eine Übersicht aus den Protokollen (Anzahl, Anwesenheit je Monat). Es gelten dieselben Regeln wie bisher: nur abgeschlossene Protokolle, höchstens «intern», Lesekreise und die Filter der Verbindung; keine Abmeldegründe, Bussen oder Finanzen. Mit Namensmaskierung ist die Suche nach Namen gesperrt, Personen erscheinen als «Person 1». Die Werkzeuge sind zugleich die Grundlage für Fragen zu euren Daten im KI-Assistenten (dort zusätzlich Listen, ohne Spalten mit Kontakt- oder vertraulichen Angaben).

- **Datei hochladen direkt in der Pendenzenliste.** In «Meine Aufgaben» und in der Pendenzenliste sitzt bei einer eigenen offenen Pendenz mit Abgabe ein runder Upload-Knopf an der Stelle des Abhak-Felds, dazu der Link «Datei hochladen» in der Quellzeile. Am Computer lässt sich eine Datei auch direkt auf die Zeile ziehen («Loslassen zum Hochladen», danach «… hochgeladen»); hochgeladen wird über denselben Weg wie in der Ablage der Pendenz, mit denselben Rechten und Prüfungen. Die Spalte «Aktion» in «Meine Aufgaben» entfällt, Abhak-Felder stehen vertikal mittig in der Zeile.

- **Kontaktdaten der Personen (Grundlage).** Zu jeder Person lassen sich Übername, Adresse (Zusatz, Strasse und Nr., PLZ, Ort, Land), Mobile, weitere Telefonnummer und Geburtsdatum erfassen. Telefonnummern werden einheitlich gespeichert (`079 123 45 67` → `+41 79 123 45 67`), die Schweiz ist als Land vorgegeben. Jede Person kann ihre eigenen Angaben selbst ändern und sieht dabei nur ihre eigenen. Neues Recht «Kontaktdaten ansehen» (Adresse, Telefon, Geburtsdatum; verlangt den zweiten Faktor, ab Werk nur die Administration); das bisherige Recht heisst neu «E-Mail-Adressen ansehen» und wirkt unverändert. Fremde Kontaktdaten ändern braucht zusätzlich «Teilnehmende verwalten». Jede Änderung steht mit dem alten Wert im Verlauf; wie lange der Verlauf bleibt, ist je Organisation einstellbar (ab Werk unbegrenzt). Kontaktdaten und Verlauf stehen in der eigenen Datenauskunft, reisen beim Export, Import und Kopieren einer Organisation mit und werden mit der Person gelöscht. Erfasste Übernamen ersetzt die Namensmaskierung der Claude-Verbindung wie Namen.
  Doku: nicht nötig – noch keine Oberfläche, die Benutzerdoku folgt mit der Oberfläche der Kontaktdaten.

- **Wer fremde Kontaktdaten ansieht, steht im Verlauf.** Öffnet jemand die Kontaktdaten (Adresse, Telefon, Geburtsdatum) oder deren Verlauf einer anderen Person, schreibt hocX einen Eintrag «Person · angesehen» ins Audit-Log: wer, wessen Angaben, wann – ohne Werte. Mehrere Aufrufe derselben Person innert 10 Minuten ergeben einen Eintrag, das Ansehen der eigenen Angaben keinen.

- **Kontaktdaten auf der Personenseite und in «Mein Profil».** Die Personenseite hat eine Karte «Kontaktdaten» mit Übername, Adresse, Mobile, weiterer Nummer und Geburtsdatum; der Übername steht zusätzlich beim Namen. Sichtbar ist die Karte nur mit dem Recht «Kontaktdaten ansehen» und in einer Sitzung mit zweitem Faktor – sonst erscheint ein Hinweis mit «Mit zweitem Faktor bestätigen». Mit «Teilnehmende verwalten» zusätzlich lassen sich die Angaben bearbeiten, der Verlauf mit alten Werten ansehen und ein Wert samt Verlauf entfernen (für Löschbegehren). Unter «Mein Profil» bearbeitet jede Person ihre eigenen Kontaktdaten selbst und sieht ihren eigenen Verlauf. Unter Einstellungen › Datenschutz › Aufbewahrung lässt sich der Verlauf alter Kontaktwerte auf eine Anzahl Monate begrenzen (ab Werk unbegrenzt). In der Rollenverwaltung heisst das bisherige Recht «E-Mail-Adressen ansehen»; das neue Recht «Kontaktdaten ansehen» ist mit Erklärung und MFA-Abzeichen aufgeführt.
  Doku: Mitglieder (Kontaktdaten), Konto (Meine Kontaktdaten), Rollen (Berechtigungen), Einstellungen (Aufbewahrung).

- **Lesekreise aus Matrizen.** Ein Lesekreis kann seine Personen aus einer Personen-Zeile einer Matrix der Sitzungsvorlage übernehmen – über alle Spalten oder eine bestimmte; **Kreise aus Matrix** legt je Spalte einen Lesekreis an (Name aus dem Spaltentitel). Massgebend ist das jüngste abgeschlossene Protokoll der Vorlage; ältere Abschlüsse ändern nichts, Wiedereröffnen lässt den Lesekreis stehen. Beim Abschliessen gleicht hocX erst ab und hält dann den Stand fest, die neu Eingeteilten lesen also das Protokoll, das sie eingeteilt hat. Die gebundene Zeile ändert nur, wer mit zweitem Faktor angemeldet ist; jede Änderung wird protokolliert, sich selbst eintragen kann nur, wer Lesekreise verwaltet. Bringt ein Abschluss mehr als 10 Neue oder die abschliessende Person selbst in einen Lesekreis, wartet der Abgleich auf die Übernahme durch die Kreis-Verwaltenden. Die gebundene Zeile trägt im Protokoll und im Zeilen-Designer der Vorlage das Kennzeichen «steuert Lesekreis …».

- **Listen: Grundlage für neue Feldtypen.** Listen-Spalten können technisch Zahl (mit Nachkommastellen und Einheit), Datum, Auswahl und Ja/Nein sein und als Pflichtfeld gelten; Summen für Zahlspalten, Sortierung nach Typ und Schweizer Format (`1’234.50`, `TT.MM.JJJJ`) überall gleich. Texte in Listen sind neu auf 10 000 Zeichen begrenzt. Wählbar in der Oberfläche mit dem nächsten Listen-Schritt.
  Doku: nicht nötig – noch keine Oberfläche, die Benutzerdoku folgt mit der Listen-Oberfläche.

- **Listen: Zahl, Datum, Auswahl, Ja/Nein und Pflichtfelder.** Im Spalten-Dialog gibt es neu die Datentypen *Zahl* (mit Nachkommastellen und Einheit), *Datum*, *Auswahl* (Optionen anlegen, umbenennen, sortieren) und *Ja/Nein*, dazu den Schalter *Pflichtfeld*. Die Tabelle bearbeitet die Werte direkt (Zahlen im Schweizer Format `1’234.50`, Datum `TT.MM.JJJJ`), zeigt eine Summe je Zahl-Spalte, sortiert nach Typ und filtert nach Option oder Ja/Nein. Neue Einträge werden erst mit allen Pflichtfeldern gespeichert; bestehende ohne Wert sind als *fehlt* markiert. Wird eine benutzte Option entfernt, fragt der Dialog mit der Anzahl, ob die Werte geleert oder auf eine andere Option umgehängt werden. Auch auf dem Smartphone.

- **Listen-Feldtypen in Protokoll, PDF, Export und Lesekreisen.** «Liste anzeigen» im Protokoll, die Komponente «Liste» im Document Studio und das PDF zeigen Zahl, Datum, Auswahl und Ja/Nein im Schweizer Format (Zahlen rechtsbündig, Ja/Nein als Haken), sortieren nach Typ und filtern nach *Option* bzw. *Ja/Nein*. Der neue Schalter *Summe anzeigen* am Block ergibt eine Summenzeile je Zahl-Spalte (im PDF bei Gruppierung je Gruppe). Abgeschlossene Protokolle behalten die Optionstexte vom Abschluss. Der CSV-/Excel-Export schreibt Zahlen als Zahl, Datum als Datum und Ja/Nein als Wort in der Sprache des Dokuments. Lesekreise aus Listen lassen sich nach einer Auswahl-Option oder einer Ja/Nein-Spalte filtern; der Filter hängt an der Option selbst, Umbenennen ändert nichts. Fällt die Option weg, zieht der Lesekreis beim Umhängen mit oder behält seine letzten Mitglieder («Quelle fehlt») – nie stilles Leeren. KI-Werkzeuge: keine neue Seite und kein Connector-Zugriff auf Listen, Hilfe über die Benutzerdoku.

- **Listen: Spalten umwandeln.** Wechselt eine Spalte von Text zu *Zahl*, *Datum*, *Auswahl* oder *Ja/Nein* (oder zurück zu Text), wandelt hocX die Werte um, statt sie zu leeren. Der Dialog zeigt vorher, wie viele Werte passen und welche nicht (mit Beispielen); beim Speichern heisst es *Abbrechen* oder *Umwandeln und Unpassende leeren*. Bei *Auswahl* entstehen die Optionen aus den vorhandenen Werten. Text-Spalten, die nur Zahlen oder Daten enthalten, bekommen den Hinweis *umwandeln?* – geändert wird nichts automatisch. Postleitzahlen und Nummern mit führender Null bleiben Text.
- **Listen: Import und «Liste aus Datei» mit Feldtypen.** Der Import liest Zahlen (`12,5`, `1’234.50`), Daten (TT.MM.JJJJ, ISO, Excel), Ja/Nein in vier Sprachen und Auswahl-Werte (unbekannte werden neue Optionen); «Liste aus Datei» schlägt diese Typen vor. Passt eine Zelle nicht, bleibt sie leer und wird gemeldet; fehlt ein Pflichtwert, wird die Zeile ausgelassen und der Rest importiert. Die Fehlerzeilen lassen sich mit Grund als CSV oder Excel herunterladen.

- **Protokoll-Block «Personen anzeigen».** Im Protokoll-Editor gibt es unter «Block hinzufügen» › «Aus hocX» den neuen Block **Personen anzeigen**: alle aktiven Mitglieder, die Teilnehmenden der Sitzung, die Mitglieder eines Kreises (nur für Personen, die Kreise verwalten) oder die Personen einer Profil-Liste (z. B. «Funktionen», auch nur ein Eintrag). Spalten: Name, Übername, je Profil-Liste die Bezeichnungen und – nur mit dem Recht «Kontaktdaten ansehen» und zweitem Faktor – Adresse, Telefon und Geburtsdatum. Darstellung als Tabelle, nach einer Profil-Liste gruppiert (eine Person steht in jeder ihrer Gruppen, auf Wunsch mit unbesetzten Einträgen) oder als kompakte Namensliste; sortierbar nach Nachname, Vorname oder einer Spalte. Zuweisungen gelten per Sitzungsdatum, «Daten aktualisieren» holt den aktuellen Stand, beim Abschliessen wird der Block eingefroren. Zeigt der Block Kontaktdaten, ist das Protokoll sofort «vertraulich» – schon das offene Protokoll, ohne Ausnahme der Organisation oder Vorlage; der Dialog sagt das beim Wählen, die Stufe im Protokollkopf nennt den Grund «enthält Kontaktdaten». Entfernt man die Kontaktspalten wieder, fällt die Stufe zurück, ausser ein anderer Grund oder die gewählte Stufe hält sie oben. Wer das Recht nicht hat, kann Kontaktspalten weder wählen noch über Vorlagen oder «Daten aktualisieren» füllen. Über die Claude-Verbindung und den Assistenten erscheint der Block nur als Namensliste (ohne Übernamen, Funktionen und Kontaktdaten). Der Block lässt sich beim Abschliessen in die Vorlage übernehmen und erscheint im PDF als Tabelle bzw. Namensliste.

- **Funktionen und Zuweisungen im Profil.** Neue System-Liste «Funktionen» (Spalten Funktion, Personen, Gremium, Seit) in jeder Organisation, beim Update automatisch angelegt; sie erscheint immer im Profil und lässt sich nicht löschen. Unter Einstellungen › Personen kann stattdessen eine bestehende Ämter- oder Funktionsliste die Rolle übernehmen – Einträge, Lesekreise, Abgaben und Verantwortliche bleiben. Weitere Listen kommen mit dem neuen Schalter «Im Profil zeigen» ins Profil (bestehende Listen bleiben aus). Auf der Personenseite und unter «Mein Profil» zeigt der Abschnitt «Funktionen und Zuweisungen» je Eintrag nur seine Bezeichnung, mit Zeitraum und aufklappbarem Verlauf. hocX führt den Verlauf selbst bei jeder Listenänderung; eine Datumsspalte «Gültig seit» erlaubt Rückdatieren. Der Verlauf steht in der Datenauskunft und reist beim Export und Import einer Organisation mit.

- **Termin direkt im Protokoll anlegen.** Im Dialog «Termin verknüpfen» legt **Neuen Termin erstellen** einen Termin an (Titel, Datum, Tag, Beginn, Ende, Standort) und verknüpft ihn im selben Schritt mit dem Block – angelegt wird erst mit **Erstellen und verknüpfen**, ein Abbruch hinterlässt nichts. Die Stufe folgt dem Protokoll (höchstens die eigene Rolle), Anwesenheit und Einladungskreis der Vorgabe des Tags wie im Kalender. **Rückgängig** im Hinweis entfernt Block und Termin, solange der Termin unberührt ist (bis 10 Minuten, nur für die anlegende Person). Der Termin zeigt «Angelegt in Protokoll …» mit Link für alle, die das Protokoll lesen dürfen. Das Anlegen von Terminen steht neu auch im Audit-Protokoll.

### Geändert

- **Abgaben-Karten aufgeräumt.** Alle Karten einer Reihe sind gleich hoch, der Fuss mit «Mit Link» bzw. «Nur intern» und «Öffnen» sitzt immer unten, und ein Klick irgendwo auf die Karte öffnet die Abgabe. «Link kopieren» ist ein Symbol neben dem Aktionsmenü und wird nach dem Kopieren kurz zum Häkchen («Link kopiert»). Hinweise wie «Zurzeit nicht in der Abgabebox» stehen als eine Zeile mit Textlink («Zeitfenster bearbeiten»), Status wie «1 fehlt noch» als Etikett neben dem Zähler. Die Zeile unter dem Titel ist kürzer, z. B. «Für jeden Anlass mit Tag «Anlass» · jeweils bis 14 Tage danach».

- **Leistung: Datenbank ohne JIT.** Alle Verbindungen der App (Webseite, Hintergrund-Worker, Claude-Verbindung und Assistent) laufen ohne JIT-Übersetzung von PostgreSQL. Kurze Abfragen mit vielen Sichtbarkeitsbedingungen wurden sonst bei jedem Aufruf neu übersetzt und dadurch spürbar langsamer (z. B. die Übersicht). Bisher war JIT nur in der Übersicht abgeschaltet.

- **Popups im Protokoll-Editor neu gestaltet.** Alle Dialoge im Editor folgen einem Aufbau: Kopf mit Symbol, Titel und einer Zeile Kontext, Fuss links mit Hinweis, Schritt oder Nebenaktion und rechts «Abbrechen» und dem Hauptknopf; Bestätigungen sind kompakt mit Symbol im Ton (rot bei Löschen). Die **Einstellungen eines Blocks** öffnen sich als Seitenbereich rechts, das Protokoll bleibt sichtbar; Zeitraum und Darstellung als Segmente, Spalten der Terminliste als Chips, Speicherzustand mit «Nochmals» im Fuss. **Termin verknüpfen** zeigt den Schritt im Fuss und die Felder gruppiert nach Termin, Personen und weiteren Feldern. **Klassifizierung** zeigt die Stufen als Karten, **Stufe senken** ist ein eigener Schritt mit Begründung. **Design ändern** ist ein grosser Dialog mit der Vorschau links, die **Kapitelsuche** erscheint oben als Befehlsfenster und die **Hilfe zum Ablauf** direkt an den vier Schritten. «Personen wählen» hat den Filter «Gewählt». Die Funktionen bleiben gleich; Dialoge und ihr CSS laden erst beim Öffnen.

- **Protokoll abschliessen: neuer Dialog.** Die Folgen stehen als drei Punkte (eingefroren, signiertes PDF, E-Mails mit Anzahl Personen und offener Pendenzen), der Weg zurück als Fussnote. Änderungen für die Vorlage sind eingeklappt, nach Art gruppiert und nicht mehr vorausgewählt; je Gruppe gibt es «Alle» und «Keine». Nach «Protokoll abschliessen» bleibt der Dialog offen und zeigt den Fortschritt (Eingefroren, E-Mails, PDF), danach «PDF öffnen». Auf dem Smartphone erscheint derselbe Dialog als Blatt, neu auch mit der Auswahl für die Vorlage.

- **Dialog «Neues Protokoll» neu gestaltet.** Vorlagen sind sichtbar statt in einer Auswahlliste:
  bis vier als Karten, darüber als Liste mit Suche («Zuletzt verwendet», «Alle Vorlagen»). Das Datum
  hat eine Schnellwahl (Heute/Morgen) und übernimmt die in der Vorlage eingetragene nächste Sitzung
  samt Herkunft. Gibt es am gewählten Datum schon ein Protokoll derselben Vorlage, zeigt der Dialog
  einen Hinweis mit Link. Die Vorschau zeigt Nummer und Titel wie ein Dokument; eine schon vergebene
  Nummer meldet der Dialog direkt am Feld. Unten links «Word-Dokument importieren», auf dem Smartphone
  dasselbe als Blatt von unten. Doku: Protokolle › Protokoll erstellen.

- **Termin-Dialog neu gestaltet.** Kopf mit Datum, Zeit, Standort und Chips für Tag, Stufe und «Abgesagt» (Klick auf die Stufe öffnet «Stufe ändern»); bei «Nicht gespeichert» sendet **Nochmals** erneut. Die Übersicht zeigt links Beschreibung und Programm, rechts die Eckdaten (Zeitraum, Standort, Tag, Zyklus, Teilnehmeranzahl, Herkunft), die beim Scrollen stehen bleiben. «Teilnehmer & Status» heisst jetzt **Personen**: Rollen als Zeilen, die Auswahl klappt in der Zeile auf; «Abgesagt» steht nur noch im Menü. **Weitere Felder** sind nach Zeiten, Zahlen und Texten gruppiert. Neue Termine legt **Termin erstellen** unten an; die übrigen Reiter öffnen sich danach. Ist die Anwesenheit abgeschlossen, schlägt die Teilnehmeranzahl die Zahl der Anwesenden vor (von Hand überschreibbar).
- **Reiter «Anwesenheit» neu gegliedert.** Aus: Schalter mit drei Schritten. An: Einstellungen in einer Zeile (aufklappbar), Zahlen mit Balken, eigene Rückmeldung, Liste mit Filter und Suche. Ab Beginn setzt du den Status mit vier Knöpfen je Person (per Tastatur mit Pfeiltasten, auf dem Handy als Kürzel); abgeschlossen bzw. im Protokoll erfasst zeigt ein Hinweis den Stand. Beim Abmelden wählst du den Grund per Knopf, auch stellvertretend.
- Die Terminseite nennt «Termine dieser Organisation · … kommend».

- **Startseite lädt schneller.** Die Übersicht (`GET /api/dashboard`) lädt Lesekreise und Abgabe-Aufträge über der Klassifizierungsgrenze je Anfrage nur noch einmal statt in jedem Widget, rechnet ohne JIT-Übersetzung der Datenbank (die Sichtbarkeitsbedingungen der Klassifizierung lösten sie bei jedem Aufruf aus) und das Widget «Dateien» sowie die erste Seite «Neueste zuerst» der Dateiliste werten die Sichtbarkeit nur noch über die neuesten Dateien aus (gleiches Ergebnis, Rückfall auf die volle Abfrage). Gemessen mit 50 000 Dateien: Übersicht eines Schreibenden 2,8 s → 0,26 s, eines Admins 0,32 s → 0,26 s. Neuer Server-Timing-Header je Widget, in der Testhost-Abnahme (TH-22) ausgewiesen.

- **Personenseite neu gestaltet.** Der Kopf zeigt Name mit Übername, E-Mail zum Kopieren und Chips für Status, Login und Rollen; Reiter springen zu den Karten, die zweispaltig stehen (auf dem Smartphone untereinander). Stammdaten, Mitgliedschaft und Bussentarif erscheinen zuerst als Text; «Bearbeiten» öffnet nur die jeweilige Karte, die auch einzeln gespeichert wird (die gemeinsame Speicherleiste entfällt, sie bleibt nur für geänderte Rollen). Kontaktdaten mit Symbolen und anklickbarer Nummer, Funktionen mit Bezeichnung, Gremium und Zeitraum, «Login & Rollen» als Zusammenfassung mit «Verwalten ›». «Ämtli» heisst in der Oberfläche überall «Funktion».

- **Protokoll-Status überall mit denselben Namen.** Filter, Badges, Dashboard, «Meine Termine», Mobilansicht und PDF zeigen den Status wie die Schrittanzeige im Editor: «In Vorbereitung», «Sitzung», «Nachbearbeitung», «Abgeschlossen» (statt Geplant, Vorbereitet, Durchgeführt). Nur die Anzeige ändert sich; Daten und Abläufe bleiben gleich.

### Entfernt

- **Word-Import für Altprotokolle.** Der Assistent (Warteschlange, Prüfschritte, gelernte Zuordnungen)
  ist entfernt. Er erkannte nur Dokumente, die schon zu einer bestehenden Vorlage passten, und konnte
  Inhalte unbemerkt auslassen. Inhalte bereits importierter Protokolle bleiben unverändert;
  ihre Originaldatei hängt nach dem Update am Protokoll (Abschnitt «Word-Original», nur in der App,
  lesbar wie das Protokoll). Noch nicht importierte Originale liegen unter «Dateien», als «vertraulich»
  eingestuft. Alle Originale tragen den Tag «Word-Import» und gehen nie an Claude oder den Assistenten;
  gelernte Zuordnungen und Analysen sind gelöscht. Claude-Verbindungen verlieren die Dateiquelle
  «Word-Importe» (war sie die einzige, entfällt der Bereich «Dateien» der Verbindung). Ein neuer Import, der Altprotokolle vollständig übernimmt und aus
  dem eigenen Word-Dokument eine Vorlage erstellt, ist in Arbeit; bis dahin Altprotokolle als Datei
  ablegen. Doku: Benutzerdoku «Word-Import» durch Hinweis ersetzt.

### Behoben

- **Abo & Nutzung: Reiter «Assistent» und «Paket anfragen» unabhängig von Nonprofit.** Die Sichtbarkeit hing im Code an einer Nonprofit-Bedingung; sie folgt jetzt allein dem Recht «Einstellungen verwalten», auch für Organisationen ohne Nonprofit-Berechtigung oder ohne gebuchten Assistenten.

- **Plattform-Admin: Passkey-Abfrage bei allen bestätigungspflichtigen Aktionen.** Einige Aktionen der Konsole (z. B. Speichern unter Konsole › Assistent) zeigten nur die Meldung «Diese Aktion muss mit einem Passkey bestätigt werden», ohne dass der Browser nach dem Passkey fragte. Die Konsole fragt den Passkey jetzt zentral ab und führt die Aktion danach aus.

- **Anliegen: Vorschau behält Bindestriche.** In der Anliegen-Liste verlor die Vorschau des Textes alle Bindestriche und Unterstriche («E-Mail» wurde zu «EMail», «2026-12-31» zu «20261231»); jetzt wird nur die Markdown-Formatierung entfernt.

- **Assistent: bessere Hilfe-Antworten.** Fragen wie «Im Export meines Protokolls ist die Schriftfarbe grau, wie ändere ich das auf Schwarz?» finden jetzt die Anleitung im Corporate Design (Erweiterte Optionen › Alle Farben › Text); die Suche kennt Synonyme wie Schriftfarbe, Textfarbe, Nebentext, Export und Ausdruck. Die Hilfe nennt für Protokolle nur noch die Status In Vorbereitung, Sitzung, Nachbearbeitung und Abgeschlossen. Fragen zur Anbindung an JublaDB, MiData oder CeviDB werden beantwortet statt abgelehnt. Die Absage nennt «keine Rechts- oder Steuerberatung» nur noch bei solchen Fragen, sonst eine neutrale Formulierung mit passenden Seiten.
- **Assistent: weniger Abbrüche bei Antworten des Sprachmodells.** Antworten mit unüblichen Zeilenumbrüchen, Codezaun oder abgeschnittenem JSON führten zu «bad_response»; sie werden jetzt toleranter gelesen, und bei einer unbrauchbaren Antwort wiederholt hocX den Aufruf einmal mit dem Ersatzmodell, ohne zusätzliche Abbuchung. Die Einordnung hat mehr Platz (400 statt 200 Tokens). Anleitungen zum Hochladen von Dokumenten und zum Verschieben von Terminen stehen jetzt ausdrücklich in der Hilfe.

- **Textfeld im Protokoll bekommt den Fokus zuverlässig.** Beim Wechsel zum nächsten oder vorigen Block mit Strg+Enter bzw. Strg+Umschalt+Enter konnte der Cursor ausnahmsweise nicht im Textfeld landen, sodass Tippen und Escape ins Leere gingen. Das Feld holt sich den Fokus jetzt nach, solange nichts anderes ihn hat.

- **Backup ohne Fehlerprotokoll-Eintrag «Abfrage ohne Mandantenkontext».** Der nächtliche Backup-Lauf bindet für seinen Datenbank-Snapshot den Systemkontext jetzt über den gemeinsamen Weg, statt ihn am Messsystem vorbei zu setzen; der tägliche Eintrag `RlsUnscopedQuery` des Backup-Workers entfällt. Zusätzlich prüft der Lauf, dass er unter der Row-Level-Security alle Organisationen sieht, und bricht sonst mit einer klaren Meldung ab, statt still eine unvollständige Sicherung zu schreiben.

- **Blöcke während des Abschliessens.** Wird ein Protokoll genau in dem Moment abgeschlossen, in dem jemand einen Block hinzufügt, sortiert, einstellt, zurücksetzt, löscht oder seinen Titel ändert, wird die Änderung jetzt abgelehnt, statt noch im abgeschlossenen Protokoll zu landen.

- **Fotos: «Tag N» in der Zeitleiste übersetzt.** Die Überschrift eines Tages im mehrtägigen Termin («Sommerlager, Tag 2») stand in allen Sprachen auf Deutsch.

- **Anmeldung bei gesperrter Organisation.** Ist eine Organisation zur Löschung vorgemerkt, erscheint die Meldung beim Anmelden jetzt in der eingestellten Sprache statt immer auf Deutsch.

- **Bildverarbeitung unter Last.** Bei vielen gleichzeitigen Bildaufträgen lehnte der Bilddienst Anfragen mit «zu viele Verbindungen» ab. Aufträge warten jetzt kurz in einer Warteschlange, jeder Dienst schickt nur wenige gleichzeitig und versucht es bei Auslastung nach kurzen Pausen erneut. Ein Ausfall erscheint im Fehlerprotokoll nur noch einmal je Viertelstunde statt aus jedem Dienst einzeln, und gescheiterte Foto-Analyseaufträge einer Organisation werden je Fehlerart zu einem Eintrag zusammengefasst.
- **Uploads hängen bei ausgelastetem Bilddienst nicht mehr.** Optionale Bildauswertungen während eines Uploads (Ähnlichkeitsprüfung, Vorschau, Qualität, Metadaten), auch in der Abgabebox, warten höchstens wenige Sekunden auf den Bilddienst. Ist er ausgelastet, wird die Datei sofort ohne dieses Ergebnis gespeichert; Vorschau und Metadaten holt ein Hintergrundlauf nach. Hintergrundläufe warten weiterhin länger. Die Sicherung prüft ihre Sicht unter der Mandantentrennung jetzt über alle geschützten Tabellen.

- **Protokollseite lädt weniger CSS.** Die Protokollseite lud 403 KB Stile und lag damit über der Grenze von 400 KB der Abnahme; jetzt sind es 359 KB, die Startseite mit verlinkten Protokollen 379 statt 423 KB, «Pendenzen» 256 statt 274 KB. Die Stile des mobilen Protokoll-Editors, der Block-Dialoge, der Pendenzen-Dialoge und des Pendenzen-Kalenders sowie der Pendenzen-Bussen laden erst mit der jeweiligen Ansicht. Ursache der Lücke: Next.js lädt beim Vorladen des Links «Meine Aufgaben» in der Seitenleiste das CSS seines Layouts auf jeder Seite mit; das zählte die Prüfung im Build nicht. Sie rechnet es jetzt mit, und ein neuer Browser-Test (`css-page-weight.spec.ts`) misst wie die Abnahme. Keine sichtbare Änderung.

- **Import: Spaltenzuordnung bleibt nach einem Vorschaufehler bedienbar.** Schlug die Vorschau nach dem Ändern einer Zuordnung fehl, verschwand die ganze Zuordnung; jetzt bleibt sie stehen, der Import ist bis zur nächsten erfolgreichen Vorschau gesperrt.

- **Listen (mobil): Fehlermeldungen übersetzt.** Beim Löschen einer verwendeten Liste und bei Listen, die an Lesekreise gebunden sind, zeigte die mobile Ansicht den deutschen Rohtext des Servers; jetzt erscheinen dieselben übersetzten Meldungen wie auf dem Desktop (bei verwendeten Listen mit den Fundstellen).

- **Vorlagen-Dialog: Muster-Vorschau rechnet mit dem Schweizer Datum.** Ohne gewähltes Protokolldatum nahm die Vorschau das UTC-Datum; zwischen 00:00 und 02:00 Schweizer Zeit zeigte sie noch den Vortag (am 1.1. also Vorjahr mit falschem Zählerstand und Vereinsjahr).

- **Jahreszyklen: «Aktuell» berücksichtigt den Stichtag-Tag.** Die Zyklus-Karte und die Vorschau im Formular rechneten das aktuelle Zyklusjahr nur nach dem Monat des Stichtags; bei einem Stichtag mitten im Monat (z. B. 15.7.) stand zwischen Stichtag und Monatsende das vorherige Jahr. Jetzt gilt dieselbe Regel wie im Backend.

- **Listen: Person nur einmal je Zelle.** Eine Personen-Zelle speichert dieselbe Person nicht mehr mehrfach, wenn die Anfrage sie wiederholt.

- **Weitere feste deutsche Texte im Protokolleditor übersetzt.** «Kein Inhalt» und «Nächste Sitzung» in schreibgeschützten eingebetteten Blöcken sowie die Warnung «Anwesenheit/Busse eventuell nicht synchron» erschienen in jeder Sprache auf Deutsch.

- **Teilnehmer-Auswahlfelder im Protokolleditor übersetzt.** «Teilnehmer wählen», «Auswählen…» und «N ausgewählt» (Formular-, Matrix- und Listenblöcke, Terminfelder) erschienen in jeder Sprache auf Deutsch.

### Sicherheit

- **Abgabebox: keine verwaisten Dateien.** Scheitert das Speichern einer Abgabe nach der Virenprüfung, entfernt hocX auch die Dateien wieder, die bis dahin schon abgelegt waren.

- **KI-Assistent: Pseudonymisierung vor jedem Senden.** Bevor hocX etwas an den KI-Anbieter schickt, ersetzt es Namen von Personen (auch Übernamen), den Namen der eigenen und von Partnerorganisationen, E-Mail-Adressen, Telefonnummern, Adressen mit PLZ/Ort, Geldbeträge und Kennnummern (IBAN/Konto, Mitglieder-, AHV-Nummer) durch Platzhalter wie «[Person 1]» und setzt sie in der Antwort wieder ein. Kalenderdaten, Sitzungs- und Traktandennummern bleiben, Geburtsdaten gehen nie hinaus. Die Erkennung läuft lokal in hocX (bekannte Personen, Organisationen und Adressen plus feste Muster) und ist nicht abschaltbar. Gilt ab sofort für die Frage selbst und für jedes Werkzeugergebnis der kommenden Datenfragen. Platzhalter werden nur für tatsächlich gesendete Angaben zurückgesetzt; gleich lautender Text in den Daten wird nie ersetzt.

- **Finanzen: heikle Änderungen bestätigen.** Buchungen ändern, löschen oder stornieren, Konten und Belege löschen, ein abgeschlossenes Geschäftsjahr wiedereröffnen sowie kassierte Bussen wieder öffnen oder zurückerstatten verlangen jetzt eine erneute Bestätigung mit dem eigenen Faktor, wenn die Anmeldung schon länger zurückliegt.

- **Gemeinsame Bearbeitung: Entzug wirkt sofort.** Verliert eine Person das Leserecht für ein Protokoll, endet ihre offene Live-Verbindung zu diesem Protokoll sofort und nicht erst nach einer Wartezeit.

- **Ersteinrichtung des Passkeys weiter abgesichert.** Richtet ein Plattform-Admin-Konto seinen ersten Passkey ein, erfahren alle anderen Owner-Personen sofort davon. Bei Organisationskonten gilt eine Passkey-Einrichtung im Anmeldevorgang nur, solange das Konto beim Abschluss noch angemeldet werden darf, und sie steht im Verlauf der Organisation.

- **Sitzungen ausserhalb des eigenen Lesekreises bleiben neutral.** Wer das Protokoll einer Sitzung nicht lesen darf, sieht zum Termin keine Zahlen zur Anwesenheit anderer mehr, und Mitteilungen zu einer eigenen Busse nennen dann nur das Datum der Sitzung.

- **Veröffentlichung folgt dem Zusammenhang.** Steigt die Stufe eines Bildes, einer Datei, eines Albums, eines Abgabe-Auftrags, eines Exports oder eines Protokolls, zieht hocX abhängige Veröffentlichungen sofort in der Datenbank zurück und hält es im Audit fest: ein abgeschlossenes Protokoll mit einem nicht mehr öffentlichen Bild ebenso wie Dateien, deren Zusammenhang nicht mehr öffentlich ist. Ein späteres Senken veröffentlicht nichts still wieder. Eine nächtliche Prüfung (Job «Prüfung der Veröffentlichungen») zieht zusätzlich zurück, was keinen Stufenwechsel auslöst – etwa Bussen, die nach dem Abschluss an einem veröffentlichten Protokoll entstehen – und meldet es der Person, die veröffentlicht hat.
- **Protokolle mit Bildern veröffentlichen.** Beim Veröffentlichen eines Protokolls werden seine Bilder im selben Schritt mitveröffentlicht (sofern höchstens «intern»; ein vertrauliches Bild verhindert es weiter). Abgeschlossene Protokolle mit Bildern liessen sich bisher kaum veröffentlichen.

- **Tabellen-Import stärker abgeschottet.** Hochgeladene Excel-Dateien liest hocX jetzt in einem Prozess, der weder ins Netz darf noch Programme starten kann – dieselbe Abschottung wie bei der Bildverarbeitung. Damit laufen alle Schritte, die nicht vertrauenswürdige Dateien öffnen, in abgeschotteten Diensten.

- **Neutrale Fehlermeldungen mit Fehler-ID.** Unerwartete Fehler nennen dem Client nur noch eine neutrale Meldung und eine kurze Fehler-ID; die internen Einzelheiten (Stacktrace, SQL, Pfade) stehen vollständig nur im Fehlerprotokoll, über die Fehler-ID auffindbar (Register X-02).
- **Erkennung von Enumeration nach der Anmeldung.** Zusätzlich zur Häufung abgelehnter Zugriffe erkennt hocX jetzt, wenn ein angemeldetes Konto in kurzer Zeit viele *verschiedene* Objekte erfolglos anfragt (systematisches Durchprobieren von IDs), und löst ein Sicherheitsereignis aus (Register D-01).
- **Zusätzliche Datenbank-Grenze für die Claude-Verbindung.** Auch der aus Dateien erkannte Text folgt in der Datenbank der Stufe der Datei: die nur lesende Rolle der Claude-Verbindung (und die Werkzeug-Phase des Assistenten) liest keinen Text aus Dateien über «intern» (Register K8-O1).
- **Zusätzliche Grenze für Lesekreise aus Listen.** Ein einzelner Abgleich aus einer Liste oder Matrix kann einem Lesekreis nicht mehr auf einen Schlag sehr viele Personen geben – auch nicht über einen automatischen Weg ohne handelnde Person (Register L1-O1).

## [1.16.0] - 2026-12-14

### Wichtig beim Update

- **Jedes Protokoll gehört zu einem Termin.** Das Update legt für Protokolle ohne Termin automatisch einen Sitzungstermin an (Datum und Titel des Protokolls); hängen mehrere Protokolle derselben Sitzungsvorlage am selben Termin, bekommt jedes weitere einen eigenen Termin. Die Anwesenheit der Protokolle wird in die neuen Termin-Zeilen übernommen; abgeschlossene Protokolle, ihre PDFs und die Statistik bleiben unverändert. Diese Termine erscheinen danach in der Terminliste und im Kalender-Abo, ebenso künftige Termine aus «Nächste Sitzung». Ein Termin mit Protokoll lässt sich erst nach dem Protokoll löschen.

- **Migrationen 1110–1350 laufen automatisch, mit zwei einmaligen Bereinigungen.** In offenen Protokollen verliert ein Textblock, der denselben Titel wie sein Traktandum trägt, diesen doppelten Titel (abgeschlossene Protokolle bleiben unverändert). Eine Dokumentsprache, die gleich der Sprache der Organisation ist, fällt weg; eine abweichende bleibt als «Ausnahme: Dokumente in …» mit «Zurücksetzen» unter Einstellungen › Organisation. Kein Knopf nötig.

- **Nachverfolgen ist bei neuen Protokollen aus.** Bestehende Protokolle behalten ihre Einstellung; wer Änderungen markiert haben will, schaltet sie im Protokoll-Kopf ein.

- **KI-Assistent bleibt aus.** Ohne Freigabe in der Konsole (Betrieb › Assistent), Abo-Funktion `assistant`, Opt-in der Organisation und Recht «Assistent nutzen» ist er für niemanden sichtbar. Die Einstellungen `ASSISTANT_PROVIDER`, `ASSISTANT_BASE_URL` und `ASSISTANT_API_KEY[_FILE]` dürfen leer bleiben.

- **Vertrauliches nur noch verschlüsselt herunterladen.** Ab «vertraulich» laden Dateien, Fotos, Belege, Abgaben und Protokoll-PDFs nur noch als PDF bzw. ZIP mit Passwort herunter; Ansehen in hocX bleibt wie bisher. Support auf die neue Seite «Vertrauliche Datei herunterladen» hinweisen.

- **Exportsprache: die Wahl im Export-Dialog gilt** auch bei Vorlagen mit fester Sprache; die feste Sprache ist nur noch vorbelegt.

- **Neue Rechte und Mitteilungs-Kategorien.** «Anwesenheit erfassen» (Standard: Schreiber, Präsident, Admin) und «Assistent nutzen» (beim Update für alle Rollen, wirkt erst mit eingeschaltetem Assistenten). Neue Mitteilungs-Kategorien «Termine und Anwesenheit», «Lesekreise aus Listen» (für «Lesekreise verwalten») und «Veröffentlichen» (für «Öffentlich teilen»); eigene Rollen bei Bedarf unter Zugriff › Rollen prüfen.

### Neu

- **Anwesenheit pro Termin.** Die Anwesenheit gehört jetzt zum Termin: je eingeladene Person eine Zeile mit Rückmeldung (offen, zugesagt, abgemeldet) und festgestellter Anwesenheit. Termine haben einen Reiter «Anwesenheit» mit Schalter «Anwesenheit erfassen», Einladungskreis (derselbe Kreis wie bei den Lesekreisen, getrennt zugeordnet), Abmeldefrist, Zahlen und Liste; ohne Protokoll lässt sich die Anwesenheit dort erfassen und abschliessen. Vorgaben kommen aus der Sitzungsvorlage bzw. dem Tag. Das Protokoll zeigt und bearbeitet dieselben Zeilen, auch die eingebettete Anwesenheit in Matrix-Spalten mit Termin.
- **Meine Termine.** Unter «Meine Termine» und in der Übersicht melden sich Eingeladene mit «Ich komme» / «Ich komme nicht» an oder ab, mit Grund (Kategorie und freiwillige Notiz). In der Frist abgemeldet ist «entschuldigt» vorbelegt, danach «verspätet abgemeldet» zum Entscheid der Leitung. Den Grund sehen nur die Person und wer die Anwesenheit erfasst; die Notiz wird 90 Tage nach dem Termin gelöscht. Neues Recht «Anwesenheit erfassen» (Schreiber, Präsident, Admin), zusätzlich die Leitung des Termins. Statistik zählt abgeschlossene Termine ohne Protokoll mit.

- **Belege an Buchungen.** In der Kasse hängst du an jede Buchung eine oder mehrere Quittungen als PDF oder Bild – beim Erfassen, nachträglich an der Buchung oder zuerst den Beleg und daraus die Buchung («Aus Beleg erfassen», mit Termin-Auswahl). Am Smartphone fotografierst du die Quittung direkt. Belege laufen durch dieselbe Upload-Prüfung wie alle Dateien (Dateityp, Grösse, Virenprüfung, Speicherplatz), sind «intern» eingestuft und nur in der Kasse sichtbar (Rechte wie die Kasse), nie unter Dateien, in Links oder in der Claude-Verbindung. Die Abrechnung je Termin zeigt die Belege jeder Buchung und lädt sie als passwortgeschützte ZIP-Datei herunter. An abgeschlossenen oder stornierten Buchungen lassen sich Belege ergänzen, aber nicht löschen. Ohne Texterkennung.

- **Belege als «vertraulich» markieren.** Einzelne Belege einer Buchung lassen sich auf «vertraulich» setzen (Zeichen in der Belegliste, mit «Finanzen verwalten»); Standard bleibt «intern» wie die Buchung. Vertrauliche Belege sehen, öffnen, laden und exportieren nur Personen mit entsprechender Stufe und zweitem Faktor – auch die ZIP-Datei der Abrechnung je Termin und der Belegzähler lassen sie sonst aus. Herabstufen verlangt zweiten Faktor, Bestätigung und Begründung, jede Änderung wird protokolliert. Die Claude-Verbindung sieht Belege weiterhin nie.

- **Buchungen mit Terminen verknüpfen, Abrechnung je Termin.** In der Kasse ordnest du eine Buchung beim Erfassen oder Bearbeiten einem Termin zu (z. B. einem Lager); zur Wahl stehen nur Termine, die du sehen darfst. Ein Filter «Termin» zeigt die Buchungen und Summen eines Termins. Die neue Abrechnung je Termin – erreichbar aus der Kasse und über «Abrechnung» im Termin-Dialog – zeigt Einnahmen, Ausgaben, Saldo und alle Buchungen je Konto und lässt sich über das Document Studio als PDF, CSV oder Excel exportieren (Tabellen standardmässig mit Passwort). Rechte wie bei der Kasse; Hauptbuch und Geschäftsjahre bleiben unverändert, ein gelöschter Termin lässt seine Buchungen bestehen.

- **Termin an der Buchung auch im Protokoll und am Smartphone.** Die Erfassungszeile im Protokoll-Block «Transaktionen» hat ein Feld «Termin», vorbelegt mit dem Termin des Protokolls (sofern sichtbar). Am Smartphone lässt sich der Termin beim Erfassen und Bearbeiten einer Buchung wählen.

- **Claude-Zugriff: Sichtbarkeit, Pendenzen-Zahlen, Termin-Filter und Quellen.** Das neue Werkzeug `hocx_whoami` erklärt, was eine Verbindung sieht und warum ein Bereich fehlt (nicht gewählt, von der Organisation nicht erlaubt, Leserecht fehlt, nichts ausgewählt), samt Namensmaskierung und Obergrenze «intern». `todo_stats` liefert von hocX gerechnete Zahlen zu den Pendenzen (offen, erledigt, überfällig, fällig in 7/30 Tagen, wahlweise je Tag) mit genau den Regeln der Pendenzenliste – ohne Entwürfe, Vertrauliches und Bussen. Die Terminliste filtert zusätzlich nach Kategorie, ohne abgesagte und (ohne Namensmaskierung) nach Titel. Pendenzen, Termine und Protokolle tragen eine Quelle (Titel, Datum, relativer Pfad in hocX).

- **Pendenzen im Protokoll im neuen Design.** Der Pendenzen-Block ist leichter: ein runder Kreis zum Abhaken, die Aufgabe als Text (ein Klick macht ihn bearbeitbar), darunter Person und Fälligkeit als gleich hohe Chips. Die Fälligkeit steht nur noch einmal in der Zeile (Kalender-Symbol, überfällig rot, bald fällig gelb), das freie Datum wählst du im Fälligkeitsmenü. Erledigte Pendenzen zeigen «Erledigt TT.MM.». Löschen ist ein Papierkorb-Symbol, das beim Darüberfahren oder mit der Tastatur erscheint; «Als Abgabe einsammeln» bleibt im ⋯-Menü. Neue Pendenzen erfasst du über «Pendenz hinzufügen». Oben steht nur noch «X offen · Y erledigt», ohne Balken und Spaltenköpfe. Der Hinweis, wer die Pendenzen erst nach dem Abschluss sieht, steht einmal unter der Liste. Gleich aussehen die Pendenzen, die während der Sitzung entstehen. Die Funktionen bleiben dieselben.

- **Sicherheit neu aufgebaut.** Zugriff › Sicherheit zeigt oben den Stand (zweiter Faktor, Passkey, Anzahl Admins), darunter die Karte «Anmeldung» mit den Stufen 1–3 und die Karte «Protokolle» (Vier-Augen-Prinzip, Ausnahme für Bussen und Ein- und Austritte, einklappbare Abweichungen). Die Passkey-Pflicht wählst du neu als «Nur Admins», «Bestimmte Rollen» oder «Alle Logins»; Hinweise zu fehlenden Faktoren stehen direkt bei der Stufe. Regeln und Bestätigungen bleiben unverändert; Lockern der Passkey-Pflicht über die Auswahl fragt neu nach.

- **KI-Assistent: Hilfe zur Bedienung (Standard aus).** Ein Assistent beantwortet Fragen zur Bedienung von hocX aus der Benutzerdoku, zeigt mit «Hierhin» die passende Seite und hebt Knöpfe hervor (Hilfe-Landkarte `help/map.json`, `data-help-id`), und erklärt fehlende Rechte oder Abo-Funktionen samt Admins, die helfen können. Er sieht keine Inhalte der Organisation; Fragen und Antworten werden weder gespeichert noch geloggt, gezählt wird nur ohne Inhalt (90 Tage). Öffnen über den Knopf in der Kopfzeile, ein eigenes Kürzel oder «Assistent fragen: …» in der Suche. Vier Ebenen, alle aus: Plattform (niemand/Pilot/alle, Notschalter), Abo-Funktion `assistant`, Opt-in der Organisation (Einstellungen › Assistent, mit Bestätigung und frischer Anmeldung), Recht «Assistent nutzen» (beim Update für alle Rollen). Nur europäische Anbieter (Infomaniak, OpenAI-kompatibel), Endpunkt und Schlüssel nur aus der Server-Konfiguration (`ASSISTANT_PROVIDER`, `ASSISTANT_BASE_URL`, `ASSISTANT_API_KEY[_FILE]`); die Konsole (Betrieb › Assistent, nur Owner) verwaltet Freigabe, Pilot-Organisationen, Grenzen und die Modelltabelle und zeigt nur Zahlen. Migration `1170_assistant_a1`, Job `assistant_cleanup`.

- **Stufe für Dateien, Fotos, Alben und Abgaben.** Jede Datei und jedes Foto ist «Intern» oder «Vertraulich» – in Ablage, Galerie, Alben und Abgaben, einzeln oder per Mehrfachauswahl (**Stufe ändern** bzw. **Stufe**). Vertrauliches sehen nur Personen, deren Rolle «Vertraulich» sieht und die mit dem zweiten Faktor angemeldet sind: in Liste, Vorschau, Download, Suche und Übersicht. Hochstufen darf, wer Dateien bzw. Fotos verwaltet; senken geht nur mit Begründung und zweitem Faktor und wird protokolliert. Ein Album hat eine Stufe, die zugleich Standard für neue Fotos ist; eine Abgabe gibt ihre Stufe an die eingereichten Dateien weiter. Fotos eines Protokolls folgen dem Protokoll; ein vertrauliches Foto macht das Protokoll beim Abschliessen vertraulich. Bestehende Dateien bleiben «Intern».

- **Vertrauliches nur verschlüsselt herunterladen.** Vertrauliche Dateien, Fotos, Belege, Abgaben und Protokoll-PDFs lassen sich weiterhin in hocX ansehen, herunterladen aber nur mit Passwort: hocX öffnet dafür die Seite **Vertrauliche Datei herunterladen**. PDFs gibt es als **PDF mit Passwort** (öffnet in jedem PDF-Programm) oder als **ZIP mit Passwort** (das unveränderte PDF, prüfbar über die Echtheitsprüfung), alle anderen Dateien und «Alle Dateien als ZIP» als ZIP mit Passwort (AES-256). hocX speichert das Passwort nicht. CSV- und Excel-Exporte vertraulicher Dokumente – etwa der Abrechnung je Termin – entstehen nur noch verschlüsselt; im Exportverlauf steht bei vertraulichen PDFs **Verschlüsselt herunterladen**.
- **Stufe senken überall gleich.** Für Protokolle, Dateien, Alben, Abgaben und Termine braucht das Senken der Stufe das Bearbeiten-Recht, eine Begründung und eine frische Bestätigung mit dem zweiten Faktor; jede Änderung steht im Audit-Protokoll.
- **Echtheitsprüfung ohne Angaben bei vertraulichen Dokumenten.** Die Prüfseite bestätigt bei vertraulichen PDFs nur, dass sie echt sind – ohne Titel, Status, Version und Datum.
- **Bussen behalten ihre Stufe.** Eine Busse zu einer Pendenz aus einem vertraulichen Protokoll bleibt vertraulich, auch wenn die Pendenz gelöscht wird.

- **Vertrauliches nie per E-Mail.** Betrifft eine Mitteilung etwas Vertrauliches – eine Aufgabe oder Busse aus einem vertraulichen Protokoll, eine vertrauliche Abgabe oder einen vertraulichen Termin –, enthält die E-Mail nur einen neutralen Hinweis und den Knopf **In hocX öffnen**, ohne Titel, Namen, Betrag oder Datum. In der Glocke erscheinen solche Einträge als «Neue Pendenz (vertraulich)» usw. ohne Titel; wird etwas nachträglich auf «Vertraulich» gestellt, verschwinden Titel und Inhalt auch aus bisherigen Einträgen. Die Fotosuche findet Fotos nicht mehr über Titel vertraulicher Protokolle, Abgaben und Alben, und Abgabe-Links zeigen keine vertraulichen Termine.

- **Stufe für Termine.** Jeder Termin ist «Intern» oder «Vertraulich» (im Termin unter **⋯** › **Stufe ändern**). Vertrauliche Termine sehen nur Personen, deren Rolle «Vertraulich» sieht und die mit dem zweiten Faktor angemeldet sind – in Terminliste, Kalender, «Meine Termine», Übersicht, Anwesenheit und Auswahllisten. Im Kalender-Abo und in CalDAV erscheinen sie als Block «Vertraulich – in hocX öffnen» ohne Titel, Beschreibung und Ort; Mitteilungen zur Anwesenheit per E-Mail und im Postfach nennen keinen Inhalt, nur den Link. Über Claude und Abgabe-Links sind vertrauliche Termine nie sichtbar, in Dokumenten (Terminlisten, Jahresprogramm) fehlen sie. Hochstufen darf, wer Termine bearbeitet; senken geht nur mit Begründung und zweitem Faktor und wird protokolliert. Bestehende Termine bleiben «Intern».

- **Abgeschlossene Protokolle veröffentlichen.** Auch ein abgeschlossenes Protokoll lässt sich mit denselben Regeln veröffentlichen (Bearbeiten-Recht, «Öffentlich teilen», zweiter Faktor, Begründung beim Senken). hocX erstellt dabei eine neue PDF-Fassung mit dem Vermerk «Öffentlich»; die bisherige Fassung bleibt im Verlauf und auf der Prüfseite echt. Bei jedem Statuswechsel Richtung Abschluss prüft hocX den Inhalt veröffentlichter Protokolle neu (Bussen, Personaldaten, Bilder) – auch bei Protokollen aus der Zeit vor 1.15 – und zieht die Veröffentlichung bei Bedarf zurück: mit Eintrag im Audit-Protokoll und Hinweis in der Glocke an die Person, die veröffentlicht hat.

- **Veröffentlichen vorbereitet (Schnittstelle für hocX CMS).** Die Stufe «öffentlich» macht einen Inhalt erst sichtbar, wenn er zusätzlich veröffentlicht ist. Veröffentlichen braucht für Protokolle, Termine, Dateien und Fotos, Alben und Abgaben das Bearbeiten-Recht, das Recht «Öffentlich teilen» und eine frische Bestätigung mit dem zweiten Faktor (beim Senken von «intern» zusätzlich eine Begründung); Zurückziehen geht jederzeit, und wer die Stufe wieder anhebt, zieht die Veröffentlichung automatisch zurück. Beides steht im Audit-Protokoll. Eine Schaltfläche und die Anzeige auf der Webseite folgen mit hocX CMS; beim Update ist nichts veröffentlicht.

- **Lesekreis aus einer Liste: Stand beim Abschluss.** Kommen die Personen eines Lesekreises aus einer Liste, hält hocX beim Abschluss eines Protokolls fest, wer aus der Liste dazugehört. Spätere Änderungen an der Liste ändern nichts mehr an abgeschlossenen Protokollen: Wer später in die Gruppe kommt, liest sie nicht, wer sie verlässt, liest sie weiter. Rollen und von Hand gewählte Personen gelten weiter lebend. Wiedereröffnen setzt das Protokoll auf den Lesekreis zurück; beim erneuten Abschluss gilt der dann aktuelle Stand. Wer Lesekreise verwaltet, kann Personen einem Stand nachträglich zulassen oder sie entfernen (protokolliert; die Bedienung dafür folgt in einem späteren Schritt). Export, Import und Kopie einer Organisation nehmen die Stände mit.

- **Lesekreise aus Listen bedienen.** Unter Zugriff › Lesekreise übernimmt ein Lesekreis seine Personen auf Wunsch aus einer Liste («Mitglieder aus Liste»: Liste, Personenspalte, optional nur Einträge mit einem bestimmten Wert), mit Vorschau, wie viele Personen das heute ergibt, wie viele davon ohne Login oder ohne Leserecht sind und wie viele Personen die Liste bearbeiten können. «Kreise aus Gruppenliste» legt je Eintrag einer Gruppenliste einen Lesekreis an. Personen aus der Liste sind im Dialog markiert, der neue «Verlauf» zeigt Bindungen und Abgleiche mit Anlass, Handelnden und den Personen, die dazukamen oder wegfielen. Listen, die Lesekreise steuern, tragen das Kennzeichen «Steuert Lesekreise: …» und fragen vor Änderungen nach dem zweiten Faktor; im Protokoll-Kopf und beim Zuweisen von Pendenzen steht bei solchen Lesekreisen «aus Liste».

- **Lesekreise aus Listen.** Ein Lesekreis kann seine Personen aus einer Personenspalte einer Liste übernehmen (auf Wunsch nur Einträge mit einem bestimmten Wert), oder eine Gruppenliste ergibt je Eintrag einen eigenen Lesekreis, der mit dem Eintrag entsteht, sich umbenennt und archiviert wird. Änderungen an der Liste wirken sofort, werden protokolliert und den Personen gemeldet, die Lesekreise verwalten; einmal täglich gleicht hocX alle gebundenen Lesekreise ab. Gebundene Listen bearbeitet nur, wer mit dem zweiten Faktor angemeldet ist; niemand kann sich ohne «Lesekreise verwalten» selbst eintragen oder viele Personen auf einmal hinzufügen, und eine gebundene Liste lässt sich nicht löschen. Personen ohne Login werden geführt und markiert, lesen damit aber nichts. Export, Import und Kopie einer Organisation nehmen die Bindungen mit.

- **Neue Liste aus Datei.** «+ Neue Liste» bietet neben «Leere Liste» auch «Aus Datei (CSV/Excel)»; ohne Listen stehen beide Knöpfe direkt auf der Seite. Die Spalten kommen aus der Kopfzeile, hocX schlägt je Spalte einen Typ vor (Person bzw. Personen nur, wenn jeder Wert eindeutig einer Person entspricht, Termin im Format «TT.MM.JJJJ – Titel», sonst Text). Name und Typ lassen sich je Spalte ändern, Spalten weglassen, der Listenname wird aus dem Dateinamen vorgeschlagen. Die Vorschau ist die des Listen-Imports (Auswahl bei mehrdeutigen Personen und Terminen, optional Personen anlegen). Anlegen und Füllen laufen in einer Transaktion: scheitert der Import, entsteht keine Liste. Gleiche Grenzen, Dateiprüfung und Rechte wie Import und Anlegen; protokolliert als `list.created_from_file` ohne Inhalte.

- **Markierung → Notizen.** Ist im Protokoll-Editor Text markiert, hängt das Öffnen der Notizen (Strg+Alt+N oder Knopf «Notizen») ihn als neue Zeile ans Ende der Sitzungsnotizen an – ohne etwas zu überschreiben und je Markierung nur einmal. Gespeichert wird wie beim Tippen, auch in der Zusammenarbeit.

- **Termine und Listen direkt im Protokoll.** «Block hinzufügen» bietet neu **Termin verknüpfen** (zuerst den Termin wählen – passende Termine zum Traktandum zuerst –, dann die Felder wie Datum, Beginn und Ende, Standort, Leitungsteam) und **Liste anzeigen** (eine Liste aus «Listen» mit Darstellung, Spalten, Gruppieren, Sortieren, Filter und «Leere Felder hervorheben»). Die Felder eines verknüpften Termins lassen sich im Protokoll bearbeiten und ändern den Termin selbst; ohne Recht auf Termine bleiben sie lesend. «Verknüpfung lösen» entfernt den Block, der Termin bleibt im Kalender. Zwischen zwei Blöcken fügt «+» einen Block ein, im leeren Text öffnet die Taste «/» dasselbe Menü; Blöcke lassen sich am Griff ziehen (Tastatur: Alt+Pfeil auf dem Griff). Pendenzen-Blöcke haben die Einstellung «Standardmässig zuweisen an». In der Gliederung tragen Traktanden, die nur in diesem Protokoll entstanden sind, «nur hier». Offene Pendenzen aus Blöcken, die im Protokoll entstanden sind, gehen ins nächste Protokoll mit. Auf dem Smartphone: «Block hinzufügen» je Traktandum und ein Menü je Block.

- **Blöcke direkt im Protokoll hinzufügen, sortieren und einstellen.** Am Ende jedes Traktandums steht «Block hinzufügen» (Text, Pendenzen, Bild, Terminliste; mit Suche). Das Menü «⋮» am Block bietet «Einstellungen», «Titel ändern», «Nach oben»/«Nach unten», «Im PDF ausblenden» und – nur bei Blöcken, die im Protokoll entstanden sind – «Block löschen». Die Einstellungen (Titel, Ausgabe im PDF, Titel als Untertitel, bei Pendenzen die Fälligkeit nach Tag, bei der Terminliste Zeitraum, Tags, Anzahl, Sortierung und Spalten) speichern sofort und gelten nur in diesem Protokoll. Blöcke aus der Vorlage lassen sich ebenso anpassen und mit «Auf Vorlage zurücksetzen» wiederherstellen; Typen, die nur die Vorlage kennt, zeigen «In der Vorlage ändern». Kennzeichnung «nur in diesem Protokoll» bzw. «aus der Vorlage · angepasst». Beim Abschliessen lassen sich neue und angepasste Blöcke in die Vorlage übernehmen. Andere offene Editoren sehen die Änderungen sofort.

- **Titel im Protokoll direkt ändern.** Ein Klick auf den Titel eines Traktandums oder eines Blocks im Protokoll-Editor macht ihn zum Eingabefeld (Tastatur: Enter oder F2 auf dem Titel). Enter oder Verlassen speichert, Esc bricht ab, ein leerer Titel bleibt unverändert. Die Gliederung und andere offene Editoren zeigen den neuen Titel sofort. Die Änderung gilt nur in diesem Protokoll; in abgeschlossenen Protokollen und ohne «Sitzungen bearbeiten» bleibt der Titel reiner Text.
- **Lesekreis im Protokoll-Kopf als Chip.** Der Lesekreis steht jetzt als Chip neben der Klassifizierung (Gruppe «Zugriff») statt als grosser Knopf. Die Auswahl öffnet sich direkt darunter: alle Lesekreise mit Beschreibung und Anzahl Rollen und Personen, archivierte sichtbar, aber nicht wählbar, die Mitglieder des gewählten Kreises mit Hinweis, wer erst mit «Sitzungen ansehen» liest, und der Link «Lesekreise verwalten». Jede Wahl speichert wie bisher sofort.

- **Prüfvermerk ohne QR-Code.** Im Document Studio lässt sich der automatische Prüfvermerk am Dokumentende auf der Arbeitsfläche anklicken (auch per Tab und Enter); rechts erscheinen «Link anzeigen», «ID anzeigen» und «QR-Code anzeigen». Dieselben Optionen stehen eingerückt unter «Prüfvermerk am Dokumentende». Sie gelten nur für diese Vorlage, ohne Anpassung wie im Erscheinungsbild. Ohne QR-Code steht der Text im PDF und in der Vorschau bündig links. Link oder QR-Code bleibt immer an; Echtheitsprüfung, ID und Prüfsumme bleiben unverändert. Gleiche Regel für den Baustein «Prüfvermerk».

- **Sammelpendenz: Erinnern und Frist je Person.** Wer Pendenzen bearbeiten darf, erinnert offene Personen von Hand – einzeln über das Aktionen-Menü, mit «Alle Offenen erinnern» oder im Dialog einer gewöhnlichen Pendenz. Fester Text, je Pendenz und Person höchstens einmal pro Tag, je Organisation höchstens 200 pro Tag; es gelten die Benachrichtigungs-Einstellungen der Person, jede Erinnerung steht im Audit-Log und in der Personentabelle («erinnert … · Name»). Bei manuellen Sammelpendenzen bekommt eine Person mit «Frist ändern» eine eigene Frist (nur ein Datum); die gemeinsame Frist überschreibt sie nicht mehr, Busse und Erinnerungen richten sich nach ihr.

- **Teilnehmende einer Vorlage schneller wählen.** Der Dialog «Teilnehmende wählen» (Vorlage › Teilnehmende) zeigt kompakte Zeilen mit Name und E-Mail, Filter «Alle», «Ausgewählt» und «Nicht ausgewählt» mit Anzahl und eine Suche nach Name oder E-Mail. «Alle sichtbaren auswählen» und «Alle sichtbaren abwählen» wirken nur auf die gefilterte Liste. Ob eine ausgewählte Person in der Anwesenheitskontrolle erscheint, schaltet der Knopf «Anwesenheit» / «Ohne Anwesenheit» rechts in der Zeile. Änderungen gelten erst mit «Speichern»; wer mit Änderungen schliesst, wird gefragt, ob sie verworfen werden sollen.

- **Vorlagen-Einstellungen neu geordnet.** Der Dialog «Vorlagen-Einstellungen» einer Sitzungsvorlage hat Bereiche («Allgemein», «Nummer & Titel», «Zugriff», «Pendenzen & Ablauf», «Anwesenheit») mit einer kurzen Zusammenfassung, einen festen Fuss mit «Speichern» und «Abbrechen», einen Punkt an geänderten Bereichen («Alles gespeichert» bzw. «1 Bereich geändert») und fragt beim Schliessen mit Änderungen «Änderungen verwerfen?». Die Klassifizierung wählt man über zwei Optionskarten; erlaubt die Organisation die Ausnahme «Trotzdem «Intern» lassen» nicht, ist der Schalter gesperrt und sagt warum. Auf dem Smartphone öffnet derselbe Dialog mit den Bereichen als Reiter.
- **Standardmuster für Nummer und Titel.** Neue Sitzungsvorlagen (neu angelegt, aus einem Startpunkt oder als Kopie einer Vorlage ohne Muster) zählen pro Zyklus: Nummer `[cycle_yyyy_start]/[n_cycle]` (z. B. «2026/3»), Titel `{vorlage} {n_cycle} – {date:DD.MM.YYYY}` (z. B. «Vorstandssitzung 3 – 12.12.2026»). Ohne Zyklus gilt das Kalenderjahr. Neuer Platzhalter `{vorlage}` bzw. `[vorlage]` für den aktuellen Namen der Vorlage (folgt Umbenennungen). Bestehende Vorlagen bleiben unverändert; bei leeren Feldern zeigt der Dialog den Vorschlag mit «Übernehmen».
- **Vorschau «Nächstes Protokoll».** Unter «Nummer & Titel» rechnet hocX live aus, was die Muster für das nächste Protokoll ergeben («ergibt: 2026/3»), auch für eigene Muster. Platzhalter fügt man per Chip an der Cursorposition ein; «Alle Platzhalter ansehen» zeigt die Liste mit Beispielwerten. Unbekannte Platzhalter markiert das Feld sofort, mit Vorschlag und «Ersetzen»; gespeichert werden sie nicht mehr.

- **Wer fehlt?** Unter Zugriff › Wer hat Zugriff zeigen die Filter «Ohne zweiten Faktor» und «Ohne Passkey» die Logins, die die Pflicht ihrer Rolle oder der Organisation noch nicht erfüllen (nur hat/hat nicht, keine Einzelheiten zum Faktor). Auf der Seite Sicherheit führt der Link «Wer fehlt?» bei der jeweiligen Stufe direkt dorthin.

### Geändert

- **Eine Sprache für die Organisation.** Dokumente folgen jetzt der Sprache der Organisation (Einstellungen › Organisation › Profil); das Feld «Dokumentsprache der Organisation» im Corporate Design entfällt. Beim Export gilt weiterhin: feste Sprache der Vorlage, sonst Export-Dialog, sonst Sprache der Organisation. Eine früher eingestellte, abweichende Dokumentsprache bleibt beim Update erhalten und erscheint unter der Sprache der Organisation als «Ausnahme: Dokumente in …» mit «Zurücksetzen»; eine gleiche entfällt automatisch.

- **Exportsprache: die Wahl im Export-Dialog gilt.** Wer im Export-Dialog eine Sprache auswählt, bekommt das Dokument in dieser Sprache – auch wenn die Vorlage eine feste Sprache hat. Die feste Sprache der Vorlage ist im Dialog vorbelegt («… (Sprache der Vorlage)»); ohne beides gilt die Sprache der Organisation.

- **Nachverfolgen ist bei neuen Protokollen standardmässig aus.** Der Schalter im Protokoll-Kopf lässt sich bei Bedarf einschalten. Bestehende Protokolle behalten ihre Einstellung.

### Behoben

- **Designer-Entwurf: Änderungen anderer werden nicht mehr unbemerkt mitveröffentlicht.** Hat jemand anderes einen Entwurf geändert, den du angelegt hast, gilt er im Panel «Design ändern» auch dann nicht mehr als dein eigener, wenn du danach wieder speicherst. Das Panel weist darauf hin; für alle übernehmen geht erst, wenn der Entwurf im Designer veröffentlicht oder verworfen ist.

- **Protokoll abschliessen.** Lässt sich das automatische Folgeprotokoll nicht anlegen (z. B. keine Nummer ableitbar), wird der Abschluss trotzdem sauber beendet (Protokolleintrag, PDF-Auftrag, Live-Meldung) statt mit einem Fehler abzubrechen; der Grund steht im Fehlerprotokoll.

- **Auswahllisten am Rand eines Bereichs.** Ein Klick auf eine Auswahl, die erst ins Bild gescrollt werden musste (z. B. «Titelschrift» im Erscheinungsbild), öffnete die Liste und schloss sie gleich wieder. Die Liste bleibt jetzt offen und schliesst nur, wenn sich das Feld wirklich verschiebt.

- **Pendenzen-Kalender: Pendenzen zuerst.** An vollen Tagen stehen die Pendenzen vor den Terminen und werden nicht mehr hinter «+N weitere» versteckt.

- **Klassifizierung bei Kopie und Import.** Beim Kopieren oder Wiederherstellen einer Organisation bleibt die Stufe aller Inhalte erhalten, auch bei Dateien, Belegen und Bildern; sie wird nicht mehr zu «intern». Fehlt die Stufe in einem älteren Export, gilt «intern»; ein ungültiger Wert bricht den Import ab.

- **Plattform-Admin: Preise, Limits und Speicher im Katalog.** Zu grosse Zahlen bei Plänen, Speicherpaketen und Paketmenge wurden nicht abgewiesen und endeten als Serverfehler; sie werden jetzt mit einer Validierungsmeldung abgelehnt.
- **Anliegen: Ändern während des Löschens.** Wird ein Anliegen gelöscht, während es jemand anderes bearbeitet, meldet die Bearbeitung jetzt «nicht gefunden» statt eines Fehlers.
- **Listen: gleichzeitiges Bearbeiten verschiedener Zellen.** Ändern zwei Personen gleichzeitig verschiedene Zellen desselben Listeneintrags, bleibt jetzt beides erhalten (vorher ging die Änderung der ersten still verloren).
- **Aufgabenpakete: Löschen und Zyklus lösen gleichzeitig mit dem Abgleich.** Lief beim Löschen eines Pakets («alle Pendenzen löschen») gleichzeitig ein Abgleich, blieb dessen neue Pendenz als normale Pendenz übrig. Löschen und Zyklus lösen warten jetzt auf den Abgleich.
- **Sammelpendenz: Personen gleichzeitig hinzufügen oder umwandeln.** Fügten zwei Personen gleichzeitig dieselbe Person hinzu (oder wandelten dieselbe Pendenz gleichzeitig um), entstanden doppelte Pendenzen für diese Person. Die Eltern-Pendenz wird jetzt gesperrt.
- **Upload mit ungewöhnlicher Dateiendung.** Ein Dateiname mit sehr langer oder unzulässiger Endung (mehr als 255 Zeichen, Steuerzeichen) liess den Upload mit einem Serverfehler scheitern. Die Endung des Zwischenspeichers wird jetzt begrenzt; der Dateityp wird wie bisher am Inhalt erkannt.
- **Adminportal: keine Forderungen und keine Laufrate nach Vertragsende.** Für Perioden, die nach dem Vertragsende eines Mandanten beginnen, entstehen keine neuen Forderungen mehr; wird das Vertragsende verschoben, läuft die Abrechnung ohne Lücke weiter. Mandanten mit beendetem Vertrag zählen auch nicht mehr zur monatlichen Laufrate im Cashflow.

- **Pendenzen und Statistik schneller bei vielen Terminen.** Fälligkeiten «zum Termin» und «nächste/letzte Sitzung» werden direkt über den Termin nachgeschlagen; Pendenzenlisten, Übersicht und die Kennzahlen der Statistik bleiben auch in grossen Organisationen schnell (seit 1.16 hat jedes Protokoll einen eigenen Termin).

- **Platzhalter in Klein- oder Grossschreibung.** Muster für Protokollnummer und Titel erkennen Platzhalter jetzt unabhängig von der Schreibweise: `{date:dd.mm.yyyy}` wirkt wie `{date:DD.MM.YYYY}`, `[N_CYCLE]` wie `[n_cycle]`. Vorher stand ein klein geschriebener Datumsplatzhalter wörtlich im Titel. Ein neu gespeichertes Muster mit einem unbekannten Platzhalter lehnt hocX ab und nennt ihn; bereits gespeicherte Muster bleiben unverändert.

- **Protokoll bearbeiten.** Ein ausdrückliches «null» für Datum oder Änderungsverfolgung wird als Eingabefehler abgewiesen, statt einen Eintrag im Fehlerprotokoll zu erzeugen.

- **Protokoll anlegen.** Eine schon vergebene oder überlange Protokollnummer wird mit einem klaren Hinweis abgewiesen, statt einen Eintrag im Fehlerprotokoll zu erzeugen.

- **Statistik «Gruppen» zählt abgesagte Termine nicht mehr als Sitzungen.** Abgesagte Termine mit Gruppen-Tag erhöhten bisher die Sitzungszahl und erzeugten Zyklen in der Auswahl.

- **Statistik «Pendenzen» zählt zum Löschen vorgemerkte Pendenzen nicht mehr mit.** Offen/Erledigt/Total wichen sonst von den Kennzahlen (Überfällige, Ø Dauer) ab.

- **Traktandum und Block bearbeiten.** Ein ausdrückliches «null» für Reihenfolge, Titel, Pflicht-/Sichtbarkeits-Schalter oder die Blockkonfiguration wird als Eingabefehler abgewiesen, statt einen Eintrag im Fehlerprotokoll zu erzeugen.

- **Zusammenarbeit im Protokoll.** Ein Binär-Frame auf der Live-Verbindung wird ignoriert, statt als Serverfehler im Fehlerprotokoll zu landen und die Verbindung zu beenden.

- **Aufgabenpaket-Vorschau: fehlende Fälligkeit.** Hat ein Eintrag der Vorschau keine Fälligkeit, zeigt die Spalte «Fällig» wieder «—» statt einer leeren Zelle.

- **Hinweis «kann diese Pendenz nicht sehen» im Protokoll stimmt wieder.** Im Entwurf erscheint keine gelbe Warnung mehr, wenn die Person die Pendenz nach dem Abschluss des Protokolls sieht – nur noch eine graue Zeile mit Uhr-Symbol, einmal je Block, und ein kleines Uhr-Symbol an der Person. Kann die Person das Protokoll auch nach dem Abschluss nicht lesen, nennt die Warnung den richtigen Grund (nicht im Lesekreis, fehlendes Recht «Sitzungen ansehen» oder Stufe über der Höchststufe der Rolle) mit passendem Link. Die Texte sind geschlechtsneutral.
- **«Schnelle Pendenz»: «Nächste Sitzung» als Fälligkeit.** Wer im Feld «Fällig» «näch…» tippt, findet «Nächste Sitzung» jetzt zuoberst, mit derselben Beschriftung wie im Pendenzenblock des Protokolls.

- **Doppelter Titel bei neuen Traktanden.** Ein im Protokoll hinzugefügtes Traktandum legte seinen Textblock mit demselben Titel an; im PDF stand er zweimal. Neue Traktanden haben jetzt einen Textblock ohne Titel, das PDF zeigt einen Blocktitel nur, wenn «Titel im PDF als Untertitel» an ist und er sich vom Traktandentitel unterscheidet. Bestehende offene Protokolle werden beim Update bereinigt; abgeschlossene bleiben unverändert.

- **Block-Konfiguration mit ungültiger Id.** Eine Id in der Konfiguration eines Bausteins (z. B. Konto, Liste, Person) in falscher Form führte beim Speichern zu einem Systemfehler-Eintrag statt zu einer klaren Ablehnung.

- **Blocktitel und Folgeprotokoll.** Ein am Ort geänderter Blocktitel ist wie beim Anlegen auf 200 Zeichen begrenzt. Ein längerer Titel eines Pendenzen-Blocks verhinderte bisher, dass sich aus der Vorlage ein weiteres Protokoll anlegen liess; die Übernahme offener Pendenzen kürzt ihn jetzt.

### Sicherheit

- **Härtungen bei Rollen, Anmeldung, Benachrichtigungen und Claude-Zugriff.** Mehrere Prüfungen vereinheitlicht: Mehrfachaktionen an Rollen folgen denselben Bestätigungsregeln wie die Einzelwege, der Neuversand von Anmelde-Codes wird einheitlich gezählt, gebündelte Mails berücksichtigen den aktuellen Stand des Protokolls, und die Namensmaskierung im Claude-Zugriff behandelt Schreibweisen und Filter einheitlich.

- **Vertrauliches auch nicht über Abgabe-Links und Partner-Alben.** Abgabe-Links und persönliche Abgabe-Links zeigen und nehmen keine vertraulichen Abgaben an (zusätzlich in der Datenbank erzwungen); persönliche Links zeigen keine vertraulichen Dateien. Partner-Organisationen sehen vertrauliche Alben und Fotos nicht, und ein vertrauliches Album lässt sich nicht mit einer anderen Organisation teilen.

- **Härtungen bei Klassifizierung und Datenauskunft.** Alben, Dokumente, Statistik und Upload-Verlauf beachten die Stufe von Inhalten auch nach einem späteren Hochstufen; die Datenauskunft je Person nennt bei vertraulichen Terminen keine Einzelheiten. Gefunden in der internen Prüfung vor dem Release, betrifft nur Funktionen dieser Version.

## [1.15.0] - 2026-12-12

### Wichtig beim Update

- **Bussen bleiben, wo sie gebraucht werden.** Organisationen mit Bussen, Bussentarif, Tarifgruppen, Pendenzen-Regeln, einer Vorlage mit eigenem Tarif oder einem Bussen-Block behalten die Bussen nach dem Update eingeschaltet. Alle anderen Organisationen – und neue – starten mit ausgeschalteten Bussen und schalten sie bei Bedarf unter *Einstellungen › Finanzen* ein. Jedes Abo mit Finanzen enthält das neue Modul «Bussen»; niemand verliert eine Funktion.

- **`parser-worker`: Speicherlimit 1536 MB statt 768 MB.** Das grösste zulässige Bild braucht in einem Kindprozess bis rund 850 MB. Im Leerlauf bleibt der Dienst klein (Kindprozesse starten bei Bedarf). Wer das Limit in einem eigenen Override kleiner setzt, bekommt automatisch weniger gleichzeitige Plätze; sehr grosse Bilder werden dann als «zu gross» abgelehnt statt den Dienst zu beenden. Keine neue Einstellung in der `.env`, `scripts/deploy.sh` übernimmt die Änderung.

- **«Entwürfe ansehen» öffnet keine Ablage und keine Fotos mehr (F-153).** Das Recht gibt nur noch Zugriff auf Dateien von Protokollen. Für Dokumente der Ablage braucht eine Rolle «Ablage ansehen», für Fotos «Fotos ansehen». Das betrifft vor allem die Standardrolle Kassier: Soll sie weiterhin Ablage oder Fotos sehen, die beiden Rechte unter *Zugriff › Rollen* ergänzen. Eigene Rollen mit «Entwürfe ansehen» bitte ebenso prüfen.

- **Zweiter Faktor für die Rolle Kassier.** Rollen «bis vertraulich» (Admin, Präsident, Kassier) verlangen MFA. Bestehende Konten mit der Rolle Kassier haben nach dem Update 3 Tage Zeit, einen zweiten Faktor einzurichten; ohne Faktor ist auch der Claude-Zugang dieser Konten gesperrt. Schreiber, Leser und eigene Rollen bleiben «bis intern» und ohne neue MFA-Pflicht. Gespeicherte Exporte ohne Protokollbezug mit Finanz- oder Personendaten (Kassenbuch, Bussen-, Mitglieder- und Adresslisten) sind ab dem Update «vertraulich».

- **Vertrauliche Inhalte nur mit zweitem Faktor.** Bestehende Protokolle bleiben «Intern» (auch mit Bussen; sie erscheinen in der Übersicht der Abweichungen). Neu abgeschlossene Protokolle mit Bussen oder Ein- und Austritten werden vertraulich: Mitglieder und die Rolle Schreiber sehen sie dann nicht mehr, ausser die Organisation erlaubt die Ausnahme. Die Rolle Schreiber kann vertrauliche Exporte (z. B. Kassenbuch, Mitgliederlisten) nicht mehr erstellen oder öffnen; Administration, Präsidium und Kasse nur mit Anmeldung über den zweiten Faktor.

- **Fusszeilen-Angaben werden zu Organisationsangaben (Migration 1030, automatisch).** Was eine Organisation bisher in der A4-Fusszeile ihrer Erscheinungsbilder erfasst hatte, übernimmt das Update in die neuen Kontakt- und Rechnungsangaben (Wert des Standardprofils, sonst des ersten Profils mit Wert; nur gültige Werte). Profile mit genau diesem Wert bekommen eine neue Version, in der die Angabe der Organisation folgt; abweichende Werte bleiben als Übersteuerung. Freie Adressen werden in Strasse, Nr., PLZ, Ort und Land zerlegt, nicht eindeutige bleiben vollständig im Adresszusatz. Das Logo der Organisation erscheint beim ersten Öffnen der Bibliothek bzw. des Erscheinungsbilds unter Bilder und Schriften. Kein Knopf nötig. Die bisherigen Versionen der Profile bleiben wiederherstellbar.

- **Passkey-Pflicht für Admins.** Wer eine Organisation verwalten darf (alle Rechte mit MFA-Pflicht) oder eine Rolle mit MFA-Pflicht hat, meldet sich ab diesem Update nur noch mit Passkey an und bestätigt nur noch damit – fest und ohne Übergangsfrist. Wer noch keinen Passkey hat, meldet sich einmal wie bisher an und richtet ihn danach direkt ein; Sitzungen ohne Passkey enden. Die Einstellung «MFA für diese Rolle verlangen» heisst jetzt «Passkey für diese Rolle verlangen». Kalender-Abo, CalDAV und der Claude-Zugriff liefern nichts, solange ein verlangter zweiter Faktor bzw. Passkey fehlt. Konten, deren Faktoren vor dem Update zurückgesetzt wurden und die noch keinen Passkey haben, brauchen einen neuen Einrichtungslink (Zugriff › Person › MFA). Organisationen mit nur einer Person mit Admin-Rechten sehen unter Zugriff › Sicherheit den Hinweis, eine zweite zu bestimmen.

### Neu

- **Abgaben: neue Übersicht und Detailseite.** Die Karten zeigen je Abgabe in Alltagssprache, für wen und bis wann gesammelt wird («Für jeden Anlass mit Tag «Teamanlass» · Jeweils bis 14 Tage nach dem Anlass»), dazu gross «1 von 9 · Anlässe mit Einreichung», «Nächster Anlass schliesst in 5 Tagen» bzw. «1 fehlt noch» und die Knöpfe «Link kopieren» und «Öffnen»; Bearbeiten und Löschen stehen im Aktionsmenü. Die Reiter heissen «Laufend» und «Abgeschlossen». Jede Abgabe hat eine eigene Detailseite mit dem Link für Einreichende (Kopieren, QR-Code zum Herunterladen), den Reitern Einreichungen, Dateien, Einstellungen und Verlauf und einer Tabelle mit den Filtern Alle, Fehlt, Abgegeben und Noch nicht offen. Der Assistent zeigt beim Prüfen eine Vorschau der Abgabeseite bzw. der Pendenz und führt mit «Etwas ändern» zurück; nach dem Erstellen gibt es den QR-Code gleich dazu. Auf dem Smartphone gleiche Zeile, Zahl und Filter.

- **Adminportal: Benutzer direkt in der Organisation hinzufügen.** Im Reiter «Benutzer» einer Organisation legt «Benutzer hinzufügen» (auch bei leerer Liste) ein Konto mit vorgewählter, fester Organisation an – derselbe Dialog, dieselbe Bestätigung (Step-up) und dieselben Rechte wie unter «Benutzer». Danach wird die Liste neu geladen.
- **Adminportal: Benutzer entfernen mit zwei Aktionen.** In «Benutzer» (Spalte Aktionen) und im Reiter «Benutzer» einer Organisation: «Login entfernen» (Konto, Sitzungen, Passwort und Faktoren weg, Person bleibt mit ihrer Geschichte) oder «Person löschen» (bestehende Löschung mit Löschjournal, nicht umkehrbar, Name eintippen). Mit Passkey-Bestätigung; der letzte Administrator einer Organisation bleibt geschützt.

Doku: nicht nötig – Plattform-Admin-Konsole, keine Benutzerdoku. KI-Werkzeuge: nicht betroffen (im Adminportal läuft kein Assistent).

- **Bussen ein- und ausschalten.** Unter *Einstellungen › Finanzen › Bussen* schaltet die Organisation das ganze Bussen-System ein oder aus (Recht «Einstellungen verwalten», im Verlauf protokolliert). Ausgeschaltet verschwinden Bussen überall: Protokoll-Blöcke und Bussen in Anwesenheit und Pendenzen, Bussenliste, Tarife und Regeln, Statistik, Dashboard, Dokumentvorlagen und Einrichtung; es entstehen keine neuen Bussen. Die Daten bleiben gespeichert und sind nach dem Einschalten wieder da; gebuchte Einnahmen bleiben in der Kasse. Bussen sind neu ein eigenes Abo-Modul «Bussen» (Pendenzen-Bussen bauen darauf auf).

- **Dokument-Designer: direkt gestalten.** Vorlagen und Protokolle lassen sich jetzt direkt und ohne Umweg gestalten.
  - **Einfach oder Erweitert:** Die Werkzeugleiste zeigt die Ebenen «Einfach» und «Erweitert», den Status «Entwurf», «Aktiv» bzw. «In Gebrauch» und als Hauptaktion «PDF herunterladen». «Veröffentlichen» heisst neu «So übernehmen». Im Modus «Einfach» gibt es die Reiter Design, Inhalt und Seite: Hauptfarbe als Farbkreise, Abschnitte zum Ziehen, Bausteine als Kacheln, fertige Kopf- und Fusszeilen (neu «Logo mittig»), Ränder Schmal/Normal/Breit und die Titelseite.
  - **Einstellungen am Element:** Ein Klick in die Vorschau öffnet direkt über dem Element eine Leiste mit seinen wichtigsten Einstellungen, etwa Ausrichtung, Grösse und Farbe eines Titels oder die Darstellung der Pendenzen. «Mehr» öffnet alle Einstellungen. Neu lässt sich die Grösse des Logos in Kopf- und Fusszeile festlegen.
  - **Neue Vorlage als Galerie:** «Neue Vorlage» im Document Studio zeigt «Leere Vorlage» und Vorschaukarten aller Designs im Erscheinungsbild der Organisation; ein Klick wählt, der Name wird vorgeschlagen.
  - **«Design ändern» im Protokoll:** Im Kopf des Protokolls öffnet «Design ändern» ein Seitenpanel mit der Vorschau des echten Protokolls, Stil, Hauptfarbe und Abschnitten. «So übernehmen» gilt für die Gestaltung der Sitzungsvorlage, bestehende PDFs bleiben unverändert. Nutzen andere Sitzungsvorlagen dieselbe Gestaltung, nennt das Panel sie; ändern für alle darf, wer «Einstellungen verwalten» hat, alle anderen erhalten eine eigene Kopie für ihre Sitzungsvorlage.

  Alles ist per Tastatur bedienbar. Sichtbar für «Vorlagen gestalten» mit Dokument-Designer im Abo.

Doku: Benutzerdoku Dokumente und Protokolle nachgeführt. KI-Werkzeuge: nicht betroffen (Gestaltung, keine neuen Daten).

- **Klassifizierung – Fundament.** Inhalte bekommen eine Stufe (öffentlich, intern, vertraulich); jede Rolle hat eine Höchststufe. Neue Standardrolle **Präsident** (bis vertraulich, ohne Administrationsrechte). Organisationen können erlauben, dass Protokolle trotz Bussen, Personal- oder Gesundheitsdaten «intern» bleiben dürfen (je Sitzungsvorlage). Angezeigt und wählbar wird die Stufe erst, wenn alle Ausgänge sie beachten.

- **Markierung «Geteilt».** Dateien und Fotos, die ein aktiver Freigabe-Link gerade zeigt, und Alben mit einem aktiven Link tragen in der Ablage, in den Dateidetails und bei den Alben das Zeichen «Geteilt».

- **Klassifizierung von Protokollen.** Jedes Protokoll zeigt im Kopf seine Stufe (Intern oder Vertraulich); ein Klick zeigt die Details. Neue Protokolle übernehmen die Stufe der Sitzungsvorlage. Wer das Protokoll bearbeitet, kann die Stufe erhöhen; senken geht nur mit Begründung und Bestätigung durch den zweiten Faktor und wird protokolliert. Enthält ein Protokoll Bussen oder Ein- und Austritte, wird es beim Abschliessen automatisch vertraulich – ausser die Organisation erlaubt unter Zugriff › Sicherheit, dass solche Protokolle «Intern» bleiben, und die Sitzungsvorlage schaltet das ein. Vertrauliche Protokolle lesen nur Personen, deren Rolle «Vertraulich» sieht und die mit dem zweiten Faktor angemeldet sind; in einem Lesekreis auch dessen Protokollführung (mit zweitem Faktor). Das PDF trägt den Vermerk «Vertraulich». Die neue Übersicht «Klassifizierungs-Abweichungen» zeigt Protokolle, deren Inhalt eine höhere Stufe verlangt, als sie tragen.

- **Lesekreise.** Unter Einstellungen lassen sich Kreise aus Rollen und Personen anlegen (Recht «Lesekreise verwalten», standardmässig nur Administration). Eine Sitzungsvorlage kann einen Standard-Lesekreis haben, den neue Protokolle übernehmen; im Protokoll lässt er sich ändern. Hat ein Protokoll einen Lesekreis, lesen es Personen ohne Bearbeitungsrecht nur, wenn sie zum Kreis gehören – und erst nach dem Abschluss. Das gilt auch für Pendenzen, Dateien, PDFs, Suche, Statistik und die Claude-Verbindung. Ohne Lesekreis bleibt alles wie bisher; beim Update bekommt kein Protokoll einen Kreis.

- **Listen aus CSV/Excel importieren.** Im Aktionsmenü einer Liste übernimmt *Importieren (CSV/Excel)* Einträge aus einer Datei: Spalten werden über ihre Namen zugeordnet (änderbar), Personen über Namen, Spitznamen oder E-Mail und Termine über Datum und Titel gesucht – unabhängig von Gross-/Kleinschreibung und Akzenten. Mehrdeutige oder nicht gefundene Werte lassen sich in der Vorschau wählen, fehlende Personen optional als Person ohne Login anlegen. Wahlweise aktualisiert der Import bestehende Einträge über eine Schlüsselspalte. *Beispiel anzeigen* zeigt das aktuelle Format der Liste mit Beispielzeilen, dazu eine Beispieldatei als CSV und Excel. Der Export der Liste hat dasselbe Format (Export → bearbeiten → Import). CSV-Dateien aus Excel unter Windows werden ebenfalls gelesen.

- **Mails von hocX kommen zuverlässiger an.** Als Absender steht «*Organisation* via hocX», Antworten gehen an eine echte Kontaktadresse statt an eine noreply-Adresse, und die Fusszeile nennt den Grund der Mail mit einem Link zu den Benachrichtigungs-Einstellungen (alle Sprachen). Das Logo der Organisation erscheint zuverlässig; Gmail zeigt keinen leeren Anhang «noname» mehr.
- **Prüfung der Mail-Domain im Systemmonitor.** hocX prüft täglich, ob die öffentlichen Einträge der Absender-Domain für eine gute Zustellbarkeit richtig gesetzt sind, und meldet Abweichungen unter System.

Doku: nicht nötig – Betrieb (Systemmonitor der Plattform), Mails ändern sich ohne Bedienung. KI-Werkzeuge: nicht betroffen.

- **Kontakt- und Rechnungsangaben der Organisation.** Adresse (Strasse, Nr., Adresszusatz, PLZ, Ort, Land), Telefon, E-Mail, Website, Bank, IBAN, UID / Handelsregister und ein freier Text gehören jetzt zur Organisation: erfasst im Einrichtungs-Assistenten (Schritt «Organisation», alles freiwillig) und unter Einstellungen › Organisation › Profil. IBAN (Prüfziffer, Länge für CH/LI), UID (CHE-123.456.789 mit Prüfziffer, sonst freier Handelsregistertext), E-Mail, Website und PLZ werden geprüft. Bank und IBAN sind intern: sichtbar nur für «Einstellungen verwalten» und in der Fusszeile von Dokumenten, nicht im Claude-Zugriff.
- **A4-Fusszeile folgt der Organisation.** Das Erscheinungsbild zeigt die Organisationswerte; je Angabe gibt es nur noch den Schalter «Anzeigen» und bei Bedarf «Übersteuern» (gilt nur für dieses Erscheinungsbild, «Wie Organisation» setzt zurück). Die Adresse steht einzeilig («Strasse Nr., PLZ Ort», Standard) oder mehrzeilig.
- **Logo der Organisation im Erscheinungsbild und in der Bibliothek.** Hauptlogo und Signet folgen ohne eigenes Bild dem Logo der Organisation (bisher war das Signet leer); «Wie Organisation» setzt ein eigenes Bild zurück. Das Logo liegt automatisch unter Document Studio › Bilder und Schriften (Kategorie Logos) und folgt Änderungen im Profil, ohne Dubletten; wird es im Profil entfernt, verschwindet der Eintrag bzw. bleibt als gewöhnliches Bild, wenn eine Vorlage ihn verwendet.

- **Passkey verloren: sicherer Notweg.** Setzt eine zweite Person mit Admin-Rechten die Passkeys eines Pflicht-Kontos zurück, erhält die Person einen Einmal-Link an ihre Login-Adresse; der neue Passkey entsteht nur mit diesem Link und dem Passwort. Alle anderen Admins werden informiert, heikle Aktionen sind danach 48 Stunden gesperrt, und während einer Änderung der Login-Adresse ist kein Zurücksetzen möglich. Ohne zweite Person setzt der hocX-Support nach einer Identitätsprüfung und 24 Stunden Wartefrist zurück; die Organisation sieht das vorher und kann abbrechen. Nach der Einrichtung empfiehlt hocX einen zweiten Passkey (direkt danach ohne Schutzfrist), das Profil zeigt «Synchronisiert» bzw. «Nur auf diesem Gerät», und Geräte ohne Passkey-Unterstützung erhalten einen klaren Hinweis auf Handy (QR-Code) oder Sicherheitsschlüssel.

- **Pendenzen im neuen Design.** Liste, Erfassen und Sammelpendenzen sind übersichtlicher und schneller bedienbar.
  - **Liste, Board und Kalender:** Der Umschalter oben rechts wechselt zwischen den drei Ansichten; der Kalender ist kein eigener Dialog mehr. Sammelpendenzen mit gemeinsamer Frist stehen nach Datum einsortiert, abweichende Fristen daneben («Rahel bis 28.02.»). «Meine Aufgaben» hat den Knopf «Datei hochladen» direkt in der Zeile. Schlägt das Abhaken fehl, springt der Status zurück und die Meldung bietet «Erneut versuchen».
  - **Neue Pendenz:** Gewählte Personen stehen als Chips. Über «Person oder Gruppe …» lassen sich die heutigen Mitglieder einer Rolle oder eines Lesekreises einmalig einfügen. Die Fälligkeit lässt sich mit «Nächste Sitzung», «In 2 Wochen» und «Ende Monat» (z. B. «Ende Dezember») wählen, und «Als Abgabe einsammeln» geht schon beim Erstellen. Strg/⌘+Enter erstellt die Pendenz.
  - **Sammelpendenz im Detail:** Kennzahlen (Erledigt, Überfällig, Nächste Frist), die Filter «Überfällig» und «Öffnet später» und eine Tabelle mit Anlass, Frist und Busse je Person. Beträge sehen nur Personen mit Kassen- oder Berichtsrecht, alle anderen «Busse läuft». Eine Zeile in Klartext zeigt, ob Bussen automatisch anfallen, und lässt sich umschalten.
  - **Die eigene Pendenz:** Wer Teil einer Sammelpendenz ist, sieht die eigene Frist, die Zahl der Beteiligten ohne Namen und – mit Pendenzen-Bussen – welche Busse anfällt («CHF 10.00, falls die Datei nach dem 31.01. fehlt»). **Als erledigt markieren** erledigt sie in einem Schritt.
  - **Auf dem Smartphone:** Sammelpendenzen lassen sich in der Liste aufklappen und zeigen Personen mit Status, Frist und «Busse läuft»; ein Tipp öffnet die Pendenz der Person.

Doku: Benutzerdoku Pendenzen nachgeführt. KI-Werkzeuge: nicht betroffen (gleiche Daten, neue Darstellung).

- **Document Studio: Kopf- und Fusszeile je Vorlage.** Je Vorlage gilt für Kopf- und Fusszeile «Wie im Erscheinungsbild» (Standard, inkl. A4-Fusszeile), «Angepasst» oder «Ausgeblendet». Angepasst bleiben nur die selbst geänderten Angaben fest (Logo, Titel, Datum, Linien, Seitenzahl, Dokumentnummer, Text, A4-Fusszeile und ihre Felder), alles andere folgt weiter dem Erscheinungsbild. Einzelne Angaben lassen sich zurücksetzen.

- **Termine: Import und Export über alle Felder im selben Format.** Der Import (CSV/Excel) liest jetzt alle Felder eines Termins: Uhrzeiten, Standort, Programm, Abgesagt, Personen (Organisatoren, Leitungsteam, Teilnehmer, Spezial 1–3 über Name oder E-Mail, nur eindeutige Treffer, sonst Hinweis in der Vorschau) und alle Spezialfelder. Der CSV/Excel-Export der Terminseite liefert genau diese Spalten, so lässt sich eine exportierte Datei bearbeiten und ohne Umbenennen wieder importieren. Neu im Import-Dialog: «Beispiel anzeigen» mit allen Spalten (Beschreibung, erlaubte Werte, Pflicht) und Beispielzeilen aus den Daten der eigenen Organisation sowie «Beispieldatei herunterladen» als Excel oder CSV. Erkannt werden Spaltennamen auf Deutsch, Englisch, Französisch und Italienisch, die bisherigen Spaltennamen sowie Excel-Datumswerte.

### Geändert

- **Externe Quellen: Zeitraum der Feiertage und Schulferien einstellbar.** Der Standard ändert sich nicht: hocX lädt weiter vom 1. Januar des laufenden bis Ende des übernächsten Jahres, auch für bestehende Verbindungen (beim Update gehen keine Termine verloren). Neu lässt sich unter «Termine voraus laden» alternativ ein rollierender Zeitraum ab heute wählen (3, 6, 12, 18 oder 24 Monate).
- **Feiertage und Schulferien kommen aus einem gemeinsamen Zwischenspeicher.** Die öffentlichen Daten der OpenHolidays API werden einmal pro Land, Art und Jahr und Tag abgefragt, nicht mehr von jeder Organisation einzeln; bei einem Ausfall der API gilt bis zu 7 Tage der letzte Stand.

- **Sammelpendenz: Busse im Dialog.** Der Dialog der Sammelpendenz hat den Kasten «Busse»; die Einstellung gilt für alle Personen und wird in deren Pendenzen übernommen. Im Board zeigt eine Einzelpendenz einer Sammelpendenz ihren Fortschritt.
- **Protokollsuche für Screenreader.** Die Trefferliste meldet den aktiven Treffer (Combobox mit `aria-activedescendant`).
- **Zahlen und Zeiten in der eigenen Sprache.** Bussen-Beträge und -Daten im Protokoll, Word-Import-Warteschlange, Datei-Pipeline, Systemstatus und Sicherheitsseiten der Plattform folgen der Oberflächensprache.
- **Systemstatus.** Job-Probleme nennen den lesbaren Jobtitel statt des technischen Namens; alle Prüfungen sind in Gruppen einsortiert (weniger unter «Weitere»).
- **Erscheinungsbild.** Lässt sich die Dokumentsprache nicht laden, erscheint eine Meldung statt eines stumm gesperrten Feldes.
- **Fehlende Texte.** Zwei Mail-Arten im Versandprotokoll (neue Anlässe, Speicherschwelle) sind übersetzt; die Übersetzungs-Prüfung gleicht jetzt Job-Namen, Systemprüfungen, Mail-Arten und Überspringgründe des Backends mit den Texten ab.

- **Passwortmanager bieten «Speichern?» zuverlässiger an.** Beim Festlegen des Passworts über die Einladung oder «Passwort vergessen» und beim Ändern im Profil haben die Felder jetzt Namen und ein lesbares Benutzername-Feld. Nach dem Speichern wechselt die Adresse (der Schritt «Zweiter Faktor» hat eine eigene), und Chromium-Browser erhalten das neue Passwort direkt zum Speichern. «Zurück» bleibt im Ablauf. Das Passwort wird nirgends sonst abgelegt.

Doku: Hinweis in der Benutzerdoku «Konto» ergänzt.

- Protokoll-Editor: Ausgeblendete Blöcke erklären per Hilfe-Symbol, warum sie abgeschwächt erscheinen, ob sie ins PDF kommen und wo die Einstellung liegt. Die Gliederung links wird auf breiten Bildschirmen breiter, damit Titel weniger abgeschnitten werden.

- **Einrichtung › Mitglieder › manuell erfassen:** Es gibt immer genau eine leere Zeile mehr als ausgefüllte. Sobald in der letzten Zeile etwas steht, erscheint darunter automatisch eine neue; der Knopf «Weitere Zeile» entfällt. Wird eine Zeile wieder geleert, verschwinden überzählige leere Zeilen am Ende, sobald der Fokus die Zeile verlässt.

- **Termine: spätere Zyklen immer sichtbar.** Die Terminliste zeigt neben dem aktuellen jetzt auch alle späteren Zyklen (auch unter «Kommend» und «Alle»). Im Menü «Ansicht» schaltet «Auch frühere Zyklen anzeigen» (standardmässig aus) nur noch frühere Zyklen dazu. Die Einstellung wurde nie gespeichert, es ist keine Migration nötig.

Doku: Benutzerdoku Termine und Zyklen nachgeführt.

### Behoben

- **Eigene Gestaltung einer Sitzungsvorlage.** Ein doppelter Klick auf «Nur hier anpassen» legt keine zweite, verwaiste Kopie mehr an (F-130), und die Kopie nimmt den aktiven Stand statt eines offenen Entwurfs im Designer.
- **Vermerk «Vertraulich» im PDF.** Der Vermerk steht jetzt im Vordergrund jeder Seite und immer schwarz auf weiss; Kopfzeilen, Farbbänder oder Farben einer Vorlage können ihn nicht mehr verdecken.

- **Fotoalben:** Wird ein Foto gelöscht, während es gerade einem Album hinzugefügt wird, bleibt kein leerer Eintrag mehr zurück, und die Anzahl Fotos im Album stimmt. Bereits vorhandene leere Einträge entfernt das Update automatisch.
- **Plattform-Verwaltung:** Höchstens ein Abo ist «empfohlen», auch wenn zwei Personen gleichzeitig speichern. Gleichzeitiges Ändern der Module eines Abos, eines Planwechsels und der Module einer Organisation wartet aufeinander, statt Änderungen zu verlieren oder abzubrechen.
- **Schweizer Datum:** Übersicht (Pendenzen überfällig, nächste Termine, Anzahlen), Vertragsende in der Plattform-Verwaltung, Terminabfrage des Assistenten, Videoimport und Cloud-Import rechnen «heute» nach Schweizer Zeit statt nach UTC (zwischen Mitternacht und 1 bzw. 2 Uhr war es noch der Vortag). Die Tagesauswertung der Alarmregeln unter Plattform-Sicherheit ebenso.
- **Backups:** Die tägliche Prüfung im nächtlichen Wartungsfenster fällt nicht mehr gelegentlich einen Tag aus, wenn der Lauf am Vortag spät im Fenster endete.

Doku: nicht nötig – Fehlerbehebungen ohne neue Bedienung.

- **Abgabebox: Upload während einer Änderung an der Abgabe.** Wird ein Abgabefeld geschlossen, eine Abgabe deaktiviert oder vom Link genommen oder der Link entzogen, während ein Upload läuft, prüft hocX vor dem Speichern erneut und verwirft die Dateien mit einer eigenen Meldung (Abgabebox und persönlicher Link).
- **Abgaben: Zurückgezogene wiederherstellen** hält die erlaubte Anzahl Dateien je Abgabefeld ein; «Wieder aufschalten» läuft bei gleichzeitigen Aufrufen nacheinander.
- **Abgabebox-Oberfläche:** Lädt der Sicherheitscheck nicht, erscheint eine Meldung mit «Erneut versuchen» statt endlos «läuft…». Nach dem Upload und nach «Datei entfernen» bleibt der Tastaturfokus auf der Seite. «Erneut versuchen» auf der Fehlerseite lädt die Daten neu. Dokumente mit ausgeschöpfter Dateizahl heissen «Vollständig» statt «Offen». Der Wartungshinweis nennt bei einem Ende an einem anderen Tag auch das Datum, die Prüfseite meldet zu viele Prüfungen verständlich, und die Prüfseite nutzt auf dem Smartphone denselben Umbruch wie der Rest.
- **Fotos: Album-Zähler und geteilte Alben.** Von der Virenprüfung gesperrte Dateien zählen in den Album-Zahlen nicht mehr mit. In geteilten Alben gelten «Beste» und «Aus Album entfernen» eines Partners nur, solange die Freigabe besteht, und nur für Fotos, die er sieht.
- **Robustere Zahlenauswertung** in Organisations-Import/-Kopie, der Personenliste der Termine und beim Cloud-Import (Google Drive).

Doku: Benutzerdoku Abgabebox (Abgabefeld schliessen, persönlicher Link) nachgeführt.

- **Konto und Personen: verständliche Fehlermeldungen in allen Sprachen.** Fehlt für einen Login die E-Mail-Adresse oder das Passwort, liegt der Austritt vor dem Eintritt oder ist eine E-Mail-Adresse ungültig, erscheint die Meldung übersetzt statt als deutscher bzw. englischer Rohtext. Ein Passwort für eine Person ohne Login wird abgelehnt statt still gespeichert; Rollen und Standardrolle zugleich anzugeben ist nicht mehr möglich.
- **Mitgliederliste:** Ausgetretene Personen erscheinen beim Login nicht mehr als «Aktiv». Die Mehrfachaktion «Einladen» nennt bei einer bereits vergebenen Login-Adresse diesen Grund statt «Schutzregel». Wird ein Login gleichzeitig zweimal eingeschaltet, meldet hocX nicht mehr fälschlich «Benutzerlimit erreicht». Ein doppelt abgeschickter Personen-Import legt keine Dubletten mehr an (gleiche Namen bleiben erlaubt).
- **Sicherheit › Aktivität:** «Sitzungen beenden» sagt bei einem Konto mit mehr Berechtigungen, warum es nicht geht, statt nur «fehlgeschlagen».
- **Bussentarife:** Wer die Finanzen sehen darf, sieht auch die Tarif-Zuordnung der Personen (wie in der Mitgliederliste); zuweisen bleibt der Bussenverwaltung vorbehalten.
- **Mitteilungen an Personen ohne Login:** Die E-Mail-Adresse wird beim Speichern geprüft; eine ungültige ältere Adresse wird beim Versand übersprungen statt mehrfach erfolglos versucht.
- **Anfragen mit `NaN` oder `Infinity`** in JSON werden mit einer Validierungsmeldung abgelehnt statt mit einem Serverfehler.

Doku: Benutzerdoku «Benachrichtigungen › Personen ohne Login» nachgeführt (gültige Adresse, Recht zum Einschalten).

- **Links mit Button-Optik** (z. B. «Erscheinungsbild öffnen» im Einrichtungsassistenten) haben dieselbe Schrift wie Buttons, bleiben einzeilig und schrumpfen nicht mehr.

- **Grosse Fotos und Videos bringen die Verarbeitung nicht mehr zum Absturz.** Mehrere sehr grosse Fotos gleichzeitig konnten den Dienst für die Datei- und Fotoanalyse wegen Speichermangel beenden. hocX verarbeitet grosse Bilder jetzt nacheinander und lehnt ein Bild, das zu gross ist, sauber mit «Bild zu gross» ab, statt den Dienst zu treffen.
- **Fotoanalyse übersteht kurze Unterbrüche.** War der Dienst kurz ausgelastet oder startete neu, schlug die Analyse von Fotos bisher fehl, teils über eine Stunde lang. Jetzt wartet hocX und versucht es später erneut; Fotos, die sich auch dann nicht analysieren lassen, werden nicht endlos wiederholt.
- **HDR-Videos vom iPhone** brauchen beim Umwandeln deutlich weniger Speicher; das Ergebnis sieht gleich aus.

Doku: nicht nötig – Behebung ohne Bedienung.

- **Bussenliste im PDF wie im Editor.** Das Protokoll-PDF zeigt jetzt auch die noch offenen Bussen früherer Protokolle, so wie der Editor sie unter «Offene Bussen aus früheren Protokollen» zeigt (gleiche Einstellungen für Konto, Zeitraum und «nur offene»). In abgeschlossenen Protokollen erscheinen in Editor und PDF nur Bussen aus abgeschlossenen Protokollen, und nur aus Protokollen, die man lesen darf.
- **Anwesenheit ohne Status zählt als abwesend** – in Statistik, Kennzahlen und neu auch in der Anwesenheitsmatrix und deren Quote. Fehlerhafte Anwesenheitseinträge werden beim Speichern abgelehnt und bringen die Statistik nicht mehr zum Scheitern.
- **Pendenzen:** Beim Anlegen nennt die Fehlermeldung den Grund (z. B. verantwortliche Person nicht mehr verfügbar) statt «Todo could not be created». Ältere Pendenzen und Aufgabenpaket-Aufgaben mit mehr als 50 Tags lassen sich wieder bearbeiten; die Höchstzahl gilt nur, wenn die Tags selbst geändert werden.
- **Neue Protokolle ohne anlegende Person** (Word-Import, automatisches Folgeprotokoll) übernehmen offene Pendenzen des Vorgängers nur, wenn alle künftigen Leser den Vorgänger lesen dürfen; sonst steht wie beim Anlegen ein neutraler Hinweis am Block.
- **Document Studio:** Beträge mit Währung bekommen im CSV kein vorangestelltes Apostroph mehr. Bedingungen «vorhanden/leer/Anzahl» behandeln Zahlenfelder als Anzahl (0 = leer). Dateinamen schreiben Umlaute und Akzente um («Praesenzliste» statt «Pr-senzliste»). Kontostand und Buchungsliste eines Dokuments beruhen auf demselben Stand. Protokoll-Finanzblöcke zeigen auch bei sehr vielen Buchungen alle gewählten Buchungen.
- **Word-Import:** Versionsnummern und dreistellige Zahlen werden nicht mehr als Datum gelesen.
- **Listen:** Namen und Spaltentitel aus Leerzeichen werden abgelehnt; ungültige Personen- oder Termin-IDs in Listenwerten ergeben eine verständliche Meldung. Der Name einer Busse hat eine Längengrenze.
- **PDF-Aufträge:** Ein als hängend neu gestarteter Auftrag wird nicht mehr vom verspäteten ersten Lauf überschrieben.
- **Echtheitsprüfung:** Nachricht und Begründung der Organisations-Bestätigung sehen nur Personen mit «Einstellungen verwalten», die übrigen Leser nur den Stand.
- **Datenauskunft:** Telefonnummern, Namen von Gästen ohne Eintrag in der Personenliste und Zellen von Tabellen werden in Erwähnungen geschwärzt bzw. einzeln ausgegeben; in der eigenen Auskunft fehlen Titel von Protokollen, die die Person noch nicht lesen darf.

Doku: Benutzerdoku Statistik, Vorlagen (Bussenliste), Echtheitsprüfung und Datenauskunft nachgeführt.

- **Protokoll löschen und Anliegen:** Im Editor erfasste Anliegen werden mit dem Protokoll gelöscht. Vorab eingereichte Anliegen warten wieder auf die nächste passende Sitzung; der Löschdialog weist darauf hin.
- **Vier-Augen-Prinzip:** Als Verfasser gelten alle, die ein Protokoll angelegt oder darin Inhalt geschrieben haben. Ein automatisch angelegtes Folgeprotokoll zählt nur, wer darin selbst schreibt. Bestehende Protokolle übernehmen beim Update die bisherigen Verfasser und den Änderungsverlauf.
- **Gleichzeitiges Bearbeiten:** Wurde eine Buchung inzwischen von jemand anderem geändert, überschreibt Speichern sie nicht mehr; eine Meldung bietet «Erneut laden» an. Rollen eines Termins (Organisation, Leitung, Teilnehmende, Spezialrollen) werden weiterhin zusammengeführt; ganze Listen ohne Ausgangsstand lehnt der Server ab, wenn der Termin inzwischen geändert wurde.
- **Bussen aus Entwürfen:** Im Editor eines offenen Protokolls tragen Bussen aus noch nicht abgeschlossenen Protokollen den Hinweis «nicht im PDF – aus einem Entwurf»; das PDF zeigt nur Bussen aus abgeschlossenen Protokollen.

Doku: Benutzerdoku Anliegen, Rollen (Vier-Augen-Prinzip) und Vorlagen (Bussenliste) nachgeführt.

- **Sammelpendenz aus einer Abgabe: Fristen und Bussen je Person.** Die Sammelpendenz zeigt unter «Mit Abgabe» die nächste Frist ihrer offenen Personen und wie viele überfällig sind («Nächste Frist 23.01. · 1 überfällig»). Personen mit verpasster oder bald fälliger Frist stehen zusätzlich einzeln in «Überfällig» bzw. «Nächste 14 Tage» (Liste und Smartphone, sichtbar für alle, die die Sammelpendenz sehen); aufgeklappt zeigt jede Person ihre Frist. Später dazugekommene Personen übernehmen die Busse-Einstellung der Sammelpendenz (bestehende Pendenzen werden beim Abgleich automatisch angeglichen, bereits bewertete nie), jede Person wird nach ihrer eigenen Frist gebüsst. «Person hinzufügen» an einer eingesammelten Sammelpendenz gibt die übliche Frist statt der des ersten Felds. Bei ausgeschalteten Bussen zeigt die Bussenliste keine laufenden Bussen mehr.

- **Einrichtung › Erscheinungsbild: gewählte Farbe kommt im Document Studio an.** Wer im Assistenten eine Farbe (z. B. aus dem Logo) wählt und danach «Erscheinungsbild öffnen» anklickt, sah im Document Studio noch die Standardfarben, weil die Wahl erst mit «Weiter» gespeichert wurde. Der Link speichert eine noch offene Wahl jetzt zuerst ins Standard-Erscheinungsbild und öffnet es danach.

Doku: nicht nötig – Verhalten entspricht der bestehenden Beschreibung.

- **Vier-Augen-Prinzip, Restpunkte:** Wer in einem Protokoll jemanden entschuldigt oder wieder auf unentschuldigt setzt, Bussen erfasst, im Protokoll löscht oder einkassiert oder eine Pendenz inhaltlich bearbeitet (Titel, Text, Frist, Personen), gilt als Schreibende und darf es nicht selbst abschliessen. Blosses Abhaken einer Pendenz (erledigt/offen) zählt nicht, wie ein Statuswechsel des Protokolls.
- **Datenauskunft, Organisationsexport und -import:** Die Auskunft über die eigenen Daten nennt neu die Protokolle, bei denen die Person als schreibend erfasst ist (nur Nummer und Datum). Organisationsexport und -import übernehmen diese Zuordnung; Konten, die im Zielsystem nicht aufgelöst werden, entfallen wie bei den übrigen Zugriffen.

Doku: nicht nötig – Ergänzung der bereits dokumentierten Vier-Augen-Regel.

- Pendenzen: «Pendenz öffnen» im Detail einer Sammelpendenz öffnet die Pendenz der Person direkt im Dialog, ohne die Seite neu zu laden.

Doku: nicht nötig – Verhalten wie beschrieben, nur ohne Neuladen.

- **Termine: sporadischer Fehler 500 beim Anlegen, Ändern und Löschen.** Wurde gleichzeitig eine Abgabe gelöscht, brach der Abgleich der Abgaben-Pendenzen nach der Terminänderung mit einem Fehler ab. Verschwundene Abgaben werden jetzt übersprungen.

### Sicherheit

- **Datenbank-Härtung:** Einzelne Hilfsfunktionen und Regeln der Datenbank für die öffentliche Abgabebox und geteilte Fotoalben geben keine Auskunft mehr über andere Organisationen und lassen nur Verweise innerhalb der eigenen Organisation zu.

- **Vertrauliches verlässt hocX nicht mehr über Links, Abos oder Claude.** Freigabe-Links zeigen höchstens «intern»: vertrauliche Dateien und Alben lassen sich nicht teilen, und wird etwas nach dem Teilen vertraulich, verschwindet es bei jedem Abruf sofort aus dem Link. Bestehende Links mit internen Inhalten laufen unverändert weiter. Kalender-Abos (ICS, CalDAV) zeigen keine vertraulichen Termine und Pendenzen aus vertraulichen Protokollen. Der Claude-Zugriff gibt höchstens «intern» heraus, auch wenn die Rolle mehr sehen darf; jedes ausgegebene Objekt wird dafür nochmals geprüft.
- **Vorschauen werden bei jedem Abruf geprüft.** Vorschaubilder, Ansichten und Inhalte von Dateien lagen bisher bis zu sieben Tage ungeprüft im Browser-Cache. Jetzt fragt der Browser jedes Mal nach; ein entzogenes Leserecht, ein widerrufener Link oder eine hochgestufte Datei wirkt sofort. Unveränderte Bilder werden dabei nicht erneut übertragen.

- **Lesekreise enger.** Offene Pendenzen werden nur in ein Folgeprotokoll mit demselben Lesekreis und gleicher oder höherer Stufe übernommen. Kommende Sitzungen mit Lesekreis erscheinen Personen ausserhalb des Kreises nur als Termin (Datum, Zeit, Ort). Offene Anliegen einer Sitzungsvorlage mit Lesekreis sehen nur Mitglieder des Kreises und Personen mit «Entwürfe ansehen».

- **«Entwürfe ansehen» öffnet keine Ablage und Fotos mehr.** Das Recht gibt nur noch Zugriff auf Dateien von Protokollen; Dokumente der Ablage brauchen «Ablage ansehen», Fotos «Fotos ansehen» (betrifft z. B. die Standardrolle Kassier; siehe «Wichtig beim Update»).

- **Passkey-Prüfung gehärtet.** Die Passkey-Anmeldung und -Bestätigung von Organisationskonten prüft jetzt gleich streng wie der Plattform-Admin-Pfad: jeder Anmeldevorgang gilt für genau einen Versuch, ein Passkey mit auffälligem Zähler wird gesperrt, und Fehlermeldungen nennen keine Prüfdetails mehr. Zusätzlich lehnt hocX Passkey-Abfragen aus fremden Seiten ab und merkt sich, ob ein Passkey synchronisiert ist; das Profil zeigt «Synchronisiert», «Nur auf diesem Gerät» bzw. «Gesperrt».

- **Anmeldung und Sitzungen gehärtet.** Wird eine neue Login-Adresse wirksam, enden alle Sitzungen auch im Sitzungsregister. Entfernt eine Plattform-Administratorin einen eigenen Passkey, enden ihre übrigen Sitzungen; die laufende bleibt mit unverändertem Ende. Offene Anmeldevorgänge werden nach einem Zurücksetzen genauer beendet. Der alte Weg für Domain-Wechsel-Links ist entfernt; deren Begrenzung zählt nun je Link und ist je Netzadresse grosszügiger (viele Personen hinter einem gemeinsamen Anschluss). Weitere kleine Härtungen bei Live-Verbindungen, Statistik-Neuberechnung und Sitzungsprüfung.
- **Mitteilungen an Personen ohne Login** einschalten bzw. bei eingeschalteten Mitteilungen eine neue Adresse eintragen darf nur noch, wer «Benutzer & Rollen verwalten» hat.

## [1.14.0] - 2026-12-10

### Wichtig beim Update

- **Backup-Ziele (Migration `0920_backup_targets`).** Bestehende Sicherungspunkte, Aufträge und der Repository-Zustand gehören danach zu Ziel 1; an der `.env` ändert sich nichts, ohne `BACKUP_TARGET<n>_ENABLED=true` läuft alles wie bisher. Die Migration ändert die Schlüssel des Backup-Inhaltsindex: ein Backup, das der alte backup-worker genau während der Migration schreibt, kann fehlschlagen – der neue Worker holt es im nächsten Takt nach. `deploy.sh` legt leere Secret-Dateien `.secrets/backup_target2_*`/`backup_target3_*` an und prüft eingeschaltete Ziele (fehlende oder ungültige Angaben brechen den Deploy ab). Ausgeschaltete Ziele brauchen keine Schlüsseldateien. Ein weiteres Ziel danach mit `./scripts/deploy.sh prod --add-backup-target` einrichten (RUNBOOK Abschnitt 46: Schlüssel, `authorized_keys`-Zeile mit Anhängen-Beschränkung, Host-Key-Prüfung, `borg init` mit dem lokal vorhandenen, signaturgeprüften Backend-Image, Papier-Export des Schlüssels nach dem Deploy), Notfallmappe danach neu erstellen. Die Recovery-CLI nimmt `--target <n>` (Standard 1); API-Aufrufe für Restore-Vorschau und Restore verlangen `target_id`.

- **Backend liest den cgroup-Baum des Hosts (Speicher-Abstürze).** Für den OOM-Zähler hängt das Backend `/sys/fs/cgroup/system.slice` des Hosts schreibgeschützt unter `/host-cgroup/system.slice` ein (kein privileged, keine Capabilities); der Mount kommt mit `deploy.sh` über die Compose-Datei, von Hand ist nichts einzurichten. Voraussetzung sind cgroup v2 und der systemd-Treiber (Debian-Standard) – vor dem Update mit `docker info | grep -i cgroup` prüfen (`Cgroup Driver: systemd`, `Cgroup Version: 2`). Ohne diese Voraussetzung zeigt die Prüfung «Überwachung einzelner Prozesse nicht verfügbar» und erkennt nur Neustarts mit `OOMKilled` (RUNBOOK Abschnitt 48).

- **Gerätegebundene Sitzungen starten in der Messphase.** Ohne Eintrag in `.env` gilt `AUTH_DBSC=monitor`: niemand wird abgemeldet, `/admin/system` › «Gerätegebundene Sitzungen (DBSC)» zeigt die Messung. Nach rund zwei Wochen mit wenigen gescheiterten Nachweisen `AUTH_DBSC=enforce` setzen und `scripts/deploy.sh` ausführen; Rückfall jederzeit mit `monitor` bzw. `off` (RUNBOOK Abschnitt 45). Bestehende Sitzungen werden erst bei der nächsten Anmeldung gebunden. Die Lebensdauer des Kurzzeit-Cookies lässt sich mit `AUTH_DBSC_COOKIE_SECONDS` in der `.env` setzen; `deploy.sh` prüft `AUTH_DBSC` (off/monitor/enforce) und die Lebensdauer vor dem Update. Migration `0910_dbsc_session_binding` ergänzt nur Spalten an `auth_session`.

- **Migration** `0860_finance_ledger` (Finanz-Fundament) läuft automatisch: neue Tabellen
  `ledger_account`, `ledger_entry`, `ledger_line`, `fiscal_year` (je mit `tenant_id` und RLS, ohne
  Rechte für den Claude-Connector), neue Spalten `finance_transaction.category_id`, `reversal_of_id`,
  `reversal_reason` sowie Trigger für Hauptbuch, Unveränderlichkeit abgeschlossener Jahre
  (Fehlercode `HX001`), Soll = Haben (`HX004`) und Bussen-Kategorie. Die Migration übernimmt alle
  bisherigen Buchungen ins Hauptbuch, prüft je Konto Saldo vorher = nachher (bricht sonst ab) und
  schreibt je Organisation einen Zähler-Eintrag `finance.ledger_backfill` ins Audit-Log. Nachprüfen
  bzw. erneut übernehmen: `python -m app.finance_cli ledger-backfill [--dry-run]` (RUNBOOK
  «Finanzen: Hauptbuch und Geschäftsjahre»).
- **Migration** `0870_history_edit` läuft automatisch: neues Recht «Abgeschlossene Daten ändern»
  (`history.edit`), nur Admin. **Verhaltensänderung:** historische Listen bearbeiten (bisher
  «Vorlagen verwalten») und abgeschlossene Protokolle wiedereröffnen (bisher «Protokolle freigeben»)
  geht nur noch mit dem bisherigen Recht **und** diesem Recht, jeweils mit Begründung. Eigene Rollen bekommen es nicht automatisch;
  Organisationen, die das bisher z. B. dem Aktuar erlaubten, weisen das Recht gezielt zu.
- **Migration** `0880_finance_followup` läuft automatisch: `fiscal_year.account_snapshot` (eingefrorene
  Kontennamen abgeschlossener Jahre, für bereits abgeschlossene Jahre sofort erstellt) und
  `fiscal_year.assumed`; Bussen-Status `refunded` mit `refunded_at`, `refunded_by_user_id`,
  `refund_reason`, `refund_transaction_id` (Anwesenheits- und Pendenzen-Bussen); `ledger_line.currency`
  (aus der Währung des Geldkontos übernommen, Soll = Haben je Währung). **Verhaltensänderung:** Eine
  Änderung der Organisationswährung stellt nur noch Konten in der bisherigen Organisationswährung um;
  Fremdwährungskonten behalten ihre Währung.
- **Migration** `0890_fine_account_currency` läuft automatisch: setzt Bussen-Standardkonten
  (Tarif, Vorlagen-Tarif, Pendenzen-Regel), die auf ein Fremdwährungskonto zeigen, zurück (bis 0880
  konnte es keine geben; Audit `finance.fine_account_reset` nur, falls etwas zurückgesetzt wurde).

- **Hash-Kette: Altbestand wird nach dem Update versiegelt.** Migration `0950_log_hash_chain` ergänzt an `audit_log`, `auth_event` und `security_incident_activity` drei Spalten und einen Teilindex (kurze Sperre beim Indexaufbau), versiegelt selbst aber nichts. Danach versiegelt der Job `log_chain_seal` die vorhandenen Einträge in Stapeln als «Altbestand» (jede Zeile wird dabei einmal geändert - die Tabellen wachsen vorübergehend, bis Autovacuum aufräumt); für diese Einträge ist nur der Stand ab dem Update nachweisbar. `/admin/system` › «Hash-Kette der Sicherheitsprotokolle» zeigt den Fortschritt. Migration `1010_log_chain_verify_batches` lässt die volle Prüfung in Stapeln laufen (Fortschritt in `log_chain_state`); nach dem Update setzt sie einen vollen Durchgang über mehrere Takte fort. Ab dem ersten Tag kommt täglich eine Mail «Anker der Sicherheitsprotokolle» an alle Owner - aufbewahren (RUNBOOK Abschnitt 47).

- **Neuer Dienst `parser-worker`** (Backend-Image, kein eigenes Image): `deploy.sh` legt `storage-local/parser` (Socket-Ordner, Gruppe 5001) an und startet und prüft den Dienst ohne manuelle Schritte. Speicher: Grenze 768 MB, im Leerlauf rund 90 MB. Der Claude-Connector braucht dafür weniger: sein `mem_limit` sinkt von 1280 MB auf 768 MB. `PARSER_CONCURRENCY` wird aus der `.env` durchgereicht; Abgabebox und Foto-Worker erreichen den Socket über die Gruppe 5001. Der Smoke-Check von `deploy.sh` scheitert, wenn der Dienst nicht läuft.

- **Eingeschränkte und persönliche PDF-Fassungen laufen aus.** PDFs, die vor 1.14 als eingeschränkte Fassung, als persönliches PDF oder für eine einzelne Person erstellt wurden, liefert hocX nicht mehr aus (Download, Export-Verlauf, Dateien). Ihre Dateien gibt das nächste PDF desselben Protokolls frei, die übrigen die normale Aufbewahrungsfrist; Einträge im Dokumentenregister bleiben prüfbar. Nichts zu tun: «PDF öffnen» erstellt bei Bedarf das vollständige PDF.

- **Pendenzen-Sichtbarkeit und Sammelpendenz (Migrationen `0940_todos_read_all`, `0960_todo_collective`).**
  Das neue Recht «Alle Pendenzen sehen» hat nach dem Update nur die Standardrolle Admin. Alle anderen
  Rollen – auch Schreiber, Kasse und selbst erstellte Rollen – sehen danach weniger Pendenzen: von
  Pendenzen ohne Protokoll nur noch die eigenen, selbst erstellten und (mit dem passenden
  Verwaltungsrecht) die automatischen aus Abgaben bzw. Aufgabenpaketen. Sollen weitere Personen alle
  Pendenzen sehen, das Recht unter Einstellungen › Rollen gezielt zuweisen. Dokumente mit Pendenzen
  ohne Protokoll erstellen und öffnen danach nur Personen mit diesem Recht; eigene Exporte bleiben
  lesbar. Fremde Exporte ohne Protokollbezug aus der Zeit vor dem Update gelten vorsichtshalber als
  Pendenzen-Export (vorher waren Pendenzen darin nicht markiert). Bestehende Pendenzen bleiben
  unverändert, Mehrfachzuweisungen bleiben «Gemeinsam eine Pendenz»; die Reihenfolge im Protokollblock
  gilt neu nur für sichtbare Zeilen, der Status einer Sammelpendenz folgt ihren Personen über einen
  Datenbank-Trigger.

- **Datenbankschutz «ohne Organisation keine Daten» (Migration 0900).** Vor dem Update unter `/admin/system` die Prüfung «Abfragen ohne Mandantenkontext (Messung)» bzw. die Auswertung in RUNBOOK Abschnitt 37 ansehen: Quellen, die dort regelmässig erscheinen, sehen nach dem Update keine Daten mehr. Nach dem Update ist der Schutz sofort aktiv (Schalter `enforce`). Fällt danach eine Funktion aus (Fehlerprotokoll: `42501` «row-level security policy», leere Listen), Notfall-Rückfall nur durch die Eigentümerrolle über den Dienst `migrate`: `$DC run --rm --no-deps migrate python -m app.admin_cli rls-mode --set open --reason "<Grund>"` (`$DC` wie in RUNBOOK 37, nie nacktes `docker compose`), nach der Behebung `--set enforce`. Jede Umschaltung steht im Audit-Log; der Stand erscheint auf `/admin/system`.

### Neu

- **Abgaben neu: «Nur intern» oder «Intern und über einen Link».** Jede Abgabe hat einen
  Grundsatz: «Nur intern» heisst, nur die verantwortlichen Personen reichen ein – angemeldet, direkt
  in ihrer Pendenz; es gibt keinen Abgabe-Link und keinen persönlichen Link (die Abgabebox findet
  die Abgabe nicht, auch eine Datenbank-Regel verhindert Link-Zuordnungen). «Intern und über einen
  Link» funktioniert wie bisher. Umstellen auf «nur intern» fragt nach und löst die Link-Zuordnungen
  (die Links selbst bleiben), zurück bekommt die Abgabe die Standard-Links (Migration 0980).
- **Datei direkt in der Pendenz hochladen.** Im Pendenz-Dialog (Desktop und Smartphone) lädt die
  verantwortliche Person die Datei für ihr Abgabefeld direkt hoch; stellvertretend darf das auch, wer
  Abgaben verwalten darf. Gleiche Prüfungen wie die Abgabebox: Dateityp, Grösse, Anzahl, Zeitfenster,
  Magic-Bytes, Quarantäne und Virenscan; die Pendenz erledigt sich mit der ersten geprüften Datei.
- **Abgaben-Übersicht und Erstell-Assistent.** Je Abgabe Status-Zähler, «Nächster Anlass schliesst in
  … Tagen», «Nur intern» bzw. «Link kopieren» und eine Warnung, wenn bei «nur intern» Verantwortliche
  ohne Login nicht einreichen können (auch wenn sie später über das Terminfeld oder die Listenspalte
  dazukommen). Neue Abgaben entstehen in einem Assistenten mit Vorlagen (Fotos von Anlässen, Bericht
  nach jedem Anlass, Unterlagen je Listeneintrag, Einmalige Sammlung), «Wofür sammelst du?»,
  Verantwortlichen aus Terminfeld bzw. Personenspalte (mit Anzahl gefüllter Einträge), Zeitraum und
  Hinweis für Einreichende; beim Prüfen warnt er vor Personen ohne Login.
- **Sammelpendenz und Abgabe.** Termin- und Listen-Abgaben führen ihre Pendenzen als Sammelpendenz
  («je Anlass eine Person · erledigt sich mit der Datei»); Aufgabe, Fälligkeit und Personen ändert man
  in der Abgabe. Umgekehrt lässt sich eine Sammelpendenz «Als Abgabe einsammeln»: ein Abgabefeld je
  Person, nur intern oder mit Link; schon Erledigte bleiben erledigt (Feld gleich geschlossen), eine
  neu hinzugefügte Person bekommt ihr eigenes Abgabefeld.

- **Abgaben: offen, überfällig, öffnet später.** In der Abgabenliste (Reiter «Offen», Desktop und
  mobil) stehen unter dem Fortschritt je Auftrag kompakte Zähler für die noch nicht eingereichten
  Elemente: «3 offen» (Zeitfenster läuft oder keines), «2 überfällig» (Zeitfenster abgelaufen, in
  Warnfarbe) und «4 öffnen später (ab TT.MM.)». Nur Zustände mit mindestens einem Element, Tooltip
  und Screenreader-Text ausgeschrieben. Am Desktop filtert ein Klick (oder Tab + Enter) die
  Elementliste des Auftrags auf diesen Zustand (neue Filter «Offen», «Überfällig», «Öffnet später»).
  Ohne Zeitfenster bzw. mit «nach dem Ende offen halten» nie überfällig, Einzelabgaben je Element.
  Backend: Zusammenfassung um `outstanding` (`open`, `overdue`, `upcoming`, `next_opens_on`)
  ergänzt, gleiche Rechte und Reichweite wie der bisherige Fortschritt. Keine Migration.

- **«Ansehen als» neu gestaltet, «Login & Rollen» auf der Personenseite überarbeitet.** Die Vorschau zeigt
  Anmeldung, Rollen und zweiten Faktor als Kacheln mit klaren Hinweisen (Konto deaktiviert, Anmeldung nicht
  freigeschaltet, zweiter Faktor fehlt), die Seitenleiste als Miniatur mit den echten Symbolen und die Rechte
  je Bereich mit Zähler «x von y». Jedes Recht nennt die Rolle, aus der es kommt; «Auch zeigen, was fehlt»
  blendet fehlende Rechte durchgestrichen ein. Ist ein Konto nicht ansehbar (es hat Rechte, die man selbst
  nicht hat), erklärt ein eigener Zustand den Grund. Links führen zur Person und zum Verlauf.
  Auf der Personenseite gliedert sich «Login & Rollen» in Anmeldung (Statuskarte je Zustand mit MFA, letzter
  Anmeldung und «Login entziehen»), Rollen (Kacheln, ab sechs Rollen eine Liste mit «Rolle hinzufügen») und
  «Was das Konto darf» (gleiche Darstellung wie die Vorschau). Eine Rolle lässt sich direkt im Seitenpanel
  bearbeiten, mit Hinweis, dass die Änderung für alle Konten der Rolle gilt. Backend: die Vorschau liefert je
  Recht die gebende Rolle (`granted_by`), die Personen-API die letzte Anmeldung (`last_login_at`, nur mit
  `access.manage`). Keine Migration.

- **Backups an mehrere Orte.** Neben dem bisherigen Borg-Repository kann hocX in bis zu zwei weitere Ziele über SSH sichern – empfohlen eine Storage Box in einem zweiten Hetzner-Konto, ebenso ein eigener Server oder ein NAS. Jedes Ziel hat eigene Schlüssel, eigene Passphrase, eigene Läufe, eigenen Status, eigene Integritätsprüfung, eigenen Restore-Test und eine eigene Verbindungsprüfung; ein Ziel, das ausfällt, hält die anderen nicht auf. Ein Ziel kann «unveränderlich» sein: hocX entfernt dort nie Sicherungspunkte. Adminportal › Backups zeigt eine Karte je Ziel (mit «Backup jetzt» und «Verbindung prüfen»), die Wiederherstellung verlangt die ausdrückliche Wahl des Ziels, der Systemstatus warnt mit «Weitere Backup-Ziele», wenn ein Ziel überfällig oder nicht erreichbar ist, und die Notfallmappe führt alle Ziele. Eine Wiederherstellung auf einem neuen Server bereitet alle eingerichteten Ziele vor (Host-Keys aus der Notfallmappe, SSH-Schlüssel nach Rückfrage aus der Mappe oder neu). Weitere Ziele richtet der Betrieb auf dem Server ein; jede Änderung meldet der backup-worker beim Start allen Owners (Admin-Alarm «Backup-Ziele geändert»). Security-Register H-08, RUNBOOK Abschnitt 46.

- **Systemstatus erkennt Speicher-Abstürze von Containern.** Wird ein Container wegen Speichermangel beendet und von Docker sofort neu gestartet, sah der Systemstatus ihn bisher wieder als gesund. Neu hält hocX solche Neustarts fest: die Prüfung «Container wegen Speichermangel beendet» (Adminportal › System) steht 24 Stunden lang auf kritisch und nennt die betroffenen Dienste, dazu kommt einmalig eine ntfy-Meldung über den bestehenden Alarmweg (Behoben-Meldung nach Ablauf). Beendet der Kernel nur einen Kindprozess (z. B. in der Datenbank), erkennt hocX das am OOM-Zähler des Containers. Der Docker-Socket-Proxy bekommt keine neuen Rechte.

- **Document Studio: mehr Platz zum Gestalten (Layout-Gerüst).** Neue Arbeitsfläche nach Design 45feb388e3e2: Die App-Navigation ist im Studio immer eine Symbolschiene (ausklappen als Überlagerung, ohne Springen beim Laden). Links senkrechte Reiter Elemente/Struktur/Daten/Eigene mit Elementen als Kachelraster; die Struktur zeigt Anzahl, Legende (bedingt, wiederholt, ausgeblendet, Hinweis, gesperrt) und lässt sich mit den Pfeiltasten durchgehen. Linke und rechte Leiste lassen sich einzeln auf eine Symbolschiene einklappen, beide eingeklappt ergibt «Fokus» (Standard am Laptop bis 1300 px); der Zustand gilt für alle Vorlagen und wird im Browser gemerkt. Neue Werkzeugleiste mit Brotkrumen «Bibliothek › Name», Status, Ansicht Gestalten/Geteilt/Vorschau, Rückgängig/Wiederholen, Leisten-Schaltern, Menü ⋯, Speichern und Veröffentlichen; Seitenformat und Ausrichtung stehen nur noch unter «Dokument › Seite», der Zoom in einer Leiste unten (inkl. «An Breite anpassen»). Die rechte Leiste zeigt «Dokument» bzw. das gewählte Element mit Pfad als Akkordeon, mit Duplizieren/Entfernen unten. Modus «Einfach»: 380 px breite Schritte neben der Vorschau, Moduswechsel in der Werkzeugleiste.

- **Document Studio: Menü und Dialoge (P2).** Das Menü ⋯ der Werkzeugleiste ist die Zentrale: Moduswechsel Einfach/Erweitert, Revisionen und «Standardvorlagen und Zuweisungen» direkt aus dem Designer, Bilder und Schriften, Als Vorlage duplizieren, Tastenkürzel (?), Hilfe und Entwurf verwerfen. «Veröffentlichen» öffnet einen Dialog mit Wirkung (Standardvorlage, Protokollvorlagen), Zahl der Änderungen gegenüber der veröffentlichten Fassung und Notiz für die Revisionen statt einer Rückfrage; mit Fehlern zeigt ein Popover «Veröffentlichen blockiert» die Fehler mit «Zeigen», Hinweise blockieren nicht, ein Fehlerzähler steht in der Werkzeugleiste. Die PDF-Vorschau trennt Fehler und Hinweise («Element anzeigen», «aktualisiert vor …») und bietet «PDF herunterladen»: mit Beispieldaten frei, mit echten Daten nur mit Export-Recht, immer mit Aufdruck «Entwurf», ohne Eintrag im Register und auditiert (`document.preview_pdf`). «Als Komponente speichern» fragt Name und Beschreibung ab, «Bild wählen» hat eine Suche, und die Titelseite steht in der Gruppe «Seite».
- **Studio-Leisten pro Person.** Der Ein-/Ausklappzustand der Studio-Leisten folgt der Person auf jedes Gerät (neue Tabelle `user_ui_preference` für persönliche UI-Einstellungen mit fester Schlüssel-Liste und Grössenlimit, Migration 0970); der Browser merkt ihn weiter als Sofortwert und Rückfall.

- **Document Studio: Datenfelder per «{», Verwendung, Werte im Vergleich, Konflikt mit wer/wann (P3).** Im Text öffnet «{» eine Suche über die Datenfelder (↑↓ wählen, Enter einfügen, Esc schliessen); die Datenliste nennt Feldtyp und Rechtehinweis («Nur mit Zugriff auf Finanzen gefüllt»). Eigene Komponenten zeigen, in wie vielen Vorlagen sie stecken (Entwürfe mitgezählt), auch vor dem Ändern. Der Revisionsvergleich zeigt Alt- und Neuwerte («Breite 32mm → 44mm») und beim Verschieben den neuen Platz. Beim Speicherkonflikt nennt ein Dialog Person und Zeit («Anna Meier, vor 3 Minuten»; der Name nur für Personen derselben Organisation mit Studio-Zugriff), die Werkzeugleiste «Konflikt · nicht gespeichert». Dazu «Seite 1 von N» in der Zoomleiste und «in keiner Vorlage verwendet» in der Statuszeile.

- **Finanzen: Hauptbuch im Hintergrund.** Jede einfache Buchung ist intern Soll an Haben zwischen
  Geldkonto und Kategorie, Beträge in Rappen; die Buchungs-API liefert zusätzlich `amount_rappen`.
- **Kategorien mit Vorlagen** (Organisation minimal, Jugendorganisation): Auswahl beim Erfassen,
  Verwaltung unter *Kasse › Jahre*; Bussen buchen automatisch auf «Bussen».
- **Geschäftsjahre am Hauptzyklus** als feste Einträge, Abschluss eines Jahres (danach unveränderlich),
  Wiedereröffnen nur mit «Abgeschlossene Daten ändern» und Begründung; Stichtagswechsel gilt ab dem
  nächsten Jahr (Übergangsjahr); ein Zyklus mit Geschäftsjahren ist nicht löschbar. Auswertung je
  Jahr: Einnahmen und Ausgaben je Kategorie, Anfangs- und Endbestand je Konto.
- **Storno statt Löschen** nach dem Abschluss: Gegenbuchung mit Verweis und Pflicht-Begründung.
- **Recht «Abgeschlossene Daten ändern»** für historische Listen, abgeschlossene Geschäftsjahre und
  das Wiedereröffnen abgeschlossener Protokolle, jeweils mit Begründung im Audit.
- **Busse zurückerstatten**: einkassierte Anwesenheits- und Pendenzen-Bussen lassen sich mit Begründung
  zurückerstatten (Bussen- und Finanz-Recht). hocX bucht die Gegenbuchung im offenen Geschäftsjahr auf
  «Bussen» mit Verweis auf die ursprüngliche Buchung – auch wenn diese in einem abgeschlossenen Jahr
  liegt; die Busse erhält den Status «Zurückerstattet» (nur einmal möglich).
- **Vorzeitiger Abschluss**: ein Geschäftsjahr lässt sich schon vor seinem letzten Tag abschliessen
  (Rückfrage mit Hinweis, bis wann gesperrt wird); die Sperre gilt bis zum Jahresende, ein Storno landet
  dann im nächsten Jahr.
- **Fremdwährungskonten**: ein Konto kann eine eigene Währung haben (nur ohne Buchungen änderbar). Die
  Jahresauswertung zeigt es in einem eigenen Abschnitt je Währung mit eigenen Summen, ohne Umrechnung.
  Bussen laufen nur über Konten in der Organisationswährung: Fremdwährungskonten stehen bei Tarif,
  Pendenzen-Regel und neuer Busse nicht zur Wahl, die API lehnt sie ab (`foreign_currency_account`).
- **Angenommene Geschäftsjahre**: rückwirkend mit dem heutigen Stichtag angelegte Jahre sind als
  «angenommen» markiert; Beginn und Ende lassen sich korrigieren, solange sie offen sind.
- **Mobile Kasse** mit Kategorie-Auswahl und Storno gesperrter Buchungen; «Busse zurückerstatten» auch
  in der mobilen Bussen-Ansicht; der Filter «Dieses Jahr» folgt dem laufenden Geschäftsjahr.

- **Navigation als Symbolschiene.** Die App-Navigation lässt sich überall auf eine schmale Schiene (56 px, Symbole mit Tooltip) einklappen; der Zustand wird pro Gerät im Browser gemerkt. Unter 1280 px Breite ist sie automatisch eingeklappt und klappt per Menü-Knopf als Überlagerung über dem Inhalt aus (Esc oder Klick daneben schliesst). Gruppen öffnen in der Schiene als Menü mit ihren Einträgen, alles per Tastatur bedienbar. Protokoll-Schreibmodus unverändert. Seiten wie das Document Studio können die Schiene mit `useForceNavRail()` erzwingen.

- **PDF: ein Stand, alles oder nichts.** Ein Dokument (PDF, Einladung, Statistik, Listen, Kassenbuch, CSV/Excel, Kalender, Text) erstellt nur, wer alle Datenrechte hat, die sein Inhalt braucht. Fehlt eines, entsteht keine eingeschränkte Fassung mehr, sondern eine Meldung, die das fehlende Recht und den betroffenen Baustein nennt («Für dieses PDF fehlt dir: Kassenbuch ansehen (Bussen)»); die Vorschau im Export-Dialog zeigt dasselbe vorab. Je Protokollstand gibt es genau ein PDF für alle Leser; beim Abschliessen erstellt hocX es vollständig. Das PDF eines offenen Protokolls erstellen nur Personen mit Bearbeitungsrecht (Aufdruck «Entwurf»), auch beim «PDF herunterladen» der Studio-Vorschau.
- **Vorgänger-Pendenzen nur, wenn sichtbar.** Beim Anlegen eines Protokolls aus der Vorlage übernimmt hocX offene Pendenzen des letzten Protokolls nur, soweit die anlegende Person sie sehen darf; sonst steht am Block ein neutraler Hinweis.
- **Excel-Blattnamen.** Tabellenexporte vermeiden Apostrophe am Rand und den reservierten Namen «History»; Excel meldet keine beschädigte Datei mehr.

- **Pendenzen sieht, wer damit zu tun hat – neues Recht «Alle Pendenzen sehen» (`todos.read_all`).**
  Pendenzen ohne Protokoll (frei erstellt, aus Aufgabenpaketen oder Abgaben) sieht ohne das neue
  Recht nur, wer sie trägt (Haupt- oder Mitverantwortung), wer sie erstellt hat und – bei automatisch
  erzeugten Pendenzen ohne Ersteller – wer Abgaben bzw. Aufgabenpakete verwalten darf. Pendenzen aus
  Protokollen folgen wie bisher dem Protokoll (ohne «Entwürfe ansehen» erst nach dem Abschluss). Eine
  zentrale Regel gilt für Pendenzenliste, «Meine Aufgaben», Detail, Tag-Vorschläge,
  Kalender-Abo/ICS/CalDAV, Dashboard, Statistik (Zahlen je Person), Dokumente und Exporte (ein
  Dokument mit Pendenzen ohne Protokoll erstellt und öffnet nur, wer alle Pendenzen sieht) und den
  Claude-Zugriff (das Recht gilt dort als Leserecht). In der Bussenliste bleiben Bussen sichtbar (die Kasse muss sie einkassieren),
  Aufgabe und Verweis einer nicht sichtbaren Pendenz erscheinen aber als «—». Ändern bleibt strenger
  als Sehen: wer eine Pendenz nicht sieht, kann sie auch nicht ändern.
- **Gliederung im Protokoll-Editor ruhiger.** Die Pfeile zum Sortieren der Punkte stehen in einer
  eigenen rechten Spalte und überdecken den Titel nicht mehr; lange Titel enden mit «…» (voller
  Titel als Tooltip), Hover, Tastaturfokus und aktiver Punkt färben die ganze Zeile dezent. Auf
  Touch-Geräten bleiben die Pfeile sichtbar.

- **Roadmap auf der Website.** Eine neue Seite zeigt, woran wir arbeiten, was als Nächstes kommt und was später vorgesehen ist – nach Bereich filterbar, ohne feste Termine. Was erschienen ist, wandert automatisch zu «Kürzlich erschienen». Wünsche erreichen uns direkt per E-Mail.

- **Sammelpendenz: eine Pendenz, die jede Person einzeln erledigt.** Wer eine Pendenz mehreren
  Personen zuweist, wählt neu zwischen «Jede Person einzeln» und «Gemeinsam eine Pendenz» (wie
  bisher: erledigt eine Person sie, ist sie für alle erledigt). Bei «Jede Person einzeln» entsteht eine
  Sammelpendenz mit einer eigenen Pendenz je Person: Aufgabe, Fälligkeit, Tags, Notizen und Busse
  gelten für alle, den Status setzt jede Person selbst. Die Übersicht zeigt «3 von 8 erledigt» mit den
  Personen (aufklappbar), der Dialog der Sammelpendenz Personen mit Status, «Person hinzufügen»,
  Person entfernen, «Offene abbrechen und abschliessen» und die Herkunft. Eine bestehende gemeinsame
  Pendenz lässt sich im Pendenz-Dialog in eine Sammelpendenz umwandeln (der heutige Status gilt für
  alle). Wer nur seine eigene Pendenz trägt, sieht von den anderen nur die Zahl – keine Namen und
  keinen Status, auch nicht über Kalender-Abo/CalDAV, Exporte, Statistik oder den Claude-Zugriff.
  Pendenzen aus Protokollen werden wie bisher erst beim Protokollabschluss gemeldet; Kalender,
  Exporte, Statistik und Bussen führen eine Zeile je Person (die Sammelpendenz selbst zählt nicht
  doppelt). Wird eine offene Sammelpendenz ins nächste Protokoll übernommen, behält sie alle Personen
  samt ihrem Status.
- **Notizen und eigene Pendenzen.** Wer nur «Eigene Pendenzen erledigen» hat, öffnet seine eigene
  Pendenz (auch die eigene Pendenz einer Sammelpendenz) im Dialog – auch aus Board und Kalender – und
  ändert dort Status und eigene Notizen; Aufgabe, Fälligkeit, Personen und Dateien bleiben dem
  Bearbeitungsrecht vorbehalten. Die Notizen einer gemeinsamen Pendenz mehrerer Verantwortlicher
  ändert nur, wer Pendenzen bearbeiten darf. Unter «Notizen für alle» einer Sammelpendenz steht
  «Für alle Personen sichtbar»; auf dem Smartphone hat der Pendenz-Dialog ein Notizfeld.
- **Exporte mit Pendenzen.** Ein Dokument, das Pendenzen ohne Protokoll enthält (z. B. eine
  Pendenzenliste), erstellt und öffnet nur, wer «Alle Pendenzen sehen» hat; der Export-Dialog nennt das
  fehlende Recht vorab. Eingeschränkte Fassungen gibt es nicht mehr (siehe «PDF: ein Stand, alles oder
  nichts»).

### Geändert

- **«Als Abgabe einsammeln» standardmässig nur intern.** Eine Pendenz eingesammelt wird jetzt ohne
  Link: die Person lädt die Datei in ihrer Pendenz hoch. «Auch über einen Link» lässt sich im selben
  Schritt zuschalten (dann wie bisher mit Standard-Link und persönlichem Link).

- **Benutzerdoku für 1.14.** Pendenzen (sichtbar, Sammelpendenz), Abgaben (Assistent, nur intern), Navigation, Dokumente und PDF, Document Studio, Termine, Kasse, Rollen und Konto sind in der Anleitung nachgeführt; Seiten mit häufigen Fragen ergänzt.

- **Neues Erscheinungsbild «hocX 2.0».** Texte sind kontrastreicher und besser lesbar, Eingabefelder
  sehen überall gleich aus (gleiche Höhe wie die Buttons, deutlicherer Rahmen, klare Fehlermeldungen
  unter dem Feld; kompakte Dichte, wo vorgesehen), Hinweise haben je nach Art ein eigenes Symbol und
  den passenden Ton, Zahlen und Beträge stehen mit gleich breiten Ziffern (in Tabellen rechtsbündig),
  lange Erklär- und Rechtstexte haben eine angenehme Zeilenlänge, und Admin-Tabellen sowie das Lagebild
  im Adminportal sind kompakter. Die Seitentitel verwenden neu die Schrift «Source Serif 4», die hocX
  selbst ausliefert. Die Anmeldung und die Freigabeseite für den Claude-Connector stehen auf einem
  schlichten, einfarbigen Hintergrund ohne Lichtschein. Intern stecken reine Layout-Angaben nicht mehr
  als Inline-Styles in den Seiten, sondern als Klassen im Designsystem.

- **Entwicklungsstruktur (intern).** Changelog-Einträge liegen als Fragmente in `changelog.d/`, grosse
  Übersetzungsdateien sind nach Funktion in Ordner aufgeteilt (Keys unverändert), generierte Dateien
  entstehen nur noch per `scripts/regen-all.sh`, Migrationsnummern und Advisory-Lock-IDs kommen aus
  Skript bzw. zentralem Register. Die Code-Kopien in Abgabebox und Foto-Worker
  (Video, Scanner, Objektspeicher) werden jetzt ebenfalls per Skript nachgeführt und in der CI geprüft. Keine Änderung für Anwenderinnen und Anwender.

- **Termine**: Der Schalter «Ferien & Feiertage zeigen» ist eine schlichte Zeile unter der Tag-Liste;
  Quelle und Lizenz stehen im Info-Hinweis daneben.
- **Schulferien heissen «Winterferien», «Sommerferien» …** (statt nur «Winter», «Sommer») in allen
  Sprachen; bereits importierte Termine werden beim nächsten Abgleich automatisch umbenannt.

- **Abgeschlossene Geschäftsjahre zeigen die Namen von damals**: beim Abschluss friert hocX Nummer und
  Name jeder verwendeten Kategorie und jedes Kontos ein; Umbenennen wirkt nur ab dem offenen Jahr.
  Wiedereröffnen verwirft den Stand, der nächste Abschluss friert neu ein.
- **Kasse**: die Jahres-Auswahl über der Buchungsliste folgt den Geschäftsjahren statt dem
  Kalenderjahr; Brotkrumen auf *Kasse › Jahre* korrekt («Kasse / Jahre»).
- Zurückerstattete Bussen zählen in Statistiken nicht als bezahlt.

- **Betrieb: Abhängigkeiten über Dependabot, Release-Sperre.** Dependabot liefert Version- und Sicherheitsupdates gruppiert; Patch- und Sicherheitsupdates werden bei grüner CI automatisch gemergt, Minor/Major bleiben offen. Neue Abhängigkeiten mit bekannter Schwachstelle lassen den PR rot werden (Dependency Review), ein wöchentlicher Scan (pip-audit, npm audit, Trivy) meldet Funde als Code-Scanning-Alert. Ein Release-Check sammelt offene Nachtlauf-PRs, Sicherheitswarnungen und Register-Einträge und sperrt bei kritisch/hoch oder unentschiedenem mittel/tief (RUNBOOK Abschnitt 49). Kein Einfluss auf die Anwendung.

- **Organisationsprofil neu gegliedert.** Einstellungen › Organisation › Profil zeigt Logo, Angaben und
  eine Live-Vorschau (Seitenleiste und Kopf der Einladungs-E-Mail, auch mit dem noch nicht gespeicherten
  Logo) nebeneinander. Das Logo lässt sich per Klick oder Drag & Drop wählen, «Logo entfernen» fragt
  zuerst nach. Der verifizierte Name steht als Text mit Abzeichen und Support-Link, Organisations-ID und
  Domain sind unter «Kennung & Echtheit» ausgelagert. Statt des grauen Knopfs erscheint bei
  ungespeicherten Änderungen eine Speicherleiste mit «Verwerfen» (im Einrichtungs-Assistenten
  unverändert). Nur Oberfläche, kein Backend.
- **Nonprofit-Antrag als Entwurf im Popup.** Der Antrag (und die Bestätigung alle zwei Jahre) öffnet im
  Popup und wird ca. 1 Sekunde nach der letzten Eingabe sowie beim Schliessen automatisch als Entwurf
  gespeichert, serverseitig und für alle Administratoren der Organisation sichtbar (nicht für hocX; die
  zwei Bestätigungen werden nie gespeichert). Die Seite zeigt den Entwurf mit Bearbeiter, Zeitpunkt und
  fehlenden Pflichtangaben («Weiter bearbeiten», «Entwurf verwerfen»), den Stand als Zeilen mit Datum
  statt mehrerer Banner (höchstens ein Hinweis), die eingereichten Angaben während der Prüfung und die
  Nonprofit-Abos als Tabelle. Neue Tabelle `nonprofit_draft` (Migration 0930, mit RLS), `PUT`/`DELETE
  /api/nonprofit/draft`, `GET /api/nonprofit` liefert `draft`. Preise und Buchung unverändert.

- **Sicherheitsseite: Belege passen zur laufenden Version.** Die Links zu den Belegen im öffentlichen Code zeigen auf den Stand der Version, die Sie nutzen (Release-Tag), und springen direkt in die passende Zeile. Auf dem Smartphone sind die Abläufe mit Symbolen leichter lesbar, und ein kleines Bild zeigt, wie die Gerätebindung eine kopierte Anmeldung wertlos macht.
- **Öffentliches Sicherheitsregister.** Noch nicht erledigte Punkte stehen im öffentlichen Register nur noch allgemein mit Zielversion; Einzelheiten führen wir intern. Nach der Behebung folgt die volle Beschreibung. Veraltete Arbeitsdateien eines früheren Audits sind entfernt, alle Funde daraus sind behoben.

### Behoben

- **Strenge Betragsprüfung auch bei Transaktionen, manuellen Bussen und Ausgaben.** Beträge mit mehr als 2 Nachkommastellen, Text oder über 1 000 000 werden jetzt mit einer Meldung abgelehnt, statt still gerundet oder als 0 behandelt zu werden: Transaktion im Protokoll, manuelle Busse und Ausgabe in der Kassenübersicht (Plattform-Administration).

- **Suchbegriffe in der Foto-Ansicht.** Konnten die Suchbegriffe eines Fotos nicht geladen werden (Netz- oder Serverfehler), blieb der Bereich einfach leer. Jetzt erscheint ein Hinweis mit «Erneut laden».
- **Bussen: Fehler nachvollziehbar.** Scheitert das Anlegen einer Busse in der Datenbank, bleibt die Ursache im Fehlerprotokoll erhalten (Test ergänzt).
- Intern: stabilere automatische Tests (eigener Mandant je Testdatei, Serverlogs bei Fehlern, Testläufe in Phasen).

- **Fehler der Foto-Analyse im Fehlerprotokoll.** Scheitert die automatische Analyse von Fotos, erscheint das jetzt auch im Fehlerprotokoll der Plattform-Administration (nur Auftrag und Fehlerart, keine Dateinamen) und nicht mehr nur in den technischen Protokollen des Servers.

- **Fotos und geteilte Alben.** Gleichzeitige Aktionen in Alben laufen sauber nacheinander: Sammel-Tags gehen nicht mehr verloren, ein manuell gesetzter «Beste»-Stern bleibt erhalten, und Änderungen an einer Album-Freigabe (annehmen, beenden, Einstellungen) bleiben auch bei gleichzeitigem Zugriff konsistent.
- **Downloads und Cloud-Import.** Ungewöhnliche Range-, Retry-After- und Content-Length-Angaben führen nicht mehr zu einem Serverfehler; Listen mit sehr grossem Versatz melden einen Eingabefehler.
- **Eingaben und Datum.** Tag-Farben, Bucket-Namen sowie Admin-Angaben (Backup-Ziel, Absenderadresse) lehnen ein angehängtes Zeilenende ab. Fotos ohne Aufnahmedatum landen um Mitternacht im Zyklus-Album nach Schweizer Datum. Eine Mandanten-Kopie übernimmt die Dateizuordnung der Quelle nicht mehr.

- **Betragsfelder.** Bussen-Regeln, Kassenbuchungen (Desktop und Mobil) und Kassen-Widget prüfen Beträge einheitlich: höchstens zwei Nachkommastellen, ungültige Eingaben werden gemeldet statt still als 0 gespeichert.
- **Bedienung.** Die Ablagefläche im Dokument-Upload lässt sich per Enter und Leertaste öffnen. Der Word-Import bietet «Neu anlegen» nur mit dem passenden Recht an. Im Upload-Formular der Abgabebox ist die Dateiauswahl während des Sendens gesperrt.
- **Abgabebox.** Unerwartete Antworten des Captcha-Dienstes führen zu einer Ablehnung statt zu einem Serverfehler.

- **Protokolle und Pendenzen.** Gleichzeitiges Arbeiten im selben Protokoll läuft sauber nacheinander: parallel angelegte (Schnell-)Pendenzen und gleichzeitig angehakte Termine gehen nicht mehr mit einem Fehler verloren, und Titel oder Datum lassen sich nicht mehr in ein gerade abgeschlossenes Protokoll schreiben. Pendenzen und Paket-Aufgaben ohne Text werden abgelehnt, Tags sind in Länge und Anzahl begrenzt.
- **Listen und Finanzen.** Listeneinträge mit zu grossem Sortierindex und Listen mit leeren Pflichtfeldern melden einen Eingabefehler. Buchungen, die auf Rappen gerundet 0 ergeben, werden abgelehnt. Bussen, Tarife und Konten verhalten sich bei gleichzeitigen Aktionen (Konto löschen, Tarif als Standard setzen) korrekt.
- **Datum in Schweizer Zeit.** Die Mail zum Claude-Zugriff, Dateiname und README von Datenauskunft und Organisationsexport sowie das Zyklusjahr bei Tabellen-Momentaufnahmen und Word-Import richten sich nach dem Schweizer Datum.
- **Verwaltung.** Domain prüfen, bestätigen oder entfernen meldet eine gleichzeitig entfernte Domain als nicht gefunden statt mit einem Serverfehler; das Zurückziehen eines Verifizierungsantrags überschreibt keine gleichzeitige Bestätigung mehr. Plattform-Mitteilungen gehen nur an Verwaltende, die sich anmelden können. Fehlerprotokoll-Einträge mit Sonderzeichen gehen nicht mehr verloren.

- **Schreibmodus und ausgeklappte Navigation.** Im Schreibmodus der Protokolle (901–1720 px) rutschte der Inhalt um eine Zeile nach unten bzw. erschien beim Laden ein leerer Streifen über der Kopfleiste; die Hülle der Navigation ist jetzt überall unsichtbar. Die ausgeklappte Navigation liegt wieder über Speicherleisten und anderen fixierten Leisten (Ebenen-Tokens `--z-sidebar`/`--z-sidebar-overlay` über `--z-sticky`/`--z-flyout`). Im Modus «Einfach» des Document Studio hat der Umschalter Hoch/Quer wieder seine Optik (gemeinsamer Segment-Umschalter).

- **Anmeldung, Rollen und Claude-Zugang robuster.** Mehrere Rand- und Gleichzeitigkeitsfälle in Anmelde-, Rollen- und Einrichtungspfaden verhalten sich jetzt einheitlich; Anmeldelinks auf eigene Domains funktionieren direkt nach «Überall abmelden» oder einem Passwortwechsel wieder.

- **Test-Mail in der eigenen Sprache.** Die Test-Mail aus dem Adminportal (E-Mail-Einstellungen) kam bisher immer auf Deutsch. Sie folgt jetzt der Sprache der auslösenden Person: hat die Admin-Adresse ein Login-Konto, gilt dessen Sprache, sonst die Sprache der Oberfläche.

- **Seiten laden weniger CSS.** Die Protokollseite lud 404 KB Stile und lag damit über der Grenze von 400 KB; Stile, die nur Plattform-Administration, Fotos, Pendenzen, Abgaben und andere Bereiche brauchen, lädt jetzt nur noch der jeweilige Bereich (Protokollseite 361 KB, übrige Seiten rund 250–270 statt 295–313 KB, keine Seite mehr über 400 KB), ungenutzte Regeln sind entfernt. Die Prüfung im Build schlägt jetzt bei derselben Grenze an wie die Abnahme. Auf «Profil › Sicherheit» erscheint kein Hydration-Fehler mehr (Anzeige «Passkeys auf diesem Gerät» erst im Browser bestimmt), und die Startseite fragt den Einrichtungsstand nur noch einmal statt zweimal nacheinander ab.

### Sicherheit

- **Anmeldelink auf eigene Domain nach «Überall abmelden».** Seit der Regel «nach dem Beenden der Sitzungen neu ausgestellte Links bleiben gültig» wurde die Ausstellungszeit eines Links aus der Restlaufzeit geschätzt; lag das Beenden nur Millisekunden nach dem Ausstellen, konnte die Schätzung danach liegen und der alte Link blieb einlösbar. Die Schätzung hat jetzt eine Reserve von einer Sekunde.

- **Sitzungen ans Gerät gebunden (Chrome und kompatible Browser).** Nach der Anmeldung bindet der Browser die Sitzung an einen Schlüssel, der das Gerät nicht verlässt (Device Bound Session Credentials, W3C-Entwurf), und erneuert alle paar Minuten ein kurzlebiges Cookie mit einem signierten Nachweis – ohne Zutun der Person. Ein kopiertes Sitzungs-Cookie allein genügt damit nicht mehr, sobald der Betrieb die Bindung erzwingt. Schalter `AUTH_DBSC` (`off` | `monitor` | `enforce`), Standard in 1.14 ist `monitor`: binden und messen, niemand wird abgemeldet. `/admin/system` zeigt Modus und Messung (gebundene Sitzungen, Erneuerungen, gescheiterte Nachweise, «wäre abgewiesen») und warnt, wenn die Bindung ausgeschaltet ist. Im Modus `enforce` endet eine gebundene Sitzung ohne gültigen Nachweis; die Anmeldeseite erklärt kurz, warum. Live-Verbindungen (gemeinsame Bearbeitung im Protokoll-Editor) prüfen das Kurzzeit-Cookie beim Aufbau: im Modus `enforce` wird der Aufbau ohne gültiges Cookie abgewiesen (die Sitzung bleibt, der Editor verbindet neu), im Modus `monitor` zählt er als «wäre abgewiesen»; eine bereits offene Verbindung prüft danach nur noch die Sitzung selbst. Die Erneuerung läuft auch während einer Wartung weiter. Andere Browser und die Plattform-Administration sind nicht gebunden; eigene Domains von Organisationen binden ihre Sitzung jeweils separat. Security-Register TM-17, RUNBOOK Abschnitt 45.

- **Sicherheitsprotokolle in einer Hash-Kette versiegelt.** Audit-Log, Anmeldeereignisse und Zeitleisten der Sicherheitsvorfälle werden alle 5 Minuten abschnittsweise versiegelt (Job `log_chain_seal`): je Abschnitt ein Digest über die Zeilen-Hashes, verkettet mit dem vorherigen Siegel. Der Job `log_chain_verify` prüft neue Abschnitte laufend und wöchentlich die ganze Kette – in Stapeln mit gemerktem Fortschritt, damit die volle Prüfung auch bei grossen Protokollen durchläuft («voll geprüft» gilt erst am Kopf der Kette; fortlaufende Prüfung und Anker laufen auch, wenn die volle Prüfung scheitert). Stimmt eine Zeile nicht mehr zu ihrem Siegel, weil jemand sie direkt in der Datenbank geändert oder gelöscht hat, löst das einen kritischen Vorfall, den Status «rot» in `/admin/system` und eine sofortige Meldung an alle Plattform-Owner aus. Den Kopf-Hash jeder Kette schreibt hocX in jedes Backup-Manifest (Abgleich bei der Integritätsprüfung) und schickt ihn täglich per Mail/ntfy an die Owner; `admin_cli log-chain` zeigt ihn zum Abgleich. Personenbezug bleibt löschbar: Vergessen und gelöschte Konten leeren die Felder, die Kette bleibt über gespeicherte Commitments gültig, ohne die Person wieder zuordenbar zu machen. Das Audit-Log im Adminportal zeigt «versiegelt bis …». Grenzen: wer die Datenbank mit Eigentümerrechten übernimmt, kann die Siegel neu berechnen – das zeigt erst der Abgleich mit dem Anker in Backup-Manifest bzw. Anker-Mail; ein übernommenes Backend kann weiterhin falsche Einträge anfügen, die letzten Minuten sind bis zur nächsten Versiegelung ungeschützt, eine laufende Offsite-Kopie der Protokolle fehlt. Nebenbei: `audit_log_forget_actors` nimmt wie die Variante für Anmeldeereignisse nur noch gelöschte Konten an. Security-Register TM-06, RUNBOOK Abschnitt 47.

- **Bilder und Word-/PDF-Import in einem eigenen, abgeschotteten Dienst.** Hochgeladene Bilder und Dateien für den Word-/PDF-Import öffnet nur noch der neue Dienst `parser-worker` – ohne Netzwerk, ohne Datenbank und ohne Zugangsdaten. Jede einzelne Verarbeitung läuft dort zusätzlich in einem eigenen Kindprozess mit Zeit- und Speichergrenze, Landlock (kein Zugriff auf Secrets und Speicherpfade, kein TCP) und seccomp-Filter (keine Sockets, keine Programmstarts); ein Kindprozess wird nach höchstens 50 Aufträgen oder nach einem Fehler ersetzt. Betroffen sind Vorschaubilder, Ansichtsstufe der Galerie, Ähnlichkeits- und Qualitätswerte, EXIF-Metadaten, HEIC-Umwandlung, Entfernen von Metadaten beim Teilen, Profilbilder und Logos, Bilder im Document Studio, Bilder für den Claude-Connector, der Word-/PDF-Import sowie die Gesichtsanalyse (der Foto-Worker bekommt nur noch rohe Pixel). Öffentliche Abgabebox-Uploads gehen ebenfalls über den Dienst. Der Prozess-Pool des Word-Imports im Backend (`isolated_parse.py`) entfällt. Ist der Dienst nicht erreichbar, werden Uploads trotzdem gespeichert (ohne Vorschau, mit kurzem Hinweis; HEIC dann unverändert als HEIC); Freigaben und ZIP-Downloads, die Metadaten durch Neukodieren entfernen müssen, scheitern dann sichtbar mit «bitte erneut versuchen» statt Fotos still auszulassen; `thumbnail_backfill`, der Qualitäts- und der Metadaten-Backfill holen das Fehlende nach. `/admin/system` meldet einen nicht erreichbaren Dienst kritisch (ntfy) und eine unvollständige Sandbox als Warnung. Die CI verhindert neue Dekodierstellen ausserhalb des Dienstes (`scripts/check-parser-boundary.py`). Grenzen: Dokumente der Dateiablage (PDF, Office-Formate) öffnet für Vorschau und Volltext weiterhin der `document-worker` – ohne Internetzugang und mit Sandbox, aber mit Zugang zur Datenbank; Tabellen-Importe liest das Backend in einem eigenen Prozess. Security-Register C-06 (teilweise).

- **Datenauskunft.** Die Personen-Auskunft berücksichtigt Leserechte und schützt Daten Dritter.

- **Pendenzen in Protokollblöcken folgen der Sichtbarkeitsregel.** «Pro Pendenz»-Blöcke zeigen und ändern eine verknüpfte Pendenz nur noch, wenn die Person sie sehen darf, und schreiben über dieselben Regeln wie die Pendenz selbst. Buchungen von Pendenzen-Bussen nennen die Aufgabe nicht mehr; ältere Buchungstexte zeigen sie nur, wenn die Pendenz sichtbar ist.

- **Ohne Organisation keine Daten.** Die Datenbank liefert einer Abfrage, die keiner Organisation zugeordnet ist, keine Daten mehr und lässt dort kein Schreiben zu (bisher galt eine solche Abfrage als unbeschränkt). Organisationsübergreifend arbeiten nur noch ausdrücklich dafür vorgesehene Wege – Anmeldung, Plattform-Verwaltung, Hintergrunddienste – und nur über die Hauptanwendung bzw. den Claude-Connector; Foto-Analyse und Abgabebox haben eigene, enge Regeln. Öffentliche Links (Freigaben, Kalender-Abos, CalDAV, persönliche Abgabe-Links) sehen nach der Prüfung des Links nur noch die Daten ihrer Organisation. Die Anmeldung liest Konto, Sitzung und Rollen bereits innerhalb der eigenen Organisation. Stammdaten einer Organisation (z. B. Vertragsangaben) sieht eine andere Organisation nur noch bei einer Album-Freigabe oder Vertrauensbeziehung; für Einladungen genügen Name und Logo. Jede Umschaltung des Datenbankschutzes wird protokolliert und auf der Systemseite als Warnung angezeigt (Security-Audit A-03).

- **Live-Bearbeitung nur über eigene Adressen.** Die Verbindung für die gemeinsame Bearbeitung von Protokollen wird nur noch über die Hauptadresse von hocX oder die eigenen, bestätigten Domains der Organisation aufgebaut.

- **Virenscanner-Status ohne Versionsangabe.** Die Abgabe-Ansicht erfährt vom Virenscanner nur noch, ob er erreichbar ist. Technische Versionsangaben sieht nur noch die Plattform-Administration.

## [1.13.1] - 2026-12-05

Patch-Version 1.13.1: Einrichtungs-Assistent auf mittleren und schmalen Bildschirmen, eigenes Favicon
der Abgabebox, Website-Startseite für Geschäftskunden, überarbeitete Seite «hocX Nonprofit»,
gesperrte Felder ohne Eingabefeld-Optik und Funde aus dem Fehlerprotokoll (Übersicht, Upload-Abbruch,
RLS-Kontext, Feiertags-Optionen).
Migration 0790 korrigiert (Deploy-Abbruch bei vorhandenen Tabellenblöcken).

### Geändert

- **Website für Geschäftskunden.** Die Startseite richtet sich zuerst an KMU, Geschäftsleitungen und
  Verbände; Preise, Limits, Abrechnung und Abo-Berechtigungen kommen unverändert aus dem Preiskatalog:
  - Hero mit Einordnung «Schweizer Software für Sitzungsmanagement und Zusammenarbeit», neuem Lead und
    «Demo vereinbaren» (nur mit `WEBSITE_CONTACT_EMAIL`, sonst «Produkt ansehen»); der Versionshinweis
    steht nur noch unter Neuigkeiten, der Konflikthinweis nicht mehr im Hero.
  - Durchgehend fiktive KMU-Beispiele (Geschäftsleitungssitzung, Kundenportal, Lieferantenofferten,
    Projektkonto), gekennzeichnet als «Beispiel mit fiktiven Daten». Keine Aussage mehr, hocX ersetze
    andere Werkzeuge; die Kasse ist ausdrücklich keine Buchhaltung.
  - Zielgruppen in der Reihenfolge Unternehmen & KMU, Geschäftsleitungen & Vorstände, Verbände &
    Stiftungen, gemeinnützige und nicht gewinnorientierte Organisationen (mit Link auf hocX Nonprofit),
    dazu ein Abschnitt «hocX Nonprofit» vor der Sicherheit. Der Hinweis unter den Preisen heisst jetzt
    «Zu den Nonprofit-Abos» und führt direkt zu den Abos auf der Nonprofit-Seite.
  - Sicherheit mit «Rollen und Zugriffsrechte» statt Kinderfotos; «kein KI-Training durch hocX» klar
    getrennt von der Claude-Verbindung. Link zur Sicherheitsseite bleibt in Abschnitt und Fusszeile.
  - «Beliebteste Wahl» entfällt bei Preiskarten und im Vergleich; unter den Preisen steht, dass der
    Testzugang persönlich eingerichtet wird, die Anfrage-Mail ist vorausgefüllt. Kostenlose Abos heissen
    «Kostenlos» mit «Kostenlos starten».
  - Fragen nach Kaufrelevanz, neu «neben Microsoft 365», «Wer sieht was» und
    «Auftragsbearbeitungsvertrag»; der Testablauf steht wörtlich aus den Nutzungsbedingungen.
  - Seitentitel und Beschreibung für KMU, Open-Graph-Vorschau, neue Fusszeilen-Tagline, kleines
    Schweizerkreuz (Quadrat, ohne Wappenschild) im Hero und mit «Aus der Schweiz» in der Fusszeile.
  - Vier Abos am Desktop in einer Reihe, auf Tablets 2 × 2, auf dem Handy untereinander; Kopfzeile
    bleibt einzeilig; Funktionsvergleich auf dem Handy mit schmaler fester Funktionsspalte;
    Produkt-Tour ohne kleine senkrechte Scrollleiste neben den Reitern.
- **Seite «hocX Nonprofit»** in der Gestaltung der neuen Website: Tätigkeitsbereiche mit eigenen
  Symbolen, Abschnitt für Jugendorganisationen (Jubla, Pfadi, Cevi, Jungscharen) mit überarbeiteten
  Texten. Funktionen, die in keinem Nonprofit-Abo des Katalogs buchbar sind, entfallen; Bussen und das
  Teilen von Alben werden nur beschrieben, soweit buchbar, Zusatzfunktionen als «Als Zusatz buchbar».
  Inhalt wie in 1.13.0: Nonprofit-Abos mit Preisen aus dem Katalog, Antrag in den Einstellungen unter
  Abo & Nutzung › Nonprofit, Umstellung nach der Zusage durch hocX, Bestätigung alle zwei Jahre.
- **Abgabebox mit eigenem Favicon:** hX mit einem Abzeichen «Pfeil nach oben» unten rechts, damit sich
  die Abgabe im Browser-Tab und in Lesezeichen von hocX unterscheidet. Die 16-px-Stufe ist von Hand
  gezeichnet. Quelle: `design/icons/`.

### Behoben

- **Update auf 1.13 brach bei vorhandenen Tabellenblöcken ab (Migration 0790).** Lagen in nicht
  abgeschlossenen Protokollen Tabellenblöcke mit verknüpfter Liste, scheiterte `alembic upgrade head`
  mit «cannot ALTER TABLE "protocol_element_block" because it has pending trigger events»: die
  Migration änderte die Blöcke und schaltete danach in derselben Transaktion den Änderungszähler
  wieder ein, während der zurückgestellte Revisions-Trigger (0283) noch ausstand. 0790 führt die
  ausstehenden Trigger-Ereignisse jetzt vor jedem Ein-/Ausschalten aus (`SET CONSTRAINTS … IMMEDIATE`,
  danach wieder zurückgestellt), im Upgrade wie im Downgrade. 1.13.0/1.13.1 waren noch nirgends
  produktiv, die Migration ist darum direkt korrigiert. Neuer Test
  `tests/test_migration_1_13_chain.py` fährt die Kette 0702 → head wie beim Deploy in einer
  Transaktion mit Daten, zurück bis 0702 und wieder hoch.
- **Einrichtungs-Assistent auf mittleren und schmalen Bildschirmen:** Im Schritt «Organisation» ragten
  Name, Sprache und Organisations-ID zwischen etwa 900 und 1200 px Fensterbreite über den Rand der
  Karte «Stammdaten». Die Vorschau steht jetzt unter dem Inhalt, sobald die Schritt-Karte schmaler als
  720 px ist, und das Profilformular stellt das Bild über die Felder, wenn seine Karte schmaler als
  560 px ist (Container-Abfragen statt Fensterbreite). Die Fusszeile setzt den Hinweis dann auf eine
  eigene Zeile, «Zurück» links, die Aktionen rechts.
- Auf dem Handy schob die Rollen-Tabelle des Assistenten die Seite seitlich hinaus; jede Rolle steht
  jetzt als eigener Block. Lange Organisationsnamen in der Briefkopf-Vorschau werden gekürzt.
  Bei 390 und 320 px stehen Logo-Knöpfe und Hinweis neben dem Profilbild, und die Schriftprobe im
  Erscheinungsbild drückt die Feldspalte nicht mehr über den Kartenrand.
- **Gesperrte Felder sind nicht mehr anklickbar.** Felder, die eine verbundene Mitgliederdatenbank
  (MiData, jubla.db, cevi.db) führt, die Login-Adresse und den Austritt ohne «Benutzer & Rollen
  verwalten» sowie den verifizierten Namen der Organisation zeigt hocX jetzt als gesperrten Wert
  mit Schloss statt als schreibgeschütztes Eingabefeld: kein Fokusrahmen, kein Text-Cursor, per
  Tab übersprungen; der Wert bleibt lesbar und kopierbar. Screenreader lesen Feldname, Wert,
  «gesperrt» und den Grund. Gilt für die Personenseite, die mobile Personenbearbeitung, die mobile
  Benutzerverwaltung und das Organisationsprofil (neuer Baustein `LockedField`, DESIGN.md).
- **Übersicht hing bzw. antwortete mit 500 («This transaction is closed»):** Das Widget «Nächste Sitzung» führte veraltete Anwesenheitslisten nach und committete dabei mitten in seinem Savepoint - das schloss die Transaktion der ganzen Anfrage. Jedes Widget (und Layout/Einrichtungsstand) läuft jetzt isoliert (`run_in_savepoint` in `app/core/db.py`): ein Commit im Fach-Code wird dort zum Flush, Rollback/Close gelten als Fehler nur dieses Widgets, und nach einem verlorenen Savepoint beginnt die Anfrage-Transaktion samt Zeitlimit neu. Die Übersicht antwortet nie mehr als Ganzes mit 500.
- **Abgebrochene Uploads im Fehlerprotokoll:** Bricht der Browser eine Anfrage mitten im Body ab (Netz weg, Fenster zu), antwortet das Backend mit 499 statt 500 und schreibt keinen Eintrag ins Fehlerprotokoll (alle Upload-/Body-Routen, auch FastAPIs «error parsing the body»). Teil-Dateien werden gelöscht; ein abgebrochener Galerie-Upload schliesst seinen Vorgang im Upload-Verlauf sofort («abgebrochen», wenn nichts gespeichert wurde) statt erst nach 24 h. Der Browser sendet die Vorgangs-ID dafür vor den Dateien.
- **Abfragen ohne Mandantenkontext (Messphase M15):** Der Statusendpunkt für die externe Überwachung (`/api/system-status/summary`, Bedrohungserkennung über die Anmeldeereignisse) und CalDAV-Anmeldungen laufen ausdrücklich im Systemkontext, der OAuth-Rücksprung des Datei-Imports im Mandanten des Vorgangs - sie bleiben mit «kein Kontext = keine Zeilen» funktionsfähig und werden nicht mehr gezählt.
- **Feiertage & Schulferien: Auswahllisten bei langsamer API:** Länder/Regionen/Schulgruppen laden mit kurzen Zeitlimits, werden bei einem Netz-/Serverfehler einmal wiederholt und fallen danach auf den zuletzt geladenen Stand (bis 7 Tage) zurück. Scheitert es trotzdem, zeigt der Dialog eine verständliche Meldung mit «Erneut laden».

## [1.13.0] - 2026-12-05

Feature-Version 1.13.0: hocX Nonprofit (Antrag, Prüfung, Bestätigung alle 2 Jahre, Website-Seite),
Erscheinungsbild der Organisation in Katalogvorlagen mit Farbwahl aus dem Logo und zehn weiteren
Schriften, neuer Listen-Dialog mit «Tabelle | Zuordnung», Übersichts-Widgets im neuen Design,
Passkey-Pflicht je Rolle und Faktor-Bestätigung im Vorgang, Organisation löschen mit Frist.

### Wichtig beim Update

- **Migrationen** laufen automatisch, in dieser Reihenfolge ab 1.12.2 (`0702_session_location`):
  `0720_nonprofit` → `0721_nonprofit_lifecycle` → `0722_nonprofit_renewal` →
  `0790_list_block_display` → `0800_passkey_policy` → `0801_email_change_hold` → `0802_factor_veto` →
  `0810_tenant_deletion_pending` → `0841_brand_name_follows_tenant` → `0850_font_license_confirm`.
  - `0720`: Spalte `plan.nonprofit_only` (Bestand `false`), Zulassungsspalten an `tenant` und Tabelle
    `nonprofit_application` (mit RLS). Bestehende Pläne, Abos und Mandanten bleiben unverändert.
  - `0721`: Gültigkeit der Zulassung (`tenant.nonprofit_expires_at`, Bestand = Genehmigung + 24
    Monate), Erinnerung/Ablaufmeldung, «nur lesen» nach Entzug, Entzugsgrund und Tabelle
    `nonprofit_confirmation` (mit RLS). Bestehende Zulassungen ohne Verifizierung werden entzogen
    (Grund «Verifizierung entzogen»).
  - `0722`: `nonprofit_confirmation.renewal_requested` (Bestätigung nach Ablauf = Antrag).
  - `0790`: setzt bei bestehenden Tabellenblöcken mit Liste (Bausteine, Vorlagen, offene Protokolle)
    die Darstellung: Zuordnung, wenn die Liste eine Personen-Spalte hat, sonst Tabelle.
    Abgeschlossene Protokolle und historische Listenstände bleiben unverändert.
  - `0800`–`0810`: Passkey-Pflicht je Organisation/Rolle, Haltefrist für neue Login-Adressen,
    «Das war ich nicht» für Faktoren, Vormerkung zur Löschung.
  - `0841`: `document_brand.name_follows_tenant`; Standard-Erscheinungsbilder, deren Name dem
    aktuellen oder einem früheren Organisationsnamen entspricht, folgen ab jetzt dem Namen.
  - `0850`: `document_asset.license_confirmed_at/_by` für hochgeladene Schriften.
- **Neues Secret `CLIENT_IP_SIGNING_SECRET`** (nur backend und frontend): `scripts/deploy.sh` erzeugt es
  beim Update automatisch, nichts zu tun. Optional `CLIENT_IP_SIGNER_HOSTS` (Standard `frontend`), nur
  bei abweichendem Dienstnamen setzen (RUNBOOK 38).
- **Neue Jobs:** `nonprofit_lifecycle` (Backend, täglich, Lock 202600721), `email_change_apply`
  (Backend, alle 5 min, Lock 202600801) und `tenant_deletion_purge` (job-worker, stündlich, Lock
  202600810). Alle unter `/admin/jobs`.
- **Image:** Das Backend-Image wird um rund 11 MB grösser (zehn zusätzliche Schriften); neue
  Python-Abhängigkeit `brotli` (WOFF2-Schriften), im Image enthalten.
- **Logo der Organisation in Dokumenten:** Hat ein Erscheinungsbild kein eigenes Dokument-Logo,
  zeigen Dokumente ab jetzt das Logo der Organisation (auch auf dunklen Flächen und als Signet,
  solange keine Variante gesetzt ist). Bestehende Exporte ohne Dokument-Logo erscheinen beim
  nächsten Export also mit dem Organisationslogo; früher erzeugte PDFs bleiben unverändert.
- **Neue Mails:** Nonprofit-Erinnerung 30 Tage vor Ablauf und «nur lesen» nach Entzug an die
  Organisations-Admins, Meldungen an die Plattform-Owner (nur lesen, abgelaufen); «Das war ich nicht»
  an die bisherige Adresse bei einer Änderung der Login-E-Mail und beim Hinzufügen eines weiteren
  Faktors. Versand über die bestehende Mail-Konfiguration.
- **Verhalten ändert sich:** Faktor hinzufügen/entfernen, Login-Adresse ändern, Organisations-Export, neue
  Claude-Verbindung und Passwort ändern (mit Faktor) fragen jetzt **jedes Mal** nach dem zweiten Faktor -
  auch direkt nach der Anmeldung. Skripte, die diese Routen aufrufen, müssen die Bestätigung im Vorgang
  mitmachen (RUNBOOK 42).
- **Konten ohne zweiten Faktor:** eine neue Login-Adresse gilt erst 24 h nach dem Antrag
  (`AUTH_EMAIL_CHANGE_HOLD_HOURS`); nach «Passwort vergessen» sind sensible Aktionen 48 h gesperrt
  (`AUTH_RESET_COOLDOWN_HOURS`, `0` = aus).
- **Organisation löschen** im Adminportal merkt nur noch vor (7 Tage, `TENANT_DELETION_GRACE_DAYS`); die
  Organisation erscheint als «Zur Löschung vorgemerkt». Sofort löschen nur noch über die Server-Konsole mit
  `--immediately` (RUNBOOK 39.1).
- **Betreiber (Nonprofit):** Nonprofit-Pläne im Admin-Panel unter Preise anlegen bzw. kennzeichnen («Nur
  für zugelassene Nonprofit-Organisationen»), sonst bleibt die Website-Seite `/nonprofit` ohne Abos
  (RUNBOOK «hocX Nonprofit prüfen»).

### Neu

- **hocX Nonprofit**: Organisationen beantragen den Nonprofit-Status unter Einstellungen › Abo &
  Nutzung › Nonprofit (Zweck, Beitrag zur Gesellschaft, Kontaktperson, optional Nachweis; höchstens
  ein offener Antrag, Status und Ablehnungsgrund sichtbar). Plattform-Admins prüfen im Admin-Panel
  unter Mandanten › Nonprofit: Genehmigen setzt Zulassung und Verifizierung der Organisation in
  einem Schritt (bestehende Verifizierung bleibt) und bucht kein Abo; Ablehnen mit Begründung;
  Zulassung entziehen. Alles im Audit-Log.
- **Nonprofit-Kennzeichnung im Preiskatalog** (`nonprofit_only`, Admin-Panel und JSON-Import/
  -Export, ältere Dateien bleiben gültig): gekennzeichnete Pläne sind nur mit Zulassung und gültiger
  Verifizierung buchbar – serverseitig geprüft bei Einzelwechsel, Sammelaktion und «Neuer Mandant»;
  ein Mandanten-Import übernimmt einen solchen Plan nicht.
- **Entzug** von Zulassung oder Verifizierung bei laufendem Nonprofit-Abo: das Abo läuft bis zum Ende
  der abgerechneten Periode und wird nicht verlängert (keine neue Forderung), das Admin-Panel meldet
  den Mandanten zum Umbuchen (Status, Umbuchen-Liste, Übersicht). Keine automatische Umbuchung,
  keine Datenlöschung.
- **Entzug der Verifizierung entzieht die Nonprofit-Zulassung** in derselben Transaktion (Audit
  `admin.nonprofit_revoked`, Grund «Verifizierung entzogen»); eine erneute Verifizierung stellt sie
  nicht wieder her, es braucht einen neuen Antrag.
- **Nur lesen nach Entzug**: Ist nach einem Entzug die bezahlte Periode vorbei und kein anderes Abo
  gebucht, setzt der tägliche Job `nonprofit_lifecycle` die Funktionen des Nonprofit-Plans auf «nur
  lesen» (Daten bleiben, Dienste wie Domains unverändert), bis ein neues Abo gebucht ist; Meldung an
  die Organisations-Admins (App + Mail) und an die Plattform-Owner (Mail, Glocke im Admin-Panel).
- **Bestätigung alle 2 Jahre**: Die Zulassung gilt 24 Monate ab Genehmigung bzw. letzter Bestätigung.
  30 Tage vorher werden die Organisations-Admins erinnert (App + Mail) und bestätigen im Reiter
  «Nonprofit» kurz ihre (vorbelegten) Angaben; jederzeit auch als «Angaben aktualisieren». Vor Ablauf
  verlängert die Bestätigung sofort und geht im Admin-Panel unter Nonprofit › Zur Kenntnis ein. Nach
  Ablauf wird sie zum **Antrag auf Verlängerung**, den der Plattform-Admin prüft (Verlängern oder
  Entziehen). Ohne Bestätigung wird nichts gesperrt: die Plattform-Owner werden informiert und
  verlängern oder entziehen.
- **Buchen bleibt beim Betreiber**: Texte in App und Website sagen nun durchgehend, dass sich hocX
  nach der Zusage meldet und das Nonprofit-Abo nach Absprache umstellt.
- **Website-Seite `/nonprofit`** (Design «hocX Nonprofit Seite»): Kriterien, Ablauf, Nonprofit-Abos
  getrennt von den kommerziellen mit Preisen, Intervallen, Benutzern, Speicher und Modulen live aus
  dem Preiskatalog, Einsatzbeispiele, Jugendorganisationen, Datenschutz und Fragen, in allen
  Sprachen. Die Startseite zeigt nur noch die kommerziellen Abos und verweist unter den Preisen und
  in der Fusszeile auf hocX Nonprofit.
- **Farbwahl mit Pipette und Farben aus dem Logo:** Der Farbwähler (Einrichtung › Erscheinungsbild,
  Brand Studio, Document Studio) schlägt unter «Aus eurem Logo» die 3–6 wichtigsten Farben des Logos
  vor (im Browser berechnet, kein Bild geht an den Server); im Assistenten stehen sie zusätzlich als
  Chips neben den Vorgaben. Mit der Pipette lässt sich eine Farbe vom Bildschirm aufnehmen
  (Chrome/Edge); in allen Browsern kann man ins Logo klicken (oder per Pfeiltasten zielen). Zu helle
  Hauptfarben (weniger als 3:1 Kontrast zu Weiss) sind gekennzeichnet, mit abgedunkelter Variante.
- **Katalogvorlagen im Erscheinungsbild der Organisation:** Vorschaubilder und Vorschau im
  Katalog (Designs Alpin bis Atlas für alle Dokumenttypen) zeigen schon euer Logo, eure Farben,
  Schriften, euren Namen, die A4-Fusszeile und das Briefpapier statt der Beispielfirma; Übernehmen
  legt die Vorlage im Standard-Erscheinungsbild (oder dem gewählten Profil) an. Das Beispiel-CD
  eines Designs gibt es nur noch auf Wunsch.
- **Erweitertes Erscheinungsbild (Einrichtung und Brand Studio):** Logos für helle und dunkle
  Flächen plus quadratisches Signet (Vorlagen wählen automatisch), Titel- und Textschrift aus den
  mitgelieferten Schriften oder als eigene Datei (WOFF2/WOFF/TTF/OTF mit Lizenzbestätigung),
  A4-Fusszeile mit Adresse, Telefon, E-Mail, Website, IBAN, UID und freiem Text (je Feld ein/aus)
  sowie Briefpapier als PDF oder Bild für Seite 1 und Folgeseiten mit eigenem Satzspiegel. Die
  Einrichtung zeigt dazu ein echtes Katalogdokument im eigenen Erscheinungsbild.
- **Logo der Organisation entfernen** (Einrichtung › Organisation, Einstellungen).
- **Zehn weitere mitgelieferte Schriften** für Titel und Text: Source Sans 3, Source Serif 4, Lato,
  Merriweather, Montserrat, Open Sans, IBM Plex Sans, IBM Plex Serif, Roboto Slab und Work Sans
  (SIL OFL 1.1 bzw. Apache 2.0, unverändert bei hocX gespeichert, kein CDN; Lizenzen und
  Prüfsummen in `backend/app/documents/fonts/README.md`, Übersicht `THIRD_PARTY_NOTICES.md`).
  Die Auswahl in Einrichtung und Brand Studio zeigt eine Schriftprobe.
- **Listen: neuer Dialog «Liste bearbeiten».** Spalten mit Typ-Menü (Symbol und Kurzerklärung je
  Datentyp), «⋯»-Menü zum Verschieben und Entfernen (Tastatur: Alt+Pfeil im Titelfeld), Vorschau
  und Einstellungen («Aktiv», «Quelle der Gruppenstatistik») rechts. Die Rollen «Bezeichnung» und
  «Verantwortliche» stehen eingeklappt unter «Erweitert» mit Standard «Automatisch · <Spalte>».
  Ein Typwechsel zeigt «Werte werden geleert» mit «Rückgängig».
- **Tabellenblock mit Liste: Darstellung «Tabelle | Zuordnung».** Kleiner Umschalter im Block
  (nur bei Listen mit Personen-Spalte), Standard automatisch; Schalter «Offene hervorheben»
  (für neue Blöcke an); Spalten, Sortierung, Gruppierung und Filter eingeklappt unter «Weitere
  Anzeigeoptionen»; Live-Vorschau zeigt die gewählte Darstellung. Das PDF zeigt eine Zuordnung
  mit der Bezeichnung zuerst, den Verantwortlichen zuletzt und «Offen» bei leeren Einträgen.
- **Passkey-Pflicht je Organisation und Rolle:** Unter Zugriff › Sicherheit kann eine Organisation für alle
  Logins oder für gewählte Rollen einen Passkey verlangen. Betroffene Konten melden sich dann nur noch mit
  Passkey an und bestätigen nur noch damit; bestehende Konten ohne Passkey haben 3 Tage Zeit
  (`AUTH_PASSKEY_GRACE_DAYS`), Hinweis in der App und beim Login.
- **«Das war ich nicht»:** Die Mail an die bisherige Adresse bei einer Änderung der Login-E-Mail enthält
  einen Link, der die Änderung abbricht und alle Sitzungen des Kontos beendet.
- **«Das war ich nicht» für neue Faktoren:** Der Hinweis zu einem weiteren zweiten Faktor enthält einen Link,
  der genau diesen Faktor entfernt und alle Sitzungen beendet.
- **Organisation löschen mit Frist (Plattform-Admin):** Organisationen werden beim Löschen zunächst 7 Tage
  zur Löschung vorgemerkt (gesperrt, Daten bleiben erhalten) und erst danach vom Job `tenant_deletion_purge`
  endgültig gelöscht; jeder Owner kann die Löschung bis dahin abbrechen.
- **Mitglieder aus MiData/jubla.db/cevi.db: «Fehlen im letzten Abruf».** Die Seitenleiste einer Mitglieder-Verbindung
  listet Personen, die im letzten Abruf fehlten, mit «zuletzt gesehen am …» und wann der Austritt übernommen wird
  (bzw. «wartet auf Bestätigung»). «Jetzt abgleichen» meldet Fortschritt und Ergebnis (neu, geändert, ausgetreten,
  offen) direkt in der Seitenleiste.
- **Sicherheitsseite der Website (`/security`):** Wie hocX Konten, Organisationen und Daten schützt, mit
  Grenzen und Geplantem (nach Design f1a069b3fa61, alle Sprachen, Light/Dark). Jede Aussage steht mit
  Status (vorhanden, geplant, Betriebsangabe, Grenze) und Belegen (Code, Test, Handbuch, Register) in
  `website/content/security-claims.json`; `scripts/check-security-claims.py` prüft in CI, Pre-Commit und
  Release-Workflow, dass jeder Beleg existiert, «vorhanden» einen Code- oder Testbeleg hat und die Seite
  je Feature-Version neu geprüft wird, und erzeugt `frontend/lib/website/security-claims.generated.json`.
  Registerzahlen kommen aus `security-audit/REGISTER.md` (Übersicht wird mitgeprüft). Neu
  `/.well-known/security.txt` (RFC 9116) mit dem Meldeweg über GitHub «Private vulnerability reporting»;
  Fusszeile, Rechtstexte, Startseite und `SECURITY.md` verweisen auf die Seite. Register: neuer
  Abschnitt Bedrohungsmodell-Review (TM-01 bis TM-15), I-04 umgesetzt, H-08 (mehrere Backup-Ziele)
  geplant 1.14.

### Geändert

- Übersicht: Widgets «Meine Pendenzen» und «Termine & Fristen» nach neuem Design (6accd39c2348).
  Pendenzen gruppiert nach «Überfällig», «Nächste Wochen» und «Später» mit Quelle (Protokoll oder
  ohne Protokoll), Fälligkeit rechts («30.10. · seit 35 Tagen»), runder Haken und Hinweis
  «Erledigt … Rückgängig» im Widget statt Toast; Kopf mit Anzahl offen und überfälligen. Termine nach
  Kalenderwoche gruppiert mit Datumskachel (heute hervorgehoben), Kategorie mit Farbpunkt, Ferien &
  Feiertage als ruhige Info-Zeile, Abgabefristen mit Fortschritt («12 von 18») und Link zur Abgabe,
  dazu Fristen einzelner Abgabe-Elemente als eigene Zeile «Abgabe: … · <Element>» (Einzelabgaben
  und Termin-Abgaben; gleiche Sicht wie die Abgabenliste, ohne geschlossene Elemente und ohne
  Doppel zur Frist der Abgabe).
  Leere Zustände mit Symbol und Hinweis, Zeilenzahl je Grösse S/M/L/XL, Sprung zur Fachseite mit
  Pfeil-Symbol in allen Widgets. `GET /api/dashboard` liefert dafür bei «Termine & Fristen» Kategorie,
  Enddatum, Ferien-Kennzeichen und Abgabe-Fortschritt (gleiche Rechte wie
  `/api/submission-assignments/summaries`), bis zu 10 Termine und 8 Pendenzen.
- **Feiertage und Schulferien: klarere Standardwerte:** Eine neue Feiertagsquelle (Einstellungen ›
  Externe Quellen und Einrichtungs-Assistent, Schritt Termine) holt standardmässig nur die
  Feiertage; Schulferien sind aus und lassen sich zuschalten. Bestehende Quellen behalten ihre
  Auswahl. Der Hinweis «Für Schulferien braucht es mindestens einen Kanton» erscheint nur noch
  einmal, direkt am Schalter «Schulferien», und nur wenn dieser eingeschaltet ist. Die Auswahl
  heisst neu «Regionen für Feiertage» mit dem Hinweis, dass sie nur für diese Feiertagsquelle gilt
  (nicht zu verwechseln mit dem in 1.12 entfernten Kanton der Organisation). In der API ist
  `school` beim Anlegen ohne Angabe neu `false`.
- **Neue Vorlage aus dem Katalog:** Vorgewählt ist das Erscheinungsbild der Organisation (vorher
  das Beispiel-CD des Designs).
- **Uploads im Document Studio:** WOFF/WOFF2-Schriften werden im Render-Worker (Speicherlimit,
  Timeout) entpackt, Briefpapier-PDFs dort gerastert; gespeichert wird nur TTF/OTF bzw. PNG.
- **Standard-Erscheinungsbild folgt dem Organisationsnamen:** Das automatisch angelegte Profil heisst
  immer wie die Organisation, auch nach einer Umbenennung. Ein eigener Name im Brand Studio bleibt;
  «Wieder dem Namen der Organisation folgen» stellt es zurück.

### Behoben

- **Listen ohne Personen-Spalte** (z. B. Material) erschienen im Protokoll als
  «0 von n besetzt». Sie zeigen jetzt immer die Tabelle.

### Sicherheit

- **Phishing-resistenter Faktor erzwingbar (TM-01):** Mit Passkey-Pflicht ist der TOTP- und E-Mail-Code-Weg
  für betroffene Konten gesperrt (Login, Step-up, Bestätigung); Sitzungen, die nicht mit Passkey entstanden,
  enden. Domain-Bridge-Sitzungen übernehmen die Anmeldemethode der Eltern-Sitzung.
- **Bestätigung im Vorgang statt nur Zeitfenster (TM-02):** Persistenz-Aktionen verlangen eine
  Faktor-Bestätigung, die an genau diese Anfrage gebunden ist (Methode, Pfad, SHA-256 des Bodys, Konto,
  Sitzung, einmalig, 120 s; `X-Hocx-Confirm`). Eine eben per Phishing-Proxy erlangte Sitzung kann damit
  keinen eigenen Faktor, keine neue Login-Adresse, keinen Export und keine Claude-Verbindung anlegen, ohne
  den Faktor erneut abzufangen. Ebenso bestätigt wird das Abschwächen der MFA- bzw. Passkey-Pflicht; die
  eigene Login-Adresse lässt sich nur noch im Profil ändern, nicht über die Verwaltung.
- **Neuer Faktor mit Abkühlung (TM-14):** Fügt ein Konto mit bestehendem Faktor einen weiteren hinzu (auch
  Passkey-Einrichtung nach Ablauf der Passkey-Frist), kann es 24 h lang keine anderen Faktoren entfernen und
  keine Login-Adresse ändern, und der neue Faktor taugt so lange nicht als Bestätigung
  (`AUTH_NEW_FACTOR_COOLDOWN_HOURS`, 403 `factor_cooldown`, Hinweis im Profil). Der Veto-Link entfernt nie
  den letzten Faktor; eigene Faktoren lassen sich nicht über die Verwaltung entfernen. Claude-Verbindung erweitern bzw. erneut verbinden verlangt
  ebenfalls die Bestätigung im Vorgang.
- **Gekapertes Postfach (TM-03):** Haltefrist für neue Login-Adressen von Konten ohne Faktor (Job
  `email_change_apply`), «Das war ich nicht»-Link an die alte Adresse (Einmal-Token nur gehasht, im
  URL-Fragment, unter Zugangslinks registriert), Sperrfrist für sensible Aktionen nach «Passwort vergessen»
  ohne Faktor (403 `reset_cooldown`, Hinweis in der App); «Passwort vergessen» bricht eine offene
  Adressänderung ab.
- **Organisation löschen nicht mehr sofort endgültig (TM-05):** Während der Vormerkung sind Anmeldung,
  Sitzungen, Freigabelinks, Kalender-Abos, CalDAV, Claude-Verbindungen und die Abgabebox der Organisation
  gesperrt (auch persönliche Abgabe-Links; «Daten aufräumen» ist während der Vormerkung gesperrt).
  Vormerken, Abbruch und endgültige Löschung lösen den Admin-Alarm aus.
- **Login-Adresse eines anderen Kontos nur mit Bestätigung im Vorgang:** Ändert die Verwaltung die
  Login-Adresse eines anderen Kontos (Benutzer, Personen, Übernahme der Adresse aus der
  Mitgliederdatenbank), verlangt hocX wie beim eigenen Wechsel eine Bestätigung genau dieser Anfrage.
  Die bisherige Adresse erhält den Hinweis mit «Das war ich nicht», bei Konten ohne zweiten Faktor gilt
  die Haltefrist.
- **Abschwächen über Rollen ebenfalls bestätigt:** MFA-Pflicht einer Rolle abschalten, eine Rolle mit
  MFA- oder Passkey-Pflicht löschen oder einem Konto entziehen verlangt die Bestätigung im Vorgang wie
  das Abschwächen der Organisations-Pflicht. Unter Passkey-Pflicht bestätigt der erste Passkey eines
  Kontos auch während der 24-h-Abkühlung. Zur Löschung vorgemerkte Organisationen bekommen keine
  Nonprofit-Erinnerungen mehr und erscheinen nicht in der Kundenliste der Website. Ein Downgrade unter
  `0810` bricht ab, solange Löschvormerkungen offen sind.
- **Signierte Client-Adresse aus dem SSR (Security-Review M1):** Serverseitig gerenderte Seiten reichen die
  Client-Adresse HMAC-signiert an das Backend weiter. Sitzungsort-Überwachung und Ratelimits greifen damit
  auch beim ersten Seitenaufruf. Das Backend übernimmt die Adresse nur vom Dienst `frontend`, mit gültiger,
  höchstens 60 s alter Signatur für genau diese Anfrage; sonst gilt die bisherige Regel.

## [1.12.2] - 2026-12-04

Patch-Version 1.12.2: Fehlerbehebungen bei Abgaben und Anliegen sowie eine einheitliche Regel, wer
Inhalte nicht abgeschlossener Sitzungen sieht (Pendenzen, Statistik, nächste Sitzung, Claude-Zugriff).
Keine Migrationen.

### Wichtig beim Update

- **Mails zu Pendenzen aus Protokollen erst beim Abschluss:** Zuweisung, Erinnerungen, «Abgabe
  eingegangen» und Bussen-Mails zu Pendenzen aus einem Protokoll gehen für alle erst raus, wenn das
  Protokoll abgeschlossen ist (gesammelt je Person). Pendenzen ohne Protokoll wie bisher. Wiedereröffnen
  und erneutes Abschliessen erzeugt keine zweite Mail.
- **Sichtbarkeit:** Personen ohne «Entwürfe ansehen» sehen Pendenzen aus einem Protokoll erst nach dem
  Abschluss (auch eigene), die nächste Sitzung nur noch als Termin, und die Statistik zählt für sie nur
  abgeschlossene Protokolle. Wer mehr sehen soll, braucht das Recht «Entwürfe ansehen».

### Behoben

- **Abgaben: falscher Hinweis «Keinem aktiven Link zugeordnet».** Wer Abgaben ansehen oder prüfen, aber
  nicht verwalten darf, sah bei jeder offenen Abgabe «Zurzeit nicht in der Abgabebox · Keinem aktiven
  Link zugeordnet», obwohl die Abgabe erreichbar war. Ursache: Die Seite lädt die Abgabe-Links (mit Token)
  nur für die Verwaltung und berechnete den Zustand aus der leeren Liste. Jetzt liefert das Backend den
  Link-Zustand je Abgabe (`link_state`: gültig, abgelaufen, keiner) ohne Links oder Token offenzulegen;
  Desktop und Smartphone nutzen ihn. Aktionsknöpfe bleiben der Verwaltung vorbehalten.

- **Übersicht:** Automatisch erzeugte Sitzungs-Platzhalter ohne Protokoll erscheinen nicht mehr in den
  Widgets «Termine & Fristen» und «Anzahlen» (wie in der Terminliste und im Kalender-Abo).
- **Zyklen:** Die Zyklusliste einer Vorlage zeigt keine Jahre mehr, die nur aus Protokollen stammen, die
  man nicht lesen darf.
- **Übersicht blieb auf «Wird geladen …» hängen.** Scheiterte das Laden der Übersicht beim Seitenaufbau (Zeitlimit, Überlast, Rate-Limit, Serverfehler), lud der Browser nie nach. Jetzt lädt die Übersicht im Browser nach, wiederholt einmal automatisch und zeigt danach «Die Übersicht konnte nicht geladen werden» mit «Erneut laden» (Desktop und Smartphone).
- **Widget «Anwesenheit» blieb auf «Wird geladen …».** Scheiterte die Kennzahl (z. B. eigene Rolle mit «Personenbezogene Daten aller», aber ohne «Sitzungen ansehen», oder Zeitlimit), blieb das Widget stehen. Ohne Leserecht zeigt es nun den leeren Zustand, bei einem Fehler «Konnte nicht geladen werden» mit «Erneut laden».
- **Weitere Bereiche blieben nach einem Ladefehler auf «Wird geladen …»** (teils mit kurzem Fehler-Toast): Document Studio › Gestaltung und Komponenten, Profil › Benachrichtigungen und Geräte/Sitzungen, Aufgabenpakete › Vorschau, Externe Quellen › Personen und Entscheidungen (dort zusätzlich doppelt Fehlerbanner und Ladetext), Plattform-Admin › Fehlerprotokoll (Gruppen), Cashflow (Forderungen, Kosten) und Verifizierung im Mandanten-Dialog. Sie zeigen jetzt einen klaren Fehlertext mit «Erneut laden» (gemeinsamer Baustein `LoadState`).
- **Übersicht robuster:** ist das persönliche Layout nicht lesbar, gilt der Standard statt eines Fehlers der ganzen Übersicht; langsame und fehlerhafte Widgets werden mit Widget-Code protokolliert (ohne Daten).
- **Mitglieder aus MiData/jubla.db/cevi.db: Austritte werden wieder im nächsten Abgleich übernommen.** Wurde eine
  Rolle am Tag des letzten Abgleichs nach dem Lauf gelöscht, datiert die Mitgliederdatenbank das Ende auf gestern
  zurück; hocX fand dieses Datum nicht und übernahm den Austritt erst zwei Läufe später. hocX fragt jetzt auch den
  Vortag ab, zählt nur am Stichtag aktive Rollen und nie Austritt-/Ehemaligen-Rollen (auch nicht aus einer älteren
  Auswahl). «Verknüpfte Personen» nennt zusätzlich, wie viele davon ausgetreten sind; die Meldung nach «Jetzt
  abgleichen» sagt bei Mitglieder-Verbindungen «ausgetreten» statt «entfernt».
- **Anzeigen bei fehlenden Rechten** (Berechtigungs-Konsistenz, Klasse A): Wo Daten wegen eines fehlenden Rechts nicht geladen werden, zeigt hocX jetzt die nötigen Angaben in knapper Form oder einen ehrlichen Hinweis statt eines falschen Leerzustands.
  - Protokoll: Die Anwesenheit zeigt allen, die das Protokoll lesen dürfen, die Personen der Vorlage mit Namen (neu `GET /api/protocols/{id}/attendance-roster`, nur Namen, keine Kontaktdaten) statt «0 Teilnehmende»; Rollen mit «Sitzungen bearbeiten» ohne «Teilnehmende verwalten» können die Anwesenheit erfassen (A-1).
  - Saldo- und Buchungsblöcke sagen ohne «Kassenbuch ansehen», dass das Recht fehlt, statt «Kein Konto ausgewählt» (A-2); der Bussenblock sagt ohne «Personenbezogene Daten aller», dass Bussen nur mit diesem Recht sichtbar sind, statt «Keine Bussen» (A-3).
  - Listenblöcke zeigen Lesern ohne «Sitzungen bearbeiten» den festgehaltenen Listenstand statt leerer Formularzeilen; «Listeneintrag gelöscht» erscheint nur noch, wenn der Eintrag wirklich fehlt (A-4).
  - Termine: Eingetragene Personen erscheinen auch ohne «Mitglieder ansehen» mit Namen (neu `GET /api/events/people`); Personen auswählen bietet hocX nur mit diesem Recht an (A-5).
  - Abgaben: Verantwortliche erscheinen mit Namen statt «Unbekannter Teilnehmer», die Quelle mit Listen- bzw. Zyklusnamen (A-6, A-10).
  - Personenseite: Eine Einladung heisst ohne «Benutzer & Rollen verwalten» neutral «Eingeladen»; Login-Adresse, Aktiv und Austritt eines Kontos mit Login sind ohne dieses Recht schreibgeschützt mit Hinweis statt eines Fehlers beim Speichern, auch mobil (dort schickte das Speichern bisher immer E-Mail und Aktiv mit und scheiterte) (A-7, A-8).
  - «Meine Aufgaben», Pendenzen und das Widget «Meine Pendenzen» zeigen ohne «Sitzungen ansehen» die eigenen Pendenzen ohne Protokoll (auch aus Abgaben) mit dem Hinweis, dass Protokoll-Pendenzen das Recht brauchen, statt «Gut gemacht»; ohne «Entwürfe ansehen» erklären die Leerzustände, dass Pendenzen aus Protokollen nach dem Abschluss erscheinen (A-9).
  - Ablage: Ein Protokoll-PDF, das eine Person nicht öffnen darf (offenes Protokoll in einer anderen Sicht), zeigte «Verarbeitung fehlgeschlagen» und eine endlos ladende Vorschau. Jetzt steht «Nicht in deiner Ansicht» mit Hinweis; Liste und Detail liefern dafür keine Datei-Links und keinen Download-Knopf mehr, auch mobil.
  - Leere Auswahlen wegen fehlender Rechte: Pendenzen zuweisen, Listen und Personen im Abgabe-Formular, Vorlagen auf der Personenseite und der Bezug beim Hochladen zeigen einen Hinweis bzw. blenden die Kategorie aus. Mobil lädt die Personenbearbeitung ohne «Sitzungen ansehen» keine Vorlagen mehr (bisher Fehler-Toast und beim Speichern eine leere Vorlagenzuordnung) (A-11).
- **Hinweis «Anmeldung von einem neuen Gerät» bei jeder Anmeldung:** Kam das Gerätecookie (`__Host-hocx_device`)
  nicht zurück – Browser löscht Cookies beim Schliessen, zweites Konto im selben Browser überschreibt es –,
  galt jede Anmeldung als neues Gerät. Die Mail entfällt jetzt im vertrauten Umfeld: zweiter Faktor (schon
  eingerichtet), kein Risiko, und eine Anmeldung mit zweitem Faktor desselben Kontos aus demselben Netz
  (/24 bzw. /48), mit derselben Browserfamilie und aus demselben Land in den letzten 30 Tagen; nicht nach
  einer Sperre und nicht, wenn in dieser Zeit Sitzungen aus Sicherheitsgründen beendet oder Geräte vergessen
  wurden. Das Gerät wird weiter als neu gespeichert, Ereignis `login.success` und Alarmregeln bleiben
  unverändert (`details.new_device_notice = familiar_context`).

### Geändert

- **Abgeschlossene Protokolle vollständig für alle Leser** (bewusster Nutzerentscheid): Wer «Sitzungen
  ansehen» hat und ein abgeschlossenes Protokoll lesen darf, sieht es vollständig - auch Bussen- und
  Finanzblöcke (nur was die Blöcke zeigen: Buchungen nach Zeitraum des Blocks und Stand wie im Block,
  über `GET /api/protocols/{id}/finance-view`; Bussen über `/protocols/{id}/fines`) und das finale
  Protokoll-PDF in der Ablage (Detail, Download, Teilen). «PDF öffnen» liefert dasselbe finale PDF statt
  einer eingeschränkten Fassung; der Export-Dialog zeigt dafür keinen Hinweis mehr. Weiter an die eigenen
  Rechte gebunden bleiben: Kontaktdaten und Rollen von Mitgliedern, Bilder ohne Protokollbezug,
  mandantenweite Bausteine eigener Vorlagen (Mitgliederlisten, Finanzübersichten, Statistik), PDFs aus der
  Zeit vor dem Abschluss und persönliche PDFs anderer. Für nicht abgeschlossene Protokolle gilt weiter die
  Entwurfsregel. Eine Klassifizierung einzelner Dokumente folgt später als eigene Funktion.
- **«Meine Aufgaben» ohne «Sitzungen ansehen»:** `GET /api/todos/my` verlangt «Sitzungen ansehen» oder
  «Eigene Pendenzen erledigen»; ohne «Sitzungen ansehen» kommen nur eigene Pendenzen ohne Protokoll
  (auch aus Abgaben). Die Navigation bleibt sichtbar.
- **Warnung beim Zuweisen:** Wer eine Pendenz (aus einem Protokoll oder frei) oder die Verantwortung für
  ein Abgabe-Element einer Person gibt, die das mit ihren Rollen nicht sieht, bekommt im Dialog eine
  Warnung (Desktop und mobil, auch bei mehreren Personen) - bei Protokoll-Pendenzen ohne «Entwürfe
  ansehen» mit dem Hinweis, dass die Person sie erst nach dem Abschluss sieht. Mit Rollenverwaltung
  nennt sie das fehlende Recht und verlinkt Rollen und Person, sonst bittet sie, eine Person mit
  Rollenverwaltung zu informieren. Speichern bleibt erlaubt. Neu `POST /api/participants/assignment-visibility`
  (meetings.edit bzw. submissions.manage; je Person nur «sieht es / erst nach Abschluss», das fehlende
  Recht nur mit «Benutzer & Rollen verwalten»).

### Sicherheit

- **Pendenzen aus nicht abgeschlossenen Protokollen:** Ohne «Entwürfe ansehen» erst nach dem Abschluss
  sichtbar – auch eigene – in Pendenzenliste, «Meine Pendenzen», Einzelabruf, Kalender-Abo/CalDAV,
  Übersicht, Dokumenten (Pendenzen-Tabelle mit Hinweis) und offenen Pendenzen früherer Sitzungen.
  Eingeschränkte Lesende nur aus zugeordneten Protokollen. Pendenzen ohne Protokoll unverändert.
  Mails dazu erst beim Abschluss (siehe oben).
- **Nächste Sitzung:** Ohne «Entwürfe ansehen» liefern `next-session`/`upcoming-sessions` und das Widget
  nur Datum, Zeit und Ort aus dem Termin sowie die eigene An-/Abmeldung – kein Titel, keine Nummer, kein
  Status, keine Anwesenheit anderer.
- **Statistik:** Protokollzahl, Anwesenheit, Jahre, Bussen-Summen (weiterhin anonym) und Pendenzen zählen
  ohne «Entwürfe ansehen» nur abgeschlossene Protokolle, für eingeschränkte Lesende nur zugeordnete; der
  Zwischenspeicher trennt Konten mit unterschiedlicher Protokollsicht. Gilt auch für PDF-Kennzahlen.
- **Claude-Zugriff (Admin):** Die Benutzerliste zeigt Login-E-Mails nur mit «Zugänge verwalten» und sucht
  ohne dieses Recht nur nach Namen. Die Übersicht fremder Verbindungen zeigt Namen von Vorlagen, Alben und
  Abgaben nur mit eigenem Leserecht, sonst die Anzahl. Claude ordnet Fotos keinen Termin mehr über einen
  Protokoll-Entwurf zu.
- **Eigene Bussen:** Nummer, Datum und Link eines Protokolls erscheinen (Liste und Widget) nur, wenn man
  das Protokoll lesen darf; die Busse selbst bleibt sichtbar.
- **Anliegen nicht abgeschlossener Sitzungen für Personen ohne «Entwürfe ansehen».** Mit nur «Sitzungen
  ansehen» waren alle Anliegen sichtbar, auch offene, eingeplante und solche von noch nicht
  abgeschlossenen Protokollen. Jetzt gilt dieselbe Regel wie für Protokolle: nur Anliegen abgeschlossener
  Protokolle (Liste, Zähler, Reiter, Einzelzugriff, Anliegen je Protokoll). Der Reiter *Offen* entfällt
  für diese Personen, der Hinweistext ist angepasst. Eingeschränkte Lesende (Teilnehmer-Zuordnung) und
  Konten mit «Entwürfe ansehen» sehen unverändert dieselben Anliegen wie bisher.

## [1.12.1] - 2026-12-04

Patch-Version 1.12.1: Härtung der Mandantentrennung (RLS-Inventar aus dem Datenbankkatalog, RLS-Testmodus in
jeder PR, Messphase «Abfragen ohne Mandantenkontext»), Überwachung der Sitzungsnutzung gegen gestohlene
Cookies, statische Code-Analyse (Semgrep) und kleinere Fehlerbehebungen.

### Wichtig beim Update

- **Migrationen** (automatisch, eine Kette): `0680_mfa_reset_pending` → `0700_rls_inventory_gaps` →
  `0701_rls_unscoped_query` → `0702_session_location`.
- **Neu standardmässig aktiv:** Wird eine bestehende Sitzung plötzlich aus einem anderen Land (bzw. mit
  ASN-Datei: Netz) genutzt, verlangt hocX eine erneute Bestätigung (`AUTH_SESSION_LOCATION_CHECK=step_up`).
  Nur beobachten: `monitor`, aus: `off` (RUNBOOK 38). Optional ASN-Datei ablegen (`GEOIP_ASN_DB_PATH`).
- Messphase M15 läuft standardmässig (`RLS_UNSCOPED_MONITOR=true`); Auswertung im Systemstatus (RUNBOOK 37).
- **Admin-Alarm:** sensible Plattform-Aktionen melden ab sofort per Mail an alle anderen Owner und per ntfy
  (RUNBOOK 39); Mailversand und ntfy im Adminportal eingerichtet lassen.
- **Betrieb:** Mail-Domain hocx.ch absichern (RUNBOOK 40) und Hetzner-Konto härten (RUNBOOK 41).

### Sicherheit

- **RLS-Inventar aus dem Datenbankkatalog (A-05/A-06):** Ein neuer Test liest alle Tabellen aus `pg_catalog`
  und verlangt für jede: `tenant_id` mit RLS-Policy, eine nachweisbare Policy über die geschützte
  Elterntabelle oder einen begründeten Eintrag in `backend/rls_global_tables.json` (Plattform, globale
  Referenzdaten). Neue Tabellen ohne Schutz fallen damit sofort auf.
- **Gefundene Lücken geschlossen (Migration `0700_rls_inventory_gaps`):** `audit_log` und `tenant_charge`
  sind für eine Organisation nur noch mit eigenen Zeilen lesbar (Schreiben in Fehlerpfaden bleibt offen),
  `tenant_trust` zeigt nur Paare der eigenen Organisation, die Organisationszeile (`tenant`) ist nur noch
  für die eigene Organisation änderbar (Lesen bleibt für Album-Einladungen offen, begründet), das
  Archiv `document_studio_legacy_ref` ist für die Laufzeitrollen gesperrt.
- **RLS-Testmodus in jeder PR (A-08):** neuer CI-Job `backend-rls` prüft eine gezielte Teilmenge
  (Inventar, Mandantentrennung, Rechte, geteilte Alben/Links, Scoping einzelner Module) unter der
  Laufzeitrolle mit aktiver RLS; die ganze Suite läuft weiter wöchentlich.
- **Messphase «Abfragen ohne Mandantenkontext» (Vorbereitung A-03/M15):** Abfragen auf RLS-Tabellen ohne
  gebundenen Mandanten oder Systemkontext werden gezählt (Route-Vorlage bzw. Job, Code-Stelle, Tabellen;
  keine Werte), je Quelle einmal als Stichprobe ins Fehlerprotokoll geschrieben und im Systemstatus
  angezeigt - gesperrt wird nichts (Migration `0701`, RUNBOOK 37).
- **Sitzungsnutzung überwachen:** Wird eine Sitzung plötzlich aus einem anderen Land oder Netz (ASN)
  genutzt als bei Anmeldung bzw. letzter Bestätigung, verlangt hocX eine erneute Bestätigung (Passkey/TOTP,
  ohne Faktor Passwort) und meldet das Sicherheitsereignis `session.location_changed`; neue Alarmregel
  `session_location` (Warnung bzw. Vorfall je Konto). Kein Alarm bei IP-Wechsel im selben Netz
  (Mobilfunk). Einstellbar über `AUTH_SESSION_LOCATION_CHECK` / `AUTH_SESSION_LOCATION_COMPARE`
  (Migration `0702`, RUNBOOK 38).
- **Statische Code-Analyse (G-05):** Semgrep (Python, TypeScript/React, OWASP Top 10, gepinnte Version)
  läuft bei jedem Pull Request und auf `main`; Funde erscheinen in GitHub Code Scanning, ohne den PR zu
  blockieren. Offene CodeQL-Funde gesichtet: der Domain-Healthcheck verlangt beim TLS-Handshake ausdrücklich
  mindestens TLS 1.2, die E-Mail-Prüfung der Mail-Einstellungen (Plattform-Admin) und der i18n-Prüfer sind
  gegen langsame reguläre Ausdrücke (ReDoS) abgesichert.
- **Admin-Alarm bei sensiblen Plattform-Aktionen:** sofort und nicht abschaltbar - Mail an alle anderen Owner
  und ntfy mit Priorität kritisch, gegenseitiger Fallback, Versandfehler im Fehlerprotokoll (RUNBOOK 39): Organisation
  löschen, aufräumen, exportieren (gekennzeichnet bei Passwort-Hashes), klonen oder Import freigeben,
  Wiederherstellungen, Plattform-Admins anlegen oder Rolle, Aktivierung, Passwort und Passkeys ändern bzw. Sitzungen
  beenden, Passwort-/MFA-Reset sowie Änderung von Login-Adresse, Login oder Rolle eines Kontos, Export von
  Sicherheitsereignissen, Abruf des Notfallmappen-Skripts und Änderungen an Alarmkanal, Plattform-Mail, Sicherungen
  und Claude-Zugriff (auch über `admin_cli`).
- **GitHub-Workflows mit minimalen Rechten:** `build-test-images.yml` und `release.yml` geben auf
  Workflow-Ebene nur noch `contents: read`; Schreib- und OIDC-Rechte (`packages`, `id-token`, `deployments`)
  haben nur die Jobs, die Images pushen, signieren oder ausrollen.
- **Mail-Domain absichern (Betrieb):** RUNBOOK 40 beschreibt DKIM am richtigen Ort, DMARC stufenweise
  (`none` → `quarantine` → `reject`), MTA-STS (Policy-Datei `infra/mail/mta-sts.txt`), TLS-RPT und CAA mit
  Prüfschritten.
- **Hetzner-Konto-Härtung (Betrieb):** RUNBOOK 41 mit Checkliste (eigene Mail-Adresse, stärkster zweiter
  Faktor, Recovery-Codes offline, getrenntes Backup-Konto, keine API-Tokens auf dem Server, Object Lock und
  3-2-1 prüfen).
- **Meldeweg und Regeln für KI-Agenten:** Sicherheitslücken werden nur noch über GitHub «Private vulnerability
  reporting» gemeldet, keine öffentlichen Issues (`SECURITY.md`). Neue Regel `SECURITY-RULES.md` 7: KI-Agenten
  entwickeln und testen nur mit Testdaten, haben keinen Zugang zu Produktivdaten, Backups, Secrets oder Prod-Hosts;
  geteilte Betriebsinhalte dienen nur der Fehleranalyse und werden nicht übernommen.
- **Abhängigkeiten:** Prüfung nachgeholt (pip-audit für backend, abgabebox-backend, photo-analysis-worker,
  docs-site; npm audit für frontend und abgabebox-frontend): keine bekannten Schwachstellen. Die
  npm-audit-Ausnahme für picomatch (GHSA-fc5q-39xc-vjpf) ist entfernt, GitHub hat das Advisory
  zurückgezogen. Dependabot schlägt Actions- und Image-Updates erst nach 7 Tagen vor.

### Geändert

- Hinweis «Verwaltet über jubla.db/MiData/cevi.db» bei verknüpften Personen zurückhaltender: graue Zeile
  mit Schloss statt blauer Box, «In … öffnen» und «Verknüpfung aufheben» als Textlinks (auf dem
  Smartphone fingergross).

### Behoben

- Externe Quellen: Spalten der Abschnitte Mitglieder, Termine und Aktivitäten stehen bündig übereinander,
  lange Namen bekommen den Platz; bei schmalem Inhalt steht der letzte Abgleich unter dem Namen, auf dem
  Smartphone wird jede Verbindung zur Karte («Passwort eingeben» in eigener Zeile).
- Dialog «Entscheidungen»: ohne offene Punkte nicht mehr fest 760px hoch, mit Erklärung, was dort
  erscheint; «Neue Personen zuordnen» auf dem Smartphone als Karten statt abgeschnittener Knöpfe.
- Termine aus Anlässen einer weiteren Mitgliederdatenbank zeigten den Namen doppelt («Verwaltet über X (X)»);
  der Verbindungsname in Klammern erscheint nur noch, wenn er sich vom Namen der Datenbank unterscheidet
  (auch im Hinweis nach dem Aufheben der Verknüpfung).
- Export-Dialoge (Gesamtexport, Teil-Exporte, Sicherheits-Export, Passwort ändern): die Felder «Passwort» und
  «Passwort wiederholen» stehen nebeneinander auf einer Linie, der Hinweis zur Passwortlänge verschiebt das rechte
  Feld nicht mehr; auf dem Smartphone untereinander.
- E-Mail-Adressen mit leeren Domain-Teilen (`a@b..c`) werden in den Mail-Einstellungen abgelehnt.
- Datei-Import: Die Plattenreserve beim Hochladen von ZIP-Archiven ist für Test-Stacks einstellbar
  (`CLOUD_IMPORT_STAGING_MIN_FREE_RATIO`, Standard weiterhin 10 %); der E2E-Test des ZIP-Imports scheitert auf
  einer gut gefüllten Host-Platte nicht mehr mit «Zu wenig Speicher».
- E2E «Claude-Zugriff erweitern»: Bestätigungen per Authenticator-Code nutzen nur noch unverbrauchte
  30-s-Fenster - keine abgelehnten Codes mehr, die das Testkonto sperren (`mfa_locked`).

## [1.12.0] - 2026-12-03

Feature-Version 1.12.0: Übersicht mit Widgets (Startseite je nach Rechten und Abo, Schwerpunkte,
Schnellaktionen, persönliches Layout), Anlässe und Lager aus hitobito samt Datenhoheit der Mitgliederfelder,
Galerie-Upload im Hintergrund, schnellere Foto-Ansicht mit verkleinerten Ansichten, richtig abspielende
Live Photos, Ablage mit einheitlichen Knöpfen und neuem Aufnahmedatum-Dialog, aufgeteilte
Organisationseinstellungen (Profil, Termine, Finanzen) mit eigenen Symbolen je Menüpunkt, Vorfall-Popup in
der Konsole und der Abgleich mit dem Design System (grössere Fingerziele, Glocke, Einrichtung als Karte).

### Wichtig beim Update

- **Migrationen** (automatisch, eine Kette): `0555` → `0600_user_dashboard_pref` → `0620_drop_tenant_region`
  → `0640_hitobito_ownership` → `0650_hitobito_events` → `0670_live_pair_check` → `0680_mfa_reset_pending`.
  Einzelheiten je Migration unten.
- **Migration** `0600_user_dashboard_pref` läuft automatisch: neue Tabelle für das
  persönliche Übersicht-Layout je Konto und Organisation (mit RLS). Bestehende Konten sehen den
  Standard ihres Schwerpunkts, bis sie «Anpassen» nutzen.
- **Migration** `0620_drop_tenant_region` läuft automatisch: entfernt die Spalte
  `tenant.region_code` (Kanton der Organisation). Feiertags- und Schulferienquellen behalten ihre
  eigenen Regionen; alte Mandantenexporte mit Kanton werden weiter ohne Fehler importiert.
- **Migration** `0640_hitobito_ownership` läuft automatisch: neue Spalte
  `integration_person_link.unlinked_user_id` (bisheriges Mitglied nach «Verknüpfung aufheben»).
  Aktive hitobito-Verbindungen werden sofort fällig: der erste Abgleich nach dem Update übernimmt bei
  verknüpften Personen die Werte aus hitobito und löst frühere «hocX behalten»-Übersteuerungen und
  offene Feldkonflikte auf (Audit nur als Zähler `ownership_resolved`). Wer in hocX bewusst andere
  Namen/E-Mails als in hitobito führte, sollte sie vorher in hitobito nachtragen. Bei Personen mit
  Login wird eine abweichende E-Mail aus hitobito **nie automatisch** Login-Adresse und löst keinen
  Link aus: sie erscheint als Vorschlag («Mein Konto», Personenseite, Entscheidungen) und gilt erst,
  wenn jemand «Übernehmen» wählt und die Person den Link an die neue Adresse bestätigt.
- **Migration** `0650_hitobito_events` läuft automatisch (Anlässe aus hitobito): Spalten `event.spezial_count1..3`,
  Tabellen `hitobito_event_sync`, `hitobito_event_link`, `hitobito_event_rule` (mit RLS). **Bestehende
  hitobito-Schlüssel brauchen für Anlässe die zusätzlichen Bereiche «Anlässe» und «Teilnehmende von
  Anlässen»** (in hitobito beim Schlüssel ergänzen, der Schlüssel bleibt gleich).
- **Migration** `0670_live_pair_check` **und Einmal-Job «Live-Photo-Paare nachprüfen»** (`live_pair_check`, automatisch): Der media-worker prüft nach
  dem Update jedes vorhandene Foto mit Live-Video im Hintergrund (nach allen anderen Aufträgen, etwa
  0.3-1 s je Live Photo). Weist ein Clip mindestens zwei klare Merkmale eines fremden Videos auf
  (anderes Seitenverhältnis als das Foto, länger als 4.5 s, Bildinhalt passt nicht), wird er vom
  Foto gelöst und als eigenes Video in den Papierkorb der Organisation gelegt (Fehlalarm:
  wiederherstellen ergibt ein normales Video; sonst nach der üblichen Frist endgültig gelöscht).
  Das Foto bleibt. Protokolliert werden nur Zähler je Organisation
  (Audit `gallery.live_pair_check`), Fortschritt unter /admin/jobs › «Live-Photo-Paare nachprüfen».
  Wer ein Live Photo wieder mit Video haben will, lädt Foto und `.MOV` erneut hoch (RUNBOOK
  Abschnitt 30).
- **Migration** `0680_mfa_reset_pending` läuft automatisch: neue Spalte
  `app_user.mfa_reset_pending_since` (zweiter Faktor durch einen Admin zurückgesetzt). Konten, deren
  Faktor schon vor dem Update zurückgesetzt wurde und die noch keinen neuen haben, werden nachgetragen.
- **Volume `photo-display` / Foto-Ansichten (neuer lokaler Cache):** neuer Ordner `storage-local/photo-display` (legt `deploy.sh`
  an, gemountet in `backend` und `job-worker`), Obergrenze über `PHOTO_DISPLAY_CACHE_MAX_MB`
  (Standard 2048). Regenerierbar, nicht im Backup, kein Kontingent. Neuer Job
  `photo_display_cache_cleanup` (Backend, alle 30 min) und Prüfung «Cache der Foto-Ansichten» unter
  `/admin/system`. Keine Migration (RUNBOOK Abschnitt 36).

### Neu

- **Anlässe und Lager aus hitobito:** Je hitobito-Verbindung zuschaltbar (Einstellungen › Externe
  Quellen › Anlässe). hocX ruft die Anlässe der Ebene über die JSON:API ab (`/api/events`,
  `/api/event_participations`; API-Schlüssel braucht zusätzlich «Anlässe» und «Teilnehmende von
  Anlässen», fehlt ein Bereich, erklärt der Dialog den Schritt in hitobito). Neue Anlässe meldet die
  Glocke (Kategorie «Anlässe aus hitobito», nur App); Entscheid je Anlass: neu erstellen, mit
  bestehendem Termin verknüpfen (Vorschläge nach Datum/Titel, nie automatisch) oder ignorieren.
  Zuordnung: Standardfelder einzeln, Motto/Kosten → Spezial-Text, Zeiten → Spezial-Zeit, Rollen (je
  Rolle oder Rollengruppe) → Personenfeld (nur verknüpfte Mitglieder) und/oder Anzahl (alle
  Teilnehmenden, ohne Personendaten). Übernommene Felder sind gesperrt («Verwaltet über hitobito»,
  409 `managed_by_hitobito`), Verknüpfung je Termin aufheben/wieder verknüpfen, abgesagt/gelöscht
  in hitobito nur als Hinweis bzw. «abgesagt», nie gelöscht. Zuordnung als Vorlage fürs Folgejahr,
  optional «künftig automatisch übernehmen». Job `hitobito_events_sync` (Lock 202600650),
  Migration `0650_hitobito_events`.
- **Zahlen-Spezialfelder am Termin (Spezial Zahl 1–3):** frei benennbar/ausblendbar wie die übrigen
  Spezialfelder, im Termin-Dialog, in der Terminliste («Ansicht»), im Document Studio (Terminliste,
  «Pro Termin») und im neuen Übersicht-Widget «Anzahlen je Termin».
- **Übersicht mit Widgets (Dashboard-System):** Die Startseite besteht aus Widgets, die allein nach
  Berechtigungen und Abo erscheinen (18 Widgets, u. a. Kasse mit Buchungsformular, Offene Bussen
  zum Einkassieren, Zur Freigabe, Abgaben prüfen, Organisation mit Einrichtung, Speicher-Hinweis und
  AVV). Schwerpunkte Verwaltung, Kasse, Sitzungen und Mitglied mit Schnellaktionen; «Anpassen»
  (ein-/ausblenden, Reihenfolge, Grösse, hinzufügen, Standard wiederherstellen, auch per Tastatur)
  speichert ein persönliches Layout je Schwerpunkt. Auf dem Smartphone eine Spalte, Schnellaktionen
  als «+» in der unteren Navigation. Erledigen im Widget markiert passende Benachrichtigungen als
  gelesen. Eine gebündelte Anfrage `GET /api/dashboard` (niedrige Priorität im Überlastschutz), jede
  Zusammenfassung mit denselben Prüfungen wie die Fachseite; Migration `0600_user_dashboard_pref`.
  Katalog `permissions/dashboard-widgets.json` (`scripts/sync-dashboard-catalog.py --check` in CI).
- Sicherheitsmeldung an die anderen Plattform-Owner: Wird ein Vorfall als «Erledigt» oder «Fehlalarm»
  abgeschlossen (auch über «Das war ich»), bekommen alle anderen aktiven Owner eine Mail mit Nummer,
  neuem Status, Akteur, Zeit und Link zum Vorfall (ohne Daten der Betroffenen; ohne eingerichtete Mail
  ersatzweise ntfy). Entprellt je Abschluss (erneutes Schliessen nach Wieder öffnen meldet wieder),
  nicht abschaltbar.
- **Galerie-Upload im Hintergrund:** Die Übertragung läuft weiter, wenn man den Upload-Dialog schliesst
  («Im Hintergrund weiter») oder in hocX die Seite wechselt. Eine kleine Anzeige unten rechts (Smartphone:
  über der Tableiste) zeigt «12 von 80 übertragen» und danach die Verarbeitung; ein Klick öffnet den Dialog
  wieder, die Zusammenfassung erscheint auf jeder Seite. ✕/Abbrechen während der Übertragung fragt
  «abbrechen oder im Hintergrund weiterlaufen lassen?» (Standard: weiter); beim Abbruch bleiben fertige Pakete
  erhalten, die Meldung nennt die Anzahl und wie man fortsetzt (dieselben Dateien erneut wählen, vorhandene
  werden übersprungen). Der Browser warnt nur während der Übertragung vor dem Schliessen des Tabs; Abmelden
  fragt nach und bricht sauber ab.
- **Foto-Ansicht lädt schneller.** Der Foto-Viewer zeigt sofort die Vorschau und blendet danach eine
  Ansicht in Bildschirmgrösse ein (`GET /api/stored-files/{id}/display?w=1280|2048`, WebP, ohne
  Metadaten, nie grösser als das Original) statt das ganze Original zu laden: bei einem 12-MP-Foto rund
  0.2-0.4 MB statt mehrerer MB. Nachbarn werden im Hintergrund vorgeladen (nicht mit «Datensparen» oder
  über Mobilfunk). Das Original lädt erst beim Hineinzoomen über die Ansichtsgrösse oder per «Original
  laden»; Download und «Original öffnen» bleiben unverändert. Ist der Server ausgelastet (503), versucht
  der Viewer die Ansicht kurz danach erneut, bevor er das Original lädt; nicht dekodierbare und sehr
  grosse Nicht-JPEG-Bilder (über 50 MP) bekommen keine Ansicht (eine Stunde negativ gecacht).
- **Aufnahmedatum ändern mit Termin-Suche (Fotos):** Der Dialog der Mehrfachauswahl hat ein Feld
  «Datum oder Termin»: ein getipptes Datum setzt nur den Tag, ein Name sucht in allen Terminen der
  Organisation (Treffer hervorgehoben, Termine an einem getippten Tag, Kalender mit markierten
  Termin-Tagen). Ein gewählter Termin übernimmt Datum und Beginn als Uhrzeit, bei mehrtägigen
  Terminen wählt man den Tag. Vorschaubilder und aktuelles Datum im Kopf, Versatz mit − / +,
  Vorschau rechnet live (vorher/nachher je Bild, Termin-Wechsel), Übernehmen ohne Rückfrage mit
  «Rückgängig» im Hinweis. Daten in der Zukunft sind gesperrt; ohne Leserecht auf Termine bleibt es
  ein Datumsfeld. Uhrzeit weiter über das Standardfeld (Formatkorrektur). Design 2bcd3836c55a.

### Geändert

- **hitobito führt die übernommenen Felder (Datenhoheit):** Bei Personen, die mit MiData, jubla.db
  oder cevi.db verknüpft sind, sind Vorname, Nachname, Anzeigename, E-Mail sowie Ein- und Austritt in
  hocX nur noch lesbar – auf der Personenseite, auf dem Smartphone, in «Mein Konto» und im
  Benutzer-Bereich, gekennzeichnet mit «Verwaltet über hitobito (jubla.db/MiData/cevi.db)» und Link
  zur Person in hitobito. Das Backend lehnt Änderungen auf allen Wegen mit `hitobito_managed` ab
  (auch Self-Service), nur das Plattform-Admin-Panel darf mit Audit. Der Abgleich übernimmt den
  hitobito-Wert immer; «hocX behalten» und Feldkonflikte entfallen, leere Werte in hitobito
  überschreiben weiterhin nicht. Eine abweichende E-Mail aus hitobito ändert die Login-Adresse nie
  automatisch und verschickt nichts (Nutzer-Entscheid 03.12.2026, alle Konten mit Login): sie ist ein
  Vorschlag unter «Mein Konto», auf der Personenseite (auch Smartphone) und in den Entscheidungen.
  «Übernehmen» – durch die Person selbst oder die Verwaltung mit «Zugänge verwalten», Schutzregel und
  frischer Anmeldung – startet den Bestätigungsweg (Link an die neue Adresse, Hinweis an die alte;
  kein Hinweis, ob eine Adresse vergeben ist). «Ignorieren» blendet den Hinweis für genau diese
  Adresse aus, übernehmen lässt sie sich weiterhin über «E-Mail aus … übernehmen»; eine Rückkehr in
  hitobito verwirft Vorschlag und offene Anfrage. Personen ohne Login übernehmen die E-Mail direkt.
  Austritte gelten auch bei Personen mit Login automatisch (Rückfrage nur bei «Zugänge verwalten»);
  ein Wiedereintritt, der einen Login wieder freischaltet, braucht weiterhin eine Bestätigung.
  Neu: «Verknüpfung mit hitobito aufheben» (Personenseite, Smartphone, «Verknüpfungen verwalten» in
  der Verbindung) gibt die Felder frei; unter «Nicht übernommen» lässt sich wieder verknüpfen oder
  neu zuordnen. Pausiert oder getrennt: Felder wieder frei. Migration `0640_hitobito_ownership`.
- **Einrichtungskarte und Widget «Organisation»:** Steht das Widget «Organisation» auf der Übersicht,
  zeigt es den Einrichtungsstand und die Karte «Einrichtung abschliessen» entfällt; ohne das Widget
  bleibt die Karte, jetzt kompakt zweispaltig wie im Design (Ring und Titel links, nächste Schritte
  rechts, «×» zum Ausblenden, Link auf alle Schritte). «Einrichtung fortsetzen» führt im Kartenmodus
  zu Einstellungen › Einrichtung.
- **«Einnahmen und Ausgaben»:** zeigt das aktuelle Geschäftsjahr (Periode des Hauptzyklus) statt der
  letzten sechs Monate; ohne Hauptzyklus die letzten 12 Monate. Der Zeitraum steht über dem Diagramm.
- Design-Sichtprüfung 1.12 (Abgleich mit dem Design System): «Claude-Zugriff» steht für Einstellungs-Admins immer in den Einstellungen und zeigt ohne gebuchtes Modul einen kurzen Hinweis im Einstellungsrahmen; Seitentitel von Anmeldung, Einrichtung und Claude-Zustimmung in der Serifenschrift; Aktionen auf «Benachrichtigungen» und «Aufgabenpakete» rechts im Seitenkopf (mit Plus-Symbol bei «Neues Paket»); Landingpage: «Ohne Nacharbeit.» in Akzentfarbe, Konflikthinweis unter statt über dem Editor-Fenster; grössere Touch-Ziele (Gelesen-Knopf in Benachrichtigungen, Link «Abo & Nutzung») auf dem Smartphone.
- Design-Entscheide 1.12: auf dem Smartphone sind Filter, Icon-Knöpfe, Segmente, Chips und Textknöpfe mindestens 44 px gross (Token `--touch-target`, Design-Check `touch-ziel`; Plattform-Konsole ausgenommen); Glocke mit kleinem «Alle gelesen» im Kopf, Knopf «Alle Benachrichtigungen» und Zahnrad zu den Einstellungen; Benachrichtigungen mit Aktionsknopf rechts in der Zeile; Einrichtung: Schritt als Karte mit Fusszeile, im Schritt «Organisation» speichert «Speichern und weiter» die Angaben (kein eigener «Speichern»-Knopf mehr); Schalter «an» grün; Anmeldefelder weiss; Sprachwahl der Website kompakt («DE» mit Menü), Fusslinks als Fingerziele.
- Neue Symbole in den Einstellungen (Design «Einstellungen Symbole»): jeder Menüpunkt hat ein eigenes Symbol statt mehrfach gleicher – Lupe für Suche & Synonyme, Stecker für Externe Quellen, Globus für Domains & Echtheit, Gebäude für das Organisationsprofil, Messuhr für Abo & Nutzung, Schild für Datenschutz, Kettenglied für Zugangslinks, Funke für Claude-Zugriff, Uhr mit Pfeil für Verlauf, Schloss für Sicherheit & Anmeldungen, Pfeil in die Ablage für Import. Die Einstellungs-Unternavigation zeigt die Symbole wieder; Übersichtskarten (auch auf dem Smartphone) und die Suche nutzen dieselben.
- **Einstellungen › Organisation › Profil nach neuem Design:** nur noch Stammdaten (Name, Logo,
  Sprache der Organisation, Organisations-ID, Domain) mit Hinweis «Ungespeicherte Änderungen». Die
  **Währung** liegt neu unter Einstellungen › **Finanzen** (`/tenant-settings/finance`, nur mit
  «Einstellungen verwalten» und Modul Finanzen; im Nur-Lesen-Abo nur lesend, `PATCH
  /api/finance-settings` verlangt das Modul voll), die **Spezialfelder der Termine** unter
  Einstellungen › **Termine** (`/tenant-settings/events`, Bereich «Bereiche», Zahnrad im Kalender,
  Schalter «Sichtbar»). Links aus dem Termin-Dialog, Ctrl+K und der Einrichtungs-Assistent
  (Schritt «Termine») zeigen auf die neuen Seiten.
- **Verifizierter Name gesperrt:** Ist die Organisation durch hocX verifiziert, ist der Name in den
  Einstellungen, im Einrichtungs-Assistenten und über `PATCH /api/tenants/{id}` nicht mehr änderbar
  (409 `tenant_name_verified`, Hinweis «Verifizierter Name – Änderung nur über den Support» mit
  Support-Link). Bisher hob eine Umbenennung die Verifizierung auf. Der Plattform-Admin kann den
  Namen weiter ändern (Support-Weg, Verifizierung bleibt, Audit `admin.tenant_renamed` mit altem
  und neuem Namen); Umbenennungen durch die Organisation stehen als `tenant.renamed` im Audit-Log.
- **Kanton der Organisation entfernt:** Profil, Einrichtungs-Assistent, API (`region_code`) und
  Datenbank kennen keinen Kanton der Organisation mehr. Die Feiertagsquelle schlägt keine Region
  mehr aus dem Kanton vor (nur noch aus Fotostandorten); die Kantone wählt man in der Quelle selbst.
  Der Einrichtungsschritt «Organisation» gilt mit Logo und Sprache als erledigt.
- Design-Restpunkte 1.12: Die Claude-Zustimmungsseite zeigt oben das Logo der Organisation (sonst ihre Initialen). Auf dem Smartphone sind auch Benachrichtigungszeilen, Auswahlmenüs, der Kalender-Hinweis bei Pendenzen und die Trefferfläche der Fragezeichen-Hilfe mindestens 44 px gross.
- Konsole › Sicherheit › Vorfälle und Lagebild: Ein Vorfall öffnet als Popup nach Design («hocX Incident
  Popup») statt als Spalte bzw. Panel neben der Liste: Kopf mit Nummer, Schwere, Status und Links
  («Im Lagebild öffnen», «Link kopieren»), Status-Umschalter und Zuständig, Reiter Überblick, Verlauf (mit
  Notizen) und Beteiligte, Seitenleiste mit Aktionen, Datenschutz und gebündelten Regeln, unten
  «Fehlalarm»/«Abschliessen» bzw. «Wieder öffnen». Feste Höhe, nur der Inhalt scrollt; Smartphone
  ganzer Bildschirm. Öffnen per Zeilenklick oder Enter, `?incident=` öffnet es direkt, Escape/✕ schliessen
  und geben den Fokus an die Zeile zurück. Abschliessen mit Begründung, Netz sperren, Mandanten
  informieren und Geräte widerrufen laufen als Unteransicht im Popup statt als zweites Modal.
- Vorfall-Bearbeitung ohne erneute Passkey-Bestätigung (Entscheid 2026-12-03): Übernehmen, Zuweisen,
  Status (In Bearbeitung, Erledigt, Fehlalarm, Wieder öffnen), Notizen und «Das war ich» speichert ein
  angemeldeter Owner direkt; gedrosselt (120 Änderungen je Admin und Stunde) und weiterhin mit Akteur im
  Audit-Log. Den Passkey verlangen weiterhin Netz sperren, Gerät/Passkey widerrufen, Admin-Sessions
  beenden, Mandanten informieren und das Kennzeichen «Datenschutzverletzung».
  `permissions/route-map.json`: `step_up` entfällt bei `incidents/{id}/status`, `/assign`, `/notes`,
  `/self-confirm` (Rolle owner unverändert).
- **Galerie-Upload-Dialog vereinfacht:** Bezug (Termin/Abgabe/Zyklus) und «Tags für alle Bilder» sind aus dem
  Dialog entfernt; Termin, Album und Tags setzt man danach im Upload-Verlauf für alle Fotos des Vorgangs
  (Link «Im Upload-Verlauf zuordnen/taggen» in der Zusammenfassung). Die Backend-Felder bleiben optional
  bestehen.
- **Upload-Verlauf: Sammelaktion «Zuordnen»:** Fotos eines Vorgangs (oder einer Auswahl) nachträglich einem
  Album, Zyklus (Periode nach Aufnahmedatum), Abgabe-Element oder Termin zuordnen - in einer gruppierten
  Auswahl. Fehlende Zyklus- und Abgabe-Alben legt hocX dabei an (neue Route `POST /api/files/bulk-assign-target`,
  gleiche Rechte wie die frühere Bezugswahl im Upload, höchstens 200 Dateien je Aufruf). Paralleles Anlegen
  eines Auto-Albums ist jetzt gesperrt (Advisory-Lock-Namensraum 909100040).
- **Foto-Viewer für Personen ohne Standortrecht** (Leser, Partner ohne Standortfreigabe): bisher wurde
  das Original bei jedem Öffnen ohne Cache neu ohne Standort aufbereitet. Die Ansicht enthält keine
  Metadaten und ist deshalb für alle gleich und im Browser cachebar.
- **Systemstatus**: neue Kennzahl «Cache der Foto-Ansichten» (belegt/Obergrenze, Dateien).
- **Fotos und Dateien mit gleichen Knöpfen (Design «Ablage Aktionen»):** Beide Seiten zeigen in
  derselben Reihenfolge «Verlauf», «Papierkorb» und den Hauptknopf «Fotos hinzufügen» bzw. «Dateien
  hinzufügen»; der Pfeil daneben öffnet alle anderen Wege (Auswahl vom Gerät, ganzer Ordner, Cloud-Import
  über OneDrive/SharePoint, Google Drive, Google Fotos, Dropbox, WebDAV, ZIP/Google Takeout) - der
  Cloud-Import ist damit auch von Fotos aus erreichbar (`/files/import?source=…`). «Uploads» heisst
  «Verlauf» und zeigt Uploads und Cloud-Importe in einer Liste (Filter Alle/Uploads/Cloud-Importe).
  Der Papierkorb ist eine eigene Seite je Bereich (`/photos/trash`, `/files/trash`, nur die Einträge des
  Bereichs); Verlauf und Papierkorb führen mit «‹ Fotos» bzw. «‹ Dateien» zurück. Dateien zeigt die
  Anzahl Dokumente neben dem Titel.
- **Aktivitäten unter Termine:** Die Aktivitätenliste steht unter `/events/activities` (alte Adresse
  `/photos/activities` leitet um); die Fotos einer Aktivität bleiben unter Fotos. Der Termin-Dialog hat
  einen Reiter «Aktivitäten» mit den Aktivitäten im Zeitraum des Termins nach Tagen, Herkunft (z. B.
  eCamp), Mini-Bildern und Fotozahl; ohne Aktivitäten oder ohne Leserecht Fotos fehlt der Reiter.
  `GET /api/time-markers` liefert mit `previews=1..3` Vorschaubilder je Aktivität (nur Fotos aus der
  Reichweite der Person, wie der Zähler).
- **Name der Mitgliederdatenbank statt «hitobito»:** Alle sichtbaren Texte (Kennzeichnungen «Verwaltet
  über …» bei Personen und Terminen, Vorschlag der Login-Adresse, Glocke, Mails, Fehlermeldungen,
  Dialoge der Verbindung, Einrichtung, Benutzerdoku, Website) nennen die verbundene Datenbank – MiData,
  jubla.db, cevi.db bzw. den Verbindungsnamen. Nur die Kategorie in Einstellungen › Externe Quellen
  heisst «hitobito (MiData, jubla.db, cevi.db)». `check-terminology` prüft das (Regel `hitobito`).
- **«Zuordnen» im Upload-Verlauf verschiebt:** Ein Foto, das einem anderen Abgabe-Element (bzw. einem
  anderen Zyklus) zugeordnet wird, verlässt das automatische Album des bisherigen Elements bzw. der
  bisherigen Zyklus-Periode; bei einer anderen Abgabe auch deren Abgabe-Album. Eigene (manuelle) Alben
  bleiben, Audit mit Anzahl.
- **hitobito-Lager: «abgesagt» bleibt in hocX frei.** hitobito liefert für Lager keinen Zustand; «abgesagt»
  ist dort nicht gesperrt und wird beim Abgleich nicht überschrieben. Bei Kursen mit Zustand bleibt die
  Übernahme.
- **Adminportal: Umbenennen einer verifizierten Organisation** hängt «umbenannt von <alt> am <Datum>» an
  die Verifizierungsnotiz an (Audit wie bisher).
- **Mobile Kopfzeilen** sagen «Einstellungen» statt «Mandant-Einstellungen»; Hinweise auf die Spezialfelder
  nennen Einstellungen › Termine.
- **Rechtschreibprüfung in der UI-Sprache:** `<html lang>` ist die Schweizer Variante (de-CH, fr-CH,
  it-CH; Englisch en), auch nach einem Sprachwechsel ohne Neuladen; Quelle `htmlLang` in
  `i18n/locales.json`. Das Document Studio behält die Dokumentsprache.
- **Datenschutzerklärung:** neuer Abschnitt «Mitgliederverwaltung und Lagerplanung (hitobito, eCamp)»,
  Stand 03.12.2026.

### Behoben

- Mein Profil › Verbindungen › Claude: Bei Verbindungen von vor 1.10.2 zeigte «Ändern» den Schalter «Cloud-Importe freigeben» als eingeschaltet, obwohl die Cloud-Importe blockiert waren. Speichern ohne Änderung fragte deshalb nicht nach dem Passkey, meldete «gespeichert», und die Freigabe blieb aus. Der Editor zeigt jetzt den Stand des Servers (fehlende Angaben mit den Standardwerten, Cloud-Importe also blockiert); die Freigabe verlangt wie jede Erweiterung die Bestätigung. Kommt sie nicht zustande (Dialog abgebrochen), bleibt im Editor die Meldung «Nicht gespeichert – bitte mit Passkey oder Code bestätigen» mit dem Knopf «Bestätigen und speichern» stehen; auch andere Speicherfehler bleiben dort sichtbar statt nur als kurze Einblendung. Auf dem Smartphone lädt die Ansicht «Claude» die Verbindungen beim Öffnen frisch.
- **hitobito-Verbindung, «Gruppen laden»:** brach bei Scharen mit mehr als 200 Rollen mit «Das hat
  nicht geklappt» ab. hitobito liefert den Link auf die nächste Seite ohne `https://` (relativ);
  hocX übernimmt davon jetzt nur Pfad und Abfrage und fragt immer über https beim gewählten Server
  nach (fremder Server oder Pfad bricht weiter ab). Fehler von hitobito kommen nicht mehr als 502
  zurück (Traefik ersetzte sie durch die Wartungsmeldung), sondern mit eigener Meldung: Schlüssel
  unbekannt, Zugriffsbereich «Personen»/«Gruppen» fehlt, Schlüssel sieht keine Rollen (falsche
  Ebene), hitobito zu alt, nicht erreichbar bzw. zu langsam, unerwartete Antwort (mit Eintrag im
  Fehlerprotokoll).
- **Externe Anbieter (eCamp, Feiertage, Cloud-Import/WebDAV, hitobito):** Ist der Anbieter nicht
  erreichbar oder antwortet er unerwartet, zeigt der Dialog wieder die passende Meldung statt
  «hocX wird gerade aktualisiert» bzw. «Das hat nicht geklappt» (Antwort 424 statt 502, die
  Traefik durch die Wartungsseite ersetzte).
- **Sicherheit (Kontowechsel im selben Tab):** Nach Abmelden, Sitzungsablauf oder Anmeldung eines anderen Kontos im selben Browser-Tab konnten Zwischenspeicher (z. B. Pendenzen-Vorschau, Auswahllisten im Dokument-Designer, Statistik, Feldnamen der Termine, Zähler der Glocke) noch Daten des vorherigen Kontos zeigen, und «Zurück» konnte Seiten des vorherigen Kontos wieder anzeigen. Anmelden und Abmelden laden die Seite jetzt vollständig neu, Zwischenspeicher werden zusätzlich geleert.
- **Sicherheit (Zugangslinks):** Zugangslinks und Partner-Verlauf zeigen den Namen einer eingeladenen Organisation erst, wenn eine Albumfreigabe angenommen wurde (wie im Teilen-Dialog).
- **Sicherheit (Abgaben):** Wird eine Abgabe oder ein Element gelöscht, während gerade eine Datei hochgeladen wird, bleibt keine Datei ohne Bezug mehr zurück; der Upload wird abgelehnt.
- **Sicherheit (MFA):** Nach dem Zurücksetzen des zweiten Faktors durch einen Admin gibt es keine neue Frist von 3 Tagen mehr, auch wenn die MFA-Pflicht zwischendurch ab- und wieder eingeschaltet wird; der Faktor muss beim nächsten Login eingerichtet werden.
- **Sicherheit (Mandant aufräumen):** Werden Termine oder Listeneinträge im Adminportal aufgeräumt, während gerade eine Datei in die Abgabebox hochgeladen wird, bleibt keine Datei ohne Bezug mehr zurück.
- **Sicherheit (eigene Domains):** Wird eine eigene Domain der Organisation entfernt, enden die Sitzungen, die über diese Domain liefen.
- Sicherheit & Anmeldungen: «Aktive Sitzungen» zählt nur noch Sitzungen, die nicht wegen Inaktivität abgelaufen sind.
- Document Studio: Der Markdown-Export nennt jede Pendenz nur einmal, auch wenn sich zwei Pendenzen-Bausteine überschneiden; die Kennzahl «Sitzungen» zählt für eingeschränkte Leser nur die Sitzungen ihrer Vorlagen.
- Abgaben: Eine Einreichung, die gleichzeitig zweimal gelöscht wird, erscheint nur einmal im Verlauf.
- Kalenderexport (ICS) aus dem Document Studio behält die Uhrzeit eintägiger Termine (bisher ganztägig).
- Kennzahl «Termine» im Document Studio zählt keine Ferien und Feiertage mehr.
- Protokoll-PDF nennt bei Pendenzen alle Verantwortlichen, nicht nur die erste Person.
- Word-Import erkennt ein ausgeschriebenes Datum am Zeilenanfang («3. März 2026») als Protokoll- bzw. Termindatum.
- Ausgetretene Mitglieder zählen in der Kachel «Mitglieder» nicht mehr mit und stehen in der Statusspalte als «Inaktiv».
- Zeitraum «Letzte 12 Monate» umfasst genau zwölf Kalendermonate (laufender Monat und die elf davor) statt dreizehn.
- Sicherheit & Anmeldungen: «Sitzungen beenden» erscheint nicht mehr beim eigenen Konto (das Backend lehnte es immer ab).
- MFA-Pflicht: Wird die Pflicht abgeschaltet und später wieder eingeschaltet (Organisation oder Rolle), bekommen Konten ohne zweiten Faktor wieder die Frist von 3 Tagen statt einer sofortigen Sperre.
- Angemeldete Geräte auf einer eigenen Domain der Organisation: die Anmeldung auf der Hauptdomain gilt als «Dieses Gerät» und wird nicht mehr als fremdes Gerät zum Abmelden angeboten.
- Abgaben: Nachscan und «Erneut prüfen» gleichzeitig führen nicht mehr zu fälschlich gesperrten Dateien oder abgebrochenen Läufen; gleichzeitige Uploads über den persönlichen Abgabe-Link speichern dieselbe Datei nur einmal; doppeltes «Zurückziehen» benachrichtigt nur einmal; gleichzeitiges Speichern von Kontext-Freigabe oder Prüfern im Abgabe-Dialog meldet keinen Fehler mehr.
- **Galerie nach dem Schliessen der Foto-Ansicht an anderer Stelle.** Ohne Blättern steht die Galerie
  wieder exakt dort, wo das Foto geöffnet wurde; nach dem Blättern wird nur so weit gescrollt, dass das
  zuletzt gezeigte Foto sichtbar ist, und dessen Kachel hat den Fokus. Ursachen: die Fokus-Rückgabe
  setzte den Fokus (mit Scrollen) auf die Kachel, mit der geöffnet wurde, und die beim Öffnen
  wegfallende Scrollleiste machte die Galerie breiter (Zeitleiste/Raster neu aufgebaut, Position
  gekürzt) - die Scrollsperre gleicht die Scrollleiste jetzt aus (betrifft alle Vollbild-Popups).
- **Live Photos spielen richtig ab:** Im Foto-Viewer liegt der Clip jetzt genau auf der sichtbaren
  Bildfläche und füllt sie wie auf dem iPhone (`object-fit: cover`), statt als eigenes, schmaleres
  Rechteck über dem Standbild zu stehen (zugeschnittenes Foto oder anderes Seitenverhältnis als der
  4:3-Clip). Beim Zurück zum Standbild springt der Clip erst nach dem Ausblenden auf Anfang.
- **Live Photos bekommen nicht mehr ein fremdes Video:** Foto und Clip wurden nur über den Dateinamen
  gepaart; ein gleichnamiges normales Video (zweites iPhone, Nummern-Überlauf IMG_9999 → IMG_0001)
  oder gleichnamige Live Photos aus zwei Ordnern im selben Upload bekamen den falschen Clip. Jetzt
  entscheidet die Apple-Kennung beider Teile (ContentIdentifier in der MakerNote bzw.
  `com.apple.quicktime.content.identifier`); der Name gilt nur noch, wenn das Foto keine Kennung hat,
  und nur innerhalb desselben Ordners bzw. Upload-Auftrags. Ein nicht passendes Video wird als
  eigenes Video gespeichert (auch im ZIP, auch über 30 MB) statt verworfen. Umgewandelte Clips haben
  quadratische Pixel (`setsar=1`).
- **Live Photo erneut hochladen ergänzt das Live-Video:** Ist das Foto schon vorhanden (gleicher
  Inhalt) und hat es noch kein Live-Video, lädt der Upload-Dialog Foto und Clip trotzdem hoch, und
  der Clip wird an das vorhandene Foto gehängt (auch per ZIP und Ordner). Ergebnis «Übersprungen ·
  Ergänzt: Live-Video», im Upload-Verlauf «Live-Video an vorhandenes Foto angehängt». Hat das Foto
  schon ein Live-Video, ändert sich nichts.
- **Protokoll-Word-Import:** verschiebt Ein- und Austritt von Personen, die über hitobito geführt
  werden, nicht mehr auf das Protokolldatum (Datenhoheit hitobito).
- Tests: Der Test-sshd der Backup-Tests schaltet `PerSourcePenalties` ab (OpenSSH ≥ 9.8 sperrte
  127.0.0.1 nach absichtlich abgebrochenen Verbindungen, `test_ssh_append_only_and_host_key_pinning`
  meldete dann zeitweise `connection_lost` statt `host_key_mismatch`).

## [1.11.0] - 2026-12-02

Feature-Version 1.11.0: Einrichtungs-Assistent für neue Organisationen und Einrichtungskarte für bestehende,
Hauptzyklus und Vorlagen für Jahreszyklen, Mitglieder aus hitobito (MiData, jubla.db, cevi.db) und aus
Excel, Benachrichtigungen in der App, Speicher-Übersicht für Organisationen und Plattform, Claude verbinden in
fünf Schritten mit «standardmässig nichts freigegeben», «Mein Profil» und Termin-Export auf dem
Smartphone bzw. mit Filtern, Hinweise zum Zeitfenster in der Abgabenliste, neue Anmeldung, Landingpage v3 sowie die Begriffe «Organisation» (statt «Verein») und «Beigezogene Dienstleister».
Enthält alle Korrekturen aus 1.10.1 und 1.10.2.

### Wichtig beim Update

- **Migrationen** `0505_tenant_locale_region` bis `0555_claude_original_link` laufen automatisch (Kette
  0493 → 0505 → 0510 → 0511 → 0520 → 0530 → 0540 → 0545 → 0550 → 0555). `0550` übersetzt bestehende
  Claude-Verbindungen ohne Auswahl in ausdrücklich «Alle …», damit sie gleich wirksam bleiben.
- **Neue Jobs** `hitobito_sync`, `storage_usage_sample` (job-worker) und `inbox_maintenance` erscheinen unter
  `/admin/jobs`.
- **hitobito**: `HITOBITO_ENABLED` (Standard an) schaltet den Connector aus, `HITOBITO_EXTRA_HOSTS`
  erlaubt weitere Instanzen; der API-Schlüssel wird mit dem bestehenden Schlüssel der externen Quellen
  verschlüsselt.
- **Speicher-Übersicht (1.11)**: optional `STORAGE_CAPACITY_BYTES` setzen (Grösse der Platte unter dem
  Garage-Datenpfad in Bytes, z. B. `df -B1` auf dem Volume `local_s3_data`). Garage meldet sie nur über
  seine interne Admin-API; ohne Wert zeigt die Übersicht «Kapazität nicht konfiguriert». Bei externem
  S3 den Preis je TB im Adminportal eintragen.

### Neu

**Einrichtung und Jahreszyklus**

- **Einrichtungs-Assistent.** Neue Organisationen werden nach der ersten Anmeldung Schritt für
  Schritt durch die Einrichtung geführt (`/setup`, auch auf dem Handy): Organisation mit
  Vereinssprache und Kanton, Erscheinungsbild, Auftragsbearbeitungsvertrag, Mitglieder (Excel/CSV
  mit Spaltenzuordnung), Rollen, Team einladen, Jahreszyklus, Protokollvorlage, Termine,
  Aufgabenpakete, Ablage, Fotos, Zusatzmodule und persönliche Schritte (zweiter Faktor, Kalender
  aufs Handy, Benachrichtigungen). Viele Schritte gelten automatisch als erledigt, sobald die Daten
  da sind; Überspringen und «Nicht nötig» von Hand. Im Assistenten verlangen Mitglieder-Import und
  Einladungen zuerst den angenommenen AVV (`409 dpa_required`). Am Handy schickt «Link an meine
  E-Mail» einen Link ohne Token, um einen Schritt am Computer fortzusetzen (höchstens dreimal pro
  Stunde). API unter `/api/setup`; Migration `0510_setup_progress`.
- **Einrichtungskarte und Einstellungen › Einrichtung.** Bestehende Organisationen sehen eine Karte
  mit den offenen Punkten auf der Startseite (kein Assistent). Die Übersicht unter Einstellungen ›
  Einrichtung zeigt alle Schritte mit Status, «Nicht nötig»/«Doch erledigen» und lässt den Bereich
  ausblenden. Unter «Team» sehen Verwaltende, wie weit die Personen sind, und können sie erinnern
  (höchstens einmal pro Woche und Person; neue Mail-Kategorie «Erinnerung an die Einrichtung»,
  abschaltbar). Personen ohne Einstellungsrechte finden ihre Schritte unter Mein Profil ›
  Einrichtung.
- **Protokollvorlagen mit Startpunkt.** Neue Sitzungsvorlagen lassen sich mit typischen Traktanden
  anlegen: Leitersitzung, Vorstandssitzung, Generalversammlung (Titel in der Vereinssprache);
  `POST /api/templates/presets/{preset}`.
- **Hauptzyklus.** Genau ein Jahreszyklus je Organisation ist der Hauptzyklus. Er ist überall
  vorausgewählt, wo ein Jahreszyklus gewählt wird (Vorlagen, Aufgabenpakete, Galerie-Upload,
  Protokoll-Diagramme, Document Studio); die Auswahl erscheint nur bei mehr als einem Jahreszyklus.
  Wechsel auf der Seite Jahreszyklus; der Hauptzyklus lässt sich erst löschen, wenn ein anderer
  markiert ist. Migration `0511_cycle_primary`: bei einem Jahreszyklus dieser, bei mehreren der von
  den meisten Protokollvorlagen genutzte (bei Gleichstand der älteste); ohne Jahreszyklus wird keiner
  angelegt.
- **Vorlagen für Jahreszyklen.** Beim Anlegen (Seite Jahreszyklus und Assistent): Kalenderjahr
  (Stichtag 31.12.), Scharjahr (31.7.), Saison (30.6., Saison August bis Juni mit Sommerpause) und
  Vereinsjahr von GV zu GV (Stichtag frei), je mit passendem Namensmuster.
- **Vereinssprache und Kanton.** Unter Einstellungen › Organisation › Profil. Die Vereinssprache
  gilt für neue Personen, für Mails an Personen, die hocX noch nie geöffnet haben (z. B. Einladungen),
  und als Rückfall der Dokumentsprache. Der Kanton wird gegen die Regionen der OpenHolidays API
  geprüft und für Feiertage und Schulferien vorgeschlagen. Migration `0505_tenant_locale_region`.

**Mitglieder**

- **Mitglieder aus hitobito (MiData, jubla.db, cevi.db).** Unter Einstellungen › Externe Quellen
  verbindet ein Verein seine Schar bzw. Abteilung mit einem API-Schlüssel (nur lesend, verschlüsselt
  gespeichert, nur mit Zustimmung). hocX übernimmt Vorname, Nachname, E-Mail sowie Ein- und Austritt
  und gleicht sie regelmässig ab (6–24 h, dazu «Jetzt abgleichen»). Vorschau mit Zuordnung (sicher nur
  bei gleicher E-Mail und gleichem Namen, Geschwister mit Eltern-E-Mail nur als Vorschlag),
  Gruppen- und Rollenauswahl (Jubla: Leitungsteam voreingestellt, Kinder per Häkchen; Austritt-Rollen,
  Ehemalige und Versandadressen zählen nie), Entscheidungsliste für Konflikte, Austritte von Personen
  mit Login und unsichere Zuordnungen, Abzeichen «aus MiData/jubla.db/cevi.db» in der Mitgliederliste,
  Abschnitt in der Datenauskunft, Trennen ohne Löschen. Job `hitobito_sync`, Migration 0520,
  Betreiber-Variablen `HITOBITO_ENABLED`, `HITOBITO_EXTRA_HOSTS`. In allen Abos enthalten.
- **Mitglieder aus Excel importieren, mit Spaltenzuordnung.** Der Import unter Mitglieder nimmt neben CSV auch Excel-Dateien (.xlsx) an. hocX schlägt die Zuordnung der Spalten vor (Vorname/Prénom/Nome/First name, Nachname, Übername/Pfadiname, Firma, E-Mail/Courriel, Eintritt) und zeigt vor dem Import je Zeile, ob die Person neu ist, schon existiert (gleicher Name oder gleiche E-Mail) oder übersprungen wird. Neue Routen `POST /api/participants/import/preview` und `POST /api/participants/import` (Form-Feld `column_map`); `import-csv` bleibt als Alias.
- **Termine aus Excel importieren.** `POST /api/events/import-csv[/preview]` nimmt zusätzlich .xlsx an; Termine und Mitglieder nutzen denselben Import-Dialog (`components/import/column-mapping-modal.tsx`).

**Benachrichtigungen in der App**

- **Glocke mit Zähler und Seite «Benachrichtigungen».** Jede bestehende Benachrichtigung (neue und
  fällige Pendenzen, Abgaben, Bussen, Exporte, Importe, externe Quellen, Claude-Verbindungen,
  Sicherheitshinweise, Mitteilungen des Betreibers, neue AVV-Version, Zahlungserinnerungen) erscheint
  auch in hocX: Glocke oben rechts (neueste 8, Alle/Ungelesen, «Alle gelesen»), Seite mit Bereichen,
  Tagesgruppen und «Als gelesen/ungelesen markieren»; auf dem Smartphone unter «Mehr». Gleiche
  Ereignisse zur selben Sache werden zusammengefasst («3 neue Abgaben zu Lagerbudget»). Texte nennen
  nur Titel und Nötigstes, keine Daten anderer Personen. Nur die Person selbst sieht ihre Einträge;
  sie werden nach 90 Tagen gelöscht (Job `inbox_maintenance`).
- **Automatisch gelesen.** Wer eine Pendenz öffnet oder erledigt, eine Busse über den Link ansieht,
  einen Export herunterlädt, einen Import-Bericht öffnet, die AVV annimmt oder unter Profil ›
  Sicherheit vorbeischaut, hat die Benachrichtigung dazu gelesen - auch über den Link in der Mail.
  Wird die Sache gegenstandslos (Pendenz von jemand anderem erledigt oder gelöscht, Busse bezahlt
  oder storniert, Verbindung wieder aktiv), gilt der Eintrag als «Erledigt».
- **Kanal je Kategorie.** Unter Profil › Benachrichtigungen wählt jede Person je Kategorie «In hocX»,
  «E-Mail» oder beides. Bisherige Mail-Einstellungen bleiben unverändert, «In hocX» ist für alle
  eingeschaltet; Sicherheitshinweise und Mitteilungen des Betreibers kommen weiterhin immer per Mail.
  Mails zu genau einer Pendenz bzw. Busse verlinken direkt darauf. Für Vereins-Admins neu: «Speicher
  fast voll» (ab 80 % und 95 %, einmal je Stufe und Monat, aus der täglichen Speichermessung).

**Speicher**

- **Abo & Nutzung › Speicher.** Neuer Reiter für Vereins-Admins: Ring und Tabelle zeigen, wofür der
  Platz gebraucht wird (Fotos, Videos, Video-Kopien, Dateien, Protokoll-PDFs, Papierkorb, übrige) mit
  Anteil am Kontingent und freiem Platz, dazu woraus sich das Kontingent zusammensetzt (Abo und
  Speicherpakete), der Verlauf der letzten 12 Monate mit Prognose «Kontingent reicht noch etwa N
  Monate» und – bei einem auffälligen Monat – der Ursache («Der Sprung im Juli kommt vor allem von
  Fotos zum Termin «Sommerlager» (8.2 GB).»; Termin, Album, Abgabe, Protokoll, Cloud-Import oder
  Fotos, Titel nur, wenn die Person das Objekt sehen darf), der Schalter «Abspielkopien» mit aktuellem
  Stand und «Papierkorb öffnen». Die Speicher-Karte
  der Übersicht zeigt die drei grössten Kategorien, «Details →» und einen Hinweis, wenn das Kontingent
  fast voll ist (ab 85 %).
- **Adminportal › Speicher-Übersicht** (`/admin/storage-usage`): verbraucht, Kapazität, an Vereine
  verkauft (Summe der Kontingente aktiver Vereine), Überbuchung, Reichweite, Verlauf 12 Monate,
  Objektspeicher je Bereich und Datenbank, Vereine nach Anteil am Kontingent (Filter «Über 80 %»,
  Trend 30 Tage). Bei externem S3 «nutzungsbasiert» mit Kostenanzeige aus dem im Adminportal
  eingetragenen Preis je TB. Hinweise ohne Alarm: Reichweite kurz, mehr verkauft als Kapazität ×
  Faktor, Kapazität bzw. Preis fehlt. Speicher wird nicht bestellt (nur Anzeige).
- **Tägliche Speichermessung** (Job `storage_usage_sample`, job-worker) je Verein und Kategorie plus
  Plattform-Summen sowie die grössten Beiträge je Monat (Termin, Album, Abgabe, Protokoll,
  Cloud-Import, Fotos; nur IDs und Bytes); Aufbewahrung 400 Tage. Migration `0530_storage_usage_sample`.

**Claude**

- **Claude verbinden in fünf Schritten.** Der Assistent unter «Mein Profil › Verbindungen» führt neu
  durch Zweck und Laufzeit (mit Vorlagen wie «Protokolle zusammenfassen», «Lager planen»,
  «Jahresbericht schreiben»), Bereiche, Eingrenzen, Prüfen und freigeben sowie «In Claude verbinden».
  Die Vorschau «Was Claude sehen würde» zeigt laufend die echten Zahlen (nur was die Person selbst
  lesen darf) und was nie dabei ist. Nach dem Anlegen merkt die Seite selbst, sobald Claude verbunden
  ist. Smartphone-Ansicht mit Fortschrittsbalken, ganz per Tastatur bedienbar.
- **Neue Zustimmungsseite «Claude mit hocX verbinden»** (Design «Claude Zustimmung»): Bild Claude ⇄
  Organisation, angemeldetes Konto, drei Zusagen (nur lesen, keine Finanzen, jederzeit beenden), die
  gewählte Verbindung mit «Gültig bis» und den Bereichen als Liste (Smartphone eingeklappt), Ziel der
  Weiterleitung beim Knopf; eigene Zustände für mehrere Verbindungen, keine vorbereitete Verbindung,
  nicht freigeschaltet, abgelaufene Anfrage und gestoppte Weiterleitung. Auf dem Smartphone liegen
  «Verbinden» und «Abbrechen» fest unten.
- Backend: `GET /api/claude-access/me/connections/{id}/status` (schlanker Zustand der eigenen
  Verbindung, Rate-Limit 60/min) und `counts_only` für die Vorschau (nur Zahlen, eigenes Rate-Limit
  90/min). Der Bestätigungsdialog (Step-up) nennt den Grund der Aktion.
- **Claude: Originaldatei herunterladen.** Neues Werkzeug «Originaldatei herunterladen»
  (`photo_get_original_file`) für Layout und Druck: statt Bilddaten ein Download-Link zur
  unveränderten Datei (Pixel und Kodierung wie hochgeladen, bis 100 MB, `CLAUDE_ORIGINAL_FILE_MAX_MB`)
  mit Dateiname, Format, Grösse und Pixelmassen. Standort, Seriennummer, Kamera und Besitzer werden
  weiterhin entfernt, aber verlustfrei auf Blockebene und gestreamt (JPEG, PNG, WebP; andere Formate
  werden abgelehnt). Der Link gilt 10 Minuten und einmal, ist an Verbindung und Foto gebunden und
  prüft beim Abruf dieselben Rechte und Freigaben (Originale-Schalter, Default-Deny); er zählt zum
  Tageslimit für Originale, ungenutzt abgelaufene Links werden zurückgebucht. Zugriffsprotokoll mit
  Ausgabe, Download und Verfall (neues Ergebnis «Verfallen»); offene Links unter «Zugangslinks».
  Connector-Endpunkt `GET /download/{token}` (Rate-Limit, kein Caching, `attachment`), Migration
  `0555_claude_original_link`.
- **Claude findet Fotos nach Termin.** «Fotos suchen» filtert neu nach Termin (`event`: Teil des
  Titels, `event_id`, `event_date`), die Freitextsuche trifft zusätzlich Termin-Titel, und jedes
  gelieferte Foto bringt seinen Termin mit (ID, Titel, Datum), sofern verknüpft (Galerie-Upload,
  Abgabe zu einem Termin, Protokoll zum Termin). Der Termin-Bezug gibt nichts frei, was die Verbindung
  nicht ohnehin zeigt; Termin-Angaben nur mit Leserecht auf Termine und Obergrenze der Organisation «Termine»
  (mit Bereich «Termine» in der Verbindung nur dort freigegebene Termine), Titel maskiert.
- **Claude: Cloud-Importe auch bei den neuen Werkzeugen gesperrt.** Die Cloud-Import-Sperre aus 1.10.2
  (Standard blockiert, Freigabe je Verbindung für Microsoft, Dropbox und WebDAV, Google nie) gilt auch
  für «Originaldatei herunterladen» (Ausgabe und Abruf des Links), die Termin-Suche und die Freigabe
  «Alle Fotos»/«Alle Dateien»; der Schalter steht im neuen Assistenten im Schritt «Eingrenzen» bei
  Fotos und Dateien und in der Zusammenfassung.

**Smartphone und Export**

- **Mein Profil auf dem Smartphone:** Auf Handy und Tablet ist «Mein Profil» jetzt ein Einstieg mit
  Person und allen Bereichen als Liste (Angaben, Benachrichtigungen, Sicherheit, Verbindungen, Meine
  Daten), «Abmelden» ganz unten. Jeder Bereich ist ein eigener Bildschirm mit «‹ Profil»; erreichbar
  auch über die Profilkarte unter «Mehr». Am Computer bleibt die Profilseite unverändert.
- **Verbindungen auf dem Smartphone:** oben, was aktiv ist (Geräte, Kalender-Abos, Claude) mit
  Zustand und letztem Abruf, darunter, was sich einrichten lässt. Ein Gerät öffnet eine eigene
  Ansicht mit Inhalt, Optionen, neuem Passwort und Widerrufen (Rückfrage als Blatt von unten).
- **Sicherheit auf dem Smartphone:** zweiter Faktor, angemeldete und bekannte Geräte als Listen mit
  «Dieses Gerät», Passwort ändern im Dialog, Sicherheitsaktivität als eigene Ansicht.
- **Kalender-Abo auf dem Smartphone** als Assistent in zwei Schritten: Inhalt und Optionen (Standard
  «nur Titel und Datum»), dann Kalender-App wählen, direkt öffnen, Anleitung und Abo-Adresse.
- **Termine › Export mit Filtern:** Der Export-Dialog fragt wie bei den Pendenzen zuerst «Welche
  Termine?» – Zeitraum (kommende, vergangene, von–bis), Jahreszyklus, Tags, Kategorien, Ferien &
  Feiertage, abgesagte Termine und einzelne Termine zum Abwählen; die Anzahl passender Termine steht
  live im Dialog. Vorbelegt sind die Filter, die auf der Terminseite gerade gesetzt sind. PDF, CSV,
  Excel und Kalenderdatei (.ics) enthalten nur noch die gewählten Termine (bisher immer alle);
  der Server prüft den Filter streng (ungültige Werte: 422, fremde Zyklen: 404). Auf dem Smartphone
  gibt es den Export neu oben auf der Terminseite (Dokument-Symbol neben der Suche).

**Abgaben**

- **Abgaben: Hinweis, wenn eine Abgabe zurzeit nicht in der Abgabebox steht.** Die Abgabenliste
  (Desktop und mobil) zählt je Abgabe, wie viele Elemente die Abgabebox heute anbietet und warum die
  übrigen fehlen (Zeitfenster beginnt später, abgelaufen, von Hand geschlossen) - mit derselben Regel
  wie die Abgabebox (Paritätskatalog `backend/tests/fixtures/submission_window_parity.json`).
  Beginnt das Fenster später, steht «Öffnet am …» an der Abgabe; ist nichts mehr einreichbar und
  öffnet auch nichts mehr, zählt sie nicht mehr als offen, sondern steht unten im Reiter «Offen» in
  der Gruppe «Zeitfenster abgelaufen» (nicht automatisch geschlossen), mit «Zeitfenster bearbeiten».
  Gilt für Termine (auch mit Zyklus), Listen mit Stichtag und Einzelabgaben. Ebenso erkennt die
  Liste Abgaben ohne passende Elemente (z. B. kein Termin mit dem Tag im gewählten Zyklus), Abgaben
  ohne aktiven Abgabe-Link (mit «Link zuordnen» bzw. «Links verwalten») und, als dezenten Hinweis,
  Elemente, die nach dem Zurückziehen nur noch über den persönlichen Link erreichbar sind. Die
  Knöpfe öffnen das Formular direkt beim passenden Abschnitt.

**Pendenzen**

- **Bussen-Vorschau im Dialog «Pendenz bearbeiten».** Unter der Bussen-Regel zeigt eine Karte, ab
  wann und wie viel Busse anfällt: vor der Fälligkeit «Erste Busse am …» mit den nächsten Stufen,
  bei einer laufenden Busse den Stand heute mit erreichten und nächster Stufe, nach dem Erledigen
  den eingefrorenen Betrag. Die Zahlen kommen aus derselben Rechnung, die beim Erledigen bucht
  (neues Feld `fine_preview` an `GET /protocol-todos/{id}/fine` und der Vorschau); sichtbar sind wie
  bisher nur eigene Beträge bzw. alle mit «Persönliche Auswertungen» oder «Finanzen verwalten».
  Auch im mobilen Pendenz-Sheet.

**Rechtliches**

- **Beigezogene Dienstleister: Hinweis zeigt, was sich ändert.** Informiert der Betreiber über eine neue
  Liste der beigezogenen Dienstleister, sehen die Vereins-Admins im Hinweis beim Öffnen (und in der
  E-Mail) die Einträge, die seit der letzten Mitteilung neu sind, geändert wurden oder entfallen,
  dazu Stichtag, Text des Betreibers und Link zur ganzen Liste. Auf dem Smartphone als Bottom-Sheet.
  Jede Mitteilung hält dafür eine Momentaufnahme der Liste fest (Migration 0545); das Adminportal
  zeigt vor dem Versand eine Vorschau des Hinweises. Unter Einstellungen › Datenschutz › Vertrag &
  Hinweise führt ein Link zur aktuellen Liste.
**Zusammenspiel**

- **Speicher, hitobito, Einrichtung und Export greifen ineinander.** Die tägliche Speichermessung löst
  «Speicher fast voll» in der App aus (80 % und 95 %, je Stufe und Monat einmal, nur Konten mit `settings.manage`). hitobito verlangt im Modus
  «Assistent» wie Import und Einladung zuerst den angenommenen AVV (Vorschau, Übernehmen,
  Entscheidungen, Fortsetzen; `409 dpa_required`), der Abgleich-Job überspringt solche Vereine. Der
  Assistent öffnet im Schritt «Mitglieder» direkt den Dialog «Mitglieder aus hitobito verbinden». Der
  Termin-Export wählt ohne Zyklus der Seite die aktuelle Periode des Hauptzyklus vor.

### Geändert

- **Begriffe Jahreszyklus und Stichtag.** Die Seite «Arbeitsjahr» heisst jetzt «Jahreszyklus»;
  «Reset-Tag/Reset-Monat» heissen «Stichtag», in allen Sprachen, in der Hilfe und in der Doku.
- Claude-Werkzeug «Foto in voller Qualität» heisst im Protokoll «Original ansehen»; die
  Beschreibung nennt die Grenze (ca. 5 MB/8000 px, sonst verkleinert) und verweist für unveränderte
  Dateien auf «Originaldatei herunterladen». Datenschutzerklärung und Doku (Claude-Zugriff) ergänzt.
- **Claude-Zugriff: standardmässig nichts freigegeben.** Ein gewählter Bereich zeigt Claude nichts,
  bis ausdrücklich etwas freigegeben ist (Vorlagen, Alben oder einzelne Fotos, «nur meine»/Tags bei
  Pendenzen, Termin-Tags, einzelne Dateien, Abgaben) oder bewusst «Alle …» mit Warnhinweis. Quelle,
  Tags und Zeitraum grenzen nur noch ein. Das gilt im Connector und in allen Werkzeugen (leer =
  keine Treffer, auch über bekannte IDs), in der Vorschau und beim Speichern
  (`claude_area_without_release`). **Bestehende Verbindungen bleiben gleich wirksam:** Migration
  0550 übersetzt «keine Auswahl» in ausdrücklich «Alle …»; die Liste zeigt sie mit «Weit offen –
  jetzt eingrenzen».
- Filter im Assistenten als Chips statt Auswahllisten (bei vielen Werten weiter mit Suche); vom Verein
  erzwungene Vorgaben (Namen ausblenden, keine Originale) erscheinen als Schloss statt als
  gesperrter Schalter. Das Beispielprotokoll der alten Vorschau entfällt.
- **Assistent «Termine und Pendenzen auf dem Gerät»:** Fortschrittsbalken, Gerät und Inhalt als
  Karten (dieses Gerät vorgewählt), Anzahl der passenden Termine und Pendenzen, Umfang als Auswahl,
  Abhaken mit Schloss, wenn die Organisation es sperrt oder die Person keine Pendenzen erledigen darf
  (neu `GET /api/caldav-write-policy`, Recht `meetings.read`), «Später fertigstellen» bis zum ersten
  Abruf und danach eine Abschlussseite, was jetzt auf dem Gerät steht. Auf dem Smartphone als ganzer
  Bildschirm.
- **Öffentliche Website im Design «Landing Page v3».** Kürzere Startseite: neuer Hero («Von der
  Sitzung zum fertigen Protokoll»), Hinweis auf den Claude-Zugriff (nur wenn buchbar), Faktenleiste,
  Abschnitt «Warum hocX», Preise weiter oben, Produkt-Tour mit sechs Reitern (Abgabebox und
  Echtheitsprüfung jetzt als Reiter), neuer Abschnitt «Im Alltag» (Termine und Pendenzen im Kalender,
  Kasse & Bussen, Claude), «Und vieles mehr, in jedem Abo», kürzere Fragen. Die Kundenleiste «Im
  Einsatz bei» bleibt. Die Liste «Neu in hocX» steht nur noch auf der Seite «Neuigkeiten». Abschnitte
  und Punkte zu buchbaren Funktionen erscheinen wie bisher nur, wenn der Preiskatalog sie enthält.
- **«Beigezogene Dienstleister»** heisst die öffentliche Liste der Unterauftragsbearbeiter jetzt auf
  der Website (Seitentitel, Links, Verweis in Datenschutzerklärung und Nutzungsbedingungen; Inhalt der
  Rechtstexte unverändert; en/fr/it entsprechend).
- **Anmeldung im neuen Design.** Anmelden, zweiter Schritt (Passkey, Code aus der App, Code per
  E-Mail, Methode wählen), «Konto absichern» mit Aufschub, Authenticator-App verbinden, «Passwort
  vergessen» und neues Passwort sind neu gestaltet: auf dem Computer eine ruhige Karte, auf dem Handy
  der ganze Bildschirm mit dem Hauptknopf unten im Daumenbereich. Codes gehen in ein einziges Feld
  (Einfügen und automatisches Ausfüllen aus Mail oder App), das Passwort lässt sich anzeigen, auf dem
  Handy öffnet ein Knopf die Authenticator-App direkt. Abläufe und Sicherheitsregeln sind unverändert.
- **«Beigezogene Dienstleister» auch in der App.** Popup, E-Mail, Benachrichtigung, Einstellungen,
  Adminportal (Rechtliches, Systemstatus, Mail-Protokoll) und Admin-Suche sagen «Beigezogene
  Dienstleister» (en Engaged service providers, fr Prestataires mandatés, it Fornitori incaricati);
  im Rechtstext und im AVV bleibt der Rechtsbegriff.
- **«Organisation» statt «Verein».** App, Adminportal, Mails, Dokumenttexte, Website und
  Benutzerdoku sagen «Organisation» (en organisation, fr organisation, it organizzazione); die
  Jahreszyklus-Vorlagen heissen «Scharjahr (Jugendverband)» und «Geschäftsjahr». Rechtstexte bleiben
  bis zur fachlichen Prüfung unverändert. Neu prüft `scripts/check-terminology.py` (Liste
  `i18n/terminology.json`) in CI und Pre-Commit, dass der alte Begriff nicht zurückkommt.
- **Landingpage:** Der Hinweis im Hero nennt wieder automatisch die Neuheit der letzten veröffentlichten
  Version (website/content), die Fragen «Zählen alle Mitglieder zum Benutzerlimit?» und «Wie schützt
  hocX Fotos von Kindern?» sind zurück.

### Sicherheit

- Excel-Dateien werden nie gespeichert und nur in einem eigenen Kindprozess gelesen (openpyxl `read_only`, nur Werte; bereinigte Umgebung, Speicher-, CPU- und Zeitlimit, keine Dateischreibrechte). Vorab prüft hocX Magic-Bytes (ZIP), Grösse (5 MB) und das ZIP-Verzeichnis gegen ZIP-Bomben; höchstens 2000 Datenzeilen, 50 Spalten und 20 Tabellenblätter. Der Termin-Import hat damit neu ebenfalls eine Grössengrenze von 5 MB.

### Behoben

- Adminportal › Sicherheit › Vorfälle: Ein Klick auf einen Vorfall öffnet das Detail jetzt sichtbar. Bisher lag es bei Fensterbreiten um 1280–1440 px rechts neben der Liste ausserhalb des Bildes, und nur die Vorfall-Nummer war anklickbar. Die ganze Zeile öffnet das Detail, der Fokus springt hinein (Escape schliesst und führt zurück zur Zeile); bei wenig Platz steht das Detail über der Liste, breit als mitlaufende Spalte. «Übernehmen» und neu «Abschliessen» stehen oben im Detail (Bestätigung weiterhin per Passkey); der Schliessen-Knopf des Detail heisst «Detail schliessen», um ihn vom Abschliessen des Vorfalls zu unterscheiden.

## [1.10.2] - 2026-12-02

### Wichtig beim Update

- **Admin-Konsole nach dem Update von 1.9.0:** Seit 1.9.1 nahm das Admin-Gate die Sitzungsprüfung des
  Admin-Frontends nicht mehr an, jede Konsolen-Seite zeigte nach der Anmeldung nur «Verbindung
  unterbrochen». Neu gilt die Einstellung `ADMIN_FRONTEND_HOSTS` (Standard `admin-frontend`, nichts zu
  tun). Einen Workaround `TRUSTED_PROXY_HOSTS=traefik,admin-frontend` in `.env` bitte entfernen: er
  lässt das Admin-Frontend zusätzlich als Proxy für die Client-IP gelten. Der Deploy warnt davor und
  nennt den Befehl zum Bereinigen.
- Meldet der Deploy «Spuren der Dev-Compose» (`backend/storage`, `backend/storage-local`,
  `backend/abgabebox-storage`, `backend/traefik_dynamic`), wurde auf dem Server ein Dev-Stack
  gestartet: die genannten Ordner als root entfernen und produktiv nur `scripts/deploy.sh` verwenden.
- **Claude-Zugriff und Cloud-Importe:** Keine Verhaltensänderung für bestehende Verbindungen – Fotos
  und Dateien aus Cloud-Importen (Google Fotos/Drive, OneDrive/SharePoint, Dropbox, WebDAV) bleiben
  für Claude blockiert. Neu kann ein Mitglied Importe aus Microsoft, Dropbox und WebDAV je Verbindung
  ausdrücklich freigeben (gilt als Erweitern: Bestätigung und Hinweis-Mail); Importe aus Google Drive
  und Google Fotos gehen nie an Claude. Datenschutzerklärung (Abschnitte «Google-Daten»,
  «Microsoft-, Dropbox- und WebDAV-Daten», «Claude-Zugriff») entsprechend präzisiert, Stand
  2. Dezember 2026.

- **Speicher der Datenbank:** Das Limit des db-Containers steigt von 1536 MB auf 3 GB (`DB_MEM_LIMIT`,
  dazu `DB_SHARED_BUFFERS` 768MB, `DB_EFFECTIVE_CACHE_SIZE` 2GB, `DB_WORK_MEM` 16MB – nur gemeinsam
  ändern), der Claude-Connector auf 1280 MB. Empfohlen bleiben 16 GB Host-RAM; ohne Swap genug RAM frei
  halten (RUNBOOK «Speicher und OOM»). Ein gesetzter Wert in der `.env` geht vor.

### Behoben

- **Admin-Konsole nicht erreichbar (1.9.1 bis 1.10.1):** Das Admin-Gate akzeptiert den Host der
  Admin-Domain wieder vom Admin-Frontend (`ADMIN_FRONTEND_HOSTS`), weiterhin nur mit Gate-Secret; die
  Client-IP-Regel (`TRUSTED_PROXY_HOSTS`) bleibt unverändert eng. Lehnt das Backend die Prüfung der
  Admin-Sitzung ab, zeigt die Konsole «Admin-Sitzung konnte nicht geprüft werden» statt
  «Verbindung unterbrochen». Der Deploy prüft neu «Admin: Konsole ohne Anmeldung leitet zur
  Anmeldung», die CI meldet sich in der Release-Topologie (Traefik, getrenntes Admin-Frontend) echt an.
- **Backend-Start nach fremd geschriebener Traefik-Datei:** Gehört `infra/traefik/dynamic/tenant-domains.yml`
  nicht mehr dem Backend (z. B. nach einem versehentlichen Start mit der Dev-Compose), brach der Start
  ab. Das Backend startet jetzt mit dem bestehenden Stand, meldet den Fehler im Fehlerprotokoll und
  zeigt im Systemstatus die neue kritische Prüfung «Routing-Datei der Mandanten-Domains» (mit Alarm),
  bis `scripts/deploy.sh` Besitzer und Rechte repariert und verwaiste Zwischendateien entfernt.
- **Claude: Originalfotos parallel abgerufen ergab «Interner Fehler»:** Ruft Claude mehrere Fotos
  gleichzeitig ab, hielt jeder Aufruf seine Datenbankverbindung, während das Bild aus dem
  Objektspeicher geladen und verarbeitet wurde – der Verbindungspool des Connectors lief voll. Bilder
  werden jetzt erst nach allen Prüfungen und ohne gehaltene Verbindung geladen; auch das Laden zählt
  zu den Bildplätzen (vorher lagen alle wartenden Bilder schon im Speicher). Ist kein Bildplatz oder
  keine Verbindung frei, antwortet hocX nach höchstens 10 Sekunden «hocX ist gerade ausgelastet, bitte
  gleich nochmals versuchen» (Zugriffsprotokoll: «Ausgelastet») statt eines internen Fehlers. Die
  Werkzeugbeschreibung bittet Claude, Originale nacheinander abzurufen.
- **Claude: Fehlgeschlagene Bildabrufe zählen nicht mehr gegen das Tageslimit:** Wird ein Bild oder
  Original nicht ausgeliefert (ausgelastet, nicht ladbar, unlesbar, zu gross), wird die Reservierung
  für «Bilder/Originale pro Tag» zurückgebucht. Ausgelieferte Bilder zählen immer.
- **Datenbank wegen Speichermangel neu gestartet (Prod 2.12.2026):** Der db-Container lief mit 1536 MB an
  sein Limit, der Kernel beendete einen Postgres-Prozess (danach kurz «recovery mode», fehlende
  Vorschaubilder). Neues Standardlimit 3 GB mit passenden Postgres-Parametern; ein CI-Test prüft, dass
  die Verbindungspools aller Dienste (≈95) unter `max_connections` (150) minus Reserve bleiben.
- **Speicherwarnung vor dem OOM:** Systemstatus und ntfy warnen bei Container-Speicher (ohne Page-Cache)
  schon ab 85 % des Limits und melden ab 95 % kritisch, zusätzlich zur OOM-Meldung. Schwellen per
  `CONTAINER_MEMORY_WARNING_RATIO` / `CONTAINER_MEMORY_CRITICAL_RATIO`.
- **Claude-Connector:** Verbindungspool 6 statt 4 und Speichergrenze 1280 MB statt 768 MB (zwei
  Bildplätze mit je bis rund 450 MB beim Neukodieren eines 40-MP-Originals, gemessen).
- **Claude-Verbindung, Fotofilter:** Ohne gewählte Quelle zeigte das Feld «Alle Quellen», es gelten
  aber nur Galerie-Upload und Bild im Protokoll – Fotos aus der Abgabebox sind nur dabei, wenn die
  Quelle ausdrücklich gewählt ist. Das Feld nennt jetzt diese Standardquellen.
- **Claude-Verbindung, Quelle «Abgabebox» bei Fotos und Dateien:** Die Quelle liefert nur Dateien aus
  den im Bereich Abgaben einzeln gewählten Abgaben (ohne gewählte Abgabe nichts). Filter und
  Zusammenfassung der Verbindung sagen das jetzt und nennen die gewählten Abgaben.
- **Claude-Zugriff: Cloud-Importe sichtbar blockiert, Freigabe je Verbindung:** Die Sperre für
  Fotos und Dateien aus Cloud-Importen war fest und nirgends zu sehen. Sie bleibt Standard (auch für
  bestehende Verbindungen), ist jetzt aber im Verbindungsdialog (Fotos und Dateien), in der
  Zusammenfassung «Filter anzeigen» und im Claude-Überblick als «Cloud-Importe: blockiert» bzw.
  «freigegeben» sichtbar. Der neue Schalter «Cloud-Importe (Microsoft, Dropbox, WebDAV) freigeben»
  warnt vor Personendaten Dritter; Google-Importe bleiben wegen der Google-API-Bedingungen
  («Limited Use») immer gesperrt, auch in der Einzelauswahl.
- **Foto-Details nach einem Datei-Import:** Statt «über Upload mit N Dateien» steht «über Datei-Import
  aus <Anbieter> (N Dateien)» (ZIP/Ordner: «über Datei-Import»), die Herkunft zeigt bei Cloud-Anbietern
  «Cloud-Import (<Anbieter>)» statt «Direkt hochgeladen».

## [1.10.1] - 2026-12-02

### Wichtig beim Update

- **Protokolle mit Buchungen lassen sich nicht mehr löschen.** Hat ein Protokoll Buchungen in der
  Kasse (im Protokoll erfasst oder aus dort kassierten Bussen), lehnt hocX das Löschen mit einer
  verständlichen Meldung ab; die Buchungen bleiben erhalten. Wer das Protokoll trotzdem löschen will,
  lässt die Buchungen zuerst in der Kasse entfernen. Die Migration 0493 läuft beim Update automatisch.

### Sicherheit

- **Kasse:** Protokoll löschen konnte Buchungen der Kasse mitnehmen. Buchungen bleiben jetzt immer
  erhalten (siehe oben); auch ein gleichzeitiges Kassieren oder Buchen wird abgewartet.
- **Kassenbuch und Bussenliste:** Namen gebüsster Personen und Bussen aus nicht lesbaren Protokollen
  erscheinen nur noch für Konten mit dem passenden Recht, auch nach dem Abschluss eines Protokolls
  und im Document Studio.
- **Document Studio:** Hochgeladene Schriften werden nur noch als echte TTF/OTF-Datei angenommen
  (andere Schrift-Container werden abgelehnt), was das Backend vor übergrossen Entpack-Vorgängen schützt.
- **Mandant löschen:** Dateien, die während der Löschung eines Mandanten hochgeladen werden, bleiben
  nicht mehr im Speicher zurück.
- **Claude-Zugang:** Eine gesenkte Obergrenze der Laufzeit gilt auch für Verbindungen, die im selben
  Moment angelegt oder geändert werden.

### Behoben

- **Eigene Domains: Routing-Datei bei gleichzeitigen Änderungen.** Liefen zwei Domain-Änderungen (oder Abo-/Modulwechsel) gleichzeitig, konnte die Routing-Datei mit einem älteren Stand überschrieben werden: eine gelöschte Domain blieb erreichbar, eine frisch bestätigte fehlte bis zur nächsten Änderung. Die Datei wird jetzt nacheinander neu geschrieben (#207).
- **Tag-Einstellungen:** zwei kurz nacheinander gespeicherte Änderungen an verschiedenen Tags überschreiben sich nicht mehr gegenseitig (#208).
- **Aufbewahrungsfristen:** zweimal gleichzeitiges erstes Speichern (Doppelklick, zwei Admins) ergibt keinen Serverfehler mehr (#209).
- **Adminportal: Speicherkontingent.** Gleichzeitige Änderungen an Plan-Speicher, Speicherpaketen oder Katalog-Import führen das Kontingent eines Mandanten nicht mehr mit einem veralteten Stand nach (#210).
- **Domain-Prüfung:** wird eine Domain während ihrer Prüfung entfernt, bricht der Prüflauf nicht mehr ab; die übrigen Domains werden weiter geprüft (#211).
- **Echtheitsprüfung:** ein zweiter gleichzeitiger Bestätigungsantrag wird sauber abgelehnt statt mit Serverfehler, und ein Antrag während einer direkten Bestätigung bleibt nicht offen an der bestätigten Organisation hängen (#212).
- **Adminportal Cashflow:** «Neu berechnen» ändert keine Forderung mehr, die gleichzeitig als bezahlt markiert wurde (#213).
- **Adminportal, Jobs:** Der Dienst «media-worker» (Videoverarbeitung) erscheint in der Job-Übersicht beschriftet statt als Übersetzungsschlüssel (Nachtlauf #214).
- **Adminportal, Systemstatus:** Haben in der letzten Minute keine Prozesse Messwerte gemeldet (z. B. direkt nach einem Neustart), zeigen «Auslastung der Dienstprozesse» und «Live-Zusammenarbeit» einen Hinweis statt des Übersetzungsschlüssels (Nachtlauf #215).
- **Adminportal, E-Mail-Protokoll:** Alle Mail-Arten des Benachrichtigungskatalogs sind beschriftet und im Filter «Art» wählbar; 18 Arten (u. a. Sicherheits-, Import-, Claude- und Pflichtmitteilungen) standen bisher als Rohcode da (Nachtlauf #216).
- **Adminportal, Zeitpunkte als Kalendertag:** Schutzfrist eines Sicherungspunkts (Anzeige und Datumsfeld), «seit» im Betriebsverlauf und die Datumskachel einer geplanten Wartung (Screenreader) zeigen den Schweizer Kalendertag statt des UTC-Tags; zwischen Mitternacht und 01:00/02:00 stand bisher der Vortag (Nachtlauf #217).
- **Adminportal, Speicher und Systemstatus:** Vor der Erstmigration auf das lokale S3 (Grund «initial_target») steht «Ziel der Erstmigration» statt eines Übersetzungsschlüssels bzw. «Status unbekannt» (Nachtlauf #218).
- **Adminportal, Datei-Importe:** Der Tag der Kennzahlen erscheint als TT.MM.JJJJ statt ISO-Datum, und «Abbrechen» nennt für Screenreader die Organisation der Zeile (Nachtlauf #219).
- Document Studio: Name und Dateiname beim Hochladen von Bildern/Schriften sowie Dateinamen im Word-Import werden von Steuerzeichen bereinigt und in der Länge begrenzt; ein NUL-Zeichen ergab zuvor einen Serverfehler. Zu tief verschachtelte Tabellen-Zuordnungen im Word-Import ergeben 400 statt 500.
- Terminfilter: unendliche Zahlen («Infinity», «1e999») in Grenze, Fenster oder Zyklus-Versatz fallen auf den Standard zurück statt Kalender-Export, Vorschau und PDF mit einem Serverfehler abzubrechen.
- Konten: Anlegen eines Kontos mit ungültiger Login-Adresse (und im Adminportal Austritt vor Eintritt) antwortet mit 400 und verständlicher Meldung statt 500.
- Konten/Personen: ein ausdrückliches `null` für Sprache, Login oder Benachrichtigung ohne Login zählt wie Weglassen statt eines Datenbankfehlers.
- Personen und Konten: E-Mail-Adressen sind beim Speichern auf 320 Zeichen begrenzt (422 bzw. Fehlerzeile im CSV-Import statt Datenbankfehler).
- Einladungen: eine ungültige gespeicherte E-Mail-Adresse wird sofort mit verständlicher Meldung abgelehnt (in Mehrfachaktionen als eigener Grund), statt eine offene Einladung ohne Versand anzulegen, die einen Platz im Benutzerlimit belegt.
- Finanzen/Bussen: Buchungen anlegen, ändern oder löschen sowie Bussen kassieren, wiedereröffnen,
  löschen oder wiederherstellen, während gleichzeitig das Protokoll abgeschlossen wird, warten jetzt auf
  den Abschluss und werden danach wie bei einem abgeschlossenen Protokoll abgelehnt. Bisher konnten sie am
  Einfrieren vorbei schreiben.
- Finanzen: ein Konto, das während einer Änderung der Vereinswährung angelegt wird, bekommt die neue
  Währung statt der alten.
- Finanzen: wird eine Buchung oder ein Konto gleichzeitig von zwei Personen bearbeitet und gelöscht,
  antwortet der zweite Request mit «nicht gefunden» statt mit einem Fehler bzw. einem doppelten
  «gelöscht» im Protokoll.
- Bussen: «Entschuldigen» löscht keine Busse mehr, die im selben Moment kassiert wurde (die Buchung
  blieb sonst ohne Busse im Konto).
- Pendenzen-Bussen: «Neu rechnen» ersetzt keine gleichzeitig kassierte Busse mehr (die Person schuldete
  sonst denselben Betrag doppelt).
- Bussentarife: gleichzeitiges Anlegen oder Löschen von Tarifen ergibt keinen Fehler mehr und lässt den
  Verein nicht ohne Standardtarif zurück.
- Abhängigkeiten (Patch-Updates, Lockdateien mit `./scripts/lock-python-deps.sh` neu erzeugt):
  fastapi 0.163.1, SQLAlchemy 2.1.9, python-multipart 0.0.34 (fehlerhaftes Padding nach einer
  Boundary ergibt einen Parse-Fehler statt Teil-Daten), boto3 1.44.4, maxminddb 3.3.0 (beschädigte
  GeoIP-Datenbank ergibt einen Lesefehler statt falscher Werte), numpy 2.5.5 (Foto-Analyse-Worker).

## [1.10.0] - 2026-12-01

Feature-Version 1.10.0: Videos in Freigaben, Import und Abgabebox, Claude liest auf Wunsch auch
Pendenzen, Termine, Dateien und Abgaben, Termine und Pendenzen gemeinsam auf dem Gerät, Login-Adressen
erst nach Bestätigung, Aufgabenpakete mit Vorlagen, neu gestaltete Seiten «Datenschutz», «Externe
Quellen» und «Aufgabenpakete», Rechtliches (AVV-Hinweis, Verzeichnis der Datenschutzverletzungen) und
Ausbau des Adminportals. Enthält alle Korrekturen aus 1.9.1.

### Neu

**Videos**

- **Videos in öffentlichen Freigabe-Links.** Ein Link auf Fotos/Alben spielt Videos direkt im Browser
  ab (abspielbare Fassung, Vollbild-Ansicht mit Standbild und Dauer). Datum und Kamera blendet der
  Link nach seiner Einstellung aus; den Standort enthält ein Video im Link nie. Videos mit
  Telemetriespuren oder unklaren Metadaten (und Videos von vor 1.10, wenn der Link etwas ausblendet)
  laufen über eine bereinigte Fassung, die beim Anlegen des Links vorbereitet wird (Seite zeigt «wird
  vorbereitet»). «Alle herunterladen» nimmt Videos bis 2 GB ins ZIP auf, grössere einzeln.
- **Videos im Datei-Import.** ZIP/Takeout, Ordner-Upload, OneDrive/SharePoint, Google Drive,
  Google Fotos (erst wenn Google das Video fertig verarbeitet hat), Dropbox und WebDAV übernehmen
  MP4/M4V/MOV bis 1 GB wie der Galerie-Upload (Standort entfernt, Virenprüfung). Neue Dateitypen «Nur
  Videos» und «Bilder und Videos» für Auftrag und Regeln; «Nur Bilder» bleibt «nur Fotos». Datum- und
  Album-Regeln gelten auch für Videos; das Video eines Live Photos wird nicht doppelt importiert. Auch
  ZIPs im Galerie-Upload nehmen Videos jetzt auf.
- **Videos in der Abgabebox.** Über den öffentlichen Abgabelink lassen sich auch Videos (MP4, M4V,
  MOV, bis 1 GB je Video) einreichen. Neu je Abgabe «Max. Grösse je Video» (1–1024 MB), Schalter
  «Videos annehmen» und Dateigruppe «Videos». Neue Abgaben nehmen Videos an, sofern die Endung erlaubt
  ist; **bestehende Abgaben erst, wenn ein Admin «Videos annehmen» einschaltet** (Bestandsschutz). Der
  Standort wird immer entfernt (mit «Standort mitsenden» nur für Standortberechtigte wieder
  eingesetzt), grosse Videos werden wie Galerie-Videos auf Viren geprüft; danach erscheinen sie unter
  Fotos und auf der Abgabe-Seite wie Galerie-Videos. Migration `0410_abgabebox_videos`.

**Claude-Zugriff (Schritt 2)**

- **Pendenzen, Termine, Dateien und Abgaben.** Neben Protokollen und Fotos können Vereine jetzt auch
  diese Bereiche für Claude freigeben (Obergrenze je Bereich, Standard aus), und Mitglieder grenzen
  jede Verbindung weiter ein: Pendenzen (nur eigene, nur offene, Tags; nie Bussen, nie aus
  Protokoll-Entwürfen), Termine (Zeitraum, Tags; nie Personenlisten, nur ihre Anzahl), Dateien
  (Quelle, Tags, Zeitraum oder einzelne Dateien; nur der extrahierte Text, nie die Originaldatei, nie
  Protokoll-PDFs und nie Dateien aus Cloud-Importen) und Abgaben (nur einzeln gewählte Aufträge).
  Namensmaskierung je Bereich, vom Verein erzwingbar. Sieben neue, nur lesende Werkzeuge
  (`todos_list`, `events_list`, `files_search`, `file_get_text`, `submissions_list`,
  `submission_get`, `submission_file_get`) mit Nachprüfung, Zugriffsprotokoll und Mengenlimits wie
  bisher. Zum Anlegen/Erweitern genügt eines der Leserechte `meetings.read`, `photos.read`,
  `files.read` oder `submissions.read`.
- **E-Mails zum Claude-Zugriff.** Die Person bekommt eine Mail bei neuer und bei erweiterter
  Verbindung, bei Widerruf (durch die Verwaltung oder wegen Token-Wiederverwendung) und 7 Tage vor dem
  Ablauf. Erreicht eine Verbindung ein Tageslimit, bekommen die Vereins-Admins einmal pro Tag und
  Verbindung einen Hinweis (neue, abschaltbare Kategorie «Claude-Zugriff (Verwaltung)»). Der
  Systemcheck `claude_connector` warnt bis zum Tageswechsel, ntfy meldet das Erreichen einmal.
- **Claude-Zugriff im Personenexport**: eigene Verbindungen (ohne Tokens) und eigenes
  Zugriffsprotokoll, verschlüsselt wie bisher.
- **Datenschutzerklärung: Abschnitt «Claude-Zugriff»** (Funktion, Rollen, Ausschlüsse, Protokoll und
  Fristen; Fristen auch unter «Aufbewahrung»).

**Termine, Pendenzen, Aufgabenpakete**

- **Termine und Pendenzen auf dem Gerät (ein Konto je Gerät).** Die Verbindung «Pendenzen in Apple
  Erinnerungen» wird zu «Termine und Pendenzen auf deinem Gerät»: dasselbe CalDAV-Konto liefert neben
  der Liste «hocX – Pendenzen (…)» auch den Kalender «hocX – Termine (…)» (nur lesend). Filter je Gerät
  wie beim Kalender-Abo (Tags, Ferien & Feiertage), sichtbar nur mit `meetings.read`. Der Assistent
  führt in vier Schritten durch die Einrichtung (Profil/QR-Code für Apple, Server/Benutzer/Passwort
  für DAVx⁵/Thunderbird); je Gerät lassen sich Termine und Pendenzen ein- und ausschalten. Der
  Abo-Link für Google Kalender/Outlook bleibt unter «Weitere Möglichkeiten». Migration
  `0475_caldav_events`.
- **Aufgabenpakete: mehrere Termin-Tags.** Eine Aufgabe «pro Termin» gilt für Termine mit einem von
  mehreren Tags (z. B. «Höck» und «Leitersitzung»); jeder Termin erzeugt die Pendenz genau einmal.
  Hinweis «Termin-Tag fehlt», wenn ein gewählter Tag bei keinem Termin vorkommt. Die API nimmt
  `event_tag` weiterhin an (neu `event_tags`). Migration `0485_task_pkg_event_tags`.
- **Aufgabenpakete: Duplizieren und Vorlagen.** Pakete lassen sich duplizieren (ohne Zyklus); im
  leeren Zustand stehen drei Vorlagen bereit: «J+S-Lager», «Vereinsjahr» und «Elternabend». Die
  Vorlage «J+S-Lager» (15 Aufgaben von «Lagerdaten festlegen» bis «Abrechnung und J+S-Abschluss», mit
  J+S-Anmeldung, J+S-Leihmaterial und Coach) gilt pro Lagertermin: beim Übernehmen wird der Termin-Tag
  gewählt (Vorschlag «Lager»), die Fristen sind relativ zum Lagerbeginn.

**Konto und Datenschutz**

- **Login-E-Mail selbst ändern** (*Profil › Login-E-Mail*). Die neue Adresse gilt erst, wenn der Link
  in der Mail an sie bestätigt ist (24 Stunden gültig); bis dahin bleibt die bisherige Adresse gültig
  und bekommt einen Hinweis. Verlangt eine frische Anmeldung.
- **Neue AVV-Version: Popup und Mail.** Veröffentlicht der Betreiber eine neue Version des
  Auftragsbearbeitungsvertrags, erhalten die Vereins-Admins eine Pflichtmitteilung per E-Mail und
  sehen ab dem Gültig-ab-Datum beim Öffnen von hocX ein Popup «Ansehen und annehmen» / «Später», bis
  die Version angenommen ist. Bis dahin gilt die zuletzt angenommene Fassung weiter, nichts wird
  gesperrt. Je Version zeigen Popup, Mail und Datenschutz-Seite eine kurze Übersicht «Was ist neu?».
  Migration `0432_dpa_change_summary`.
- **Geänderte Unterauftragsbearbeiter: einmaliges Popup** zusätzlich zur Mail (Migration
  `0430_legal_notice_ack`).

**Anmeldung und Sicherheit**

- **Mein Profil › Sicherheit › Sicherheitsaktivität:** Anmeldungen, Passwort- und Faktor-Änderungen
  der letzten 30 Tage mit Zeit, Gerät und Land. Neu erscheint dort neutral «Anmeldung nicht
  abgeschlossen – zweiter Faktor» (Passwort richtig, Code falsch, Passkey nicht bestätigt oder
  abgebrochen) mit dem Hinweis «Warst du das nicht? Dann ändere dein Passwort.».
- **Plattform-Admin › Sicherheit › Ereignisse:** Ereignistypen übersetzt (Code klein darunter),
  neuer Typ «Anmeldung nicht abgeschlossen – zweiter Faktor» mit Grund filterbar; im Lagebild als
  neutrale Zahl unter «Weitere Kennzahlen» ohne Warnstatus.

**Externe Quellen**

- **Verlauf der Abgleiche** je Verbindung (eCamp und Feiertage) mit Zeitpunkt, Auslöser, Ergebnis,
  Anzahl der neuen, geänderten und entfernten Einträge und Fehlergrund; die letzten 50 je Verbindung
  bleiben erhalten. Migration `0425_integration_sync_run`.

**Adminportal (Betreiber)**

- **Verzeichnis der Datenschutzverletzungen** (DSV Art. 15, DSGVO Art. 33 Abs. 5) unter
  Einstellungen › Datenschutzverletzungen: nur Owner, Änderungen mit Passkey, alles im Audit-Log.
  Erfasst Entdeckung, Art, Datenkategorien und Zahlen (keine Personendaten Betroffener), Risiko,
  Massnahmen, Meldungen an Behörde und Betroffene sowie betroffene Vereine mit Frist 48 h; Meldung an
  die Vereins-Admins direkt aus dem Eintrag (je Verein eigene Mail). Aufbewahrung 5 Jahre, Job
  `privacy_breach_retention`. Migration `0431_privacy_breach`.
- **Sammelaktionen** in Mandantenliste und Cashflow › Forderungen: Plan ändern (mit Vorschau der
  Folgen), E-Mail an die Vereins-Admins (neue, abschaltbare Kategorie «Mitteilungen des Betreibers»,
  gedrosselt) und Forderungen bezahlt/erlassen; je Aktion eine Passkey-Bestätigung und ein
  Audit-Eintrag je Mandant bzw. Forderung.
- **Interne Notizen je Mandant** (nur im Adminportal, schreiben nur Owner; Migration
  `0440_tenant_admin_note`).
- **Fehlergruppen mit Status** *Offen/Erledigt/Ignoriert*; ein erledigter Fehler, der wieder
  auftritt, ist wieder offen. Migration `0441_system_error_group`.
- **Handaktionen im Betrieb**: *Jobs › Jetzt ausführen* für unkritische Jobs (Migration
  `0442_job_trigger`), *Zustellung › Erneut senden*, *Cashflow › Mahnung senden* (Erinnerung,
  2. und letzte Mahnung; Migration `0444_charge_reminder`).
- **Domains**: Ablauf des Zertifikats, DNS-Details, *Jetzt prüfen* / *Alle prüfen*; neuer Systemcheck
  `domain_certs` (Warnung unter 14 Tagen, kritisch abgelaufen). Migration `0443_domain_check_detail`.

### Geändert

- **Modul «Finanzen» ohne «Beiträge» beschrieben**: «Kassenbuch und Bussen» (alle Sprachen, Website
  und Adminportal; Migration `0492_finance_feature_desc` passt die gespeicherte Beschreibung an, sofern
  sie nicht von Hand geändert wurde). Mitgliederbeiträge gibt es in hocX nicht; die Beschreibung
  versprach sie bisher. Das Beispiel auf der Website zeigt statt «Beiträge Juli» eine Spende.
- **Login-Adressen erst nach Bestätigung (kein Rückschluss auf andere Vereine).** Ob eine Adresse auf
  hocX schon einen Login hat, erfährt eine Vereins-Verwaltung nicht mehr:
  - Einladungen gehen immer raus und stehen auf «eingeladen»; den Grund «E-Mail wird schon für einen
    Login verwendet» gibt es nicht mehr. Ist die Adresse vergeben, sieht das nur die eingeladene
    Person beim Öffnen des Links; es entsteht kein Login.
  - Eine neue Login-Adresse (Personenseite, Benutzerverwaltung) wird erst mit dem Link an die neue
    Adresse wirksam (24 h); bis dahin zeigt die Personenseite «Ausstehend».
  - «Passwort setzen» durch die Verwaltung und neue Konten mit Login werden erst aktiv, wenn die
    Person ihre Adresse per Link bestätigt (7 Tage); bis dahin «eingeladen».
  - Neue Mails «Neue Login-E-Mail bestätigen», «Login bestätigen» und der Sicherheitshinweis «Neue
    Login-E-Mail beantragt» an die bisherige Adresse; neue öffentliche Seite `/auth/confirm-email`
    (Token nur im Fragment, nur gehasht gespeichert, unter Zugangslinks sichtbar). Migration
    `0450_account_email_confirm`.
- **Einstellungen › Datenschutz neu gestaltet**: vier Karten, die zugleich die Reiter sind – *Vertrag
  & Hinweise* (AVV mit Stand, Annahme, «Was ist neu?», Verlauf; eigene Datenschutzhinweise mit
  Vorschau), *Sichtbarkeit*, *Aufbewahrung* (bisher eigene Seite, `/tenant-settings/retention` leitet
  weiter) und *Gesamtexport*. Funktionen unverändert.
- **Seite «Externe Quellen» neu gestaltet**: Tabellen «Aktivitäten für Fotos» (eCamp) und «Termine»
  (Feiertage & Schulferien) mit Zustand und direkter Aktion; Seitenleiste mit Kennzahlen, Lagern bzw.
  nächsten Einträgen (von Hand geänderte gekennzeichnet) und Verlauf; «Quelle verbinden» und
  «Verbindung bearbeiten» führen durch dieselben Schritte.
- **Seite «Aufgabenpakete» neu gestaltet**: Pakete als Reiter (ab sieben ein Paketwähler mit Suche),
  Kopf mit Zyklen, offenen Pendenzen und nächster Fälligkeit, Aufgaben-Dialog «Wer / Wann / Bis wann»
  mit Beispiel aus echten Terminen, Löschen mit den tatsächlichen Anzahlen. Jetzt auch auf dem
  Smartphone bedienbar.
- **Termine und Pendenzen auf dem Gerät**: bestehende Geräte zeigen nach dem Update weiterhin nur die
  Pendenzen; Termine lassen sich in der Karte des Geräts einschalten (kein neues Profil nötig). Das
  Apple-Profil heisst neu «hocX (<Verein>)».
- **Einstellungen › Claude-Zugriff neu gestaltet**: Kopf mit Hauptschalter, Zustand, Adresse des
  Connectors und Limits; Reiter *Einstellungen* («Was Claude lesen darf» mit allen Bereichen, «Wer darf
  verbinden?»), *Mitglieder* (Standard / Freischalten / Sperren) und *Verbindungen* (Details «Was
  Claude sieht», Zugriffsprotokoll, Widerruf). Ungespeicherte Änderungen sammelt eine Leiste mit
  Speichern/Verwerfen; ohne Abo erklärt die Seite, was der Zugriff kann.
- **Claude-Zugriff: Fotos aus Cloud-Importen** (Google Fotos/Drive, OneDrive/SharePoint, Dropbox,
  WebDAV) sind über Claude nicht mehr abrufbar – die Datenschutzerklärung sagt für diese Importe
  «keine Weitergabe an Dritte» zu. ZIP- und Ordner-Importe bleiben abrufbar.
- **Claude-Zugriff: Quelle «Abgabebox»** bei Fotos und Dateien liefert nur noch Einreichungen aus den
  im Bereich «Abgaben» gewählten Aufträgen. Bestehende Verbindungen mit dieser Quelle ohne Bereich
  «Abgaben» sehen diese Fotos nicht mehr.
- **Abgabebox nimmt Uploads Datei für Datei auf der Platte an** statt alle Dateien einer Einreichung
  gleichzeitig im Speicher zu halten; Grenze je Anfrage 2 GB (bisher 150 MB). Der Nachscan prüft
  Dateien über 100 MB über den plattformweiten Slot für grosse Virenprüfungen.

### Sicherheit

- **Live-Photo-Clips nur noch in der Sandbox.** ffmpeg läuft für Live-Clips nicht mehr im job-worker
  bzw. im Backend, sondern im media-worker (Landlock, ohne Netz). Neue Clips werden erst nach der
  Umwandlung (ohne Metadaten) ausgeliefert; bestehende Clips werden neu verpackt und gehen bis dahin
  nur an Personen mit Standortrecht (Migration `0400_videos_increment2`).
- **Claude-Connector liest nur die zusätzlich nötigen Tabellen.** Die Datenbankrolle
  `hocx_connector` (1.9.1) bekommt für die neuen Werkzeuge nur Leserechte auf die dafür gebrauchten
  Tabellen (Migration `0490_connector_step2_grants`); Schreiben bleibt auf ihre eigenen Tabellen
  beschränkt.
- Kein Rückschluss mehr, ob eine E-Mail-Adresse anderswo einen hocX-Login hat (siehe «Geändert»,
  Login-Adressen); ohne Mailversand bleibt ein begrenztes, protokolliertes Rest-Orakel.
- **Verzeichnis der Datenschutzverletzungen nicht löschbar für die App-Rolle**: Einträge entfernt nur
  noch die Aufbewahrungsfunktion mit fester Untergrenze von 5 Jahren (Migration
  `0491_privacy_breach_guard`).
- Login-Adressen sind genau eine Adresse (keine Listen wie `a@…,b@…`); der Mailversand verweigert
  mehr als einen Empfänger.
- Claude-Zugriff: Abgaben mit Personen als Bezeichnung liefern Platzhalter statt Namen (keine
  Personenlisten), zurückgezogene Abgabe-Dateien gehen nie an Claude, und der Datenrahmen jeder
  Antwort trägt eine zufällige Kennung (Schutz gegen eingeschleuste Anweisungen in Abgabetexten).
- **Claude-Zugriff: Kontaktangaben werden mit den Namen ausgeblendet.** Mit Namensmaskierung ersetzt
  der Connector E-Mail-Adressen, Telefonnummern (CH und international), IBAN und AHV-Nummern in jedem
  Text durch «[E-Mail]», «[Telefon]», «[IBAN]» bzw. «[AHV-Nr.]». Zuständige von Pendenzen werden über
  die Personen-ID maskiert (auch kurze Namen wie «Li»), und Claudes eigener Tag-Filter bei Pendenzen
  und Terminen ist mit Maskierung nicht verfügbar (Tags können Namen enthalten; die Tags der
  Verbindung gelten weiter). Bilder aus Abgaben werden aus dem Speicher der Abgabebox gelesen (vorher
  «nicht gefunden»).
- **Abgabebox: Schutz der Upload-Annahme.** Link und Sicherheitscheck werden geprüft, bevor ein Upload
  einen Platz belegt oder der Server den Inhalt liest (die Abgabeseite schickt die Captcha-Sitzung
  dafür im Header `X-Abgabebox-Captcha-Session`); Uploads ohne angekündigte Grösse bekommen 411.
  Gleichzeitige Uploads sind begrenzt: höchstens 4 je Absender, 8 je Abgabe-Link und 32 insgesamt über
  alle Worker (weitere bekommen 503, die Seite versucht es selbst erneut). Die knappen
  Verarbeitungsplätze (Virenprüfung, Ablage) belegt ein Upload erst, wenn er vollständig angekommen
  ist; langsame Absender halten sie nicht mehr fest. Platzreserve für Upload und Staging über alle Worker, eine
  Gesamtfrist von einer Stunde und eine Mindestrate von 32 KiB/s (sonst 408 mit verständlicher
  Meldung). Platz wird auch beim Staging geprüft (507 «zu wenig Speicher»), Reste abgebrochener
  Uploads älter als 2 Stunden räumt der Quarantäne-Cleanup weg. Die Absenderadresse für Captcha-
  Bindung und Grenzen kommt nur noch von vertrauenswürdigen Proxys (bisher erster Eintrag von
  `X-Forwarded-For`, vom Client frei setzbar).
- **Sitzungen enden nach bestätigtem Wechsel der Login-Adresse**; danach meldet man sich mit der
  neuen Adresse an.
- **Freigabe-Links mit Videos**: offene oder grosse Bereichsanfragen (z. B. `bytes=1-`) zählen als
  Videostart im Limit; nur Folgeanfragen bis 8 MiB zählen nicht.
- **Videos: grosse Standortangaben** (über 4 KiB oder ungewöhnlich verpackt) führen in Galerie und
  Abgabebox zur bereinigten Fassung, statt im Original stehen zu bleiben.
- Nach richtigem Passwort gescheiterter oder abgebrochener zweiter Faktor wird als eigenes
  Ereignis `login.mfa.incomplete` erfasst (Ergebnis `info`, Grund `wrong_code`/`passkey_failed`/
  `abandoned`, bekanntes/unbekanntes Gerät, ohne Personendaten im Klartext). Bewusst kein Alarm:
  keine Alarmregel, kein ntfy, kein Vorfall, kein Einfluss auf Warnfarben, Fehlversuch-Zähler oder
  Sperren; bestehende Regeln (account_attack, admin_mfa) bleiben unverändert. Abbrüche erkennt der
  neue Job `auth_mfa_abandoned` (jede Minute, Redis-Merkliste nur mit Hash des Login-Tickets).
- Ruhige Hinweis-Mail «Anmeldung nicht abgeschlossen» nur im klaren Fall: mindestens 3 falsche
  Codes bzw. Passkey-Fehler nach richtigem Passwort von einem unbekannten Gerät innerhalb von 24 h,
  höchstens einmal pro Woche und Konto, mit Link zu Passwort ändern und Sitzungen beenden.
  Abschaltbar über «Anmeldung von neuem Gerät» (Kategorie `security_logins`); ein Abbruch allein
  löst nie eine Mail aus. Kein automatischer Passwort-Reset, keine zusätzliche Sperre.
- Anmeldehinweis-Mails zeigen das Land jetzt auch tatsächlich an (der Ländercode wurde gespeichert,
  aber beim Versand nicht weitergegeben).

### Wichtig beim Update

Kurz: `./scripts/deploy.sh prod` genügt; die Migrationen `0400` bis `0492` laufen automatisch.

1. **Abgabebox mit Videos**: neue optionale Variablen `VIDEO_UPLOADS_ENABLED` (Standard an) und
   `ABGABEBOX_LARGE_SCAN_WAIT_SECONDS` (Standard 60). Das Volume `abgabebox_upload_tmp` braucht Platz
   für zwei gleichzeitige Uploads zu 2 GB je Worker plus die Staging-Kopie (sonst Antwort 507).
   `ABGABEBOX_TENANT_STORAGE_QUOTA_MB` (Standard 2048 MB je Verein) begrenzt Videos zusätzlich – bei
   Vereinen mit vielen Videos anheben. Der Traefik-Puffer `abgabebox-upload-body-limit` entfällt.
2. **Live-Photo-Clips**: `0400_videos_increment2` reiht jeden bestehenden Clip zur Bereinigung ein;
   der media-worker muss laufen. Bis dahin sehen Personen ohne Standortrecht bei alten Live Photos nur
   das Standbild.
3. **Login-Adressen**: neue Konten mit Login und von der Verwaltung gesetzte Passwörter werden erst
   nach Bestätigung per Link aktiv – der Mailversand muss eingerichtet sein. Ohne Mailversand bleibt
   der bisherige direkte Weg.
4. **Verzeichnis der Datenschutzverletzungen**: wer es bisher ausserhalb der Anwendung geführt hat
   (RUNBOOK 28.6), überträgt die Einträge von Hand in die Konsole.
5. **Neue AVV-Version veröffentlichen**: beim Entwurf das Feld «Was ist neu?» ausfüllen.
6. **Abgabebox-Schutz**: neue optionale Variablen `ABGABEBOX_UPLOAD_SLOTS_PER_SOURCE` (Standard 4),
   `ABGABEBOX_UPLOAD_SLOTS_PER_LINK` (8), `ABGABEBOX_UPLOAD_MAX_RECEIVING` (32),
   `ABGABEBOX_UPLOAD_MAX_SECONDS` (3600) und `ABGABEBOX_UPLOAD_MIN_BYTES_PER_SECOND` (32768);
   `ABGABEBOX_UPLOAD_CONCURRENCY` begrenzt nur noch die Verarbeitung nach dem Empfang. Laden mehr als
   vier Personen gleichzeitig aus demselben Netz hoch (grosses Lager-WLAN), warten die weiteren kurz;
   bei Bedarf `ABGABEBOX_UPLOAD_SLOTS_PER_SOURCE` anheben. Für Lasttests mit k6
   (`loadtest/k6/abgabebox_storm.js`) den Wert ebenfalls hochsetzen. Abgabebox-Frontend und
   -Backend zusammen aktualisieren (die alte Seite schickt die Captcha-Sitzung noch im Formular).
7. Notfallmappe nach dem Update erneut erstellen (neue Schlüssel `ABGABEBOX_LARGE_SCAN_WAIT_SECONDS`
   und `ABGABEBOX_UPLOAD_*` in der Liste; die Konsole meldet die Mappe sonst als veraltet).

## [1.9.1] - 2026-12-01

Sicherheits- und Fehlerbehebungsversion (Security-Audit 2026-11-28, Nachtläufe 2026-11-29 und
2026-12-01). Keine neuen Funktionen; sichtbar sind nur Hinweise im Adminportal, die Notfallmappe
für den Restore und die zusammengelegte Seite «Mein Profil › Verbindungen».

### Sicherheit

**Betrieb, Secrets und Datenbankrollen**

- **Migrationen in einem eigenen Einmal-Dienst; das laufende Backend hat keinen Owner-Zugang mehr**
  (M1, A-01/F-01/D-03). Bisher bekam der dauerhaft laufende `backend`-Container die Owner-URL der
  Datenbank (Superuser) und die Passwörter aller Laufzeitrollen, nur weil `deploy.sh` die Migration
  über ihn startete. Wer Code im Backend ausführen oder Dateien lesen konnte, hätte damit RLS und
  Rollentrennung umgangen. Jetzt migriert der neue Dienst `migrate` (gleiches Image, ohne Sitzungs-
  und Admin-Secrets, nur im Datenbanknetz, Profil `tools`): `deploy.sh` startet ihn im
  Wartungsfenster vor den Dauerdiensten und bricht bei einem Fehler ab, die alte App läuft dann
  weiter. `backend` und alle Worker starten ohne Owner-URL und ohne Rollenpasswörter (nur der
  `backup-worker` behält die Owner-URL für Dump und Restore). Sieht das Backend im Release-Stack
  trotzdem eine Owner-URL oder ein Rollenpasswort (z. B. über ein lokales Compose-Override),
  **bricht der Start ab**. Quellcode-, Dev- und E2E-Stack folgen demselben Muster.
- **`ADMIN_AUTH_SECRET` signiert nur noch Admin-Sitzungen** (M5, F-03). Gespeicherte Geheimnisse
  (TOTP-Faktoren, SMTP-Passwort, ntfy-/Status-Token, Kalender-Feeds, Export-Passwörter,
  CalDAV-Tickets) verschlüsselt der neue `DATA_ENCRYPTION_KEY`, die Kamera-Kürzel rechnet
  `CAMERA_SERIAL_KEY`. `job-worker`, `backup-worker` und `storage-worker` bekommen keine
  Sitzungs-Secrets mehr (F-02). Beide Schlüssel lassen sich unabhängig rotieren
  (`ADMIN_AUTH_SECRET_PREVIOUS`, `DATA_ENCRYPTION_KEY_PREVIOUS`; `deploy.sh` schlüsselt den Bestand
  um). Ein Wert, den kein Schlüssel öffnet, führt zu einem Fehler statt still zum Chiffretext;
  ist gar kein gespeicherter Wert lesbar, bricht `deploy.sh` vor dem Start der Dienste ab.
  Admin-Sitzungen gelten nie länger als `ADMIN_SESSION_TTL_HOURS`.
- **Rollenpasswörter bei jedem Deploy abgleichen** (F-05). Nach der Migration setzt `deploy.sh` im
  Dienst `migrate` die Passwörter von `hocx_app`, `hocx_abgabebox`, `hocx_photo_worker`, `hocx_geo`
  und `hocx_connector` auf die Werte aus `.env` (SCRAM-Verifier, kein Klartext an den Server, nur
  wenn sie abweichen) und prüft vorher, dass `*_DB_PASSWORD` und `*_DATABASE_URL` übereinstimmen.
  Dienste, deren Secret-Datei sich geändert hat, werden neu erstellt. Rechte von `.secrets/` werden
  geprüft und korrigiert (F-06). Neuer RUNBOOK-Abschnitt 31 «Secrets rotieren» mit Vorgehen und
  Folgen je Secret.
- **Claude-Connector mit eigener, nur lesender Datenbankrolle `hocx_connector`** (Migration
  `0371_connector_db_role`): der öffentlich erreichbare Dienst liest nur die Tabellen seiner
  Werkzeuge und schreibt nur Tokens, Zugriffsprotokoll, Löschjournal, Fehlerprotokoll und
  Sicherheitsereignisse; den Objektspeicher liest er mit dem Nur-Lese-Schlüssel.
- **Sicherheitsprotokolle gegen Löschen geschützt** (M18, Migration `0370_security_log_append_only`).
  `hocx_app` darf Anmeldeereignisse und die Zeitleiste der Vorfälle nur noch anlegen und lesen;
  Aufbewahrung und Anonymisierung laufen über schmale Datenbankfunktionen mit fester Untergrenze.
- **Ausdrücklicher Systemkontext für Hintergrundjobs und Systempfade** (M8). Jobs, Worker,
  Plattform-Admin, Anmeldung und öffentliche Links setzen einen benannten Systemkontext statt
  implizit ohne Mandant zu laufen; neue Sessions ohne Bindung meldet die Sicherheitsprüfung. Der
  wöchentliche RBAC-Audit führt die ganze Backend-Suite im RLS-Testmodus aus (M9).

**Netze und Container**

- **Netze getrennt** (M2/M16, C-01/E-02/E-03). Kein flaches Standardnetz mehr im Release-Stack:
  Datenbank im internen Netz `database` nur mit den Diensten, die sie brauchen; Frontends und Doku
  nur im Netz `edge`; ClamAV im internen Netz `scan`. Dokument-, Foto- und Video-Worker haben kein
  Internet mehr (`parser-egress` intern); job-, backup- und storage-worker gehen über `egress`
  hinaus, ClamAV über `clamav-egress`. Übersicht: RUNBOOK Abschnitt 32.
- **Migration auf externes S3 nur mit Route der Parser-Worker.** Solange
  `PARSER_NETWORK_INTERNAL=true` (Standard) gilt, sperrt das Backend eine Speicher-Migration auf ein
  externes S3-Ziel; Storage-Seite und `/admin/system` zeigen den Wert und den nötigen Schritt.
- **Landlock für den document-worker**: LibreOffice, Poppler, Tesseract und die Parser laufen
  eingegrenzt (keine Secrets, keine Speicherpfade, kein TCP); ohne Landlock im Kernel wie bisher,
  mit Hinweis im Fehlerprotokoll.
- **Client-IP nur von Traefik** (`TRUSTED_PROXY_HOSTS`, Standard `traefik`): Backend, Connector und
  Abgabebox werten `X-Forwarded-For` nicht mehr von jedem Container im privaten Netz aus.
- **Container gehärtet** (M17, E-04/E-05/E-07): Datenbank und Redis read-only mit
  `no-new-privileges`, `pids_limit` für jeden Dienst, `/tmp` des job-worker `noexec`, Healthchecks
  für Traefik und die Socket-Proxys, keine Docker-Ereignisse mehr über den Socket-Proxy des Backends.
  `/admin/system` meldet unbekannte Dateien im Traefik-Dateiprovider sofort (E-06); HSTS setzt nur
  noch Traefik (E-08).

**Lieferkette** (M4/M22)

- Laufzeit-Images ohne pip bzw. npm/npx/corepack; jeder Kandidatenbau holt die
  Betriebssystem-Updates des Bautags. Freigabe-Gate und Wochenscan sperren jedes HIGH/CRITICAL mit
  verfügbarem Fix (Ausnahmen nur begründet und befristet in `.github/trivy-allowlist.json`); der
  Wochenscan prüft das zuletzt veröffentlichte Release.
- Kandidaten-Images tragen SBOM und Provenance und eine mit cosign signierte CycloneDX-SBOM; die
  Promotion prüft Signatur und SBOM, `deploy.sh` prüft die SBOM-Attestierung ab v1.9.1.
- Alle Python-Images installieren aus Lockdateien mit SHA-256 je Paket (`--require-hashes`), Quelle
  `requirements*.in` (`./scripts/lock-python-deps.sh`).
- Abhängigkeiten: fastapi 0.163.0, psycopg 3.3.9, pydantic-settings 2.16.3, boto3 1.44.3,
  markdown-it-py 4.3.0, next-intl 4.15.1, Tiptap 3.34.0, @vitejs/plugin-react 6.3.0,
  Node-Basis-Image, Traefik 3.8.0 (behebt drei Advisories), Garage 2.6.0, Redis 8 und ClamAV (neue
  Digests), cosign-installer 4.1.4.

**Anwendung**

- **Einheitliches Pixel-Limit (80 MP) vor jeder Bilddekodierung** in Backend, Abgabebox und
  Foto-Worker (M3/C-02, Dekompressionsbomben über die öffentliche Abgabebox). Grössere Bilder werden
  gespeichert, aber ohne Vorschaubild und Analyse; HEIC über 80 MP (bisher 120 MP) wird nicht mehr
  umgewandelt.
- **Scan-Status und Dateityp auf allen Eingangswegen** (M12, C-03 bis C-05): Document-Studio-Assets
  werden bei ausgefallenem Virenscanner abgelehnt statt ungeprüft gespeichert; inline nur noch eine
  feste Typenliste (nie SVG/HTML); der Mandantenimport bestimmt den MIME-Typ aus dem Inhalt und prüft
  Assets und Logo wie beim Upload. Abgebrochene Staging-Ordner werden nach 24 h geleert (C-08).
- **Foto-Worker nur lesend auf den Objektspeicher** (M21/F-04, Migration `0381_storage_readonly_key`):
  eigener Garage-Schlüssel nur mit Leserecht; für externe S3-Profile optional im Adminportal.
- **Restore bringt keine alten Zugänge zurück** (Migration `0380_erasure_secret_kinds`): ein
  zurückgesetztes CalDAV-Passwort, eine neue Kalender-Abo-URL und ein gelöschtes Abo stehen im
  Löschjournal und gelten nach einem Restore nicht wieder.
- **Kein Existenz-Orakel**: Mandanten- und Domain-Routen antworten für fremde wie für unbekannte IDs
  mit 404; eine schon vergebene Passkey-ID ergibt 409 statt eines Serverfehlers.
- **Anmeldung verrät nicht, ob es ein Konto gibt**: die Passwortprüfung braucht für bekannte und
  unbekannte Adressen gleich lang (Login, Admin-Login, «Passwort vergessen», Konto-Links, Beginn der
  Zwei-Faktor-Anmeldung). Keine Bedienänderung.
- **Fehlermeldungen ohne Eingabe:** 422-Antworten bei ungültigen Anfragen enthalten je Fehler nur
  noch Typ, Feld und Meldung, nicht mehr die gesendete Eingabe (`input`) und deren Kontext (`ctx`) -
  bisher kam z. B. ein Passwort mit falschem Typ im Klartext in die Antwort zurück. Gilt für Backend,
  Abgabebox und Claude-Connector; sehr tief verschachteltes JSON (rund 1000 Ebenen) ergibt damit 422
  statt 500 (Nachtlauf 2026-12-01).
- **CalDAV-Anmeldung mit NUL-Zeichen** im Basic-Header ergibt 401 statt eines wiederholbaren
  Serverfehlers ohne Anmeldung (Nachtlauf 2026-12-01).

**Erkennung und Plattform-Admin** (D-01/D-02/D-05, B-02/B-06/B-07)

- Vier neue Alarmregeln im Anmeldeschutz: `authz_probe` (viele 403/404 eines angemeldeten Kontos),
  `rls_violation` (kritisch), `stepup_failures` und `privileged_new_country`. Änderungen über
  `admin_cli` erscheinen im Check «Sicherheitsereignisse».
- Der **Alarmkanal wird selbst überwacht** (Check `alert_channel`): kritisch, wenn ntfy Meldungen
  seit über 30 Minuten nicht annimmt; Warnung bei gescheitertem Versand, fehlendem ntfy in der
  Produktion und wenn die Statusabfrage von aussen ausbleibt; Lebenszeichen nach 7 stillen Tagen.
- **Plattform-Admin ohne Passkey: befristete Ersteinrichtung.** Den ersten Passkey kann ein
  Admin-Konto nur innerhalb von `ADMIN_PASSKEY_SETUP_HOURS` (Standard 72 h) ab Anlage bzw. Freigabe
  selbst einrichten. Neu freigeben: neues Passwort oder Reaktivierung im Panel, oder
  `python -m app.admin_cli allow-passkey-setup --email …`. Neue CLI-Befehle `set-role`, `activate`,
  `deactivate` als Notausgang; kein «letzter Owner» mehr durch zwei gleichzeitige Änderungen.
- Ein gestarteter **Step-up** (Passkey-Bestätigung) gilt noch 2 statt 10 Minuten.
- **Betriebsdoku:** RUNBOOK Abschnitt 33 «Bestätigte Kompromittierung» (Eindämmen, Beweise sichern,
  Rotation, Mandanten informieren), Wiederherstellungsziele festgelegt (RPO 6 h, RTO 8 h), Threat
  Model nachgeführt, zentrales Fundregister `security-audit/REGISTER.md`.
- Sicherheitsereignisse speichern den Pfad ohne Zugangstoken (Kalender-Abo, Freigabe-Link,
  Profil-Download).

**Notfallmappe**

- Admin-Konsole › System › Backups › «Notfallmappe» (nur Owner, nach Passkey-Bestätigung) erzeugt
  ein Skript, das auf dem Server **eine** verschlüsselte Datei mit allem schreibt, was ein Restore auf
  einem neuen Server braucht (`.env`-Schlüssel dieser Version, Secret-Dateien, Borg-Passphrase und
  -Schlüssel-Export, Domains; je Schlüssel kommentiert, wofür er dient und was ohne ihn verloren
  geht). Die Konsole hält fest, wann die Mappe erstellt wurde, und meldet sie als veraltet, sobald
  sich die Liste der Schlüssel ändert. `deploy.sh <env> --restore-from-backup --recovery-kit <datei>`
  liest sie ein. Migration `0366_recovery_kit`.

### Behoben

- **Pendenzen in Apple Erinnerungen: «Profil laden» auf dem iPhone zeigte `{"detail":"Method Not
  Allowed"}`.** Safari lädt eine Datei aus der Antwort eines Formular-POST per erneutem GET nach. Der
  POST löst das Einmal-Ticket jetzt ein und leitet auf einen kurzlebigen Download um (2 Minuten,
  höchstens 3 Abrufe); gilt auch für den Mac-Download. Die Seite hinter dem QR-Code erklärt «In Safari
  öffnen».
- **Mail «eCamp-Verbindung pausiert» zeigte rohe Textschlüssel** statt Betreff, Text und Grund (alle
  Sprachen).
- CalDAV: eine Fälligkeit im Jahr 9999 oder eine kaputte URL im Multiget ergeben 403 bzw. 404 für den
  einen Eintrag statt eines Serverfehlers.
- Bussen-Regeln: der Tag-Filter kürzte Tags über 80 Zeichen still, die Regel passte danach auf keine
  Pendenz mehr. Tags bleiben jetzt unverändert.
- Ausfälle der OpenHolidays-API landen wieder im Fehlerprotokoll.
- Website: die Protokoll-Vorschau im Kopfbereich wirkte am Desktop zerquetscht.
- **Systemstatus: Fehlalarm «Speicher fast voll» beim Container `db`** (z. B. 1.4 von 1.5 GB). Der
  aktive Page-Cache von Postgres zählte als belegt. Die Warnung (ab 90 % des Limits) richtet sich jetzt
  nach dem nicht freigebbaren Speicher (cgroup v2: `anon` + `shmem`, cgroup v1: `rss` + `shmem`);
  `/admin/system` zeigt «belegt» und «davon Cache» getrennt.

### Geändert

- **Passkey-Anmeldung ohne Extraklick.** Bei der Anmeldung zur Plattform-Admin-Konsole fragt der
  Browser nach E-Mail und Passwort den Passkey direkt ab. Lehnt der Browser den automatischen Start
  ab (z. B. Safari ohne Klick) oder bricht man ab, bleibt still der fokussierte Knopf «Mit Passkey
  bestätigen» – ohne Fehlermeldung und ohne erneuten Auto-Start. Die Vereins-Anmeldung (Passkey als
  Standardmethode) startete schon automatisch und fällt bei Abbruch jetzt ebenso still auf den
  fokussierten Knopf zurück. Bestätigungsdialoge (Step-up) starten weiterhin erst auf Klick.
- **Identität bestätigen wählt die Standardmethode vor.** Ist im Profil der Passkey als Standardmethode
  fürs Login gesetzt, ist er im Dialog «Identität bestätigen» jetzt vorausgewählt statt des Codes aus
  der App. Ist die Standardmethode hier nicht nutzbar (Browser oder Domain), bleibt es bei der ersten
  verfügbaren Methode.
- **Mein Profil › Verbindungen.** Die Seite *Verknüpfungen* ist jetzt ein Bereich von *Mein Profil*
  (`/profile/connections`) und zeigt alles, was ausserhalb von hocX mit dem eigenen Konto auf Daten
  zugreift: Kalender-Abos, Geräte für Apple Erinnerungen (CalDAV) und Claude-Verbindungen, je mit
  übertragenen Daten, letztem Abruf und den Aktionen *Widerrufen*, *Neue URL* bzw. *Neues Passwort*.
  Der Menüeintrag *Verknüpfungen* entfällt; `/connections` leitet dauerhaft (308) weiter.
  `/connections/apple-profile` (QR-Code-Ziel) und die CalDAV-Pfade bleiben unverändert.
- **Website** als Verkaufsseite für Vereine, Jugendorganisationen, Vorstände und Kommissionen
  überarbeitet (Nutzen in Alltagssprache, neue Abschnitte zu Pendenzen-Board, Automatiken,
  Vereinsjahr, Abgabebox, Echtheitsprüfung und «Vereinsdaten mit Claude nutzen», neue Fragen); Standort
  einheitlich «Server und Backups in der EU», Hinweis, dass zum Benutzerlimit nur Personen mit Login
  zählen. Alle vier Sprachen.

### Wichtig beim Update

Kurz: `./scripts/deploy.sh prod` genügt. Danach die Punkte 2 bis 5 erledigen.

1. **Automatisch durch `deploy.sh`** (auch von 1.6.x bis 1.9.0): `env_migrate` ergänzt in der `.env`
   `DATA_ENCRYPTION_KEY` und `CAMERA_SERIAL_KEY` (genau die bis 1.9.0 aus `ADMIN_AUTH_SECRET`
   abgeleiteten Werte - nichts wird umgeschlüsselt, Kamera-Kürzel bleiben gleich),
   `CONNECTOR_DB_PASSWORD`/`CONNECTOR_DATABASE_URL` (Rolle `hocx_connector`) und
   `LOCAL_S3_PHOTO_WORKER_ACCESS_KEY`/`_SECRET_KEY` (Nur-Lese-Schlüssel des Foto-Workers); es schreibt
   die neuen Secret-Dateien, migriert über den Dienst `migrate` (`0366`, `0370`, `0371`, `0380`,
   `0381`, `0390`), gleicht die Rollenpasswörter ab und erstellt die Dienste mit den neuen Netzen
   und ohne die bisherigen Secret-Einbindungen neu. **Traefik wird neu erstellt** (neuer Healthcheck,
   kurzer Unterbruch wie bei jedem Traefik-Update); Redis verliert wie bei jedem Neuerstellen seine
   kurzlebigen Zustände (laufende Logins, Sperrzähler).
2. **Plattform-Admins ohne Passkey haben 7 Tage ab dem Update**, um ihn einzurichten; danach braucht
   es eine neue Freigabe (Owner im Panel oder `admin_cli allow-passkey-setup`). Konten mit Passkey
   sind nicht betroffen.
3. **Externes S3-Speicherprofil?** `PARSER_NETWORK_INTERNAL=false` in `.env` setzen und erneut
   deployen, sonst erreichen Dokument-, Foto- und Video-Worker den Speicher nicht (PDF-Ansicht,
   Textextraktion, Bildanalyse und Videos bleiben liegen; `/admin/system` warnt «Netz der
   Parser-Worker»). Zusätzlich beim Anbieter einen Schlüssel nur mit Leserecht anlegen und unter
   Speicher › Profil eintragen (bis dahin nutzt der Foto-Worker den Hauptschlüssel, Badge «Foto-Worker
   mit Vollzugriff»). Mit dem lokalen S3 nichts tun.
4. **Notfallmappe erstellen**: als Owner unter System › Backups › «Notfallmappe» das Skript auf dem
   Server ausführen, die Datei getrennt vom Server ablegen und in der Konsole bestätigen - und nach
   jeder Secret-Rotation erneut. Die neuen Schlüssel `DATA_ENCRYPTION_KEY` und `CAMERA_SERIAL_KEY`
   gehören hinein.
5. **Alarmkanal prüfen**: im Adminportal unter Benachrichtigungen eine Testnachricht senden; ohne
   ntfy zeigt der Systemstatus in der Produktion neu eine Warnung «Alarmkanal».
6. **Alte Netze entfernen** (optional): `<projekt>_default` und `<projekt>_media` bleiben leer zurück;
   `docker network rm` räumt sie weg, sobald kein Container mehr daran hängt.
7. **Eigene Abläufe anpassen**: `docker compose … run --rm backend alembic …` und
   `exec backend alembic current` funktionieren nicht mehr (keine Owner-URL) - stattdessen
   `docker compose … run --rm --no-deps migrate alembic …` (RUNBOOK Abschnitt 4). Der manuelle
   Ortsdaten-Import läuft im `job-worker`. Eine eigene `docker-compose.local.yml`, die dem Backend
   `database_url` oder Rollenpasswörter zurückgibt, entfernen - das Backend startet sonst nicht. Wer
   `.env` und Secrets von Hand pflegt, ergänzt die Werte aus Punkt 1 (siehe `.env.example`).
8. **Abbruchmeldungen von `deploy.sh`** (das bisherige Release läuft jeweils weiter):
   «… enthalten verschiedene Passwörter» - ein `*_DB_PASSWORD` und die zugehörige `*_DATABASE_URL`
   angleichen; «Kein gespeichertes Geheimnis ist … lesbar» - `DATA_ENCRYPTION_KEY` passt nicht zu den
   Daten (RUNBOOK Abschnitt 31).
9. **Rollback** per `HOCX_VERSION` auf 1.9.0 funktioniert (alte Images migrieren über `migrate`,
   ihre Worker bekommen die alten Secrets über `docker-compose.legacy-secrets.yml`), solange
   `ADMIN_AUTH_SECRET` bzw. `DATA_ENCRYPTION_KEY` nicht rotiert wurden - danach verweigert
   `deploy.sh` ihn. Auf Prod prüft `deploy.sh` ab v1.9.1 zusätzlich die signierte SBOM; ein Rollback
   auf ≤ 1.9.0 prüft wie bisher nur die Signatur.
10. **Aufbewahrung**: `AUDIT_LOG_RETENTION_DAYS` unter 365 wird angehoben (Warnung im Log);
    Anmeldeereignisse lassen sich nicht unter 30, Vorfälle nicht unter 90 Tage kürzen.
11. Neue optionale Einstellungen (Standardwerte genügen): `TRUSTED_PROXY_HOSTS`,
    `PARSER_NETWORK_INTERNAL`, `AUTH_ALERT_AUTHZ_DENIALS`, `AUTH_ALERT_STEPUP_FAILURES`,
    `ADMIN_PASSKEY_SETUP_HOURS`, `ALERT_HEARTBEAT_DAYS`, `ALERT_STATUS_POLL_MAX_MINUTES`.
12. **Release-Ablauf**: vor dieser Version gebaute Kandidaten haben keine SBOM-Attestierung und
    lassen sich nicht promoten - für 1.9.1 einen neuen Kandidaten bauen. Der Workflow-Schalter heisst
    `allow_vulnerabilities` (Pflichtfeld `vulnerability_override_reason`). Entwicklung:
    Python-Abhängigkeiten in `requirements*.in` ändern, danach `./scripts/lock-python-deps.sh`.

## [1.9.0] - 2026-11-30

### Neu

- **Pendenzen in Apple Erinnerungen.** Unter *Verknüpfungen* richtet ein Assistent eine eigene
  Liste in Apple Erinnerungen (iPhone, iPad, Mac) bzw. in DAVx⁵/Thunderbird ein: Konfigurationsprofil
  per Antippen oder QR-Code, Rückfall mit Server/Benutzer/Passwort, «Verbindung erkannt» beim ersten
  Abruf, bebilderte Anleitungen. Eine Verbindung je Gerät mit eigenem App-Passwort (widerrufbar, in den
  Zugangslinks sichtbar). Standard nur lesend; Abhaken lässt sich je Verbindung einschalten (nur
  erledigt/wieder offen, nur eigene Rechte), der Verein kann es sperren. Technisch CalDAV unter
  `/api/caldav/` (`/.well-known/caldav` leitet weiter). Migration `0350_calendar_tags_caldav`.
- **Kalender-Abo mit Tag-Filter.** Termine- und Pendenzen-Abo zeigen auf Wunsch nur Einträge mit
  mindestens einem der gewählten Tags, mit Vorschau; änderbar ohne neue URL. Neu auch ein Outlook-Link
  und Anleitungen für Apple, Google und Outlook. Zusammen mit «Ferien & Feiertage mitliefern» kommen die Info-Termine
  unabhängig vom Tag-Filter mit (sie tragen keine Vereins-Tags).
- **Feiertage und Schulferien als Termine (OpenHolidays).** Unter Einstellungen › Externe Quellen
  holt «Feiertage & Schulferien» gesetzliche, optionale und Bankfeiertage sowie Schulferien aus der
  OpenHolidays API (Daten: OpenHolidays API, ODbL) – für ein oder mehrere Kantone, optional Gemeinden
  (lokale Feiertage) und Schulgruppen (Standard Volksschule), Vorschlag aus den Fotostandorten des
  Vereins, Vorschau mit Tagen je Jahr. Standard ist die neue Kategorie «Ferien & Feiertage» nur zur
  Info: keine Fotozuordnung, keine Statistik/Anwesenheit/Bussen, keine Zyklen, nicht im Dashboard;
  in Terminlisten von Protokollen und im Document Studio mit «Ferien & Feiertage einbeziehen»
  wählbar, im Kalender-Abo mit «Ferien & Feiertage mitliefern», in der Terminliste filter- und
  ausblendbar. Wahlweise als normale Termine. Wöchentlicher Abgleich (laufendes + zwei Folgejahre,
  Job `holiday_sync`), von Hand geänderte oder gelöschte Termine bleiben unberührt, gestrichene
  Einträge verschwinden nach zwei Läufen; beim Trennen Termine behalten oder löschen. Schalter
  `OPENHOLIDAYS_ENABLED`, Host `OPENHOLIDAYS_HOST`. Migration `0360_openholidays`.
- **Neue Website (Landing Page v2).** Kopf mit Ankündigung der letzten Feature-Version, Hero mit
  Protokoll-Editor, Kunden, Ablauf in drei Phasen, Produkt-Tour (sechs Bereiche, per Tastatur
  bedienbar), weitere Funktionen, «Neu in hocX x.y», Für wen, Sicherheit & Datenschutz, Preise und
  Vergleich live aus dem Katalog, Fragen (Antworten zu Hosting, Kündigung und Preisänderung wörtlich
  aus Datenschutzerklärung und Nutzungsbedingungen) und neue Fusszeile mit «Echtheit prüfen» und
  Statusseite (je nur, wenn konfiguriert). Neue Seite `/website/changes` («Neuigkeiten», alle
  Feature-Versionen) aus versionierten, kundenverständlichen Inhalten `website/content/<x.y.0>.json`
  (Prüfung `scripts/sync-website-content.py`, auch im Release). Gezeichnete Illustrationen statt
  Seed-Fotos.
- **Seite «Mein Profil».** Der Profil-Dialog wird zur Seite `/profile` mit den Bereichen Profil,
  Benachrichtigungen, Sicherheit und Meine Daten (eigene Adressen `/profile/…`): Kopf mit Name, Rolle,
  Verein und Status des zweiten Faktors, Sprache über einen Auswahldialog, Darstellung als
  Umschalter; Benachrichtigungen gruppiert mit Empfangsadresse; Sicherheit mit Statusstreifen,
  Passkey- und TOTP-Einrichtung im Dialog, Standard beim Login, Passwort, Geräten und Sitzungen;
  Meine Daten mit Inhaltsübersicht und Export. Benutzermenü, Mehr-Panel und Suche heissen «Mein
  Profil»; Mails verlinken direkt auf `/profile/notifications` bzw. `/profile/security` (alte
  `?profile=`-Links leiten weiter). «Abmelden» fragt neu nach.

### Geändert

- **Aktivitäten: Fotos gehören automatisch zur kürzesten passenden Aktivität.** Fotos müssen nicht mehr
  bestätigt werden. Von allen Aktivitäten, die die Aufnahmezeit enthalten (`Beginn <= Zeit < Ende`,
  korrigierte Aufnahmezeit vor EXIF, nie das Uploaddatum), gilt die mit dem **kleinsten Zeitrahmen**:
  ein Foto vom 15.07. 11:00 gehört zu «Kräuterkunde» (10–12 Uhr), nicht zum «Hauptlager»;
  übergeordnete Aktivitäten zählen nicht, solange eine kürzere passt. Parallele Programme (gleich
  kurze Aktivitäten, z. B. vier Gruppen 09:00–11:00): das Foto gehört zu allen, zählt bei jeder und
  erscheint in der Foto-Ansicht als eine Zeile mit dem gemeinsamen Teil der Titel
  («Zweitageswanderung»), sonst «A, B, +2». Ändert, entsteht oder verschwindet eine Aktivität, werden
  die Fotos im alten und neuen Zeitraum neu zugeordnet (eine gelöschte kleinere Aktivität gibt ihre
  Fotos an die nächstgrössere zurück). Die Foto-Ansicht zeigt die Aktivität wie den Termin als Zeile
  in «Details» (ohne «Bestätigen»/«Entfernen»); wie beim Termin lässt sie sich in der
  Mehrfachauswahl unter «Aktivität» fest genau einer Aktivität zuordnen (ersetzt parallele
  Zuordnungen) oder an die automatische Zuordnung zurückgeben (Recht «Fotos verwalten»). Fotosuche, Fotozähler und der Filter «Fotos der Aktivität» folgen der
  Regel: ein Lager zählt nur noch die Fotos ohne kleinere passende Aktivität. Migration
  `0355_time_marker_single_link`; `PUT /api/stored-files/{id}/time-markers/{marker}` entfällt, neu
  `POST /api/files/bulk-time-marker-link`.
- **Galerie: Orientierung in der Zeitleiste.** Beim Scrollen zeigt eine schwebende Ortsangabe Jahr,
  Anlass, «Tag x von y» und Datum (mit Fortschritt bei mehrtägigen Anlässen); der überarbeitete
  Zeitstrahl hat Monatspunkte, Jahreszahlen und einen Cursor mit Monat/Jahr. Tastatur: Pfeile =
  Monat, Bild auf/ab = Jahr, Pos1/Ende; Klick auf eine Jahreszahl springt an den Jahresanfang.
- **Externe Quellen allgemein beschrieben.** Einleitung, Leerzustand und «So funktioniert's» nennen
  eCamp und Feiertage/Schulferien statt nur eCamp.
- **Plattform-Admin › Sicherheit: Lagebild auf den ersten Blick.** Breite Lage-Karte mit Stufe, einem
  Satz zur Lage und dem wichtigsten offenen Vorfall, vier grosse Kacheln (offene Vorfälle,
  Fehlversuche mit Vorperiode, aktive Sperren, Admin-Anmeldungen), Verlauf direkt darunter; Vorfall-
  Detail erst nach Auswahl, auffällige Netze und betroffene Konten wieder als eigene Tabellen. Nur
  Anzeige, keine Rechte- oder Logikänderung.
- **Plattform-Admin › Rechtliches und Benachrichtigungen neu gestaltet.** Rechtliches mit Reitern AVV
  und Unterauftragsbearbeiter (Statusband mit Filterkacheln, Versionstabelle mit «gilt ab»,
  Annahme-Balken, Ansicht veröffentlichter Versionen, «Organisationen informieren» als Hauptaktion);
  Benachrichtigungen & E-Mail mit Kennzahlen je Kanal, Reitern ntfy, Überwachung von aussen, E-Mail
  und Alarm-Verlauf (mit Zustellzeitpunkt). `SegmentedControl`: nicht gewählte Optionen mit
  besserem Kontrast.

### Wichtig beim Update

- **Migrationen** `0350_calendar_tags_caldav`, `0355_time_marker_single_link` und
  `0360_openholidays` (in dieser Reihenfolge, laufen beim Deploy automatisch).
- **Aktivitäten neu zugeordnet** (Migration `0355_time_marker_single_link`): alle Fotos der Vereine
  mit Aktivitäten werden nach der neuen Regel berechnet. Bisher «entfernte» Zuordnungen gelten nicht
  mehr; «bestätigte» bleiben nur als feste Zuordnung, wo sie der Aufnahmezeit widersprachen (sonst
  entscheidet die Regel). Fotozahlen von Lagern und Perioden werden dadurch kleiner.
- **Neue Python-Abhängigkeit `defusedxml`** (CalDAV-XML ohne DTD/Entitäten); im Backend-Image
  enthalten, eigene Builds brauchen `backend/requirements.txt` neu.
- **Neue Env-Variablen** `OPENHOLIDAYS_ENABLED` (Standard `true`) und `OPENHOLIDAYS_HOST` (Standard
  `openholidaysapi.org`, nur Hostname, https): Backend und `job-worker` brauchen ausgehend HTTPS zu
  diesem Host; `OPENHOLIDAYS_ENABLED=false` schaltet die Quelle ab.
- **CalDAV-Pfade:** Kalender-Apps sprechen `/api/caldav/` an (WebDAV-Methoden `PROPFIND`, `REPORT`,
  `PUT` u. a. mit Basic-Anmeldung per Gerätepasswort), `/.well-known/caldav` leitet das Frontend per
  301 dorthin, das Profil-QR zeigt auf `/connections/apple-profile` (ohne Sitzung erreichbar). Die
  Traefik-Regel für `/api` deckt das ab; ein **eigener vorgeschalteter Proxy** muss diese Methoden
  und den `Authorization`-Header durchlassen und darf `/.well-known/caldav` nicht abfangen.
- **Neuer Job `holiday_sync`** (job-worker, stündliche Prüfung, Abgleich wöchentlich je Verbindung,
  Lock-ID 202600360) erscheint unter `/admin/jobs`.
- **Website:** `DOCUMENT_VERIFY_BASE_URL` wird neu auch an den Frontend-Dienst gegeben (Link «Echtheit
  prüfen» in der Website-Fusszeile, leer = kein Link).

## [1.8.0] - 2026-11-29

### Neu

- **Videos in der Galerie (Inkrement 1).** MP4, MOV und M4V bis 1 GB lassen sich direkt hochladen
  und in der Galerie abspielen: Kachel mit Standbild, Dauer und stummer Vorschau beim Überfahren,
  Foto-Ansicht mit Player (Pfeiltasten blättern weiter, solange der Fokus nicht im Player liegt),
  Filter «Fotos | Videos | Alle», Alben und Suche. Der neue Dienst `media-worker` prüft jedes Video
  in einer Sandbox (ohne Internet und ohne Anmelde-Secrets) und legt, wo nötig, eine abspielbare
  MP4-Kopie an (iPhone-HEVC, 10 Bit, HDR; bis 30 min, längere nur Download). Der Standort wird beim
  Speichern aus der Datei entfernt und nur für Personen mit Standortrecht beim Herunterladen wieder
  eingesetzt; Action-Cam-/Drohnenvideos mit Telemetriespur bekommen Personen ohne Standortrecht als
  bereinigte Fassung (Zwischenspeicher, 14 Tage nach dem letzten Abruf gelöscht). Abspielkopien und
  Vorschauen zählen zum Speicher und werden getrennt ausgewiesen; Vereine können sie unter «Abo und
  Nutzung» abschalten und werden dabei gefragt, ob vorhandene Kopien und Vorschauen gelöscht werden
  sollen (der Dialog nennt den frei werdenden Speicher). Die Kontext-Freigabe «Nur Bilder» heisst
  jetzt «Nur Fotos und Videos» und gibt auch Videos frei. ffmpeg läuft im media-worker zusätzlich mit
  Landlock eingegrenzt (kein Zugriff auf Secrets und App-Code, kein Netz); ohne Landlock im Kernel
  verarbeitet der Dienst keine Videos. Im Abgabe-ZIP bekommen Personen ohne Standortrecht Videos mit
  Telemetriespur nur als bereinigte Fassung (fehlt sie noch, steht das Video in einer Notiz).
  ClamAV prüft Videos bis 1 GB (Puffer auf Platte, ein grosser Scan zur Zeit).
  Betriebsschalter `VIDEO_UPLOADS_ENABLED`. Noch nicht: öffentliche Freigaben (Videos werden dort
  bis auf Weiteres nicht ausgeliefert), Cloud-Import/ZIP-Videos, Abgabebox. Migration `0337_video_assets`.
- **Claude-Zugriff (Inkrement 1, nur lesend).** Mitglieder können ausgewählte Vereinsdaten mit ihrem
  eigenen Claude verbinden (MCP-Connector «Eigenen Connector hinzufügen», OAuth mit PKCE). Gebaut sind
  die Bereiche Protokolle (nur abgeschlossene, Personennamen standardmässig maskiert) und Fotos (ohne
  Ort, Kamera und Seriennummer; Videos nicht). Der Verein schaltet unter Mandant-Einstellungen ›
  Claude-Zugriff frei: Obergrenze der Bereiche, Originale, wer verbinden darf, maximale Laufzeit,
  Namensmaskierung erzwingen; er sieht alle Verbindungen mit Zugriffsprotokoll (ohne Objekt-IDs) und
  kann sie widerrufen. Die Person legt unter «Verknüpfungen» bis zu drei Verbindungen mit Filtern
  an (Vorlagen, Zeitraum, Alben, Einzelfotos, Tags), sieht eine Vorschau dessen, was Claude sähe,
  und bestätigt in Claude auf der Zustimmungsseite. Grenzen je Verbindung (Aufrufe pro Minute/Tag,
  Bilder, Originale, Textmenge), Step-up für jede Erweiterung, Refresh-Token-Rotation mit Widerruf
  bei Wiederverwendung. Plattform-Admin › Claude-Zugriff mit Kennzahlen und Notschalter (nur owner),
  Systemprüfung `claude_connector`, Job `claude_access_cleanup`. Feature `claude_access` (in keinem
  Plan enthalten), Migration `0338_claude_access`. Hinweis in der Oberfläche: die Maskierung ersetzt
  nur bekannte Namen der Vereinspersonen, Spitznamen und Namen Dritter bleiben stehen.

### Wichtig beim Update

- **Zwei neue Dienste:** `media-worker` (Videos, Backend-Image, Netze `media` und `storage`, nur
  `app_database_url` und `storage_credentials_key`) und `claude-connector` (eigener Container mit
  Traefik-Router, nur `/mcp`, `/oauth/*`, `/.well-known/oauth-*`). `deploy.sh` startet beide mit.
- **Neue Env-Variable `CLAUDE_CONNECTOR_DOMAIN`** (z. B. `claude.<domain>`) samt **DNS-Eintrag** auf
  den Server; ohne sie ist der Claude-Zugriff «nicht eingerichtet» und lässt sich nicht einschalten.
  Optional `CLAUDE_ALLOWED_CLIENT_IDS`/`CLAUDE_ALLOWED_REDIRECT_URIS` (Standard: claude.ai). Das
  Frontend bekommt dieselben Werte für die CSP der Zustimmungsseite.
- **Globaler Schalter standardmässig aus:** Plattform-Admin › Claude-Zugriff einschalten (Passkey) und
  das Feature `claude_access` den gewünschten Plänen oder Vereinen geben.
- **clamd-Grenzen:** für Videos bis 1 GB müssen `StreamMaxLength`/`MaxScanSize`/`MaxFileSize` der
  ClamAV-Konfiguration mindestens 1 GB erlauben (`infra/clamav/clamd.conf`: 1100M; eigene clamd-
  Konfigurationen anpassen, auch Speicher des clamav-Dienstes), sonst scheitert der Scan
  grosser Videos.
- **Kernel mit Landlock** (Linux ≥ 5.13, Landlock in der LSM-Liste, z. B. Debian 12/13, Ubuntu ≥ 22.04)
  für den media-worker; fehlt es, meldet der Dienst einen Fehler und verarbeitet keine Videos.
- **Migrationen** `0337_video_assets` und `0338_claude_access` (in dieser Reihenfolge, laufen beim
  Deploy automatisch).

### Behoben

- **eCamp: Aktivitäten ohne Programmnummer im Titel.** «7.1 Morgensport» heisst in hocX «Morgensport»; die Nummer bleibt intern erhalten. Bestehende Aktivitäten passen sich beim nächsten Abgleich an.

## [1.7.0] - 2026-11-29

### Neu

- **Backups: «Verbindung jetzt prüfen».** In den Backup-Einstellungen prüft ein Knopf die Storage Box
  sofort: Lesen (`borg info`, Repository-ID und Verschlüsselung), Schreiben und Sperren (`borg
  with-lock` legt Sperrdateien an und entfernt sie wieder). Der backup-worker prüft beim nächsten
  Durchlauf unter seinem Repository-Lock, also nie parallel zu einem Auftrag, und zeigt das Ergebnis
  je Schritt mit verständlichem Grund. Nur owner, mit Passkey wie bei den Einstellungen, Audit
  `backup.probe.request`. Support sieht das Ergebnis, aber keinen Knopf. Wartet die Prüfung auf ein
  laufendes Backup, eine Integritätsprüfung oder einen Restore, steht das dabei, statt nur «angefordert».
- **Sicherheit › Vorfälle: Aktionen im Vorfall** (nur owner, mit Passkey, Audit):
  «Mandanten informieren» schickt den Vereins-Admins der beteiligten Mandanten eine Mail über den
  bestehenden Versand. Jeder Verein bekommt nur seine eigenen Zahlen und den Zeitraum, keine Netze,
  Pseudonyme oder anderen Vereine. «Gerät widerrufen» widerruft bei Konto-Vorfällen einzelne oder
  alle vertrauenswürdigen Geräte des betroffenen Kontos samt deren Sitzungen; bei Admin-Vorfällen
  sperrt es einen Passkey, nie den letzten nutzbaren. Gehört dieselbe Login-Adresse zu einem
  Vereinskonto und zu einem Plattform-Admin, bietet der Vorfall die Geräte des Vereinskontos und die
  Passkeys des Admins an. «Admin-Sessions beenden» beendet alle Sitzungen des betroffenen
  Plattform-Admins; beim eigenen Vorfall weist der Dialog darauf hin, dass auch die jetzige Sitzung
  endet, danach geht es zur Anmeldung. «Das war ich» bestätigt die eigene Anmeldung von einem neuen
  Gerät: Enthält der Vorfall nur diese Regel, wird er als Fehlalarm abgeschlossen. Sind weitere
  Regeln gebündelt, fällt nur sie weg und der Vorfall bleibt offen.
- **Datei-Import aus Google Drive: Google-Dokumente als PDF.** In den Grundeinstellungen (Schritt
  «Regeln & Vorschau») lässt sich bei Google Drive «PDF statt Office-Format» wählen. Docs, Tabellen
  und Präsentationen kommen dann als PDF. Standard bleibt DOCX/XLSX/PPTX. Die Wahl geht mit der
  Vorschau an den Server und lässt sich bis zum Start ändern; die bereits aufgelisteten
  Google-Dokumente bekommen dabei die passende Endung. Migration `0293_import_google_export_format`.
- **Protokoll-Editor: «Zuletzt geändert von …» je Block.** Unter jedem Blocktitel steht, wer den
  Block zuletzt geändert hat und wann. Grundlage ist ein Änderungsverlauf je Protokoll (wer, wann,
  welcher Block, Art der Änderung; keine Inhalte). Er wird 365 Tage aufbewahrt, verschwindet mit dem
  Protokoll und steht im Vereinsexport und in der Datenauskunft (Migrationen `0283_protocol_revision`,
  `0284_protocol_change_log`).
- **Rückfrage, wenn zwei dasselbe ändern.** Pendenzen, Anliegen, Termine, Traktandentitel und
  Tabellenzellen überschrieben sich bisher still («wer zuletzt speichert, gewinnt»). Jetzt bleiben
  Änderungen an verschiedenen Angaben beide erhalten; bei derselben Angabe zeigt eine Rückfrage beide
  Fassungen: «Fassung von … behalten» oder «Meine übernehmen». Vorgewählt ist die Fassung der anderen
  Person (Enter und Escape behalten sie); die eigene gilt nur nach ausdrücklicher Wahl. Die Rückfrage
  erscheint auch in der Mobil-Ansicht, beim Abhaken und Bearbeiten von Pendenzen.
- **Derselbe Block in zwei Tabs oder Geräten:** Der Block ist im zweiten Fenster als «Von dir in
  einem anderen Tab oder Gerät in Bearbeitung» gesperrt und lässt sich mit «Hier übernehmen» holen.
  Änderungen aus dem einen Fenster erscheinen jetzt auch im anderen.
- **Sitzungsnotizen, hinzugefügte und entfernte Blöcke sowie Titel und Datum des Protokolls**
  erscheinen bei den anderen sofort (vorher erst nach dem Neuladen).
- **Mobil-Editor:** Änderungen an Traktanden, Listen und Blöcken anderer kommen jetzt live an, und
  eine unterbrochene Live-Verbindung wird angezeigt.
- **Externe Quellen: Programm aus eCamp als Aktivitäten für die Fotos.** Unter Einstellungen ›
  «Externe Quellen» verbindet ein Vereins-Admin ein eCamp-Lager (neues Recht «Externe Quellen
  verwalten»). Je Verbindung wählbar: «Nur einmalig» (hocX vergisst das Passwort sofort, Abgleich
  per Klick mit erneuter Anmeldung) oder «Passwort in hocX merken» (nur mit ausdrücklicher
  Zustimmung, verschlüsselt gespeichert, automatischer Abgleich). Lehnt eCamp die Anmeldung ab,
  pausiert die Verbindung, das Passwort wird gelöscht und die einrichtende Person benachrichtigt;
  hocX versucht es nicht endlos weiter. Für eCamp-Konten ohne Passwort (MiData, Google, cevi.db,
  jubla.db) gibt es den Weg über eine hochgeladene Programmdatei.
- **Fotos › Aktivitäten.** Zeiträume mit Titel (aus eCamp, von Hand oder per CSV-Import). Fotos
  werden über ihre Aufnahmezeit automatisch zugeordnet, auch nach einer Datumskorrektur; die
  Foto-Ansicht zeigt die Aktivitäten eines Fotos. Die Fotosuche findet Fotos über den Titel ihrer
  Aktivität. Aktivitäten sind keine Termine.
- **Neues Recht «Aktivitäten verwalten».** Anlegen, Ändern, CSV-Import und das Bestätigen oder
  Entfernen von Zuordnungen. Rollen mit «Fotos verwalten» bekommen es beim Update automatisch.
- **Löschjournal übersteht den Verlust der Datenbank.** Der Backup-Worker legt das Löschjournal
  (nur Art, IDs und Zeitpunkt jeder Löschung) zusätzlich als eigenes kleines Archiv im
  Borg-Repository ab: nach jedem Backup und sonst alle 15 Minuten bei Änderung (Job
  «Löschjournal-Kopie» unter Hintergrundjobs). Die Recovery-CLI (`restore-full`, damit auch
  `deploy.sh --restore-from-backup`) wendet es auf die wiederhergestellte Datenbank an - bisher kamen
  nach einem Katastrophen-Restore alle seit dem Sicherungspunkt gelöschten Personen, Dateien und
  Mandanten unbemerkt zurück. Überspringen nur mit Begründung, auditiert. Neuer Befehl
  `erasure-journal show|apply` für das nachträgliche Anwenden (Datenschutz-Audit DEL-01).
- **Schutz von Sicherungspunkten mit Ablaufdatum.** Vor einem Update geschützte Punkte bleiben
  30 Tage, Rettungspunkte vor einer Wiederherstellung 90 Tage; von Hand geschützte brauchen ein
  Datum. In den Details eines Backups: «geschützt bis», Frist ändern, Schutz aufheben
  (`enqueue-backup --protect-days`). Aufheben und Verkürzen verlangen eine Passkey-Bestätigung,
  Schützen und Verlängern nicht. Das Löschjournal bleibt neu mindestens so lange erhalten wie
  der älteste vorhandene Sicherungspunkt (DEL-02).
- Dokumentation des Löschjournals: Zweck, was journaliert wird und was nicht, Abschalten, Handgriff
  nach einem Restore ohne Replay (RUNBOOK Abschnitt 15, Technik › Backup › Löschjournal; DEL-11).
- **Auftragsbearbeitungsvertrag: Annahme im Vereinsprofil (Datenschutz-Audit LEG-003).** Der
  Betreiber pflegt Versionen des Vertrags unter Konsole › Rechtliches (Entwurf, veröffentlichen;
  owner mit Passkey). Vereine sehen den Vertrag unter Einstellungen › Datenschutz erst, wenn eine
  Version **veröffentlicht** ist, können ihn ansehen, herunterladen und annehmen (Recht
  «Einstellungen verwalten», frische Anmeldung, Audit); gespeichert werden Version, Zeitpunkt,
  Konto (nur die ID), Rolle und die Prüfsumme des Texts. Eine neue Version erzeugt einen Hinweis,
  nie eine Sperre. Die Konsole zeigt, welcher Verein welche Version angenommen hat. Der Vertragstext
  liegt als **Entwurf** unter `docs/legal/avv-entwurf.md` und ist vor der Verwendung juristisch zu
  prüfen. Die Datenauskunft je Person enthält die Annahmen, bei denen ihr Konto als annehmendes
  Konto gespeichert ist (Blatt «Auftragsbearbeitungsvertrag»). Migration `0331_dpa_versions`
  (`dpa_version`, `tenant_dpa_acceptance` mit RLS).
- **Öffentliche Seite «Unterauftragsbearbeiter» (Datenschutz-Audit LEG-004).** Neue Seite der
  Website (`/subprocessors`, verlinkt aus der Datenschutzerklärung) mit der Tabelle Anbieter, Zweck,
  Staat, Datenkategorien. Die Einträge pflegt der Betreiber unter Konsole › Rechtliches (owner mit
  Passkey); ein Anbieterwechsel braucht keinen neuen Build. Leere Liste: die Seite zeigt «wird
  ergänzt», und der neue Systemcheck `subprocessors` warnt. Änderungen verschicken keine Mail: der
  Betreiber informiert die Vereins-Admins ausdrücklich über «Vereine informieren» (Vorschau des
  Empfängerkreises, optional Datum des Wechsels und kurzer Text, Passkey, Audit, höchstens dreimal
  je Stunde). Solange die Liste seit der letzten Information geändert wurde, weist die Konsole
  darauf hin und der Systemcheck `subprocessor_notice` warnt. Es sind keine Anbieter vorbelegt.
  Migration `0332_subprocessors`.
- **Release-Sperre für Platzhalter in den Rechtstexten (Datenschutz-Audit LEG-001).**
  `scripts/check-legal-placeholders.py` findet `[[BITTE ERGÄNZEN: …]]` in
  `frontend/messages/*/legal.json` und in den Texten der Abgabebox. Die CI warnt (Annotation je
  Fundstelle), der Release-Workflow prüft den getesteten Commit und bricht ab. Die Sperre ist
  scharf: alle Platzhalter sind gefüllt, der Übergangsschalter `i18n/legal-placeholders-allowed`
  ist entfernt.
- **Rechtstexte: Betreiberangaben eingetragen.** Datenschutzerklärung und Nutzungsbedingungen nennen
  in allen vier Sprachen den Hosting-Anbieter und Standort (Hetzner Online GmbH, Helsinki), den
  Standort der Datensicherungen (Storage Box, Falkenstein), den E-Mail-Dienst (SMTP2GO), den
  konfigurierten Captcha-Endpunkt (global), die Löschfrist nach Vertragsende (auf Verlangen sofort,
  spätestens 30 Tage) und verweisen auf den Auftragsbearbeitungsvertrag (Einstellungen ›
  Datenschutz) und die Seite «Unterauftragsbearbeiter». Dazu der Ort des Objektspeichers (eigener
  Server bei Hetzner, Helsinki), SMTP2GO mit in der EU gehostetem Konto, die Bedingungen der
  Testphase (30 Tage), Preisänderungen (30 Tage Ankündigung), Zahlungsverzug, Laufzeit und Kündigung
  (30 Tage auf Periodenende) und der Gerichtsstand (Sitz des Betreibers in der Schweiz). Der Absatz
  zum EU-Vertreter entfällt: das Angebot richtet sich an Vereine in der Schweiz.
- **Ablauf «Datenschutzverletzung» im RUNBOOK und längere Aufbewahrung der Belege (Datenschutz-Audit
  LEG-005, LOG-001).** Neuer RUNBOOK-Abschnitt 28: Erkennen und Einstufen, Sofortmassnahmen,
  Beweissicherung, Rollen (Betreiber meldet als Auftragsbearbeiter dem Verein, der Verein der
  Behörde), Fristen getrennt nach DSG Art. 24 / DSV Art. 15 und DSGVO Art. 33/34, Entscheidbaum,
  Vorlage für das Verzeichnis der Verletzungen und Mustertexte für die Meldung an Vereine und an
  Betroffene. Vorfälle im Sicherheitsbereich lassen sich als «Datenschutzverletzung» kennzeichnen
  (owner mit Passkey, Audit) und bleiben dann mindestens 730 statt 365 Tage erhalten (Migration
  `0334_incident_privacy_breach`, `SECURITY_INCIDENT_PRIVACY_BREACH_RETENTION_DAYS`).
- **Plattform-Admin: CSV-Exporte.** Mandantenliste (mit den gesetzten Filtern) und Jahresabschluss
  der Plattform-Kasse als CSV, nur für Admins mit Vollzugriff. Die Dateien enthalten bewusst keine
  Personendaten und sind darum nicht verschlüsselt; jeder Export steht im Audit-Log
  (`admin.tenant_list_exported`, `admin.cashflow_exported`).
- **Admin-API, neue Routen:** `GET /api/admin/tenant-list/export`, `GET /api/admin/cashflow/export`
  (beide owner), `GET /api/admin/error-logs/summary` (owner),
  `GET /api/admin/identity-verification-requests/counts` (jeder Admin, nur Anzahlen).

### Geändert

- **Vorfall: Passkey-Bezeichnungen anderer Admins bleiben verborgen.** Die frei gewählte Bezeichnung eines Passkeys sieht im Vorfall nur noch der Besitzer selbst; andere Owner sehen «Passkey 1», «Passkey 2» mit Einrichtungsdatum und letzter Verwendung.

- **Datei-Import: Zähler bei gleichnamigen Dateien steht vor der Endung.** Zwei gleichnamige Dateien heissen neu «Protokoll (2).docx» statt «Protokoll.docx (2)»; das gilt für alle Cloud-Quellen.
- **Backup «Verbindung prüfen» bei gesperrtem Speicher.** Hält ein anderer Vorgang die Sperre auf dem Backup-Speicher, meldet die Prüfung das innert Sekunden als «gesperrt», statt bis zu zehn Minuten zu warten. Lesen und Schreiben gelten dann als «nicht geprüft».

- **Fotos werden nicht mehr nach dem Uploaddatum einem Termin zugeordnet.** Die automatische Zuordnung gilt nur noch für Fotos mit echtem Aufnahmedatum aus der Datei oder mit einem von Hand gesetzten (korrigierten) Datum. Fotos ohne Aufnahmedatum bleiben ohne Termin, bis jemand ein Datum setzt oder den Termin von Hand wählt. Sortierung und Anzeige ändern sich nicht (dort gilt weiterhin das Uploaddatum als letzte Möglichkeit).

- **Protokoll-Editor: breiterer Inhalt, Gliederung scrollt mit.** Die Lesespalte des Protokolls ist 1080 statt 860 Pixel breit, es ist also mehr Text auf einmal zu sehen, und breite Tabellen und Matrizen haben mehr Platz. Die Gliederung links scrollt jetzt mit: der aktive Punkt bleibt immer sichtbar.

- **Backup-Zeitplan in Schweizer Lokalzeit.** Der Versatz zählt ab Mitternacht Schweizer Zeit statt
  UTC. Die Läufe finden das ganze Jahr zur gleichen Uhrzeit statt; Worker, «Nächstes Backup»,
  Einstellungen und das 7-Tage-Raster rechnen gleich. Bei der Zeitumstellung läuft ein Termin in der
  fehlenden Stunde eine Stunde später, in der doppelten Stunde nur einmal. Migration
  `0291_backup_local_schedule_probe` verschiebt bestehende Werte um 60 Minuten (Winterzeit), die
  heutigen Laufzeiten bleiben also gleich. Der Idempotenzschlüssel bleibt der UTC-Zeitpunkt: kein
  doppeltes Backup direkt nach dem Update.
- **Abo-Seite: Modulnamen und -beschreibungen in der eigenen Sprache.** Name und Beschreibung der
  Module kamen bisher immer deutsch aus der Datenbank. Jetzt haben die Übersetzungen
  `common.features.<code>` und `common.featureDescriptions.<code>` Vorrang (Desktop und Mobil). Die
  Werte aus der Datenbank bleiben der Rückfall, etwa für ein neues Modul ohne Übersetzung. Ein Test
  stellt sicher, dass jedes Modul aus `permissions/features.json` in allen Sprachen Name und
  Beschreibung hat.
- **MFA-Faktoren ohne gespeicherte deutsche Standardbezeichnung.** Neue Authenticator-Apps und
  Passkeys ohne eigenen Namen speichern keine Bezeichnung mehr («Authenticator App für …», «Passkey
  für …»). Die Oberfläche zeigt dann den Typ in der eigenen Sprache (Profil, Plattform-Admin,
  Vereinsverwaltung). Migration `0290_mfa_factor_label_optional` leert bestehende Bezeichnungen nur,
  wenn sie exakt der alten Standardbezeichnung mit der aktuellen E-Mail entsprechen. Eigene Namen
  bleiben.
- **Sicherheit › Vorfälle: mehrere Regeln pro Vorfall.** Regeln, die dieselbe Quelle (Netz) oder
  dasselbe Konto bzw. denselben Plattform-Admin betreffen, landen in einem Vorfall. Die Zeitleiste
  zeigt «Weitere Regel», Liste und Detail die gebündelten Regeln. Plattformweite Regeln (Stuffing,
  Sperren, Limiter) bleiben einzeln. Migration `0292_security_incident_groups` führt bestehende offene
  Vorfälle derselben Quelle in den ältesten zusammen (Zeitleiste und Notizen bleiben, Eintrag
  «zusammengeführt»).
- **Live-Zusammenarbeit: der Server verteilt bestätigte Änderungen.** Bisher meldete der Editor
  seine Änderung selbst an die anderen; ging diese Meldung verloren, sahen sie einen alten Stand.
  Jede bestätigte Änderung trägt jetzt eine lückenlose Revision des Protokolls. Fehlt eine (kurze
  Unterbrechung, Standby, Neustart), lädt der Editor den Stand von selbst nach. Eigene, noch nicht
  gespeicherte Eingaben bleiben dabei stehen (Collaboration-Audit F-03, F-08, F-13).
- **Tabellen (Matrix): Zellen werden einzeln gespeichert.** Zwei Personen in verschiedenen Zellen
  derselben Tabelle überschreiben sich nicht mehr und bekommen keinen Konflikthinweis (F-05). Ein
  Feld nur zu verlassen, speichert nicht mehr.
- **Verbindungsanzeige:** statt «Offline» steht «Abgleich unterbrochen – wird neu verbunden», auch
  für Screenreader. Sperren und Anwesenheit anderer verschwinden bei einer Unterbrechung, statt
  veraltet stehen zu bleiben; nach dem Verbinden fordert der Editor die eigene Sperre neu an (F-14).
- **Anliegen bearbeiten** sendet nur noch die geänderten Angaben.
- Technik: Sperren gelten je Verbindung statt je Person; Grenzen von 10 Verbindungen je Konto und
  20 Nachrichten je Sekunde; verwaiste Sperren nach einem Neustart gelten als frei. Beschreibung:
  Technik-Doku «Live-Zusammenarbeit im Protokoll».
- **Dateien importieren: neuer Aufbau des Assistenten.** Eine Schritt-Leiste zeigt, wo der Import
  steht (bei Cloud-Quellen mit den Unterschritten Dienst wählen, Verbinden, Ordner wählen,
  Auflisten). Die Quellen sind gruppiert in «Direkt aus der Cloud» und «Von diesem Gerät». Rechts
  steht neu «Dein Import» mit Konto, Auswahl (Einträge lassen sich dort entfernen), Umfang im
  Verhältnis zur Grenze pro Import und der Zusage, was hocX mit dem Cloud-Konto macht; darunter
  die bisherigen Importe. Auf schmalen Bildschirmen steht diese Spalte unter dem Schritt.
  Verbinden, Ordnerbaum, Auflisten, Laufansicht (Fortschritt, Kennzahlen, Ablauf je Datei,
  Hinweis bei Drosselung mit Uhrzeit, Karte «Neu anmelden») und Bericht sind neu gestaltet.
- **Dateien importieren: Grundeinstellungen im Schritt «Regeln & Vorschau».** Dateitypen,
  GPS-Daten, Ordnernamen als Tags und Alben per Regel werden nicht mehr bei der Quellenwahl
  festgelegt, sondern zusammen mit den Regeln; die Vorschau rechnet bei jeder Änderung neu. Die
  WebDAV-Vorlagen (kDrive, Nextcloud, andere Adresse) sind Auswahlkarten statt einer Auswahlliste.
- **Dateien importieren: Filterfeld im Ordnerbaum.** «In geöffneten Ordnern filtern» blendet in den
  schon geladenen Ordnern alles aus, was nicht zum Suchtext passt; Treffer bleiben mit ihren
  übergeordneten Ordnern sichtbar. Der Cloud-Dienst wird dafür nicht abgefragt. Escape leert das Feld.
- **Dateien importieren: «Liest gerade …» beim Auflisten.** Während hocX die gewählten Ordner beim
  Cloud-Dienst durchgeht, zeigt der Assistent den Ordner, der gerade gelesen wird. Die Angabe steht
  nur im Auftrag des eigenen Vereins und wird nicht protokolliert.
- **Dateien importieren: Bilderzahl je Album im Bericht.** Der Bericht nennt zu jedem angelegten
  oder ergänzten Album, wie viele Bilder der Import dort eingeordnet hat (bei Importen vor 1.7
  fehlt die Zahl).
- **Dateien importieren: «Andere Quelle» fragt nach, wenn schon etwas gewählt ist.** Ohne Auswahl
  geht es direkt zurück zur Quellenwahl; sind bereits Ordner oder Dateien gewählt, erst nach einer
  Rückfrage.
- **Neue öffentliche Links laufen standardmässig ab (Datenschutz-Audit PBD-003, ABG-002).**
  Freigabelinks für Dateien und Alben und im Dialog angelegte Abgabe-Links bekommen als Vorschlag
  ein Ablaufdatum in 90 Tagen; «Unbefristet» ist eine bewusste Wahl (Schalter im Dialog, API-Feld
  `unlimited`). Ohne Angabe setzt der Server die Frist selbst. Abgabe-Links haben neu überhaupt ein
  Ablaufdatum («Gültig bis», nachträglich änderbar); abgelaufene Links beantwortet die Abgabebox
  wie unbekannte (durchgesetzt in der Datenbank, Migration `0333_submission_link_expiry`).
  Bestehende Links bleiben unverändert, ebenso der Standard-Link neuer Vereine, Kalender-Abos und
  Partner-Freigaben (Begründung je Link-Art: `backend/app/public_links/defaults.py`).
  Unter Einstellungen › Zugangslinks tragen eigene Freigabe- und Abgabe-Links ohne Datum den
  Hinweis «unbefristet»; «Ablaufdatum setzen» legt die Frist direkt in der Zeile fest (neue Route
  `PATCH /api/share-links/{id}/expiry`, nur eigene Links, auditiert). Verlängern, Entfristen und
  das Reaktivieren eines abgelaufenen Links verlangen dieselben Prüfungen wie das Erstellen (Album
  noch teilbar, Erlaubnis des Besitzers, alle Inhalte selbst lesbar); Verkürzen geht immer.
- **Rolle «Leser» startet in neuen Vereinen ohne Kassenbuch und ohne fremde Einreichungen
  (Datenschutz-Audit PBD-001).** Neu angelegte Vereine bekommen die Standardrolle «Leser» ohne
  `finances.read` und ohne `submissions.read`; Zugriff auf Einreichungen bleibt über die Zuweisung
  als Prüfer möglich. **Bestehende Vereine bleiben unverändert** (Migration
  `0330_reader_role_defaults` schreibt nur `hocx_seed_tenant_roles` neu). In den Rollen-Einstellungen
  bestehender Vereine erscheint bei der Leser-Rolle ein Hinweis mit «Hier anpassen», solange sie
  diese Rechte noch hat; es gibt keinen Zwang. Die Rollenvorlage «Mitglied» folgt dem neuen Standard.
- **Plattform-Admin: Tabellen an das Admin-Panel-Design angeglichen** (Lückenliste:
  `audit-reports/plans/2026-11-28-admin-panel-design-luecken.md`).
  - **Jobs:** Kennzahlen (Jobs, OK, Überfällig, Fehlgeschlagen), Suche und Filter «Alle / Probleme /
    Kategorie» (Code in der URL); alle Jobs stehen in einer Tabelle, Probleme zuoberst, mit Kategorie
    als Zweitzeile und Knopf «Verlauf». Die Zeile ist per Tastatur über den Jobnamen erreichbar.
  - **Domains:** Kennzahlen (Domains, Aktiv, Ausstehend, Nicht erreichbar), Filter nach Zweck und
    Zustand (Codes in der URL), Domain als erste Spalte. Der Zweck «Prüfseite» wurde bisher als
    «Abgabebox» angezeigt.
  - **Benutzer suchen:** Filter nach Rolle und MFA (Codes in der URL, der Suchbegriff bleibt draussen),
    E-Mail als Zweitzeile unter dem Namen, Mandant als Link, Login und MFA als Badge; MFA ist
    standardmässig sichtbar.
  - **Plattform-Admins:** E-Mail als Zweitzeile, Rolle und Status als Badge.
  - **Mandanten:** Spalte «Benutzer» zeigt «12 / 15» und «Limit erreicht».
  - **Mandant-Detail:** neue Karte «Abo auf einen Blick» in der Übersicht; Reiter «Benutzer» als
    Standardtabelle mit Suche, Login-Status und E-Mail-Zweitzeile; Reiter «Aktivität» mit Filter
    «Nur Fehlschläge».
  - **Uploads & Scans, Zustellung, Fehler:** Kennzahlen über der Tabelle; Zustellung zusätzlich mit
    Filter «Art».
  - **Umsatz & Abrechnung › Kosten:** Spalte «Pro Monat».
  - **Zähler:** Die Status-Filter der Mandantenliste und der Prüfungen zeigen, wie viele Einträge
    dahinter stehen; im Katalog zeigt die Modul-Tabelle die Anzahl Mandanten je Modul.
  - **Benutzer suchen:** Spalte «Letzte Anmeldung», MFA-Art je Zeile («2 Passkeys + TOTP») und
    Login-Status «Eingeladen» bei offener Einladung.
  - **Fehler:** Suche in Typ, Meldung und Route, Kennzahlen der letzten 24 Stunden mit Vergleich
    zum Vortag, Gruppierung wahlweise nach Route (Kennungen als «{id}»).
- **Admin-API:** `GET /api/admin/domains` kennt `purpose` und `state` und liefert `counts`;
  `GET /api/admin/users` kennt `role` und `mfa` und liefert je Zeile `last_login_at`,
  `mfa_passkey_count`, `mfa_totp` und `invite_pending`; `GET /api/admin/notifications/log` kennt
  `kind` und liefert `counts`; `GET /api/admin/tenants` liefert `status_counts`;
  `GET /api/admin/features` liefert `tenant_count`; `GET /api/admin/error-logs` und `…/groups`
  kennen `q`, die Gruppen zusätzlich `group_by=route`.
- **Plattform-Admin: Zeichen der Konsole wie im Favicon.** Das Zeichen oben in der Seitenleiste ist jetzt dasselbe Bild wie das Favicon der Konsole (dunkler Grund, helles Zeichen), in Light und Dark gleich. Vorher war es im dunklen Design blau.
- **Foto-Ansicht, Seitenleiste nach angepasstem Design:** Aufnahmedatum und Ort stehen gemeinsam
  unter «Wann & wo» als zwei gleich aufgebaute Karten (Symbol und Herkunft, Wert, Aktion, Notiz):
  «Aufnahmedatum · Aus der Kamera (EXIF)» bzw. «Ort · aus GPS / von Hand gesetzt / unbekannt». Die
  Ortskarte erscheint immer (ohne Ort gestrichelt mit «Kein Ort»), «Ändern» bzw. «Ort setzen» steht
  oben rechts in der Karte, «Umgebung zeigen» heisst jetzt «Fotos in der Umgebung» (mit
  Lupensymbol), und jede Herkunft hat eine kurze Notiz. Die Quellenangabe der Ortsdaten steht unter
  «Details». Tags und Keywords teilen sich einen Abschnitt; rechts neben dem Titel steht der Status
  («2 Tags», «nur Suche» bzw. «speichert …»), unter den Tags ein Hinweis, Keywords zeigen ein «#»
  und eine Lupe im Titel. «Analyse» zeigt rechts «Gesicht erkannt» bzw. «Kein Gesicht», die Werte
  haben ein Farbfeld wie ihr Balken, noch nicht analysierte Werte sind zurückgenommen. Keyword-Chips
  und -Hinweis der Seitenleiste nutzten noch die dunkle Viewer-Palette (im hellen Theme kaum
  lesbar); sie folgen jetzt dem App-Theme.

### Behoben

- **Voll-Restore scheiterte am Löschjournal.** Eine nach dem Sicherungspunkt gelöschte einzelne
  Datei einer Einreichung, ein entferntes Word-Import-Dokument, ein Pendenz-Anhang oder ein
  Dokument-Export liessen den Restore mit `erasure_replay_failed` abbrechen, weil die Datei im
  wiederhergestellten Stand wieder verknüpft war; zudem lehnte der Objektspeicher jede nachgespielte
  Dateilöschung ab, weil er den Stand der laufenden statt der wiederhergestellten Datenbank prüfte.
  Blieb nur, das Replay abzuschalten - dann kam alles Gelöschte zurück. Das Replay löscht die
  Verweise jetzt mit; nicht nachspielbare Einträge stehen einzeln (Art, ID, Grund) im Bericht
  (DEL-03).
- Wird das erneute Anwenden der Löschungen bei einem Voll-Restore bewusst abgeschaltet, bleiben die
  Journal-Einträge erhalten (bisher gingen sie mit dem Datenbanktausch verloren).
- **Löschjournal (Security-Review 1.7):** Ein Restore ohne erneutes Anwenden kennzeichnet die
  Einträge der zurückgeholten Objekte als «verzichtet» (Migration `0336`); kein späterer Restore
  löscht sie erneut. Was nachgespielt wird, entscheidet das Journal des Sicherungsstands statt eines
  Zeitfensters. Die Recovery-CLI löscht ganze Mandanten nur mit `--allow-tenant-erasure` (IDs und
  Namen werden angezeigt), lehnt Journal-Einträge mit Zukunftsdatum ab und bricht bei unlesbarem
  jüngstem Journal-Archiv oder einem Journal, das älter ist als der Sicherungspunkt, ab
  (`--accept-journal-gap-reason`). Ein übergrosses Journal wird nicht mehr in den Speicher gelesen.

### Wichtig beim Update

- **Bestehende automatische Termin-Zuordnungen aus dem Uploaddatum werden gelöst** (Migration `0335_photo_event_link_no_upload`): Fotos ohne Aufnahmedatum und ohne korrigiertes Datum, die bisher automatisch an einem Termin hingen, verlieren diese Zuordnung. Von Hand gewählte Zuordnungen, die Fotos selbst und die Alben bleiben unverändert.

- Neue Variablen `CONNECTIONS_SECRET_KEY` (+ `_PREVIOUS`), `ECAMP3_HOST`, `ECAMP3_ENABLED`; neuer
  Hintergrundjob `connection_sync`; Migrationen `0300_connections_time_markers` und
  `0301_time_markers_manage`. Ausgehende
  Verbindungen des Backends zu `app.ecamp3.ch` (https) müssen erlaubt sein.
- **Geschützte Sicherungspunkte laufen neu ab.** Migration `0320` gibt allen bisher unbefristet
  geschützten Punkten eine Frist **ab dem Zeitpunkt des Updates**: vor einem Update geschützte
  30 Tage, alle anderen (Rettungspunkte vor einer Wiederherstellung, von Hand oder per CLI
  geschützte) 90 Tage. Danach gelten für sie die normalen Aufbewahrungsregeln, und sie können
  entfernt werden. Wer einen dieser Punkte länger braucht: System → Backups → Verlauf → «Details» →
  «Geschützt bis» vor Ablauf verlängern.
- **`restore-full` verlangt ein Löschjournal im Repository.** Es entsteht mit dem ersten Lauf des
  Backup-Workers nach dem Update. Ein Restore aus einem Repository ohne Journal (nur Sicherungen
  vor 1.7) braucht `--skip-erasure-replay --skip-erasure-reason "<Begründung>"`; der geführte
  Restore (`deploy.sh --restore-from-backup`) fragt danach.

## [1.6.2] - 2026-11-28

### Behoben

- **Protokollliste auf dem Handy: Status ohne Pille.** Der Status («Geplant», «Vorbereitet» …)
  stand als nackter Text statt als farbige Pille da. Die Regeln dafür (und für den Titel-Link der
  Desktop-Liste) lagen im Editor-CSS, das nur die Protokollseite lädt, nicht die Liste. Sie liegen
  jetzt im CSS der Protokoll-Liste, das beide Seiten laden; Optik im Editor unverändert.
  Die Bereichs-CSS-Prüfung (`scripts/check-css-scopes.py`) prüft jetzt jede Seite einzeln statt nur
  das oberste Routensegment und erkennt so auch CSS aus verschachtelten Layouts, das auf einer
  Nachbarseite gebraucht wird (neu mit Tests in `scripts/tests/test_check_css_scopes.py`).
- **Systemstatus: neue Jobs standen nach einem Update einen Tag lang als «nie gelaufen».** Der erste
  Lauf eines Hintergrundjobs fiel ins Wartungsfenster des Updates und wurde übersprungen; danach
  wartete der Job sein ganzes Intervall ab, Tagesjobs also 24 Stunden (in Produktion nach dem Update
  auf 1.6 bei `security_incident_retention` und `geo_places_update`). Ein wegen Wartung ausgefallener
  Lauf wird jetzt nach einer Minute erneut versucht.
- **Verwaiste Dateien werden aufgeräumt.** Die Warnung «Verwaiste Dateien im Speicher» im
  Systemstatus blieb bisher stehen, bis jemand von Hand aufräumte. Der neue Job
  `orphaned_file_cleanup` (job-worker, täglich) löscht Dateien endgültig, die älter als 7 Tage sind
  und auf die nichts mehr zeigt - nach 7 Tagen und frühestens 24 Stunden nach der ersten
  Feststellung durch den Job. Das Alter der Datei allein genügt nicht: Mandanten-Import,
  Wiederherstellung aus dem Backup und Klon übernehmen das Anlagedatum aus der Quelle und legen die
  Dateien an, bevor die Verweise entstehen; der Job merkt sich deshalb (in Redis), wann er eine
  Datei erstmals als verwaist gesehen hat, und löscht nur, was es 24 Stunden später immer noch ist.
  Ist Redis nicht erreichbar, wird nichts gelöscht. Gelöscht wird über denselben Löschpfad wie bei
  jeder anderen Löschung (Speicherobjekt, Vorschaubild, Löschjournal), mit Audit-Eintrag
  `file.orphan_removed` je Datei. Dateien im Papierkorb sind nicht betroffen. Damit werden auch
  verwaiste Dateikopien aus Mandanten-Klonen aufgeräumt. Die Warnung erscheint weiterhin nach
  24 Stunden, damit ein fehlerhafter Löschpfad auffällt, bevor etwas endgültig gelöscht ist.
- **Plattform-Admin › Einstellungen › Technik endete mit einem Serverfehler.** Die Seite liest den Stand der Datenbankmigrationen; der Laufzeitrolle fehlte das Leserecht auf diese Tabelle («permission denied for table alembic_version»). Migration `0282a_alembic_version_select` vergibt das Leserecht, und die Seite kommt künftig auch ohne diese Angabe. Ein neuer Test prüft, dass die Laufzeitrolle jede Tabelle lesen kann, die nicht ausdrücklich ausgenommen ist.
- **Abnahme-Skript (Test-Host), TH-25:** öffnet im Editor 1a den Pendenzenblock zuerst über
  «Bearbeiten» und stellt den Mauszeiger vor dem Laden in die Bildmitte; am linken Rand öffnete er
  im Schreibmodus die Seitenleiste, deren Overlay alle Klicks schluckte. Crawler und Ladezeit-Messung
  stellen den Mauszeiger ebenso. Kein Produktfehler.

### Sicherheit

- **CI: Sicherheitsprüfungen laufen wieder (Security-Audit 2026-11-28, G-02/G-03).** Der Job
  `security-lint` war seit dem 19.11. auf jedem Pull-Request rot: zuerst wegen eines Altfunds der
  Regel `no-legacy-list-columns` (`tenant_import_service.py` nannte die zwei alten Spalten-Keys
  selbst statt über `list_legacy_adapter.LEGACY_KEYS`), seit der Umstellung auf Python 3.15 weil
  Semgrep 1.181.0 dort bei jedem Scan abstürzt (`semgrep-core exited with -11!`) - damit lief auch
  `check-security-rules.py` nicht mehr. Der Job nutzt wieder Python 3.13, jede Prüfung läuft
  unabhängig von der vorherigen, und er läuft neu auch bei Pushes auf `main` (Vergleich mit dem
  Stand vor dem Push). Der wöchentliche `rbac-audit` scheiterte seit dem 16.11. an der Migration
  `0168_s3_only` (`LOCAL_S3_*` fehlten); er startet jetzt wie `backend-tests` ein Garage.
- **Start-Check der Datenbankrolle (A-02).** Fehlte `APP_DATABASE_URL`, verband sich die Laufzeit
  still als Owner-Rolle, und die Row-Level-Security war ohne jede Meldung wirkungslos. In Produktion
  bricht der Start jetzt mit `FATAL: …` ab: storage-, document- und job-worker ohne
  `APP_DATABASE_URL` schon beim Laden der Konfiguration, das Backend beim Start - ohne die Variable
  oder wenn die verbundene Rolle `SUPERUSER` bzw. `BYPASSRLS` hat oder als Eigentümerin der
  Tabellen die Policies umgeht (`row_security_active`, `app/core/db_role_guard.py`).
  Ausserhalb der Produktion bleibt es bei einer Warnung im Log. Migration, `admin_cli`,
  `maintenance_cli` und der backup-worker (braucht die Owner-Rolle) sind nicht betroffen.
- **Admin-API nimmt keine Aufrufe aus dem Origin der Hauptdomain mehr an (B-01).** CORS-Allowlist
  und Origin-Prüfung galten für alle Pfade gleich; lag die Admin-Domain unter derselben Domain wie
  die Hauptanwendung, hätte ein Skript im Origin der Mandanten-App die Admin-API mit dem
  Admin-Cookie lesen können. Für `/api/admin` weist das Admin-Gate jetzt jeden `Origin` ausser
  `https://<TRAEFIK_ADMIN_DOMAIN>` mit derselben 404 wie für einen unbekannten Pfad ab - auch für
  GET und OPTIONS, ohne `Access-Control-Allow-Origin`. Das Panel (same-origin) und Aufrufe ohne
  `Origin` funktionieren unverändert; in Entwicklung und E2E gelten same-origin und die lokalen
  Dev-Origins.
- **Systemstatus: neue Prüfung «Admin-Konten ohne Passkey» (B-02).** Solange ein aktives
  Plattform-Admin-Konto keinen Passkey hat, genügt das Passwort allein, um den ersten zu
  hinterlegen. Besteht so ein Konto länger als 24 Stunden, warnen `/admin/system` und ntfy.
- **Worker ohne unnötige Zugangsdaten (F-02, F-07).** Der storage-worker bekommt die
  Owner-Datenbank-URL nicht mehr (er arbeitet als `hocx_app`), und der Prozess nutzt für
  `AUTH_SECRET`/`ADMIN_AUTH_SECRET` nur noch Zufallswerte; der backup-worker ebenso für
  `AUTH_SECRET`. Kein Codepfad der beiden Dienste braucht diese Werte. Die tote `REDIS_URL` des
  backup-workers ist entfernt. Die Secret-Dateien für `AUTH_SECRET` (beide Worker) und
  `ADMIN_AUTH_SECRET` (storage-worker) bleiben in `docker-compose.release.yml` noch für dieses
  eine Release eingehängt, weil ein Rollback die Images von 1.6.1 mit der neuen Compose-Datei
  startet und deren Worker ohne die Werte nicht starten; sie entfallen mit dem nächsten Release.
- **E-Mail-Versand: in Produktion nicht mehr ohne Transportverschlüsselung (Datenschutz-Audit
  2026-11-28, INV-04/LEG-009).** Mit der SMTP-Einstellung «Keine» gingen die Anmeldung am
  Mailserver und alle Mails (Reset-Links, Anmeldecodes, Bussen) im Klartext über das Netz. In
  Produktion ist «Keine» jetzt nur noch für einen lokalen Mailserver zulässig (`localhost`,
  Loopback-Adresse oder Docker-Dienstname ohne Punkt, der mit einem Buchstaben beginnt und beim
  Versand ausschliesslich auf Loopback-, private oder Link-lokale Adressen auflöst): das Speichern einer anderen Einstellung wird
  abgelehnt, und eine bereits gespeicherte versendet nichts mehr - der Systemstatus meldet dann
  «E-Mail-Versand gestört: TLS-Verbindung scheitert». **Vor dem Update prüfen:** steht unter
  Adminportal → Einstellungen → Benachrichtigungen ein externer SMTP-Server mit «Keine», auf
  STARTTLS oder SSL/TLS umstellen. Entwicklungs-, E2E- und Test-Stacks sind nicht betroffen.
- **Öffentliche Freigabelinks erscheinen nicht mehr in Suchmaschinen (Datenschutz-Audit
  2026-11-28, ABG-004).** `robots.txt` verhindert nur das Crawlen; ein in einem Forum oder auf
  einer Website geposteter Link `/share/<token>` konnte trotzdem als URL im Suchindex landen. Die
  Seite und alle Antworten unter `/api/public/share/` tragen jetzt `X-Robots-Tag: noindex,
  nofollow` und `Referrer-Policy: no-referrer`; dasselbe gilt für «Meine Abgabe»
  (`/abgabe/verwalten`), `noindex` zusätzlich für die Kontoseiten unter `/auth/`. Damit Crawler den
  Header überhaupt lesen, erlaubt `robots.txt` der App-Domain jetzt ausdrücklich `/share/`,
  `/abgabe/` und `/api/public/share/`; alles andere bleibt gesperrt. Abgabebox (liefert keine
  `robots.txt`, also nichts gesperrt) und Kalender-Abos setzten die Header bereits.

## [1.6.1] - 2026-11-26

### Behoben

- **Protokoll-Editor, Mitschreiben zu zweit: letzter Text kam bei den anderen nicht an.** Wer einen
  Textblock direkt nach dem Tippen verliess (Escape, «Fertig», Klick daneben), gab die Sperre frei,
  bevor die entprellte Speicherung lief. Der Server verwarf die anschliessende Live-Meldung, die
  anderen sahen den alten Stand und stiessen beim Nachbessern auf einen «Konflikt». Die Sperre wird
  jetzt erst freigegeben, wenn die Speicherungen des Blocks (Text und Blockeinstellungen) samt
  Live-Meldung durch sind (Collaboration-Audit F-01).
- **Aufzählungen, Tabellen und Matrizen: eigene schnelle Änderungen gingen verloren.** Zwei
  Speicherungen desselben Blocks kurz hintereinander (Punkt bearbeiten und sofort «+ Punkt»,
  Zelle bearbeiten und sofort «Spalte hinzufügen», zweimal «Löschen») liefen parallel mit derselben
  Version; die zweite scheiterte mit 409, und die Meldung behauptete, jemand anderes habe geändert.
  Speicherungen laufen jetzt pro Block nacheinander mit der Version der letzten Antwort; der Hinweis
  erscheint nur noch bei einer echten Änderung durch andere (F-04).
- **Live-Zusammenarbeit brach ab rund 100 offenen Editoren je Backend-Prozess ab.** Jede
  Verbindung belegte eine eigene Redis-Verbindung; darüber zeigte der Editor «Offline», ohne dass
  ein Fehler im Fehlerprotokoll erschien. Jetzt teilt sich jeder Prozess ein Pub/Sub-Abonnement und
  verteilt die Meldungen an die eigenen Verbindungen des jeweiligen Protokolls. Fehler beim Abo
  landen im Fehlerprotokoll, die Verbindung wird sauber mit «später erneut» (1013) geschlossen (F-02).
- **Mobil: Sitzungsnotizen verloren die letzte Eingabe**, wenn das Notizblatt ohne «Schliessen»
  verschwand (Navigation, Wechsel zwischen Desktop- und Mobil-Ansicht). Wartender Text wird jetzt
  sofort gespeichert (F-09).

## [1.6.0] - 2026-11-26

### Hinzugefügt

- **Datenschutzerklärung und Nutzungsbedingungen auf der Website:** zwei neue öffentliche Seiten
  `https://<website-domain>/privacy` und `/terms` (ohne Anmeldung, in allen vier Sprachen, Deutsch
  massgebend), mit Inhaltsverzeichnis und Ankern, verlinkt in der Fusszeile der Website und
  gegenseitig. Die Datenschutzerklärung beschreibt die tatsächliche Bearbeitung (Rollen Verein/hocX,
  Abgabebox, Passwort-Leak-Prüfung, GeoIP, Foto-Standorte, Sicherheitsereignisse, Aufbewahrung,
  Backups) und den Cloud-Import mit eigenem Abschnitt zu Google-Daten (Limited Use), wie ihn Google
  und Microsoft für die App-Registrierung verlangen. Offene Angaben sind als `[[BITTE ERGÄNZEN: …]]`
  markiert (`frontend/messages/<locale>/legal.json`).
- **Protokoll-Editor neu (Design «Protokoll-Editor 1a», 1.6):** Kopf mit Status, Titel,
  Speicherstatus (speichert / gespeichert / offline mit wartenden Änderungen / Fehler mit Sprung zum
  Block), Anwesenden, Suche, Export und dem Knopf für den nächsten Schritt; links eine Gliederung
  mit Kurzinfo je Punkt, rechts alle Punkte untereinander. Texte, Aufzählungen und Pendenzen werden
  gelesen, bis man einen Block mit **Bearbeiten** (oder Strg/⌘+Enter) öffnet; nur dort lädt der
  Editor. Unten ein Dock mit den Schubladen **Notizen**, **Pendenz** (neu mit «Zu Punkt»),
  **Anliegen** und **Status & Zusammenarbeit** (wer wo mitarbeitet, Anwesenheit, Tastenkürzel,
  «Status zurücksetzen»). Auf Tablets lässt sich die Gliederung einblenden.
- **Traktanden im Protokoll bearbeiten:** hinzufügen (unter der Gliederung), umbenennen und im
  Vorbereitungsmodus aus- und einblenden, sortieren per Ziehen oder Alt+Pfeil (eine Anfrage, live bei
  allen). Die Vorlage ändert sich dabei nie: beim **Protokoll abschliessen** listet die Rückfrage
  jede Abweichung einzeln und übernimmt nur die gewählten in die Vorlage (mit dem Recht zur
  Vorlagenbearbeitung, sonst nur Hinweis).
- **Dateien importieren (Datei-Import P0, 1.6):** Unter *Dateien › Importieren* übernimmt ein Verein
  eine bestehende Ablage in einem Durchgang - als ZIP-Archiv (auch mehrere Teilarchive von
  Google Takeout, der Ordner «Takeout» wird erkannt) oder als Ordner-Upload aus dem Browser (nur die
  benötigten Dateien werden übertragen). Regeln nach Ordner, Pfad-Muster und Dateiname (regulärer
  Ausdruck, ReDoS-sicher über RE2) setzen Tags, ein geschätztes Aufnahmedatum (nur wenn es fehlt),
  schliessen Dateien aus oder ordnen Bilder in Alben ein (bestehendes Album oder ein Album je
  Ordner; abschaltbar und standardmässig aus, gleichnamige Alben werden ergänzt). Bei Google Takeout
  übernimmt der Import das Aufnahmedatum aus den Metadaten-Dateien, wenn das Foto selbst keines hat.
  Bereits vorhandene Dateien bekommen Tags und Alben dazu («Duplikat, ergänzt»). Vorschau mit Treffern je Regel, Konflikten und Kontingent-Prüfung vor dem Start; der
  Import läuft im Hintergrund (job-worker, Job `cloud_import`) mit Fortschritt, Abbruch und
  Fortsetzen, danach ein Bericht je Datei. Jede Datei durchläuft die normale Upload-Pipeline
  (Virenprüfung, Inhaltstyp, Grössen, Duplikate, Kontingent). Grenzen: 50 000 Dateien und 100 GB je
  Import, ein Import je Verein gleichzeitig.
- Neue Berechtigung **Dateien importieren** (`files.import`), standardmässig nur für Administratoren.
- **Upload-Verlauf (1.6):** Jeder Upload ist ein Vorgang – über alle Pakete eines Dialogs, den
  Vorab-Abgleich und vom Browser abgelehnte Dateien hinweg. *Fotos › Uploads* und *Ablage › Uploads*
  zeigen je Upload Person, Weg (Foto, Ablage, Pendenz, Abgabebox, persönlicher Link, Word-, Datei-
  und Plattform-Import, Protokollbilder je Protokoll und Tag), Bezug und Ergebnis («48 hochgeladen ·
  3 Duplikate · 1 abgelehnt»). Im Vorgang: Fotoraster nur dieses Uploads mit «Alle dieses Uploads
  auswählen» (bis 10 000, Bulk-Aktionen in Teilen mit Fortschritt und Abbruch), Ergebnisliste je Datei
  mit Grund, Kameras (gleiche Modelle über ein verschlüsseltes Kürzel der Seriennummer getrennt,
  Vorschlag aus der GPS-Zeit) und Datumskorrekturen. Nach dem Upload «Bearbeiten» im Hinweis und ein
  ausblendbarer Hinweisstreifen; die Foto-Ansicht verlinkt den Upload. Sichtbar mit dem Recht des
  Bereichs, eigene Uploads immer. Ältere Uploads werden rekonstruiert und so gekennzeichnet.
  Vereinsexport und Datenauskunft enthalten den Verlauf mit den Einträgen je Datei (auch abgelehnte
  Dateinamen), die Datei-Importe mit Quellpfad und die Datumskorrekturen.
- **Aufnahmedatum verschieben** um Tage, Stunden und **Minuten** mit Richtung früher/später oder
  **nach Referenzfoto** (richtige Uhrzeit eingeben oder gleicher Moment einer anderen Kamera),
  **Vorschau** mit Tages- und Terminwechseln und **Rückgängig** (exakt, solange die Fotos existieren).
  Grosse Auswahlen werden in Teilen zu 500 verarbeitet. Termin-Zuordnungen werden nur für Fotos
  neu berechnet, deren Tag wechselt.
- **Datum setzen im Upload-Vorgang:** Neben dem Verschieben setzt «Datum setzen …» ein festes Datum
  (optional mit Uhrzeit) für alle Fotos eines Uploads, für die Fotos einer Kamera oder für die in der
  Ergebnisliste ausgewählten Dateien - mit Vorschau, Rückgängig im Reiter «Datumskorrekturen» (zeigt
  den gesetzten Wert) und Audit-Eintrag mit Bezug zum Upload. Dokumente haben kein Aufnahmedatum,
  bleiben unverändert und werden für Personen mit «Dateien verwalten» als solche gemeldet.
- **Kamera-Kürzel für bestehende Fotos:** Der neue Hintergrundjob «Kamera-Kürzel nachtragen»
  (`camera_serial_backfill`, job-worker) liest bei Fotos von vor 1.6 die Seriennummer aus der EXIF und
  speichert wie beim Upload nur das Kürzel je Verein (nie die Seriennummer). Er arbeitet je Verein in
  Teilen, merkt sich den Stand und setzt nach einem Neustart fort; gleiche Kameramodelle erscheinen
  danach auch in älteren Uploads getrennt. Migration `0253_camera_serial_backfill`.
- **Ablehnungs-Zeilen im Upload-Verlauf:** Dateien, die beim ZIP-Upload in Fotos (kein Bild, zu
  gross, beschädigter Eintrag, ungültiges oder leeres ZIP), bei Protokollbildern (Format, Grösse,
  Virenfund, Duplikat, Speicher voll) oder in der Abgabebox (Typ, Grösse, Inhalt, zu viele Dateien,
  Speicher, Virenfund, Duplikat) abgelehnt werden, erscheinen als Zeile mit Grund im Vorgang - bei
  ZIP-Einträgen mit dem Namen des Archivs. Die Abgabebox meldet dafür je Datei eine Zeile in ihr
  Protokoll, ohne neue Rechte; Absender sehen weiterhin keine Duplikat-Meldung. Migration
  `0254_upload_rejections`.
- Mehrfachauswahl **Termin zuordnen**: fest mit einem Termin verknüpfen oder an die automatische
  Zuordnung nach Datum zurückgeben.
- **Foto-Standorte (1.6):** Fotos mit GPS bekommen automatisch einen Ortsnamen («Nähe
  Blüemlisalphütte, Kandersteg BE») – präzise Orte wie Hütten, Gipfel, Pässe, Seen und Flurnamen in
  der Nähe, sonst die Ortschaft mit Kanton bzw. Land. Der Ort steht in der Foto-Ansicht unter dem
  Dateinamen; ein Klick zeigt Fotos aus der Umgebung. Die Fotosuche schlägt passende Orte vor
  (Treffertyp «Ort», unscharf, Umlaute egal) und filtert dann auf den Umkreis – Gipfel/Hütte ~2 km,
  Dorf ~5 km, Stadt/Region ~20 km, mit «+10 km» erweiterbar, näher steht weiter oben, kombinierbar
  mit Suchbegriffen und Tags. Ortsnamen sind auch als Suchwörter auffindbar. Fotos ohne GPS
  bekommen ihren Ort von Hand (Foto-Ansicht, Mehrfachauswahl **Ort**, *Upload › Ort für alle Fotos
  setzen*, mit Rückgängig, `photos.manage`, auditiert); echtes GPS wird nie überschrieben.
  Ortsnamen sehen alle, die das Foto sehen; Koordinaten bleiben bei der bisherigen Berechtigung.
  Freigabe-Links und Partner geteilter Alben bekommen keinen Ort. Ortsdaten liegen offline in der
  Datenbank (GeoNames CC BY 4.0, swissNAMES3D © swisstopo); keine Koordinaten gehen an Dienste.
- **Traktanden im Protokoll anpassen (Protokoll-Editor 1a, Backend):** Traktanden lassen sich im
  Protokoll hinzufügen (mit leerem Textblock, nur in diesem Protokoll), umbenennen, aus-/einblenden
  und in einem Schritt umsortieren (`PUT /api/protocols/{id}/element-order`, 409 bei veralteter
  Reihenfolge). Die Vorlage ändert sich dadurch nie; andere Teilnehmende sehen die Änderungen live.
  «Elemente aus Vorlage neu laden» behält hinzugefügte Traktanden (auch leere), eigene Titel,
  eigene Sichtbarkeit und eine eigene Reihenfolge. Folgeprotokolle entstehen weiter aus der Vorlage.
- **Abweichungen von der Vorlage beim Abschliessen:** `GET /api/protocols/{id}/template-changes`
  listet neue, umbenannte, ausgeblendete Traktanden und eine geänderte Reihenfolge mit alten und
  neuen Werten; `POST …/template-changes/apply` übernimmt eine Auswahl in die Vorlage (Recht
  «Vorlagen bearbeiten», eine Vorlagenversion, Audit-Eintrag; geteilte Bausteine werden nur für
  diese Vorlage umbenannt). Das Abschliessen selbst hängt nicht davon ab.
- **Wo ist wer:** Der Live-Kanal eines Protokolls meldet gedrosselt, welches Traktandum bzw. welchen
  Block die anderen Teilnehmenden gerade ansehen oder bearbeiten (`presence_focus`).
- **Bildunterschrift nachträglich ändern** (`PATCH /api/protocol-images/{id}`, höchstens 500 Zeichen,
  Regeln wie beim Bearbeiten des Blocks).
- Vorlagen-Traktanden haben eine Sichtbarkeit (`is_visible`), die neue Protokolle übernehmen
  (Migration `0270_protocol_agenda_edit`).

- **Konsole › Audit-Log: gespeicherte Ansichten und Token-Suche (1.6):** Ansichten «Alle Ereignisse»,
  «Fehlgeschlagen», «Anmeldungen», «Löschungen», «Plattform-Admin» und «Datenschutz» mit Zählern für
  den gewählten Zeitraum. Das Suchfeld versteht `quelle:`, `aktion:` und `vorgang:` (z. B.
  `vorgang:gelöscht`); `person:` und `mandant:` öffnen die Auswahl (Personen über die Admin-Suche,
  Mandanten über die Mandantensuche) – in der Adresse stehen nur IDs, nie Namen.
- **Konsole › Sicherheit › Alarmregeln (1.6, vorher «Warnungen»):** alle zehn Regeln mit aktuellem
  Messwert gegen die Schwelle – auch unterhalb («ruhig», «nahe Schwelle», «ausgelöst») –, Bedingung in
  Worten, Kurve der letzten 24 h je Regel (mit Tabellenalternative), Auslösungen der letzten 30 Tage
  aus dem Systemmonitor und die wirksamen Einstellungen (nur lesen, geändert wird in der
  Serverkonfiguration). Zu jeder ausgelösten Warnung führt ein Link zu ihrem Vorfall.
- **Konsole › Sicherheit › Anmeldeereignisse neu (1.6):** Filter nach Konto-, Netz- und
  Geräte-Pseudonym (Klick auf ein Pseudonym oder Eingabe wie `netz:3f9a1c07`), Land, Typ, Ergebnis
  und Mandant (Suche statt Mandantenliste); der Zeitraum ist Pflicht (1 h bis 14 Tage). Ein
  Histogramm zeigt die gefilterten Ereignisse (mit Tabellenalternative), die Ergebnis-Reiter zählen
  mit. Ansicht «Nach Netz» bzw. «Nach Konto» gruppiert die Treffer. Blättern ohne Offset
  (Keyset), Live-Aktualisierung alle 30 s. Das Detail erklärt das Risiko mit den Gewichten der
  Gründe (ab 1.6 gespeichert, ältere Ereignisse nur mit Gründen), zeigt «Spur verfolgen» (gleiches
  Netz, Konto, Land) und bietet «Quelle sperren» – sperrt das Netz des Ereignisses (/24, /48) mit
  Passkey-Bestätigung. Filter stehen in der URL, nur als Codes und Pseudonym-Präfixe.
- **Konsole › Sicherheit › Sperren neu (1.6):** Abwehrleiter mit allen fünf Stufen (Stufen 1–3 als
  Ereignisse der letzten 24 h, 4–5 als aktive Sperren), Karten je Sperre mit Countdown, Grund,
  Zähler «Abgewiesen», gesetzt von, **Verlängern** (macht die Sperre zur manuellen Sperre Stufe 5,
  Begründung Pflicht) und Aufheben – beides mit Passkey-Bestätigung und Audit-Eintrag. Verlauf der
  letzten 7 Tage als Zeitleiste je Quelle (mit Tabellenalternative). Die manuelle Sperre bietet
  Voreinstellungen (1 h bis 30 Tage) und freie Minuten. Neu kann eine Sperre auch einen
  **Netz-Fingerprint** (Pseudonym der Anmeldeereignisse, /24 bzw. /48) treffen; Plattform-Admins
  bleiben ausgenommen. `block.set`/`block.clear` tragen jetzt gekürztes Subjekt, Admin und
  Vorfall.
- **Aufgabenpakete: Pendenz erst vor dem Termin erstellen:** Bei Wiederholung «Pro Termin» lässt
  sich optional festlegen, dass die Pendenz eines Termins erst X Tage vor dem Termin entsteht
  (`recurrence_json.create_days_before`, 0–3650, keine Migration). Der tägliche Lauf
  `task_package_rollover` und die Abgleiche nach Terminänderungen legen sie ab dem Stichtag an
  (Schweizer Datum, spätestens am Folgetag), auch für Termine kurz nach dem Zykluswechsel (die
  Pendenz gehört zum neuen Zyklus, kein Duplikat beim Wechsel); verschobene Termine zählen mit dem
  neuen Datum, schon angelegte Pendenzen bleiben und werden wie bisher nachgeführt. Die Vorschau zeigt «Entsteht am …»,
  die Übersicht «erstellt X Tage vor dem Termin»; liegt die Fälligkeit vor dem Erstelldatum, weist
  das Formular darauf hin.
- **Sicherheit › Vorfälle (Plattform-Admin):** Ausgelöste Alarmregeln des Anmeldeschutzes werden
  automatisch zu Vorfällen gebündelt, genau einer pro Regel und Quelle. Jeder Vorfall hat Status
  (Neu, In Bearbeitung, Erledigt, Fehlalarm), eine zuständige Person, Notizen und eine Zeitleiste
  mit Auslösungen, Abklingen, Sperren und Änderungen. Liste oder Board, Filter nach Status, Schwere
  und Zuständigkeit (in der Adresse), Kennzahlen offen, ohne Zuständige, Ø bis Übernahme, Ø bis
  erledigt und Fehlalarm-Quote. Aus einem Netz-Vorfall lässt sich das Netz manuell sperren
  (Stufe 5). Jede Änderung braucht den Passkey und steht im Audit-Log. Nur für Owner. Vorfälle
  werden 365 Tage nach der letzten Aktivität gelöscht (neuer Job «Aufbewahrung Sicherheitsvorfälle»),
  mit einem Mandanten auch seine Vorfälle (Migration 0282).
- **Sicherheit › Lagebild** ersetzt die bisherige Sicherheits-Übersicht: Lage-Stufe (ruhig, erhöht,
  Angriff, Angriffsmodus), Kennzahlen für 24 h oder 7 Tage mit Vorperiode und Verlauf,
  Vorfall-Warteschlange mit Detail, Verlauf der Anmeldungen mit Vorfall-Markierungen, Fehlversuche
  nach Wochentag und Stunde, Messwert jeder Alarmregel gegen die Schwelle, Herkunft nach Land sowie
  auffällige Netze und Konten. Jedes Diagramm mit Tabelle und Zusammenfassung; Live-Aktualisierung
  alle 30 Sekunden, abschaltbar.
- **Datei-Import direkt aus Microsoft OneDrive und SharePoint (P1):** Neue Quelle «Microsoft
  OneDrive / SharePoint» im Import-Assistenten für private Microsoft-Konten, OneDrive for Business und
  SharePoint-Bibliotheken. Anmeldung direkt bei Microsoft (OAuth mit PKCE), danach ein eigener
  Ordnerbaum in hocX (kein Microsoft-Picker): Ordner und Dateien ankreuzen, Ebenen werden nachgeladen,
  per Tastatur bedienbar. hocX fragt zuerst nur Lesezugriff auf die eigenen Dateien an; «Für mich
  freigegeben» (Geschäftskonten) und SharePoint brauchen eine zweite Zustimmung, erst wenn man sie
  öffnet. Verlangt die Organisation eine Freigabe durch ihre IT, zeigt der Assistent eine Anleitung
  mit Freigabe-Link für die Administratoren. Das Auflisten und der Download laufen im Hintergrund
  (job-worker); danach gelten Regeln, Vorschau, Bericht und die normale Upload-Pipeline wie beim
  ZIP-Import. Bremst Microsoft (429/503), pausiert der Import ohne Fehler; verlangt Microsoft eine
  neue Anmeldung (z. B. nach einem Passwortwechsel), wartet der Import bis zu 7 Tage, die Person
  bekommt eine E-Mail (neue Kategorie «Datei-Import») und setzt mit «Neu anmelden» fort. Der Zugang
  wird verschlüsselt gespeichert und gelöscht, sobald der Import endet; «Verbindung trennen» löscht
  ihn sofort. Der Anbieter erscheint nur, wenn der Betreiber ihn eingerichtet hat.
- **Fundament für weitere Cloud-Quellen:** gemeinsame Adapter-Schnittstelle, Verbindungen mit
  verschlüsselten Tokens, OAuth-Callback, Ordnerbaum, Hintergrund-Download mit Wiederaufnahme und
  Monitoring - Google Drive, Google Fotos, WebDAV und Dropbox schliessen daran an.
- **Datei-Import aus Google Drive:** Nach der Anmeldung bei Google wählt man die Dateien in der
  Google-Auswahl (Picker) aus, auch aus geteilten Ablagen, bis 200 pro Durchgang. hocX bekommt nur auf
  diese Dateien Zugriff (`drive.file`, kein Lesezugriff aufs ganze Drive). Google Docs, Tabellen und
  Präsentationen kommen als Word, Excel und PowerPoint, Zeichnungen als PDF; Exporte über 10 MB laufen
  über die Exportlinks von Google, sonst stehen sie als «zu gross» im Bericht. Formulare, Sites und
  Verknüpfungen erscheinen als «nicht unterstützt». Ganze Ordner weiterhin über Google Takeout (ZIP).
- **Datei-Import aus Google Fotos:** Fotos werden direkt in Google Fotos ausgewählt (Photos Picker API,
  neues Fenster); der Assistent merkt das Ende der Auswahl von selbst und listet die Fotos im Ordner
  «Google Fotos» auf. Videos werden nicht übernommen.
- Beide Google-Quellen erscheinen nur, wenn der Betreiber das Google-Projekt eingerichtet hat (neue
  Variablen `CLOUD_IMPORT_GOOGLE_CLIENT_ID`, `CLOUD_IMPORT_GOOGLE_CLIENT_SECRET` (Secret),
  `CLOUD_IMPORT_GOOGLE_API_KEY`, `CLOUD_IMPORT_GOOGLE_APP_ID`, `CLOUD_IMPORT_PICKER_DOMAIN` (nur Drive), optional
  `CLOUD_IMPORT_GOOGLE_CLIENT_SECRET_EXPIRES`; RUNBOOK 27.2). Wurde bei der Anmeldung der Zugriff auf
  Dateien bzw. Fotos abgewählt, bietet der Assistent «Neu anmelden» an. Nach dem Import löscht hocX den
  Zugang und widerruft ihn zusätzlich bei Google.
- **Datei-Import aus WebDAV (kDrive, Nextcloud, SwissDisk …):** neue Quelle im Assistenten unter
  *Dateien › Importieren*. Der Verein wählt eine Vorlage (Infomaniak kDrive: nur Benutzer und
  App-Passwort; Nextcloud: zusätzlich die Serveradresse) oder gibt eine WebDAV-Adresse ein. hocX
  prüft Adresse und Zugangsdaten sofort, speichert das App-Passwort nur verschlüsselt
  (`CLOUD_IMPORT_TOKEN_KEY`) und löscht es mit dem Ende des Imports. Lehnt der Speicher das
  Passwort später ab, pausiert der Import und läuft nach erneuter Eingabe weiter. Strenger
  SSRF-Schutz: nur `https` auf Port 443/8443, keine internen oder privaten Adressen (DNS-Prüfung
  mit gepinnter Adresse gegen DNS-Rebinding, auch IPv6/NAT64/6to4), jeder Redirect neu geprüft,
  Grössen- und Zeitgrenzen, PROPFIND-XML ohne DTD (kein XXE). Neuer Schalter
  `CLOUD_IMPORT_WEBDAV_ENABLED` (Standard `true`). Anleitung für App-Passwörter bei kDrive und
  Nextcloud in der Benutzerdoku.
- **Datei-Import aus Dropbox:** Anmeldung mit OAuth + PKCE (nur Lesen: `files.metadata.read`,
  `files.content.read`), eigener Ordnerbaum mit seitenweisem Laden, Download im Hintergrund,
  Drosselung von Dropbox wird abgewartet, Token-Widerruf nach dem Import. Erscheint nur mit
  `CLOUD_IMPORT_DROPBOX_APP_KEY` und `CLOUD_IMPORT_DROPBOX_APP_SECRET` (Secret, nur backend und
  job-worker). Einrichtung inkl. Produktionsfreigabe ab 50 Konten: RUNBOOK 27.3.
- **Mails zum Datei-Import (alle Quellen, auch ZIP/Ordner):** «Import abgeschlossen» bzw. «Import
  unterbrochen» mit Zahlen, Grund und Link zum Bericht, nur an die Person, die den Import gestartet
  hat (Kategorie «Datei-Import», abschaltbar).
- **Plattform-Admin › Datei-Importe:** laufende Importe aller Organisationen (nur Zahlen), Kennzahlen der
  letzten 30 Tage je Tag und Quelle und ein Notfall-Abbruch (auditiert).
- Cloud-Downloads laufen parallel (Standard 2 je Import) und werden je Konto über einen gemeinsamen
  Token-Bucket gebremst, zusätzlich zu den Drosselhinweisen des Anbieters.
- Systemstatus: neue Prüfung **Cloud-Import** (aktive und hängende Importe, wartende Anmeldungen,
  Ablauf des Client-Secrets mit Warnung 30 Tage vorher).

### Geändert

- **Backups im Plattform-Admin neu (Design «hocX Backups»):** Übersicht mit Gesamtstatus, offenen
  Problemen samt passender Aktion, laufendem Auftrag mit Schrittleiste, den drei Nachweisen
  (erstellt, geprüft, Restore getestet) mit Intervall und Fälligkeit, einer 7-Tage-Leiste der
  geplanten Läufe (auch verpasste; bei mehr als 8 Läufen pro Tag als Tageszusammenfassung, mit
  Tabellenalternative), Speicher und Infrastruktur. Verlauf mit Zählern je Status, Kurzfassung je
  Auftrag (z. B. entfernte Punkte, geprüfte Inhalte) und Details als Seitenleiste;
  Wiederherstellung als Assistent mit Schrittleiste, Punkt-Auswahl mit Nachweisen und Verlauf
  inklusive Restore-Tests; Einstellungen mit Tagesleiste der Läufe in Schweizer Zeit (Sommerzeit
  berücksichtigt) und Schätzung der Aufbewahrung. Reiter, Filter und geöffneter Auftrag stehen in
  der URL. Am Navigationseintrag zeigt ein Punkt, ob ein Backup läuft oder ein Problem besteht.
- Support-Admins (nur lesen) bekommen von der Backup-API weder Adresse und Benutzer der Storage Box
  noch rohe Fehlermeldungen; die Oberfläche zeigt den übersetzten Fehlercode.
- **Protokoll-Editor:** Akkordeon, Rad-Effekt und die beiden Profileinstellungen dazu sind
  entfernt, ebenso Schnellnavigation, Schnellmenü-Pille und die Hover-Flyouts (ersetzt durch
  Gliederung, Dock und Schublade). Jeder Statuswechsel fragt nach; arbeiten andere mit, nennt
  dieselbe Rückfrage ihre Namen. Tastenkürzel: Strg/⌘+Enter bzw. +Umschalt öffnen den nächsten bzw.
  vorherigen **Block** (nach dem letzten bleibt der Editor dort, früher schloss er das Protokoll),
  Strg/⌘+Alt+N/T/A/S öffnen die Schubladen (Pendenz auch Strg/⌘+Alt+P, weil Strg+Alt+T unter
  Ubuntu das Terminal öffnet), Esc schliesst. Strg+Alt+Buchstabe löst unter Windows jetzt auch
  aus, wenn der Browser dabei AltGr meldet; mit AltGr erzeugte Zeichen (@, [, €) bleiben Text. Pfeil auf/ab wechseln den Punkt nicht
  mehr (sie scrollen wie gewohnt).
- **Protokoll-Editor schneller:** Punkte ausserhalb des Bildes rendert der Browser nicht
  (content-visibility), der aktive Punkt kommt aus einem IntersectionObserver, Tiptap lädt erst im
  aktiven Textblock, Tippen rendert nur den eigenen Block neu, Diagramme laden erst beim Hinscrollen,
  und die Seite zeigt beim Laden sofort ein Gerüst.
- Im Protokoll ausgeblendete Traktanden erscheinen nicht mehr im PDF.
- Die Profileinstellungen «Akkordeon» und «Rad-Effekt» des Protokoll-Editors sind entfallen; ältere
  Clients dürfen sie in 1.6 noch senden, sie werden ignoriert.
- **Protokoll-Editor schneller (Performance-Audit 2026-11-22, Teil 1.6):**
  - Mitschreiben zu zweit: Sperren anderer Personen liegen nicht mehr im Zustand des ganzen Editors.
    Jeder Punkt abonniert nur die Sperren seiner eigenen Felder; ein Fokuswechsel einer anderen
    Person rendert nur noch den betroffenen Punkt neu statt aller Punkte. Sperren, Anzeige «wer
    tippt wo» und Textabgleich bleiben gleich.
  - Kleinere Seite beim Öffnen: die Seite enthält nur noch die Termine, die das Protokoll anzeigen
    kann (verwiesene Termine, Treffer der Terminfilter seiner Blöcke, kommende Termine). Ältere
    Termine für Terminauswahl, Kalender und Tag-Vorschläge lädt der Editor danach im Leerlauf nach.
    Das Personenverzeichnis zur Namensauflösung enthält nur noch verwiesene Personen und keine
    E-Mail-Adressen mehr.
  - Schnellnavigation rechts als eigene, memoisierte Komponente: rendert beim Tippen nicht mehr mit.
  - Akkordeon: der Inhalt ganz zugeklappter Punkte wird nicht mehr gerendert (`content-visibility`),
    ausser bei den direkten Nachbarn des aktiven Punkts (Tab springt wie bisher hinein) und bei
    einem Sprungziel (Autofokus). Scrollraum und Sprungziele bleiben gleich (gemessene Höhe).
  - «Nicht im PDF»: die erste Abfrage läuft im Leerlauf nach dem Laden statt sofort.
  - «Nicht im PDF»: die Abdeckung lädt Protokollinhalte und Termine nur noch einmal statt je einmal
    für den Protokollinhalt und für die Protokoll-Vorlage.
- **Weniger Datenbankabfragen je Anfrage:** Konto, Mandant, Session, zweiter Faktor und gebuchte
  Features kommen in einer Abfrage, Rollen und deren MFA-Pflicht in einer zweiten. Alle Prüfungen
  (aktiv, Login erlaubt, ausgetreten, Widerruf, Session-Register, MFA, RLS-Kontext) laufen weiter bei
  jeder Anfrage, ohne Zwischenspeicher.
- **Protokoll-Editor: Termine, Listen und Pendenzen im neuen Design** (nur Darstellung, keine Migration,
  PDF unverändert). Terminlisten zeigen das Datum als Kalender-Kachel (Monatsband in der Tag-Farbe,
  Tag, Wochentag), den Tag als farbigen Punkt unter dem Titel, eine Zusammenfassung «X kommend ·
  Y vergangen», eine Trennzeile «Ab Sitzung vom …» und – nur wenn vergangene Termine vorhanden
  sind – den Umschalter «Alle/Kommend» (reine Ansicht, Vorlage bleibt). Die Kopfzeile ist immer
  fixiert; Spaltenwahl, «Vergangene ausgrauen», Zeilen in Tag-Farbe und «Abgesagt» bleiben.
  Stammlisten-Tabellen zeigen den Status (offen/neu/geändert/entfernt) als Pille, haben ein
  Suchfeld und lassen sich per Spaltenkopf sortieren (auf, ab, zurück zur Vorlagen-Reihenfolge –
  nicht gespeichert). Pendenzen: erledigte durchgestrichen an ihrer Stelle, Fälligkeit farbig
  (rot überfällig, gelb innerhalb von 14 Tagen wie in der Pendenzen-Übersicht), Fortschritt in %,
  Zähler an den Tag-Filtern und Initialen bei den Zuständigen. Pendenzen erscheinen als Tabelle
  (Erledigt | Aufgabe | Verantwortlich | Fällig) mit «X offen · Y erledigt», Fälligkeit als
  «Überfällig · TT.MM.», «Heute» bzw. «In N Tagen»; Stammlisten zeigen «N Einträge · M brauchen
  Aufmerksamkeit», Avatare in fünf Tönen und Zahlen rechtsbündig.
- **Protokoll-Editor: neuer Kopf mit Workflow-Leiste.** Oben Zurück-Symbol, Titel und Meta-Zeile
  (Protokollnummer · Erstellt · Vorlage vN), Suchfeld-Knopf mit Tastenkürzel, Export-Menü («PDF
  öffnen», «Exportieren …») und «⋯» («Original-Dokument öffnen», «Hilfe zum Ablauf»). Darunter die
  vier Schritte (Geplant · Vorbereitung, Sitzung, Nachbearbeitung, Abgeschlossen; nur Anzeige),
  der Hinweis «Vorlage wurde geändert» mit «Neu laden», der Schalter «Nachverfolgen» (statt
  An/Aus-Menü) und der Hauptknopf. Abläufe, Bedingungen und Rückfragen beim Statuswechsel sind
  unverändert.
- **pypdf 7.1.1** (vorher 6.21.4) für die XMP-Ergänzung der Dokument-Engine. Keine Code-Änderung nötig
  (`PdfWriter(..., incremental=True)` unverändert). Neu erzeugt pypdf die zweite Datei-ID im Trailer
  zufällig statt als MD5 über den Inhalt; jeder Export hat ohnehin eine eigene Dokument-ID, der
  SHA-256 im Register gilt weiterhin für genau die ausgelieferten Bytes.
- **jsdom 31.0.1** (vorher 30.1.3) als Testumgebung für Vitest im Frontend. Die neue CSS-Engine
  serialisiert Inline-Prozentwerte wie Browser auf sechs signifikante Stellen; ein Speicherbalken-Test
  vergleicht deshalb numerisch.
- **Playwright 1.65.1** (vorher 1.64.1) für die E2E-Tests; das Docker-Image der E2E-Läufe
  (`mcr.microsoft.com/playwright:v1.65.1-noble`) ist jetzt per Digest gepinnt. Der Spec `security-devices`
  wartete nach «Gerät abmelden» nur auf den Toast und zählte die Abmelde-Knöpfe, bevor die Liste neu geladen
  war; mit 1.65 traf er dieses Fenster reproduzierbar. Er wartet jetzt, bis die abgemeldete Zeile weg ist.
- **Redis 8.10** (vorher 7.4, `redis:8-alpine` per Digest) in allen Compose-Dateien (Dev, Release, Tests)
  und den CI-Diensten. Konfiguration (`requirepass` aus dem Secret, `maxmemory` + `noeviction`), ACL des
  Standardbenutzers und RDB-Snapshots unverändert; redis-py 8.1 (Lua-Skripte der Rate-Limits und
  Kollaborations-Sperren, Pub/Sub) läuft unverändert. Das Image lädt zusätzlich die mitgelieferten Module
  (Search, JSON, TimeSeries, Bloom, Vector Sets), hocX nutzt sie nicht. Lizenz ab Redis 8: AGPLv3/RSALv2/SSPLv1
  (wahlweise); hocX betreibt das unveränderte Image nur intern.
  **Rollback auf einen Deploy-Code mit Redis 7 nur mit geleertem Redis-Volume** (Redis 7 liest das RDB-Format 15
  nicht): Login-Tickets, MFA-Flows, Rate-Limit-/Sperrzähler, temporäre Anmeldesperren und Kollaborations-Sperren
  gehen dabei verloren; Sessions und Job-Warteschlange liegen in PostgreSQL und bleiben (RUNBOOK Abschnitt 5). Der automatische App-Rollback von `deploy.sh` ist nicht betroffen.
- **Python 3.15** (3.15.2, vorher 3.13; Dokumentation vorher 3.12) für alle Python-Images: Backend inkl.
  Worker-Dienste, Abgabebox-Backend, Foto-Analyse-Worker, Dokumentationsseite (`python:3.15-slim` per Digest),
  CI (`setup-python`) entsprechend. PyYAML 6.0.4 (vorher 6.0.3, ohne Wheel für 3.15).
  **Ausnahme Backend** (inkl. storage-init, storage-, backup-, document- und job-worker aus demselben Image):
  **Python 3.14** (`python:3.14-slim` per Digest), ebenso die CI-Jobs, die `backend/requirements.txt`
  installieren. `google-re2` (Regel-Engine des Datei-Imports) hat noch kein Wheel für 3.15, und das
  schlanke Image hat keinen C++-Compiler; Wechsel auf 3.15, sobald ein cp315-Wheel erscheint.
- **Sicherheitswarnungen quittieren entfällt:** Status und Zuständigkeit eines Vorfalls ersetzen die
  Quittung aus 1.5.1. Die Alarmregeln-Seite verlinkt zu jeder Warnung ihren Vorfall; Glocke und
  Navigationszahl zählen neue Vorfälle. Bestehende Quittungen werden als «In Bearbeitung» übernommen.
  ntfy-Meldungen des Anmeldeschutzes verlinken die Vorfall-Seite.

### Behoben

- **Fotogalerie: «Vorschau nicht verfügbar» trotz vorhandener Vorschau.** Ein einzelner
  fehlgeschlagener Vorschau-Request (503, während viele Vorschaubilder gleichzeitig entstehen oder
  der Server ausgelastet ist, 429 oder ein Abbruch) liess die Kachel stehen, bis man weg- und
  zurückscrollte. Kacheln laden die Vorschau jetzt selbst nach (bis zu drei Wiederholungen mit
  wachsendem Abstand und Zufallsanteil, nur solange sichtbar); den Hinweis gibt es erst, wenn alle
  Versuche scheitern. Gleich behoben in Dateien-Kacheln, Alben, Album-Auswahl, Foto-Ansicht,
  Duplikat-/Serienvergleich, Upload-Verlauf, Papierkorb, Abgabe-Fotos und öffentlichen Links.
- Foto-Ansicht: die Kopfzeile springt beim Blättern nicht mehr (feste Höhe, Dateiname, Datum und
  Ort einzeilig; die Unterzeile hängt nicht mehr an den je Foto nachgeladenen Metadaten).
- **Vollständige Wiederherstellung behält das Audit-Log:** Der Datenbanktausch setzte das
  Audit-Log auf den Stand des Sicherungspunkts zurück; Einträge seit dem Punkt fehlten danach im
  laufenden System. Sie werden jetzt mitgenommen, und Ergebnis und Ende jeder Wiederherstellung
  stehen als `backup.restore.finished` im Audit-Log.
- Zyklus löschen: der Löschdialog nennt vorher, was mitgelöscht wird (gespeicherte Tabellenstände,
  Zuordnungen von Aufgabenpaketen, Zyklus-Alben; die Fotos bleiben in der Galerie).
- Protokolle: Blockkonfigurationen in falscher Form (z. B. Anwesenheit als Zahl, Zahlen über dem
  Datenbankbereich) werden beim Speichern mit 400 abgelehnt, statt das Protokoll dauerhaft unladbar
  zu machen; NUL-Zeichen in Bildtitel, Legende und Dateinamen beim Protokollbild-Upload ergeben
  einen Eingabefehler statt eines Serverfehlers. Ein sehr langer Protokolltitel verhindert die
  PDF-Ablage nicht mehr (Dateiname gekürzt, der volle Titel bleibt im PDF).
- Protokoll-Editor: das Buchungsformular richtet sich nach «Finanzen verwalten», die
  Anwesenheitsbussen nach «Bussen verwalten» (vorher beide nach dem Bussenrecht).
- Dateien und Fotos: NUL-Zeichen in Tags und Dateinamen des Upload-Formulars und zu grosse
  Grössenangaben im Upload-Verlauf ergeben Eingabefehler statt 500; eine beschädigte Galerie-ZIP
  landet nicht mehr als Systemfehler im Fehlerprotokoll; abgebrochene Downloads hinterlassen keine
  Kopien mehr (Aufräumen nach 24 h).
- Öffentliche Links und Partner-Downloads: abgeschnittene JPEG- und PNG-Fotos werden ohne die
  ausgeschlossenen Metadaten ausgeliefert statt mit 500 abzubrechen; ein Bild, das sich gar nicht
  filtern lässt (z. B. beschädigtes HEIC), wird nie ungefiltert ausgeliefert (422) und fehlt im
  «Alle herunterladen»-ZIP, statt den ganzen Download abzubrechen.
- Zwei gleichzeitige Album-Einladungen an denselben Verein ergeben die normale Meldung statt 500.
- Mandant aufräumen: «Hochgeladene Dokumente» trifft keine Galeriefotos, Pendenz-Anhänge und
  archivierten Exporte mehr.
- **Wechsel zwischen Desktop- und Mobilansicht verliert keine Eingaben mehr:** Beim Drehen eines
  Tablets, beim Schmalziehen des Fensters oder sonst über die 900-px-Grenze tauschte die App-Shell
  den ganzen Baum aus und baute die Seite neu auf. Halb ausgefüllte Formulare (z. B. Personenseite),
  offene Dialoge (Pendenz, Termin), der Fokus und der Stand im Datei-Import gingen dabei verloren;
  der Import zeigte danach wieder die beim Laden geholten, veralteten Daten. Jetzt wechseln nur
  Navigation und Rahmen, der Seiteninhalt bleibt erhalten. Seiten mit eigener Mobil- und
  Desktop-Variante wechseln erst, wenn kein Dialog mehr offen ist und nicht mehr in einem Feld
  getippt wird.
- **Protokoll-Editor, Sitzungsnotizen, Foto- und Dateidetails speichern beim Verschwinden sofort:**
  Verschwand der Editor innerhalb der Entprellzeit (Ansichtswechsel, Seitenwechsel), wurde die
  wartende Speicherung verworfen. Im Protokoll-Editor holte die Outbox sie erst nach rund 1,5 s nach;
  im Foto-Viewer und in den Dateidetails konnte sie verloren gehen. Jetzt wird sie sofort gesendet.
- Fehlermeldungen in der UI-Sprache statt roher Backend-Texte: fehlende Berechtigung und nicht
  gebuchte bzw. nur noch lesbare Abo-Funktionen («Permission required», «Feature 'x' nicht
  gebucht») werden jetzt in jeder Ansicht übersetzt (zentral über Fehlercodes); ebenso MFA
  einrichten/entfernen (z. B. falscher Code, letzter zweiter Faktor, Standardmethode), «eigenes
  Konto löschen», Benutzerlimit des Abos (auch als eigener Grund in der Mehrfach-Einladung, ebenso
  eine schon vergebene Login-E-Mail), Bussen kassieren/erlassen/löschen, doppelte Busse
  («… vom Typ 'absent'»), doppelter Tarifname und Bussentarif über 100 000.
- Mitglieder: «Erfassen und einladen» legt die Person nicht mehr doppelt an, wenn die Einladung
  scheitert (Dialog schliesst, Hinweis nennt den Grund). Ausgetretene mit Login erscheinen in
  «Wer hat Zugriff», in der Mitgliederliste und auf der Personenseite als gesperrt statt aktiv.
  Datum der Einladung in der UI-Sprache. Sicherheitsaktivität zeigt «Bestätigung verlangt»,
  «Gerät vergessen» und «MFA-Einrichtung übersprungen» übersetzt.
- Kasse: mobile Beträge im Zahlenformat der UI-Sprache, Kassier- und Löschdatum von Bussen als
  Schweizer Kalendertag (nach Mitternacht nicht mehr der Vortag), Filter ohne Treffer mit eigenem
  Leerzustand, Buchungsliste mit Tabellensemantik für Screenreader, Vorschau im Regel-Dialog im
  Zahlenformat der UI-Sprache und ohne Konto in der Vereinswährung statt fest «CHF».
- Einstellungen: Speicherkategorien übersetzt; Zeitstempel in Echtheitsprüfung, Zugangslinks und
  Plattform-Admin als Schweizer Kalendertag; der Link zu den Datenschutzhinweisen wird wie im
  Backend geprüft (Hinweis statt rohem 422); das Fristfeld der Aufbewahrung lässt sich leeren,
  ohne auf 1 zu springen («24» wurde zu «124»); Domain-Assistent mit Enter bedienbar,
  Prüffehler werden angesagt; Verlauf zeigt die bisher englischen Vorgänge («File · Trashed»,
  «Mfa · Enroll») übersetzt. Plattform-Admin: Preise mit Tausendertrennung der UI-Sprache.
- Verschlüsselte Exporte (Excel mit Passwort, AES-ZIP, Vereinsexport, Datenauskunft): das Passwort
  wird nicht mehr still um Leerzeichen am Rand gekürzt - die Datei öffnet mit genau der Eingabe.
- Plattform-Admin-Login: Gross-/Kleinschreibung der E-Mail spielt keine Rolle mehr.
- Mandanten-Profilbild: ein Bild über 40 Megapixel meldet das übersetzt, statt «muss ein JPEG-,
  PNG-… sein»; «Domain nicht gefunden» erscheint in der UI-Sprache; die Avatarreihe der Abo-Seite
  nennt die Konten auch für Screenreader; Plattform-Admin › Speicher zeigt Datumsangaben als
  Schweizer Kalendertag. Export-Passwörter zählen für die Mindestlänge überall ohne Leerzeichen am
  Rand (das Passwort selbst bleibt unverändert).

### Sicherheit

- Kassenbuch: Namen gebüsster Personen in Buchungstexten und Sperrhinweisen nur mit «Persönliche
  Auswertungen» (Kasse, Administration); sonst «Busse …: ·····» - in der Ansicht, in PDFs und
  Tabellen-Exporten, ohne Datenänderung.
- Metadatenfilter für öffentliche Links und Partner: PNG und WebP behalten nur Bilddaten,
  Farbprofil und Darstellung; C2PA-/JUMBF-Manifeste und unbekannte Chunks fallen weg.
- Kalender-Abo endet bei Austritt und entzogenem Login (auch bei einem Austrittsdatum in der Zukunft).
- Termin bzw. Listeneintrag mit Abgabe-Einreichungen nur mit «Abgaben verwalten» löschbar (die
  Einreichungen fallen mit weg).
- Nach einem Abo-Downgrade entstehen aus Termin- und Listenänderungen keine neuen Paket- und
  Abgabe-Pendenzen mehr.
- Plattform-Admin: die Identitätsprüfung zeigt die E-Mail der Antragsteller nur owner-Admins.
- Datenschutz: die Löschung eines Vereins entfernt auch fertige Vereinsexporte; «Mandant aufräumen»
  löscht Personen wie der reguläre Löschpfad (Audit-Log, Anmeldeereignisse, Löschjournal) und
  schreibt auch Protokolle, Termine, Abgaben und Dateien ins Löschjournal, löscht die Dateien der
  Einreichungen von Terminen und Listeneinträgen vollständig; ein abgelaufener Vereinsexport ist
  sofort nicht mehr herunterladbar, und ein während der Vereinslöschung fertig gewordener Export
  hinterlässt kein Archiv.
- Protokoll-PDF: Bussen- und Finanzblöcke zeigen ohne «Persönliche Auswertungen» nur die eigenen
  Bussen bzw. ohne Finanzrecht keinen Kontostand; das gemeinsame PDF (alle Bussen, Kontostand) und
  PDFs anderer Personen sind nur in der eigenen Sicht abrufbar (Liste, Download, Exportliste und
  Dateien-Tab samt Vorschau und extrahiertem Text); persönliche PDFs werden nicht mehr als Version
  des Protokoll-Dokuments übernommen.
- Metadatenfilter: ein JPEG-Kommentar übersteht die Neukodierung nicht mehr.
- Buchungen lassen sich nur mit einem lesbaren Protokoll verknüpfen.
- Anfragen ohne Anmeldung mit kaputten Eingaben ergeben Eingabefehler statt Serverfehler samt
  Eintrag im Fehlerprotokoll: nicht lesbarer `Origin`-Header (403/400), einzelne UTF-16-Surrogate
  in JSON (422, die NUL-/Surrogat-Prüfung gilt jetzt auch für `application/*+json`; Pufferung auf
  16 MiB begrenzt), Nicht-ASCII-Zeichen im Gerätecookie und TOTP-Codes mit Ziffern anderer
  Schriften.
- Traefik-Ratelimits (Login, TOTP, Domain-Erkennung, Word-Import, Abgabebox, Prüfseite) zählen
  IPv6-Adressen je /64 statt je Adresse, wie die Grenzen im Backend.
- Prüfseite: der Seitenvergleich über die Dokument-ID ist je Besucher begrenzt (20 je 10 Minuten,
  IPv6 je /64) plus 200 je Dokument insgesamt. Vorher galt die Grenze für alle zusammen, und wer
  eine Dokument-ID kannte, konnte den Vergleich für alle anderen sperren.
- ICS- und Markdown-Exporte des Document Studio sind als begründete Ausnahme in den
  Sicherheitsregeln (§4.4) festgehalten; jeder solche Export steht ohne Inhalt im Audit-Log.
- **Google Picker auf eigener Origin:** Die Picker-Seite läuft auf einer eigenen Subdomain
  (`CLOUD_IMPORT_PICKER_DOMAIN`) ohne hocX-Sitzung; nachgeladener Google-Code kann so nichts im Namen
  der angemeldeten Person tun. Die Seite bekommt nur einmalige, 10 Minuten gültige Tickets (an Person
  und Auftrag gebunden, im URL-Fragment): eines für das `drive.file`-Token, eines für das Übernehmen
  der Auswahl; danach springt sie in den Wizard zurück (Adresse vom Backend). Nur dort ist die
  Content-Security-Policy gelockert (Skripte von `apis.google.com`, iframe von `docs.google.com`,
  Nonce bleibt, kein `unsafe-inline`); auf der App-Origin gibt es die Seite nicht. Ohne Picker-Domain
  wird Google Drive nicht angeboten.
- Google meldet Drosselung teils als 403 (`userRateLimitExceeded`): wird jetzt wie 429 behandelt
  (Pause statt «kein Zugriff»). Das Bearer-Token für Google-Fotos-Downloads geht nur an
  `lhN.googleusercontent.com`, nie an andere Hosts unter `googleusercontent.com`.
- Cloud-Import: die Prüfung öffentlicher Adressen sperrt zusätzlich CGNAT (100.64/10), das
  Benchmark-Netz (198.18/15) und IPv6-Formen mit eingebetteter IPv4 (NAT64, 6to4, Teredo).
- Cloud-Import (Security-Review): der Notfall-Abbruch im Plattform-Admin verlangt eine
  Passkey-Bestätigung (Zweck «cloud-import-cancel»); der Ordnerbaum wird per `POST` gelesen (das
  Lesen erneuert Tokens); Rate-Limits für Auswahl und «Verbindung trennen»; «Trennen» mitten im
  Import behält die Kontobindung (ein anderes Konto kann den Auftrag nicht übernehmen); Tokens
  werden bei Rechteverlust bzw. gesperrten Konten sofort gelöscht.

### Update

- Abhängigkeiten: next 16.4.6 (beide Frontends), pypdfium2 5.15.2 (Backend), neuer Digest des
  ClamAV-Images.
- Migration `0230_cloud_import` (Tabellen `import_job`, `import_item` mit RLS, Berechtigung
  `files.import`, Funktion `hocx_analyze_upload_tables()` für ANALYZE nach grossen Importen). Die Revision folgt auf `0219_password_breach_check` (letzte 1.5.2-Migration).
- Neue Einstellungen (kein Secret, optional): `CLOUD_IMPORT_MAX_JOB_FILES` (50000),
  `CLOUD_IMPORT_MAX_JOB_BYTES` (100 GiB) für backend und job-worker.
- Neue Abhängigkeit `google-re2==1.1.20251105` (BSD-3) im Backend.
- Upload-Verlauf: Migrationen `0250_upload_history`, `0251_capture_change_batches`,
  `0252_upload_history_abgabebox` (Kette `0219` → `0230` → `0250`–`0254` → `0260` → `0270` → `0280` → `0281` → `0282`). Neue Tabellen mit RLS, Spalten `stored_file.upload_job_id`/`camera_serial_key`, Trigger
  mit SECURITY DEFINER (Aufräumen nach endgültigem Löschen, Erfassung der Abgabebox ohne neue Rechte
  für `hocx_abgabebox`). Kein neues Secret.
- **Nach dem Update einmal ausführen:** `python -m app.workers.upload_history_backfill` im
  backend-Container (rekonstruiert den Altbestand, idempotent, siehe RUNBOOK Abschnitt 25).
- Foto-Standorte: Migration `0260_photo_places` (globale Ortsdaten `geo_place`/`geo_dataset`, für
  `hocx_app` nur lesbar, Import über die Zwischenablage `geo_place_import` und
  `hocx_geo_import_apply`; Mandantentabellen `photo_location`, `place_change_batch`,
  `place_change_item` mit RLS; Trigger auf `stored_file` und `photo_location`; Suchdokument mit
  Ortsnamen). Keine neue Extension (kein PostGIS). Neue Jobs im job-worker: `geo_places_update`
  (lädt beim ersten Lauf ~70 MB aus `download.geonames.org` und `data.geo.admin.ch`, danach nur
  bei neuer Ausgabe; ~0,85 Mio. Orte, rund 300 MB in Postgres inkl. Indizes) und `photo_places_resolve` (trägt
  Ortsnamen des Altbestands in Stücken nach). **Neues Secret `GEO_DB_PASSWORD` mit
  `GEO_DATABASE_URL`** für die eigene DB-Rolle `hocx_geo` (nur Import der Ortsdaten: Zwischenablage
  und Übernahme; `hocx_app` liest die Ortsdaten nur, `hocx_geo` sieht keine Mandantendaten).
  `scripts/deploy.sh` ergänzt es bei bestehenden Installationen automatisch (RUNBOOK Abschnitt 26);
  ohne Passwort bricht die Migration ab, der job-worker startet in der Produktion nicht ohne
  `GEO_DATABASE_URL`. Optionale Einstellungen `GEO_PLACES_AUTO_UPDATE`
  (true), `GEO_PLACES_COUNTRIES` (CH,LI,AT,DE,FR,IT), `GEO_PLACES_MAX_AGE_DAYS` (30). Ohne Netz:
  `python -m scripts.import_geo_places` mit lokalen Dateien.
- Cloud-Import (P1): Migration `0281_cloud_import_connections` (Tabelle `import_connection` mit RLS und
  verschlüsselten Tokens; `import_job` erhält Verbindung, Auswahl, Auflist-Stand, Drosselung und die
  Status `listing`/`needs_reauth`, alle Quellwerte der Cloud-Quellen im CHECK; `import_item` erhält die
  Kennungen beim Anbieter). Revision nach `0280_auth_event_subject_index`.
- **Neues Secret `CLOUD_IMPORT_TOKEN_KEY`** (Verschlüsselung der OAuth-Tokens, nur backend und
  job-worker): `scripts/deploy.sh` erzeugt es bei bestehenden Installationen automatisch; Rotation über
  `CLOUD_IMPORT_TOKEN_KEY_PREVIOUS`. Microsoft wird erst angeboten mit `CLOUD_IMPORT_MS_CLIENT_ID`,
  **`CLOUD_IMPORT_MS_CLIENT_SECRET`** (Secret) und `CLOUD_IMPORT_MS_CLIENT_SECRET_EXPIRES`; optional
  `CLOUD_IMPORT_ENABLED`, `CLOUD_IMPORT_REDIRECT_BASE_URL`, `CLOUD_IMPORT_MS_AUTHORITY`,
  `CLOUD_IMPORT_MS_DOWNLOAD_MODE`, `CLOUD_IMPORT_MAX_PARALLEL_DOWNLOADS` (2). Der **job-worker** hängt neu im
  Netz `cache` und bekommt `REDIS_URL`/`redis_password` (Token-Bucket). Schritt-für-Schritt-Anleitung (Entra-App, Redirect-URIs je Umgebung,
  Scopes, Secret mit Ablaufdatum, Herausgeberverifizierung, `.env`): RUNBOOK Abschnitt 27.
  `deploy.sh` bricht ab, wenn die Client-ID ohne Secret oder Ablaufdatum gesetzt ist.
- **Neue Variable `CLOUD_IMPORT_PICKER_DOMAIN`** (kein Secret, backend, job-worker, frontend): eigene
  Subdomain für den Google Picker, z. B. `picker.hocx.ch`. DNS-Eintrag auf den Server anlegen, das
  Zertifikat holt Traefik (neue Router `picker-frontend`, `picker-api`). Bei Google die Picker-Domain
  als JavaScript-Quelle und als einzige Referrer-Einschränkung des API-Keys eintragen (RUNBOOK 27.2,
  Schritte 4, 5, 5a). Ohne sie wird Google Drive nicht angeboten.
- Ausgehende Verbindungen von backend und job-worker (nur wenn Microsoft eingerichtet ist):
  `login.microsoftonline.com`, `graph.microsoft.com`, `*.sharepoint.com`, `*.1drv.com`,
  `*.livefilestore.com` (HTTPS). Microsoft schafft die vorauthentifizierten Download-URLs für
  OneDrive for Business/SharePoint am 1.4.2027 ab; hocX schickt dann automatisch das Token mit
  (`CLOUD_IMPORT_MS_DOWNLOAD_MODE=auto`).
- Sicherheitsvorfälle: Migration `0282_security_incidents` (Tabellen `security_incident`,
  `security_incident_activity` mit RLS, Übernahme aktiver Quittungen aus `system_alert_state`),
  Revision nach `0281_cloud_import_connections`. Neue optionale Einstellung
  `SECURITY_INCIDENT_RETENTION_DAYS` (Standard 365), neuer Job `security_incident_retention`.
  Entfernte Routen: `POST /api/admin/auth-security/alerts/ack` und `/unack`.
- Die Traefik-Labels der Ratelimits ändern sich (`docker-compose.release.yml`), `deploy.sh`
  übernimmt sie wie gewohnt.
- Neue optionale Einstellung der Abgabebox `TRUSTED_PROXY_CIDRS` (Standard wie im Backend: private
  Netze), für die Grenze des Seitenvergleichs.

## [1.5.2] - 2026-11-23

Korrekturversion zu 1.5.1 mit allen Funden der Nachtläufe vom 22. und 23.11.2026: mehrere
Sicherheitskorrekturen bei Konto- und Rechteverwaltung, Anmeldung, Freigabelinks und Dateilöschung,
dazu Korrekturen bei gleichzeitigen Änderungen im Document Studio, bei Pendenzen und Bussen, beim
Benutzerlimit, bei ausgetretenen Mitgliedern und im Fehlerprotokoll der Abgabebox sowie die
überarbeitete Seitenleiste der Plattform-Konsole («hocX Konsole»). Neu prüft hocX bestehende
Passwörter bei jeder Anmeldung gegen bekannte Datenlecks. Eine Migration (0219), keine neuen
Secrets, zwei optionale Umgebungsvariablen, keine Breaking Changes.

### Update

- Von **1.5.1**: `./scripts/deploy.sh <test|prod>` wie gewohnt. Migration **0219** (drei leere
  Zeitstempel-Spalten auf `app_user` und `platform_admin`, schnell). Optional
  `PASSWORD_BREACH_RECHECK_DAYS` (Standard 30) und `PASSWORD_LEAK_FETCH_PER_MINUTE` (Standard 600).
- **Leak-Prüfung beim Login:** Nach dem Update wird jedes Passwort bei der nächsten Anmeldung
  geprüft. Konten mit geleaktem Passwort brauchen ab dann den zweiten Faktor bzw. einen E-Mail-Code
  und bekommen einmal eine Warn-Mail; ohne Mailversand und ohne zweiten Faktor ist die Anmeldung
  solcher Konten nicht möglich (Passwort über «Passwort vergessen» bzw. die Verwaltung neu setzen).
  Plattform-Admins mit geleaktem Passwort und ohne Passkey werden abgewiesen (neues Passwort über
  eine andere Owner-Person oder `admin_cli`). Neuer Job `password_breach_recheck` (täglich).
- **Abgabebox-Fehlerprotokoll:** Unerwartete Fehler der Abgabebox erscheinen ab jetzt unter
  `/admin` im Fehlerprotokoll (bisher kam dort nie ein Eintrag an). Nach dem Update können also
  erstmals Einträge mit Quelle «abgabebox-backend» auftauchen.
- **Ausgetretene Mitglieder:** Wer ein Austrittsdatum in der Vergangenheit bekommt, wird wie bei
  einer Deaktivierung abgemeldet; offene Einladungs- und Zurücksetzungslinks verfallen.
- **Einmalige Empfehlung:** öffentliche Datei-Freigabelinks unter Mandant-Einstellungen ›
  Zugangslinks sichten und Links auf Bilder oder Exporte aus noch nicht abgeschlossenen Protokollen
  widerrufen, falls solche angelegt wurden. Dasselbe für Album-Links auf Alben mit Bildern aus
  Protokollentwürfen (die neue Prüfung greift beim Erstellen, bestehende Links bleiben).

### Sicherheit

- **Leak-Prüfung bestehender Passwörter:** bei jeder erfolgreichen Passwort-Anmeldung (Konten und
  Plattform-Admins) mit der bestehenden Prüfung (HIBP, k-Anonymität: nur 5 Hex-Zeichen des SHA-1,
  Antwort je Präfix eine Stunde im Cache, Rückfall lokale Liste, höchstens 600 Abfragen je Minute).
  Ausfall blockiert die Anmeldung nie. Geleakt: Konto markiert (Audit-Eintrag), Anmeldung nur mit
  zweitem Faktor oder E-Mail-Code, einmalige Warn-Mail in allen Sprachen, roter Pflichthinweis in
  der App «Passwort ändern»; ein neues Passwort hebt die Markierung auf. Der Nachtjob merkt Konten
  vor, deren Prüfung älter als 30 Tage ist (nächste Anmeldung ohne Cache). Gespeichert werden nur
  Zeitpunkte, nie Hash, SHA-1 oder Präfix.
- Die Login-E-Mail eines Kontos (auch des eigenen) lässt sich nur noch nach einer frischen
  Bestätigung der Identität ändern, wie Passwort, Login und Rollen.
- Austrittsdatum bei Konten mit Login: setzen oder entfernen braucht dieselben Rechte wie
  Deaktivieren (Benutzerverwaltung, keine Höherberechtigten); ausgetretene oder austretende
  Administratoren zählen nicht mehr für die Regel «letzter Administrator», auch nicht über die
  Personenseite oder den Word-Import.
- Öffentliche Freigabelinks auf Dateien entstehen und erscheinen nur noch für Dateien, die das
  eigene Konto selbst öffnen darf; der Ersteller kann seinen Link widerrufen, auch wenn er die
  Datei inzwischen nicht mehr öffnen darf (die Trennung Fotos/Dokumente gilt weiter).
- Live-Photo-Clips folgen dem Recht «Fotos lesen» wie das zugehörige Foto.
- Offene Protokoll-Tabs halten eine Sitzung nicht mehr über die Inaktivitätsgrenze hinaus am Leben.
- Vorgänge zum zweiten Faktor (Passkey/Authenticator einrichten, Passkey-Anmeldung, Bestätigung)
  sind je Konto bzw. je Anmeldung begrenzt.
- Ratelimits nach IP zählen IPv6-Adressen überall je /64 (Anmeldung, Zugangslinks, Logos,
  Freigabelinks, Kalender-Abo, Abgabe-Zugang).
- Fehlerhafte Passkey-Antworten führen zu einer normalen Ablehnung statt zu einem Serverfehler.
- Gelöschte Fotos bleiben auch bei gleichzeitiger Bearbeitung des Aufnahmedatums nicht im
  Speicher zurück (auch beim Löschen oder Aufräumen eines Vereins).
- Organisations-Bestätigung: eine gleichzeitige oder zwischenzeitliche Umbenennung kann nicht mehr
  als bestätigt gelten.
- Bussen zu Protokollen folgen denselben Leserechten wie das Protokoll selbst (Entwürfe nur mit
  dem Recht, Entwürfe zu lesen), auch in der Bussenliste und der Summe offener Bussen; nicht
  lesbare Protokolle verhalten sich wie unbekannte.
- Ein als geleakt markiertes Passwort bestätigt in einer Sitzung von vor der Markierung weder eine
  Identitätsbestätigung noch einen Passwortwechsel; dafür neu anmelden oder «Passwort vergessen».
- Wiedereintritt nach einem Austritt beendet alte Sitzungen und Einmal-Links; eine Mehrfacheinladung
  mit Rolle verlangt die Bestätigung der Identität vor der ersten Änderung; die
  Organisations-Bestätigung verlangt den geprüften Namen.
- Bilder aus Protokollentwürfen: Dateiübersicht, Fotos, Zeitleiste, Zahlen, Tag-Vorschläge, Suche
  und Ähnlichkeitsgruppen zeigen Protokollbilder und -exporte nur noch, wenn das Konto das Protokoll
  lesen darf (bisher erschienen Name, Protokollnummer und Blocktitel von Entwürfen). Ein in einen
  neuen Entwurf übernommenes Bild erscheint nur mit dem Kontext des lesbaren Protokolls.
- Übernommene Protokollbilder: die Leseprüfung berücksichtigt jetzt alle Protokolle, in denen das
  Bild steckt (lesbar, sobald eines lesbar ist), statt zufällig eines davon.
- Öffentliche Album-Links: nur noch, wenn das eigene Konto jedes Foto des Albums öffnen darf
  (keine Entwurfsbilder ohne Leserecht, keine Abgabe-Fotos ausserhalb der Reichweite «nur
  zugewiesene»); Abgabe-Alben nicht lesbarer Aufträge lassen sich nicht mehr über die ID teilen.

### Geändert

- **Plattform-Admin heisst jetzt «hocX Konsole»** (en «hocX Console», fr/it «Console hocX»): Titel in der
  Seitenleiste, Browser-Tab aller /admin-Seiten und Login der Konsole. Kontobezeichnungen wie
  «Plattform-Admins» (Rollen, Audit-Akteur) bleiben.
- **Seitenleiste der Konsole mit den Massen der App:** gleicher Innenabstand, Logo, Gruppen- und
  Eintragsabstände, Eintragshöhe 40 px und Bereichsköpfe 32 px wie die Hauptnavigation der Vereins-App
  (die dichteren Sonderwerte aus 1.5.1 entfallen). Grosse Bereiche scrollen jetzt innerhalb der
  Navigation, der aktive Eintrag wird dabei sichtbar gehalten; Zähler im aktiven Eintrag mit
  ausreichendem Kontrast. Kompaktmodus und Mobilmenü unverändert bedienbar.
- **Eigenes Favicon für die Konsole:** dasselbe hX-Zeichen, hell auf dunklem Grund
  (`public/icons/console`: `favicon.ico`, `icon.svg`, `apple-touch-icon.png`), damit App und Konsole
  im Tab unterscheidbar sind. `/favicon.ico` auf der Admin-Domain liefert ebenfalls das Konsolen-Icon
  (`proxy.ts`). Das App-Favicon liegt dafür neu unter `public/favicon.ico` (statt `app/favicon.ico`,
  gleiche Datei, Link über die Metadaten), Manifest und App-Icons bleiben unverändert.

### Behoben

- **Document Studio:** Vorlage löschen während eines laufenden Exports, gleichzeitig gesetzte erste
  Standardvorlage (Fehler 500), Asset bzw. Brand-Profil löschen während gleichzeitiger Verwendung
  und Archivieren gleichzeitig mit einer Standardzuweisung verhalten sich jetzt korrekt.
- **Protokoll nach schnellem Neuladen nicht mehr veraltet:** Sitzungsnotizen und Textblöcke
  behalten einen lokalen Entwurf, der neuer ist als der Serverstand (bei Abweichung Hinweis mit
  «Meinen Entwurf übernehmen»); schon gespeicherte Entwürfe werden beim Öffnen aufgeräumt, und kein
  Entwurf wird ohne Speicherung verworfen.
- **Fett/Kursiv mit Satzzeichen am Rand** (z. B. «**B!**» direkt vor einem Buchstaben) übersteht
  das Speichern als Markdown; vorher wanderten die Begrenzer nach innen oder gingen verloren.
- **Pendenzen und Aufgabenpakete:** `null` für Aufgabe, Tags, Name oder «aktiv» sowie zu grosse
  Sortierwerte werden als ungültige Eingabe abgelehnt (vorher u. a. dauerhaft unlesbare Pendenz bei
  `tags: null`); Paketnamen werden getrimmt. Unbekannte oder zu grosse Status-IDs ergeben eine
  Validierungsmeldung statt eines Eintrags im Fehlerprotokoll.
- **Anwesenheitsbussen:** Beträge werden wie in der Datenbank auf Rappen gerundet und begrenzt
  (zu grosse oder auf 0 gerundete Beträge ergaben einen Fehler).
- **Benutzerlimit:** offene Einladungen ausgetretener Personen belegen keinen Platz mehr; ein
  Wiedereintritt (Austrittsdatum entfernt oder verschoben) prüft das Limit; «Abo & Nutzung» zieht
  offene Einladungen von den freien Plätzen ab.
- **MFA-Frist:** Wer seinen letzten Faktor ohne Pflicht entfernt und später wieder unter die
  Pflicht fällt, bekommt erneut die Frist von drei Tagen.
- **Mehrfacheinladung mit Rolle:** Die Rolle ändert sich nur noch, wenn die Einladung auch
  verschickt wird; eine nötige Bestätigung der Identität wird abgefragt statt alle Personen zu
  überspringen.
- **Ausgetretene Mitglieder** zählen in Mitgliederlisten/Präsenzlisten des Document Studio und in
  der Statistik nicht mehr als aktiv; die Mitgliederliste und Personenseite rechnen «heute» in
  Schweizer Zeit (zwischen Mitternacht und 01:00/02:00 erschienen gestern Ausgetretene als aktiv).
- **Vereins-Domain:** Passwort ändern, Faktor hinzufügen/entfernen und «Andere Geräte abmelden»
  melden auf einer eigenen Vereins-Domain nicht mehr ab.
- **Bestätigung der Identität:** Ist keine Methode nutzbar (nur Passkey auf einer Vereins-Domain),
  zeigt der Dialog einen Hinweis statt endlos zu laden.
- **Abgabebox:** Das Fehlerprotokoll schreibt wieder (fehlendes Leserecht beim Eintragen),
  `%00` im Abgabe-Link ergibt «nicht gefunden» statt eines Serverfehlers, NUL-Zeichen verhindern
  keine Protokolleinträge mehr, und eine Ablehnung wegen vollem Vereinskontingent steht im
  Upload-Protokoll.

## [1.5.1] - 2026-11-22

Folgeversion zu 1.5.0. Schwerpunkte: Rest des Plattform-Admin-Umbaus (Reset-Link statt Passwort,
Warnungen quittieren, Exporte, Admin-Tabellen), Erkennung eines gestörten Maildienstes, Ablehnung
geleakter Passwörter und Risikosignal «neues Land», eine einheitliche Update-/Wartungsseite, die neue
Foto-Ansicht, Keywords und Synonyme in der Suche, Listen in der globalen Suche, Dateiablage per
Drag-and-Drop in Pendenzen und Kundenlogos auf der Website, dazu ein schnellerer Protokoll-Editor,
Korrekturen aus dem Nachtlauf (Abgabebox, Dateien, Mitglieder) und eine schnelle Fotosuche auch in
grossen Mandanten. Update direkt von 1.5.0 mit
`./scripts/deploy.sh <test|prod>`; sieben Migrationen (0209–0218).

### Update

**Kurz für Betreiber (Update von 1.5.0):**

- `./scripts/deploy.sh <test|prod>` wie gewohnt. Neue Migrationen (lineare Kette ab `0208_platform_metrics`):
  `0209_admin_alert_ack`, `0210_email_delivery_status`, `0212_maintenance_public_update`,
  `0214_template_content_version`, `0215_auth_geo_country`, `0217_file_keywords_synonyms`,
  `0218_album_item_auto_source` (Details unten).
- **Neue Einstellungen (kein Secret):** `PASSWORD_LEAK_CHECK` (`on`/`local-only`/`off`, Standard `on`),
  `PASSWORD_LEAK_MIN_COUNT`, `GEOIP_AUTO_UPDATE` (Standard an) und optional `HOCX_STATUS_PAGE_URL`
  (https, Link auf der Update-Seite, wenn ein Update länger als 15 Minuten dauert).
- **Ausgehende Verbindungen:** das Backend braucht HTTPS zu `api.pwnedpasswords.com` (Leak-Prüfung neuer
  Passwörter), der job-worker HTTPS zu `download.db-ip.com` (Länder-Datenbank) **und zu `db-ip.com`**
  (Download-Seite mit den Prüfsummen). Ohne Zugang zur Seite übernimmt der Job `geoip_update` keine neue
  Länder-Datenbank (die vorhandene bleibt, der Job meldet einen Fehler). Ohne Internet:
  `PASSWORD_LEAK_CHECK=local-only` (lokale Liste im Image) und `GEOIP_AUTO_UPDATE=false` (RUNBOOK Abschnitt 23).
- **Neues Volume `geoip_data`** (job-worker schreibt, Backend liest); der Job `geoip_update` lädt die
  Datenbank beim ersten Tick. Fehlt sie, entfällt nur das Signal «neues Land» (Systemstatus «nicht eingerichtet»).
- **Vereinslogos:** Altlogos ohne Raster-Endung (z. B. SVG oder ohne Dateiendung) werden nicht mehr
  ausgeliefert (404) und müssen in den Mandant-Einstellungen neu hochgeladen werden (PNG/JPEG/GIF/WebP).
- **Risikosignal «neues Land» (+10 Punkte):** zusammen mit neuem Gerät und neuem Netz erreicht eine
  Anmeldung damit die Stufe, ab der Konten ohne zweiten Faktor einen Bestätigungscode per Mail bekommen.
  Nutzer im Ausland bekommen auf neuen Geräten deshalb eher einen Mailcode.
- **Plattform-Admins setzen keine Passwörter mehr für Benutzer:** die Benutzerverwaltung verschickt einen
  Zurücksetzungslink bzw. eine Einladung (funktionierender E-Mail-Versand nötig; Notweg über
  `python -m app.admin_cli`, RUNBOOK Abschnitt 22).
- **Erster Deploy auf 1.5.1 zeigt noch die alte Wartungsseite:** die neue, einheitliche Update-Seite
  liefert erst das neue Release aus; ab dem nächsten Update erscheint sie in beiden Wegen.
- **E-Mail-Versand prüfen:** ist der Versand gestört, werden Anmeldungen, die einen Mailcode brauchen,
  sofort mit «Anmeldung aktuell nicht möglich» abgewiesen; der Systemstatus zeigt die neue Prüfung
  «E-Mail-Versand» (ntfy-Alarm `email:smtp:<grund>`).
- Neue Abhängigkeit `maxminddb==3.2.0` (Apache-2.0); neuer Hintergrundjob `geoip_update` (Lock-ID 202600045).
- Traefik 3.7.19 (Patch), Python-Pakete mit Patch-/Minor-Updates (u. a. FastAPI 0.162.2, Pydantic 2.14.3,
  pypdfium2 5.15 mit PDFium-Sicherheitskorrekturen), pdfjs-dist 6.5 in der Abgabebox; Playwright bleibt 1.64.1.

**Migrationen im Detail:**

- `0209_admin_alert_ack`: quittierte Sicherheitswarnungen (Plattform-Admin).
- `0210_email_delivery_status`: Spalten für Fehler in Folge, Fehlerklasse und «gestört seit» in
  `platform_notification_settings` (Plattform-Einstellung, keine Mandantendaten).
- `0212_maintenance_public_update`: öffentlicher Wartungsstatus mit `kind` (`update`/`maintenance`),
  `from_version`, `to_version` (Funktion für die Abgabebox).
- `0214_template_content_version`: Vorlagenversion zählt inhaltliche Änderungen per Trigger hoch.
- `0215_auth_geo_country`: drei nullable Spalten mit Ländercode (`auth_event.src_country`,
  `auth_session.country`, `auth_known_device.last_country`), nie die IP.
- `0217_file_keywords_synonyms`: Spalte `stored_file.keywords` (leer, kein Backfill), Tabelle
  `search_synonym_group` (`tenant_id`, RLS); Suchdokument und Trigger der Fotosuche nehmen Keywords auf.
- `0218_album_item_auto_source`: `photo_album_item.auto_source` markiert Einträge, die nur wegen des
  Aufnahmedatums in einem Zyklus-Perioden-Album stehen (Bestand bleibt unmarkiert).

### Sicherheit

- **Geleakte Passwörter werden abgelehnt (SEC-AUTH-015):** alle Setzpfade (Einladung, Passwort
  vergessen, Profil, Verwaltung, Plattform-Admin-Konten) prüfen nach der Stärkeregel gegen die
  Pwned-Passwords-Range-API (k-Anonymität: nur 5 Hex-Zeichen des SHA-1, mit Padding), Rückfall auf
  eine lokale Liste (SecLists, MIT). Eigene Meldung «Dieses Passwort ist aus einem Datenleck bekannt»
  in allen Sprachen. Plattform-Admin-Konten bekommen dabei dieselbe Stärkeregel wie Konten.
- **Risikosignal «neues Land»:** Land der Anmeldung lokal aus DB-IP «IP to Country Lite» (CC BY 4.0);
  Land in 90 Tagen erfolgreicher Anmeldungen nie gesehen → 10 Punkte, allein nie entscheidend, ohne
  Baseline kein Signal. Gespeichert wird nur der Ländercode, nie die IP.
- **GeoIP-Datenbank nur mit passender Prüfsumme (N-1):** `geoip_update` vergleicht die entpackte MMDB-Datei
  mit dem SHA1, den DB-IP auf der offiziellen Download-Seite (`db-ip.com`) veröffentlicht (eine Signatur
  bietet DB-IP nicht an). Weicht er ab oder fehlt er, wird die Datei nicht übernommen.
- **Vereinslogo-Route `/api/tenants/{id}/profile-image` nicht mehr für alle öffentlich:** ohne Anmeldung
  nur, wo hocX das Logo ohnehin öffentlich zeigt (eigene App-Domain, Prüfseite mit Vereinsidentität),
  angemeldet nur eigener Mandant und vertraute Partner; sonst einheitlich 404. Rate-Limit, Cache nur
  für öffentliche Logos.
- **Duplikat-Orakel geschlossen:** Vorab-Abgleich, Dokument-, Protokollbild-, Word-Import-, Galerie-
  und Abgabe-Link-Uploads melden nur Duplikate, die die Person sehen darf; unsichtbare werden eigene
  Kopien ohne fremde ID. Metadaten werden nur bei verwaltbaren Dateien ergänzt.
- Sicherheitshinweis-Mails «lassen sich nicht abschalten» (Text wie im Design und in en/fr/it).

### Geändert

- **Plattform-Admins setzen keine Passwörter mehr:** statt eines Passworts verschickt die Benutzerverwaltung
  einen Zurücksetzungslink (Konto mit Login) bzw. eine Einladung (Konto ohne Login), mit eigener
  Passkey-Bestätigung (`user-credentials`), höchstens 5 Links pro Stunde und Konto, auditiert. Neue Konten
  entstehen ohne Passwort, optional mit Einladung.
- **Passkey-Bestätigung je Zweck:** neue Zwecke `user-credentials`, `tenant-import` (Mandant-Import,
  nur an Methode und Pfad gebunden), `security-block` (Sperren statt bisher `platform-settings`),
  `security-export`, `security-resolve`. Einstellungen › Sicherheit & Anmeldung listet alle Aktionen mit
  Bestätigung (aus dem Code abgeleitet).
- **Admin-Tabellen:** gemeinsamer Hook `useServerTable` (Filter/Seite/Sortierung in der URL, nur IDs und
  Codes), Spaltenwahl je Admin, Mandanten-Auswahl per Remote-Suche statt kompletter Mandantenliste
  (Audit-Log, Fehlerprotokoll, Uploads, Benutzer).
- **Audit-Log:** Filter Zeitraum, Akteur (Art, Plattform-Admin) und Entität, Details als Schlüssel-Wert-Liste.
- **Plattform-Admins:** Liste mit Anzahl Passkeys und letzter Anmeldung.
- **Gleiche Meldung während eines Updates:** Bisher wechselte die Anzeige beim Deploy zwischen der
  In-App-Wartungsseite («hocX wird gerade gewartet», Deploy-Fenster) und der statischen
  Traefik-Seite («hocX wird gerade aktualisiert», Neustart der Container). Jetzt zeigen beide Wege
  während eines Updates dieselbe Update-Meldung im neuen Design: «hocX wird aktualisiert», alte →
  neue Version, «Jetzt neu laden» (prüft sofort), automatisches Neuladen und nach 15 Minuten «Das
  Update dauert länger». Anmeldeseite und Abgabebox-Banner ziehen mit. Geplante oder manuelle
  Wartung zeigt die neue Wartungsseite mit voraussichtlichem Ende, Spanne, Fortschrittsbalken und
  Countdown bis zur nächsten Prüfung (RUNBOOK Abschnitt 20).
- Öffentlicher Wartungsstatus: neue Felder `kind` (`update`/`maintenance`), `from_version`,
  `to_version`.
- **Foto-Ansicht im neuen Design:** Kopfzeile mit Badges (LIVE, Best-of, Datum geschätzt/korrigiert),
  Teilen-Popover (Freigabelink nur für dieses Foto), Löschen-Popover (Papierkorb mit Rückgängig),
  Filmstreifen, Vergleichsmodus für Duplikat-/Ähnlich-Gruppen, Seitenleiste mit Aufnahmedatum
  (Setzen/Verschieben mit Vorschau/Zurücksetzen), Alben, Tags, Keywords, Analyse und Details;
  Tastenkürzel B (Best-of) und Entf (Löschen).
- **Aufnahmedatum verschieben ohne Uhrzeit:** Fotos ohne Uhrzeit (geschätztes Datum, Korrektur ohne
  Uhrzeit) werden nur um die ganzen Tage des Versatzes verschoben (−13 h → unverändert, −30 h → −1 Tag);
  Vorschau, Bestätigung und Ergebnis nennen sie («unverändert – keine Uhrzeit»).
- **Auto-Alben ziehen Datumskorrekturen nach:** Fotos, die nur wegen ihres Aufnahmedatums in einem
  Zyklus-Perioden-Album stehen, wandern bei Korrektur, Verschieben, Zurücksetzen oder Schätzdatum in die
  passende Periode; manuelle Zuordnungen, Abgabe- und Termin-Alben bleiben unberührt.
- **Protokolle:** Reihenfolge der Terminfelder «aus Termin/Pendenz» kommt in geplanten und vorbereiteten
  Protokollen sofort an; die Vorlagenversion zählt Änderungen, geplante Protokolle mit älterem Stand
  zeigen «Vorlage wurde geändert» mit «Aus Vorlage neu laden».
- **Vorlagen:** Einfügelinie beim Ziehen von Terminfeldern und Tabellenzeilen.
- **Pendenzen:** Escape in der Dateisuche schliesst nur die Trefferliste, nicht den Dialog.
- Ablage: mit Suchtext stehen die besten Treffer zuerst (Sortierung «Beste Treffer», auch mobil).
- **Protokoll-Editor schneller (Performance-Quick-Wins):** Das Akkordeon berechnet beim Scrollen nicht
  mehr den Stil des ganzen Dokuments neu (Akkordeon-Variablen per `@property` nicht vererbt, Neumessen
  nur des geänderten Punkts) - gemessen auf einem Protokoll mit 32 Punkten: Style-Neuberechnung
  3,5 s → 0,5 s, Frames über 16,7 ms 21 % → 8 %, keine Long Tasks mehr (vorher 24). Das Bilderraster
  lädt Vorschaubilder statt der Originale (Vollbild weiterhin Original), Diagramme (Recharts) und die
  Bild-Analyse werden erst bei Bedarf geladen (Start-JS der Protokollseite 638 → 517 KB gzip), die
  Statistik lädt beim Öffnen einmal statt zweimal, und Anliegen, Bussen und Leseposition kommen mit
  der Seite statt erst nach dem Laden. Beim Tippen schreibt der Editor Entwürfe gebündelt nach
  localStorage (spätestens nach 300 ms und sofort beim Verlassen/Schliessen des Tabs) statt bei
  jedem Tastendruck. Aussehen und Verhalten unverändert.

### Behoben

- **Fotosuche in grossen Mandanten nicht mehr minutenlang:** Nach einigen Suchen auf derselben
  Datenbankverbindung (psycopg bereitet Abfragen nach 5 Ausführungen serverseitig vor) wechselte Postgres
  auf einen generischen Plan ohne Mandantenwert. Geschätzt für einen kleinen Mandanten, las er bei einem
  Mandanten mit 10 000 Fotos die ganze Dateiübersicht je Treffer neu (über 200 s statt 0.2 s). Alle
  Verbindungen des Backends und der Worker planen jetzt immer mit den echten Werten
  (`plan_cache_mode=force_custom_plan`, `app/core/db.py`); keine Migration, keine neue Einstellung.
- **Text-Editor:** Die Toolbar zeigt Fett, Kursiv, Listen und Rückgängig/Wiederholen nach Tastenkürzeln,
  Markdown-Eingaberegeln und im formatierten Text sofort an (vorher blieb z. B. «B» nach Strg/⌘+B
  unmarkiert). Die Listen-Knöpfe nennen ihr Kürzel im Tooltip.
- **Einstellungen:** Die Karte «Suche & Synonyme» zeigt ihre Beschreibung statt des rohen Schlüssels
  (alle Sprachen).
- **Abgabebox:** Upload-Fehler und Hinweise auf ähnliche Bilder erscheinen in der gewählten Sprache statt
  auf Deutsch (stabile Fehlercodes); Fehlermeldungen werden von Screenreadern angesagt und Entfernen-Knöpfe
  nennen ihre Datei; ist das Dateikontingent eines Dokuments ausgeschöpft, erscheint «Abgabe vollständig»
  statt eines Formulars, das jede Auswahl ablehnt; eine abgeschaltete Abgabebox wird auch auf direkt geteilten
  Abgabe-Links erklärt (statt «nicht gefunden»); die Prüfseite zeigt das Erstelldatum nach Schweizer Zeit.
- **Dateien und Fotos:** Hochladen, Teilen, Tags/Stichwörter und Album-Aktionen erscheinen nur noch mit
  passendem Recht bzw. Abo (vorher endeten sie mit 403).
- **Papierkorb:** Wiederherstellen und endgültiges Löschen (auch durch den Job) sperren die Datei; eine
  gleichzeitig wiederhergestellte Datei wird nicht mehr gelöscht.
- **Aufbewahrung:** Vorschläge werden vor dem Umsetzen nach der aktuellen Regel neu geprüft; nach gelockerter
  Regel oder inzwischen verknüpftem Bild wird nichts mehr gelöscht.
- **Gesamtexport:** gleichzeitige Anfragen legen nur noch einen Auftrag an.
- **Mitglieder:** leerer Name oder `null` beim Bearbeiten wird abgelehnt (422) statt die Mitgliederliste zu
  brechen; kaputte CSV-Dateien ergeben 400 statt 500; überlange ID-Listen der Massenaktionen 422 statt 500.

### Neu

- **Maildienst-Ausfall wird erkannt:** Jeder Versandversuch (Benachrichtigungen, Login-Code,
  Test-Mail) meldet sein Ergebnis an einen zentralen Versandstatus. Ist der Versand gestört, zeigt die
  Anmeldung statt «Code versendet» sofort «Anmeldung aktuell nicht möglich, wende dich an deinen
  Administrator» (nur für Anmeldungen, die einen Mailcode brauchen; bekannte Geräte und Konten mit
  zweitem Faktor sind nicht betroffen). «Passwort vergessen» und Einladungen weisen auf die Störung hin.
- **Systemmonitoring:** neue Prüfung «E-Mail-Versand» unter `/admin/system` (letzter Erfolg, letzter
  Fehler, Fehler in Folge, Fehlerklasse) mit ntfy-Alarm `email:smtp:<grund>`; nicht eingerichteter
  Versand erscheint ruhig als eigener Zustand. Versandfehler landen gedrosselt im Fehlerprotokoll
  (ohne Empfängeradressen). Dazu Checks `password_leak` und `geoip` («nicht eingerichtet» ohne Alarm).
- «Angemeldete Geräte», Mails «neues Gerät»/Sicherheitswarnung und die Ereignisliste im Admin-Panel
  zeigen das Land (übersetzter Name, Quellenangabe DB-IP); die Ereignisliste zeigt zusätzlich die
  Risikogründe.
- Sicherheitswarnungen quittieren (gilt, solange die Warnung offen ist; zählt nicht mehr in Glocke und
  Übersicht).
- Export von Anmeldeereignissen und Audit-Log (JSONL, mit Passwort verschlüsselt, höchstens 92 Tage,
  Passkey-Bestätigung, auditiert).
- «Konto anzeigen» zu einem Anmeldeereignis: ordnet das Pseudonym einem Konto zu (nur owner,
  Passkey-Bestätigung, auditiert, nie Netz/Adresse).
- Einstellungen › Sicherheit & Anmeldung, Integrationen, Technik (read-only).
- Systemstatus: Verlauf Datenbank und Redis (24 h/7/14 Tage); Speicher: Belegung aus dem täglichen Snapshot.
- Mandanten-Detail: Tabs Features & Module, Nutzung, Sicherheit.
- Sicherheitsereignis `reset.request` (layer `device`), wenn ein Passwort-Reset über das Gerätekontingent
  läuft oder es erschöpft ist.
- **Keywords für Fotos und Dateien:** zusätzliche Suchbegriffe je Datei, «weniger verbindlich» als
  Tags – nirgends angezeigt, nur für die Suche (Gewicht wie Tags, Tippfehler-tolerant). Bearbeiten in
  der Foto-Ansicht (Seitenleiste), im Datei-Detail der Ablage und für mehrere auf einmal (Fotos:
  Auswahl › Keywords; Ablage: neue Mehrfachauswahl › Keywords bearbeiten, hinzufügen/entfernen).
  Rechte wie beim Taggen (Fotos: `photos.manage`, Dateien: `files.manage`, nur eigener Mandant).
- **Synonyme in der Suche:** jedes Suchwort wird um gleichbedeutende Wörter erweitert (Gewicht 0.8,
  auch bei Tippfehlern im Suchwort): eingebauter Grundstock mit Vereins- und Schweizer Begriffen in
  de/en/fr/it (Velo↔Fahrrad, Hock↔Sitzung, Lager↔Zeltlager, Znüni↔Zvieri …) und eigene Gruppen je
  Verein unter Einstellungen › **Suche & Synonyme** (`settings.manage`).
- **Listen in der globalen Suche (Strg/⌘+K):** strukturierte Listen erscheinen nach ihrem Namen als
  eigene Gruppe «Listen» (nur mit `meetings.edit`, wie die Listenseite; Einträge werden nicht durchsucht).
- **Dateien per Drag-and-Drop in Pendenzen:** Dropzone im Pendenz-Dialog mit Duplikat-Abgleich (nur
  sichtbare Dateien), GPS-Rückfrage wie beim Foto-Upload; Abbrechen verwirft die im Dialog
  hochgeladenen Dateien in den Papierkorb (wiederherstellbar).
- **Website:** Logos der Mandanten in der Kundenleiste «Im Einsatz bei» (nur Mandanten mit
  «auf der Website zeigen» und Logo; eigene, gehärtete Logo-Route).
- E2E: axe-Prüfung (WCAG 2.1 A/AA) aller Admin-Seiten.

## [1.5.0] - 2026-11-21

Erstes Release nach 1.4.1 (1.4.2 wurde nie veröffentlicht; alles daraus ist hier enthalten).
Schwerpunkte: Anmeldeschutz für alle Konten (bekannte Geräte, Bestätigungscode bei riskanten
Anmeldungen, «Angemeldete Geräte», Sicherheitsmails), Plattform-Admin nur noch über die Admin-Domain
und mit Passkey, ein neu gegliedertes Admin-Panel mit Sicherheitsbereich und Analysen, eine
Wartungsseite statt Fehlerseiten während Updates, durchgängige Tastaturbedienung, eine neue
Fotosuche, neu gestaltete Abgabe-, Termin- und Datei-Dialoge sowie die schnelle Pendenz im Protokoll.
Update direkt von 1.4.1 mit `./scripts/deploy.sh <test|prod>`; sieben Migrationen (0202–0208).

### Update

**Kurz für Betreiber (Update von 1.4.1):**

- `./scripts/deploy.sh <test|prod>` wie gewohnt. Migrationen `0202_submission_todo_tags`,
  `0203_capture_date_in_file`, `0204_photo_search`, `0205_admin_passkey_only`, `0206_auth_hardening`,
  `0207_security_read`, `0208_platform_metrics` (Details unten).
- **Plattform-Admin nur noch mit Passkey:** Admin-TOTP und Admin-SSO werden entfernt, alle
  Admin-Sessions beendet; beim ersten Admin-Login richtet jedes Konto einen Passkey ein. Notausgang:
  `python -m app.admin_cli reset-passkeys --email …` (RUNBOOK Abschnitt 22).
- **Plattform-Admin nur noch über die Admin-Domain (OpenZiti):** Pflicht sind `TRAEFIK_ADMIN_DOMAIN`
  und `ADMIN_GATE_SECRET` (mindestens 32 Zeichen; `deploy.sh` erzeugt das Secret beim Update). Ohne
  beides startet die API ausserhalb der Entwicklung nicht.
- **Neuer Dienst `admin-frontend`** und **neues Netz `edge`:** Traefik und die angesprochenen Dienste
  werden beim Update neu erstellt (kurze Unterbrechung). Ein lokaler 1.4.0-Hotfix
  (`docker-compose.local.yml` mit `traefik.docker.network=hocx_default`) wird nicht mehr geladen und
  nach dem Update entfernt. Hängen in einer host-eigenen `docker-compose.local.yml` Netz-Aliase für
  Traefik (z. B. `.ziti`-Namen), müssen sie vor dem Update ins Netz `edge` statt `default` – sonst lässt
  das Admin-Gate nur Anfragen über `edge` durch und Admin antwortet mit 403.
- **Host-eigene Traefik-Dateien** in `infra/traefik/dynamic/` (z. B. `test-ziti-tls.yml` für ein eigenes
  Zertifikat) müssen in `.env` freigegeben werden: `TRAEFIK_HOST_DYNAMIC_FILES="test-ziti-tls.yml"`
  (Dateinamen, Leerzeichen/Komma getrennt). Sonst bricht die Prüfung über Traefik das Update ab.
- **Kein Rollback mehr nach Migrationen:** Scheitert ein Update, nachdem seine Migrationen gelaufen sind,
  bleibt das neue Release aktiv und wird Rollback-Ziel (ein altes Release startet gegen die migrierte
  Datenbank nicht, 1.5.0 entfernt mit `0205` Admin-Spalten). Besteht es die Smoke-Checks nicht, bleibt die
  Wartungsseite aktiv. `deploy.sh` nennt das Backup dieses Laufs für einen bewussten Weg zurück.
- **`INTERNAL_API_URL`** wird automatisch auf das interne `http://backend:8000` umgeschrieben.
- **Neue optionale Variablen:** `AUTH_SECRET_PREVIOUS`, `AUTH_LEGACY_COOKIE_UNTIL`, `AUTH_NET6_FACTOR`,
  `HOCX_ADMIN_SOURCE_CIDRS`, `HOCX_VERIFY_TENANT_DOMAIN_LIMIT`, `HOCX_DEPLOY_MAINTENANCE`,
  `HOCX_IMAGE_KEEP_RELEASES`/`HOCX_IMAGE_CLEANUP`.
- **E-Mail-Versand einrichten:** Riskante Anmeldungen von Konten ohne zweiten Faktor werden mit einem
  Code per E-Mail bestätigt; ohne SMTP werden sie in Verdachtsfällen abgewiesen.
- **«Abmelden»** beendet nur noch die Session dieses Geräts; «Alle anderen Geräte abmelden» im Profil.
- Der erste Admin-Login je Gerät meldet einmal «Plattform-Anmeldung von neuem Gerät».
- Protokolle mit abgewählten Terminfeldern bekommen beim nächsten Export eine neue Dokumentversion.
- **Neue Berechtigung `security.read`** (Sicherheit & Anmeldungen): nur die Standardrolle
  «Administrator» hat sie. Eigene Rollen mit nur «Zugänge verwalten» verlieren die Anmeldeaktivität –
  im Rollen-Editor `security.read` zuteilen.

**Details:**

- **Hosts mit dem 1.4.0-Hotfix** (`docker-compose.local.yml` mit nur
  `traefik.docker.network=hocx_default` an `abgabebox-backend`): Traefik hängt ab dieser Version nur
  noch im Netz `edge`; der Hotfix würde die Abgabebox unerreichbar machen. `deploy.sh` lädt ihn
  deshalb nicht mehr (Hinweis im Log) und entfernt die Datei nach dem erfolgreichen Update
  (Kopie unter `backups/`). Steht mehr in der Datei, bleibt sie - den Eintrag dann von Hand löschen.
- Nach dem Update meldet der erste Admin-Login je Gerät einmal «Plattform-Anmeldung von neuem
  Gerät» (Warnung) - das Gerät wird erst ab dann wiedererkannt.
- **Protokolle mit abgewählten Terminfeldern** bekommen beim nächsten Export eine neue
  Dokumentversion (das PDF lässt die Felder jetzt weg). Keine Migration.
- `./scripts/deploy.sh <test|prod>` wie gewohnt. Das Update startet den neuen Dienst
  `maintenance-page` (Image `nginxinc/nginx-unprivileged`, wird beim Pull geholt) vor den
  Migrationen und setzt `infra/maintenance/` auf die Gruppe 5001 (nur lesen). Traefik wird neu
  erstellt (neues internes Netz `maintenance`, kurze Unterbrechung von wenigen Sekunden beim
  `docker compose up`); die Datei `infra/traefik/dynamic/maintenance.yml` lädt es ohne Neustart. Beim
  Update auf diese Version selbst greift die Wartungsseite erst, sobald der Dienst läuft (also für
  den Austausch der App-Container bereits).
- Ab diesem Update ist hocX während der Datenbankmigration im Wartungsmodus (Fenster «Update» im
  Admin-Portal unter System → Wartung, Audit `admin.maintenance_deploy_started/_ended`). Beim
  Update **auf** 1.4.3 selbst gilt das schon: die CLI läuft mit dem neuen Backend-Image, das alte
  Frontend zeigt dann den allgemeinen Wartungstext. Meldet das Deploy-Log «Wartungsmodus des
  Updates ist NOCH AKTIV», das Fenster im Admin-Portal freigeben oder den im Log genannten Befehl
  ausführen.
- Eigene Domains der Mandanten: das Backend schreibt `tenant-domains.yml` beim Start neu, die
  Wartungsseite gilt dort also nach dem Neustart des Backends automatisch.
- Neue, optionale Variable `HOCX_DEPLOY_MAINTENANCE` (nur Shell, Standard an; `0` = ohne
  Wartungsmodus während des Updates).
- `./scripts/deploy.sh <test|prod>` genügt. **Neues Secret `ADMIN_GATE_SECRET`** wird beim Update
  automatisch in der `.env` erzeugt; `deploy.sh` schreibt daraus `.secrets/admin_gate_secret` und die
  Traefik-Datei `infra/traefik/dynamic/admin-gate.yml` (nicht im Repo). Traefik wird wegen der
  geänderten `traefik.yml` automatisch neu erstellt.
- Wer das Admin-Panel über einen Link von einer anderen Seite (oder nach dem SSO) öffnet, sieht kurz
  die Login-Seite, die mit bestehender Sitzung sofort weiterleitet (`SameSite=Strict`).
- **Beim Update werden Admin-TOTP und Admin-SSO entfernt; beim ersten Admin-Login wird ein Passkey
  eingerichtet.** Migration `0205_admin_passkey_only`: löscht alle MFA-Faktoren der Plattform-Admins
  (auch bisherige Admin-Passkeys, deren RP-ID die Hauptdomain war), beendet alle Admin-Sessions,
  entfernt `platform_oidc_config` und `platform_admin.oidc_*`, neue CHECK-Constraint (Admin-Faktoren
  nur `webauthn`). Downgrade möglich, ohne Daten zurück. Keine neuen Umgebungsvariablen ausser
  `HOCX_ADMIN_SOURCE_CIDRS`/`HOCX_VERIFY_TENANT_DOMAIN_LIMIT` (optional, siehe unten).
- Prüfadresse des Admin-Zugangs ist jetzt `GET /api/admin/auth/health` (statt
  `/api/admin/auth/oidc/public-config`) - auch für die Wartungsseite.
- `DEMO_TOTP_SEED` gilt nur noch für Mandanten-Demokonten, nicht mehr für Plattform-Admins.
- Neuer Dienst `admin-frontend` (gleiches Frontend-Image, `HOCX_FRONTEND_ROLE=admin`); `deploy.sh`
  startet und prüft ihn mit. `admin-gate.yml` wird jetzt nach `compose up` geschrieben (enthält die
  Quelladresse); abweichende Tunnel-Endpunkte über `HOCX_ADMIN_SOURCE_CIDRS`. `INTERNAL_API_URL`
  muss intern sein (Standard `http://backend:8000`), sonst bricht `deploy.sh` ab.
- Neues Netz `edge`: Traefik ist nur noch darin (mit den Diensten, die es anspricht), nicht mehr im
  Standardnetz; `compose up` erstellt die Dienste neu. Die Datenbank läuft ohne NET_RAW (nur die
  Rechte des Postgres-Entrypoints).
- `infra/traefik/dynamic` wird beim Deploy auf 3770 (Sticky-Bit) gesetzt, versionierte Dateien und
  `admin-gate.yml` auf 0640.
- **`INTERNAL_API_URL`** wird beim Update automatisch auf `http://backend:8000` umgestellt, falls
  dort noch die öffentliche Domain steht (Hinweis im Deploy-Log); `deploy.sh` verlangt ein internes
  Ziel.
- Admin-Konten-, Mandanten-Konten- und Plattform-Einstellungen (SMTP, ntfy) sowie das Klonen eines
  Mandanten verlangen jetzt ebenfalls eine Passkey-Bestätigung.
- Die Wartungsseite (Admin-Variante) prüft künftig `/api/admin/auth/health` über das Admin-Frontend.
- Fehlerbilder und Ablauf: RUNBOOK Abschnitte 21 (Admin-Zugang) und 22 (Anmeldung, Notausgang).
- **Migration `0206_auth_hardening`:** neue Tabellen `auth_event` (ohne Fremdschlüssel, RLS mit
  nullbarem `tenant_id`), `auth_session` und `auth_known_device` (beide `tenant_id NOT NULL`, RLS).
  Rein additiv, folgt auf `0205_admin_passkey_only`.
- **Niemand muss sich neu anmelden:** bestehende Session-Cookies (ohne Session-ID, alter Cookie-Name
  `hocx_session`) gelten bis zu ihrem Ablauf (höchstens 72 h; der alte Name wird bis
  `AUTH_LEGACY_COOKIE_UNTIL`, sonst Start + 72 h, gelesen) weiter; auf eine Mandanten-Domain werden sie
  nicht mehr weitergereicht; neue Anmeldungen bekommen
  `__Host-hocx_session` mit Session-ID. Alte Sessions erscheinen nicht in «Angemeldete Geräte»;
  «Alle anderen Geräte abmelden» beendet sie trotzdem. Laufende Bridge-Tokens (v3, 120 s) werden
  weiter eingelöst. Alte Redis-Zähler laufen nach höchstens 15 min aus.
- Neues optionales Secret `AUTH_SECRET_PREVIOUS` (leer lassen; nur für Rotation, RUNBOOK Abschnitt 23) -
  `deploy.sh` schreibt die Secret-Datei auch leer. Neue optionale Variablen `AUTH_*` (RUNBOOK Abschnitt 23).
- Neuer Hintergrundjob `auth_security_maintenance` (Backend, stündlich, Lock-ID 202600036).
- Für die Prüfung riskanter Anmeldungen ohne zweiten Faktor sollte der E-Mail-Versand eingerichtet
  sein.
- Abgabebox-Backend und Backend gemeinsam ausrollen (das Deploy-Skript tut das): die Abgabebox
  braucht das Spaltenrecht aus 0203.
- **Migration `0202_submission_todo_tags`:** zwei neue Spalten in `submission_assignment`
  (`todo_tags`, leer, und `todo_own_tag`, aus). Rein additiv; die Abgabebox liest sie nicht.
- **Migration `0203_capture_date_in_file`:** neue Spalten `stored_file.capture_exif_original` (JSONB,
  ursprüngliche Datumsfelder der Datei für «Original wiederherstellen») und
  `stored_file.capture_file_state` (`pending`/`written`/`unsupported`/`failed`, CHECK und Teilindex),
  dazu `SELECT` auf die Spalte `stored_file.source_checksum_sha256` für `hocx_abgabebox`
  (Duplikatprüfung). Bestehende Korrekturen werden auf `pending` gesetzt; der neue Job
  `capture_date_file_sync` (job-worker, jede Minute, unter `/admin/jobs`) schreibt sie danach in die
  Dateien. Downgrade möglich, bereits geschriebene Dateien behalten dann aber das korrigierte Datum.
- **Migration `0204_photo_search`:** Extensions `pg_trgm`, `unaccent`, `fuzzystrmatch` (in
  `postgres:18` enthalten, «trusted», die Migration läuft wie immer mit `DATABASE_URL`), neue Tabellen
  `photo_search_doc` und `photo_search_term` (je `tenant_id NOT NULL` und RLS), Trigger auf den
  Quelltabellen halten sie aktuell (`SECURITY DEFINER` mit festem `search_path`, ohne `EXECUTE` für
  andere Rollen). Die Migration indexiert alle bestehenden Dateien: rund 100 Sekunden je
  100'000 Dateien.

### Neu

- **Plattform-Admin neu gegliedert (Admin-Redesign):** Konsole mit einmal geladener Shell und sieben
  Bereichen (Übersicht, Mandanten, Benutzer & Zugänge, Sicherheit, Betrieb, Analysen, Einstellungen),
  Kompaktmodus der Seitenleiste («[»), Brotkrumen, Glocke für offene Prüfungen/Warnungen/Probleme und
  Umgebungs-Badge (Test/Dev). Ctrl+K/⌘K durchsucht Seiten, Aktionen, Mandanten und Domains (owner
  zusätzlich Benutzer mit maskierter E-Mail, Jobs, Checks, Audit-Codes; Begriff nie in der URL).
  Neues Dashboard mit Plattformstatus, Kennzahlen, «Zu erledigen», Anmelde-/Fehlerverlauf und
  Aktivitätsfeed; es lädt keine Benutzerlisten mehr. Mandanten haben eine eigene Detailseite
  (`/admin/tenants/<id>/…`) statt des grossen Dialogs; die Liste sortiert und filtert (Status,
  Speicher ≥85 %) mit Zustand in der URL. Profil & Passkeys als Seite `/admin/account`; alte Adressen
  (`/admin/audit`, `/admin/notifications`) leiten weiter.
- **Sicherheitsbereich im Plattform-Admin:** Übersicht (Fehlversuche 48 h, Warnungen, Sperren),
  Anmeldeereignisse, Sperren (setzen/entsperren mit Passkey), Warnungen, Audit-Log, Richtlinien
  (wirksame Anmeldeschutz-Werte, ohne Geheimnisse). Das Ansehen des Audit-Logs wird protokolliert.
- **Sicherheit & Anmeldungen für Vereins-Admins:** neue Seite unter Einstellungen › Organisation mit
  Warnungen (Konto unter Angriff, privilegierte Anmeldung auf neuem Gerät, MFA entfernt, Konto
  gesperrt), Anmeldeaktivität je Konto (ohne IP) und «Sitzungen beenden». Neue Berechtigung
  `security.read`, nur für die Standardrolle «Administrator»; die Anmeldeaktivität verlangt sie jetzt
  statt «Zugänge verwalten» – eigene Rollen mit «Zugänge verwalten» sehen sie erst, wenn das neue Recht
  zugewiesen wird. «Sitzungen beenden» gilt nur für Konten mit höchstens den eigenen Rechten, nicht
  für das eigene Konto (dafür «Andere Sitzungen abmelden» im Profil). Anmeldeereignisse, Sperren und
  die Sicherheitsübersicht im Plattform-Admin sind nur noch für owner lesbar.
- **Analysen:** täglicher Rollup (Job `metrics_rollup`, 90 Tage rückwirkend) für Wachstum, Nutzung,
  Feature-Buchungen, Umsatz, Auslastung, Speicher und Fehler; Fehlerprotokoll mit Zeitraum und
  gruppierter Ansicht.
- **Tastaturbedienung:** «?» öffnet eine Übersicht aller gerade gültigen Tastenkürzel (auch im
  Benutzermenü › Tastenkürzel), erster Tab-Halt jeder Seite ist «Zum Inhalt springen». Kürzel laufen
  zentral über eine Registry (keine Auslösung beim Tippen oder in offenen Dialogen, Strg und ⌘,
  CH/DE-Layouts); Tabs und Filter wechseln mit den Pfeiltasten, Reihenfolgen (Protokoll-Schnellnavigation,
  Elementdefinitionen, Tabellen-/Matrix-Designer) lassen sich ohne Ziehen ändern. Details:
  `KEYBOARD_AUDIT.md`, Regeln: `design/KEYBOARD_ACCESSIBILITY.md`, neue Prüfung
  `scripts/check-keyboard-a11y.py` (CI, Pre-Commit).
- **Wartungsseite statt Traefik-Fehlerseite:** Während eines Updates oder wenn ein App-Container
  nicht erreichbar ist, zeigen Hauptdomain, Admin-Zugang und Abgabebox eine Wartungsseite im
  hocX-Look (Deutsch, Englisch, Französisch, Italienisch, hell/dunkel), die alle 10 Sekunden prüft,
  ob hocX wieder da ist, und sich dann selbst neu lädt. API-Aufrufe bekommen ein JSON-503 mit
  `Retry-After`; das Frontend zeigt seine normale Fehlermeldung, die Abgabebox wiederholt einen
  Upload selbst. Ein 503 des Backends (Wartungsmodus, Überlast) bleibt unverändert, und
  Healthchecks wie `/api/health` liefern während eines Ausfalls 503, nie 200. Neuer kleiner Dienst
  `maintenance-page` im Traefik-Teil des Stacks (nginx, gleiches Image wie die Docs, nur statische
  Dateien aus `infra/maintenance/`), Traefik-Konfiguration in
  `infra/traefik/dynamic/maintenance.yml`, Ablauf und Tests in RUNBOOK Abschnitt 20.
- **Wartungsmodus während des Updates:** `deploy.sh` startet vor der Datenbankmigration ein volles,
  sofort aktives Wartungsfenster «Update» (neue CLI `python -m app.maintenance_cli begin-deploy`)
  und beendet es nach den Smoke-Checks, bei jedem Rollback und bei jedem Abbruch wieder
  (`end-deploy`; Rückfall direkt per SQL, falls die CLI scheitert). Solange es aktiv ist, sperren
  die noch laufenden alten Container die API mit ihrem bestehenden Wartungsmodus: angemeldete
  Nutzer sehen die Wartungsansicht statt Fehlern gegen ein halb migriertes Schema, die Abgabebox
  ihr Wartungsbanner. Admin-API, Healthchecks und Wartungsstatus bleiben erreichbar. Von Admins
  geplante oder Speicher-Wartungsfenster fasst das Update nie an. Abschalten:
  `HOCX_DEPLOY_MAINTENANCE=0`. Neuer Wartungsgrund `deploy` in Wartungsansicht und Admin-Portal
  (alle Sprachen). Lässt sich die Wartung nach einem sonst erfolgreichen Update nicht beenden,
  bricht das Update ohne Rollback mit Anleitung ab. Neue Systemprüfung «Wartungsmodus des
  Updates» (Warnung nach 30 Minuten, kritisch nach 2 Stunden, auch per ntfy).
- **Verlauf der Partner-Organisationen** im Reiter Partner-Organisationen, filterbar je Partner:
  Album-Einladungen, angenommene/abgelehnte Freigaben und öffentliche Links, die Partner auf eigene
  Alben erstellt haben. Neue Lese-Route `GET /api/public-links/partner-history`
  (`settings.manage`, nur Alben des eigenen Mandanten, Partner nur als Organisationsname, ohne IP-
  und E-Mail-Adressen). Keine Migration.
- **Pendenz «Abgabe einsammeln»:** Im Pendenz-Dialog (auch mobil) lässt sich zu einer Pendenz
  direkt eine Abgabe mit Datei einsammeln; Stand und Link stehen in der Pendenz, das Einsammeln
  lässt sich wieder beenden. Neue Routen `GET /api/protocol-todos/{id}/submission` und
  `POST /api/protocol-todos/{id}/stop-submission` (Rechte wie beim Anlegen einer Abgabe aus einer
  Pendenz).
- **Schnelle Pendenz im Protokoll:** Fälligkeit mit Smart-Daten-Vorschlägen («morgen», «nächste
  Sitzung» …), Personen mit Profil-Badge, optional direkt «Als Abgabe einsammeln» (Alt+A, Mac ⌥A,
  steht in der Tastenkürzel-Hilfe). Enter legt an, Escape legt eine angefangene Pendenz an und
  schliesst das Menü.
- Risk Engine v1 (deterministisch, versioniert, Score 0-100 mit Gründen) und Stufenmodell der
  IP-Sperren mit Entsperren über CLI (`python -m app.auth_security.cli`) und Admin-API
  (`/api/admin/auth-security/*`).
- Bestätigungscode per E-Mail für riskante Anmeldungen von Konten ohne zweiten Faktor (Mail im
  neuen Design, in der Sprache der Person).
- Sicherheitsmails: Anmeldung von neuem Gerät (abschaltbar, Kategorie «Anmeldung von neuem Gerät»),
  verdächtige Anmeldung, viele Fehlversuche, Anmeldung nach Sperre (Pflicht), jeweils mit «Warst du
  das nicht?» und Link auf Profil › Sicherheit; auch die bestehenden Hinweise zu Passwort/MFA haben
  den Link.
- Profil › Sicherheit › «Angemeldete Geräte»; Step-up-Dialog in der ganzen App.
- **Fotosuche:** sucht in allem, was hocX zu einem Foto weiss – Dateiname, Tags, Album, Termin
  (Titel, Tag, Datum), Abgabe und Element, Protokoll, Word-Import, hochgeladen von, Kamera,
  Aufnahmedatum (inkl. Korrektur). Reihenfolge der Wörter egal, Tippfehler toleriert («somerlager»,
  «zlet»), Umlaute/Akzente egal («braeteln» = «Brätel»), Wortanfänge reichen, Datumsangaben in allen
  Sprachen («2026», «Mai 2026», «02.05.2026», «2.5.», «juin»). Bei aktiver Suche sortiert «Beste
  Treffer» (alle Wörter vor einigen, Tags/Abgabe/Termin vor Dateiname). Auch die globale Suche nutzt
  das Ranking. Nur Fotos des eigenen Vereins; Papierkorb und fremde Partnerfotos bleiben draussen
  (Partnerfotos in geteilten Alben nur über den Dateinamen).
- **Aufnahmedatum in der Datei:** Korrigieren, Verschieben und «Original wiederherstellen» schreiben
  das Datum auch in die Bilddatei (EXIF), Downloads und Originale enthalten es. Das ursprüngliche
  Datum bleibt in hocX; Wiederherstellen macht die Datumsfelder byte-genau wie vorher. Die Anzeige
  in hocX ändert sich wie bisher sofort, die Datei folgt im Hintergrund (ohne Neukodierung, Pixel
  unverändert). JPEG, HEIC/HEIF, PNG, WebP und TIFF mit Aufnahmedatum werden an Ort und Stelle
  geändert, ein JPEG ohne Datum bekommt eines; andere Formate ohne Datum und Bilder über 50 MB
  behalten die Korrektur nur in hocX. Die ursprünglich hochgeladene Datei gilt weiter als Duplikat.
  Der Foto-Viewer zeigt dezent, ob die Datei schon aktualisiert ist; die Bestätigung erklärt es.
- **Pendenz als Abgabe einsammeln:** Im Pendenz-Dialog («Quelle») und im ⋮-Menü der Pendenzen im
  Protokoll legt «Als Abgabe einsammeln» mit einem Klick eine Einzelabgabe an: Titel = Aufgabe,
  Stichtag = Fälligkeit, Verantwortliche = Zugewiesene. Die Pendenz selbst wird die Pendenz der
  Abgabe (keine zweite) und schliesst sich nach dem Upload; Notizen, Dateien und Tags bleiben. Toast
  mit «Link kopieren» und «Anpassen». Nur mit «Abgaben verwalten» und «Sitzungen bearbeiten».
  Pendenzen aus Protokollen werden nie mit einer Abgabe gelöscht, sie verlieren nur den Bezug.
- **Tags für Abgabe-Pendenzen:** Im Abgabe-Assistenten (Schritt «Verantwortlich») gewählte Tags
  bekommt jede Pendenz der Abgabe; «Abgabe-Tag erstellen» (standardmässig aus) gibt zusätzlich ein
  Tag mit dem Titel der Abgabe. Änderungen ziehen nach, von Hand gesetzte Tags bleiben.

### Geändert

- **Status-Token der Uptime-Überwachung** wird nur noch einmal direkt nach dem Erzeugen angezeigt.
- **Eigene Domains der Mandanten** bekommen dieselbe Wartungsseite: die generierten Router in
  `tenant-domains.yml` tragen die errors-Middleware (App-Domains: hocX-Seite, Abgabebox- und
  Prüf-Domains: Abgabebox-Seite, APIs: JSON), dazu je Domain Ausweich-Router (Priorität 1 bzw. 50)
  mit genau den Pfaden der Domain. Fehlt `maintenance.yml`, bleibt die Datei wie bisher.
- Die Wartungsseite läuft in einem eigenen internen Netz nur mit Traefik und antwortet auch auf
  grosse Uploads mit 503 (statt 413).
- **Zugangslinks neu gestaltet** (Mandanten-Einstellungen › Zugangslinks, Design «hocX Zugangslinks»):
  ein einziger Lead-Text statt der doppelten Beschreibung, gelber Hinweis «n Links laufen nicht von
  selbst ab» mit Filter «Nur diese zeigen», Unterstrich-Reiter mit Zählern und eine kompakte
  Zeilenliste statt der Tabelle (Name, farbige Art · Grund, Gültigkeit mit «genutzt TT.MM.»,
  Aktionen «Verlauf», «Widerrufen», «Verwalten →»). Erstellt/von steht als Tooltip am Namen.
  Widerrufen bestätigt man direkt unter der Zeile statt im Dialog; der Knopf erscheint nur mit
  dem Recht «Öffentlich teilen». Partner-Links auf eigene Alben stehen jetzt im Reiter
  Partner-Organisationen und lassen sich dort vom Album-Besitzer ebenfalls widerrufen.
- **Abgabe-Formular v6:** Anlegen und Bearbeiten einer Abgabe nach Design v6 mit neuen Bausteinen
  Segment-Umschalter, Zahlenfeld mit −/+ und Schalter (alle per Tastatur bedienbar). Als
  Verantwortliche lassen sich jetzt alle Personenfelder eines Termins bzw. einer Liste wählen.
  «Tags für die Pendenzen» schlägt die vorhandenen Pendenz-Tags vor (neue Lese-Route
  `GET /api/todos/tags`, `meetings.read`); ein Komma trennt Tags. Höchstens 999 Dateien je Element.
- **Bausteine-Liste und Element-Dialog** (Vorlagen › Elemente) nach Design: Liste der
  Elementdefinitionen, eigener Dialog mit nummerierten Bausteinen (Ziehen oder Alt+Pfeil),
  Löschen mit Rückfrage in der Zeile. Termin- und Pendenzzeilen im Tabellen-Baustein sind
  sortierbar. Im Element abgewählte Terminfelder erscheinen nicht mehr im Protokoll-PDF.
  Aktionsmenüs können Einträge mit einer Trennlinie absetzen.
- Daten für die kommenden Sicherheits-Dashboards: `/api/admin/auth-security/summary|events|blocks`
  (Plattform) und `/api/auth-security/activity` (Verein, `access.manage`, datensparsam).
- «Abmelden» beendet nur noch die Session dieses Geräts (bisher alle); «Alle anderen Geräte abmelden»
  im Profil bzw. `POST /api/auth/logout-all`.
- Kontoweite Sperre: ab 30 Fehlversuchen/15 min brauchen unbekannte Geräte nach korrektem Passwort eine
  zusätzliche Prüfung (zweiter Faktor oder E-Mail-Code); bekannte Geräte sind ausgenommen. Ohne
  E-Mail-Versand werden Konten ohne Faktor auf unbekannten Geräten nur bei auffälliger Quelle oder über
  100 Fehlversuchen abgewiesen; Konten mit Faktor nie.
- «Passwort vergessen»: höchstens 3 Mails je Adresse und Stunde, weitere Anfragen ohne Versand (202).
- TOTP: nach 10 Fehlversuchen in 15 min noch ein Versuch je Minute.
- `SECURITY_ALERT_ADMIN_LOGINS` ist neu standardmässig `true`.
- **Fotos-Seite (Design «Fotos Header 1a»):** Titel mit Anzahl, «Papierkorb» und «Bilder hochladen»
  oben rechts, Werkzeugkasten mit Alle Fotos/Alben/Duplikate/Ähnliche, Suchfeld mit Leeren-Knopf,
  Sortierung und Tag-Filter; bei Suche oder Filter eine Zeile «N von M Fotos» mit Filter-Chips und
  «Filter zurücksetzen», eigener Leerzustand «Keine Fotos für „…“».
- **Datei-Detail (Design «Datei-Detail Popup v2»):** Kopf mit Typ-Icon, Name (mit Recht per Klick
  umbenennbar, die Endung bleibt), Quelle, Verarbeitungsstatus, «hochgeladen von» und Version;
  links PDF-Ansicht oder extrahierter Text (kopierbar), ältere Versionen ansehbar; rechts «Details &
  Tags» (Herkunft, Tags mit «neu erstellen» und häufigen Tags, Verarbeitungsschritte mit «Erneut
  verarbeiten», Details mit MIME-Typ) und «Verlauf» mit allen Versionen; im Fuss «In den Papierkorb»
  mit Bestätigung direkt im Fuss, danach «Wiederherstellen» oder «Nächste Datei →», sowie «Link
  teilen», «In neuem Tab» und Herunterladen. Blättern mit ← / → bleibt.
- **Termin-Dialog (Design «Termin Dialog v3»):** ein Dialog für Anlegen und Bearbeiten überall
  (Terminliste, Kalender, Protokoll-Planung, Mobile): Kalenderblatt und Titel oben, Reiter
  «Übersicht» (Beschreibung, Programm, Zeitraum, Standort, Tag, Zyklen), «Teilnehmer & Status»
  (Absage, Teilnehmerzahl, Personen je Rolle) und «Weitere Felder» (Spezialfelder). Bearbeiten
  speichert automatisch («✓ Alle Änderungen gespeichert»); beim Anlegen erst «Termin erstellen»,
  danach ebenso. Löschen und Absagen im ⋮-Menü.
- **Verlauf:** Die erste Seite aktualisiert sich live (neue Einträge kurz hervorgehoben).
  Datensparsamer: erfolgreiche Anmeldungen sind für den Verein nur 30 Tage sichtbar (Fehlversuche
  und Änderungen länger, die Plattform-Administration sieht alles bis zur Aufbewahrungsfrist); wer
  den Verlauf öffnet, steht selbst darin; ein Hinweis erinnert an die Datenschutzerklärung.
- **E-Mail-Link zu den Benachrichtigungs-Einstellungen:** Der Link im Fuss jeder
  Benachrichtigungs-Mail führt jetzt direkt in die persönlichen Einstellungen (Profil, Reiter
  «Benachrichtigungen»; Direktlink `/?profile=notifications`, auch nach der Anmeldung) statt auf die
  Organisations-Einstellungen. Linktext «Benachrichtigungs-Einstellungen».
- **Strg+K:** Der Eintrag «In dieser Liste suchen» entfällt, der erste Treffer ist wieder die Seite.
  Strg+F (⌘F) im Suchfenster übernimmt den Begriff in die Listensuche.
- **Update räumt alte Images auf:** `deploy.sh` entfernt nach einem erfolgreichen Update alte
  hocX-App-Images. Behalten werden laufende, das aktuelle Release und die letzten 3 Releases
  (`HOCX_IMAGE_KEEP_RELEASES`, abschaltbar mit `HOCX_IMAGE_CLEANUP=0`); fremde Images und
  andere Projekte auf dem Host bleiben unberührt.
- **«Meine Aufgaben»** hat denselben Schalter «Alle/Meine» wie Aufgaben › Pendenzen; Abgabe-Pendenzen
  mit Fälligkeit zeigen in der Herkunftszeile «· erledigt sich mit der Abgabe».
- **Fotos, Datei-Detail und Termin-Dialog:** Die Fotoseite nutzt die volle Breite. Im Datei-Detail
  sind «PDF-Ansicht» und «Extrahierter Text» gleich hoch, und der Termin-Dialog behält auf dem Desktop
  in allen Reitern dieselbe Höhe (nur der Inhalt scrollt), sodass beim Wechseln nichts springt.
- **Aufgabenpakete bei Terminabsage:** Wird ein Termin abgesagt, werden noch offene Paket-Instanzen
  dieses Termins abgebrochen (keine Erinnerungen und Bussen mehr); wird er wieder aktiviert, gehen genau
  diese Instanzen auf ihren vorherigen Status zurück. Von Hand abgebrochene bleiben abgebrochen.

### Behoben

- **Ohne Maus nicht bedienbar:** Einträge von Aktions-, Status- und Benutzermenüs (Fokus springt
  jetzt ins Menü, Pfeiltasten, Fokus zurück zum Auslöser), Tag-Vorschläge und Tag-Farben, Werkzeugleiste
  des Texteditors, Pendenz aus der Liste öffnen, Mandanten und Protokolldetails im Plattform-Admin.
  Rückfragen und Vollbild-Ansichten halten den Fokus, nach dem Schliessen landet er wieder am
  Auslöser (bzw. im Inhalt, wenn der Auslöser gelöscht wurde). Strg+Enter und Pfeiltasten im
  Protokoll lösen in Dialogen und Listen nicht mehr den Editor aus; Strg+Alt+T/N funktionieren auf
  dem Mac. Die eingeklappte Seitenleiste ist kein unsichtbares Tab-Ziel mehr.
- **Abgabe-Assistent übersprang den letzten Schritt:** Ein Klick auf «Weiter» im vorletzten Schritt
  (Dateien) legte die Abgabe sofort an, statt den Schritt «Zugriff» zu zeigen - der Knopf wurde noch
  im selben Klick zum Erstellen-Knopf. Jetzt erstellt nur «Abgabe erstellen» im letzten Schritt.
- **«Endgültig löschen» im Papierkorb scheiterte gelegentlich** («Dateien konnten nicht endgültig
  gelöscht werden»): lief für ein Dokument gerade die PDF-Erzeugung, sperrten Löschen und
  Dokument-Worker dieselben Zeilen in umgekehrter Reihenfolge, die Datenbank brach mit einem
  Deadlock ab. Das Löschen wartet jetzt auf den Worker.
- **Foto-Viewer:** Die Knöpfe oben hatten keinen Hover-Effekt, «Original öffnen» war beim Überfahren
  unlesbar (weiss auf weiss) und «Best-of» nie hervorgehoben. Jetzt reagieren alle auf Hover und
  Tastaturfokus, «Best-of» ist gelb, wenn das Foto markiert ist.
- **Bussen aus Pendenzen:** Der Buchungstext steht jetzt in der Dokumentsprache des Vereins statt
  immer auf Deutsch.
- **Statistik:** Pendenzen ohne Protokolldatum zählen nach dem Schweizer Kalendertag (eine Pendenz
  vom 1.1. um 00:30 fiel bisher ins Vorjahr).
- **Word-Import:** «Neu analysieren?» fragt nur noch nach, wenn wirklich schon etwas geprüft wurde.

### Sicherheit

- **Plattform-Admin nur noch über die Admin-Domain (Auth-Audit SEC-AUTH-001):** Die Admin-API war über
  jede aktive Mandanten-Domain aus dem Internet erreichbar. Jetzt mehrfach abgesichert: Mandanten-
  und alle öffentlichen Router schliessen `/admin` und `/api/admin` aus, ein Sperr-Router mit höchster
  Priorität beantwortet diese Pfade auf dem öffentlichen Entrypoint für jede Domain mit 404, die
  Admin-Router setzen einen geheimen Gate-Header (öffentliche Entrypoints entfernen ihn), das Backend
  nimmt `/api/admin` nur damit und auf der Admin-Domain an (sonst 404), das Frontend liefert `/admin`
  nur auf der Admin-Domain aus. Mandanten-Domains, die einer Systemdomain gleichen oder Subdomain der
  Admin-Domain sind, werden abgelehnt. Das Admin-Session-Cookie ist jetzt `SameSite=Strict`.
- **Plattform-Admins nur noch mit Passwort + Passkey:** TOTP und das Admin-SSO (OIDC) sind
  vollständig entfernt. Passkeys sind Pflicht (RP-ID = Admin-Domain, Nutzerverifikation, jede
  Challenge einmalig), ein Konto ohne Passkey richtet nach dem Passwort zwingend einen ein und
  erhält erst danach eine Session. Mehrere Passkeys je Admin, der letzte ist nicht entfernbar. Die
  Backup-Wiederherstellung verlangt eine frische Passkey-Bestätigung statt eines TOTP-Codes.
  Notausgang: `python -m app.admin_cli reset-passkeys --email …` im Backend-Container.
- **Security-Review der Abschottung:** Der Admin-Entrypoint nimmt nur noch die Quelle des
  Ziti-Tunnels an (Gateway des Compose-Netzes; ein Container im selben Netz bekommt 403).
  Das Admin-Panel läuft als eigener Dienst `admin-frontend`; das öffentliche Frontend liefert `/admin`
  nie aus und sieht nie den Gate-Header, der nur an ein internes `INTERNAL_API_URL` geht. Kritische
  Admin-Aktionen (Passkeys, Admins, Mandant löschen/exportieren, Speicher, Backups, Katalog,
  MFA-Reset) verlangen eine an genau diese Anfrage gebundene Passkey-Bestätigung. Ohne Admin-Domain
  und Gate-Secret startet die API ausserhalb der Entwicklung nicht. Ein Passkey mit rückläufigem
  Zähler wird gesperrt (Systemcheck «Admin-Passkeys»). Notausgang zusätzlich `reset-password`.
  Der Sperr-Router kennzeichnet seine 404 (`X-Hocx-Admin-Block`), die Deploy-Prüfung verlangt das
  Kennzeichen, prüft Pfad-Varianten, POST und alle Mandanten-Domains (höchstens 20) und lässt im
  Traefik-Dateiprovider nur bekannte Dateien zu. PyJWT entfernt (nicht mehr verwendet).
- Deploy und `verify_release.sh` prüfen von aussen, dass die Admin-Pfade auf Haupt-, Abgabebox-,
  Admin-, Docs-, Website- und einer Mandanten-Domain über den öffentlichen Entrypoint nicht
  erreichbar sind; sonst Rollback.
- **SEC-AUTH-002:** Längenlimits für E-Mail (320), Passwort (1024), Tickets und Codes in allen
  Anmelde-Schemas; 16 KiB Body-Limit für `/api/auth/*` und `/api/admin/auth/*`; Zählerschlüssel in
  Redis nur noch als HMAC-Pseudonym (keine E-Mail, keine IP, Länge fix). Redis voll/weg: definierte
  Fail-Closed-Regeln (503 `rate_limiter_unavailable`/`auth_temporarily_unavailable`), bekannte Geräte
  melden sich mit lokaler Notgrenze weiter an.
- **SEC-AUTH-003/-005:** gemeinsame atomare Zähler-Primitive (Lua: Zählen und Ablauf in einem Schritt,
  gleitendes Fenster, GCRA); Versuche werden **vor** der Passwort-/Code-Prüfung gezählt. Wartungsjob
  repariert Zähler ohne Ablauf.
- **SEC-AUTH-004:** TOTP-Code wird atomar beansprucht (`UPDATE … WHERE totp_last_counter < :c`),
  derselbe Code gilt nie zweimal.
- **SEC-AUTH-006:** bekannte Geräte (signiertes Cookie, serverseitig widerrufbar) sind von der
  kontoweiten Sperre ausgenommen - Lockout-DoS gegen fremde Konten wirkt nicht mehr auf die Inhaberin.
- **SEC-AUTH-007:** App-seitige Schichten je Quelle (IPv4 /32, IPv6 /64), Netz (IPv4 /24, IPv6 /48,
  IPv6 /32 für Versuchsrate und Alarm), Konto+Quelle, Konto, Gerät, global (Angriffsmodus) und je
  Mandant (Alarm); Versuchsrate je Quelle auch auf Mandanten-Domains; IP-Sperren für IPv6 je /48.
- **SEC-AUTH-010:** Step-up (frische Bestätigung mit Faktor bzw. Passwort) für Faktor-Änderungen,
  Passwortwechsel mit Faktor, Rollen/Rechte, Passwort/Login anderer Konten, fremde MFA-Resets,
  Einladung von Admin-Konten, MFA-Pflicht abschalten, Vier-Augen-Einstellung, eigene Domains,
  Gesamt- und Personendaten-Exporte.
- **SEC-AUTH-011:** Session-Register (`auth_session`): Inaktivität 8 h, absolut 14 Tage, Einzel-
  Widerruf, «Nur dieses Gerät» vs. «Überall abmelden», Logout-Kaskade über die Domain-Bridge,
  Passwort-/MFA-Änderung beendet die anderen Sessions, Schlüsselrotation über `AUTH_SECRET_PREVIOUS`,
  Widerruf in Millisekunden (Token aus derselben Sekunde wie der Widerruf gilt nicht mehr).
- **SEC-AUTH-012:** einheitliches Ereignisschema `auth_event` für alle Anmeldephasen inkl. gesperrter
  Versuche, Passkey-Fehlschlägen, eigener Faktor-Löschung, Logout; Alarmregeln (Stuffing, Spraying,
  Konto unter Beschuss, Admin-MFA, Mandanten-übergreifend, IP-Sperren, Limiter-Ausfall) über ntfy;
  Check `auth_protection` (Redis-Speicher, Limiter, private Quelladressen).
- **SEC-AUTH-014:** WebSocket nutzt dieselbe Kontoprüfung wie REST (ausgetretene Mitglieder werden
  abgewiesen).
- **SEC-AUTH-015:** Passwortregel bei allen Setzpfaden (eigener Wechsel, Anlegen/Setzen durch Admins,
  Plattform), erweitert um Folgen, Leetspeak und eine kleine Offline-Liste häufiger Passwörter.
- **SEC-AUTH-016/017/018/020:** ausgetretene Konten erhalten die generische 401; Reset-Kontingent je
  Adresse und Quelle getrennt; Session- und Geräte-Cookies mit `__Host-`-Präfix; Bridge-Tokens werden
  je Session wiederverwendet; WebAuthn prüft Algorithmus, Kurve und RSA-Länge.
- **Plattform-Admins im Anmeldeschutz:** Die Passwortphase des Admin-Logins läuft über denselben
  Anmeldeschutz wie bei Konten (Zählen vor dem Prüfen, Scope `login-admin`), ohne IP-Sperren der
  Stufen 4/5 (Ziti-Notzugang). Passkey-Versuche werden vor der Prüfung gezählt (danach 1/min).
  Admin-Logins, Passkey-Bestätigungen, Passkey einrichten/entfernen und Abmelden erscheinen als
  Sicherheitsereignisse; die Alarme «Fehlgeschlagene Admin-MFA» und «Plattform-Anmeldung von neuem
  Gerät» greifen. Der Notausgang (`admin_cli`) setzt die Zähler jetzt wirklich zurück.
- **Mandanten-Domains:** TOTP-Prüfung und Domain-Auflösung haben dort dieselben Ratelimits wie auf
  der Hauptdomain (SEC-AUTH-007). Widerruf von Sessions (Konten und Admins) mit Mikrosekunden-
  Auflösung: ein vor dem Widerruf ausgestelltes Token ist sicher ungültig, eine direkt danach neu
  ausgestellte Session gilt.
- **Passwort vergessen:** Ist das Kontingent je Adresse erschöpft (z. B. weil Fremde Anfragen
  auslösen), bekommt die Inhaberin auf einem ihr bekannten Gerät trotzdem eine Mail (höchstens 3/h je
  Gerät, 6/h je Konto). Die Antwort bleibt für alle gleich (kein Rückschluss auf Konten).
- **Listenstand rekonstruieren:** übernimmt aus einem Entwurf nur noch Name, Beschreibung und
  Aktiv-Status, keine System- oder Identitätsfelder.

## [1.4.1] - 2026-11-20

Die Übersicht der Abgaben und das Abgabe-Detail folgen jetzt vollständig dem Design «Abgaben v4»
(in 1.4.0 war nur der Dialog zum Anlegen und Bearbeiten umgesetzt). Einzelabgaben haben neu
beliebig viele, von Hand angelegte Abgabeelemente mit eigenem Stichtag und eigenen Verantwortlichen.
Dazu ein Papierkorb für Dateien und Fotos, ein korrigierbares Aufnahmedatum (einzeln und als
Mehrfachauswahl), die Seite «Kasse» mit Konten und Bussen nach Design «Kasse und Bussen v2»,
Blättern im Datei-Detail, Prüfungen aller Dienste von aussen beim Update und die
Behebung des 504 auf Prüfseite und Abgabebox. Dazu alle Funde des Nachtlaufs vom 20.11.2026
(Abgabebox, Bussen und Pendenzen, Fotos und Freigaben, Termine und Zyklen, Rechte im Protokoll).
Vier Migrationen (0198, 0199, 0200, 0201), keine neuen Secrets oder Umgebungsvariablen, keine
Breaking Changes.

### Update

- Von **1.4.0**: `./scripts/deploy.sh <test|prod>`.
- Wer den Hotfix für die Prüfseite (`docker-compose.local.yml` nur mit
  `traefik.docker.network=hocx_default` für `abgabebox-backend`) angelegt hat: das Update verschiebt
  die Datei automatisch nach `backups/`, die Korrektur ist im Release enthalten. Enthält die Datei
  weitere eigene Einstellungen, bleibt sie unverändert (Hinweis im Deploy-Log).
- **Migration 0198 (`0198_submission_manual_elements`):** neue Tabelle `submission_manual_element`
  (Elemente der Einzelabgaben, `tenant_id NOT NULL`, RLS für `hocx_app`, für `hocx_abgabebox` nur
  lesend und nur für den Mandanten des Upload-Links, ohne Verantwortliche) und die Spalte
  `submission_upload.manual_element_id` (Fremdschlüssel nur auf Elemente derselben Abgabe). Jede
  bestehende Einzelabgabe bekommt genau ein Standard-Element: Name = Titel der Abgabe, Stichtag =
  bisheriger Stichtag (der Stichtag der Abgabe selbst wird geleert). Das Element behält die
  Referenz `manual`, bestehende Einreichungen, verknüpfte Dateien, Pendenzen und persönliche Links
  gehören weiter dazu. Trigger und Zählfunktionen der Abgabebox kennen die neuen Elemente.
  Downgrade möglich: Einreichungen zusätzlicher Elemente gehen im einen Element der Einzelabgabe
  auf, deren persönliche Links werden widerrufen, der Stichtag kommt vom Standard-Element zurück.
  Abgabebox-Backend und Backend gemeinsam ausrollen (das Deploy-Skript tut das).
- **Migration `0199_stored_file_soft_delete`** (Papierkorb): neue Spalten `stored_file.deleted_at`
  und `deleted_by`, ein Teilindex und eine RESTRICTIVE-Policy, die Papierkorb-Dateien vor den
  Rollen `hocx_abgabebox` und `hocx_photo_worker` verbirgt. Läuft beim Deploy automatisch, ohne
  Datenänderung. Ein Downgrade holt alle Dateien aus dem Papierkorb zurück (nichts wird gelöscht).
  Neuer Hintergrundjob `file_trash_purge` im job-worker (stündlich, unter `/admin/jobs`).

- **Migration `0200_photo_capture_override`** (Aufnahmedatum korrigieren): neue, leere Spalten in
  `stored_file` (`capture_corrected_at`, `capture_corrected_has_time`, `capture_corrected_set_at`,
  `capture_corrected_set_by`). Rein additiv, EXIF-Datum und Dateien bleiben unverändert; Rücknahme
  mit `alembic downgrade` entfernt die Korrekturen.
- **Migration `0201_abgabebox_scan_status`:** die Rolle `hocx_abgabebox` darf zusätzlich die Spalte
  `stored_file.scan_status` lesen (nur `SELECT` auf diese eine Spalte, Zeilen weiter per RLS auf den
  Link-Mandanten begrenzt). Keine Datenänderung; Downgrade nimmt das Recht wieder weg.

### Geändert

- **Papierkorb für Dateien und Fotos:** Löschen auf der Dateien-Seite, in der Foto-Ansicht, in der
  Mehrfachauswahl und bei «Nur beste behalten» legt Direkt-Uploads in den Papierkorb, statt sie
  sofort zu entfernen. Gelöschte Dateien verschwinden überall (Listen, Galerie, Zeitstrahl, Suche,
  Alben, Freigabelinks, Pendenzen, Exporte, Statistik); ein Freigabelink nur auf gelöschte Dateien
  liefert «Link ungültig». «Papierkorb» auf der Dateien- und der Fotos-Seite zeigt Name, Datum und
  Person der Löschung sowie die verbleibenden Tage; «Wiederherstellen» bringt Alben, Tags,
  Termin-/Abgabe-Bezug, Pendenz-Verknüpfungen und Freigaben zurück, «Endgültig löschen» und
  «Papierkorb leeren» löschen sofort. Nach 30 Tagen löscht der Job `file_trash_purge` endgültig.
  Papierkorb-Dateien zählen bis dahin zum Speicherkontingent (eigene Kategorie «Papierkorb» in der
  Speicherbelegung). Wer Fotos bzw. Dateien verwalten darf, sieht und bedient den Papierkorb.
  Löschungen nach Datenschutzrecht, beim Offboarding, durch Aufbewahrungsfristen und bei
  Virenfunden bleiben sofort und endgültig und schliessen den Papierkorb ein. Ein erneuter Upload
  einer Datei aus dem Papierkorb wird normal gespeichert statt als Duplikat abgelehnt.
- **Abgaben-Übersicht (Design «Abgaben v4»):** Jede Abgabe ist eine Karte mit Titel, Quelle und
  Zeitfenster, Fortschrittsbalken samt Status («7 von 9 erledigt · 1 geschlossen · 1 in Prüfung»)
  sowie Bearbeiten und Löschen. Die Reiter «Offen» und «Abgeschlossen» sind unterstrichen, im Kopf
  stehen «Virenprüfung aktiv» als Chip, «Links» mit Anzahl und «+ Abgabe».
- **Abgabe-Detail:** Filter «Alle / Abgegeben / Ausstehend» mit Anzahl, die Termine bzw. Einträge
  als Kacheln mit Statuspunkt und Kurzinfo, unten der Hinweis zur ClamAV-Prüfung neben «Alle Dateien
  (.zip)». Ein einzelner Termin oder Eintrag öffnet sich im selben Fenster, «← Termine» führt
  zurück. Der Links-Dialog erklärt kurz, wie Links und Abgaben zusammenhängen.
- **Pendenz erstellen** sieht aus wie «Pendenz bearbeiten»: Aufgabe gross oben, links Status, Tags,
  Notizen und Dateien, rechts Zuweisung (auch mehrere Personen), Fälligkeit und Protokoll.
- **Mitglied erfassen:** Der Anzeigename füllt sich beim Tippen aus Vor- und Nachname und lässt sich
  danach von Hand ändern; eine eigene Eingabe bleibt stehen.
- **Datei-Details:** Bei Dateien aus einer Abgabe steht unter «Element», aus welchem Termin (mit
  Datum) bzw. Listeneintrag sie stammt. Mit ← / → (oder den Knöpfen oben) blättert man wie bei den
  Fotos durch die Dateien der Liste; offene Tag-Änderungen werden vorher gespeichert.

- **Kasse (Design «Kasse und Bussen v2»):** Konten und Bussen sind eine Seite «Kasse» mit den
  Reitern «Konten» und «Bussen» (Zähler der offenen Bussen am Reiter); `/finances` und `/fines`
  bleiben die Adressen der Reiter, Links, Suche und Seitenleiste funktionieren unverändert.
  - **Bussen:** Kennzahlen (offen, kassiert im laufenden Jahr, Personen mit offenen Bussen), ein
    Hinweis auf Pendenzen-Bussen mit Regel-Konflikt samt «Anzeigen», Filter Offen/Kassiert/Gelöscht/
    Alle mit Suche und die Ansichten «Nach Person» (Karte je Person mit Tarif, offener Summe und
    «Kassieren» bzw. «Alle kassieren») und «Liste» (sortierbare Tabelle). Jede Zeile hat Haken,
    Status («Offen», «Läuft», «Konflikt», «Kassiert», «Gelöscht») und ihre Aktion (Löschen, Erlassen,
    Wieder öffnen, Wiederherstellen, Regel wählen). Nach Kassieren, Löschen, Erlassen und Wieder
    öffnen bietet der Hinweis «Rückgängig» an (führt die Gegenaktion aus). «+ Busse» steht im Kopf.
  - **Konten:** Kontenliste mit Anzahl Buchungen, Saldo und offenen Bussen je Konto, das erste Konto
    ist gleich geöffnet; Jahres-Chips statt Auswahlliste, «+ Buchung» als Hauptaktion, neue Buchungen
    werden kurz hervorgehoben und Buchungen aus Bussen tragen «Aus Busse · nur über Bussen änderbar».

- **Fotos: Aufnahmedatum korrigieren:** Stimmt das Aufnahmedatum eines Bildes nicht (z. B. falsch
  gestellte Kamera), lässt es sich im Foto-Viewer korrigieren (Datum, optional Uhrzeit) oder in der
  Galerie per Mehrfachauswahl «Aufnahmedatum» für bis zu 500 Bilder ändern: alle auf dasselbe Datum
  setzen, um Tage/Stunden verschieben (Bilder ohne Aufnahmedatum werden übersprungen und gemeldet)
  oder das Original wiederherstellen. Jede Änderung braucht eine Bestätigung, die erklärt, was sie
  bewirkt. Das korrigierte Datum gilt überall vor EXIF und Schätzung (Zeitstrahl, Sortierung,
  Monatsgruppen, Datumsfilter, Termin-Zuordnung, Metadaten, Teilen-Seite, Downloads/Exporte); das
  EXIF-Datum bleibt gespeichert und wird als «ursprünglich» angezeigt, die Datei selbst wird nicht
  verändert. Nur mit `photos.manage`, nur Bilder des eigenen Vereins, ein Audit-Eintrag pro Aktion.
  Migration `0200_photo_capture_override` (neue Spalten in `stored_file`).
- **Einzelabgaben mit mehreren Abgabeelementen:** Im Assistenten legt man bei «Einzelabgabe» in
  Schritt 2 («Elemente») beliebig viele Elemente an («+ Element», Entfernen per Icon), je mit Name,
  optionalem Start und Stichtag; in Schritt 3 wählt man je Element eine oder mehrere verantwortliche
  Personen. Jedes Element verhält sich wie ein Termin oder Listeneintrag: eigene Kachel im Detail,
  einzeln wählbar und hochladbar in der Abgabebox, eigene Pendenz für die Verantwortlichen (fällig am
  Stichtag, nachgeführt bei Änderung und Entfernen), Fortschritt, ZIP-Download und Datenexport je
  Element. Bestehende Einzelabgaben behalten ihr eines Element und verhalten sich wie bisher. Die
  Datenauskunft listet die Elemente, für die eine Person verantwortlich ist.

### Behoben

- **Prüfseite und Abgabebox antworteten live mit 504:** Die Abgabebox hängt in zwei Docker-Netzen;
  ohne Angabe wählte Traefik je nach Neustart die IP im internen Speicher-Netz, das es nicht erreicht.
  Jetzt ist das Netz fest vorgegeben (wie beim Backend), ein Test prüft das für alle Dienste.
- **Update prüft alle Dienste von aussen:** `deploy.sh` ruft nach dem Start jeden Traefik-Router über
  die echte Domain auf (Frontend, Backend-API, Abgabebox-Seite und -API samt Prüfseite, Admin, Docs,
  Website). Ist ein Dienst nicht erreichbar, geht das Update automatisch auf das vorherige Release
  zurück. `verify_release.sh` nutzt dieselben Prüfungen.
- **Fotos, Zeitstrahl rechts:** Ganz oben lag die Monatsangabe («Okt. 2026») über der Jahreszahl
  und ragte aus der Leiste. Sie steht dort jetzt unter der Linie, die Jahreszahl am Cursor entfällt.
- **Pendenzen und Bussen (Nachtlauf):**
  - Geteilte Regel-Bussen gehen auf den Rappen auf (5.– für 3 Personen: 1.67 + 1.67 + 1.66 statt
    3 × 1.67 = 5.01).
  - Eine Pendenz, die von «abgebrochen» auf «erledigt» wechselt, bekommt das Erledigungsdatum neu;
    bisher galt der Abbruchzeitpunkt, und eine verspätete Pendenz blieb ohne Busse.
  - Keine Mail «Busse droht» mehr an Personen, die für die Pendenz schon gebüsst sind.
  - Kasse: «kassiert im Jahr» zählt nach Schweizer Zeit (eine Busse vom 31.12. abends zählte ins
    neue Jahr).
  - Anwesenheit: erneut «Verspätet» nach einer bereits kassierten Busse legt keine zweite an (bisher
    409, der Status sprang zurück). Wer keine Bussen verwalten darf (z. B. «Schreiber»), kann in
    Blöcken mit Bussen trotzdem Abwesenheit erfassen; die Bussen bleiben dann Sache der Kasse.
- **Abgabebox (Nachtlauf):**
  - Ein Zeitfenster am Rand des Kalenders (Altbestand mit riesigem Abstand) brachte die öffentliche
    Abgabe mit 500 zum Absturz.
  - Der Dateiname einer Abgabe trägt das Schweizer Datum (kurz nach Mitternacht stand der Vortag).
  - Nach dem automatischen Schliessen eines Elements bietet die Erfolgsseite keinen weiteren Upload
    mehr an, der sonst scheiterte.
  - Termine und Abgaben stehen in derselben Reihenfolge wie in der Verwaltung.
  - Eine Datei, deren frühere Abgabe einen Scanfehler oder Schadware-Befund hatte, gilt nicht mehr
    als Duplikat und wird nicht still verworfen, sondern normal geprüft.
- **Fotos und Freigaben (Nachtlauf):**
  - Bilder ohne Aufnahmedatum zählen mit dem Schweizer Upload-Tag (Uploads zwischen 00:00 und
    01:00/02:00 fielen auf den Vortag).
  - Das Ablaufdatum eines öffentlichen Links gilt bis zum Ende dieses Tages in Schweizer Zeit (bisher
    lief er schon um 00:00 UTC ab).
  - Der Aufnahmezeitraum auf der Teilen-Seite springt nicht mehr um einen Tag.
  - Die Linkübersicht zählt bei Album-Links nur, was der Link wirklich zeigt (ohne ausgeblendete
    Partnerfotos).
  - Ein abgesagter Termin bekommt keine Fotos mehr automatisch zugeordnet, beim Absagen lösen sich
    die automatischen Zuordnungen (manuelle bleiben).
- **Termine und Zyklen (Nachtlauf):** Eingaben, die bisher mit 500 oder einem Eintrag im
  Fehlerprotokoll scheiterten, werden jetzt als Eingabefehler abgelehnt bzw. abgefangen:
  NUL-Zeichen in Terminen, Zyklen, Kalender-Abo und CSV-Import; ausdrückliches `null` beim Ändern
  eines Zyklus; Protokolldatum ausserhalb 1900–2999 (Altbestand legt die Zyklenliste nicht mehr
  lahm); zu grosse Teilnehmerzahl (auch im CSV-Import, mit eigener Meldung); Terminfilter-Fenster
  über ±100 Jahre; derselbe Zyklus doppelt in einem Termin; zu grosses `skip` in Terminlisten.
- **NUL-Zeichen und Seiten-Offset in allen Routen:** Eine neue Middleware lehnt NUL-Zeichen in
  Pfad, Query und JSON-Body zentral mit 422 ab, bevor eine Route sie sieht (bisher je nach Route
  500 oder 400 mit Eintrag im Fehlerprotokoll). `skip`/`offset` sind in allen Listen begrenzt
  (bisher «bigint out of range»); ein Test hält das für neue Routen fest.
- **Entschuldigen ohne Bussenrecht:** Das Dashboard sagt jetzt, dass offene Bussen der
  entschuldigten Person stehen bleiben und nur entfernen kann, wer Bussen verwalten darf.
- **Rechte-Übersicht:** Prüfungen, die nur in einem Zweig laufen, stehen als «je nach Fall»
  (`requires_if`) statt als Pflicht, z. B. `meetings.approve` beim Ändern des Protokollstatus (nur
  beim Zurückholen aus «abgeschlossen») oder `access.manage` bei Personen (nur mit Login). Muster
  «`user.can(A)` sonst `require_permission(B)`» erscheint als «A oder B». Die Rollen-Matrix zeigt
  dadurch korrekt, dass «Schreiber» Personen ohne Login ändern und löschen darf.
- **Bussen-Regeln › Pendenzen-Regeln:** Ein Klick irgendwo in die Zeile öffnet «Bearbeiten».
- **Personenseite:** Texte genau nach Design «Mitglied Profil» (Kartenbeschreibungen, Hinweis bei «Aktives Mitglied» je nach Zustand, einziger Tarif).
- **Abgeschlossene Protokolle:** «PDF öffnen» zeigt das finale PDF sofort. Bisher lief jedes Öffnen
  über den PDF-Auftrag im Hintergrund (Ladeseite «Ihr PDF wird erstellt»), obwohl am Ende dasselbe
  PDF mit derselben Dokument-ID zurückkam.

### Sicherheit

- **Protokoll zurückstufen:** Aus «abgeschlossen» zurück (auch per `PATCH` des Status) verlangt
  jetzt `meetings.approve`, wie das Abschliessen selbst.
- **«Entschuldigen» (Dashboard):** entfernt offene Anwesenheitsbussen nur noch mit `fines.manage`
  (und schreibendem Modul «Finanzen»), alle offenen Bussen der Person und mit Audit-Eintrag
  `fine.deleted` in derselben Transaktion. Protokolle, die die Person nicht lesen darf, antworten
  mit 404.
- **Protokoll löschen:** Hat das Protokoll Anwesenheitsbussen, braucht Löschen `fines.manage`
  (sonst Meldung «zuerst in der Kasse entfernen»). Einkassierte Bussen sperren das Löschen für alle,
  bis sie in der Kasse wieder geöffnet oder gelöscht sind (sonst bliebe die Buchung ohne Busse). Das
  Audit `protocol.deleted` listet die mitgelöschten Bussen.

## [1.4.0] - 2026-11-19

Eine neu eingeteilte Seitenleiste nach Tätigkeiten mit «Meine Aufgaben» und gesammelten
Einstellungen, eine Fotogalerie mit Zeitstrahl und ruhigem Scrollen, gesperrte und ausgeblendete
ausgetretene Personen, ein Versandprotokoll aller E-Mails im Admin-Portal, neutrale Begriffe
(«Organisation» statt «Verein») in allen Sprachen sowie 15 Sicherheits- und Datenschutz-Fixes aus
den Nachtläufen. Dazu Termine mit Uhrzeiten, Programm und Markdown-Texten, ein neu gestalteter
Tabellenblock mit Assistent, ein einheitliches, tolerantes Uhrzeitfeld, Dateien als Kacheln mit
PDF-Vorschau, gekennzeichnete Entwürfe, wenn einem Export Berechtigungen fehlen, und eine
Prüfseite, die veränderte Dateien über die Dokument-ID zuordnet und Seite für Seite vergleicht.
Ausserdem Listen mit beliebig vielen Spalten, ein neues Dashboard und eine neue Statistik, alles zu
einer Person auf einer Personenseite, MFA-Pflicht für ganze Organisationen, ein geführter
Erstlogin über die Einladung und eine neu gestaltete öffentliche Teilen-Seite.
Neu gestaltet sind ausserdem die Einstellungen (eigene Übersicht, Rahmen und Seitenleiste nur
noch mit Arbeitsbereichen), Abo & Rechnungen, die Personenseite, der Pendenzen-Kalender und das
Anlegen von Abgaben; das Protokoll scrollt ohne Sprung, die Suche (Ctrl+K) versteht alle Sprachen.
Dazu alle Funde des Nachtlaufs vom 19.11. samt Härtungen und den Major-Updates auf Node 26 und
TypeScript 7.
Keine neuen Secrets oder Umgebungsvariablen, keine Breaking Changes.

### Neu und geändert am 19.11.: Designs, Navigation und Suche

- **Sitzungsvorlagen:** Duplizieren, Archivieren und Löschen stehen im ⋮-Menü der Zeile; die
  Tabelle passt so auch neben die Einstellungs-Navigation.
- **Personenseite im neuen Profil-Design:** Der Kopf zeigt Initialen, Name, Status (Aktiv,
  Inaktiv oder Austritt mit Datum), «Mitglied seit …» und den Tarif; rechts führt «Login und
  Rolle» zum Abschnitt «Login & Rollen», das ⋯-Menü bündelt «Ansehen als …», Datenauskunft und
  «Login entziehen». Stammdaten, Mitgliedschaft, Bussentarif und Login & Rollen stehen als Karten
  mit Beschreibung links. Neu: «Aus Vor- und Nachname» für den Anzeigenamen, ein Hinweis bei
  geänderter Login-Adresse, ein Schalter «Aktives Mitglied», die Anwesenheitslisten als
  Checkliste mit Zähler und der Tarif als Kachel, Karten oder Liste je nach Anzahl Tarife.
  Unten stehen Erfasst-/Änderungsdatum und «Mitglied löschen»; die schwebende Leiste zählt die
  ungespeicherten Änderungen und bestätigt mit «✓ Gespeichert».
- **Abo und Rechnungen (Mandant-Einstellungen › Abo):** Die Seite hat zwei Reiter. «Abo &
  Nutzung» zeigt Plan und Rhythmus, das Total pro Monat bzw. Jahr und die offenen Rechnungen als
  Kennzahlen, darunter die Kostenaufstellung «Plan & Module» (Grundplan mit den enthaltenen
  Funktionen, Zusatzmodule nach Bereich mit Preisen, Rabatt, Total) sowie Nutzer und Speicher.
  «Rechnungen» (`?tab=invoices`, Zähler rot bei Überfälligem) zeigt Offenes, die nächste Rechnung
  und das im Jahr Bezahlte, die Liste mit Filter Alle/Offen/Erledigt und pro Rechnung ein
  Seitenpanel mit Periode, Fälligkeit, Zahlung und Positionen. Der Überfällig-Hinweis öffnet die
  Rechnung direkt.
- **Einstellungen an einem Ort (Design «hocX Einstellungen»):** Die Seitenleiste zeigt nur noch
  die Arbeitsbereiche – Übersicht und Meine Aufgaben, Sitzungen (Protokolle, Kalender, Anliegen),
  Aufgaben (Pendenzen, Abgaben), Kasse (Konten, Bussen) und Ablage (Mitglieder, Dateien, Fotos,
  Listen). Alle Einstellungen öffnet der neue Knopf «Einstellungen» über der Benutzerkarte: eine
  Übersicht mit Suchfeld, Hinweis «Braucht Aufmerksamkeit» (Zugangslinks ohne Ablaufdatum) und
  Karten in den Gruppen Bereiche, Auftritt und Organisation, je mit Beschreibung und – wo bekannt –
  Status. Jede Einstellungsseite hat denselben Rahmen: Kopfzeile «Einstellungen / Seite», links die
  Unternavigation und bei Einstellungen eines Bereichs der Weg «← Zurück zu …». Das Profil der
  Organisation ist neu in Stammdaten, Finanzen und Spezialfelder der Termine gegliedert. Die
  globale Suche findet weiterhin jede Einstellung; auf dem Handy steht unter «Mehr» der Eintrag
  «Einstellungen».
- **Protokoll scrollen ohne Sprung:** Mit eingeklappten Punkten öffnet sich der nächste Punkt
  schon beim Hinscrollen schrittweise, der vorherige schliesst sich im gleichen Mass. Der Inhalt
  in der Bildmitte läuft genau mit dem Mausrad mit; kein schlagartiges Auf-/Zuklappen und kein
  Nachrücken der Ansicht mehr. Scrollbalken und Sprünge (Schnellzugriff, Suche) rechnen mit dem
  ganz offenen Dokument und landen dadurch exakt.
- **Menü «Sitzungen»:** «Protokolle» steht zuoberst, vor Kalender und Anliegen.
- **Links teilen ohne Namen:** Der Name eines Freigabe-Links ist freiwillig. Ohne Eingabe gilt
  der Vorschlag im Feld bzw. heisst der Link wie die Datei, das Album oder «N Dateien».
- **Foto-Angaben nur bei Bildern:** Aufnahmedatum, Standort und Kamera werden beim Teilen nur
  angeboten, wenn auch Bilder geteilt werden; Dokumente gehen ohne diese Auswahl.
- **Dateien:** Die Liste nutzt die volle Breite wie die Fotos-Seite.
- **Abgabe anlegen und bearbeiten (Design «Abgaben v4»):** Eine neue Abgabe entsteht in fünf
  Schritten – Grundlage, Zeitraum, Verantwortlich, Dateien, Zugriff – mit anklickbarer
  Schrittleiste; rechts steht laufend, wie sich die Abgabe verhält. Beim Bearbeiten fasst je eine
  Karte die Abschnitte zusammen (fehlender Tag oder Link in Warnfarbe), «Ändern» öffnet jeweils
  einen Abschnitt. Tags, Listen, Zyklus, Verantwortliche, Sortierung, Prüfer und Sichtbarkeit
  werden als Chips gewählt (bei sehr vielen Einträgen weiter mit Suche). Im Detail einer Abgabe
  gibt es «Bearbeiten» direkt im Kopf.
- **Suche (Ctrl+K) in allen Sprachen:** Menüs und Einstellungen werden auch mit Begriffen der
  anderen Sprachen gefunden («logs», «settings», «paramètres» auf Deutsch und umgekehrt), dazu
  mehr Synonyme je Eintrag. Ein Tippfehler je Wort (ab 5 Buchstaben) wird verziehen; solche
  Treffer stehen zuunterst.
- **Pendenzen-Kalender neu gestaltet:** Monat gross im Kopf, daneben ‹ / Heute / ›, rechts das
  Feld «Anzeigen» mit den Umschaltern «Pendenzen» und «Termine». Tage anderer Monate sind grau
  hinterlegt, Einträge stehen als einzeilige Chips (Pendenzen mit Kästchen, überfällige rot,
  Termine grün mit Uhrzeit). Die rechte Spalte mit «Überfällig», «Ohne festes Datum», Legende und
  Abo-Link scrollt eigenständig; auf schmalen Bildschirmen steht sie unter dem Raster.

### Sicherheit (Nachtlauf 19.11., Härtungen und geklärte Verdachte)

- Fixes aus dem Nachtlauf 2026-11-19: Live-Updates melden keine Änderungen fremder Listen mehr;
  Listeneinträge werden nur aus der verknüpften Liste übernommen (auch bei Verantwortlichen);
  Support-Admins sehen die Objektliste einer Speicher-Migration nicht mehr; Mail «Abgabe
  zurückgezogen» nur an Konten mit Abgaben-Verwaltung; Katalog-Import gleicht die Module der
  Mandanten an; Abgabebox-Links erscheinen nicht mehr im Fehlerprotokoll; ICS-Export entfernt
  Steuerzeichen; Bildrouten antworten bei fremden Protokollen mit 404; Termin- und
  Listeneintrag-Löschen lassen bei gleichzeitigem Upload keine Datei zurück.
- pydantic-Update mit Sicherheitsfix (GHSA-qpmf-fgh3-ff25, GHSA-3r8g-cqwr-jr29).
- Härtungen aus dem Nachtlauf-Review: Protokolle (Entwürfe, nicht zugeordnete), die man nicht
  lesen darf, antworten überall wie unbekannte (404 statt 403, auch Aufgaben, Dateien,
  Dokumente und Document-Studio-Referenzen); Hilfsabfragen der Live-Zusammenarbeit laufen an den
  Mandanten gebunden (RLS); Kalender-Abo und ICS-Export entfernen auch U+0085/U+2028/U+2029 und
  DEL; Fehlertexte einer Speicher-Migration (auch für Support-Admins sichtbar) enthalten keine
  Objektschlüssel, Pfade oder SQL-Parameter mehr.
- Offene Verdachte aus dem Nachtlauf 2026-11-19 geklärt: Anwesenheitslisten übernehmen und zeigen
  nur Personen des eigenen Vereins; Vorlagen nehmen Listeneinträge nur aus der genannten Liste des
  eigenen Vereins an; der Foto-Worker darf an Analyseaufträgen nur noch Status, Zeiten und Fehler
  ändern (Migration 0197); Logos, Bilder und Schriften des Document Studio zählen zum
  Speicherkontingent und werden bei vollem Kontingent abgelehnt.
- Nachbesserungen aus dem Security-Review: auch nicht zugewiesene Vorlagen und nicht lesbare Dateien
  antworten mit 404 wie unbekannte; Fehlertexte der Speicher-Bereinigung zeigen Support-Admins keine
  Objektschlüssel mehr; ersetzt man eine Rollenliste nach einer Einzeländerung ganz, gilt die
  Ersetzung; Termin löschen und gleichzeitig einen Zyklus anlegen scheitert nicht mehr.

### Behoben (Nachtlauf 19.11. und Restpunkte)

- Aus dem Nachtlauf: Termindaten auf 1900–2999 begrenzt (Kalender-Abo übersteht Altdaten), Tags
  höchstens 100 Zeichen, Terminsuche behandelt % und _ als Text, kaputte CSV ergibt 400 statt
  500; parallele Abgleiche (Aufgabenpakete, Abgabe-Pendenzen, Termin bearbeiten, erstes
  Kalender-Abo) warten statt zu scheitern; Fehler in Dokumentverarbeitung, Mail-Aufbau, ntfy
  und Speicher-Bereinigung landen im Fehlerprotokoll bzw. blockieren nicht mehr; übersetzte
  Texte im Revisionsvergleich, auf der Prüfseite und im Word-Import, Exportdialog bleibt nach
  Wechsel auf Kalender nicht hängen, Word-Import-Dateiauswahl per Tastatur.
- Restpunkte aus dem Nachtlauf 2026-11-19: eine scheiternde Bereinigung alter Speichergenerationen
  wird mit wachsendem Abstand (30 s bis 1 h) statt alle 5 s wiederholt; unbekannte Generation ergibt
  404 statt 409. Hinweise der Word-Import-Analyse und des Imports erscheinen in der UI-Sprache.
  CSV-Importe von Terminen und Personen nehmen höchstens 2000 Zeilen an (übersetzte Meldung statt
  langer Verarbeitung). Das Zeitfenster einer Abgabe ist auf 3650 Tage vor/nach dem Termin begrenzt;
  Altbestände mit grösserem Wert gleichen wieder ab. Ein Termin, der gleichzeitig mit einem neuen
  Zyklus (oder einer Stichtag-Änderung) angelegt wird, landet jetzt zuverlässig im richtigen Zyklus.
  Weitere fest deutsche Texte (Vorlagen-Teilnehmerauswahl, Verantwortliche, Matrix-Löschfragen,
  Word-Import-Feldabgleich, Rückfrage beim Teilen von Fotos) übersetzt; der Hardcoded-Text-Check
  erkennt jetzt auch Text neben `{Ausdrücken}` und Template-Literale.
- ICS-Export im Document Studio übersteht Termine mit Enddatum 9999-12-31 (wie das Kalender-Abo);
  der Katalog-Import vermerkt den importierenden Admin bei neu gebuchten Modulen.
- Suchen behandeln % und _ überall als Text (Vorlagen, Protokolle, Dateien, Pendenzen-Termine,
  Plattform-Admin: Mandanten, Domains, Rechnungen, Mail-Protokoll, Audit-Log); im Mail-Protokoll
  findet «max_muster» die Adresse wieder.
- Termine: Wählen zwei Personen gleichzeitig jemanden in eine Rolle (Teilnehmende, Leitung …),
  bleiben beide Änderungen erhalten - gespeichert wird nur noch die Differenz zum Ausgangsstand.

### Abhängigkeiten (Node 26, TypeScript 7, msoffcrypto-tool 6)

- Frontend und Abgabebox-Frontend laufen auf Node.js 26 (`node:26-bookworm` bzw.
  `node:26-bookworm-slim`, per Digest gepinnt; CI-Jobs mit `setup-node` ebenfalls auf 26).
- TypeScript 7.0.2 (nativer Compiler) und `@types/node` 26.6.6 in beiden Frontends; Typprüfung,
  Tests und `next build` (Next.js 16.4.5) laufen ohne Codeänderungen.
- `msoffcrypto-tool` 6.0.0 (Excel-Verschlüsselung der Document-Studio-Exporte), API unverändert.

### Update

- Von **1.3.0**: `./scripts/deploy.sh <test|prod>`. Von älteren Ständen gelten zusätzlich die
  Hinweise von 1.3.0.
- Migration `0183_abgabebox_link_scope`: Die Datenbankrolle der Abgabebox liest Speicherbelegung,
  Objektregister und Kontingent nur noch für den Mandanten ihres Links; das Spaltenrecht auf
  `tenant` entfällt. Zwischen Migration und Neustart (wenige Sekunden in `deploy.sh`) kann die noch
  laufende alte Abgabebox Uploads mit einem Kontingentfehler ablehnen - wie beim Update auf 1.2.x
  (`0147`). Rücknahme mit `alembic downgrade` stellt die alten Rechte wieder her.
- Migration `0184_event_times_program`: vier neue, leere Spalten an `event` (`end_time`,
  `spezial_time1`, `spezial_time2`, `program`). Bestehende Termintexte sind gültiges Markdown und
  bleiben unverändert.
- Migration `0185_document_page_fingerprints`: neue, leere Spalte `page_fingerprints` im
  Dokumentenregister und die Funktion `verify_document_pages` (nur `EXECUTE` für die
  Abgabebox-Rolle). Seiten-Fingerabdrücke entstehen nur für PDFs ab dem Update.
- Migration `0186_list_columns`: neue Tabelle `list_column` (Spalten je Liste, RLS wie
  `list_entry`) und `list_entry.values_json`; die zwei bisherigen festen Spalten samt Werten und den
  Rollen «Bezeichnung»/«Verantwortlich» werden übernommen. Die alten Spalten bleiben (leer
  beschreibbar) in der Datenbank, damit `alembic downgrade` sie wieder füllen kann – Werte ab der
  dritten Spalte gehen dabei verloren, der sichere Rückweg ist das Backup vor dem Update.
- Migration `0187_list_column_config_keys`: schreibt Spalten-Verweise in Elementen, Vorlagen,
  offenen Protokollen, Dokumentvorlagen, Abgaben und Word-Import-Entwürfen auf die neuen
  Spalten-Keys um (stapelweise). Wer während des Updates ein Protokoll offen hat, lädt danach neu.
  Abgeschlossene Protokolle bleiben unverändert (alte Snapshots liest ein Adapter).
- Migration `0188_tenant_require_mfa`: neue Spalte `tenant.require_mfa` (Standard aus).
- Gesamtexporte haben jetzt Format 10 (Listen-Spalten); ältere Exporte lassen sich weiter
  importieren.
- Alle Adressen bleiben gleich, Lesezeichen und Links in Mails funktionieren weiter. Neu sind
  `/my-tasks` («Meine Aufgaben») und `/participants/<id>` (Personenseite).
- Ausgetretene Personen (Austrittsdatum vor heute) können sich ab dem Update nicht mehr anmelden,
  auch wenn ihr Login eingeschaltet ist; laufende Sitzungen enden. Wer das Austrittsdatum entfernt,
  gibt den Login wieder frei.
- Migration `0189_stored_file_context`: jede Datei bekommt einen Kontext (Abgabe, Protokoll, Album,
  Ablage), nachgetragen aus den Verknüpfungen; Trigger halten ihn aktuell. Keine Verhaltensänderung.
- Migration `0190_permission_catalog_v2`: zwölf neue Berechtigungen. Bestehende Rollen bekommen sie
  so, dass **niemand ein Recht verliert** (z. B. «Dateien verwalten» → zusätzlich «Dateien ansehen»,
  «Fotos ansehen/verwalten», «Öffentlich teilen»; «Kassen verwalten» → «Bussen verwalten»;
  «Daten exportieren» → «Personendaten exportieren»). Alle Rollen bekommen «Eigene Pendenzen
  erledigen»; wer nur lesen soll, dem nimmt man dieses Recht.
- Migration `0191_tenant_four_eyes`: Vier-Augen-Prinzip für Protokolle je Organisation (Standard aus).
- Migration `0192_mfa_role_and_grace`: MFA-Pflicht je Rolle (Standard aus), erste Anmeldung und
  MFA-Frist je Konto; die erste Anmeldung wird aus dem Verlauf nachgetragen.
- Migration `0193_drop_slug_and_member_rule`: der **Kurzname** der Organisation und die
  Aufbewahrungsregel «Ehemalige Mitglieder deaktivieren» entfallen samt Daten (Ausgetretene sind
  ohnehin ab dem Austritt gesperrt). Partner findet man beim Album-Teilen über den Namen.
- Migration `0195_scope_and_reviewers`: Spalte `tenant_role_permission.scope` (leer = alle, wie
  bisher) und Tabelle `resource_assignment` (Prüfer je Abgabe-Auftrag, RLS je Mandant). Keine
  Verhaltensänderung für bestehende Rollen. Rücknahme mit `alembic downgrade` entfernt Prüfer und
  Reichweiten; «nur zugewiesene» wirkt danach wieder auf alle Abgaben.
- Migration `0196_context_visibility`: Tabelle `context_visibility` (Kontext-Freigaben je
  Organisation und Abgabe-Auftrag, RLS je Mandant). Alle Organisationen starten mit «nur Rolle» –
  nach dem Update sieht niemand eine Datei, die er vorher nicht sah. Rücknahme mit
  `alembic downgrade` entfernt die Freigaben; danach gelten nur noch die Rollenrechte.
- Migration `0197_photo_worker_columns`: Die Datenbankrolle des Foto-Workers darf an
  `photo_analysis_job` nur noch `status`, `started_at`, `finished_at` und `error` ändern (vorher die
  ganze Zeile). Kein Verhalten ändert sich; Rücknahme mit `alembic downgrade` stellt das alte Recht
  wieder her.
- Die Frontend-Images laufen auf **Node 26** (vorher 24) und bauen mit TypeScript 7. Nach dem Update
  auf dem Test-Host die Abnahme ausführen.

### Neu: Server aus dem Backup wiederherstellen

- `./scripts/deploy.sh <test|prod> --restore-from-backup` richtet einen neuen, leeren Server direkt
  aus dem Borg-Backup ein: `.env` aus der Notfallmappe, neuer SSH-Schlüssel für die Storage Box mit
  fertiger `authorized_keys`-Zeile, Host-Key-Prüfung, Wahl des Wiederherstellungspunkts, Restore von
  Datenbank und Dateien ins lokale S3, danach der normale Deploy und eine Checkliste. Abgebrochene
  Läufe lassen sich mit demselben Befehl fortsetzen. Auf einem Server mit Daten verweigert er den Start.
- Recovery-CLI: `restore-full --local-s3` (Ziel lokales Garage, das Profil «Lokales S3» der
  Sicherung bleibt), `list --tsv` und `show --schema-state` für Skripte.

### Behoben: PDFs entstehen nur noch bei Änderungen

- Bisher erzeugte jedes «PDF öffnen» ein neues PDF mit neuer Dokument-ID, auch ohne Änderung (nur
  die Versionsnummer blieb gleich). Jetzt liefert hocX bei offenen Protokollen das letzte PDF,
  solange Inhalt, Gestaltung, Status, Sprache und Optionen gleich sind; jede Änderung ergibt wie
  bisher ein neues PDF mit neuer Version.
- Abgeschlossene Protokolle erzeugten ebenfalls bei jedem Öffnen ein neues PDF. Jetzt liefert hocX immer das finale PDF (gleiche Dokument-ID, gleicher Prüf-Hash),
  auch bei anderer Oberflächensprache. Ein neues finales PDF entsteht erst nach Zurückstufen und
  erneutem Abschliessen, oder wenn im Export-Dialog ausdrücklich eine andere Sprache, Vorlage,
  andere Optionen oder ein anderer Titel gewählt werden.

### Neu: Termine mit Uhrzeiten, Programm und Markdown

- Termine haben **Beginn** und **Ende** (Uhrzeit), zwei frei benennbare **Spezial-Uhrzeiten**
  (Name und Sichtbarkeit unter Mandant-Einstellungen › Spezialfelder) und ein Textfeld **Programm**.
- **Beschreibung, Programm und Spezial-Texte** sind Markdown: im Terminformular, beim Anlegen, auf
  dem Handy und in Tabellenblöcken formatiert bearbeitet und angezeigt, im PDF formatiert
  ausgegeben, in Listen als Kurztext.
- Spezialfelder tragen im Terminformular den Hinweis **Spezialfeld** mit Link direkt zu den
  Einstellungen, wo sie umbenannt oder ausgeblendet werden.
- Der Tabellenblock kann die neuen Felder aus dem Termin übernehmen («+ Feld aus Termin»), ein
  Textblock kann ins Programm zurückschreiben, und das Kalender-Abo übernimmt die Endzeit.

### Neu: Uhrzeitfeld als Standard

- Jede Uhrzeit-Eingabe versteht freie Schreibweisen und korrigiert sie beim Verlassen oder mit
  Enter: `1130` und `11:30` → 11:30, `230` → 02:30, `9h30`, `9.30`, `14 Uhr`, `7pm` usw. Auch die
  Wartungsfenster im Admin-Portal nutzen jetzt dieses Feld.
- Für Entwicklung und Agents verbindlich (`design/DESIGN.md` Abschnitt 6, `CLAUDE.md`); der
  Design-Checker meldet Zeitfelder ohne den Standard.

### Neu: Tabellenblock bearbeiten

- Zeilen werden direkt im Block-Dialog aufgeklappt und bearbeitet: Terminfelder als eigene Gruppe
  zuoberst, eigene Zeilen mit Zeilentyp, Vorbelegung, Sperre und Sortieren per Ziehen.
- Umschalter «Eigene Zeilen» / «Globale Liste», Vorschau als Editor- oder PDF-Ansicht, bei «Pro
  Termin» für einen der aktuell passenden Termine; «Welche Termine?» zeigt, wie viele Blöcke
  entstehen.
- Bei «Pro Pendenz» übernimmt der Block Felder der Pendenz («+ Feld aus Pendenz»: Aufgabe,
  Beschreibung, Zugewiesen an, Fällig, Status, Herkunft). Sie stehen zuoberst, im Protokoll nur
  lesend und live aus der Pendenz, im PDF ohne leere Zeilen.
- Der Block-Dialog ist in Reiter gegliedert (Inhalt, Wiederholung, Grundlagen, Verhalten). Ein
  neuer Tabellenblock startet mit einem Assistenten: wiederholen, filtern, Quelle, Vorlage.

### Neu: Exporte ohne alle Berechtigungen sind gekennzeichnete Entwürfe

- Fehlen einer Person Berechtigungen für Teile eines Protokolls (z. B. Pendenzen anderer, Bussen,
  Entwürfe), warnt der Export-Dialog und nennt die fehlenden Berechtigungen genau.
- Solche PDFs sind immer Entwürfe ohne Versionsnummer, mit Banner und Platzhaltern dort, wo Daten
  fehlen - es fällt nichts unbemerkt weg. Die Prüfseite weist sie als eingeschränkte Fassung aus.
- Entwürfe tragen jetzt immer das Wasserzeichen «Entwurf»; das Abschalten entfällt.
- Tabellen- und Textexporte bleiben sauber (keine Platzhalter in Zellen), sind aber gekennzeichnet:
  Excel bekommt vorne ein Blatt «Hinweis» mit den fehlenden Daten, Markdown einen Hinweis zuoberst,
  jeder Dateiname den Zusatz `-eingeschraenkt`. Der Export-Dialog erklärt das je Format.

### Neu: Prüfseite erkennt veränderte Dateien

- Ist eine Datei nicht mehr byte-genau das Original (z. B. auf dem Handy neu gespeichert oder mit
  «Drucken als PDF» erzeugt), ordnet die Prüfseite sie über die Dokument-ID zu, statt nur «Nicht
  gefunden» zu melden: «Neu gespeichert – Text unverändert» oder «Verändert: Seite 2, 5 weichen
  ab», dazu eine abweichende Seitenzahl.
- Dafür speichert hocX je Seite einen gesalzenen Fingerabdruck des Texts, nie Text oder PDF. Der
  Browser liest Dokument-ID und Seitentext selbst (pdf.js, nur bei unbekanntem Hash geladen) und
  schickt nur Fingerabdrücke; der Server antwortet je Seite nur mit «stimmt / stimmt nicht».
- «Original» bleibt dem exakten Vergleich vorbehalten. Ohne freigegebene Anzeige der Organisation
  zeigt die Prüfseite bei veränderten Dateien keinen Titel. PDFs von vor dem Update werden nur
  zugeordnet, ohne Seitenvergleich.

### Neu: Dateien als Kacheln mit PDF-Vorschau

- Der Dateien-Tab zeigt Dateien standardmässig als Kacheln mit der ersten PDF-Seite, wahlweise als
  Liste (pro Gerät gemerkt). Ohne Vorschau zeigt die Kachel, ob die Datei noch verarbeitet wird,
  die Verarbeitung fehlgeschlagen ist oder es keine PDF-Ansicht gibt.
- Ein Menü «···» bündelt: PDF öffnen und herunterladen, Originaldatei, Link teilen, Details & Tags,
  Versionen und - bei Fehlern - erneut verarbeiten.
- Hat eine hochgeladene Word-Datei eine automatisch erzeugte PDF-Ansicht, zeigt hocX überall diese:
  Name mit `.pdf`, PDF-Symbol, Öffnen öffnet das PDF. Das Original bleibt über das Menü und die
  Details erreichbar.

### Geändert: Tastenkürzel auf dem Mac

- Auf Mac, iPhone und iPad zeigt hocX Kürzel mit ⌘ (z. B. ⌘K für die Suche), sonst mit Strg/Ctrl.

### Neu: Suche findet einzelne Einstellungen, Rollen, Elemente und Blöcke

- Ctrl+K/⌘K: Das Suchfeld ist sofort aktiv, auch Zeichen, die schon beim Öffnen getippt werden,
  kommen an.
- Neben Menüs, Personen und Dateien findet die Suche jetzt einzelne Einstellungen (z. B.
  «Vereinsname», «Löschfristen», «Tarif je Person») und springt direkt in den Abschnitt bzw.
  Reiter, dazu Rollen (auch Standardrollen über ihren Namen in der eigenen Sprache) und Elemente
  der Bibliothek samt ihrer Blöcke (öffnet Element bzw. Block im Editor). Jede Gruppe erscheint nur
  mit dem Recht, die Zielseite zu öffnen (Elemente: `templates.edit`, Rollen: `access.manage`).

### Neu: Listen mit beliebig vielen Spalten

- Listen haben bis zu 20 Spalten (Text, Person, Personen, Termin) statt zwei fester; Spalten lassen
  sich anlegen, umbenennen, umsortieren und löschen. Die Rolle «Bezeichnung» benennt Einträge (in
  Abgaben, Matrix, Gruppenstatistik), «Verantwortlich» liefert die Personen für Abgaben und
  Aufgaben.
- Tabellenblöcke, Matrix, Protokoll-Editor, Word-Import, Document Studio, Mobile und die Abgabebox
  arbeiten mit allen Spalten; Tabellenblöcke können sichtbare Spalten wählen.

### Neu: Dashboard und Statistik

- Startseite mit Kennzahlen (Anwesenheit im Jahr, offene Pendenzen, offene Bussen), nächster Sitzung,
  «Termine & Fristen» nach Wochen, eigenen Pendenzen, offenen Bussen und Kontoständen – auch mobil.
- Statistik mit Jahresauswahl und Vorjahresvergleich: Anwesenheit pro Monat, Pendenzen
  (Erledigungsquote, überfällig, Ø Tage bis erledigt, offen je Person), Bussen (nach Art,
  bezahlt/offen), Finanzen je Monat und Konto, Gruppen. Bussen erscheinen nur mit Finanzmodul,
  Werte je Person nur mit «Personenbezogene Daten» (sonst nur die eigenen).

### Neu: Personen an einem Ort und MFA-Pflicht

- **Personen an einem Ort:** Personenseite `/participants/<id>` mit Stammdaten, Mitgliedschaft,
  Bussentarif, Login & Rollen (Einladen, Passwort setzen, Rollen, MFA, Login entziehen),
  Datenauskunft und Löschen; Änderungen sammelt eine gemeinsame Leiste «Ungespeicherte
  Änderungen». Die Mitgliederliste ist der einzige Ort zum Anlegen («Neues Mitglied» mit Einladung,
  Rolle und Tarif), zeigt Login, Rollen und Tarif, filtert danach (`?tariff=<id>` vorbelegt) und
  kann mehrere Personen einladen, Rollen hinzufügen/entfernen, Tarif setzen und löschen.
- **Zugriff** (vormals «Logins & Rollen»): Reiter Rollen (Deep-Link `/users/roles?role=<id>`),
  «Wer hat Zugriff» (Übersicht mit Filter «MFA fehlt») und Sicherheit.
- **MFA für alle Logins:** Admins mit «Benutzer & Rollen verwalten» können MFA für alle Logins der
  Organisation verlangen (Migration `0188_tenant_require_mfa`, auditiert). Konten ohne Faktor
  werden abgemeldet (API: 403 `mfa_setup_required`) und beim nächsten Login direkt in die
  Einrichtung geführt.
- **MFA je Rolle:** Im Rollen-Editor «MFA für diese Rolle verlangen» (Migration `0192`).
- **3 Tage Frist:** Wird MFA für ein bestehendes Konto neu Pflicht (Rolle oder Organisation), hat es
  3 Tage Zeit: die Einrichtung erscheint bei jeder Anmeldung mit «Später einrichten», in der App
  erinnert ein Hinweis. Danach ist sie Pflicht. Keine Frist bei Administrationsrechten und für neue
  Konten – die richten den Faktor beim ersten Login ein.

### Neu: Feinere Berechtigungen und Vier-Augen-Prinzip

- Neue Rechte: Protokolle freigeben, eigene Pendenzen erledigen, Personen ansehen /
  Kontaktdaten sehen / Personendaten exportieren (mit MFA), Bussen verwalten, Dateien ansehen,
  Fotos ansehen / verwalten, öffentlich teilen, Abgaben prüfen, Verlauf ansehen.
- **Nur-Lese-Zugang:** Ohne «Eigene Pendenzen erledigen» kann ein Konto nichts mehr ändern.
  Mit dem Recht darf es nur Status und Erledigt-Datum der eigenen Pendenzen setzen.
- **Personen ansehen** ohne Kontaktdaten: E-Mail nur mit «Kontaktdaten sehen», Login und Rollen
  nur für Verwaltende.
- **Dateien und Fotos getrennt:** Wer nur Fotos sehen darf, sieht keine Dokumente und umgekehrt.
- **Vier-Augen-Prinzip** (Zugriff › Sicherheit, je Organisation): Wer ein Protokoll verfasst hat,
  kann es nicht selbst abschliessen; abschliessen braucht «Protokolle freigeben».
- **Zugangslinks:** Freigabelinks für Dateien und Alben lassen sich direkt in der Übersicht
  (Organisation › Zugangslinks) widerrufen.
- **Nachvollziehbar:** Rollen-Zuweisungen stehen mit vorher/nachher im Verlauf – egal ob über
  Zugriff, Konto anlegen oder Mehrfachauswahl; Erstellen, Erneuern und Widerrufen öffentlicher
  Links ebenso.
- **Prüfer je Abgabe:** Im Abgabe-Auftrag lassen sich Prüfer (Personen mit Login) zuweisen. Im
  Rollen-Editor gibt es für «Abgaben ansehen» und «Abgaben prüfen» die Reichweite «Alle» oder «Nur
  zugewiesene»; mit «Nur zugewiesene» sieht und prüft man nur die Aufträge, denen man als Prüfer
  zugewiesen ist (Liste, Dateien, ZIP, Tags, Statistik, Album-Übersicht; automatische Alben fremder
  Aufträge fehlen). «Abgaben verwalten» gilt immer für alle.
- **Abgaben für Leser:** Die Seite Abgaben ist mit «Abgaben ansehen» erreichbar (nur lesen);
  Verwalten braucht weiterhin «Abgaben verwalten», Schliessen/Öffnen «Abgaben prüfen».
- **Rollen-Dialog:** Implizierte Berechtigungen sind automatisch angehakt und ausgegraut, mit dem
  Hinweis «Ergibt sich aus …»; die effektiven Berechtigungen auf der Personenseite zeigen «Nur
  zugewiesene», wo keine Rolle das Recht für alle gibt.
- **Rollen-Vorlagen:** Zugriff › Rollen › «Aus Vorlage» füllt das Formular mit Präsident, Aktuar,
  Kassier, Revisor, Abgabe-Prüfer (Reichweite «Nur zugewiesene») oder Mitglied vor. Gespeichert
  wird eine normale eigene Rolle, nicht mit der Vorlage verknüpft; Rechte, die man selbst nicht hat,
  werden weggelassen und genannt.
- **Ansehen als …:** Auf der Personenseite zeigt eine Vorschau Menüpunkte, Berechtigungen mit
  Reichweite, MFA-Pflicht und sichtbare Abgaben eines Kontos – nur lesend, ohne Sitzung des Kontos,
  nur für Konten ohne mehr Rechte als man selbst, im Verlauf vermerkt.
- **Sichtbarkeit von Dateien** (Organisation › Datenschutz): Abgaben und die Fotogalerie lassen
  sich zusätzlich für alle Teilnehmenden mit Login freigeben, wahlweise nur Bilder – nur zum
  Ansehen, nie zum Ändern oder öffentlich Teilen. Jeder Abgabe-Auftrag kann das überschreiben
  («Wer darf eingereichte Dateien sehen?», auch «nur die eigene Einreichung»). Freigegebene Bilder
  erscheinen unter Ablage › «Fotos aus Abgaben». Protokoll-Dateien folgen immer dem Protokoll.
  Standard: nichts zusätzlich freigegeben. Änderungen stehen mit vorher/nachher im Verlauf.
- **Prüfer «nur zugewiesene»** sehen Dateien aus anderen Abgaben auch in Fotogalerie, Ablage, Suche
  und beim direkten Abruf nicht mehr.
- Für Entwickler: Rechte-Inventar `docs/permissions-inventory.md` und Berechtigungsmatrix
  (`permissions/permission-matrix.json`) werden generiert; ein Laufzeittest ruft jede GET-Route mit
  jeder Standardrolle auf. Abweichungen zum Plan: `docs/permissions-plan-deviations.md`.

### Neu: Pendenzen v2

- Liste nach Fälligkeit gruppiert (Überfällig, Nächste 14 Tage, Später, Bis nächste Sitzung,
  Schliesst mit Abgabe, Ohne Fälligkeit, Erledigt), Filter Alle/Meine und Offen/Erledigt mit
  Zählern, Tags und Suche.
- Board mit einer Spalte je Person; Ziehen weist neu zu (Tastatur: «Zuweisen an …»).
- Kalender mit Pendenzen und Terminen, Seitenleiste «Überfällig» und «Ohne festes Datum».

### Neu: Verlauf mit Filtern in jeder Spalte

- Organisation › Verlauf: Bereich als durchsuchbare Auswahl; Zeitpunkt (von/bis), Vorgang, Person
  und Ergebnis lassen sich direkt im Spaltenkopf filtern, aktive Filter stehen als Chips darüber.

### Geändert: Benutzerlimit zählt offene Einladungen

- Offene Einladungen belegen schon beim Einladen einen Platz im Benutzerlimit des Abos. So scheitert
  niemand erst beim Annehmen; eine zurückgezogene oder abgelaufene Einladung gibt den Platz frei.

### Geändert: Kurzname entfällt, Partnersuche verzeiht Tippfehler

- Der Kurzname der Organisation ist weg (Profil, Plattform-Admin, Teilen-Dialog). Die Suche nach
  Partner-Organisationen beim Album-Teilen läuft über den Namen und ignoriert Gross/klein,
  Umlaute (ä = ae), Satzzeichen und Wortreihenfolge, findet Wortanfänge, Kürzel («JW Sachseln»)
  und einzelne Tippfehler.
- Aufbewahrung: Die Regel «Ehemalige Mitglieder nach dem Austritt deaktivieren» entfällt –
  Ausgetretene sind seit 1.4.0 ab dem Tag nach dem Austritt gesperrt.

### Neu: Erstlogin über die Einladung

- Die Einladung führt durch Passwort, zweiten Faktor (Passkey oder Authenticator-App, mobil mit
  «In Authenticator-App öffnen») und «Alles bereit» – danach ist die Person direkt angemeldet.
- Passwortstärke live; mindestens 12 Zeichen und Stufe «Mittel», Name, E-Mail und häufige Wörter
  zählen als schwach (gilt auch beim Passwort-Reset, serverseitig geprüft).
- Ist MFA Pflicht (Rolle oder Organisation), lässt sich der zweite Faktor nicht überspringen.
- Eigene Seiten für ungültige Einladungen und für zu viele Versuche.

### Geändert: Öffentliche Teilen-Seite

- Neu gestaltet: Kopf mit «Auswählen» und «Alle herunterladen (ZIP)», Kacheln mit echter
  Vorschau (Fotos, erste Dokumentseite) oder Liste, Fotoalben als Masonry, Vollbild-Ansicht mit
  Pfeiltasten und Filmstreifen, Auswahl herunterladen.

### Geändert: Pendenzen aus Abgaben folgen dem Abgabefenster

- Fällig ist eine Abgabe-Pendenz am letzten Tag des Abgabefensters (z. B. 14 Tage nach dem
  Termin) bzw. am Stichtag; ab dann rechnen die Pendenzen-Bussen.
- Läuft das Fenster ab, ohne dass «nach dem Ende offen halten» gesetzt ist, und ist nichts
  eingegangen, wird die Pendenz wie beim Schliessen von Hand abgebrochen (keine weitere Busse).
  Mit «offen halten» bleibt sie offen und überfällig, die Busse läuft weiter.
- Wird die Frist verlängert (oder das Element von Hand wieder geöffnet), geht die Pendenz wieder
  auf – samt Busse, falls eine Regel greift.

### Geändert: Bussen-Regeln neu gestaltet

- Reiter mit Zählern, Übersicht des Bussentarifs mit Warnung, wenn kein Bussenkonto gesetzt ist,
  Tarifkarten mit Betrags-Chips («Standard» für Beträge aus dem Bussentarif), Einstieg ohne Tarife,
  Löschrückfrage mit der Zahl der betroffenen Personen und Betragsfelder mit Währung.
- «Tarif je Person» ist aus den Bussen-Regeln zu den Mitgliedern gezogen (Personenseite und
  Mehrfachauswahl in der Mitgliederliste); jede Tarifkarte verlinkt mit «N Personen →» auf die
  danach gefilterte Mitgliederliste. Mehrere Personen bekommen ihren Tarif in einer Anfrage
  (`PUT /api/todo-fines/tariff-members`, nur Personen der eigenen Organisation).

### Geändert: Admin-Panel und Buttons

- Die Seitenleiste des Admin-Panels hat zuklappbare Abschnitte wie die App.
- Buttons nebeneinander sind überall gleich hoch, Nebenaktionen nie mehr dunkel im hellen Design
  (z. B. «Auswählen» auf geteilten Seiten, «CSV-Import» neben «Neues Mitglied»). Eine Höhe für alle
  Text-Buttons (40 px, Smartphone 44 px); der Design-Checker und ein Browser-Test auf 13 Seiten in
  Hell/Dunkel verhindern Rückfälle.

### Neu: Seitenleiste nach Tätigkeiten

- Gruppen **Sitzungen** (Kalender, Anliegen, Protokolle), **Aufgaben** (Pendenzen, Abgaben),
  **Mitglieder**, **Kasse** (Konten, Bussen), **Ablage** (Listen, Dateien, Fotos, Freigaben) und
  **Auftritt** (Dokumentvorlagen, Erscheinungsbild).
- **Meine Aufgaben** unter Start: die eigenen offenen Pendenzen und Abgaben nach Fälligkeit, mit
  Link auf alle Pendenzen.
- **Einstellungen** gesammelt: Sitzungsvorlagen (mit Bausteinen und Arbeitsjahr, vorher «Zyklen»),
  Aufgabenpakete, Logins & Rollen, Bussen-Regeln, Domains & Echtheit. Auf den Seiten eines
  Bereichs führt ein Zahnrad oben rechts direkt zur passenden Einstellung, von dort ein Link zurück.
- **Organisation** für alles, was den ganzen Mandanten betrifft: Profil, Abo & Nutzung, Datenschutz
  (mit Aufbewahrung), Zugangslinks, Verlauf, Import.
- Die Suche (Ctrl+K) findet Seiten auch unter ihren bisherigen Namen.

### Neu: Fotogalerie mit Zeitstrahl

- Rechts neben den Fotos ein Zeitstrahl mit Jahren, Monaten und der aktuellen Position: Klicken
  oder Ziehen springt direkt zu einem Jahr oder Monat, auch per Tastatur.
- Kein Springen mehr beim Scrollen: Die Galerie kennt die Anzahl Fotos je Tag, bevor sie Bilder
  lädt, und lädt nur die sichtbaren Tage. Die Kacheln in der Datumsansicht sind dafür
  quadratisch; die Bildansicht zeigt weiterhin das ganze Foto. Alben und die Sortierungen nach
  Bewertung behalten das bisherige Raster.

### Neu: Versandprotokoll der E-Mails

- Unter `/admin/notifications` stehen alle E-Mails der letzten 90 Tage: Zeitpunkt, Organisation,
  Empfänger, Art, Ergebnis mit Grund fürs Überspringen, letzter Fehler und Anzahl Versuche -
  filterbar nach Status, durchsuchbar nach Organisation, Name oder E-Mail. Ohne Mailinhalt; jeder
  Abruf wird im Audit-Log festgehalten. Nur für Admin-Owner.

### Geändert

- **Ausgetretene Personen** sind überall ausgeblendet, wo jemand ausgewählt wird (Verantwortliche,
  Bussen, Abgaben, Termine), und unter «Logins & Rollen». In alten Protokollen, Importen und in der
  Mitgliederliste (Filter «Ausgetreten», jetzt auch mobil) bleiben sie sichtbar. Sie zählen nicht
  mehr zum Benutzerlimit, bekommen keine Mails und lassen sich nicht einladen.
- **Begriffe:** «Verein» und Ableitungen (Vereinsexport, Vereinstarif, Vereinsjahr …) heissen jetzt
  Organisation, Gesamtexport, Standardtarif, Arbeitsjahr usw. - in allen Sprachen, Mails, PDF-
  Beispielen und der Dokumentation. Umbenannt sind auch Stammlisten → Listen, Geteilte Links →
  Freigaben und Bussen-Konfiguration → Bussen-Regeln.

### Behoben

- Erinnerungs-Mails: Lagen Erinnerungen in der Warteschlange (Versand noch aus, SMTP-Störung),
  stand dieselbe Aufgabe beim Einschalten als «in 3 Tagen fällig» und «seit gestern überfällig» in
  einer Mail. Erinnerungen mit festem Text gehen nur noch an dem Tag raus, für den der Text stimmt.
- E-Mail-Einstellungen: Ein einmaliger Versandfehler (z. B. `535` direkt nach dem Einrichten) blieb
  als «Letzter Fehler» stehen, obwohl die Wiederholung zugestellt war.
- E-Mails in Apple Mail: «In 3 Tagen», Daten und Adressen erscheinen nicht mehr als blau
  unterstrichene Kalender- bzw. Karten-Links.
- Excel-Exporte scheitern nicht mehr an Steuerzeichen in Eingaben (#46).
- Protokolleditor: geschlossene Schnellmenü-Flyouts sind nicht mehr per Tab erreichbar (#48), der
  Hinweis auf ein ähnliches Bild erscheint in der UI-Sprache (#49), Termindetails in der
  Terminübersicht sind per Tastatur erreichbar (#50), Sitzungsnotizen sind mobil im
  abgeschlossenen Protokoll schreibgeschützt (#51), «heute» ist das lokale Datum statt UTC (#52)
  und Fehler erscheinen als Fehler-Toast statt als Info (#53).

### Sicherheit und Datenschutz (Nachtläufe 16.–18.11.)

- **Mandantentrennung:** Kalender-Abo und persönlicher Abgabe-Link binden die Sitzung nach der
  Token-Prüfung an ihren Mandanten (Row-Level-Security). Die Abgabebox-Rolle sieht über
  Speicherfunktionen keine fremden Mandanten mehr (`0183`). Fremde Bussen- und Pendenzenblock-IDs
  antworten wie unbekannte (kein Existenz-Orakel).
- **Rechte:** Die Anwesenheitsmatrix im Document Studio zeigt ohne «Persönliche Auswertungen» nur
  die eigene Zeile; das Dashboard zeigt Mitgliedern ohne Entwurfsrecht keine Sitzungsnotizen
  geplanter Sitzungen; die Bildquelle im Document Studio braucht Datei- oder Entwurfsrecht; die
  Exportliste zeigt Lesern keine Exporte von Protokollentwürfen; der Word-Import legt neue
  Personen nur mit «Mitglieder verwalten» an.
- **Fotos:** GPS und Metadaten werden auch aus HEIC/HEIF entfernt (auch ohne «Exif»-Kennung und
  aus der Abgabebox); Partner sehen in geteilten Alben keine Titel, Tags und Herkunft des
  Besitzers; Fotos eines Partners verlassen Album und öffentliche Links mit dem Ende der Freigabe.
- **Exporte:** CSV- und Excel-Exporte speichern Zellinhalte nie als Formel (Formel-Injection).
- **Fehlerprotokoll:** Zugangstoken in Pfaden (Kalender-Abo, Freigabe-Link) werden maskiert.

### Sicherheit und Abhängigkeiten

- next 16.4.3 → 16.4.5 (GHSA-mfr8-8qww-v76h, GHSA-vc7v-qv4w-wrv8) (#44), vitest 5.1.0 (#45),
  SQLAlchemy 2.1.8 (#47), starlette ≥ 1.10 (#30, #32), httpx2 ≥ 2.16 (nur Tests, #31), Traefik
  3.7.18 und ClamAV (#38, ohne den Major-Sprung auf Redis 8), GitHub Actions login/cosign (#22).
- `npm audit` blockiert weiterhin ab «high»; picomatch GHSA-fc5q-39xc-vjpf (nur in
  Entwicklungswerkzeugen, noch kein Fix) ist bis 18.12. begründet ausgenommen
  (`.github/npm-audit-allowlist.json`).

## [1.3.0] - 2026-11-16

Konto und Sicherheit per E-Mail («Passwort vergessen», Einladung, Sicherheitshinweise), globale
Suche (Ctrl+K), ein persönlicher Abgabe-Link für Verantwortliche, Abgaben, die abgeschlossen oder
nach dem Enddatum offen gehalten werden, eine Bussenliste mit eigener Konfiguration, eine Währung je
Verein, Zugangslinks im Überblick, Hilfe und Doku in allen Bereichen sowie ein neues Mail-Design.
Enthält die nie einzeln veröffentlichte Version 1.2.6. Zwölf neue Migrationen, keine neuen Secrets,
eine neue optionale Umgebungsvariable (`TRAEFIK_DOCS_DOMAIN`), keine Breaking Changes.

### Update

- Von **1.2.5**: `./scripts/deploy.sh <test|prod>`. Vor dem Update legt `deploy.sh` ein
  Offsite-Backup an, wenn das Borg-Backup eingerichtet ist. Von älteren Ständen gelten zusätzlich
  die Hinweise von 1.2.5 und 1.2.4.
- Migrationen `0171_account_tokens`,
  `0172_fine_tariff_attendance` und `0173_submission_keep_open` legen nur eine neue Tabelle und
  Spalten mit Standardwerten an und lassen sich zurückrollen. `0174_umlaut_session_label` ersetzt
  den gespeicherten Titel «Naechste Sitzung» durch «Nächste Sitzung» (Vorlagen und nicht
  abgeschlossene Protokolle; abgeschlossene bleiben unverändert).
- «Passwort vergessen» und «Per E-Mail einladen» erscheinen erst, wenn der E-Mail-Versand unter
  `/admin/notifications` eingerichtet ist. Für die Links in den Mails muss die Basis-URL stimmen
  («Basis-URL für Links», sonst `https://<TRAEFIK_DOMAIN>`).
- Migrationen `0175`–`0182`: `0175_submission_clean_files` erledigt Abgabe-Pendenzen erst mit
  geprüften Dateien, `0176_list_group_source` markiert bestehende Listen «Gruppen» als Quelle der
  Gruppenstatistik (Statistik unverändert), `0177_todo_fine_evaluated` und
  `0179_domain_pending_replacement` ergänzen Spalten bzw. Regeln, `0180_tenant_finance_currency`
  übernimmt je Verein die häufigste Kontowährung (nur Bezeichnung, keine Umrechnung),
  `0181_submission_owner_access` und `0182_submission_completion` legen den persönlichen
  Abgabe-Link (Standard «aus» für bestehende Abgaben) und den Abschluss von Abgaben an.
  `0178_event_cycle_backfill` trägt Zyklus-Zuordnungen für Termine ganz ohne Zuordnung nach; ein
  Rückrollen entfernt diese Zuordnungen nicht wieder.
- `TRAEFIK_DOCS_DOMAIN` (optional, bereits in `.env.prod.example`): Domain der Doku-Seite für die
  Hilfe-Links in der App; leer = keine Links.
- Release-Ablauf: Die Version kommt jetzt aus diesem Changelog. «Promote tested release images»
  fragt keinen `release_tag` mehr ab, sondern liest die Version aus dem obersten
  Versionsabschnitt des getesteten Commits und prüft, dass jedes Image dieselbe Version als Label
  trägt (siehe RUNBOOK Abschnitt 3).

### Neu: Konto und Sicherheit per E-Mail

- **Passwort vergessen:** Auf der Anmeldeseite fordert man einen Link an (60 Minuten gültig,
  einmal verwendbar). Die Antwort verrät nicht, ob es das Konto gibt. Das neue Passwort beendet
  alle Sitzungen; ein eingerichteter zweiter Faktor bleibt und wird weiter verlangt.
- **Einladung per E-Mail:** Im Personen-Dialog lädt die Verwaltung (`access.manage`) eine Person
  ohne Login ein, statt ihr ein Passwort zu setzen. Die Person legt ihr Passwort selbst fest; der
  Login wird erst dann aktiv (Benutzerlimit und E-Mail werden dabei erneut geprüft). Offene
  Einladungen sind in der Liste markiert und lassen sich erneut senden oder zurückziehen. Der
  Link ist 7 Tage gültig.
- Links stehen nur im URL-Fragment der Mail; gespeichert wird nur ein Hash. Öffentliche Endpunkte
  mit Rate-Limit, Einträge im Audit-Log, im Datenschutz-Export Zweck und Zeitpunkte der Links.
- **Sicherheitshinweise** (immer, nicht abbestellbar): Passwort geändert, auch durch die
  Verwaltung, sowie zweiter Faktor hinzugefügt oder entfernt.
- **Datenexport fertig:** Mail an die Person, die den Vereins-Datenexport bestellt hat, sobald er
  bereitliegt oder fehlgeschlagen ist (im Profil abschaltbar).
- Migration `0171_account_tokens`.

### Neu: Eine Bussenliste und Bussen-Konfiguration

- **Alle Bussen in einer Liste** unter Finanzen > Bussen: Verspätung und Absenz aus den
  Protokollen sowie Pendenzen-Bussen (laufend, strittig, fixiert) mit ihren Aktionen
  (einkassieren, erlassen, wieder öffnen, Konflikt zuweisen), auch in der mobilen Ansicht. Der
  eigene Reiter «Pendenzen-Bussen» entfällt, alte Links leiten auf die Liste um.
- **Bussen-Konfiguration** als eigener Eintrag unter Konfiguration (mit `finances.read`, ändern
  mit `finances.manage`): Vereinstarif für Verspätung und Absenz (Konto, Beträge; bisher in der
  Bussenliste), Tarife mit Personenzuordnung und die Pendenzen-Regeln.
- **Tarife auch für Anwesenheitsbussen:** Jeder Tarif kann eigene Beträge für Verspätung und
  Absenz haben (leer = Vereinstarif). Die Busse im Protokoll richtet sich nach dem Tarif der
  Person; den Betrag bestimmt der Server, die Tarife einzelner Personen gelangen nicht in den
  Browser. Ergibt der Tarif 0, entsteht keine Busse. Eine Protokollvorlage mit eigenem Tarif gilt
  weiterhin für alle gleich. Die Tarife
  brauchen dafür nur noch das Feature `finance`, nicht mehr `todo_fines`.
- **Neuer Regel-Dialog** (Design «Bussenregel Dialog»): Abschnitte «Für welche Pendenzen?» mit
  Filter-Chips und Zusammenfassung und «Wie wird gebüsst?» mit Zuschlag-Stepper, Konto,
  Umschalter für mehrere Verantwortliche und Beträgen je Tarif samt Vorschau nach 1, 3, 7 und 14
  Tagen; «Regel aktiv» als Schalter unten.
- **Neue Tarif-Ansicht** (Design «Pendenzen-Bussen Tarife»): Karten je Tarif mit Anzahl Personen
  (Standardtarif inkl. Personen ohne eigenen Tarif), «Tarif je Person» mit Filter-Chips,
  Umschalter je Person und Mehrfachauswahl («Tarif setzen» für alle ausgewählten).
- Migration `0172_fine_tariff_attendance`.

### Neu: Abgaben nach dem Enddatum offen halten

- Neue Option in der Abgabe: **«Nach dem Enddatum offen halten»**. Das Abgabefeld schliesst dann
  nicht mehr am Ende des Zeitfensters bzw. am Stichtag, sondern erst nach den normalen Regeln
  (automatisch nach der ersten Abgabe bzw. bei maximaler Dateizahl, oder von Hand). Die Pendenz
  bleibt am Enddatum fällig und wird danach überfällig (Pendenzen-Bussen laufen wie gewohnt).
- Die Pendenz einer Abgabe war schon bisher am Enddatum der Abgabe fällig (Termin-Abgaben:
  letzter Tag des Termins plus «Tage danach», Listen- und Einzelabgaben: Stichtag).
- Migration `0173_submission_keep_open`.

### Hinzugefügt

- **Alben verwalten.** Alben lassen sich umbenennen und löschen (die Fotos bleiben erhalten),
  Fotos lassen sich aus einem Album nehmen, ohne sie zu löschen.
- **Pendenzen** zeigen in der Liste (auch mobil) den Hinweis «Busse läuft»; neue Bussenregeln
  lassen sich aus Vorlagen anlegen, Filter und Konto stehen unter «Erweitert». In der Oberfläche
  heisst es einheitlich «Pendenz».
- **Sicherheitshinweis** an die bisherige Adresse, wenn die Login-E-Mail geändert wird.
- **Passwort ändern** im Profil unter «Sicherheit»; andere Sitzungen enden, die aktuelle bleibt.
- **Finanzen:** Jahressicht mit Einnahmen, Ausgaben, Anfangs- und Endsaldo und «Exportieren».
- **Stammlisten:** Eine Liste lässt sich als Quelle der Gruppenstatistik markieren; die Statistik
  hängt nicht mehr am Listennamen «Gruppen».
- **Hilfe und Doku in allen Bereichen.** Neue Anleitungen zu Bussen, Aufgabenpaketen,
  Benachrichtigungen, Konto, Fotos und Alben, Statistik und Dashboard, Zyklen sowie Einstellungen
  und Domains; Protokolle, Termine, Mitglieder, Finanzen und Stammlisten neu geschrieben. «?»-Hilfen
  und Doku-Links in Protokollen, Terminen, Bussen, Finanzen, Mitgliedern, Fotos, Listen, Anliegen,
  Statistik, Document Studio und Einstellungen.
- **Mail «Abgabe eingegangen».** Erledigt eine Einreichung in der Abgabebox eine Abgabe-Aufgabe,
  bekommen alle Verantwortlichen der Aufgabe eine Mail (mehrere Abgaben kurz nacheinander in einer
  Mail). Abschaltbar im Profil unter «Benachrichtigungen» («Abgabe eingegangen», Standard ein). Von
  Hand erledigte Aufgaben lösen keine Mail aus. Beim ersten Lauf nach dem Update werden Abgaben der
  letzten 24 Stunden noch gemeldet.
- **Abgaben einfacher einrichten.** Vorlagen zum Schnellstart («Berichte pro Termin», «Formular
  bis Stichtag», «Fotos nach Anlass»), selten gebrauchte Einstellungen unter «Erweitert», ein
  Beispiel mit echtem Datum zum Zeitfenster, ein Hinweis neben dem gesperrten «Speichern», was
  noch fehlt, und nach dem Anlegen ein Fenster mit dem Link zum Kopieren. Der Link steht auch in
  der Detailansicht. Auf dem Handy stehen Zusammenfassung und Link oben.
- **Hilfe im Formular.** Kleine «?»-Knöpfe erklären Quelle, Zeitfenster, Stichtag, Zyklus,
  Dateien, automatisches Schliessen, Verantwortliche und Links und führen zum passenden Abschnitt
  der neu geschriebenen Anleitung «Abgabebox». Der Link braucht `TRAEFIK_DOCS_DOMAIN` (bereits
  vorhanden, wird neu auch ans Frontend gegeben); ohne Wert erscheinen keine Doku-Links.
- **Abgabebox:** Fortschrittsbalken beim Hochladen, die Beschreibung der Abgabe auch auf der
  Upload-Seite, bei nur einem Dokument direkt das Upload-Formular und eine genauere Meldung bei
  nicht erlaubten Dateitypen.

### Geändert

- **Begriffe:** «Mitglieder» und «Logins & Rollen» sind klar getrennt; in der Login-Liste wird nur
  noch der Login entzogen. Logins werden standardmässig per E-Mail-Einladung vergeben.
- Termine sind mit reinem Leserecht als Leseansicht sichtbar; Sitzungen mit Uhrzeit erscheinen im
  Kalender-Abo mit Uhrzeit.
- Plan-Änderungen gelten sofort für alle Organisationen auf dem Plan; «Abo & Nutzung» zeigt Module
  im Zustand «Nur lesen».
- **Eine Währung je Verein.** Die Währung der Konten und Bussen wird unter *Mandant-Einstellungen →
  Allgemein → Finanzen* gesetzt und gilt für alle Konten; das Feld «Währungsbezeichnung» je Konto
  entfällt. Migration `0180_tenant_finance_currency` übernimmt je Verein die häufigste
  Kontowährung und gleicht alle Konten daran an (nur die Bezeichnung, keine Umrechnung). Die
  Anwesenheitsbusse im Protokoll zeigt die Vereinswährung statt fest «CHF».
- **CSV- und Excel-Exporte aus dem Document Studio sind standardmässig verschlüsselt.** Sie
  enthalten Personendaten und kommen als Excel-Datei mit Passwort (Office-Verschlüsselung, AES;
  Passwort im Export-Dialog, mindestens 12 Zeichen) – auch bei CSV. Excel, Numbers und LibreOffice
  öffnen sie ohne Zusatzsoftware. Wahlweise gibt es eine AES-256-ZIP-Datei, in der CSV eine
  CSV-Datei bleibt (braucht 7-Zip, Keka oder WinRAR; `encryption: "zip"`). Die Verschlüsselung
  lässt sich im Dialog bewusst abwählen
  (auditiert als `encrypted: false`, Ausnahme in SECURITY-RULES §4.4). Kalender (ICS, ohne
  Personendaten) und Text (nur Zwischenablage) bleiben unverschlüsselt. `POST /api/documents/export`
  verlangt für `csv`/`xlsx` das Feld `password` oder `encrypt: false`. Neue Abhängigkeit
  `msoffcrypto-tool` (mit `olefile`).
- **Bussenliste nur mit Finanzzugriff.** Den Baustein «Bussenliste» anlegen, seine Bussen-Einstellungen
  ändern oder ihn aus der Bibliothek in eine Vorlage einfügen geht nur mit «Kassenbuch ansehen»
  (`finances.read`), sonst 403 `fine_list_requires_finance`. Titel, Darstellung und Entfernen bleiben
  mit «Vorlagen bearbeiten» möglich.
- **Von Hand geschlossene Abgabefelder zählen als erledigt.** Der Fortschrittsbalken zeigt sie
  als eigenes Segment («4 von 5 erledigt · 1 geschlossen»). Die Aufgabe des Elements wird beim
  Schliessen ohne geprüfte Datei «abgebrochen» (keine Verspätungsbusse), mit Datei bleibt sie
  «erledigt»; eine von Hand erledigte oder abgebrochene Aufgabe bleibt unverändert. Wiederöffnen
  öffnet eine abgebrochene Aufgabe wieder. Bereits geschlossene Elemente gleicht der Abgleich-Job nach dem
  Update nach.

### Behoben

- Protokoll, Rad-Effekt bzw. Akkordeon: Beim Scrollen mit dem Mausrad sprang der Editor zurück
  und öffnete immer wieder denselben Punkt, statt zum nächsten zu wechseln (vor allem bei Punkten
  mit Bildern). Ursache: das Ende des Verankerungssprungs beendete die Pause des Mitlesens zu früh,
  bevor der neue Punkt in Position war. Jetzt zählt das Ende erst, wenn das Ziel erreicht ist.
  Geprüft mit Mausrad (einzeln, schnell, mit Schwung) und Touchpad, mit und ohne Rad-Effekt, in
  Protokollen mit 2, 6 und 22 Punkten.
- **Umlaute überall:** Sichtbare Texte mit «ae/oe/ue» statt Umlaut korrigiert, u. a. «Nächste
  Sitzung» (Editor und PDF), «nächste Sitzung» als Fälligkeit, «Verspätet», Meldungen beim
  Löschen von Listen, Abgaben und Einträgen, Fehlermeldungen der Abgaben und der Abgabebox sowie
  die Demodaten. Technisch bedingt bleibt nur der ASCII-Kommentar in exportierten Bildern (EXIF).
- Abgabebox: Bei mehrtägigen Terminen schloss das Abgabefeld schon «Tage danach» nach dem
  *ersten* Tag des Termins, die Pendenz war aber erst nach dem *letzten* Tag fällig. Beide rechnen
  jetzt ab dem letzten Tag.
- **Pendenzen-Bussen.** Nachträgliches Bearbeiten einer erledigten Pendenz verschiebt das
  Erledigungsdatum nicht mehr und löst keine falsche Busse mehr aus. Eingefrorene Bussen bleiben
  bestehen, auch beim Wiedereröffnen, Verschieben oder Löschen der Pendenz; ändern oder erlassen
  kann sie nur, wer Finanzen verwaltet (mit Audit-Eintrag). Die gebüsste Person kann ihre laufende
  Busse nicht mehr durch Verschieben, Umverteilen, Abbrechen oder Löschen loswerden. Abgabe-
  Pendenzen werden auch nach längerem Ausfall des Abgleichs korrekt bewertet.
- **Protokoll abschliessen** fragt nach und erklärt die Folgen; vorher wird alles noch Getippte
  gespeichert, der letzte Satz fehlt nicht mehr im PDF. Abgeschlossene Protokolle lassen sich nicht
  mehr umbenennen oder umdatieren, lokale Entwürfe überschreiben keine neuere fremde Fassung.
- **Termin-Formular** speichert nicht mehr bei jedem Tastendruck, sondern nach einer kurzen Pause,
  der Reihe nach und mit Statusanzeige; beim Schliessen geht nichts verloren. Per CSV importierte
  Termine und neue Zyklen ordnen Termine dem Zyklus zu, fehlende Zuordnungen werden nachgetragen.
  Der Löschdialog nennt die mitgelöschten Abgabe-Einreichungen und Dateien.
- **Datenschutz:** Bussen-Exporte im Document Studio enthalten ohne «Personenbezogene Daten aller»
  nur noch die eigenen Bussen. Pendenzen-Routen antworten bei fremden Pendenzen mit 404.
- **Finanzen:** Buchungen aus Pendenzen-Bussen sind gesperrt (Schloss mit Erklärung). Nach einem
  Abo-Downgrade bleiben die Bussen lesbar. Das Dashboard summiert offene Bussen korrekt je Währung.
- **Domains:** Eine neue eigene Domain ersetzt die laufende erst nach erfolgreicher DNS-Prüfung; ein
  Tippfehler legt die Vereinsadresse nicht mehr lahm. Prüfen und Löschen haben eigene Kontingente.
- **Mitglieder:** «E-Mail-Benachrichtigungen ohne Login» bleibt beim Speichern durch Admins
  erhalten. Der CSV-Import erkennt Duplikate über alle Mitglieder (auch per E-Mail).
- **Fotos:** «Löschen» nimmt Fotos, die nicht gelöscht werden dürfen, nicht mehr still aus Alben.
  Fehler beim Galerie-Upload landen im Fehlerprotokoll statt als Rohtext beim Benutzer.
- «Rückgängig» bei einer einkassierten Busse fragt nach, weil die Buchung gelöscht wird.
- **Systemalarme** gehen bei einem ntfy-Ausfall nicht mehr verloren und werden nachgesendet;
  fehlschlagende Systemprüfungen und Fehler der PDF-Aufträge werden gemeldet.
- **Schweizer Zeit:** «Heute» gilt in Terminen, Anliegen, Statistik, Protokollen, Finanzen und
  Document Studio nach Schweizer Datum statt UTC.
- **Statistik:** Bussenarten in der gewählten Sprache, Diagramme in der Kontowährung, «Protokolle»
  zählt nur durchgeführte und abgeschlossene; Leser mit zugewiesenen Vorlagen sehen nur deren Zahlen.
- **Verspätungsbussen bei Abgaben über die Abgabebox.** Eine Einreichung erledigte die Pendenz
  in der Datenbank ohne die Pendenzen-Busse festzuschreiben. Der Abgleich-Job friert sie jetzt für
  Abschlüsse der letzten zwei Tage nach (fehlende ältere werden bewusst nicht nachgerechnet).
- **Dateien im Virenscan erledigten die Pendenz.** Erst eine sauber geprüfte Datei erledigt sie
  (Migration `0175_submission_clean_files`); was der erneute Scan freigibt, erledigt der Scan bzw.
  der Abgleich-Job, inklusive Busse und Mail. Erledigt-Zeitpunkt ist die Einreichung.
- **«Alle Dateien (.zip)»** enthielt nur die Dateien der letzten Einreichung und nach dem
  Schliessen gar nichts; jetzt alle geprüften Dateien aller Einreichungen und der in der App
  verknüpften, ein Ordner je Abgabefeld.
- **Schliessen/Wiederöffnen** mit einer fremden oder unbekannten Element-Referenz legte erst eine
  Zeile an und endete dann mit Serverfehler; jetzt 400 ohne Änderung.
- **Schliessen während eines Uploads**: Ein laufender Upload konnte ein eben geschlossenes
  Abgabefeld wieder öffnen. Beide laufen jetzt unter einem gemeinsamen Lock je Abgabe; die
  Abgabebox prüft das Schliessen von Hand nicht mehr nur bei automatischem Schliessen.
- **Höchstzahl Dateien**: Die Abgabebox zählt in der App verknüpfte Dateien jetzt mit, wie die App.
- **Fortschritt** zählt jedes Abgabefeld nur einmal und nur, wenn es noch zur Abgabe gehört
  (nie mehr als 100 %). Die Abgaben-Liste lädt ihn in einer Anfrage
  (`GET /api/submission-assignments/summaries`) statt einer je Abgabe.
- Ein Fehler beim Nachtragen der Mails «Abgabe eingegangen» hielt den ganzen Mailversand an.
- Datumsangaben im Abgabefeld-Fenster formatiert, uneinheitliche Begriffe (Abgabefeld, Stichtag,
  Einzelabgabe) und fehlende Mehrzahlformen vereinheitlicht, Dauer-Animationen respektieren
  «Bewegung reduzieren».
- **«Nächste Sitzung» im Folgeprotokoll** verschiebt nicht mehr die eigene Sitzung: Setzt ein
  Folgeprotokoll die übernächste Sitzung, entsteht ein neuer Termin, statt dass der Termin des
  Folgeprotokolls (samt Kalender-Abo und Pendenzen «bis nächste Sitzung») wandert. Das Datum ist im
  Folgeprotokoll nicht mehr mit dem eigenen Datum vorbelegt. Ändert man den Block in einem älteren
  Protokoll, nachdem schon ein späteres derselben Vorlage existiert, bleiben die Termine unverändert
  (die Änderung gilt nur für dieses Protokoll und sein PDF); speichert ein Folgeprotokoll den Block
  ohne Datum, behalten offene Pendenzen «bis nächste Sitzung» ihr Datum.
- **Tag umbenennen** zieht Aufgabenpakete («pro Termin») und den Fälligkeits-Tag der Vorlagen mit.
- **Listen:** Die Terminauswahl lädt alle Termine statt nur die 100 neusten.
- **Zyklusjahr im Frontend** bei einem Stichtag, den es im Jahr nicht gibt (z. B. 29.02.), wie im
  Backend (letzter Tag des Monats).

## [1.2.5] - 2026-11-11

Zwei neue Bereiche: Pendenzen-Bussen als eigenes, buchbares Modul unter Finanzen und
E-Mail-Benachrichtigungen für Aufgaben (Sammelmails für neue Aufgaben und Erinnerungen). Dazu als
Hotfix: Felder aus dem Termin erscheinen wieder im PDF. Zwei neue Migrationen, keine neuen Secrets
oder Umgebungsvariablen, keine Breaking Changes.

### Update

- Von **1.2.4**: `./scripts/deploy.sh <test|prod>`. Von älteren Ständen gelten die Hinweise
  von 1.2.4 (und das Upgrade-Tor `0168_s3_only`).
- Migrationen `0169_todo_fines` und `0170_notifications` legen nur neue Tabellen und Spalten mit
  Standardwerten an (bestehende Daten werden nicht umgeschrieben) und lassen sich zurückrollen.
- Nach dem Update ist nichts automatisch aktiv: Das Modul `todo_fines` ist für bestehende
  Mandanten aus, der Mailversand bleibt aus, bis er unter `/admin/notifications` mit SMTP
  eingerichtet und eingeschaltet wird. Bis dahin vorgemerkte Benachrichtigungen verfallen nach
  7 Tagen. Erinnerungen gelten nur für Aufgaben, die genau in 3 Tagen fällig oder seit gestern
  überfällig sind; alte überfällige Aufgaben lösen beim Einschalten keine Mailflut aus.
- Der job-worker übernimmt zwei neue Hintergrundjobs (`notification_dispatch`,
  `todo_reminders`); für den SMTP-Versand muss der Server ausgehend den konfigurierten
  SMTP-Port erreichen.

### Neu: Pendenzen-Bussen (eigenes Modul `todo_fines`)

- Bussen für Pendenzen, die zu spät erledigt werden. Das Modul ist ein eigenes buchbares
  Feature (Modul Finanzen, braucht `finance`). Die Plattform-Administration schaltet es je
  Mandant im Feature-Tab ein oder aus. Bei bestehenden Mandanten ist es aus. Ausgeschaltet
  bleibt alles lesbar, es entstehen aber keine neuen Bussen.
- **Regeln** wirken per Filter automatisch: Tags, Aufgabenpakete, Verantwortliche und Rollen.
  Jede Regel hat einen Grundbetrag und einen Zusatz pro N Tage Verspätung (pro Tag, alle 2 Tage
  usw.), dazu ein Startdatum, ein Konto und eine Einstellung für mehrere Verantwortliche: jede
  Person zahlt voll, oder der Betrag wird aufgeteilt.
- **Tarife** (z. B. Lernende, Nicht-Verdiener, Vollverdiener) werden je Person eingetragen.
  Jede Regel hat pro Tarif eigene Beträge. Personen ohne Tarif zahlen nach dem Standardtarif.
- Am Todo legt die Kasse die Busse von Hand fest: automatisch, eine bestimmte Regel, ein fixer
  Betrag oder keine Busse. Passen mehrere Regeln, zeigen Todo-Popup und Bussenliste eine Warnung,
  und die Busse muss von Hand zugewiesen werden.
- Solange ein Todo offen ist, läuft die Busse und wächst. Beim Erledigen (auch automatisch über
  die Abgabebox) wird der Betrag je Person fixiert und kann einkassiert (Buchung aufs Konto) oder
  mit Begründung erlassen werden. Wird das Todo wieder geöffnet, verschwinden die offenen
  fixierten Bussen.
- Neue Seite «Pendenzen-Bussen» unter Finanzen mit den Bereichen Bussen, Regeln und Tarife.
  Ohne `reports.personal` sieht man nur die eigenen Bussen. Den Tarif je Person sieht nur, wer
  `finances.manage` hat.
- Mandanten-Export, -Import und -Klon übernehmen Tarife, Regeln und Bussen. Der
  Datenschutz-Export enthält die eigenen Bussen und den Tarif der Person, der Datenexport des
  Mandanten ein eigenes Blatt.
- Migration `0169_todo_fines`.

### Neu: E-Mail-Benachrichtigungen

- Zentraler Weg für Benachrichtigungen an Personen (`backend/app/notifications/`, Doku
  `docs/NOTIFICATIONS.md`). Zuerst nur E-Mail über SMTP. Die Konfiguration liegt unter
  `/admin/notifications` (Passwort verschlüsselt, Test-Mail, Anzeige von Warteschlange und Fehlern).
- Neue Aufgaben als Sammelmail: Aufgaben aus einem Protokoll erst beim Abschluss des Protokolls,
  Aufgaben ohne Protokoll (auch aus Aufgabenpaketen und der Abgabebox) beim Erstellen. Wer sich
  selbst eine Aufgabe gibt, bekommt keine Mail.
- Erinnerungen als tägliche Sammelmail ab 07:00: «fällig in 3 Tagen» und «seit gestern
  überfällig», je Aufgabe nur einmal.
- Im Profil (Reiter «Benachrichtigungen») schaltet jede Person beide Arten ein oder aus.
  Personen ohne Login bekommen nur Mails, wenn ein Admin das im Personen-Dialog einschaltet.
- Neue Hintergrundjobs `notification_dispatch` und `todo_reminders` (job-worker). Der
  Datenschutz-Export enthält das Versandprotokoll (90 Tage aufbewahrt).
- Migration `0170_notifications`.

### Behoben

- **PDF: Felder aus dem Termin fehlten.** In Formularblöcken «Pro Termin» kamen die mit dem
  Termin verknüpften Felder («aus Termin» im Editor, z. B. Organisatoren, Leitungsteam,
  Teilnehmende, Spezialfelder) nicht ins PDF, nur die eingetippten Zeilen. Jetzt stehen sie wie im
  Editor vor den übrigen Zeilen, mit dem Namen aus dem Block bzw. dem Alias der Spezialfelder;
  leere und ausgeblendete Felder fehlen weiterhin. Gilt für neu erzeugte PDFs.
- Fotos, «Ähnliche»: Wer direkt nach dem Laden ein weiteres Bild zum Behalten anhakte, verlor
  diese Auswahl unter Umständen wieder, und «Auswahl löschen» hätte auch dieses Bild gelöscht.
  Das beste Bild gilt jetzt auch in diesem Moment als behalten, der Haken bleibt stehen.

## [1.2.4] - 2026-11-11

Rückmeldungen aus dem Testbetrieb von 1.2.3: flüssigeres Scrollen im Protokoll mit einem neuen
Rad-Effekt, eine Ladeanimation beim Öffnen von PDFs, klickbare Links und mehrere Korrekturen am
PDF (Abstände zwischen Traktanden, entfernte Termine). Dazu Lehren aus dem Deploy von 1.2.3:
`deploy.sh` aktualisiert sich vor jedem Lauf selbst, und das Upgrade-Tor prüft die Schreibrechte
im Dateispeicher. Neu sichert ein Integritäts-Audit, dass Editor und PDF übereinstimmen (nichts
fehlt, nichts zu viel); der Editor markiert, was nicht ins PDF kommt. Die PDF-Erzeugung braucht
unabhängig von der Länge des Protokolls gleich viele Datenbankabfragen, und die CI prüft
Bundle-Grössen und Abfragezahlen. Keine neuen Migrationen, keine Breaking Changes.

### Update

- Von **1.2.3** wie gewohnt: `./scripts/update_deploy_code.sh --deploy` (der Code von 1.2.3
  aktualisiert sich noch nicht selbst). Ab 1.2.4 reicht `./scripts/deploy.sh <test|prod>`.
- Von **1.2.0 bis 1.2.2** gelten dieselben Voraussetzungen wie für 1.2.3 (abgeschlossene
  Erstmigration auf S3, siehe dort); das Upgrade-Tor `0168_s3_only` prüft das weiterhin.
- Nach dem Update sehen neu erzeugte PDFs anders aus, wo «Abstand vor Abschnitten» bisher
  ignoriert wurde (siehe «Behoben»); bereits erstellte PDFs bleiben unverändert.

### Hinzugefügt

- **hocX als App installieren (PWA), ohne App Store.** iPhone/iPad: in Safari «Teilen» →
  «Zum Home-Bildschirm»; Android und Desktop-Chrome/Edge: «App installieren». Auf iPhone, iPad
  und Android schlägt hocX die Installation selbst vor (Android mit dem Installationsdialog des
  Browsers, iOS mit kurzer Anleitung; nach «Schliessen» 30 Tage Ruhe, nie im Protokoll-Editor).
  hocX startet dann mit eigenem Icon im Vollbild, Updates kommen mit jedem Deploy. Bewusst ohne Service Worker:
  keine Protokolldaten im Gerätespeicher. In der installierten App muss man sich einmal neu
  anmelden (iOS trennt die Anmeldung von Safari).
- **Protokoll: «Nicht im PDF».** Hat ein Punkt oder Baustein Inhalt, der nicht im PDF erscheint,
  markiert der Editor das dezent; der Grund steht im Tooltip (in der Sitzungsvorlage vom Export
  ausgenommen, Sitzungsnotizen, von der PDF-Vorlage weggelassen, Bild noch im Virenscan).
  Grundlage ist dieselbe Prüfung wie beim Export (`GET /api/protocols/{id}/pdf-coverage`).
- **CI: PDF-Integrität.** Bei jeder Änderung an Editor oder PDF-Erzeugung prüft ein eigener
  Workflow, dass jede Zeile aus dem Editor im gerenderten PDF ankommt: das Markdown des
  Rich-Text-Editors wird gegen einen Korpus geprüft, den das Backend echt als PDF rendert und
  im PDF-Text wiederfinden muss. Ebenso geprüft wird, dass nichts zu viel im PDF steht: im
  Editor weggefilterte Termine, entfernte oder ausgeschlossene Inhalte; Aufgaben im PDF sind
  genau die des Editors. Editor und PDF filtern Termine über einen gemeinsamen Prüfkatalog.
- **CI: Performance-Audit (nur Erkennung).** Grössenbudget für JS und CSS je Route nach dem
  Frontend-Build (`frontend/bundle-budget.json`) und ein Abfragebudget für die wichtigsten
  Endpunkte (`backend/tests/query_budget.json`, gemessen bei 1 und 20 Einträgen). Mehr als
  erlaubt lässt die CI scheitern.

### Geändert

- **PDF-Erzeugung mit fester Zahl Datenbankabfragen.** Blöcke, Texte, Aufgaben und Bilder eines
  Protokolls und die Termine des Mandanten werden je Export gesammelt geladen statt je
  Traktandum und Block: ein Protokoll mit 20 Traktanden braucht für den Inhalt 13 statt 147
  Abfragen, die Markierung «Nicht im PDF» 44 statt 314. Das PDF selbst bleibt unverändert.
- **Protokoll: neuer Rad-Effekt.** Statt bei jedem Scroll-Bild zu rechnen, liegen die
  eingeklappten Punkte wie auf einer Walze um den aktiven Punkt und drehen beim Wechsel
  flüssig weiter (CSS-Animation auf der Grafik, Sprünge über das sanfte Scrollen des
  Browsers). Der Effekt ersetzt den bisherigen und bleibt im Profil ein- und ausschaltbar;
  er setzt die eingeklappten Punkte (Akkordeon) voraus.
- **PDF öffnen mit Ladeanimation.** Der neue Tab bleibt nicht mehr leer und weiss, sondern
  zeigt sofort «Ihr PDF wird erstellt» mit einer Presse, die das Dokument zusammensetzt und
  stempelt, bis das PDF erscheint.
- **Links im Text.** Webadressen und E-Mail-Adressen werden erkannt: im Editor als Link
  dargestellt (Strg/Cmd+Klick öffnet sie), im PDF klickbar.
- **Matrix: vergangene Termine ausgegraut.** Terminzeilen haben im Matrix-Dialog den Schalter
  «Vergangene Termine ausgegraut» (Standard an); im PDF erscheinen sie grau wie im Editor.

### Deploy

- **`deploy.sh` aktualisiert zuerst den Deploy-Code.** Vor jedem Lauf holt es den neuesten
  signierten Stand von `origin/main` (`update_deploy_code.sh`, Signatur- und Hash-Prüfung wie
  bisher) und startet sich damit neu. Beim Update auf 1.2.3 hatte ein veraltetes `deploy.sh` das
  neue Release ausgerollt. Scheitert das Update, bricht der Deploy ab und das bisherige Release
  läuft weiter; bewusst mit dem vorhandenen Code: `HOCX_SKIP_DEPLOY_CODE_UPDATE=1`.
- **`update_deploy_code.sh` nimmt den neuesten signierten Stand.** Hat der neueste Commit auf
  `origin/main` keinen eigenen Testimage-Build (z. B. ein reiner Changelog-Commit), gilt der
  neueste signierte Vorgänger statt eines Abbruchs - nie ein älterer Stand als der aktuelle.
- **Upgrade-Tor prüft die Schreibrechte vor der Rückfrage.** Muss der Dateisystem-Bestand
  bereinigt werden, prüft `deploy.sh` zuerst im laufenden `storage-worker`, ob er überall im
  Dateispeicher schreiben darf. Sonst bricht es sofort ab, nennt die betroffenen Verzeichnisse
  und den root-Befehl (`chgrp -R 5001 …`); bisher hing die Bereinigung bis zum Timeout an
  «Permission denied» (Dateien von vor 1.2.0). Läuft der `storage-worker` nicht, bricht es
  ebenfalls sofort ab.

### Behoben

- **PDF: entfernte Termine erscheinen nicht mehr.** Termine, die im Editor aus einer
  Termin-Serie entfernt wurden, standen mit ihren leeren Vorgaben weiterhin im PDF.
- **PDF: «Abstand vor Abschnitten» wirkt.** Der Wert aus dem Corporate Design kam nie im PDF an:
  Nach jedem Traktandum stand ein fester Abstand von 12 pt, der den eingestellten Abstand vor dem
  nächsten Traktandum übersteuerte. Jetzt gilt zwischen Traktanden genau der eingestellte Wert,
  vor anderen Abschnitten mit Titel (z. B. Todos) mindestens 12 pt. Dokumente mit dem
  Standardwert (8 mm) werden dadurch sichtbar luftiger.
- **Terminlisten: PDF und Editor gleich sortiert.** Bei Terminen am selben Tag sortierte das
  PDF anders als der Editor; mit «höchstens N Termine» konnten so im PDF andere Termine stehen.
  Beide sortieren jetzt nach Datum und dann gleich. Bestehende PDFs ändern sich nur, wenn
  mehrere Termine am selben Tag in einer Liste stehen.
- **Editor: getippte HTML-Entitäten.** Ein wörtlich getipptes `&amp;` oder `&lt;` wurde nach
  dem Speichern und Neuladen zu `&` bzw. `<`.

## [1.2.3] - 2026-11-10

Rückmeldungen aus dem Testbetrieb von 1.2.2 (Protokoll-Editor und PDF-Gestaltung) und **nur noch
S3**: hocX speichert Dateien ausschliesslich in einem S3-kompatiblen Objektspeicher. Zwei neue
Migrationen (`0167`, `0168`). **Breaking Changes** - vor dem Update die Voraussetzungen unten
prüfen; das Update läuft wie gewohnt über `deploy.sh`.

### Breaking Changes

- **Nur noch S3.** Der Dateisystem-Speicher bis 1.2.2 (Generation 0), die Erstmigration
  Dateisystem → lokales S3 und die Rückfallfrist der Dateisystem-Generation entfallen. Dateien
  liegen ausschliesslich in einem S3-kompatiblen Objektspeicher (lokales Garage oder externer
  Anbieter); ein Weg zurück auf das Dateisystem existiert nicht.
- **Update nur von 1.2.0 bis 1.2.2 mit abgeschlossener Erstmigration** und ohne offene Storage-Migration.
  Sonst bricht `deploy.sh` vor dem Update mit «Upgrade gesperrt» ab, das bisherige Release läuft
  weiter; die Migration `0168_s3_only` prüft dasselbe noch einmal, ohne die Datenbank zu ändern.
- **Rückfallfrist beim Deploy beenden.** Liegt der Dateisystem-Bestand noch in der Rückfallfrist,
  warnt `deploy.sh` und fragt «Rückfallfrist jetzt beenden und den Dateisystem-Bestand
  bereinigen? [j/N]» (nicht interaktiv: `HOCX_SKIP_STORAGE_FALLBACK=1`, sonst Abbruch). Danach
  bereinigt der `storage-worker` des bisherigen Releases den Bestand - nur Dateien, deren Kopie die
  Erstmigration verifiziert hat - und `deploy.sh` wartet darauf (`HOCX_STORAGE_PURGE_TIMEOUT`,
  Default 3600 s). Ist die Frist schon abgelaufen, wird ohne Rückfrage bereinigt.
- **Backups von vor der S3-Migration** lassen sich nur noch mit hocX bis 1.2.2 wiederherstellen; die
  Wiederherstellung lehnt sie mit `backup_pre_s3` ab. `BACKUP_TRUST_FILESYSTEM_REGISTRY` und das
  Restore-Ziel `--storage filesystem` der Recovery-CLI entfallen.

### Migration

- `0167_kreide_spacing`: Corporate-Design-Profile im Design «Kreide» bekommen grössere Abstände
  (Zeilenabstand 1.35 → 1.5, Absatzabstand 2.5 → 3 mm, Abstand vor Abschnitten 6.5 → 10 mm),
  je Wert nur, wenn er noch auf dem bisherigen Wert des Beispiels steht. Als neue Revision; die
  vorherige lässt sich im Corporate Design wiederherstellen, bestehende PDFs bleiben gleich.
- `0168_s3_only`: Upgrade-Tor (siehe oben). Neuinstallationen ohne Dateien stellen direkt auf das
  Profil «Lokales S3 (Garage)» aus `LOCAL_S3_*` um (Generation 1). Das bisherige
  Dateisystem-Profil bleibt als deaktivierte Historie erhalten.

### Neu

- **Schnellmenü in allen Modi.** Sitzungsnotizen, Pendenz erfassen, Anliegen und Zusammenarbeit
  stehen jetzt beim Vorbereiten, in der Sitzung und beim Überarbeiten zur Verfügung (nicht im
  abgeschlossenen Protokoll).
- **Im Protokoll erfasste Pendenzen bearbeiten:** der Text lässt sich direkt im Protokoll ändern
  (im Nachverfolgungsmodus mit altem Text durchgestrichen).
- **Matrix schreibt in die Liste zurück.** Stammen die Karten einer Matrix aus einer Liste, werden
  Änderungen in den Zeilen aus der Liste (z. B. Leiter einer Gruppe) im Listeneintrag gespeichert.
- **Bussen mit Herkunft:** der Bussen-Block im PDF zeigt in der Spalte «Protokoll» für jede
  Busse Nummer und Datum des Protokolls, aus dem sie stammt.
- **Terminlisten: Zeilen in Tag-Farbe.** Die Option (bisher «Tag-Farben») hinterlegt jede Zeile im
  PDF und im Editor hell in der Farbe ihres Tags, auch ohne Tag-Spalte. Tags selbst erscheinen in
  Terminlisten jetzt immer in ihrer Farbe.

### Geändert

- «Sitzungs-Todos» heisst in Protokollen und Vorlagen nur noch «Todos» (en «To-dos», fr «Tâches»,
  it «Attività da fare»).
- Design «Kreide» luftiger gesetzt (siehe Migration); gilt auch für neu übernommene Beispiele.
- Zugeklappte Punkte im Akkordeon zeigen nur noch die Überschrift (vorher blieben die im
  Protokoll erfassten Pendenzen und Anliegen sichtbar).
- **Neuinstallationen starten direkt auf dem lokalen S3**, ohne Erstmigration und ohne
  Wartungsfenster.
- System → Storage zeigt keine Erstmigration mehr. Das alte Dateisystem-Profil erscheint als
  «Dateisystem (bis 1.2.2, nicht mehr unterstützt)» ohne Aktionen, frühere Erstmigrationen im
  Verlauf als «Erstmigration (bis 1.2.2)». Jede Migration ist eine Live-Migration zwischen
  S3-Profilen.
- Dokumentation: neuer Abschnitt «Upgrade auf S3-only» (Technik → Dateispeicher → Migrationen),
  RUNBOOK Abschnitt 14 angepasst.
- Der `photo-analysis-worker` liest Dateien nur noch über das S3-Profil und mountet den
  Speicherpfad nicht mehr.

### Behoben

- **Scrollen im Akkordeon (ohne Rad-Effekt):** ein Mausrad-Schritt übersprang kurze, zugeklappte
  Punkte, und am Dokumentanfang sprang die Auswahl beim Hochscrollen direkt auf den ersten Punkt.
  Jetzt kommt immer der nächste Punkt dran; nach oben erscheint ein langer Punkt mit seinem Ende
  am unteren Rand. Der Rest-Schwung des Mausrads wird in beide Richtungen kurz abgefangen.
- **Teilnehmerzahl in Matrix-Karten sprang zurück,** wenn die Termine über einen Zyklus gefiltert
  waren (die Karte zeigte einen einmal geladenen Stand).
- **PDF: «Absatzabstand» wirkte nicht auf Textblöcke** (fester Abstand im Rich-Text); Aufzählungen
  bleiben kompakt.
- **PDF: «Linienstärke» wirkte nicht auf Rahmen** von Karten, Kacheln, Formularen, Pendenzen und
  Matrix (fest 0.5 pt).

## [1.2.2] - 2026-11-09

Erweiterungen aus dem Testbetrieb und ein Performance-Paket auf 1.2.1. Eine neue Migration
(`0166`), keine Breaking Changes. Das Update läuft wie gewohnt über `deploy.sh`; neu sind
Postgres-Parameter und die Komprimierung durch Traefik (siehe «Beim Update beachten»).

### Migration

- `0166_perf_job_run_indexes`: `record_job_run` sucht den letzten Lauf über den passenden Index
  statt über den ganzen Verlauf, vier überflüssige Indizes entfallen. Keine Datenänderung.

### Beim Update beachten

- **Postgres-Parameter im Release-Stack:** `random_page_cost=1.1`, `effective_io_concurrency=200`,
  `max_wal_size=2GB`, `pg_stat_statements.track=top`. Sie gelten für alle Release-Instanzen und
  gehen von SSD-Speicher aus; `deploy.sh` erstellt die Datenbank dafür neu (kurzer Neustart).
- **Komprimierung liegt jetzt bei Traefik** (`compress@file`, zstd, Brotli, gzip, nur Text-Formate);
  Next.js komprimiert nicht mehr selbst. Betrieb ohne Traefik liefert unkomprimiert aus: ein
  eigener Reverse-Proxy muss HTML, CSS, JS und JSON selbst komprimieren.
- **Abnahme auf dem Test-Host:** Skill `testhost-abnahme` (`.claude/skills/testhost-abnahme`) und
  `scripts/testhost/abnahme.sh`.

### Neu

- **Transaktionen im Protokoll erfassen:** im Block «Transaktionen» Datum, Beschreibung,
  Einnahme/Ausgabe und Betrag eintragen (mit dem Protokoll verknüpft, Saldo und Kontostand werden
  sofort nachgeführt); im Protokoll erfasste Transaktionen lassen sich dort wieder löschen.
  Benötigt «Finanzen verwalten».
- PDF: Anwesenheit in den Darstellungen «Raster» und «Chips» mit ausgeschriebenem Status statt
  Punkt.
- **Pendenzen exportieren mit Auswahl:** im Export-Dialog «Fällig bis», «Nur mit Tag» und jede
  Pendenz einzeln an- oder abwählen (gilt für PDF, CSV, Excel und Text).
- **Neuer Export-Dialog.** Links Auswahl und Aussehen, rechts eine Live-Vorschau im gewählten
  Format: PDF-Seiten, Tabelle für CSV und Excel, die Nachricht für WhatsApp. Unten Spalten, Format
  und ein einziger Knopf zum Erstellen. Bei Pendenzen zusätzlich filterbar nach Status (auch «In
  Arbeit»), **Überfällig**, nächster Sitzung, Monatsende oder Datum (wahlweise mit Pendenzen ohne
  Fälligkeit), Tag, zuständiger Person und Protokoll; jeder Filter zeigt die Anzahl.
- **Gestaltungsbeispiele für alle Dokumenttypen.** Die Designs Kreide, Signal, Fokus, Siegel
  und Atlas gibt es neben dem Protokoll jetzt auch für Einladung, Traktandenliste, Anwesenheit,
  Präsenzliste, Mitgliederliste, Pendenzen, Terminplan, Kalender, Finanzbericht, Buchungen,
  Bussen, Statistik, Liste, Formular und freies Dokument (75 Vorlagen im Katalog). Übernehmen wie
  bei den Protokoll-Beispielen, auf Wunsch mit dem CD des Designs, danach frei bearbeiten. Die
  Pendenzenliste zeigt dabei auch die Anzahl überfälliger Pendenzen.
- **Matrix-Karten aus einer Liste aktualisieren.** Ändert sich die Liste hinter einer Matrix,
  zeigt der Block einen Hinweis mit «Daten aktualisieren»: neue Einträge werden zu Karten,
  Umbenennungen und Werte werden übernommen, Karten gelöschter Einträge entfallen. Karten mit
  erfassten Werten bleiben stehen und sind als «Nicht mehr in der Liste» markiert.

### Geändert

- **Rad-Effekt beim Scrollen standardmässig aus.** Er kippte jeden Abschnitt einzeln und
  ruckelte bei grossen Protokollen beim Scrollen und Schreiben. Wer ihn ausdrücklich eingeschaltet
  hat, behält ihn (Profileinstellung). Stattdessen werden Inhalte zum oberen und unteren Rand des
  Protokollbereichs hin sanft blasser (zwei mitlaufende Verlaufs-Leisten, ohne Neuzeichnen beim
  Scrollen).
- **Performance.** Gemessen mit einem Protokoll mit 23 Traktanden, CPU 4-fach gedrosselt:
  - Tippen in einer Pendenz: rund 60 ms statt 490 ms Verzögerung pro Taste. Pendenzen werden
    verzögert gespeichert, Bearbeitungssperren und Änderungen zeichnen nicht mehr alle Traktanden
    neu.
  - Protokoll öffnen: erstes Byte nach rund 410 ms statt 1050 ms. Aufgaben und Bilder kommen
    gebündelt (`GET /api/protocols/{id}/block-todos`, `/block-images`) statt je Block, Bezüge
    werden gesammelt nachgeschlagen.
  - Jede Seite lädt nur noch das CSS ihres Bereichs (250–340 KB statt 580 KB) und nur die
    Übersetzungen ihres Bereichs; Diagramme und schwere Dialoge kommen erst bei Bedarf.
    Neue Regeln dafür: `design/DESIGN.md` Abschnitt 10, `scripts/check-css-scopes.py`.
  - API-Antworten werden komprimiert, Admin-Seiten fragen in versteckten Tabs nicht mehr ab.

### Behoben

- Export-Dialog: die Spaltenauswahl erschien nie (die Anfrage für die Spaltenliste wurde vom Server
  abgelehnt).
- **Matrix-Karten aus einer Liste** stehen immer in der Reihenfolge der Liste und springen nicht
  mehr zwischen Spalten, wenn eine Karte höher wird. Die Karten-Auswahl erkannte beim Anlegen des
  Protokolls erzeugte Karten nicht (interne statt öffentliche ID) und konnte doppelte Karten anlegen.

## [1.2.1] - 2026-11-08

Fehlerkorrekturen auf 1.2.0 und kleinere Erweiterungen aus dem Testbetrieb. Drei neue
Migrationen (`0163`–`0165`), keine Breaking Changes. Das Update läuft wie gewohnt über
`deploy.sh`; die Migrationen korrigieren dabei bestehende Daten (siehe «Datenkorrekturen beim
Update»).

### Datenkorrekturen beim Update

- `0163_attendance_fine_repair`: Anwesenheitsbussen in **nicht abgeschlossenen** Protokollen
  werden an die erfasste Anwesenheit angeglichen. Fehlende Bussen für «Verspätet» und
  «Unentschuldigt» entstehen neu, offene Bussen mit falschem Typ werden gelöscht. Abgeschlossene
  Protokolle, eingezogene und mit Begründung gelöschte Bussen bleiben unverändert. Auch von Hand
  in einem offenen Protokoll gelöschte Bussen werden dabei wieder angelegt.
- `0164_submission_todo_public_ref`: Abgabe-Pendenzen, deren Element schon geprüfte Dateien hat,
  werden erledigt. Einträge des Abgabe-Verlaufs aus dem erneuten Virenscan bekommen die richtige
  Element-Referenz.
- `0165_event_field_config`: neue Mandanten-Einstellung für die Spezialfelder der Termine.

### Neu

- **Spezialfelder der Termine umbenennen oder ausblenden.** Unter Mandant-Einstellungen →
  Allgemein bekommen «Spezial 1–3» und «Spezial Text 1–3» eigene Namen oder werden ausgeblendet
  (Werte bleiben erhalten). Gilt beim Anlegen und Bearbeiten von Terminen, in den Termin-Feldern
  im Protokoll, im Abgabe-Formular, im Vorlagen-Editor und im Word-Import.
- **Text-Export für WhatsApp.** «Text kopieren (WhatsApp)» im Export-Dialog legt die
  Pendenzenliste direkt in die Zwischenablage, nur mit WhatsApp-Formatierung (fett, kursiv,
  durchgestrichen). Für CSV, Excel und Text lassen sich die Spalten pro Export an- und abwählen.
- **Smarte Datumsvorschläge** im Fälligkeits-Menü der Pendenzen: «morgen», «Freitag nächste
  Woche», «Ende Monat», «in 3 Wochen», «24.12.» usw. erscheinen, sobald das Getippte passt.
- **Mehrere Verantwortliche bei Abgaben.** Stehen mehrere Personen im Verantwortlichen-Feld eines
  Termins (oder in einer Listenspalte mit mehreren Personen), bekommen alle gemeinsam die Pendenz.
- **Abgabe-Status farbig:** abgegeben grün, Quarantäne gelb, offen blau, noch nicht offen bzw.
  ohne Abgabe geschlossen grau, Frist verpasst oder Scanfehler rot.
- Matrix-Planung: die Teilnehmerzahl lässt sich direkt in der Termintabelle ändern.
- Neuer Hintergrund-Job «Abgabe-Pendenzen abgleichen» (alle 15 Minuten, `/admin/jobs`).

### Behoben

- **Verspätete bekamen keine Busse mehr**, nachdem im Anwesenheitsblock einmal geklickt wurde:
  die Antwort enthielt den Bussentarif nicht, der Editor hielt die Bussen bis zum Neuladen für
  ausgeschaltet.
- **Abgaben schlossen ihre Pendenz nicht mehr ab.** Der Datenbank-Trigger suchte die Pendenz mit
  der internen statt der öffentlichen ID. Die Verknüpfung Termin → Abgabe → Pendenz wird jetzt bei
  jeder Termin-Änderung (Person, Titel, Tag, Löschen, Tag umbenennen, Importe) nachgeführt.
  Weggefallene offene Pendenzen werden entfernt, von Hand ergänzte nur abgebrochen. Dateien in
  Quarantäne erledigen eine Pendenz erst nach dem Scan.
- **Neu angehakte Termine** in einem Element mit Vorlagen pro Termin bekamen leere Blöcke. Jetzt
  entstehen alle Blöcke nach denselben Regeln wie beim Anlegen des Protokolls.
- **Termin-Änderungen über das Menü der Matrix-Tabelle** gingen bei langsamer Verbindung verloren
  (jeder Tastendruck speicherte parallel). Änderungen pro Termin laufen jetzt nacheinander.
- **Personen in Matrix-Zellen** wurden gespeichert, aber nicht angezeigt.
- Formular-Tabellen zeigten «N ausgewählt» statt der Namen.
- **Kalender in Menüs:** ein Klick auf ein Datum im Kalender eines Menüs (z. B. Fälligkeit im
  Pendenzen-Dialog) schloss das Menü, bevor das Datum ankam. Gilt für alle Menüs mit Kalender,
  Auswahlliste, Uhrzeit oder Farbauswahl.
- **Sperre bei gleichzeitiger Bearbeitung:** die Prüfung auf dem Server fand die Sperre des
  Editors nie (interne statt öffentliche Block-ID); gleichzeitiges Speichern wird jetzt abgewiesen.
- Vorbelegte Termine aus der Vorlage (Formular- und Matrixzeilen) erschienen im Protokoll leer;
  verknüpfte Listeneinträge ohne Snapshot erschienen als gelöscht.
- Virenscan-Ergebnisse fehlten im Verlauf eines Abgabe-Elements.
- Der Link von Abgabe-Dateien in der Dateiübersicht führte auf eine nicht vorhandene Seite; er
  öffnet jetzt die Abgabe.
- Dokument-Studio: Pendenzen-Felder standen in der Auswahl unter «Protokoll».

## [1.2.0] - 2026-10-28

Feature-Release auf 1.1.13. Fünf Entwicklungszweige sind zusammengeführt und aufeinander
abgestimmt: die neue **Dokument-Engine mit Document Studio** (Typst statt TeX, Corporate Design,
Vorlagen, Echtheitsprüfung), ein einheitlicher **Objektspeicher** (Dateisystem oder S3) mit
Wartungsmodus, ein **Offsite-Backup mit BorgBackup** inklusive Restore, eine
**Dokumentverwaltung** mit PDF-Ansicht und Textextraktion sowie **Bild-Metadaten** mit
Vorab-Abgleich beim Upload. Dazu die Audit-Reparaturen aus `main` (Abschnitt «Betrieb») und
die Umsetzung von vier Audits: **Datenschutz** (DSG/DSGVO: Löschung, Auskunft, Fristen,
Sicherheitsprotokoll), **Sicherheit** (u. a. Row-Level-Security in PostgreSQL, verschlüsselte
Exporte), **Stabilität unter Last** (neuer `job-worker`, Überlast-Schutz nach Abo) und
**Feature-Recovery**. Neu ausserdem **Anliegen**: Punkte für kommende Sitzungen, die
automatisch im nächsten Protokoll erscheinen. Die Datenbank wechselt auf **PostgreSQL 18**
(Umzug der Daten übernimmt `deploy.sh`). **Breaking Changes** - vor dem Update die Schritte
unten lesen.

### Update von 1.1.13 auf 1.2.0

1. **Backup ziehen.** `deploy.sh` legt vor den Migrationen einen Datenbank-Dump an, die
   Dateiablage (`HOCX_STORAGE_PATH`) zusätzlich selbst sichern. Migration
   `0115_document_engine_migrate` (TeX-Vorlagen → Hausstile → Brand-Profile) ist **nicht
   umkehrbar**, mehrere weitere Migrationen verlieren beim Downgrade Daten (u. a. `0116`,
   `0118`, `0136`, `0139`, `0141`). Der Rückweg auf 1.1.13 geht nur über `restore_db.sh` mit
   diesem Dump plus dem alten Deploy-Code. Der automatische App-Rollback von `deploy.sh` startet
   zwar die alten Images, rollt aber keine Migration zurück, und das 1.1.13-Backend erreicht das
   jetzt passwortgeschützte Redis nicht. Das alte PostgreSQL-16-Volume bleibt nach dem Update
   unverändert liegen (Schritt 3): der alte Deploy-Code startet wieder darauf, also mit dem Stand
   unmittelbar vor dem Update.
2. **Dump-Verschlüsselung vorbereiten (empfohlen).** `gpg` auf dem Host installieren und den
   öffentlichen Schlüssel unter `~/.hocx-backup/dump-public.asc` ablegen (oder
   `BACKUP_DUMP_PUBLIC_KEY_PATH` setzen, RUNBOOK Abschnitt 10). Ohne Schlüssel schreibt
   `deploy.sh` den Dump unverschlüsselt mit Warnung; mit `HOCX_REQUIRE_DUMP_ENCRYPTION=true`
   bricht er ab. Pre-Deploy-Dumps werden auf 10 Stück und höchstens 30 Tage gekürzt.
3. **Platz und Wartungsfenster.** Das Backend-Image wird grösser (LibreOffice, Tesseract,
   Poppler für den `document-worker`; BorgBackup, SSH und PostgreSQL-Client für den
   `backup-worker`; TeX Live entfällt). Lokales S3 (Garage) belegt erst nach einer
   Storage-Migration nennenswert Platz. PostgreSQL (`max_connections=150`) und Redis (neu mit
   Passwort im internen Netz `cache`) werden vor den Migrationen neu gestartet; ab dann bis zum
   Ende des Deploys ist die App nicht nutzbar. Wartungsfenster einplanen.
   **PostgreSQL 16 → 18:** Ein 16er-Cluster startet unter 18 nicht. `deploy.sh` stoppt deshalb
   nach dem Pre-Deploy-Backup alle Dienste ausser Traefik und lokalem S3, überträgt Rollen und
   Datenbanken per `pg_dumpall` direkt (ohne Zwischendatei) in das neue Volume
   `<projekt>_postgres18_data` und vergleicht danach Datenbanken, Rollen und die Zeilenzahl jeder
   Tabelle (`scripts/lib/pg_upgrade.sh`). Dauer etwa wie ein Dump plus Restore; freier Platz:
   rund das Anderthalbfache der Datenbankgrösse plus 1 GB. Das alte Volume
   `<projekt>_postgres_data` wird nur gelesen. Scheitert ein Schritt, entfernt `deploy.sh` das
   neue Volume und startet die gestoppten Dienste wieder, die App läuft dann weiter auf 1.1.13.
   Den Stack bis zum Abschluss nicht von Hand mit `docker compose up` starten, sonst legt
   PostgreSQL 18 ein leeres Volume an (`deploy.sh` erkennt das und bricht ab).
   Lief nach einem Rückweg auf 1.1.x wieder PostgreSQL 16 auf dem alten Volume, erkennt ein
   erneuter 1.2.0-Deploy den veralteten 18er-Stand und bricht mit Anleitung ab.
4. **Alte Vorlagen-Dateien zurücksetzen (als root, vor dem Code-Update).** 1.1.13 hat
   TeX-Dateien unter `storage/document_templates/` und `storage/latex_templates/` im Repository
   versioniert; das Backend schreibt sie bei jedem PDF-Export neu, und zwar mit Rechten, die der
   Deploy-Benutzer nicht ändern kann. `update_deploy_code.sh` bricht dann mit «Tracked
   Worktree-Aenderungen vorhanden» ab. Liegt `HOCX_STORAGE_PATH` im Checkout (Standard
   `./storage`), deshalb im Repository-Verzeichnis:

   ```bash
   # als root
   chown -R hocx-deploy:5001 storage && chmod -R u+rwX,g+rwX,o-rwx storage \
     && find storage -type d -exec chmod g+s {} +
   # als hocx-deploy
   git restore storage && git status --short --untracked-files=no   # muss leer sein
   ```

   Zurückgesetzt wird nur erzeugter TeX-Code; hochgeladene Logos, Schriften und alle übrigen
   Dateien sind nicht versioniert und bleiben unverändert.
5. **Code und Version.** Release 1.2.0 muss auf `main` stehen und den CI-Nachweis haben
   (`update_deploy_code.sh` akzeptiert nur `main`). `HOCX_VERSION=v1.2.0` in `.env`, dann
   `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>`. `deploy.sh` ergänzt
   die neuen Secrets (`STORAGE_CREDENTIALS_KEY`, `EXPORT_ENCRYPTION_KEY`, `REDIS_PASSWORD`,
   Zugangsdaten des lokalen S3, leere Backup-Platzhalter) und stellt `HOCX_ENVIRONMENT=prod` auf
   `production` um; die ergänzte `.env` danach neu sichern. Keine neuen Pflicht-Variablen.
   Optional (siehe `.env.prod.example`): `DOCUMENT_VERIFY_BASE_URL` (Standard
   `ABGABEBOX_BASE_URL/verify`), `ABGABEBOX_DEFAULT_PRIVACY_URL`, `HOCX_SERVER_LOCATION`
   (Standard `ch`), `STORAGE_ALLOWED_LOCATIONS`, `TENANT_OFFBOARDING_GRACE_DAYS`,
   `FRIENDLY_CAPTCHA_PUZZLE_URL`/`_VERIFY_URL` (EU-Endpunkt), `GARAGE_CAPACITY`, die
   Lastparameter `DB_POOL_*`, `DB_ADMISSION_*`, `OVERLOAD_*` und die Alarmschwellen
   `SECURITY_*` (RUNBOOK Abschnitt 17). `BACKUP_ENABLED=true` erst **nach** dem ersten
   1.2.0-Deploy setzen (vorher läuft kein `backup-worker`, `deploy.sh` bricht sonst ab).
6. **Migrationen** `0113` bis `0162` laufen automatisch. Getestet von 1.1.13 mit Demodaten und
   einem Vereinsstand mit TeX-Vorlage (Logo, Fussbild, eigene Schrift, eigener Vorlagen-Code),
   Protokollen, Todos, Bussen und Alt-PDF-Exporten: keine Fachdaten gehen verloren, Logo,
   Fussbild, Schrift und Farben landen je Mandant im Brand-Profil, die Alt-Exporte in der
   Export-Historie; Schema und Datenbankrechte sind danach identisch mit einer Neuinstallation.
   Neue Dienste `storage-init`, `storage-worker`, `local-s3`, `backup-worker`,
   `document-worker` und `job-worker` startet `deploy.sh` mit `up -d`. Die Smoke-Checks prüfen
   zusätzlich `document-worker`, `storage-worker` und `job-worker`.
7. **Nach dem Deploy:**
   - Neue PDFs setzen die hochgeladene Schrift eines Vereins ein, wo 1.1.13 sie nur bei der
     Schriftwahl «Eigene Schrift» bzw. «Century Gothic» nutzte und sonst DejaVu setzte. Exporte
     sehen dadurch teilweise anders aus; die Schrift lässt sich im Brand-Profil umstellen.
   - Das alte Datenbank-Volume nach ein paar Tagen Betrieb entfernen:
     `docker volume rm <projekt>_postgres_data` (Name in der Ausgabe von `deploy.sh`). Danach
     führt der Rückweg auf 1.1.13 nur noch über den Pre-Deploy-Dump.
   - `/admin/system`: Checks «Öffentliche Prüfseite», «Dateispeicher» und
     «Dokumentverarbeitung» grün; ein Protokoll exportieren und auf `/verify` der Abgabebox
     prüfen (Ergebnis «Original»).
   - Alte TeX-Vorlagen-Dateien entfernen, **solange noch das Dateisystem aktiv ist** (vor einer
     Umstellung auf S3): `./scripts/cleanup-legacy-document-templates.sh --dry-run`, dann ohne
     `--dry-run` (RUNBOOK Abschnitt 13).
   - `document_sync` übernimmt bestehende Dateien und Protokollexporte schrittweise als
     logische Dokumente; Fortschritt: `docker compose exec backend python -m app.workers.document_admin status`
     (RUNBOOK Abschnitt 16).
   - Optional einmalig den Bild-Metadaten-Backfill:
     `docker compose exec backend python -m scripts.backfill_image_metadata`
     (`backend/UPLOAD_DUPLICATES.md`, Abschnitt 12).
8. **Später, bewusst entscheiden:** Erstmigration der Dateien in den Objektspeicher (RUNBOOK
   Abschnitt 14) und Einrichtung des Borg-Offsite-Backups mit Ablösung der Cronjobs
   `backup_db`/`backup_storage` (RUNBOOK Abschnitt 15). Bis dahin bleibt das Dateisystem aktiv und
   die bisherigen Backup-Cronjobs gelten weiter.

**Wer einen Vorabstand mit digitaler Dokumentsignatur installiert hatte:** Die Signatur entfällt
vollständig. Die Variablen `DOCUMENT_SIGNING_*` werden ignoriert und können aus `.env` entfernt
werden, ebenso das Verzeichnis `.signing/` bzw. `DOCUMENT_SIGNING_DIR` und die Datei
`.secrets/document_signing_key_password`. Bereits signiert exportierte PDFs bleiben über die
Prüfseite prüfbar, weil ihr Hash gespeichert war (Migration `0116_document_registry`).

### Gestaltung und Designer (Nachtrag vom 2026-10-28)

- **Gestaltung auf Abruf.** Mitgelieferte Vorlagen und Designs (Alpin, Kreide …) liegen in einem
  zentralen **Katalog** und landen erst im Verein, wenn jemand sie übernimmt - als genau eine
  Vorlage, die sich ihre Herkunft merkt («Aus Katalog · Alpin»). Der Katalog zeigt die Vorschau
  mit dem eigenen Erscheinungsbild.
  - «Dokumentvorlagen» zeigt nur noch eigene und übernommene Vorlagen, gruppiert in «Sitzung»
    und «Weitere Dokumente», mit Verwendung (Protokollvorlagen bzw. Exporte der letzten zwölf
    Monate), «Standard» und «Update vN», wenn die Katalog-Fassung einer übernommenen
    Systemvorlage neuer ist. Fehlt ein Dokumenttyp, nutzt der Export weiter den Katalog-Standard
    ohne Kopie; die Karte «Aus Katalog hinzufügen» nennt ihn.
  - Die bisherige Seite «Protokollgestaltung» ist darin aufgegangen; `/documents/protocols`
    leitet auf `/documents` um.
  - «Neue Vorlage»: Dokumenttyp, dann Start aus dem Katalog, als Kopie einer eigenen Vorlage oder
    leer, dazu die Wahl des Erscheinungsbilds. **Ein Design legt kein eigenes Brand-Profil und
    keine Beispielbilder mehr an**; es nutzt das Erscheinungsbild des Vereins. Übernehmen
    braucht deshalb nur noch das Recht, Vorlagen zu gestalten (nicht mehr `settings.manage`).
  - **Aufräumen**: eigene Vorlagen, die nicht Standard, keiner Protokollvorlage zugewiesen, in
    zwölf Monaten nicht exportiert und älter als 30 Tage sind, lassen sich gesammelt archivieren
    (umkehrbar).
  - «Erscheinungsbild» (bisher «Brand Studio») trennt verwendete und nicht verwendete Profile
    (gesammelt archivierbar), zeigt «Wirkt auf N Vorlagen» und die Vorschau als Protokoll,
    Einladung oder Präsenzliste.
  - «Bilder und Schriften» filtert nach verwendet/nicht verwendet, zeigt, wo eine Datei steckt,
    und führt gleiche Dateien zusammen (nur unbenutzte Kopien werden entfernt).
  - Migration `0160_template_catalog_key` (neue Spalte, keine Datenänderung).
- **Gestaltungen: wer sie verwendet, was beim Anpassen passiert.** Im Vorlagen-Editor (PDF,
  Einladung) zeigt eine Zuweisungs-Leiste die verwendete Gestaltung, die anderen Vorlagen, die
  sie auch verwenden, und drei Wege: «Andere wählen» (sofort gespeichert, inkl. Standard des
  Vereins), «Bearbeiten» (wirkt auf alle Vorlagen, die sie verwenden) und «Nur hier anpassen»
  (Kopie; der Hinweis sagt, dass Änderungen an der Ausgangsgestaltung hier nicht mehr gelten).
  «Eigene/Gemeinsame Gestaltung» entfällt, die Tabs zeigen den Namen der Gestaltung.
- Designer: Hinweis, auf wie viele Vorlagen eine Änderung wirkt, mit «Nur für … ändern». Der
  Hinweis lässt sich wegklicken und erscheint wieder, wenn sich die Verwendung ändert.
- Jede Gestaltung zeigt, welche Protokollvorlagen sie verwenden; Kopien einzelner Vorlagen
  erscheinen in der Liste ebenfalls.
- Dokument-Designer mit zwei Modi wie im Entwurf v2: «Einfach» und «Erweitert». Der bisherige
  Modus «Experte» ist in «Erweitert» aufgegangen, damit u. a. die Position frei platzierter
  Elemente (z. B. Adresse in einer freien Ebene) wieder bearbeitbar ist; für solche Elemente
  entfallen die wirkungslosen Felder «Abstand oben/unten».
- PDF: grösserer Abstand zwischen den Traktanden. «Abstand vor Abschnitten» (Corporate Design →
  Seitenaufbau) hat neu 8 statt 6 mm als Standard (Vorlage «Kompakt»: 5 statt 4 mm). Profile mit
  dem bisherigen Standardwert bekommen per Migration `0159_brand_section_gap` eine neue Revision
  mit dem neuen Wert; eigene Werte bleiben, die vorherige Revision lässt sich wiederherstellen.
- Design «Kreide» näher am Mockup «Protokoll Template v2»: Aufzählungen mit Punkten statt
  Strichen (Grundstil). Beispiel-Vorlage und -CD: Traktandentitel in Textfarbe mit grüner Nummer,
  14/10.5 pt bei 9.5 pt Grundschrift; im Seitenkopf der Vereinsname klein geschrieben und
  «Titel · Datum»; Metadaten, Kennzahlen-Beschriftungen und Adresszeile in der Zweitfarbe;
  Inhaltsverzeichnis mit normalem Zeilenabstand; neues Vorschaubild.
- Abhängigkeiten aktualisiert (Dependabot und npm/PyPI): Node 24 LTS in den Frontend-Images und
  der CI (statt 22; das vorgeschlagene Node 26 ist noch kein LTS), Next.js 16.4.3, React 19.3.1,
  TypeScript 6.0, Vitest 5, Recharts 3, Playwright 1.64.1; FastAPI 0.162, SQLAlchemy 2.1,
  Alembic 1.20, psycopg 3.3, Pydantic 2.14, Uvicorn 0.54, redis-py 8, pytest 9; Traefik 3.7.15,
  Garage 2.4.1, aktuelle Digests für ClamAV, PostgreSQL 16, Python und nginx; GitHub Actions auf
  die aktuellen Hauptversionen (Node-24-Laufzeit). PostgreSQL bleibt bewusst bei 16: der
  Sprung auf 18 braucht ein Upgrade der Datenbank (`pg_upgrade` bzw. Dump/Restore) und ein
  anderes Volume-Layout und wird separat geplant.

### Protokoll-Editor und Abgabebox (Nachtrag vom 2026-11-08)

- **Protokoll-Editor schneller bei langen Protokollen.** Tippen und Löschen renderte bei jedem
  Tastendruck alle Punkte neu, jetzt nur noch den bearbeiteten. Der Rad-Effekt kippt nur noch
  Abschnitte in Bildnähe (vorher war jeder Abschnitt eine eigene 3D-Ebene), und die Positionen
  der Abschnitte werden nicht mehr in jedem Scroll-Frame neu gemessen. Gemessen mit 54 Punkten und
  vierfach gedrosselter CPU: Tastendruck 128 → 57 ms, Scroll-Frame 62 → 35 ms im Mittel.
- Abgabebox: die Sicherheitsprüfung (Captcha) läuft nur noch einmal pro Seitenaufruf. Das
  Sitzungs-Token gilt für den ganzen Abgabe-Link statt für ein einzelnes Element; Bindung an
  IP-Adresse und Ablaufzeit bleiben.
- Abgabebox: «GPS-Daten des Bildes mitsenden» erscheint erst, wenn ein Bild ausgewählt ist.
- Anwesenheit: Wer schnell über «Verspätet» auf «Entschuldigt» weiterklickte, behielt eine offene
  Verspätungsbusse. Die beiden Änderungen liefen gleichzeitig, die zweite sah die eben angelegte
  Busse noch nicht. Änderungen derselben Person laufen jetzt nacheinander (Desktop und Mobil).

### Korrektur: Gekoppelte Listen im Protokoll (Nachtrag vom 2026-11-08)

- Personen- und Termin-Spalten einer gekoppelten Liste blieben im Protokoll leer, obwohl die
  Liste Werte hatte. Mit «Gruppieren nach» dieser Spalte landeten alle Einträge in einer Zeile
  «Ohne Wert». Der eingefrorene Listenstand im Protokoll enthielt interne IDs, die die Oberfläche
  nicht zuordnen konnte. Die API übersetzt sie jetzt beim Lesen und beim Speichern zurück, das gilt
  auch für Zeilen «Zeile aus Liste», die Änderungsverfolgung und die Rückgängig-Kopie.

### Update-Probe (Nachtrag vom 2026-11-06)

Ein vollständiges Update von 1.1.13 auf den aktuellen Stand mit `update_deploy_code.sh` und
`deploy.sh test` (Altdaten mit TeX-Vorlage, Logo, Fussbild, eigener Schrift, PDF-Exporten,
Fotos und Abgabebox-Uploads) brachte drei Korrekturen:

- **Mandanten liessen sich nicht mehr löschen**, sobald ihre Konten Einträge im Audit-Log hatten
  (praktisch immer: jede Anmeldung). `audit_log_forget_tenant` (0143) änderte die Zeilen in
  derselben Transaktion, danach scheiterte das Löschen an `audit_log_actor_user_id_fkey`. Betraf
  das Adminportal, das automatische Offboarding und auf Testumgebungen jeden Deploy (Neuaufbau
  des Demo-Mandanten). Migration `0162_audit_forget_tenant_actor` entfernt dabei auch den Verweis
  auf das Konto.
- `deploy.sh` setzt fehlende Gruppenrechte auf eigenen Dateien unter `HOCX_STORAGE_PATH` selbst
  (Git legt `storage/exports/.gitkeep` beim Code-Update mit 0644 neu an); root braucht es nur
  noch für Dateien anderer Besitzer.
- Update-Anleitung um das Zurücksetzen der in 1.1.13 versionierten Vorlagen-Dateien ergänzt
  (Schritt 4).
- Rollback-Ziel: `deploy.sh` schreibt `.releases/current.env` jetzt direkt nach bestandenen
  Smoke-Checks. Scheiterte danach ein Folgeschritt (Storage-Controller, Demo-Seed), blieb es auf
  dem alten Release stehen, ein späterer Rollback hätte das falsche Ziel genommen. Ein
  fehlgeschlagener Demo-Seed auf Testumgebungen ist nur noch eine Warnung.
- Dateirechte in der Dateiablage: Backend, Abgabebox und Foto-Worker legten Verzeichnisse und
  Dateien mit der Docker-Standard-umask (2755/0644) an. Andere Dienste der Gruppe 5001 konnten dort
  nicht schreiben, und jeder weitere `deploy.sh` verlangte root. Alle Prozesse nutzen jetzt umask
  0007 (2770/0660). Auf Hosts, die bereits einen 1.2.0-Testkandidaten betrieben haben, einmalig den
  root-Befehl ausführen, den `deploy.sh` dann nennt.
- PostgreSQL 18 (siehe Schritt 3), Backend-Image mit `pg_dump`/`pg_restore` 18, CI und
  Test-Stacks auf 18. Dazu Traefik 3.7.16 und ein aktuelles ClamAV-Image.

### Update-Werkzeuge (Nachtrag vom 2026-10-24, nach dem ersten Test-Update)

- **Deploy und Rollback brachen ab**: `deploy.sh` schreibt `HOCX_BACKEND_WORKERS` ins
  Release-Manifest, der Env-Loader lehnte den Schlüssel ab. Ein Test prüft jetzt jeden
  Manifest-Schlüssel gegen die Allowlist.
- **Lokales S3 blieb uneingerichtet**: `storage-init` las den Garage-Admin-Token nur aus der
  Umgebung, Compose übergibt ihn als Secret-Datei (`GARAGE_ADMIN_TOKEN_FILE`). Garage blieb ohne
  Schlüssel und Buckets (AccessDenied). Eine Teilkonfiguration beendet `storage-init` jetzt mit
  Fehler, und die Smoke-Checks von `deploy.sh` führen es aus - ein Fehler führt zum Rollback.
- **`.env`-Migration**: leere Platzhalter aus `.env.example` (`STORAGE_CREDENTIALS_KEY=`) werden
  ersetzt statt den Schlüssel ein zweites Mal anzuhängen.
- `deploy.sh` verweigert einen Test-Candidate, dessen Commit der Checkout nicht enthält
  (neues Image mit altem Stack) - zuerst `./scripts/update_deploy_code.sh --deploy`.
- `deploy.sh` und `update_deploy_code.sh` prüfen vor jeder Änderung, dass der Checkout dem
  Deploy-Benutzer gehört, und nennen sonst den `chown`-Befehl für root. Vorher brach das Update
  mittendrin ab.
- Optionale, nicht versionierte `docker-compose.local.yml` für host-spezifische Anpassungen
  (Vorlage `docker-compose.local.example.yml`); wird überall automatisch mitgeladen.
- `deploy.sh` richtet den Cronjob `storage_controller` selbst ein (`HOCX_MANAGE_CRON=false`
  schaltet das ab).
- `verify_release.sh` prüft die Domains per `curl` mit SNI direkt gegen Traefik, ohne DNS;
  eigene CA über `HOCX_VERIFY_CA_FILE`. Private Hosts überspringen die Checks nicht mehr.
- `infra/garage/` ist Teil des signierten Deploy-Code-Nachweises.
- **Traefik-Rechte nach Code-Updates**: Git schreibt die versionierte
  `infra/traefik/dynamic/security.yml` als Deploy-Benutzer neu, danach brach `deploy.sh` mit
  «muss für die Container-Gruppe 5001 vorbereitet werden» ab. `deploy.sh` setzt die Gruppe 5001
  jetzt selbst, ohne root, über einen kurzlebigen Container aus dem geprüften Backend-Image.
- **`infra/traefik/letsencrypt`** gehört root mit Rechten 0711 statt 0700. Git erreicht die
  versionierte `.gitkeep` wieder, Traefiks `acme.json` (0600) bleibt geschützt. `deploy.sh` und
  `provision_deploy_user.sh` setzen die Rechte selbst.
- **Demo-Mandant (Testumgebung)**: Die Abgabe-Dateien des Demo-Mandanten verschwanden nach
  jedem weiteren Deploy. Der Seed schrieb sie unter festen Schlüsseln direkt auf die Platte, der
  Purge-Job entfernte sie über die Tombstones des gelöschten Vorgänger-Mandanten. Sie laufen
  jetzt über den Objektspeicher (auch bei S3) und liegen unter einem Schlüssel je Mandant.
- **Fester TOTP-Seed auf Testhosts**: `deploy.sh` erzeugt `DEMO_TOTP_SEED` auf Testhosts einmalig
  und behält ihn. Der Demo-Seed hinterlegt ihn für alle Demo-Konten und zusätzlich als Faktor
  «Dev-Seed» für jeden Plattform-Admin. Ein Authenticator-Eintrag reicht damit für Mandant und
  Admin-Seite, auch nach jedem Neuaufbau.

### Breaking Changes

- **PostgreSQL 18** statt 16, Daten in einem neuen Volume (`postgres18_data`, gemountet unter
  `/var/lib/postgresql`). `deploy.sh` und `scripts/dev.sh` ziehen bestehende Daten automatisch
  um (Update-Schritt 3); wer den Stack anders startet, muss das vorher selbst tun.
- Der TeX-Export ist entfernt (inkl. TeX Live im Backend-Image). Dokumentvorlagen werden
  automatisch zu **Brand-Profilen** des Document Studio (Migrationen `0115` und `0118`): Farben,
  Schrift (inkl. hochgeladener Schriften), Format, Kopf-/Fuss-/Titelseiten-/TOC-Variante,
  Nummerierung, Ort, Absender, Logo und Fussbild werden übernommen, ebenso TOC-Abstand, Farbe des
  Absenders, «Metadaten anzeigen» und die Kopfzeile «Logo mit Farbbalken». **Eigener
  Vorlagen-Code (Slots) entfällt ersatzlos**; betroffene Mandanten schreibt die Migration ins Log.
- Die Element-Option `latex_template` entfällt. Das Render-Format «Raw LaTeX» wird entfernt,
  sofern es nirgends verwendet wird; die PDF-Ausgabe richtet sich nur noch nach dem Element-Typ.
- API: `/api/exports/*` und die alten `/api/document-templates/*` sind entfernt, neu sind
  `/api/documents/*`, `/api/document-templates` (Document Studio), `/api/document-brands`,
  `/api/document-assets`, `/api/document-components`, `/api/document-template-assignments`,
  `/api/document-studio/*`, `/api/document-settings` und `/api/document-verification`. Die
  Dokumentverwaltung belegt `/api/documents/{uuid}…` (Details, Dateien, Text, Neuverarbeitung).
- Protokollvorlagen verweisen nicht mehr direkt auf eine Dokumentvorlage. Welche Vorlage und
  welches Corporate Design gelten, regeln Zuweisungen pro Dokumenttyp und Protokollvorlage.
- Mandanten-Export: Archivformat 7 mit Brand-Profilen, Assets, Vorlagen samt Revisionen,
  Komponenten, Zuweisungen, Export-Historie und Dokumentenregister. Archive der Formate 2-6
  lassen sich weiter importieren (alte Vorlagen und Hausstile werden umgewandelt). Die
  Verifizierung einer Organisation durch hocX wird nie mit importiert.
- Die Abgabebox-Datenbankrolle `hocx_abgabebox` liest von `tenant` nur noch `id` und
  `storage_quota_bytes` (vorher die ganze Tabelle).
- Abgabe-Link-Tokens können nicht `verify` lauten (Route der Prüfseite).
- Protokoll-PDFs, die Version eines logischen Dokuments sind (Dateien-Tab), fallen nicht mehr
  unter `EXPORT_RETENTION_DAYS` und die Regel «nur die neueste Datei je Protokoll»; nur ersetzte
  Darstellungen (gleicher Inhalt neu exportiert) und Exporte ohne Protokollbezug werden
  freigegeben. Das Speicherkontingent wächst dadurch mit jeder inhaltlich neuen Protokollfassung.
- Aus den Audits (Details in den Abschnitten unten): Mandanten-Export ist `POST` und liefert ein
  verschlüsseltes Archiv; der PDF-Export (`POST /api/documents/render`) antwortet mit `202` und
  einer Auftrags-ID statt mit der Datei; schreibende Requests mit fremdem `Origin` werden
  abgelehnt; Zugriffe auf fremde Datensätze antworten wegen Row-Level-Security teils mit `404`
  statt `403`; das Domain-Bridge-Token steht im URL-Fragment. Entfernt:
  `PATCH /api/admin/tenants/{id}/storage-quota`,
  `POST /api/submission-assignments/{id}/sync-todos`, `GET /api/tools/word-import/quality-stats`
  und `POST/GET /api/files/analysis-jobs`.

### Neu: Anliegen für kommende Sitzungen

- Neuer Bereich **Arbeiten → Anliegen** (Seite `/agenda`). Ein Anliegen hat Titel und Text und
  gehört zu einer Protokollvorlage und einem ihrer Traktanden. Das Popup wählt die zuletzt
  verwendete Vorlage vor (gespeichert je Person). Als Termin gilt entweder *nächste Sitzung* oder
  ein Monat («ab November 2026»).
- Das Anliegen erscheint ohne eigenen Block im Vorlagen-Aufbau im nächsten Protokoll der Vorlage,
  das *geplant* oder *vorbereitet* ist und ab dem Termin datiert. Dort steht es unter seinem
  Traktandum; ohne passendes Traktandum unter «Weitere Anliegen». Im Editor lassen sich Titel und
  Text direkt ändern, das Anliegen vertagen (neuer Termin) oder löschen. Den Ersteller zeigt nur
  die Liste, nicht änderbar.
- Im Mini-Menü des Editors (Sitzung läuft) erfasst *Anliegen erfassen* ein Anliegen direkt im
  aktuellen Protokoll, standardmässig unter dem gewählten Traktandum.
- Beim Wechsel auf *durchgeführt* gehören die angezeigten Anliegen fest zum Protokoll (Liste:
  *behandelt*). Nach dem Abschluss sind sie schreibgeschützt. Im Protokoll-PDF stehen sie unter
  ihrem Traktandum.
- Mit in Mandanten-Export/-Import/-Klon und in der Datenauskunft (selbst erfasste Anliegen).
  Migration `0153_agenda_item`: Tabellen `agenda_item` und `user_agenda_template_preference`,
  beide mit RLS. Benutzerdoku: `docs-site/docs/benutzer/anliegen.md`.

### Neu: Designs für Protokolle (Nachtrag vom 2026-10-25, ergänzt 2026-10-27)

- Sechs fertig gestaltete Designs: **Alpin**, **Kreide**, **Signal**, **Fokus**, **Siegel** und
  **Atlas**. Jedes gestaltet das ganze Dokument einheitlich: Titelseite (Farbband, Kennzahlen,
  Inhaltsverzeichnis oder Traktandenliste, Verteiler, Fussbild), Kopf- und Fusszeilen,
  Überschriften, Tabellen und die Darstellung **aller** Elemente.
- Gewählt wird das Design beim Anlegen über **Neue Vorlage** bzw. den Katalog. Die Vorlage
  erscheint mit den Farben, dem Logo und den Angaben des Vereins (seit «Gestaltung auf Abruf»
  ohne eigenes Brand-Profil, siehe oben). Der frühere Dialog **Beispiele** entfällt.
- Im Brand Studio sind die sechs Designs die Grundstile. Die bisherigen Grundstile
  «Abgerundet», «Kräftig» und «Schlicht» bleiben für Profile erhalten, die sie nutzen, stehen
  aber nicht mehr zur Wahl.
- Neue Darstellungen für Text, feste Texte und Anzeigen (Hinweis-Kasten, Akzentlinie),
  Aufzählungen (Nummern, Striche, Kästchen), Bilder (Rahmen, Karte), Diagramme (Rahmen) und Ein-
  und Austritte (nebeneinander). Damit hat jeder Baustein eines Protokolls eine Darstellung.
- **Bausteine einzeln gestalten:** In der PDF-Gestaltung einer Sitzungsvorlage listet der
  Designer unter «Protokollinhalt» deren Traktanden und Bausteine. Ein Baustein übernimmt die
  Darstellung des Dokuments und lässt sich je Elementart abweichend darstellen. Die Einstellung
  gehört zur Gestaltung (Entwurf, Vorschau, Veröffentlichen). Die Darstellungs-Auswahl im
  Sitzungsvorlagen-Editor entfällt; dort führt ein Link in die PDF-Gestaltung.

### Geändert: Vorlagen-Editor einer Protokollvorlage (Nachtrag vom 2026-10-27)

- Zwei Spalten statt drei: links die Traktanden mit ihren Bausteinen, Verantwortlichen als
  Avatare und Pfeilen zum Umsortieren, darunter «+ Neues Traktandum» und «Aus «Meine
  Bausteine» einfügen»; rechts ein Panel mit «Meine Bausteine» (inkl. Verwendungen), dem
  gewählten Traktandum (Titel, Einladung, Verantwortliche, Bausteine, Wiederverwenden) oder
  dem gewählten Baustein (Inhalt bearbeiten, «Wo und wie» als Schalter, Darstellung im PDF).
- Kopf mit Nummer-Muster, Teilnehmenden-Zähler und Bussentarif («eigener»/«Mandant»); die
  Tabs PDF und Einladung zeigen, ob die Gestaltung gemeinsam oder eigen ist.

### Neu: Funktionsvergleich auf der Landing Page (Nachtrag vom 2026-10-27)

- Unter den Preiskarten zeigt «Alle Funktionen im Vergleich» alle buchbaren Abos als Spalten:
  Preis pro Monat und Jahr, Benutzer, Speicher und jedes verkäufliche Feature, nach
  Produktmodul gruppiert (✓ enthalten, «zubuchbar» mit Monatspreis oder –).
- Die Daten kommen bei jedem Aufruf aus der Datenbank (`GET /api/public/plan-comparison`,
  öffentlich, ohne interne Felder): Änderungen an Abos, Preisen und Features im Adminportal
  sind sofort sichtbar. Preiskarten und Tabelle nutzen denselben Abruf.
- `features_generated.py` enthält jetzt die Produktmodule (`MODULES`) in fester Reihenfolge.

### Neu: Modus «Einfach» im Dokument-Designer (Nachtrag vom 2026-10-27)

- Der Designer startet im Modus **Einfach**: drei Schritte (Aussehen, Inhalt, Seite), die
  PDF-Vorschau ist die Arbeitsfläche. Ein Klick in die Vorschau öffnet den passenden Baustein,
  bei Protokollen auch einzelne Bausteine eines Traktandums mit ihrer Darstellung.
- **Aussehen:** Stilkarten mit den sechs Designs, Logo, Hauptfarbe, Schrift - nur für diese
  Vorlage (neue Felder in `BrandOverrides`: `appearance_base`, Kopf-/Fusszeilen-Schalter,
  Fusszeilentext).
- **Inhalt:** Bausteine mit Ein/Aus, Reihenfolge und 1–3 Einstellungen in Alltagssprache
  (Beschreibung in `backend/app/documents/simple.py`), fertige Bedingungen statt Regel-Editor,
  «+ Baustein hinzufügen» mit acht häufigen Bausteinen; frei gestaltete Bereiche bleiben als
  «Eigener Bereich» erhalten.
- **Seite:** Titelseite, Kopf- und Fusszeile, Hoch-/Querformat.
- Werkzeugleiste reduziert (Name, Status, Speicherstand, Rückgängig, «Erweitert öffnen»,
  Veröffentlichen). Wer kein Corporate Design verwaltet, startet immer im Einfach-Modus.
- Vorschau: `node_boxes` (Positionen der Knoten per Typst-Query), Server-Cache gerenderter
  Vorschauen, kürzere Entprellung im Einfach-Modus. Die Seitenvorlagen der Designs folgen jetzt
  den Kopf-/Fusszeilen-Schaltern.

### Neu: Dokument-Engine und Document Studio

- **Document Studio** (Navigation «Dokument-Studio», eigenes Icon zur Unterscheidung von «Dateien»):
  - **Vorlagen:** Bibliothek mit 26 mitgelieferten Vorlagen für alle 16 Dokumenttypen
    (Protokoll in fünf Varianten), eigene Vorlagen und angepasste Kopien, Entwurf und
    Veröffentlichung, Versionen vergleichen und wiederherstellen, Standardvorlagen pro
    Dokumenttyp und Protokollvorlage.
  - **Visual Designer:** Elemente per Drag-and-drop, Struktur, Datenfelder aus hocX mit Format
    und Ersatztext, Bedingungen und Wiederholen ohne Code, Seitenvorlagen, Titelseite,
    Wasserzeichen, Inhaltsverzeichnis, drei Modi (Einfach, Erweitert, Experte), Undo/Redo,
    Autosave mit Konflikterkennung, verbindliche PDF-Vorschau mit Beispiel- oder echten Daten.
  - **Corporate Design (Brand Studio):** mehrere Profile mit Farben, Schriften, Logos,
    Seitenaufbau, Angaben zur Organisation und Prüfvermerk, Live-Vorschau, Versionen.
  - **Bilder und Schriften**, **wiederverwendbare Komponenten**, **Export-Verlauf**.
- Ein Export-Dialog für alle Dokumente (Protokolle, Todos, Termine, Listen, Statistik): Vorlage
  wählen, Vorschau mit echten Daten, Optionen, PDF oder Zusatzformat (CSV, XLSX, ICS, Markdown).
- Fachkomponenten u. a. Monatskalender, Agenda, Präsenzliste zum Unterschreiben,
  Mitgliederliste, Kennzahlen-Kacheln, Diagramme als Vektorgrafik, QR-Code, Unterschriftsfelder.
- Datenfelder werden beim Export mit den Rechten der exportierenden Person gefüllt (z. B.
  Finanzdaten nur mit Finanz-Feature, Listen und Mitgliederdaten nur für Schreibende).
- Dokumentsprache pro Verein, pro Export änderbar; alle festen PDF-Texte in allen Sprachen.
- PDFs als PDF/A-2b; Metadaten (Dokument-ID, Typ, Version, Inhalts-Hash, Prüf-URL, Mandant nur
  bei freigegebener Anzeige) im XMP.
- **Dokumentenregister und Echtheitsprüfung:** Jedes PDF wird mit seinem SHA-256 registriert und
  trägt (je nach Corporate Design) Prüf-URL, Kurz-ID und QR-Code. Die öffentliche Prüfseite
  `/verify` der Abgabebox zeigt ohne Konto, ob eine Datei unverändert aus hocX stammt, mit
  Status, Version, Hinweis auf eine neuere Version, einem beim Export überschriebenen Titel und
  importierten, nicht verifizierten Einträgen. Die Datei verlässt dabei nie den Browser.
- **Mandanten-Einstellungen → Echtheitsprüfung:** Name und Logo auf der Prüfseite anzeigen (Standard aus), auf
  neuere Versionen hinweisen (Standard an), Verifizierung durch hocX beantragen, Vorschau.
- **Adminportal → Verifizierungen:** Anträge bestätigen oder ablehnen, Verifizierung entziehen;
  eine Namensänderung hebt sie automatisch auf. Bestätigte Organisationen erhalten auf der
  Prüfseite das Abzeichen «Verifizierte Organisation».
- Version steigt nur bei geändertem Inhalt (Inhalts-Hash). Eine andere Vorlage, ein anderes
  Corporate Design oder eine andere Sprache erzeugt keine neue Version (Design-Hash separat); die
  erste Endfassung ist immer v1.0. Jeder Export wird mit Vorlagen- und Brand-Revision protokolliert.
- Entwürfe tragen immer ein Wasserzeichen, ausser Schreibende schalten es ab.
- Render-Warteschlange begrenzt (HTTP 503 statt Stau), abgebrochene Vorschauen beenden das
  Warten, Vorschau und Thumbnails rastern nur die benötigten Seiten.
- Systemcheck «Öffentliche Prüfseite» inkl. ntfy.
- CI: visuelle Regressionstests (Golden-Bilder), Galerie-PDF als Artefakt, Katalogprüfung inkl.
  aller Studio-Texte.

### Neu: Eigene Prüf-Domain je Mandant

- Neues Feature **«Eigene Prüf-Domain»** (`verify_domain`), im Adminportal unabhängig von
  «Eigene Domain» Plänen oder einzelnen Mandanten zuzuordnen (keinem Plan vorbelegt). Mandanten
  richten unter Domains eine Domain mit dem Zweck **Prüfseite** ein (z. B. `verify.verein.ch`, DNS
  wie bei den anderen Domains).
- Die Prüfseite unter dieser Domain zeigt Logo und Name des Vereins; seine Dokumente erhalten die
  Stufe «Prüf-Domain verifiziert», schwächer als «Verifizierte Organisation».
- Neue PDFs verweisen in Prüfvermerk, QR-Code und XMP auf die Prüf-Domain. Die zentrale Prüfseite
  leitet Dokumente solcher Vereine automatisch weiter (mit «Hier bleiben»), ohne dass die Datei
  erneut ausgewählt werden muss; fremde Dokumente gehen von einer Vereinsseite weiter zur
  richtigen Prüf-Domain bzw. zu hocX. Voraussetzung: Name und Logo sind freigegeben.
- Migration `0126_verify_domain`; neuer Endpoint `GET /api/public/verify/site` (Abgabebox).
  Optional `DOCUMENT_VERIFY_BASE_URL` jetzt auch für `abgabebox-backend`.

### Neu: Cashflow im Adminportal

- Adminportal **Mandanten → Cashflow** mit drei Bereichen. **Kosten:** fixe Ausgaben mit
  Abo-Datum (monatlich, jährlich oder einmalig, optional mit Enddatum) und prozentuale Ausgaben
  wie Zahlungsgebühren, die von jeder bezahlten Forderung abgehen. Jede Ausgabe ist **aktiv**
  (wird verrechnet) oder **geplant** (nur in der Rechnung «inkl. geplanter Kosten»).
- **Forderungen:** was jeder Mandant je Abrechnungsperiode schuldet, ohne echte Rechnung.
  Sie entstehen automatisch ab dem neuen Feld **Abo-Start** (Tab «Plan & Abo», leer =
  Erstellungsdatum). Der Betrag (Plan + Zusatzmodule − Rabatt + Speicherpakete) wird beim
  Entstehen festgehalten und lässt sich bei offenen Forderungen neu berechnen. Status **offen**,
  **bezahlt** (mit Zahlungsdatum) oder **erlassen**; nur bezahlte zählen als Einnahme.
- **Überfällig:** offene Forderungen, deren Zahlungsfrist (30 Tage ab Periodenbeginn) abgelaufen
  ist; eigener Filter und Hinweis in Liste und Übersicht.
- **Mandanten sehen ihre Forderungen** unter Mandanten-Einstellungen → Abo & Nutzung (nur
  Mandanten-Admins, auch mobil): Periode, Betrag, Fälligkeit, Status bezahlt, offen, überfällig
  oder erlassen, Zahlungsdatum. Interne Notizen des Betreibers bleiben verborgen. Neuer Endpoint
  `GET /api/tenants/{id}/charges`.
- **Übersicht:** Einnahmen, Ausgaben und Ergebnis des Jahres, Bilanz seit Beginn (real und mit
  geplanten Kosten), Monatsrechnung nach aktuellem Stand, Verlauf je Monat mit Prognose.
- Migration `0127_cashflow` (Tabellen `cashflow_cost`, `tenant_charge`, Spalten
  `tenant.billing_start_date`/`billing_charged_until`). Beim ersten Öffnen entstehen für alle
  Mandanten mit Preis die Forderungen seit Erstellung zum heutigen Preis: falls das nicht stimmt,
  den Abo-Start setzen (offene Forderungen werden neu erzeugt) oder alte Forderungen erlassen.

### Neu: Notizen und Dateien an Todos

- Im Todo-Popup der Todo-Liste gibt es ein Feld **Notizen** mit demselben Markdown-Editor wie im
  Protokoll (fett, kursiv, Listen) und den Bereich **Dateien**: bereits hochgeladene Dateien
  (Dateien- und Fotos-Seite) lassen sich per Suche verknüpfen, öffnen und wieder entfernen.
  Gespeichert wird mit «Speichern».
- Notizen und Dateien erscheinen bewusst nur im Popup, nicht in Liste, Übersicht, Protokoll oder
  Exporten. Wird eine Datei gelöscht, verschwindet nur ihre Verknüpfung.
- Migration `0128_todo_notes_files` (Spalte `protocol_todo.notes`, Tabelle `protocol_todo_file`);
  Endpoints `GET`/`PUT /api/protocol-todos/{id}/details`. Mandanten-Export, -Import und -Klon
  übernehmen beides.

### Neu: Objektspeicher (S3), Live-Migration und Wartungssystem

- Alle persistenten Dateien (Uploads, Abgabebox inkl. Quarantäne, Document-Studio-Assets,
  erzeugte PDFs, Dateien logischer Dokumente, Mandantenlogos, Klon-/Import-Dateien) laufen über
  eine einheitliche Objektspeicher-Abstraktion (Dateisystem oder S3: AWS, Hetzner, Garage,
  S3-kompatibel).
- Lokales S3 (Garage v2.3.0) wird beim Deployment automatisch bereitgestellt; ein Host-Controller
  stoppt es nur, wenn es nachweislich nicht mehr gebraucht wird, und löscht nie Daten.
- Adminportal **System → Storage**: verschlüsselte Speicherprofile, Verbindungstest,
  Erstmigration (in voller Wartung) und Live-Migrationen mit Änderungsjournal, Prüfung,
  Schreib-Fence und atomarem Cutover in neue Speichergenerationen; Fortschritt, Raten, Restzeit,
  Heartbeat, Verlauf, Prüfbericht, Bereinigung alter Generationen.
- Adminportal **System → Wartung**: Wartungsfenster planen/starten/beenden; Freigabe nur bei
  erfüllten Bedingungen. Serverseitige Sperre (503 + Retry-After, WebSocket 1013) für Backend
  und Abgabebox, Wartungshinweis auf der Anmeldeseite, konservative Dauerabschätzung.
- Gelöschte Dateien werden erst nach dem Commit physisch entfernt (Tombstone + Job
  `storage_purge`): scheitert eine Löschung in der Datenbank, bleibt die Datei erhalten.
- Die Adresse eines S3-Endpunkts wird bei jeder Verbindung neu aufgelöst und geprüft
  (Schutz vor DNS-Rebinding auf interne Ziele).
- Neue Jobs: `storage_migration_worker`, `maintenance_supervisor`, `storage_journal_cleanup`,
  `storage_purge`, `storage_controller`, `backup_storage`; neue Systemprüfungen
  `object_storage`, `storage_migration`.

### Neu: Offsite-Backup mit BorgBackup

- Dienst `backup-worker` (einziger Dienst mit Borg-Schlüssel und -Passphrase): verschlüsselte,
  deduplizierte Backups von Datenbank und allen Objekten auf eine Hetzner Storage Box
  (append-only), inkrementelle Objektsicherung, Retention, Integritätsprüfung und monatlicher
  Restore-Test.
- Konsistente Sicherung im laufenden Betrieb: Während eines Backups sichert jeder Schreiber und
  der Purge-Job den bisherigen Inhalt eines Objekts vor dem Überschreiben bzw. Löschen
  (Copy-on-Write-Hold).
- Adminportal **System → Backups**: Status, Einstellungen, Sicherungspunkte, Wiederherstellung
  eines Mandanten **als Kopie** oder **vollständig** (Rettungspunkt, isolierte Datenbank, neue
  Speichergeneration, Tausch mit automatischem Rücktausch), jede Wiederherstellung mit frischer
  TOTP-Bestätigung; Recovery-CLI für den Notfall ohne laufende App.
- `deploy.sh` legt vor den Migrationen ein geschütztes Backup an, sobald Borg eingerichtet ist
  (`HOCX_PRE_DEPLOY_BACKUP`, `..._ALLOW_PARTIAL`, `..._TIMEOUT`).
- Neue Systemprüfungen `backup`, `backup_repository`, `backup_verification` inkl. ntfy.

### Neu: Dokumentverwaltung mit PDF-Ansicht und Textextraktion

- Hochgeladene Dokumente (Dateien-Tab, Word-/PDF-Import, Abgabebox) sind logische Dokumente:
  genau ein Eintrag im Dateien-Tab, bevorzugt als PDF angezeigt. Originaldatei, extrahierter
  Text und ältere Versionen stehen in den Dokumentdetails.
- Automatische PDF-Konvertierung (LibreOffice, isoliert) und formatspezifische Textextraktion
  (PDF, DOCX, DOC, ODT, RTF, TXT, Markdown, CSV, XLSX; OCR für gescannte PDFs) im neuen Dienst
  `document-worker`, mit persistenten Aufträgen, Wiederholungen und Statusanzeige. Der
  Dateien-Tab zeigt laufende Verarbeitung unter dem Dateinamen samt Stufe («Wird verarbeitet ·
  Virenprüfung / PDF-Ansicht / Texterkennung», `DocumentSummary.processing_stage`); Filter und
  Tabelle in einer Karte, Download und Teilen als Symbol-Buttons.
- Einheitliches, versioniertes Inhaltsformat (`hocx.document-content` v1) als Grundlage für das
  spätere Zusammenführen mehrerer Dokumente.
- **Protokollexporte der Dokument-Engine** bilden je Protokoll und Dokumenttyp ein Dokument mit
  Versionshistorie (neue Version nur bei neuem Inhalt); der Dateien-Tab zeigt die aktuelle
  Version (Filter «Protokollexporte»).
- Bestehende Dateien und Exporte werden automatisch übernommen (`document_sync`, wiederholbar).
- Neue Jobs `document_sync`, `document_worker`; neue Systemprüfung `document_queue`
  (gestaute oder endgültig gescheiterte Aufträge, inkl. ntfy).

### Neu: Bild-Metadaten und Vorab-Abgleich beim Upload

- Bild-Upload prüft Bilder vorab im Browser (Web Worker): SHA-256, Aufnahmedatum,
  Zeitzone, GPS, Kamera, Abmessungen, Ausrichtung – für JPEG, PNG, WebP, TIFF und HEIC/HEIF.
  Bereits vorhandene Bilder werden nicht erneut übertragen (`POST /api/files/upload-precheck`);
  fehlende Metadaten vorhandener Bilder werden dabei ohne Upload ergänzt. Auch Dokumente und
  Protokollbilder nutzen den Vorab-Abgleich (nur Hash).
- Drei getrennte Datumsarten: echtes Aufnahmedatum, neues **geschätztes Aufnahmedatum**
  (reines Kalenderdatum) und Uploaddatum. Galerie-Sortierung, -Gruppierung und Bilddetails
  folgen zentral dieser Reihenfolge; geschätzte Daten und der Uploaddatum-Fallback sind in den
  Datumsüberschriften mit einer beschrifteten Pille gekennzeichnet («Geschätztes Datum»,
  «Uploaddatum», bei gemischten Tagen mit Anteil).
- Upload-Popup: Hinweis und optionales Schätzdatum für Bilder ohne Aufnahmedatum, Ordner per
  Drag & Drop oder „Ordner auswählen“, automatische Aufteilung grosser Auswahlen in Aufträge zu
  höchstens 50 Dateien, Abbrechen während der Übertragung.
- Upload-Ergebnis je Datei: Hochgeladen, Übersprungen, Übersprungen · Metadaten ergänzt,
  Fehlgeschlagen – mit Zusammenfassung und Detailliste; Upload-Fehler übersetzt (Fehlercodes).
- Bilddetails: Aufnahmedatum als eigener Kasten oben (Herkunft «aus EXIF», geschätzt mit «Ändern»
  oder unbekannt), übrige Angaben in festem Raster. Echtes Aufnahmedatum (in Kamerazeit, mit Offset), geschätztes Datum
  (bearbeiten/entfernen, `PATCH /api/stored-files/{id}/capture-date`; nur bei Bildern ohne
  echtes Aufnahmedatum), Uploaddatum und Standort getrennt.
- GPS-Daten werden gespeichert (Breite, Länge, Höhe, Blickrichtung, Genauigkeit, Herkunft).
  **Standort je Album-Freigabe schaltbar:** Freigaben an Partner-Mandanten teilen ihn
  standardmässig, Freigabe-Links nicht; ohne Freigabe entfernen Downloads, Vorschau und
  Live-Photo-Clips den Standort.
- Downloads, Mehrfachdownload und Freigabe-Links schreiben ein geschätztes Datum in EXIF/XMP
  einer temporären Kopie, wenn kein echtes Aufnahmedatum existiert; Originale bleiben
  unverändert.
- Abgabebox und Protokollbilder speichern Aufnahmedatum, GPS und Kamera beim Upload.
- Gezielter Metadaten-Backfill für ältere Bilder (fortsetzbar, wiederholbar, mit Auswertung).
- Ein nur geschätztes Datum führt nie zu einer automatischen Termin-Zuordnung; Aufnahmezeiten
  werden in der Detailansicht nicht mehr um die App-Zeitzone verschoben.

### Datenschutz (Datenschutz-Audit vom 2026-10-21, Paket 1)

- **Statistik:** Bussen und Anwesenheit je Person sehen nur noch Schreibende, Kassier und Admins.
  Leser sehen dort ihre eigenen Werte, auch in PDF-Diagrammen. Mandanten-Admins können die
  Ranglisten unter Mandanten-Einstellungen → Datenschutz für alle freigeben (Migration `0138`,
  standardmässig aus). Finanzzahlen in der Statistik nur noch mit gebuchtem Modul Finanzen.
- **Fehlerprotokoll:** keine Werte aus SQL-Parametern oder Postgres-Details mehr
  (`hide_parameters`, Redaktion von E-Mail-Adressen). Der Auslöser wird als Konto-ID gespeichert
  und beim Anzeigen aufgelöst; nach dem Löschen eines Kontos bleibt keine Adresse zurück
  (Migration `0139`, leert bestehende Adressen). Fehler werden dem Mandanten des Kontos zugeordnet.
- **Kalender-Abos** übertragen standardmässig nur Titel und Datum (Migration `0140`, bestehende
  Abos unverändert).
- **Offline-Entwürfe** im Browser gehören dem angemeldeten Konto und werden beim Abmelden
  gelöscht (Rückfrage bei ungesendeten Änderungen).
- **Freigabelinks:** gelöschte Fotos verschwinden aus Dateilinks; ein Dateilink liefert nur Dateien
  seines Mandanten.
- **Fristen** für Upload- und Analyse-Jobs (30 Tage), Abgabebox-Uploadverlauf (90 Tage),
  Betriebsereignisse (2 Jahre), entschiedene Verifizierungsanträge und Word-Import-Lernsignale
  (1 Jahr) sowie widerrufene/abgelaufene Freigabelinks (90 Tage); Job `log_cleanup`.
  Die Prüfkopie zusammengeführter Bussen aus Migration 0116 wird entfernt (Migration `0141`).
- **Dumps:** Pre-Deploy-, Cron- und Restore-Sicherungen werden mit einem öffentlichen GPG-Schlüssel
  verschlüsselt (`BACKUP_DUMP_PUBLIC_KEY_PATH`, RUNBOOK Abschnitt 10), Pre-Deploy-Dumps nach
  30 Tagen entfernt. Unverschlüsselte Dumps gehen nur auf ein rclone-crypt-Remote, alte
  Offsite-Kopien werden gelöscht.
- Backends schreiben kein Access-Log mehr (Pfade enthielten Link-Tokens).

### Datenschutz (Paket 2: vollständige Dateilöschung)

- **Protokoll löschen:** ein Dialog zeigt die Bilder des Protokolls; standardmässig werden sie
  mitgelöscht, abgewählte wandern mit Tag «Protokoll …» in die Galerie. Bilder, die noch ein anderes
  Protokoll verwendet, bleiben. Erzeugte PDFs verschwinden mit. Vorher blieben alle Bilder liegen.
- **Abgabe löschen:** gleicher Dialog für eingereichte Dateien und Galeriefotos der Abgabe;
  behaltene Einreichungen werden aus dem Abgabebox-Speicher in die Galerie übernommen.
- **Einzelne Einreichungen** lassen sich im Abgabe-Detail löschen (z. B. auf Wunsch der
  einreichenden Person), samt Vorschau, Dokumenten, Album- und Linkeinträgen.
- Eine gemeinsame Löschfunktion räumt bei jeder Dateilöschung Objekt, Vorschaubild, Dokumente,
  Album- und Freigabelink-Einträge ab. `/admin/system` meldet Dateien, die zu nichts mehr gehören.

### Datenschutz (Paket 3: Sicherheitsprotokoll)

- **Audit-Log:** fehlgeschlagene Anmeldungen (App, MFA, Plattform-Admin), Plattform-Logins,
  hinzugefügte MFA-Faktoren und Einblicke des Plattform-Supports in Mandantendaten werden
  protokolliert. Statt IP-Adressen steht ein gekürzter, gehashter Netz-Fingerabdruck (`ip_hash`),
  dazu `outcome` (Migration `0143`). Die App-Rolle darf das Protokoll nicht mehr ändern oder löschen;
  Aufbewahrung (mindestens 30 Tage) und das Entfernen von E-Mail-Adressen gelöschter Personen bzw.
  Mandanten laufen über eigene DB-Funktionen.
- **Verlauf für Mandanten-Admins** unter Mandanten-Einstellungen → Verlauf (nur eigener Mandant,
  Plattform-Zugriffe als «Plattform-Support»), **Plattform-Ansicht** unter `/admin/audit` (Owner).
- **Sicherheitsalarme:** neuer Check `security` in `/admin/system` und ntfy (viele fehlgeschlagene
  Logins, auffällig viele Exporte, Restores, Admin-Änderungen; Schwellen per `SECURITY_*`, RUNBOOK).
- Mandanten löschen liefert einen Bericht (Personen, Dateien, Fehler beim Objektlöschen).

### Datenschutz (Paket 4: Löschjournal)

- Endgültige Löschungen (Mandant, Person, Protokoll, Termin, Abgabe, Einreichung, Datei) landen im
  Löschjournal (Migration `0144`, nur Einfügen für die App-Rolle, Aufbewahrung ≥ 400 Tage). Ein
  Voll-Restore und eine Mandanten-Kopie wenden sie vor dem Umschalten erneut an, damit gelöschte
  Daten nicht aus dem Backup zurückkehren. Abschalten nur beim einzelnen Restore mit Begründung.
- **Behoben:** Termin oder Listeneintrag löschen entfernt jetzt auch die zugehörigen
  Abgabebox-Einreichungen samt Dateien (blieben vorher verwaist liegen).

### Datenschutz (Paket 5: Datenauskunft)

- **Datenauskunft je Person** (Personen → Menü → Datenauskunft, nur Admin) und **«Meine Daten»** im
  Profil: passwortgeschützte ZIP-Datei (AES-256) mit `Auskunft.xlsx` (ein Blatt je Bereich),
  `daten.json` und Lesehinweis. Enthält nur die eigenen Zeilen (Anwesenheit, Bussen, Aufgaben,
  Termine, Dateien, Sicherheitsereignisse, Erwähnungen in Protokolltexten), keine Zugangsdaten.
  Abruf wird protokolliert, Selbstauskunft max. 3× pro Stunde. Öffnen mit 7-Zip, Keka oder WinRAR
  (der macOS-Finder kann AES-ZIP nicht öffnen). Neue Abhängigkeit `pyzipper`.

### Datenschutz (Paket 6: Vereinsexport)

- **Vereinsexport** unter Mandanten-Einstellungen → Datenschutz (Mandanten-Admin, Anmeldung mit
  Zwei-Faktor-Bestätigung): AES-ZIP für die Weiterarbeit mit `Mitglieder.xlsx`, `Termine.xlsx`,
  `Anwesenheit.xlsx` (Person × Sitzung), `Bussen.xlsx`, `Finanzen.xlsx` (Blatt je Konto),
  `Aufgaben.xlsx`, `Listen/`, den PDFs abgeschlossener Protokolle und auf Wunsch `Fotos/`
  (nach Album bzw. Termin), `Abgaben/` und `Dokumente/` als Originaldateien. Namen statt IDs,
  Datum TT.MM.JJJJ, keine Zugangsdaten. Gebaut vom neuen Job `tenant_data_export` (Migration
  `0145`, RLS), danach 7 Tage abrufbar. Abgeschlossene Protokolle ohne gespeichertes PDF werden im
  Lesehinweis aufgeführt (nicht automatisch erzeugt).
- **Plattform-Export ohne Zugangsdaten als Standard:** Passwort-Hashes, MFA-Secrets und Link-/Abo-
  Tokens nur noch mit der neuen Option «Zugangsdaten mitexportieren» (`include_credentials`). Ohne
  sie erhalten importierte Konten ein zufälliges Passwort und Links neue URLs. Die Mandanten-Kopie
  aus dem Backup nimmt sie weiterhin mit.
- Datenauskunft: Passwort-Mindestlänge auch im API-Schema, Rate-Limit für die Admin-Auskunft,
  temporäre Dateien werden auch bei Fehlern gelöscht (Security-Review).

### Datenschutz (Paket 7: Korrekturweg abgeschlossener Protokolle)

- Abschliessen → zurückstufen → korrigieren → abschliessen: beim erneuten Abschluss verschwinden
  die Änderungsmarkierungen samt alter Fassung, die PDFs des früheren Abschlusses werden sofort
  gelöscht und ihre Registereinträge verlieren den Titel (nur der Prüfwert bleibt, die Prüfseite
  meldet sie als ersetzt). Beschrieben in der Benutzerdoku unter Protokolle.

### Datenschutz (Paket 8: Aufbewahrungsfristen je Verein)

- Neuer Tab **Mandanten-Einstellungen → Aufbewahrung** (Migration `0146`, RLS): Einreichungen der
  Abgabebox X Monate nach Abgabeschluss löschen, ehemalige Mitglieder X Jahre nach Austritt
  **deaktivieren** (Login aus, Sitzungen beendet, Daten bleiben), alte Galeriebilder ohne Album und
  Termin nach X Jahren vorschlagen. Alle Regeln standardmässig aus. Der neue tägliche Job
  `retention_proposals` legt Vorschläge an; der Admin setzt sie um oder verwirft sie, wahlweise
  automatisch (Galeriebilder nie automatisch). Löschung über die bestehenden Löschpfade mit
  Löschjournal und Verlauf.
- **Offboarding:** Vertragsende je Mandant im Adminportal (Abo); `/admin/system` meldet Mandanten
  nach Vertragsende plus `TENANT_OFFBOARDING_GRACE_DAYS` (Standard 90) zur Löschung (Check
  `tenant_offboarding`, gelöscht wird von Hand).

### Datenschutz (Paket 9: Abgabebox-Hinweise, GPS-Wahl, Speicherstandort)

- **Abgabebox:** vor dem Upload stehen der verantwortliche Verein, ein Link zu dessen
  Datenschutzhinweisen (Mandanten-Einstellungen → Datenschutz, sonst `ABGABEBOX_DEFAULT_PRIVACY_URL`)
  und ein Hinweis zu Friendly Captcha. Die Abgabebox liest Name und Link nur über die DB-Funktion
  `abgabebox_privacy_notice()` für den Mandanten ihres Links (Migration `0147`).
- **Friendly Captcha in der EU:** Puzzle- und Verify-Endpunkt per `FRIENDLY_CAPTCHA_PUZZLE_URL` /
  `FRIENDLY_CAPTCHA_VERIFY_URL` einstellbar (CSP folgt automatisch); `/admin/system` zeigt, ob der
  EU- oder der globale Endpunkt aktiv ist.
- **«GPS-Daten des Bildes mitsenden»** (Standard an) bei Galerie-Upload, Protokollbild (auch mobil)
  und Abgabebox. Aus: der Server entfernt vor dem Speichern nur die Standortangaben (EXIF-GPS in
  JPEG/HEIC/WebP/PNG/TIFF, XMP-GPS, Ortsangaben in Live-Photo-Clips) ohne Neukodierung; Datum,
  Kamera und Bild bleiben, die GPS-Spalten leer. Gespeichert wird mit GPS wie bisher.
- **GPS erst ab Rolle Schreiber:** Leser sehen keine Koordinaten in den Fotodetails und erhalten
  Originale ohne Standort.
- **Datenstandort der Speicherprofile:** Schweiz / EU-EWR / angemessen / Drittland, bei AWS und
  Hetzner aus der Region abgeleitet, bei S3-kompatibel gewählt. Drittland nur mit
  Übermittlungsgrundlage und Bestätigung, Migration dorthin fragt erneut nach; optional
  `STORAGE_ALLOWED_LOCATIONS`. Badge in `/admin/storage`. Neu: serverseitige Verschlüsselung (S3
  `AES256`) je Profil, im Verbindungstest geprüft.

### Stabilität unter Last (Concurrency-Audit vom 2026-10-21, Lasttest vom 2026-10-22)

- **Neuer Dienst `job-worker`** (Backend-Image): Galerie-Ingest, Qualitäts-Backfill,
  Vereinsexport, Album-Sync, Virenscan-Nachprüfungen, Thumbnail-Backfill und Aufräumjobs laufen
  nicht mehr in den Backend-Workern. Eigenes Budget (3 GiB / 1,5 CPU), Backend jetzt
  4 GiB / 2,5 CPU. `deploy.sh` startet und prüft ihn, Heartbeat unter `/admin/jobs`.
- **PDF-Export als Auftrag** (Migration `0150`): der Export antwortet sofort, der `job-worker`
  rendert reihum je Mandant, die Oberfläche meldet «PDF bereit» auch nach einem Seitenwechsel.
  Das automatische PDF nach Protokollabschluss läuft ebenfalls als Auftrag; dabei behoben, dass
  der Abschluss weder Audit-Eintrag noch PDF auslöste.
- **Typst-Renderer** mit eigenen Worker-Prozessen: ein Timeout beendet nur den betroffenen
  Compile, Exporte haben Vorrang vor Vorschauen und Thumbnails.
- **Keine Lost Updates in Protokollblöcken** (Migration `0149`): gleichzeitige Änderungen an
  derselben Blockkonfiguration enden mit einem Hinweis und dem aktuellen Stand statt still
  überschrieben zu werden; Anwesenheits-Klicks gehen nicht mehr verloren. Live-Updates aus
  Listen- und Anwesenheitsänderungen kommen bei anderen Bearbeitenden wieder an.
- **Uploads:** der Virenscan läuft ohne den Upload-Lock des Vereins (vorher warteten alle Uploads
  eines Vereins, auch die öffentliche Abgabebox, auf ClamAV); Galerie und Abgabebox nehmen mit
  begrenzten Plätzen an und lassen kurz warten statt sofort 503 zu melden, die Abgabebox
  wiederholt bei 503 automatisch. Galerie-Ingest reihum je Mandant.
- **Verbindungen kurz gehalten:** Downloads und Streams geben die DB-Verbindung vor der
  Auslieferung frei, Pools je Prozess einstellbar (`DB_POOL_*`), ein voller Pool antwortet mit
  503 `db_busy` und `Retry-After` statt nach 30 s mit 500; nichts Blockierendes mehr im
  Event-Loop.
- **Hintergrundjobs:** Singleton-Locks laufen nach 30 min nicht mehr ab (Jobs liefen doppelt),
  hängende Fotoanalyse-Aufträge werden nach 6 h beendet, Backup-Prüfung und Restore-Test nur im
  Nachtfenster (`BACKUP_HEAVY_WINDOW_HOURS`).
- **Redis/Kollaboration:** Timeouts, Feldsperren atomar, Redis-Ausfall blockiert das Speichern
  von Protokollen nicht mehr, `maxmemory` mit `noeviction` statt OOM-Kill.
- **Öffentliche Album-ZIPs** werden 10 min wiederverwendet und begrenzt gebaut, Abgaben-ZIPs auf
  der Platte statt im Speicher; Diagramme aktualisieren nur bei sichtbarem Tab und höchstens
  minütlich; Thumbnails auf Abruf begrenzt; Ähnlichkeitsgruppen mit Cache (Duplikate-Tab grosser
  Galerien vorher über 70 s).
- **Monitoring:** Laufzeitkennzahlen je Prozess (Migration `0148`: Event-Loop-Verzögerung,
  Pool- und Threadpool-Belegung) mit Check `runtime` und `render_queue` in `/admin/system`.
- **Behoben:** Abgabebox-Einreichungen im Dateisystem-Speicher waren für das Backend nicht lesbar
  (Dateien mit 0600 statt umask-Rechten), lokales S3 (Garage) startete im Release-Stack wegen
  der Rechte der Secret-Dateien nicht, Traefik-Admin brach grosse Mandantenimporte nach 60 s ab.
- **Request-Annahme je Backend-Worker:** höchstens so viele gleichzeitige Requests wie
  DB-Verbindungen (Standard 16), der Rest wartet kurz und bekommt erst nach 20 s ein 503
  `db_busy`. Vorher konnte der Server bei rund 250 aktiven Nutzern in einen Stau kippen, in dem
  fast jede Anfrage erst nach Sekunden mit 503 endete. Einstellbar über `DB_ADMISSION_*` (RUNBOOK).
- **Priorität bei Überlast je Abo:** Jeder Plan hat im Preiskatalog eine Priorität (niedrig,
  normal, hoch). Wird es knapp, sehen neue Nutzer von Abos mit niedriger Priorität zuerst eine
  Überlast-Seite, die automatisch weiterleitet, sobald wieder Platz ist. Wer bereits arbeitet,
  bleibt angemeldet. Wartende Anfragen werden nach Priorität bedient. Jede Abweisung wird
  protokolliert. Das Adminportal zeigt sie unter System → Überlast je Mandant und meldet sie als
  Warnung (Migration `0151`, `OVERLOAD_*` im RUNBOOK).

### Geändert (Nachtrag vom 2026-10-24)

- **Fotos: Duplikate und Ähnliche werden im Hintergrund gruppiert.** Die beiden Tabs rechneten
  bisher bei jedem Aufruf im Request (bis 1500 Bilder paarweise samt Originalen) und brachen bei
  grösseren Galerien mit «Ähnliche Fotos konnten nicht geladen werden» ab, weil der Browser nach
  15 s aufgab. Neu berechnet der `job-worker` (Job `photo_similarity_refresh`, Takt
  `PHOTO_SIMILARITY_REFRESH_INTERVAL_MINUTES`, Standard 2 Minuten) die Gruppen je Mandant, sobald
  sich dessen Fotos ändern, und legt sie in `photo_similarity_result` ab (Migration 0152). Die
  Tabs rufen nur noch das Ergebnis ab, zeigen den Stand der Berechnung und behalten es beim
  Tabwechsel. Gelöschte Fotos fallen sofort heraus, neue erscheinen nach dem nächsten Lauf. Bis
  zum ersten Lauf nach dem Update zeigen die Tabs «wird im Hintergrund gruppiert». Obergrenze
  10 000 Fotos je Mandant (statt 1500 je Filter).
- **Seitenleiste:** Das Dokument-Studio steht unter *Konfiguration* statt unter *Arbeiten*
  (sichtbar ab Schreibrecht).

### Behoben

- **Verlauf:** Aktionen mit mehreren Punkten (z. B. `backup.restore.create`) wurden falsch benannt.
- **Foto-Analyse:** Der Foto-Worker konnte seit Migration `0134` keine Dateien mehr laden
  (`permission denied for table submission_assignment`), die Gesichtsanalyse fiel aus. Korrigiert
  in Migration `0142`.

### Sicherheit (Security-Audit release/1.2.0 vom 2026-10-17)

- **Mandantenimport:** Album-Freigaben und Vertrauensbeziehungen zu anderen Mandanten werden
  nicht mehr aus dem Archiv übernommen. Eigene Alben gehen als neue Einladung an den Partner
  (Zustimmung erneut nötig), Freigaben fremder Alben fallen weg (Warnung beim Import).
- **Album-Freigaben, öffentliche Links:** zwei Schalter je Freigabe (Migration `0130`, beide
  standardmässig an): der Besitzer legt fest, ob der Partner das Album öffentlich verlinken darf,
  der Partner, ob seine Fotos in öffentlichen Links erscheinen. Öffentliche Links geben den
  Standort eines Fotos nur weiter, wenn der anlegende Mandant ihn auch intern sehen darf.
- Tags von Partner-Fotos aus geteilten Alben sind nicht mehr änderbar; Album-Einladungen sind
  auf 30 pro Stunde und Mandant begrenzt.
- **Custom-Domains:** eindeutig ist nur noch eine aktive Domain (Migration `0129`); eine
  unbestätigte Domain eines anderen Mandanten blockiert nicht mehr.
- Schreibende API-Requests mit fremdem `Origin` werden abgelehnt (CSRF-Schutz zusätzlich zu
  `SameSite=Lax`); offene Collaboration-WebSockets prüfen Session und Protokollrecht alle 30 s.
- Löscht ein Admin den MFA-Faktor eines anderen Kontos, enden dessen Sessions. Passkey-
  Registrierung prüft gegen die konfigurierte Domain (neu: `TRAEFIK_ADMIN_DOMAIN` im Backend).
- Abgabebox: Nonce-CSP statt `script-src 'unsafe-inline'`; die Ähnlichkeitswarnung vergleicht nur
  noch mit Bildern derselben Abgabe. Traefik setzt `Permissions-Policy`, Next.js kein
  `X-Powered-By` mehr. Fotoworker lädt nur Dateien des Job-Mandanten.
- Abhängigkeiten: PyJWT 2.15.1, Next.js 16.4.2, sharp 0.35.5, Tiptap 3 (inkl. tiptap-markdown 0.9).
- **Todos:** jedes Todo gehört fest seinem Mandanten (Migration `0131`, `protocol_todo.tenant_id`
  Pflicht); bei Todos in Protokollen setzt die Datenbank den Wert aus dem Protokoll. Behebt, dass
  Mandanten-Export und -Klon Todos aus Protokollen nicht mitnahmen. Todos ohne jeden Bezug (in
  keiner Ansicht erreichbar) werden bei der Migration entfernt.
- **Row-Level-Security** (Migration `0132`): PostgreSQL prüft die Mandantentrennung jetzt
  zusätzlich zum Code. Angemeldete Mandanten-Anfragen sehen und ändern nur Zeilen ihres Mandanten,
  auch wenn einer Abfrage der Filter fehlt; Ausnahmen sind die Daten gemeinsamer Fotoalben.
  Plattform-Admin, Hintergrundjobs, Worker und öffentliche Links bleiben unbeschränkt.
  Zugriffe auf fremde Datensätze antworten dadurch teils mit 404 statt 403.
- **Abgabebox unter RLS** (Migration `0133`): die öffentliche DB-Rolle sieht ohne Upload-Link
  nichts mehr und mit Link nur dessen Mandanten; gebunden wird das geheime Token, nicht die
  Mandanten-ID. Von `stored_file` liest sie nur noch Prüfsummen (keine Namen, Pfade, GPS-Daten).
- **Domain-Bridge:** das Einmal-Token steht im URL-Fragment statt in der Query und geht nur im
  Request-Body ans Backend (`POST /api/auth/bridge/preview`); Einlösen prüft zusätzlich
  `login_enabled` und eine seither erfolgte Session-Beendigung.
- **Lokales S3:** RPC und Admin-API von Garage nur noch auf `127.0.0.1`; `storage-init` teilt den
  Netz-Namespace von `local-s3`.
- **Datenbank-Performance:** Protokoll-, Todo- und Albenliste laden zugehörige Daten gesammelt statt
  je Eintrag (20 Einträge: 44 → 6, 41 → 4, 66 → 10 Abfragen; Session-Cache für public_ids, Tests
  gegen N+1). Migration `0135`: Indizes für 43 Fremdschlüssel (schnelleres Löschen von Konten und
  Mandanten, Abfragen je Zyklus/Abgabe/Vorlage) und Timeouts für die Laufzeitrollen (Abgabebox und
  Fotoworker erstmals mit statement_timeout, alle mit idle_in_transaction_session_timeout).
- **RLS für Untertabellen** (Migration `0134`): Mandantendaten ohne eigene `tenant_id`
  (Traktanden, Blöcke, Texte, Listeneinträge, Buchungen, Bussen, Vorlagen-Elemente, Album-Einträge,
  Dokumentversionen …) sind jetzt über ihre Elterntabelle geschützt; MFA-Faktoren nur im eigenen
  Mandanten.
- **Sicherheitsregeln für Menschen und AI-Agents:** `SECURITY-RULES.md` (über `CLAUDE.md` für alle
  Agents verbindlich, auch Gemini/Tabnine), `scripts/check-security-rules.py` meldet neu
  eingeführte Verstösse (ungescopte Lookups, SQL-f-Strings, `HTTPException` ohne `from exc`,
  Secrets in URLs, `dangerouslySetInnerHTML`) als Claude-Code-Hook, im Pre-Commit und in der CI
  (`security-lint`); Review-Agent `security-reviewer`.
- **Systemstatus, lokales S3:** neuer Eintrag „Lokales S3 (Garage)“ mit Bedarf (aktiver Speicher,
  Migration, Rückfallfrist, nicht benötigt …), Objektanzahl und belegten GB. Ein vom
  Storage-Controller gestopptes Garage gilt nicht mehr als Ausfall (vorher roter Container und
  ntfy-Alarm, sobald die Dateien bei einem anderen Anbieter liegen).
- **Mandanten-Exporte verschlüsselt:** ohne Passwort mit dem Server-Schlüssel (nur auf diesem
  Server importierbar), mit Passwort auch auf einem anderen Server. Neues Secret
  `EXPORT_ENCRYPTION_KEY`, das `deploy.sh` einmalig erzeugt; zusammen mit `.env` sichern. Ältere
  `.zip`-Exporte bleiben importierbar. Der Export-Endpunkt ist jetzt `POST`.
- **CI/Release:** `pip-audit` und `npm audit` (ab HIGH) blockieren; neue `public_id`-Lookups ohne
  `tenant_id=` blockieren Pull-Requests (Semgrep); Trivy-Scan vor jeder Image-Promotion und
  wöchentlich für die `latest`-Images.

### Korrekturen (Feature-Recovery-Audit v1.2)

- **Live-Photo-Videos nach ClamAV-Ausfall:** Der Nachscan (`upload_pipeline_rescan`) erfasst
  jetzt auch das Video eines Live Photos. Vorher blieb ein Clip, der beim Upload nicht geprüft
  werden konnte, dauerhaft `pending` und war nie abspielbar; betroffene Clips werden beim
  nächsten Lauf automatisch nachgeprüft.
- **Protokollkopf:** zeigt wieder Erstellungsdatum und Vorlagenversion des Protokolls (seit der
  neuen Ansicht für abgeschlossene Protokolle nirgends mehr sichtbar).
- Ungenutzte Komponente `SnapshotSwitcher` samt Texten entfernt.
- **Manuelles Speicherkontingent vollständig entfernt** (Migration `0136`): Der API-Endpunkt
  `PATCH /api/admin/tenants/{id}/storage-quota` und das Feld `storage_quota_manual_override`
  entfallen; das Kontingent ergibt sich nur noch aus Plan + Zusatzpaketen. Mandanten mit einem
  per API gesetzten Sonderwert (auch eine Einschränkung, die 0088 stehen liess) bekommen beim
  Update wieder Plan + Pakete; IDs und alte Werte stehen im Migrationslog.
- **Bussentarif je Protokollvorlage** (Migration `0137`): Im Vorlagen-Editor (Button
  «Bussentarif», nur mit Finanzen) kann eine Vorlage statt des Mandantentarifs eigene Beträge und
  ein eigenes Konto haben. Der Tarif gilt sofort für alle offenen Protokolle der Vorlage; bereits
  erfasste Bussen behalten ihren Betrag. Duplizieren, Klonen und Export/Import nehmen ihn mit.
  Ersetzt die Tarife je Anwesenheitsblock, die mit `0113` weggefallen waren.
- **Todos zu Abgaben entstehen automatisch:** beim Anlegen und Ändern einer Abgabe mit
  Verantwortlichen, bei Terminen mit passendem Tag und bei neuen/geänderten Listeneinträgen.
  Vorher bekamen Listen-Abgaben nie Todos und bestehende Termine erst nach einer Bearbeitung;
  Fehler beim Abgleich wurden verschluckt und landen jetzt im Fehlerprotokoll. Der nie
  angebundene Endpunkt `POST /api/submission-assignments/{id}/sync-todos` entfällt.
- **Adminportal «Dokumentvorlagen»** (`/admin/document-templates`): mitgelieferte Vorlagen des
  Document Studio ansehen, je Dokumentart den Plattform-Standard setzen, Vorlagen archivieren
  oder wieder anbieten (die Routen gab es schon, die Oberfläche fehlte).
- Entfernt, ohne Oberfläche: `GET /api/tools/word-import/quality-stats` (das Lernen der
  Schwellwerte im Word-Import bleibt) und `POST/GET /api/files/analysis-jobs` (die Fotoanalyse
  läuft automatisch nachts, `photo_analysis_auto_queue`).

### Abstimmung beim Zusammenführen (Release 1.2.0)

- Document Studio liest und schreibt Assets und erzeugte PDFs über den Objektspeicher (vorher
  direkt im Dateisystem - nach einer S3-Migration wären Logos, Schriften und PDFs verloren
  gewesen); Protokollbilder im PDF ebenso.
- Storage-Migration und `storage_verify` prüfen die Referenzen des Document Studio
  (`document_asset`) statt der entfallenen TeX-Vorlagen-Bauteile.
- Der Backup-Hold sichert auch noch nicht gelöschte Tombstones (Migration
  `0123_backup_hold_tombstones`) - sonst hätte der Purge-Job während eines Backups Inhalte
  gelöscht, die das Backup noch braucht.
- Downloads mit Standortschutz und Exportfassung (Bild-Metadaten) laufen über den
  Objektspeicher; Mandanten-Restore aus Borg prüft importierte Register-Einträge wie der
  ZIP-Import.
- `deploy.sh`: Rollback stoppt bzw. startet die Worker mit Backend-Image passend zum vorherigen
  Release; Smoke-Checks für `document-worker` und `storage-worker`.
- Migration `0118_docmgmt_storage_purge` ist ein No-op (doppelte Einführung desselben Verfahrens,
  die Fassung aus `0118_storage_purge_after_commit` behält die Rollenbindung der Abgabebox).

### Neu und geändert aus main (Audit-Reparatur seit 1.1.13)

- **Bussen:** mitgeführte Bussen mit Pflichtbegründung löschen (Soft-Delete, Anzeige im
  Protokoll, rückgängig solange offen), doppelte Bussen beim Update zusammengeführt und per
  Unique-Index ausgeschlossen, CHECK auf Status und Typ, offene Bussen aus abgeschlossenen
  Protokollen einkassierbar, Bussen-Buchungen und Konten mit Historie geschützt, Statistik je
  Währung.
- **Elemente:** einheitliches Konfigurationsschema, ein Block-Editor für Anlegen und Bearbeiten,
  gemeinsamer Terminfilter, zentraler Bussentarif, fehlende Optionen je Elementtyp.
- **Sicherheit:** Login-Sperre pro Konto und Quell-IP (Traefik als Trusted Proxy), Domain-Wechsel
  erst nach Bestätigung auf der Ziel-Domain, Nonce-CSP statt `unsafe-inline`, OIDC-state an den
  startenden Browser gebunden, Admin-SSO nur mit bestätigter E-Mail, Multipart nur mit
  signierter Session und Grössenlimit, localhost-Origins nur ausserhalb der Produktion,
  Profilbilder validiert und neu kodiert.
- **Betrieb:** Traefik liest Docker nur über einen Socket-Proxy, Lese-/Schreib-Timeouts 1 h,
  Body- und Inflight-Grenzen je IP; Redis mit Passwort; Images per Digest und Actions per SHA
  gepinnt (Dependabot); shellcheck in der CI.
- Zahlreiche Korrekturen in Uploads, Thumbnails, Mandanten-Import/-Klon, Autosave,
  Offline-Outbox, Kollaboration und Oberfläche (siehe Git-Historie).

### Betrieb

- Prod lief bisher mit `HOCX_ENVIRONMENT=prod` und damit für das Backend nicht als
  Produktion (offenes `/docs`/`/openapi.json`, Demo-Daten- und Konfigurationssperren aus).
  `deploy.sh` schreibt jetzt `production`, migriert eine bestehende `.env` beim nächsten
  Deploy automatisch (`prod` → `production`, Sicherung als `.env.bak-*`) und
  `verify_release.sh` prüft den Produktionsmodus. Backend und Frontend akzeptieren `prod`
  weiterhin als Alias.
- Neues `scripts/restore_db.sh` für das Zurückspielen eines Dumps (stoppt die DB-Dienste,
  sichert den aktuellen Stand, legt die DB neu an, spielt mit `ON_ERROR_STOP` in einer
  Transaktion ein). Die bisherige RUNBOOK-Anleitung (`gunzip | psql` in die laufende DB) ist
  ersetzt.
- `backup_db.sh`, `restore_db.sh` und `run_job.sh` verwenden explizit Compose-Projekt und
  -Dateien je Host-Markierung; ohne Markierung gilt `HOCX_COMPOSE_PROJECT` (Default `hocx`,
  für eine über `dev.sh` betriebene Instanz `hocx-dev`). `backup_db.sh` läuft jetzt auch auf
  Hosts ohne Markierung und meldet eine fehlgeschlagene Offsite-Kopie als Fehler.
- `deploy.sh` behält nur die neuesten 10 Pre-Deploy-Dumps (`PRE_DEPLOY_BACKUP_KEEP`) und nimmt
  auf Prod nur noch Release-Tags (`vX.Y.Z`) als `HOCX_VERSION`.
- Der Env-Loader von `deploy.sh` liest unquotierte Werte mit Inline-Kommentar und Escapes in
  doppelt quotierten Werten jetzt wie Compose.
- Redis hängt nur noch im internen Netz `cache` zwischen Backend und Redis.
- `docker-compose.dev.yml` setzt den Projektnamen fest auf `hocx-dev`. Wer den Dev-Stack bisher
  ohne `-p` gestartet hat, bekommt dadurch neue (leere) Dev-Volumes.
- `docker-compose.yml`: `HOCX_ENVIRONMENT` ist per `.env` steuerbar (Default `development`);
  `.env.example` setzt `ABGABEBOX_ENVIRONMENT` nicht mehr. Bestehende `.env`-Dateien einer
  Server-Instanz mit `ABGABEBOX_ENVIRONMENT=development` sollten den Eintrag entfernen.
- Basis-Stack nutzt Traefik v3.6.1 wie der Release-Stack.

## [1.1.13] - 2026-10-13

Feature-Release auf 1.1.12: Offene Protokolle lassen sich nach Änderungen an der Vorlage
neu aufbauen, ohne erfasste Daten zu verlieren; Terminlisten in Matrizen filtern nach
Zyklus und Protokolldatum. Keine Migration, keine neuen Umgebungsvariablen.

### Update von 1.1.12 auf 1.1.13

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.13` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.
Keine weiteren Schritte nötig.

### Neu

- Protokollliste: «Elemente aus Vorlage neu laden» im Drei-Punkte-Menü nicht
  abgeschlossener Protokolle. Übernimmt neue und entfernte Elemente, Titel, Beschreibungen,
  Vorgabetexte, Filter (z. B. Tag-Filter wiederholter Termin-Blöcke), Formularzeilen,
  Matrix-Zeilen/-Spalten und weitere Einstellungen aus der aktuellen Vorlage. Erfasste
  Texte, Todos, Bilder, Formular- und Matrixwerte, Anwesenheiten und ausgeblendete Blöcke
  bleiben erhalten; unveränderte Vorgabetexte folgen der Vorlage. Elemente und Blöcke, die
  nicht mehr in der Vorlage sind, werden nur entfernt, wenn sie leer sind, sonst bleiben
  sie am Ende stehen. Vor dem Anwenden zeigt eine Rückfrage, was sich ändert; offene
  Editoren desselben Protokolls laden danach neu.
- API: `POST /api/protocols/{id}/sync-template` (mit `?dry_run=true` nur Vorschau).
- Matrix-Designer: Terminlisten-Zeilen lassen sich auf einen Zyklus relativ zum
  Protokolldatum (aktueller, vorheriger, … Zyklus) und auf Termine vor dem Protokolldatum
  einschränken. Matrix-Zelle und PDF-Export filtern gleich; bestehende Einstellungen «Nur
  im aktuellen Zyklus» gelten als aktueller Zyklus.

## [1.1.12] - 2026-10-12

Feature- und Bugfix-Release auf 1.1.11 mit neu gestaltetem Matrix-Designer, Zyklus-Filter
für automatische Termin-Spalten, Todos, die nach dem Protokollabschluss bearbeitbar bleiben,
und mehreren Korrekturen am PDF-Export. Enthält die Migration `0112`; sie läuft beim Deploy
automatisch und ist umkehrbar. Keine neuen Pflicht-Umgebungsvariablen.

### Update von 1.1.11 auf 1.1.12

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.12` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.

- Migration `0112` ergänzt `protocol.todos_snapshot_json` (Todo-Stand beim Abschluss).
  Bereits abgeschlossene Protokolle haben keine Momentaufnahme und zeigen weiterhin den
  aktuellen Stand ihrer Todos, bis sie erneut abgeschlossen werden.
- Optional: `HOCX_APP_URL` (z. B. `https://app.hocx.ch`) bestimmt das Ziel von «Anmelden»
  auf der Website. Leer oder nicht gesetzt gilt weiterhin `https://${TRAEFIK_DOMAIN}`.

### Neu

- Todos bleiben nach dem Abschluss ihres Protokolls bearbeitbar: ändern, erledigen,
  löschen und neu anlegen (ohne Änderungsverfolgung). Beim Abschliessen wird der Stand
  aller Todos, inklusive offener Todos aus früheren Protokollen, als Momentaufnahme
  eingefroren; Ansicht und PDF-Export des abgeschlossenen Protokolls zeigen diesen Stand.
  Zurücksetzen verwirft die Momentaufnahme nach einer Warnung.
- Matrix-Designer: Automatische Termin-Spalten lassen sich auf einen Zyklus einschränken
  (aktueller, vorheriger, … Zyklus relativ zum Protokolldatum). Der Tag-Filter
  automatischer Termin-Spalten akzeptiert mehrere Tags.
- Website: Sprachumschalter im Header; «Anmelden» zeigt auf `HOCX_APP_URL`.

### Geändert

- Matrix-Designer neu gestaltet: Einstellungsleiste für Spaltenquelle, Raster mit
  nummerierten Zeilen und Spaltenköpfen, Inspektor für Zeile oder Spalte, Abbrechen
  verwirft alle Änderungen seit dem Öffnen.
- Abgeschlossene Protokolle öffnen im selben Dokument-Layout wie der Protokolleditor
  (schreibgeschützt); die alte Einzelabschnitt-Ansicht entfällt.
- Stammlisten: Einzel-Teilnehmer erscheinen als Chip mit Initialen wie bei
  Mehrfach-Teilnehmern.
- Abgabe-Detail: Termin bzw. Listeneintrag als Titel, verantwortliche Person in der
  Metazeile.
- Todo-Dialog: Verantwortliche als Mehrfachauswahl; die Herkunft aus einem Aufgabenpaket
  steht im Dialog statt als Badge in der Todo-Liste.
- Aufgabenpakete: Button «Aus Liste» statt «Ämtli aus Liste».
- Website: Hinweis «Hosting in der Schweiz» aus dem Hero entfernt.

### Behoben

- Todo bearbeiten ersetzte mehrere Verantwortliche (z. B. aus einem Aufgabenpaket) durch
  eine einzige Person.
- PDF-Export zeigte andere Termine als der Protokolleditor: Der Editor lud nur die
  neuesten 100 Termine, der Export enthielt «Nächster Hock»-Platzhalter, und
  Terminlisten-Zeilen in Matrizen filterten anders als im Editor.
- Termine «Nur im aktuellen Zyklus» funktionierten nicht, weil die Zyklus-Zuordnungen in
  der Termin-Antwort fehlten.
- PDF-Export: Kleine Bilder wurden auf Textbreite hochskaliert und unscharf;
  Bildunterschriften erschienen als «Figure 1: *».
- Protokollsuche: Treffer im Titel stehen vor Treffern im Inhalt.
- Termine: Tag-Zeilen in der Seitenleiste waren zu hoch, der Stern ragte über den Rand.
- Sidebar: Eine lange Copyright-Zeile schnitt Identitätskarte und Footer ab.
- Website: Ein leeres `HOCX_APP_URL` führte nicht auf `TRAEFIK_DOMAIN` zurück.

## [1.1.11] - 2026-10-12

Feature-Release auf 1.1.10 mit Aufgabenpaketen für wiederkehrende Todos, mehreren
Verantwortlichen pro Todo, einem überarbeiteten Dashboard, einem neu gestalteten
Stammlisten-Block im Protokoll und einem Redesign der Abgabebox. Enthält die Migrationen
`0110` und `0111`; sie laufen beim Deploy automatisch und sind umkehrbar. Keine neuen
Pflicht-Umgebungsvariablen.

### Update von 1.1.10 auf 1.1.11

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.11` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.

- Migration `0110` legt `user_protocol_template_preference` an (zuletzt gewählte
  Protokollvorlage pro Benutzer und Mandant).
- Migration `0111` legt die Tabellen für Aufgabenpakete (`task_package`,
  `task_package_cycle`, `task_package_item`) und mehrere Verantwortliche pro Todo
  (`protocol_todo_assignee`) an. Bestehende Todos behalten ihren Verantwortlichen.
- Neuer täglicher Job `task_package_rollover`, erscheint automatisch unter `/admin/jobs`.
- Ist `TRAEFIK_WEBSITE_DOMAIN` gesetzt, prüft `verify_release.sh` nach dem Deploy, dass die
  Website-Domain die Landing Page ausliefert. Optional einen zweiten Uptime-Kuma-Monitor für
  die Website-Domain anlegen (RUNBOOK).

### Neu

- **Aufgabenpakete** (Vorlagen → Aufgabenpakete): Pakete wie «Sommerlager» oder
  «Scharleitung» bündeln wiederkehrende Aufgaben und werden einem oder mehreren Zyklen
  zugewiesen. Für den laufenden Zyklus entstehen daraus automatisch Todos – einmal pro
  Zyklus, monatlich, wöchentlich oder pro Termin mit einem bestimmten Tag, mit fester oder
  relativer Fälligkeit. Verantwortliche kommen wie im Protokoll aus Listenzeilen (z. B. der
  Ämtliliste): alle Personen eines Ämtlis werden gemeinsam einer Aufgabe zugewiesen. Ändert
  sich die Liste oder das Paket, werden offene Aufgaben des laufenden Zyklus angepasst;
  vergangene Zyklen, erledigte Aufgaben und von Hand geänderte Felder bleiben unverändert.
  Beim Löschen eines Pakets oder einer Zyklus-Zuweisung wird gefragt, ob alle, nur künftige
  oder keine Aufgaben gelöscht werden. Neuer täglicher Job `task_package_rollover`
  (`/admin/jobs`) legt beim Zykluswechsel die Aufgaben des neuen Zyklus an.
- Todos können mehrere Verantwortliche haben; «Meine Todos», Kalender-Abo, Export und
  Mandanten-Export/-Import berücksichtigen alle. Migration `0111_task_packages`.
- Termine: Tags lassen sich mit einem Stern als wichtig markieren. Sie stehen in der
  Seitenleiste direkt unter «Alle Termine», mobil zuvorderst in der Tag-Leiste.
- Neue Protokolle merken sich die zuletzt gewählte Vorlage pro Benutzer; die
  Namensvorschau zeigt den tatsächlich entstehenden Protokollnamen (Migration `0110`).
- Dashboard: Kontostände (Kassier/Admin) und Abgaben mit Frist (Schreiber/Admin mit
  Abgabebox) als neue Kacheln.
- Preiskatalog: Ungenutzte Speicherpakete lassen sich löschen.

### Geändert

- Dashboard: Desktop und Mobile nutzen dieselben Daten und rollenbasierten Kacheln. Am
  Desktop neu mit Begrüssung, «Meine Todos» (eigene und überfällige), kommenden Terminen
  und Statistik. Offene Bussen erscheinen nur mit gebuchtem Finanzmodul, Leser sehen ihre
  eigenen offenen Bussen.
- Stammlisten-Tabellenblock im Protokoll neu gestaltet: Personen als Chips mit Initialen,
  Besetzungsgrad, Filter Alle/Offen/Geändert, Änderungsfarben nur bei aktiver
  Änderungsverfolgung. «Leere Zeilen hervorheben» ist pro Block im Template einstellbar;
  Gruppieren/Sortieren kommt aus dem Template statt aus dem Protokolleditor.
- Abgabebox neu gestaltet (Desktop und Mobile): Seitenleiste bzw. Kopfzeile mit
  Schrittanzeige, Abgaben als Karten, Upload mit Dropzone und Sicherheitsprüfung als
  Statuskarte, Erfolgsansicht mit Quittung.
- Aufgabenpaket-Dialog vereinfacht: Verantwortliche als ein Feld mit Chips, Wiederholung
  und Fälligkeit als Segment-Auswahl.
- Teilnehmerfilter: «Aktiv» steht zuerst und ist standardmässig ausgewählt.
- Platform-Admin: Kontoeinstellungen sind ins Profilmenü umgezogen.
- Footer: Versionsanzeige kompakter, Test- und Entwicklungsumgebungen mit Badge.

### Behoben

- Beim Tippen im Protokolltext erschien eine falsche Konflikt-Meldung, und der getippte
  Text wurde durch den Serverstand ersetzt, obwohl niemand sonst bearbeitete.
- Mobile: iOS zoomte beim Fokus ins Login-Formular, Doppeltipp zoomte ungewollt.
- Word-Import: Nach mehreren Importen scheiterte ein gültiges Dokument gelegentlich mit
  «Datei konnte nicht gelesen werden: XMLSyntaxError». Ein solcher Fehler wird jetzt
  einmal in einem frischen Parser-Prozess wiederholt.
- Dashboard: Summe und Personenzahl offener Bussen brachen nach 50 Einträgen ab.
- `deploy.sh` brach mit «Nicht erlaubte Variable TRAEFIK_WEBSITE_DOMAIN» ab, sobald die mit
  1.1.10 eingeführten Variablen `TRAEFIK_WEBSITE_DOMAIN` oder `WEBSITE_CONTACT_EMAIL` (oder
  `ABGABEBOX_ENVIRONMENT`) in der `.env` gesetzt waren. Ein Test stellt jetzt sicher, dass
  jede Variable aus `.env.example` von den Deploy-Skripten akzeptiert wird.

## [1.1.10] - 2026-10-11

Feature-Release auf 1.1.9 mit einer vollständigen Mobile-Oberfläche, Kalender-Abos für
Termine und Todos, einer öffentlichen Landing Page mit Preisen aus dem Katalog,
Systemstatus, Job-Übersicht und ntfy-Benachrichtigungen im Platform-Admin, einer
gemeinsamen Identität für Teilnehmer und Benutzer sowie einem vollständigen
Mandanten-Backup per Export/Import. Enthält die Migrationen `0102` bis `0109`; sie laufen
beim Deploy automatisch. **Migration `0108` ist nicht umkehrbar** (siehe unten). Keine
neuen Pflicht-Umgebungsvariablen.

### Update von 1.1.9 auf 1.1.10

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.10` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.

- **Backup vor dem Update:** Migration `0108` führt Teilnehmer und Benutzerkonten zu einer
  Identität zusammen und entfernt die Tabelle `participant`. Ein Downgrade ist nicht
  möglich; zurück geht es nur mit dem Datenbank-Backup von vor dem Update. `deploy.sh`
  legt dieses Backup automatisch unter `backups/*-pre-v1.1.10.sql.gz` an – vor dem
  Weitermachen prüfen, dass die Datei existiert und nicht leer ist.
- Migration `0108` übernimmt alle Teilnehmer-Verweise (Vorlagen, Todos, Bussen,
  Termin-Rollen, Anwesenheit, Listen, Verantwortliche, Word-Import-Entwürfe) auf die
  bestehende Benutzer-ID. Unverknüpfte Teilnehmer erhalten ein Konto ohne Login,
  Schattenkonten verlieren ihre Platzhalter-E-Mail und ihr Passwort. Login-E-Mails werden
  kleingeschrieben und müssen danach eindeutig sein: Gibt es zwei Konten, deren E-Mail sich
  nur in Gross-/Kleinschreibung unterscheidet, bricht die Migration ab – vorher prüfen mit
  `SELECT lower(trim(email)), count(*) FROM app_user GROUP BY 1 HAVING count(*) > 1;`
- Migration `0109` gibt dem Abgabebox-Dienst Lesezugriff auf die Namensspalten von
  `app_user` (ohne E-Mail und Kontodaten), damit Abgaben mit Teilnehmer-Elementen nach
  `0108` weiter funktionieren.
- Migrationen `0105` und `0107` legen die Tabellen für Job-Übersicht, Systemstatus und
  Benachrichtigungen an, `0106` ergänzt `storage_package.is_bookable` (bestehende Pakete
  bleiben buchbar).
- Migration `0102` legt die Tabelle `calendar_feed` an (Kalender-Abos). Tokens werden
  nur als SHA-256-Hash und Fernet-verschlüsselt mit `ADMIN_AUTH_SECRET` gespeichert.
- Migration `0103` ergänzt `plan.is_featured` und markiert den Plan `standard` als
  «Beliebteste Wahl». Fehlt dieser Plan, bleibt keiner markiert.
- Migration `0104` ergänzt `tenant.show_on_website`. Standard ist «nicht gelistet»;
  kein Verein erscheint ohne Freigabe im Adminportal auf der Website.
- Neue optionale Variablen `TRAEFIK_WEBSITE_DOMAIN` (Domain der Landing Page, z. B. die
  Hauptdomain) und `WEBSITE_CONTACT_EMAIL` (mailto-Ziel der Demo-/Kontakt-Buttons).
  Leer bleibt die Website deaktiviert, und Traefik fordert kein Zertifikat für sie an.
  Für eine eigene Website-Domain muss deren DNS auf den Server zeigen, damit Traefik ein
  Zertifikat beziehen kann.
- Neuer Container `docker-socket-proxy` (nur lesender Zugriff auf die Docker-API, im
  internen Netz `docker-api`, nur für das Backend erreichbar). Er bindet
  `/var/run/docker.sock` read-only ein; `deploy.sh` startet ihn automatisch mit.
- Der Virenscanner sucht jetzt alle zwei Stunden nach neuen Signaturen
  (`FRESHCLAM_CHECKS=12` in den Compose-Dateien), keine Aktion nötig.
- Optional nach dem Update: ntfy unter `/admin/notifications` einrichten, Host-Cronjobs
  (Backup, Speicher-Aufräumen) über `scripts/run_job.sh` starten und den Statusendpunkt in
  Uptime Kuma eintragen (RUNBOOK Abschnitt 10 und 12).
- Exportformat 4: Alte Archive (Format 2/3) bleiben importierbar. Archive ab 1.1.10
  enthalten Zugangsdaten und sind wie ein Datenbank-Dump aufzubewahren.
- Git-Tag und GitHub-Release entstehen erst nach erfolgreicher Promotion aller Images
  durch den Release-Workflow. Der Push dieser Vorbereitung veröffentlicht noch kein
  Release.

### Neu

- Mobile-Oberfläche: Bis 900 px zeigen dieselben URLs eine eigene Mobile-Ansicht mit
  Tableiste (Übersicht, Termine, Todos, Mehr). Unter «Mehr» hat jeder Bereich der
  Desktop-Navigation eine eigene Ansicht, rollenabhängig gelistet. Der mobile
  Protokoll-Editor bearbeitet Text, Anwesenheit, Todos, Fotos, Notizen und Status mit
  Live-Abgleich und erzeugt PDFs. Dialoge erscheinen als Bottom-Sheet. Element-Editor,
  Dokument-Layouts und Import verweisen auf den Computer.
- Verknüpfungen (Benutzermenü): Termine (Schreiber/Admins) und Todos (alle Rollen, eigene
  oder alle sichtbaren) als abonnierbarer Kalender für Apple und Google. Optionen für
  erledigte Todos und «nur Titel und Datum»; URL neu erzeugen oder entfernen. Ein
  deaktivierter Benutzer, eine Rollenänderung oder «überall abmelden» wirkt sofort auf
  den Feed.
- Öffentliche Landing Page unter `TRAEFIK_WEBSITE_DOMAIN` mit Preiskarten direkt aus dem
  Preiskatalog (Monat/Jahr-Umschalter, Ersparnis). Im Admin-Preiskatalog lässt sich ein
  Plan als «Beliebteste Wahl» markieren, im Mandanten-Dialog ein Verein als Kunde unter
  «Im Einsatz bei» freigeben. Indexierung per `robots.txt` nur auf der Website-Domain.
- Toasts können eine Aktion tragen (z. B. «Rückgängig»).
- Platform-Admin: neue Seite „Jobs“ (`/admin/jobs`) mit allen periodischen Hintergrundjobs –
  Virenprüfung, Bildanalyse, Uploads, Aufräum- und Wartungsjobs – samt letztem Lauf, Dauer,
  Status (OK, läuft, fehlgeschlagen, überfällig, nie gelaufen), letzter Fehlermeldung und
  Verlauf. Der Bildanalyse-Worker wird über ein Lebenszeichen überwacht. Jobs, die sich melden,
  aber nicht registriert sind (z. B. künftige Host-Cronjobs), erscheinen unter „Weitere“.
- Platform-Admin: neue Seite „Systemstatus“ (`/admin/system`) mit allen Containern (Status,
  Healthcheck, Neustarts, CPU/RAM, Version) und den Diensten, von denen hocX abhängt (Datenbank,
  Redis, Virenscanner inkl. Alter der Signaturen, Speicherplatz, Fehlerrate, Rückstand der
  Virenprüfung, Bildanalyse-Warteschlange), offenen Problemen und Ereignisverlauf. Container-Daten
  kommen über einen neuen, nur lesenden `docker-socket-proxy` in einem internen Netz.
- Platform-Admin: Benachrichtigungen per ntfy (`/admin/notifications`), konfigurierbar mit
  Server, Topic, Token, Erinnerungsintervall und Testnachricht. Gemeldet werden neue (nach 90 s
  Karenzzeit), verschärfte, weiterhin offene und behobene Probleme sowie Container-Neustarts.
- Statusendpunkt `/api/system-status/summary` (per Token) für externe Überwachung, z. B. mit
  Uptime Kuma: HTTP 503 bei kritischen Problemen oder veraltetem Systemstatus.
- `scripts/run_job.sh`: Wrapper für Host-Cronjobs, meldet Läufe an die Job-Übersicht
  (Backup und Speicher-Aufräumen sind dort bereits registriert, siehe RUNBOOK Abschnitt 10/12).
- Todos: Fälligkeit per Schnellauswahl „Ende der Woche“, „Ende des Monats“ und „In zwei
  Wochen“ sowie mit frei wählbarem Datum – im Fälligkeitsmenü am Desktop und in der
  Mobile-Ansicht.

### Geändert

- Mandant-Einstellungen (Allgemein, Domains, Abo & Nutzung) haben eigene
  Mobile-Ansichten statt eingebetteter Desktop-Karten.
- Profil-Dialog: Sprachauswahl mit Chevron, «Protokollpunkte automatisch einklappen» als
  Karte mit Schalter.
- Abgabebox mobil: kein iOS-Zoom bei der Sprachauswahl, grössere Touch-Ziele, «Datei
  auswählen» statt Drag-and-drop-Hinweis auf Touch-Geräten, lange Titel brechen um.
- Teilnehmer und Benutzer verwenden einen gemeinsamen Datensatz. Die Oberfläche unterscheidet
  „Teilnehmer“ und „Teilnehmer mit Login“. E-Mail und Passwort sind nur für einen Login nötig;
  Kontaktadressen ohne Login dürfen mehrfach vorkommen. Nur Administratoren schalten Logins frei.
  Schattenkonten und Merge-Funktionen entfallen; Authentifizierungs-IDs bleiben erhalten.
- Exportformat 4 referenziert Teilnehmer über UUIDs statt E-Mail-Adressen. Alte Archive
  (Format 2/3) bleiben importierbar. Geklonte Teilnehmer erhalten keinen aktiven Login.
- Der Mandanten-Export ist jetzt ein vollständiges, mandantenspezifisches Backup: Er enthält
  zusätzlich Abgabebox-Links (mit Abgabe-Zuordnung), öffentliche Freigabe-Links,
  Kalender-Abos, gebuchte Features und Speicherpakete, Vertrauensbeziehungen und
  Album-Freigaben mit Partner-Mandanten. Tokens bleiben beim Import erhalten, damit verteilte
  URLs nach einem Restore weiter funktionieren; ist ein Token auf der Zielinstanz bereits
  vergeben, wird mit Warnung ein neuer erzeugt. Beziehungen zu anderen Mandanten werden nur
  wiederhergestellt, wenn der Partner auf der Zielinstanz existiert.
- **Sicherheit:** Export-Archive enthalten damit Zugangsdaten (Passwort-Hashes, MFA-Secrets,
  Link- und Abo-Tokens) und sind wie ein Datenbank-Dump aufzubewahren. Der Export-Dialog
  weist darauf hin.
- Adminportal: Katalog-Import-Dialog ist vor dem Laden einer Datei schmal und wird erst für
  die Vorschau breit; Badges der Plankarten im Preiskatalog brechen sauber um.

### Behoben

- Freigabeseite: «Alle herunterladen» schlug bei Alben ab etwa 20 Fotos mit einer
  fehlerhaften `download.json` fehl, weil die Vorschaubilder das gemeinsame Rate-Limit
  verbrauchten. Jede Endpunkt-Art hat jetzt einen eigenen Zähler; das
  Vorschaubild-Limit liegt bei 3000/min.
- Todos ohne Protokoll liessen sich nicht abhaken, bearbeiten oder löschen.
- Abgabebox: fehlende Gestaltung des Offline-Hinweises ergänzt.
- Der Quarantäne-Aufräumjob der Abgabebox und das Aufräumen alter Exporte im Backend teilten
  sich denselben Datenbank-Lock und haben sich dadurch gegenseitig Durchläufe weggenommen.
- Ein Hintergrund-Loop konnte dauerhaft und ohne jede Spur stehen bleiben, wenn schon das
  Holen seiner Datenbankverbindung fehlschlug (z. B. Pool-Timeout). Solche Fehler beenden jetzt
  nur den einzelnen Durchlauf. Ausserdem starten die Loops zeitversetzt, statt beim Hochfahren
  alle gleichzeitig um den Connection-Pool zu konkurrieren.
- Der Virenscanner konnte nach einem Neustart bis zu einem Tag mit veralteten Signaturen
  arbeiten, wenn das Signatur-Update genau beim Hochfahren lief. Er sucht jetzt alle zwei
  Stunden statt einmal täglich nach neuen Signaturen.
- Mandanten-Export/-Import als vollständiges Backup: Fotoalben (inkl. Best-of-Auswahl)
  und die Zyklus-Snapshots der Listen werden jetzt mitexportiert und wiederhergestellt.
- Import übernimmt die öffentlichen IDs (`public_id`), solange sie auf der Zielinstanz frei
  sind. URLs, Lesezeichen und per `public_id` gespeicherte Bezüge (Abgabe-Element von
  Galerie-Fotos, Upload-Protokoll und Todos, Album-Einträge, Entwürfe offener Word-Importe)
  bleiben so gültig; bei einer Kollision werden sie konsistent umgeschrieben.
- Import verknüpfte einige Daten weiterhin mit dem Quell-Mandanten bzw. brach auf einer
  frischen Instanz ab: Zyklus-Filter von Abgaben, Verantwortliche eines Protokolls,
  „Wiederholen aus Termin/Todo“-Blöcke sowie die gelernten Zuordnungen und Analysen des
  Word-Imports werden jetzt umgemappt. Verantwortliche und Wiederhol-Blöcke waren auch
  beim Mandanten-Klon betroffen.
- Ein auf der Zielinstanz unbekannter Preisplan bricht den Import nicht mehr ab, sondern
  wird mit Warnung weggelassen.
- Mandanten-Klon: Abgabe-Bezüge (`element_ref`) in Upload-Protokoll und Todos zeigen jetzt
  auf die geklonten Termine/Listeneinträge statt auf die des Quell-Mandanten.

## [1.1.9] - 2026-10-05

Feature- und Fix-Release auf 1.1.8 mit einem Zyklus-Filter in der Terminübersicht,
durchgehend automatischer Fotoanalyse, wiederhergestellten Kategorien in der
Blocktyp-Auswahl und einer Korrektur des PDF-Exports. Keine Migration, keine neuen
Pflicht-Umgebungsvariablen.

### Update von 1.1.8 auf 1.1.9

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.9` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.

- Neue Standardwerte: `PHOTO_ANALYSIS_AUTO_QUEUE_START_HOUR=0`/`END_HOUR=24` (rund um
  die Uhr statt 01–06 Uhr UTC), `PHOTO_ANALYSIS_AUTO_QUEUE_INTERVAL_MINUTES`,
  `DOMAIN_HEALTH_CHECK_INTERVAL_MINUTES` und
  `ABGABEBOX_QUARANTINE_CLEANUP_INTERVAL_MINUTES` je 5 statt 30 Minuten. Wer diese
  Variablen in `.env` explizit gesetzt hat, behält seine Werte; für das neue Verhalten
  die Einträge entfernen.
- Git-Tag und GitHub-Release entstehen erst nach erfolgreicher Promotion aller Images
  durch den Release-Workflow. Der Push dieser Vorbereitung veröffentlicht noch kein
  Release.

### Neu

- Terminübersicht: Zyklus-Filter. Standardmässig zeigt sie die aktuelle Periode aller
  Zyklen; im Ansicht-Menü lässt sich ein einzelner Zyklus wählen. Zur Periode gehören
  Termine, die zeitlich hineinfallen oder mit ihr verknüpft sind. Tags ohne Termine in
  der Auswahl verschwinden aus der Seitenleiste.

### Geändert

- Fotoanalyse läuft automatisch rund um die Uhr (Prüfung alle 5 Minuten); die
  Last-Bremse (`PHOTO_ANALYSIS_AUTO_QUEUE_MAX_LOAD_FACTOR`) bleibt. Der Button
  «Analyse starten» entfällt. Duplikate und Ähnliche sind wieder eigene Tabs.
- Domain-Health-Check und Quarantäne-Aufräumen der Abgabebox laufen alle 5 statt 30
  Minuten.
- Blocktyp-Auswahl wieder mit den Gruppen Basics, Finanzen und Organisation und einer
  Mini-Vorschau pro Karte; Sitzungsnotizen (#17) hat eine eigene Vorschau. Die
  #ID-Badges bleiben.
- Die Terminliste scrollt bei jedem Tag-, Zeit- oder Zykluswechsel zur «Heute»-Linie.
- Block-Konfiguration aufgeräumt; die Zyklusauswahl in Diagramm-Blöcken ist eine
  kompakte Pill-Gruppe.

### Behoben

- PDF-Export brach mit «invalid literal for int()» ab, wenn ein Block im Editor
  gewählte Teilnehmer oder Termine (öffentliche UUID) neben aus der Vorlage
  vorbefüllten (interne ID) enthielt. Export, Anwesenheit-Speichern sowie Mandant
  klonen/importieren lösen beide Formen jetzt auf; beim Klonen und Importieren gehen
  UUID-Referenzen in Block-Snapshots nicht mehr verloren.

## [1.1.8] - 2026-10-05

Feature-Release auf 1.1.7 mit einem neuen Blocktyp «Sitzungsnotizen», mehrtägigen
Terminen als Balken im Kalender, Datumsauswahl über die Terminübersicht und einer
Korrektur der Anwesenheitsauswahl. Enthält die Migration `0101`; sie läuft beim Deploy
automatisch. Keine neuen Pflicht-Umgebungsvariablen.

### Update von 1.1.7 auf 1.1.8

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.8` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.

- Migration `0101` legt den Blocktyp `session_notes` mit der festen id 17 an. Bestehende
  Vorlagen und Protokolle bleiben unverändert. Ist die id 17 oder der Code bereits
  anders belegt, bricht sie mit einer Meldung ab, statt zu raten.
- Git-Tag und GitHub-Release entstehen erst nach erfolgreicher Promotion aller Images
  durch den Release-Workflow. Der Push dieser Vorbereitung veröffentlicht noch kein
  Release.

### Neu

- Neuer Blocktyp «Sitzungsnotizen»: zeigt die freien Notizen aus dem Sitzungspanel als
  eigenen Block im Protokoll und im PDF-Export, ohne die Sitzungs-Todos. Der Block ist
  nur drin, wenn er in einer Vorlage hinzugefügt wird; bestehende Vorlagen und
  Protokolle bleiben unverändert. Im Protokoll ist er schreibgeschützt, geschrieben wird
  weiterhin im Sitzungspanel. Migration `0101` legt den Typ (id 17) an.
- Der Kalender-Button beim Sitzungsdatum öffnet die Terminübersicht; ein Klick auf einen
  Tag übernimmt das Datum («Nächster Hock»). In der Elementvorlage Sitzungsdatum legt
  ein Tag-Filter fest, welche Termine im Kalender erscheinen (leer = alle).

### Geändert

- Monatskalender in Wochenzeilen: mehrtägige Termine laufen als durchgehender Balken
  über ihre Tage, überlappende Termine bekommen eigene Zeilen, ab der vierten Zeile
  «+N weitere».
- Die Terminübersicht startet bei der «Heute»-Linie; vergangene Termine per
  Hochscrollen. Auf dem Desktop scrollt nur die Terminliste, Kopfzeile, Toolbar und
  Tag-Leiste bleiben stehen. Beginnt ein Monat mit dem ersten kommenden Termin, steht
  die «Heute»-Linie vor dessen Monatsüberschrift.
- Beim Öffnen eines Protokolls springt die Ansicht direkt zum zuletzt aktiven bzw.
  ersten Punkt, statt auf dem Leerraum über dem ersten Punkt stehenzubleiben.
- Fotogalerie: Kacheln wieder in der Grösse vor dem Umbau (automatische Spaltenzahl,
  ca. 180px breit, schmalerer Abstand) statt fester 4/3/2 Spalten; das
  Vergrössern-Icon auf den Kacheln entfällt.
- Dateityp-Icons in der Dateiliste sind kleiner.

### Behoben

- Die Anwesenheitsauswahl im Protokoll verschwand nach dem Klick sofort wieder, weil
  die Serverantwort die interne statt der öffentlichen Teilnehmer-ID enthielt. Dieselbe
  Ursache setzte die Anwesenheit beim Neuladen eines Protokolls auf «Unentschuldigt»
  zurück.

## [1.1.7] - 2026-10-05

Feature-Release auf 1.1.6 mit zyklusbasierter Protokoll-Gruppierung, automatischem
Abgabe-Abschluss und einer neu gestalteten, metadatensensiblen Freigabeseite. Enthält
die Migration `0100`; sie läuft beim Deploy automatisch. Keine neuen Pflicht-
Umgebungsvariablen.

### Update von 1.1.6 auf 1.1.7

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.7` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.

- Migration `0100` ergänzt `share_link.share_location`/`share_capture_date`/
  `share_camera` und setzt für bestehende Links dieselbe Vorgabe wie für neue: nur das
  Aufnahmedatum geht mit, Standort (GPS) und Kamera/Gerät nicht. Bisher gingen bei
  öffentlichen Freigaben alle Metadaten ungefiltert raus; wer bei bestehenden Links
  bewusst mehr mitgeben möchte, stellt das pro Link in den Freigabe-Einstellungen um.
- Git-Tag und GitHub-Release entstehen erst nach erfolgreicher Promotion aller Images
  durch den Release-Workflow. Der Push dieser Vorbereitung veröffentlicht noch kein
  Release.

### Neu

- Die Protokoll-Liste gruppiert nach Zyklus statt einer einzigen flachen Liste: der
  aktuelle Zyklus und der unmittelbar vorherige stehen offen, ältere Zyklen stehen
  hinter «Ältere Zyklen anzeigen». Vorlagen ohne Zyklus gruppieren nach Kalenderjahr.
  Suchen/Filtern zeigt alle Treffer unabhängig vom Einklapp-Zustand.
- Diagramm-Blöcke im Protokoll können einen Zyklus relativ zum Protokolldatum wählen
  (aktueller, vorheriger, …) statt einen fest einprogrammierten Zyklus-Schlüssel –
  dieselbe Zyklus-Offset-Auswahl wie bei Abgaben.
- Abgaben können Elemente automatisch schliessen: nie, nach der ersten Abgabe oder
  sobald die maximale Dateizahl erreicht ist. «Wieder aufschalten» funktioniert
  unverändert.
- Dateien/Fotos-Tabelle zeigt ein Dateityp-Icon nach Dateiendung statt eines generischen
  Platzhalters.
- Beim Erstellen eines Freigabe-Links wählbar, welche Foto-Metadaten mitgehen: Standort
  (GPS), Aufnahmedatum, Kamera & Gerät – Vorgabe nur das Aufnahmedatum. Enthält Migration
  `0100`, die diese Vorgabe auch auf bestehende Links setzt.
- Die öffentliche Freigabeseite (`/share/<token>`) ist ohne Login erreichbar (der Token
  bleibt die einzige Authentifizierung) und neu gestaltet: Absender-Kopfzeile, Meta-Zeile
  (Anzahl, Grösse, Aufnahmezeitraum, Ablaufdatum), Masonry-Raster, Lightbox mit Blättern.
  «Alle herunterladen» liefert ein ZIP, im Auswahlmodus nur die gewählten Dateien.

### Geändert

- Terminliste, Kalender und der Termin-Dialog im neuen Design: Tag-Sidebar mit Zählern,
  Monatsgruppen mit Datumskachel und Heute-Linie, Zeitfilter Kommend/Alle/Vergangen,
  Ansicht-Menü für die Zeilenfelder (pro Browser gespeichert); Kalender als
  Vollbild-Dialog mit Tagesdetail; neuer Termin zweispaltig mit Zeitraum,
  Personen-Rollen, Tag-Chips und Zyklen.
- Transaktionsformular der Finanzen mit expliziter Einnahme-/Ausgabe-Auswahl statt
  Vorzeichen-Eingabe über den Betrag.
- Fotogalerie mit haftender Auswahlleiste und kompakteren Aktionen.

### Behoben

- Ein zweiter, schnell aufeinanderfolgender Klick in der Anwesenheitskontrolle (eine
  Person schnell durchklickend, oder zwei Personen nehmen gemeinsam Anwesenheit auf)
  überschreibt nicht mehr stillschweigend den gerade gespeicherten Status der anderen
  Person; betraf auch die Entschuldigen-Aktion im Dashboard.
- Weitertippen im Protokolltext, während ein vorheriger Save noch läuft, löst keinen
  Konflikt mehr gegen die eigene vorherige Version aus, der den gerade getippten Text
  sichtbar durch eine veraltete Serverversion ersetzt hat.
- Die Galerie-Gruppierung «Duplikate»/«Ähnliche» verifiziert vor dem Gruppieren den
  tatsächlichen Bildinhalt (Pixelvergleich), statt sich allein auf den groben
  Perceptual-Hash-Kandidatenfilter zu verlassen.
- Die Aufgaben-Tabelle ist breiter und besser lesbar.
- Die Fotogalerie ordnet Kacheln als Masonry-Raster nach dem echten Bildformat statt
  gleich hoher Zeilen; der Ladezustand zeigt einen getönten Platzhalter statt einer
  leeren Fläche.

## [1.1.6] - 2026-10-04

Wartungsrelease auf 1.1.5 mit Korrekturen an Blocktypen, Zyklus-Zuordnung von Terminen
und der Anzeige von Teilnehmernamen im Protokoll-Editor. Enthält die Migration `0098`;
sie läuft beim Deploy automatisch. Keine neuen Pflicht-Umgebungsvariablen.

### Update von 1.1.5 auf 1.1.6

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.6` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.

- Migration `0098` gleicht die Blocktyp-ids 12–16 an die festen ids des Vorlagen-Editors
  an (12 Kontostand, 13 Transaktionen, 14 Bussenliste, 15 Diagramm, 16 Ein-/Austritte).
  Auf Installationen, die aus der 1.0.0-Baseline aufgesetzt wurden, waren diese Typen
  verschoben; die Migration benennt nur die Typ-Codes um, bestehende Blöcke erhalten
  dadurch den Typ, der im Editor gewählt wurde. Auf bereits korrekten Datenbanken ist sie
  ein No-op; bei unerwarteter Belegung bricht sie mit einer Meldung ab, statt zu raten.
- Nach dem Update betroffene, bereits erstellte Protokolle kurz prüfen: Blöcke, die
  vorher als falscher Typ erschienen, zeigen nun den richtigen Typ. Ein-/Austritte-Blöcke,
  die als Diagramm gespeichert wurden, enthalten noch keine Einträge – den Punkt im
  offenen Protokoll bei Bedarf neu anlegen.
- Bestehende Zyklus-Zuordnungen von Terminen werden nicht automatisch geändert. Termine,
  die fälschlich einem späteren Zyklus zugeordnet sind, in der Terminverwaltung
  korrigieren.
- Git-Tag und GitHub-Release entstehen erst nach erfolgreicher Promotion aller Images
  durch den Release-Workflow. Der Push dieser Vorbereitung veröffentlicht noch kein
  Release.

### Geändert

- Termine werden standardmässig dem Zyklus zugeordnet, in den ihr eigenes Datum fällt –
  beim Erfassen im Protokoll, in der Terminverwaltung sowie beim Word- und CSV-Import.
  Bisher erhielten im Protokoll erfasste oder importierte Termine zusätzlich den Zyklus
  des Protokolls, wodurch z. B. rückblickend erwähnte Anlässe im neuen Zyklus auftauchten.
  Manuell gewählte Zyklen bleiben erhalten; bei einer Datumsänderung wandern nur
  unveränderte Standard-Zuordnungen mit.
- Das Termin-Popup (Terminverwaltung, Terminübersicht und Terminauswahl im Protokoll)
  zeigt die Zyklen des Termins und erlaubt, sie direkt anzupassen.
- Mehrfachauswahlen von Teilnehmern zeigen im Protokoll-Editor alle Namen statt
  „Name + N“; zu lange Listen werden mit Auslassungspunkten gekürzt, der volle Text
  steht im Tooltip.

### Behoben

- Neu angelegte Kontostand-, Transaktions-, Bussenlisten-, Diagramm- und
  Ein-/Austritte-Blöcke werden mit dem richtigen Typ gespeichert (siehe Migration
  `0098`). Zuvor erschienen z. B. Ein-/Austritte unter Finanzen und „Kein Diagramm
  ausgewählt“ statt der Ein-/Austritte. Frische Installationen erhalten die Typen
  direkt mit festen ids.
- Der Protokoll-Editor zeigt Namen auch für Teilnehmer, die nicht der Vorlage
  zugewiesen sind, statt „X ausgewaehlt“ – in Listen, Formularen, Matrix-Zellen,
  eingebetteten Blöcken und verknüpften Ereignissen.
- Nach einer Spalte gruppierte Listen fassen Einträge mit verschiedenen Personen nicht
  mehr in einer einzigen Zeile zusammen; zusammengefasste Zeilen brechen um, statt die
  Tabelle zu sprengen.
- Ein-/Austritte-Blöcke tragen im Protokoll ihre Bezeichnung statt „ENTRY_EXIT“.

## [1.1.5] - 2026-10-04

Wartungsrelease auf 1.1.4 mit Korrekturen rund um Teilnehmer-Mitgliedschaften,
historische Listen und die Protokollnummerierung im Zyklus. Keine Migrationen und
keine neuen Pflicht-Umgebungsvariablen.

### Update von 1.1.4 auf 1.1.5

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.5` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.

- Keine Datenbank-Migrationen, keine manuellen Vorbereitungsschritte.
- Git-Tag und GitHub-Release entstehen erst nach erfolgreicher Promotion aller Images
  durch den Release-Workflow. Der Push dieser Vorbereitung veröffentlicht noch kein
  Release.

### Geändert

- In aktuellen Listen werden noch verknüpfte, bereits ausgetretene Teilnehmer
  orange markiert. Der Hinweis zeigt das Austrittsdatum; dies gilt für Einzel-
  und Mehrfachverknüpfungen. Historische Ansichten behalten ihre damalige Darstellung.

### Behoben

- `[n_cycle]` zählt über alle Vorlagen, die derselben Zyklus-Definition zugeordnet
  sind (z. B. Hock und Arbeitsweekend im selben Scharjahr); Vorlagen ohne Zyklus
  zählen weiter pro Vorlage. Einschübe nummerieren offene Protokolle anderer Vorlagen
  im selben Zyklus mit um, und bei einer Kollision der Protokollnummer weicht nur die
  Nummer aus – der Titel behält den echten Rang.
- Automatische Ereignis-Blöcke in Protokollen finden ihr verknüpftes Ereignis wieder
  zuverlässig. Titel, Felder und die Auswahl bereits verwendeter Ereignisse werden
  korrekt angezeigt, statt als unbekanntes Ereignis zu erscheinen.
- Offene Protokolle aktualisieren Teilnehmerlisten sowie Ein- und Austritte nach
  Änderungen der Mitgliedschaft anhand des Protokolldatums. Erfasste Anwesenheiten,
  Notizen und ausgeblendete Einträge bleiben erhalten.
- Historische Listen zeigen die damals verknüpften Teilnehmer wieder korrekt an.
  Neue Snapshots speichern zusätzlich ihre Namen und erhalten sie auch nach einer
  späteren Umbenennung oder Löschung. Abgeschlossene Protokolle zeigen den
  eingefrorenen Stand ihrer Anwesenheitslisten.
- Die Teilnehmerauswahl berücksichtigt Ein- und Austrittsdaten: Aktuelle Listen
  verwenden das heutige Datum, Protokolle und ihre zugehörigen Eingaben das
  Protokolldatum. Der Austrittstag bleibt eingeschlossen; danach stehen ausgetretene
  Teilnehmer nicht mehr zur Auswahl. Bestehende Verknüpfungen bleiben sichtbar.

## [1.1.4] - 2026-10-04

Wartungsrelease auf 1.1.3 mit vollständiger Mehrsprachigkeit (Deutsch/Englisch/
Französisch/Italienisch), einem Design- und einem Usability-Audit sowie mehreren
Sicherheits- und Kollaborations-Fixes. Enthält die Migration `0097`; sie läuft beim
Deploy automatisch. Für das Update von 1.1.3 sind keine neuen Pflicht-Umgebungsvariablen
nötig.

### Update von 1.1.3 auf 1.1.4

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.4` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.

- Migration `0097` ergänzt `app_user.preferred_language` nachträglich bei bereits
  laufenden, inkrementell migrierten Installationen, auf denen die Spalte trotz
  aktueller `sql/baseline_schema.sql` noch fehlte (Query-Fehler auf praktisch jedem
  authentifizierten Request). Prüft per Inspector, ob die Spalte schon existiert, ist
  also auch auf frisch per `baseline_schema.sql` initialisierten Datenbanken sicher.
  Keine manuellen Vorbereitungsschritte.
- `deploy.sh` erstellt Traefik beim ersten Deploy mit dieser Version einmalig neu (kurze
  Unterbrechung von wenigen Sekunden), weil sich `infra/traefik/traefik.yml` geändert
  hat (siehe unten).
- Git-Tag und GitHub-Release entstehen erst nach erfolgreicher Promotion aller Images
  durch den Release-Workflow. Der Push dieser Vorbereitung veröffentlicht noch kein
  Release.

### Neu

- **Vollständige Internationalisierung (i18n)** von Hauptapp, Platform-Admin und
  Abgabebox mit next-intl: Deutsch (Default), Englisch, Französisch, Italienisch.
  Zentrale Locale-Konfiguration in `i18n/locales.json` (siehe `CLAUDE.md`, Abschnitt
  „Internationalisierung / i18n"), Sprachauswahl in den Benutzereinstellungen,
  persistente Präferenz (`app_user.preferred_language` + `hocx_locale`-Cookie) und
  automatische CI-Prüfung auf Übersetzungs-Vollständigkeit, hart codierte UI-Texte und
  fehlerhafte Key-Auflösung zur Laufzeit.
- Echter Upload-Fortschritt im Galerie-Upload-Dialog: Fortschrittsbalken pro Datei
  (gesendete/gesamte Bytes), Prozentanzeige am Upload-Button, animierte Anzeige vor dem
  ersten Fortschrittsereignis und während der Server den Upload entgegennimmt.
- Gemeinsames Action-Icon-Set (`components/ui/action-icons.tsx`) für
  Bearbeiten/Löschen/Schliessen/Plus/Kopieren statt roher Unicode-Zeichen und
  duplizierter Inline-SVGs; `mini-menu` als eigenständiger, in `DESIGN.md`
  dokumentierter Baustein.

### Geändert

- Primäre Seitenaktion durchgängig auf `button-primary` vereinheitlicht (betraf
  mehrere Listen-/Manager-Seiten, die bisher `button-secondary` zeigten).
- Lösch-Terminologie vereinheitlicht ("Löschen" statt "Entfernen" bei echten
  Löschvorgängen, Bestätigungstexte auf Standardformel).
- Vorlagen-Detailseite und ihre Feldlabels lokalisiert und an die Struktur der
  Schwesterseite `/templates` angeglichen.
- Finanzen-Seite: fehlender Mobile-Breakpoint behoben (einspaltiges Layout ≤900px,
  scrollende Transaktionstabelle ≤640px statt Viewport-Überlauf).
- Protokoll-erstellen-Dialog: Namensvorschau beschriftet, Platzhalter aufgelöst statt
  rohe `{n}`/`{date:...}`-Syntax zu zeigen; Dashboard-CTA „+ Neues Protokoll" öffnet den
  Dialog jetzt direkt statt nur zur Liste zu navigieren.
- Natives `required` (englische Browser-Validierungsmeldung) durch disabled-
  Speichern-Button ersetzt (Benutzer-erstellen-Formulare, Tenant- und
  Platform-Admin-Variante).
- „ClamAV Online/Offline"-Chip durch Klartext „Virenprüfung aktiv/offline" ersetzt;
  Offline-Hinweistext bei der Protokoll-Kollaboration erklärt jetzt, dass Änderungen
  trotzdem automatisch gespeichert werden.
- Autofokus beim Öffnen eines Protokolls nur noch bei expliziten Sprungaktionen
  (Navigation/Tastatur/Suche), nicht mehr beim passiven Laden/Wiederherstellen der
  Scroll-Position.
- Nav-Label fr/it gekürzt (Organisation/Organizzazione), Sprachauswahl-Dropdown im
  Seitenkopf der Abgabebox nach denselben Tokens gestylt wie das Haupt-App-Select.

### Behoben

- `deploy.sh` erstellt Traefik neu, wenn sich `infra/traefik/traefik.yml` geändert hat.
  Bisher lief Traefik nach einem Update mit der alten statischen Konfiguration weiter
  (u. a. 60-s-`readTimeout`), wodurch grosse Galerie-Uploads mit «Bad Gateway» abbrachen.
- **Protokoll-Kollaboration** war über vier Bugs zusammen unzuverlässig: Der
  Kollaborations-Websocket liess nur die statische Haupt-Domain zu, nie eine
  Mandanten-eigene Custom-Domain (sofort „Offline"); Todo-/Bild-Updates wurden
  serverseitig immer abgelehnt, weil nur der übergeordnete Block sperrbar ist;
  Anwesenheits-Klicks verliessen sich auf ein Fokus-Event, das bei einem Button-Klick
  nicht in jedem Browser (v. a. Safari) auslöst; die „Status & Zusammenarbeit"-Kachel
  zählte auch ausgeblendete oder zum Löschen vorgesehene Anwesenheits-Blöcke.
- Protokoll-Suche: Sprung zum gewählten Kapitel landete nicht mehr korrekt, weil der
  Scroll-Spy den programmatischen Smooth-Scroll abbrach; ein Treffer auf das bereits
  aktive Kapitel scrollt jetzt ebenfalls.
- **Zentrale Fehlererfassung:** mehrere Stellen, an denen unerwartete Backend-Fehler
  nie in `system_error_log` landeten, geschlossen — u. a. ein falscher `source`-Wert in
  den Wartungs-Loops, der an der DB-Constraint scheiterte und sämtliche
  Wartungs-Loop-Fehler lautlos verwarf, sowie fehlendes zentrales Logging in
  WebSocket-Hintergrund-Tasks und weiteren Hintergrund-Diensten.
- `MISSING_MESSAGE`-Laufzeitfehler durch falschen Übersetzungs-Namespace behoben
  (Haupt-App-Breadcrumb, Protokoll-Vorlagen-Platzhaltervorschau); neuer
  `check-i18n-key-resolution.py`-CI-Guard verhindert ein Wiederauftreten.
- Fehlende Migration für `app_user.preferred_language` ergänzt — fehlte real auf
  bereits laufenden, inkrementell migrierten Datenbanken.
- **Sicherheitsaudit vom 30.09.2026:** `require_feature("custom_domain")` gate nur
  das Anlegen/Verifizieren einer Custom-Domain, nicht deren fortlaufenden Betrieb —
  nach Entzug des Features blieb eine bereits aktive Domain unbegrenzt geroutet;
  Regenerate-Aufruf, Health-Check-Loop und Login-Bridge prüfen das Feature jetzt
  zusätzlich laufend. Dependency-Updates: Next.js 16.2.12 → 16.3.6 (Out-of-Band-
  Sicherheitsupdate), `starlette` explizit auf `>=1.0.1` gepinnt (CVE-2026-48710),
  PyJWT 2.10.1 → 2.12.0, transitive `nanoid`-Schwachstelle in beiden Frontends per
  `npm audit fix` behoben.
- Admin-Mandanten-Einstellungen: Hooks-Reihenfolge-Crash im Speicher-Tab behoben
  (`useTranslations` wurde nach einem frühen `return null` aufgerufen).

## [1.1.3] - 2026-09-27

Wartungsrelease auf 1.1.2 mit Feature-Gating und Preiskatalog im Plattform-Admin,
mandantenübergreifendem Fotoalben-Teilen und mehreren Sicherheits-Fixes an der
Abgabebox. Enthält die Migrationen `0084` bis `0096`; sie laufen beim Deploy
automatisch. Für das Update von 1.1.2 sind keine neuen Umgebungsvariablen nötig.

### Update von 1.1.2 auf 1.1.3

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.3` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.

- Migrationen `0084` bis `0096` ergänzen Feature-Gating, Preiskatalog, Speicher-Zusatzpakete,
  Freigabe-Links und mandantenübergreifendes Fotoalben-Teilen. Alle sind additiv oder
  backfillen bestehende Mandanten automatisch (Finanzen, Abgabebox und eigene Domain
  bleiben für alle bisherigen Mandanten freigeschaltet); keine bricht bei bestehenden
  Daten ab, es sind keine manuellen Vorbereitungsschritte nötig.
- Migration `0088` setzt ein manuell erweitertes Speicherkontingent zurück, wenn es über
  der neuen automatischen Berechnung aus Plan und Zusatzpaketen lag; ein manuell
  verringertes Kontingent bleibt unverändert. Das lässt sich nicht rückgängig machen.
- Das Backend-Speicherlimit (`mem_limit`) steigt in den mitgelieferten Compose-Dateien
  von 1024 MB auf 6144 MB (Spielraum für Galerie-Uploads und Bildverarbeitung) und wird
  beim Update automatisch übernommen; der Host braucht entsprechend freien Arbeitsspeicher.
- Der Galerie-Upload-Router in Traefik puffert Anfragen nicht mehr vollständig, sondern
  streamt direkt zum Backend, das die bisherige Obergrenze jetzt selbst durchsetzt.
- Vor dem Update das Datenbankbackup prüfen.
- Git-Tag und GitHub-Release entstehen erst nach erfolgreicher Promotion aller Images
  durch den Release-Workflow. Der Push dieser Vorbereitung veröffentlicht noch kein Release.

### Neu

- **Feature-Gating und Preiskatalog im Plattform-Admin:** Mandanten lassen sich einzelne
  Funktionen (aktuell Finanzen, Abgabebox, eigene Domain) unabhängig von Rollen zu- oder
  abschalten. Neuer Preiskatalog mit Plänen (Monats-/Jahrespreis, Nutzer-/Speicherlimits),
  Rabatt in Prozent und interner Notiz pro Mandant sowie Abo-Zuweisung im Adminportal.
  Bestehende Mandanten wurden beim Umstieg automatisch auf ihren bisherigen Funktionsumfang
  freigeschaltet.
- **Speicher-Zusatzpakete:** zusätzlich zum Plan-Kontingent einzeln zubuchbare
  Speicherpakete pro Mandant; das Gesamtkontingent wird automatisch aus Plan und Paketen
  berechnet.
- **Fotoalben teilen:** Alben lassen sich mit anderen Mandanten teilen (Einladen per
  Mandanten-ID, Annehmen/Ablehnen), auch automatische Zyklus- und Abgabe-Alben. Neu
  hinzukommende Fotos in einem geteilten Album sind erst nach manueller Freigabe für den
  Partner-Mandanten sichtbar; manuell hinzugefügte Fotos sind sofort geteilt. Name,
  Profilbild und Teilnehmerzahl eines anderen Mandanten werden erst nach gegenseitig
  angenommener Freigabe angezeigt, nicht schon bei offener Anfrage.
- **Freigabe-Links:** öffentliche, tokenbasierte Download-Links ohne Login für einzelne
  Dateien oder ein ganzes Album, verwaltet unter «Freigabe-Links» mit eigener öffentlicher
  Download-Seite.
- Neuer Dialog «Fotos hinzufügen» für Alben: Mehrfachauswahl nach Datumsgruppe,
  «Alle auswählen», Filter und Suche über Tags, Termin, Protokoll oder Abgabe.
- Ctrl+F Kapitel- und Volltextsuche im Protokoll-Editor.
- Elemente lassen sich im Protokoll-Editor mit allen Blöcken duplizieren.
- Foto-Viewer: mit den Tasten J/L zwischen Bildern wechseln.

### Geändert

- **Abgabebox und eigene Domain sind jetzt eigene Feature-Gates** statt immer freigeschaltet;
  bestehende Mandanten behalten beim Umstieg automatisch den Zugriff.
- Manuelles Speicherkontingent-Feld im Adminportal wieder entfernt: Das Kontingent ergibt
  sich automatisch aus Plan und Speicher-Zusatzpaketen.
- Überarbeiteter Teilen-Dialog für Fotoalben: Vorschaukarte des gefundenen Mandanten,
  Statusliste «Geteilt mit», Entfernen bzw. Zurückziehen einer Freigabe.
- Mandanten-ID ist in den Mandanten-Einstellungen sichtbar.
- Protokollmenü vereinfacht; PDFs werden beim Öffnen eines Protokolls automatisch neu
  erstellt.
- Element-Anlegen-Popup an die neue Designvorlage angeglichen (Zyklus-Platzhalter-Karte,
  vereinfachtes Blocktyp-Raster, ergänzte Einstellungsabschnitte für Bild, Sitzungsdatum
  und Bussenliste).
- Modal-Schliessen ist durchgängig ein Icon-Button statt eines Text-Buttons; Auswahl-Popups
  (Teilnehmende, Terminverwaltung, strukturierte Listen) speichern jede Änderung sofort
  statt über einen «Auswahl übernehmen»-Button.
- Letztes rohes Datumsfeld (Todo-Export-Filter) durch den einheitlichen `DateInput` ersetzt.
- Admin-Navigation: Das «Neu»-Badge ist komplett entfernt.
- Redundante Inline-Styles am Zeitraum-Filter entfernt.

### Behoben

- **Sicherheitsaudit vom 24.09.2026:** Die Abgabebox prüfte das Speicherkontingent eines
  Uploads nur gegen eine globale Konstante statt gegen das tatsächliche Mandantenkontingent;
  ein Mandant auf einem kleineren Plan konnte sich darüber kostenlosen Zusatzspeicher bis zur
  globalen Obergrenze verschaffen. Geprüft wird jetzt der jeweils kleinere der beiden Werte.
  Ausserdem prüfte die Domain-Aktivierung das Feature-Gate für eigene Domains nicht wie das
  Anlegen, sodass eine bereits angelegte Domain nach Entzug des Features weiterhin aktiviert
  werden konnte.
- **Galerie-Upload blieb dauerhaft auf «queued» hängen:** Periodische Hintergrundschleifen
  (u. a. der Galerie-Upload-Ingest) nutzten Advisory Locks, die mit Connection-Pooling
  unsicher sind; betroffen waren auch Start-Locks und die Quarantäne-Bereinigung der
  Abgabebox.
- Escape-Zuständigkeit für Modals, Popups und Auswahlmenüs vereinheitlicht.
- Die Protokollliste aktualisiert sich beim Zurücknavigieren im Browser.
- Backend-Reload: Parser-Worker werden jetzt sauber heruntergefahren.
- Admin-Mandantenliste: Der `plan`-Filter griff bei direktem Routenaufruf fälschlich als
  Text statt als leerer Filter.

## [1.1.2] - 2026-09-22

Wartungsrelease auf 1.1.1 mit Verbesserungen an Fotos, Word-Import und Elementeditor
sowie automatischen GitHub-Releases. Enthält Migration `0083`; sie läuft beim Deploy
automatisch. Für das Update von 1.1.1 sind keine neuen Umgebungsvariablen nötig.

### Update von 1.1.1 auf 1.1.2

Nach Veröffentlichung der Release-Images `HOCX_VERSION` in `.env` auf `v1.1.2` setzen,
dann `./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` ausführen.
Wer von einer älteren Version kommt, beachtet zusätzlich die Upgrade-Hinweise zu
1.1.0 und 1.1.1 weiter unten.

- Migration `0083_photo_capture_event_link` ergänzt das optionale EXIF-Aufnahmedatum
  samt Index in `stored_file` und das Kennzeichen `event_auto_linked` in `gallery_image`.
  Bestehende Fotos und manuelle Terminzuordnungen bleiben erhalten; vorhandene
  Zuordnungen werden als manuell behandelt.
- EXIF-Aufnahmedaten werden bei neuen Galerie-Uploads gespeichert. Bestehende Fotos
  werden nicht nachträglich ausgelesen; ohne gespeichertes Aufnahmedatum gilt das
  Upload-Datum. Die Migration ordnet alte Fotos nicht automatisch Terminen zu.
  Die Zuordnung erfolgt bei neuen Uploads sowie beim Anlegen oder Ändern von Terminen.
- Vor dem Update das Datenbankbackup prüfen. Ein Image-Rollback nimmt die Migration
  nicht zurück; die zusätzlichen Spalten sind mit 1.1.1 kompatibel. Für eine vollständige
  Wiederherstellung des vorherigen Datenstands gilt der Backup-Ablauf im RUNBOOK.
- Git-Tag und GitHub-Release entstehen erst nach erfolgreicher Promotion aller Images
  durch den Release-Workflow. Der Push dieser Vorbereitung veröffentlicht noch kein Release.

### Neu

- Fotos werden nach Aufnahmedatum gruppiert und beim Upload automatisch passenden
  Terminen zugeordnet, auch innerhalb mehrtägiger Termine. Manuelle Zuordnungen haben Vorrang.
- Die Galerie trennt «Duplikate» und «Ähnliche» mit unterschiedlichen Ähnlichkeitsschwellen;
  ganze Datumsgruppen lassen sich gemeinsam auswählen.
- Im Vorlageneditor können neue Elemente direkt aus der Elementauswahl angelegt werden.
- Nach erfolgreicher Promotion aller Container-Images wird automatisch ein GitHub-Release
  mit dem Changelog der Version und einem Git-Tag auf dem getesteten Commit veröffentlicht.
- Die Versionsnummer auf der Login-Seite öffnet den zugehörigen GitHub-Release mit
  Changelog in einem neuen Tab; Entwicklungs- und Teststände verlinken die Release-Übersicht.

### Geändert

- Die Foto-Qualitätsbewertung gewichtet gute Porträts stärker.
- Galerie-ZIP-Uploads haben grosszügigere Grössenlimits statt der bisherigen 5-GiB-Grenze;
  Speicherkontingente und Schutzgrenzen für Archive bleiben wirksam.
- Der Elementdialog ist zweispaltig und breiter, die Termin-Zeitfenster sind übersichtlicher.
  Ausgewählte Terminfelder erscheinen direkt als Tabellenzeilen; Beschreibungsfelder im
  Elementdialog entfallen.
- Abgaben können Apple-Dateiformate (`.pages`, `.key`, `.numbers`, `.heic`, `.heif`) zulassen.
- Bestätigte Textabschnitt-Zuordnungen werden bei späteren Word-Importen wiederverwendet,
  auch wenn Überschrift und Elementname unterschiedlich lauten.
- Beim Nachladen von Fotos zeigt die Galerie eine dezente, auf den Fotobereich begrenzte
  Ladeanimation. Überflüssige Upload-Hinweise wurden entfernt.

### Behoben

- Die Protokollliste aktualisiert sich beim Zurücknavigieren nach einem Word-Import.
- FriendlyCaptcha-Fehlerantworten werden auch bei HTTP-Fehlerstatus ausgewertet.
- Der Link «Protokoll ansehen» und Datums-Schaltflächen im Word-Import verwenden die
  vorgesehenen Schaltflächen- und Hover-Stile.

## [1.1.1] - 2026-09-21

Wartungsrelease auf 1.1.0 mit iPhone-Foto-Support, manuellen Abgaben, Zyklusfilter für
Abgaben, Duplikaterkennung beim Upload und mehreren Fixes. Enthält die Migrationen `0079`
bis `0082`; sie laufen beim Deploy automatisch. Manuelle Schritte sind nur nötig, wenn
`FRIENDLY_CAPTCHA_VERIFY_URL` von Hand gesetzt wurde (siehe unten). Wer direkt von 1.0.x
kommt, folgt zusätzlich dem Abschnitt «Update von 1.0.x auf 1.1.0».

### Update von 1.1.0 auf 1.1.1

`HOCX_VERSION` in `.env` auf `v1.1.1` setzen, dann `./scripts/update_deploy_code.sh` und
`./scripts/deploy.sh <test|prod>`. Zu beachten:

- Das Backend-Image enthält neu `ffmpeg` und `pillow-heif`; es kommt mit dem Release-Image,
  ein lokaler Build ist nicht nötig.
- Die Abgabebox prüft das CAPTCHA jetzt gegen `https://api.friendlycaptcha.com/api/v1/siteverify`.
  Wer `FRIENDLY_CAPTCHA_VERIFY_URL` in `.env` von Hand auf den alten v2-Endpunkt gesetzt hat,
  muss die Zeile entfernen oder anpassen, sonst schlägt jede Prüfung weiterhin fehl.
- Migration `0079` gibt der eingeschränkten Rolle `hocx_abgabebox` Lesezugriff auf einzelne
  Spalten von `cycle_config` und `event_cycle` (für den Zyklusfilter der öffentlichen
  Abgabebox). Sie ergänzt nur, entzieht nichts.

### Neu

- **iPhone-Fotos (HEIC/HEIF) und Live Photos in der Galerie:** Der Upload nimmt HEIC/HEIF an
  (auch in ZIPs) und speichert sie als JPEG – Aufnahmedatum, Kamera, Ausrichtung und
  Farbprofil bleiben erhalten, das HEIC-Original wird nicht aufbewahrt. Wird zu einem Bild
  ein gleichnamiges `.mov`/`.mp4` mitgeschickt (`IMG_1234.HEIC` + `IMG_1234.MOV`, so liefert
  es der iPhone-Export), gilt es als Live Photo: der Clip wird zu einem kleinen H.264-MP4
  umgerechnet und in der Galerie beim Hovern über dem Bild abgespielt (im Viewer zusätzlich
  per «LIVE»-Knopf). Im Viewer wählt man bei «Herunterladen», ob man das Bild (JPEG), das
  Video (MP4) oder beides (ZIP mit gleichnamigen Dateien) bekommt. Der Clip ist kein eigenes Foto, zählt aber zum Speicher und wird mit dem
  Bild gelöscht (Migration `0081`). Das Backend-Image enthält dafür `ffmpeg` und
  `pillow-heif`. Nicht abgedeckt: die öffentliche Abgabebox, Android-Motion-Photos und
  ProRAW (DNG).
- **Manuelle Abgaben:** Neben «Termine» und «Liste» gibt es die Verknüpfung «Manuell» – ein
  einzelnes Abgabefeld ohne Bezug zu Terminen oder Listen, optional mit Stichtag (Migration
  `0080`). In der Abgabebox erscheint es als einzelnes Element mit dem Titel der Abgabe.
- **Abgabe erstellen/bearbeiten neu gestaltet:** Aufbau wie der Todo-Editor mit Titel im Kopf,
  Verknüpfung als Karten, Dateitypen als Chips und einer Seitenleiste mit öffentlichem Link,
  Erreichbarkeit und einer Zusammenfassung, wie sich die Abgabe verhält.
- **Zyklusfilter für Abgaben nach Terminen:** Eine Abgabe kann auf Termine eines Zyklus
  eingeschränkt werden (Zyklus-Konfiguration plus Versatz: `0` = aktueller, `-1` = voriger
  Zyklus usw., Migration `0079`). Eine Zyklus-Konfiguration, die noch von einer Abgabe
  verwendet wird, lässt sich nicht löschen; Mandanten klonen übernimmt die Zuordnung. Die
  öffentliche Abgabebox wertet den Filter selbst aus (nur lesender Zugriff auf `cycle_config`
  und `event_cycle`).
- **Leerzustände auf allen Listenseiten:** Dashboard, Protokolle, Todos, Bussen, Finanzen,
  Statistiken, Listen, Teilnehmende, Termine, Abgaben, Fotos, Dateien, Benutzer und
  Dokumentvorlagen zeigen ohne Daten eine erklärende Startansicht mit direkter Aktion.
  Neu dabei: «Busse erfassen» (damit «+ Busse» funktioniert), «Rollen erklären» in der
  Benutzerverwaltung und «Standard-Layout verwenden» bei den Dokumentvorlagen. Filter und
  Kopfzeilen-Knöpfe erscheinen erst, wenn Daten vorhanden sind.
- **Duplikaterkennung vor dem Scan** (Migration `0082`): Byteidentische Dateien werden in der
  App (Dokumente, Fotos, Word-Import) vor Virenscan und Verarbeitung als Duplikat gemeldet.
  Bei konvertierten Dateien (z. B. HEIC → JPEG) zählt der Hash des Originals. Die öffentliche
  Abgabebox überspringt Duplikate desselben Abgabe-Elements still und bestätigt den Upload
  normal. Gleichzeitige Uploads werden pro Mandant über PostgreSQL-Sperren serialisiert, so
  dass auch parallel abgeschickte Kopien nur einmal gespeichert werden.

### Geändert

- **Dokumentvorlagen-Seite neu gestaltet:** Layouts und Bausteine-Bibliothek mit Kartenlayout,
  Liste/Editor-Aufteilung, Reitern im Editor und kompakten Auswahlkarten; der Upload-Dialog
  für Bausteine ist zweispaltig mit Slot-Auswahl, Ablagefläche und Bibliotheks-Übersicht.
- Ein hochgeladenes Mandantenlogo wird in der Seitenleiste angezeigt.
- Word-Import-Assistent: Der Feldname, der eine Zeile rot hält, ist rot umrandet und mit
  Hinweistext sowie einer Zusammenfassung offener Felder markiert; nicht zugeordnete Namen
  heissen «– nicht zugeordnet –» statt «Keinen verknüpfen».
- Matrix-Designer: native Auswahlfelder sehen aus wie die übrigen Dropdowns.
- Speicher-Seite: Abstände der Kennzahlenkarten und der Aufschlüsselung korrigiert.

### Behoben

- **Abgabebox-CAPTCHA:** Die Lösung wurde gegen den v2-Endpunkt geprüft, obwohl das Widget
  FriendlyCaptcha v1 ist; jede Prüfung schlug mit 404 fehl, das Widget lud endlos neu und der
  Sicherheitscheck wurde nie abgeschlossen. Der Standard zeigt jetzt auf `/api/v1/siteverify`;
  abgelehnte Prüfungen werden mit Status, Fehlern und URL protokolliert.
- **Automatisch erzeugtes Folgeprotokoll:** Es wurden interne Zahlen-IDs statt öffentlicher
  UUIDs an die Validierung übergeben (Fehler bei `template_id` und `event_id`). Die
  konfigurierte Folgevorlage wird aus ihrer öffentlichen UUID aufgelöst (alte Zahlenwerte
  gehen weiterhin).
- Datei-Uploads, die mit einem Abgabe-Element verknüpft sind, zählen jetzt als Abgabe.
- Fotos: Ähnliche Fotos öffnen im Betrachter, das Album-Cover lässt sich nicht mehr
  versehentlich ziehen, und Albumtitel bleiben in allen Designs lesbar.
- Frontend: Runtime-Konfiguration und Theme-Skript stehen als normale `<script>`-Tags im `<head>`;
  die React-19-Warnung «Encountered a script tag while rendering React component» entfällt.
- Galerie-Upload: Ein Duplikat-Ergebnis geht auch dann genau einmal an die Oberfläche, wenn
  der Job vor der ersten Statusabfrage fertig ist.

## [1.1.0] - 2026-09-19

Zweite stabile Version. Sie enthält alle seit 1.0.0 gemergten Fixes und
Hardening-Massnahmen sowie die unten aufgeführten neuen Funktionen. Vor dem Update bitte die
mit **Achtung beim Update** markierten Punkte lesen (Migrationen `0064` bis `0078`).

### Update von 1.0.x auf 1.1.0

Ablauf auf jedem Host (Test wie Prod): `HOCX_VERSION` in `.env` auf `v1.1.0` setzen, dann
`./scripts/update_deploy_code.sh` und `./scripts/deploy.sh <test|prod>` (oder
`update_deploy_code.sh --deploy`). `deploy.sh` erledigt dabei alles Weitere selbst:

- **`.env` wird migriert** (`scripts/lib/env_migrate.sh`, Sicherung als `.env.bak-<Zeitstempel>`):
  `PHOTO_WORKER_DB_PASSWORD` und `PHOTO_WORKER_DATABASE_URL` werden neu erzeugt (eigene
  DB-Rolle `hocx_photo_worker`, Migration `0067`), die entfernte Variable `TRAEFIK_WEB_DOMAIN`
  wird gelöscht. Vorhandene Werte bleiben unverändert.
- **`storage-local/thumbnails`** wird angelegt und für den Backend-Benutzer (Gruppe 5001)
  freigegeben; der neue Dienst `photo-analysis-worker` wird signaturgeprüft, gestartet und
  in Smoke-Checks und Rollback einbezogen.
- **Migration `0078` (ein Konto = ein Mandant)** bricht ab, wenn Konten mit mehr als einer
  aktiven Mandanten-Mitgliedschaft oder ganz ohne Mandant existieren; die Datenbank bleibt
  dann unverändert und die alte Version läuft weiter. Entweder vorher bereinigen oder
  `HOCX_SINGLE_TENANT_RESOLUTION=auto` in `.env` setzen (behält je Konto die Mitgliedschaft
  des Standard-Mandanten, sonst die höchste Rolle; Konten ohne jeden Mandanten werden
  **gelöscht**). Das Backup vor dem Update liegt in `backups/`.
- Nur **Test**: Nach dem Deploy wird der Demo-Mandant "Jubla Sonnenberg" neu aufgebaut.
  Optional kann `DEMO_TOTP_SEED` in `.env` gesetzt werden.
- Der Rollback startet die vorherigen Images, macht Datenbankmigrationen aber nicht rückgängig;
  ein Zurück auf 1.0.x nach erfolgreicher Migration braucht das Backup (RUNBOOK Abschnitt 5).

### Geändert

- **Ein Konto gehört genau einem Mandanten** (Migration `0078_single_tenant_users`): Die
  Mehr-Mandanten-Mitgliedschaft ist entfernt - inklusive Mandantenwechsel, Standard-Mandant
  und `POST /api/auth/select-tenant`. Mandant und Rolle stehen direkt am Benutzer
  (`app_user.tenant_id`/`role_id`); die Tabellen `user_tenant_role` und `user_role` sowie
  `app_user.default_tenant_id` entfallen. Wer in mehreren Vereinen arbeitet, braucht pro
  Verein ein eigenes Konto. Folgen:
  - Ein Mandanten-Admin hat volle Hoheit über die Konten seines Mandanten und kommt an keine
    Konten anderer Mandanten heran (löschen, Passwort/E-Mail/Rolle ändern). Das schliesst die
    Lücke, dass ein Admin über einen gemeinsam genutzten Account fremde Mandanten treffen konnte.
  - Der letzte aktive Admin eines Mandanten kann weder herabgestuft noch deaktiviert oder
    gelöscht werden (bisher nur Herabstufen/Entfernen).
  - Benutzer zusammenführen geht nur noch innerhalb eines Mandanten. Ein Teilnehmer-Login mit
    einer E-Mail-Adresse, die bereits ein Konto eines anderen Mandanten besitzt, wird mit
    Fehler 409 abgelehnt.
  - Platform-Admin-Panel: Benutzer werden beim Anlegen einem Mandanten zugeordnet, danach ist
    der Mandant fest. In den Mandanten-Einstellungen entfällt "Benutzer hinzufügen"; "Entfernen"
    heisst "Löschen" und löscht das Konto.
  - Mandanten klonen kopiert keine Benutzer mehr (der Klon startet ohne Konten, alle
    Benutzerverweise auf kopierten Zeilen werden zurückgesetzt). Export-Format Version 3
    enthält nur die Benutzer des exportierten Mandanten; der Import liest Version 2 und 3 und
    übernimmt keine E-Mail-Adresse, die auf der Zielinstallation schon in einem anderen
    Mandanten existiert (Warnung statt Verknüpfung).
  - Sitzungs-Cookies aus der Zeit davor bleiben gültig; ihr `tenant_id`-Anspruch wird ignoriert.
  - **Achtung beim Update:** Die Migration bricht ab, solange Konten mit mehr als einer aktiven
    Mandanten-Mitgliedschaft (oder ganz ohne Mandant) existieren, und listet sie auf. Entweder
    vorher bereinigen oder mit `alembic -x single_tenant_resolution=auto upgrade head` je Konto
    die Mitgliedschaft des Standard-Mandanten (sonst die höchste Rolle) behalten und die
    übrigen verwerfen. `-x seed_demo=true` (Dev/E2E/CI) löst automatisch auf.

- **Navigation neu gegliedert**: Die Seitenleiste ist in Dashboard / Arbeiten / Stammdaten /
  Konfiguration / Administration gruppiert, die Einzel-Gruppe "Tools" entfällt (`/tools`
  leitet auf die Import-Warteschlange um). Zusammengehörige Seiten (Dashboard + Statistiken,
  Konten + Bussen, Vorlagen + Elemente + Dokument-Layouts, Dokumente + Fotos) haben eine
  Tab-Leiste. Routen und Rollenprüfungen bleiben unverändert.
- **Einheitliches Design-System**: Gemeinsame Design-Tokens (`design/tokens.css`) für Hauptapp
  und Abgabebox, verbindliche Regeln in `design/DESIGN.md` und ein Prüfskript
  (`scripts/check-design-rules.py`), das in der CI läuft. Überarbeitet wurden unter anderem
  Todo-Editor, Konto-Dialog, Benutzer-Bearbeitung, Listen-Seitenleiste, Abgaben-Zuordnungen
  und alle Tabellen (gemeinsame maximale Breite).
- **Einheitliche Upload-Pipeline**: Protokollbilder, Galerie- und Word-Import-Uploads teilen
  sich Virenprüfung, Prüfsumme und Vorschaubilder sowie eine gemeinsame Nachprüfungsschleife.
  Die Lock-IDs aller Hintergrundschleifen liegen zentral in `app.core.background_loops`.
  Im Platform-Admin-Panel zeigt die neue Seite "Datei-Pipeline" den Prüfstatus je Datei.
- Dateien-, Vorschau- und Tag-URLs verwenden durchgängig die öffentliche UUID statt interner
  Zahlen-IDs.

### Hinzugefügt

- **Fotos-Galerie**: direkter Bild-Upload (einzelne Dateien oder ZIP-Archive) auf der
  "Dateien"-Seite, unabhängig von Protokoll/Word-Import/Abgabebox. Mit Tags,
  Duplikat-Warnung (Perceptual Hash) und Vorschaubildern.
- **Dateien-Upload**: Dokumente (PDF, Word/Excel/PowerPoint, OpenDocument, RTF, Text/CSV,
  ZIP) lassen sich direkt auf der "Dateien"-Seite hochladen - gleicher Upload-Dialog wie bei
  den Fotos (Drag & Drop, Warteschlange, Tags, Virenprüfung). Optionaler Bezug zu einem
  Termin, Abgabe-Element oder Zyklus, der in der Spalte "Bezug" erscheint.
  Bei einem Abgabe-Element gelten für Datei- und Foto-Uploads die Dateiregeln der Abgabe
  (erlaubte Dateitypen, maximale Dateigrösse, maximale Anzahl Dateien pro Element - inklusive
  der bereits über die Abgabebox eingereichten Dateien).
- **Speicherkontingent**: Mandanten-Speichernutzung im Adminportal einsehbar, mit pro
  Mandant konfigurierbarem Limit (Speicherkontingent-Verwaltung, eigene Storage-Seite).
- **Word-Import-Verbesserungen**: Matrix-Spalten-Zuordnung für Tabellen mit variablen
  Spalten, Unterstützung für mehrtägige Termine (Zeiträume statt Einzeldatum), sowie
  eine "zuletzt gewählte Vorlage", die beim nächsten Öffnen des Import-Assistenten
  automatisch vorausgewählt wird.
- **Tenant-Export/Import-Erweiterungen**: verifizierte Custom-Domains,
  Fotos-Galerie-Zuordnungen und die Word-Import-Vorlagen-Fremdschlüssel-Referenz
  werden jetzt mitexportiert/-importiert.
- **Tabellen-Snapshot-Funktion**: Zeilen einer "Zeile aus Liste"-Tabellenzeile können
  auf "Historische Daten verwenden" umgestellt werden - die Zeile zeigt dann die
  eingefrorenen Werte des Zyklus, in den das jeweilige Protokoll fällt, statt immer
  die aktuellen Live-Daten des verknüpften Listeneintrags.
- **Fotos/Dateien-Neugestaltung**: eigenständige "Fotos"-Seite mit nach Datum
  gruppierter Galerie (inkl. Zyklus-/Termin-/Protokoll-Kontext je Datumsgruppe),
  Mehrfachauswahl mit Sammelaktionen (Album, Tags, Best-of, Löschen), ein
  Vollbild-Fotobetrachter mit Analyse-Kennzahlen (Schärfe/Belichtung/
  Gesichtsqualität), ein mandantenweiter Analyse-Fortschrittsbalken, ein
  "Ähnliche"-Tab zur Serien-Bereinigung ("Nur beste behalten") sowie ein
  "Alben"-Tab mit Cover-Collage und Foto-/Best-of-Zahlen pro Album. Die
  "Dateien"-Seite zeigt jetzt Dokumente/Fotos/Speicher-Kennzahlen und eine
  Tabellenansicht statt der bisherigen Kachelliste.
- **Abgabe-Links**: Die öffentliche Abgabebox ist nur noch über einen Link mit zufälligem
  Schlüssel erreichbar (`<abgabebox-domain>/<schlüssel>`), nicht mehr über den
  Mandanten-Slug. Unter *Abgaben → Links* lassen sich beliebig viele Links mit Klarnamen
  anlegen, umbenennen, als Standard festlegen, mit neuem Schlüssel versehen und löschen; im
  Abgabe-Konfigurator wird gewählt, über welche Links eine Abgabe erreichbar ist. Jeder
  Mandant startet mit einem Standard-Link, der bei neuen Abgaben vorausgewählt ist.
  Die restricted DB-Rolle der Abgabebox darf dafür nur `id`, `tenant_id` und `token` der
  Links sowie die Zuordnung Abgabe↔Link lesen (Migration `0075_submission_link`).
  **Achtung beim Update:** Bestehende Mandanten erhalten automatisch einen Standard-Link, an
  dem alle bisherigen Abgaben hängen - die alten Adressen mit Mandanten-Slug funktionieren
  aber nicht mehr und müssen durch die neuen Links ersetzt werden. Die Umgebungsvariable
  `DEFAULT_TENANT_SLUG` entfällt. Beim Klonen/Importieren eines Mandanten entstehen immer
  neue Schlüssel (Tokens werden nie exportiert oder übernommen).

- **Foto-Auswahl und Qualitätsanalyse**: Schärfe und Belichtung werden bei jedem Upload
  berechnet, die Gesichtsqualität übernimmt der neue Dienst `photo-analysis-worker`
  (automatisch ausserhalb der Stosszeiten und nur bei geringer Serverlast). Ähnliche Fotos
  werden per Perceptual Hash zu Serien gruppiert (nach EXIF-Drehung und Randbeschnitt);
  "Nur beste behalten" räumt Serien auf. Migrationen `0066`-`0072`, `0076`, `0077`.
- **Automatische Foto-Alben**: Pro Zyklus, Abgabe und Abgabe-Element entsteht automatisch ein
  Album mit Best-of-Auswahl ("Stern"), die sich von Hand ergänzen oder ausschliessen lässt.
  Uploads aus der Abgabebox werden periodisch einsortiert.
- **Asynchrone Galerie-Uploads**: Bild-Uploads und ZIP-Archive bis 5 GB werden nur noch auf
  die Platte gestreamt und im Hintergrund verarbeitet; der Dialog schliesst sich sofort, ein
  Fortschrittsbalken zeigt den Stand (Migration `0073`). Dafür gibt es einen eigenen
  Traefik-Router ohne Standard-Grössenlimit. **Achtung beim Update:** Traefik-Konfiguration
  und Backend-Speicherlimit (`mem_limit`) aus den mitgelieferten Compose-Dateien übernehmen.
- **Demo-Mandant**: Jedes Test-Deployment (nie Prod) legt einen vollständig befüllten
  Demo-Mandanten "Jubla Sonnenberg" an (Teilnehmende, Termine, Protokolle, Fotos, Abgabe);
  ein fester TOTP-Seed für Demo-Konten ist konfigurierbar.

### Behoben

- Die Audit-Runde über `v1.0.0..1.1` hat 13 kritische und mehrere mittlere/niedrige Befunde
  ergeben, alle sind behoben. Wichtigste Punkte:
  - Drei Hintergrundschleifen der Foto-Funktionen starteten wegen fehlender Lock-IDs nie;
    fehlerhafte Durchläufe beenden eine Schleife nicht mehr dauerhaft und blockieren die
    Event-Loop nicht mehr.
  - Das Speicherkontingent wird jetzt beim Upload verbindlich durchgesetzt (race-frei).
  - Beim Tenant-Import wird `GalleryImage.event_id` korrekt umgeschrieben, sodass importierte
    Fotos nicht mehr fremden Terminen zugeordnet werden.
  - Ein Platform-Admin kann seinen letzten TOTP-Faktor nicht mehr löschen (Aussperr-Schutz).
  - Veraltete Antworten überschreiben in der Serien-Bereinigung und in historischen Listen
    keine neueren mehr.
  - Zyklus-Snapshots holen verpasste Zyklen nach; die Auswahl des "besten Fotos" ist in
    Serien-Bereinigung und Alben identisch.
  - Diverse Performance-Verbesserungen (Album-Sync, Hash-Abgleich, Snapshot-Rekonstruktion).
- Migration `0067`: Downgrade scheiterte, solange die Rolle noch Berechtigungen hielt.

## [1.0.0] - 2026-08-27

Erste stabile Version.

### Geändert

- Die 74 inkrementellen Alembic-Migrationen der Beta-Reihe wurden zu einer
  einzigen Baseline-Migration (`0001_initial_schema`) zusammengefasst. Neue
  Installationen erhalten direkt den aktuellen Schema-Stand; ein Upgrade-Pfad
  von einer bestehenden Beta-Installation auf 1.0.0 ist nicht vorgesehen.
