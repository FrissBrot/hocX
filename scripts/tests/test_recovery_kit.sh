#!/usr/bin/env bash
# shellcheck disable=SC2030,SC2031  # Testfälle laufen bewusst je in einer Subshell (eigene .env-Werte)
set -euo pipefail

# Notfallmappe (Admin-Konsole › Backups › Notfallmappe): Skript aus der Vorlage erzeugen, mit einer
# Fixture-.env/.secrets laufen lassen, Vollständigkeit, Rechte, keine Werte in der Ausgabe, Roundtrip
# verschlüsselt -> Einlesen im Restore (scripts/lib/recovery_kit.sh), Prüfsumme/Schema/Shell-Injection.
# Braucht python3 (nur Standardbibliothek), gpg und ssh-keygen.

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TEST_DIR="$(mktemp -d)"
trap 'rm -rf "$TEST_DIR"' EXIT
export HOCX_RECOVERY_KIT_TEST_ALLOW_ROOT=1  # CI läuft nicht als root, lokale Container schon

fail() {
  echo "FEHLER: $*" >&2
  exit 1
}

command -v gpg > /dev/null || fail "gpg fehlt"

# 0) Erwartungsliste passt zur Allowlist (scripts/lib/env.sh) und zu den Secret-Dateien (deploy.sh)
python3 "$REPO_DIR/scripts/sync-recovery-kit-catalog.py" --check > /dev/null || fail "recovery_kit_generated.py veraltet"

# Skript erzeugen wie die Konsole (nur Daten aus der Erwartungsliste, keine Werte)
cat > "$TEST_DIR/params.json" << 'EOF'
{"environment": "test", "version": "v1.9.1", "compose_project": "hocx-test", "generated_at": "2026-11-30T10:00:00Z",
 "features": [["backup", "on"], ["claude_connector", "off"]], "tenant_domains": ["verein.example.org"],
 "repository_url": "ssh://u1-sub1@u1.example.net:23/./hocx-borg", "repository_id": ""}
EOF
python3 "$REPO_DIR/backend/app/services/recovery_kit/script.py" "$TEST_DIR/params.json" > "$TEST_DIR/kit.sh"
bash -n "$TEST_DIR/kit.sh" || fail "erzeugtes Skript ist kein gültiges bash"
grep -q 'HOCX_MANIFEST' "$TEST_DIR/kit.sh" || fail "Datenblock fehlt"

# Fixture-Projekt: alle Schlüssel der Erwartungsliste mit eindeutigen Werten (zum Suchen in Ausgaben)
PROJECT="$TEST_DIR/project"
OUT="$TEST_DIR/out"
mkdir -p "$PROJECT/.secrets" "$OUT" "$TEST_DIR/home/.hocx-backup"
ssh-keygen -q -t ed25519 -N "" -C test -f "$TEST_DIR/home/.hocx-backup/id_backup"
ssh-keygen -q -t ed25519 -N "" -C host -f "$TEST_DIR/hostkey"
printf '[u1.example.net]:23 %s\n' "$(cut -d' ' -f1,2 "$TEST_DIR/hostkey.pub")" > "$TEST_DIR/home/.hocx-backup/known_hosts"
chmod 600 "$TEST_DIR/home/.hocx-backup/"*
# Weiteres Backup-Ziel 2 (1.14) mit eigenem Host-Key
mkdir -p "$TEST_DIR/home/.hocx-backup/target2"
ssh-keygen -q -t ed25519 -N "" -C target2 -f "$TEST_DIR/home/.hocx-backup/target2/id_backup"
ssh-keygen -q -t ed25519 -N "" -C host2 -f "$TEST_DIR/hostkey2"
printf '[u2.example.net]:23 %s\n' "$(cut -d' ' -f1,2 "$TEST_DIR/hostkey2.pub")" > "$TEST_DIR/home/.hocx-backup/target2/known_hosts"
chmod 600 "$TEST_DIR/home/.hocx-backup/target2/"*
PYTHONPATH="$REPO_DIR/backend" python3 - "$PROJECT/.env" "$TEST_DIR/home" << 'EOF'
import sys
from app.core.recovery_kit_generated import ENV_KEYS
from app.services.recovery_kit.catalog import info_for

env_path, home = sys.argv[1], sys.argv[2]
special = {
    "AUTH_SECRET": '"zz-auth-\\"quote\\" back\\\\slash\\nzweite-zeile"',
    "ADMIN_AUTH_SECRET": "'zz-admin-$(touch INJECTED)-`touch INJECTED2`'",
    "BACKUP_PASSPHRASE": "'zz-borg pass mit leerzeichen'",
    "BACKUP_ENABLED": "true",
    "BACKUP_SSH_KEY_PATH": f"{home}/.hocx-backup/id_backup",
    "BACKUP_KNOWN_HOSTS_PATH": f"{home}/.hocx-backup/known_hosts",
    "BACKUP_STORAGEBOX_HOST": "u1.example.net",
    "BACKUP_REPOSITORY_ID": "a" * 64,
    "BACKUP_TARGET2_ENABLED": "true",
    "BACKUP_TARGET2_HOST": "u2.example.net",
    "BACKUP_TARGET2_USER": "u2",
    "BACKUP_TARGET2_REPOSITORY_ID": "b" * 64,
    "BACKUP_TARGET2_SSH_KEY_PATH": f"{home}/.hocx-backup/target2/id_backup",
    "BACKUP_TARGET2_KNOWN_HOSTS_PATH": f"{home}/.hocx-backup/target2/known_hosts",
    "HOCX_VERSION": "v1.9.1",
    "HOCX_ENVIRONMENT": "test",
    "TRAEFIK_DOMAIN": "hocx.example.org",
}
lines = []
for key in ENV_KEYS:
    if key in special:
        lines.append(f"{key}={special[key]}")
    elif info_for(key).required == "always" or info_for(key).required.startswith("if_true:BACKUP"):
        lines.append(f"{key}='zz-{key.lower()}-wert'")
lines.append("TRAEFIK_WEB_DOMAIN=entfernt.example.org")  # entfernter Schlüssel: ignoriert
open(env_path, "w").write("\n".join(lines) + "\n")
EOF
chmod 600 "$PROJECT/.env"
printf 'zz-postgres_password-wert' > "$PROJECT/.secrets/postgres_password"
printf 'zz-unbekannte-datei' > "$PROJECT/.secrets/zukunft_secret"
# Dateiname mit Shell-Sonderzeichen in .secrets: wird übersprungen, nie ausgeführt
touch "$PROJECT/.secrets/\$(touch INJECTED3)"
printf 'services: {}\n' > "$PROJECT/docker-compose.local.yml"

run_kit() {
  (cd "$PROJECT" && HOME="$TEST_DIR/home" bash "$TEST_DIR/kit.sh" "$@")
}

no_values_in() {
  local file="$1"
  if grep -q 'zz-' "$file"; then
    fail "Werte in der Ausgabe ($file): $(grep -o 'zz-[a-z_-]*' "$file" | head -n 3 | tr '\n' ' ')"
  fi
}

# 1) Ohne Terminal und ohne --plaintext: keine Datei
if HOCX_RECOVERY_KIT_TTY="$TEST_DIR/kein-tty" run_kit "$OUT" > "$TEST_DIR/o1" 2>&1; then fail "ohne Passwort darf nichts entstehen"; fi
[ -z "$(ls -A "$OUT")" ] || fail "ohne Passwort wurde eine Datei geschrieben"

# 2) Verschlüsselt (gpg), Passwort aus der Test-«Tastatur»; Backup-Worker fehlt -> missing, Exit 3
PASSWORD="test-$(openssl rand -hex 8)"
printf '%s\n%s\n' "$PASSWORD" "$PASSWORD" > "$TEST_DIR/tty"
rc=0
HOCX_RECOVERY_KIT_TTY="$TEST_DIR/tty" run_kit "$OUT" > "$TEST_DIR/o2" 2>&1 || rc=$?
[ "$rc" = 3 ] || { cat "$TEST_DIR/o2" >&2; fail "fehlender Borg-Export muss Exit 3 ergeben (war $rc)"; }
grep -q 'borg_key_export' "$TEST_DIR/o2" || fail "fehlender Borg-Export nicht gemeldet"
no_values_in "$TEST_DIR/o2"
grep -q "$PASSWORD" "$TEST_DIR/o2" && fail "Passwort in der Ausgabe"
kit="$TEST_DIR/hocx-notfallmappe-test.yaml.gpg"
cp -p "$(ls "$OUT"/hocx-notfallmappe-test-*.yaml.gpg)" "$kit"
[ "$(stat -c '%a' "$OUT"/*.gpg)" = 600 ] || fail "Mappe muss 0600 sein"
grep -q 'zz-' "$kit" && fail "verschlüsselte Mappe enthält Klartext"
[ ! -e "$PROJECT/INJECTED" ] && [ ! -e "$PROJECT/INJECTED2" ] && [ ! -e "$PROJECT/INJECTED3" ] || fail "Shell-Injection über .env/Dateinamen"
for leftover in "$OUT"/*; do
  [[ "$leftover" == *.gpg ]] || fail "Klartext-Zwischendatei liegt im Zielverzeichnis"
done

# 3) Klartext nur mit --plaintext (und Warnung); Inhalt prüfen
rm -f "$OUT"/*
rc=0
run_kit --plaintext "$OUT" > "$TEST_DIR/o3" 2>&1 || rc=$?
[ "$rc" = 3 ] || fail "Exit 3 erwartet (war $rc)"
grep -q 'UNVERSCHLÜSSELT' "$TEST_DIR/o3" || fail "Warnung bei --plaintext fehlt"
no_values_in "$TEST_DIR/o3"
plain="$TEST_DIR/plain-notfallmappe.yaml"
cp -p "$(ls "$OUT"/hocx-notfallmappe-test-*.yaml)" "$plain"
[ "$(stat -c '%a' "$plain")" = 600 ] || fail "Klartext-Mappe muss 0600 sein"
grep -q '^  AUTH_SECRET: "zz-auth-\\"quote\\" back\\\\slash\\nzweite-zeile"$' "$plain" || fail "AUTH_SECRET falsch kodiert"
grep -q '^  BACKUP_PASSPHRASE: "zz-borg pass mit leerzeichen"$' "$plain" || fail "Passphrase fehlt im Abschnitt env"
grep -q '^  passphrase: "zz-borg pass mit leerzeichen"$' "$plain" || fail "Passphrase fehlt im Abschnitt backup"
grep -q 'TRAEFIK_WEB_DOMAIN' "$plain" && fail "entfernter Schlüssel darf nicht in die Mappe"
grep -q '^  backup_ssh_key:$' "$plain" || fail "Backup-Schlüssel fehlt"
grep -q 'BEGIN OPENSSH PRIVATE KEY' "$plain" || fail "Inhalt des Backup-Schlüssels fehlt"
grep -q '^  zukunft_secret:$' "$plain" || fail "unbekannte Secret-Datei soll mitgesichert werden"
grep -q '^  docker-compose.local.yml:$' "$plain" || fail "docker-compose.local.yml fehlt"
grep -q '^  host_key_fingerprints: "SHA256:' "$plain" || fail "Host-Key-Fingerabdruck fehlt"
# Weiteres Ziel: eigener Fingerabdruck und Repository-ID in der Mappe (1.14)
grep -q '^  target2_host_key_fingerprints: "SHA256:' "$plain" || fail "Host-Key-Fingerabdruck von Ziel 2 fehlt"
grep -q "^  target2_repository_id: \"$(printf 'b%.0s' $(seq 64))\"$" "$plain" || fail "Repository-ID von Ziel 2 fehlt"
[ "$(grep '^  target2_host_key_fingerprints:' "$plain")" != "$(grep '^  host_key_fingerprints:' "$plain" | sed 's/^  /  target2_/')" ] || fail "Ziel 2 darf nicht den Fingerabdruck von Ziel 1 tragen"
grep -q '^    - "verein.example.org"$' "$plain" || fail "Mandanten-Domain fehlt"
grep -q '^  schema_version: 1$' "$plain" || fail "Schema-Version fehlt"
grep -q '^  - kind: "backup"$' "$plain" || fail "missing-Eintrag fehlt"
body_sum="$(awk '/^checksum:$/ { exit } { print }' "$plain" | sha256sum | cut -d' ' -f1)"
grep -q "^  value: \"$body_sum\"$" "$plain" || fail "Prüfsumme falsch"

# 4) Unvollständige .env: Pflichtwert fehlt -> Datei trotzdem, missing nennt ihn, Exit 3
cp "$PROJECT/.env" "$TEST_DIR/env.full"
grep -v '^STORAGE_CREDENTIALS_KEY=' "$TEST_DIR/env.full" > "$PROJECT/.env"
rm -f "$OUT"/*
rc=0
run_kit --plaintext "$OUT" > "$TEST_DIR/o4" 2>&1 || rc=$?
[ "$rc" = 3 ] || fail "fehlender Pflichtwert: Exit 3 erwartet"
grep -q 'env STORAGE_CREDENTIALS_KEY' "$TEST_DIR/o4" || fail "fehlender Pflichtwert nicht gemeldet"
grep -q '^    name: "STORAGE_CREDENTIALS_KEY"$' "$OUT"/*.yaml || fail "fehlender Pflichtwert nicht im Abschnitt missing"
cp "$TEST_DIR/env.full" "$PROJECT/.env"

# 5) Roundtrip: verschlüsselte Mappe -> Restore liest sie und schreibt dieselbe .env
# shellcheck source=scripts/lib/env.sh
source "$REPO_DIR/scripts/lib/env.sh"
# shellcheck source=scripts/lib/restore_from_backup.sh
source "$REPO_DIR/scripts/lib/restore_from_backup.sh"
# shellcheck source=scripts/lib/recovery_kit.sh
source "$REPO_DIR/scripts/lib/recovery_kit.sh"

restore_case() {
  if [ -n "${RESTORE_TTY_FD:-}" ]; then exec {RESTORE_TTY_FD}<&-; RESTORE_TTY_FD=""; fi
  rm -rf "$TEST_DIR/new" "$TEST_DIR/newhome"
  mkdir -p "$TEST_DIR/new" "$TEST_DIR/newhome"
  ENVIRONMENT="test"
  PROJECT_DIR="$TEST_DIR/new"
  ENV_FILE="$PROJECT_DIR/.env"
  RESTORE_TTY="$TEST_DIR/answers"
  RECOVERY_KIT_LOADED=0
  RESTORE_NEW_ENV=0
}

restore_case
# Passwort, dann «ja» zur unvollständigen Mappe (Borg-Export fehlt im Test)
printf '%s\nja\n' "$PASSWORD" > "$RESTORE_TTY"
(HOME="$TEST_DIR/newhome"; RECOVERY_KIT_FILE="$kit" restore_prepare_env) > "$TEST_DIR/o5" 2>&1 || { cat "$TEST_DIR/o5" >&2; fail "Mappe sollte sich einlesen lassen"; }
no_values_in "$TEST_DIR/o5"
[ "$(stat -c '%a' "$ENV_FILE")" = 600 ] || fail ".env aus der Mappe muss 600 sein"
compare_env() {
  local key
  (
    load_env_file "$TEST_DIR/env.full" > /dev/null
    for key in $(grep -o '^[A-Z0-9_]*=' "$TEST_DIR/env.full" | tr -d '=' | grep -v '^TRAEFIK_WEB_DOMAIN$\|_PATH$'); do
      printf '%s=%s\n' "$key" "${!key}"
    done
  ) > "$TEST_DIR/a"
  (
    load_env_file "$ENV_FILE" > /dev/null
    for key in $(grep -o '^[A-Z0-9_]*=' "$TEST_DIR/env.full" | tr -d '=' | grep -v '^TRAEFIK_WEB_DOMAIN$\|_PATH$'); do
      printf '%s=%s\n' "$key" "${!key}"
    done
  ) > "$TEST_DIR/b"
  cmp -s "$TEST_DIR/a" "$TEST_DIR/b" || { diff "$TEST_DIR/a" "$TEST_DIR/b" | sed 's/=.*/=<Wert>/' >&2; fail "Werte nach dem Roundtrip verschieden"; }
}
compare_env
[ ! -e "$TEST_DIR/new/INJECTED" ] || fail "Shell-Injection beim Einlesen"
grep -q '^BACKUP_KNOWN_HOSTS_PATH=' "$ENV_FILE" || fail "Pfad des known_hosts fehlt"
known_hosts="$(load_env_file "$ENV_FILE" > /dev/null; printf '%s' "$BACKUP_KNOWN_HOSTS_PATH")"
[ "$known_hosts" = "$TEST_DIR/newhome/.hocx-backup/known_hosts" ] || fail "known_hosts-Pfad muss unter \$HOME/.hocx-backup liegen"
if ! cmp -s "$known_hosts" "$TEST_DIR/home/.hocx-backup/known_hosts"; then fail "known_hosts aus der Mappe nicht übernommen"; fi
[ -f "$TEST_DIR/new/docker-compose.local.yml.from-kit" ] || fail "docker-compose.local.yml nur als Vorschlag (.from-kit) erwartet"
[ ! -e "$TEST_DIR/new/docker-compose.local.yml" ] || fail "docker-compose.local.yml darf nie direkt aktiv werden"

# Backup-Schlüssel aus der Mappe nur nach Rückfrage; Host-Key muss zur Mappe passen
(
  RECOVERY_KIT_FILE="$kit"
  restore_case
  printf '%s\nja\nja\n' "$PASSWORD" > "$RESTORE_TTY"
  HOME="$TEST_DIR/newhome"
  restore_prepare_env > /dev/null 2>&1 || fail "Mappe sollte sich einlesen lassen"
  recovery_kit_offer_ssh_key "$TEST_DIR/newhome/.hocx-backup/id_backup" > "$TEST_DIR/o6" 2>&1 || fail "Schlüssel aus der Mappe nach ja erwartet"
  cmp -s "$TEST_DIR/newhome/.hocx-backup/id_backup" "$TEST_DIR/home/.hocx-backup/id_backup" || fail "Backup-Schlüssel falsch übernommen"
  [ "$(stat -c '%a' "$TEST_DIR/newhome/.hocx-backup/id_backup")" = 600 ] || fail "Backup-Schlüssel muss 600 sein"
  no_values_in "$TEST_DIR/o6"
  recovery_kit_check_host_key "$known_hosts" 2> /dev/null || fail "Host-Key sollte passen"
  ssh-keygen -q -t ed25519 -N "" -C other -f "$TEST_DIR/other"
  printf '[u1.example.net]:23 %s\n' "$(cut -d' ' -f1,2 "$TEST_DIR/other.pub")" > "$TEST_DIR/other_known_hosts"
  if recovery_kit_check_host_key "$TEST_DIR/other_known_hosts" 2> /dev/null; then fail "fremder Host-Key muss abgelehnt werden"; fi
  # Weiteres Ziel (1.14): eigener Fingerabdruck aus der Mappe, fremder Host-Key -> Abbruch
  recovery_kit_check_host_key "$TEST_DIR/home/.hocx-backup/target2/known_hosts" 2 2> /dev/null || fail "Host-Key von Ziel 2 sollte passen"
  if recovery_kit_check_host_key "$TEST_DIR/home/.hocx-backup/known_hosts" 2 2> /dev/null; then fail "Host-Key von Ziel 1 darf für Ziel 2 nicht gelten"; fi
  if recovery_kit_check_host_key "$TEST_DIR/other_known_hosts" 2 2> /dev/null; then fail "fremder Host-Key für Ziel 2 muss abgelehnt werden"; fi
  # Geführter Restore aus Ziel 2 mit untergeschobenem Host-Key verweigert
  load_env_file "$ENV_FILE" > /dev/null
  cp "$TEST_DIR/home/.hocx-backup/target2/id_backup" "$TEST_DIR/t2key" && chmod 600 "$TEST_DIR/t2key"
  # shellcheck disable=SC2034  # gelesen von restore_setup_backup (indirekt über restore_backup_value)
  BACKUP_TARGET2_SSH_KEY_PATH="$TEST_DIR/t2key"
  # shellcheck disable=SC2034
  BACKUP_TARGET2_KNOWN_HOSTS_PATH="$TEST_DIR/other_known_hosts"
  # shellcheck disable=SC2034
  BACKUP_TARGET2_PASSPHRASE="zz-target2-pass"
  # shellcheck disable=SC2034  # gelesen von restore_setup_backup
  RESTORE_BACKUP_TARGET=2
  if restore_setup_backup > "$TEST_DIR/o6b" 2>&1; then fail "Restore aus Ziel 2 mit falschem Host-Key muss abbrechen"; fi
  grep -q 'Host-Key passt nicht zur Notfallmappe' "$TEST_DIR/o6b" || { cat "$TEST_DIR/o6b" >&2; fail "Abbruchgrund fehlt"; }
  # shellcheck disable=SC2034
  BACKUP_TARGET2_KNOWN_HOSTS_PATH="$TEST_DIR/home/.hocx-backup/target2/known_hosts"
  restore_setup_backup > "$TEST_DIR/o6c" 2>&1 || { cat "$TEST_DIR/o6c" >&2; fail "Restore aus Ziel 2 mit passendem Host-Key sollte weiterlaufen"; }
)

# 5b) Restore auf neuem Server mit zwei Zielen (Querreview 1.14, Fund 4): Pfade aller Ziele zeigen unter das
# neue $HOME, die Schlüssel der nicht gewählten Ziele entstehen vorher, und deploy.sh schreibt danach die
# Secret-Dateien ALLER Ziele, ohne abzubrechen (write_backup_secret_files aus deploy.sh).
for fn in write_secret_file copy_secret_file write_backup_secret_files; do
  awk -v start="$fn() {" '$0 == start {f=1} f {print} f && $0 == "}" {exit}' "$REPO_DIR/scripts/deploy.sh" >> "$TEST_DIR/deploy_functions.sh"
  grep -q "^$fn() {" "$TEST_DIR/deploy_functions.sh" || fail "Funktion $fn fehlt in deploy.sh"
done
# shellcheck source=/dev/null
source "$TEST_DIR/deploy_functions.sh"
# shellcheck disable=SC2034  # von write_secret_file (aus deploy.sh) gefüllt
CHANGED_SECRETS=()
two_target_case() {
  RECOVERY_KIT_FILE="$kit"
  restore_case
  HOME="$TEST_DIR/newhome"
  printf '%s\n' "$@" > "$RESTORE_TTY"
  restore_prepare_env > /dev/null 2>&1 || fail "Mappe sollte sich einlesen lassen"
  load_env_file "$ENV_FILE" > /dev/null
  rm -rf "$TEST_DIR/secrets" && mkdir -m 700 "$TEST_DIR/secrets"
}
# a) Aus Ziel 1, beide Schlüssel aus der Mappe
(
  two_target_case "$PASSWORD" ja ja ja
  [ "$BACKUP_TARGET2_SSH_KEY_PATH" = "$HOME/.hocx-backup/target2/id_backup" ] || fail "Schlüsselpfad von Ziel 2 nicht unter \$HOME/.hocx-backup/target2"
  [ "$BACKUP_TARGET2_KNOWN_HOSTS_PATH" = "$HOME/.hocx-backup/target2/known_hosts" ] || fail "known_hosts-Pfad von Ziel 2 nicht unter \$HOME/.hocx-backup/target2"
  cmp -s "$BACKUP_TARGET2_KNOWN_HOSTS_PATH" "$TEST_DIR/home/.hocx-backup/target2/known_hosts" || fail "Host-Key von Ziel 2 nicht aus der Mappe"
  RESTORE_BACKUP_TARGET=1
  restore_setup_backup > "$TEST_DIR/o9a" 2>&1 || { cat "$TEST_DIR/o9a" >&2; fail "Restore aus Ziel 1 mit Ziel 2 sollte weiterlaufen"; }
  no_values_in "$TEST_DIR/o9a"
  cmp -s "$BACKUP_TARGET2_SSH_KEY_PATH" "$TEST_DIR/home/.hocx-backup/target2/id_backup" || fail "Schlüssel von Ziel 2 nicht aus der Mappe"
  [ "$(stat -c '%a' "$BACKUP_TARGET2_SSH_KEY_PATH")" = 600 ] || fail "Schlüssel von Ziel 2 muss 600 sein"
  write_backup_secret_files "$TEST_DIR/secrets" 2> "$TEST_DIR/o9a-deploy" || { cat "$TEST_DIR/o9a-deploy" >&2; fail "deploy.sh bricht bei Ziel 2 ab"; }
  [ "$(cat "$TEST_DIR/secrets/backup_target2_ssh_key")" = "$(cat "$TEST_DIR/home/.hocx-backup/target2/id_backup")" ] || fail "Secret-Datei von Ziel 2 falsch"
)
# b) Aus Ziel 2, Schlüssel der Mappe abgelehnt: neue Schlüssel für beide Ziele, kein Abbruch
(
  two_target_case "$PASSWORD" ja nein ja nein
  RESTORE_BACKUP_TARGET=2
  restore_setup_backup > "$TEST_DIR/o9b" 2>&1 || { cat "$TEST_DIR/o9b" >&2; fail "Restore aus Ziel 2 mit Ziel 1 sollte weiterlaufen"; }
  no_values_in "$TEST_DIR/o9b"
  [ -f "$BACKUP_SSH_KEY_PATH" ] && [ -f "$BACKUP_TARGET2_SSH_KEY_PATH" ] || fail "neue Schlüssel fehlen"
  cmp -s "$BACKUP_SSH_KEY_PATH" "$TEST_DIR/home/.hocx-backup/id_backup" && fail "abgelehnter Schlüssel von Ziel 1 trotzdem übernommen"
  grep -q 'Backup-Ziel 1: neuer Schlüssel' "$TEST_DIR/o9b" || fail "Hinweis zum neuen Schlüssel von Ziel 1 fehlt"
  [ "$(grep -c 'restrict-to-repository' "$TEST_DIR/o9b")" = 2 ] || fail "authorized_keys-Zeilen für beide Ziele erwartet"
  write_backup_secret_files "$TEST_DIR/secrets" 2> /dev/null || fail "deploy.sh bricht bei Ziel 1 ab"
)
# c) Host-Key von Ziel 2 fehlt: nie ungeprüft übernommen, Ziel 2 ausgeschaltet, kein Abbruch
(
  two_target_case "$PASSWORD" ja ja ja
  rm -f "$BACKUP_TARGET2_KNOWN_HOSTS_PATH"
  RESTORE_BACKUP_TARGET=1
  restore_setup_backup > "$TEST_DIR/o9c" 2>&1 || { cat "$TEST_DIR/o9c" >&2; fail "fehlender Host-Key von Ziel 2 darf nicht abbrechen"; }
  load_env_file "$ENV_FILE" > /dev/null
  [ "$BACKUP_TARGET2_ENABLED" = false ] && [ -z "$BACKUP_TARGET2_KNOWN_HOSTS_PATH" ] || fail "Ziel 2 ohne Host-Key muss ausgeschaltet sein"
  write_backup_secret_files "$TEST_DIR/secrets" 2> /dev/null || fail "deploy.sh bricht ab"
  [ ! -s "$TEST_DIR/secrets/backup_target2_known_hosts" ] || fail "leerer Platzhalter für known_hosts von Ziel 2 erwartet"
)
# d) Pfade der Ziele 2/3 aus einer veränderten Mappe werden nie übernommen (Fund 8)
restore_case
awk '/^checksum:$/ { exit } { print }' "$plain" | sed "s|^  BACKUP_TARGET2_SSH_KEY_PATH: .*|  BACKUP_TARGET2_SSH_KEY_PATH: \"$TEST_DIR/newhome/.ssh/authorized_keys\"|" > "$TEST_DIR/evil2-notfallmappe.yaml"
grep -q 'newhome/.ssh/authorized_keys' "$TEST_DIR/evil2-notfallmappe.yaml" || fail "Testaufbau: Pfad von Ziel 2 nicht ersetzt"
printf 'checksum:\n  algorithm: "sha256"\n  value: "%s"\n' "$(sha256sum < "$TEST_DIR/evil2-notfallmappe.yaml" | cut -d' ' -f1)" >> "$TEST_DIR/evil2-notfallmappe.yaml"
printf 'ja\n' > "$RESTORE_TTY"
(HOME="$TEST_DIR/newhome"; RECOVERY_KIT_FILE="$TEST_DIR/evil2-notfallmappe.yaml" restore_prepare_env) > /dev/null 2>&1 || fail "veränderte, aber gültige Mappe sollte lesbar sein"
[ "$(load_env_file "$ENV_FILE" > /dev/null; printf '%s' "$BACKUP_TARGET2_SSH_KEY_PATH")" = "$TEST_DIR/newhome/.hocx-backup/target2/authorized_keys" ] \
  || fail "Pfad von Ziel 2 muss unter \$HOME/.hocx-backup/target2 liegen"

# 6) Falsches Passwort, veränderte Datei, falsche Schema-Version -> Abbruch ohne .env
restore_case
printf 'falsch-falsch-falsch\n' > "$RESTORE_TTY"
if (RECOVERY_KIT_FILE="$kit" restore_prepare_env) > /dev/null 2>&1; then fail "falsches Passwort muss abbrechen"; fi
[ ! -e "$ENV_FILE" ] || fail "bei falschem Passwort darf keine .env entstehen"

restore_case
sed 's/zz-borg pass/zz-BORG pass/' "$plain" > "$TEST_DIR/tampered-notfallmappe.yaml"
if (RECOVERY_KIT_FILE="$TEST_DIR/tampered-notfallmappe.yaml" restore_prepare_env) > "$TEST_DIR/o7" 2>&1; then fail "veränderte Mappe muss abgelehnt werden"; fi
grep -q 'Prüfsumme' "$TEST_DIR/o7" || fail "Hinweis auf die Prüfsumme fehlt"
[ ! -e "$ENV_FILE" ] || fail "bei falscher Prüfsumme darf keine .env entstehen"

restore_case
awk '/^checksum:$/ { exit } { sub(/^  schema_version: 1$/, "  schema_version: 99"); print }' "$plain" > "$TEST_DIR/v99-notfallmappe.yaml"
printf 'checksum:\n  algorithm: "sha256"\n  value: "%s"\n' "$(sha256sum < "$TEST_DIR/v99-notfallmappe.yaml" | cut -d' ' -f1)" >> "$TEST_DIR/v99-notfallmappe.yaml"
if (RECOVERY_KIT_FILE="$TEST_DIR/v99-notfallmappe.yaml" restore_prepare_env) > "$TEST_DIR/o8" 2>&1; then fail "unbekannte Schema-Version muss abbrechen"; fi
grep -q 'Schema-Version 99' "$TEST_DIR/o8" || fail "Hinweis auf die Schema-Version fehlt"

# 6b) Pfade aus einer veränderten Mappe werden nie übernommen (z. B. ~/.bash_profile)
restore_case
awk '/^checksum:$/ { exit } { print }' "$plain" | sed "s|^  BACKUP_KNOWN_HOSTS_PATH: .*|  BACKUP_KNOWN_HOSTS_PATH: \"$TEST_DIR/newhome/.bash_profile\"|" > "$TEST_DIR/evil-notfallmappe.yaml"
grep -q 'newhome/.bash_profile' "$TEST_DIR/evil-notfallmappe.yaml" || fail "Testaufbau: Pfad nicht ersetzt"
printf 'checksum:\n  algorithm: "sha256"\n  value: "%s"\n' "$(sha256sum < "$TEST_DIR/evil-notfallmappe.yaml" | cut -d' ' -f1)" >> "$TEST_DIR/evil-notfallmappe.yaml"
printf 'ja\n' > "$RESTORE_TTY"
(HOME="$TEST_DIR/newhome"; RECOVERY_KIT_FILE="$TEST_DIR/evil-notfallmappe.yaml" restore_prepare_env) > /dev/null 2>&1 || fail "veränderte, aber gültige Mappe sollte lesbar sein"
[ ! -e "$TEST_DIR/newhome/.bash_profile" ] || fail "Mappe darf beliebige Pfade im Home schreiben"
[ -f "$TEST_DIR/newhome/.hocx-backup/known_hosts" ] || fail "Datei gehört nach \$HOME/.hocx-backup/known_hosts"

# 6c) gpg --store (nicht verschlüsselt) wird abgelehnt, obwohl gpg es mit jedem Passwort öffnet
restore_case
GNUPGHOME="$(mktemp -d)" gpg --batch --quiet --store --output "$TEST_DIR/store-notfallmappe.yaml.gpg" "$plain"
printf 'egal\n' > "$RESTORE_TTY"
if (RECOVERY_KIT_FILE="$TEST_DIR/store-notfallmappe.yaml.gpg" restore_prepare_env) > /dev/null 2>&1; then fail "unverschlüsseltes OpenPGP-Paket muss abgelehnt werden"; fi

# 6d) Grosse Mappe (> 64 KiB): Parsen legt keine Temp-Datei mit Inhalt an
restore_case
{ awk '/^checksum:$/ { exit } { print }' "$plain" | sed '/^extra_files:$/q'
  printf '  gross.txt:\n    content: "%s"\n\n' "$(head -c 90000 /dev/zero | tr '\0' 'x')"
  awk '/^checksum:$/ { exit } f { print } /^extra_files:$/ { f = 1 }' "$plain"; } > "$TEST_DIR/big-notfallmappe.yaml"
printf 'checksum:\n  algorithm: "sha256"\n  value: "%s"\n' "$(sha256sum < "$TEST_DIR/big-notfallmappe.yaml" | cut -d' ' -f1)" >> "$TEST_DIR/big-notfallmappe.yaml"
mkdir -p "$TEST_DIR/tmpdir"
(
  export TMPDIR="$TEST_DIR/tmpdir"
  RECOVERY_KIT_TEXT="$(cat "$TEST_DIR/big-notfallmappe.yaml")"
  recovery_kit_parse 2> /dev/null || fail "grosse Mappe sollte lesbar sein"
  [ "${#RK_EXTRA[gross.txt]}" = 90000 ] || fail "grosser Inhalt falsch gelesen"
  [ -z "$(ls -A "$TMPDIR")" ] || fail "Temp-Datei beim Parsen"
)
# shellcheck disable=SC2016 # sucht den wörtlichen Text
grep -q '<<< "\$body"' "$REPO_DIR/scripts/lib/recovery_kit.sh" && fail "Here-String mit Mappeninhalt (Temp-Datei bei > 64 KiB)"

# 6e) Zielverzeichnis, in das andere schreiben dürfen (z. B. /tmp), wird abgelehnt
mkdir -p "$TEST_DIR/shared"
chmod 1777 "$TEST_DIR/shared"
if run_kit --plaintext "$TEST_DIR/shared" > /dev/null 2>&1; then fail "gruppen-/weltbeschreibbares Ziel muss abgelehnt werden"; fi
[ -z "$(ls -A "$TEST_DIR/shared")" ] || fail "im unsicheren Ziel wurde geschrieben"

# 7) Eine gesicherte .env geht weiter wie bisher; leer = neue .env
restore_case
printf '%s\n' "$TEST_DIR/env.full" > "$RESTORE_TTY"
chmod 600 "$TEST_DIR/env.full"
restore_prepare_env > /dev/null 2>&1 || fail "gesicherte .env sollte übernommen werden"
cmp -s "$ENV_FILE" "$TEST_DIR/env.full" || fail ".env unverändert erwartet"
restore_case
printf '\n' > "$RESTORE_TTY"
restore_prepare_env > /dev/null 2>&1 || fail "leere Eingabe = neue .env"
[ "$RESTORE_NEW_ENV" = 1 ] || fail "RESTORE_NEW_ENV erwartet"

echo "recovery_kit: ok"
