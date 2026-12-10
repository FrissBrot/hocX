#!/bin/sh
# Führt die E2E-Suite in Phasen aus (siehe TAIL_PROJECTS in playwright.config.ts):
#   1. main  - alles ausser dem Nachlauf (parallel, wie bisher)
#   2. je Nachlauf-Projekt ein eigener Aufruf, nacheinander
# Jede Phase läuft unabhängig vom Ergebnis der vorigen: ein rotes Spec in «chromium» lässt die
# Projekte des Nachlaufs nicht mehr als «did not run» ausfallen. Der Exit-Status ist 1, sobald
# irgendeine Phase rot war. Aufruf aus frontend/ (scripts/e2e.sh), Umgebung wie für `playwright test`.
# Die Liste muss TAIL_PROJECTS in playwright.config.ts entsprechen (die Konfiguration lehnt
# unbekannte Namen ab).
TAIL_PROJECTS="tenant-sessions tenant-wide tenant-quota tenant-packages tenant-claude tenant-nonprofit security-spraying"

status=0
E2E_PHASE=main E2E_OUTPUT_DIR=test-results/playwright E2E_REPORT_DIR=playwright-report \
  npm run test:e2e -- --pass-with-no-tests || status=1
for project in $TAIL_PROJECTS; do
  # Ohne Specs in diesem Shard (die Nachlauf-Specs liegen im letzten) ist das kein Fehler.
  E2E_PHASE="tail:$project" E2E_OUTPUT_DIR="test-results/playwright-$project" E2E_REPORT_DIR="playwright-report-$project" \
    npm run test:e2e -- --pass-with-no-tests || status=1
done
exit $status
