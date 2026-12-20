# Konto & Anmeldung

Jede Person mit **Login** hat ein Konto bei genau einer Organisation. Wer in mehreren Organisationen
mitarbeitet, braucht pro Organisation ein eigenes Konto mit eigener E-Mail-Adresse (siehe
[Rollen & Berechtigungen](rollen.md)).

## Anmelden {#anmelden}

1. Öffne die Adresse deiner Organisation und gib **E-Mail** und **Passwort** ein.
2. Hat dein Konto einen zweiten Faktor (oder verlangt deine Rolle einen), bestätigst du danach
   mit einem Code aus der Authenticator-App oder mit einem Passkey. Siehe [Zweiter Faktor](#mfa).

Klappt die Anmeldung nicht:

- **«E-Mail oder Passwort ist ungültig»**: Tippfehler prüfen, sonst
  [Passwort vergessen](#passwort-vergessen).
- Nach mehreren Fehlversuchen sperrt hocX die Anmeldung für dieses Konto kurz. Warte ein paar
  Minuten und versuche es dann erneut.
- Ist dein Konto inaktiv oder wurde dir der Login entzogen, kannst du dich nicht anmelden. Wende
  dich an die Verwaltung deiner Organisation.

## Konto einrichten (Einladung) {#einladung}

Meist richtet die Verwaltung deinen Login per **Einladung** ein. Du bekommst eine E-Mail mit
einem Link, öffnest ihn und legst dein Passwort selbst fest (mindestens 12 Zeichen). Danach
kannst du dich anmelden.

Nach dem Festlegen bietet dein Browser oder Passwortmanager an, das Passwort zu speichern. Bestätige das,
dann füllt er es bei der nächsten Anmeldung aus.

Der Link gilt 7 Tage und nur einmal. Ist er abgelaufen, bitte deine Organisation um eine neue
Einladung – «Passwort vergessen» hilft hier nicht, weil dein Konto noch keinen Login hat.

## Passwort vergessen {#passwort-vergessen}

1. Auf der Anmeldeseite **Passwort vergessen?** wählen und deine E-Mail-Adresse eingeben.
2. Hat diese Adresse ein Konto mit Login, kommt eine E-Mail mit einem Link. Er gilt 60 Minuten
   und nur einmal.
3. Neues Passwort festlegen. Danach sind alle bisherigen Sitzungen beendet.

**Schutzfrist ohne zweiten Faktor:** Hat dein Konto keinen zweiten Faktor, sind nach dem Zurücksetzen
für 48 Stunden sensible Aktionen gesperrt: Login-E-Mail ändern, zweiten Faktor hinzufügen, Exporte,
neue Claude-Verbindungen und Rechte ändern. Ein Hinweis oben in der App nennt das Ende der Frist. So
kann jemand, der nur dein Postfach übernommen hat, das Konto nicht dauerhaft an sich binden. Warst du
das nicht, melde dich sofort bei deiner Organisation.

Aus Datenschutzgründen zeigt hocX nicht an, ob es zu einer Adresse ein Konto gibt. Kommt keine
Mail, prüfe den Spam-Ordner oder frag die Verwaltung. Der Link «Passwort vergessen» erscheint nur,
wenn der E-Mail-Versand eingerichtet ist; sonst setzt die Verwaltung ein neues Passwort.

## Mein Profil {#profil}

Über das Benutzermenü (Name unten links, auf dem Handy unter **Mehr**) → **Mein Profil**
öffnet sich die Seite **Mein Profil** mit fünf Bereichen: **Profil**, **Benachrichtigungen**,
**Sicherheit**, **Verbindungen** (Kalender-Abos, Apple Erinnerungen, Claude – siehe
[Verbindungen und Kalender-Abo](verknuepfungen.md)) und **Meine Daten**. Oben stehen Name, E-Mail, Rolle, Organisation und ob MFA aktiv
ist, daneben **Abmelden** (mit Rückfrage; andere Geräte bleiben angemeldet).

Im Bereich **Profil**:

- **Persönliche Angaben** (Vor- und Nachname, Anzeigename, Login-E-Mail, Rolle) kommen aus deinem
  Eintrag in der Mitgliederliste und lassen sich nur von der Verwaltung deiner Organisation ändern.
- **Sprache** → **Ändern**: Sprache suchen (auch mit dem englischen Namen oder dem Kürzel, z. B.
  «fr») und übernehmen. Sie gilt für die Oberfläche und für deine E-Mails.
- **Darstellung**: Hell, Dunkel oder Automatisch (folgt dem Gerät); gilt nur auf diesem Gerät.

### Meine Kontaktdaten {#kontaktdaten}

Ebenfalls im Bereich **Profil** steht die Karte **Meine Kontaktdaten** mit Übername, Adresse, Telefon und
Geburtsdatum. **Bearbeiten** öffnet **Meine Kontaktdaten**; Änderungen gelten sofort, ohne Freigabe
durch die Verwaltung. Ein leeres Feld entfernt den Wert. Du siehst nur deine eigenen Angaben;
Änderungen stehen mit dem alten Wert im Verlauf. Ist die Sitzung nicht mit dem zweiten Faktor
bestätigt, zeigt die Karte «Geschützt mit zweitem Faktor» und den Knopf **Mit zweitem Faktor
bestätigen**.

- Der **Übername** ist für alle Mitglieder sichtbar und steht beim Namen. Adresse, Telefon und
  Geburtsdatum sehen nur Personen mit dem Recht «Kontaktdaten ansehen».
- **Mein Verlauf** zeigt deine früheren Werte, wann und durch wen sie geändert wurden. Mit
  **Wert samt Verlauf entfernen** löschst du ein Feld samt allen früheren Werten endgültig.
- Name, Ein- und Austritt sowie die Login-E-Mail (eigener Bestätigungsweg) ändert weiterhin die
  Verwaltung bzw. der Abschnitt Login-E-Mail.

## Passwort ändern {#passwort-aendern}

**Mein Profil** (Benutzermenü) → Bereich **Sicherheit** → **Passwort ändern**: aktuelles Passwort und
zweimal das neue (mindestens 12 Zeichen) eingeben.

Du bleibst auf dem aktuellen Gerät angemeldet; alle anderen Sitzungen (zum Beispiel auf dem
Handy) werden beendet. Du bekommst einen Sicherheitshinweis per E-Mail.

Hast du einen zweiten Faktor, fragt hocX ihn für den Wechsel jedes Mal ab (siehe
[Bestätigung im Vorgang](#bestaetigung)).

## Bestätigung im Vorgang {#bestaetigung}

Einige Aktionen bestätigst du **jedes Mal** mit deinem zweiten Faktor (ohne Faktor mit dem Passwort),
auch wenn du dich eben erst angemeldet hast: zweiten Faktor hinzufügen oder entfernen, Login-E-Mail
ändern, Passwort ändern, Gesamtexport der Organisation, neue Claude-Verbindung, eine bestehende erweitern oder erneut verbinden, die Zustimmung in
Claude. Die Bestätigung gilt nur für genau diesen einen Schritt. So nützt eine abgefangene Sitzung
(zum Beispiel über eine gefälschte Anmeldeseite) nichts, um dein Konto dauerhaft zu übernehmen.

## Login-E-Mail ändern {#login-email}

Die neue Adresse gilt erst, wenn du sie über den Link in der Mail an die **neue** Adresse bestätigst.
Die **bisherige** Adresse bekommt einen Hinweis mit dem Link **«Das war ich nicht – Änderung
abbrechen»**: er bricht die Änderung ab und beendet alle Sitzungen deines Kontos.

Hat dein Konto keinen zweiten Faktor, gilt die bestätigte neue Adresse erst **24 Stunden** nach dem
Antrag. Bis dahin meldest du dich mit der bisherigen Adresse an und kannst die Änderung im Profil
oder mit dem Link noch abbrechen.

## Passwortregel {#passwortregel}

Ein neues Passwort braucht mindestens 12 Zeichen und darf nicht leicht zu erraten sein (kein Name,
keine E-Mail-Adresse, keine häufigen Wörter). Zusätzlich lehnt hocX Passwörter ab, die aus einem
bekannten **Datenleck** stammen («Dieses Passwort ist aus einem Datenleck bekannt»), auch wenn sie
sonst stark aussehen – solche Passwörter probieren Angreifer zuerst. Wähle dann ein anderes, am besten
eine Passphrase aus mehreren Wörtern oder ein Passwort aus einem Passwort-Manager.

**Datenschutz:** Dein Passwort verlässt den Server nie. hocX berechnet einen Hash (SHA-1) und schickt
nur dessen **erste 5 Zeichen** an den Dienst «Have I Been Pwned» (Pwned Passwords, k-Anonymität). Der
Dienst antwortet mit allen bekannten Einträgen, die so beginnen, ergänzt um Fülleinträge; verglichen
wird nur auf dem Server. Ist der Dienst nicht erreichbar, prüft hocX gegen eine Liste häufiger
geleakter Passwörter, die auf dem Server liegt.

Geprüft wird beim Festlegen eines neuen Passworts **und bei jeder Anmeldung** (seit 1.5.2) – denn ein
Passwort, das heute sicher ist, kann morgen in einem fremden Datenleck auftauchen. Gespeichert wird
dabei nur der Zeitpunkt der Prüfung, nie das Passwort, ein Hash oder ein Teil davon; an «Have I Been
Pwned» gehen keine Personendaten (keine E-Mail, kein Name, keine IP von dir). Die Antwort je
5-Zeichen-Anfang wird eine Stunde zwischengespeichert. Ist der Dienst gestört, klappt die Anmeldung
trotzdem.

Wird dein Passwort bei einer Anmeldung als geleakt erkannt:

- bekommst du **einmal** eine Sicherheitswarnung per E-Mail (nicht bei jeder Anmeldung),
- zeigt hocX oben einen roten Hinweis mit **Passwort ändern** – die Änderung ist Pflicht,
- verlangt jede Anmeldung zusätzlich deinen **zweiten Faktor** oder, falls du keinen hast, einen
  **Code per E-Mail**, bis du ein neues Passwort gesetzt hast. Danach ist der Hinweis weg.

## Zweiter Faktor (MFA) {#mfa}

Ein zweiter Faktor schützt dein Konto, auch wenn jemand dein Passwort kennt. Pflicht ist er, wenn
du eine Administrationsberechtigung hast, eine deiner Rollen MFA verlangt oder deine Organisation
MFA für alle Logins verlangt. Einrichten unter **Mein Profil** → **Sicherheit** → **Zweiter Faktor**:

- **TOTP einrichten** (Authenticator-App, z. B. eine App für Einmalcodes): in drei Schritten
  QR-Code scannen (oder den Schlüssel abtippen), den 6-stelligen Code bestätigen, fertig. Auf Wunsch
  wird die App dabei gleich zum Standard beim Login.
- **Passkey**: Anmeldung per Fingerabdruck, Gesichtserkennung oder Sicherheitsschlüssel. Passkeys
  lassen sich nur auf der Hauptadresse von hocX hinzufügen.

Du kannst mehrere Faktoren einrichten und unter **Standard beim Login** wählen, ob hocX zuerst nach
dem Passkey oder nach dem Code fragt. Ist ein zweiter Faktor Pflicht, lässt sich der letzte nicht
entfernen. Der Statusstreifen oben im Bereich zeigt, ob MFA aktiv ist, wie viele Faktoren und
Geräte es gibt und ob der Browser Passkeys kann.

**Frist von 3 Tagen:** Wird der zweite Faktor für dein bestehendes Konto neu Pflicht (über eine
Rolle oder die Organisation), hast du 3 Tage Zeit. Bis dahin erscheint die Einrichtung bei jeder
Anmeldung mit «Später einrichten», und in der App erinnert ein Hinweis mit dem Enddatum. Danach
geht die Anmeldung nur noch mit zweitem Faktor. Keine Frist gibt es bei Administrationsrechten und
für neue Konten: Sie richten den Faktor gleich bei der ersten Anmeldung ein.

### Passkey-Pflicht {#passkey-pflicht}

**Für Admins immer:** Wer eine Rolle mit Administrationsrechten hat (zum Beispiel «Einstellungen»,
«Benutzer & Rollen» oder «Datenexporte») oder eine Rolle mit der Einstellung **Passkey für diese Rolle
verlangen**, meldet sich nur mit **Passkey** an. Das gilt fest und ohne Frist: Hast du noch keinen
Passkey, meldest du dich einmal wie bisher an und richtest ihn danach gleich ein, bevor es weitergeht.

Zusätzlich kann deine Organisation für alle Logins oder für bestimmte Rollen einen Passkey verlangen
(**Zugriff** → **Sicherheit** → **Passkey-Pflicht**). Passkeys sind gegen Phishing geschützt,
weil sie nur auf der echten hocX-Adresse funktionieren. Gilt die Pflicht für dich und hast du einen
Passkey, meldest du dich nur noch damit an und bestätigst damit; Code aus der App und Code per
E-Mail gelten nicht mehr, und den letzten Passkey kannst du nicht selbst entfernen. Kommt die Pflicht
über diesen Schalter der Organisation, bleiben dir 3 Tage mit dem bisherigen Faktor; danach richtest
du den Passkey bei der nächsten Anmeldung ein. Sitzungen, die nicht mit Passkey entstanden sind, enden dann.

**Zweiter Passkey:** Nach der Einrichtung führt hocX dich zu **Mein Profil** → **Sicherheit**. Dort
steht der Hinweis **Zweiten Passkey hinzufügen**, solange du nur einen hast. Lege einen zweiten auf
einem anderen Gerät oder einem Sicherheitsschlüssel an – geht ein Gerät verloren, kommst du damit
weiter hinein. Direkt nach der ersten Einrichtung gilt für den zweiten Passkey keine Schutzfrist.
Das Profil zeigt bei jedem Passkey, ob er **Synchronisiert** ist (zum Beispiel über iCloud oder
Google) oder **Nur auf diesem Gerät** liegt.

**Gerät ohne Passkey-Unterstützung:** Klappt die Einrichtung nicht, wähle im Passkey-Dialog «Anderes
Gerät» bzw. den QR-Code und scanne ihn mit deinem Handy – oder nutze einen Sicherheitsschlüssel.

## Zweiten Faktor verloren {#verlust}

hocX hat keine Wiederherstellungscodes. Hast du dein Gerät verloren:

1. Wenn möglich, mit einem anderen eingerichteten Faktor anmelden (zum Beispiel deinem zweiten Passkey).
2. Sonst eine Person mit «Benutzer & Rollen verwalten» bitten, deinen zweiten Faktor
   zurückzusetzen: **Zugriff** → bei dir **MFA** → Faktor entfernen.
3. Danach anmelden und einen neuen Faktor einrichten.

**Mit Passkey-Pflicht:** Nach dem Zurücksetzen bekommst du eine E-Mail mit dem Link **Neuen Passkey
einrichten** (24 Stunden gültig). Den neuen Passkey richtest du nur über diesen Link und mit deinem
Passwort ein. Die anderen Admins deiner Organisation werden informiert, und heikle Aktionen sind danach
48 Stunden gesperrt. Ist der Link abgelaufen, kann die Person mit «Benutzer & Rollen verwalten» unter
**MFA** **Einrichtungslink neu senden** wählen.

**Einzige Person mit Admin-Rechten:** Dann hilft nur der hocX-Support. hocX setzt einen Zugang nie auf
Zuruf zurück: Der Support meldet sich über eine bei hocX hinterlegte Adresse bzw. Nummer, und die
Rücksetzung geschieht erst nach 24 Stunden. Du und alle Admins sehen sie vorher unter **MFA** bzw. in
**Mein Profil** → **Sicherheit** und können sie mit **Rücksetzung abbrechen** stoppen. Bestimme deshalb
am besten eine zweite Person als Admin.

Jede Änderung am zweiten Faktor meldet hocX dir per E-Mail. Die Mail zu einem **weiteren** Faktor enthält
den Link **«Das war ich nicht – Faktor entfernen»**: er entfernt genau diesen Faktor und beendet alle
Sitzungen deines Kontos; ändere danach dein Passwort.

**Schutzfrist für neue Faktoren:** Kommt ein weiterer Faktor dazu, kannst du 24 Stunden lang keine anderen
Faktoren entfernen und keine Login-E-Mail ändern, und sensible Aktionen bestätigst du so lange mit deinen
bisherigen Faktoren. Den neuen Faktor selbst kannst du jederzeit entfernen. Der Bereich Sicherheit zeigt,
bis wann die Frist gilt.

## Wann endet eine Sitzung? {#sitzungen}

Alle Sitzungen eines Kontos enden sofort, wenn

- das Passwort geändert oder zurückgesetzt wird (die Sitzung, in der du es selbst änderst, bleibt),
- die Verwaltung das Konto auf **Inaktiv** setzt oder den **Login entzieht**.

Rechteänderungen (andere Rollen) wirken sofort, ohne neue Anmeldung.

## Sitzung ans Gerät gebunden {#geraetebindung}

In Browsern, die es unterstützen (Chrome und kompatible), bindet hocX die Sitzung nach der Anmeldung
an einen Schlüssel, der das Gerät nicht verlässt. Das läuft von selbst im Hintergrund, du musst
nichts tun. Die Funktion wird schrittweise eingeführt. Endet eine gebundene Sitzung, erklärt die
Anmeldeseite kurz, warum. Andere Browser sind nicht betroffen.

## Angemeldete Geräte und Land {#geraete}

Unter **Mein Profil** → **Sicherheit** → **Angemeldete Geräte** siehst du deine aktiven Sitzungen und
bekannten Geräte mit grober Gerätebeschreibung («Firefox · Windows») und – falls eingerichtet – dem
**Land** der Anmeldung. Hinweis-Mails zu einer Anmeldung von einem neuen Gerät oder mit erhöhtem
Risiko nennen ebenfalls das Land.

Den Hinweis «Anmeldung von einem neuen Gerät» gibt es nicht, wenn du dich mit deinem bestehenden
Passkey oder deiner Authenticator-App aus demselben Netz, mit demselben Browser und aus demselben Land
anmeldest wie bei einer Anmeldung mit zweitem Faktor in den letzten 30 Tagen und dabei kein erhöhtes
Risiko erkannt wird – zum Beispiel, wenn dein Browser beim Schliessen die Cookies löscht. Wurden in
dieser Zeit Sitzungen aus einem anderen Grund als Abmelden beendet (z. B. «Alle anderen abmelden»,
Passwort- oder E-Mail-Wechsel), ein Gerät vergessen oder das Konto nach Fehlversuchen gesperrt, kommt
der Hinweis wieder bei jedem unbekannten Gerät.

**Datenschutz:** Das Land ermittelt der Server selbst aus der IP-Adresse, mit der Datenbank
«IP to Country Lite» von [DB-IP.com](https://db-ip.com) (Lizenz CC BY 4.0), die auf dem Server liegt –
es geht keine Anfrage an einen fremden Dienst. Gespeichert wird nur das Land, nie die IP-Adresse, und
nur so lange wie die übrigen Anmeldeereignisse (90 Tage) bzw. die Sitzung oder das Gerät. Zweck ist
allein die Sicherheit deines Kontos (berechtigtes Interesse): Eine erfolgreiche Anmeldung aus einem
Land, aus dem du dich in den letzten 90 Tagen nie angemeldet hast, erhöht die Risikobewertung leicht.
Allein führt das nie zu einer Sperre; zusammen mit anderen Auffälligkeiten (neues Gerät, neues Netz)
kann hocX einen zweiten Faktor oder einen Bestätigungscode per E-Mail verlangen.

## Eigene Daten herunterladen {#daten}

Unter **Mein Profil** → **Meine Daten** lädst du alle Daten, die hocX über dich speichert, als
passwortgeschützte ZIP-Datei herunter. Die Liste «Was drin ist» zeigt die enthaltenen Bereiche.
Löschen kannst du dein Konto nicht selbst: Name, E-Mail und Konto gehören zu deinem Eintrag in der
Mitgliederliste, darum wendest du dich dafür an die Verwaltung deiner Organisation.
