#!/usr/bin/env bash
# Erzeugt ALLE generierten Dateien neu, in der richtigen Reihenfolge (Quellen zuerst).
#
#   ./scripts/regen-all.sh
#
# Generierte Dateien werden nie gemerged und nie von Hand bearbeitet (.gitattributes:
# linguist-generated + merge=regen): nach einem Merge/Rebase mit Konflikten in solchen Dateien
# einfach dieses Skript laufen lassen und das Ergebnis committen. Die CI fuehrt es ebenfalls aus
# und verlangt danach einen sauberen Arbeitsbaum (Schritt «Generierte Dateien aktuell»).
#
# Nicht enthalten (brauchen die Backend-Abhaengigkeiten bzw. eine laufende Umgebung):
#   scripts/sync-objstore-client.sh             (Kopie in abgabebox-backend weicht ab, siehe unten)
#   scripts/update-document-studio-fixtures.sh  (frontend/lib/documents/test/studio-catalog.generated.json)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

run() {
  echo "==> $*"
  "$@" >/dev/null
}

# 1. Sprachen: Quelle fuer alles Weitere (i18n/locales.json)
run python3 scripts/sync-i18n-config.py
# 2. Design-Tokens (Quelle design/tokens.css) -> App-Kopien; Typst-Tokens bauen darauf auf
run bash scripts/sync-design-tokens.sh
run python3 scripts/sync-document-tokens.py
# 3. Kataloge aus permissions/*.json und element-types/ (Berechtigungen vor der Rechte-Uebersicht)
run python3 scripts/sync-element-types.py
run python3 scripts/sync-permission-catalog.py
run python3 scripts/sync-feature-catalog.py
run python3 scripts/sync-dashboard-catalog.py
run python3 scripts/sync-recovery-kit-catalog.py
run python3 scripts/sync-route-permissions.py
# 4. Texte: PDF-Texte ins Backend, Laendernamen (CLDR aus Node)
run python3 scripts/sync-document-i18n.py
if command -v node >/dev/null 2>&1; then
  run node scripts/sync-country-names.mjs
else
  echo "==> node fehlt: sync-country-names.mjs uebersprungen" >&2
fi
# 5. (bewusst nicht enthalten) scripts/sync-objstore-client.sh: die Kopie in abgabebox-backend ist
#    bereits abgewichen (video_container.py) und wird weder in der CI geprueft noch hier angefasst -
#    das waere eine inhaltliche Aenderung. Einzeln mit --check pruefen.
# 6. Website: Release-Zusammenfassungen und Sicherheitsseite (lesen CHANGELOG.md/changelog.d)
run python3 scripts/sync-website-content.py
run python3 scripts/check-security-claims.py

echo "Generierte Dateien neu erzeugt."
