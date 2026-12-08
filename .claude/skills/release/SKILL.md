---
name: release
description: hocX-Release von Start bis Testimage durchführen – Integrationsbranch release/x.y-int ab main, Pakete seriell einreihen, Migrationskette und Lock-IDs ordnen, Changelog-Fragmente zusammensetzen, Website/Sicherheitsseite nachführen, PR + CI, Merge, Testimage bauen, Stand festhalten. Einsetzen bei «Release starten», «1.x integrieren», «Testimage bauen», «x.y.z fertig machen» oder wenn mehrere Feature-Branches zu einer Version zusammengeführt werden.
---

# Release durchführen

Ablauf, wie er sich bis 1.13 bewährt hat, plus die Lehren daraus. Promotion nach Prod, Git-Tag und
GitHub-Release macht **immer der Nutzer** (Workflow `release.yml`, Eingabe `DEPLOY`). Du lieferst bis
zum geprüften Testimage.

## Regeln

- **Features nur in x.y.0**, Patch-Releases (x.y.z) enthalten nur Fixes. Feature gefunden, das in einen
  Patch rutschen soll → nachfragen, in die nächste x.y.0 verschieben.
- **Integrationsbranch ab Tag 1**: `release/<version>-int` ab `origin/main`, Worktree unter
  `/docker/.worktrees/integrate-<version>`. Pakete laufend dort einreihen, nicht alle am Schluss.
- **Seriell**: höchstens 2 Pakete gleichzeitig in Arbeit. Je Paket zuerst kurze Design-/Code-Prüfung, alle
  offenen Fragen in **einer** Umfrage an den Nutzer, dann **ein** Bau-Auftrag mit allen Entscheiden.
- **Agenten**: Routine (Integration, i18n, Test-Fixes, Doku) mit den Agenten `integrator`, `i18n-worker`,
  `test-fixer` (Sonnet). Architektur, Sicherheit und schwierige Fehler selbst bzw. mit Opus.
  Agentenberichte knapp: SHA, Ergebnis, offene Fragen.
- **CI testet, nicht lokal**: lokal nur gezielte Tests der geänderten Bereiche. Die volle Backend- und
  E2E-Suite läuft in der CI des PRs. Flaky E2E dauerhaft stabilisieren, nicht neu starten.
- Nie `docker compose up` nackt auf Prod/Test-Host; dort nur `scripts/deploy.sh`.
- Grosse Ausgaben (CI-Logs, Suiten, Diffs) über den MCP `context-compress`, Codesuche über `context-engine`.

## Ablauf

### 1. Start
1. `git fetch origin`; Version festlegen (x.y.0 oder x.y.z), Umfang aus Roadmap-Doc und
   `audit-reports/plans/` mit dem Nutzer bestätigen.
2. `git worktree add -b release/<v>-int /docker/.worktrees/integrate-<v> origin/main`.
3. Draft-PR `release/<v>-int` → `main` früh öffnen, damit die CI jedes Einreihen prüft.
4. Memory `current-state.md` überschreiben: Version, Integrationsbranch, geplante Pakete.

### 2. Pakete einreihen (je Paket)
1. Paket-Branch auf aktuellen `release/<v>-int` rebasen (nicht auf main).
2. **Migrationen** nie von Hand nummerieren: `python3 scripts/new-migration.py <slug> [--title …]` vergibt die
   nächste Nummer (10er-Schritte), setzt `down_revision` auf den Head und legt das Deploy-Testgerüst an.
   Kollidieren zwei Pakete (CI `scripts/check-migration-chain.py` meldet zweiten Head), die spätere Migration
   neu mit dem Skript anlegen/umhängen.
3. **Lock-IDs** nur im Register `backend/app/core/lock_ids.py` (Namensräume 9091000xx, Job-Locks 2026000xx);
   nächste freie eintragen, Konstante importieren. `scripts/check-lock-ids.py` (CI) verbietet Doppelte und
   Literale ausserhalb des Registers (Job-Regeln: `docs/rules/backend-errors-jobs.md`).
4. **Konflikte in generierten Dateien** (`.gitattributes` `merge=regen`) nie von Hand lösen:
   `./scripts/regen-all.sh`, Ergebnis committen. Einmal je Klon `./scripts/hooks/setup-merge-driver.sh`.
5. **Changelog**: jedes Paket bringt ein Fragment `changelog.d/<slug>.md` mit (Rubrik Wichtig beim Update /
   Neu / Geändert / Behoben / Sicherheit); `CHANGELOG.md` nicht anfassen. Prüfen: `python3 scripts/changelog-assemble.py --check`.
6. Security-Review (Agent `security-reviewer`) bei Auth, Mandantenzugriff, öffentlichen Endpunkten,
   Uploads, Migrationen oder Secrets.
7. Merge in `release/<v>-int`, push, CI des Draft-PRs abwarten.

### 3. Migrationstest (Pflicht bei neuen Migrationen)
Der Test bildet den echten Deploy ab: **eine Transaktion** über alle Migrationen der Version, mit Daten in
allen berührten Tabellen (Gerüst von `new-migration.py`, Helfer `backend/tests/migration_deploy.py`;
Vorbild `backend/tests/test_migration_1_13_chain.py`). Lehre aus 1.13.1
(r113/r114 kaputt): `ENABLE/DISABLE TRIGGER` auf Tabellen mit verzögerten Constraint-Triggern braucht vorher
`SET CONSTRAINTS <trigger> IMMEDIATE`. Das test-migrations-Image backt Migrationen ein → neu bauen.

### 4. Abschluss
1. Changelog: `python3 scripts/changelog-assemble.py --preview` prüfen (fehlt «Wichtig beim Update» bei neuen
   Env-Variablen, einmaligen Jobs oder manuellen Schritten? → Fragment ergänzen), dann im Release-Commit
   `python3 scripts/changelog-assemble.py --release <v> --date <YYYY-MM-DD>` (schreibt den Abschnitt in
   `CHANGELOG.md`, löscht die Fragmente; ohne leeres `changelog.d/` ist der Stand kein Release-Kandidat).
2. x.y.0: `website/content/<x.y.0>.json` ohne `"draft"`, dann `python3 scripts/sync-website-content.py`.
3. Generierte Dateien neu erzeugen: `./scripts/regen-all.sh` (CI-Schritt «Generierte Dateien aktuell» verlangt
   danach einen sauberen Arbeitsbaum).
4. Sicherheitsseite und Register nachführen, wenn Sicherheitsrelevantes geändert hat (jede Aussage mit Beleg;
   offene Lücken öffentlich nur allgemein).
5. Website-/Release-Text dem Nutzer zur Freigabe vorlegen.
6. PR auf «ready», CI muss vollständig grün sein (Required Checks inkl. «backend-rls (RLS-Testmodus, Teilmenge)»).
7. Nach Nutzer-OK mergen.

### 5. Testimage
1. `gh workflow run build-test-images.yml --ref main`; Run beobachten (Log über context-compress).
2. Tag-Schema: `test-<YYYYMMDD>-<sha7>-r<NNN>` (laufende Nummer).
3. Dem Nutzer melden: Version, main-SHA, Testimage-Tag, Abschnitt «Wichtig beim Update».
4. Abnahme auf dem Test-Host macht der Nutzer bzw. die Skill `testhost-abnahme`.

### 6. Festhalten (immer)
- Memory `current-state.md` überschreiben (Release-Stand, Kandidat, offene Punkte).
- Eintrag am Ende von `release-log.md` anhängen.
- Roadmap-Doc (intern) und öffentliche Roadmap nachführen.
- Gemergte Branches aufräumen: `/docker/scripts/git-cleanup.sh` (Probelauf, dann `--apply`).
