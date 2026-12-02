#!/usr/bin/env bash
# Audit E-01 / Roadmap Q9: Regressionstest der Docker-Socket-Proxys (docker-socket-proxy fürs
# Backend, traefik-socket-proxy für Traefik). Startet je Proxy einen Wegwerf-Container mit demselben
# Image und denselben Umgebungsvariablen wie im Release-Stack (aus docker-compose.release.yml +
# docker-compose.traefik.yml mit .env.prod.example), ohne Netz (--network none) - nie gegen eine
# laufende Instanz. Die Anfragen laufen per `docker exec` im Proxy selbst gegen 127.0.0.1:2375.
#
# Prüft: was Backend (/admin/system: containers/json, inspect, stats) und Traefik (events, version)
# brauchen, antwortet 200 (Ereignisse nur beim Traefik-Proxy); Dateien (archive), Logs, Export, exec und alle schreibenden Aufrufe sowie
# nicht freigegebene Bereiche (images, volumes, secrets, info, ...) antworten 403. Schlägt fehl,
# sobald ein Image-Update oder ein geänderter Schalter einen dieser Pfade öffnet.
#
# Lokal: `bash scripts/tests/test_socket_proxy_live.sh` (braucht nur Docker und das Proxy-Image).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_DIR"

SUFFIX="$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
NAME="hocx-sockproxy-test-$SUFFIX"
STARTED=()

cleanup() {
  for container in "${STARTED[@]}"; do
    docker rm -f "$container" > /dev/null 2>&1 || true
  done
}
trap cleanup EXIT

fail() {
  echo "FEHLER: $*" >&2
  exit 1
}

# Je Proxy eine Zeile "<dienst> <image> <VAR=wert>…" aus der aufgelösten Release-Konfiguration
proxy_lines="$(docker compose --env-file .env.prod.example -f docker-compose.release.yml -f docker-compose.clamav.yml \
  -f docker-compose.traefik.yml config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
proxies = sorted(name for name in services if name.endswith("socket-proxy"))
assert proxies == ["docker-socket-proxy", "traefik-socket-proxy"], proxies
for name in proxies:
    env = services[name].get("environment") or {}
    print(name, services[name]["image"], *(f"{key}={value}" for key, value in sorted(env.items())))
')"

# status <container> <methode> <pfad> -> HTTP-Status (busybox wget meldet ihn in der Kopfzeile)
status() {
  local container="$1" method="$2" path="$3" post=()
  [ "$method" = POST ] && post=(--post-data '{}' --header 'Content-Type: application/json')
  docker exec "$container" wget -S -q -T 10 -O /dev/null "${post[@]}" "http://127.0.0.1:2375$path" 2>&1 \
    | awk '/HTTP\/1\.[01] [0-9]+/ {for (i = 1; i <= NF; i++) if ($i ~ /^HTTP\//) {print $(i + 1); exit}}' || true
}

expect() {
  local container="$1" proxy="$2" want="$3" method="$4" path="$5" got
  got="$(status "$container" "$method" "$path")"
  [ "$got" = "$want" ] || fail "$proxy: $method $path -> ${got:-keine Antwort} statt $want"
}

while read -r proxy image env_pairs; do
  container="$NAME-$proxy"
  env_args=()
  for pair in $env_pairs; do env_args+=(-e "$pair"); done
  # Wie im Release: read-only, ohne Capabilities, Socket nur lesend eingebunden
  docker run -d --name "$container" --network none --read-only --tmpfs /run --cap-drop ALL \
    --security-opt no-new-privileges:true --memory 64m \
    -v /var/run/docker.sock:/var/run/docker.sock:ro "${env_args[@]}" "$image" > /dev/null
  STARTED+=("$container")

  ready=false
  for _ in $(seq 1 40); do
    if [ "$(status "$container" GET /_ping)" = 200 ]; then ready=true; break; fi
    sleep 0.5
  done
  $ready || fail "$proxy nicht bereit: $(docker logs "$container" 2>&1 | tail -n 5)"

  id="$(docker inspect --format '{{.Id}}' "$container")"

  # Freigegeben (Bedarf von Backend bzw. Traefik)
  for path in /_ping /version /containers/json "/containers/$id/json" "/containers/$id/stats?stream=false"; do
    expect "$container" "$proxy" 200 GET "$path"
  done
  # Ereignisse: nur Traefik braucht sie (Docker-Provider). Das Image gibt sie ohne Angabe frei
  # (Vorgabe EVENTS=1), der Backend-Proxy schaltet sie seit 1.9.1 ab (EVENTS=0, Nebenbefund Q9).
  case "$proxy" in
    traefik-socket-proxy) expect "$container" "$proxy" 200 GET "/events?since=0&until=1" ;;
    *) expect "$container" "$proxy" 403 GET "/events?since=0&until=1" ;;
  esac

  # Gesperrt: Dateien, Logs, Export anderer Container und nicht freigegebene Bereiche
  for path in "/containers/$id/archive?path=/etc/hostname" "/containers/$id/logs?stdout=1&stderr=1" \
    "/containers/$id/export" /images/json /volumes /networks /secrets /configs /info /system/df \
    /services /tasks /nodes /plugins /distribution/x/json; do
    expect "$container" "$proxy" 403 GET "$path"
  done
  # Gesperrt: jede Änderung (POST=0), insbesondere exec, start/stop und Anlegen
  for path in "/containers/$id/exec" "/containers/$id/stop" "/containers/$id/kill" "/containers/$id/restart" \
    /containers/create /build /images/create "/containers/$id/attach"; do
    expect "$container" "$proxy" 403 POST "$path"
  done
done <<< "$proxy_lines"

echo "socket proxy live tests: ok"
