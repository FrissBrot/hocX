# Einstellungen und Domains

Unter **Organisation** in der Seitenleiste verwaltest du die Grunddaten eurer Organisation: Name und Logo, eigene
Domains, das Abo, die Echtheitsprüfung, den Datenschutz, die Zugangslinks, Aufbewahrungsfristen und den Verlauf.

!!! info "Berechtigungen"
    Den Bereich «Organisation» und die Einstellung «Domains & Echtheit» sehen nur Konten mit «Einstellungen verwalten» (Standardrolle:
    Admin). Siehe [Rollen & Berechtigungen](rollen.md).

## Profil {#stammdaten}

Unter **Organisation › Profil** stehen Name, Profilbild (Logo), die Sprache der Organisation, die
Organisations-ID und die Kontakt- und Rechnungsangaben. Neben **Speichern** steht «Ungespeicherte Änderungen», solange etwas noch
nicht gespeichert ist.

- **Logo**: erscheint in der App und auf Dokumenten (Hauptlogo und Signet, solange das
  Erscheinungsbild kein eigenes Bild hat). Es liegt automatisch auch in Document Studio › Bilder und
  Schriften (Kategorie Logos); ein neues Logo ersetzt dort die Datei, statt eine zweite anzulegen.
- **Name**: erscheint in der App, in E-Mails und auf PDFs. Ist eure Organisation durch hocX
  [verifiziert](echtheit.md#verifizierung), ist der Name gesperrt: das Feld zeigt «Von hocX
  verifiziert» und lässt sich nicht mehr ändern, auch nicht im Einrichtungs-Assistenten. Eine
  Namensänderung macht der Support (Link **Support kontaktieren** unter dem Feld); die
  Verifizierung bleibt dabei bestehen.
- **Sprache der Organisation**: gilt für neue Personen, für Mails an Personen, die hocX noch nie
  geöffnet haben, und für Dokumente (im Export-Dialog pro Dokument änderbar). Jede Person kann ihre
  eigene Sprache wählen. Hatte die Organisation früher im Corporate Design eine andere
  Dokumentsprache eingestellt, steht darunter «Ausnahme: Dokumente in …»; **Zurücksetzen** hebt sie
  auf, danach folgen Dokumente wieder der Sprache der Organisation. Eine neue Ausnahme lässt sich
  nicht mehr anlegen.
- **Organisations-ID**: technische Kennung zum Kopieren, z. B. für eine Album-Freigabe. Die erste
  Freigabe an eine andere Organisation läuft über diese ID; danach findet ihr euch gegenseitig
  über den Namen (die Suche verzeiht Tippfehler, Umlaute und Abkürzungen wie «JW»).

### Kontakt- und Rechnungsangaben {#kontakt}

Im Abschnitt **Kontakt- und Rechnungsangaben** erfasst ihr die Stammdaten der Organisation: die
Adresse in Teilen (**Strasse**, **Nr.**, **Adresszusatz**, **PLZ**, **Ort**, **Land**, Standard
Schweiz), **Telefon**, **E-Mail**, **Website**, **Bank**, **IBAN**, **UID / Handelsregister** und
einen **Freien Text**. Alle Angaben sind freiwillig; hier gibt es nur Daten, keine Schalter.
**Speichern** erscheint, sobald etwas geändert ist, **Verwerfen** stellt den gespeicherten Stand
wieder her.

- **IBAN**: wird mit Prüfziffer geprüft (Schweiz und Liechtenstein auch die Länge) und mit
  Leerzeichen in Vierergruppen gezeigt.
- **UID / Handelsregister**: beginnt die Angabe mit CHE, muss es eine gültige UID sein
  (CHE-123.456.789, die Prüfziffer wird geprüft, ein Zusatz wie «MWST» bleibt). Sonst ist es freier
  Text, zum Beispiel ein Handelsregistereintrag.
- **PLZ**: in der Schweiz und in Liechtenstein vier Ziffern.

Dokumente übernehmen diese Angaben standardmässig in die A4-Fusszeile; was davon erscheint, legt
das Erscheinungsbild fest ([Erscheinungsbild](dokumente.md#corporate-design)). Bank und IBAN sind
intern: Sie erscheinen nur in Dokumenten, deren Fusszeile sie zeigt, nicht auf öffentlichen Seiten
und nicht im Claude-Zugriff. Ändern und sehen können die Angaben Personen mit dem Recht
«Einstellungen verwalten». Jede Änderung steht im Verlauf (nur welche Felder, ohne Werte).

Beim Update auf 1.15 übernimmt hocX, was ihr bisher in der A4-Fusszeile des Erscheinungsbilds
erfasst hattet, automatisch in diese Angaben (eine Adresse wird dabei in Strasse, Nr., PLZ und Ort
zerlegt; was sich nicht eindeutig zerlegen lässt, steht im Adresszusatz).

Einen Kanton der Organisation gibt es seit 1.12 nicht mehr: Feiertage und Schulferien wählen ihre
Kantone direkt in der Quelle ([Feiertage und Schulferien](feiertage.md)).

## Finanzen {#finanzen}

Unter **Einstellungen › Bereiche › Finanzen** steht die **Währung** der Organisation (z. B. «CHF»,
«EUR» oder «Fr.»). Sie gilt für alle [Konten und Bussen](finanzen.md). hocX rechnet nicht um: eine
Änderung ändert nur die Bezeichnung bei allen Konten, Bussen und Exporten, die Beträge bleiben
gleich. Die Seite sehen Konten mit «Einstellungen verwalten», wenn das Modul Finanzen im Abo ist;
ist es nur noch lesend gebucht, zeigt sie die Währung ohne **Speichern**.

### Bussen ein- und ausschalten {#bussen}

Im Abschnitt **Bussen** schaltet der Schalter **Bussen verwenden** das ganze Bussen-System der
Organisation ein oder aus. Den Abschnitt gibt es, wenn das Modul «Bussen» im Abo ist; umschalten
dürfen Konten mit «Einstellungen verwalten». Jede Änderung steht im [Verlauf](#aktivitaet).

- **Aus:** Bussen verschwinden für alle Personen überall in hocX – Bussen-Blöcke und Bussen in
  Anwesenheit und Pendenzen, die Bussenliste, Tarife und Regeln, Statistik, Dashboard,
  Dokumentvorlagen und Einrichtung. Es entstehen keine neuen Bussen. Vor dem Ausschalten fragt
  hocX nach (**Ausschalten**).
- **Daten bleiben:** Bestehende Bussen, Tarife und Regeln bleiben gespeichert und sind nach dem
  Einschalten wieder da. Schon einkassierte Bussen bleiben als Einnahme in der Kasse.
- **Standard:** Neue Organisationen starten mit ausgeschalteten Bussen. Organisationen, die vor
  dem Update schon Bussen, Tarife oder Regeln hatten, behalten sie eingeschaltet.

Ist das Modul «Bussen» nur noch lesend gebucht, lässt sich der Schalter nicht ändern.

## Termine {#termine}

Unter **Einstellungen › Bereiche › Termine** gebt ihr den Spezialfeldern der Termine eigene Namen
(z. B. «Leitung», «Treffpunkt») oder blendet sie mit dem Schalter **Sichtbar** aus. Das gilt
überall, wo Termine angezeigt und bearbeitet werden. Ausgeblendete Felder behalten ihre Werte. Im
Kalender führt das Zahnrad oben rechts direkt hierher. Siehe auch
[Rollen und Zusatzfelder](termine.md#rollen-und-zusatzfelder).

## Eigene Domains {#domains}

Mit einer eigenen Domain ist hocX unter eurer Adresse erreichbar. Es gibt drei Zwecke:

| Zweck | Wofür | Abo-Modul |
|---|---|---|
| **hocX-App** | Die normale Oberfläche, z. B. `app.example.ch` | Eigene Domain |
| **Abgabebox** | Die öffentliche Abgabebox, z. B. `abgabe.example.ch` | Eigene Domain |
| **Prüfseite** | Die Echtheitsprüfung eurer PDFs, z. B. `verify.example.ch` | Eigene Prüf-Domain |

Die Standard-Adressen von hocX bleiben immer zusätzlich erreichbar.

### Domain einrichten

1. Im Tab **Domains** auf **Domain hinzufügen** klicken, den Zweck wählen und die Domain ohne
   `https://` eintragen.
2. hocX zeigt zwei DNS-Einträge. Trage sie bei deinem Domain-Anbieter ein (dort, wo die Domain
   registriert ist):
    - **TXT-Eintrag (Besitznachweis)**: beweist, dass euch die Domain gehört. Name und Wert genau
      so übernehmen, wie hocX sie anzeigt.
    - **CNAME-Eintrag (Weiterleitung)**: leitet die Adresse auf hocX um. Ziel ist der angezeigte
      Ziel-Host.
3. Auf **Jetzt verifizieren** klicken. Klappt es, ist die Domain aktiv. hocX holt das
   HTTPS-Zertifikat automatisch; das kann nach der Aktivierung noch ein bis zwei Minuten dauern.

!!! tip "Hauptdomain ohne Vorsatz"
    Eine Domain ohne Vorsatz wie `example.ch` (Apex- oder Hauptdomain) kann bei vielen Anbietern
    keinen CNAME-Eintrag haben. Nimm dann eine Subdomain wie `app.example.ch` oder setze einen
    A-Eintrag auf dieselbe IP-Adresse wie der Ziel-Host.

### Wartezeit und Prüfungen

Neue DNS-Einträge brauchen oft einige Minuten, manchmal bis zu einigen Stunden, bis sie überall
sichtbar sind. Klicke erst auf **Jetzt verifizieren**, wenn beide Einträge gesetzt sind. Pro
Stunde sind 20 Prüfungen möglich; danach meldet hocX, dass du kurz warten sollst. Mit **Später
fertigstellen** schliesst du den Assistenten, die Domain bleibt als «Ausstehend» in der Liste und
lässt sich über **Einrichten** jederzeit fortsetzen.

Die Fehlermeldungen sagen, was fehlt:

- *TXT-Eintrag nicht gefunden*: Name oder Wert stimmen nicht, oder die Änderung ist noch nicht
  verbreitet.
- *Domain zeigt noch nicht auf hocX*: Der CNAME- bzw. A-Eintrag fehlt oder zeigt woanders hin.

### Domain ersetzen

Pro Zweck gibt es genau eine aktive Domain. Trägst du für denselben Zweck eine neue Domain ein,
bleibt die bisherige **unverändert aktiv**, bis die neue erfolgreich geprüft ist. Erst dann
ersetzt hocX die alte Domain. Ein Tippfehler legt so nie eure laufende Adresse lahm: Die neue
Domain steht bis dahin als «Ausstehend – ersetzt …» in der Liste und lässt sich einfach wieder
löschen.

### Status «Nicht erreichbar»

hocX prüft aktive Domains regelmässig. Zeigt eine Domain nicht mehr auf hocX (z. B. weil der
DNS-Eintrag geändert wurde) oder ist das Modul nicht mehr im Abo, erscheint sie als **Nicht
erreichbar**. Über **Erneut prüfen** öffnest du die DNS-Ansicht mit den nötigen Einträgen und
prüfst nach der Korrektur erneut.

### Domain löschen

Über das Menü einer Domain lässt sie sich löschen. Bei einer aktiven Domain endet der Zugriff über
diese Adresse sofort; die Standard-Adressen bleiben erreichbar.

## Abo & Nutzung {#abo}

Der Tab **Abo & Nutzung** zeigt euren Plan, die Abrechnung, Benutzer und Speicher.

- **Plan und Kosten**: Plan, Abrechnungsintervall und die geschätzten Kosten inklusive Rabatt.
  Plan ändern oder Module dazubuchen könnt ihr nicht selbst: Wendet euch an den Betreiber eurer
  hocX-Instanz.
- **Module**: «Aktiv» heisst voll nutzbar. **Nur lesen** heisst: Das Modul ist nach einem
  Planwechsel nicht mehr im Abo, eure Daten bleiben aber erhalten und lesbar; ändern ist
  gesperrt, bis das Modul wieder gebucht ist. Eigene Domains fallen bei einem Downgrade weg.
- **Benutzer**: Zahl der aktiven Konten mit Login im Verhältnis zum Limit des Plans.
- **Speicher**: belegter Speicher und Kontingent (Plan plus zugebuchte Speicherpakete). Ist das
  Kontingent voll, lehnen Uploads und die Abgabebox weitere Dateien mit einem Hinweis ab. Im Reiter
  *Speicher* fragt ihr unter «Mehr Speicher» mit **Paket anfragen** ein Speicherpaket an (siehe unten).
- **Assistent**: Kontingent des KI-Assistenten in «Fragen» mit Zusammensetzung, Verlauf und Paketen
  (Details unter [KI-Assistent › Kontingent](assistent.md#kontingent)).
- **Abrechnung**: Forderungen je Abrechnungsperiode mit Status (offen, überfällig, bezahlt,
  erlassen). Zahlbar innert 30 Tagen ab Periodenbeginn.

### Paket anfragen {#paket-anfragen}

Für Speicher- und Assistent-Pakete gibt es denselben Weg: **Paket anfragen**, Paket und Menge wählen,
**Anfrage senden**. Die Anfrage bucht noch nichts; der Betreiber eurer hocX-Instanz bucht oder lehnt
ab und ihr bekommt eine Mitteilung in hocX. Eine offene Anfrage steht mit «Angefragt» im Reiter und
lässt sich **Zurückziehen**; je Art gibt es höchstens eine offene Anfrage. Anfragen können nur
Personen mit dem Recht «Einstellungen verwalten».

### hocX Nonprofit {#nonprofit}

Nicht gewinnorientierte Organisationen können unter **Abo & Nutzung › Nonprofit** den
Nonprofit-Status beantragen (Recht «Einstellungen verwalten»). Eine vorgängige Verifizierung und
eine steuerliche Gemeinnützigkeit braucht es nicht.

- **Antrag**: Form der Organisation, Zweck, Beitrag zur Gesellschaft, Kontaktperson aus Vorstand
  oder Leitung, optional Bereiche, Website und ein Nachweis (z. B. J+S-Organisation, Verfügung zur
  Steuerbefreiung). Zwei Bestätigungen sind Pflicht: keine Gewinnausschüttung, Vorstand und
  Leitung überwiegend ehrenamtlich. Es gibt immer höchstens einen offenen Antrag; einen offenen
  Antrag könnt ihr zurückziehen.
- **Status**: kein Antrag, in Prüfung, genehmigt oder abgelehnt. Bei einer Ablehnung steht der
  Grund im Reiter; ihr könnt Angaben ergänzen und neu beantragen.
- **Genehmigung**: hocX prüft jeden Antrag persönlich. Mit der Genehmigung ist eure Organisation
  zugleich verifiziert (Abzeichen auf der Prüfseite, siehe [Echtheitsprüfung](#echtheit)); den
  Namen ändert danach nur noch der Support. Das Abo bleibt unverändert und ihr bucht nichts
  selbst: Nach der Zusage meldet sich hocX bei euch und stellt das Nonprofit-Abo nach Absprache
  um. Habt ihr nichts gehört, wendet euch an den Betreiber.
- **Nonprofit-Abos**: Preise, Benutzer, Speicher und Module stehen im Reiter, live aus dem
  Preiskatalog. Möglich sind sie nur mit Genehmigung und gültiger Verifizierung.
- **Bestätigung alle 2 Jahre**: Die Zulassung gilt zwei Jahre ab Genehmigung bzw. letzter
  Bestätigung (Datum im Reiter). 30 Tage vor Ablauf bekommen die Admins eurer Organisation eine
  Erinnerung in hocX und per Mail; im Reiter **Nonprofit** prüft ihr die vorbelegten Angaben, passt
  sie bei Bedarf an und bestätigt. Vor Ablauf verlängert das die Zulassung sofort um zwei Jahre.
  Über **Angaben aktualisieren** geht das auch früher, z. B. bei einer neuen Kontaktperson. Ist die
  Zulassung schon abgelaufen, wird eure Bestätigung zum **Antrag auf Verlängerung**: hocX prüft die
  Angaben und verlängert die Zulassung (oder meldet sich bei Fragen). Bis dahin und auch ohne
  Bestätigung wird nichts gesperrt.
- **Entzug**: Erfüllt eure Organisation die Kriterien nicht mehr oder wird die Verifizierung
  aufgehoben, endet die Zulassung (mit der Verifizierung zusammen; eine spätere erneute
  Verifizierung stellt sie nicht wieder her, dafür braucht es einen neuen Antrag). Ein laufendes
  Nonprofit-Abo läuft bis zum Ende der bezahlten Periode und wird nicht verlängert. Danach sind die
  Funktionen des Nonprofit-Abos **nur noch lesbar**, bis ein anderes Abo gebucht ist; ihr bekommt
  dazu eine Mitteilung. Es wird nichts automatisch umgebucht und nichts gelöscht.

## Echtheitsprüfung {#echtheit}

Wie PDFs geprüft werden, wie ihr Name und Logo auf der Prüfseite zeigt und wie die Verifizierung
durch hocX funktioniert, steht unter [Echtheit prüfen](echtheit.md).

## Datenschutz {#datenschutz}

Im Tab **Datenschutz** legst du fest, wer welche Personendaten sieht (z. B. ob Bussen und
Anwesenheit je Person in der Statistik für alle sichtbar sind), und erstellst den
**Gesamtexport** mit allen Daten der Organisation.

### Auftragsbearbeitungsvertrag {#avv}

Zuoberst im Tab steht der **Auftragsbearbeitungsvertrag** (AVV): der Vertrag zwischen eurer
Organisation (verantwortlich für die Daten) und dem Betreiber von hocX (bearbeitet sie in eurem
Auftrag). Der Abschnitt erscheint mit Inhalt, sobald der Betreiber eine Version veröffentlicht hat.

- **Vertrag ansehen** zeigt den Text, **Herunterladen** speichert ihn als Datei.
- **Vertrag annehmen** kann, wer die Einstellungen der Organisation verwaltet (Admin). hocX fragt
  dafür nach einer frischen Anmeldung und hält Version, Zeitpunkt, Konto und Rolle als Nachweis fest.
- Veröffentlicht der Betreiber eine **neue Version**, steht dort ein Hinweis. Es wird nichts
  gesperrt: alle Funktionen bleiben nutzbar, bis ihr die neue Version annehmt.
- Der **Verlauf der Annahmen** bleibt erhalten; früher angenommene Versionen lassen sich weiterhin
  herunterladen. Wird das annehmende Konto gelöscht, bleiben Zeitpunkt, Rolle und Version stehen.

## Suche & Synonyme {#suche}

Unter **Suche & Synonyme** ergänzt ihr den eingebauten Synonym-Grundstock um eigene Begriffe der
Organisation: je Zeile eine Gruppe gleichbedeutender Wörter (z. B. «Grümpi», «Grümpelturnier»), ein
Eintrag ist ein Wort. Die Suche in Fotos und Ablage findet dann mit jedem Wort der Gruppe auch die
anderen. Die Liste gilt nur für eure Organisation; ändern braucht die Berechtigung
«Einstellungen verwalten».

## Zugangslinks {#zugangslinks}

Der Tab **Zugangslinks** zeigt alles, worüber jemand **ohne Anmeldung** an Daten eurer Organisation kommt:

| Art | Was der Link erlaubt | Läuft ab |
|---|---|---|
| Dateien, Album | Freigabelink: Dateien oder ein Album ansehen und herunterladen | am gewählten Datum (Vorschlag beim Anlegen: 90 Tage) oder, bewusst gewählt, nie |
| Album · Partner-Link | ein Partner-Organisation hat auf euer geteiltes Album einen öffentlichen Link erstellt | wie beim Partner eingestellt |
| Abgabebox | Dateien für die verknüpften Abgaben hochladen | am gewählten Datum (Vorschlag beim Anlegen: 90 Tage); unbefristete Links gelten, solange die Abgaben offen sind |
| Kalender | Kalender-Abo (Termine oder Aufgaben) einer Person in ihrer Kalender-App | nie (die Person kann den Link neu erzeugen) |
| Einladung, Passwort | Einmal-Link aus einer E-Mail, um ein Konto einzurichten oder das Passwort neu zu setzen | nach Gebrauch oder nach 7 Tagen bzw. 60 Minuten |
| Partner-Organisation | ein Album ist mit einer anderen Organisation geteilt | bis die Freigabe aufgehoben wird |

Eigene Freigabe- und Abgabe-Links ohne Ablaufdatum tragen den Hinweis **unbefristet**. Mit
**Ablaufdatum setzen** legst du die Frist direkt in der Zeile fest (Vorschlag: 90 Tage); das
braucht die Berechtigung «Öffentlich teilen», beim Abgabe-Link zusätzlich «Abgaben verwalten».

Abgelaufene, widerrufene und benutzte Links erscheinen nicht. Über **Verwalten** gelangst du zur
Seite, auf der du den Link änderst oder widerrufst. Links, die nie ablaufen, sind orange markiert:
prüfe ab und zu, ob sie noch gebraucht werden. Kommt in hocX eine neue Art von Link dazu, erscheint
sie hier automatisch. Den Tab sehen nur Personen mit dem Recht, die Einstellungen der Organisation zu verwalten.

## Aufbewahrung {#aufbewahrung}

Im Tab **Aufbewahrung** legst du Fristen fest, z. B. wann Einreichungen der Abgabebox nach dem
Abgabeschluss gelöscht werden. Alle Regeln sind aus, bis du sie einschaltest. hocX schlägt passende
Einträge täglich vor; du bestätigst oder verwirfst sie. Ausgetretene Mitglieder sind ab dem Tag nach
dem Austritt automatisch gesperrt; ihre Daten bleiben erhalten, solange du nicht die folgende
Löschfrist einschaltest.

**Verlauf alter Kontaktwerte begrenzen**: Ab Werk bleiben alte Adressen, Telefonnummern und
Geburtsdaten unbegrenzt im Verlauf der [Kontaktdaten](mitglieder.md#kontaktdaten). Eingeschaltet
gibst du eine Frist in Monaten an; hocX löscht ältere Verlaufseinträge täglich, der aktuelle Stand
bleibt.

**Kontaktdaten Ausgetretener löschen**: Ab Werk bleiben die Kontaktdaten ausgetretener Personen
erhalten. Eingeschaltet gibst du eine Frist in Monaten nach dem Austritt an. Danach schlägt hocX vor,
Adresse, Telefon und Geburtsdatum dieser Personen samt Verlauf zu löschen («N Personen, ausgetreten
vor mehr als X Monaten»); Übername, Name, E-Mail und Protokolle bleiben. Mit der Automatik geschieht
das direkt, sonst bestätigst du die Vorschläge. Personen mit offenen Rechnungen bleiben ausgenommen,
bis die Rechnung erledigt ist. Tritt eine Person wieder ein, verschwindet ihr Vorschlag.

**Finanzdaten (Pflicht, zehn Jahre)**: Rechnungen, Zahlungen, Kontoauszüge und Belege eines
abgeschlossenen Geschäftsjahres müssen gesetzlich zehn Jahre aufbewahrt werden. Diese Regel ist
immer aktiv und lässt sich nicht unter zehn Jahre stellen (nur verlängern). Zehn Jahre nach dem
Jahresende schlägt hocX die Finanzdaten des Jahres zum Löschen vor – über alle Bücher, immer als
Vorschlag, den du bestätigen musst; das Journal und der Jahresabschluss bleiben. Soll eine
Organisation gelöscht werden, lässt sich vorher ein verschlüsseltes **Finanzarchiv** mit
Buchhaltung, Jahresrechnungen, Rechnungen und Belegen herunterladen.

## Verlauf {#aktivitaet}

Der Tab **Verlauf** zeigt Änderungen, Anmeldungen und Zugriffe der hocX-Plattform auf Daten eurer
Organisation. IP- und E-Mail-Adressen werden dort nicht angezeigt.

- **Bereich** oben: Auswahl mit Suche.
- **Spaltenfilter:** Ein Klick auf den Spaltenkopf filtert nach Zeitraum (von/bis), Vorgang, Person
  oder Ergebnis. Aktive Filter erscheinen als Chips über der Tabelle; ein Klick darauf entfernt den
  Filter, «Alle Filter entfernen» setzt alles zurück.

Auch Lesezugriffe auf besonders schützenswerte Angaben stehen im Verlauf: Wer die Kontaktdaten
(Adresse, Telefon, Geburtsdatum) oder deren Verlauf einer anderen Person öffnet, erscheint als
Vorgang «Person · angesehen» mit Zeitpunkt, ohne die angezeigten Werte. Mehrere Aufrufe derselben
Person innert 10 Minuten ergeben einen Eintrag; das Ansehen der eigenen Angaben wird nicht erfasst.
