#!/usr/bin/env bash
# Variablen und Attrappen (docker, run_migrate) nutzen die aus deploy.sh geladenen Funktionen.
# shellcheck disable=SC2034,SC2209,SC2329,SC2016
# 1.9.1 (Security-Audit 2026-11-28, M5/F-03/F-05/F-06): Prüfungen in scripts/deploy.sh für die eigenen
# Schlüssel, Passwort-Gleichheit URL/Rolle, Rechte von .secrets/ und das Overlay für alte Images.
# Die Funktionen werden einzeln aus deploy.sh geladen (ohne den Deploy-Ablauf auszuführen).
set -euo pipefail
cd "$(dirname "$0")/../.."
REPO="$PWD"
fail() { echo "FEHLER: $*" >&2; exit 1; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
for fn in check_data_keys check_role_url_passwords check_secret_storage_permissions backend_image_has_data_keys \
  apply_legacy_secrets_overlay legacy_image_keys_compatible run_post_migration_secret_steps run_data_rekey run_storage_rekey \
  write_secret_file services_using_changed_secrets recreate_services_with_changed_secrets check_dbsc_settings; do
  awk -v start="$fn() {" '$0 == start {f=1} f {print} f && $0 == "}" {exit}' scripts/deploy.sh >> "$work/functions.sh"
  grep -q "^$fn() {" "$work/functions.sh" || fail "Funktion $fn fehlt in deploy.sh"
done
# shellcheck source=/dev/null
source "$work/functions.sh"

fernet() { openssl rand 32 | openssl base64 -A | tr '+/' '-_'; }

# --- check_data_keys ---------------------------------------------------------------------------
reset_keys() {
  DATA_ENCRYPTION_KEY="$(fernet)"; DATA_ENCRYPTION_KEY_PREVIOUS=""
  CAMERA_SERIAL_KEY="$(openssl rand -hex 32)"; ADMIN_AUTH_SECRET="$(openssl rand -hex 32)"; ADMIN_AUTH_SECRET_PREVIOUS=""
}
reset_keys; check_data_keys || fail "gültige Schlüssel abgelehnt"
DATA_ENCRYPTION_KEY_PREVIOUS="$(fernet)"; ADMIN_AUTH_SECRET_PREVIOUS="$(openssl rand -hex 32)"
check_data_keys || fail "Rotation (beide _PREVIOUS) abgelehnt"
reset_keys; DATA_ENCRYPTION_KEY=""; check_data_keys 2> /dev/null && fail "fehlender DATA_ENCRYPTION_KEY akzeptiert"
reset_keys; DATA_ENCRYPTION_KEY="$(openssl rand -hex 32)"; check_data_keys 2> /dev/null && fail "Hex statt Fernet akzeptiert"
reset_keys; DATA_ENCRYPTION_KEY_PREVIOUS="$DATA_ENCRYPTION_KEY"; check_data_keys 2> /dev/null && fail "PREVIOUS = aktueller Wert akzeptiert"
reset_keys; CAMERA_SERIAL_KEY="kurz"; check_data_keys 2> /dev/null && fail "ungültiger CAMERA_SERIAL_KEY akzeptiert"
reset_keys; ADMIN_AUTH_SECRET_PREVIOUS="$ADMIN_AUTH_SECRET"; check_data_keys 2> /dev/null && fail "ADMIN_AUTH_SECRET_PREVIOUS = aktueller Wert akzeptiert"
reset_keys; ADMIN_AUTH_SECRET_PREVIOUS="zu-kurz"; check_data_keys 2> /dev/null && fail "kurzes ADMIN_AUTH_SECRET_PREVIOUS akzeptiert"
echo "deploy data keys: ok"

# --- check_role_url_passwords ------------------------------------------------------------------
set_roles() {
  APP_DB_PASSWORD="$(openssl rand -hex 32)"; ABGABEBOX_DB_PASSWORD="$(openssl rand -hex 32)"
  PHOTO_WORKER_DB_PASSWORD="$(openssl rand -hex 32)"; GEO_DB_PASSWORD="$(openssl rand -hex 32)"
  APP_DATABASE_URL="postgresql+psycopg://hocx_app:${APP_DB_PASSWORD}@db:5432/hocx"
  ABGABEBOX_DATABASE_URL="postgresql+psycopg://hocx_abgabebox:${ABGABEBOX_DB_PASSWORD}@db:5432/hocx"
  PHOTO_WORKER_DATABASE_URL="postgresql+psycopg://hocx_photo_worker:${PHOTO_WORKER_DB_PASSWORD}@db:5432/hocx"
  GEO_DATABASE_URL="postgresql+psycopg://hocx_geo:${GEO_DB_PASSWORD}@db:5432/hocx"
}
set_roles; check_role_url_passwords || fail "passende URLs abgelehnt"
set_roles; APP_DB_PASSWORD="$(openssl rand -hex 32)"
check_role_url_passwords 2> "$work/err" && fail "rotiertes Passwort ohne URL akzeptiert"
grep -q 'APP_DATABASE_URL und APP_DB_PASSWORD' "$work/err" || fail "Meldung nennt die Variablen nicht"
grep -q "$APP_DB_PASSWORD" "$work/err" && fail "Meldung enthält das Passwort"
set_roles; GEO_DATABASE_URL="postgresql+psycopg://hocx_app:${GEO_DB_PASSWORD}@db:5432/hocx"
check_role_url_passwords 2> /dev/null && fail "falsche Rolle in GEO_DATABASE_URL akzeptiert"
set_roles; GEO_DB_PASSWORD=""; GEO_DATABASE_URL=""; check_role_url_passwords || fail "fehlende Geo-Rolle (alte .env) abgelehnt"
set_roles; APP_DB_PASSWORD='a@b'; APP_DATABASE_URL="postgresql+psycopg://hocx_app:a%40b@db:5432/hocx"
check_role_url_passwords || fail "URL-kodiertes, passendes Passwort abgelehnt"
set_roles; APP_DATABASE_URL="postgresql+psycopg://hocx_app:a%40b@db:5432/hocx"
check_role_url_passwords 2> /dev/null && fail "URL-kodiertes, abweichendes Passwort akzeptiert"
echo "deploy role passwords: ok"

# --- check_secret_storage_permissions ----------------------------------------------------------
secrets_dir="$work/.secrets"
mkdir -p "$secrets_dir"; chmod 755 "$secrets_dir"
printf x > "$secrets_dir/a"; chmod 666 "$secrets_dir/a"
printf x > "$secrets_dir/b"; chmod 644 "$secrets_dir/b"
check_secret_storage_permissions "$secrets_dir" > /dev/null || fail "korrigierbare Rechte abgelehnt"
test "$(stat -c '%a' "$secrets_dir")" = 700 || fail ".secrets nicht 0700"
test "$(stat -c '%a' "$secrets_dir/a")" = 644 || fail "gruppen-/weltbeschreibbare Datei nicht korrigiert"
test "$(stat -c '%a' "$secrets_dir/b")" = 644 || fail "0644-Datei verändert"
ln -s /etc/hostname "$secrets_dir/link"
check_secret_storage_permissions "$secrets_dir" 2> /dev/null && fail "Symlink in .secrets akzeptiert"
rm "$secrets_dir/link"; mkdir "$secrets_dir/sub"
check_secret_storage_permissions "$secrets_dir" 2> /dev/null && fail "Verzeichnis in .secrets akzeptiert"
rmdir "$secrets_dir/sub"
ln -s "$secrets_dir" "$work/link-dir"
check_secret_storage_permissions "$work/link-dir" 2> /dev/null && fail ".secrets als Symlink akzeptiert"
grep -q 'check_secret_storage_permissions "$PROJECT_DIR/.secrets" || return 1' scripts/deploy.sh || fail "Preflight prüft .secrets nicht"
echo "deploy secret permissions: ok"

# --- Rotation: geänderte Secret-Dateien erzwingen das Neuerstellen der Dienste ---------------------
CHANGED_SECRETS=()
rot_dir="$work/rot"; mkdir -p "$rot_dir"
write_secret_file "$rot_dir" auth_secret "alt"
write_secret_file "$rot_dir" app_database_url "url"
test "${#CHANGED_SECRETS[@]}" = 0 || fail "neu angelegte Dateien gelten als geändert"
write_secret_file "$rot_dir" auth_secret "alt"
test "${#CHANGED_SECRETS[@]}" = 0 || fail "unveränderter Inhalt gilt als geändert"
write_secret_file "$rot_dir" auth_secret "neu"
write_secret_file "$rot_dir" app_database_url "url2"
test "${CHANGED_SECRETS[*]}" = "auth_secret app_database_url" || fail "Änderung nicht erkannt: ${CHANGED_SECRETS[*]}"
test "$(cat "$rot_dir/auth_secret")" = neu && test "$(stat -c '%a' "$rot_dir/auth_secret")" = 644
DC=(docker compose --env-file .env.prod.example -f docker-compose.release.yml -f docker-compose.clamav.yml -f docker-compose.traefik.yml)
CHANGED_SECRETS=(redis_password postgres_password)
test "$(services_using_changed_secrets | tr '\n' ' ')" = "backend claude-connector db job-worker redis " \
  || fail "Dienste zu redis_password/postgres_password: $(services_using_changed_secrets | tr '\n' ' ')"
up_calls=()
DC=(fake_dc)
fake_dc() { if [ "$1" = config ]; then docker compose --env-file .env.prod.example -f docker-compose.release.yml -f docker-compose.clamav.yml -f docker-compose.traefik.yml config; else up_calls+=("$*"); fi; }
ENVIRONMENT=test
CHANGED_SECRETS=(postgres_password); recreate_services_with_changed_secrets > /dev/null
test "${#up_calls[@]}" = 0 || fail "db wird wegen POSTGRES_PASSWORD neu erstellt"
CHANGED_SECRETS=(app_database_url); recreate_services_with_changed_secrets > /dev/null
[[ "${up_calls[0]}" == "up -d --no-deps --force-recreate --pull never backend "*"job-worker"* ]] || fail "Neuerstellung: ${up_calls[*]}"
CHANGED_SECRETS=()
grep -q 'up -d --pull never || ! recreate_services_with_changed_secrets' scripts/deploy.sh || fail "Deploy erstellt Dienste mit geänderten Secrets nicht neu"
echo "deploy secret rotation recreate: ok"

# --- apply_legacy_secrets_overlay (docker als Attrappe) ----------------------------------------
REPO_DIR="$REPO"
docker() { return "$FAKE_GREP_STATUS"; }
derived_keys() {
  ADMIN_AUTH_SECRET="$(openssl rand -hex 32)"; DATA_ENCRYPTION_KEY_PREVIOUS=""
  DATA_ENCRYPTION_KEY="$(printf '%s' "$ADMIN_AUTH_SECRET" | openssl dgst -sha256 -binary | openssl base64 -A | tr '+/' '-_')"
  CAMERA_SERIAL_KEY="$(python3 -c 'import hashlib,hmac,sys; print(hmac.new(b"hocx-camera-serial-v1", sys.argv[1].encode(), hashlib.sha256).hexdigest())' "$ADMIN_AUTH_SECRET")"
}
overlay() {  # overlay <status> <mode> -> setzt result (ok|legacy|refused)
  FAKE_GREP_STATUS="$1"; DC=(docker compose); LEGACY_SECRETS_OVERLAY=0; HOCX_BACKEND_IMAGE="img@sha256:x"
  if apply_legacy_secrets_overlay "$2" > /dev/null 2>&1; then
    if [ "$LEGACY_SECRETS_OVERLAY" = 1 ]; then result=legacy; else result=ok; fi
  else
    result=refused
  fi
}
derived_keys
overlay 0 forward; test "$result" = ok || fail "neues Image: $result"
overlay 1 forward; test "$result" = legacy || fail "altes Image mit abgeleiteten Schlüsseln: $result"
[[ " ${DC[*]} " == *" -f $REPO/docker-compose.legacy-secrets.yml "* ]] || fail "Overlay nicht an DC angehängt"
apply_legacy_secrets_overlay forward > /dev/null 2>&1
test "$(grep -o legacy-secrets <<< "${DC[*]}" | wc -l)" = 1 || fail "Overlay doppelt angehängt"
overlay 125 forward; test "$result" = refused || fail "nicht prüfbares Image beim Deploy: $result"
overlay 125 rollback; test "$result" = legacy || fail "nicht prüfbares Image beim Rollback: $result"
DATA_ENCRYPTION_KEY="$(fernet)"
overlay 1 rollback; test "$result" = refused || fail "altes Image nach Rotation von DATA_ENCRYPTION_KEY gestartet"
derived_keys; DATA_ENCRYPTION_KEY_PREVIOUS="$(fernet)"
overlay 1 forward; test "$result" = refused || fail "altes Image während einer Rotation gestartet"
derived_keys; CAMERA_SERIAL_KEY="$(openssl rand -hex 32)"
overlay 1 forward; test "$result" = refused || fail "altes Image mit anderem CAMERA_SERIAL_KEY gestartet"
derived_keys; overlay 0 forward; test "$result" = ok
unset -f docker
grep -q '^apply_legacy_secrets_overlay forward || exit 1$' scripts/deploy.sh || fail "Deploy bricht bei unzulässigem Image nicht ab"
grep -q 'if ! apply_legacy_secrets_overlay rollback; then' scripts/deploy.sh || fail "Rollback prüft das alte Image nicht"
echo "deploy legacy overlay: ok"

# --- run_post_migration_secret_steps / run_data_rekey ---------------------------------------------
ENVIRONMENT=test
calls=()
check_status=0
run_migrate() { calls+=("$*"); if [[ "$*" == *"--check"* ]]; then return "$check_status"; fi; return 0; }
LEGACY_SECRETS_OVERLAY=0; DATA_ENCRYPTION_KEY_PREVIOUS=""; STORAGE_CREDENTIALS_KEY_PREVIOUS=""
run_post_migration_secret_steps > /dev/null || fail "Schritte nach der Migration scheitern"
test "${calls[*]}" = "python -m app.db_role_passwords sync python -m app.secret_rotation_cli rekey-data --check" \
  || fail "Abgleich/Prüfung: ${calls[*]}"
check_status=2; run_post_migration_secret_steps > /dev/null 2>&1 || fail "offene Umschlüsselung bricht ab"
check_status=3; run_post_migration_secret_steps > /dev/null 2>&1 && fail "kein lesbarer Wert (falscher Schlüssel) bricht nicht ab"
HOCX_ALLOW_UNREADABLE_SECRETS=1 run_post_migration_secret_steps > /dev/null 2>&1 || fail "Übersteuerung wirkt nicht"
check_status=0
calls=(); run_data_rekey > /dev/null; test "${#calls[@]}" = 0 || fail "Umschlüsselung ohne Rotation"
calls=(); DATA_ENCRYPTION_KEY_PREVIOUS="$(fernet)"; run_data_rekey > /dev/null
test "${calls[*]}" = "python -m app.secret_rotation_cli rekey-data" || fail "Umschlüsselung fehlt: ${calls[*]}"
# F-05 (1.20): Speicherprofile nur bei gesetztem STORAGE_CREDENTIALS_KEY_PREVIOUS
calls=(); DATA_ENCRYPTION_KEY_PREVIOUS=""; STORAGE_CREDENTIALS_KEY_PREVIOUS="alt-$(openssl rand -hex 20)"; run_data_rekey > /dev/null
test "${calls[*]}" = "python -m app.secret_rotation_cli rekey-storage" || fail "Speicherprofile nicht umgeschlüsselt: ${calls[*]}"
STORAGE_CREDENTIALS_KEY_PREVIOUS=""
calls=(); LEGACY_SECRETS_OVERLAY=1
run_post_migration_secret_steps > /dev/null; run_data_rekey > /dev/null
test "${#calls[@]}" = 0 || fail "altes Image: Schritte nicht übersprungen"
run_migrate() { return 1; }
LEGACY_SECRETS_OVERLAY=0
run_post_migration_secret_steps > /dev/null 2>&1 || fail "Fehler im Abgleich darf den Deploy nicht abbrechen"
python3 - <<'PY'
text = open("scripts/deploy.sh").read()
migration_ok = text.index('echo "entweder bereinigen oder HOCX_SINGLE_TENANT_RESOLUTION=auto')
steps = text.index("\nif ! run_post_migration_secret_steps; then\n")
deploy = text.index('echo "==> [$ENVIRONMENT] Deploy"')
rekey = text.index("\nrun_data_rekey\n")
current = text.index('install -m 600 "$PROJECT_DIR/.releases/${HOCX_VERSION}.env" "$PROJECT_DIR/.releases/current.env"\nrun_data_rekey')
assert migration_ok < steps < deploy < current < rekey, "Prüfung vor up -d, Umschlüsselung erst nach dem Start"
assert text.index("\ncreate_release_manifest\napply_legacy_secrets_overlay forward || exit 1\n") < steps
PY
echo "deploy post-migration steps: ok"

# --- Restore auf neuem Server ohne .env: Datenschlüssel aus dem alten ADMIN_AUTH_SECRET ------------
(
  # shellcheck source=scripts/lib/restore_from_backup.sh
  source scripts/lib/restore_from_backup.sh
  ENV_FILE="$work/restore.env"; printf "DATA_ENCRYPTION_KEY='zufall'\n" > "$ENV_FILE"; chmod 600 "$ENV_FILE"
  RESTORE_NEW_ENV=1
  admin="$(openssl rand -hex 32)"; explicit_camera="$(openssl rand -hex 32)"
  # Eingaben: ADMIN_AUTH_SECRET, STORAGE_CREDENTIALS_KEY (leer), EXPORT_ENCRYPTION_KEY (leer),
  # DATA_ENCRYPTION_KEY (leer = ableiten), CAMERA_SERIAL_KEY (erst ungültig, dann gültig)
  printf '%s\n\n\n\nkaputt\n%s\n' "$admin" "$explicit_camera" > "$work/answers"
  RESTORE_TTY="$work/answers" restore_import_keys 2> /dev/null
  expected="$(python3 -c 'import base64,hashlib,sys; print(base64.urlsafe_b64encode(hashlib.sha256(sys.argv[1].encode()).digest()).decode())' "$admin")"
  grep -qx "DATA_ENCRYPTION_KEY='$expected'" "$ENV_FILE" || { echo "FEHLER: Restore leitet DATA_ENCRYPTION_KEY nicht ab" >&2; exit 1; }
  grep -qx "CAMERA_SERIAL_KEY='$explicit_camera'" "$ENV_FILE" || { echo "FEHLER: Restore übernimmt CAMERA_SERIAL_KEY nicht" >&2; exit 1; }
  test "$(grep -c '^DATA_ENCRYPTION_KEY=' "$ENV_FILE")" = 1 || { echo "FEHLER: DATA_ENCRYPTION_KEY doppelt" >&2; exit 1; }
)
echo "restore data keys: ok"

# --- AUTH_DBSC / AUTH_DBSC_COOKIE_SECONDS (Querreview 1.14): Werte wie app/core/config.py ----------
unset AUTH_DBSC AUTH_DBSC_COOKIE_SECONDS
check_dbsc_settings || fail "Standardwerte abgelehnt"
for value in off monitor enforce; do AUTH_DBSC="$value" check_dbsc_settings || fail "AUTH_DBSC=$value abgelehnt"; done
AUTH_DBSC=enforced check_dbsc_settings 2> /dev/null && fail "Tippfehler in AUTH_DBSC akzeptiert"
AUTH_DBSC=monitor AUTH_DBSC_COOKIE_SECONDS=60 check_dbsc_settings || fail "Untergrenze abgelehnt"
AUTH_DBSC=monitor AUTH_DBSC_COOKIE_SECONDS=3600 check_dbsc_settings || fail "Obergrenze abgelehnt"
AUTH_DBSC=monitor AUTH_DBSC_COOKIE_SECONDS=59 check_dbsc_settings 2> /dev/null && fail "zu kurze Lebensdauer akzeptiert"
AUTH_DBSC=monitor AUTH_DBSC_COOKIE_SECONDS=10m check_dbsc_settings 2> /dev/null && fail "keine Zahl akzeptiert"
grep -q 'AUTH_DBSC_COOKIE_SECONDS: ${AUTH_DBSC_COOKIE_SECONDS:-600}' docker-compose.release.yml || fail "AUTH_DBSC_COOKIE_SECONDS nicht an das Backend durchgereicht"
grep -q 'auth_dbsc_cookie_seconds: int = Field(default=600, ge=60, le=3600)' backend/app/core/config.py || fail "Grenzen in config.py geändert - check_dbsc_settings anpassen"
echo "deploy dbsc settings: ok"
