# Abgabebox

Mit der Abgabebox sammelt deine Organisation Dateien von Personen, die kein hocX-Konto haben: Fotos
vom Badetag, Lagerberichte, unterschriebene Formulare oder Belege. Die Einreichenden öffnen
einen Link, wählen aus, wofür sie etwas abgeben, und laden ihre Dateien hoch – ohne Anmeldung.

Eingerichtet und ausgewertet wird alles im Bereich **Abgaben** in der Navigation. Eine
**Abgabe** ist dabei ein Auftrag, zum Beispiel «Lagerberichte 2026». Jede Abgabe hat ein oder
mehrere **Abgabefelder**: das, wofür einzeln abgegeben wird – ein Termin, ein Listeneintrag
oder bei einer Einzelabgabe ein von Hand angelegtes Element. In der öffentlichen Abgabebox heisst ein
Abgabefeld für die Einreichenden «Dokument» («Welches Dokument reichst du ein?»).

!!! info "Berechtigungen"
    Abgaben ansehen dürfen Konten mit «Abgaben ansehen» (Standardrollen: alle). Abgaben und
    Links anlegen, ändern und löschen braucht «Abgaben verwalten» (Admin, Schreiber). Siehe
    [Rollen & Berechtigungen](rollen.md). Ohne «Abgaben verwalten» siehst du die Links selbst nicht,
    aber den Hinweis, ob eine offene Abgabe über einen gültigen Link erreichbar ist.

## Assistent, Vorlagen und «Nur intern» {#assistent}

Neue Abgaben entstehen in einem Assistenten mit vier Fragen: «Was möchtest du sammeln?» (eine
**Vorlage**: «Fotos von Anlässen», «Bericht nach jedem Anlass», «Unterlagen je Listeneintrag»,
«Einmalige Sammlung» oder «Ohne Vorlage»), «Wofür sammelst du?», «Wie lange ist es offen?» und
«Passt das so?». Die Vorlage füllt Quelle, Zeitraum und Dateitypen vor; alles lässt sich danach ändern.
Dazu kommt ein optionaler **Hinweis für Einreichende**, der über dem Upload erscheint.

Bei «Wie wird eingereicht?» entscheidest du den Grundsatz der Abgabe:

- **Nur intern (über Pendenzen)**: nur die verantwortlichen Personen reichen ein – angemeldet, direkt
  in ihrer Pendenz. Es gibt keinen Link und keinen persönlichen Link; die Abgabebox findet die Abgabe nicht.
- **Intern und über einen Link**: zusätzlich ohne Anmeldung über einen Link, wie bisher.

Wer verantwortlich ist, wählst du aus dem Personenfeld des Termins bzw. der Personenspalte der Liste
(der Assistent nennt die Zahl gefüllter Einträge) oder bei einer einmaligen Sammlung direkt. Bei
«Nur intern» sind verantwortliche Personen nötig. Beim Prüfen **warnt der Assistent vor Personen ohne
Login**: sie können bei «Nur intern» nicht einreichen. Dieselbe Warnung steht später in der
Übersicht, auch wenn solche Personen erst nachträglich über das Terminfeld oder die Listenspalte
dazukommen. In der Übersicht steht je Abgabe zudem «Nächster Anlass schliesst in … Tagen» sowie
«Nur intern» bzw. «Mit Link» und das Symbol «Link kopieren».

Im letzten Schritt «Passt das so?» fasst der Assistent die Abgabe in wenigen Sätzen zusammen. Daneben
steht eine **Vorschau**: mit Link die Abgabeseite, wie sie Einreichende auf dem Smartphone sehen, bei
«Nur intern» die Pendenz der verantwortlichen Person («So sieht es in der Pendenz aus»). **Etwas
ändern** führt zurück zum ersten Schritt; deine Angaben bleiben erhalten. Nach dem Erstellen zeigt
hocX bei Abgaben mit Link den Link zum Kopieren und einen **QR-Code** zum Herunterladen, z. B. für
einen Aushang.

Eine bestehende Abgabe stellst du später um. Das Umstellen auf «nur intern» fragt nach und löst die
Link-Zuordnungen (die Links selbst bleiben); beim Zurückstellen bekommt die Abgabe wieder die
Standard-Links.

## Datei in der Pendenz hochladen {#upload-pendenz}

Im Pendenz-Dialog (Computer und Smartphone) lädt die verantwortliche Person die Datei für ihr
Abgabefeld direkt hoch. Wer Abgaben verwalten darf, kann das stellvertretend tun. Es gelten die
gleichen Prüfungen wie in der Abgabebox (Dateityp, Grösse, Anzahl, Zeitfenster, Virenprüfung); die
Pendenz erledigt sich mit der ersten geprüften Datei.

## Sammelpendenz und Abgabe {#sammelpendenz-abgabe}

Termin- und Listen-Abgaben führen ihre Pendenzen als [Sammelpendenz](todos.md#sammelpendenz)
(«je Anlass eine Person · erledigt sich mit der Datei»). Aufgabe, Fälligkeit und Personen ändert man
dann in der Abgabe, nicht in der Pendenz. Umgekehrt lässt sich eine Sammelpendenz **Als Abgabe
einsammeln**: ein Abgabefeld je Person, nur intern oder mit Link. Schon Erledigte bleiben erledigt
(Feld gleich geschlossen), eine neu hinzugefügte Person bekommt ihr eigenes Abgabefeld.

## Erste Abgabe einrichten {#einrichten}

1. Öffne **Abgaben** und klicke auf **Neue Abgabe** (oben rechts oder die Kachel am Ende der Liste).
2. **Titel**: Gib der Abgabe einen Namen, z. B. «Badetag-Fotos». Aus dem Titel entsteht beim
   ersten Speichern auch der letzte Teil der Adresse, die oben rechts unter «Öffentlicher Link»
   angezeigt wird.
3. **Verknüpfung (Quelle)**: Wähle, wofür abgegeben wird – *Termine*, *Liste* oder
   *Einzelabgabe*. Was das bedeutet, steht unter [Quelle](#quelle). Schneller geht es mit einer
   der Vorlagen unter «Schnellstart mit Vorlage» (z. B. «Berichte pro Termin»); sie füllen
   Quelle, Zeitraum und Dateiregeln vor, du kannst danach alles anpassen.
4. **Zeitraum**: Lege bei Terminen das [Zeitfenster](#zeitfenster) fest, bei Listen den
   [Stichtag](#stichtag). Bei Einzelabgaben heisst der Schritt **Elemente**: dort legst du die
   [Abgabeelemente](#einzelabgabe-elemente) an, je mit eigenem Stichtag. Beides darfst du leer
   lassen, dann bleibt die Abgabe offen, bis du sie von Hand schliesst.
5. Optional: eine [verantwortliche Person](#verantwortliche) und unter **Erweitert** die
   **Beschreibung** (erscheint für die Einreichenden über dem Upload-Feld),
   [Dateitypen und Grössen](#dateien) und [automatisches Schliessen](#automatisch-schliessen).
   Die Zeile «Erweitert» zeigt die aktuellen Dateiregeln auch im zugeklappten Zustand.
6. **Erreichbar über**: Hake rechts mindestens einen [Link](#links) an. Der Standard-Link ist
   bei neuen Abgaben schon ausgewählt. Ohne Link ist die Abgabe nicht erreichbar.
7. Rechts unter «So verhält sich die Abgabe» fasst hocX in einem Satz zusammen, was du
   eingestellt hast. Lies ihn kurz durch und klicke auf **Abgabe erstellen**.
8. **Link teilen**: Nach dem Erstellen zeigt hocX den fertigen Link der Abgabe zum Kopieren an,
   dazu den QR-Code und den Knopf «Abgabebox öffnen». Später findest du ihn jederzeit auf der
   [Detailseite](#detailseite) der Abgabe unter «Link für Einreichende» oder über «Link kopieren» auf
   der Karte. Schick ihn den Einreichenden, z. B. per Chat oder Elternbrief.

Solange etwas Wichtiges fehlt (Titel, Tag oder Liste), steht neben dem gesperrten Knopf, was
noch offen ist. Die kleinen **?** neben den Feldern erklären die Einstellung kurz und führen
direkt zum passenden Abschnitt dieser Anleitung.

!!! tip "Erst testen, dann verschicken"
    Öffne den Link selbst in einem privaten Browserfenster. Du siehst dann genau, welche
    Abgaben und Abgabefelder gerade offen sind.

## Wofür wird abgegeben? {#quelle}

Unter **Verknüpfung** wählst du die Quelle der Abgabefelder:

| Quelle | Abgabefelder | Zeitraum |
|---|---|---|
| **Termine** | Ein Abgabefeld je Termin mit dem gewählten **Tag**, z. B. alle Termine mit dem Tag «Badetag». | [Zeitfenster](#zeitfenster) je Termin |
| **Liste** | Ein Abgabefeld je Eintrag der gewählten [Liste](listen.md), z. B. je Lagergruppe. | ein gemeinsamer [Stichtag](#stichtag) |
| **Einzelabgabe** | Von Hand angelegte [Abgabeelemente](#einzelabgabe-elemente) – unabhängig von Terminen und Listen. Neu angelegt gibt es eines, das wie die Abgabe heisst. | je Element optionaler Start und Stichtag |

Die Abgabefelder folgen der Quelle laufend: Bekommt ein neuer Termin den Tag oder kommt ein
Listeneintrag dazu, erscheint automatisch ein neues Abgabefeld. Wird ein Termin gelöscht oder
verliert er den Tag, fällt sein Abgabefeld weg.

Mit **Sortierung** legst du fest, in welcher Reihenfolge die Abgabefelder in der Übersicht und
in der öffentlichen Abgabebox stehen: nach Datum, alphabetisch oder nach Nähe zu heute.

!!! note "Namen in Listen-Abgaben"
    Ist die erste Spalte der Liste eine Person, zeigt die öffentliche Abgabebox nur deren
    Initialen (z. B. «M.S.»), nie den vollen Namen.

## Zeitfenster bei Termin-Abgaben {#zeitfenster}

Bei Termin-Abgaben hat jedes Abgabefeld sein eigenes Zeitfenster, berechnet aus dem Datum des
Termins:

- **Tage vor dem Termin**: ab wann das Abgabefeld offen ist.
- **Tage nach dem Termin**: bis wann es offen bleibt. Gezählt wird ab dem **letzten Tag** des
  Termins.

**Beispiel:** Der Badetag ist am 14.03. Du stellst *3 Tage vor dem Termin* und *7 Tage nach
dem Termin* ein. Das Abgabefeld ist dann vom **11.03. bis und mit 21.03.** offen.

**Mehrtägiger Termin:** Das Lager dauert vom 14.03. bis 18.03. Mit denselben Werten öffnet das
Abgabefeld am **11.03.** (3 Tage vor dem ersten Tag) und bleibt bis und mit **25.03.** offen
(7 Tage nach dem letzten Tag).

**Leere Felder** bedeuten «ohne Begrenzung auf dieser Seite»:

| Tage davor | Tage danach | Verhalten |
|---|---|---|
| 3 | 7 | offen vom 11.03. bis 21.03. |
| 3 | leer | öffnet am 11.03. und bleibt offen, bis du es schliesst |
| leer | 7 | sofort offen, schliesst am 21.03. |
| leer | leer | sofort offen, bis du es von Hand schliesst |

Vor Beginn des Zeitfensters sehen die Einreichenden das Abgabefeld noch nicht. Nach dem Ende
verschwindet es aus der Abgabebox, ausser du hast [Nach dem Ende offen halten](#offen-halten)
eingeschaltet.

## Elemente einer Einzelabgabe {#einzelabgabe-elemente}

Bei einer Einzelabgabe legst du die Abgabefelder selbst an: im Schritt **Elemente** mit
«+ Element», je mit **Name**, optionalem **Start** und **Stichtag**; das Papierkorb-Symbol entfernt
ein Element. Im Schritt **Verantwortlich** wählst du je Element eine oder mehrere Personen.

Jedes Element verhält sich wie ein Termin einer Termin-Abgabe: eine eigene Zeile auf der Detailseite, in
der Abgabebox einzeln wählbar, eine eigene [Pendenz](#verantwortliche) für die Verantwortlichen
(fällig am Stichtag), eigener Fortschritt und ein eigener Ordner im ZIP-Download. Ohne Start ist
ein Element sofort offen, ohne Stichtag bleibt es offen, bis du es von Hand schliesst.

!!! warning "Element entfernen"
    Entfernst du ein gespeichertes Element, werden beim Speichern auch die dafür eingereichten
    Dateien gelöscht. hocX fragt deshalb vorher nach.

## Stichtag bei Listenabgaben {#stichtag}

Listenabgaben haben einen gemeinsamen **Stichtag** für alle Abgabefelder. Bis und
mit diesem Tag kann abgegeben werden, danach ist die Abgabe in der Abgabebox nicht mehr
sichtbar.

Lässt du den Stichtag leer, bleibt die Abgabe offen, bis du die Abgabefelder von Hand
[schliesst](#schliessen).

## Nur Termine bestimmter Zyklen {#zyklus}

Bei Termin-Abgaben kannst du unter **Zyklus** die Termine auf bestimmte Zyklen beschränken,
z. B. nur auf den *aktuellen Zyklus* oder zusätzlich den *vorherigen Zyklus (−1)*. Mehrere
Zyklen lassen sich kombinieren.

- Der aktuelle Zyklus richtet sich nach dem heutigen Datum und wechselt automatisch. Eine
  Abgabe «Badetag-Fotos» mit *aktuellem Zyklus* zeigt nach dem Zykluswechsel also von selbst
  die Badetage des neuen Jahres.
- *Alle Zyklen (kein Filter)* berücksichtigt jeden Termin mit dem Tag, egal wie alt.

Wie Zyklen funktionieren, steht unter [Zyklen & Vorlagen](vorlagen.md).

## Dateitypen, Anzahl und Grösse {#dateien}

- **Erlaubte Dateitypen**: Wähle einzelne Typen oder ganze Gruppen (PDF, Office-Dateien,
  Bilddateien, Apple-Dateien, Videos). Ohne Auswahl sind alle angebotenen Dateitypen erlaubt,
  auch Videos. hocX prüft zusätzlich, ob der Inhalt einer Datei wirklich zur Endung passt.
- **Max. Dateien**: wie viele Dateien ein Abgabefeld **insgesamt** aufnehmen kann (Standard: 5).
  Gezählt werden alle Dateien aller Einreichungen dieses Abgabefelds, auch Dateien, die
  jemand in der App unter *Dateien* oder *Fotos* mit diesem Abgabefeld verknüpft hat (siehe
  [Ablage](#ablage)). Leer = unbegrenzt.
- **Max. Grösse (MB)**: Höchstgrösse je Datei, zwischen 1 und 100 MB (Standard: 20 MB).
- **Max. Grösse je Video**: Höchstgrösse je Video (MP4, M4V, MOV), zwischen 1 und 1024 MB
  (Standard für neue Abgaben: 1024 MB, wie in der Galerie), mit dem Schalter **Videos annehmen**.
  Erscheint, sobald die erlaubten Dateitypen Videos zulassen. Abgaben, die es vor hocX 1.10 schon
  gab, nehmen über die Abgabebox erst Videos an, wenn du «Videos annehmen» einschaltest – auch wenn
  alle Dateitypen erlaubt sind. Wählst du eine Videoendung aus, wird der Schalter eingeschaltet.

!!! note "Videos"
    Eingereichte Videos verarbeitet hocX wie Videos in der Galerie: Der Standort wird beim
    Speichern aus der Datei entfernt (mit «Standort mitsenden» bleiben die Koordinaten nur für
    Personen mit Standortrecht sichtbar), danach entstehen Standbild, Vorschau und – sofern unter
    *Einstellungen* die Abspielkopien eingeschaltet sind – eine abspielbare Kopie. Bis dahin
    zeigt die Abgabe «Wird verarbeitet». Grosse Videos zählen voll zum Speicherkontingent der
    Organisation.

Die Einreichenden sehen in der Abgabebox, wie viele Dateien schon hochgeladen sind. Wäre die
Höchstzahl überschritten, lehnt die Abgabebox den Upload mit einem Hinweis ab, wie viele Dateien
noch möglich sind.

!!! note "Gleiche Datei zweimal"
    Reicht jemand exakt dieselbe Datei für dasselbe Abgabefeld nochmals ein, bestätigt die
    Abgabebox den Upload wie gewohnt, speichert die Datei aber nur einmal. Bei sehr ähnlichen
    Bildern erhalten die Einreichenden einen Hinweis.

## Automatisch schliessen {#automatisch-schliessen}

Unter **Automatisch schliessen** legst du fest, ob ein Abgabefeld nach einer Einreichung von
selbst schliesst:

- **Nie** (Standard): Das Abgabefeld bleibt offen, bis das Zeitfenster bzw. der Stichtag
  vorbei ist oder du es von Hand schliesst. Weitere Dateien kommen einfach dazu.
- **Nach der ersten Abgabe**: Sobald jemand einmal etwas eingereicht hat, schliesst das
  Abgabefeld. Praktisch, wenn je Termin oder Listeneintrag genau eine Einreichung erwartet wird.
- **Sobald Höchstzahl erreicht**: Das Abgabefeld schliesst, wenn die
  [Höchstzahl an Dateien](#dateien) erreicht ist. Dafür muss *Max. Dateien* ausgefüllt sein.

Ein automatisch geschlossenes Abgabefeld kannst du jederzeit
[wieder öffnen](#schliessen).

## Nach dem Ende offen halten {#offen-halten}

Hat die Abgabe ein Ende (Tage nach dem Termin oder einen Stichtag), erscheint im Formular ein
Häkchen, um Abgabefelder **nach dem Ende offen zu halten**. Ist es gesetzt,

- schliesst ein Abgabefeld am Ende des Zeitfensters bzw. am Stichtag **nicht**, sondern erst
  nach den Regeln unter [Automatisch schliessen](#automatisch-schliessen) oder wenn du es von
  Hand schliesst;
- bleibt die [Pendenz](#verantwortliche) trotzdem am Ende fällig und wird danach überfällig.
  So kann jemand verspätet noch abgeben, die Verspätung bleibt aber sichtbar.

## Verantwortliche Person {#verantwortliche}

Unter **Verantwortliche Person** legst du fest, wer für die Abgabe zuständig ist:

- **Termine**: ein Personenfeld des Termins (*Spezial 1* bis *Spezial 3*, bzw. die Namen, die
  deine Organisation diesen Feldern unter Organisation › Profil gegeben hat).
- **Liste**: eine Listenspalte, die Personen enthält.
- **Einzelabgabe**: die Personen, die du je [Element](#einzelabgabe-elemente) wählst.

Steht dort mehr als eine Person, sind sie gemeinsam verantwortlich.

Was dann passiert:

1. **Pendenz je Abgabefeld**: Für jedes Abgabefeld mit verantwortlicher Person entsteht eine
   Pendenz unter [Todos](todos.md), z. B. «Badetag-Fotos: Badetag Mai». Fällig ist sie am Ende
   des Zeitfensters bzw. am Stichtag, und sie enthält den direkten Link auf dieses
   Abgabefeld. Titel, Personen, Fälligkeit und Link folgen der Abgabe, wenn du sie änderst.
   Voraussetzung: Die Abgabe ist über mindestens einen [Link](#links) erreichbar.
2. **E-Mails**: Die Personen bekommen eine Mail über die neue Pendenz und, sobald die Pendenz
   durch eine Einreichung erledigt ist, die Mail **«Abgabe eingegangen»**. Beide kommen nur,
   wenn die Person ein Konto mit E-Mail-Adresse hat und die Mails in ihrem Benutzerprofil unter
   **Benachrichtigungen** eingeschaltet sind («Neue Aufgaben», «Abgabe eingegangen»). Auch die
   Erinnerungen vor und nach der Fälligkeit gelten für diese Pendenzen.
3. **Erledigt**: Die Pendenz wird mit der **ersten sauber geprüften Datei** automatisch
   erledigt. Dateien, die noch in der [Virenprüfung](#virenscan) sind, zählen noch nicht;
   die Pendenz wird erledigt, sobald die Prüfung sie freigibt. Als Erledigt-Zeitpunkt gilt die
   Einreichung, nicht das Ende der Prüfung.
4. **Bussen**: Habt ihr unter *Pendenzen-Bussen* Regeln für zu spät erledigte Pendenzen, gelten
   sie auch hier. Wer nach der Fälligkeit abgibt, bekommt die Busse wie bei jeder anderen
   Pendenz (siehe [Bussen](finanzen.md#bussen)).
5. **Von Hand geschlossen**: Schliesst du ein Abgabefeld, ohne dass eine geprüfte Datei
   vorliegt, wird die offene Pendenz **abgebrochen** – ohne Busse. Öffnest du das Abgabefeld
   wieder, ist auch die Pendenz wieder offen.

Fällt ein Abgabefeld weg (Termin gelöscht, Tag oder Zyklus gewechselt, verantwortliche Person
entfernt), verschwindet seine offene Pendenz. Hat jemand in der Pendenz schon Notizen oder
Dateien erfasst, wird sie stattdessen abgebrochen. Erledigte Pendenzen bleiben stehen.

## Bei neuen Abgaben melden {#melden}

Im Formular der Abgabe (Schritt mit den Prüfern) legst du unter **Bei neuen Abgaben melden** fest,
ob und wann hocX meldet, dass neue Dateien eingegangen sind:

- **Aus**: keine Meldung.
- **Sofort**: kurz nach dem Eingang; mehrere Dateien innert weniger Minuten kommen in einer Meldung.
- **Täglich um 18:00**: alle neuen Dateien des Tages gesammelt in einer Meldung.

Neue Abgaben stehen zu Beginn auf **Täglich um 18:00**, bestehende Abgaben auf **Aus**. Gemeldet
werden nur Dateien, die nach dem Einschalten eingehen und die Virenprüfung bestanden haben; jede
Datei genau einmal. Zurückgezogene Dateien zählen nicht.

**An wen**: Mit **Prüfer bzw. Verwaltung** geht die Meldung an die [Prüfer](#detailseite) der
Abgabe, ohne Prüfer an alle mit dem Recht «Abgaben verwalten». Mit **Bestimmte Personen** wählst du
die Empfänger selbst – nur Personen, die diese Abgabe sehen dürfen. Wer die Abgabe beim Versand
nicht (mehr) sehen darf, bekommt nichts.

Die Meldung nennt nur den Titel der Abgabe und die Anzahl neuer Dateien, nie Dateinamen, Inhalte
oder die Namen der Einreichenden; bei einer vertraulichen Abgabe enthält die E-Mail auch den Titel
nicht. Ob sie per E-Mail oder nur in hocX kommt, wählt jede Person in ihren
[Benachrichtigungen](benachrichtigungen.md#kategorien) («Neue Abgaben»). In hocX erscheint der
Eintrag gleich nach dem Eingang, die E-Mail zum gewählten Zeitpunkt.

## Persönlicher Link für Verantwortliche {#persoenlicher-link}

Verantwortliche bekommen in den Mails zu ihrer Abgabe-Pendenz (neue Pendenz, Erinnerung,
«Abgabe eingegangen») einen **eigenen Link** zu ihrem Abgabefeld – auch Personen ohne Login, wenn
für sie Mails ohne Login eingeschaltet sind. Was der Link erlaubt, stellst du bei der Abgabe unter
**Persönlicher Link für Verantwortliche** ein:

| Einstellung | Was die Person kann |
|---|---|
| **Ansehen, zurückziehen und neu abgeben** (Standard für neue Abgaben) | Dateien und Stand sehen und herunterladen, die Abgabe zurückziehen und neue Dateien hochladen |
| **Nur ansehen** | Dateien und Stand sehen und herunterladen |
| **Kein persönlicher Link** | nichts, die Mails enthalten keinen Link (Standard für bestehende Abgaben) |

Wofür das gut ist: Gibt jemand über den gemeinsamen Abgabebox-Link etwas Falsches für eine Person
ab, erfährt sie es per Mail und kann die Abgabe selbst korrigieren.

- **Zurückziehen** löscht nicht sofort. Die Dateien zählen danach nicht mehr zur Abgabe, die
  Pendenz ist wieder offen, und alle, die Abgaben verwalten, bekommen eine Mail
  ([Änderungen an Abgaben](benachrichtigungen.md#kategorien)). Im Abgabefeld steht, wie viele
  Dateien zurückgezogen wurden; mit **Zurückgezogene wiederherstellen** nimmst du sie wieder zur
  Abgabe – aber nur, solange die erlaubte Anzahl Dateien im Abgabefeld nicht überschritten wird
  (inzwischen neu abgegebene Dateien zählen mit). Nach **30 Tagen** löscht hocX zurückgezogene Dateien endgültig. Direkt verknüpfte Fotos
  werden dann nur von der Abgabe gelöst und bleiben unter «Dateien».
- **Nach dem Zurückziehen nur noch über den persönlichen Link** (Option bei «Ansehen, zurückziehen
  und neu abgeben»): Das Abgabefeld verschwindet dann aus der gemeinsamen Abgabebox, bis die
  zurückgezogenen Dateien wiederhergestellt oder gelöscht sind. So kann niemand anderes erneut
  etwas Falsches abgeben, die verantwortliche Person gibt über ihren Link neu ab.
- **Neu abgeben** prüft die Dateien wie jede Abgabe (Dateitypen, Grösse, Anzahl, Virenprüfung)
  und geht im Zeitfenster der Abgabe. Nach dem Ende nur mit «Nach dem Ende offen halten» oder
  nachdem die Person ihre Abgabe zurückgezogen hat. Ein geschlossenes Abgabefeld und eine
  deaktivierte Abgabe lassen sich über den Link nur noch ansehen.
- Jeder Link gilt ab dem Versand der Mail so viele Tage, wie unter **Gültigkeit des Links** steht
  (1–90, Standard **30**), und nur für diese Person und dieses Abgabefeld. Ist die Person nicht
  mehr verantwortlich, schaltest du die Option aus oder ist die Abgabe gelöscht, funktioniert er
  nicht mehr. Alle gültigen Links siehst du unter
  [Organisation › Zugangslinks](einstellungen.md#zugangslinks).

## Upload-Links {#links}

Die öffentliche Abgabebox ist nur über einen Link erreichbar. Die Adresse enthält einen
zufälligen Schlüssel: **Wer den Link hat, kann hochladen** – für alle Abgaben, die über diesen
Link erreichbar sind.

Links verwaltest du in der Abgaben-Übersicht über den Knopf **Teilen-Links** oben rechts (die Zahl
dahinter zeigt, wie viele es gibt), auf der Detailseite im Aktionsmenü oder im Abgabe-Formular über
**Abgabe-Links verwalten**.
Dort kannst du:

- **mehrere Links** anlegen, jeweils mit einem Namen, den nur ihr seht, z. B. «Eltern» und
  «Leiterteam». So kannst du verschiedenen Gruppen verschiedene Abgaben zeigen;
- einen Link **umbenennen** und die Adresse kopieren;
- einen Link **als Standard festlegen**. Der Standard-Link ist bei neuen Abgaben vorausgewählt.
  Jede Organisation startet mit einem Standard-Link;
- mit **Neuen Schlüssel erzeugen** eine neue Adresse erzeugen. Die **alte Adresse wird sofort
  ungültig**. Das ist der Weg, wenn ein Link in falsche Hände geraten ist. Danach den neuen
  Link wieder verteilen;
- einen Link **löschen**. Auch dann funktioniert die Adresse nicht mehr.
- eine **Frist** setzen («Gültig bis»). Ein neuer Link gilt als Vorschlag 90 Tage; du kannst ein
  anderes Datum wählen oder ihn bewusst **unbefristet** anlegen. Nach Ablauf antwortet die
  Abgabebox für diesen Link, als gäbe es ihn nicht; die Frist lässt sich jederzeit verlängern
  oder aufheben. Bestehende Links und der Standard-Link, mit dem eine Organisation startet,
  sind unbefristet, bis du eine Frist setzt.

!!! tip "Je Anlass ein eigener Link"
    Wer einen unbefristeten Link einmal erhalten hat, sieht auch alle künftigen Abgaben, die
    darüber erreichbar sind. Für ein Lager oder einen Anlass lohnt sich ein eigener Link mit
    Frist statt des Standard-Links.

Welche Abgabe über welche Links erreichbar ist, legst du in der Abgabe selbst unter
**Erreichbar über** fest. Pendenzen verweisen immer auf einen gültigen Link: Erzeugst du einen
neuen Schlüssel, passt hocX die Links in den Pendenzen an.

!!! warning "Link vertraulich behandeln"
    Teile den Link nur mit den Personen, die etwas abgeben sollen. Ein Link in einem
    öffentlichen Beitrag oder einer offenen Gruppe erlaubt allen, Dateien hochzuladen.

## Übersicht {#fortschritt}

Die Übersicht unter **Abgaben** zeigt jede Abgabe als Karte:

- **Titel** und darunter eine Zeile, für wen und bis wann gesammelt wird, z. B. «Für jeden Anlass
  mit Tag «Teamanlass» · jeweils bis 14 Tage danach», «Für jeden Eintrag der Liste
  «Sponsoring» · bis 04.07.2027» oder «Einmalige Sammlung · offen, bis du sie schliesst».
- Eine **grosse Zahl mit Balken**, z. B. «1 von 9», und darunter, was gezählt wird: «Anlässe mit
  Einreichung», «Einträge mit Einreichung» bzw. «Abgabefelder mit Einreichung». Gezählt wird jedes
  Abgabefeld genau einmal: mit geprüfter Datei, mit Datei in der Virenprüfung oder von Hand
  geschlossen. Nur infizierte Dateien zählen nicht.
- **Etiketten** rechts neben dem Zähler: «Nächster Anlass schliesst in 5 Tagen» (das nächste offene,
  noch leere Abgabefeld), «1 fehlt noch» (wenn nichts mehr später öffnet und nur noch wenige
  fehlen), «… in Prüfung» und «… infiziert».
- Ein **Hinweis** der Abgabebox steht als eine Zeile mit Textlink, z. B. «**Zurzeit nicht in der
  Abgabebox** · Öffnet am 23.01.2027» mit **Zeitfenster bearbeiten**.
- Oben rechts das Symbol **Link kopieren** (nur mit Link; nach dem Kopieren kurz ein Häkchen und die
  Meldung «Link kopiert») und das Aktionsmenü (⋮) mit **Bearbeiten** und **Löschen**.
- Unten **Mit Link** bzw. **Nur intern** und **Öffnen**. Ein Klick irgendwo auf die Karte öffnet die
  Abgabe ebenfalls. Alle Karten einer Reihe sind gleich hoch.

Abgabefelder ohne Zeitfenster («offen, bis von Hand geschlossen») und Abgaben mit
[Nach dem Ende offen halten](#offen-halten) sind nie überfällig. Bei Einzelabgaben zählt der
Zeitraum jedes Elements einzeln. Wer nur zugewiesene Abgaben sieht, sieht die Zahlen nur für diese.
Auf dem Smartphone stehen dieselbe Zeile, die Zahl und die Hinweise in der Zeile der Abgabe.

## Detailseite {#detailseite}

**Öffnen** oder ein Klick auf den Titel führt zur Detailseite der Abgabe (mit eigener Adresse, die
Zurück-Taste des Browsers führt wieder zur Übersicht). Oben stehen der Satz zur Abgabe mit den
Verantwortlichen, **Bearbeiten** und das Aktionsmenü (alle Dateien als ZIP, Abgabe-Links verwalten,
Löschen), die Zahl «1 von 9 · 2 Dateien» und bei Abgaben mit Link der Kasten **Link für
Einreichende** mit **Kopieren** und dem QR-Code (Symbol daneben, «Abgabe teilen», «QR-Code
herunterladen»).

Darunter vier Reiter:

- **Einreichungen**: eine Tabelle mit Anlass bzw. Eintrag (bei Terminen mit Datum), Status, Anzahl
  Dateien und Verantwortlichen. Die Filter **Alle**, **Fehlt** (offen oder überfällig, ohne
  Einreichung), **Abgegeben** (eingereicht oder geschlossen) und **Noch nicht offen** zeigen je die
  Anzahl. Ein Klick auf den Namen öffnet das [Abgabefeld](#schliessen).
- **Dateien**: alle eingereichten Dateien mit Abgabefeld und Prüfstatus, zum Öffnen, Herunterladen
  oder Löschen, dazu **Alle Dateien (.zip)**.
- **Einstellungen**: für wen, Zeitraum, Einreichen über, Verantwortliche, Dateitypen und Grössen;
  **Einstellungen bearbeiten** öffnet das Formular.
- **Verlauf**: die letzten Ereignisse der ganzen Abgabe (Datei empfangen, geprüft, geschlossen …).

Der Status eines Abgabefelds:

| Status | Bedeutung |
|---|---|
| **Eingereicht** | Es liegen Dateien vor, das Abgabefeld nimmt weiterhin Dateien an. |
| **In Quarantäne** | Mindestens eine Datei wartet auf die Virenprüfung. |
| **Prüfung fehlgeschlagen** | Eine Datei konnte nicht geprüft werden. |
| **Geschlossen** | Von Hand oder automatisch geschlossen. |
| **Offen, noch nichts** | Das Zeitfenster läuft (oder es gibt keines), es wurde noch nichts eingereicht. |
| **Öffnet am …** / **Noch nicht offen** | Das Zeitfenster hat noch nicht begonnen. |
| **Überfällig** | Das Zeitfenster bzw. der Stichtag ist vorbei, ohne Einreichung. |

### Stufe der Abgabe {#stufe}

Im Aktionsmenü der Detailseite legt **Stufe ändern** die Stufe der Abgabe fest: **Intern**
(Standard) oder **Vertraulich**. Die eingereichten Dateien und die Alben der Abgabe erhalten diese
Stufe.

- Eine vertrauliche Abgabe sehen nur Personen, deren Rolle «Vertraulich» sieht und die mit dem
  zweiten Faktor angemeldet sind.
- Über Abgabe-Links und persönliche Links ist eine vertrauliche Abgabe nicht erreichbar: eingereicht
  wird dann nur angemeldet. Persönliche Links zeigen vertrauliche Dateien nicht.
- Hochstufen darf, wer Abgaben verwaltet. **Stufe senken** braucht eine Begründung und die
  Bestätigung mit dem zweiten Faktor; die Änderung wird protokolliert.

### Laufend und abgeschlossen {#abgeschlossen}

Über der Liste wählst du zwischen **Laufend** und **Abgeschlossen**. Eine Abgabe ist abgeschlossen,
sobald jedes Abgabefeld eine geprüfte Datei hat oder geschlossen ist (Dateien in der Virenprüfung
zählen noch nicht) und nichts mehr dazukommen kann:

- **Einzelabgabe**: sobald jedes Element abgegeben oder geschlossen ist,
- **Termine**: kein Zeitfenster endet mehr in der Zukunft,
- **Liste**: der Stichtag ist vorbei; ohne Stichtag zählt der aktuelle Stand der Liste.

Abgeschlossene Abgaben bleiben voll bearbeitbar. Kommt ein neues Abgabefeld dazu (neuer Termin,
neuer Listeneintrag) oder öffnest du eines wieder, ist die Abgabe automatisch wieder laufend. Der
Stand wird bei jeder Änderung und zusätzlich regelmässig im Hintergrund nachgeführt.

## Abgabefeld schliessen und wieder öffnen {#schliessen}

Klicke auf der Detailseite auf ein Abgabefeld. Im Fenster findest du unter den Dateien den Knopf
**Abgabefeld schliessen**. Ein geschlossenes Abgabefeld verschwindet sofort aus der öffentlichen
Abgabebox, auch wenn sein Zeitfenster noch läuft. Bereits eingereichte Dateien bleiben
erhalten.

Läuft gerade ein Upload, während du das Abgabefeld schliesst, die Abgabe deaktivierst, sie vom
Upload-Link nimmst oder den Link entziehst, prüft hocX vor dem Speichern noch einmal: Die Dateien
werden dann nicht gespeichert, und die einreichende Person sieht die Meldung «Die Abgabe wurde
während des Uploads geschlossen oder geändert. Die Dateien wurden nicht gespeichert.» Dasselbe gilt
für den [persönlichen Link](#persoenlicher-link).

Mit **Wieder aufschalten** öffnest du ein geschlossenes Abgabefeld wieder – egal ob du es von
Hand geschlossen hast oder ob es [automatisch](#automatisch-schliessen) geschlossen wurde. Die
bisherigen Dateien bleiben, neue kommen dazu. Läuft das Zeitfenster bzw. der Stichtag nicht
mehr, bleibt das Abgabefeld in der Abgabebox trotzdem unsichtbar, ausser
[Nach dem Ende offen halten](#offen-halten) ist eingeschaltet.

Wie sich Schliessen und Öffnen auf die Pendenz auswirkt, steht unter
[Verantwortliche Person](#verantwortliche).

## Virenprüfung {#virenscan}

Jede hochgeladene Datei wird auf Schadsoftware geprüft, bevor sie freigegeben wird. Ist die
Virenprüfung gerade nicht erreichbar, steht das unten in der Abgaben-Übersicht.

- **Infizierte Datei beim Hochladen**: Die Abgabebox lehnt den Upload ab, die Datei wird nicht
  gespeichert.
- **Prüfung gerade nicht möglich**: Die Datei wird angenommen, bleibt aber in **Quarantäne**.
  Solange sie geprüft wird, ist sie **gesperrt**: Du siehst ihren Namen, kannst sie aber weder
  öffnen noch herunterladen.
- **Erneute Prüfung**: Dateien in Quarantäne prüft hocX **automatisch** nochmals, bis die
  Prüfung gelingt. Du musst nichts tun. Ist die Datei sauber, wird sie freigegeben (und eine
  zugehörige Pendenz erledigt). Erweist sie sich als infiziert, bleibt sie dauerhaft
  **gesperrt** und ist als «Schadware» markiert.

Im Fenster eines Abgabefelds zeigt das **Log**, was mit jeder Einreichung passiert ist, z. B.
«Datei empfangen», «Scan: Sauber» oder «Rescan: Schadware».

## Dateien ansehen und herunterladen {#herunterladen}

- **Einzelne Dateien**: Im Reiter **Dateien** der Detailseite oder im Fenster eines Abgabefelds.
  Geprüfte Dateien lassen sich mit einem Klick öffnen oder über das Download-Symbol herunterladen.
  Mit dem Löschen-Symbol entfernst du eine Datei endgültig – sie verschwindet dann auch aus
  Fotos und Alben.
- **Alle herunterladen**: Im Reiter **Dateien** (bzw. im Aktionsmenü der Detailseite) lädt **Alle Dateien (.zip)** alle Dateien der
  Abgabe als ZIP-Datei herunter. Bei mehreren Abgabefeldern gibt es **einen Ordner je
  Abgabefeld** (z. B. je Termin). Enthalten sind nur **geprüfte** Dateien; Dateien in
  Quarantäne oder mit Schadware fehlen. Auch Dateien bereits geschlossener Abgabefelder und
  Dateien, die in der App mit der Abgabe verknüpft wurden, sind dabei.

## Wo die Dateien landen {#ablage}

Eingereichte Dateien bleiben nicht nur in der Abgabe:

- **Bilder** erscheinen zusätzlich unter **Fotos**, alle anderen Dateien unter **Dateien**
  (siehe [Dateien & Dokumente](dateien.md)). Dort sind sie mit ihrer Abgabe verknüpft, und ein
  Klick auf die Verknüpfung führt zurück zur Abgabe.
- Umgekehrt kannst du beim Hochladen unter **Fotos** oder **Dateien** als **Bezug** ein
  Abgabe-Element wählen, also ein Abgabefeld einer Abgabe. Die Datei zählt dann wie eine
  Einreichung: Sie erscheint im Abgabefeld, zählt zur Höchstzahl an Dateien und erledigt eine
  offene Pendenz, sobald sie geprüft ist. Dabei gelten die Regeln der Abgabe (Dateitypen,
  Grösse, Anzahl). Anders als die öffentliche Abgabebox geht das auch bei geschlossenen
  Abgabefeldern.

## Anzeigedatum der Bilder bei Termin-Abgaben {#anzeigedatum}

Kommen Bilder über eine Abgabe zu einem **Termin**, sortiert hocX sie unter **Fotos** am
Termin-Datum ein – auch wenn die Kamera ein anderes Datum gespeichert hat oder das Bild kein
Aufnahmedatum hat. Das ist das **Anzeigedatum**: Es gilt nur für Sortierung und Anzeige in hocX.
Das Aufnahmedatum in der Bilddatei bleibt unverändert.

- Geändert werden nur Bilder, deren eigenes Datum **ausserhalb** des Termins liegt; bei einem
  mehrtägigen Termin bleiben alle Bilder vom ersten bis zum letzten Tag, wie sie sind. Sonst gilt
  der erste Tag des Termins.
- Nicht geändert werden Bilder aus Listen- und Einzelabgaben (kein Termin), Bilder mit von Hand
  korrigiertem Aufnahmedatum, Bilder zu einem vertraulichen Termin und Bilder, die vor dem Termin
  eingehen.
- Im **Verlauf** der Abgabe und im Log eines Abgabefelds steht dazu ein Hinweis, z. B.
  «Anzeigedatum von 12 Bildern auf 14.06.2026 gesetzt». Mit **Abgaben verwalten** hast du drei
  Möglichkeiten:
  - **Rückgängig** – das Anzeigedatum wird entfernt, es gilt wieder das eigene Datum der Bilder.
  - **Bestätigen** – so lassen; der Hinweis ist erledigt.
  - **Aufnahmedatum auch ändern** (braucht zusätzlich **Fotos verwalten**) – nach einer Rückfrage
    wird das Termin-Datum als korrigiertes Aufnahmedatum gesetzt und auch in die Bilddateien
    geschrieben. Das ursprüngliche Aufnahmedatum bleibt in hocX gespeichert und lässt sich in den
    Bilddetails mit **Original wiederherstellen** zurückholen.
  Ohne dieses Recht steht beim Hinweis «Ändern kann es, wer die Abgabe verwaltet.». Konnten beim
  Überschreiben nicht alle Bilder geändert werden, steht darüber rot «2 von 12 Bildern konnten nicht
  geändert werden».
- Mehrere Uploads zum selben Termin stehen in einer Zeile («3 Uploads · …») mit **Alle
  rückgängig** und **Alle bestätigen**; **Uploads einzeln anzeigen** öffnet die einzelnen Uploads.
- In den Bilddetails steht beim Aufnahmedatum zusätzlich «Angezeigt am … – Termin-Datum der
  Abgabe.».
- Abgabe-Bilder, die schon vor diesem Update eingereicht wurden, behandelt hocX nach dem Update
  von selbst nach denselben Regeln.

In der Foto-Zeitleiste nennt die Tagesüberschrift bei Abgabe-Bildern auch den Termin des Tages,
z. B. «Waldtag · Bilder Scharanlass». Abgabe-Bilder ohne eigenen Termin bekommen ihn wie direkt
hochgeladene Fotos über ihr Aufnahmedatum. Vertrauliche Termine erscheinen dort nie.

## Grenzen und häufige Fragen {#grenzen}

**Wie viel Platz haben wir?**
Die Einreichungen zählen zum Speicherkontingent deiner Organisation. Ist es erreicht, lehnt die
Abgabebox weitere Uploads mit einem Hinweis ab. Den Stand siehst du unter Organisation › [*Abo & Nutzung*](einstellungen.md#abo).

**Wie viele Dateien gehen auf einmal?**
In einem Upload-Vorgang sind höchstens 50 Dateien möglich. Wer mehr hat, lädt in mehreren
Durchgängen hoch – sofern die [Höchstzahl je Abgabefeld](#dateien) das zulässt.

**Was ist der Sicherheitscheck?**
Vor dem Hochladen prüft ein Captcha (Friendly Captcha) ohne Cookies und ohne Tracking, dass ein
Mensch hochlädt. Der Check läuft meist von selbst; er gilt eine Weile, damit nicht jede Datei
einzeln geprüft werden muss. Meldet die Abgabebox «Sicherheitscheck abgelaufen», kurz warten und
nochmals versuchen.

**Kann jemand eine Einreichung zurückziehen?**
Nein. Einreichende können hochgeladene Dateien weder sehen noch löschen. Wurde etwas Falsches
eingereicht, löschst du die Datei in der Abgabe (siehe [Herunterladen](#herunterladen)).

**Sehen Einreichende, was andere hochgeladen haben?**
Nein. Sie sehen nur, wie viele Dateien für ein Abgabefeld schon eingegangen sind.

**Werden GPS-Daten von Fotos übernommen?**
Nur wenn die einreichende Person «GPS-Daten des Bildes mitsenden» angehakt lässt. Ohne Häkchen
werden die Standortdaten vor dem Speichern entfernt.

**Werden Einreichungen irgendwann gelöscht?**
Nur wenn ihr das wollt: Unter Organisation › Datenschutz gibt es bei den [Aufbewahrungsfristen](einstellungen.md#aufbewahrung) die
Regel «Einreichungen der Abgabebox nach Abgabeschluss löschen». Sie ist ausgeschaltet, bis ihr
sie einschaltet. Löschst du eine ganze Abgabe, werden alle ihre eingereichten Dateien
mitgelöscht.

**Was heisst «Nur intern»?**
Bei «Nur intern» gibt es keinen Link: nur die verantwortlichen Personen reichen ein – angemeldet,
direkt in ihrer Pendenz («Datei auswählen» im Abschnitt Dateien). Wer Abgaben verwalten darf, kann
dort stellvertretend hochladen. Personen ohne Login können so nicht einreichen; die Übersicht warnt,
wenn das betrifft. Mit «Intern und über einen Link» geht zusätzlich der Link wie bisher.

**Warum kann eine Person nicht einreichen?**
Bei «Nur intern» braucht die Person ein Login und muss verantwortlich sein. Die Übersicht warnt vor
Personen ohne Login. Wer Abgaben verwalten darf, lädt stellvertretend in der Pendenz hoch.

**Warum erscheint eine Abgabe nicht in der Abgabebox?**
Prüfe: Ist mindestens ein Link unter *Erreichbar über* angehakt? Hat das Zeitfenster schon
begonnen bzw. ist der Stichtag noch nicht vorbei? Ist das Abgabefeld geschlossen? Gibt es bei
einer Termin-Abgabe Termine mit dem Tag im gewählten Zyklus?

**Ist die Abgabebox vom Rest von hocX getrennt?**
Ja. Die öffentliche Abgabebox läuft als eigene Anwendung mit stark eingeschränkten Rechten. Sie
sieht nur, was für die Einreichung nötig ist, und hat keinen Zugriff auf eure übrigen Daten.
