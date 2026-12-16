# hocX Design-Regeln

Verbindlich für **jede** UI-Änderung in `frontend/` und `abgabebox-frontend/` (auch durch Claude Code).
Ziel: neue Oberflächen sehen aus wie die bestehenden, ohne dass jemand nachmessen muss.

Vor dem Commit: `python3 scripts/check-design-rules.py` muss `Design-Regeln: ok` melden (läuft auch in der CI).

## 1. Grundsätze

1. **Erst wiederverwenden, dann bauen.** Gibt es einen Baustein in Abschnitt 4, wird er benutzt. Ein Nachbau mit Inline-Styles ist ein Fehler, auch wenn er "schneller" geht.
2. **Nur Tokens, keine Literale.** Farben, Radien, Schriftgrößen, Abstände, Schatten, z-index und Dauern kommen aus `design/tokens.css`.
3. **Beide Themes.** Jede Änderung muss in Light **und** Dark stimmen. Keine festen Farben, die nur in einem Theme funktionieren.
4. **Tastatur first.** Alles Klickbare ist per Tab erreichbar, per Tastatur auslösbar und zeigt Fokus (Abschnitt 9, Details und Bausteinverträge: `design/KEYBOARD_ACCESSIBILITY.md`).
5. **Klasse vor Inline-Style.** `style={{ ... }}` ist nur für dynamische Werte erlaubt (Breite in %, berechnete Position, Laufzeitfarbe, CSS-Variable `style={{ "--x": wert }}`), nie für konstante Werte oder wiederkehrende Optik. Der Checker `inline-style` meldet jedes Objekt, das nur aus Konstanten besteht (Ausnahme: `design-ok` in der Zeile). Reines Layout (Flex/Grid, Abstände) über die Helfer `.u-flex`, `.u-grid`, `.u-col`, `.u-wrap`, `.u-center`, `.u-between`, `.u-gap-1…5`, `.u-mt-1…4` aus `globals.css`; alles andere als benannte Klasse.

## 2. Tokens

Quelle ist `design/tokens.css`. Nach jeder Änderung: `./scripts/sync-design-tokens.sh` (kopiert nach `frontend/app/tokens.css`, `abgabebox-frontend/app/tokens.css` und `infra/maintenance/tokens.css` (Wartungsseite), die Kopien nie von Hand editieren).

| Bereich | Tokens | Regel |
|---|---|---|
| Fläche/Text | `--bg` `--panel` `--panel-solid` `--text` `--muted` `--border` `--border-strong` `--control-border` | Seite = `--bg`, Karten/Panels = `--panel`, Eingabefelder/Dropdowns = `--panel-solid` |
| Akzent | `--accent` `--accent-strong` `--accent-soft` | Auswahl, Links, Fokus. `--accent-soft` für aktive/gewählte Hintergründe |
| Status | `--success` `--warning` `--danger` `--info` (Vollton), `-bg`/`-fg` (Fläche/Text darauf), `--neutral-*` | Bedeutung immer über diese Tokens, nie über Tailwind-Hex |
| Auf Vollfarbe | `--on-solid`, `--on-scrim` | `--on-solid`: Text auf `--accent`/`--success`/`--warning`/`--danger` (Light weiss, Dark tiefes Navy). `--on-scrim`: immer weiss, für Lightbox, Foto-Overlays, Avatare mit Laufzeitfarbe. Nie `#fff` |
| Primärbutton | `--primary` `--primary-strong` `--primary-contrast` | Nur für `.button-primary` |
| Diagramme | `--chart-1..5`, Bedeutungsfarben via Status-Tokens, `--violet` | Gemeinsame Zuordnung: `lib/constants/chart-colors.ts`. `--violet` (Light/Dark) markiert automatische Sperren im Sicherheitsbereich |
| Radius | `--radius-xs` 4 · `-sm` 8 · `-md` 12 · `-lg` 16 · `-xl` 24 · `-pill` | Eingabefelder/Buttons `sm`, Karten `md`–`lg`, Modals `xl`, Chips/Badges `pill`. Kreise: `50%` |
| Zeilenhöhe | `--leading-none` 1 · `-tight` 1.15 · `-snug` 1.3 · `-normal` 1.5 (Standard, `body`) · `-relaxed` 1.65 | `line-height` nur über diese Tokens (Checker `zeilenhoehe`; Ausnahme `0`/`inherit` bzw. `design-ok`). none: einzeilige Steuerelemente; tight: Titel, grosse Zahlen; snug: Überschriften, Labels, Felder; relaxed: lange Lesetexte |
| Schriftfamilie | `--font-serif` (Source Serif 4, selbst gehostet über `next/font`, OFL) | Nur für `.page-title` (und bestehende Titel-Stellen, z. B. Einrichtungs-Assistent); Fliesstext Inter |
| Schrift | `--text-xs` 12 · `-sm` 13 · `-base` 14 · `-md` 15 · `-lg` 16 · `-xl` 20 · `-2xl` 24 · `-3xl` 32 | Fließtext/Felder `base`, Hilfetexte `sm`/`xs`, Überschriften `xl`+ |
| Gewicht | 400 Text · 500 Betonung · 600 Buttons/Labels · 700 Überschriften | Kein 650/800 |
| Abstand | `--space-1` 4 · `-2` 8 · `-3` 12 · `-4` 16 · `-5` 24 · `-6` 32 | `gap`, `padding`, `margin` in diesen Stufen. 1–3 px Feinabstände und Werte >36 px sind frei |
| Schatten | `--shadow-soft` (Karte) · `--shadow` · `--shadow-popover` (Dropdowns) · `--shadow-overlay` (Modals) | Kein eigenes `rgba(...)` |
| Fokus | `--focus-ring` (Felder) · `--focus-ring-color` (Outline) | Abschnitt 9 |
| Bewegung | `--dur-fast` 120 · `-base` 160 · `-slow` 240 ms, `--ease-out` | Kein `0.15s` |
| Ebenen | `--z-dropdown` < `--z-sticky` < `--z-flyout` < `--z-sidebar-overlay` < `--z-sidebar` (ausgeklappte Navigation als Überlagerung) < `--z-popover` < `--z-overlay` < `--z-modal` < `--z-confirm` < `--z-portal` < `--z-fullscreen` < `--z-menu` < `--z-toast` | Lokales Stapeln (0–5) darf literal bleiben, alles darüber ist ein Token |
| Tabellenbreite | `--table-max-width` 1200 px | Gemeinsame Maximalbreite für `.table-shell`, in beiden Themes gleich |
| Dichte / Lesetext | `--control-height-compact` 32 px · `--measure` 68ch | Siehe Abschnitt 2a |
| Touch-Ziel | `--touch-target` 44 px | Mindesthöhe/-breite von Fingerzielen unter 640 px (Abschnitt 9) |
| Breakpoints | `max-width: 640px` (Smartphone) · `900px`/`901px` (Tablet/Desktop) | Keine weiteren Werte. Media Queries können keine Variablen, daher hier festgelegt |

## 2a. hocX 2.0: Felder, Banner, Zahlen, Dichte, Lesetext, Diagramme

- **Ein Feldstil:** alle Eingabefelder (`input`, `select`, `textarea`, `.input`, `SearchableSelect`-Trigger, `DateInput`, `TimeInput`, `ColorInput`, `TagInput`, `SearchInput`) sind `--button-height` hoch, Rahmen 1 px `--control-border` (mind. 3:1), `--radius-sm`, Fläche `--panel-solid`, Schrift `text-base` (Smartphone `text-lg`, gegen den iOS-Zoom). Hover: Rahmen `--muted`; Fokus: Rahmen `--accent` + `--focus-ring`; Fehler: `aria-invalid="true"` (Rahmen `--danger`) und darunter `.field-error`, per `aria-describedby` verknüpft. Mehrzeilig mind. 96 px.
- **StatusBanner:** fünf Töne `neutral`, `info`, `success`, `warning`, `error`, immer mit Icon und Text; `neutral` nur für leere/folgenlose Zustände, Rechte-/Schreibschutz-Hinweise sind `info`, Handlungsbedarf `warning`; `warning`/`error` mit `role="alert"`. Kurzlebiges: `Toast`.
- **Zahlen:** Klasse `.num` setzt nur `tabular-nums` (gleich breite Ziffern, auch für Daten und Zeiten). Rechtsbündig sind nur Zahlen, Beträge und Zähler samt Kopf: `DataTable`-Spalte `numeric: true` plus `className="num num-end"` an den Zellen. Datums-/Zeitspalten sind nicht `numeric`, ihre Zellen haben nur `num` und bleiben linksbündig. StatTile-Werte sind `.num`.
- **Dichte:** `DataTable density="compact"` (`data-density="compact"`): Zellen `space-2 space-3`, `text-sm`, `--button-height` = `--control-height-compact`, nur ab 641 px. Standard in Mitglieder-Ansichten, compact in den Admin-Tabellen.
- **Felder und Zellen:** Feldhöhe nie als Literal (24–36 px) im Bereichs-CSS: `--button-height`, im kompakten Kontext `--control-height-compact`, in Inline-Zelleneditoren die benannte Höhe `--field-height-inline` (globals.css, = compact).
- **Lesetext:** Klasse `.prose` (`max-width: var(--measure)`, `leading-relaxed`) für Rechtstexte, Datenschutz, Hilfe.
- **Diagramme:** `chart-1..5` in fester Reihenfolge (`chartCategoryColor` in `lib/constants/chart-colors.ts`), ab der 6. Kategorie `--muted` («Sonstiges»); Status nie mit Diagrammfarben. Ab zwei Reihen eine Legende (`.chart-legend`), jede Grafik mit Textalternative (`role="img"` + `aria-label` oder Tabelle).
- **Kontrast:** `python3 scripts/check-design-contrast.py` (CI) prüft Text ≥ 4.5:1, Rahmen/Icons/Diagrammfarben ≥ 3:1 in Hell und Dunkel.
- **Export ins Designsystem:** `python3 scripts/export-design-tokens.py <ziel.json>` erzeugt `tokens.json` aus `design/tokens.css` plus `design/tokens-meta.json` (Gruppen, Verwendungstexte); `--diff <soll.json>` zeigt Abweichungen, `--check` prüft Vollständigkeit. Neues Token: in `tokens.css` und `tokens-meta.json`.

**Neues Token** nur, wenn keine Stufe passt und der Wert an mehreren Stellen gebraucht wird: in `design/tokens.css` (Light **und** Dark), Sync ausführen, hier dokumentieren.

Bewusst feste Ausnahmen (mit `design-ok`-Kommentar in derselben Zeile): QR-Code-Weiß, Foto-Viewer-Palette `--pv-*`, Tag-Farbauswahl, Avatar-Farben, Zeilen, deren Padding an `calc(100vh …)` oder ein Icon gekoppelt ist.

## 3. Verboten

- Hex-/`rgb()`-Farben in Komponenten oder Feature-CSS (Ausnahmen oben)
- `var(--token, #hex)`: Tokens sind immer definiert, ein Fallback verdeckt Tippfehler
- Nicht definierte Variablen (`--surface`, `--fg` …). Der Checker meldet sie
- `border-radius`/`font-size`/`z-index`/`box-shadow`-Literale, Transition-Dauern als Zahl
- Umbenannte Klassen: `button-inline` (heißt `button-secondary`), `btn-icon*` (heißt `button-icon-soft*`)
- `window.confirm/alert/prompt`. Stattdessen `useConfirm()` / `useToast()`
- Eigene Overlays/Modals mit `position: fixed`. Stattdessen `Modal`
- Handgebaute Dropdowns mit Inline-Styles (Abschnitt 5)
- Rohes `<select>`, `<input type="date|time|color">` in `frontend/` und `abgabebox-frontend/`: `Select`, `DateInput`, `TimeInput`, `ColorInput` (der Checker meldet es)
- Neue `@media`-Breakpoints außer 640/900

## 4. Standardbausteine

Alle in `frontend/components/ui/` (Import: `@/components/ui/<name>`). Erst hier nachsehen, bevor etwas Neues entsteht.

| Aufgabe | Baustein | Hinweis |
|---|---|---|
| Dialog/Formular im Overlay | `Modal` (`open`, `title`, `onClose`, `size="default"\|"wide"\|"fullscreen"`) | Titel Pflicht. Schliessen-Button oben rechts ist Teil von `Modal` selbst (Icon-Button, kein Text). Aktionen unten in `<div className="modal-actions">`, nur wenn eine echte Aktion nötig ist (Abschnitt 8) |
| Ja/Nein-Rückfrage | `useConfirm()` aus `@/contexts/confirm-context` | `await confirm({ message, tone: "danger", confirmLabel: "Löschen" })`. Löschen immer mit `tone: "danger"` |
| Rückmeldung nach Aktion | `useToast().showToast(text, "success" \| "error" \| "info")` | Fehler immer mit `"error"` und der Meldung aus dem Backend |
| Dauerhafter Hinweis im Inhalt | `StatusBanner` (`tone`, `message`) | Kein `<p style={{color: …}}>` |
| Laden im Browser (Lade-/Fehlerzustand) | `LoadState` (`failed`, `onRetry`, `loadingLabel?`) | Nach einem Ladefehler nie endlos «Wird geladen …»: Fehlertext plus «Erneut laden». Passt auch als `emptyMessage` von `DataTable` |
| Status/Kategorie-Label | `Badge` (`variant`: success/warning/danger/info/neutral, `dot?`) | Nie eigene Pill-Farben |
| Status direkt ändern | `PillMenu` | Badge, das ein Menü öffnet |
| Auswahl aus Liste (Einzel) | `SearchableSelect` | Standard für Auswahl mit Suche, 73 Verwendungen |
| Auswahl aus Liste (Mehrfach) | `SearchableMultiSelect` | |
| Kurze feste Auswahl (<7 Optionen, ohne Suche) | `Select` | Echtes `<select>` mit hocX-Liste statt OS-Liste; API wie natives Select (`value`, `onChange`, `<option>`/`<optgroup>`). Auf Touch-Geräten bleibt die native Auswahl. Die Abgabebox führt eine identische Kopie (`abgabebox-frontend/components/ui/select.tsx`, der Checker vergleicht beide) |
| Uhrzeit | `TimeInput` | Standard für jede Uhrzeit: versteht 1130, 11:30, 230, 9h30, 14 Uhr …, korrigiert auf `HH:MM` (Abschnitt 6) |
| Farbe (Daten, z. B. Brand-Farben) | `ColorInput` | Popover mit Fläche, Farbton, Hex und `swatches`; nie `<input type="color">` |
| Aktionen einer Zeile/Karte | `ActionMenu` (`items: {label, onClick, danger?}[]`) | Kebab-Menü statt vieler Buttons |
| Filter-/Options-Menü mit Checkboxen (Ansicht, Spalten, Fälligkeit) | CSS-Klassen `.mini-menu-*` aus `globals.css` | Eingebetteter Trigger + Popover mit Sections/Checkboxen, kein Klick-Aktionsmenü für ein Objekt — dafür `ActionMenu` |
| Tags | `TagInput` | Farben aus `TAG_COLORS` |
| Liste kurzer Begriffe ohne Farbe (Keywords, Synonyme) | `KeywordInput` | Schlichte, gestrichelte Chips; Wert ist `string[]`. Für Tags weiter `TagInput` |
| Datum | `DateInput` | Nie `<input type="date">` roh, Details in Abschnitt 6 |
| Suche | `SearchInput` | Nie eigenes Suchfeld |
| Filter (wenige Werte) | `FilterTabs` (`options`, `value`, `onChange`, optional `count`) | |
| Umschalten von Ansichten | `Tabs` (Inhalt) oder `RouteTabs` (eigene Route) | |
| Tabelle | `DataTable` + `DataToolbar` | Spalten als `columns`, Zeilen als Kinder, `emptyMessage` setzen |
| Paginierung | `Pagination` (`offset`, `limit`, `total`) | |
| Reihenfolge ändern | `ReorderButtons` (`itemKey`, `name`, `index`, `count`, `onMove`) | Pflicht-Alternative zu Drag-and-Drop; kompakt: Alt+Pfeil via `reorderKeyDown` (`lib/a11y/reorder.ts`) |
| Kopierbarer Wert | `CopyField` | |
| Gesperrtes Feld (Wert sichtbar, hier nicht änderbar: Datenhoheit hitobito, fehlendes Recht, verifizierter Name) | `LockedField` (`label`, `value`, `reasonId`, `labelAside?`) | Nie `<input readOnly>` für gesperrte Werte: das wäre anklickbar und sähe bearbeitbar aus. `LockedField` zeigt den Wert als markierbaren Text in gedämpfter Fläche (`--panel`, gestrichelter `--border-strong`-Rand, `--muted`, Schloss), gleiche Höhe wie ein Eingabefeld, ohne Fokus/Hover/Text-Cursor. `reasonId` zeigt auf den sichtbaren Hinweis mit dem Grund (z. B. `HitobitoManagedNotice`, Hilfetext); Datumswerte vorher mit `formatDate` formatieren |
| Datei ablegen | `file-drop-overlay` | |

## 5. Dropdowns und Vorschlagslisten

Entscheidungsbaum, von oben nach unten:

1. **Auswahl eines Datensatzes aus einer Liste** → `SearchableSelect` / `SearchableMultiSelect`.
2. **Aktionen zu einem Objekt** → `ActionMenu`.
3. **Status eines Objekts ändern** → `PillMenu`.
4. **Checkbox-/Options-Menü** (Filter, Spalten-Auswahl, Ansicht-Einstellungen, Fälligkeit) → CSS-Klassen `.mini-menu-*` aus `globals.css` (Trigger + Popover mit Sections).
5. **Wenige feste Werte** → `Select` (`@/components/ui/select`).
6. **Autocomplete unter einem Textfeld** (Vorschläge erscheinen beim Tippen) oder eine Liste, die keiner der Bausteine abdeckt → CSS-Klassen `.dropdown-*` aus `globals.css`:

```tsx
<div className="u-relative">
  <input className="dropdown-search-input" value={q} onChange={…} />
  {open && (
    <div className="dropdown-panel dropdown-panel-down">
      <div className="dropdown-panel-scroll">
        {options.length === 0 ? (
          <div className="dropdown-empty">Keine Treffer</div>
        ) : options.map((o) => (
          <button key={o.id} type="button" onClick={…}
                  className={selected === o.id ? "dropdown-option dropdown-option-selected" : "dropdown-option"}>
            {o.label}
          </button>
        ))}
      </div>
    </div>
  )}
</div>
```

Varianten: `dropdown-panel-up` (öffnet nach oben), `dropdown-trigger` (Auslöser-Button), `dropdown-search` (Suchzeile im Panel), `dropdown-option-active` (Tastaturauswahl), `dropdown-hint` (Tastenhinweis wie „Tab"). Neue Dropdown-Optik = bestehende Klasse erweitern, nicht Inline-Style.

Dropdowns in einem `Modal` oder über anderen Ebenen brauchen die Portal-Ebene (`--z-portal`); `SearchableSelect` macht das schon.

## 6. Datum und Uhrzeit

Für **jedes** Datumsfeld: `DateInput` aus `@/components/ui/date-input`. Nie `<input type="date">` roh, auch nicht versteckt hinter eigenem CSS — die native Optik unterscheidet sich je Browser/OS und lässt sich nicht themen.

```tsx
<label className="field-stack">
  <span className="field-label">Datum</span>
  <DateInput value={event.event_date} onChange={(value) => onUpdate({ event_date: value })} />
</label>
```

- **Anzeige/Eingabe** `TT.MM.JJJJ` per Tastatur, **Wert** immer ISO (`JJJJ-MM-TT`) über `onChange`. Kein eigenes Parsen/Formatieren von Daten in Komponenten, das übernehmen `formatDateInputValue`/`parseDateInputValue` aus `lib/utils/format.ts`.
- Der runde Kalender-Button rechts öffnet den Kalender im hocX-Look (`DatePicker`, Monatsansicht, Woche ab Montag, Namen in der UI-Sprache, Tastatur: Pfeile, Bild auf/ab, Pos1/Ende). Er ist Teil von `DateInput` selbst (`.date-input-picker`) und bekommt **keine** eigene Klasse oder Nachbau.
- Soll der Button statt des Kalenders etwas Eigenes öffnen (z. B. „Nächster Hock": Kalenderansicht mit Terminen via `EventCalendarModal` mit `pick`), über `onPickerClick` — nicht durch einen zusätzlichen Button daneben.
- Einschränkungen (kein Datum vor/nach X) über `min`/`max` (ISO-Strings), nicht per Validierung nach dem Speichern.
- **Zeitraum (von/bis):** zwei eigenständige `DateInput`-Felder nebeneinander in `.two-col`, je mit eigenem `field-label` ("Datum" / "Enddatum" o. ä.). Kein kombiniertes Range-Picker-Widget.
- **Tabellenzeile/kompakter Kontext:** `DateInput` bleibt gleich, nur der Picker-Button darf über eine Feature-Klasse verschmälert werden (z. B. `.event-field-date .date-input-picker { width: 40px; }`), niemals Inline-Style.
- Optionales Datum (z. B. Enddatum): leerer String bzw. `null` beim Speichern, nicht `undefined` oder ein Platzhalterdatum.

### Uhrzeit

Für **jede** Uhrzeit (Beginn, Ende, Erinnerung, Zeitfenster …): `TimeInput` aus `@/components/ui/time-input`. Nie `<input type="time">`, nie ein Textfeld mit eigenem Parsen und keine eigene Zeit-Regex: Formate und Korrektur gibt es genau einmal, in `parseTimeInputValue` (`lib/utils/time.ts`, mit Tests).

```tsx
<label className="field-stack">
  <span className="field-label">Beginn</span>
  <TimeInput value={formatTimeValue(event.start_time)} onChange={(value) => onUpdate({ start_time: value || null })} />
</label>
```

- **Eingabe** frei per Tastatur, korrigiert beim Verlassen oder mit Enter auf `HH:MM` (24 h): `9` → 09:00, `930`/`9.30`/`9,30`/`9h30` → 09:30, `1130`/`11:30` → 11:30, `230` → 02:30, `11:5` → 11:05, `14 Uhr`/`14h` → 14:00, `13:30:00` → 13:30, `7pm` → 19:00. Ungültiges (`25`, `9:75`) markiert das Feld, der alte Wert bleibt.
- **Wert** immer `HH:MM` oder `""`; beim Speichern `""` → `null`. Werte aus der API (`HH:MM:SS`) mit `formatTimeValue` anzeigen bzw. ins Feld geben.
- Liste im Viertelstunden-Takt über den Button rechts (Teil von `TimeInput`, `step` anpassbar), kein zusätzlicher Button.
- **Zeitraum (von/bis):** zwei `TimeInput` nebeneinander in `.two-col`, je mit eigenem `field-label`.
- Neue Formate gehören in `parseTimeInputValue` + `lib/utils/time.test.ts`, nie in eine Komponente. Der Checker meldet Zeitfelder ohne `TimeInput` (`zeit`).

## 7. Buttons

| Klasse | Wofür |
|---|---|
| `button-primary` | Die **eine** Hauptaktion pro Ansicht/Modal (Speichern, Erstellen) |
| `button-secondary` | Gleichrangige Aktion mit Rahmen (z. B. „CSV-Import", Filter- und Zusatzaktionen) |
| `button-secondary button-ghost` | Kompakte, randlose Variante von `button-secondary` (übernimmt dessen Höhe/Abstand, aber `button-ghost`s transparenten Hintergrund) für Toolbar-Nebenaktionen wie CSV-Import/Export |
| `button-ghost` | Nebenaktion ohne Gewicht (Abbrechen, Schliessen, Zurück) |
| `button-danger` | Zerstörerische Aktion (Löschen) |
| `button-toggle` / `-active` | Umschalter mit zwei Zuständen |
| `button-icon` | Quadratischer Icon-Button (36 px, Smartphone `--touch-target`, mit Rahmen). Braucht `aria-label` |
| `button-icon-soft` / `-sm` / `-danger` | Kleiner, getönter Icon-Button in Listenzeilen. Braucht `aria-label` |
| `button-pill` | Filter-Chip als Button |

Regeln: Pro Bereich höchstens **ein** `button-primary`. Reihenfolge in Aktionsleisten: Abbrechen (ghost) → Nebenaktion → Hauptaktion (primary), rechtsbündig in `modal-actions`. Löschen ist nie primär hervorgehoben, sondern `button-danger` plus `useConfirm({ tone: "danger" })`. Ein Button, der nur Text und Icon hat, bekommt **keine** eigene Klasse: bestehende Variante wählen.

Native `<button>` ohne Klasse ist ein Primärbutton (globaler Stil). Immer `type="button"` setzen, außer echtes Submit.

**Höhe und Farbe kommen nur aus der Variante** (Checker-Regeln `button-hoehe`, `button-hintergrund`, E2E `button-consistency.spec.ts`):
- Alle Text-Buttons (`primary`, `secondary`, `danger`, `ghost`) sind gleich hoch: Token `--button-height` (40 px, Smartphone 44 px). Bereichs-CSS setzt bei einer Variante **keine** `min-height`/`height`/vertikales `padding`. Das gilt auch für **Begleitklassen**, also Feature-Klassen, die im TSX neben einer Variante stehen (`className="button-secondary participant-header-button"`): sie dürfen Breite, Abstand und `padding-inline` setzen, aber keine Höhe. Bewusst kompakte Zeilen (Tabellenzeilen, Auswahlleisten), in denen *alle* Buttons gleich klein sind: `design-ok` mit Begründung in der Regel.
- Einen anderen Hintergrund für eine Variante über `--button-bg` (und `--button-hover-bg`) setzen, nie `background` direkt - sonst springt der Button beim Überfahren auf die Grundfarbe.
- Kacheln, Karten und Listenzeilen, die technisch ein `<button>` sind, bekommen eine **eigene** Klasse ohne `button-`-Präfix und setzen ihren Hintergrund selbst. Die globale Hover-Regel fasst nur Buttons ohne Klasse und `button-*`-Varianten an; eine Kachel wird beim Überfahren also nie dunkel.

## 8. Formulare, Tabellen, Seitenaufbau

**Seitenaufbau**
```tsx
<div className="grid">
  <div className="page-header">
    <div>
      <h1 className="page-title">Titel</h1>
      <p className="muted">Ein Satz, was man hier tut.</p>
    </div>
    <button type="button" className="button-primary">Neu</button>   {/* Hauptaktion der Seite rechts */}
  </div>
  {/* Filter: FilterTabs + SearchInput in .list-filter-row, dann DataTable */}
</div>
```
Karten: `.panel` / `.card` / `.section-card` (Innenabstand kommt aus der Klasse, unter 640 px automatisch 16 px). Kein eigenes `padding` auf Karten.

**Formulare**
```tsx
<label className="field-stack">
  <span className="field-label">Name</span>
  <input value={…} onChange={…} />
  <span className="field-help">Optionaler Hilfetext</span>
</label>
```
- Felder in `.field-stack` mit `.field-label` (oben, Großbuchstaben-Stil kommt aus der Klasse). Kein `placeholder` als Ersatz für das Label.
- Zusammengehörige Felder in `.grid` (Spalten), nicht mit Inline-`gridTemplateColumns`.
- Fehler: `useToast` oder `StatusBanner`, nicht rot eingefärbter Text per Inline-Style.
- Pflichtfeld-Prüfung: Button `disabled`, solange ungültig (wie in den bestehenden Formularen).

**Tabellen**: immer `DataTable` (+ `DataToolbar` für Titel/Aktionen). Zellen-Padding, Zeilenhöhe und Trennlinien kommen aus `.data-table`, nie pro Zelle überschreiben. Sortierbare Spalten über `columns[].sortable/onSort`. Zeilenaktionen: bis zu 2 direkt als Button (`button-danger` für Löschen, sonst `button-secondary`/`button-icon-soft`), mehr als 2 im `ActionMenu`. Leerer Zustand über `emptyMessage`.

**Modals**: `Modal` mit `title`; Inhalt als Formular (oben) und `modal-actions` (unten). Kein zweites Modal im Modal: dafür `useConfirm`.

**Reiter und Ansichtsumschalter in Modals haben eine feste Höhe.** Ein Wechsel zwischen Reitern (`Tabs`) oder Ansichten (z. B. «PDF-Ansicht»/«Extrahierter Text») darf den Dialog weder höher noch niedriger machen, sonst springen Reiterleiste und Buttons unter dem Mauszeiger weg. Umsetzung: die Modal-Shell (bzw. die umschaltbare Fläche) bekommt eine feste `height` (z. B. `min(880px, calc(100dvh - …))` oder `clamp(…)`), Kopf, Reiterleiste und `modal-actions` bleiben stehen, nur der Inhalt des Reiters scrollt (`min-height: 0; overflow-y: auto`). Kein `min-height` raten, das der längste Reiter doch überschreitet. Unter 900 px darf die Höhe dem Inhalt folgen. Vorbilder: `.event-dialog` (`styles/event-dialog.css`), `.file-detail-preview` (`styles/uploads.css`).

Der Schliessen-Button oben rechts ist immer der Icon-Button (`✕`, `button-icon`, `aria-label="Schliessen"`) aus `Modal` selbst — nie ein Text-Button "Schliessen" nachbauen, auch nicht in `headerActions`.

**Reine Auswahl-Popups** (kurze Checkbox-/Radio-Liste zum An-/Abwählen, z. B. Kandidaten einer Checkbox-Liste im Protokoll): jeder Klick speichert sofort (wie ein Formularfeld), kein "Auswahl übernehmen"/"Übernehmen"-Button unten. Schliessen (Icon-Button oder Escape/Backdrop) ist die einzige Aktion, die das Popup verlässt — nichts geht dabei verloren, weil schon gespeichert ist. Vorbild: `CheckboxCandidateModal`. Das gilt nicht für Formulare, die mehrere Felder gemeinsam anlegen/senden (z. B. "Termin anlegen") — die behalten `modal-actions` mit Abbrechen/Speichern, weil ein Klick dort keinen sinnvollen Einzel-Speicherpunkt hat.

**Auswahl-Dialoge mit Massenaktionen** (lange Liste mit Filter, Suche, "Alle sichtbaren auswählen" und Einstellungen je Zeile, z. B. "Teilnehmende wählen" in der Vorlage): Änderungen sammeln, Fuss mit Änderungszähler, Abbrechen und Speichern; Schliessen mit ungespeicherten Änderungen fragt "Änderungen verwerfen?". Grund: Massenaktionen und Umschalter je Zeile sollen sich gemeinsam prüfen und verwerfen lassen. Vorbild: `TemplateParticipantsModal`.

## 9. Dark Mode, Fokus, Barrierefreiheit

- Farben nur über Tokens (sie haben Dark-Werte). Kein `@media (prefers-color-scheme)` in Komponenten-CSS, das Theme steuert `data-theme`.
- Tastaturfokus: Buttons/Links bekommen ihn automatisch (`:focus-visible` global). Eigene Formularfelder: `outline: none; border-color: var(--accent); box-shadow: var(--focus-ring);`. Nie `outline: none` ohne Ersatz.
- Icon-Buttons haben `aria-label`, Modals einen Titel, Tabellen echte `<th>`.
- Kontrast: Text auf `--x-bg` immer `--x-fg`, Text auf Vollfarbe immer `--on-solid`.
- Interaktive Flächen mindestens 28 px hoch (`button-icon-soft`), Standard 36–48 px.
- **Touch-Ziele auf dem Smartphone:** unter 640 px sind die gemeinsamen Bausteine mindestens `--touch-target` (44 px) hoch, Icon-Knöpfe auch so breit: `FilterTabs` (auch `filter-tabs-chips`), `button-icon`, `SearchInput`, `mobile-segment`, `mobile-chip`, `mobile-text-button`, `mobile-sheet-back`, `mobile-icon-button`, `wizard-copy-button`, Bereichsfilter `.inbox-group`, Auswahlmenü `mini-menu-trigger` (kompakte Bereichsvarianten mit eigener Höhe ausgenommen), Zeilenlink der Benachrichtigungen `.inbox-row-main`, Kalender-Hinweis `.calendar-link-hint` und die Textlinks des hitobito-Hinweises `.hitobito-managed-link`. Kleine Symbole wie die Fragezeichen-Hilfe (`help-popover-trigger`) bleiben sichtbar klein, ihre Trefferfläche ist ein unsichtbares `::before` in `--touch-target`-Grösse. Die Regeln stehen gesammelt am Ende von `globals.css` (bzw. in `styles/inbox.css`); der Checker (`touch-ziel`) meldet, wenn einem Baustein `min-height`/`min-width: var(--touch-target)` fehlt. Neue Fingerziele nehmen das Token, keine 44 px als Literal. Ausgenommen ist die Plattform-Admin-Konsole (`.admin-frame`, Desktop-Werkzeug).
- **Symbole der Einstellungs-Navigation:** jeder Menüpunkt hat ein eigenes Symbol aus `components/ui/nav-icons.tsx` (24er-Raster, Strich 1.75, runde Enden, `currentColor`, `aria-hidden`), kein Symbol doppelt (Ausnahme: dieselbe Seite in Seitenleiste und Einstellungen). Neuer Menüpunkt in `app-shell-nav.ts` = eigenes Symbol, nicht ein bestehendes wiederverwenden. Vorlage: Design c4b6e59fe9a5 «Einstellungen Symbole».
- **Tastenkürzel** nie fest als «Ctrl+K» oder «Strg+Z» beschriften: auf Mac, iPhone und iPad heisst die Taste ⌘. Texte bekommen einen Platzhalter (`"Rückgängig ({shortcut})"`), die Komponente füllt ihn mit `useShortcutLabel()("Z")` aus `@/lib/search/shortcuts` (Apple `⌘Z`, sonst `Strg+Z`/`Ctrl+Z` je Sprache); nur der Tastenname allein: `useModifierLabel()`. Der Checker meldet feste Kürzel in Übersetzungen (`kuerzel`). Neue Kürzel nur über die Registry `lib/keyboard/registry.ts` + `useShortcut` (erkennt Strg und ⌘, Layouts, Eingabefelder, Dialoge; erscheint in der Hilfe «?»).
- **Tastaturvertrag:** Jeder Baustein in Abschnitt 4 hat einen (Tabelle in `design/KEYBOARD_ACCESSIBILITY.md` Abschnitt 2); ein neuer gemeinsamer Baustein braucht einen, mit Test. Klickbare Zeilen behalten einen Knopf/Link in der Zeile (`button.table-row-link`), Drag-and-Drop hat eine Tastatur-Alternative (`ReorderButtons`), Hover-Aktionen erscheinen auch bei `:focus-within`. `python3 scripts/check-keyboard-a11y.py` prüft das mit.

## 10. Arbeitsablauf bei UI-Änderungen

1. Bestehenden Baustein (Abschnitt 4) oder eine ähnliche Seite suchen und **deren Struktur übernehmen**.
2. Neue Optik als Klasse (Tokens verwenden), Klassennamen mit Feature-Präfix (`finance-…`): bereichsübergreifende Bausteine in `frontend/app/globals.css`, alles, was nur eine Route oder wenige Routen brauchen, in `frontend/app/styles/<bereich>.css`. Diese Dateien importiert nur das Layout der jeweiligen Route, damit nicht jede Seite das ganze CSS lädt. Wird eine Klasse aus einem Bereich neu auch anderswo verwendet: Regel nach `globals.css` verschieben oder das Bundle dort importieren. `python3 scripts/check-css-scopes.py` prüft das über den Importgraphen (läuft mit `check-design-rules.py`). Stile eines Dialogs oder einer Ansicht, die erst beim Öffnen per `import()`/`next/dynamic` nachlädt, importiert die Komponente selbst (`import "@/app/styles/<name>.css"`, z. B. `todos-dialogs.css`, `protocol-mobile.css`): sie laden erst mit ihr. Layout-CSS lädt Next.js auch beim Vorladen eines Links in der Seitenleiste mit, also auf fast jeder Seite (Fund 1.16.0: `todos.css` über «Meine Aufgaben»); Layouts von Seitenleisten-Zielen darum schlank halten.
3. `python3 scripts/check-design-rules.py` und `python3 scripts/check-keyboard-a11y.py` ausführen und alle Meldungen beheben; Bedienung einmal nur mit Tastatur durchgehen (Checkliste `design/KEYBOARD_ACCESSIBILITY.md` Abschnitt 8).
4. Typecheck und Tests: auf dem Host gibt es kein Node, daher im Container: `docker compose exec frontend node_modules/.bin/tsc --noEmit` und `docker compose exec frontend node_modules/.bin/vitest run`.
5. Bei sichtbaren Änderungen Light **und** Dark bei 1440 und 390 px ansehen (Playwright-Screenshot gegen den E2E-Stack, `scripts/e2e.sh up`).
6. Token geändert → `./scripts/sync-design-tokens.sh`.

Regel unklar oder Wert fehlt? Nächstliegende Stufe nehmen und im Commit erwähnen. Kein Sonderwert.

## 11. Plattform-Admin (Konsole)

- Seiten liegen unter `frontend/app/admin/(console)/` und liefern nur ihren Inhalt; die Shell
  (`components/ui/admin-shell.tsx`) mountet das Layout einmal. Neue Seite = Eintrag in
  `components/ui/admin-shell-nav.ts` (Bereich, Icon aus `admin-nav-icons.tsx`, `ownerOnly`, wenn die Daten
  `require_admin_owner` verlangen) und Übersetzung `adminShell.nav.*`; Sidebar, Brotkrumen und Ctrl+K
  folgen daraus.
- Kennzahlen als `StatTile`, Status als `HealthBadge` (Text + Punkt, nie nur Farbe), Zeitraum mit
  `TimeRangeTabs`, Verläufe mit `Sparkline` oder Recharts (lazy, Farben aus `lib/constants/chart-colors.ts`).
  Jedes Diagramm hat eine Tabellenalternative («Daten als Tabelle») und eine Zusammenfassung über
  `aria-describedby`.
- Ctrl+K: `components/search/command-palette.tsx` ist der gemeinsame Baustein (Mandant und Admin); Treffer
  mit Personendaten nie in «Zuletzt geöffnet» speichern, Suchbegriffe nur im Request-Body.
- Filter, Sortierung und Tabs stehen in der URL (nur IDs und Codes, keine Namen von Personen oder
  E-Mails); Bereichs-CSS in `app/styles/admin-<bereich>.css`.
- Tabellen mit Server-Pagination nutzen `useServerTable` (`lib/admin/use-server-table.ts`: URL-Sync,
  Debounce, Abbruch; Freitext nur mit `syncTextToUrl`, nie bei Personendaten) und optional die
  Spaltenwahl `ColumnPicker`/`useColumnVisibility` (`components/admin/column-picker.tsx`, localStorage).
  Mandanten werden nie als ganze Liste geladen: `TenantPicker` (`SearchableSelect` mit `loadOptions`).
- Verläufe mit `MetricHistory` (`components/admin/metric-history.tsx`): Diagramm, Zusammenfassung und
  Tabellenalternative in einem.
- Kennzahlen direkt über einer Tabelle (Jobs, Domains, Uploads, Zustellung, Fehler): `StatTile` in
  `<section className="admin-kpi-row" aria-label="…">` (`app/styles/admin.css`). Die Zahlen gelten für
  alle Zeilen, nicht für den gesetzten Filter. Ein gesetzter Filter bekommt einen eigenen leeren Zustand
  («Keine … für diese Auswahl»), damit er nicht wie «es gibt nichts» aussieht.
