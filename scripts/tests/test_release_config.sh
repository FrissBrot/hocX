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

# Verbindungsbudget (1.10.2, Prod-OOM 2.12.2026): Pool + Overflow aller Dienste mit Datenbankzugang
# (Netz «database») x Prozesse muss unter max_connections minus Reserve (superuser_reserved_connections,
# ungepoolte Kurzverbindungen, pg_dump, Migration) bleiben. Ein neuer Dienst im Netz database ohne
# bekannten Pool lässt den Test scheitern.
docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json | python3 -c '
import json, re, sys
from pathlib import Path

RESERVE = 25
services = json.load(sys.stdin)["services"]
command = services["db"].get("command") or []
max_connections = int(next(part.split("=", 1)[1] for part in command if part.startswith("max_connections=")))

def dockerfile_workers(path):
    match = re.search(r"\"--workers\", \"(\d+)\"", Path(path).read_text())
    return int(match.group(1)) if match else 1

def code_pool(path):
    text = Path(path).read_text()
    return int(re.search(r"pool_size=(\d+)", text).group(1)) + int(re.search(r"max_overflow=(\d+)", text).group(1))

# Dienste mit eigenem, im Code festem Pool: (Pool+Overflow, Prozesse)
FIXED = {
    "abgabebox-backend": (code_pool("abgabebox-backend/app/db.py"), dockerfile_workers("abgabebox-backend/Dockerfile")),
    "photo-analysis-worker": (code_pool("photo-analysis-worker/app/db.py"), 1),
}
total, rows, unknown = 0, [], []
for name, service in services.items():
    if name == "db" or "database" not in (service.get("networks") or {}):
        continue
    env = service.get("environment") or {}
    if "DB_POOL_SIZE" in env:
        argv = (service.get("entrypoint") or []) + (service.get("command") or [])
        if "--workers" in argv:
            processes = int(argv[argv.index("--workers") + 1])
        elif not argv:
            processes = dockerfile_workers("backend/Dockerfile")  # Image-CMD des Backends
        else:
            processes = 1
        per_process = int(env["DB_POOL_SIZE"]) + int(env.get("DB_MAX_OVERFLOW") or 10)
        # Plattform-Konsole (1.20, backend/app/core/db.py::admin_engine): eigener kleiner Pool je Prozess
        if "PLATFORM_ADMIN_DATABASE_URL_FILE" in env:
            per_process += max(2, int(env["DB_POOL_SIZE"]) // 4) + max(2, int(env.get("DB_MAX_OVERFLOW") or 10) // 4)
    elif name in FIXED:
        per_process, processes = FIXED[name]
    else:
        unknown.append(name)
        continue
    total += per_process * processes
    rows.append(f"{name}: {processes} x {per_process}")
assert not unknown, f"Dienste im Netz database ohne bekanntes Pool-Budget: {unknown}"
assert total <= max_connections - RESERVE, f"Pool-Budget {total} > max_connections {max_connections} - Reserve {RESERVE}: {rows}"
print(f"Verbindungsbudget ok: {total} <= {max_connections} - {RESERVE} ({len(rows)} Dienste)")
'

# Speicher der Datenbank (1.10.2): Limit und Postgres-Parameter aus der .env, Standard 3g
# shellcheck disable=SC2016 # Literal aus der Compose-Datei, keine Expansion gewollt
grep -qF 'mem_limit: ${DB_MEM_LIMIT:-3g}' docker-compose.release.yml
# shellcheck disable=SC2016
grep -qF 'shared_buffers=${DB_SHARED_BUFFERS:-768MB}' docker-compose.release.yml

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
# Lokale Aktionen/wiederverwendbare Workflows (uses: ./...) brauchen keinen SHA, externe schon.
unpinned_filter() { grep -hE '^[[:space:]]*(- )?uses:' | grep -vE '@[0-9a-f]{40}( |$)' | grep -vE "uses:[[:space:]]*['\"]?\./" || true; }
test -n "$(printf '%s\n' '    uses: actions/checkout@v4' | unpinned_filter)" || { echo "Pin-Check erkennt ungepinnte Actions nicht" >&2; exit 1; }
test -z "$(printf '%s\n' '    uses: ./.github/workflows/x.yml' | unpinned_filter)" || { echo "Pin-Check lehnt lokale Verweise ab" >&2; exit 1; }
unpinned_actions="$(cat .github/workflows/*.yml | unpinned_filter)"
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

test "$(grep -c 'read_only: true' docker-compose.release.yml)" -eq 20  # +parser-worker (1.14, C-06), +local-s3, storage-init, storage-worker (Objektspeicher), backup-worker, document-worker, job-worker, admin-frontend, claude-connector, media-worker, migrate, db, redis (1.9.1, M1/E-04)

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

# Security-Audit 2026-11-28, M1 (A-01, F-01, D-03): Owner-URL und Rollenpasswörter nur im Einmal-
# Dienst migrate. Kein Dauerdienst bekommt sie - einzige Ausnahme: backup-worker mit database_url
# (pg_dump/Restore, ohne Rollenpasswörter) und db mit seinem Superuser-Passwort. Neue Dauerdienste
# (z. B. aus 1.8: media-worker, claude-connector) fallen automatisch unter diese Prüfung.
for profile_env in .env.prod.example .env.test.example; do
  extra=()
  [ "$profile_env" = .env.test.example ] && extra=(-f docker-compose.test.yml)
  # shellcheck disable=SC2016  # Python-Code in einfachen Anführungszeichen
  docker compose --env-file "$profile_env" "${COMPOSE_FILES[@]}" ${extra[@]+"${extra[@]}"} --profile tools config --format json | python3 -c '
import json, sys
config = json.load(sys.stdin)
services = config["services"]
ROLE_PASSWORDS = {"app_db_password", "abgabebox_db_password", "photo_worker_db_password", "geo_db_password"}
MIGRATION_SECRETS = ROLE_PASSWORDS | {"database_url", "postgres_password"}
ENV_MARKERS = ("DATABASE_URL_FILE", "APP_DB_PASSWORD", "ABGABEBOX_DB_PASSWORD", "PHOTO_WORKER_DB_PASSWORD", "GEO_DB_PASSWORD", "POSTGRES_PASSWORD")
ALLOWED = {"migrate": MIGRATION_SECRETS - {"postgres_password"}, "backup-worker": {"database_url"}, "db": {"postgres_password"}}
ALLOWED_ENV = {"migrate": {"DATABASE_URL_FILE", "APP_DB_PASSWORD_FILE", "ABGABEBOX_DB_PASSWORD_FILE", "PHOTO_WORKER_DB_PASSWORD_FILE", "GEO_DB_PASSWORD_FILE"},
               "backup-worker": {"DATABASE_URL_FILE"}, "db": {"POSTGRES_PASSWORD_FILE"}}
problems = []
assert "migrate" in services, "Dienst migrate fehlt im Release-Stack"
# Aliase: ein anders benanntes Secret auf dieselbe Datei zählt wie das Original.
import os as _os
for alias, spec in (config.get("secrets") or {}).items():
    base = _os.path.basename(str(spec.get("file", "")))
    if base in MIGRATION_SECRETS and base != alias:
        problems.append(f"Secret {alias} zeigt auf {base}")
for name, service in services.items():
    secrets = {s["source"] for s in service.get("secrets") or []}
    env = service.get("environment") or {}
    bad = (secrets & MIGRATION_SECRETS) - ALLOWED.get(name, set())
    bad_env = {k for k in env if k.startswith(ENV_MARKERS) or k in ("DATABASE_URL",)} - ALLOWED_ENV.get(name, set())
    allowed_paths = {f"/run/secrets/{n}" for n in ALLOWED.get(name, set())}
    bad_env |= {k for k, v in env.items() if str(v).startswith("/run/secrets/")
                and _os.path.basename(str(v)) in MIGRATION_SECRETS and str(v) not in allowed_paths}
    bad_mounts = {str(v.get("source", "")) for v in service.get("volumes") or []
                  if ".secrets" in str(v.get("source", "")).split("/") or str(v.get("target", "")).startswith("/run/secrets")}
    if bad or bad_env or bad_mounts:
        problems.append(f"{name}: {sorted(bad | bad_env | bad_mounts)}")
assert not problems, "Owner-URL/Rollenpasswörter bei Dauerdiensten (M1): " + "; ".join(problems)
# Das Backend arbeitet nur als hocx_app.
backend = services["backend"]
assert "app_database_url" in {s["source"] for s in backend["secrets"]}, "backend ohne app_database_url"
assert backend["environment"].get("APP_DATABASE_URL_FILE") == "/run/secrets/app_database_url"
# migrate: Einmal-Dienst, nur über `run` (Profil), ohne Neustart, ohne Eingang und ohne Sitzungs-Secrets.
migrate = services["migrate"]
assert migrate.get("profiles") == ["tools"], migrate.get("profiles")
assert migrate.get("restart") in ("no", None), migrate.get("restart")
assert migrate["environment"].get("HOCX_PROCESS_KIND") == "migrate"
assert migrate["image"] == backend["image"], "migrate muss das Backend-Image des Releases nutzen"
assert list((migrate.get("networks") or {}).keys()) == ["database"], migrate.get("networks")
assert not migrate.get("ports") and not migrate.get("labels"), "migrate ohne Ports/Traefik"
assert not migrate.get("volumes"), migrate.get("volumes")
migrate_secrets = {s["source"] for s in migrate["secrets"]}
assert not migrate_secrets & {"auth_secret", "auth_secret_previous", "admin_auth_secret", "admin_gate_secret", "export_encryption_key", "redis_password"}, migrate_secrets
assert MIGRATION_SECRETS - {"postgres_password"} <= migrate_secrets, migrate_secrets
for key in ("read_only", "init"):
    assert migrate.get(key) is True, key
assert migrate.get("cap_drop") == ["ALL"] and "no-new-privileges:true" in migrate.get("security_opt", [])
# Abhängigkeit nie umgekehrt: kein Dauerdienst startet migrate per depends_on (sonst bei jedem `up`).
for name, service in services.items():
    assert "migrate" not in (service.get("depends_on") or {}), f"{name} hängt von migrate ab"
'
done
# process_kinds <NAME>: Prozessarten aus einer frozenset-Konstante in app/core/config.py (AST, ohne Import).
process_kinds() {
  python3 - "$1" <<'PY'
import ast, sys
tree = ast.parse(open("backend/app/core/config.py", encoding="utf-8").read())
for node in tree.body:
    target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
    if isinstance(target, ast.Name) and target.id == sys.argv[1]:
        call = node.value
        print(" ".join(sorted(ast.literal_eval(call.args[0])) if call.args else []))
        break
else:
    sys.exit(f"{sys.argv[1]} fehlt in config.py")
PY
}
# Die Prozessart migrate läuft ohne Sitzungs-/Admin-Secrets (app/core/config.py).
[[ " $(process_kinds SECRETLESS_PROCESS_KINDS) " == *" migrate "* ]] \
  || { echo "config.py: migrate fehlt in SECRETLESS_PROCESS_KINDS" >&2; exit 1; }
# deploy.sh migriert nur über den Einmal-Dienst, das Backend nie.
grep -q '^run_migrate alembic .* upgrade head' scripts/deploy.sh || { echo "deploy.sh migriert nicht über run_migrate" >&2; exit 1; }
# shellcheck disable=SC2016  # literales Suchmuster
grep -q '"${DC\[@\]}" run --rm --no-deps --pull never -e AUTH_SECRET -e ADMIN_AUTH_SECRET migrate "$@"' scripts/deploy.sh \
  || { echo "run_migrate: Aufruf des Dienstes migrate fehlt" >&2; exit 1; }
if grep -En '(run|exec)[^|]* backend alembic|backend sh -lc "cd /app && alembic current' scripts/*.sh scripts/lib/*.sh loadtest/stack/*.sh; then
  echo "Alembic mit Datenbankzugriff läuft nur im Dienst migrate (M1)." >&2
  exit 1
fi
# Quellcode-/E2E-Stack: gleiches Muster - Backend ohne Migrationswerte und ohne alembic im Start.
for files in "-p hocx-e2e --env-file .env.e2e.example -f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.e2e.yml" "-p m1dev --env-file .env.e2e.example -f docker-compose.yml"; do
  # shellcheck disable=SC2086  # bewusst in Worte zerlegt
  docker compose $files config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
backend, migrate = services["backend"], services["migrate"]
env = backend.get("environment") or {}
leaked = [k for k in env if k == "DATABASE_URL" or k.endswith("_DB_PASSWORD")]
assert not leaked, f"backend (Quellcode-Stack) mit Migrationswerten: {leaked}"
command = " ".join(backend.get("command") or [])
assert "alembic" not in command, command
assert (backend.get("depends_on") or {}).get("migrate", {}).get("condition") == "service_completed_successfully"
assert "alembic" in " ".join(migrate.get("command") or []) and migrate["environment"].get("HOCX_PROCESS_KIND") == "migrate"
# Auch die Worker des Quellcode-Stacks ohne Owner-URL (nur migrate und backup-worker, Dump/Restore).
owners = sorted(n for n, svc in services.items() if n not in ("migrate", "backup-worker")
                and any(k == "DATABASE_URL" or k.endswith("_DB_PASSWORD") for k in (svc.get("environment") or {})))
assert not owners, f"Owner-URL/Rollenpasswörter im Quellcode-Stack: {owners}"
for key in ("DATABASE_URL", "APP_DB_PASSWORD", "ABGABEBOX_DB_PASSWORD", "PHOTO_WORKER_DB_PASSWORD", "GEO_DB_PASSWORD"):
    assert migrate["environment"].get(key), f"migrate ohne {key}"
'
done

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
# ... behält aber Owner-URL (Dump/Restore) und seit 1.9.1 DATA_ENCRYPTION_KEY statt ADMIN_AUTH_SECRET
# (secret_crypto: ntfy-Token, Mandanten-Wiederherstellung).
grep -q 'DATABASE_URL_FILE: /run/secrets/database_url' <<< "$backup_worker_block"
grep -q -- '- data_encryption_key$' <<< "$backup_worker_block"
grep -q 'HOCX_PROCESS_KIND: backup-worker' <<< "$backup_worker_block"
# claude-connector (1.8): keine Sitzungs-/Admin-Secrets, keine Owner-URL; ab 1.9.1 eigene Rolle
# hocx_connector statt hocx_app (Migration 0371).
claude_connector_block="$(release_service_block claude-connector)"
test -n "$claude_connector_block" || { echo "claude-connector fehlt in docker-compose.release.yml" >&2; exit 1; }
if grep -Eq 'AUTH_SECRET|auth_secret|DATABASE_URL_FILE: /run/secrets/database_url|- database_url$|^ *DATABASE_URL:|docker-api' <<< "$claude_connector_block"; then
  echo "claude-connector darf weder AUTH_SECRET/ADMIN_AUTH_SECRET noch die Owner-DB-URL noch docker-api erhalten." >&2
  exit 1
fi
grep -q 'HOCX_PROCESS_KIND: claude-connector' <<< "$claude_connector_block"
grep -q 'APP_DATABASE_URL_FILE: /run/secrets/connector_database_url' <<< "$claude_connector_block"
if grep -q 'app_database_url' <<< "$claude_connector_block"; then
  echo "claude-connector darf app_database_url (hocx_app) nicht bekommen - eigene Rolle hocx_connector." >&2
  exit 1
fi
# Die Prozessarten ersetzen die Sitzungs-Secrets durch Zufallswerte (app/core/config.py): jeder
# Dienst mit dem Backend-Image ausser dem Backend selbst (1.9.1: auch job-worker und backup-worker).
secretless=" $(process_kinds SECRETLESS_PROCESS_KINDS) "
for kind in migrate storage-worker backup-worker document-worker media-worker job-worker claude-connector parser-worker; do
  [[ "$secretless" == *" $kind "* ]] || { echo "config.py: $kind fehlt in SECRETLESS_PROCESS_KINDS" >&2; exit 1; }
done
test -z "$(process_kinds SESSIONLESS_PROCESS_KINDS)" || { echo "SESSIONLESS_PROCESS_KINDS soll leer sein (1.9.1)" >&2; exit 1; }
test "$(process_kinds DATA_KEY_PROCESS_KINDS)" = "backup-worker job-worker migrate" \
  || { echo "DATA_KEY_PROCESS_KINDS: $(process_kinds DATA_KEY_PROCESS_KINDS)" >&2; exit 1; }
# WORKER_SECRETS_PHASE_2 (seit 1.9.1 aktiv): kein Worker bekommt AUTH_SECRET/ADMIN_AUTH_SECRET.
if grep -Eq 'AUTH_SECRET|auth_secret' <<< "$storage_worker_block"; then
  echo "storage-worker darf weder AUTH_SECRET noch ADMIN_AUTH_SECRET erhalten (F-02)." >&2; exit 1
fi
if grep -Eq 'AUTH_SECRET|auth_secret' <<< "$backup_worker_block"; then
  echo "backup-worker darf weder AUTH_SECRET noch ADMIN_AUTH_SECRET erhalten (F-02/F-03)." >&2; exit 1
fi

# Security-Audit 2026-11-28, M5/F-03 (1.9.1): Matrix der Sitzungs- und Datenschlüssel, Release-Kennung,
# Rollback-Overlay für alte Images.
docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" --profile tools config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
def holders(secret):
    return sorted(n for n, s in services.items() if secret in {x["source"] for x in s.get("secrets") or []})
expected = {
    "auth_secret": ["backend"], "auth_secret_previous": ["backend"],
    "admin_auth_secret": ["backend"], "admin_auth_secret_previous": ["backend"],
    "data_encryption_key": ["backend", "backup-worker", "job-worker", "migrate"],
    "data_encryption_key_previous": ["backend", "backup-worker", "job-worker", "migrate"],
    "camera_serial_key": ["backend", "job-worker"],
}
for secret, names in expected.items():
    assert holders(secret) == names, f"{secret}: {holders(secret)} statt {names}"
markers = sorted(n for n, s in services.items() if "HOCX_RELEASE_STACK" in (s.get("environment") or {}))
assert markers == ["backend"] and services["backend"]["environment"]["HOCX_RELEASE_STACK"] == "true", markers
for name, s in services.items():
    env = s.get("environment") or {}
    for key in ("AUTH_SECRET_FILE", "ADMIN_AUTH_SECRET_FILE", "DATA_ENCRYPTION_KEY_FILE", "CAMERA_SERIAL_KEY_FILE"):
        if key in env:
            assert env[key].removeprefix("/run/secrets/") in {x["source"] for x in s["secrets"]}, (name, key)
'
docker compose --env-file .env.prod.example -f docker-compose.legacy-secrets.yml config --no-interpolate --format json 2> /dev/null | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
assert sorted(services) == ["backup-worker", "job-worker", "storage-worker"], sorted(services)
for name, s in services.items():
    sources = {x["source"] for x in s.get("secrets") or []}
    assert sources <= {"auth_secret", "admin_auth_secret"} and sources, (name, sources)
' || python3 - <<'PY'
# Ohne Top-Level-secrets lässt sich die Overlay-Datei allein nicht immer rendern: Text prüfen.
import re
text = open("docker-compose.legacy-secrets.yml", encoding="utf-8").read()
services = re.findall(r"^  ([a-z-]+):$", text, re.M)
assert services == ["storage-worker", "backup-worker", "job-worker"], services
assert set(re.findall(r"^      - ([a-z_]+)$", text, re.M)) <= {"auth_secret", "admin_auth_secret"}
PY
grep -q '^apply_legacy_secrets_overlay forward || exit 1$' scripts/deploy.sh || { echo "deploy.sh: Overlay für alte Images fehlt im Ablauf" >&2; exit 1; }
# shellcheck disable=SC2016  # literales Suchmuster
grep -A1 '^  load_env_file "\$current_manifest"$' scripts/deploy.sh | grep -q 'apply_legacy_secrets_overlay rollback' \
  || { echo "deploy.sh: Rollback prüft das alte Image nicht auf das Overlay" >&2; exit 1; }
grep -q 'DATA_KEY_PROCESS_KINDS /app/app/core/config.py' scripts/deploy.sh
grep -q '^if ! run_post_migration_secret_steps; then$' scripts/deploy.sh || { echo "deploy.sh: Rollen-Abgleich nach der Migration fehlt" >&2; exit 1; }
grep -q 'run_migrate python -m app.db_role_passwords sync' scripts/deploy.sh
grep -q 'run_migrate python -m app.secret_rotation_cli rekey-data' scripts/deploy.sh
# Jedes Secret des Release-Stacks schreibt deploy.sh (und der Lasttest-Stack legt es an).
for secret in $(docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json | python3 -c 'import json,sys; print(" ".join(json.load(sys.stdin).get("secrets", {})))'); do
  grep -Eq "(write|copy)_secret_file \"\\\$secrets_dir\" $secret " scripts/deploy.sh || { echo "deploy.sh schreibt das Secret $secret nicht" >&2; exit 1; }
  grep -qw -- "$secret" loadtest/stack/up.sh || { echo "loadtest/stack/up.sh legt $secret nicht an" >&2; exit 1; }
done

test "$(grep -c 'no-new-privileges:true' docker-compose.release.yml)" -eq 20  # + parser-worker (1.14), + job-worker, admin-frontend, claude-connector, media-worker, migrate, db, redis (1.9.1, M1/E-04)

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
grep -q '"alembic", "-x", "seed_demo=true", "upgrade", "head"' docker-compose.dev.yml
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
# 1.12: Ansichtsstufe der Galerie (lokaler Cache mit Obergrenze) in backend und job-worker
[ "$(grep -c '\./storage-local/photo-display:/app/storage-local/photo-display' docker-compose.release.yml)" -eq 2 ]
# shellcheck disable=SC2016  # literales Suchmuster
[ "$(grep -c 'PHOTO_DISPLAY_CACHE_MAX_MB: \${PHOTO_DISPLAY_CACHE_MAX_MB:-2048}' docker-compose.release.yml)" -eq 2 ]
grep -q 'PHOTO_WORKER_DB_PASSWORD_FILE: /run/secrets/photo_worker_db_password' docker-compose.release.yml
# 1.6.0: Import-Rolle hocx_geo (Migration 0260) - Passwort fürs Backend (Migration), URL nur im job-worker
grep -q 'GEO_DB_PASSWORD_FILE: /run/secrets/geo_db_password' docker-compose.release.yml
grep -q 'GEO_DATABASE_URL_FILE: /run/secrets/geo_database_url' docker-compose.release.yml
# shellcheck disable=SC2016  # literales Suchmuster
grep -q 'write_secret_file "$secrets_dir" geo_database_url' scripts/deploy.sh
# 1.9.1: Rolle hocx_connector (Migration 0371) - Passwort für die Migration, URL nur im claude-connector
grep -q 'CONNECTOR_DB_PASSWORD_FILE: /run/secrets/connector_db_password' docker-compose.release.yml
# shellcheck disable=SC2016  # literales Suchmuster
grep -q 'write_secret_file "$secrets_dir" connector_database_url' scripts/deploy.sh
# 1.20: Rolle hocx_platform_admin (Migration 3080) - Passwort für die Migration, URL nur im Backend
grep -q 'PLATFORM_ADMIN_DB_PASSWORD_FILE: /run/secrets/platform_admin_db_password' docker-compose.release.yml
grep -q 'PLATFORM_ADMIN_DATABASE_URL_FILE: /run/secrets/platform_admin_database_url' docker-compose.release.yml
# shellcheck disable=SC2016  # literales Suchmuster
grep -q 'write_secret_file "$secrets_dir" platform_admin_database_url' scripts/deploy.sh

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
if grep -q 'backup_ssh_key\|backup_passphrase\|backup_target[0-9]_' <<< "$app_services_block"; then
  echo "Das Backend darf keine Borg-Secrets erhalten." >&2
  exit 1
fi
if grep -q 'app.backup.cli init\|app.backup.cli --target [^ ]* init' scripts/deploy.sh; then
  echo "deploy.sh darf ein Backup-Repository nie initialisieren." >&2
  exit 1
fi
# Weitere Ziele (1.14): init nur in der geführten Einrichtung (deploy.sh --add-backup-target), Secrets je Ziel
# nur für den backup-worker
# shellcheck disable=SC2016  # literales Suchmuster
[ "$(grep -c 'app.backup.cli --target "$n" init' scripts/lib/backup_targets.sh)" = 1 ]
for n in 2 3; do
  for kind in ssh_key passphrase known_hosts; do
    grep -q "BACKUP_TARGET${n}_$(tr '[:lower:]' '[:upper:]' <<< "$kind")_FILE: /run/secrets/backup_target${n}_${kind}" docker-compose.release.yml
  done
done

# Worker mit dem Backend-Image (Release 1.2.0): im Release-Manifest vermerkt, beim Rollback auf
# ein Release ohne sie gestoppt statt mit dem neuen Image weiterlaufend.
grep -q '^BACKEND_IMAGE_WORKERS=(storage-worker backup-worker document-worker job-worker media-worker claude-connector parser-worker)$' scripts/deploy.sh
grep -q 'HOCX_BACKEND_WORKERS=' scripts/deploy.sh
for worker in storage-worker backup-worker document-worker parser-worker; do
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

# Parser-Dienst (1.14, Security-Register C-06): ohne Netz, Secrets, Datenbank-URL und Capabilities,
# read_only; nur er bindet den Socket-Ordner schreibbar ein, die Aufrufer nur lesend. Kein Dienst
# bekommt PARSER_MODE (inline = Dekodieren im eigenen Prozess, nur Test-Suiten).
docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
parser = services["parser-worker"]
assert parser.get("network_mode") == "none", parser.get("network_mode")
assert not parser.get("networks"), parser.get("networks")
assert not parser.get("secrets"), parser.get("secrets")
assert parser.get("read_only") is True and parser.get("cap_drop") == ["ALL"]
assert "no-new-privileges:true" in parser.get("security_opt", [])
env = parser.get("environment") or {}
assert env.get("HOCX_PROCESS_KIND") == "parser-worker"
assert not any("DATABASE" in key or "SECRET" in key or key.endswith("_FILE") for key in env), sorted(env)
# 1.15: 1536 MB (grösstes zulässiges Bild ~850 MB je Kind); Obergrenze bleibt, damit der Dienst begrenzt ist
assert int(parser["mem_limit"]) <= 1536 * 1024 * 1024, parser["mem_limit"]
assert not parser.get("ports") and not parser.get("labels")
for name, service in services.items():
    assert "PARSER_MODE" not in (service.get("environment") or {}), name
    for volume in service.get("volumes") or []:
        if volume.get("target") == "/run/hocx-parser":
            writable = not volume.get("read_only")
            assert writable == (name == "parser-worker"), (name, writable)
clients = sorted(n for n, s in services.items() if (s.get("environment") or {}).get("PARSER_SOCKET_PATH"))
assert clients == ["abgabebox-backend", "backend", "claude-connector", "job-worker", "parser-worker", "photo-analysis-worker"], clients
'
# shellcheck disable=SC2016  # wörtlich gesucht, nicht expandiert
grep -qF '"$base/parser"' scripts/deploy.sh || { echo "deploy.sh legt storage-local/parser nicht an" >&2; exit 1; }
grep -q 'wait_for_exec parser-worker' scripts/deploy.sh || { echo "deploy.sh prüft den Parser-Dienst nicht" >&2; exit 1; }

# M16/E-03: Backend, Connector und Abgabebox werten X-Forwarded-For nur von Traefik aus.
docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
for name in ("backend", "claude-connector", "abgabebox-backend"):
    assert services[name]["environment"].get("TRUSTED_PROXY_HOSTS") == "traefik", name
'

# 1.13 (RUNBOOK §38, SECURITY-RULES 5.2): das Secret der signierten Client-Adresse haben nur backend
# und das öffentliche frontend; das Backend nimmt Signaturen nur vom Dienst frontend an.
docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
users = sorted(n for n, s in services.items() if any(x["source"] == "client_ip_signing_secret" for x in s.get("secrets") or []))
assert users == ["backend", "frontend"], f"client_ip_signing_secret bei: {users}"
for name in users:
    assert services[name]["environment"].get("CLIENT_IP_SIGNING_SECRET_FILE") == "/run/secrets/client_ip_signing_secret", name
plain = sorted(n for n, s in services.items() if (s.get("environment") or {}).get("CLIENT_IP_SIGNING_SECRET"))
assert plain == [], f"CLIENT_IP_SIGNING_SECRET im Klartext bei: {plain}"
assert services["backend"]["environment"].get("CLIENT_IP_SIGNER_HOSTS") == "frontend"
assert services["frontend"]["environment"].get("HOCX_FRONTEND_ROLE") == "public"
'
grep -q '"CLIENT_IP_SIGNING_SECRET"' backend/app/core/config.py || { echo "config.py: CLIENT_IP_SIGNING_SECRET ohne _FILE" >&2; exit 1; }
grep -q 'CLIENT_IP_SIGNING_SECRET' scripts/lib/env.sh || { echo "env.sh-Allowlist ohne CLIENT_IP_SIGNING_SECRET" >&2; exit 1; }
grep -q 'CLIENT_IP_SIGNING_SECRET' scripts/lib/env_migrate.sh || { echo "env_migrate.sh erzeugt CLIENT_IP_SIGNING_SECRET nicht" >&2; exit 1; }
# shellcheck disable=SC2016  # literales Suchmuster
grep -q 'write_secret_file "$secrets_dir" client_ip_signing_secret "$CLIENT_IP_SIGNING_SECRET"' scripts/deploy.sh || { echo "deploy.sh: Secret-Datei client_ip_signing_secret" >&2; exit 1; }
for example in .env.prod.example .env.test.example .env.example; do
  grep -q '^CLIENT_IP_SIGNING_SECRET=' "$example" || { echo "$example ohne CLIENT_IP_SIGNING_SECRET" >&2; exit 1; }
done

# 1.10.2 (Prod-Fehler «Admin-Konsole nicht erreichbar» nach 1.9.1): Jeder Dienst mit
# HOCX_FRONTEND_ROLE=admin ruft die Admin-API serverseitig direkt beim Backend auf (Gate-Header +
# X-Forwarded-Host). Das Admin-Gate muss ihn als Quelle für X-Forwarded-Host annehmen
# (ADMIN_FRONTEND_HOSTS, app/core/admin_gate.py), und er muss das Backend im selben Netz erreichen.
# ADMIN_FRONTEND_HOSTS darf dabei nie in die Client-IP-Regel (TRUSTED_PROXY_HOSTS) wandern.
for env_file in .env.prod.example .env.test.example; do
  extra=()
  [ "$env_file" != .env.test.example ] || extra=(-f docker-compose.test.yml)
  docker compose --env-file "$env_file" "${COMPOSE_FILES[@]}" "${extra[@]}" config --format json | ENV_FILE="$env_file" python3 -c '
import json, os, sys
services = json.load(sys.stdin)["services"]
backend = services["backend"]
env = backend["environment"]
admin_sources = {h.strip() for h in (env.get("ADMIN_FRONTEND_HOSTS") or "").split(",") if h.strip()}
proxies = {h.strip() for h in (env.get("TRUSTED_PROXY_HOSTS") or "").split(",") if h.strip()}
assert proxies == {"traefik"}, f"{os.environ["ENV_FILE"]}: TRUSTED_PROXY_HOSTS={proxies}"
admin_frontends = sorted(n for n, s in services.items() if (s.get("environment") or {}).get("HOCX_FRONTEND_ROLE") == "admin")
assert admin_frontends == ["admin-frontend"], admin_frontends
backend_nets = set(backend.get("networks") or {})
for name in admin_frontends:
    service = services[name]
    assert name in admin_sources, f"{name} fehlt in ADMIN_FRONTEND_HOSTS ({sorted(admin_sources)}) - Admin-Gate lehnt seine Sitzungsprüfung ab"
    shared = backend_nets & set(service.get("networks") or {})
    assert shared, f"{name} teilt kein Netz mit backend"
    assert shared == {"edge"}, f"{name}/backend über {sorted(shared)} statt nur edge"
    assert "database" not in (service.get("networks") or {}), f"{name} im Datenbanknetz"
    assert service["environment"].get("INTERNAL_API_URL") == "http://backend:8000", f"{name}: INTERNAL_API_URL={service["environment"].get("INTERNAL_API_URL")}"
    assert "backend" in (service.get("depends_on") or {}), f"{name}: depends_on backend fehlt"
# Öffentliche Frontends sind nie Quelle für das Admin-Gate
public = sorted(n for n, s in services.items() if (s.get("environment") or {}).get("HOCX_FRONTEND_ROLE") == "public")
assert public and not (admin_sources & set(public)), (public, admin_sources)
'
done
# Ohne Angabe gilt der Release-Standard; ein leerer Wert schaltet die zweite Quelle bewusst ab.
ADMIN_FRONTEND_HOSTS='' docker compose --env-file .env.prod.example "${COMPOSE_FILES[@]}" config --format json \
  | python3 -c 'import json,sys; assert json.load(sys.stdin)["services"]["backend"]["environment"]["ADMIN_FRONTEND_HOSTS"] == ""'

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
