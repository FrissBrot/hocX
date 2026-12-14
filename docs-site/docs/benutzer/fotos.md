# Fotos und Alben

Im Bereich **Fotos** liegen alle Bilder deiner Organisation: direkt hochgeladene Fotos, Bilder aus
Protokollen und Fotos, die über die [Abgabebox](abgabebox.md) eingereicht wurden. Hier ordnest
du sie in **Alben**, wählst die besten Aufnahmen aus, teilst Alben mit anderen Organisationen und
erstellst öffentliche **Freigabe-Links**. Dokumente (PDF, Word …) stehen unter
[Dateien & Dokumente](dateien.md).

Die Seite hat vier Reiter:

- **Alle Fotos** – alles, nach Datum gruppiert, mit Suche und Tag-Filter.
- **Alben** – deine Alben und die Alben, die andere Organisationen mit dir teilen.
- **Duplikate** und **Ähnliche** – siehe [Duplikate und Serien](#aehnliche).

!!! info "Berechtigungen"
    Fotos hochladen, Alben verwalten, teilen und Links erstellen braucht die Berechtigung
    «Dateien & Fotos verwalten» (Standardrollen: Admin, Schreiber). Alben mit anderen Organisationen
    teilen und öffentliche Links setzen zusätzlich das Abo-Modul «Teilen von Fotos» voraus.
    Siehe [Rollen & Berechtigungen](rollen.md).

## Suchen, Keywords und Synonyme {#suche}

Die Suche findet Fotos über Dateiname, Tags, Termin, Abgabe, Album, Protokoll, Kamera und
Aufnahmedatum («Mai 2026», «2.5.»). Tippfehler, Umlaute und die Reihenfolge der Wörter spielen keine
Rolle; die besten Treffer stehen zuoberst.

- **Keywords** sind zusätzliche Suchbegriffe, «weniger verbindlich» als Tags: sie werden nirgends
  angezeigt und filtern nichts, sie helfen nur beim Finden. Du setzt sie in der Foto-Ansicht in der
  Seitenleiste unter **Keywords** (Enter oder Komma trennt) oder für mehrere Fotos auf einmal: Fotos
  auswählen › **Keywords** › hinzufügen bzw. vorhandene zum Entfernen antippen › **Übernehmen**.
- **Synonyme**: die Suche kennt gleichbedeutende Wörter. «Fahrrad» findet auch Fotos mit «Velo»,
  «Sitzung» auch den «Hock», «Znüni» auch das «Zvieri» – ein eingebauter Grundstock in Deutsch,
  Englisch, Französisch und Italienisch. Eigene Synonyme legt ein Admin unter
  [Einstellungen › Suche & Synonyme](einstellungen.md#suche) fest. Treffer über ein Synonym stehen
  etwas weiter unten als direkte Treffer.

## Orte {#orte}

Fotos mit GPS bekommen automatisch einen **Ortsnamen**, zum Beispiel «Nähe Blüemlisalphütte,
Kandersteg BE»: eine Hütte, ein Gipfel, ein Pass, ein See oder ein Flurname in der Nähe, sonst die
Ortschaft mit Kanton (im Ausland mit Land). Den Ort sehen alle, die das Foto sehen; die genauen
Koordinaten stehen weiterhin nur für Berechtigte unter *Details*.

- **Umgebung suchen:** In der Foto-Ansicht steht der Ort unter dem Dateinamen – ein Klick zeigt
  alle Fotos in der Umgebung, die nächsten zuerst. In der Suche erscheinen ab drei Buchstaben
  passende **Orte** («Orte: Kandersteg · Dorf · BE»); ein Klick filtert auf den Umkreis. Der Umkreis
  richtet sich nach der Art des Orts (Gipfel, Hütte ~2 km, Dorf ~5 km, Stadt oder Region ~20 km) und
  lässt sich mit **+10 km** erweitern. Weitere Suchwörter und Tags gelten zusätzlich.
- **Ort von Hand:** Fotos ohne GPS bekommen ihren Ort in der Foto-Ansicht (*Ort › Ort setzen*), für
  eine Auswahl über **Ort** in der Auswahlleiste oder für einen ganzen Upload unter
  *Uploads › Vorgang › Ort für alle Fotos setzen*. Fotos mit GPS behalten ihren Ort aus der Kamera.
  Jede Änderung lässt sich rückgängig machen (Hinweis nach dem Speichern oder im Reiter
  *Korrekturen* des Uploads).
- **Freigabe-Links** und Partner-Organisationen geteilter Alben sehen keinen Ort.
- Ortsdaten: GeoNames (CC BY 4.0) und swissNAMES3D © swisstopo, offline auf dem hocX-Server – es
  werden keine Koordinaten an andere Dienste geschickt.

## Fotos hochladen {#hochladen}

1. Klicke auf **+ Bilder hochladen** oder ziehe Bilder direkt auf die Seite.
2. Wähle Einzelbilder, ganze Ordner oder ZIP-Dateien.
3. Starte den Upload. Mit **Zuordnen** (Album, Zyklus, Abgabe-Element oder Termin) und **Tags**
   im [Upload-Verlauf](upload-verlauf.md) ordnest du danach alle Fotos des Uploads auf einmal ein;
   fehlende Zyklus- oder Abgabe-Alben legt hocX dabei an.

**Im Hintergrund weiter:** Die Übertragung läuft weiter, wenn du den Dialog mit **Im
Hintergrund weiter** schliesst oder in hocX die Seite wechselst. Unten rechts (Smartphone: über
der Tableiste) zeigt eine kleine Anzeige «12 von 80 übertragen»; ein Klick darauf öffnet den
Dialog wieder. Danach werden die Fotos geprüft und eingeordnet, die Zusammenfassung erscheint
auf der Seite, auf der du gerade bist. Nur den Browser-Tab nicht schliessen oder neu laden –
der Browser fragt in diesem Fall nach. Beim Abmelden während der Übertragung fragt hocX nach und
bricht den Upload sauber ab.

**Abbrechen und fortsetzen:** **Abbrechen** oder ✕ während der Übertragung fragt, ob du den
Upload abbrechen oder im Hintergrund weiterlaufen lassen willst. Bereits übertragene Pakete
bleiben erhalten; die Meldung nennt, wie viele Dateien es waren. Zum Fortsetzen wählst du
dieselben Dateien erneut – bereits vorhandene Bilder überspringt hocX.

**Grenzen:** Einzelbilder bis 100 MB, ZIP-Dateien bis 10 GB mit höchstens 10 000 Einträgen und
20 GB entpackt. Grosse Auswahlen teilt hocX automatisch in mehrere Aufträge.

**ZIP-Dateien:** hocX übernimmt nur Bilder. Andere Dateien im ZIP (PDF, Videos, Texte) werden
übersprungen; die Zusammenfassung nach dem Upload nennt, wie viele es waren. Ordner im ZIP
spielen keine Rolle, gespeichert wird nur der Dateiname.

**Live Photos:** Liegt neben einem iPhone-Foto das kurze Video (gleicher Name, `.mov`/`.mp4`),
speichert hocX beides zusammen. In der Übersicht spielt das Video, wenn du mit der Maus über das
Foto fährst.

**Duplikate:** Bilder, die exakt so schon vorhanden sind, werden nicht ein zweites Mal
gespeichert («Exaktes Duplikat – bereits vorhanden»). Fehlen dem vorhandenen Foto Angaben wie
Aufnahmedatum oder Standort, ergänzt hocX sie aus der neuen Kopie. Sehr ähnliche, aber nicht
identische Bilder werden gespeichert und nur mit einem Hinweis gemeldet. Ein Foto, das wegen
der [Virenprüfung](#virenpruefung) gesperrt ist, zählt nicht als vorhanden – du kannst es
einfach erneut hochladen.

**Nach dem Upload:** Jeder Upload erscheint im [Upload-Verlauf](upload-verlauf.md). Über
**Im Upload-Verlauf zuordnen/taggen** in der Zusammenfassung oder **Uploads** im Seitenkopf bearbeitest du alle Fotos eines
Uploads auf einmal (Tags, Album, Termin, Aufnahmedatum) und verschiebst die Zeit einer falsch
gestellten Kamera – mit Vorschau und Rückgängig.

## Virenprüfung {#virenpruefung}

Jede hochgeladene Datei wird auf Schadsoftware geprüft, bevor sie überall sichtbar ist. In der
Übersicht siehst du den Stand direkt an der Kachel:

- **Wird geprüft** – die Prüfung läuft noch. Die Vorschau erscheint meist nach wenigen
  Sekunden von selbst.
- **Gesperrt** – die Datei konnte nicht geprüft werden (z. B. weil sie für den Scanner zu gross
  war). Sie lässt sich weder öffnen noch in ein Album legen oder teilen. Lade sie erneut hoch;
  bleibt sie gesperrt, verkleinere das Bild oder wende dich an den Support.

Als infiziert erkannte Dateien werden gar nicht erst gespeichert.

## Alben {#alben}

Unter **Alben** gibt es zwei Arten:

- **Manuelle Alben** legst du selbst an (**+ Album erstellen**) und füllst sie über **Vorhandene Fotos
  hinzufügen**, beim Hochladen oder in «Alle Fotos» über die Auswahl und **Zu Album**.
- **Automatische Alben** erstellt hocX selbst: eines pro Zyklus und Periode, eines pro Abgabe
  und eines pro Abgabefeld. Fotos mit dem passenden Bezug landen dort von allein.

**Fotos aus einem Album nehmen:** Öffne das Album, wähle die Fotos aus und klicke in der
Auswahlleiste auf **Aus Album nehmen**. Die Fotos bleiben unter «Alle Fotos» erhalten, nur der
Albumeintrag verschwindet.

**Umbenennen und löschen:** Im geöffneten Album über das Menü **⋮**:

- **Umbenennen** geht bei allen eigenen Alben, auch bei automatischen.
- **Album löschen** gibt es nur für manuelle Alben. Gelöscht wird nur das Album: die Fotos
  bleiben erhalten. Freigaben an andere Organisationen und öffentliche Links auf dieses Album enden
  damit. Automatische Alben lassen sich nicht löschen, weil hocX sie beim nächsten passenden
  Upload sofort wieder anlegen würde.

**Fotos löschen** kannst du in «Alle Fotos» über die Auswahl und **Löschen** oder in der
Foto-Ansicht mit **In den Papierkorb**. Das geht nur für direkt hochgeladene Fotos; Bilder aus
Protokollen und Abgaben löschst du dort, wo sie herkommen. Gelöschte Fotos landen im
[Papierkorb](dateien.md#papierkorb) und verschwinden überall, auch aus Alben und Freigabelinks.

## Best-of {#best-of}

Jedes Album hat eine Auswahl der besten Fotos (Stern). hocX schlägt sie anhand der
[Foto-Analyse](#foto-analyse) automatisch vor. Mit dem Stern auf einem Foto nimmst du es fest in
die Auswahl auf oder schliesst es fest aus; das bleibt auch bei späteren Neuberechnungen so.
In «Alle Fotos» wirkt der Stern auf alle Alben, in denen das Foto liegt.

## Duplikate und Serien {#aehnliche}

- **Duplikate** zeigt praktisch gleiche Bilder, z. B. dasselbe Foto in zwei Auflösungen.
- **Ähnliche** zeigt Serien: Fotos, die kurz nacheinander am selben Ort aufgenommen wurden.

Die Gruppen berechnet hocX im Hintergrund; neue Fotos erscheinen nach wenigen Minuten. Mit
**Nur beste behalten** löschst du die übrigen Fotos einer Gruppe endgültig. Auch hier gilt:
nur direkt hochgeladene Fotos werden gelöscht.

## Alben mit anderen Organisationen teilen {#geteilte-alben}

Ein Album kann mit einer anderen Organisation auf hocX geteilt werden, z. B. für ein gemeinsames Lager.

1. Die andere Organisation öffnet **Organisation › Profil**, kopiert dort die
   **Organisations-ID** und schickt sie dir.
2. Du öffnest das Album, klickst auf **Mit anderer Organisation teilen**, fügst die ID ein und klickst
   auf **Einladen**. Organisationen, mit denen ihr schon einmal geteilt habt, findest du auch über den
   Namen.
3. Die andere Organisation sieht die Einladung unter **Alben** und nimmt sie an oder lehnt sie ab.

Danach sehen beide Organisationen das Album. Jede Organisation kann **eigene** Fotos hinzufügen und wieder
herausnehmen und Fotos als «Best-of» markieren. Umbenennen, löschen, weitere Organisationen einladen
und Freigaben beenden kann nur die Organisation, dem das Album gehört. Ein Partner kann eine
Freigabe jederzeit selbst verlassen.

**Zur Freigabe vorgemerkte Fotos:** Fotos, die automatisch in ein geteiltes Album einsortiert
werden (z. B. aus einer Abgabe), sieht zuerst nur deine eigene Organisation. Ein Hinweis auf der
Fotos-Seite und im Album zeigt, wie viele Fotos warten. Prüfe sie und klicke auf
**Alle freigeben** oder wähle einzelne Fotos und **Freigeben**. Fotos, die du von Hand
hinzufügst, sind sofort geteilt – hocX fragt vorher nach.

**Pro Partner einstellbar** (nur der Besitzer, im Dialog «Mit anderer Organisation teilen»):

- **Standort** – ob der Partner die GPS-Angaben deiner Fotos sieht. Standardmässig aus.
- **Öffentliche Links** – ob der Partner selbst öffentliche Links auf dieses Album erstellen
  darf.

Als Partner entscheidest du im geöffneten Album, ob **deine** Fotos in öffentlichen Links auf
das Album erscheinen.

## Freigabe-Links {#freigabe-links}

Mit einem Freigabe-Link können Personen ohne hocX-Konto Fotos ansehen und herunterladen. Du
erstellst ihn über **Link teilen** in einem Album oder über die Auswahl in «Alle Fotos» und
**Teilen**.

- **Album-Links sind «live»:** Fotos, die später ins Album kommen, erscheinen automatisch auch
  im Link – vorgemerkte Fotos erst nach der Freigabe. Ein Link auf ausgewählte Fotos bleibt
  dagegen bei genau dieser Auswahl (höchstens 200 Dateien).
- **Ablaufdatum:** vorgeschlagen sind 90 Tage; du kannst ein anderes Datum wählen. Danach ist der
  Link nicht mehr erreichbar. **Unbefristet** ist eine bewusste Wahl (Schalter im Dialog): der Link
  gilt dann, bis du ihn widerrufst. Bestehende Links behalten ihre bisherige Einstellung.
- **Foto-Metadaten:** Du wählst, ob Aufnahmedatum, Standort (GPS) und Kamera-Angaben in den
  heruntergeladenen Dateien bleiben. Standard: Datum ja, Standort und Kamera nein.
  Ausgeschaltete Angaben entfernt hocX beim Herunterladen.
- **Widerrufen:** unter **Ablage › Freigaben** in der Navigation. Der Link funktioniert danach
  sofort nicht mehr.

Gesperrte oder noch nicht geprüfte Fotos erscheinen nie in einem Link und werden in der
Linkübersicht auch nicht mitgezählt.

**Vertrauliches lässt sich nicht per Link teilen.** Interne Fotos und Alben kannst du wie bisher
teilen. Ist eine Datei oder ein Album «vertraulich», lehnt hocX den Link ab. Wird eine Datei später
vertraulich, verschwindet sie sofort aus bestehenden Links; ein vertraulich gewordenes Album ist über
seinen Link nicht mehr erreichbar.

**Markierung «Geteilt»:** Fotos und Dokumente, die ein aktiver Freigabe-Link gerade zeigt, und Alben
mit einem aktiven Link tragen in der Ablage bzw. bei den Alben das Zeichen **Geteilt**.

## Stufe von Fotos und Alben {#stufe}

Jedes Foto und Video hat eine Stufe: **Intern** (Standard) oder **Vertraulich**. Abweichend vom
Standard zeigt die Kachel die Stufe unten rechts.

- **Vertraulich** sehen nur Personen, deren Rolle «Vertraulich» sieht und die mit dem zweiten
  Faktor angemeldet sind – in der Galerie, in Alben, in der Vorschau, beim Herunterladen und in der
  Suche. Für alle anderen gibt es das Foto nicht.
- **Ändern:** Fotos auswählen und in der Auswahlleiste **Stufe** wählen. Hochstufen darf, wer Fotos
  verwalten darf. **Stufe senken** braucht eine Begründung und die Bestätigung mit dem zweiten
  Faktor; die Änderung wird protokolliert.
- Fotos, die zu einem Protokoll gehören, haben die Stufe des Protokolls und werden beim Ändern
  übersprungen. Enthält ein Protokoll ein vertrauliches Foto, wird das Protokoll beim Abschliessen
  ebenfalls vertraulich.
- **Album:** Im Album über das Aktionsmenü **Stufe ändern**. Die Stufe bestimmt, wer das Album
  sieht, und ist der Album-Standard: Fotos, die neu ins Album kommen, erhalten mindestens diese
  Stufe. Mit **Bilder, die schon im Album sind, ebenfalls hochstufen** gilt das auch für die
  vorhandenen Fotos. Alben einer Abgabe haben die Stufe der Abgabe.
- **Vertrauliches verlässt die Organisation nicht:** Partner-Organisationen sehen ein vertrauliches
  Album oder Foto nicht, ein vertrauliches Album lässt sich nicht mit einer anderen Organisation
  teilen, und Freigabe-Links sowie der Claude-Zugriff zeigen höchstens «Intern».

## Foto-Analyse {#foto-analyse}

Nach dem Hochladen bewertet hocX im Hintergrund Schärfe, Belichtung und Gesichter. Daraus
entstehen die Sortierung nach Qualität in «Alle Fotos» und die Vorschläge für [Best-of](#best-of).
Solange die Analyse läuft, zeigt die Fotos-Seite oben «Analyse läuft · … Bilder» mit der Anzahl der noch
offenen Bilder. Die Analyse verändert die Fotos nicht.
