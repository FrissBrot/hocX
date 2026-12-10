#!/usr/bin/env bash
# Deploy-Schutz nach dem 1.5.0-Vorfall (r91 auf dem Test-Host):
# 1. dynamic_config_files_check erlaubt alle versionierten Dateien (maintenance.yml kam mit 1.5.0
#    dazu und liess jedes Deploy scheitern) und host-eigene Dateien nur über TRAEFIK_HOST_DYNAMIC_FILES.
# 2. Nach ausgeführten Migrationen rollt deploy.sh die Images nicht mehr zurück (das alte Release
#    startet gegen die migrierte DB nicht).
set -euo pipefail
cd "$(dirname "$0")/../.."
REPO="$PWD"
fail() { echo "FEHLER: $*" >&2; exit 1; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
git -C "$work" init -q
mkdir -p "$work/infra/traefik/dynamic"
for file in $(git ls-files infra/traefik/dynamic); do cp "$file" "$work/$file"; done
git -C "$work" add -A
git -C "$work" -c user.email=t@example.invalid -c user.name=t commit -qm init
echo "# generiert" > "$work/infra/traefik/dynamic/tenant-domains.yml"
echo "# generiert" > "$work/infra/traefik/dynamic/admin-gate.yml"

check() { REPO_DIR="$work" TRAEFIK_HOST_DYNAMIC_FILES="${1:-}" bash -c "source '$REPO/scripts/lib/traefik_checks.sh'; dynamic_config_files_check" > /dev/null 2>&1; }

check || fail "versionierte + generierte Dateien (inkl. maintenance.yml) werden abgelehnt"
echo "x" > "$work/infra/traefik/dynamic/test-ziti-tls.yml"
check && fail "host-eigene Datei ohne Freigabe akzeptiert"
check "test-ziti-tls.yml" || fail "freigegebene Host-Datei abgelehnt"
check "a.yml, test-ziti-tls.yml" || fail "Komma-Liste nicht verstanden"
check "../escape.yml" && fail "Pfad in TRAEFIK_HOST_DYNAMIC_FILES akzeptiert"
ln -s /etc/hostname "$work/infra/traefik/dynamic/link.yml"
check "test-ziti-tls.yml link.yml" && fail "Symlink als Host-Datei akzeptiert"
rm "$work/infra/traefik/dynamic/link.yml"
mkdir "$work/infra/traefik/dynamic/sub"
check "test-ziti-tls.yml" && fail "Unterverzeichnis akzeptiert"
rmdir "$work/infra/traefik/dynamic/sub"
echo "# geändert" >> "$work/infra/traefik/dynamic/security.yml"
check "test-ziti-tls.yml" && fail "veränderte versionierte Datei akzeptiert"
git -C "$work" checkout -q -- infra/traefik/dynamic
grep -q 'TRAEFIK_HOST_DYNAMIC_FILES' scripts/lib/env.sh || fail "TRAEFIK_HOST_DYNAMIC_FILES fehlt in der env-Allowlist"
echo "traefik dynamic files: ok"

python3 - <<'PY'
text = open("scripts/deploy.sh").read()
rollback = text.split("rollback_apps() {", 1)[1].split("\n}\n", 1)[0]
assert rollback.index('MIGRATIONS_APPLIED:-0}" = 1') < rollback.index("rollback_app_images"), "Migrationen prüfen vor Image-Rollback"
assert "hold_release_after_migration" in rollback
hold = text.split("hold_release_after_migration() {", 1)[1].split("\n}\n", 1)[0]
assert '.releases/current.env' in hold, "neues Release muss Rollback-Ziel werden"
assert "rollback_app_images" not in hold
migration = text.split("MIGRATIONS_APPLIED=0", 1)[1].split("Datenbankmigration fehlgeschlagen", 1)[0]
assert "Running upgrade" in migration and "MIGRATIONS_APPLIED=1" in migration
assert text.index("MIGRATIONS_APPLIED=0") < text.index('echo "==> [$ENVIRONMENT] Deploy"')
print("deploy rollback guard: ok")
PY

# 1.10.2 (Prod-Vorfall): tenant-domains.yml mit falschem Besitzer bzw. verwaiste .tmp-Dateien gelten
# nicht als «ok» (die Härtung repariert sie), und Spuren der Dev-Compose im Checkout ergeben eine Warnung.
eval "$(sed -n '/^traefik_dynamic_dir_ok() {/,/^}/p; /^DEV_COMPOSE_TRACES=/p; /^warn_dev_compose_traces() {/,/^}/p; /^warn_admin_frontend_trusted_proxy() {/,/^}/p; /^TRAEFIK_ROUTING_FILE_FIX=/,/^'"'"'$/p' scripts/deploy.sh)"
declare -F traefik_dynamic_dir_ok warn_dev_compose_traces warn_admin_frontend_trusted_proxy > /dev/null || fail "Funktionen aus deploy.sh nicht gefunden"
[ -n "${TRAEFIK_ROUTING_FILE_FIX:-}" ] || fail "TRAEFIK_ROUTING_FILE_FIX nicht gefunden"
hardening="$(sed -n '/^prepare_traefik_dynamic_dir() {/,/^}/p' scripts/deploy.sh)"
# shellcheck disable=SC2016  # literaler Text aus deploy.sh
grep -qF 'python3 -c "$1" /target'"'"' sh "$TRAEFIK_ROUTING_FILE_FIX"' <<< "$hardening" \
  || fail "prepare_traefik_dynamic_dir repariert tenant-domains.yml nicht über TRAEFIK_ROUTING_FILE_FIX"
grep -q 'tenant-domains.yml.\*.tmp" -mmin +10 \\( -type f -o -type l \\) -delete' <<< "$hardening" \
  || fail "prepare_traefik_dynamic_dir entfernt verwaiste .tmp-Dateien nicht"
if grep -qE 'chown [0-9]|-exec chmod 0660' <<< "$hardening"; then
  fail "chown/chmod auf tenant-domains.yml per Pfad (Symlink-Rennen) statt über den Dateideskriptor"
fi
as_root=()
[ "$(id -u)" = 0 ] || as_root=(sudo -n)
if "${as_root[@]}" true 2> /dev/null; then
  dyn="$work/owner-check"
  mkdir -p "$dyn"
  echo "# x" > "$dyn/security.yml"
  echo "# x" > "$dyn/tenant-domains.yml"
  "${as_root[@]}" chown 5000:5001 "$dyn/tenant-domains.yml"
  "${as_root[@]}" chgrp 5001 "$dyn" "$dyn/security.yml"
  "${as_root[@]}" chmod 0640 "$dyn/security.yml"
  "${as_root[@]}" chmod 0660 "$dyn/tenant-domains.yml"
  "${as_root[@]}" chmod 3770 "$dyn"
  dir_ok() { "${as_root[@]}" bash -c "$(declare -f traefik_dynamic_dir_ok); traefik_dynamic_dir_ok '$dyn'"; }
  dir_ok || fail "gehärtetes Verzeichnis gilt nicht als ok"
  "${as_root[@]}" chown 0:5001 "$dyn/tenant-domains.yml"
  dir_ok && fail "tenant-domains.yml mit falschem Besitzer gilt als ok"
  "${as_root[@]}" chown 5000:5001 "$dyn/tenant-domains.yml"
  "${as_root[@]}" touch "$dyn/tenant-domains.yml.12.abcd.tmp"
  dir_ok || fail "frische .tmp-Datei (laufendes Schreiben) gilt als Fehler"
  "${as_root[@]}" touch -d '-1 hour' "$dyn/tenant-domains.yml.12.abcd.tmp"
  dir_ok && fail "verwaiste .tmp-Datei gilt als ok"
  "${as_root[@]}" rm -f "$dyn/tenant-domains.yml.12.abcd.tmp"
  # Reparatur über den Dateideskriptor: fremder Besitzer wird 5000:5001/0660 ...
  "${as_root[@]}" chown 0:0 "$dyn/tenant-domains.yml"
  "${as_root[@]}" chmod 0644 "$dyn/tenant-domains.yml"
  "${as_root[@]}" python3 -c "$TRAEFIK_ROUTING_FILE_FIX" "$dyn" > /dev/null
  [ "$(stat -c '%u:%g %a' "$dyn/tenant-domains.yml")" = "5000:5001 660" ] || fail "Besitzer/Rechte nicht repariert"
  dir_ok || fail "nach Reparatur nicht ok"
  # ... und ein Symlink (Rennen gegen die Härtung) wird entfernt, ohne dem Ziel zu folgen
  echo "# geheim" > "$dyn/admin-gate.yml"
  "${as_root[@]}" chown 0:5001 "$dyn/admin-gate.yml"
  "${as_root[@]}" chmod 0640 "$dyn/admin-gate.yml"
  "${as_root[@]}" rm -f "$dyn/tenant-domains.yml"
  "${as_root[@]}" ln -s admin-gate.yml "$dyn/tenant-domains.yml"
  "${as_root[@]}" python3 -c "$TRAEFIK_ROUTING_FILE_FIX" "$dyn" > /dev/null
  [ ! -e "$dyn/tenant-domains.yml" ] && [ ! -L "$dyn/tenant-domains.yml" ] || fail "Symlink tenant-domains.yml nicht entfernt"
  [ "$(stat -c '%u:%g %a' "$dyn/admin-gate.yml")" = "0:5001 640" ] || fail "Symlink-Ziel admin-gate.yml wurde verändert"
  "${as_root[@]}" rm -rf "$dyn"
  echo "traefik dynamic owner: ok"
else
  echo "traefik dynamic owner: übersprungen (weder root noch sudo)"
fi
# shellcheck disable=SC2034  # von warn_dev_compose_traces gelesen
PROJECT_DIR="$work"
[ -z "$(warn_dev_compose_traces 2>&1)" ] || fail "Warnung ohne Dev-Spuren"
mkdir -p "$work/backend/traefik_dynamic" "$work/backend/storage-local"
out="$(warn_dev_compose_traces 2>&1)"
[[ "$out" == *"Dev-Compose auf diesem Host gestartet?"* && "$out" == *backend/traefik_dynamic* && "$out" == *backend/storage-local* ]] \
  || fail "Warnung zu Dev-Spuren fehlt: $out"
grep -q '^  warn_dev_compose_traces$' scripts/deploy.sh || fail "warn_dev_compose_traces wird nicht aufgerufen"
echo "dev compose traces: ok"

# 1.10.2: Workaround TRUSTED_PROXY_HOSTS=traefik,admin-frontend ergibt eine Warnung mit Bereinigungsbefehl
out="$(unset TRUSTED_PROXY_HOSTS ADMIN_FRONTEND_HOSTS; warn_admin_frontend_trusted_proxy 2>&1)"
[ -z "$out" ] || fail "Warnung mit Standardwerten: $out"
# shellcheck disable=SC2034  # von warn_admin_frontend_trusted_proxy gelesen
out="$(TRUSTED_PROXY_HOSTS=traefik,admin-frontend; unset ADMIN_FRONTEND_HOSTS; warn_admin_frontend_trusted_proxy 2>&1)"
[[ "$out" == *"WARNUNG: TRUSTED_PROXY_HOSTS enthält Admin-Frontends: admin-frontend"* && "$out" == *"s/^TRUSTED_PROXY_HOSTS=.*/TRUSTED_PROXY_HOSTS=traefik/"* ]] \
  || fail "Workaround nicht gemeldet: $out"
# shellcheck disable=SC2034  # von warn_admin_frontend_trusted_proxy gelesen
out="$(TRUSTED_PROXY_HOSTS=traefik,admin-frontend ADMIN_FRONTEND_HOSTS=''; warn_admin_frontend_trusted_proxy 2>&1)"
[ -z "$out" ] || fail "Warnung, obwohl ADMIN_FRONTEND_HOSTS bewusst leer ist: $out"
grep -q '^  warn_admin_frontend_trusted_proxy$' scripts/deploy.sh || fail "warn_admin_frontend_trusted_proxy wird nicht aufgerufen"
echo "trusted proxy workaround warning: ok"

# Parser-Dienst ist ab 1.14 Pflicht (Querreview 1.14): der Smoke-Check wird nicht übersprungen, nur weil
# der Container nicht läuft (Neustart-Schleife), sondern nur nach einem Rollback auf ein Release ohne ihn.
python3 - << 'PY'
text = open("scripts/deploy.sh").read()
smoke = text[text.index("run_smoke_checks() {"):]
smoke = smoke[:smoke.index("\n}\n")]
check = smoke[smoke.index("service_exists parser-worker"):]
check = check[:check.index("fi\n")]
assert "--status running" not in check, "Parser-Check hängt am laufenden Container"
assert "ROLLBACK_STOPPED_WORKERS" in check, "Ausnahme nach Rollback fehlt"
rollback = text[text.index("rollback_app_images() {"):]
assert 'ROLLBACK_STOPPED_WORKERS+=("$worker")' in rollback[:rollback.index("\n}\n")], "Rollback merkt gestoppte Worker nicht"
PY
echo "parser smoke check: ok"
