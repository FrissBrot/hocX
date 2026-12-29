# shellcheck shell=bash
# Geführte Wiederherstellung auf einem neuen Server: ./scripts/deploy.sh <test|prod> --restore-from-backup
#
# Ablauf (eingebunden in scripts/deploy.sh, Details docs-site/docs/technik/backup/restore.md):
#   1. restore_guard          nur auf einem leeren Server (oder Fortsetzung eines abgebrochenen Laufs)
#   2. restore_prepare_env    .env aus der Notfallmappe übernehmen (Datei aus Admin-Konsole › Backups ›
#                             Notfallmappe, --recovery-kit; oder eine gesicherte .env; oder neu, dann die
#                             Schlüssel abfragen) - scripts/lib/recovery_kit.sh
#   3. restore_setup_backup   Backup-Ziel wählen (1.14: Hauptziel oder BACKUP_TARGET<n>, nur gefragt, wenn
#                             weitere Ziele eingerichtet sind; vorgeben mit RESTORE_BACKUP_TARGET=<n>),
#                             Zugang dazu: Werte, neuer SSH-Schlüssel, Host-Key prüfen
#   4. (deploy.sh)            Images ziehen und prüfen, Secret-Dateien schreiben
#   5. restore_run            Punkt wählen, restore-full ins lokale S3, Datenbank an ihren Platz
#   6. (deploy.sh)            Migrationen, Start, Smoke-Checks; danach restore_finish
#
# Ein abgebrochener Lauf lässt sich mit demselben Befehl fortsetzen: der gewählte Punkt steht in
# .releases/restore-in-progress, restore-full --resume übernimmt eine vollständig
# wiederhergestellte Datenbank und überträgt nur noch fehlende Objekte.
#
# Erwartet: DC (Compose-Aufruf als Array), PROJECT_DIR, PROJECT_NAME, ENV_FILE, ENVIRONMENT.
# Eingaben kommen von RESTORE_TTY (Standard /dev/tty), damit Tests sie vorgeben können.

RESTORE_TARGET_DB="hocx_restored"
RESTORE_EMPTY_DB="hocx_leer_vor_restore"
RESTORE_CONFIRM_WORD="WIEDERHERSTELLEN"

restore_marker_file() {
  printf '%s/.releases/restore-in-progress' "$PROJECT_DIR"
}

# Wiederherstellungsdauer (1.20, Register H-01): Beginn des ersten Laufs (auch über Fortsetzungen
# hinweg), am Ende als Notfallübung «new_server» gespeichert (Admin-Konsole › Backups).
restore_started_file() {
  printf '%s/.releases/restore-started-at' "$PROJECT_DIR"
}

restore_mark_start() {
  local file
  file="$(restore_started_file)"
  # Nur eine vorgemerkte Fortsetzung behält den Beginn; ein neuer Lauf (ohne Vormerkung) beginnt neu,
  # auch wenn ein abgebrochener Lauf die Datei liegen liess (Security-Review 1.20)
  if [ -s "$file" ] && [ -f "$(restore_marker_file)" ]; then
    return 0
  fi
  date -u +%Y-%m-%dT%H:%M:%S+00:00 > "$file"
}

# Dauer messen und festhalten; ein Fehler hier bricht nichts ab (nur Hinweis zum Nachtragen).
restore_record_duration() {
  local file started
  file="$(restore_started_file)"
  started="$(cat "$file" 2> /dev/null || true)"
  [[ "$started" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}\+00:00$ ]] || return 0
  if "${DC[@]}" run --rm --no-deps -T --entrypoint python backup-worker -m app.backup.cli record-drill \
      --scenario new_server --started "$started" --archive "${RESTORE_ARCHIVE:-}" --source deploy_restore >&2; then
    rm -f "$file"
  else
    restore_say "    Hinweis: Dauer nicht gespeichert - von Hand nachtragen: ... -m app.backup.cli record-drill --scenario new_server --started $started"
  fi
}

# Eingabe einmal öffnen und fortlaufend lesen (Terminal oder in Tests eine Datei mit Antworten).
restore_read() {
  local variable="$1" secret="${2:-false}" line=""
  if [ -z "${RESTORE_TTY_FD:-}" ]; then
    exec {RESTORE_TTY_FD}< "${RESTORE_TTY:-/dev/tty}" || return 1
  fi
  if [ "$secret" = true ]; then
    IFS= read -r -s -u "$RESTORE_TTY_FD" line || return 1
    printf '\n' >&2
  else
    IFS= read -r -u "$RESTORE_TTY_FD" line || return 1
  fi
  printf -v "$variable" '%s' "$line"
}

restore_say() {
  printf '%s\n' "$*" >&2
}

# restore_ask VAR "Frage" [Vorgabe] [secret]
restore_ask() {
  local variable="$1" label="$2" default_value="${3:-}" secret="${4:-false}" value=""
  while true; do
    if [ -n "$default_value" ]; then
      printf '  %s [%s]: ' "$label" "$default_value" >&2
    else
      printf '  %s: ' "$label" >&2
    fi
    restore_read value "$secret" || return 1
    value="${value:-$default_value}"
    if [ -z "$value" ]; then
      restore_say "    Der Wert darf nicht leer sein."
    elif [[ "$value" == *"'"* ]]; then
      restore_say "    Einfache Anführungszeichen sind nicht erlaubt."
    else
      printf -v "$variable" '%s' "$value"
      return 0
    fi
  done
}

restore_confirm() {
  local answer=""
  printf '  %s [ja/NEIN]: ' "$1" >&2
  restore_read answer || return 1
  case "$answer" in ja|Ja|JA|j|J|yes|y) return 0 ;; *) return 1 ;; esac
}

# KEY in der .env setzen (ersetzen oder anhängen) und in der Shell exportieren.
restore_set_env() {
  local key="$1" value="$2" temp_file
  temp_file="$(mktemp "${ENV_FILE}.tmp.XXXXXX")"
  grep -Ev "^[[:space:]]*(export[[:space:]]+)?${key}=" "$ENV_FILE" > "$temp_file" || true
  printf "%s='%s'\n" "$key" "$value" >> "$temp_file"
  chmod 600 "$temp_file"
  mv "$temp_file" "$ENV_FILE"
  printf -v "$key" '%s' "$value"
  # shellcheck disable=SC2163  # exportiert bewusst die Variable, deren Name in $key steht
  export "$key"
}

# Nur auf einem Server ohne hocX-Daten - ein laufender Server wird über das Admin-Portal
# wiederhergestellt («Vollständige Wiederherstellung», mit Rettungspunkt und Rücktausch).
restore_guard() {
  if [ -f "$(restore_marker_file)" ]; then
    restore_say "==> [$ENVIRONMENT] Abgebrochene Wiederherstellung wird fortgesetzt ($(restore_marker_file))."
    return 0
  fi
  local reason=""
  if [ -f "$PROJECT_DIR/.releases/current.env" ]; then
    reason="auf diesem Server läuft bereits ein hocX-Release (.releases/current.env)"
  else
    local volume
    for volume in postgres18_data postgres_data; do
      if docker volume inspect "${PROJECT_NAME}_${volume}" > /dev/null 2>&1; then
        reason="die Datenbank ${PROJECT_NAME}_${volume} existiert bereits"
        break
      fi
    done
  fi
  if [ -n "$reason" ]; then
    restore_say "Wiederherstellung abgebrochen: $reason."
    restore_say "Der geführte Restore ist nur für einen neuen, leeren Server gedacht. Eine laufende Installation"
    restore_say "stellst du im Admin-Portal wieder her: System › Backups › Wiederherstellung (mit Rettungspunkt)."
    return 1
  fi
}

# .env aus der Notfallmappe übernehmen. Ohne sie legt deploy.sh eine neue an (create_env_file);
# danach fragt restore_import_keys die Schlüssel ab, ohne die alte Daten nicht lesbar wären.
# Die Notfallmappe (--recovery-kit bzw. Pfad bei der Abfrage) bringt zusätzlich Backup-Schlüssel und
# Host-Key mit; ihre Prüfsumme und Schema-Version werden vor der Übernahme geprüft.
restore_prepare_env() {
  if [ -f "$ENV_FILE" ]; then
    [ -z "${RECOVERY_KIT_FILE:-}" ] || recovery_kit_reload "$RECOVERY_KIT_FILE" || return 1
    return 0
  fi
  restore_say "==> [$ENVIRONMENT] Wiederherstellung: Konfiguration"
  local source="${RECOVERY_KIT_FILE:-}"
  if [ -z "$source" ]; then
    restore_say "    Am besten die Notfallmappe (Admin-Konsole › Backups › Notfallmappe) oder die gesicherte .env:"
    restore_say "    sie enthalten die Schlüssel, mit denen Zwei-Faktor-Anmeldungen und gespeicherte Zugangsdaten"
    restore_say "    verschlüsselt sind."
    printf '  Pfad zur Notfallmappe oder gesicherten .env (leer = neu anlegen): ' >&2
    restore_read source || return 1
  fi
  if [ -z "$source" ]; then
    RESTORE_NEW_ENV=1
    return 0
  fi
  if [ ! -f "$source" ] || [ -L "$source" ]; then
    restore_say "    $source ist keine reguläre Datei."
    return 1
  fi
  if restore_is_recovery_kit "$source"; then
    recovery_kit_read "$source" || return 1
    recovery_kit_parse || return 1
    recovery_kit_apply || return 1
    unset RECOVERY_KIT_TEXT
    return 0
  fi
  install -m 600 "$source" "$ENV_FILE"
  restore_say "    .env übernommen (Dateirechte 600)."
}

# Notfallmappe (Klartext, gpg oder age) statt einer gesicherten .env?
restore_is_recovery_kit() {
  local head
  case "$1" in *.gpg | *.age | *notfallmappe*.yaml) return 0 ;; esac
  head="$(head -c 64 "$1" | tr -d '\0')"
  [[ "$head" == "# hocX Notfallmappe"* || "$head" == "age-encryption.org/"* ]]
}

# Nach create_env_file: die Schlüssel der alten Installation eintragen, soweit vorhanden.
restore_import_keys() {
  [ "${RESTORE_NEW_ENV:-0}" = 1 ] || return 0
  restore_say "    Neue .env: Schlüssel der alten Installation eintragen (leer = neu, Folgen in Klammern)."
  local key label value admin_value=""
  for key in ADMIN_AUTH_SECRET STORAGE_CREDENTIALS_KEY EXPORT_ENCRYPTION_KEY; do
    case "$key" in
      ADMIN_AUTH_SECRET) label="ADMIN_AUTH_SECRET (sonst müssen alle Zwei-Faktor-Apps neu eingerichtet werden)" ;;
      STORAGE_CREDENTIALS_KEY) label="STORAGE_CREDENTIALS_KEY (sonst sind gespeicherte S3-/ntfy-Zugangsdaten neu einzugeben)" ;;
      EXPORT_ENCRYPTION_KEY) label="EXPORT_ENCRYPTION_KEY (sonst lassen sich alte Exporte ohne Passwort nicht öffnen)" ;;
    esac
    value=""
    printf '  %s: ' "$label" >&2
    restore_read value true || return 1
    [ -z "$value" ] || restore_set_env "$key" "$value"
    [ "$key" != ADMIN_AUTH_SECRET ] || admin_value="$value"
  done
  # 1.9.1 (M5/F-03): eigener Datenschlüssel und Schlüssel der Kamera-Kürzel. Pflicht für Backups ab
  # 1.9.1 (Neuinstallationen ab 1.9.1 erzeugen sie zufällig). Leer nur für Backups bis 1.9.0: dann wie
  # damals aus dem eingetragenen ADMIN_AUTH_SECRET abgeleitet. Ein falscher Datenschlüssel fällt danach
  # in deploy.sh auf (rekey-data --check: kein Wert lesbar -> Abbruch vor dem Start der Dienste).
  for key in DATA_ENCRYPTION_KEY CAMERA_SERIAL_KEY; do
    case "$key" in
      DATA_ENCRYPTION_KEY) label="DATA_ENCRYPTION_KEY (Pflicht bei Backups ab 1.9.1; leer nur bei Backups bis 1.9.0)" ;;
      CAMERA_SERIAL_KEY) label="CAMERA_SERIAL_KEY (Pflicht bei Backups ab 1.9.1; leer nur bei Backups bis 1.9.0)" ;;
    esac
    while true; do
      value=""
      printf '  %s: ' "$label" >&2
      restore_read value true || return 1
      case "$key" in
        DATA_ENCRYPTION_KEY) [ -z "$value" ] || [[ "$value" =~ ^[A-Za-z0-9_-]{43}=$ ]] && break ;;
        CAMERA_SERIAL_KEY) [ -z "$value" ] || [[ "$value" =~ ^[0-9a-fA-F]{64}$ ]] && break ;;
      esac
      restore_say "    Ungültiges Format (DATA_ENCRYPTION_KEY: 44 Zeichen urlsafe-Base64, CAMERA_SERIAL_KEY: 64 Hex)."
    done
    if [ -z "$value" ] && [ -n "$admin_value" ]; then
      if [ "$key" = DATA_ENCRYPTION_KEY ]; then
        value="$(printf '%s' "$admin_value" | openssl dgst -sha256 -binary | openssl base64 -A | tr '+/' '-_')"
      else
        value="$(printf '%s' "$admin_value" | openssl dgst -sha256 -mac HMAC -macopt key:hocx-camera-serial-v1 -r | cut -d' ' -f1)"
      fi
    fi
    [ -z "$value" ] || restore_set_env "$key" "$value"
  done
}

# Zugang zum Borg-Repository: Werte aus der .env (fehlende werden abgefragt), ein neuer SSH-Schlüssel
# für diesen Server und der Host-Key der Storage Box - nie ungeprüft übernommen.
# Variablenname eines Backup-Werts für das gewählte Ziel (Ziel 1: bisherige Namen, sonst BACKUP_TARGET<n>_*)
restore_backup_var() {
  restore_target_var "${RESTORE_BACKUP_TARGET:-1}" "$1"
}

restore_backup_value() {
  restore_target_value "${RESTORE_BACKUP_TARGET:-1}" "$1"
}

# Dasselbe für ein beliebiges Ziel (1 = Hauptziel): restore_target_var <n> <KEY>
restore_target_var() {
  local target="$1" key="$2"
  if [ "$target" = 1 ]; then
    case "$key" in
      HOST) printf BACKUP_STORAGEBOX_HOST ;;
      USER) printf BACKUP_STORAGEBOX_USER ;;
      PORT) printf BACKUP_STORAGEBOX_PORT ;;
      ENABLED) printf BACKUP_ENABLED ;;
      *) printf 'BACKUP_%s' "$key" ;;
    esac
  else
    printf 'BACKUP_TARGET%s_%s' "$target" "$key"
  fi
}

restore_target_value() {
  local name
  name="$(restore_target_var "$1" "$2")"
  printf '%s' "${!name:-}"
}

# authorized_keys-Zeile für einen Backup-Schlüssel ausgeben (nur anhängen, nur dieses Repository)
restore_repository_path_valid() {
  [[ "$1" =~ ^[A-Za-z0-9._/-]{1,200}$ ]] && [[ "$1" != *..* ]]
}

restore_print_authorized_key() {
  local key_path="$1" repo_path="${2:-hocx-borg}"
  repo_path="${repo_path#./}"
  # Der Pfad stammt aus der Notfallmappe bzw. .env und landet in einer authorized_keys-Zeile:
  # nur einfache Pfadzeichen, kein «..» (sonst könnte eine präparierte Mappe die Einschränkung
  # command=/restrict aushebeln - Security-Review Querreview 1.14)
  if ! restore_repository_path_valid "$repo_path"; then
    echo "REPOSITORY_PATH des Ziels ist ungültig (erlaubt: A-Z a-z 0-9 . _ / -, kein «..») - authorized_keys-Zeile nicht ausgegeben." >&2
    return 1
  fi
  printf 'command="borg-1.4 serve --append-only --restrict-to-repository /home/%s",restrict %s\n' "$repo_path" "$(cat "${key_path}.pub")" >&2
}

# Restore auf neuem Server mit mehreren Zielen (Querreview 1.14, Fund 4): deploy.sh schreibt die
# Secret-Dateien ALLER Ziele und bricht ab, wenn ein eingetragener Schlüssel/Host-Key fehlt. Für jedes
# nicht gewählte, eingerichtete Ziel deshalb hier vorbereiten - ohne auf das Eintragen zu warten:
#   - SSH-Schlüssel: aus der Notfallmappe (Rückfrage wie beim gewählten Ziel), sonst neu erzeugt; die
#     authorized_keys-Zeile wird ausgegeben, Sicherungen an diesem Ziel scheitern sichtbar, bis sie
#     eingetragen ist (Adminportal › Backups, Systemstatus).
#   - Host-Key: aus der Mappe (recovery_kit_apply) bzw. vorhanden; fehlt er, wird der Pfad geleert und
#     ein weiteres Ziel ausgeschaltet (nie ein ungeprüfter Host-Key) - danach neu pinnen (RUNBOOK 46).
restore_prepare_other_targets() {
  local chosen="$1" t key_path known_hosts enabled
  for t in 1 2 3; do
    [ "$t" != "$chosen" ] || continue
    if [ "$t" != 1 ]; then
      enabled="$(restore_target_value "$t" ENABLED)"
      case "$enabled" in true | True | TRUE | 1 | yes | on) ;; *) continue ;; esac
    fi
    key_path="$(restore_target_value "$t" SSH_KEY_PATH)"
    if [ -n "$key_path" ] && [ ! -f "$key_path" ]; then
      if ! recovery_kit_offer_ssh_key "$key_path" "$t"; then
        mkdir -p "$(dirname "$key_path")"
        chmod 700 "$(dirname "$key_path")"
        ssh-keygen -q -t ed25519 -N "" -C "hocx-backup$([ "$t" = 1 ] || printf -- '-target%s' "$t") $(hostname)" -f "$key_path" || return 1
        chmod 600 "$key_path"
        restore_say ""
        restore_say "    Backup-Ziel $t: neuer Schlüssel für diesen Server. Nach dem Restore am Ziel in .ssh/authorized_keys"
        restore_say "    als eigene Zeile eintragen (den Schlüssel des alten Servers entfernen). Bis dahin scheitern die"
        restore_say "    Sicherungen an Ziel $t (sichtbar im Adminportal › Backups):"
        restore_say ""
        restore_print_authorized_key "$key_path" "$(restore_target_value "$t" REPOSITORY_PATH)" || return 1
        restore_say ""
      fi
    fi
    known_hosts="$(restore_target_value "$t" KNOWN_HOSTS_PATH)"
    if [ -n "$known_hosts" ] && [ ! -f "$known_hosts" ]; then
      # Leerer Pfad = leere Secret-Datei; ein gesetzter Fingerabdruck (SSH_HOST_FINGERPRINT) pinnt weiter
      restore_set_env "$(restore_target_var "$t" KNOWN_HOSTS_PATH)" ""
      if [ -n "$(restore_target_value "$t" SSH_HOST_FINGERPRINT)" ]; then
        :
      elif [ "$t" = 1 ]; then
        restore_say "    Backup-Ziel 1: gepinnter Host-Key fehlt (nicht in der Mappe) - Sicherungen dorthin scheitern, bis er"
        restore_say "    neu gepinnt ist (BACKUP_KNOWN_HOSTS_PATH, RUNBOOK Abschnitt 15). Ein Host-Key wird nie ungeprüft übernommen."
      else
        restore_set_env "$(restore_target_var "$t" ENABLED)" false
        restore_say "    Backup-Ziel $t: gepinnter Host-Key fehlt (nicht in der Mappe) - Ziel $t bleibt ausgeschaltet."
        restore_say "    Nach dem Restore Host-Key prüfen, BACKUP_TARGET${t}_KNOWN_HOSTS_PATH setzen und das Ziel wieder einschalten (RUNBOOK 46)."
      fi
    fi
  done
}

# Aus welchem Ziel? Nur gefragt, wenn weitere Ziele eingerichtet sind (sonst Ziel 1 wie bis 1.13).
restore_choose_target() {
  local marker n choice options=""
  marker="$(restore_marker_file)"
  if [ -z "${RESTORE_BACKUP_TARGET:-}" ] && [ -f "$marker" ]; then
    RESTORE_BACKUP_TARGET="$(sed -n 's/^TARGET=//p' "$marker")"
  fi
  if [ -z "${RESTORE_BACKUP_TARGET:-}" ]; then
    for n in 2 3; do
      local enabled="BACKUP_TARGET${n}_ENABLED" name="BACKUP_TARGET${n}_NAME"
      case "${!enabled:-}" in true | True | TRUE | 1 | yes | on) options+=" $n=${!name:-Ziel $n}" ;; esac
    done
    if [ -n "$options" ]; then
      restore_say "    Eingerichtete Backup-Ziele: 1=Hauptziel (${BACKUP_STORAGEBOX_HOST:-?})${options}"
      restore_say "    Wähle ein Ziel, das du erreichst und dem du vertraust (z. B. das zweite Konto, wenn das erste übernommen wurde)."
      restore_ask choice "Aus welchem Ziel wiederherstellen?" 1
      RESTORE_BACKUP_TARGET="$choice"
    else
      RESTORE_BACKUP_TARGET=1
    fi
  fi
  case "$RESTORE_BACKUP_TARGET" in 1 | 2 | 3) ;; *) restore_say "    Ungültiges Ziel: $RESTORE_BACKUP_TARGET"; return 1 ;; esac
  export RESTORE_BACKUP_TARGET
}

restore_setup_backup() {
  restore_choose_target || return 1
  local target="$RESTORE_BACKUP_TARGET"
  if [ "$target" = 1 ]; then
    restore_say "==> [$ENVIRONMENT] Wiederherstellung: Zugang zur Storage Box"
  else
    restore_say "==> [$ENVIRONMENT] Wiederherstellung: Zugang zu Backup-Ziel $target"
  fi
  local value
  if [ -z "$(restore_backup_value HOST)" ]; then restore_ask value "Storage-Box-Host (z. B. u123456-sub3.your-storagebox.de)"; restore_set_env "$(restore_backup_var HOST)" "$value"; fi
  if [ -z "$(restore_backup_value USER)" ]; then restore_ask value "Storage-Box-Benutzer (z. B. u123456-sub3)"; restore_set_env "$(restore_backup_var USER)" "$value"; fi
  if [ -z "$(restore_backup_value PASSPHRASE)" ]; then restore_ask value "Borg-Passphrase (Notfallmappe)" "" true; restore_set_env "$(restore_backup_var PASSPHRASE)" "$value"; fi
  if [ -z "$(restore_backup_value REPOSITORY_ID)" ]; then
    restore_ask value "Repository-ID (64 Hex-Zeichen, Notfallmappe/Admin-Portal)"
    if [[ ! "$value" =~ ^[0-9a-fA-F]{64}$ ]]; then
      restore_say "    Die Repository-ID muss aus 64 Hex-Zeichen bestehen."
      return 1
    fi
    restore_set_env "$(restore_backup_var REPOSITORY_ID)" "$value"
  fi
  # Nach dem Restore sichert der Server weiter in dasselbe Repository.
  [ "${BACKUP_ENABLED:-false}" = true ] || restore_set_env BACKUP_ENABLED true
  [ "$target" = 1 ] || [ "$(restore_backup_value ENABLED)" = true ] || restore_set_env "$(restore_backup_var ENABLED)" true

  local default_key="$HOME/.hocx-backup/id_backup" default_known="$HOME/.hocx-backup/known_hosts"
  if [ "$target" != 1 ]; then
    default_key="$HOME/.hocx-backup/target$target/id_backup"
    default_known="$HOME/.hocx-backup/target$target/known_hosts"
  fi
  local key_path repo_path
  key_path="$(restore_backup_value SSH_KEY_PATH)"
  key_path="${key_path:-$default_key}"
  repo_path="$(restore_backup_value REPOSITORY_PATH)"
  repo_path="${repo_path:-hocx-borg}"
  repo_path="${repo_path#./}"
  if [ ! -f "$key_path" ] && ! recovery_kit_offer_ssh_key "$key_path" "$target"; then
    mkdir -p "$(dirname "$key_path")"
    chmod 700 "$(dirname "$key_path")"
    ssh-keygen -q -t ed25519 -N "" -C "hocx-backup $(hostname)" -f "$key_path" || return 1
    chmod 600 "$key_path"
    restore_say ""
    restore_say "    Neuer Backup-Schlüssel für diesen Server. Am Ziel (Hetzner Robot oder mit dem"
    restore_say "    Wartungsschlüssel) in .ssh/authorized_keys als eigene Zeile eintragen - nur anhängen und"
    restore_say "    nur dieses Repository, wie der Schlüssel des alten Servers:"
    restore_say ""
    restore_print_authorized_key "$key_path" "$repo_path" || return 1
    restore_say ""
    restore_say "    Den Schlüssel des alten Servers danach entfernen."
    restore_confirm "Ist der Schlüssel eingetragen?" || { restore_say "    Abgebrochen. Später mit demselben Befehl fortsetzen."; return 1; }
  fi
  restore_set_env "$(restore_backup_var SSH_KEY_PATH)" "$key_path"

  local known_hosts
  known_hosts="$(restore_backup_value KNOWN_HOSTS_PATH)"
  known_hosts="${known_hosts:-$default_known}"
  if [ ! -f "$known_hosts" ]; then
    local port host scanned
    port="$(restore_backup_value PORT)"
    port="${port:-23}"
    host="$(restore_backup_value HOST)"
    [[ "$host" =~ ^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$ ]] || { restore_say "    Ungültiger Host: $host"; return 1; }
    scanned="$(mktemp)"
    if ! ssh-keyscan -p "$port" -t ed25519 "$host" > "$scanned" 2> /dev/null || [ ! -s "$scanned" ]; then
      rm -f "$scanned"
      restore_say "    Host-Key von $host:$port nicht lesbar - Host und Netzwerk prüfen."
      return 1
    fi
    restore_say "    Host-Key des Ziels:"
    ssh-keygen -lf "$scanned" >&2
    restore_say "    Mit dem Fingerabdruck aus der Notfallmappe bzw. der Hetzner-Dokumentation vergleichen."
    if ! restore_confirm "Stimmt der Fingerabdruck genau überein?"; then
      rm -f "$scanned"
      restore_say "    Abgebrochen: ein unbekannter Host-Key wird nie übernommen (möglicher Angriff oder falsches Ziel)."
      return 1
    fi
    mkdir -p "$(dirname "$known_hosts")"
    install -m 600 "$scanned" "$known_hosts"
    rm -f "$scanned"
  fi
  # Muss zum in der Notfallmappe festgehaltenen Fingerabdruck dieses Ziels passen (jedes Ziel)
  recovery_kit_check_host_key "$known_hosts" "$target" || { restore_say "    Abgebrochen: Host-Key passt nicht zur Notfallmappe."; return 1; }
  restore_set_env "$(restore_backup_var KNOWN_HOSTS_PATH)" "$known_hosts"
  restore_prepare_other_targets "$target"
}

# Recovery-CLI im backup-worker-Image, ohne laufendes Backend. Die Passwörter der Laufzeitrollen
# (restore-full legt fehlende an) und die Zugangsdaten des lokalen S3 gehen als Umgebung hinein,
# nie als Argument.
restore_cli() {
  # Ziel 1 ohne Zusatz (wie bis 1.13), weitere Ziele mit --target <n>
  local target_args=()
  [ "${RESTORE_BACKUP_TARGET:-1}" = 1 ] || target_args=(--target "$RESTORE_BACKUP_TARGET")
  "${DC[@]}" run --rm --no-deps -T \
    -e APP_DB_PASSWORD -e ABGABEBOX_DB_PASSWORD -e PHOTO_WORKER_DB_PASSWORD -e GEO_DB_PASSWORD -e CONNECTOR_DB_PASSWORD -e PLATFORM_ADMIN_DB_PASSWORD \
    -e LOCAL_S3_ACCESS_KEY -e LOCAL_S3_SECRET_KEY -e LOCAL_S3_ABGABEBOX_ACCESS_KEY -e LOCAL_S3_ABGABEBOX_SECRET_KEY \
    -e LOCAL_S3_PHOTO_WORKER_ACCESS_KEY -e LOCAL_S3_PHOTO_WORKER_SECRET_KEY \
    --entrypoint python backup-worker -m app.backup.cli ${target_args[@]+"${target_args[@]}"} "$@"
}

restore_psql() {
  "${DC[@]}" exec -T db psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -At -c "$1"
}

restore_database_exists() {
  [ "$(restore_psql "SELECT 1 FROM pg_database WHERE datname = '$1'")" = 1 ]
}

# Liste der Punkte (neueste zuerst, ohne ungültige) als "archiv<TAB>zeit<TAB>version<TAB>objekte".
restore_list_points() {
  restore_cli list --details --tsv | awk -F '\t' 'NF >= 5 && $5 != "True" { print $1 "\t" $2 "\t" $3 "\t" $4 }' | sort -t $'\t' -k2,2r
}

restore_choose_point() {
  local points count index=1 line choice
  points="$(restore_list_points)" || return 1
  count="$(printf '%s\n' "$points" | grep -c . || true)"
  if [ "$count" -eq 0 ]; then
    restore_say "    Im Repository gibt es keinen gültigen Wiederherstellungspunkt."
    return 1
  fi
  restore_say "    Wiederherstellungspunkte (neueste zuerst):"
  while IFS=$'\t' read -r archive snapshot version objects; do
    [ "$index" -le 15 ] || break
    restore_say "    $(printf '%2d' "$index")) ${snapshot%%.*}  hocX ${version:-?}  ${objects:-?} Objekte  ($archive)"
    index=$((index + 1))
  done <<< "$points"
  restore_ask choice "Welcher Punkt?" 1
  if [[ ! "$choice" =~ ^[0-9]+$ ]] || [ "$choice" -lt 1 ] || [ "$choice" -gt "$count" ]; then
    restore_say "    Ungültige Auswahl."
    return 1
  fi
  line="$(printf '%s\n' "$points" | sed -n "${choice}p")"
  RESTORE_ARCHIVE="${line%%$'\t'*}"
  RESTORE_ARCHIVE_VERSION="$(printf '%s' "$line" | cut -f3)"
}

restore_run() {
  local marker
  marker="$(restore_marker_file)"
  RESTORE_ARCHIVE=""
  if [ -f "$marker" ]; then
    RESTORE_ARCHIVE="$(sed -n 's/^ARCHIVE=//p' "$marker")"
  fi

  restore_say "==> [$ENVIRONMENT] Wiederherstellung: Datenbank und lokales S3 starten"
  "${DC[@]}" up -d --pull never db || return 1
  local attempt
  for attempt in $(seq 1 60); do
    "${DC[@]}" exec -T db pg_isready -U "$POSTGRES_USER" > /dev/null 2>&1 && break
    [ "$attempt" -lt 60 ] || { restore_say "    Datenbank startet nicht."; return 1; }
    sleep 2
  done
  if service_exists local-s3; then
    "${DC[@]}" up -d --pull never local-s3 || return 1
    "${DC[@]}" run --rm --no-deps --pull never storage-init > /dev/null || { restore_say "    Lokales S3 liess sich nicht einrichten."; return 1; }
  fi

  restore_say "==> [$ENVIRONMENT] Wiederherstellung: Repository prüfen"
  restore_cli info || { restore_say "    Repository nicht erreichbar oder Repository-ID passt nicht (siehe oben)."; return 1; }

  if [ -z "$RESTORE_ARCHIVE" ]; then
    restore_choose_point || return 1
  fi
  local state upgrade=()
  state="$(restore_cli show "$RESTORE_ARCHIVE" --schema-state | tail -n 1)" || return 1
  case "$state" in
    same) ;;
    upgrade)
      restore_say "    Der Punkt stammt von einer älteren hocX-Version (${RESTORE_ARCHIVE_VERSION:-?}); nach dem Restore wird die"
      restore_say "    Datenbank kontrolliert auf $HOCX_VERSION migriert."
      restore_confirm "So fortfahren?" || return 1
      upgrade=(--allow-schema-upgrade)
      ;;
    *)
      printf 'ARCHIVE=%s\nTARGET=%s\n' "$RESTORE_ARCHIVE" "${RESTORE_BACKUP_TARGET:-1}" > "$marker"
      restore_say "    Der Punkt ist neuer als $HOCX_VERSION (Schema: $state). In $ENV_FILE HOCX_VERSION auf die Version"
      restore_say "    des Backups setzen (${RESTORE_ARCHIVE_VERSION:+v$RESTORE_ARCHIVE_VERSION}) und denselben Befehl erneut starten - der Punkt ist vorgemerkt."
      return 1
      ;;
  esac
  printf 'ARCHIVE=%s\nTARGET=%s\n' "$RESTORE_ARCHIVE" "${RESTORE_BACKUP_TARGET:-1}" > "$marker"

  local resume=()
  if restore_database_exists "$RESTORE_TARGET_DB"; then
    restore_say "    Fortsetzung: $RESTORE_TARGET_DB ist schon da (restore-full übernimmt sie nur, wenn sie vollständig ist)."
    resume=(--resume)
  else
    restore_say ""
    restore_say "    Punkt $RESTORE_ARCHIVE wird in eine neue Datenbank und das lokale S3 dieses Servers"
    restore_say "    wiederhergestellt. Danach startet hocX in Wartung, bis du sie im Admin-Portal freigibst."
    local word=""
    printf '  Zum Bestätigen %s eingeben: ' "$RESTORE_CONFIRM_WORD" >&2
    restore_read word || return 1
    [ "$word" = "$RESTORE_CONFIRM_WORD" ] || { restore_say "    Abgebrochen."; return 1; }
  fi

  # Löschjournal (Datenschutz): restore-full wendet Löschungen nach dem Sicherungspunkt erneut an -
  # aus der Journal-Kopie im Repository. Fehlt sie (Sicherungen vor hocX 1.7), geht es nur mit
  # ausdrücklicher Zustimmung und Begründung weiter; beides landet im Audit-Log.
  local journal_rc=0 erasure=() erasure_reason=""
  restore_say "    Löschjournal im Repository:"
  restore_cli erasure-journal show >&2 || journal_rc=$?
  if [ "$journal_rc" -eq 3 ]; then
    restore_say "    Achtung: Im Repository gibt es kein Löschjournal. Was nach dem gewählten Punkt gelöscht wurde"
    restore_say "    (Personen, Dateien, Protokolle, Mandanten), kommt mit diesem Restore zurück."
    restore_confirm "Ohne Löschjournal fortfahren?" || return 1
    restore_ask erasure_reason "Begründung (mindestens 10 Zeichen, steht im Audit-Log)" || return 1
    erasure=(--skip-erasure-replay --skip-erasure-reason "$erasure_reason")
  elif [ "$journal_rc" -ne 0 ]; then
    restore_say "    Das Löschjournal im Repository ist nicht lesbar (siehe oben). Der geführte Restore bricht hier ab:"
    restore_say "    ein älteres Journal-Archiv oder ein Journal, das älter ist als der Punkt, braucht eine bewusste"
    restore_say "    Entscheidung mit Begründung - von Hand mit restore-full (docs: technik/backup/loeschjournal.md)."
    return 1
  fi

  restore_say "==> [$ENVIRONMENT] Wiederherstellung: Daten aus dem Backup holen (kann dauern)"
  local rc=0
  restore_cli restore-full --archive "$RESTORE_ARCHIVE" --target-db "$RESTORE_TARGET_DB" --local-s3 --yes ${upgrade[@]+"${upgrade[@]}"} ${resume[@]+"${resume[@]}"} ${erasure[@]+"${erasure[@]}"} || rc=$?
  if [ "$rc" -eq 2 ]; then
    restore_say "    Achtung: Der Bericht oben meldet Abweichungen (fehlende Objekte in der Referenzprüfung, Löschungen,"
    restore_say "    die nicht erneut angewendet werden konnten, oder zurückgehaltene Mandanten-Löschungen - diese vor der"
    restore_say "    Freigabe der Wartung von Hand prüfen; Mandanten: erasure-journal apply … --allow-tenant-erasure)."
    restore_confirm "Trotzdem übernehmen?" || return 1
  elif [ "$rc" -ne 0 ]; then
    restore_say "    Wiederherstellung fehlgeschlagen (siehe oben). Mit demselben Befehl fortsetzen."
    return 1
  fi

  restore_say "==> [$ENVIRONMENT] Wiederherstellung: Datenbank an ihren Platz"
  restore_cli swap-database --live "$POSTGRES_DB" --restored "$RESTORE_TARGET_DB" --keep-as "$RESTORE_EMPTY_DB" --yes || return 1
  # Die beim ersten Start angelegte, leere Datenbank wird nicht gebraucht.
  if restore_database_exists "$RESTORE_EMPTY_DB"; then
    "${DC[@]}" exec -T db psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$RESTORE_EMPTY_DB" -At \
      -c "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'" 2> /dev/null | grep -qx 0 \
      && restore_psql "DROP DATABASE \"$RESTORE_EMPTY_DB\"" > /dev/null
  fi
}

restore_finish() {
  rm -f "$(restore_marker_file)"
  restore_record_duration
  cat >&2 <<EOF

==> [$ENVIRONMENT] Wiederherstellung abgeschlossen. Jetzt:
    1. DNS der Domains auf diesen Server zeigen lassen (Zertifikate holt Traefik selbst).
    2. Im Admin-Portal anmelden (Konten und Zwei-Faktor wie vorher), Stichproben in den Organisationen.
    3. System › Wartung: die Wartung «Wiederherstellung per Recovery-CLI» freigeben.
    4. System › Backups: «Backup jetzt starten» - der Server sichert ab jetzt weiter in dasselbe Repository.
    5. Den SSH-Schlüssel des alten Servers aus authorized_keys der Storage Box entfernen.
    6. ./scripts/verify_release.sh $ENVIRONMENT
EOF
}
