# Dateien und Dokumente

Im Bereich **Dateien** stehen alle Dokumente deiner Organisation: direkt hochgeladene Dateien,
Einreichungen aus der Abgabebox, Word-/PDF-Importe und die exportierten Protokolle.

## Dokument hochladen {#hochladen}

Im Bereich **Dateien** öffnest du den Dialog **Dateien hochladen**: Dateien auf die Fläche ziehen («Dateien hierher ziehen») oder **Dateien auswählen**. In der Warteschlange siehst du die gewählten Dateien («Bereit zum Hochladen»), darunter lassen sich **Tags für alle Dateien** hinzufügen. **Hochladen** überträgt sie; jede Datei wird dabei auf Viren geprüft. Bilder lädst du stattdessen über die Fotos-Seite hoch.

## Ein Eintrag pro Dokument

Jedes Dokument erscheint genau einmal. hocX erstellt dafür automatisch eine **PDF-Ansicht**,
auch wenn die Datei als Word-, OpenDocument-, RTF- oder Textdatei hochgeladen wurde. Ein Klick
auf **PDF öffnen** zeigt diese Ansicht.

Direkt nach dem Hochladen steht neben dem Namen kurz **In Verarbeitung** – die PDF-Ansicht und
der Text werden im Hintergrund erstellt, meist innerhalb weniger Sekunden bis Minuten. Die
Originaldatei ist in dieser Zeit schon verfügbar.

Das gilt für alle Dokumente der Seite, egal woher sie kommen: direkt hochgeladene Dateien, Dateien
aus Abgaben und Anhänge von Protokollen (z. B. das Word-Original eines früher importierten
Protokolls). Ältere Dokumente ohne PDF-Ansicht holt hocX nach einem Update selbständig nach, nach
und nach im Hintergrund, die neuesten zuerst. Bis es so weit ist, steht beim Dokument **PDF-Ansicht
wird erstellt**. Die PDF-Ansicht und der Text haben immer dieselbe Stufe und dieselben Leserechte
wie das Original – bei einem Protokollanhang also die des Protokolls.

## Dokumentdetails

Ein Klick auf die Zeile öffnet die Details mit:

- im **Kopf** Dateiname (mit Schreibrecht ein Klick zum Umbenennen), Herkunft, Status und die
  **Stufe** mit dem Knopf **Stufe ändern**, darunter «hochgeladen von» und die Version,
- der **Vorschau** der ersten Seite – ein Klick darauf öffnet das ganze PDF – und dem Umschalter
  **PDF-Ansicht** / **Erkannter Text**: der reine Text des Dokuments mit Quelle («Text aus der
  Datei» oder «Texterkennung (OCR)») und Seitenzahl, zum Kopieren über **Text kopieren**,
- den Reitern **Details & Tags** (Tags, Keywords, Status von Virenprüfung, PDF-Ansicht und Text,
  Details mit MIME-Typ hinter dem **?**, **Verknüpfungen** zu Protokoll, Abgabe, Termin und Projekt)
  und **Verlauf** mit allen Versionen,
- im Fuss **In den Papierkorb** (mit Rückfrage), **Link teilen**, **Herunterladen** und als
  Hauptknopf **Öffnen** (das PDF bzw. das Bild in einem neuen Tab). Gibt es neben dem PDF ein anderes
  Original (z. B. ein Word-Dokument), klappt **Herunterladen** eine Auswahl auf: **PDF** oder
  **Original** – die Datei, so wie sie hochgeladen wurde (sie bleibt immer unverändert erhalten).
  Reine PDFs und Bilder laden direkt. Wird das PDF noch erstellt, steht dort **PDF wird erstellt …**
  und das Original lässt sich schon herunterladen; liess sich kein PDF erstellen, ist **Original
  herunterladen** der Hauptknopf. Dateien ohne Vorschau (z. B. ZIP) zeigen **Keine Vorschau für
  diesen Dateityp** und laden mit **Herunterladen**. Vertrauliche Dateien lassen sich nicht über
  Links teilen: **Link teilen** ist dann gesperrt; Öffnen und Herunterladen gehen über den
  geschützten Weg (Schloss).

Solange die **Virenprüfung läuft**, wartet die Vorschau und Herunterladen ist gesperrt. Hat sie eine
Bedrohung gefunden, ist die Datei für alle gesperrt (**Datei gesperrt**).

Ohne Schreibrecht steht oben der Hinweis «Nur Lesen»: ansehen und herunterladen geht, ändern nicht.
Auf dem Smartphone öffnen die Details als Vollbild; **Öffnen** und **Herunterladen** stehen
nebeneinander, **Link teilen** und **In den Papierkorb** liegen im Menü **…**.

Konnte ein Dokument nicht verarbeitet werden, zeigt der Status **Verarbeitung fehlgeschlagen**.
Mit **Erneut verarbeiten** (Schreibrechte nötig) startet hocX einen neuen Versuch.

## Suchen und Keywords {#suche}

Die Suche der Ablage arbeitet wie die [Fotosuche](fotos.md#suche): tolerant gegenüber Tippfehlern
und Umlauten, mit Synonymen, beste Treffer zuerst (solange du keine andere Sortierung wählst).
In den Dokumentdetails setzt du unter **Keywords** zusätzliche Suchbegriffe, die nirgends angezeigt
werden. Für mehrere Dateien: Kästchen in der Liste oder auf den Kacheln anwählen ›
**Keywords bearbeiten**. Keywords ändern braucht bei Dateien die Berechtigung «Dateien & Fotos verwalten», bei Fotos «Fotos verwalten».

## Texterkennung und Suche im Inhalt {#texterkennung}

hocX liest den Text jeder hochgeladenen Datei aus, damit du in der Suche ([Ctrl+K / ⌘K](erste-schritte.md))
auch nach Wörtern im Inhalt suchen kannst (Gruppe **Im Dateiinhalt**: Auszug mit markiertem Suchwort,
daneben Ort, Datum, Stufe und – bei Text aus Bildern und Scans – «aus Texterkennung»):

- PDF-, Office- und Textdateien direkt,
- gescannte PDFs und **Bilder** (JPG, PNG, WebP, HEIC) aus Dateien und Abgaben per Texterkennung
  – lokal auf dem Server von hocX, ohne externen Dienst. Fotos der Galerie (Termine, Lager) werden
  nicht ausgelesen.

Die Erkennung läuft im Hintergrund nach dem Hochladen; der Upload wartet nicht darauf. Bereits
vorhandene Dateien liest hocX nach dem Update nach und nach aus, neue Uploads haben dabei Vorrang.
Sehr grosse Bilder und Scans mit sehr vielen Seiten werden übersprungen.
Wie weit hocX ist, zeigt **Abo & Nutzung › Speicher** in der Karte **Texterkennung**: «Dateien: x von y
gelesen» und die Anzahl **Durchsuchbar**, **Kein Text** und **Nicht lesbar** (für Personen mit dem Recht
«Einstellungen verwalten»).

In der Dateiliste zeigt die Spalte **Text** (auf dem Smartphone eine Zeile in der Karte) den Stand:
**durchsuchbar**, **wird gelesen**, **wartet**, **kein Text gefunden**, **nicht lesbar** (mit dem
Grund darunter, z. B. «zu viele Seiten») oder **nicht vorgesehen**. In den Details zeigt der Reiter
**Erkannter Text** während der Erkennung «Text wird erkannt …»; mit Schreibrecht liest **Nochmals
lesen** die Datei erneut.

**Zuschnitt-Vorschlag:** Bei fotografierten Belegen und Seiten erkennt hocX den Rand, entzerrt das
Bild und schneidet es für die Texterkennung zu. Das Original bleibt immer unverändert. In der
Foto-Ansicht des Bildes steht dazu der Abschnitt **Zuschnitt-Vorschlag** mit einer Vorschau.
**Zuschnitt prüfen** zeigt Original und zugeschnittene Fassung nebeneinander: **Annehmen** bestätigt
den Vorschlag, **Verwerfen** lässt den Text aus dem ganzen Bild neu lesen, **Nachjustieren** legt vier
Griffe auf die Ecken (ziehen oder mit den Pfeiltasten schieben, mit Umschalt in grossen Schritten) und
**Übernehmen** liest den Text aus dem neuen Ausschnitt. Waren die Ränder schwer zu erkennen, sagt der
Dialog das. Später nimmt **Zuschnitt rückgängig** einen angenommenen Zuschnitt zurück. Alles braucht die
Berechtigung «Dateien & Fotos verwalten» oder «Fotos verwalten». Erkannter Text kann
Lesefehler enthalten. In der Suche erscheinen nur Dateien, die du mit deinen Rechten auch öffnen
darfst.

## Protokollexporte und Versionen

Exportierst du ein Protokoll mehrmals, entsteht kein neuer Eintrag, sondern eine neue
**Version** desselben Dokuments – sofern sich der Inhalt geändert hat. Im Dateien-Tab steht
immer die aktuelle Version; ältere öffnest du in den Details unter **Versionen**. Mit dem
Filter **Protokollexporte** siehst du nur diese Dokumente.

## Upload-Verlauf {#upload-verlauf}

**Ablage › Uploads** zeigt jeden Upload mit dem Ergebnis je Datei (hochgeladen, Duplikat,
abgelehnt mit Grund). Details: [Upload-Verlauf](upload-verlauf.md).

## Papierkorb {#papierkorb}

Wer Dateien bzw. Fotos verwalten darf, kann direkt hochgeladene Dateien über das Menü **···**
einer Datei (bzw. in der Foto-Ansicht und der Mehrfachauswahl) **in den Papierkorb** legen. Eine
Datei im Papierkorb ist nirgends mehr zu sehen: nicht in Listen, Galerie, Suche, Alben,
Pendenzen und Exporten, und ein Freigabelink liefert sie nicht mehr aus.

Der **Papierkorb** (Knopf auf der Dateien- und der Fotos-Seite) zeigt, wer was wann gelöscht hat
und wie viele Tage bis zum endgültigen Löschen bleiben:

- **Wiederherstellen** bringt die Datei mit allem zurück: Alben, Tags, Termin- oder Abgabe-Bezug,
  Pendenz-Verknüpfungen und Freigabelinks.
- **Endgültig löschen** bzw. **Papierkorb leeren** entfernt sofort und unwiderruflich.
- Nach **30 Tagen** löscht hocX automatisch endgültig.

Bis dahin belegen Dateien im Papierkorb weiter Speicher und **zählen zum Speicherkontingent**
(Kategorie «Papierkorb» unter Abo & Speicher). Lädst du eine Datei aus dem Papierkorb erneut
hoch, wird sie normal gespeichert.

Löschungen nach Datenschutzrecht, das Löschen einer ganzen Organisation, Aufbewahrungsfristen und
das Löschen von Protokollen oder Abgaben samt Dateien gehen nicht über den Papierkorb: sie
löschen sofort und schliessen Dateien im Papierkorb mit ein.

## Stufe von Dateien {#stufe}

Jede Datei hat eine Stufe: **Intern** (Standard) oder **Vertraulich**. Abweichend vom Standard
steht die Stufe neben dem Dateinamen; in der Dokumentdetailansicht steht sie immer im Kopf.

- **Vertraulich** sehen nur Personen, deren Rolle «Vertraulich» sieht und die mit dem zweiten
  Faktor angemeldet sind – in der Liste, in der Vorschau, beim Herunterladen und in der Suche.
- **Ändern:** in der Dokumentdetailansicht neben der Stufe **Stufe ändern** wählen oder Dateien
  auswählen und **Stufe ändern** wählen. Hochstufen darf, wer die Ablage verwalten darf. Senken
  braucht eine Begründung und die Bestätigung mit dem zweiten Faktor; die Änderung wird protokolliert.

### Der Dialog «Stufe ändern» {#stufe-aendern}

Dateien, Fotos, Alben, Abgaben, Belege, Protokolle, Termine und Listen nutzen denselben Dialog: zwei
Karten **Intern** und **Vertraulich** mit den Folgen der Stufe (wer es sieht, ob Links, Abgabe-Links
und Partner-Organisationen es zeigen, ob Claude und der Assistent es lesen), die aktuelle Stufe trägt
«aktuell». Wählst du eine tiefere Stufe, erscheint das Pflichtfeld **Begründung** und der Hinweis
**Bestätigung mit dem zweiten Faktor**; **Stufe speichern** wird erst mit Begründung aktiv. Darfst du
nicht senken, ist die Karte gesperrt und nennt den Grund. Verhindern Verbindungen das Speichern (z. B.
eine Liste, die noch als Quelle einer Abgabe dient), zeigt der Dialog **Speichern nicht möglich** mit
den betroffenen Stellen und bleibt offen.
- Alle Fassungen eines Dokuments (Original, PDF-Ansicht, Vorschaubild) haben dieselbe Stufe.
- Protokollexporte und Dateien eines Protokolls haben die Stufe des Protokolls bzw. ihres Inhalts
  und lassen sich hier nicht ändern.
- Eingereichte Dateien einer Abgabe haben mindestens die Stufe der Abgabe (siehe
  [Abgabebox](abgabebox.md#stufe)).

## Gut zu wissen

- Bilder gehören in den Bereich **Fotos** (siehe [Fotos und Alben](fotos.md)); ZIP-Archive bleiben normale Dateien ohne
  PDF-Ansicht.
- Bei Tabellen und Präsentationen gibt es eine PDF-Ansicht, aber keinen extrahierten Text.
- Bei eingescannten PDFs versucht hocX, den Text automatisch zu erkennen. Das Ergebnis kann
  Fehler enthalten.
- Dateien, die bei der Virenprüfung auffallen, werden nicht verarbeitet und bleiben gesperrt.
