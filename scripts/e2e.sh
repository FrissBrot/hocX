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
if [[ "$SLOT" != 0 ]]; then
  PROJECT="hocx-e2e-s$SLOT"
  STORAGE_DIR="storage-e2e-s$SLOT"
fi
# Compose bevorzugt exportierte Variablen vor der --env-file (docker-compose.e2e.yml liest die Ports).
export E2E_FRONTEND_PORT=$((13000 + PORT_OFFSET))
export E2E_ABGABEBOX_FRONTEND_PORT=$((13001 + PORT_OFFSET))
export E2E_BACKEND_PORT=$((18000 + PORT_OFFSET))
export E2E_ABGABEBOX_BACKEND_PORT=$((18001 + PORT_OFFSET))
export E2E_CONNECTOR_PORT=$((18100 + PORT_OFFSET))
export E2E_DB_PORT=$((55432 + PORT_OFFSET))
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

# E2E_ARGS (optional): zusätzliche Playwright-Argumente, z. B. E2E_ARGS="rbac-roles.spec.ts"
# für einen gezielten Lauf (wöchentlicher RBAC-Audit, .github/workflows/rbac-audit.yml).
# E2E_SHARD (optional, "<k>/<n>"): nur die Spec-Dateien dieses Shards (frontend/e2e/shard.ts).
run_tests() {
  local extra=()
  read -r -a extra <<< "${E2E_ARGS:-}"
  if [[ "${E2E_USE_HOST_PLAYWRIGHT:-0}" == "1" ]]; then
    (cd "$REPO_DIR/frontend" && E2E_SHARD="${E2E_SHARD:-}" E2E_WORKERS="${E2E_WORKERS:-2}" PLAYWRIGHT_BASE_URL="$FRONTEND_URL" E2E_ABGABEBOX_BASE_URL="$ABGABEBOX_URL" \
      E2E_CLAUDE_CONNECTOR_URL="http://127.0.0.1:$E2E_CONNECTOR_PORT" E2E_USER_EMAIL=admin@hocx.local E2E_USER_PASSWORD='ChangeMe123!' npm run test:e2e -- "${extra[@]}")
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
      mcr.microsoft.com/playwright:v1.65.1-noble@sha256:1507cbfc550a63a6b7396791ca4f00df17beb56342d2447b3f106c306f525579 sh -c 'npm ci && npm run test:e2e -- $E2E_ARGS'
  fi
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

load_storage_secrets

case "$ACTION" in
  up) start_stack ;;
  test) run_tests ;;
  down) stop_stack ;;
  all)
    trap stop_stack EXIT
    start_stack
    if ! run_tests; then
      mkdir -p "$REPO_DIR/frontend/test-results"
      "${DC[@]}" logs --no-color > "$REPO_DIR/frontend/test-results/e2e-services.log" 2>&1 || true
      exit 1
    fi
    ;;
  *) echo "Usage: $0 [up|test|down|all]" >&2; exit 2 ;;
esac
