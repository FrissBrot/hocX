# Einrichtung

Neue Organisationen werden beim ersten Anmelden durch einen **Einrichtungs-Assistenten** geführt.
Er zeigt Schritt für Schritt, was für den Start nötig ist – vom Logo über den
Auftragsbearbeitungsvertrag bis zur ersten Protokollvorlage – und merkt sich, was erledigt ist.
Bestehende Organisationen sehen statt des Assistenten eine **Karte** mit den offenen Punkten.

!!! info "Wer sieht was?"
    Die Schritte der Organisation sieht, wer «Einstellungen verwalten» darf (Standardrolle Admin).
    Erledigen darf einen Schritt nur, wer zusätzlich das passende Recht hat, zum Beispiel
    «Mitglieder verwalten» für den Import. Fehlt es, steht beim Schritt, welches Recht nötig ist.
    Jede Person mit Login sieht ausserdem ihre **persönlichen Schritte** (zweiter Faktor, Kalender
    aufs Handy, Benachrichtigungen). Siehe [Rollen & Berechtigungen](rollen.md).

## Der Assistent {#assistent}

Der Assistent öffnet sich nach der ersten Anmeldung einer neuen Organisation unter `/setup`.
Links stehen die Schritte nach Gruppen, rechts der aktuelle Schritt.

- **Speichern und weiter** übernimmt die Angaben und springt zum nächsten offenen Schritt.
- **Überspringen** lässt einen Schritt offen; er bleibt in der Liste und kann später erledigt
  werden. Pflichtschritte (zum Beispiel der zweite Faktor, wenn eure Organisation ihn verlangt)
  lassen sich nicht überspringen.
- **Später fortsetzen** schliesst den Assistenten. Ihr findet ihn wieder über die Karte auf der
  Startseite oder unter **Einstellungen › Einrichtung**.

Alles lässt sich per Tastatur bedienen: Tab wechselt zwischen den Feldern, Enter speichert und
geht weiter, Escape schliesst Dialoge.

### Reihenfolge und Auftragsbearbeitungsvertrag {#avv}

Bevor Personendaten in hocX kommen, nimmt die Organisation den **Auftragsbearbeitungsvertrag**
(AVV) an. Im Assistenten sind deshalb **Mitglieder importieren** und **Team einladen** gesperrt,
bis der Vertrag angenommen ist; das Annehmen verlangt eine frische Anmeldung. Bestehende
Organisationen werden nicht gesperrt, sie sehen den Vertrag als wichtigen Punkt in der Karte.

## Die Schritte {#schritte}

| Gruppe | Schritt | Was passiert |
|---|---|---|
| Organisation | Organisation | Name, Logo (mit «Logo entfernen» wieder löschbar) und **Sprache der Organisation**. Die Sprache der Organisation gilt für neue Personen, für Mails an Personen, die hocX noch nie geöffnet haben, und für Dokumente. Ein verifizierter Name ist nur lesend. Darunter die **Kontakt- und Rechnungsangaben** (Adresse in Teilen, Telefon, E-Mail, Website, Bank, IBAN, UID / Handelsregister, freier Text) für die Fusszeile von Dokumenten - alles freiwillig, später unter Einstellungen › Organisation › Profil ergänzbar ([Einstellungen](einstellungen.md#kontakt)). |
| | Erscheinungsbild | Farbe, Schrift und Aufbau für Protokolle und Dokumente, optional Logos (auch für dunkle Flächen, Signet; ohne eigenes Bild das Logo der Organisation), eigene Schrift, A4-Fusszeile (Werte aus den Kontakt- und Rechnungsangaben, je Angabe anzeigen oder übersteuern) und Briefpapier. Die Vorschau zeigt ein echtes Dokument aus dem Katalog in eurem Erscheinungsbild - so werden alle Vorlagen übernommen. |
| | Vertrag & Datenschutz | AVV ansehen und annehmen, Datenschutz-Einstellungen. |
| Personen und Zugriff | Mitglieder | Aus einer Tabelle (Excel oder CSV) importieren, ein paar von Hand erfassen oder – sobald verfügbar – aus MiData, JublaDB oder Cevi-DB übernehmen. |
| | Rollen | Standardrollen prüfen, bei Bedarf eigene Rollen. |
| | Team einladen | Logins verschicken, zweiten Faktor verlangen. |
| Sitzungen und Termine | Jahreszyklus | Wann euer Jahr beginnt (siehe unten). |
| | Protokollvorlage | Mit einer Vorlage beginnen: Leitersitzung, Vorstandssitzung, Generalversammlung oder leer. Alternativ eine bestehende Word-Vorlage importieren ([Word-Import](word-import.md)). |
| | Termine | Jahresplan aus Excel/CSV importieren, Feiertage und Schulferien holen (Kantone wählt ihr in der Quelle), eCamp verbinden; Link zu Einstellungen › Termine für die Spezialfelder. |
| | Aufgabenpakete | Vorlagen «Sommerlager», «Geschäftsjahr» und «Elternabend» übernehmen. |
| Ablage | Ablage | Tags für Dateien festlegen, Dateien aus Google Drive, OneDrive oder ZIP übernehmen. |
| | Fotos | Fotos landen automatisch beim passenden Termin (Aufnahmedatum). Teilen nur mit dem Modul «Fotos teilen». |
| Zusatzmodule | Kasse, Abgabebox, Eigene Domain, Claude-Zugriff | Nur, wenn das Modul im Abo ist. Fehlt es, steht der Schritt unter «Nicht in eurem Abo». |
| Für dich | Zweiter Faktor, Kalender aufs Handy, Profil, Benachrichtigungen | Persönliche Schritte jeder Person. |

Viele Schritte gelten automatisch als **erledigt**, sobald die Daten da sind – zum Beispiel
«Mitglieder», wenn mindestens zwei Personen erfasst sind, oder «Jahreszyklus», sobald es einen
Jahreszyklus gibt. Was ihr nicht braucht, markiert ihr als **Nicht nötig**.

### Jahreszyklus wählen {#jahreszyklus}

Der Jahreszyklus legt fest, wann euer Jahr beginnt. Er bestimmt die Protokollnummern,
Auswertungen, Abgaben und Fotoalben pro Jahr. Der **Stichtag** ist der letzte Tag eines Jahres;
das neue Jahr beginnt am Tag danach. Zur Auswahl stehen:

| Vorlage | Stichtag | Zeitraum | Name (Beispiel) |
|---|---|---|---|
| Kalenderjahr | 31.12. | 1. Januar bis 31. Dezember | 2027 |
| Scharjahr | 31.7. | 1. August bis 31. Juli, nach dem Sommerlager | Scharjahr 2026/2027 |
| Saison | 30.6. | 1. Juli bis 30. Juni (Saison August bis Juni, Juli als Sommerpause) | Saison 2026/2027 |
| GV-Jahr | frei | von GV zu GV, Stichtag frei wählbar | Geschäftsjahr 2026/2027 |

Der erste Jahreszyklus wird automatisch zum **Hauptzyklus**. Mehr dazu unter
[Jahreszyklen](zyklen.md).

## Karte auf der Startseite {#karte}

Solange Schritte offen sind, zeigt die Startseite eine Karte mit dem Fortschritt und den
nächsten Schritten. **Alle Schritte ansehen** öffnet die Übersicht, **Ausblenden** blendet die
Karte für dich aus (nach 14 Tagen erinnert hocX einmal daran).

## Einstellungen › Einrichtung {#einstellungen}

Die Übersicht zeigt alle Schritte mit Status (Offen, Erledigt, Übersprungen, Nicht nötig), wer
einen Schritt von Hand gesetzt hat und wann.

- **Jetzt erledigen** öffnet den Schritt im Assistenten.
- **Nicht nötig** blendet einen Schritt aus der Zählung aus (mit Rückfrage); **Doch erledigen**
  holt ihn zurück. Den Auftragsbearbeitungsvertrag und Pflichtschritte kann man nicht als «Nicht
  nötig» markieren.
- **Diesen Bereich ausblenden** schaltet Karte und Assistent für die ganze Organisation ab. Die
  Seite bleibt über die Suche erreichbar und lässt sich dort wieder einschalten. Neue
  Organisationen können den Assistenten erst verlassen, wenn der AVV angenommen ist.

### Team {#team}

Wer «Einstellungen verwalten» und «Zugriff verwalten» darf, sieht unter **Team**, wie weit die
Personen mit Login sind: Einladung angenommen oder ausstehend, zweiter Faktor ja/nein, Kalender
verbunden ja/nein und wie viele persönliche Schritte erledigt sind.

Mit **Erinnern** bekommen ausgewählte Personen eine Mail «Einrichtung abschliessen». Jede Person
wird höchstens **einmal pro Woche** erinnert; wer eine Einladung noch nicht angenommen hat,
bekommt stattdessen die Einladung erneut. Die Mail lässt sich unter
[Benachrichtigungen](benachrichtigungen.md) abschalten («Erinnerung an die Einrichtung»).

## Auf dem Handy {#handy}

Der Assistent funktioniert auch auf dem Handy. Schritte, die am Computer einfacher sind
(Mitglieder importieren, Team einladen, Termine, Protokollvorlage), bieten **Link an meine
E-Mail** an: hocX schickt dir einen Link, der den Schritt am Computer öffnet. Der Link enthält
keinen Zugangsschlüssel, du meldest dich wie gewohnt an. Die Übersicht findest du unter
**Mehr › Einrichtung**.
