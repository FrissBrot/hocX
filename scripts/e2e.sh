#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ACTION="${1:-all}"
ENV_FILE="$REPO_DIR/.env.e2e.example"

# Mehrere E2E-Stacks auf einem Host (HOCX_STACK_SLOT, gesetzt von /docker/audit-reports/_stack.sh;
# Standard 0): eigenes Compose-Projekt (Container, Netze, Volumes), eigene Host-Ports (+10 je Slot)
# und eigener Speicherordner. Slot 0 entspricht genau dem bisherigen Stack (hocx-e2e, 13000 …).
# Zwei Slots desselben Worktrees gleichzeitig teilen sich frontend/.next-e2e - nicht vorgesehen.
SLOT="${HOCX_STACK_SLOT:-0}"
if [[ ! "$SLOT" =~ ^[0-9]$ ]]; then
  echo "HOCX_STACK_SLOT=$SLOT: erwartet 0-9" >&2
  exit 2
fi
PORT_OFFSET=$((SLOT * 10))
PROJECT=hocx-e2e
STORAGE_DIR=storage-e2e
if [[ "$ACTION" == admin-live ]]; then
  # Eigenes Projekt (Netze, Volumes) neben einem E2E-Stack desselben Slots; Ports wie dieser Slot
  PROJECT=hocx-admlive
  STORAGE_DIR=storage-admlive
fi
if [[ "$SLOT" != 0 ]]; then
  PROJECT="$PROJECT-s$SLOT"
  STORAGE_DIR="$STORAGE_DIR-s$SLOT"
fi
# Compose bevorzugt exportierte Variablen vor der --env-file (docker-compose.e2e.yml liest die Ports).
export E2E_FRONTEND_PORT=$((13000 + PORT_OFFSET))
export E2E_ABGABEBOX_FRONTEND_PORT=$((13001 + PORT_OFFSET))
export E2E_BACKEND_PORT=$((18000 + PORT_OFFSET))
export E2E_ABGABEBOX_BACKEND_PORT=$((18001 + PORT_OFFSET))
export E2E_CONNECTOR_PORT=$((18100 + PORT_OFFSET))
export E2E_DB_PORT=$((55432 + PORT_OFFSET))
export E2E_ADMIN_LIVE_PORT=$((18443 + PORT_OFFSET))
export HOCX_STORAGE_PATH="./$STORAGE_DIR"
export NEXT_PUBLIC_API_URL="http://127.0.0.1:$E2E_FRONTEND_PORT"
# Frontend als Produktions-Build (docker-compose.e2e.yml, frontend/scripts/e2e-start.sh); 1 = Build
# liegt schon in frontend/.next-e2e (CI-Artefakt des Jobs e2e-build), nur starten.
export E2E_FRONTEND_PREBUILT="${E2E_FRONTEND_PREBUILT:-0}"
FRONTEND_URL="http://127.0.0.1:$E2E_FRONTEND_PORT"
ABGABEBOX_URL="http://127.0.0.1:$E2E_ABGABEBOX_FRONTEND_PORT"

DC=(docker compose -p "$PROJECT" --env-file "$ENV_FILE" -f "$REPO_DIR/docker-compose.yml" -f "$REPO_DIR/docker-compose.dev.yml" -f "$REPO_DIR/docker-compose.e2e.yml" --project-directory "$REPO_DIR")

# Objektspeicher-Secrets (lokales Garage-S3) stehen bewusst nicht in .env.e2e.example: Garage
# verlangt Hex-Werte, die der Secret-Scan zu Recht als Leak meldet. Sie werden pro Stack einmal
# erzeugt (Formate wie scripts/lib/env_migrate.sh) und mit dem Speicherordner in stop_stack verworfen.
# Compose bevorzugt exportierte Variablen vor der --env-file.
load_storage_secrets() {
  local secrets_file="$REPO_DIR/$STORAGE_DIR/.storage-secrets.env" key
  if [[ ! -f "$secrets_file" ]]; then
    mkdir -p "$REPO_DIR/$STORAGE_DIR"
    for key in STORAGE_CREDENTIALS_KEY CLOUD_IMPORT_TOKEN_KEY CONNECTIONS_SECRET_KEY GARAGE_RPC_SECRET GARAGE_ADMIN_TOKEN LOCAL_S3_ACCESS_KEY \
      LOCAL_S3_SECRET_KEY LOCAL_S3_ABGABEBOX_ACCESS_KEY LOCAL_S3_ABGABEBOX_SECRET_KEY \
      LOCAL_S3_PHOTO_WORKER_ACCESS_KEY LOCAL_S3_PHOTO_WORKER_SECRET_KEY; do
      case "$key" in
        *_ACCESS_KEY) printf '%s=GK%s\n' "$key" "$(openssl rand -hex 12)" ;;
        *) printf '%s=%s\n' "$key" "$(openssl rand -hex 32)" ;;
      esac
    done > "$secrets_file"
  fi
  set -a
  # shellcheck source=/dev/null
  . "$secrets_file"
  set +a
}

# wait_for_url <url> [sekunden]
wait_for_url() {
  local url="$1" timeout="${2:-180}" started=$SECONDS
  until curl --fail --silent "$url" >/dev/null 2>&1; do
    if (( SECONDS - started >= timeout )); then
      echo "Dienst nicht erreichbar nach ${timeout}s: $url" >&2
      return 1
    fi
    sleep 2
  done
}

# abgabebox-backend runs as the non-root uid 5001 (abgabebox-backend/Dockerfile), while a
# bind-mount source that doesn't exist yet gets created by Docker as root:root 755 - so the
# public upload's very first quarantine write ("Datei konnte nicht gespeichert werden", HTTP
# 500) failed. Create it up front, writable for that uid. This is only ever the throwaway e2e
# scratch tree (removed again in stop_stack); real deployments get 5001-group ownership from
# provision_deploy_user.sh / deploy.sh instead.
prepare_abgabebox_storage() {
  mkdir -p "$REPO_DIR/$STORAGE_DIR/abgabebox-uploads"
  chmod 0777 "$REPO_DIR/$STORAGE_DIR/abgabebox-uploads"
}

# ClamAV lädt beim ersten Start die Signaturen (frisches Volume nach `down --volumes`, mehrere
# Minuten). Bis clamd antwortet, bleibt jeder Upload in Quarantäne (scan_status "pending") -
# Upload-Specs scheiterten dann mit «ClamAV unreachable», Teilen-Seiten zeigten «0 Dateien».
# Der Healthcheck des Dienstes prüft nur alle 60 s, darum hier direkt clamdcheck.sh abfragen.
wait_for_clamav() {
  local timeout="${E2E_CLAMAV_TIMEOUT:-900}" started=$SECONDS
  until "${DC[@]}" exec -T clamav clamdcheck.sh >/dev/null 2>&1; do
    if (( SECONDS - started >= timeout )); then
      echo "ClamAV ist nach ${timeout}s nicht bereit (Signaturen nicht geladen?) - Uploads blieben in Quarantäne." >&2
      echo "Letzte Meldungen des Dienstes:" >&2
      "${DC[@]}" logs --tail 30 clamav >&2 || true
      return 1
    fi
    sleep 5
  done
  echo "ClamAV bereit nach $((SECONDS - started))s"
}

start_stack() {
  local started=$SECONDS
  prepare_abgabebox_storage
  mkdir -p "$REPO_DIR/frontend/.next-e2e"
  "${DC[@]}" up -d --build
  wait_for_url "http://127.0.0.1:$E2E_BACKEND_PORT/api/health"
  # Foto-Standorte: kleiner Ortsdatensatz statt Download (tests/fixtures/geo_places). Im job-worker
  # (Rolle hocx_geo über GEO_DATABASE_URL) - das Backend hat keine Owner-URL mehr (Security-Audit M1).
  "${DC[@]}" run --rm --no-deps -T job-worker python -m scripts.import_geo_places --fixture >/dev/null
  # Das Frontend baut beim Start (next build, einige Minuten), ausser E2E_FRONTEND_PREBUILT=1.
  if ! wait_for_url "$FRONTEND_URL/login" "${E2E_FRONTEND_TIMEOUT:-1200}"; then
    "${DC[@]}" logs --tail 60 frontend >&2 || true
    return 1
  fi
  wait_for_url "http://127.0.0.1:$E2E_ABGABEBOX_BACKEND_PORT/api/health"
  wait_for_url "$ABGABEBOX_URL/"
  wait_for_clamav
  seed_tenant_two_reader
  seed_platform_approver
  seed_platform_role_admins
  echo "E2E-Stack $PROJECT bereit nach $((SECONDS - started))s ($FRONTEND_URL)"
}

# Leser im zweiten Demo-Mandanten für die Mandantengrenz-Specs (authFiles.tenantTwo). Seit 1.5.1
# setzt das Admin-Panel keine Passwörter mehr; das Konto entsteht über die Admin-CLI im Container.
# Passwort zur Laufzeit erzeugt (SECURITY-RULES 5.1), nur in frontend/e2e/.auth (gitignored).
# Ein Zufallswert kann an der Passwortregel scheitern (Folge wie «abcde», dreimal dasselbe Zeichen,
# ein häufiges Wort oder ein Teil von Name/E-Mail, auch in Leetspeak) - dann neu würfeln.
seed_tenant_two_reader() {
  local file="$REPO_DIR/frontend/e2e/.auth/tenant-two-password" attempt output
  mkdir -p "$(dirname "$file")"
  for attempt in 1 2 3 4 5; do
    if [[ ! -s "$file" ]]; then
      printf 'Rl-%s-9a' "$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20)" > "$file"
    fi
    if output="$("${DC[@]}" exec -T backend python -m app.admin_cli create-user --tenant-name "Regional Workspace" \
      --email reader-regional@hocx.local --role reader --display-name "Regional Reader" < "$file" 2>&1)"; then
      printf '%s\n' "$output"
      return 0
    fi
    printf '%s\n' "$output" >&2
    if [[ "$output" != *password_weak* && "$output" != *password_leaked* ]]; then
      return 1
    fi
    echo "Testpasswort verworfen (Versuch $attempt), neuer Zufallswert" >&2
    : > "$file"
  done
  return 1
}

# Zweiter Owner für Vier-Augen-Freigaben (1.20, frontend/e2e/four-eyes.ts): Anlegen im Panel braucht
# selbst eine Freigabe, darum über die Admin-CLI (Server-Zugang). Passwort wie oben zur Laufzeit.
seed_platform_approver() {
  seed_platform_admin platform-approver owner "E2E Approver"
}

# Je ein Konto der Rollen Technik, Abrechnung und Support (1.20, frontend/e2e/admin-roles-120.spec.ts):
# über die Admin-CLI statt über das Panel, damit die Spec das Passkey-Budget des Owners nicht aufbraucht.
seed_platform_role_admins() {
  local role
  for role in technical billing customer_support; do
    seed_platform_admin "platform-${role//_/-}" "$role" "E2E ${role}" || return 1
  done
}

# seed_platform_admin <name> <rolle> <anzeigename>: Konto <name>@hocx.local, Passwort zur Laufzeit in
# frontend/e2e/.auth/<name>-password (gitignored); ein Zufallswert, der an der Passwortregel scheitert,
# wird neu gewürfelt.
seed_platform_admin() {
  local name="$1" role="$2" display="$3" file attempt output
  file="$REPO_DIR/frontend/e2e/.auth/${name}-password"
  mkdir -p "$(dirname "$file")"
  for attempt in 1 2 3 4 5; do
    if [[ ! -s "$file" ]]; then
      printf 'Ap-%s-7k' "$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20)" > "$file"
    fi
    if output="$("${DC[@]}" exec -T backend python -m app.admin_cli create-admin --email "${name}@hocx.local" \
      --display-name "$display" --role "$role" < "$file" 2>&1)"; then
      printf '%s\n' "$output"
      return 0
    fi
    printf '%s\n' "$output" >&2
    if [[ "$output" != *password_weak* && "$output" != *password_leaked* ]]; then
      return 1
    fi
    echo "Testpasswort verworfen (Versuch $attempt), neuer Zufallswert" >&2
    : > "$file"
  done
  return 1
}

# Logs der Anwendungsdienste (Backend, Frontend, Job-Worker, Abgabebox) nach
# frontend/test-results/e2e-logs/ - die CI lädt den Ordner als Artefakt hoch. Nur docker compose logs
# (nie Umgebungsvariablen, .env oder Konfiguration); Zugangsdaten-artige Werte werden trotzdem
# geschwärzt, falls eine Zeile sie je enthielte (SECURITY-RULES 5).
collect_service_logs() {
  local dir="$REPO_DIR/frontend/test-results/e2e-logs" service
  mkdir -p "$dir"
  for service in backend job-worker frontend abgabebox-backend abgabebox-frontend migrate; do
    "${DC[@]}" logs --no-color --timestamps "$service" 2>&1 \
      | sed -E 's/((token|secret|password|ticket|passwd|api[_-]?key)["'"'"']?[=:] ?["'"'"']?)[^&" ,;}'"'"']+/\1[geschwärzt]/Ig; s/((authorization|cookie|set-cookie|x-hocx-[a-z-]+): ?).*/\1[geschwärzt]/Ig' \
      > "$dir/$service.log" || true
  done
}

# E2E_ARGS (optional): zusätzliche Playwright-Argumente, z. B. E2E_ARGS="rbac-roles.spec.ts"
# für einen gezielten Lauf (wöchentlicher RBAC-Audit, .github/workflows/rbac-audit.yml).
# E2E_SHARD (optional, "<k>/<n>"): nur die Spec-Dateien dieses Shards (frontend/e2e/shard.ts).
run_tests() {
  local extra=() runner
  read -r -a extra <<< "${E2E_ARGS:-}"
  # Ohne E2E_ARGS die ganze Suite in Phasen (frontend/e2e/run-phases.sh), mit E2E_ARGS ein gezielter Aufruf.
  if [[ -n "${E2E_ARGS:-}" ]]; then runner=(npm run test:e2e -- "${extra[@]}"); else runner=(sh e2e/run-phases.sh); fi
  if [[ "${E2E_USE_HOST_PLAYWRIGHT:-0}" == "1" ]]; then
    (cd "$REPO_DIR/frontend" && E2E_SHARD="${E2E_SHARD:-}" E2E_WORKERS="${E2E_WORKERS:-2}" PLAYWRIGHT_BASE_URL="$FRONTEND_URL" E2E_ABGABEBOX_BASE_URL="$ABGABEBOX_URL" \
      E2E_CLAUDE_CONNECTOR_URL="http://127.0.0.1:$E2E_CONNECTOR_PORT" E2E_USER_EMAIL=admin@hocx.local E2E_USER_PASSWORD='ChangeMe123!' "${runner[@]}")
  else
    # Image tag must match frontend/package.json's @playwright/test version (perf/version
    # audit 2026-10-05: this had drifted to v1.55.0 while package-lock.json had long since
    # resolved to 1.63.0 - a mismatched browser/driver version that silently forces a
    # redownload or fails outright, not a visible config error) - bump both together.
    docker run --rm --network host -v "$REPO_DIR/frontend:/work" -w /work \
      -e CI="${CI:-}" -e PLAYWRIGHT_BASE_URL="$FRONTEND_URL" \
      -e E2E_ABGABEBOX_BASE_URL="$ABGABEBOX_URL" -e E2E_CLAUDE_CONNECTOR_URL="http://127.0.0.1:$E2E_CONNECTOR_PORT" \
      -e E2E_USER_EMAIL=admin@hocx.local -e E2E_USER_PASSWORD='ChangeMe123!' -e E2E_ARGS="${E2E_ARGS:-}" \
      -e E2E_WORKERS="${E2E_WORKERS:-2}" -e E2E_SHARD="${E2E_SHARD:-}" \
      mcr.microsoft.com/playwright:v1.65.1-noble@sha256:1507cbfc550a63a6b7396791ca4f00df17beb56342d2447b3f106c306f525579 sh -c 'npm ci && if [ -n "$E2E_ARGS" ]; then npm run test:e2e -- $E2E_ARGS; else sh e2e/run-phases.sh; fi'
  fi
}

# Prod-ähnlicher Admin-Zugang (1.10.2, docker-compose.admin-live.yml): echtes Traefik mit Gate,
# getrenntes admin-frontend, Admin-Gate mit Secret und den Release-Standards für
# TRUSTED_PROXY_HOSTS/ADMIN_FRONTEND_HOSTS. Prüft den Deploy-Smoke-Check «Admin: Konsole ohne
# Anmeldung leitet zur Anmeldung» und eine echte Admin-Anmeldung samt Konsolen-Seite
# (scripts/tests/admin_console_live_client.mjs). Rot auf 1.9.1 bis 1.10.1 (Konsole nur Fehlerseite).
ADMIN_LIVE_DOMAIN=admin.hocx.test
run_admin_live() {
  local work="$REPO_DIR/$STORAGE_DIR/admin-live" started=$SECONDS release_env
  local -a dca=("${DC[@]}" -f "$REPO_DIR/docker-compose.admin-live.yml")
  mkdir -p "$work/dynamic" "$work/project/infra/traefik/dynamic"
  # Standardwerte aus dem Release-Stack (nicht hier abschreiben: der Test soll rot werden, wenn sie
  # dort falsch sind). Exportierte Domain-Werte haben Vorrang vor der --env-file.
  release_env="$(TRAEFIK_ADMIN_DOMAIN="$ADMIN_LIVE_DOMAIN" docker compose --env-file "$REPO_DIR/.env.prod.example" \
    -f "$REPO_DIR/docker-compose.release.yml" -f "$REPO_DIR/docker-compose.clamav.yml" -f "$REPO_DIR/docker-compose.traefik.yml" \
    --project-directory "$REPO_DIR" config --format json)"
  printf '%s' "$release_env" > "$work/release.json"
  python3 - "$work/dynamic/routers.yml" "$work/release.json" <<'PY'
import json, re, sys
services = json.load(open(sys.argv[2]))["services"]
# Admin-Router (Entrypoint adminsecure) von backend und admin-frontend, Ziel = dieser Dienst im Netz edge
routers, ports = {}, {}
for owner in ("backend", "admin-frontend"):
    for key, value in (services[owner].get("labels") or {}).items():
        m = re.match(r"traefik\.http\.routers\.([^.]+)\.(rule|entrypoints|priority|middlewares|service)$", key)
        if m:
            routers.setdefault(m.group(1), {"owner": owner})[m.group(2)] = value
        m = re.match(r"traefik\.http\.services\.([^.]+)\.loadbalancer\.server\.port$", key)
        if m:
            ports[m.group(1)] = (owner, value)
out, targets = {}, {}
for name, r in routers.items():
    if "adminsecure" not in [e.strip() for e in r["entrypoints"].split(",")]:
        continue
    owner, port = ports[r["service"]]
    targets[r["service"]] = {"loadBalancer": {"servers": [{"url": f"http://{owner}:{port}"}]}}
    out[name] = {"rule": r["rule"], "entryPoints": ["adminsecure"], "priority": int(r.get("priority", 0) or 0),
                 "service": r["service"], "tls": {}}
    # Nur Dateiprovider-Middlewares (die Label-Middlewares wie Rate-Limits gibt es hier nicht)
    file_middlewares = [m for m in r.get("middlewares", "").split(",") if m.endswith("@file")]
    if file_middlewares:
        out[name]["middlewares"] = file_middlewares
assert any(r["owner"] == "admin-frontend" for n, r in routers.items() if n in out), "kein Admin-Router für admin-frontend"
json.dump({"http": {"routers": out, "services": targets}}, open(sys.argv[1], "w"), indent=1)
print(f"    Admin-Router aus docker-compose.release.yml: {', '.join(sorted(out))}")
PY
  export ADMIN_LIVE_TRUSTED_PROXY_HOSTS ADMIN_LIVE_ADMIN_FRONTEND_HOSTS
  ADMIN_LIVE_TRUSTED_PROXY_HOSTS="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["backend"]["environment"].get("TRUSTED_PROXY_HOSTS") or "")' <<< "$release_env")"
  ADMIN_LIVE_ADMIN_FRONTEND_HOSTS="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["backend"]["environment"].get("ADMIN_FRONTEND_HOSTS") or "")' <<< "$release_env")"
  echo "    Release-Standard: TRUSTED_PROXY_HOSTS=$ADMIN_LIVE_TRUSTED_PROXY_HOSTS ADMIN_FRONTEND_HOSTS=$ADMIN_LIVE_ADMIN_FRONTEND_HOSTS"
  cp "$REPO_DIR"/infra/traefik/dynamic/{security,admin-isolation,maintenance}.yml "$work/dynamic/"
  # Test-CA und Zertifikat der Admin-Domain als Standardzertifikat von Traefik
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=hocX admin-live CA" -keyout "$work/ca.key" -out "$work/ca.pem" 2> /dev/null
  openssl req -newkey rsa:2048 -nodes -subj "/CN=$ADMIN_LIVE_DOMAIN" -keyout "$work/dynamic/admin.key" -out "$work/admin.csr" 2> /dev/null
  openssl x509 -req -in "$work/admin.csr" -CA "$work/ca.pem" -CAkey "$work/ca.key" -CAcreateserial -days 2 \
    -extfile <(printf 'subjectAltName=DNS:%s\n' "$ADMIN_LIVE_DOMAIN") -out "$work/dynamic/admin.pem" 2> /dev/null
  printf 'tls:\n  stores:\n    default:\n      defaultCertificate:\n        certFile: /etc/traefik/dynamic/admin.pem\n        keyFile: /etc/traefik/dynamic/admin.key\n' > "$work/dynamic/tls.yml"
  chmod -R a+rX "$work/dynamic"
  export ADMIN_LIVE_DOMAIN ADMIN_LIVE_DYNAMIC_DIR="$work/dynamic"
  ADMIN_LIVE_GATE_SECRET="$(openssl rand -hex 32)"
  export ADMIN_LIVE_GATE_SECRET

  prepare_abgabebox_storage
  mkdir -p "$REPO_DIR/frontend/.next-e2e"
  "${dca[@]}" up -d --build traefik
  # Gate-Datei mit der echten deploy.sh-Funktion (Quelle = Gateway des Netzes <projekt>_edge)
  (
    # shellcheck source=scripts/lib/admin_gate.sh
    source "$REPO_DIR/scripts/lib/admin_gate.sh"
    # shellcheck disable=SC2034  # von den Funktionen gelesen
    PROJECT_DIR="$work/project" PROJECT_NAME="$PROJECT" ADMIN_GATE_SECRET="$ADMIN_LIVE_GATE_SECRET"
    write_admin_gate_traefik_config > /dev/null
  )
  cp "$work/project/infra/traefik/dynamic/admin-gate.yml" "$work/dynamic/admin-gate.yml"
  chmod a+r "$work/dynamic/admin-gate.yml"
  wait_for_url "http://127.0.0.1:$E2E_BACKEND_PORT/api/health"
  local admin_url="https://$ADMIN_LIVE_DOMAIN:$E2E_ADMIN_LIVE_PORT"
  local -a curl_admin=(curl --fail --silent --output /dev/null --cacert "$work/ca.pem" --resolve "$ADMIN_LIVE_DOMAIN:$E2E_ADMIN_LIVE_PORT:127.0.0.1")
  local timeout="${E2E_FRONTEND_TIMEOUT:-1200}"
  until "${curl_admin[@]}" "$admin_url/admin/login"; do
    if (( SECONDS - started >= timeout )); then
      echo "Admin-Frontend über Traefik nicht erreichbar nach ${timeout}s: $admin_url/admin/login" >&2
      return 1
    fi
    sleep 3
  done
  echo "Admin-live-Stack $PROJECT bereit nach $((SECONDS - started))s ($admin_url)"

  # 1. Deploy-Smoke-Check, exakt wie scripts/deploy.sh ihn ausführt
  (
    # shellcheck source=scripts/lib/traefik_checks.sh
    source "$REPO_DIR/scripts/lib/traefik_checks.sh"
    # shellcheck disable=SC2034  # von traefik_checks.sh gelesen
    HOCX_VERIFY_CA_FILE="$work/ca.pem"
    _traefik_check "Admin: Konsole ohne Anmeldung leitet zur Anmeldung" probe_admin_console_redirect "$admin_url/admin"
  ) || return 1
  # 2. Echte Anmeldung (Passwort + Passkey) und Konsolen-Seiten
  ADMIN_LIVE_PORT="$E2E_ADMIN_LIVE_PORT" ADMIN_LIVE_CA="$work/ca.pem" \
    ADMIN_LIVE_EMAIL="$(sed -n 's/^INITIAL_ADMIN_EMAIL=//p' "$ENV_FILE")" ADMIN_LIVE_PASSWORD="$(sed -n 's/^INITIAL_ADMIN_PASSWORD=//p' "$ENV_FILE")" \
    node "$REPO_DIR/scripts/tests/admin_console_live_client.mjs" || return 1
  # 3. Netztrennung wie im Release: admin-frontend erreicht das Backend, aber nicht die Datenbank
  if "${dca[@]}" exec -T admin-frontend node -e "require('dns').lookup('db', (err) => process.exit(err ? 0 : 1))"; then
    echo "    admin-frontend ohne Weg zur Datenbank: ok"
  else
    echo "FEHLER: admin-frontend löst «db» auf (Netztrennung wie im Release fehlt)" >&2
    return 1
  fi
  echo "admin-live: ok"
}

admin_live_logs() {
  "${DC[@]}" -f "$REPO_DIR/docker-compose.admin-live.yml" logs --no-color --tail 80 backend admin-frontend traefik >&2 || true
}

stop_stack() {
  "${DC[@]}" down --volumes --remove-orphans
  # backend/Dockerfile(.test) writes into this bind mount as its own container UID, which
  # generally isn't the host/CI user's - plain rm then fails with EACCES on every such file.
  # sudo works passwordlessly on GitHub-hosted runners; falls back to plain rm for local dev
  # (usually the same UID already, or rootless Docker) - either way this is cleanup, not a
  # correctness signal, so it must never fail the run under `set -e`.
  # frontend/.next-e2e bleibt stehen: Build-Cache für den nächsten Lauf.
  { sudo rm -rf "${REPO_DIR:?}/${STORAGE_DIR:?}" 2>/dev/null || rm -rf "${REPO_DIR:?}/${STORAGE_DIR:?}"; } || true
}

admin_down() {
  ADMIN_LIVE_DOMAIN="$ADMIN_LIVE_DOMAIN" ADMIN_LIVE_GATE_SECRET=x ADMIN_LIVE_DYNAMIC_DIR=/nonexistent \
    "${DC[@]}" -f "$REPO_DIR/docker-compose.admin-live.yml" down --volumes --remove-orphans || true
  { sudo rm -rf "${REPO_DIR:?}/${STORAGE_DIR:?}" 2>/dev/null || rm -rf "${REPO_DIR:?}/${STORAGE_DIR:?}"; } || true
}

load_storage_secrets

case "$ACTION" in
  up) start_stack ;;
  test) run_tests ;;
  down) stop_stack ;;
  admin-live)
    trap 'admin_down' EXIT
    if ! run_admin_live; then
      admin_live_logs
      exit 1
    fi
    ;;
  all)
    trap stop_stack EXIT
    start_stack
    tests_ok=1
    run_tests || tests_ok=0
    # Serverlogs bei rotem Lauf, in der CI auch bei grünem (ein Test kann erst im Wiederholungslauf
    # bestanden haben: die Ursache steht dann nur hier). Nur Container-Logs der Anwendungsdienste.
    if [[ "$tests_ok" == 0 || -n "${CI:-}" ]]; then
      collect_service_logs
    fi
    if [[ "$tests_ok" == 0 ]]; then exit 1; fi
    ;;
  *) echo "Usage: $0 [up|test|down|all|admin-live]" >&2; exit 2 ;;
esac
