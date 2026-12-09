#!/usr/bin/env bash
# hocX Notfallmappe - erzeugt eine Datei mit allen Werten und Schlüsseln, die für einen Restore dieser
# Installation auf einem neuen Server nötig sind (Admin-Konsole › Backups › Notfallmappe).
#
# Aufruf als Deploy-Benutzer im Projektverzeichnis (dort, wo .env und scripts/deploy.sh liegen):
#   bash hocx-notfallmappe.sh [ZIELVERZEICHNIS]        Standard: $HOME, verschlüsselt (gpg AES256 oder age)
#   bash hocx-notfallmappe.sh --plaintext [ZIEL]       nur auf ausdrücklichen Wunsch: Klartext
#   Weitere Optionen: --project DIR (Standard: aktuelles Verzeichnis)
#
# Das Skript gibt nie Werte aus (nur Namen und Anzahlen), liest .env als Daten (nie per source), legt
# keinen Klartext auf die Platte (ausser mit --plaintext) und schreibt die Datei mit Rechten 0600.
# Exit-Code 0 = vollständig, 3 = Datei geschrieben, aber Pflichtwerte fehlen (Abschnitt missing),
# 1 = Fehler (keine Datei). Die Erwartungsliste unten hat die Admin-Konsole aus dem Stand dieser
# Installation erzeugt; nach einem Update oder Schlüsselwechsel die Mappe neu erstellen.
#
# Vorlage: backend/app/services/recovery_kit/notfallmappe.sh (die Konsole fügt nur die Daten ein).

set -euo pipefail
umask 077
export LC_ALL=C

SCHEMA_VERSION=1

# Erwartungsliste (Daten, kein Code): Zeilen mit Tabulator-getrennten Feldern, siehe
# backend/app/services/recovery_kit/script.py.
hocx_manifest() {
  cat << 'HOCX_MANIFEST_END'
# @@HOCX_MANIFEST@@
HOCX_MANIFEST_END
}

say() { printf '%s\n' "$*" >&2; }
die() {
  say "FEHLER: $*"
  exit 1
}

usage() {
  say "Aufruf: bash $0 [--plaintext] [--project DIR] [ZIELVERZEICHNIS]"
}

PROJECT_DIR="$PWD"
TARGET_DIR="${HOME:-}"
PLAINTEXT=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --plaintext) PLAINTEXT=1 ;;
    --project)
      [ "$#" -ge 2 ] || { usage; exit 1; }
      PROJECT_DIR="$2"
      shift
      ;;
    -h | --help) usage; exit 0 ;;
    -*) usage; exit 1 ;;
    *) TARGET_DIR="$1" ;;
  esac
  shift
done

# Als root gehörte die Datei root, und root liest auch fremde Dateien - nur Tests dürfen das umgehen.
[ "$(id -u)" != 0 ] || [ "${HOCX_RECOVERY_KIT_TEST_ALLOW_ROOT:-}" = 1 ] \
  || die "nicht als root starten, sondern als Deploy-Benutzer (z. B. sudo -iu hocx-deploy)."
[ -n "$TARGET_DIR" ] || die "Zielverzeichnis fehlt."
[ -d "$TARGET_DIR" ] && [ ! -L "$TARGET_DIR" ] || die "Zielverzeichnis $TARGET_DIR existiert nicht (oder ist ein Symlink)."
[ -w "$TARGET_DIR" ] || die "Zielverzeichnis $TARGET_DIR ist nicht beschreibbar."
# Nur ein eigenes, für andere nicht beschreibbares Verzeichnis (kein /tmp): sonst könnte jemand unter
# dem vorhersagbaren Namen eine Datei, ein FIFO oder einen Symlink vorbereiten.
[ "$(stat -c '%u' "$TARGET_DIR")" = "$(id -u)" ] || die "Zielverzeichnis $TARGET_DIR gehört nicht dir (z. B. \$HOME verwenden)."
(( (8#$(stat -c '%a' "$TARGET_DIR") & 022) == 0 )) || die "Zielverzeichnis $TARGET_DIR ist für andere beschreibbar (z. B. \$HOME verwenden)."
ENV_FILE="$PROJECT_DIR/.env"
SECRETS_DIR="$PROJECT_DIR/.secrets"
[ -f "$ENV_FILE" ] && [ ! -L "$ENV_FILE" ] || die "$ENV_FILE fehlt oder ist ein Symlink - im Projektverzeichnis starten oder --project angeben."
[ -r "$ENV_FILE" ] || die "$ENV_FILE ist nicht lesbar (als Deploy-Benutzer starten)."

# --- Erwartungsliste lesen --------------------------------------------------------------------
declare -A META=() ENV_REQUIRED=() ENV_SECRET=() ENV_PURPOSE=() ENV_LOSS=() ENV_GROUP=() RETIRED=() BACKUP_INFO=()
declare -a ENV_KEYS=() FILE_NAMES=() EXTRA_PATHS=() FEATURES=() TENANT_DOMAINS=()
declare -A FILE_KIND=() FILE_KEY=() FILE_PURPOSE=() EXTRA_PURPOSE=()
while IFS=$'\t' read -r kind f1 f2 f3 f4 f5 f6; do
  case "$kind" in
    meta) META[$f1]="$f2" ;;
    env)
      ENV_KEYS+=("$f1")
      ENV_GROUP[$f1]="$f2"
      ENV_SECRET[$f1]="$f3"
      ENV_REQUIRED[$f1]="$f4"
      ENV_PURPOSE[$f1]="$f5"
      ENV_LOSS[$f1]="$f6"
      ;;
    retired) RETIRED[$f1]=1 ;;
    file)
      FILE_NAMES+=("$f1")
      FILE_KIND[$f1]="$f2"
      FILE_KEY[$f1]="$f3"
      FILE_PURPOSE[$f1]="$f4"
      ;;
    extra)
      EXTRA_PATHS+=("$f1")
      EXTRA_PURPOSE[$f1]="$f2"
      ;;
    feature) FEATURES+=("$f1"$'\t'"$f2") ;;
    domain) TENANT_DOMAINS+=("$f1") ;;
    backup) BACKUP_INFO[$f1]="$f2" ;;
    *) ;;
  esac
done < <(hocx_manifest)
[ "${#ENV_KEYS[@]}" -gt 0 ] || die "Erwartungsliste leer - Skript neu aus der Admin-Konsole kopieren."
ENVIRONMENT="${META[environment]:-unbekannt}"
case "$ENVIRONMENT" in prod | test) ;; *) die "Ungültige Umgebung in der Erwartungsliste." ;; esac

if [ -r /etc/hocx/environment ]; then
  IFS= read -r host_environment < /etc/hocx/environment || true
  if [ "${host_environment:-}" != "$ENVIRONMENT" ]; then
    die "Dieser Host ist als '${host_environment:-?}' markiert, das Skript stammt aus der Konsole der Umgebung '$ENVIRONMENT'."
  fi
fi

# --- .env als Daten lesen (gleiche Regeln wie scripts/lib/env.sh::load_env_file) ---------------
declare -A VALUES=()
declare -a FOUND_KEYS=() UNKNOWN_KEYS=()

unescape_double_quoted() {
  local input="$1" output="" char next i=0
  while [ "$i" -lt "${#input}" ]; do
    char="${input:i:1}"
    if [ "$char" = "\\" ] && [ $((i + 1)) -lt "${#input}" ]; then
      next="${input:i+1:1}"
      case "$next" in
        n) output+=$'\n' ;;
        r) output+=$'\r' ;;
        t) output+=$'\t' ;;
        '"') output+='"' ;;
        "\\") output+="\\" ;;
        *) output+="$char$next" ;;
      esac
      i=$((i + 2))
      continue
    fi
    output+="$char"
    i=$((i + 1))
  done
  REPLY="$output"
}

strip_unquoted_comment() {
  local value="$1" i seen_text=false
  for ((i = 0; i < ${#value}; i++)); do
    case "${value:i:1}" in
      [[:space:]]) ;;
      "#")
        if [ "$seen_text" = true ] && [ "$i" -gt 0 ] && [[ "${value:i-1:1}" == [[:space:]] ]]; then
          value="${value:0:i}"
          break
        fi
        seen_text=true
        ;;
      *) seen_text=true ;;
    esac
  done
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  REPLY="$value"
}

declare -A EXPECTED=()
for key in "${ENV_KEYS[@]}"; do EXPECTED[$key]=1; done
line_number=0
while IFS= read -r line || [ -n "$line" ]; do
  line_number=$((line_number + 1))
  line="${line%$'\r'}"
  [[ "$line" =~ ^[[:space:]]*$ || "$line" =~ ^[[:space:]]*# ]] && continue
  line="${line#export }"
  if [[ ! "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
    die "Zeile $line_number in .env ist kein KEY=VALUE (Inhalt wird nicht angezeigt)."
  fi
  key="${BASH_REMATCH[1]}"
  value="${BASH_REMATCH[2]}"
  [ -z "${RETIRED[$key]:-}" ] || continue
  if [[ "$value" == "'"*"'" && ${#value} -ge 2 ]]; then
    value="${value:1:${#value}-2}"
  elif [[ "$value" == '"'*'"' && ${#value} -ge 2 ]]; then
    unescape_double_quoted "${value:1:${#value}-2}"
    value="$REPLY"
  else
    strip_unquoted_comment "$value"
    value="$REPLY"
  fi
  if [ -z "${VALUES[$key]+x}" ]; then
    FOUND_KEYS+=("$key")
    [ -n "${EXPECTED[$key]:-}" ] || UNKNOWN_KEYS+=("$key")
  fi
  VALUES[$key]="$value"
done < "$ENV_FILE"

value_of() { printf '%s' "${VALUES[$1]:-}"; }
is_true() { case "${VALUES[$1]:-}" in true | True | TRUE | 1 | yes | on) return 0 ;; *) return 1 ;; esac; }

required_now() {
  local rule="$1"
  case "$rule" in
    always) return 0 ;;
    if_true:*) is_true "${rule#if_true:}" ;;
    if_set:*) [ -n "${VALUES[${rule#if_set:}]:-}" ] ;;
    *) return 1 ;;
  esac
}

# --- YAML-Ausgabe: jeder Wert als Zeichenkette in doppelten Anführungszeichen ------------------
# Maschinenlesbar mit jedem YAML-Parser und mit scripts/lib/recovery_kit.sh (ohne Python/yq).
yaml_quote() {
  local s="$1" out="" c i code
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\n'/\\n}"
  s="${s//$'\r'/\\r}"
  s="${s//$'\t'/\\t}"
  if [[ "$s" == *[[:cntrl:]]* ]]; then
    for ((i = 0; i < ${#s}; i++)); do
      c="${s:i:1}"
      if [[ "$c" == [[:cntrl:]] ]]; then
        printf -v code '%02X' "'$c"
        out+="\\x$code"
      else
        out+="$c"
      fi
    done
    s="$out"
  fi
  REPLY="\"$s\""
}

# Kommentartext: einzeilig, ohne Steuerzeichen.
comment_text() {
  local s="$1"
  s="${s//[[:cntrl:]]/ }"
  REPLY="$s"
}

BODY=""
emit() { BODY+="$1"$'\n'; }
emit_kv() {
  yaml_quote "$3"
  emit "$1$2: $REPLY"
}

declare -a MISSING=()
missing() { MISSING+=("$1"$'\t'"$2"$'\t'"$3"); }

created_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
host_name="$(hostname 2> /dev/null || echo unbekannt)"
version="$(value_of HOCX_VERSION)"
project="${META[compose_project]:-}"

# --- Kopf -----------------------------------------------------------------------------------
comment_text "$ENVIRONMENT, hocX ${version:-?}, erstellt $created_at auf $host_name"
emit "# hocX Notfallmappe - $REPLY"
emit "# VERTRAULICH: enthält alle Schlüssel dieser Installation. Offline im Passwortmanager/Tresor"
emit "# aufbewahren, getrennt vom Server und vom Backup. Das Passwort der Verschlüsselung separat."
emit "#"
emit "# Restore auf einem neuen Server (RUNBOOK Abschnitt 8 bis und mit provision_deploy_user.sh, dann als"
emit "# Deploy-Benutzer im Repo-Checkout, Datei auf den Server kopieren):"
emit "#   ./scripts/deploy.sh $ENVIRONMENT --restore-from-backup --recovery-kit /pfad/zu/dieser/datei"
emit "# deploy.sh prüft Prüfsumme und Schema, übernimmt .env, Storage-Box-Zugang und Host-Key und führt"
emit "# durch die Wahl des Wiederherstellungspunkts (docs-site: technik/backup/restore.md)."
emit "# Danach: DNS der Domains (Abschnitt domains) auf den neuen Server, Wartung im Admin-Portal freigeben."
emit "#"
emit "# Nicht in dieser Datei (absichtlich getrennt aufbewahren):"
emit "#   - privater Schlüssel der lokalen Dumps (dump-private.asc) - liegt bewusst nie auf dem Server"
emit "#   - Zugang Hetzner Robot / Wartungsschlüssel der Storage Box, DNS-/Registrar-Zugang"
emit "#   - OpenZiti-Identitäten des Admin-Zugangs, Passkeys der Plattform-Admins (Geräte der Personen)"
emit "#"
emit "# Format: YAML, alle Werte als Zeichenkette in doppelten Anführungszeichen (Escapes \\n \\\" \\\\ \\xNN)."
emit "# checksum.value = SHA-256 über alle Zeilen vor der Zeile «checksum:». Fehlt etwas: Abschnitt missing."
emit ""
emit "meta:"
emit "  schema_version: $SCHEMA_VERSION"
emit_kv "  " kind "hocx-recovery-kit"
emit_kv "  " created_at "$created_at"
emit_kv "  " host "$host_name"
emit_kv "  " hocx_version "$version"
emit_kv "  " environment "$ENVIRONMENT"
emit_kv "  " app_environment "$(value_of HOCX_ENVIRONMENT)"
emit_kv "  " compose_project "$project"
emit_kv "  " project_dir "$PROJECT_DIR"
emit_kv "  " console_generated_at "${META[generated_at]:-}"
emit_kv "  " console_hocx_version "${META[version]:-}"
emit_kv "  " key_list_fingerprint "${META[key_fingerprint]:-}"
if [ -n "${META[version]:-}" ] && [ -n "$version" ] && [ "${META[version]}" != "$version" ]; then
  comment_text "Achtung: die Konsole lief mit ${META[version]}, die .env nennt $version - Skript nach dem Update neu kopieren."
  emit "  # $REPLY"
fi
emit ""

# --- env ------------------------------------------------------------------------------------
emit "# Alle Schlüssel der .env. Kommentar je Schlüssel: wofür | ohne: was verloren geht."
emit "env:"
env_count=0
for key in "${ENV_KEYS[@]}"; do
  rule="${ENV_REQUIRED[$key]}"
  has_value=0
  [ -n "${VALUES[$key]+x}" ] && has_value=1
  if [ "$has_value" = 0 ] || [ -z "${VALUES[$key]}" ]; then
    if required_now "$rule"; then
      missing env "$key" "Pflichtwert fehlt oder ist leer"
    fi
  fi
  [ "$has_value" = 1 ] || continue
  label="${ENV_GROUP[$key]}"
  [ "${ENV_SECRET[$key]}" != 1 ] || label="$label, geheim"
  required_now "$rule" && label="$label, Pflicht"
  comment_text "${ENV_PURPOSE[$key]} [$label] | ohne: ${ENV_LOSS[$key]}"
  emit "  # $REPLY"
  emit_kv "  " "$key" "${VALUES[$key]}"
  env_count=$((env_count + 1))
done
for key in "${UNKNOWN_KEYS[@]}"; do
  emit "  # $key: nicht in der Erwartungsliste dieser Version (deploy.sh lehnt unbekannte Schlüssel ab)"
  emit_kv "  " "$key" "${VALUES[$key]}"
  env_count=$((env_count + 1))
done
emit ""

# --- secret_files ---------------------------------------------------------------------------
emit "# Secret-Dateien unter .secrets/. deploy.sh schreibt die aus der .env (source env:...) bei jedem"
emit "# Deploy neu - deren Inhalt steht deshalb nur in env. Dateien, deren Inhalt nicht aus der .env kommt"
emit "# (source file:...), stehen hier vollständig."
emit "secret_files:"
declare -A KNOWN_FILES=()
file_count=0
for name in "${FILE_NAMES[@]}"; do
  KNOWN_FILES[$name]=1
  kind="${FILE_KIND[$name]}"
  key="${FILE_KEY[$name]}"
  path="$SECRETS_DIR/$name"
  emit "  $name:"
  comment_text "${FILE_PURPOSE[$name]}"
  emit "    # $REPLY"
  emit_kv "    " source "$kind:$key"
  if [ "$kind" = env ]; then
    if [ ! -f "$path" ]; then
      status="fehlt (wird beim Deploy geschrieben)"
    elif [ "$(cat -- "$path")" = "${VALUES[$key]:-}" ]; then
      status="ok"
    else
      status="weicht von der .env ab (beim nächsten Deploy neu geschrieben)"
    fi
    emit_kv "    " status "$status"
    continue
  fi
  source_path="${VALUES[$key]:-}"
  content=""
  status=""
  if [ -n "$source_path" ] && [ -f "$source_path" ] && [ ! -L "$source_path" ] && [ -r "$source_path" ]; then
    content="$(cat -- "$source_path")"
    status="ok"
  elif [ -f "$path" ] && [ -s "$path" ]; then
    content="$(cat -- "$path")"
    status="aus .secrets/ (Quelldatei ${source_path:-nicht gesetzt} fehlt)"
  else
    status="fehlt"
  fi
  emit_kv "    " status "$status"
  if [ -n "$content" ]; then
    emit_kv "    " content "$content"
    file_count=$((file_count + 1))
  elif [ "${FILE_KEY[$name]}" != "" ] && required_now "${ENV_REQUIRED[$key]:-optional}"; then
    missing file "$name" "Inhalt nicht lesbar"
  fi
done
if [ -d "$SECRETS_DIR" ]; then
  for path in "$SECRETS_DIR"/*; do
    [ -f "$path" ] && [ ! -L "$path" ] || continue
    name="${path##*/}"
    [ -z "${KNOWN_FILES[$name]:-}" ] || continue
    [[ "$name" =~ ^[A-Za-z0-9_.-]+$ ]] || continue
    emit "  $name:"
    emit "    # nicht in der Erwartungsliste dieser Version - vollständig gesichert (gehört sie nicht hierher, z. B. ein Wartungsschlüssel: aus .secrets/ entfernen)"
    emit_kv "    " source "unbekannt"
    emit_kv "    " status "ok"
    emit_kv "    " content "$(cat -- "$path")"
    file_count=$((file_count + 1))
  done
fi
emit ""

# --- extra_files ----------------------------------------------------------------------------
emit "# Weitere Dateien der Installation im Projektverzeichnis (nur wenn vorhanden)."
emit "extra_files:"
for relative in "${EXTRA_PATHS[@]}"; do
  path="$PROJECT_DIR/$relative"
  [ -f "$path" ] && [ ! -L "$path" ] || continue
  emit "  $relative:"
  comment_text "${EXTRA_PURPOSE[$relative]}"
  emit "    # $REPLY"
  emit_kv "    " content "$(cat -- "$path")"
done
dump_key_path="${VALUES[BACKUP_DUMP_PUBLIC_KEY_PATH]:-$HOME/.hocx-backup/dump-public.asc}"
if [ -f "$dump_key_path" ] && [ ! -L "$dump_key_path" ] && [ -r "$dump_key_path" ]; then
  emit "  dump-public.asc:"
  emit "    # öffentlicher GPG-Schlüssel der lokalen Dumps (BACKUP_DUMP_PUBLIC_KEY_PATH); der private liegt NICHT hier"
  emit_kv "    " content "$(cat -- "$dump_key_path")"
fi
emit ""

# --- backup ---------------------------------------------------------------------------------
emit "backup:"
backup_enabled=false
is_true BACKUP_ENABLED && backup_enabled=true
emit_kv "  " enabled "$backup_enabled"
emit_kv "  " storagebox_host "$(value_of BACKUP_STORAGEBOX_HOST)"
emit_kv "  " storagebox_user "$(value_of BACKUP_STORAGEBOX_USER)"
emit_kv "  " storagebox_port "${VALUES[BACKUP_STORAGEBOX_PORT]:-23}"
emit_kv "  " repository_path "${VALUES[BACKUP_REPOSITORY_PATH]:-hocx-borg}"
emit_kv "  " repository_id "$(value_of BACKUP_REPOSITORY_ID)"
emit_kv "  " repository_id_seen_by_server "${BACKUP_INFO[repository_id]:-}"
if [ -n "${BACKUP_INFO[repository_id]:-}" ] && [ -n "$(value_of BACKUP_REPOSITORY_ID)" ] \
  && [ "${BACKUP_INFO[repository_id],,}" != "$(value_of BACKUP_REPOSITORY_ID | tr '[:upper:]' '[:lower:]')" ]; then
  emit "  # Achtung: BACKUP_REPOSITORY_ID weicht von der ID ab, die der backup-worker zuletzt gesehen hat."
  missing backup repository_id "BACKUP_REPOSITORY_ID passt nicht zum Repository"
fi
emit_kv "  " repository_url "${BACKUP_INFO[repository]:-}"
emit "  # Passphrase des Borg-Repositorys - ohne sie sind ALLE Backups unbrauchbar"
emit_kv "  " passphrase "$(value_of BACKUP_PASSPHRASE)"
fingerprints=""
known_hosts_path="${VALUES[BACKUP_KNOWN_HOSTS_PATH]:-}"
[ -n "$known_hosts_path" ] && [ -f "$known_hosts_path" ] || known_hosts_path="$SECRETS_DIR/backup_known_hosts"
if [ -s "$known_hosts_path" ] && command -v ssh-keygen > /dev/null 2>&1; then
  fingerprints="$(ssh-keygen -lf "$known_hosts_path" 2> /dev/null | awk '{print $2 " " $NF}' | paste -sd ',' - || true)"
fi
emit "  # Fingerabdruck des gepinnten Host-Keys (aus known_hosts berechnet), zum Vergleich beim Restore"
emit_kv "  " host_key_fingerprints "$fingerprints"
emit_kv "  " host_key_fingerprint_expected "$(value_of BACKUP_SSH_HOST_FINGERPRINT)"
if [ "$backup_enabled" = true ] && [ -z "$fingerprints" ]; then
  missing backup host_key_fingerprints "known_hosts der Storage Box fehlt"
fi
borg_key=""
if [ "$backup_enabled" = true ]; then
  container=""
  if command -v docker > /dev/null 2>&1 && [ -n "$project" ]; then
    container="$(docker ps -q --filter "label=com.docker.compose.project=$project" --filter "label=com.docker.compose.service=backup-worker" 2> /dev/null | head -n 1 || true)"
  fi
  if [ -n "$container" ]; then
    say "==> Borg-Schlüssel exportieren (backup-worker, Verbindung zur Storage Box) ..."
    borg_key="$(docker exec -i "$container" python -m app.backup.cli export-key --paper 2> /dev/null || true)"
  fi
  [ -n "$borg_key" ] || missing backup borg_key_export "backup-worker nicht erreichbar oder Export fehlgeschlagen (läuft der Stack?)"
fi
emit "  # Borg-Schlüssel (Papier-Export, borg key import --paper), nötig falls der Schlüssel im Repository beschädigt ist"
emit_kv "  " borg_key_export "$borg_key"
emit "  # Privater Dump-Schlüssel (dump-private.asc): liegt absichtlich NICHT auf dem Server und nicht hier."
emit "  # Getrennt aufbewahren (RUNBOOK Abschnitt 10); nur für verschlüsselte lokale Dumps nötig, nicht für Borg."
emit_kv "  " dump_private_key "separat (nicht auf dem Server)"
# Weitere Backup-Ziele (1.14, BACKUP_TARGET<n>_*): flach im Abschnitt backup (target<n>_…), damit der
# geführte Restore Host-Key und Repository-ID jedes Ziels gegen die Mappe prüfen kann. Jedes Ziel ist ein
# eigenes Repository mit eigener Passphrase und eigenem Schlüssel.
for n in 2 3; do
  is_true "BACKUP_TARGET${n}_ENABLED" || continue
  emit "  # --- Backup-Ziel $n"
  emit_kv "  " "target${n}_name" "$(value_of "BACKUP_TARGET${n}_NAME")"
  emit_kv "  " "target${n}_host" "$(value_of "BACKUP_TARGET${n}_HOST")"
  emit_kv "  " "target${n}_user" "$(value_of "BACKUP_TARGET${n}_USER")"
  emit_kv "  " "target${n}_port" "${VALUES[BACKUP_TARGET${n}_PORT]:-23}"
  emit_kv "  " "target${n}_repository_path" "${VALUES[BACKUP_TARGET${n}_REPOSITORY_PATH]:-hocx-borg}"
  emit_kv "  " "target${n}_repository_id" "$(value_of "BACKUP_TARGET${n}_REPOSITORY_ID")"
  emit_kv "  " "target${n}_repository_id_seen_by_server" "${BACKUP_INFO[target${n}_repository_id]:-}"
  if [ -n "${BACKUP_INFO[target${n}_repository_id]:-}" ] && [ -n "$(value_of "BACKUP_TARGET${n}_REPOSITORY_ID")" ] \
    && [ "${BACKUP_INFO[target${n}_repository_id],,}" != "$(value_of "BACKUP_TARGET${n}_REPOSITORY_ID" | tr '[:upper:]' '[:lower:]')" ]; then
    emit "  # Achtung: BACKUP_TARGET${n}_REPOSITORY_ID weicht von der ID ab, die der backup-worker zuletzt gesehen hat."
    missing backup "target${n}_repository_id" "BACKUP_TARGET${n}_REPOSITORY_ID passt nicht zum Repository"
  fi
  emit_kv "  " "target${n}_repository_url" "${BACKUP_INFO[target${n}_repository]:-}"
  emit_kv "  " "target${n}_immutable" "$(value_of "BACKUP_TARGET${n}_IMMUTABLE")"
  emit "  # Passphrase des Repositorys von Ziel $n - ohne sie sind die Sicherungen dort unbrauchbar"
  emit_kv "  " "target${n}_passphrase" "$(value_of "BACKUP_TARGET${n}_PASSPHRASE")"
  target_fingerprints=""
  target_known_hosts="${VALUES[BACKUP_TARGET${n}_KNOWN_HOSTS_PATH]:-}"
  [ -n "$target_known_hosts" ] && [ -f "$target_known_hosts" ] || target_known_hosts="$SECRETS_DIR/backup_target${n}_known_hosts"
  if [ -s "$target_known_hosts" ] && command -v ssh-keygen > /dev/null 2>&1; then
    target_fingerprints="$(ssh-keygen -lf "$target_known_hosts" 2> /dev/null | awk '{print $2 " " $NF}' | paste -sd ',' - || true)"
  fi
  emit "  # Gepinnter Host-Key von Ziel $n; der geführte Restore lehnt einen abweichenden ab"
  emit_kv "  " "target${n}_host_key_fingerprints" "$target_fingerprints"
  emit_kv "  " "target${n}_host_key_fingerprint_expected" "$(value_of "BACKUP_TARGET${n}_SSH_HOST_FINGERPRINT")"
  [ -n "$target_fingerprints" ] || missing backup "target${n}_host_key_fingerprints" "known_hosts von Ziel $n fehlt"
  target_key=""
  if [ "$backup_enabled" = true ] && [ -n "${container:-}" ]; then
    say "==> Borg-Schlüssel von Ziel $n exportieren ..."
    target_key="$(docker exec -i "$container" python -m app.backup.cli --target "$n" export-key --paper 2> /dev/null || true)"
  fi
  [ -n "$target_key" ] || missing backup "target${n}_borg_key_export" "Export für Ziel $n fehlgeschlagen (läuft der Stack?)"
  emit_kv "  " "target${n}_borg_key_export" "$target_key"
done
emit ""

# --- domains --------------------------------------------------------------------------------
emit "# Nach dem Restore auf den neuen Server zeigen lassen (DNS); Zertifikate holt Traefik selbst."
emit "domains:"
for key in TRAEFIK_DOMAIN TRAEFIK_ADMIN_DOMAIN TRAEFIK_ABGABEBOX_DOMAIN TRAEFIK_DOCS_DOMAIN TRAEFIK_WEBSITE_DOMAIN CLAUDE_CONNECTOR_DOMAIN CLOUD_IMPORT_PICKER_DOMAIN; do
  [ -n "${VALUES[$key]:-}" ] || continue
  emit_kv "  " "$key" "${VALUES[$key]}"
done
emit "  tenant_domains:"
for domain in "${TENANT_DOMAINS[@]}"; do
  yaml_quote "$domain"
  emit "    - $REPLY"
done
emit ""

# --- features -------------------------------------------------------------------------------
emit "# Aktive Funktionen laut Admin-Konsole (zur Kontrolle nach dem Restore)."
emit "features:"
for entry in "${FEATURES[@]}"; do
  emit_kv "  " "${entry%%$'\t'*}" "${entry#*$'\t'}"
done
emit ""

# --- missing --------------------------------------------------------------------------------
emit "# Fehlende Pflichtwerte. Leer = vollständig."
if [ "${#MISSING[@]}" -eq 0 ]; then
  emit "missing: []"
else
  emit "missing:"
  for entry in "${MISSING[@]}"; do
    IFS=$'\t' read -r m_kind m_name m_reason <<< "$entry"
    yaml_quote "$m_kind"
    emit "  - kind: $REPLY"
    emit_kv "    " name "$m_name"
    emit_kv "    " reason "$m_reason"
  done
fi
emit ""

checksum="$(printf '%s' "$BODY" | sha256sum | cut -d' ' -f1)"
CONTENT="${BODY}checksum:"$'\n'"  algorithm: \"sha256\""$'\n'"  value: \"$checksum\""$'\n'

# --- Datei schreiben ------------------------------------------------------------------------
stamp="$(date +%Y-%m-%d-%H%M%S)"
base="$TARGET_DIR/hocx-notfallmappe-$ENVIRONMENT-$stamp.yaml"

# Passwort nur interaktiv (nie als Argument oder Umgebungsvariable); Tests geben eine Datei vor.
read_password() {
  local first second tty="${HOCX_RECOVERY_KIT_TTY:-/dev/tty}" fd
  [ -r "$tty" ] || die "kein Terminal für die Passwortabfrage (interaktiv starten)."
  exec {fd}< "$tty"
  while true; do
    printf 'Passwort für die Notfallmappe (mind. 12 Zeichen, nicht angezeigt): ' >&2
    IFS= read -r -s -u "$fd" first || die "Abbruch."
    printf '\nWiederholen: ' >&2
    IFS= read -r -s -u "$fd" second || die "Abbruch."
    printf '\n' >&2
    if [ "${#first}" -lt 12 ]; then
      say "    Zu kurz."
    elif [ "$first" != "$second" ]; then
      say "    Die Eingaben stimmen nicht überein."
    else
      REPLY="$first"
      exec {fd}<&-
      return 0
    fi
  done
}

if [ "$PLAINTEXT" = 1 ]; then
  target="$base"
  say "WARNUNG: --plaintext - die Datei enthält alle Schlüssel UNVERSCHLÜSSELT. Sofort an einen sicheren"
  say "         Ort verschieben und auf dem Server löschen (shred -u)."
  [ ! -e "$target" ] || die "$target existiert bereits."
  (set -o noclobber; printf '%s' "$CONTENT" > "$target")
  method="klartext"
elif command -v gpg > /dev/null 2>&1; then
  target="$base.gpg"
  [ ! -e "$target" ] && [ ! -L "$target" ] || die "$target existiert bereits."
  read_password
  password="$REPLY"
  gnupg_home="$(mktemp -d)"
  trap 'gpgconf --homedir "$gnupg_home" --kill gpg-agent > /dev/null 2>&1 || true; rm -rf "$gnupg_home"' EXIT
  # Passwort über einen eigenen Dateideskriptor (nie als Argument, nie auf der Platte)
  printf '%s' "$CONTENT" | GNUPGHOME="$gnupg_home" gpg --batch --quiet --no-tty --pinentry-mode loopback \
    --passphrase-fd 3 --symmetric --cipher-algo AES256 --s2k-mode 3 --s2k-digest-algo SHA512 \
    --s2k-count 65011712 --output "$target" 3< <(printf '%s\n' "$password") \
    || die "Verschlüsselung mit gpg fehlgeschlagen."
  unset password
  method="gpg-aes256"
elif command -v age > /dev/null 2>&1; then
  target="$base.age"
  [ ! -e "$target" ] || die "$target existiert bereits."
  say "age fragt jetzt nach dem Passwort (Passphrase-Modus) - mindestens 12 Zeichen verwenden."
  printf '%s' "$CONTENT" | age --passphrase --output "$target" || die "Verschlüsselung mit age fehlgeschlagen."
  method="age"
else
  die "weder gpg noch age vorhanden - eines installieren (apt install gnupg) oder bewusst --plaintext verwenden."
fi
chmod 600 "$target"

say ""
say "Notfallmappe geschrieben: $target"
say "  Verschlüsselung: $method, Rechte $(stat -c '%a' "$target")"
say "  Schlüssel aus .env: $env_count, Dateien: $file_count, Umgebung: $ENVIRONMENT, hocX ${version:-?}"
if [ "${#UNKNOWN_KEYS[@]}" -gt 0 ]; then
  say "  Hinweis: Schlüssel ausserhalb der Erwartungsliste (mitgesichert): ${UNKNOWN_KEYS[*]}"
fi
if [ "${#MISSING[@]}" -gt 0 ]; then
  say "  FEHLEND (${#MISSING[@]}):"
  for entry in "${MISSING[@]}"; do
    IFS=$'\t' read -r m_kind m_name m_reason <<< "$entry"
    say "    - $m_kind $m_name: $m_reason"
  done
  say "  Die Datei ist geschrieben, aber unvollständig (Abschnitt missing). Werte ergänzen und neu erstellen."
fi
say ""
say "Nächste Schritte:"
say "  1. Datei vom Server holen (z. B. scp) und offline ablegen (Passwortmanager/Tresor), Passwort getrennt."
say "  2. Auf dem Server löschen: shred -u '$target'"
say "  3. In der Admin-Konsole «Mappe erstellt und abgelegt» bestätigen."
[ "${#MISSING[@]}" -eq 0 ] || exit 3
exit 0
