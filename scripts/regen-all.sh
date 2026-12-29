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
run python3 scripts/sync-platform-roles.py
# Hilfe-Landkarte und Doku-Index des KI-Assistenten (help/map.json, docs-site/docs/benutzer)
run python3 scripts/sync-help-map.py
# 4. Texte: PDF-Texte ins Backend, Laendernamen (CLDR aus Node)
run python3 scripts/sync-document-i18n.py
if command -v node >/dev/null 2>&1; then
  run node scripts/sync-country-names.mjs
else
  echo "==> node fehlt: sync-country-names.mjs uebersprungen" >&2
fi
# 5. Gemeinsamer Backend-Code fuer Abgabebox und Foto-Worker (Objektspeicher, Scanner, Video, ...)
run bash scripts/sync-objstore-client.sh
# 6. Website: Release-Zusammenfassungen, Sicherheitsseite und Roadmap (lesen CHANGELOG.md/changelog.d)
run python3 scripts/sync-website-content.py
run python3 scripts/check-security-claims.py
run python3 scripts/sync-roadmap.py

echo "Generierte Dateien neu erzeugt."
