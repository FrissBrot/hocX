#!/usr/bin/env bash
# Registriert den Merge-Treiber «regen» fuer generierte Dateien im lokalen Klon (einmalig).
# Aequivalent zu:  git config merge.regen.driver "bash scripts/hooks/merge-regen.sh %A %P"
# (einfachste Variante ohne Hinweis: git config merge.regen.driver true)
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
git config merge.regen.name "generierte Dateien: ours, danach regen-all.sh"
git config merge.regen.driver "bash scripts/hooks/merge-regen.sh %A %P"
echo "Merge-Treiber 'regen' registriert (.gitattributes). Nach Merges mit generierten Dateien: ./scripts/regen-all.sh"
