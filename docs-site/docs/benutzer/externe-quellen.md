# Externe Quellen und Aktivitäten (eCamp)

hocX kann das Programm eines **eCamp-Lagers** holen und daraus **Aktivitäten** machen: Zeiträume mit
Titel, zum Beispiel «2.a Geländespiel, 12.07. 14:00–16:30». Fotos werden über ihre Aufnahmezeit
automatisch der passenden Aktivität zugeordnet. Aktivitäten sind keine Termine: sie erscheinen
nicht in der Terminliste, in Protokollen oder Pendenzen.

Feiertage und Schulferien (OpenHolidays) kommen dagegen als **Termine**: siehe
[Feiertage und Schulferien](feiertage.md).

## Lager verbinden {#verbinden}

**Einstellungen › Externe Quellen › Quelle verbinden** (Recht «Externe Quellen verwalten»,
standardmässig nur Vereins-Admins). Der Dialog führt in Schritten durch das Verbinden:

1. **Weg:** «Mit eCamp-Anmeldung» (empfohlen) oder «Programmdatei hochladen» (ohne Passwort, siehe unten).
2. **Anmeldung:** E-Mail und Passwort deines eCamp-Kontos eingeben, dann «Meine Lager anzeigen».
3. **Lager:** Lager auswählen oder unter «Anderes Lager» die Adresse einfügen (Lager in eCamp öffnen,
   Adresse aus dem Browser kopieren). Den Namen in hocX kannst du anpassen.
4. **Abgleich:** Wählen, was mit dem Passwort geschieht:

| | Nur einmalig verwenden | Passwort in hocX merken |
|---|---|---|
| Passwort | wird nach dem Abruf sofort verworfen | verschlüsselt gespeichert, nie angezeigt |
| Abgleich | per Klick, jedes Mal neu anmelden | automatisch (stündlich bis täglich) |
| Zustimmung | nicht nötig | ausdrücklich nötig |

Das gespeicherte Passwort gilt für dein **ganzes** eCamp-Konto. hocX löscht es sofort, wenn du auf
«nur einmalig» wechselst, die Verbindung trennst, eCamp die Anmeldung ablehnt oder dein hocX-Konto
gelöscht wird bzw. das Recht verliert.

### Anmeldung über MiData, Google, cevi.db oder jubla.db {#ohne-passwort}

Solche eCamp-Konten haben kein Passwort. Zwei Wege:

- In eCamp über «Passwort vergessen» ein Passwort setzen und wie oben verbinden.
- **Programmdatei hochladen:** Im Browser bei eCamp anmelden, die Adresse
  `https://app.ecamp3.ch/api/camps/<Lager-ID>/activities.jsonhal` öffnen (die Lager-ID sind die
  12 Zeichen nach `/camps/` in der Lager-Adresse), die Seite als Datei speichern und in hocX unter
  «Programmdatei hochladen» auswählen. Optional dazu `…/api/camps/<Lager-ID>.jsonhal` (liefert den
  Lagernamen und die Perioden). Für einen neuen Stand lädst du die Datei erneut hoch.
  Die Anleitung steht auch im Dialog: Fügst du dort die Adresse des Lagers ein, erstellt hocX beide
  Links fertig zum Öffnen oder Kopieren.

Unter jeder Verbindung stehen ihre Lager mit einem Schalter «Im Abgleich»: ein ausgeschaltetes Lager
überspringt hocX beim Abgleich, seine Aktivitäten bleiben.

## Abgleich {#abgleich}

- Geänderte Aktivitäten werden aktualisiert, die Fotos neu zugeordnet.
- Eine in eCamp gelöschte Aktivität verschwindet in hocX erst, wenn sie in **zwei** vollständigen
  Abgleichen in Folge fehlt. Ein fehlgeschlagener Abruf löscht nie etwas.
- **Pausiert:** Lehnt eCamp die Anmeldung ab (z. B. Passwort geändert), pausiert hocX die Verbindung,
  löscht das gespeicherte Passwort und benachrichtigt dich. hocX versucht es nicht weiter. Unter
  «Einstellungen» der Verbindung das Passwort neu eingeben.
- Ist eCamp nicht erreichbar, versucht hocX es mit wachsendem Abstand erneut und pausiert nach
  mehreren Fehlschlägen (das Passwort bleibt dann gespeichert).

## Trennen {#trennen}

«Trennen» löscht Passwort und Sitzung sofort. Du wählst, ob die Aktivitäten als eigene Aktivitäten
bleiben (Fotos bleiben zugeordnet) oder mit ihren Zuordnungen gelöscht werden. Fotos werden nie gelöscht.

## Aktivitäten {#aktivitaeten}

**Fotos › Aktivitäten** zeigt alle Aktivitäten mit Zeit, Ort, Quelle und Anzahl Fotos.

- **Neue Aktivität / CSV-Import** (Recht «Aktivitäten verwalten»): eigene Aktivitäten ohne eCamp. CSV mit den
  Spalten Titel, Start, Ende, Ort; nur ein Datum ergibt einen ganztägigen Zeitraum. Vor dem Einlesen
  siehst du eine Vorschau mit den fehlerhaften Zeilen.
- Aktivitäten aus eCamp werden in eCamp geändert und sind in hocX nur lesbar.
- Ein Klick auf die Fotozahl zeigt die Fotos der Aktivität.
- Auf dem Handy öffnest du die Aktivitäten über das Kalender-Symbol oben rechts in den Fotos.

### Suche {#suche}

Die Fotosuche findet Fotos auch über den Titel ihrer Aktivität: «Geländespiel» zeigt alle Fotos,
die während des Geländespiels aufgenommen wurden. Tippfehler und Wortteile werden wie bei Tags und
Alben toleriert. Entfernst du eine Zuordnung oder löschst die Aktivität, verschwindet das Foto aus
diesen Treffern.

### Recht «Aktivitäten verwalten» {#recht}

Anlegen, Ändern, CSV-Import und das Bestätigen oder Entfernen von Zuordnungen brauchen das Recht
**Aktivitäten verwalten**. Admins und die Standardrolle «Schreiber» haben es; beim Update bekommt
es jede Rolle, die schon «Fotos verwalten» hatte. Unter Zugriff › Rollen lässt es
sich einzeln vergeben oder entziehen. Ansehen kann die Aktivitäten, wer Fotos ansehen darf.

### Zuordnung der Fotos {#zuordnung}

- Es zählt die Aufnahmezeit (eine Korrektur geht vor dem Wert der Kamera), nie das Upload-Datum.
  Fotos ohne Uhrzeit werden nur ganztägigen Zeiträumen (Lager, Lagertag) zugeordnet.
- Überschneiden sich Aktivitäten, gehört ein Foto zu allen passenden.
- Korrigierst du die Aufnahmezeit, wird die Zuordnung neu berechnet.
- In der Foto-Ansicht steht der Abschnitt «Aktivitäten». Mit «Aktivitäten verwalten» kannst du eine
  Zuordnung **bestätigen** (bleibt dann fest) oder **entfernen** (kommt nicht automatisch wieder).
- Zeiten sind Ortszeit, so wie die Kamera sie aufzeichnet. Geht die Kamerauhr falsch, zuerst die
  Aufnahmezeit korrigieren (siehe [Upload-Verlauf](upload-verlauf.md)).
