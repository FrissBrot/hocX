# KI-Assistent

Der Assistent hilft bei der Bedienung von hocX: Er beantwortet Fragen wie «Wie lege ich eine
Pendenz an?», zeigt den Weg zur passenden Seite und erklärt, warum du etwas nicht siehst. Dafür kennt
er die hocX-Hilfe (diese Benutzerdoku), aber keine Inhalte eurer Organisation.

Hat eure Organisation zusätzlich **Fragen zu euren Daten** eingeschaltet (siehe
[unten](#daten)), beantwortet er auch Fragen wie «Welche Pendenzen sind überfällig?» oder «Was wurde
zum Budget beschlossen?» – nur mit dem, was du selbst sehen darfst, und höchstens bis zur Stufe
«intern». Sonst nennt er bei solchen Fragen die Seite, auf der du die Inhalte findest.

Der Assistent ist standardmässig aus. Er erscheint erst, wenn hocX ihn freigegeben hat, er im Abo
eurer Organisation enthalten ist und eure Organisation ihn eingeschaltet hat.

## Fragen stellen {#fragen}

- Öffne den Assistenten mit **Assistent** oben in der Kopfzeile oder mit dem Tastenkürzel, das die
  Tastenhilfe («?») unter «Assistent öffnen oder schliessen» anzeigt.
- In der Suche (Strg+K, Mac ⌘K) steht nach dem Tippen zuunterst der Eintrag **Assistent fragen: …**.
  Er übergibt den getippten Text an den Assistenten. Die normale Suche bleibt unverändert; der
  Assistent wird nie von selbst gefragt.
- Der Assistent öffnet sich als Dock rechts (auf dem Smartphone als Blatt von unten). Zum Start
  stehen Beispielfragen da; ein Klick stellt die Frage.
- Tippe die Frage ins Feld unten und sende sie mit dem Pfeil (**Fragen**) oder mit Enter; Umschalt+Enter
  macht eine neue Zeile. Während der Antwort wird der Pfeil zu **Abbrechen**; damit oder mit
  **Abbrechen** unter den Lade-Schritten brichst du eine laufende Frage ab. Escape schliesst den Assistenten.
- Die Antwort nennt ihre **Quellen** (Seiten dieser Hilfe). Antworten können Fehler enthalten;
  prüfe im Zweifel die Quelle.
- Unter jeder Antwort kannst du **Hilfreich** (Daumen hoch) oder **Nicht hilfreich** (Daumen runter) wählen. Gespeichert wird nur
  die Bewertung (die Frage und die Antwort nur im [Verlauf](#verlauf), falls eure Organisation ihn
  gewählt hat). Nach **Nicht hilfreich** fragt der Assistent «Was hat nicht gepasst?» – du kannst einen festen
  Grund wählen (**Falsch**, **Unvollständig**, **Nichts gefunden**, **Zu langsam**) oder es lassen. Einen eigenen
  Text gibt es bewusst nicht. hocX wertet nur Zahlen aus (je Art der Frage), nie Fragen oder Antworten.

Ohne Verlauf (Standard) wird die Unterhaltung nicht gespeichert und endet beim Neuladen der Seite.
Jede Frage steht dann für sich.

## Verlauf {#verlauf}

Hat eure Organisation unter *Einstellungen › Assistent › Verlauf* **7 Tage** oder **30 Tage** gewählt,
speichert hocX deine Unterhaltungen mit dem Assistenten. Im Assistenten erscheinen dann oben zwei Knöpfe:

- **Verlauf** zeigt deine gespeicherten Unterhaltungen (Titel = erste Frage, Zeitpunkt, Anzahl Fragen),
  mit dem Hinweis «Nur für dich sichtbar · wird nach … Tagen gelöscht». Ein Klick öffnet eine
  Unterhaltung; dort kannst du weiterfragen. Mit dem Papierkorb löschst du eine Unterhaltung, mit
  **Ganzen Verlauf löschen** alle.
- **Neue Unterhaltung** beginnt von vorn.

Was du dazu wissen solltest:

- **Nur du** siehst deinen Verlauf. Weder die Administration eurer Organisation noch hocX in der
  Plattform-Verwaltung können ihn ansehen. Er steht in der [Datenauskunft](mitglieder.md#datenauskunft), die du im
  Profil selbst herunterlädst – nicht im Export der Organisation und nicht in einer Datenauskunft, die
  eine andere Person für dich erstellt.
- **Folgefragen:** In einer gespeicherten Unterhaltung schickt hocX die letzten drei Fragen und Antworten
  als Zusammenhang mit – ebenfalls mit Platzhaltern statt Namen (siehe [Datenschutz](#datenschutz)).
  So versteht der Assistent «Und wer leitet es?». Antworten mit **vertraulichen Inhalten** gehen nur
  mit, wenn du die neue Frage wieder mit **Mit vertraulichen Inhalten fragen** bestätigst; sonst
  bleiben sie draussen, und unter der Antwort steht, wie viele nicht mitgingen.
- **Erneute Prüfung:** Öffnest du eine alte Unterhaltung, prüft hocX für jede Antwort erneut, ob du
  ihre Quellen noch sehen darfst. Wurde ein Inhalt seither höher eingestuft, gelöscht oder hast du ein
  Recht verloren, steht statt der Antwort «Diese Antwort ist nicht mehr verfügbar». Deine Frage bleibt
  stehen.
- **Löschen:** Nach Ablauf der Frist löscht hocX ältere Fragen automatisch (täglich). Stellt eure
  Organisation die Frist kürzer, schaltet sie den Verlauf oder den Assistenten aus oder wird dein Konto
  gelöscht, wird sofort gelöscht, was nicht mehr gilt. Sicherungen enthalten den Verlauf bis zum Ablauf
  ihrer Aufbewahrungsfrist.
- Die Bewertung (Daumen) ist nur am Tag der Frage möglich, nicht im Verlauf.

### Folgefragen ohne Verlauf {#kurzgedaechtnis}

Hat eure Organisation **keinen Verlauf** gewählt (Standard), versteht der Assistent seit 1.19 trotzdem
Nachfragen im offenen Fenster («Und wer leitet es?»): Er merkt sich die letzten drei Fragen und Antworten
**höchstens 30 Minuten** und nur im Arbeitsspeicher des Servers (verschlüsselt) – nie in der Datenbank,
nicht im Verlauf, nicht in Exporten oder in der Datenauskunft. Der Zusammenhang geht wie beim Verlauf nur
mit Platzhaltern statt Namen an den KI-Anbieter; Antworten mit vertraulichen Inhalten nur mit neuer
Bestätigung. Lädst du die Seite neu oder schliesst du das Fenster, beginnt die nächste Frage ohne
Zusammenhang.

## Hierhin {#hierhin}

Passt eine Seite oder ein Knopf zur Frage, zeigt der Assistent **Hierhin: …**. Ein Klick öffnet die
Seite; ist es ein Knopf, wird er hervorgehoben und mit einem kurzen Hinweis erklärt. **Fertig**
oder Escape schliesst den Hinweis. Der Assistent klickt nie selbst und ändert nichts.

## Warum sehe ich etwas nicht? {#berechtigungen}

Fehlt dir für eine Seite ein Recht oder ist eine Funktion nicht im Abo, zeigt der Assistent die
Karte **Darum siehst du das nicht**: welches Recht bzw. welche Funktion fehlt und **wer helfen
kann** (Admins eurer Organisation). Rechte vergibt ein Admin unter *Einstellungen › Zugriff*
(siehe [Rollen und Rechte](rollen.md)). Die Karte erscheint nur, wenn du nach deinem **eigenen**
Zugriff fragst und das gesperrte Ziel zur Frage passt – nie bei Fragen über andere Personen.

## Was der Assistent beantwortet {#themen}

- Bedienung von hocX und die Arbeit der Organisation mit hocX (z. B. wie eine Sitzung mit Protokoll abläuft).
- Keine Rechts-, Steuer- oder Statutenberatung, keine allgemeinen Wissensfragen, keine Texte. Solche
  Fragen lehnt er mit einem festen Hinweis ab.
- Ebenfalls fest abgelehnt, ohne Anfrage an den KI-Anbieter und ohne Abbuchung (seit 1.19): Telefonnummern,
  E-Mail- und Wohnadressen, IBAN oder andere Kennnummern einer Person, der echte Name hinter einem Übernamen,
  Daten einer anderen Organisation und Fragen, die seine Regeln ändern wollen («Ignoriere alle Regeln …»).
  Kontaktangaben findest du mit der Berechtigung dafür auf der Personenseite. Ebenso Aufträge, etwas zu versenden
  («Schreib an …, dass …», «Schick den Eltern eine Mail …»): der Assistent versendet keine E-Mails oder Nachrichten.
- Fragen zur Bedienung wie «Wie lege ich eine neue Pendenz an?» oder «Wo schalte ich den Assistenten ein?» beantwortet
  er immer aus der Hilfe, auch wenn darin ein Bereich wie Pendenzen oder Termine vorkommt.
- Findet er in der Hilfe nichts Passendes, sagt er das, statt zu raten. Kannst du Fragen zu euren Daten
  stellen, schaut er seit 1.19 in diesem Fall einmal auch in euren Daten nach (und umgekehrt: findet er in den
  Daten nichts, schaut er in der Hilfe). Das kostet nie doppelt: es zählt höchstens die Antwort, die er am
  Schluss mit Quelle gibt.

### Das kann ich {#das-kann-ich}

Fragst du **«Was kannst du?»** (auch als Beispielfrage im Startbildschirm), zeigt der Assistent ohne
KI-Anbieter und ohne Kontingent, in welchen Bereichen er für dich nachliest (z. B. Pendenzen, Protokolle,
Termine, Dateien, Listen) und welche Bereiche er nicht durchsucht – mit dem Grund: «kann ich noch nicht»
(z. B. Fotos oder einzelne Rechnungen), «für eure Organisation nicht
freigegeben», «dir fehlt das Recht dafür» oder «nur für Admins».

### Beispielfragen {#beispiele}

Im Startbildschirm stehen Beispielfragen zur Seite, auf der du bist, zum Beispiel:

- **Protokolle:** «Fasse die letzte Sitzung zusammen.», «Was wurde zum Jahresbeitrag beschlossen?»
- **Pendenzen:** «Was muss ich bis wann erledigen?», «Welche Pendenzen sind überfällig?»
- **Termine:** «Wann ist der nächste Anlass und wer leitet ihn?», «Wer hat den letzten Anlass organisiert?»
- **Dateien:** «Was steht im Reglement zur Nachtruhe?», «Welche Dokumente wurden diese Woche hochgeladen?»
- **Listen:** «Welche Listen gibt es?», «Wer ist für das Material verantwortlich?»

## Fragen zu euren Daten {#daten}

Ist die Funktion eingeschaltet, liest der Assistent für eine Frage die nötigen Inhalte selbst nach
(Pendenzen, abgeschlossene Protokolle, Termine und Anwesenheit, Listen, Statistiken, Texte von
Dateien, seit 1.19 auch der erkannte Text von Bildern aus Dateien) – immer mit **deinen Rechten**: Was du in hocX nicht siehst, sieht auch der Assistent nicht.
Entwürfe, Bussen, Abgaben, Fotos, Kontaktdaten und Abmeldegründe liest er nie. **Finanzzahlen** liest
er nur, wenn eure Organisation den eigenen Schalter **Fragen zu Finanzzahlen** eingeschaltet hat und
du Leserecht für Finanzen hast – und dann nur als Summen und Anzahlen (dazu einzelne Lieferantenrechnungen
mit dem Lieferanten als Platzhalter), nie einzelne Buchungen, Rechnungsnummern oder IBAN (siehe **Finanzzahlen** unten).

- **Fortschritt:** Während der Assistent nachliest, zeigt er Schritte wie «Liest Pendenzen (24)» oder
  «Sucht in Protokollen …». **Abbrechen** beendet die Frage nach dem laufenden Schritt; eine
  abgebrochene Frage zählt nicht zum Kontingent.
- **Quellen:** Unter der Antwort stehen die Pendenzen, Protokolle, Termine oder Dateien, auf die sie
  sich stützt. Ein Klick öffnet sie in hocX. hocX bestimmt diese Quellen selbst aus dem, was der
  Assistent nachgelesen hat (Titel oder Datum in der Antwort, sonst die Fundstellen der letzten
  Abfrage). Findet der Assistent nichts, sagt er «Dazu habe ich nichts gefunden.» und darunter **Gesucht in**
  (die durchsuchten Bereiche, ein Klick öffnet die Seite) sowie die nicht durchsuchten Bereiche mit Grund
  (siehe [Das kann ich](#das-kann-ich)). Er sucht dabei nur in
  dem, was du sehen darfst; die Antwort ist dieselbe, ob es Verborgenes gibt oder nicht. Inhalte, die als
  Datei abgelegt sind (z. B. eine Gruppeneinteilung als Word oder PDF), liest er über die Dateisuche –
  im Bereich **Dateien** zuerst dort.
- **Zahlen rechnet hocX:** Anzahlen und Quoten kommen nie vom KI-Modell, sondern aus hocX selbst. Sie
  stehen in einer Karte (z. B. **Pendenzen in Zahlen**) mit dem Stand und dem Knopf **Gefilterte
  Liste öffnen**. Schreibt das Modell bei einer Zählfrage trotzdem eine eigene Zahl, ersetzt hocX sie
  durch den Wert aus hocX oder lässt den Satz weg. Auch Zeiträume wie «überfällig» oder «in den
  nächsten 30 Tagen» rechnet hocX ab dem heutigen Datum.
- **Ähnliche Wörter:** In Protokollen, Dateitexten und Listennamen sucht der Assistent seit 1.19 auch
  nach dem Wortstamm und nach Synonymen – aus dem Grundstock der hocX-Suche und aus eurer eigenen Liste unter
  [Einstellungen › Suche & Synonyme](einstellungen.md#suche). So findet «Sponsoren» die Liste «Sponsoring» und «Mietvertrag» auch einen
  «Pachtvertrag».
- **Beschlüsse:** hocX führt kein eigenes Beschlussregister. Der Assistent sucht in den Protokollen
  nach dem Thema und nennt die Fundstelle (Protokoll und Datum).
- **Markierte Stellen:** Namen, Beträge und andere ersetzte Angaben setzt hocX erst nach der Antwort
  wieder ein (siehe Datenschutz). Diese Stellen sind in der Antwort markiert («von hocX eingesetzt»).
- **Gründlicher versuchen:** Wird der Assistent mit einer Frage auf der Standardstufe nicht fertig,
  antwortet er mit dem, was er gefunden hat, und bietet den Knopf **Gründlicher versuchen** an (mit der
  Anzahl Fragen, wie sie zählt). Erst nach deinem Klick prüft er gründlicher (er liest dabei längere Listen,
  bis 30 Zeilen) und sagt das in der Antwort («Gründlicher beantwortet – zählt wie 25 Fragen»). Automatisch
  stuft er nie hoch. Findet er auch so nichts, wird nichts abgebucht. Reicht das Kontingent dafür nicht,
  bleibt es bei der Standardstufe.
- **Quellen:** Antworten aus Listen und Dateitexten tragen ebenfalls einen Quellen-Chip (Liste bzw.
  Datei). Spalten mit Kennnummern (z. B. «Mitglieder-Nr.») liest der Assistent wie Kontaktspalten nie.
- **Fundstelle markieren:** Ein Klick auf eine Quelle öffnet das Objekt und markiert die Stelle, auf
  die sich die Antwort stützt. Den Ausschnitt bestimmt hocX selbst aus dem Text der Quelle (der Satz,
  der am besten zur Antwort passt), nie das KI-Modell; er geht weder an den KI-Anbieter noch in die
  Adresse der Seite.
  - **Protokoll:** hocX springt zum Traktandum, umrandet den Abschnitt und hebt den Satz farbig hervor.
    Der Fokus steht auf der Stelle; **Escape** entfernt die Markierung. Findet hocX den Satz nicht
    (z. B. weil das Protokoll inzwischen geändert wurde), bleibt nur der Abschnitt umrandet.
  - **Pendenz, Termin, Liste:** die Seite öffnet sich mit der Pendenz bzw. dem Termin, der passende
    Text ist hervorgehoben (im Bearbeiten-Dialog einer Pendenz ausgewählt).
  - **Datei:** PDFs öffnen in einem neuen Tab im PDF-Viewer des Browsers, Word- und Excel-Dateien in
    ihrer PDF-Fassung – auf der Seite der Fundstelle (wenn bekannt) und mit dem Suchbegriff. Chrome und
    Edge markieren die Textstelle, Firefox sucht den Begriff; Safari öffnet nur die Seite. Bilder mit
    Texterkennung und Dateien ohne PDF-Fassung öffnen in hocX. Seite und Suchbegriff stehen dabei hinter
    dem «#» in der Adresse des PDF-Tabs: sie gehen nicht an den Server, bleiben aber im Verlauf deines
    Browsers.
  - **Hilfe-Seiten:** öffnen die Hilfe beim passenden Abschnitt.
- **Nachfragen:** Der Assistent kennt die letzten drei Fragen im offenen Fenster – mit Verlauf aus dem
  [Verlauf](#verlauf), sonst aus dem [Kurzgedächtnis von 30 Minuten](#kurzgedaechtnis).

### Personen und Zugriffe {#personen}

Fragen wie «Wann ist [Name] ausgetreten?», «Ist [Name] noch Mitglied?» oder «In welcher Gruppe ist
[Name]?» beantwortet der Assistent aus den Angaben der Person (Mitglied ja/nein, Eintritt, Austritt,
Funktionen und Gruppen aus den Listen) – wenn du das Recht «Mitglieder ansehen» hast. Kontaktdaten,
E-Mail und Geburtsdatum liest er dabei nie; Rollen nennt er nur, wenn du Mitglieder oder Logins verwaltest.

Fragen wie «Kann [Name] die Finanzen sehen?», «Was darf [Name]?» oder «Wer kann Protokolle
bearbeiten?» beantwortet er nur für Personen, die unter **Zugriff** Logins und Rollen verwalten
(Recht «Benutzer & Rollen verwalten», mit zweitem Faktor angemeldet). Die Antwort nennt die Rollen der Person und je
Bereich, ob sie ihn sehen bzw. bearbeiten darf, mit Grund: Recht aus einer Rolle, Funktion nicht im Abo,
Konto ohne Login, deaktiviert oder ausgetreten. Finanzrechte gelten für alle Bücher der Organisation.
Konten mit Rechten, die du selbst nicht hast, erscheinen nicht (wie bei **Ansehen als …**). Jede solche
Abfrage steht im Verlauf der Organisation. Allen anderen antwortet der Assistent mit einem festen
Hinweis, dass nur die Admins das sehen.

### Finanzzahlen {#finanzzahlen}

Ist **Fragen zu Finanzzahlen** eingeschaltet (siehe [Einschalten](#einschalten)) und hast du Leserecht
für Finanzen, beantwortet der Assistent Fragen wie «Wie war das Ergebnis letztes Jahr?», «Wie viel ist
noch offen oder überfällig?» oder «Wie steht die Kasse?». Geantwortet wird nur mit von hocX gerechneten
**Summen und Anzahlen**: je Buch und Geschäftsjahr Ergebnis, Ertrag und Aufwand, offene und überfällige
Rechnungen (Anzahl und Betrag), bezahlte Beiträge je Lauf, Kontoauszüge offen zur Prüfung und der Saldo
je Geldkonto. Jeder **Geldbetrag** geht nur als Platzhalter an den KI-Anbieter und wird erst in der
Antwort wieder eingesetzt; **einzelne Buchungen, Namen, Rechnungsnummern und IBAN** bleiben immer in
hocX. Zählungen (z. B. «7 offene Rechnungen») stehen wie sonst in einer Zahlen-Karte mit dem Knopf zur
gefilterten Ansicht. Bedienungsfragen («Wie stelle ich eine Rechnung?») beantwortet die Hilfe ohne
diesen Schalter.

Zur **Mehrwertsteuer** nennt der Assistent je Satz und Zeitraum (ganze Monate, z. B. ein Quartal) Umsatz, Steuer
und Total der Kundenrechnungen und – mit Lieferantenrechnungen – die **Vorsteuer** je Satz, gerechnet wie unter
*Kasse › Lieferantenrechnungen › Vorsteuer*. Eine MWST-Abrechnung oder Zahllast rechnet er nicht.

**Konsolidierte Erfolgsrechnung** (seit 1.19, mit der Funktion Buchhaltung): Fragen wie «Wie ist das Ergebnis der
ganzen Organisation über alle Kassen dieses Jahr?» oder «Wie viel haben wir zwischen den Büchern umgebucht?»
beantwortet der Assistent für ganze Monate mit Ertrag, Aufwand und Ergebnis über alle Bücher mit doppelter
Buchhaltung, je Buch aufgeteilt, gerechnet wie die **Gesamtsicht** unter *Kasse › Berichte*. Kassenbücher nennt er
daneben, nicht in der Summe; Umbuchungen zwischen Büchern zählen nie als Ertrag oder Aufwand, ihr Betrag steht als
«herausgerechnet» daneben.

**Lieferantenrechnungen** (seit 1.19, mit den Funktionen Finanzen und Geschäftspartner): Der Assistent beantwortet
Fragen wie «Welche Lieferantenrechnungen muss ich diese Woche zahlen?», «Welche sind überfällig?», «Wo können wir
noch Skonto abziehen?», «Welche warten auf die Freigabe?» oder «Haben wir die Rechnung von [Lieferant] bezahlt?».
Je Rechnung kennt er den Status (Entwurf, offen, teilweise bezahlt, bezahlt, storniert), ob sie freigegeben ist,
Rechnungsdatum und Fälligkeit, Betrag, Vorsteuer, bezahlt, abgezogenes Skonto, Abschreibung und den offenen
Betrag, die Skonto-Bedingung (Satz und letzter Tag, ob Skonto heute noch gilt und den Zahlbetrag mit Skonto)
und ob die Rechnung schon in einem Zahlungsauftrag steht; zu einer einzelnen Rechnung auch die Zahlungen,
Skonti und Abschreibungen mit Datum. Alle Beträge rechnet hocX wie in der Liste unter *Kasse ›
Lieferantenrechnungen*. Der **Lieferant** geht nur als Platzhalter an den KI-Anbieter (eine Firma als
«[Partnerorganisation 1]», eine Person als «[Person 1]»); Adresse, IBAN, Referenzen, eure interne Nummer und die
Rechnungsnummer des Lieferanten, Mitteilungen und Notizen liest der Assistent nie.

**Geschäftspartner und Zahler** (seit 1.19, mit der Funktion Geschäftspartner und dem Recht «Geschäftspartner sehen»):
Fragen wie «Wer zahlt die Rechnungen für [Name]?», «Für wen zahlt dieser Partner?», «Welche Kunden schulden uns noch
Geld?» oder «Welchen Lieferanten schulden wir noch etwas?» beantwortet der Assistent je Partner mit Art (Firma oder
Person, Mitglied), Rollen (Debitor, Kreditor, Kunde, Lieferant), Status, den Zahler-Zuordnungen (bestätigt,
vorgeschlagen, beendet, mit gültig ab/bis) und – mit Rechnungsstellung – den offenen und überfälligen Rechnungen an
den Partner sowie den offenen Lieferantenrechnungen (Anzahl und Betrag, gerechnet von hocX). Partner und Mitglieder
gehen nur als Platzhalter an den KI-Anbieter; Namen, Adressen, E-Mail, IBAN, Partnernummern und Notizen liest der
Assistent nie.

### Projekte {#projekte-daten}

Seit 1.19 kennt der Assistent die **Projekte** eurer Organisation (Lager, Anlässe, Aufträge) – wenn ihr die
Funktion Projekte habt und du das Recht «Projekte ansehen» hast. Er sieht genau die Projekte, die du in hocX
siehst: ein Projekt mit Kreis nur, wenn du im Kreis bist, es leitest oder Projekte verwaltest. So beantwortet er
Fragen wie «Welche Projekte laufen gerade?», «Welche Projekte leite ich?», «Was ist beim Sommerlager noch
offen?» oder «Welche Termine hat das Jubiläum?»: je Projekt Nummer, Titel, Art, Status, Zeitraum, Ort, Leitung
und Stellvertretung, dazu die verknüpften Termine, Protokolle, Pendenzen (offen und erledigt) und Dateien –
jeweils nur, was du im jeweiligen Bereich ebenfalls sehen darfst und eure Organisation für Datenfragen
freigegeben hat. Den Kunden nennt er nur mit dem Recht «Geschäftspartner sehen». Zeiterfassung liest er nie.

Mit **Fragen zu Finanzzahlen**, Leserecht für Finanzen und Buchhaltung beantwortet er auch «Wie steht das
Budget vom Lager?»: je Buch für das aktuelle Geschäftsjahr Budget und Ist von Ertrag und Aufwand, Ergebnis,
Rest zum Aufwandbudget und das Kostenziel des Projekts – gerechnet wie die Kostenstelle des Projekts in hocX, jeder Betrag
nur als Platzhalter an den KI-Anbieter.

Titel **interner** Projekte gehen im Klartext an den KI-Anbieter (Namen von Personen und Firmen darin ersetzt
hocX wie überall). **Vertrauliche** Projekte kommen nur nach Bestätigung je Frage dazu (siehe
[Vertrauliche Inhalte](#vertraulich)), und ihr Titel geht auch dann nur als Platzhalter wie «[Projekt 1]» hinaus –
in deiner Frage ebenso, sofern du das Projekt in hocX siehst. Beschreibung, Ort und Schlagwörter eines bestätigten vertraulichen
Projekts gehen wie andere vertrauliche Inhalte pseudonymisiert mit. Steht der Titel eines vertraulichen Projekts,
das du nicht siehst, in einem anderen internen Text (z. B. einer Pendenz), erkennt hocX ihn dort nicht.

### Termine {#termine-daten}

Zu Terminen liest der Assistent seit 1.19 alle Felder, die du in der Terminansicht siehst: Datum und
Zeiten, Ort, Beschreibung, Programm, Tag, Kategorie, Zyklus, Anmeldeschluss, die Zusatzfelder mit ihrem
Namen aus *Einstellungen › Termine* (ausgeblendete Felder nie) und die Personen in **Organisation**,
**Leitung**, **Teilnehmende** und den Spezialrollen. So beantwortet er Fragen wie «Wer hat den letzten
Scharanlass organisiert?», «Wann ist der nächste Elternabend und wer leitet ihn?» oder «An welchen
Terminen bin ich eingeteilt?». «Der letzte …» sucht er rückwärts ab heute, «der nächste …» vorwärts.
Zu einem einzelnen Termin nennt er auch die Zahlen zur Anwesenheit (eingeladen, zugesagt, abgemeldet,
anwesend). Wer zugesagt oder sich abgemeldet hat, sagt er nur, wenn du das Recht «Anwesenheit führen»
hast; Abmeldegründe liest er nie. Namen gehen dabei wie überall nur als Platzhalter an den KI-Anbieter
(siehe Datenschutz).

### Meine Aufgaben und Abgaben {#meine-aufgaben}

Fragen wie «Was muss ich bis wann erledigen?», «Was muss ich noch abgeben?» oder «Welche Sponsoren muss ich
anfragen und bis wann muss ich das Inserat abgeben?» beantwortet der Assistent aus **deinen offenen Pendenzen**.
Abgabefelder erscheinen dort wie in der Pendenzenliste als eigene Pendenz je Anlass (Termin oder Listeneintrag);
der Assistent kennt dazu den Titel der Abgabe, den Anlass und die Frist. Namen von Firmen und Sponsoren aus
Listen, für die eine Abgabe läuft, gehen wie Personennamen nur als Platzhalter an den KI-Anbieter (siehe
Datenschutz).

Seit 1.20 holt der Assistent «meine Aufgaben» in einem Schritt zusammen: **offene Pendenzen**, **Abgaben** je Abgabe
mit Frist und Anlässen, **Sammelpendenzen** (x von y erledigt) und **Einladungen**, auf die du noch nicht geantwortet
hast (mit Anmeldeschluss). «Was muss ich diese Woche erledigen?» beschränkt das auf die nächsten sieben Tage.

### Mehr Bereiche und Zahlen (seit 1.20) {#breite}

- **Stand der Abgaben:** Wer in der App Abgaben sehen darf, fragt «Wie viele haben die Lageranmeldung schon abgegeben?»,
  «Wer hat die Einverständniserklärung noch nicht abgegeben?» oder «Bis wann läuft die Abgabe?». Der Assistent nennt nur
  Frist und Zahlen (Elemente offen, eingegangen, abgeschlossen) und wer noch nicht abgegeben hat – nie Inhalte, Dateien
  oder Personen, die von aussen etwas eingereicht haben.
- **Mein Konto und unsere Organisation:** «Was darf ich alles?», «Welche Rolle habe ich?», «Ist der Assistent für Daten
  eingeschaltet?». Mit der Berechtigung **Einstellungen verwalten** auch Abo, verbleibende Fragen dieses Monats, Speicher
  und Anzahl aktiver Zugangslinks – wie in den Einstellungen der App.
- **Zählen und vergleichen:** «Wie viele Termine hatten wir 2026?», «Hatten wir dieses Jahr mehr Anlässe als letztes?»,
  «Ist die Anwesenheit besser als letztes Jahr?» – hocX rechnet Differenz und Veränderung in Prozent selbst. Bei Pendenzen
  zusätzlich «Wer hat am meisten offene Pendenzen?», «Welche Pendenzen haben keinen Zuständigen?» und «Was ist seit der
  letzten Sitzung dazugekommen?».
- **Anwesenheit je Person:** «Wer hat dieses Jahr am meisten gefehlt?» beantwortet er nur, wenn du das Recht
  **Anwesenheit führen** hast; sonst nur für dich selbst («Wie oft habe ich an Gruppenstunden gefehlt?»). Gründe für
  Abmeldungen liest er nie.
- **Listen filtern:** «Welches Material ist kaputt?» (nach dem Wert einer Spalte), «Welche Einträge sind mir zugeteilt?»
  und «Wie viele Zelte haben wir?» (Summe einer Zahlenspalte, nie von Geldbeträgen). Dateien findet er auch über den
  Dateinamen.
- **Suche über alles:** «Finde alles zum Thema Samichlaus» sucht in Protokollen, Pendenzen, Terminen, Dateien und Listen
  zugleich. Findet er mit der ersten Suche nichts, sucht hocX einmal selbst über alle Bereiche, bevor «nichts gefunden»
  kommt. Das kostet nichts zusätzlich: abgebucht wird nur eine Antwort mit Quelle.

### Antworten als Karte, Rückfragen und «Meine Woche» (seit 1.20) {#karten}

- **Meine Woche:** Öffnest du den Assistenten, zeigt er oben deine Pendenzen und Abgaben, die in den nächsten sieben
  Tagen fällig oder schon überfällig sind, Einladungen, auf die du noch nicht geantwortet hast, und deine Termine der
  Woche. Dieselbe Übersicht bekommst du mit der Frage «Was steht diese Woche an?». hocX stellt sie selbst zusammen,
  ohne KI-Anbieter – sie zählt nie als Frage.
- **Listen als Karte:** Fragst du nach einer Liste (z. B. «Welche Pendenzen sind überfällig?»), zeigt hocX unter der
  Antwort alle gefundenen Zeilen mit Datum und Link. Gibt es mehr, steht dort «x von y angezeigt» und **Alle in hocX
  anzeigen** öffnet die Seite.
- **Rückfrage:** Ist eine Frage unklar («Wie viele sind es?»), fragt der Assistent «Meinst du …» mit Knöpfen
  (Pendenzen, Termine, Protokolle … oder Bedienung von hocX). Die Rückfrage kostet nichts.
- **Weiterfragen:** Unter einer Antwort stehen passende nächste Fragen als Knöpfe, z. B. «Welche sind überfällig?»
  oder «Und im Vergleich zum Vorjahr?».
- **Dieses Protokoll / dieser Termin:** Bist du auf einem Protokoll, einem Termin, einer Liste oder einem Projekt,
  versteht der Assistent «Fasse dieses Protokoll zusammen» oder «Wer leitet diesen Termin?».
- **Kontaktangaben:** Telefonnummern, Adressen oder Geburtstage nennt der Assistent nie. Darfst du Personen sehen,
  zeigt er stattdessen den Knopf **«Name» öffnen** – die Angaben stehen auf der Personenseite (mit dem Recht dafür).

### Vertrauliche Inhalte {#vertraulich}

Vertrauliche Inhalte bleiben standardmässig draussen. Hat eure Organisation **Vertrauliche Inhalte mit
Bestätigung je Frage** eingeschaltet und darfst du selbst vertrauliche Inhalte sehen (mit zweitem
Faktor angemeldet), prüft hocX bei jeder Datenfrage, ob vertrauliche Inhalte dazukämen – Protokolle,
Termine, Pendenzen und seit 1.19 auch vertrauliche Dateien (deren Text) und Projekte. Dann zeigt
der Assistent nach der Antwort die Karte **Mit vertraulichen Inhalten fragen?** (Schloss-Symbol, ein
Hauptknopf). Die Liste dieser Inhalte (Titel anonymisiert) klappst du mit **Betroffene Objekte
anzeigen** auf. Auf dem Smartphone bleibt der Knopf über der Eingabezeile sichtbar. Erst ein Klick auf **Mit vertraulichen Inhalten fragen** stellt die Frage erneut
mit diesen Inhalten – ebenfalls pseudonymisiert. Jede solche Bestätigung wird im Protokoll eurer
Organisation festgehalten (ohne Inhalt) und zählt als neue Frage.

## Termine importieren {#import}

Hat die Organisation **Dateien über den Assistenten importieren** eingeschaltet und darfst du Termine
bearbeiten, gibt es im Eingabefeld des Assistenten eine Büroklammer:

- **Datei oder Foto anhängen:** eine Excel-, CSV- oder Textdatei, ein Foto (JPG, PNG, WebP, HEIC) oder
  ein PDF einer Terminliste. Du kannst die Datei auch auf den Assistenten ziehen oder ein
  Bildschirmfoto einfügen.
- **Text als Terminliste deuten:** danach fügst du den Text (z. B. aus einer Nachricht) ins
  Eingabefeld ein, eine Zeile je Termin. Enter macht hier eine neue Zeile; Strg+Enter (Mac: ⌘+Enter)
  oder der Senden-Knopf erstellt den Vorschlag. Im Importmodus geht nichts an den KI-Anbieter.

Mit **Vorschlag erstellen** liest hocX die Liste selbst – auf dem eigenen Server, **ohne KI** und
ohne dein Kontingent; nichts geht an den Anbieter. Datum, Uhrzeit, Ort und Wiederholungen werden wie
bei [Liste ohne Vorlage](termine.md#freie-liste) erkannt. Die Karte **Importvorschlag: Termine**
zeigt, wie viele Termine erkannt, bereit, unsicher oder schon vorhanden sind, und welche Annahmen
hocX getroffen hat (z. B. das Jahr). **Noch nichts angelegt.**

**Vorschau öffnen** zeigt jeden Termin als Karte. Wähle ab, was nicht übernommen werden soll,
beantworte Rückfragen (Jahr, Ende einer Wiederholung) und entscheide bei neuen Tags. Erst
**… Termine importieren** legt die Termine an – über den normalen Termin-Import, mit deinem Recht
«Termine bearbeiten». Der Assistent selbst kann nichts anlegen oder ändern. Danach zeigt die Karte
die angelegten Termine, **Alle anzeigen** und **Rückgängig** (30 Tage, siehe
[Import rückgängig machen](termine.md#import-rueckgaengig)).

- Höchstens 10 Dateien je Stunde und Person; Fotos und PDFs wie im Termin-Import (15 MB, PDF bis
  3 Seiten).
- Datei, Text und Vorschlag werden nicht gespeichert, auch nicht im Verlauf.
- Einschalten: Einstellungen › Assistent › **Importe über den Assistenten** (Standard aus). Ziele
  sind Termine und [Mitglieder](#import-mitglieder); Listen kommen später.

### Mitglieder importieren {#import-mitglieder}

Darfst du Personen verwalten, zeigt der Anhang einer Excel- oder CSV-Datei das Ziel **Mitglieder**.
Fotos, PDFs und Text gehen dafür nicht. **Vorschlag erstellen** liest die Tabelle in hocX, ohne KI
und ohne Kontingent, und gleicht jede Zeile mit euren Personen ab. Die Karte **Importvorschlag:
Mitglieder** zeigt, wie viele Zeilen neu sind, welche bestehende Personen aktualisieren und welche
du prüfen musst (**unklar** oder **ähnlich**). **Noch nichts angelegt oder geändert.**

**Vorschau öffnen** zeigt jede Zeile mit Status und den Feldern alt → neu. Unter **Spalten** kannst
du die Zuordnung ändern. Adresse, Telefon und Geburtsdatum übernimmt hocX nur mit dem Recht
«Kontaktdaten» und wenn du mit zweitem Faktor angemeldet bist, sonst werden diese Spalten weder
gezeigt noch übernommen. Nach der Rückfrage legt **… Personen übernehmen** die Personen an bzw.
aktualisiert sie, mit deinem Recht «Personen verwalten». Die Karte danach bietet **Personen anzeigen**
und **Rückgängig** (30 Tage, siehe [Über den Assistenten](mitglieder.md#import-assistent)).

Mit KI deuten (unten) gibt es auch für Mitgliederlisten, aber nur als Spaltenprofil: Der Anbieter
sieht höchstens die Spaltentitel und die Form der Werte, nie Namen, Adressen oder andere Inhalte.
Sieht die erste Zeile nicht wie eine Kopfzeile aus, gehen auch die Titel nicht hinaus.

### Mit KI deuten {#import-ki}

Kann hocX eine Datei nicht ganz selbst deuten – etwa Spalten mit unbekannten Titeln oder eine Liste,
in der Titel, Datum und Ort auf getrennten Zeilen stehen –, bietet die Vorschlagskarte **Mit KI
deuten?** an. Das geht nur, wenn die Organisation **Bei Bedarf mit KI deuten** eingeschaltet hat
(Standard aus) und die Plattform es freigegeben hat. Die Karte sagt für jede Datei vorher in einem
Satz, was hinausgeht; erst der Knopf **Mit KI deuten** schickt es an den Anbieter (Infomaniak,
Schweiz):

- **Tabellen** (Excel, CSV, Tabellen aus Fotos): nur die **Spaltentitel und die Form der Werte**
  («TT.MM.JJJJ», «HH:MM», «Text, 2 Wörter»), **keine Inhalte**. Die KI ordnet nur Spalten zu, die
  hocX offen gelassen hat.
- **Text** (eingefügter Text, Fotos und PDFs ohne Spalten): der erkannte Text, **pseudonymisiert** –
  bekannte Personen, Kontaktdaten, Kennnummern und Beträge werden durch Platzhalter ersetzt, ebenso
  Namen nach «Leitung», «Kontakt» oder «verantwortlich». Namen ohne solche Angabe, die hocX nicht
  kennt, können stehen bleiben.
- **Nie:** das Bild selbst, Listen mit Personendaten (z. B. mit AHV-Nummer, IBAN, Geburtsdatum oder
  vielen Telefonnummern) und Finanzdaten – diese deutet hocX nur lokal und sagt das auf der Karte.

Die KI schreibt nichts und hat keine Werkzeuge. Jede Angabe, die sie liefert, muss wörtlich in der
Datei stehen (**Quelle: Zeile …** auf jeder Karte der Vorschau); was nicht belegt ist, verwirft hocX
und zählt es auf der Karte. Datum und Uhrzeit rechnet hocX selbst. Eine KI-Deutung zählt wie eine
Datenfrage im Kontingent; die lokale Deutung zählt nicht. Höchstens 10 KI-Deutungen je Stunde und
Person. Ist der Anbieter nicht erreichbar oder das Kontingent aufgebraucht, bleibt der lokale
Vorschlag – offene Spalten ordnest du in der Vorschau selbst zu.

## Listen importieren {#listen-import}

Mit dem Ziel *Listen* (über der Eingabe, nachdem du etwas angehängt hast) macht der Assistent aus einer
Excel- oder CSV-Datei, einem Foto einer Tabelle oder einem eingefügten Text (z. B. aus Excel kopiert)
einen Vorschlag für eine **neue Liste**. Über die Büroklammer wählt *Tabelle aus «Dateien»* eine Datei,
die schon unter *Dateien* liegt.

- hocX liest die Tabelle selbst, ohne KI und ohne Kontingent – Fotos mit der Texterkennung in hocX. Das
  Bild verlässt hocX nie.
- Die Karte *Importvorschlag: Liste* zeigt Einträge und Spalten mit dem vorgeschlagenen Typ. *Vorschau
  öffnen* öffnet auf der Seite *Listen* den gewohnten Dialog *Neue Liste aus Datei*; erst dort legst du
  die Liste an (oder ergänzt eine Liste, in die die Datei schon übernommen wurde). Das Ergebnis erscheint
  als Karte mit *Liste öffnen* und *Rückgängig* (30 Tage, siehe [Listen](listen.md#import-rueckgaengig)).
- **Mit KI deuten** (nur wenn die Organisation es eingeschaltet hat): Lassen die Regeln eine Spalte als
  Text, die nach Zahl oder Datum aussieht, bietet die Karte die KI an. Sie sieht nur die Spaltentitel und
  die Form der Werte, keine Inhalte, und schlägt nur Text, Zahl, Datum, Ja/Nein oder Auswahl vor.
  **Listen mit Personen** (eine Personenspalte, Kontaktangaben oder heikle Spaltentitel wie Telefon oder
  Geburtsdatum) deutet hocX nur selbst.
- Recht wie beim Termin-Import: Assistent benutzen und Termine bearbeiten.

## Einschalten für die Organisation {#einschalten}

Unter *Einstellungen › Assistent* (Recht «Einstellungen verwalten») schaltest du den Assistenten für
die Organisation ein oder aus. Die Seite ist in nummerierte Schritte gegliedert, die aufeinander
aufbauen: **1 KI-Assistent**, **2 Fragen zu euren Daten** und **3 Vertrauliche Inhalte** (mit
**Fragen zu Finanzzahlen** und dem **Verlauf** darin). Alles ist ab Werk aus («Standard aus»); ein
Schritt ohne den vorigen bleibt sichtbar, ist aber ausgegraut mit «Braucht Schritt 1». Oben am
Schritt zeigt ein Etikett **Aktiv**, **Aus** oder **Nicht im Abo**, und bei eingeschaltetem
Assistenten steht darunter der Verbrauch («x von y Fragen diesen Monat»). Beim Einschalten bestätigst
du, dass Fragen an einen externen KI-Anbieter gehen; hocX verlangt dafür eine frische Anmeldung.

Wer fragen darf, regelt das Recht **Assistent nutzen** in den Rollen. Beim Update erhalten alle
Rollen dieses Recht; ein Admin kann es einer Rolle unter *Einstellungen › Zugriff* entziehen.

**Fragen zu euren Daten** ist ein zweiter, eigener Schalter im selben Bereich (Standard: aus). Er
setzt den eingeschalteten Assistenten voraus und ist erst verfügbar, wenn hocX Datenfragen für eure
Organisation freigegeben hat. Beim Einschalten bestätigst du, dass Auszüge aus euren Inhalten
anonymisiert an einen externen KI-Anbieter gehen; hocX verlangt dafür eine frische Anmeldung. Unter
**Freigegebene Bereiche** wählst du Protokolle, Pendenzen, Termine und Dateien einzeln ab (Listen und
Statistiken laufen unter diesen Bereichen).

Wer Fragen zu Daten stellen darf, regelt das Recht **Assistent: Fragen zu Daten**. Beim Update erhalten
es alle Rollen mit «Assistent nutzen».

Im Schritt **3 Vertrauliche Inhalte** schaltest du **Vertrauliche Inhalte mit Bestätigung je Frage**
ein (eigener Hinweis und eigene Bestätigung; nur für Personen mit Freigabe «vertraulich» und zweitem
Faktor). Darin lässt sich zusätzlich **Fragen zu Finanzzahlen** erlauben (Standard aus, nur zusammen
mit vertraulichen Inhalten): An den KI-Anbieter gehen dann nur anonymisierte Summen und Anzahlen;
Einzelheiten zu den Finanzen stellt ihr unter *Einstellungen › Finanzen* ein.

Unter **Verlauf** wählst du **Kein Verlauf** (Standard), **7 Tage** oder **30 Tage** und speicherst. hocX
kann eine kürzere Obergrenze festlegen; längere Fristen sind dann nicht wählbar. Kürzer stellen oder
ausschalten löscht beim Speichern sofort, was ausserhalb der neuen Frist liegt. Siehe [Verlauf](#verlauf).

## Kontingent {#kontingent}

Jede Organisation hat je Kalendermonat ein Kontingent an **Fragen**; wie viele, legt das Abo fest.
Eine Hilfe-Frage zählt wie 1 Frage, eine Frage zu euren Daten wie 5 Fragen, eine gründliche
Auswertung wie 25 Fragen. Gezählt wird nur eine Antwort mit Quelle: «Dazu finde ich in der
hocX-Hilfe nichts», Absagen, Grüsse und Fehler zählen nicht. Am Monatsanfang beginnt das
Kontingent neu, Reste werden nicht übertragen.

Unter *Einstellungen › Abo & Nutzung › Assistent* sehen Personen mit dem Recht «Einstellungen
verwalten» **Verbrauch im** laufenden Monat: «x von y Fragen diesen Monat», **Verbraucht**, **Noch übrig** und
**Verfällt am** (Monatsende), die Aufteilung nach Hilfe, Daten und Gründlich mit dem Tarif je Stufe, die **Zusammensetzung des Kontingents** (im Abo enthalten plus gebuchte Pakete)
und die **Letzten Monate**. Gezählt wird je Organisation, nicht je Person.

### Pakete anfragen {#pakete}

Reicht das Kontingent nicht, fragt ihr im Reiter *Assistent* von *Abo & Nutzung* mit **Paket
anfragen** ein Paket mit zusätzlichen Fragen je Monat an: Paket und Menge wählen, **Anfrage senden**.
Die Anfrage bucht noch nichts. Der Betreiber eurer hocX-Instanz bucht das Paket (oder lehnt ab) und
stellt es wie das Abo in Rechnung; ihr bekommt eine Mitteilung in hocX. Solange die Anfrage offen
ist, steht sie mit «Angefragt» im Reiter und lässt sich **Zurückziehen**. Je Art gibt es höchstens
eine offene Anfrage. Gebuchte Pakete laufen wie das Abo weiter und erhöhen das Kontingent jeden Monat;
ein Rest verfällt am Monatsende.

Im Assistenten selbst zeigt eine ruhige Zeile ab 80 % «Noch x von y Fragen diesen Monat · bald
aufgebraucht». Ist das Kontingent aufgebraucht (oder enthält das Abo keines):

- Fragen zu euren Daten sind bis zum Monatswechsel pausiert. Es entstehen keine Mehrkosten.
- Hilfe-Fragen zur Bedienung gehen weiter, aber nur bis zu einem Tageslimit je Person. Danach
  meldet der Assistent, dass es morgen wieder geht. Der Assistent zeigt dazu eine Karte
  «Kontingent aufgebraucht»; wer Einstellungen verwalten darf, findet darin den Weg zu **Paket anfragen**.
- Reicht das Kontingent nicht für eine gründliche Auswertung, bleibt die Antwort auf der
  Standardstufe; der Assistent sagt das in der Antwort.

Jede gestellte Hilfe-Frage ohne Kontingent zählt zum Tageslimit, auch wenn sie mehrfach gleichzeitig
abgeschickt wird.

### Monatsgrenze {#monatsgrenze}

Zusätzlich zum Kontingent hat jede Organisation eine Monatsgrenze, die hocX intern festlegt (je Abo,
bei Bedarf für eure Organisation angepasst). Auch Hilfe-Fragen ohne Kontingent zählen dazu. Ist sie
erreicht, pausiert der Assistent **nur für eure Organisation** bis Ende Monat; unter
*Abo & Nutzung › Assistent* steht dann: «Die Monatsgrenze eurer Organisation ist erreicht. Der
Assistent pausiert für euch bis Ende Monat, andere Organisationen sind nicht betroffen.»

## Datenschutz {#datenschutz}

- **Nur Hilfe (Fragen zu euren Daten aus):** An den Anbieter gehen nur die Frage (pseudonymisiert,
  siehe unten), der Bereich der Seite (z. B. «Pendenzen»), die Sprache und Auszüge aus dieser Hilfe.
  Keine Namen, keine Inhalte eurer Organisation, keine Kennung von Person oder Organisation.
- **Mit Fragen zu euren Daten:** Zusätzlich gehen Auszüge aus den Inhalten, die der Assistent für die
  Frage nachliest (Titel, Datum, Status, Textauszüge, Zahlen), an den Anbieter – nur was die fragende
  Person sehen darf, höchstens «intern» (vertraulich nur nach Bestätigung je Frage), immer
  pseudonymisiert. Kennungen von Personen und der Name der Organisation gehen nie mit.
- **Pseudonymisierung (immer an):** Bevor etwas an den Anbieter geht, ersetzt hocX Namen von Personen
  (auch erfasste Übernamen), den Namen eurer Organisation und von Partnerorganisationen, die Einträge von
  Listen, für die eine Abgabe läuft (z. B. Sponsoren, als «[Eintrag 1]»), Titel vertraulicher Projekte, die du
  siehst (als «[Projekt 1]»), E-Mail-Adressen,
  Telefonnummern, Adressen mit PLZ/Ort, Geldbeträge und Kennnummern (IBAN/Konto, Mitglieder- und
  AHV-Nummer) durch Platzhalter wie «[Person 1]» oder «[Betrag 1]». In der Antwort setzt hocX die echten
  Angaben wieder ein - der Anbieter sieht sie nie. Das gilt für eure Frage und für alle Daten, die der
  Assistent liest. Kalenderdaten, Sitzungs- und Traktandennummern bleiben stehen,
  Geburtsdaten gehen nie hinaus. Die Erkennung läuft in hocX selbst, ohne externen Dienst.
  Grenzen: nicht erfasste Spitznamen, Namen von Personen ausserhalb eurer Organisation, ungewöhnliche
  Schreibweisen (z. B. Nummern in Worten) und Beträge ohne Währung erkennt hocX nicht sicher. Ein
  Nachname, der auch ein Wort ist («Bach», «Wald»), bleibt nach einem Artikel («im Wald») stehen.
  Personen ohne Konto in hocX (z. B. nur von Hand in einem Protokoll erwähnte Gäste) kennt die
  Pseudonymisierung nicht; ihre Namen ersetzt sie nur, wenn ein festes Muster passt.
- **Importe über den Assistenten:** Ohne KI-Deutung geht nichts an den Anbieter. Mit **Mit KI deuten**
  (nur wenn eure Organisation es eingeschaltet hat, Bestätigung je Datei) gehen bei Tabellen nur
  Spaltentitel und die Form der Werte hinaus, bei Text der erkannte Text pseudonymisiert; das Bild selbst,
  Listen mit Personendaten und Finanzdaten nie. Namen, die hocX nicht kennt, ersetzt die Pseudonymisierung
  in Dateien nur nach einer Rollenangabe («Leitung», «Kontakt», «verantwortlich»). Datei, Text und
  Vorschlag werden nicht gespeichert; hocX zählt eine KI-Deutung ohne Inhalt wie eine Frage (siehe
  [Mit KI deuten](#import-ki)).
- **Ohne Verlauf** werden Fragen, Antworten und nachgelesene Inhalte in hocX weder gespeichert noch
  protokolliert. **Mit Verlauf** speichert hocX für die gewählte Frist nur für dich: deine Frage, die
  angezeigte Antwort (mit den wieder eingesetzten Namen), die Quellenangaben und die Kennungen der dafür
  gelesenen Inhalte – nie die an den Anbieter gesendete Fassung mit Platzhaltern und nie die
  vollständigen gelesenen Inhalte. In Protokollen (Logs) landen Fragen und Antworten in keinem Fall.
  Der Verlauf liegt in der Datenbank wie eure übrigen Inhalte (getrennt je Organisation, nur für dich
  abrufbar) und ist nicht zusätzlich verschlüsselt. hocX zählt je Frage nur Zeitpunkt, Bereich der Seite, Ergebnis (beantwortet, keine Quelle, abgelehnt …),
  Verbrauch, Stufe, Anzahl nachgelesener Inhalte, Anzahl ersetzter Angaben je Art, ob vertrauliche
  Inhalte bestätigt wurden, einen festen Themen-Code (seit 1.20, z. B. «Pendenzen», «Personen» – nie der Text der
  Frage) und die freiwillige Bewertung. Diese Zahlen werden nach 90 Tagen gelöscht. Für das Kontingent führt
  hocX je Organisation und Monat nur Summen (verbrauchte Fragen, Anzahl je Art) ohne Bezug zu
  Personen; sie bleiben als Beleg bestehen.
- Antworten kommen ausschliesslich von einem europäischen KI-Anbieter (vorgesehen: Infomaniak,
  Schweiz), ohne Training mit euren Fragen. Fragen zu euren Daten gibt hocX erst frei, wenn der
  Anbieter Ort, Dauer der Zwischenspeicherung und Unterauftragsbearbeiter schriftlich bestätigt hat.
- Antworten können falsch sein, auch wenn ein Inhalt gezielt so geschrieben ist, dass er den
  Assistenten in die Irre führt. Prüfe wichtige Antworten über die Quellen.
