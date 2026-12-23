# Erste Schritte

## Anmelden

Jede Organisation (Mandant) hat einen eigenen Zugang. Die Anmeldung erfolgt unter `/login`
mit E-Mail-Adresse und Passwort. Jedes Konto gehört genau einer Organisation, einen
Mandantenwechsel gibt es nicht.

Meist bekommst du deinen Login per **Einladung**: ein Link in einer E-Mail, über den du dein
Passwort selbst festlegst. Wer eine Administrationsberechtigung hat, richtet beim ersten Anmelden
einen **zweiten Faktor** (Authenticator-App oder Passkey) ein. Details: [Konto & Anmeldung](konto.md).

Personen ohne Login (zum Beispiel Mitglieder, die nur in Anwesenheitslisten erscheinen) pflegst
du unter **Mitglieder**, siehe [Mitglieder & Logins](mitglieder.md).

## Typischer Ablauf

1. **Vorlage prüfen/anlegen** – unter *Vorlagen* wird der Aufbau einer wiederkehrenden
   Sitzungsart (z. B. "Vorstandssitzung") definiert: Elemente (Traktanden) und darin
   verschachtelte Blöcke (Text, Tabelle, Matrix, Terminliste, Bilder, Todos …).
2. **Jahreszyklus festlegen** – der [Jahreszyklus](zyklen.md) teilt die Zeit in Jahre (z. B. Scharjahr, Stichtag 31. Juli) und liefert u. a.
   Platzhalter wie das Startjahr für Titel/Elemente.
3. **Protokoll erstellen** – aus einer Vorlage plus Zyklus entsteht ein neues, zunächst
   im Status **In Vorbereitung** befindliches Protokoll.
4. **Protokoll füllen** – in der **Vorbereitung** werden Struktur-/Auswahldaten über kleine
   Icons und Popups gepflegt (Termine zuordnen, Listenzeilen wählen, Teilnehmer
   auswählen). Mit **Vorbereitung abschliessen** beginnt die **Sitzung** (mitschreiben:
   Anwesenheit, Notizen, Todos, Anliegen). Mit **Sitzung abschliessen** folgt die
   **Nachbearbeitung**: Nach dem Hock Texte ergänzen und bereinigen. Die vier Status
   (In Vorbereitung, Sitzung, Nachbearbeitung, Abgeschlossen) erklärt [Protokolle](protokolle.md#status).
5. **Protokoll abschliessen** – ein abgeschlossenes Protokoll ist unveränderlich (Snapshot) und
   kann als PDF exportiert werden.

## Navigation einklappen {#navigation}

Die Navigation links lässt sich überall auf eine schmale **Symbolschiene** (Symbole mit Tooltip)
einklappen und wieder ausklappen («Navigation einklappen» / «Navigation ausklappen»). hocX merkt sich
den Zustand pro Gerät im Browser. Unter 1280 Pixel Breite ist die Schiene automatisch eingeklappt;
der Menü-Knopf klappt die Navigation dann als Überlagerung über dem Inhalt aus (Esc oder ein Klick
daneben schliesst sie). Gruppen öffnen in der Schiene als Menü mit ihren Einträgen. Alles ist per
Tastatur bedienbar. Im Schreibmodus der Protokolle und im Document Studio verhält sich die
Navigation wie dort beschrieben (im Studio ist sie immer eine Symbolschiene).

## Suchen (Ctrl+K / ⌘K)

Mit **Ctrl+K** (Mac: **⌘K**) oder der Lupe in der Kopfleiste öffnet sich die Suche, man kann
sofort lostippen. Sie findet:

- Menüs und Reiter, z. B. «Bussen» oder «Datenschutz»,
- einzelne Einstellungen, also Abschnitte, Felder und Schalter, z. B. «IBAN», «UID / Handelsregister»,
  «Sprache», «Zweiter Faktor», «Passkey hinzufügen», «Verlauf» (KI-Assistent), «Präfix der Rechnungsnummer»,
  «Zahlungsfrist (Tage)», «Mehrwertsteuer» oder «Erinnerungen automatisch senden». Die zweite Zeile zeigt, wo
  die Einstellung liegt («Seite › Abschnitt»). Enter oder ein Klick öffnet die Seite, wählt den Reiter bzw.
  öffnet den Dialog («Rechnungs-Einstellungen», «Bankabgleich und Erinnerungen»), springt zum Feld, hebt es
  kurz hervor und setzt den Fokus hinein: man kann sofort tippen. Gesucht wird auch mit Begriffen in anderen
  Sprachen und mit Stichwörtern wie «Mahnung» oder «MWST»,
- Rollen, auch die Standardrollen über ihren Namen,
- Elemente der Bibliothek und ihre Blöcke. Ein Klick öffnet sie im Editor,
- Personen und Dateien,
- Wörter im Inhalt von Dateien (Gruppe **Im Dateiinhalt**, mit kurzem Auszug): der Text von PDFs,
  Office- und Textdateien sowie der erkannte Text in gescannten PDFs und in Bildern aus Dateien und
  Abgaben. Es genügt der Wortanfang ab drei Buchstaben («rech» findet «Rechnung»); bei mehreren Wörtern müssen alle
  vorkommen. Fotos der Galerie werden nicht nach Text durchsucht.

Es erscheint nur, was man mit den eigenen Rechten auch öffnen darf. Auf Seiten mit einer Liste
sucht **Ctrl+F** (⌘F) direkt in dieser Liste.

## Wichtig: Snapshot-Prinzip

Ein Protokoll ist eine **eigenständige Kopie** der Vorlage zum Zeitpunkt seiner
Erstellung. Ändert man später die Vorlage, wirkt sich das **nicht** auf bereits
erstellte Protokolle aus – so bleibt die Historie konsistent, auch wenn sich der Ablauf
künftiger Sitzungen ändert.
