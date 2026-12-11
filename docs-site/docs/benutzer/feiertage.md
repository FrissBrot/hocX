# Feiertage und Schulferien

hocX kann die **Feiertage** und **Schulferien** deines Kantons als Termine anlegen und aktuell
halten. Die Daten stammen aus der [OpenHolidays API](https://www.openholidaysapi.org)
(Lizenz ODbL – «Daten: OpenHolidays API (ODbL)»).

## Einrichten {#einrichten}

**Einstellungen › Externe Quellen › Feiertage & Schulferien › Verbinden** (Recht «Externe Quellen
verwalten», standardmässig nur Organisations-Admins).

1. **Land und Kantone:** hocX schlägt das Land und den Kanton vor, in dem die meisten Fotos der
   Organisation aufgenommen wurden, sonst die Schweiz ohne Kanton. Die Kantone wählst du hier
   selbst; mehrere sind möglich.
2. **Gemeinden (optional):** nur für lokale Feiertage, z. B. Sechseläuten und Knabenschiessen in
   der Stadt Zürich. Ein kantonaler Feiertag gilt immer auch für seine Gemeinden.
3. **Schulgruppe:** wo ein Kanton unterscheidet (Volks-, Mittel-, Berufsfachschule; z. B. Zürich,
   Bern, Solothurn), ist die Volksschule vorgewählt.
4. **Was importieren:** Feiertage, Schulferien, optionale Feiertage (z. B. Berchtoldstag in Zürich)
   und Bankfeiertage lassen sich einzeln ein- und ausschalten.
5. **Darstellung:**
   - **Ferien & Feiertage (nur zur Info, Standard):** eigene Kategorie, siehe unten.
   - **Als normale Termine:** verhalten sich wie jeder andere Termin (Fotos, Zyklen, Statistik).
6. **Termine voraus laden:** Standard ist «Bis Ende übernächstes Jahr» (vom 1. Januar des laufenden
   Jahres an). Alternativ lädt hocX rollierend ab heute 3, 6, 12, 18 oder 24 Monate voraus, auch über
   Jahresgrenzen hinweg. Die Einstellung lässt sich später im Detail der Verbindung («>» in der
   Liste) ändern.
7. Die **Vorschau** zeigt je Jahr, wie viele Termine und Tage dazukommen, und die nächsten Einträge.

Namen erscheinen in der Dokumentsprache der Organisation (sonst Deutsch bzw. Englisch). Gilt ein
Feiertag nur für einen Teil der gewählten Kantone, steht der Kanton in Klammern, z. B.
«Fronleichnam (LU)»; gleiche Tage mehrerer Kantone werden zu einem Termin zusammengefasst.
Halbe Feiertage (z. B. 1. Mai ab 12 Uhr) werden ganztägig mit Hinweis angelegt, Schulferien als
mehrtägige Termine.

## Kategorie «Ferien & Feiertage» {#kategorie}

Termine dieser Kategorie sind nur zur Information:

| Bereich | Wirkung |
|---|---|
| Terminliste | sichtbar mit Kennzeichen, in der Seitenleiste als eigener Eintrag filterbar, mit «Ferien & Feiertage zeigen» ausblendbar |
| Protokolle: Terminliste, Sitzungsdatum, Matrix, «Pro Termin» | nur, wenn im Baustein «Ferien & Feiertage einbeziehen» gewählt ist |
| Document Studio: Terminliste, Kalender, Agenda | nur mit «Ferien & Feiertage einbeziehen» |
| Kalender-Abo | nur mit «Ferien & Feiertage mitliefern» (Mein Profil › Verbindungen) |
| Fotos | keine automatische Zuordnung über das Datum |
| Statistik, Anwesenheit, Bussen | zählen nicht |
| Zyklen | bekommen keine Zyklus-Zuordnung |
| Dashboard «Nächste Termine», Fälligkeiten, Abgaben, Aufgabenpakete, Word-Import | erscheinen nicht |

## Abgleich {#abgleich}

hocX gleicht jede Woche ab: im eingestellten Zeitraum (Standard: das laufende und die zwei folgenden Jahre, einstellbar unter «Termine voraus laden»). Neue Termine kommen dazu,
Änderungen werden nachgeführt, gestrichene Einträge verschwinden – aber erst, wenn sie bei zwei
Abgleichen hintereinander fehlen. «Jetzt abgleichen» auf der Karte startet sofort.

- **Von Hand geänderte Termine** (Titel, Datum, Beschreibung, Ort, Tag …) überschreibt hocX nie mehr.
  Im Termin steht dazu ein Hinweis: «Aus OpenHolidays übernommen …» solange hocX ihn nachführt,
  «Von Hand geändert – wird nicht mehr nachgeführt.» danach.
- **Von Hand gelöschte Termine** legt hocX nicht neu an.
- Ändert ihr die Einstellung (z. B. einen Kanton weniger), verschwinden die nicht mehr passenden
  Termine sofort; von Hand geänderte bleiben.
- Ist die OpenHolidays API nicht erreichbar, versucht hocX es später wieder. Nach mehreren
  Fehlern in Folge steht die Verbindung auf «Pausiert» und die einrichtende Person bekommt eine
  Mail; «Jetzt abgleichen» setzt sie fort.

## Trennen {#trennen}

«Trennen» auf der Karte: wähle, ob die Termine **als eigene Termine bleiben** (Standard, werden
nicht mehr nachgeführt) oder **gelöscht** werden. Von Hand geänderte Termine und solche mit
Protokoll, Abgaben oder zugeordneten Fotos bleiben in jedem Fall.
