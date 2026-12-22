# Rollen & Berechtigungen

Jedes Benutzerkonto gehört genau einem Mandanten (Organisation). Wer in mehreren Organisationen arbeitet,
braucht pro Organisation ein eigenes Konto (mit eigener E-Mail-Adresse).

Was ein Konto darf, bestimmen seine **Rollen**. Eine Rolle bündelt **Berechtigungen**; ein Konto
kann mehrere Rollen haben und erhält dann alle Berechtigungen dieser Rollen zusammen. Rollen
verwaltet, wer die Berechtigung «Benutzer & Rollen verwalten» hat, unter
**Zugriff → Rollen**. Wer überhaupt einen Login bekommt, steht unter
[Mitglieder & Logins](mitglieder.md#login).

## Standardrollen {#standardrollen}

Jede Organisation hat fünf Standardrollen. Admin, Schreiber, Kassier und Leser entsprechen den
früheren festen Rollen; **Präsident** kam mit Version 1.15 dazu und ist zunächst niemandem zugewiesen.

| Rolle | Zugriff | Höchststufe |
|---|---|---|
| Admin | Alle Berechtigungen, auch künftige. Fest, nicht änderbar, nicht löschbar | vertraulich |
| Präsident | Protokolle lesen (auch Entwürfe) und freigeben, alle Pendenzen, Personen mit Kontaktdaten, Kassenbuch, Personenbezogene Daten aller, Dateien, Fotos und Abgaben ansehen, eigene Pendenzen – keine Administrationsrechte | vertraulich |
| Schreiber | Sitzungen, Protokolle, Vorlagen gestalten, Teilnehmende, Dateien & Fotos, Abgaben; alle Bussen lesen | intern |
| Kassier | Entwürfe lesen, Finanzen und Bussen verwalten, alle Bussen lesen, Personen mit Kontaktdaten ansehen, Projekte ansehen | vertraulich |
| Leser | Abgeschlossene Protokolle lesen, PDF-Export, eigene Pendenzen erledigen, eigene Bussen, Projekte ansehen | intern |

!!! info "Leser: Kassenbuch und Einreichungen"
    Organisationen, die **ab Version 1.7** angelegt werden, starten mit einer Leser-Rolle **ohne**
    «Kassenbuch ansehen» und **ohne** «Abgaben ansehen». Ein einfaches Mitgliedskonto sieht damit
    weder die Buchungen noch Dateien, die andere über die Abgabebox eingereicht haben. Wer einer
    Abgabe als Prüfer zugewiesen wird, sieht deren Einreichungen weiterhin; die eigenen Bussen
    bleiben sichtbar.

    **Bestehende Organisationen bleiben unverändert:** dort sieht die Leser-Rolle wie bisher das
    Kassenbuch und alle Einreichungen. Unter **Einstellungen › Rollen** steht dann ein Hinweis mit
    dem Knopf **Hier anpassen**. Ihr entscheidet selbst: Rechte abwählen, «Abgaben ansehen» auf die
    Reichweite «Nur zugewiesene» stellen oder alles lassen, wenn die Kassentransparenz bei euch
    gewollt ist (z. B. laut Statuten). Es gibt keinen Zwang und keine automatische Änderung.

    Wollt ihr in einer neuen Organisation, dass alle Mitglieder die Kasse sehen, hakt ihr in der
    Leser-Rolle «Kassenbuch ansehen» an.

!!! info "Seit 1.19: Kassier mit Kontaktdaten, Projekte für Kassier und Leser"
    Beim Update auf 1.19 bekommt die Standardrolle **Kassier** das Recht **Kontaktdaten ansehen**
    (Adresse, Telefon und Geburtsdatum, damit auch «Personen ansehen»): Rechnungen an eine Adresse ausserhalb der Mitgliederliste
    brauchen es. Das Recht verlangt wie bisher den zweiten Faktor und einen Passkey – Konten mit der
    Rolle Kassier ohne Passkey richten ihn bei der nächsten Anmeldung nach dem bisherigen Faktor ein
    (feste Regel für Rechte mit MFA-Pflicht, ohne Frist; siehe [Passkey-Pflicht](konto.md#passkey-pflicht)).

    Kassier und Leser bekommen zudem **Projekte ansehen**. Geändert werden nur diese Standardrollen;
    eigene Rollen bleiben, wie sie sind. Wer ein Projekt **leitet oder stellvertritt**, darf es mit
    «Projekte ansehen» bearbeiten (Angaben, Status, Abschliessen, Abbrechen, Wiederöffnen, Verknüpfen;
    die Stufe nur erhöhen), aber nicht löschen, archivieren, Leitung, Stellvertretung, Projektart oder
    Kreis ändern und keine Projektarten verwalten – dafür braucht es «Projekte verwalten».

Schreiber, Kassier und Leser lassen sich umbenennen und anpassen, aber nicht löschen. Eigene Rollen
(z. B. «Revisor» oder «Protokollführung») legt man zusätzlich an. Wer Schreib- und Kassierrechte
braucht, bekommt einfach beide Rollen.

## Klassifizierung und Höchststufe {#klassifizierung}

hocX führt ab Version 1.15 schrittweise eine **Klassifizierung** von Inhalten ein. Es gibt drei
Stufen:

| Stufe | Bedeutung |
|---|---|
| Öffentlich | Darf ausserhalb von hocX gezeigt werden – aber nur, wenn der Inhalt zusätzlich **veröffentlicht** ist (siehe [Veröffentlichen](#veroeffentlichen)) |
| Intern | Standard: für die Mitglieder mit dem passenden Recht, wie bisher |
| Vertraulich | Nur für Rollen mit Höchststufe «vertraulich» und nur mit zweitem Faktor |

Jede Rolle hat eine **Höchststufe**: Sie legt fest, bis zu welcher Stufe Konten mit dieser Rolle
Inhalte sehen dürfen. Hat ein Konto mehrere Rollen, gilt die höchste. Standardmässig sind Admin,
Präsident und Kassier «bis vertraulich», Schreiber, Leser und eigene Rollen «bis intern».

- **Zweiter Faktor:** Eine Rolle «bis vertraulich» verlangt MFA wie der Schalter «MFA für diese
  Rolle verlangen». Bestehende Konten haben 3 Tage Zeit zum Einrichten; bis dahin sehen sie höchstens
  «intern». Beim Update auf 1.15 betrifft das Konten mit der Rolle **Kassier** (Admin hatte MFA schon).
- **Beim Update** ist alles «intern». Gespeicherte Exporte ohne Protokollbezug, die schon bisher nur
  mit besonderen Rechten lesbar waren (Kassenbuch, Bussenlisten, Mitglieder- und Adresslisten), sind
  automatisch «vertraulich».
- **Protokolle mit Bussen oder Ein- und Austritten** werden beim Abschliessen automatisch «vertraulich»
  (siehe [Protokolle › Klassifizierung](protokolle.md#klassifizierung)).
  Die Organisation kann einmal erlauben, dass solche Protokolle trotzdem «intern» bleiben dürfen; danach
  stellt man das je Sitzungsvorlage ein. Beides dürfen nur Konten, die selbst «vertraulich» sehen,
  mit Bestätigung im Vorgang. Wird die Erlaubnis der Organisation wieder ausgeschaltet, gilt die
  Ausnahme in keiner Vorlage mehr. Was streng vertrauliche Daten enthält, bleibt immer streng
  vertraulich.

### Vertrauliches herunterladen {#verschluesselt-herunterladen}

Vertrauliche Dateien, Fotos, Belege, Abgaben und Protokoll-PDFs lassen sich in hocX ansehen, aber
nur **verschlüsselt** herunterladen. Statt des Downloads öffnet hocX die Seite **Vertrauliche Datei
herunterladen**: Du legst ein Passwort fest (mindestens 12 Zeichen, zweimal eingeben) und wählst
bei PDFs das Format:

- **PDF mit Passwort** – öffnet sich in jedem PDF-Programm nach Eingabe des Passworts. Die
  Echtheitsprüfung erkennt diese Kopie nicht (sie ist eine neue Datei).
- **ZIP mit Passwort** – enthält das unveränderte PDF; nach dem Entpacken lässt es sich über die
  [Echtheitsprüfung](echtheit.md) prüfen. Öffnen z. B. mit 7-Zip (Windows), Keka (macOS) oder WinRAR.

Alle anderen Dateien und «Alle Dateien als ZIP» kommen als ZIP mit Passwort (AES-256). Mit
**Verschlüsselt herunterladen** schliesst du ab. hocX speichert das Passwort nicht – ohne Passwort
lässt sich die Datei nicht mehr öffnen. Gib es nur an Personen weiter, die den Inhalt sehen dürfen.

- **Mehrfachauswahl in Fotos:** vertrauliche Fotos werden beim Herunterladen übersprungen; öffne sie
  einzeln.
- **Exporte im Document Studio:** CSV und Excel vertraulicher Dokumente (z. B. die Abrechnung je
  Termin) entstehen nur mit Passwort; das Abwählen der Verschlüsselung, ICS und Text sind dann
  nicht möglich. Im Exportverlauf steht bei vertraulichen PDFs zusätzlich **Verschlüsselt
  herunterladen**.
- **Belege als ZIP** waren schon immer verschlüsselt.
- **Ansehen bleibt möglich:** PDFs und Bilder öffnen sich für berechtigte Personen weiterhin im
  Browser. Was du dort über die Speichern-Funktion des Browsers sicherst, ist nicht verschlüsselt –
  nutze dafür die Knöpfe zum Herunterladen in hocX. Die Vorschau im Document Studio bietet bei
  vertraulichen Inhalten kein PDF zum Herunterladen an; erzeuge das PDF und lade es im Exportverlauf
  verschlüsselt herunter.

### Stufe senken {#stufe-senken}

Für Protokolle, Dateien, Alben, Abgaben und Termine gilt beim **Senken** dieselbe Regel: das
Bearbeiten-Recht für die Art, eine **Begründung**, eine Anmeldung mit zweitem Faktor und eine
frische Bestätigung. Jede Änderung der Stufe steht mit Begründung im Audit-Protokoll. Die
Standardstufe einer Sitzungsvorlage ist eine Einstellung für künftige Protokolle: dort genügt die
frische Bestätigung, eine Begründung ist nicht nötig.

Wurde etwas auf «Vertraulich» gestellt, sind Titel und Inhalt in bisherigen Einträgen der Glocke
neutral. Beim Senken werden diese Einträge **nicht** wiederhergestellt; neue Mitteilungen zeigen
wieder den vollen Inhalt.

### Veröffentlichen {#veroeffentlichen}

Die Stufe «öffentlich» allein macht nichts sichtbar. Ausserhalb von hocX – künftig etwa über
**hocX CMS** auf der Webseite der Organisation – erscheint ein Inhalt erst, wenn er zusätzlich
**veröffentlicht** ist. Das ist ein bewusster Schritt mit eigenen Regeln (ab 1.16 für Protokolle,
Termine, Dateien und Fotos, Alben und Abgaben vorbereitet):

- **Recht:** das Bearbeiten-Recht für die Art und das Recht **Öffentlich teilen**.
- **Bestätigung:** eine Anmeldung mit zweitem Faktor und eine frische Bestätigung. War der Inhalt
  bisher «intern», ist Veröffentlichen ein Senken der Stufe und braucht zusätzlich eine Begründung.
- **Nicht möglich** ist es, wenn der Inhalt selbst eine höhere Stufe verlangt (z. B. ein Protokoll
  mit Bussen oder Personaldaten), und bei Dateien, die in einem nicht öffentlichen Protokoll, Export
  oder Abgabe-Auftrag stehen. Ein Protokoll mit Bildern lässt sich nur veröffentlichen, wenn auch die
  Bilder «öffentlich» sind.
- **Abgeschlossene Protokolle** lassen sich mit denselben Regeln veröffentlichen. hocX erstellt dabei
  eine **neue PDF-Fassung mit dem Vermerk «Öffentlich»** (z. B. v1.1). Die bisherige Fassung bleibt im
  Verlauf der Versionen und auf der Prüfseite echt; dort steht, dass es eine neuere Fassung gibt.
- **Protokolle** erscheinen ausserhalb von hocX erst, wenn sie abgeschlossen sind. Bei **jedem
  Statuswechsel Richtung Abschluss** prüft hocX den Inhalt eines veröffentlichten Protokolls neu
  (Bussen, Personaldaten, Bilder) – für alle Protokolle, auch solche aus der Zeit vor 1.15. Verlangt
  er mehr als «öffentlich», zieht hocX die Veröffentlichung zurück, vermerkt das im Audit-Protokoll
  und meldet es der Person, die veröffentlicht hat, in der Glocke (bei vertraulichem Inhalt ohne
  Titel). In den Benachrichtigungen heisst die Kategorie **Veröffentlichen**.
- **Zurückziehen** geht jederzeit mit dem Bearbeiten-Recht; die Stufe bleibt «öffentlich» – auch der
  Vermerk im PDF stimmt damit weiter, eine neue Fassung entsteht nicht. Wer die
  Stufe wieder anhebt, zieht die Veröffentlichung automatisch zurück – auch ein späteres Senken
  veröffentlicht nie von selbst wieder.
- Veröffentlichen und Zurückziehen stehen im Audit-Protokoll. Beim Update ist nichts veröffentlicht;
  Importe und Kopien einer Organisation übernehmen keine Veröffentlichung.

Eine Schaltfläche dafür und die Anzeige auf der Webseite folgen mit hocX CMS; bis dahin zeigt hocX
nichts Veröffentlichtes ausserhalb der App.

!!! note "Noch im Aufbau"
    Seit 1.15 tragen **Protokolle** ihre Stufe sichtbar und wählbar (siehe
    [Protokolle › Klassifizierung](protokolle.md#klassifizierung)); Exporte mit vertraulichen Daten
    entstehen nur für Konten, die «vertraulich» sehen. Dateien und Termine zeigen ihre Stufe erst,
    wenn alle Wege, auf denen sie hocX verlassen können (Links, Kalender, Mails, Claude), sie auch
    beachten.

## Berechtigungen {#berechtigungen}

| Bereich | Berechtigung | Erlaubt |
|---|---|---|
| Sitzungen & Protokolle | Sitzungen ansehen | Termine, abgeschlossene Protokolle vollständig (auch Bussen, Finanzblöcke und das Protokoll-PDF; nur E-Mail-Adressen und Rollen von Mitgliedern nicht), Traktanden, Aufgaben, PDF-Export |
| | Entwürfe ansehen | Auch nicht abgeschlossene Protokolle |
| | Sitzungen bearbeiten | Termine, Protokolle, Traktanden, Aufgaben, Listen |
| | Protokolle freigeben | Protokolle abschliessen (mit Vier-Augen-Prinzip nicht die eigenen) |
| | Alle Pendenzen sehen | Pendenzen ohne Protokoll (frei erstellt, aus Aufgabenpaketen oder Abgaben) auch dann, wenn man sie weder trägt noch erstellt hat. Nach dem Update auf 1.14 hat es nur die Standardrolle Admin; ohne dieses Recht siehst du nur Pendenzen, die du trägst oder erstellt hast (siehe [Pendenzen](todos.md#sichtbarkeit)) |
| | Anwesenheit erfassen | Anwesenheit an Terminen erfassen und abschliessen, Personen stellvertretend an- oder abmelden, Abmeldegründe sehen (Standard: Schreiber, Präsident, Admin; die Leitung eines Termins darf es für ihren Termin auch ohne dieses Recht) |
| | Eigene Pendenzen erledigen | Status der eigenen Pendenzen setzen; ohne dieses Recht ist ein Konto rein lesend |
| Vorlagen | Vorlagen gestalten | Bausteine, Bibliothek und Gestaltung bestehender Vorlagen und Dokumente |
| | Vorlagen verwalten | Sitzungsvorlagen anlegen/löschen, Zyklen, Aufgabenpakete, Tags |
| Teilnehmende | Personen ansehen | Mitgliederliste und Personenseiten, ohne Kontaktdaten |
| | E-Mail-Adressen ansehen | E-Mail-Adressen der Personen (hiess bis 1.16 «Kontaktdaten ansehen») |
| | Kontaktdaten ansehen | Adresse, Telefon und Geburtsdatum der Mitglieder ansehen (nur mit zweitem Faktor, ab Werk Admin und seit 1.19 Kassier); mit «Teilnehmende verwalten» auch ändern, Verlauf ansehen und Werte samt Verlauf entfernen |
| | Personendaten exportieren | Datenauskunft für andere Personen (nur mit MFA) |
| | Teilnehmende verwalten | Teilnehmende samt E-Mail-Adressen, Zuordnung zu Vorlagen; Adresse, Telefon und Geburtsdatum nur zusammen mit «Kontaktdaten ansehen» |
| Finanzen | Kassenbuch ansehen | Konten und Buchungen |
| | Finanzen verwalten | Buchungen und Konten erfassen und ändern |
| | Bussen verwalten | Bussen und Bussen-Regeln erfassen und ändern |
| Auswertungen | Personenbezogene Daten aller | Bussen und Anwesenheit aller Personen (sonst nur die eigenen) |
| Dateien & Fotos | Dateien ansehen | Dokumente in der Ablage |
| | Fotos ansehen / verwalten | Galerie und Alben ansehen bzw. Fotos hochladen, ordnen, Alben pflegen |
| | Dateien verwalten | Dokumente hochladen, ändern, löschen |
| | Öffentlich teilen | Freigabelinks ohne Anmeldung für Dateien, Fotos und Abgaben |
| Abgabebox | Abgaben ansehen / verwalten | Abgaben lesen bzw. Aufträge und Upload-Links verwalten |
| | Abgaben prüfen | Elemente einer Abgabe schliessen und wieder öffnen |
| Administration | Einstellungen verwalten | Profil der Organisation, Datenschutz, Aufbewahrung, Erscheinungsbild |
| | Verlauf ansehen | Verlauf der Organisation (Änderungen, Anmeldungen, Plattformzugriffe) |
| | Benutzer & Rollen verwalten | Logins, Rollen, Rollenzuweisungen, MFA anderer zurücksetzen |
| | Datenexporte | Gesamtexport der Organisation, Datenauskunft für andere Personen |
| | Abgeschlossene Daten ändern | Historische Listen früherer Zyklen bearbeiten, abgeschlossene Geschäftsjahre und abgeschlossene Protokolle wiedereröffnen – immer mit Begründung, protokolliert (Standard: nur Admin) |

Im Rollen-Dialog bedeutet das Abzeichen **MFA**, dass sich mit dieser Berechtigung nur mit zweitem
Faktor anmelden lässt; **Modul nicht gebucht** heisst, dass sie erst mit dem Abo-Modul wirkt.
Ausgegraute Berechtigungen hast du selbst nicht oder sie ergeben sich aus einer anderen: Wer z. B.
«Sitzungen bearbeiten» ankreuzt, bekommt «Entwürfe ansehen» und «Sitzungen ansehen» automatisch
(angehakt, gestrichelt umrandet, mit dem Hinweis «Ergibt sich aus …»). Bei «Abgaben ansehen» und
«Abgaben prüfen» wählt man darunter die **Reichweite**: «Alle» oder «Nur zugewiesene».

## Rollen-Vorlagen {#vorlagen}

Unter **Zugriff → Rollen → Aus Vorlage** stehen fertige Vorschläge bereit. Eine Vorlage füllt nur
das Formular vor (Name, Beschreibung, Berechtigungen, Reichweiten); gespeichert wird eine ganz
normale eigene Rolle, die man danach frei anpassen kann. Sie bleibt **nicht** mit der Vorlage
verknüpft.

| Vorlage | Berechtigungen |
|---|---|
| Präsident | Sitzungen bearbeiten, Protokolle freigeben, Vorlagen gestalten, Kontaktdaten sehen, Kassenbuch, Personenbezogene Daten aller, Dateien und Fotos ansehen, Abgaben ansehen, eigene Pendenzen |
| Aktuar | Sitzungen bearbeiten, Vorlagen verwalten, Teilnehmende verwalten, Dateien und Fotos verwalten, öffentlich teilen, eigene Pendenzen |
| Kassier | Entwürfe ansehen, Personen ansehen, Finanzen und Bussen verwalten, Personenbezogene Daten aller, eigene Pendenzen |
| Revisor | Nur lesend: Entwürfe, Personen, Kassenbuch, Personenbezogene Daten aller, Dateien und Fotos ansehen |
| Abgabe-Prüfer | Sitzungen ansehen, Abgaben prüfen (Reichweite «Nur zugewiesene»), eigene Pendenzen |
| Mitglied | Wie die Standardrolle Leser neuer Organisationen: Sitzungen ansehen, eigene Pendenzen (ohne Kassenbuch und Abgaben) |

Keine Vorlage enthält Administrationsrechte (die verlangen MFA); dafür gibt es die Rolle Admin.
Berechtigungen, die du selbst nicht hast, übernimmt eine Vorlage nicht – die Auswahl zeigt, wie
viele weggelassen werden, und das Formular nennt sie.

## Rolle befristen {#befristen}

Eine zugewiesene **eigene** Rolle – etwa «Revisor» für die Rechnungsprüfung – kann ein **Ablaufdatum**
bekommen. Auf der Personenseite im Abschnitt **Login & Rollen** erscheint unter den gewählten Rollen
je eigener Rolle ein Feld **Ablauf des Revisor-Rechts**. Trägst du ein Datum ein, endet der Zugriff
dieser Person über diese Rolle automatisch nach diesem Tag – auch ohne manuelles Entziehen. Die Liste
zeigt dann «läuft ab am …» bzw. «abgelaufen».

- Der Ablauf wirkt serverseitig: Nach dem Datum gibt die Rolle keine Berechtigung mehr, auch wenn die
  Zuweisung noch sichtbar ist.
- **Standardrollen** (Admin, Präsident, Aktuar/Schreibrechte, Kassier, Leser) lassen sich nicht
  befristen – nur eigene Rollen.
- Das Erteilen und das Verlängern einer Rollenzuweisung verlangen eine frische Anmeldung mit dem
  zweiten Faktor (wie jede Rollenänderung).

Zum **Verlängern** trägst du einfach ein neues, späteres Datum ein; zum dauerhaften Erteilen entfernst
du das Datum wieder («unbefristet machen»).

## Ansehen als … {#ansehen-als}

Auf der Personenseite (oben im Kopf, neben dem Menü) zeigt **Ansehen als …**, was dieses Konto mit seinen
gespeicherten Rollen sieht: Menüpunkte, Berechtigungen samt Reichweite, ob das Modul gebucht ist,
MFA-Pflicht und – bei «Nur zugewiesene» – die zugewiesenen Abgabe-Aufträge.

- Nur mit «Benutzer & Rollen verwalten» und nur für Konten, die nicht mehr Rechte haben als du.
- Reine Vorschau: Es wird keine Sitzung des anderen Kontos geöffnet, man kann damit nichts ändern
  und sieht keine Inhalte anderer Personen.
- Jeder Aufruf steht im Verlauf (Vorgang «Konto · angesehen»), abgelehnte Versuche ebenfalls.
- Ungespeicherte Rollen-Änderungen zeigt die Vorschau noch nicht – zuerst speichern.
- Die Vorschau zeigt Anmeldung, Rollen und zweiten Faktor als Kacheln mit Hinweisen (Konto
  deaktiviert, Anmeldung nicht freigeschaltet, zweiter Faktor fehlt), die Rechte je Bereich mit
  Zähler «x von y» und bei jedem Recht die Rolle, aus der es kommt. «Auch zeigen, was fehlt» blendet
  fehlende Rechte durchgestrichen ein. Ist ein Konto nicht ansehbar (es hat Rechte, die du selbst
  nicht hast), erklärt ein eigener Zustand den Grund.

Berechtigungen eines nicht gebuchten Moduls (Finanzen, Abgabebox) wirken erst, wenn das Modul
gebucht ist. Eigene Daten (Profil, Passwort, MFA, eigene Bussen und Aufgaben, eigene Kalender-Abos)
sind immer zugänglich.

## Lesekreise {#lesekreise}

Ein **Lesekreis** bestimmt, wer ein bestimmtes Protokoll lesen darf: nur seine Mitglieder, und erst
wenn das Protokoll abgeschlossen ist. Entwürfe sieht ein Lesekreis nie. Wer «Entwürfe ansehen» hat,
sieht weiterhin alles. Protokolle ohne Lesekreis folgen der bisherigen Regel (siehe
[Wer darf was?](protokolle.md#rechte)).

**Verwalten** (Berechtigung «Lesekreise verwalten»): **Zugriff → Lesekreise**.

- **Neuer Lesekreis** öffnet den Dialog mit **Name**, **Beschreibung**, **Rollen** und **Personen**.
  Mitglieder sind Rollen (alle Personen mit dieser Rolle gehören dazu) und einzelne Personen.
  **Anlegen** bzw. beim Bearbeiten **Speichern** übernimmt die Angaben.
- Die Liste zeigt die Mitglieder, wie viele Protokolle und Vorlagen den Lesekreis verwenden, und
  einen Hinweis, wenn Mitglieder «Sitzungen ansehen» nicht haben: Sie lesen das Protokoll erst mit
  diesem Recht.
- Im Aktionsmenü einer Zeile: **Bearbeiten**, **Archivieren** bzw. **Wiederherstellen** und
  **Löschen**. Ein archivierter Lesekreis gilt für bestehende Protokolle und Vorlagen weiter, lässt
  sich aber nicht mehr neu wählen. **Archivierte anzeigen** blendet ihn in der Liste ein.
- Ein Lesekreis, den noch Protokolle oder Vorlagen verwenden, lässt sich nicht löschen; die Rückfrage
  bietet stattdessen das Archivieren an.

**Zuordnen:**

- **Vorlage:** Unter **Einstellungen** der Vorlage legt **Standard-Lesekreis** fest, welchen Lesekreis
  neu erstellte Protokolle übernehmen (gespeichert mit **Vorlage speichern**, Berechtigung «Vorlagen
  verwalten»). Bestehende Protokolle ändern sich nicht.
- **Protokoll:** Wer «Sitzungen bearbeiten» hat, sieht im Kopf des Protokoll-Editors den aktuellen
  Lesekreis («Lesekreis: …» bzw. «Kein Lesekreis»). Ein Klick öffnet die Auswahl; jede Wahl
  speichert sofort. «Kein Lesekreis (bisherige Regel)» hebt die Einschränkung auf. Bei einem
  abgeschlossenen Protokoll kann den Lesekreis nur entfernen oder austauschen, wer zusätzlich
  «Lesekreise verwalten» hat.

### Lesekreise aus Listen {#lesekreise-aus-listen}

Gruppen werden oft in einer Liste gepflegt (z. B. «Gruppen» mit den Spalten Name und Mitglieder).
Ein Lesekreis kann seine Personen direkt aus einer solchen Liste übernehmen, zusätzlich zu Rollen
und von Hand gewählten Personen:

- **Ein Lesekreis aus einer Personenspalte:** alle Personen dieser Spalte, auf Wunsch nur aus
  Einträgen, deren Textspalte einen bestimmten Wert hat (z. B. Bereich = «Technik»; Gross- und
  Kleinschreibung spielen keine Rolle).
- **Je Eintrag einer Gruppenliste ein Lesekreis:** jeder Eintrag ergibt einen eigenen Lesekreis,
  benannt nach der gewählten Bezeichnungsspalte, mit den Personen des Eintrags. Neue Einträge ergeben
  neue Lesekreise, ein umbenannter Eintrag benennt seinen Lesekreis um. Wird ein Eintrag gelöscht,
  wird sein Lesekreis archiviert; er behält die letzten Mitglieder. Solche Lesekreise heissen immer
  wie ihr Eintrag und lassen sich nur archivieren, nicht löschen.

**Bedienen** (unter **Zugriff → Lesekreise**, Listen wählen kann nur, wer auch «Sitzungen bearbeiten»
hat):

- Im Dialog eines Lesekreises schaltet **Personen aus einer Liste oder Matrix übernehmen** den
  Abschnitt **Mitglieder aus Liste oder Matrix** ein; bei **Liste** folgen **Liste**, **Personenspalte** und optional **Nur Einträge mit**
  samt **Wert** (Textspalte), **Option** (Auswahl-Spalte) oder **Wert** «Ja»/«Nein» (Ja/Nein-Spalte).
  Eine Option ist an sich selbst gebunden, nicht an ihren Text: Umbenennen ändert nichts. Darunter zeigt hocX, was die Bindung heute ergibt («ergibt heute
  7 Personen · 2 ohne Leserecht · 1 ohne Login») und wie viele Personen die Liste bearbeiten und
  damit den Lesekreis verändern können. **Speichern** bindet die Liste.
- Die Personen aus der Liste stehen im Dialog unter **Personen aus der Liste**, markiert mit
  «ohne Login» bzw. «ohne Leserecht»; einzeln ändern lassen sie sich nur in der Liste.
- Schalter wieder aus und **Speichern** löst die Bindung. **Personen aus der Liste als von Hand
  gewählte Mitglieder behalten** (vorgewählt) entscheidet, ob die Personen bleiben.
- **Kreise aus Gruppenliste** (neben **Neuer Lesekreis**): Liste, **Bezeichnungsspalte** und
  **Personenspalte** wählen; die Vorschau zeigt je Eintrag den künftigen Lesekreis mit seinen
  Personen («neu» bzw. «besteht»). Die Spalten sind mit den Rollen der Liste vorbelegt.
- In der Übersicht trägt ein solcher Lesekreis das Kennzeichen «aus Liste «…»» bzw. «aus
  Gruppenliste «…»». Im Aktionsmenü: **Verlauf** (Bindungen, Abgleiche mit Anlass, wer die Liste
  geändert hat, wer dazukam und wer wegfiel), **Jetzt abgleichen** und bei Gruppenlisten
  **Gruppenliste lösen** (die Lesekreise bleiben, ihre Personen werden zu von Hand gewählten
  Mitgliedern).
- In der Liste selbst zeigt das Kennzeichen **Steuert Lesekreise: …**, welche Lesekreise sie
  bestimmt (siehe [Listen](listen.md#lesekreise)). Beim Zuweisen einer neuen Pendenz heisst ein
  solcher Lesekreis «Gruppe «…» aus Liste».

Regeln:

- Eine Liste an einen Lesekreis binden oder die Bindung lösen kann nur, wer «Lesekreise verwalten»
  hat. Beim Lösen bleiben die Personen auf Wunsch als von Hand gewählte Mitglieder, sonst fallen sie
  weg.
- Änderungen an der Liste wirken **sofort** auf den Lesekreis. Jede Änderung der Mitglieder wird
  protokolliert (wer die Liste geändert hat, wer dazukam, wer wegfiel) und allen gemeldet, die
  Lesekreise verwalten (Benachrichtigung «Lesekreise aus Listen», nur in hocX).
- Eine gebundene Liste bearbeitet weiterhin, wer «Sitzungen bearbeiten» hat – aber nur in einer
  Sitzung, die mit dem zweiten Faktor bestätigt ist; hocX fragt bei Bedarf erneut nach.
- Niemand ohne «Lesekreise verwalten» kann sich über eine Liste **selbst** in einen Lesekreis
  eintragen, und eine einzelne Änderung darf nur wenigen Personen auf einmal Zugang geben. Grössere
  Änderungen und der Import aus einer Datei in eine gebundene Liste sind Sache der Verwaltenden.
- Eine gebundene Liste lässt sich nicht löschen; die Spalten, aus denen die Mitglieder kommen,
  lassen sich weder löschen noch im Typ ändern. Zuerst die Bindung lösen.
- Fällt die gefilterte Option weg (in der Liste entfernt): Werden ihre Einträge **auf eine andere
  Option umgehängt**, zieht der Lesekreis mit und filtert danach diese Option. Werden die Werte
  **geleert** (oder war die Option unbenutzt), bleibt der Lesekreis mit seinen letzten Mitgliedern
  stehen und zeigt «Die gefilterte Option gibt es nicht mehr – Abgleich ruht, die letzten Mitglieder
  bleiben. Filter neu wählen.» – er wird nie still geleert. Beides steht im **Verlauf**. Wer ohne
  «Lesekreise verwalten» Optionen umhängt, unterliegt denselben Schutzregeln wie bei einer
  Eintragsänderung.
- Von Hand gewählte Personen gehen vor: Steht eine Person sowohl von Hand als auch aus der Liste im
  Lesekreis, gilt der Eintrag von Hand.
- Personen **ohne Login** oder ohne «Sitzungen ansehen» werden als Mitglied geführt und markiert. Sie
  zählen für Pendenzen, lesen damit aber keine Protokolle. Ausgetretene und deaktivierte Personen
  fallen weg.
- Einmal täglich gleicht hocX alle gebundenen Lesekreise mit ihren Listen ab und korrigiert
  Abweichungen.
- Beim Zuweisen einer neuen Pendenz sehen alle mit «Sitzungen bearbeiten» die Lesekreise aus Listen
  samt den Personen aus der Liste (die sie in der Liste ohnehin sehen). Übrige Lesekreise zeigen ihre
  Personen weiterhin nur denen, die Lesekreise verwalten.
- Export, Import und Kopie einer Organisation nehmen die Bindungen mit und rechnen die Mitglieder am
  Ziel neu. Fehlt die Liste, behält der Lesekreis seine letzten Mitglieder.
- Beim Abschluss eines Protokolls hält hocX fest, wer aus der Liste dazugehört; spätere
  Listenänderungen wirken nicht mehr auf dieses Protokoll
  (siehe [Stand beim Abschluss](protokolle.md#lesekreis-stand)).

### Lesekreise aus Matrizen {#lesekreise-aus-matrizen}

Wird die Einteilung in einer Sitzung festgelegt – etwa in einer Matrix «Leitung» mit den Gruppen als
Spalten –, kann ein Lesekreis seine Personen aus einer **Personen-Zeile einer Matrix** der
Sitzungsvorlage übernehmen:

- **Ein Lesekreis aus einer Matrix-Zeile:** alle Personen dieser Zeile, über alle Spalten oder nur
  aus einer gewählten Spalte.
- **Je Spalte ein Lesekreis** (**Kreise aus Matrix**): jede Spalte der Matrix ergibt einen eigenen
  Lesekreis, benannt nach dem Spaltentitel, mit den Personen der gewählten Zeile in dieser Spalte.
  Nur Spalten aus der Vorlage oder aus einer Liste ergeben einen Lesekreis; im Protokoll frei
  angelegte Spalten zählen nur bei «ein Lesekreis aus einer Zeile» mit. Fehlt eine Spalte im
  massgebenden Protokoll, wird ihr Lesekreis archiviert (er behält die letzten Mitglieder) und
  kehrt zurück, sobald die Spalte wieder vorkommt.

**Massgebend** ist das jüngste abgeschlossene Protokoll der Vorlage (nach Sitzungsdatum). Ein später
abgeschlossenes, aber älteres Protokoll ändert nichts. Wird das massgebende Protokoll wiedereröffnet,
bleibt der Lesekreis, wie er ist, bis wieder eines abgeschlossen wird. Fehlt die Zeile im Protokoll
(z. B. Block ausgeblendet), gleicht hocX nicht ab und vermerkt das im Verlauf.

**Bedienen** (unter **Zugriff → Lesekreise**):

- Im Dialog eines Lesekreises **Personen aus einer Liste oder Matrix übernehmen** einschalten,
  **Matrix** wählen, dann **Sitzungsvorlage**, **Matrix-Zeile** (Traktandum › Block › Zeile) und
  **Spalte** («Alle Spalten» oder eine). Die Vorschau zeigt, was das jüngste abgeschlossene
  Protokoll ergibt («ergibt 3 Personen · Stand Protokoll … vom …»). **Speichern** bindet die Zeile
  und übernimmt diesen Stand gleich.
- Im Dialog eines Matrix-Lesekreises steht je Zustand genau ein Hinweis: **Abgleich wartet** (mit
  dem Knopf **Abgleich übernehmen**), **Noch kein abgeschlossenes Protokoll**, **Diese Vorlage hat
  keine Matrix mit einer Personen-Zeile** oder «Im Protokoll fehlt diese Zeile». Die Mitglieder
  zeigen ihre Herkunft: **Matrix** oder **von Hand**. **Matrix lösen** fragt nach und lässt die
  Personen als von Hand gewählte Mitglieder im Lesekreis; es wirkt mit **Speichern**.
- **Kreise aus Matrix** (neben **Kreise aus Gruppenliste**): Vorlage und Zeile wählen; die Liste
  zeigt je Spalte ein Häkchen mit der Zahl der Personen. Gibt es den Kreisnamen schon, steht der
  Hinweis «Lesekreis «Pfadi» gibt es schon: Der neue Kreis heisst «Pfadi (2)»»; diese Spalte ist
  vorab nicht angehakt, der bestehende Kreis und seine Leserechte bleiben unberührt. Der Knopf
  nennt die Zahl («3 Lesekreise anlegen»). Wer alle Spalten anhakt, bekommt auch später dazukommende
  Spalten als Lesekreise; mit einer Auswahl bleibt es bei den angehakten. Solche Lesekreise heissen
  immer wie ihre Spalte.
- In der Übersicht steht «aus Matrix «…» · Zeile» bzw. «aus Matrix-Spalten «…» · Zeile». Wartet ein
  Abgleich, zeigt das Kennzeichen **Abgleich wartet**; im Aktionsmenü übernimmt **Abgleich
  übernehmen** ihn. **Matrix lösen** löst einen Kreis-Satz (die Lesekreise bleiben, ihre Personen
  werden zu von Hand gewählten Mitgliedern).

Regeln:

- Binden, Lösen und Übernehmen kann nur, wer «Lesekreise verwalten» hat.
- Der Abgleich geschieht **beim Abschliessen** des Protokolls, und zwar bevor hocX den Stand des
  Lesekreises festhält: Wer in diesem Protokoll neu eingeteilt wird, liest auch dieses Protokoll.
- Die gebundene Zeile ändert im Protokoll weiterhin, wer «Sitzungen bearbeiten» hat – aber nur in
  einer Sitzung mit zweitem Faktor; hocX fragt bei Bedarf erneut nach. Jede Änderung dieser Zeile
  wird protokolliert (wer, wer dazukam, wer wegfiel). Sich selbst eintragen kann nur, wer «Lesekreise
  verwalten» hat. Übrige Zeilen der Matrix bleiben frei.
- Bringt ein Abschluss mehr als 10 neue Personen in Lesekreise oder die abschliessende Person selbst
  (z. B. über eine Vorbelegung der Vorlage), schliesst das Protokoll trotzdem ab – der Abgleich wartet
  aber, bis jemand mit «Lesekreise verwalten» ihn übernimmt (Benachrichtigung «Abgleich aus Matrix
  wartet»). Ebenso wartet der Abgleich, wenn Personen neu dazukämen, die nicht über die geschützte
  Zeile eingetragen wurden (z. B. Vorbelegung aus der Vorlage, Spalten aus einer Liste)
  – es sei denn, das Protokoll schliesst jemand mit «Lesekreise verwalten» ab. Beim Übernehmen hält
  hocX für das festlegende Protokoll den neuen Stand fest. Schliesst vorher ein jüngeres Protokoll
  ab, gilt dieses.
- In der Vorlage lässt sich ein Traktandum mit gebundener Matrix (und die Vorlage selbst) nicht
  löschen; die gebundene Zeile lässt sich nicht entfernen und nicht in einen anderen Typ ändern.
  Zuerst die Bindung lösen.
- Im Protokoll und im Zeilen-Designer der Vorlage trägt die gebundene Zeile das Kennzeichen
  **steuert Lesekreis …**.
- Personen ohne Login oder ohne «Sitzungen ansehen» werden wie bei Listen geführt und markiert;
  Personen anderer Organisationen und unbekannte Einträge zählen nie.
- Export, Import und Kopie einer Organisation übernehmen die Lesekreise mit ihren letzten
  Mitgliedern; die Bindung an die Matrix gilt dort als «Quelle fehlt» und wird neu gebunden.

## Wer fehlt? {#wer-fehlt}

**Zugriff** → **Wer hat Zugriff** (Recht «Benutzer & Rollen verwalten») zeigt alle Logins. Zwei
Filter zeigen, wer eine Pflicht noch nicht erfüllt:

- **Ohne zweiten Faktor** – aktive Logins, für die ein zweiter Faktor Pflicht ist (Organisation,
  Rolle oder Administrationsrechte) und die noch keinen eingerichtet haben. Wer den zweiten Faktor
  freiwillig weglässt, erscheint hier nicht.
- **Ohne Passkey** – aktive Logins unter der Passkey-Pflicht (Administrationsrechte, gewählte Rollen
  oder alle Logins) ohne nutzbaren Passkey.

Die Liste zeigt nur, ob jemand einen Faktor bzw. Passkey hat, keine Einzelheiten dazu. Auf der Seite
**Sicherheit** führt der Link **Wer fehlt?** bei der jeweiligen Stufe direkt zum passenden Filter.
Ein Klick auf eine Person öffnet ihre Personenseite.

## Schutzregeln {#schutzregeln}

- Man kann nur Rollen vergeben, ändern oder anlegen, deren Berechtigungen man selbst hat, und nur
  Konten verwalten, die nicht mehr Rechte haben als man selbst. Dasselbe gilt für die
  [Höchststufe](#klassifizierung): Wer selbst nur «intern» sieht, macht keine Rolle «vertraulich».
- Eine Rolle von «vertraulich» herabsetzen hebt die damit verbundene MFA-Pflicht auf und verlangt
  darum eine Bestätigung im Vorgang.
- Eine Organisation behält immer mindestens ein aktives Konto mit «Benutzer & Rollen verwalten».
- Die eigene Benutzerverwaltung kann man sich nicht selbst entziehen; das macht ein anderer
  Administrator.
- Wer eine Administrationsberechtigung hat, muss sich mit MFA anmelden – ohne Frist.
- Eine Rolle kann zusätzlich «MFA für diese Rolle verlangen». Bestehende Konten haben dann 3 Tage
  Zeit zum Einrichten (siehe [Zweiter Faktor](konto.md#mfa)), neue richten ihn beim ersten Login ein.
- **Passkey-Pflicht** (Zugriff → Sicherheit, 1.13): für alle Logins oder für gewählte Rollen nur noch
  Anmeldung und Bestätigung mit Passkey. Einschalten geht erst, wenn du selbst einen Passkey hast;
  bestehende Konten haben 3 Tage Zeit (siehe [Passkey-Pflicht](konto.md#passkey-pflicht)).
  Seit 1.16 wählst du den Umfang unter **Passkey verlangen für**: **Nur Admins**, **Bestimmte Rollen**
  oder **Alle Logins**.
- **Vier-Augen-Prinzip** (Zugriff → Sicherheit, Karte **Protokolle**): Wer ein Protokoll angelegt oder darin Inhalt
  geschrieben hat, kann es nicht selbst abschliessen; das macht eine andere Person mit «Protokolle
  freigeben». Bei einem automatisch angelegten Folgeprotokoll zählt nur, wer darin selbst schreibt.
  Vorab eingereichte Anliegen zählen nicht als Schreiben im Protokoll.
- Rechteänderungen wirken sofort, auch in bereits geöffneten Sitzungen.

## Seite Sicherheit {#sicherheit}

**Zugriff** → **Sicherheit** (Recht «Benutzer & Rollen verwalten») zeigt die Regeln für die Logins
deiner Organisation auf einer Seite:

- **Stand oben:** drei Kacheln – **Zweiter Faktor** (Nur für Admins oder Pflicht für alle, wie viele
  Logins ihn eingerichtet haben), **Passkey** (Umfang und wie viele betroffene Logins einen haben) und
  **Admins** (Anzahl Personen mit Admin-Rechten; bei einer einzigen steht «Zweite Person empfohlen»,
  sonst «Notfallzugang gesichert»).
- **Karte Anmeldung**, je weiter unten, desto strenger; höhere Stufen gelten zusätzlich:
  1. **Passkey bei Administrationsrechten** – immer Pflicht, nicht abschaltbar.
  2. **Zweiter Faktor für alle Logins** – Schalter; vor dem Einschalten fragt hocX nach und nennt,
     wie viele Logins abgemeldet werden und wie viele schon einen haben.
  3. **Passkey-Pflicht** – Auswahl **Nur Admins**, **Bestimmte Rollen** oder **Alle Logins**.
     Bei **Bestimmte Rollen** wählst du die Rollen darunter; gespeichert wird mit der ersten Rolle.
  Hat nur eine Person Admin-Rechte, steht oben ein Hinweis mit **Zweite Person bestimmen** (führt zu
  **Wer hat Zugriff**). Laufende Passkey-Rücksetzungen stehen mit **Rücksetzung abbrechen** bzw.
  **Link neu senden** ebenfalls in dieser Karte.
- **Karte Protokolle** (Recht «Einstellungen»): **Vier-Augen-Prinzip**, die Ausnahme **Bussen und
  Ein- und Austritte dürfen «Intern» bleiben** (Bestätigung mit zweitem Faktor) und die einklappbare
  Liste **Abweichungen** mit ihrer Anzahl; sie ist offen, wenn es Abweichungen gibt.

Jede Änderung verlangt wie bisher eine frische Bestätigung und steht im Protokoll.

## Mandantenübergreifender Zugriff {#mandantenuebergreifend}

Kein normales Konto kann auf eine andere Organisation zugreifen. Eine
mandantenübergreifende Sicht existiert ausschliesslich im getrennten
[Platform-Admin-Panel](../technik/admin-panel.md), das ausschliesslich der Betreiberseite
vorbehalten ist. Dort lässt sich einem Konto im Notfall eine Standardrolle zuweisen (z. B. «Admin»);
eigene Rollen verwaltet die Organisation selbst.

## Häufige Fragen {#faq}

**Warum sehe ich eine Pendenz nicht?**
Ohne das Recht «Alle Pendenzen sehen» siehst du Pendenzen ohne Protokoll nur, wenn du sie trägst oder
erstellt hast. Das Recht vergibst du unter Einstellungen › Rollen gezielt.

**Warum kann ich ein Konto nicht mit «Ansehen als» öffnen?**
Das Konto hat Rechte, die du selbst nicht hast. Ein eigener Zustand nennt den Grund.
