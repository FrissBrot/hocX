#!/usr/bin/env bash
set -euo pipefail

# Update-Pfad 1.0.x -> 1.1.0: eine .env, wie deploy.sh sie unter 1.0.0 erzeugt hat
# (fixtures/env.v1.0.0), muss ohne manuelles Nachpflegen von scripts/deploy.sh akzeptiert
# werden. Prueft die .env-Migration (lib/env_migrate.sh), die Deploy-Verdrahtung und - wenn
# Docker verfuegbar ist - dass Compose die migrierte .env ohne fehlende Variablen aufloest.

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=scripts/lib/env.sh
source "$REPO_DIR/scripts/lib/env.sh"
# shellcheck source=scripts/lib/env_migrate.sh
source "$REPO_DIR/scripts/lib/env_migrate.sh"

FIXTURE="$REPO_DIR/scripts/tests/fixtures/env.v1.0.0"
TEST_DIR="$(mktemp -d)"
trap 'rm -rf "$TEST_DIR"' EXIT
ENV_FILE="$TEST_DIR/.env"

fail() {
  echo "FEHLER: $*" >&2
  exit 1
}

fresh_env() {
  rm -f "$TEST_DIR"/.env "$TEST_DIR"/.env.bak-* "$TEST_DIR"/.env.tmp.*
  cp "$FIXTURE" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
}

value_of() {
  ( load_env_file "$1" && printf '%s' "${!2-}" )
}

# --- 1. Der Loader akzeptiert die alte .env (entfernte Variable wird uebersprungen) ------
fresh_env
load_env_file "$ENV_FILE"
test -z "${TRAEFIK_WEB_DOMAIN+x}" || fail "TRAEFIK_WEB_DOMAIN darf nicht geladen werden"
test -z "${PHOTO_WORKER_DB_PASSWORD-}" || fail "Fixture darf noch kein PHOTO_WORKER_DB_PASSWORD enthalten"
unset POSTGRES_DB

# Unbekannte Variablen werden weiterhin abgelehnt.
printf "NOT_A_KNOWN_KEY='x'\n" >> "$ENV_FILE"
if load_env_file "$ENV_FILE" 2> /dev/null; then
  fail "Unbekannte Variable wurde akzeptiert"
fi

# --- 2. Migration: ergaenzt, entfernt, laesst alles andere unveraendert -------------------
fresh_env
migrate_env_file "$ENV_FILE" > "$TEST_DIR/out.txt"
grep -q 'entfernt: TRAEFIK_WEB_DOMAIN' "$TEST_DIR/out.txt" || fail "Entfernen nicht gemeldet"
grep -q 'PHOTO_WORKER_DB_PASSWORD' "$TEST_DIR/out.txt" || fail "Ergaenzen nicht gemeldet"

# MAIN-OPS-001: 1.0.x schrieb den Host-Namen 'prod'; die Anwendung braucht 'production'.
grep -q 'HOCX_ENVIRONMENT prod -> production' "$TEST_DIR/out.txt" || fail "Umstellung prod -> production nicht gemeldet"
test "$(value_of "$ENV_FILE" HOCX_ENVIRONMENT)" = production || fail "HOCX_ENVIRONMENT wurde nicht auf production migriert"
test "$(grep -c 'HOCX_ENVIRONMENT=' "$ENV_FILE")" -eq 1 || fail "HOCX_ENVIRONMENT steht mehrfach in der .env"

if grep -q '^TRAEFIK_WEB_DOMAIN=' "$ENV_FILE"; then
  fail "TRAEFIK_WEB_DOMAIN steht noch in der .env"
fi
password="$(value_of "$ENV_FILE" PHOTO_WORKER_DB_PASSWORD)"
[[ "$password" =~ ^[0-9a-f]{64}$ ]] || fail "PHOTO_WORKER_DB_PASSWORD ist kein 64-stelliger Hex-Wert: $password"
test "$(value_of "$ENV_FILE" PHOTO_WORKER_DATABASE_URL)" = \
  "postgresql+psycopg://hocx_photo_worker:${password}@db:5432/hocx" \
  || fail "PHOTO_WORKER_DATABASE_URL passt nicht zum Passwort"
# 1.6.0: Import-Rolle hocx_geo (Migration 0260)
grep -q 'ergaenzt: GEO_DB_PASSWORD' "$TEST_DIR/out.txt" || fail "GEO_DB_PASSWORD-Ergaenzung nicht gemeldet"
geo_password="$(value_of "$ENV_FILE" GEO_DB_PASSWORD)"
[[ "$geo_password" =~ ^[0-9a-f]{64}$ ]] || fail "GEO_DB_PASSWORD ist kein 64-stelliger Hex-Wert"
test "$(value_of "$ENV_FILE" GEO_DATABASE_URL)" = "postgresql+psycopg://hocx_geo:${geo_password}@db:5432/hocx" \
  || fail "GEO_DATABASE_URL passt nicht zum Passwort"
grep -q 'ergaenzt: CONNECTOR_DB_PASSWORD' "$TEST_DIR/out.txt" || fail "CONNECTOR_DB_PASSWORD-Ergaenzung nicht gemeldet"
connector_password="$(value_of "$ENV_FILE" CONNECTOR_DB_PASSWORD)"
[[ "$connector_password" =~ ^[0-9a-f]{64}$ ]] || fail "CONNECTOR_DB_PASSWORD ist kein 64-stelliger Hex-Wert"
test "$(value_of "$ENV_FILE" CONNECTOR_DATABASE_URL)" = "postgresql+psycopg://hocx_connector:${connector_password}@db:5432/hocx" \
  || fail "CONNECTOR_DATABASE_URL passt nicht zum Passwort"
# MAIN-OPS-005: Redis-Passwort fuer bestehende Installationen erzeugen.
grep -q 'ergaenzt: REDIS_PASSWORD' "$TEST_DIR/out.txt" || fail "REDIS_PASSWORD-Ergaenzung nicht gemeldet"
[[ "$(value_of "$ENV_FILE" REDIS_PASSWORD)" =~ ^[0-9a-f]{64}$ ]] || fail "REDIS_PASSWORD ist kein 64-stelliger Hex-Wert"

# Git behaelt Modus 600 nicht; fuer den Wertevergleich braucht load_env_file eine 600er Kopie.
cp "$FIXTURE" "$TEST_DIR/original.env"
chmod 600 "$TEST_DIR/original.env"
while IFS='=' read -r key _; do
  [[ "$key" =~ ^[A-Z_]+$ ]] || continue
  [ "$key" != TRAEFIK_WEB_DOMAIN ] || continue
  [ "$key" != HOCX_ENVIRONMENT ] || continue
  test "$(value_of "$ENV_FILE" "$key")" = "$(value_of "$TEST_DIR/original.env" "$key")" \
    || fail "Bestehender Wert von $key wurde veraendert"
done < <(grep -E '^[A-Z_]+=' "$FIXTURE")

test "$(stat -c '%a' "$ENV_FILE")" = 600 || fail ".env hat nach der Migration nicht Modus 600"
backups=("$TEST_DIR"/.env.bak-*)
test "${#backups[@]}" -eq 1 || fail "Erwartet genau eine Sicherung, gefunden: ${#backups[@]}"
test "$(stat -c '%a' "${backups[0]}")" = 600 || fail "Sicherung hat nicht Modus 600"
cmp -s "${backups[0]}" "$FIXTURE" || fail "Sicherung entspricht nicht der urspruenglichen .env"
test -z "$(find "$TEST_DIR" -maxdepth 1 -name '*.tmp.*' -print -quit)" || fail "Temporaere Datei uebrig geblieben"

# --- 3. Idempotenz: zweiter Lauf aendert nichts, legt keine weitere Sicherung an ---------
cp "$ENV_FILE" "$TEST_DIR/after-first-run"
migrate_env_file "$ENV_FILE" > "$TEST_DIR/out2.txt"
cmp -s "$ENV_FILE" "$TEST_DIR/after-first-run" || fail "Zweiter Lauf hat die .env veraendert"
test ! -s "$TEST_DIR/out2.txt" || fail "Zweiter Lauf sollte nichts ausgeben"
backups=("$TEST_DIR"/.env.bak-*)
test "${#backups[@]}" -eq 1 || fail "Zweiter Lauf hat eine weitere Sicherung angelegt"

# --- 4. Vorhandenes Passwort bleibt bestehen, fehlende URL wird daraus abgeleitet --------
fresh_env
printf "PHOTO_WORKER_DB_PASSWORD='keep-existing-value-xxxxxxxxxxxx'\n" >> "$ENV_FILE"
migrate_env_file "$ENV_FILE" > /dev/null
test "$(value_of "$ENV_FILE" PHOTO_WORKER_DB_PASSWORD)" = "keep-existing-value-xxxxxxxxxxxx" \
  || fail "Vorhandenes Passwort wurde ueberschrieben"
test "$(value_of "$ENV_FILE" PHOTO_WORKER_DATABASE_URL)" = \
  "postgresql+psycopg://hocx_photo_worker:keep-existing-value-xxxxxxxxxxxx@db:5432/hocx" \
  || fail "URL wurde nicht aus dem vorhandenen Passwort abgeleitet"

# --- 5. Unsichere Rechte / Symlink / unbekannte Variable: Abbruch vor jeder Aenderung ----
fresh_env
chmod 644 "$ENV_FILE"
if migrate_env_file "$ENV_FILE" > /dev/null 2>&1; then
  fail "Migration einer weltlesbaren .env wurde akzeptiert"
fi
cmp -s "$ENV_FILE" "$FIXTURE" || fail "Fehlgeschlagene Migration hat die .env veraendert"
fresh_env
ln -s "$ENV_FILE" "$TEST_DIR/link.env"
if migrate_env_file "$TEST_DIR/link.env" > /dev/null 2>&1; then
  fail "Migration eines Symlinks wurde akzeptiert"
fi

# --- 6. Optionale Variable fuer die Mandanten-Aufloesung wird vom Loader akzeptiert -------
fresh_env
printf "HOCX_SINGLE_TENANT_RESOLUTION='auto'\n" >> "$ENV_FILE"
test "$(value_of "$ENV_FILE" HOCX_SINGLE_TENANT_RESOLUTION)" = auto

# --- 6b. DEMO_TOTP_SEED: nur auf Testhosts erzeugt, danach unveraendert ---------------------
fresh_env
migrate_env_file "$ENV_FILE" > /dev/null
test -z "$(value_of "$ENV_FILE" DEMO_TOTP_SEED)" || fail "DEMO_TOTP_SEED darf ausserhalb von test nicht entstehen"
fresh_env
grep -Ev '^HOCX_ENVIRONMENT=' "$ENV_FILE" > "$ENV_FILE.next" && mv "$ENV_FILE.next" "$ENV_FILE" && chmod 600 "$ENV_FILE"
printf "HOCX_ENVIRONMENT='test'\nDEMO_TOTP_SEED=\n" >> "$ENV_FILE"
migrate_env_file "$ENV_FILE" > /dev/null
seed="$(value_of "$ENV_FILE" DEMO_TOTP_SEED)"
[[ "$seed" =~ ^[A-Z2-7]{32}$ ]] || fail "DEMO_TOTP_SEED ist kein base32-Seed: $seed"
test "$(grep -c '^DEMO_TOTP_SEED=' "$ENV_FILE")" -eq 1 || fail "DEMO_TOTP_SEED steht doppelt in der .env"
migrate_env_file "$ENV_FILE" > /dev/null
test "$(value_of "$ENV_FILE" DEMO_TOTP_SEED)" = "$seed" || fail "DEMO_TOTP_SEED wurde neu erzeugt"

# --- 7. deploy.sh: Verdrahtung des Update-Pfads --------------------------------------------
DEPLOY="$REPO_DIR/scripts/deploy.sh"
# shellcheck disable=SC2016  # Literale Suchmuster in deploy.sh
migrate_line="$(grep -n '^  migrate_env_file "\$ENV_FILE"' "$DEPLOY" | head -n 1 | cut -d: -f1)"
# shellcheck disable=SC2016
load_line="$(grep -n '^load_env_file "\$ENV_FILE"' "$DEPLOY" | head -n 1 | cut -d: -f1)"
if ! { test -n "$migrate_line" && test -n "$load_line" && test "$migrate_line" -lt "$load_line"; }; then
  fail "deploy.sh muss die .env vor dem Laden migrieren"
fi
# shellcheck disable=SC2016
grep -q 'source "\$REPO_DIR/scripts/lib/env_migrate.sh"' "$DEPLOY" || fail "deploy.sh laedt env_migrate.sh nicht"
grep -q 'HOCX_PHOTO_ANALYSIS_WORKER_IMAGE' "$DEPLOY" || fail "Worker-Image wird nicht aus der Shell entfernt"
test "$(grep -c 'docs photo-analysis-worker' "$DEPLOY")" -ge 4 \
  || fail "photo-analysis-worker fehlt in Signatur-/Manifest-/Rollback-Listen"
grep -q '^prepare_thumbnail_dir$' "$DEPLOY" || fail "prepare_thumbnail_dir wird nicht aufgerufen"
# security.yml wird bei jedem Deploy-Code-Update vom Deploy-Benutzer neu geschrieben; nur der
# Container-Schritt (ohne root auf dem Host) bringt sie zurueck auf Gruppe 5001.
sed -n '/^prepare_thumbnail_dir() {/,/^}/p' "$DEPLOY" | grep -q 'infra/traefik/dynamic' \
  || fail "prepare_thumbnail_dir haertet infra/traefik/dynamic nicht"
sed -n '/^prepare_runtime_permissions() {/,/^}/p' "$DEPLOY" | grep -v '^ *#' | grep -q 'infra/traefik/dynamic' \
  && fail "prepare_runtime_permissions verlangt fuer infra/traefik/dynamic wieder root"
grep -q '"0:0:711"' "$DEPLOY" || fail "deploy.sh setzt letsencrypt nicht auf root 0711"
# shellcheck disable=SC2016  # Literales Suchmuster
grep -q 'install -d -m 711 -o root -g root "$REPO_DIR/infra/traefik/letsencrypt"' "$REPO_DIR/scripts/provision_deploy_user.sh" \
  || fail "provision_deploy_user.sh legt letsencrypt nicht mit 0711 an"
grep -q 'single_tenant_resolution=auto' "$DEPLOY" || fail "Mandanten-Aufloesung fehlt beim Alembic-Aufruf"
grep -q 'storage-local/thumbnails' "$REPO_DIR/scripts/provision_deploy_user.sh" \
  || fail "provision_deploy_user.sh legt storage-local/thumbnails nicht an"
grep -q 'env_migrate.sh' "$REPO_DIR/scripts/update_deploy_code.sh" \
  || fail "update_deploy_code.sh prueft env_migrate.sh nicht"

# Jede Variable, die deploy.sh im Preflight als Secret prueft, muss die Migration liefern.
fresh_env
migrate_env_file "$ENV_FILE" > /dev/null
load_env_file "$ENV_FILE"
for variable in POSTGRES_PASSWORD APP_DB_PASSWORD AUTH_SECRET ADMIN_AUTH_SECRET \
  INITIAL_ADMIN_PASSWORD ABGABEBOX_DB_PASSWORD ABGABEBOX_CAPTCHA_SESSION_SECRET \
  PHOTO_WORKER_DB_PASSWORD PHOTO_WORKER_DATABASE_URL GEO_DB_PASSWORD GEO_DATABASE_URL \
  CONNECTOR_DB_PASSWORD CONNECTOR_DATABASE_URL PLATFORM_ADMIN_DB_PASSWORD PLATFORM_ADMIN_DATABASE_URL REDIS_PASSWORD DATA_ENCRYPTION_KEY CAMERA_SERIAL_KEY; do
  test -n "${!variable-}" || fail "$variable ist nach der Migration leer"
done

# --- 7a. 1.9.1 (M5/F-03): Daten- und Kamera-Schlüssel = bisher abgeleitete Werte -------------
# Schritt 7 hat die migrierte .env in diese Shell geladen; env_file_value sähe sonst deren Werte.
unset DATA_ENCRYPTION_KEY CAMERA_SERIAL_KEY ADMIN_AUTH_SECRET
fresh_env
migrate_env_file "$ENV_FILE" > "$TEST_DIR/out.txt"
admin_secret="$(value_of "$ENV_FILE" ADMIN_AUTH_SECRET)"
data_key="$(value_of "$ENV_FILE" DATA_ENCRYPTION_KEY)"
camera_key="$(value_of "$ENV_FILE" CAMERA_SERIAL_KEY)"
grep -q 'ergaenzt: DATA_ENCRYPTION_KEY (bisheriger Schlüssel' "$TEST_DIR/out.txt" || fail "DATA_ENCRYPTION_KEY nicht gemeldet"
test "$data_key" = "$(python3 -c 'import base64,hashlib,sys; print(base64.urlsafe_b64encode(hashlib.sha256(sys.argv[1].encode()).digest()).decode())' "$admin_secret")" \
  || fail "DATA_ENCRYPTION_KEY entspricht nicht dem bisher abgeleiteten Schlüssel"
test "$camera_key" = "$(python3 -c 'import hashlib,hmac,sys; print(hmac.new(b"hocx-camera-serial-v1", sys.argv[1].encode(), hashlib.sha256).hexdigest())' "$admin_secret")" \
  || fail "CAMERA_SERIAL_KEY entspricht nicht dem bisher abgeleiteten Schlüssel"
# Idempotent: ein zweiter Lauf ändert nichts, auch nicht nach einer Rotation von ADMIN_AUTH_SECRET.
sed -i "s/^ADMIN_AUTH_SECRET=.*/ADMIN_AUTH_SECRET='$(openssl rand -hex 32)'/" "$ENV_FILE"
migrate_env_file "$ENV_FILE" > /dev/null
test "$(value_of "$ENV_FILE" DATA_ENCRYPTION_KEY)" = "$data_key" || fail "DATA_ENCRYPTION_KEY wurde verändert"
test "$(value_of "$ENV_FILE" CAMERA_SERIAL_KEY)" = "$camera_key" || fail "CAMERA_SERIAL_KEY wurde verändert"
test "$(grep -c '^DATA_ENCRYPTION_KEY=' "$ENV_FILE")" -eq 1 || fail "DATA_ENCRYPTION_KEY steht mehrfach in der .env"
# Nie aus einem Platzhalter ableiten (öffentlich bekannt): dann zufällig.
unset DATA_ENCRYPTION_KEY CAMERA_SERIAL_KEY ADMIN_AUTH_SECRET
fresh_env
sed -i "s/^ADMIN_AUTH_SECRET=.*/ADMIN_AUTH_SECRET='change-me-to-a-different-random-32-plus-char-value'/" "$ENV_FILE"
migrate_env_file "$ENV_FILE" > "$TEST_DIR/out.txt"
grep -q 'ergaenzt: DATA_ENCRYPTION_KEY (neu erzeugt)' "$TEST_DIR/out.txt" || fail "Platzhalter wurde abgeleitet"
[[ "$(value_of "$ENV_FILE" DATA_ENCRYPTION_KEY)" =~ ^[A-Za-z0-9_-]{43}=$ ]] || fail "DATA_ENCRYPTION_KEY ist kein Fernet-Schlüssel"
[[ "$(value_of "$ENV_FILE" CAMERA_SERIAL_KEY)" =~ ^[0-9a-f]{64}$ ]] || fail "CAMERA_SERIAL_KEY ist kein 64-stelliger Hex-Wert"

# --- 7b. Test-Hosts behalten 'test' ----------------------------------------------------------
fresh_env
sed -i "s/^HOCX_ENVIRONMENT=.*/HOCX_ENVIRONMENT='test'/" "$ENV_FILE"
migrate_env_file "$ENV_FILE" > /dev/null
test "$(value_of "$ENV_FILE" HOCX_ENVIRONMENT)" = test || fail "HOCX_ENVIRONMENT=test wurde veraendert"

# --- 8. Compose loest die migrierte .env fuer Test und Prod ohne fehlende Variablen auf --
if command -v docker > /dev/null 2>&1 && docker compose version > /dev/null 2>&1; then
  compose_base=(
    -f "$REPO_DIR/docker-compose.release.yml"
    -f "$REPO_DIR/docker-compose.clamav.yml"
    -f "$REPO_DIR/docker-compose.traefik.yml"
  )
  for overlay in prod test; do
    args=("${compose_base[@]}")
    [ "$overlay" = prod ] || args+=(-f "$REPO_DIR/docker-compose.test.yml")
    docker compose --env-file "$ENV_FILE" "${args[@]}" --project-directory "$REPO_DIR" \
      config --services > "$TEST_DIR/services-$overlay.txt" 2> "$TEST_DIR/compose-$overlay.err" \
      || { cat "$TEST_DIR/compose-$overlay.err" >&2; fail "docker compose config ($overlay) schlug fehl"; }
    if grep -qi 'is not set' "$TEST_DIR/compose-$overlay.err"; then
      cat "$TEST_DIR/compose-$overlay.err" >&2
      fail "Compose ($overlay) meldet fehlende Variablen fuer die migrierte .env"
    fi
    grep -qx 'photo-analysis-worker' "$TEST_DIR/services-$overlay.txt" \
      || fail "photo-analysis-worker fehlt im Compose-Stack ($overlay)"
  done
else
  echo "    (Docker nicht verfuegbar: Compose-Aufloesung uebersprungen)"
fi

# --- Review L2: eine öffentliche INTERNAL_API_URL wird auf das interne Ziel umgestellt ---
fresh_env
grep -Ev "^INTERNAL_API_URL=" "$ENV_FILE" > "$ENV_FILE.next" && mv "$ENV_FILE.next" "$ENV_FILE" && chmod 600 "$ENV_FILE"
printf "INTERNAL_API_URL='https://app.example.org'\n" >> "$ENV_FILE"
migrate_output="$(migrate_env_file "$ENV_FILE")"
test "$(value_of "$ENV_FILE" INTERNAL_API_URL)" = "http://backend:8000" || fail "INTERNAL_API_URL nicht umgestellt"
[[ "$migrate_output" == *"INTERNAL_API_URL"* ]] || fail "Umstellung von INTERNAL_API_URL nicht gemeldet"
test "$(grep -c '^INTERNAL_API_URL=' "$ENV_FILE")" -eq 1 || fail "INTERNAL_API_URL doppelt"
fresh_env
migrate_env_file "$ENV_FILE" > /dev/null
test "$(value_of "$ENV_FILE" INTERNAL_API_URL)" = "http://backend:8000" || fail "interne INTERNAL_API_URL verändert"

# --- Objektspeicher (1.2.0): Secrets werden einmalig erzeugt und danach nie ueberschrieben ---
fresh_env
migrate_env_file "$ENV_FILE" > /dev/null
key_first="$(value_of "$ENV_FILE" STORAGE_CREDENTIALS_KEY)"
access_first="$(value_of "$ENV_FILE" LOCAL_S3_ACCESS_KEY)"
test "${#key_first}" -ge 32 || fail "STORAGE_CREDENTIALS_KEY nicht erzeugt"
[[ "$access_first" =~ ^GK[0-9a-f]{24}$ ]] || fail "LOCAL_S3_ACCESS_KEY hat nicht das Garage-Format: $access_first"
[[ "$(value_of "$ENV_FILE" LOCAL_S3_SECRET_KEY)" =~ ^[0-9a-f]{64}$ ]] || fail "LOCAL_S3_SECRET_KEY hat nicht 64 Hex-Zeichen"
export_key_first="$(value_of "$ENV_FILE" EXPORT_ENCRYPTION_KEY)"
[[ "$export_key_first" =~ ^[0-9a-f]{64}$ ]] || fail "EXPORT_ENCRYPTION_KEY hat nicht 64 Hex-Zeichen"
# SEC-AUTH-001: Admin-Gate-Secret für Traefiks Admin-Entrypoint
gate_first="$(value_of "$ENV_FILE" ADMIN_GATE_SECRET)"
[[ "$gate_first" =~ ^[0-9a-f]{64}$ ]] || fail "ADMIN_GATE_SECRET hat nicht 64 Hex-Zeichen"
# 1.13 (RUNBOOK §38): Signatur der Client-Adresse aus dem SSR
client_ip_first="$(value_of "$ENV_FILE" CLIENT_IP_SIGNING_SECRET)"
[[ "$client_ip_first" =~ ^[0-9a-f]{64}$ ]] || fail "CLIENT_IP_SIGNING_SECRET hat nicht 64 Hex-Zeichen"
migrate_env_file "$ENV_FILE" > /dev/null
test "$(value_of "$ENV_FILE" ADMIN_GATE_SECRET)" = "$gate_first" || fail "ADMIN_GATE_SECRET wurde beim zweiten Lauf ueberschrieben"
test "$(value_of "$ENV_FILE" CLIENT_IP_SIGNING_SECRET)" = "$client_ip_first" || fail "CLIENT_IP_SIGNING_SECRET wurde beim zweiten Lauf ueberschrieben"
test "$(value_of "$ENV_FILE" EXPORT_ENCRYPTION_KEY)" = "$export_key_first" || fail "EXPORT_ENCRYPTION_KEY wurde beim zweiten Lauf ueberschrieben"
test "$(value_of "$ENV_FILE" STORAGE_CREDENTIALS_KEY)" = "$key_first" || fail "STORAGE_CREDENTIALS_KEY wurde beim zweiten Lauf ueberschrieben"
test "$(value_of "$ENV_FILE" LOCAL_S3_ACCESS_KEY)" = "$access_first" || fail "LOCAL_S3_ACCESS_KEY wurde beim zweiten Lauf ueberschrieben"

# Leere Platzhalter (z. B. "STORAGE_CREDENTIALS_KEY=" aus .env.example) werden ersetzt statt
# den Schluessel ein zweites Mal anzuhaengen.
fresh_env
printf "STORAGE_CREDENTIALS_KEY=\nLOCAL_S3_ACCESS_KEY=''\nLOCAL_S3_ACCESS_KEY=\n" >> "$ENV_FILE"
migrate_env_file "$ENV_FILE" > /dev/null
test "$(grep -c '^STORAGE_CREDENTIALS_KEY=' "$ENV_FILE")" -eq 1 || fail "STORAGE_CREDENTIALS_KEY steht mehrfach in der .env"
test "$(grep -c '^LOCAL_S3_ACCESS_KEY=' "$ENV_FILE")" -eq 1 || fail "LOCAL_S3_ACCESS_KEY steht mehrfach in der .env"
test "${#key_first}" -ge 32
[[ "$(value_of "$ENV_FILE" LOCAL_S3_ACCESS_KEY)" =~ ^GK[0-9a-f]{24}$ ]] || fail "Platzhalter LOCAL_S3_ACCESS_KEY nicht ersetzt"
test "$(stat -c '%a' "$ENV_FILE")" = 600 || fail ".env hat nach dem Ersetzen nicht Modus 600"

echo "Env-Migration 1.0.x -> 1.1.0: ok"
