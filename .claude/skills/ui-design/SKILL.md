---
name: ui-design
description: Verbindliche hocX-Regeln für jede Änderung an Oberflächen in frontend/ oder abgabebox-frontend/ – Design (Bausteine, Tokens, Buttons, Modals, Datum/Uhrzeit), Tastaturbedienung und i18n/Übersetzungen. Einsetzen vor jeder UI-, CSS-, Komponenten- oder Textänderung (TSX, CSS, messages/*.json), auch bei kleinen Fixes.
---

# UI-Änderung in hocX

Vor dem ersten Edit diese Regeln lesen (verbindlich, CI prüft sie):

1. `design/DESIGN.md` – Bausteine, Tokens, Buttons, Dropdown-Entscheidungsbaum, Datum/Uhrzeit, Modals.
2. `docs/rules/keyboard.md` und bei neuen Bausteinen `design/KEYBOARD_ACCESSIBILITY.md`.
3. `docs/rules/i18n.md` – jeder sichtbare Text als Key in allen Sprachen.

Vor dem Commit:
`python3 scripts/check-design-rules.py`, `python3 scripts/check-keyboard-a11y.py`,
`python3 scripts/check-i18n-completeness.py`, `python3 scripts/check-i18n-hardcoded-text.py`,
`python3 scripts/check-i18n-key-resolution.py`, `python3 scripts/check-terminology.py` – alle «ok».
Typecheck/Vitest im Container (siehe CLAUDE.md «Prüfen»); sichtbare Änderungen Light und Dark, 1440 und 390 px.
