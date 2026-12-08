# Regeln: Tastaturbedienung

Verbindlich. Aus CLAUDE.md ausgelagert (wird bei UI-Arbeit gelesen).

## Tastaturbedienung (verbindlich)

Details, Bausteinverträge und Checkliste: `design/KEYBOARD_ACCESSIBILITY.md`, Befunde: `KEYBOARD_AUDIT.md`.
Bei **jeder** neuen oder geänderten interaktiven Oberfläche ohne ausdrückliche Nachfrage prüfen und
im selben Change sicherstellen:

- Alles ohne Maus bedienbar: Tab-Reihenfolge logisch, Enter/Leertaste/Escape/Pfeile wie im
  Bausteinvertrag, sichtbarer Fokus, nichts Unsichtbares im Tab-Fluss, keine Falle. Aktionen auf
  `onClick` (nie nur `onPointerDown`/`onMouseDown`), klickbare Fläche = `<button>`/`<a>`,
  Drag-and-Drop nur mit Tastatur-Alternative (`ReorderButtons` bzw. Alt+Pfeil).
- Gemeinsame Bausteine statt Nachbau (`Modal`, `useConfirm`, `Popover`/`ActionMenu`,
  `SearchableSelect`, `Tabs` …); eigene Overlays nur mit `lib/a11y`-Hilfen.
- Neue Tastenkürzel nur über die Registry `frontend/lib/keyboard/registry.ts` + `useShortcut`
  (Übersetzung in allen Sprachen, erscheint automatisch in der Hilfe «?»); kein eigener
  `keydown`-Listener auf `window`/`document`.
- Tests: Tastaturvertrag in Vitest (Verhalten, nicht Handler), neuer Workflow mit Tastaturschritt
  in Playwright. `python3 scripts/check-keyboard-a11y.py` muss `Tastatur-Regeln: ok` melden
  (Hook, Pre-Commit, CI; Altbestand in `scripts/keyboard-a11y-baseline.json` nur verkleinern).
  Ausnahme nur begründet mit `a11y-ok: <Begründung>` in derselben Zeile.
