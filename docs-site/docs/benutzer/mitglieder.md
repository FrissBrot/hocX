# Mitglieder & Logins

In hocX gibt es für jede Person genau **einen Datensatz** – egal ob sie sich anmelden kann oder
nicht. Daraus ergeben sich drei Begriffe:

| Begriff | Bedeutung | Wo gepflegt |
|---|---|---|
| **Mitglied** | Jede Person deiner Organisation (auch Gäste). Erscheint in Anwesenheit, Bussen und als Verantwortliche bei Aufgaben. | **Mitglieder** |
| **Login** | Die Möglichkeit eines Mitglieds, sich mit E-Mail und Passwort anzumelden. Ein Mitglied hat einen Login oder nicht. | **Logins & Rollen** oder beim Mitglied |
| **Rolle** | Was jemand mit Login darf (siehe [Rollen & Berechtigungen](rollen.md)). | **Logins & Rollen** |

Bekommt ein Mitglied einen Login, bleibt es derselbe Datensatz: Anwesenheit, Bussen und
Aufgaben bleiben erhalten. Wird der Login entzogen, bleibt das Mitglied ebenfalls bestehen.

!!! info "Berechtigungen"
    Mitglieder pflegen braucht «Teilnehmende verwalten». Logins vergeben, entziehen und Rollen
    zuweisen braucht zusätzlich «Benutzer & Rollen verwalten». Konten, die mehr Rechte haben als
    du selbst, kannst du nicht verwalten.

## Mitglied erfassen und bearbeiten {#erfassen}

**Mitglieder** → **Neues Mitglied** oder eine Zeile anklicken. Nur der **Anzeigename** ist
Pflicht. Vor- und Nachname sowie die E-Mail-Adresse sind freiwillig; die E-Mail braucht es
aber für eine Einladung und für E-Mail-Benachrichtigungen.

Unter **Vorlagen** wählst du, zu welchen Sitzungsvorlagen die Person gehört (zum Beispiel
«Vorstandssitzung»). Sie erscheint dann in deren Anwesenheitslisten.

Ist **Speichern** ausgegraut, steht daneben, was noch fehlt.

## Die Personenseite {#personenseite}

Ein Klick auf eine Person öffnet ihre Personenseite. Oben stehen Name (mit Übername), E-Mail-Adresse
(mit Knopf zum Kopieren) und Kurzangaben: Status (**Aktiv seit** Monat und Jahr bzw. **Austritt**),
Login und Rollen. Mit **Ansehen als …** siehst du, was das Konto sieht ([Rollen](rollen.md#ansehen-als));
das Menü daneben enthält die Datenauskunft und **Login entziehen**. Die Reiter **Übersicht**,
**Kontaktdaten**, **Funktionen**, **Mitgliedschaft**, **Login & Rollen** und **Bussen** springen zur
jeweiligen Karte; was du nicht sehen darfst, hat keinen Reiter. Auf dem Smartphone stehen die Karten
untereinander.

- **Lesen zuerst:** Die Karten **Stammdaten**, **Mitgliedschaft** und **Bussen** zeigen die Werte als
  Text. **Bearbeiten** öffnet nur diese Karte; **Speichern** und **Abbrechen** gelten für sie allein.
  Eine Änderung in einer anderen Karte bleibt dabei unberührt.
- Links stehen **Stammdaten**, **Kontaktdaten** und **Funktionen und Zuweisungen**, rechts
  **Mitgliedschaft**, **Login & Rollen** und **Bussen** (nur mit Bussen im Abo und dem Recht
  «Finanzen ansehen»).
- **Login & Rollen** fasst Login, zweiten Faktor und Rollen zusammen. **Verwalten ›** (mit «Benutzer &
  Rollen verwalten») öffnet darunter den ganzen Bereich mit Einladung, Rollen und Rechten; geänderte
  Rollen speicherst du mit der Leiste unten.
- Ganz unten stehen, wann die Person erfasst und zuletzt geändert wurde, und **Mitglied löschen**.

## Kontaktdaten {#kontaktdaten}

Auf der Personenseite steht die Karte **Kontaktdaten** mit **Übername**, **Adresse** (Adresszusatz,
Strasse und Nr., PLZ, Ort, Land), **Mobile**, **Weitere Nummer** und **Geburtsdatum**. Der Übername
steht für alle Mitglieder sichtbar beim Namen («Anna Muster «Flamme»»).

- Die Karte sehen nur Konten mit dem Recht **Kontaktdaten ansehen** (ab Werk nur die Rolle Admin).
  Ohne dieses Recht fehlt sie ganz.
- Das Recht verlangt den zweiten Faktor. Ist die Sitzung nicht damit bestätigt, steht statt der Daten
  ein Hinweis mit **Mit zweitem Faktor bestätigen** (Code oder Passkey). Wer noch keinen Faktor hat,
  richtet ihn über **Zweiten Faktor einrichten** unter [Mein Profil › Sicherheit](konto.md#mfa) ein.
- **Bearbeiten** und **Verlauf** (oben in der Karte) gibt es nur mit **Teilnehmende verwalten** zusätzlich. Im Dialog
  entfernt ein leeres Feld den Wert. Telefonnummern dürfen beliebig geschrieben werden
  (`079 555 00 11`, `+49 30 1234567`); ohne Landesvorwahl gilt die Schweiz, ohne Land ebenfalls.
- **Verlauf** zeigt jede Änderung mit dem Wert **Vorher** und **Nachher**, wann und **Durch** wen
  (selbst, Verwaltung, Import …).
- **Wert samt Verlauf entfernen** (unten im Verlauf) ist für ein Löschbegehren: Feld wählen,
  bestätigen. Das Feld wird geleert und alle früheren Werte dieses Felds werden gelöscht; das lässt
  sich nicht rückgängig machen.

Ist ein Feld über eine [Verbindung zur Mitgliederdatenbank](externe-quellen.md#hitobito-kontaktangaben) eingeschaltet,
führt die Mitgliederdatenbank es: Es ist in der Karte gesperrt und mit «Verwaltet über …» gekennzeichnet.
«Wert samt Verlauf entfernen» bleibt als Löschwunsch möglich, der nächste Abgleich übernimmt ihn aber neu.

Jede Person kann ihre eigenen Kontaktdaten selbst ändern, siehe [Mein Profil](konto.md#kontaktdaten).
Wie lange alte Werte im Verlauf bleiben, legt die Organisation unter
[Einstellungen › Aufbewahrung](einstellungen.md#aufbewahrung) fest (ab Werk unbegrenzt). Dort lässt
sich auch eine **Löschfrist für ausgetretene Personen** einschalten: Adresse, Telefon und
Geburtsdatum werden dann eine gewählte Zahl von Monaten nach dem Austritt samt Verlauf gelöscht,
während Übername, Name und E-Mail bleiben (ab Werk aus).

## Mitgliedschaft: Eintritt und Austritt {#mitgliedschaft}

- **Eintrittsdatum**: Die Person erscheint erst ab diesem Tag in Anwesenheitslisten.
- **Austrittsdatum**: Am Austrittstag ist sie noch Mitglied, ab dem Folgetag erscheint sie nicht
  mehr in Anwesenheitslisten. Frühere Protokolle, Bussen und Aufgaben bleiben unverändert.
- **Aktiv / Inaktiv**: kennzeichnet, ob die Person noch dabei ist. Wird ein Mitglied mit Login
  auf Inaktiv gesetzt, kann es sich nicht mehr anmelden und alle seine Sitzungen enden sofort.

Die Filter über der Liste (Aktiv, Inaktiv, Ausgetreten) nutzen diese Angaben. Für ausgetretene
Mitglieder ist ein Austrittsdatum besser als Löschen: die Geschichte bleibt vollständig.

### Mitglieder aus MiData, jubla.db oder cevi.db {#hitobito}

Ist eine Verbindung zu MiData, jubla.db oder cevi.db eingerichtet ([Externe Quellen](externe-quellen.md#hitobito)),
tragen die Personen das Abzeichen «aus MiData», «aus jubla.db» bzw. «aus cevi.db». Vorname, Nachname,
Anzeigename, E-Mail sowie Ein- und Austritt führt dann die Mitgliederdatenbank: auf der Personenseite, auf dem
Smartphone und unter «Mein Konto» sind sie nur lesbar und mit «Verwaltet über MiData» (bzw. jubla.db oder cevi.db) gekennzeichnet,
mit Link zur Person dort. Ändere sie dort; hocX übernimmt sie beim nächsten Abgleich. Eine abweichende
E-Mail aus der Mitgliederdatenbank ist bei Konten mit Login nur ein Vorschlag («Übernehmen» oder «Ignorieren»); sie
gilt erst nach «Übernehmen» und der Bestätigung per Link an die neue Adresse. Mit «Verknüpfung mit
MiData aufheben» (bzw. jubla.db oder cevi.db) (Rechte «Externe Quellen verwalten» und «Personen verwalten») sind die Felder wieder
in hocX bearbeitbar ([Details](externe-quellen.md#hitobito-abgleich)).

Zusätzlich kann die Verbindung – je Feld zuschaltbar und ab Werk aus – **Übername, Adresse, Telefon und
Geburtsdatum** übernehmen; dann tragen diese Karten-Felder ebenfalls «Verwaltet über …» und werden in
hocX nur angezeigt. Ebenso lassen sich Rollen aus der Mitgliederdatenbank als Einträge der Funktions-Liste führen. Beides
stellst du unter [Externe Quellen › Übernahme einstellen](externe-quellen.md#hitobito-kontaktangaben) ein.

## Funktionen und Zuweisungen {#funktionen}

Auf der Personenseite steht die Karte **Funktionen und Zuweisungen**. Er zeigt, welchem Eintrag
einer Liste die Person zugewiesen ist, z. B. «Funktion: Kassier · seit 01.01.2025» oder
«Kommission: Finanzen». Wer Listen bearbeiten darf (Recht «Sitzungen bearbeiten»), pflegt den
Verlauf direkt hier ([Verlauf pflegen](#funktionen-verlauf)); wer die Person nur ansehen darf, sieht
die Karte nur lesend.

- Es erscheinen nur Listen mit dem Schalter **Im Profil zeigen** ([Listen](listen.md#profil)) und
  immer die Funktions-Liste. Je Eintrag steht nur seine Bezeichnung, nie andere Spalten.
- **Früher** klappt beendete Zuweisungen mit Zeitraum auf. hocX führt den Verlauf selbst: kommt eine
  Person in einen Eintrag, beginnt die Zuweisung an diesem Tag; fällt sie weg, endet sie. Wer am
  selben Tag hinzugefügt und wieder entfernt wird, hinterlässt keinen Verlauf.
- Ohne Datum («seit» fehlt) war die Person schon zugewiesen, als die Liste ins Profil kam.
- **Liste ›** führt zur Liste, nur für wer Listen bearbeiten darf.
- Unter **Mein Profil › Angaben** sieht jede Person ihre eigenen Funktionen und Zuweisungen.

### Verlauf pflegen {#funktionen-verlauf}

Mit dem Recht «Sitzungen bearbeiten» stehen auf der Karte Pflege-Aktionen bereit:

- **Datum korrigieren** (im Menü einer Zeile): Bei einer laufenden Zuweisung lässt sich nur das
  **Von** korrigieren; es hat in «seit» Vorrang vor dem abgeglichenen Datum. Bei einer beendeten
  Zuweisung lassen sich **Von** und **Bis** setzen. Dazu gehört eine optionale **Notiz**.
- **Frühere Funktion nachtragen**: eine Besetzung, die ganz in der Vergangenheit liegt. Liste wählen,
  eine **Bezeichnung** eingeben (falls kein Eintrag passt), **Von** und **Bis** angeben (beide Pflicht).
- **Löschen** erscheint im Zeilen-Menü nur bei von Hand nachgetragenen Zeilen; abgeglichene Zeilen
  ändern sich nur über die Liste selbst.
- Einträge, die aus einer [Verbindung zur Mitgliederdatenbank](externe-quellen.md#hitobito-rollen-funktion) stammen,
  sind gesperrt («Verwaltet über …») und lassen sich hier nicht von Hand pflegen – Besetzung und «Seit»
  führt die Mitgliederdatenbank.

Eine Person kann sich im selben Eintrag nicht überschneiden. Den Wechsel von einer Person zur
nächsten erfasst man in der Liste mit **Nachfolge** ([Listen](listen.md#nachfolge-verlauf)).

### Funktions-Liste {#funktions-liste}

Jede Organisation hat genau eine **Funktions-Liste**. Ab Werk ist es die leere Liste «Funktionen» mit
den Spalten Funktion, Personen, Gremium und Seit. Sie trägt in den Listen das Abzeichen
**Funktions-Liste**, erscheint immer im Profil und lässt sich weder löschen noch deaktivieren. Die
Spalten Funktion und Personen lassen sich nicht löschen und nicht im Typ ändern; umbenennen und
weitere Spalten anlegen geht.

Führt die Organisation schon eine eigene Ämter- oder Funktionsliste, wählt sie unter
**Einstellungen › Personen › Funktions-Liste** (Recht «Einstellungen verwalten») die Liste und
bestätigt mit **Übernehmen**. Wählbar sind aktive Listen mit Textspalte (Bezeichnung) und
Personenspalte. Die Seite erklärt **Was sich beim Wechsel ändert**, die Rückfrage nennt Zahlen
(Einträge, Lesekreise an der Liste, Personen, die im Profil die neuen Einträge sehen):

- Im Profil erscheinen die Einträge der neuen Liste.
- Lesekreise und Abgaben bleiben an ihrer Liste gebunden. Nur das Kennzeichen «Funktions-Liste» wandert.
- Die bisherige Funktions-Liste wird eine gewöhnliche Liste; ihr Verlauf bleibt erhalten.

## Login vergeben {#login}

Am einfachsten per [Einladung](#einladung). Alternativ setzt die Verwaltung ein Passwort selbst
(mindestens 12 Zeichen) und teilt es der Person sicher mit; die Person kann es danach im Profil
ändern (siehe [Konto & Anmeldung](konto.md#passwort-aendern)).

- Unter **Logins & Rollen** → Reiter **Ohne Login** → **Login aktivieren**, oder
- beim Mitglied selbst (nur mit «Benutzer & Rollen verwalten»).

Jede Login-E-Mail-Adresse darf auf der ganzen Plattform nur einmal vorkommen. Als
Kontaktadresse ohne Login darf dieselbe Adresse mehrfach stehen (zum Beispiel bei Geschwistern).

Neue Logins bekommen die Rolle «Leser». Weitere Rollen vergibst du unter **Logins & Rollen**
beim Konto. Je nach Abo ist die Zahl der Logins begrenzt.

## Einladung per E-Mail {#einladung}

Bei der Einladung bekommt die Person einen Link per E-Mail und legt ihr Passwort selbst fest.
Der Login wird erst aktiv, wenn sie die Einladung annimmt.

- **Mitglieder** → Person öffnen → **Per E-Mail einladen**, oder beim Erfassen
  **Nach dem Erfassen per E-Mail einladen** ankreuzen, oder
- **Logins & Rollen** → **Ohne Login** → **Login aktivieren** → **Per E-Mail einladen**.

Die Einladung geht an die gespeicherte E-Mail-Adresse. Hast du die Adresse gerade geändert,
zuerst speichern. Der Link gilt 7 Tage; offene Einladungen sind in der Liste mit «Eingeladen»
markiert und lassen sich **erneut senden** oder **zurückziehen**. Ändert sich die E-Mail-Adresse
oder wird die Person inaktiv, verfällt die Einladung.

Ist der E-Mail-Versand der Plattform nicht eingerichtet, sind Einladungen nicht möglich; hocX
zeigt dann einen Hinweis, und du setzt das Passwort selbst.

## Login entziehen {#login-entziehen}

**Logins & Rollen** → Reiter **Mit Login** → **Login entziehen**. Die Person kann sich danach
nicht mehr anmelden, laufende Sitzungen enden sofort. Als Mitglied bleibt sie mit allen Daten
erhalten. Der letzte Login mit «Benutzer & Rollen verwalten» lässt sich nicht entziehen.

## Mitglieder importieren (CSV) {#import}

**Mitglieder** → **CSV-Import** → Datei wählen. Vor dem Import zeigt hocX eine Vorschau.

Erkannte Spalten (erste Zeile, Gross-/Kleinschreibung egal; Trennzeichen Semikolon oder Komma):

| Inhalt | Spaltenname |
|---|---|
| Vorname | `Vorname` (oder `First name`) |
| Nachname | `Nachname` (oder `Last name`) |
| Anzeigename | `Übername` oder `Anzeigename` (oder `Display name`, `Name`) |
| Firma | `Firmenname` oder `Firma` |
| E-Mail | `Haupt-E-Mail` oder `E-Mail` (oder `Email`, `Mail`) |

Der Anzeigename ist der Übername, sonst «Vorname Nachname», sonst der Firmenname. Zeilen ohne
Namen werden übersprungen. Über **Vorlage herunterladen** bekommst du eine passende Datei.

Im Schritt **Zuordnung** steht zu jeder zugeordneten Spalte ein **Beispielwert** aus deiner Datei,
damit du die richtige Spalte triffst.

- **Duplikate**: Personen mit gleichem Anzeigenamen oder gleicher E-Mail-Adresse wie ein
  bestehendes Mitglied werden nicht doppelt angelegt, sondern als «übersprungen» gemeldet.
  Du kannst dieselbe Liste deshalb gefahrlos erneut importieren.
- Wird keine Person oder keine E-Mail-Spalte erkannt, warnt die Vorschau; ohne erkannte Person
  bleibt der Import gesperrt.
- **Fehlerzeilen herunterladen**: Gibt es abgewiesene Zeilen (Fehler, übersprungen oder Dublette),
  lädst du sie über **Fehlerzeilen herunterladen** als CSV mit dem jeweiligen Grund herunter, um sie
  in der Datei zu berichtigen und erneut zu importieren.
- Importierte Personen sind aktiv, haben keinen Login und die Rolle «Leser».

### Bestehende aktualisieren {#import-update}

**Bestehende aktualisieren** (Knopf oben in der Mitgliederliste) gleicht eine Datei mit den
bestehenden Personen ab, statt nur neue anzulegen. hocX ordnet jede Zeile zu – über die Kennung aus
der verbundenen Mitgliederdatenbank, sonst über **E-Mail und Name**. Teilen sich mehrere Personen
dieselbe E-Mail (z. B. Geschwister), zeigt die Vorschau «unklar» und ändert nichts – hocX rät nie.

In der Vorschau steht je Zeile **neu**, **aktualisiert** (mit den betroffenen Feldern alt → neu),
**unverändert**, **unklar** oder **Fehler**. Regeln:

- **Leere Zellen ändern nichts.** Wer einen Wert löschen will, tut das in hocX.
- Adresse, Telefon und Geburtsdatum werden nur mit der Berechtigung «Kontaktdaten» (und zweitem
  Faktor) aktualisiert; sonst werden diese Spalten ignoriert.
- Von der verbundenen Mitgliederdatenbank (MiData, jubla.db oder cevi.db) geführte Felder werden
  übersprungen und gezählt; sie ändern sich nur dort.
- Zuweisungen zu Listen und Funktionen laufen nicht über diesen Import, sondern in der jeweiligen
  Liste.

### Über den Assistenten {#import-assistent}

Hat die Organisation **Dateien über den Assistenten importieren** eingeschaltet und darfst du Personen
verwalten, kannst du dem Assistenten eine Mitgliederliste geben: Büroklammer › **Datei oder Foto
anhängen**, eine Excel- oder CSV-Datei wählen und als Ziel **Mitglieder** antippen. Mitglieder
übernimmt hocX **nur aus Tabellen**, nie aus Fotos oder PDFs. Details zum Ablauf im Assistenten:
[Mitglieder importieren](assistent.md#import-mitglieder).

Die Vorschau gleicht jede Zeile mit den bestehenden Personen ab wie **Bestehende aktualisieren**
(oben) und zeigt zusätzlich mögliche Dubletten:

- **neu** und **aktualisieren** sind vorausgewählt; bei **aktualisieren** steht je Feld alt → neu.
- **unklar** (mehrere Personen passen, z. B. Geschwister mit derselben E-Mail) und **ähnlich**
  (fast gleicher Name, etwa «Muster Anna» statt «Anna Muster» oder ohne Akzente) werden ausgelassen,
  bis du unter **Was soll geschehen?** eine der Personen wählst oder **Neu anlegen** nimmst.
- **doppelt in der Datei** und Zeilen mit **Fehler** werden ausgelassen.
- Personen, die über MiData, jubla.db oder cevi.db verwaltet werden, behalten deren Werte; die Zeile
  sagt, welche Felder unverändert bleiben.

**… Personen übernehmen** legt an bzw. aktualisiert erst nach einer Rückfrage, mit deinem Recht
«Personen verwalten». Neue Personen bekommen kein Login.

**Importe** (Knopf oben in der Mitgliederliste) zeigt die Mitglieder-Importe der letzten Zeit. Mit
**Rückgängig** (30 Tage) löscht hocX die neu angelegten Personen, die seither unverändert, ohne Login
und nicht verknüpft sind, und setzt geänderte Felder auf den alten Wert zurück, wenn sie seither nicht
wieder geändert wurden. Was bleibt, nennt die Rückfrage. Die alten Werte merkt sich hocX nur für
diese 30 Tage; sie stehen in der Datenauskunft der Person und werden danach gelöscht.

## Tabellenansicht, Filter und Gruppen {#tabelle}

Über den Umschalter **Tabelle** zeigt die Mitgliederliste frei wählbare Spalten. Mit **Spalten**
wählst du, was erscheint: Übername, E-Mail, Adresse, Telefon, Geburtsdatum/Alter, Eintritt, Austritt,
Rollen, Tarifgruppe und je Profil-Liste eine eigene Spalte. Die Auswahl wird für dich gemerkt.

- **Beitrag**: Mit der Berechtigung «Finanzen ansehen» und dem Rechnungs-Abo lässt sich die Spalte
  **Beitrag** einblenden. Sie zeigt je Person aus den Rechnungen **bezahlt**, **offen** oder
  **überfällig** (leer, wenn keine Rechnung vorliegt); Beträge stehen nie in der Liste.
- **Filter je Spalte**: Textspalten «enthält …», Datumsspalten «von–bis», Listenspalten «mit
  Eintrag» (auch einer bestimmten Bezeichnung) oder «ohne Eintrag».
- **Gruppieren nach** einer Profil-Liste fasst die Personen je Bezeichnung zusammen (eine Person
  erscheint in jeder ihrer Gruppen; wer nichts hat, steht unter «Ohne»), mit Anzahl je Gruppe.
- **Stand**: «Heute» oder ein frei gewählter Stichtag – die Listenspalten und Gruppen zeigen dann
  den Stand an diesem Datum.

Kontaktdaten (Adresse, Telefon, Geburtsdatum, Alter) erscheinen nur mit der Berechtigung
«Kontaktdaten» und zweitem Faktor. Vertrauliche Listen, die du nicht sehen darfst, erscheinen gar
nicht – weder als Spalte noch als Gruppe.

## Mitgliederliste exportieren {#export}

Mit der Berechtigung «Datenexporte» exportierst du die Mitgliederliste: in der Tabellenansicht auf
**Exportieren**. Du wählst die Spalten und das Format (**Excel** oder **CSV**) und vergibst ein
Passwort. hocX fragt vor dem Export eine frische Anmeldung ab.

Die Datei liegt immer in einem **passwortgeschützten ZIP** (AES-256) – Mitgliederlisten verlassen
hocX nur verschlüsselt. Enthält der Export Kontaktdaten, ist er als vertraulich gekennzeichnet. Der
Export wird protokolliert (nur Spaltennamen und Anzahl, nie die Werte).

Ein mit «Excel» exportierter Stand lässt sich später über **Bestehende aktualisieren** wieder
einlesen; unveränderte Zeilen erscheinen dann als «unverändert».

## Löschen {#loeschen}

**Löschen** (im Aktionsmenü einer Zeile oder für mehrere markierte) entfernt die Person
**endgültig** – mit Login, Anwesenheit, Bussen und Aufgaben-Zuordnungen. hocX fragt vorher nach.
Meist ist etwas anderes gemeint:

- Person ist ausgetreten → **Austrittsdatum** setzen.
- Person soll sich nicht mehr anmelden → **Login entziehen**.
- Person macht vorübergehend nicht mit → **Inaktiv**.

Das eigene Konto und den letzten Administrator kann man nicht löschen.

## Datenauskunft {#datenauskunft}

Mit der Berechtigung «Datenexporte» erstellst du für eine Person eine Auskunft über alle in
hocX gespeicherten Daten: Aktionsmenü der Zeile → **Datenauskunft**. Die ZIP-Datei ist
passwortgeschützt, der Abruf wird protokolliert. Jede Person kann ihre eigenen Daten selbst im
Profil herunterladen.

Erwähnungen in Protokolltexten enthalten nur den Satz bzw. die Tabellenzelle mit dem Namen. Namen
anderer Personen (auch Gäste ohne Eintrag in der Personenliste), E-Mail-Adressen und
Telefonnummern sind darin geschwärzt. Lädt eine Person ihre eigenen Daten herunter, fehlen die
Titel von Protokollen und Traktanden, die sie noch nicht lesen darf; Nummer und Datum stehen da.
Den Verlauf des KI-Assistenten enthält nur die Auskunft, die eine Person selbst herunterlädt (siehe
[Assistent › Verlauf](assistent.md#verlauf)).
