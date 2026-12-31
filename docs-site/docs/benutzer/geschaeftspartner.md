# Geschäftspartner

Unter **Geschäftspartner** (in der Navigation neben **Mitglieder**) führt die Organisation Firmen und
Personen ausserhalb der Mitgliederliste, mit denen sie Geld oder Aufträge teilt: Eltern als Zahler,
Kunden und Lieferanten. Ein Geschäftspartner ist **ein** Eintrag mit Rollen und gilt für die ganze
Organisation, nicht je Finanzbuch. Mitglieder erhalten keinen eigenen Partner-Eintrag, solange sie
nicht selbst für andere zahlen oder liefern.

## Wer was darf {#rechte}

- Ansehen: Recht **Geschäftspartner ansehen** (Standard für Kassier und Präsident).
- Anlegen, ändern, archivieren: Recht **Geschäftspartner verwalten** (Standard für Kassier).
- **Adressen, E-Mail und IBAN von Privatpersonen** (Eltern, Einzelkunden) sehen nur Personen mit dem
  Recht **Kontaktdaten ansehen** und einer Anmeldung mit zweitem Faktor. Ohne das Recht steht an ihrer
  Stelle **Adresse vorhanden ✓** mit Schloss. Firmenadressen sind ohne Zusatz sichtbar. Das Ansehen
  einer Privatadresse wird protokolliert (nur dass, nicht was).
- Rechnungen, Guthaben und Mahnsperre erscheinen nur mit dem Recht **Finanzen ansehen** bzw.
  **Finanzen verwalten**.

Die Seite erscheint nur, wenn die Funktion Geschäftspartner im Abo enthalten ist.

## Liste {#liste}

Oben filtern die Reiter **Alle**, **Debitoren**, **Kreditoren**, **Kunden** und **Lieferanten** nach Rolle;
jeder Reiter zeigt die Anzahl. Dazu lassen sich **Art** (Firma oder Person) und **Herkunft** wählen, mit
**Archivierte zeigen** auch archivierte Partner einblenden und über die Suche Name, Nummer oder den Ort
einer Firma finden. Die Tabelle zeigt Nummer (z. B. «P-0042»), Name mit Art darunter, Rollen, Ort,
Herkunft und Status; mit Finanzrecht auch die Anzahl **Offene Rechnungen**. Bei Privatpersonen steht
statt des Orts **geschützt** mit Schloss. Ist ein Partner selbst Mitglied, trägt er den Zusatz
**Mitglied** mit Link zur Person. Archivierte Partner erscheinen gedämpft mit dem Badge **Archiviert**.
Passt nichts zur Auswahl, setzt **Filter zurücksetzen** alle Filter zurück. Am Smartphone erscheint die
Liste als Karten, **Neuer Geschäftspartner** steht fest unten.

Gibt es Empfänger, die bisher von Hand in Rechnungen eingetippt wurden, weist ein Hinweis darauf hin;
**Ansehen** öffnet [Aus bisherigen Rechnungen übernehmen](#aus-rechnungen), **Nicht mehr zeigen** blendet
ihn auf diesem Gerät aus.

## Geschäftspartner anlegen und bearbeiten {#anlegen}

1. **Neuer Geschäftspartner** wählen.
2. Oben **Firma**, **Person** oder **Ist bereits Mitglied** wählen. Bei einem Mitglied kommen Name und
   Adresse aus der Person und werden dort gepflegt.
3. Name bzw. Vorname und Nachname, Adresse (Zusatz, Strasse, Nr., PLZ, Ort, Land – Standard «CH»),
   E-Mail und Sprache erfassen.
4. Unter **Rollen** ankreuzen, was der Partner ist: **Debitor** (erhält Rechnungen, z. B. als Zahler für
   Mitglieder), **Kreditor** und **Lieferant** (stellen der Organisation Rechnungen; dann erscheint das
   Feld **IBAN**), **Kunde** (am Projekt wählbar).
5. **Speichern** wählen.

Gibt es schon einen Partner mit gleichem Namen (und gleicher PLZ), erscheint **Ähnlicher Partner
vorhanden** mit **Öffnen** und **Trotzdem anlegen**. Der Hinweis sperrt nicht. Die E-Mail allein zählt
nie als Dublette. Ohne das Recht **Kontaktdaten ansehen** sind die Adressfelder einer Person gesperrt
(**Adressfelder gesperrt**).

Ausgestellte Rechnungen behalten die Adresse vom Ausstelltag; eine spätere Änderung am Partner ändert
sie nicht.

## Detailseite {#detail}

Ein Klick auf den Namen öffnet die Detailseite. Unter dem Kopf mit Nummer, Rollen und Status stehen die
Reiter **Übersicht**, **Ansprechpersonen** (nur Firmen), **Projekte**, **Rechnungen** und **Verlauf**,
je nach Recht und gebuchten Funktionen. Die Übersicht zeigt oben die Kennzahlen **Aktive Projekte** und
**Offen**, darunter die Karten:

- **Adresse und Kontakt** – bei Privatpersonen geschützt (siehe [Wer was darf](#rechte)). Fehlt nur der
  zweite Faktor, bestätigt **Mit zweitem Faktor bestätigen** die Anmeldung.
- **Rollen** – Schalter je Rolle mit einer Zeile, was sie bewirkt.
- **Zahlt für** (nur Rolle Debitor, mit Finanzrecht) – für welche Mitglieder der Partner die
  Beitragsrechnungen erhält (siehe [Zahler](#zahler)).
- **Rechnungen** – die neusten Rechnungen an den Partner über alle Bücher mit Fälligkeit und Status
  (überfällige hervorgehoben); **Alle … anzeigen** wechselt in den Reiter **Rechnungen**. Ein Klick
  öffnet die Rechnung in der Kasse.
- **Guthaben** – offene Guthaben aus Überzahlungen; verrechnen oder zurückzahlen in der Kasse unter
  **Rechnungen › Guthaben**.
- **Mahnsperre** – siehe [Mahnsperre](#mahnsperre).
- **Lieferantenrechnungen** und **Projekte** des Partners, soweit die Funktionen gebucht sind.
- **Hauptkontakt** (Firmen) mit direktem Anrufen und E-Mail, und **Zuletzt** mit den neusten Einträgen
  aus dem Verlauf.

Archivierte Partner zeigen **Wiederherstellen** im Kopf.

Über **Weitere Aktionen** lassen sich Partner **archivieren** und **wiederherstellen**, eine
**Auskunft exportieren** (passwortgeschütztes ZIP) und Personendaten **anonymisieren**. Ein Partner ohne
Rechnungen, Projekte und Zuordnungen lässt sich auch **löschen**.

## Archivieren {#archivieren}

Ein archivierter Partner ist nicht mehr wählbar; alte Rechnungen und der Verlauf bleiben erhalten.
Zahlt ein Partner bestätigt für Mitglieder, verlangt hocX zuerst das Beenden dieser Zuordnung.
**Wiederherstellen** macht ihn wieder wählbar.

## Zahler: wer zahlt für ein Mitglied {#zahler}

Ein Mitglied zahlt seine Beiträge selbst, solange kein Zahler festgelegt ist. Auf der Personenseite
zeigt die Karte **Beiträge und Rechnungen** mit **Rechnungen gehen an:**, wer die Rechnungen erhält;
**Zahler ändern** wählt einen Geschäftspartner mit der Rolle Debitor und das Datum **Gültig ab** und
speichert mit **Zahler speichern**. Hat das Mitglied einen Zahler, beendet **… zahlt wieder selbst** im
selben Dialog die Zuordnung. Auf der Partner-Detailseite fügt
**Mitglied hinzufügen** in der Karte **Zahlt für** ein Mitglied hinzu. Die Zuordnung gilt für künftige
Rechnungen; ausgestellte Rechnungen bleiben unverändert.

Die Ansicht **Zahler** (oben auf der Seite Geschäftspartner, mit Finanzrecht) listet **Vorschläge**,
**Bestätigt** und **Alle offenen**. Vorschläge wirken erst, wenn die Kasse sie **bestätigt**; mehrere
lassen sich ankreuzen und gemeinsam bestätigen oder ablehnen. Abgelehnte Vorschläge kommen für dieselbe
Paarung nicht wieder. **Beenden** lässt das Mitglied ab heute wieder selbst zahlen.

Ein Mitglied, für das jemand zahlt, sieht unter **Meine Rechnungen** im Abschnitt **Wird für dich
bezahlt** nur, ob die Rechnung offen oder bezahlt ist – ohne Betrag, PDF und Namen des Zahlers.

## Mahnsperre {#mahnsperre}

Mit **Mahnsperre setzen** auf der Detailseite erhält dieser Zahler keine Erinnerungen und Mahnungen
mehr, für alle seine Rechnungen – etwa bei einer vereinbarten Ratenzahlung. Ein **Grund** ist Pflicht;
**Bis und mit** begrenzt die Sperre, leer bleibt sie unbefristet. **Mahnsperre aufheben** beendet sie.
Dafür braucht es **Finanzen verwalten** und **Geschäftspartner verwalten**. Eine Sperre für eine
einzelne Rechnung wird in der Rechnung selbst gesetzt.

## Kundenakte: Ansprechpersonen und Verlauf {#kundenakte}

Bei Firmen zeigt die Detailseite zusätzlich den Reiter **Ansprechpersonen**. **Ansprechperson hinzufügen**
erfasst Vorname, Nachname, **Funktion**, E-Mail, **Telefon** und eine Notiz; mit **Hauptkontakt** wird eine
Person hervorgehoben (höchstens eine je Firma). Ansprechpersonen sind Dritte ohne Konto. Über das
Dreipunkt-Menü lassen sie sich bearbeiten, archivieren und – bei einem Löschbegehren – **anonymisieren**.
Am Smartphone stehen **Anrufen** und **E-Mail** direkt an jeder Ansprechperson.
Fragt eine Ansprechperson, was über sie gespeichert ist, erstellt **Auskunft exportieren** im selben Menü ein
passwortgeschütztes ZIP nur mit ihren Angaben samt ihrer Notiz und dem Namen der Firma (gleiche Rechte wie
die Auskunft über einen Partner). Die Auskunft über die Firma enthält alle Ansprechpersonen mit Name,
Funktion und Kontaktdaten, aber ohne deren persönliche Notiz, dazu die Notizen aus dem Verlauf.
Archivierte Ansprechpersonen werden zwei Jahre nach der Archivierung automatisch anonymisiert; die Firma
bleibt bestehen.

Der Reiter **Verlauf** zeigt Notizen und, mit Finanzrecht, ausgestellte Rechnungen in zeitlicher Reihenfolge;
die Ansicht lässt sich auf **Notizen** oder **Ereignisse** einschränken. **Notiz hinzufügen** hält fest, was
besprochen wurde; eigene Notizen lassen sich wieder löschen. Notizen sind nur intern sichtbar und gehen nie
an den KI-Assistenten. Ansprechpersonen und Notizen reisen im vollständigen
Organisations-Export und beim Klonen mit; wird ein Partner anonymisiert, werden seine Ansprechpersonen anonymisiert
und seine Notizen gelöscht.

## Aus bisherigen Rechnungen übernehmen {#aus-rechnungen}

Wurden Empfänger bisher von Hand in Rechnungen eingetippt, schlägt **Aus bisherigen Rechnungen übernehmen**
sie als Geschäftspartner vor – gruppiert nach Name und PLZ, mit Anzahl Rechnungen und letztem Datum.
Ähnliche Schreibweisen sind zusammengefasst. Gewählt ist nur, was keinem bestehenden Partner ähnelt;
**Firma** oder **Person** lässt sich je Zeile wählen. **Nicht mehr vorschlagen** im Zeilenmenü blendet einen
Eintrag dauerhaft aus. **Später** schliesst den Dialog ohne Änderung. Alte Rechnungen bleiben unverändert und werden nicht verknüpft. Adressen sieht und
übernimmt nur, wer das Recht **Kontaktdaten ansehen** und den zweiten Faktor hat.

## Kunden aus CSV importieren {#import}

**CSV-Import** liest eine CSV-Datei (Semikolon oder Komma, erste Zeile mit Spaltennamen). hocX ordnet die
Spalten Name, Strasse, Nr., PLZ, Ort, Land und E-Mail vor; die Zuordnung lässt sich ändern. Die **Vorschau**
zeigt je Zeile, ob ein ähnlicher Partner besteht – solche Zeilen sind nicht angehakt. Importiert werden
Firmen mit der gewählten Rolle.
