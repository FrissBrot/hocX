# shellcheck shell=bash
# Notfallmappe einlesen (deploy.sh <env> --restore-from-backup --recovery-kit DATEI).
#
# Die Mappe erzeugt das Skript aus Admin-Konsole › Backups › Notfallmappe
# (Vorlage backend/app/services/recovery_kit/notfallmappe.sh): eine YAML-Datei in einer festen,
# eingeschränkten Form (jeder Wert eine Zeile, in doppelten Anführungszeichen), wahlweise mit gpg
# (symmetrisch, AES256) oder age verschlüsselt. Gelesen wird sie hier ohne Python/yq: Prüfsumme und
# Schema-Version prüfen, dann die Werte übernehmen. Der entschlüsselte Inhalt bleibt im Speicher (nie
# auf der Platte), Werte gehen nie auf stdout/stderr oder in Argumente externer Programme.
#
# Ergebnis (global): RK_META, RK_ENV (+ Reihenfolge RK_ENV_ORDER), RK_FILES (Inhalt je Secret-Datei mit
# eigenem Inhalt), RK_EXTRA (weitere Dateien), RK_BACKUP, RK_MISSING (Anzahl fehlender Pflichtwerte).
# Eingaben (Passwort) über restore_read aus restore_from_backup.sh (RESTORE_TTY).

RECOVERY_KIT_SCHEMA_VERSION=1

# Wert in doppelten Anführungszeichen (Escapes \\ \" \n \r \t \xNN) -> REPLY. Rückgabe 1 bei ungültiger Form.
recovery_kit_unquote() {
  local raw="$1" out="" char next i=1 hex
  [[ "$raw" == \"*\" && ${#raw} -ge 2 ]] || return 1
  while [ "$i" -lt $((${#raw} - 1)) ]; do
    char="${raw:i:1}"
    if [ "$char" = "\\" ]; then
      next="${raw:i+1:1}"
      case "$next" in
        n) out+=$'\n' ;;
        r) out+=$'\r' ;;
        t) out+=$'\t' ;;
        '"') out+='"' ;;
        "\\") out+="\\" ;;
        x)
          hex="${raw:i+2:2}"
          [[ "$hex" =~ ^[0-9A-Fa-f]{2}$ ]] || return 1
          printf -v char '%b' "\\x$hex"
          out+="$char"
          i=$((i + 2))
          ;;
        *) return 1 ;;
      esac
      i=$((i + 2))
      continue
    fi
    [ "$char" != '"' ] || return 1
    out+="$char"
    i=$((i + 1))
  done
  REPLY="$out"
}

# Datei lesen und bei Bedarf entschlüsseln -> RECOVERY_KIT_TEXT.
recovery_kit_read() {
  local file="$1" head="" gnupg_home password="" status=0
  if [ ! -f "$file" ] || [ -L "$file" ] || [ ! -r "$file" ]; then
    restore_say "    Notfallmappe $file ist keine lesbare, reguläre Datei."
    return 1
  fi
  head="$(head -c 64 "$file" | tr -d '\0')"
  if [[ "$head" == "# hocX Notfallmappe"* ]]; then
    restore_say "    Notfallmappe ist unverschlüsselt (nach dem Restore sicher löschen: shred -u)."
    RECOVERY_KIT_TEXT="$(cat -- "$file")"
    return 0
  fi
  if [[ "$head" == "age-encryption.org/"* ]]; then
    command -v age > /dev/null 2>&1 || { restore_say "    Die Mappe ist mit age verschlüsselt, age fehlt (apt install age)."; return 1; }
    restore_say "    age fragt nach dem Passwort der Notfallmappe."
    RECOVERY_KIT_TEXT="$(age --decrypt "$file")" || { restore_say "    Entschlüsseln fehlgeschlagen."; return 1; }
    return 0
  fi
  command -v gpg > /dev/null 2>&1 || { restore_say "    gpg fehlt (apt install gnupg)."; return 1; }
  # Nur symmetrisch verschlüsselte Mappen (erstes Paket SKESK, Tag 3): gpg --store liefert sonst den
  # Inhalt mit jedem Passwort aus und täuscht eine Verschlüsselung vor.
  case "$(od -An -tx1 -N1 "$file" | tr -d ' \n')" in
    8c | 8d | 8e | 8f | c3) ;;
    *) restore_say "    Die Datei ist keine passwortverschlüsselte Notfallmappe (gpg --symmetric)."; return 1 ;;
  esac
  printf '  Passwort der Notfallmappe: ' >&2
  restore_read password true || return 1
  gnupg_home="$(mktemp -d)"
  chmod 700 "$gnupg_home"
  # Passwort über einen eigenen Dateideskriptor, nie als Argument
  RECOVERY_KIT_TEXT="$(GNUPGHOME="$gnupg_home" gpg --batch --quiet --no-tty --pinentry-mode loopback \
    --passphrase-fd 3 --decrypt "$file" 3< <(printf '%s\n' "$password") 2> /dev/null)" || status=$?
  password=""
  GNUPGHOME="$gnupg_home" gpgconf --kill gpg-agent > /dev/null 2>&1 || true
  rm -rf "$gnupg_home"
  if [ "$status" -ne 0 ]; then
    RECOVERY_KIT_TEXT=""
    restore_say "    Entschlüsseln fehlgeschlagen (falsches Passwort oder keine Notfallmappe)."
    return 1
  fi
}

# Prüfsumme (SHA-256 über alle Zeilen vor «checksum:») und Schema prüfen, dann zerlegen.
recovery_kit_parse() {
  local text="$RECOVERY_KIT_TEXT" body expected actual line section="" item="" key raw schema=""
  declare -gA RK_META=() RK_ENV=() RK_FILES=() RK_EXTRA=() RK_BACKUP=()
  declare -ga RK_ENV_ORDER=()
  RK_MISSING=0
  if [[ "$text" != "# hocX Notfallmappe"* ]]; then
    restore_say "    Die Datei ist keine hocX-Notfallmappe."
    return 1
  fi
  body="$(printf '%s\n' "$text" | awk '/^checksum:$/ { exit } { print }'; printf x)"
  body="${body%x}"
  expected="$(printf '%s\n' "$text" | awk '/^checksum:$/ { c = 1; next } c && /^  value: "/ { gsub(/^  value: "|"$/, ""); print; exit }')"
  actual="$(printf '%s' "$body" | sha256sum | cut -d' ' -f1)"
  if [ -z "$expected" ] || [ "$expected" != "$actual" ]; then
    restore_say "    Prüfsumme der Notfallmappe stimmt nicht - Datei beschädigt oder verändert. Abbruch."
    return 1
  fi
  while IFS= read -r line; do
    case "$line" in
      "#"* | "") continue ;;
      [a-z]*:*)
        section="${line%%:*}"
        item=""
        if [ "$line" = "missing: []" ]; then section=missing_empty; fi
        continue
        ;;
      "  #"* | "    #"*) continue ;;
    esac
    case "$section" in
      meta)
        if [[ "$line" =~ ^\ \ schema_version:\ ([0-9]+)$ ]]; then
          schema="${BASH_REMATCH[1]}"
        elif [[ "$line" =~ ^\ \ ([a-z_]+):\ (\".*\")$ ]]; then
          key="${BASH_REMATCH[1]}"
          recovery_kit_unquote "${BASH_REMATCH[2]}" || { restore_say "    Ungültiger Wert in meta.$key."; return 1; }
          RK_META[$key]="$REPLY"
        fi
        ;;
      env)
        if [[ "$line" =~ ^\ \ ([A-Za-z_][A-Za-z0-9_]*):\ (\".*\")$ ]]; then
          key="${BASH_REMATCH[1]}"
          recovery_kit_unquote "${BASH_REMATCH[2]}" || { restore_say "    Ungültiger Wert für $key."; return 1; }
          [ -n "${RK_ENV[$key]+x}" ] || RK_ENV_ORDER+=("$key")
          RK_ENV[$key]="$REPLY"
        else
          restore_say "    Unerwartete Zeile im Abschnitt env."
          return 1
        fi
        ;;
      secret_files | extra_files)
        if [[ "$line" =~ ^\ \ ([A-Za-z0-9_.-]+):$ ]]; then
          item="${BASH_REMATCH[1]}"
        elif [[ -n "$item" && "$line" =~ ^\ \ \ \ content:\ (\".*\")$ ]]; then
          raw="${BASH_REMATCH[1]}"
          recovery_kit_unquote "$raw" || { restore_say "    Ungültiger Inhalt für $item."; return 1; }
          if [ "$section" = secret_files ]; then RK_FILES[$item]="$REPLY"; else RK_EXTRA[$item]="$REPLY"; fi
        fi
        ;;
      backup)
        # target<n>_… (weitere Backup-Ziele, 1.14) enthalten Ziffern
        if [[ "$line" =~ ^\ \ ([a-z0-9_]+):\ (\".*\")$ ]]; then
          key="${BASH_REMATCH[1]}"
          recovery_kit_unquote "${BASH_REMATCH[2]}" || { restore_say "    Ungültiger Wert in backup.$key."; return 1; }
          RK_BACKUP[$key]="$REPLY"
        fi
        ;;
      missing)
        [[ "$line" != "  - kind: "* ]] || RK_MISSING=$((RK_MISSING + 1))
        ;;
    esac
  # Prozess-Substitution (Pipe) statt Here-String: der legt grosse Inhalte als Temp-Datei ab
  done < <(printf '%s\n' "$body")
  if [ "${RK_META[kind]:-}" != hocx-recovery-kit ] || [ -z "$schema" ]; then
    restore_say "    Die Datei ist keine hocX-Notfallmappe (meta.kind/schema_version fehlt)."
    return 1
  fi
  if [ "$schema" != "$RECOVERY_KIT_SCHEMA_VERSION" ]; then
    restore_say "    Schema-Version $schema der Notfallmappe wird von diesem Deploy-Code nicht unterstützt (erwartet $RECOVERY_KIT_SCHEMA_VERSION)."
    restore_say "    Deploy-Code passend zur Version der Mappe auschecken (${RK_META[hocx_version]:-?})."
    return 1
  fi
  [ "${#RK_ENV_ORDER[@]}" -gt 0 ] || { restore_say "    Die Notfallmappe enthält keine .env-Werte."; return 1; }
}

# Eine .env-Zeile: einfache Anführungszeichen, wenn möglich (wörtlich, auch für Compose), sonst
# doppelte mit Escapes (load_env_file versteht \n \r \t \" \\).
recovery_kit_env_line() {
  local key="$1" value="$2"
  if [[ "$value" != *"'"* && "$value" != *[[:cntrl:]]* ]]; then
    REPLY="$key='$value'"
    return 0
  fi
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  value="${value//$'\n'/\\n}"
  value="${value//$'\r'/\\r}"
  value="${value//$'\t'/\\t}"
  REPLY="$key=\"$value\""
}

# Datei mit Inhalt anlegen (0600), nie überschreiben und keinem (auch hängenden) Symlink folgen.
recovery_kit_install_file() {
  local target="$1" content="$2"
  [ ! -e "$target" ] && [ ! -L "$target" ] || return 0
  mkdir -p "$(dirname "$target")"
  chmod 700 "$(dirname "$target")"
  (umask 077; set -o noclobber; printf '%s\n' "$content" > "$target") || return 1
}

# Pfade aus der Mappe nie übernehmen (eine veränderte Mappe könnte sonst z. B. ~/.bash_profile oder
# ~/.ssh/authorized_keys schreiben): immer $HOME/.hocx-backup/<Dateiname>, weitere Backup-Ziele (1.14)
# unter $HOME/.hocx-backup/target<n>/<Dateiname>; Dateiname nach Muster. So zeigen die Pfade auch bei
# anderem $HOME des neuen Servers auf die Dateien, die der Restore anlegt.
RECOVERY_KIT_PATH_KEYS=(
  BACKUP_SSH_KEY_PATH BACKUP_KNOWN_HOSTS_PATH BACKUP_DUMP_PUBLIC_KEY_PATH
  BACKUP_TARGET2_SSH_KEY_PATH BACKUP_TARGET2_KNOWN_HOSTS_PATH
  BACKUP_TARGET3_SSH_KEY_PATH BACKUP_TARGET3_KNOWN_HOSTS_PATH
)
recovery_kit_local_path() {
  local name dir="$HOME/.hocx-backup"
  name="$(basename -- "$1")"
  [[ ! "$2" =~ ^BACKUP_TARGET([23])_ ]] || dir="$dir/target${BASH_REMATCH[1]}"
  if [[ ! "$name" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$ ]]; then
    case "$2" in
      *SSH_KEY_PATH) name=id_backup ;;
      *KNOWN_HOSTS_PATH) name=known_hosts ;;
      *) name=dump-public.asc ;;
    esac
  fi
  REPLY="$dir/$name"
}

# .env aus der Mappe schreiben (0600) und Begleitdateien ablegen. Erwartet ENV_FILE (existiert noch nicht).
recovery_kit_apply() {
  local key temp_file kit_environment="${RK_META[environment]:-}"
  if [ -n "$kit_environment" ] && [ "$kit_environment" != "$ENVIRONMENT" ]; then
    restore_say "    Die Notfallmappe stammt aus der Umgebung '$kit_environment', dieser Restore läuft für '$ENVIRONMENT'."
    restore_confirm "Trotzdem übernehmen?" || return 1
  fi
  if [ "$RK_MISSING" -gt 0 ]; then
    restore_say "    Achtung: In der Mappe fehlen $RK_MISSING Pflichtwerte (Abschnitt missing). Fehlende Werte fragt der Restore ab"
    restore_say "    oder erzeugt sie neu - Daten, die mit fehlenden Schlüsseln verschlüsselt sind, bleiben unlesbar."
    restore_confirm "Mit der unvollständigen Mappe fortfahren?" || return 1
  fi
  # Pfade der Backup-Dateien auf diesen Server übertragen
  for key in "${RECOVERY_KIT_PATH_KEYS[@]}"; do
    [ -n "${RK_ENV[$key]:-}" ] || continue
    recovery_kit_local_path "${RK_ENV[$key]}" "$key"
    RK_ENV[$key]="$REPLY"
  done
  # Schlüssel, die dieser Deploy-Code nicht kennt (load_env_file lehnt sie ab), werden ausgelassen
  local -a skipped=()
  temp_file="$(mktemp "${ENV_FILE}.tmp.XXXXXX")"
  chmod 600 "$temp_file"
  {
    printf '# aus der Notfallmappe vom %s (hocX %s, Host %s)\n' "${RK_META[created_at]//[[:cntrl:]]/}" "${RK_META[hocx_version]//[[:cntrl:]]/}" "${RK_META[host]//[[:cntrl:]]/}"
    for key in "${RK_ENV_ORDER[@]}"; do
      if declare -F is_allowed_env_key > /dev/null && ! is_allowed_env_key "$key"; then
        skipped+=("$key")
        continue
      fi
      recovery_kit_env_line "$key" "${RK_ENV[$key]}"
      printf '%s\n' "$REPLY"
    done
  } > "$temp_file"
  mv "$temp_file" "$ENV_FILE"
  restore_say "    .env aus der Notfallmappe übernommen ($((${#RK_ENV_ORDER[@]} - ${#skipped[@]})) Werte, Dateirechte 600)."
  [ "${#skipped[@]}" -eq 0 ] || restore_say "    Ausgelassen (diesem Deploy-Code unbekannt): ${skipped[*]}"

  if [ -n "${RK_FILES[backup_known_hosts]:-}" ] && [ -n "${RK_ENV[BACKUP_KNOWN_HOSTS_PATH]:-}" ]; then
    recovery_kit_install_file "${RK_ENV[BACKUP_KNOWN_HOSTS_PATH]}" "${RK_FILES[backup_known_hosts]}"
    restore_say "    Host-Key der Storage Box aus der Mappe übernommen (gepinnt wie auf dem alten Server)."
  fi
  # Weitere Backup-Ziele (1.14): gepinnte Host-Keys ebenso übernehmen (SSH-Schlüssel nur nach Rückfrage
  # im geführten Restore, recovery_kit_offer_ssh_key)
  local target_n
  for target_n in 2 3; do
    if [ -n "${RK_FILES[backup_target${target_n}_known_hosts]:-}" ] && [ -n "${RK_ENV[BACKUP_TARGET${target_n}_KNOWN_HOSTS_PATH]:-}" ]; then
      recovery_kit_install_file "${RK_ENV[BACKUP_TARGET${target_n}_KNOWN_HOSTS_PATH]}" "${RK_FILES[backup_target${target_n}_known_hosts]}"
      restore_say "    Host-Key von Backup-Ziel $target_n aus der Mappe übernommen."
    fi
  done
  if [ -n "${RK_EXTRA[dump-public.asc]:-}" ]; then
    recovery_kit_install_file "${RK_ENV[BACKUP_DUMP_PUBLIC_KEY_PATH]:-$HOME/.hocx-backup/dump-public.asc}" "${RK_EXTRA[dump-public.asc]}"
  fi
  # Nie direkt aktiv: eine Compose-Datei kann privilegierte Container starten. Nur als Vorschlag ablegen.
  if [ -n "${RK_EXTRA[docker-compose.local.yml]:-}" ]; then
    recovery_kit_install_file "$PROJECT_DIR/docker-compose.local.yml.from-kit" "${RK_EXTRA[docker-compose.local.yml]}"
    restore_say "    docker-compose.local.yml der alten Installation liegt als docker-compose.local.yml.from-kit bereit:"
    restore_say "    prüfen und erst dann (von Hand) in docker-compose.local.yml umbenennen."
  fi
  RECOVERY_KIT_LOADED=1
}

# Fortsetzung eines abgebrochenen Restores: .env existiert schon - die Mappe nur für Schlüssel und
# Host-Key-Vergleich erneut einlesen, nichts überschreiben.
recovery_kit_reload() {
  recovery_kit_read "$1" || return 1
  recovery_kit_parse || return 1
  unset RECOVERY_KIT_TEXT
  RECOVERY_KIT_LOADED=1
  restore_say "    Notfallmappe erneut eingelesen (Fortsetzung, .env bleibt unverändert)."
}

# Bisherigen Backup-SSH-Schlüssel aus der Mappe verwenden statt einen neuen zu erzeugen (Rückfrage).
# Zweites Argument: Backup-Ziel (1 = Hauptziel, sonst backup_target<n>_ssh_key der Mappe).
recovery_kit_offer_ssh_key() {
  local key_path="$1" target="${2:-1}" item=backup_ssh_key label=""
  [ "$target" = 1 ] || { item="backup_target${target}_ssh_key"; label=" von Backup-Ziel $target"; }
  [ "${RECOVERY_KIT_LOADED:-0}" = 1 ] && [ -n "${RK_FILES[$item]:-}" ] && [ ! -e "$key_path" ] && [ ! -L "$key_path" ] || return 1
  restore_say "    Die Notfallmappe enthält den Backup-Schlüssel$label des alten Servers. Ihn zu verwenden spart das Eintragen"
  restore_say "    am Ziel - nur sinnvoll, wenn der alte Server sicher ausser Betrieb ist (sonst neuen Schlüssel)."
  restore_confirm "Bisherigen Backup-Schlüssel$label aus der Mappe verwenden?" || return 1
  recovery_kit_install_file "$key_path" "${RK_FILES[$item]}"
  restore_say "    Backup-Schlüssel übernommen ($key_path). Später rotieren (RUNBOOK Abschnitt 15)."
}

# Host-Key-Fingerabdruck der Mappe mit known_hosts vergleichen (nur Ausgabe von Fingerabdrücken).
# Zweites Argument: Backup-Ziel (1 = Hauptziel, sonst target<n>_host_key_fingerprints der Mappe).
recovery_kit_check_host_key() {
  local known_hosts="$1" target="${2:-1}" field="host_key_fingerprints" expected actual
  [ "$target" = 1 ] || field="target${target}_host_key_fingerprints"
  expected="${RK_BACKUP[$field]:-}"
  [ "${RECOVERY_KIT_LOADED:-0}" = 1 ] && [ -n "$expected" ] && [ -s "$known_hosts" ] || return 0
  actual="$(ssh-keygen -lf "$known_hosts" 2> /dev/null | awk '{print $2 " " $NF}' | paste -sd ',' - || true)"
  if [ "$actual" != "$expected" ]; then
    restore_say "    Fingerabdruck in $known_hosts weicht von der Notfallmappe ab:"
    restore_say "      Mappe: $expected"
    restore_say "      Datei: ${actual:-leer}"
    return 1
  fi
  restore_say "    Host-Key des Backup-Ziels $target: $actual (wie in der Notfallmappe)."
}
