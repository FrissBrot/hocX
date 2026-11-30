#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_DIR"

COMPOSE_FILES=(
  -f docker-compose.release.yml
  -f docker-compose.clamav.yml
  -f docker-compose.traefik.yml
)

docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --quiet
docker compose --env-file .env.test.example "${COMPOSE_FILES[@]}" -f docker-compose.test.yml config --quiet
docker compose -p hocx-tests -f docker-compose.tests.yml --profile tests config --quiet
docker compose -p hocx-e2e --env-file .env.e2e.example -f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.e2e.yml config --quiet

# MAIN-OPS-005: Redis haengt nur im internen Netz "cache", das ausser Redis nur backend und job-worker
# nutzen (job-worker seit 1.6: Token-Bucket der Cloud-Downloads, CHANGELOG [1.6.0]; claude-connector
# seit 1.8: Autorisierungscodes, Mengenlimits und Zähler des Claude-Zugriffs).
assert_redis_isolated() {
  EXPECTED_CACHE_USERS="$1" python3 -c '
import json, os, sys
services = json.load(sys.stdin)["services"]
redis = sorted((services["redis"].get("networks") or {}).keys())
assert redis == ["cache"], f"redis-Netze: {redis}"
users = sorted(n for n, s in services.items() if "cache" in (s.get("networks") or {}))
expected = os.environ["EXPECTED_CACHE_USERS"].split()
assert users == expected, f"cache-Netz genutzt von: {users}"
'
}
docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json | assert_redis_isolated "backend claude-connector job-worker redis"
docker compose -p hocx-e2e --env-file .env.e2e.example -f docker-compose.yml -f docker-compose.dev.yml config --format json | assert_redis_isolated "backend claude-connector redis"

# Jeder von Traefik angesprochene Dienst in mehr als einem Netz nennt das Netz für Traefik - sonst
# wählt Traefik je nach Reihenfolge eine IP in einem internen Netz, das es nicht erreicht (504).
docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
missing = []
for name, service in services.items():
    labels = service.get("labels") or {}
    if isinstance(labels, list):
        labels = dict(item.split("=", 1) for item in labels)
    if labels.get("traefik.enable") != "true" or len(service.get("networks") or {}) <= 1:
        continue
    if not labels.get("traefik.docker.network"):
        missing.append(name)
assert not missing, f"traefik.docker.network fehlt bei: {missing}"
'

# MAIN-OPS-005 (Rest): Im Release-Stack verlangt Redis ein Passwort aus dem Secret, das Backend
# bekommt dasselbe Secret; das Passwort steht nie in der Kommandozeile.
docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
redis, backend = services["redis"], services["backend"]
assert any(s["source"] == "redis_password" for s in redis.get("secrets", [])), "redis ohne Secret"
command = " ".join(redis["command"])
assert "requirepass" in command and "/run/secrets/redis_password" in command, command
assert "--requirepass" not in command, "Passwort als Argument"
assert backend["environment"].get("REDIS_PASSWORD_FILE") == "/run/secrets/redis_password"
assert any(s["source"] == "redis_password" for s in backend.get("secrets", [])), "backend ohne Secret"
'
# shellcheck disable=SC2016  # literales Suchmuster
grep -q 'write_secret_file "$secrets_dir" redis_password "$REDIS_PASSWORD"' scripts/deploy.sh

# MAIN-OPS-004: Nur die Socket-Proxys mounten den Docker-Socket; Traefik spricht die API nur
# über seinen Proxy. MAIN-OPS-013: jede Middleware, die traefik_config_service.py für
# Custom-Domains referenziert, ist in den Compose-Labels definiert.
for files in "--env-file .env.prod.example ${COMPOSE_FILES[*]}" "-p hocx-e2e --env-file .env.e2e.example -f docker-compose.yml -f docker-compose.dev.yml"; do
  # shellcheck disable=SC2086  # bewusst in Worte zerlegt
  docker compose $files config --format json | python3 -c '
import json, re, sys
config = json.load(sys.stdin)
services = config["services"]
mounts = sorted(name for name, s in services.items()
                if any("docker.sock" in str(v.get("source", "")) for v in s.get("volumes", [])))
assert all(name.endswith("socket-proxy") for name in mounts), f"docker.sock gemountet von: {mounts}"
if "traefik" in services:
    assert "traefik-socket-proxy" in mounts, mounts
    assert "traefik-docker-api" in (services["traefik"].get("networks") or {}), "traefik ohne Proxy-Netz"
labels = " ".join(str(v) for s in services.values() for v in (s.get("labels") or {}).items())
prefix = services["backend"]["environment"].get("TRAEFIK_MIDDLEWARE_PREFIX", "")
source = open("backend/app/services/traefik_config_service.py").read()
for name in set(re.findall(r"traefik_middleware_prefix\}([a-z-]+)@docker", source)):
    assert f"traefik.http.middlewares.{prefix}{name}." in labels, f"Middleware fehlt: {prefix}{name}"
'
done
grep -q 'endpoint: "tcp://traefik-socket-proxy:2375"' infra/traefik/traefik.yml

# Audit E-01 (Q9): Die Socket-Proxys geben nur frei, was Backend (Container lesen) und Traefik
# (zusätzlich Ereignisse) brauchen; POST bleibt aus. Das tatsächliche 403 für archive/logs/export/exec
# prüft scripts/tests/test_socket_proxy_live.sh mit Wegwerf-Containern.
for files in "--env-file .env.prod.example ${COMPOSE_FILES[*]}" "-p hocx-e2e --env-file .env.e2e.example -f docker-compose.yml -f docker-compose.dev.yml"; do
  # shellcheck disable=SC2086  # bewusst in Worte zerlegt
  docker compose $files config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
allowed = {"docker-socket-proxy": {"CONTAINERS", "PING", "VERSION"},
           "traefik-socket-proxy": {"CONTAINERS", "EVENTS", "PING", "VERSION"}}
for name, service in services.items():
    if not name.endswith("socket-proxy"):
        continue
    assert name in allowed, f"unbekannter Socket-Proxy: {name}"
    env = {key: str(value) for key, value in (service.get("environment") or {}).items()}
    assert env.get("POST") == "0", (name, "POST", env.get("POST"))
    enabled = {key for key, value in env.items() if value == "1"}
    assert enabled <= allowed[name], f"{name}: zusätzlich freigegeben {sorted(enabled - allowed[name])}"
    # EVENTS ist im Image ohne Angabe an (Vorgabe 1): wer es nicht braucht, schaltet es ausdrücklich ab.
    if "EVENTS" not in allowed[name]:
        assert env.get("EVENTS") == "0", (name, "EVENTS", env.get("EVENTS"))
    assert set(env) <= allowed[name] | {"POST", "EVENTS", "LOG_LEVEL"}, f"{name}: unerwartete Schalter {sorted(set(env) - allowed[name])}"
    assert service.get("read_only") is True, f"{name} nicht read-only"
    volumes = [v for v in service.get("volumes", []) if "docker.sock" in str(v.get("source", ""))]
    assert volumes and all(v.get("read_only") for v in volumes), f"{name}: Socket nicht nur lesend"
'
done

# MAIN-OPS-012: Fremd-Images per Digest, Actions per Commit-SHA gepinnt (Updates via Dependabot).
unpinned_images="$(grep -hE '^[[:space:]]*image:' docker-compose*.yml | grep -v '@sha256:' | grep -v 'HOCX_' || true)"
test -z "$unpinned_images" || { echo "Images ohne Digest: $unpinned_images" >&2; exit 1; }
unpinned_from="$(git grep -hE '^FROM ' -- '*Dockerfile*' | grep -v '@sha256:' || true)"
test -z "$unpinned_from" || { echo "FROM ohne Digest: $unpinned_from" >&2; exit 1; }
unpinned_actions="$(grep -hE '^[[:space:]]*(- )?uses:' .github/workflows/*.yml | grep -vE '@[0-9a-f]{40}( |$)' || true)"
test -z "$unpinned_actions" || { echo "Actions ohne SHA: $unpinned_actions" >&2; exit 1; }
test -f .github/dependabot.yml

# MAIN-OPS-008: Der Dev-Overlay landet ohne -p nie im Projekt der Server-Instanz (hocx).
dev_project="$(docker compose --env-file .env.e2e.example -f docker-compose.yml -f docker-compose.dev.yml config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')"
test "$dev_project" = hocx-dev || { echo "Dev-Overlay ergibt Projekt '$dev_project' statt hocx-dev" >&2; exit 1; }

# MAIN-OPS-009: Die Quellcode-Instanz kann als Produktion laufen, der Dev-Overlay bleibt development,
# und die .env-Vorlage schaltet den Captcha-Bot-Schutz der Abgabebox nicht ab.
env_of() {
  python3 -c 'import json,sys; s=json.load(sys.stdin)["services"]; print(s[sys.argv[1]]["environment"].get(sys.argv[2], ""))' "$@"
}
test "$(HOCX_ENVIRONMENT=production docker compose -p ops009 --env-file .env.e2e.example -f docker-compose.yml config --format json | env_of backend HOCX_ENVIRONMENT)" = production
test "$(HOCX_ENVIRONMENT=production docker compose -p ops009 --env-file .env.e2e.example -f docker-compose.yml -f docker-compose.dev.yml config --format json | env_of backend HOCX_ENVIRONMENT)" = development
if grep -qE '^ABGABEBOX_ENVIRONMENT=' .env.example; then
  echo ".env.example darf ABGABEBOX_ENVIRONMENT nicht setzen (Captcha fail-open)." >&2
  exit 1
fi

# MAIN-OPS-017: Jeder Build-Kontext hat eine .dockerignore.
for context in backend frontend abgabebox-backend abgabebox-frontend docs-site photo-analysis-worker; do
  test -f "$context/.dockerignore" || { echo "$context/.dockerignore fehlt" >&2; exit 1; }
done

# MAIN-OPS-007: Basis- und Release-Stack verwenden dieselbe Traefik-Version.
base_traefik="$(grep -m1 -E '^    image: traefik:' docker-compose.yml)"
release_traefik="$(grep -m1 -E '^    image: traefik:' docker-compose.traefik.yml)"
if ! { test -n "$base_traefik" && test "$base_traefik" = "$release_traefik"; }; then
  echo "Traefik-Version weicht ab: '$base_traefik' vs. '$release_traefik'" >&2
  exit 1
fi

if grep -q 'env_file:' docker-compose.release.yml; then
  echo "Release-Services duerfen nicht die komplette .env erhalten." >&2
  exit 1
fi

test "$(grep -c 'read_only: true' docker-compose.release.yml)" -eq 18  # +local-s3, storage-init, storage-worker (Objektspeicher), backup-worker, document-worker, job-worker, admin-frontend, claude-connector, media-worker, db, redis (1.9.1, E-04)

# Der document-worker verarbeitet nicht vertrauenswürdige Dateien: keine Anmelde-/Admin-Secrets
# und keine Owner-Datenbank-URL (Audit DOCMGMT-003, Entscheidung Worker-Secrets).
document_worker_block="$(awk '/^  document-worker:$/{f=1;next} f&&/^  [a-z][a-z0-9-]*:$/{f=0} f&&!/^ *#/' docker-compose.release.yml)"
test -n "$document_worker_block" || { echo "document-worker fehlt in docker-compose.release.yml" >&2; exit 1; }
if grep -Eq 'AUTH_SECRET|auth_secret|DATABASE_URL_FILE: /run/secrets/database_url|- database_url$' <<<"$document_worker_block"; then
  echo "document-worker darf weder AUTH_SECRET/ADMIN_AUTH_SECRET noch die Owner-DB-URL erhalten." >&2
  exit 1
fi
grep -q 'HOCX_PROCESS_KIND: document-worker' <<<"$document_worker_block" || {
  echo "document-worker braucht HOCX_PROCESS_KIND=document-worker." >&2
  exit 1
}

# Security-Audit 2026-11-28, F-02/F-07: Worker bekommen nur, was ein Codepfad braucht.
# release_service_block <dienst>: Block des Dienstes ohne Kommentarzeilen.
release_service_block() {
  awk -v svc="  $1:" '$0 == svc {f=1; next} f && /^  [a-z][a-z0-9-]*:$/ {f=0} f && !/^ *#/' docker-compose.release.yml
}
storage_worker_block="$(release_service_block storage-worker)"
backup_worker_block="$(release_service_block backup-worker)"
test -n "$storage_worker_block" && test -n "$backup_worker_block"
# storage-worker: nie die Owner-Datenbank-URL (arbeitet als hocx_app über APP_DATABASE_URL).
if grep -Eq 'DATABASE_URL_FILE: /run/secrets/database_url|- database_url$|^ *DATABASE_URL:' <<< "$storage_worker_block"; then
  echo "storage-worker darf die Owner-DB-URL (database_url) nicht erhalten (F-02)." >&2
  exit 1
fi
grep -q 'APP_DATABASE_URL_FILE: /run/secrets/app_database_url' <<< "$storage_worker_block"
grep -q -- '- app_database_url$' <<< "$storage_worker_block"
grep -q 'HOCX_PROCESS_KIND: storage-worker' <<< "$storage_worker_block"
# backup-worker: keine tote Redis-Konfiguration (weder Netz cache noch Passwort, F-07) ...
if grep -Eq 'REDIS_URL|REDIS_PASSWORD|redis_password|^ *- cache$' <<< "$backup_worker_block"; then
  echo "backup-worker hat keinen Redis-Zugang und darf keine Redis-Konfiguration tragen (F-07)." >&2
  exit 1
fi
# ... behält aber Owner-URL (Dump/Restore) und ADMIN_AUTH_SECRET (secret_crypto).
grep -q 'DATABASE_URL_FILE: /run/secrets/database_url' <<< "$backup_worker_block"
grep -q -- '- admin_auth_secret$' <<< "$backup_worker_block"
grep -q 'HOCX_PROCESS_KIND: backup-worker' <<< "$backup_worker_block"
# claude-connector (1.8): keine Sitzungs-/Admin-Secrets, keine Owner-URL, nur hocx_app.
claude_connector_block="$(release_service_block claude-connector)"
test -n "$claude_connector_block" || { echo "claude-connector fehlt in docker-compose.release.yml" >&2; exit 1; }
if grep -Eq 'AUTH_SECRET|auth_secret|DATABASE_URL_FILE: /run/secrets/database_url|- database_url$|^ *DATABASE_URL:|docker-api' <<< "$claude_connector_block"; then
  echo "claude-connector darf weder AUTH_SECRET/ADMIN_AUTH_SECRET noch die Owner-DB-URL noch docker-api erhalten." >&2
  exit 1
fi
grep -q 'HOCX_PROCESS_KIND: claude-connector' <<< "$claude_connector_block"
grep -q 'APP_DATABASE_URL_FILE: /run/secrets/app_database_url' <<< "$claude_connector_block"
# Die Prozessarten ersetzen die Sitzungs-Secrets durch Zufallswerte (app/core/config.py).
grep -Eq '^SECRETLESS_PROCESS_KINDS = frozenset\(\{[^}]*"storage-worker"' backend/app/core/config.py \
  || { echo "config.py: storage-worker fehlt in SECRETLESS_PROCESS_KINDS" >&2; exit 1; }
grep -Eq '^SESSIONLESS_PROCESS_KINDS = frozenset\(\{[^}]*"backup-worker"' backend/app/core/config.py \
  || { echo "config.py: backup-worker fehlt in SESSIONLESS_PROCESS_KINDS" >&2; exit 1; }
# WORKER_SECRETS_PHASE_2: auth_secret/admin_auth_secret beim storage-worker und auth_secret beim
# backup-worker bleiben in 1.6.2 verdrahtet (ein Rollback startet die Images von 1.6.1 mit dieser
# Compose-Datei; deren Worker brechen ohne die Werte ab). Mit dem nächsten Release in der
# Compose-Datei entfernen und diese Prüfung aktivieren:
#   if grep -Eq 'AUTH_SECRET|auth_secret' <<< "$storage_worker_block"; then exit 1; fi
#   if grep -Eq '^ *AUTH_SECRET_FILE|- auth_secret$' <<< "$backup_worker_block"; then exit 1; fi

test "$(grep -c 'no-new-privileges:true' docker-compose.release.yml)" -eq 18  # + job-worker, admin-frontend, claude-connector, media-worker, db, redis (1.9.1, E-04)

# Audit finding, 2026-08-27: docker-compose.traefik.yml/docker-compose.clamav.yml (the
# actual prod Traefik/ClamAV - deploy.sh/verify_release.sh never include the base
# docker-compose.yml, so its dev-only hardening for these two never applied to prod) had no
# resource limits or container-hardening at all. Assert both are present here so this class
# of gap gets caught going forward.
# Je Dienst einmal: traefik.yml hat seit MAIN-OPS-004 zwei Dienste (traefik, traefik-socket-proxy),
# seit 1.4.3 drei (+ maintenance-page, weitere Prüfungen in test_maintenance_page.sh).
for entry in docker-compose.traefik.yml:3 docker-compose.clamav.yml:1; do
  f="${entry%%:*}"; services="${entry##*:}"
  test "$(grep -c 'read_only: true' "$f")" -eq "$services"
  test "$(grep -c 'no-new-privileges:true' "$f")" -eq "$services"
  test "$(grep -c 'mem_limit:' "$f")" -eq "$services"
  # Anchored (unlike the other three greps above) because this file's own comment
  # explaining CAP_DAC_OVERRIDE mentions "cap_drop:ALL" in prose - an unanchored grep
  # double-counts that as a second directive, permanently red long before this diff
  # (found while adding photo-analysis-worker's docker-compose.release.yml entry, which
  # legitimately changed the read_only:true/no-new-privileges:true counts above from 5 to
  # 6 and prompted actually running this test).
  test "$(grep -c '^[[:space:]]*cap_drop:' "$f")" -eq "$services"
done
grep -q '^USER hocx$' backend/Dockerfile
grep -q '^USER node$' frontend/Dockerfile
grep -q '^USER node$' abgabebox-frontend/Dockerfile
grep -qE '^FROM nginxinc/nginx-unprivileged:alpine(@sha256:[0-9a-f]{64})?$' docs-site/Dockerfile
if grep -q 'alembic upgrade head.*uvicorn' backend/Dockerfile; then
  echo "Release-Backend darf Migration und App-Start nicht koppeln." >&2
  exit 1
fi
grep -q 'Deployments als root sind fuer hocX gesperrt' scripts/deploy.sh
grep -q 'DEPLOY_USER="hocx-deploy"' scripts/provision_deploy_user.sh
grep -q 'Usage:.*provision_deploy_user.sh.*test|prod' scripts/provision_deploy_user.sh
# Deploy-Code nur per Fast-Forward auf einen signierten Vorfahren von origin/main, nie zurück
# shellcheck disable=SC2016  # literales Suchmuster
grep -q 'git merge --ff-only "$NEW_COMMIT"' scripts/update_deploy_code.sh
# shellcheck disable=SC2016  # literales Suchmuster
grep -q 'git merge-base --is-ancestor "$sha" "$tip"' scripts/update_deploy_code.sh
# shellcheck disable=SC2016  # literales Suchmuster
grep -q 'git merge-base --is-ancestor "$OLD_COMMIT" "$sha"' scripts/update_deploy_code.sh
grep -q 'build-test-images\[.\]yml@refs/heads/main' scripts/update_deploy_code.sh
# deploy.sh aktualisiert zuerst seinen Code (mit Schleifenschutz und Opt-out), vor der Deploy-Sperre
# shellcheck disable=SC2016  # literales Suchmuster
grep -q 'HOCX_DEPLOY_CODE_UPDATE_FROM_DEPLOY=1 "$REPO_DIR/scripts/update_deploy_code.sh"' scripts/deploy.sh
# shellcheck disable=SC2016  # literales Suchmuster
# "$@": Zusatzargumente wie --restore-from-backup überstehen den Neustart nach dem Code-Update
grep -q 'exec env HOCX_DEPLOY_CODE_UPDATED=1 "$REPO_DIR/scripts/deploy.sh" "$@"' scripts/deploy.sh
# shellcheck disable=SC2016  # literales Suchmuster
grep -q 'exec env HOCX_DEPLOY_CODE_UPDATED=1 "$REPO_DIR/scripts/deploy.sh" "$HOST_ENVIRONMENT"' scripts/update_deploy_code.sh
grep -q 'HOCX_SKIP_DEPLOY_CODE_UPDATE' scripts/deploy.sh
update_line="$(grep -n 'scripts/update_deploy_code.sh"; then' scripts/deploy.sh | head -1 | cut -d: -f1)"
# shellcheck disable=SC2016  # literales Suchmuster
lock_line="$(grep -n '^exec 9> "$PROJECT_DIR/.deploy.lock"' scripts/deploy.sh | cut -d: -f1)"
root_line="$(grep -n 'Deployments als root sind fuer hocX gesperrt' scripts/deploy.sh | cut -d: -f1)"
if [ -z "$update_line" ] || [ "$update_line" -ge "$lock_line" ] || [ "$update_line" -le "$root_line" ]; then
  echo "deploy.sh muss den Deploy-Code nach der root-Sperre und vor der Deploy-Sperre aktualisieren." >&2
  exit 1
fi
grep -q 'require_unprovisioned_dev_host' scripts/dev.sh
grep -q 'alembic -x seed_demo=true upgrade head' docker-compose.dev.yml
if grep -q 'seed_demo=true' docker-compose.release.yml scripts/deploy.sh; then
  echo "Release-Pfade duerfen Demo-Seeding nie aktivieren." >&2
  exit 1
fi
grep -q 'HOCX_ENVIRONMENT:.*production' docker-compose.release.yml
# MAIN-OPS-001: verify_release.sh prueft, dass das Backend in der erwarteten Umgebung laeuft.
grep -q 'run_check "Backend laeuft in der erwarteten Umgebung" check_backend_environment' scripts/verify_release.sh
grep -q 'docs_url=None if settings.is_production' backend/app/main.py
grep -q 'Lokale Demo-Admin-Adresse ist in Release-Umgebungen verboten' scripts/deploy.sh

# 1.1.0: photo-analysis-worker (uid 5002) muss den auf Gruppe 5001 gehaerteten Storage lesen
# koennen, und das Backend braucht das immer lokale Thumbnail-Verzeichnis.
grep -q '^  photo-analysis-worker:$' docker-compose.release.yml
grep -q 'group_add:' docker-compose.release.yml
grep -q '^      - "5001"$' docker-compose.release.yml
grep -q '\./storage-local/thumbnails:/app/storage-local/thumbnails' docker-compose.release.yml
grep -q 'THUMBNAIL_ROOT: /app/storage-local/thumbnails' docker-compose.release.yml
grep -q 'PHOTO_WORKER_DB_PASSWORD_FILE: /run/secrets/photo_worker_db_password' docker-compose.release.yml
# 1.6.0: Import-Rolle hocx_geo (Migration 0260) - Passwort fürs Backend (Migration), URL nur im job-worker
grep -q 'GEO_DB_PASSWORD_FILE: /run/secrets/geo_db_password' docker-compose.release.yml
grep -q 'GEO_DATABASE_URL_FILE: /run/secrets/geo_database_url' docker-compose.release.yml
# shellcheck disable=SC2016  # literales Suchmuster
grep -q 'write_secret_file "$secrets_dir" geo_database_url' scripts/deploy.sh

# Keine Dokumentsignatur mehr: weder Zertifikate noch Signatur-Konfiguration im Release.
if grep -q 'DOCUMENT_SIGNING\|hocx-signing' docker-compose.release.yml scripts/deploy.sh; then
  echo "Signatur-Konfiguration ist entfernt (Hash-Prüfung über die Abgabebox)." >&2
  exit 1
fi
grep -q 'DOCUMENT_VERIFY_BASE_URL' docker-compose.release.yml

# Backup (BorgBackup): eigener Worker mit den Borg-Secrets; das Backend bekommt sie nie.
grep -q '^  backup-worker:$' docker-compose.release.yml
grep -q 'BACKUP_SSH_KEY_FILE: /run/secrets/backup_ssh_key' docker-compose.release.yml
# awk-Ausgabe erst ganz lesen: `awk | grep -q` scheitert unter pipefail sporadisch (SIGPIPE).
app_services_block="$(awk '/^  backend:$/,/^  photo-analysis-worker:$/' docker-compose.release.yml)"
if grep -q 'backup_ssh_key\|backup_passphrase' <<< "$app_services_block"; then
  echo "Das Backend darf keine Borg-Secrets erhalten." >&2
  exit 1
fi
if grep -q 'app.backup.cli init' scripts/deploy.sh; then
  echo "deploy.sh darf ein Backup-Repository nie initialisieren." >&2
  exit 1
fi

# Worker mit dem Backend-Image (Release 1.2.0): im Release-Manifest vermerkt, beim Rollback auf
# ein Release ohne sie gestoppt statt mit dem neuen Image weiterlaufend.
grep -q '^BACKEND_IMAGE_WORKERS=(storage-worker backup-worker document-worker job-worker media-worker claude-connector)$' scripts/deploy.sh
grep -q 'HOCX_BACKEND_WORKERS=' scripts/deploy.sh
for worker in storage-worker backup-worker document-worker; do
  grep -q "^  ${worker}:$" docker-compose.release.yml || { echo "$worker fehlt in docker-compose.release.yml" >&2; exit 1; }
  worker_block="$(awk "/^  ${worker}:\$/{f=1;next} f&&/^  [a-z][a-z0-9-]*:\$/{f=0} f" docker-compose.release.yml)"
  grep -q 'HOCX_BACKEND_IMAGE' <<< "$worker_block" \
    || { echo "$worker muss das Backend-Image nutzen (sonst stimmt der Rollback nicht)" >&2; exit 1; }
done

# Netzplan 1.9.1 (Security-Audit 2026-11-28: M2/C-01/E-02, M16/E-03): jedes Netz genau mit den
# Diensten, die es brauchen. Datenbank, ClamAV und die Parser-Worker ohne Internet; Frontends und
# docs nur in edge (kein Weg zur Datenbank); kein Dienst mehr im flachen Standardnetz.
docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json | python3 -c '
import json, sys
config = json.load(sys.stdin)
services, networks = config["services"], config["networks"]
expected = {
    "edge": ["abgabebox-backend", "abgabebox-frontend", "admin-frontend", "backend", "claude-connector", "docs", "frontend", "traefik"],
    "database": ["abgabebox-backend", "backend", "backup-worker", "claude-connector", "db", "document-worker", "job-worker",
                 "media-worker", "photo-analysis-worker", "storage-worker"],
    "scan": ["abgabebox-backend", "backend", "clamav", "job-worker"],
    "egress": ["backup-worker", "job-worker", "storage-worker"],
    "clamav-egress": ["clamav"],
    "parser-egress": ["document-worker", "media-worker", "photo-analysis-worker"],
    "storage": ["abgabebox-backend", "backend", "backup-worker", "claude-connector", "document-worker", "job-worker", "local-s3",
                "media-worker", "photo-analysis-worker", "storage-worker"],
    "cache": ["backend", "claude-connector", "job-worker", "redis"],
}
for net, members in expected.items():
    actual = sorted(n for n, s in services.items() if net in (s.get("networks") or {}))
    assert actual == members, f"Netz {net}: {actual} statt {members}"
users_of_default = sorted(n for n, s in services.items() if "default" in (s.get("networks") or {}) or
                          (not s.get("networks") and not s.get("network_mode")))
assert not users_of_default, f"im Standardnetz: {users_of_default}"
for net in ("database", "scan", "storage", "cache", "docker-api", "traefik-docker-api", "maintenance", "parser-egress"):
    assert networks[net].get("internal") is True, f"{net} nicht intern"
for net in ("egress", "parser-egress"):
    assert networks[net].get("driver_opts", {}).get("com.docker.network.bridge.enable_icc") == "false", f"{net}: ICC an"
# Nur diese Dienste haben einen Weg nach draussen (edge oder egress); alle anderen keinen.
open_nets = {n for n, d in networks.items() if not d.get("internal")}
outside = sorted(n for n, s in services.items() if open_nets & set(s.get("networks") or {}))
assert outside == ["abgabebox-backend", "abgabebox-frontend", "admin-frontend", "backend", "backup-worker", "clamav",
                   "claude-connector", "docs", "frontend", "job-worker", "storage-worker", "traefik"], outside
'
# Externes S3: der Betreiber öffnet parser-egress ausdrücklich (PARSER_NETWORK_INTERNAL=false).
PARSER_NETWORK_INTERNAL=false docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json \
  | python3 -c 'import json,sys; assert not json.load(sys.stdin)["networks"]["parser-egress"].get("internal")'

# M16/E-03: Backend, Connector und Abgabebox werten X-Forwarded-For nur von Traefik aus.
docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
for name in ("backend", "claude-connector", "abgabebox-backend"):
    assert services[name]["environment"].get("TRUSTED_PROXY_HOSTS") == "traefik", name
'

# E-05/E-07: jeder Dauerläufer hat Speicher- und Prozessgrenzen, /tmp der eigenen Dienste ist noexec
# (ausser den begründeten Upload-Volumes von backend und abgabebox-backend), Traefik und die
# Socket-Proxys haben einen Healthcheck.
docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
for name, service in services.items():
    assert service.get("mem_limit"), f"{name}: mem_limit fehlt"
    assert service.get("pids_limit"), f"{name}: pids_limit fehlt"
    for mount in service.get("tmpfs") or []:
        if mount.startswith("/tmp:") or mount == "/tmp":
            assert "noexec" in mount, f"{name}: /tmp ohne noexec"
for name in ("traefik", "traefik-socket-proxy", "docker-socket-proxy"):
    assert services[name].get("healthcheck", {}).get("test"), f"{name}: Healthcheck fehlt"
'
grep -q 'entryPoint: ping' infra/traefik/traefik.yml
grep -q 'address: "127.0.0.1:8082"' infra/traefik/traefik.yml

# E-08: HSTS nur aus Traefik (security.yml), keine zweite Quelle in den Apps.
if grep -rqiE '["(]strict-transport-security' frontend/next.config.mjs abgabebox-frontend/next.config.mjs backend/app; then
  echo "Strict-Transport-Security nur in infra/traefik/dynamic/security.yml setzen (E-08)." >&2
  exit 1
fi
grep -q 'stsSeconds:' infra/traefik/dynamic/security.yml

# E-06: Die Prüfung traefik_files kennt genau die versionierten Dateien des Dateiprovider-Verzeichnisses.
python3 - <<'PY'
import re, subprocess
known = set(re.search(r"TRAEFIK_KNOWN_DYNAMIC_FILES = frozenset\(\{([^}]*)\}", open("backend/app/services/system_health_service.py").read()).group(1)
            .replace('"', "").replace(" ", "").split(","))
versioned = {line.rsplit("/", 1)[-1] for line in subprocess.check_output(["git", "ls-files", "--", "infra/traefik/dynamic"], text=True).split()
             if line.endswith((".yml", ".yaml", ".toml"))}
assert known == versioned | {"tenant-domains.yml", "admin-gate.yml"}, (sorted(known), sorted(versioned))
PY

echo "release config tests: ok"
