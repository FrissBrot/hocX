#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ACTION="${1:-all}"
ENV_FILE="$REPO_DIR/.env.e2e.example"
DC=(docker compose -p hocx-e2e --env-file "$ENV_FILE" -f "$REPO_DIR/docker-compose.yml" -f "$REPO_DIR/docker-compose.dev.yml" -f "$REPO_DIR/docker-compose.e2e.yml" --project-directory "$REPO_DIR")

# Objektspeicher-Secrets (lokales Garage-S3) stehen bewusst nicht in .env.e2e.example: Garage
# verlangt Hex-Werte, die der Secret-Scan zu Recht als Leak meldet. Sie werden pro Stack einmal
# erzeugt (Formate wie scripts/lib/env_migrate.sh) und mit storage-e2e in stop_stack verworfen.
# Compose bevorzugt exportierte Variablen vor der --env-file.
load_storage_secrets() {
  local secrets_file="$REPO_DIR/storage-e2e/.storage-secrets.env" key
  if [[ ! -f "$secrets_file" ]]; then
    mkdir -p "$REPO_DIR/storage-e2e"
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

wait_for_url() {
  local url="$1"
  for _ in $(seq 1 90); do
    if curl --fail --silent "$url" >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  echo "Dienst nicht erreichbar: $url" >&2
  return 1
}

# abgabebox-backend runs as the non-root uid 5001 (abgabebox-backend/Dockerfile), while a
# bind-mount source that doesn't exist yet gets created by Docker as root:root 755 - so the
# public upload's very first quarantine write ("Datei konnte nicht gespeichert werden", HTTP
# 500) failed. Create it up front, writable for that uid. This is only ever the throwaway e2e
# scratch tree (removed again in stop_stack); real deployments get 5001-group ownership from
# provision_deploy_user.sh / deploy.sh instead.
prepare_abgabebox_storage() {
  mkdir -p "$REPO_DIR/storage-e2e/abgabebox-uploads"
  chmod 0777 "$REPO_DIR/storage-e2e/abgabebox-uploads"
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
  prepare_abgabebox_storage
  "${DC[@]}" up -d --build
  wait_for_url http://127.0.0.1:18000/api/health
  # Foto-Standorte: kleiner Ortsdatensatz statt Download (tests/fixtures/geo_places). Im job-worker
  # (Rolle hocx_geo über GEO_DATABASE_URL) - das Backend hat keine Owner-URL mehr (Security-Audit M1).
  "${DC[@]}" run --rm --no-deps -T job-worker python -m scripts.import_geo_places --fixture >/dev/null
  wait_for_url http://127.0.0.1:13000/login
  wait_for_url http://127.0.0.1:18001/api/health
  wait_for_url http://127.0.0.1:13001/
  wait_for_clamav
  seed_tenant_two_reader
}

# Leser im zweiten Demo-Mandanten für die Mandantengrenz-Specs (authFiles.tenantTwo). Seit 1.5.1
# setzt das Admin-Panel keine Passwörter mehr; das Konto entsteht über die Admin-CLI im Container.
# Passwort zur Laufzeit erzeugt (SECURITY-RULES 5.1), nur in frontend/e2e/.auth (gitignored).
seed_tenant_two_reader() {
  local file="$REPO_DIR/frontend/e2e/.auth/tenant-two-password"
  mkdir -p "$(dirname "$file")"
  if [[ ! -s "$file" ]]; then
    printf 'Rl-%s-9a' "$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20)" > "$file"
  fi
  "${DC[@]}" exec -T backend python -m app.admin_cli create-user --tenant-name "Regional Workspace" \
    --email reader-regional@hocx.local --role reader --display-name "Regional Reader" < "$file"
}

# E2E_ARGS (optional): zusätzliche Playwright-Argumente, z. B. E2E_ARGS="rbac-roles.spec.ts"
# für einen gezielten Lauf (wöchentlicher RBAC-Audit, .github/workflows/rbac-audit.yml).
run_tests() {
  local extra=()
  read -r -a extra <<< "${E2E_ARGS:-}"
  if [[ "${E2E_USE_HOST_PLAYWRIGHT:-0}" == "1" ]]; then
    (cd "$REPO_DIR/frontend" && E2E_WORKERS="${E2E_WORKERS:-2}" PLAYWRIGHT_BASE_URL=http://127.0.0.1:13000 E2E_ABGABEBOX_BASE_URL=http://127.0.0.1:13001 E2E_USER_EMAIL=admin@hocx.local E2E_USER_PASSWORD='ChangeMe123!' npm run test:e2e -- "${extra[@]}")
  else
    # Image tag must match frontend/package.json's @playwright/test version (perf/version
    # audit 2026-10-05: this had drifted to v1.55.0 while package-lock.json had long since
    # resolved to 1.63.0 - a mismatched browser/driver version that silently forces a
    # redownload or fails outright, not a visible config error) - bump both together.
    docker run --rm --network host -v "$REPO_DIR/frontend:/work" -w /work \
      -e CI="${CI:-}" -e PLAYWRIGHT_BASE_URL=http://127.0.0.1:13000 \
      -e E2E_ABGABEBOX_BASE_URL=http://127.0.0.1:13001 \
      -e E2E_USER_EMAIL=admin@hocx.local -e E2E_USER_PASSWORD='ChangeMe123!' -e E2E_ARGS="${E2E_ARGS:-}" \
      -e E2E_WORKERS="${E2E_WORKERS:-2}" \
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
  { sudo rm -rf "$REPO_DIR/storage-e2e" 2>/dev/null || rm -rf "$REPO_DIR/storage-e2e"; } || true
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
