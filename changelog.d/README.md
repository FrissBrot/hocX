# Changelog-Fragmente

Jede Änderung legt ihren Changelog-Eintrag als eigene Datei `changelog.d/<slug>.md` an, statt
`CHANGELOG.md` zu bearbeiten. So kollidieren parallele Branches nicht mehr. `<slug>` ist ein kurzer,
sprechender Name (`abgaben-zaehler`, `fix-upload-abbruch`).

## Format

```markdown
---
rubrik: Neu
---
- **Titel.** Text des Eintrags in Markdown, wie bisher im CHANGELOG.
```

Statt Frontmatter genügt als erste Zeile eine Überschrift `### Neu`.

Erlaubte Rubriken, in dieser Reihenfolge im veröffentlichten Abschnitt:
`Wichtig beim Update`, `Neu`, `Geändert`, `Entfernt`, `Behoben`, `Sicherheit`.
Der Rest der Datei ist der Eintrag und darf nicht leer sein. Pro Änderung eine Datei; mehrere
Einträge derselben Rubrik gehören als Aufzählung in dieselbe Datei.

## Benutzerdoku

Neue Funktion (Fragment «Neu») → Benutzerdoku unter `docs-site/docs/benutzer/` im selben Change
nachführen. Braucht eine «Neu»-Funktion keine Doku, steht im Fragment eine Zeile
`Doku: nicht nötig – <Grund>`. `python3 scripts/check-docs-updated.py --base origin/main` warnt sonst
(`::warning::`, Exit 0); in der CI läuft es als nicht blockierender Schritt.

## Werkzeug

```bash
python3 scripts/changelog-assemble.py --preview                # zusammengesetzter [Unveröffentlicht]-Abschnitt
python3 scripts/changelog-assemble.py --check                  # Fragmente prüfen (CI)
python3 scripts/changelog-assemble.py --release X.Y.Z [--date JJJJ-MM-TT]
```

`--release` schreibt `## [X.Y.Z] - Datum` oben in `CHANGELOG.md` und löscht die Fragmente
(nur mit ausdrücklichem `--release`, im Release-Commit). `## [Unveröffentlicht]` in `CHANGELOG.md`
bleibt leer. Ein Stand mit Fragmenten in `changelog.d/` ist kein Release-Kandidat.
Website-Hinweise («neue Funktionen») und die Release-Notes lesen aus den Fragmenten bzw. dem
veröffentlichten Abschnitt; der Text wird nur hier gepflegt.
