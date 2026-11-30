#!/usr/bin/env bash
# Erzeugt die gehashten Python-Lockdateien aus den direkten Abhängigkeiten (Security-Audit G-07):
#   <dienst>/requirements.in      -> <dienst>/requirements.txt      (Image, CI, pip-audit)
#   <dienst>/requirements-dev.in  -> <dienst>/requirements-dev.txt  (Test-Image, CI-Tests)
# Jede Zeile der Lockdateien trägt Version und SHA-256 aller Distributionen; die Dockerfiles
# installieren mit `pip install --require-hashes`, ein ausgetauschtes Paket bricht den Build ab.
#
# Aufruf nach jeder Änderung an einer requirements*.in (Update, neues Paket):
#   ./scripts/lock-python-deps.sh            # alle Dienste
#   ./scripts/lock-python-deps.sh backend    # nur ein Verzeichnis
#
# Bereits gelockte Versionen bleiben stehen (uv nimmt die vorhandene Lockdatei als Vorgabe); neue
# transitive Pakete kommen nur dazu, wenn eine direkte Abhängigkeit sie verlangt. Alles auf die
# neuesten Versionen heben: LOCK_UPGRADE=1 (danach volle Testsuiten, wie bei jedem Update).
# Läuft im gepinnten uv-Container (keine lokale Python-Installation nötig, braucht PyPI-Zugriff).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UV_IMAGE="ghcr.io/astral-sh/uv:0.13.8-python3.14-trixie-slim@sha256:81a1340fea1e72ad4a8e9a016128b0c61041cf182ea49fd788023e52842bc147"
# Untergrenze aller Images/CI-Läufe (backend 3.14, übrige 3.15); --universal hält die Marker.
PYTHON_VERSION="3.14"
SERVICES=(backend abgabebox-backend photo-analysis-worker docs-site)

if [ "$#" -gt 0 ]; then
  SERVICES=("$@")
fi

upgrade_args=()
if [ "${LOCK_UPGRADE:-0}" = 1 ]; then
  upgrade_args=(--upgrade)
fi

compile() {
  local service="$1" source="$2" target="$3"
  echo "==> $service: $source -> $target"
  docker run --rm --network bridge \
    --user "$(id -u):$(id -g)" \
    -e UV_CACHE_DIR=/tmp/uv-cache -e UV_NO_CONFIG=1 \
    -v "$REPO_DIR/$service:/work" -w /work \
    --entrypoint uv "$UV_IMAGE" pip compile \
      --quiet --universal --python-version "$PYTHON_VERSION" \
      --generate-hashes \
      --no-emit-index-url "${upgrade_args[@]}" \
      --output-file "$target" "$source"
}

for service in "${SERVICES[@]}"; do
  [ -f "$REPO_DIR/$service/requirements.in" ] || {
    echo "Keine $service/requirements.in gefunden." >&2
    exit 1
  }
  compile "$service" requirements.in requirements.txt
  if [ -f "$REPO_DIR/$service/requirements-dev.in" ]; then
    compile "$service" requirements-dev.in requirements-dev.txt
  fi
done
