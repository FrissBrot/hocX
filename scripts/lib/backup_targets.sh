# shellcheck shell=bash
# Weitere Backup-Ziele (1.14, Register H-08): Prüfung der .env und geführte Einrichtung.
#
#   ./scripts/deploy.sh <test|prod> --add-backup-target
#
# Ziel 1 ist das bisherige Repository (BACKUP_STORAGEBOX_*, BACKUP_PASSPHRASE, BACKUP_SSH_KEY_PATH,
# BACKUP_KNOWN_HOSTS_PATH). Weitere Ziele (2 und 3) stehen als BACKUP_TARGET<n>_* in der .env; deploy.sh
# schreibt ihre Secret-Dateien (.secrets/backup_target<n>_*), Compose reicht sie NUR an den backup-worker.
# Ziele entstehen nur hier auf dem Server - nie im Adminportal (eine übernommene Admin-Sitzung soll
# Backups nicht umleiten können). Kein Hetzner-API-Token auf dem Server: das Eintragen des Schlüssels
# in der Storage Box macht der Mensch (Hetzner Robot/Konsole des zweiten Kontos).
#
# Erwartet von deploy.sh: ENV_FILE, ENVIRONMENT, DC (Compose-Aufruf), write_secret_files,
# verify_release_image (Signaturprüfung, setzt VERIFIED_IMAGE_REF), restore_*
# (Eingabe-Helfer aus scripts/lib/restore_from_backup.sh).

BACKUP_TARGET_NUMBERS=(2 3)

# Wert der Variablen BACKUP_TARGET<n>_<KEY> (leer, wenn nicht gesetzt)
backup_target_value() {
  local name="BACKUP_TARGET${1}_${2}"
  printf '%s' "${!name:-}"
}

backup_target_enabled() {
  case "$(backup_target_value "$1" ENABLED)" in true | True | TRUE | 1 | yes | on) return 0 ;; *) return 1 ;; esac
}

# Prüft alle eingeschalteten weiteren Ziele (vor dem Schreiben der Secret-Dateien). Meldungen nennen nur
# Variablennamen, nie Werte.
validate_backup_targets() {
  local n value problems=0 key
  for n in "${BACKUP_TARGET_NUMBERS[@]}"; do
    backup_target_enabled "$n" || continue
    for key in HOST USER PASSPHRASE SSH_KEY_PATH; do
      if [ -z "$(backup_target_value "$n" "$key")" ]; then
        echo "BACKUP_TARGET${n}_${key} fehlt (Ziel $n ist eingeschaltet)." >&2
        problems=$((problems + 1))
      fi
    done
    if [ -z "$(backup_target_value "$n" KNOWN_HOSTS_PATH)" ] && [ -z "$(backup_target_value "$n" SSH_HOST_FINGERPRINT)" ]; then
      echo "Ziel $n: Host-Key nicht gepinnt (BACKUP_TARGET${n}_KNOWN_HOSTS_PATH oder BACKUP_TARGET${n}_SSH_HOST_FINGERPRINT)." >&2
      problems=$((problems + 1))
    fi
    value="$(backup_target_value "$n" HOST)"
    if [ -n "$value" ] && [[ ! "$value" =~ ^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$ ]]; then
      echo "BACKUP_TARGET${n}_HOST ist ungültig." >&2
      problems=$((problems + 1))
    fi
    value="$(backup_target_value "$n" USER)"
    if [ -n "$value" ] && [[ ! "$value" =~ ^[A-Za-z0-9._-]{1,64}$ ]]; then
      echo "BACKUP_TARGET${n}_USER ist ungültig." >&2
      problems=$((problems + 1))
    fi
    value="$(backup_target_value "$n" PORT)"
    if [ -n "$value" ] && { [[ ! "$value" =~ ^[0-9]{1,5}$ ]] || [ "$value" -lt 1 ] || [ "$value" -gt 65535 ]; }; then
      echo "BACKUP_TARGET${n}_PORT ist ungültig." >&2
      problems=$((problems + 1))
    fi
    value="$(backup_target_value "$n" REPOSITORY_PATH)"
    if [ -n "$value" ] && { [[ ! "$value" =~ ^[A-Za-z0-9._/-]{1,200}$ ]] || [[ "$value" == *..* ]]; }; then
      echo "BACKUP_TARGET${n}_REPOSITORY_PATH ist ungültig (erlaubt: A-Z a-z 0-9 . _ / -, kein «..»)." >&2
      problems=$((problems + 1))
    fi
    value="$(backup_target_value "$n" REPOSITORY_ID)"
    if [ -n "$value" ] && [[ ! "$value" =~ ^[0-9a-fA-F]{64}$ ]]; then
      echo "BACKUP_TARGET${n}_REPOSITORY_ID muss 64 Hex-Zeichen enthalten." >&2
      problems=$((problems + 1))
    fi
    # Dasselbe Repository wie Ziel 1 oder ein anderes Ziel wäre kein zweiter Ort
    if [ -n "$(backup_target_value "$n" HOST)" ] && [ "$(backup_target_value "$n" HOST)" = "${BACKUP_STORAGEBOX_HOST:-}" ] \
      && [ "$(backup_target_value "$n" USER)" = "${BACKUP_STORAGEBOX_USER:-}" ]; then
      echo "Ziel $n zeigt auf dieselbe Storage Box und denselben Benutzer wie Ziel 1 - kein zweiter Ort." >&2
      problems=$((problems + 1))
    fi
  done
  if [ "$problems" -gt 0 ] && [ "${BACKUP_ENABLED:-false}" = true ]; then
    echo "Weitere Backup-Ziele unvollständig ($problems Befunde) - siehe RUNBOOK «Backup-Ziele». BACKUP_TARGET<n>_ENABLED=false schaltet ein Ziel aus." >&2
    return 1
  fi
  return 0
}

# Backend-Image (backup-worker) der Version aus der .env: muss lokal vorliegen (nie ziehen) und die
# Signaturprüfung bestehen (verify_release_image aus deploy.sh) -> VERIFIED_IMAGE_REF.
backup_target_verified_image() {
  if ! docker image inspect "ghcr.io/${GHCR_NAMESPACE}/hocx-backend:${HOCX_VERSION}" > /dev/null 2>&1; then
    restore_say "    Das Backend-Image der Version ${HOCX_VERSION} liegt auf diesem Server nicht vor. Die Einrichtung zieht"
    restore_say "    keine Images: HOCX_VERSION in der .env auf das laufende Release setzen oder zuerst normal deployen."
    return 1
  fi
  if ! verify_release_image backend > /dev/null || [ -z "${VERIFIED_IMAGE_REF:-}" ]; then
    restore_say "    Signaturprüfung des Backend-Images ${HOCX_VERSION} fehlgeschlagen - Ziel wird nicht angelegt."
    return 1
  fi
}

# Nächste freie Zielnummer (Ausgabe), Fehler wenn alle belegt
backup_target_next_free() {
  local n
  for n in "${BACKUP_TARGET_NUMBERS[@]}"; do
    if ! backup_target_enabled "$n" && [ -z "$(backup_target_value "$n" HOST)" ]; then
      printf '%s' "$n"
      return 0
    fi
  done
  return 1
}

# Geführte Einrichtung eines weiteren Ziels. Schritte: Werte abfragen, SSH-Schlüssel erzeugen und die
# authorized_keys-Zeile (nur anhängen, nur dieses Repository) ausgeben, Host-Key holen und Fingerabdruck
# bestätigen lassen, Passphrase erzeugen, Secret-Dateien schreiben, Repository anlegen (borg init),
# Repository-ID pinnen, an den Papier-Export des Schlüssels erinnern. Danach normaler Deploy.
backup_target_add() {
  local n name host user port repo_path immutable key_dir key_path known_hosts scanned passphrase init_output repo_id image_ref
  if [ "${BACKUP_ENABLED:-false}" != true ]; then
    restore_say "Zuerst das Hauptziel einrichten (BACKUP_ENABLED=true, RUNBOOK Abschnitt 15) - weitere Ziele ergänzen es."
    return 1
  fi
  n="$(backup_target_next_free)" || { restore_say "Alle weiteren Ziele (2 und 3) sind belegt."; return 1; }
  # Zuerst das Image prüfen (vor allen Handgriffen am Ziel): borg init läuft im backup-worker-Image
  backup_target_verified_image || return 1
  image_ref="$VERIFIED_IMAGE_REF"
  restore_say "==> [$ENVIRONMENT] Weiteres Backup-Ziel $n einrichten (Borg über SSH)"
  restore_say "    Empfehlung: Storage Box in einem ZWEITEN Hetzner-Konto (eigene E-Mail, eigener zweiter Faktor) oder"
  restore_say "    ein eigener Server/NAS mit SSH. hocX braucht dort nur Anhängen-Rechte; Zugangsdaten zum Konto bleiben offline."
  restore_ask name "Anzeigename (z. B. «Storage Box Konto 2»)" "Ziel $n"
  restore_ask host "SSH-Host (z. B. u234567.your-storagebox.de)"
  [[ "$host" =~ ^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$ ]] || { restore_say "    Ungültiger Host."; return 1; }
  restore_ask user "SSH-Benutzer (z. B. u234567 oder ein Sub-Account)"
  [[ "$user" =~ ^[A-Za-z0-9._-]{1,64}$ ]] || { restore_say "    Ungültiger Benutzer."; return 1; }
  restore_ask port "SSH-Port" 23
  [[ "$port" =~ ^[0-9]{1,5}$ ]] || { restore_say "    Ungültiger Port."; return 1; }
  restore_ask repo_path "Pfad des Repositorys (relativ zum Home)" "hocx-borg"
  repo_path="${repo_path#./}"
  if [[ ! "$repo_path" =~ ^[A-Za-z0-9._/-]{1,200}$ ]] || [[ "$repo_path" == *..* ]]; then
    restore_say "    Ungültiger Pfad."
    return 1
  fi
  if [ "$host" = "${BACKUP_STORAGEBOX_HOST:-}" ] && [ "$user" = "${BACKUP_STORAGEBOX_USER:-}" ]; then
    restore_say "    Das ist dieselbe Storage Box wie Ziel 1 - kein zweiter Ort. Abgebrochen."
    return 1
  fi
  # Standard: unveränderlich. Sonst gälte dort die Aufbewahrung aus dem Adminportal - eine übernommene
  # Owner-Sitzung könnte über kürzere Regeln auch die Historie am zweiten Ort ausdünnen.
  immutable=true
  restore_say "    Standard: unveränderlich - hocX löscht dort nie Sicherungspunkte; aufräumen nur offline durch dich"
  restore_say "    (borg prune/compact mit eigenem Schlüssel). Speicherplatz dafür einplanen."
  if restore_confirm "Soll hocX dort stattdessen alte Punkte nach den Aufbewahrungsregeln entfernen?"; then
    immutable=false
  fi

  key_dir="$HOME/.hocx-backup/target$n"
  key_path="$key_dir/id_backup"
  mkdir -p "$key_dir"
  chmod 700 "$HOME/.hocx-backup" "$key_dir"
  if [ ! -f "$key_path" ]; then
    ssh-keygen -q -t ed25519 -N "" -C "hocx-backup-target$n $(hostname)" -f "$key_path" || return 1
  fi
  chmod 600 "$key_path"
  restore_say ""
  restore_say "    In .ssh/authorized_keys des Ziels als EIGENE Zeile eintragen (Hetzner: Robot/Konsole des Kontos,"
  restore_say "    nicht über diesen Server). Der Schlüssel darf nur anhängen und nur dieses Repository erreichen:"
  restore_say ""
  printf 'command="borg-1.4 serve --append-only --restrict-to-repository /home/%s",restrict %s\n' "$repo_path" "$(cat "${key_path}.pub")" >&2
  restore_say ""
  restore_say "    Eigener Server/NAS: Pfad anpassen (absolut) und «borg-1.4» durch den dortigen borg-Befehl ersetzen."
  restore_confirm "Ist der Schlüssel eingetragen?" || { restore_say "    Abgebrochen. Später mit demselben Befehl fortsetzen."; return 1; }

  known_hosts="$key_dir/known_hosts"
  scanned="$(mktemp)"
  if ! ssh-keyscan -p "$port" -t ed25519 "$host" > "$scanned" 2> /dev/null || [ ! -s "$scanned" ]; then
    rm -f "$scanned"
    restore_say "    Host-Key von $host:$port nicht lesbar - Host und Netzwerk prüfen."
    return 1
  fi
  restore_say "    Host-Key des Ziels:"
  ssh-keygen -lf "$scanned" >&2
  restore_say "    Mit dem Fingerabdruck aus der Hetzner-Dokumentation bzw. vom eigenen Server (ssh-keygen -lf) vergleichen."
  if ! restore_confirm "Stimmt der Fingerabdruck genau überein?"; then
    rm -f "$scanned"
    restore_say "    Abgebrochen: ein unbekannter Host-Key wird nie übernommen."
    return 1
  fi
  install -m 600 "$scanned" "$known_hosts"
  rm -f "$scanned"

  passphrase="$(backup_target_value "$n" PASSPHRASE)"
  [ -n "$passphrase" ] || passphrase="$(openssl rand -base64 48 | tr -d '\n=+/' | cut -c1-48)"

  restore_set_env "BACKUP_TARGET${n}_NAME" "$name"
  restore_set_env "BACKUP_TARGET${n}_HOST" "$host"
  restore_set_env "BACKUP_TARGET${n}_USER" "$user"
  restore_set_env "BACKUP_TARGET${n}_PORT" "$port"
  restore_set_env "BACKUP_TARGET${n}_REPOSITORY_PATH" "$repo_path"
  restore_set_env "BACKUP_TARGET${n}_IMMUTABLE" "$immutable"
  restore_set_env "BACKUP_TARGET${n}_PASSPHRASE" "$passphrase"
  restore_set_env "BACKUP_TARGET${n}_SSH_KEY_PATH" "$key_path"
  restore_set_env "BACKUP_TARGET${n}_KNOWN_HOSTS_PATH" "$known_hosts"
  # Erst nach erfolgreichem init einschalten (ein halb eingerichtetes Ziel liefe sonst in Fehler)
  restore_set_env "BACKUP_TARGET${n}_ENABLED" true
  validate_backup_targets || return 1
  write_secret_files || return 1

  restore_say "==> Repository auf Ziel $n anlegen (borg init, clientseitig verschlüsselt)"
  # Der Lauf bekommt database_url und alle Backup-Secrets: nur das oben geprüfte Image, festgelegt auf
  # seinen Digest und ohne Pull (Querreview 1.14, Fund 8).
  if ! init_output="$(HOCX_BACKEND_IMAGE="$image_ref" "${DC[@]}" run --rm --no-deps -T --pull never \
    --entrypoint python backup-worker -m app.backup.cli --target "$n" init \
    --i-understand-this-creates-a-new-repository 2>&1)"; then
    printf '%s\n' "$init_output" | grep -v -i 'passphrase' >&2 || true
    restore_set_env "BACKUP_TARGET${n}_ENABLED" false
    restore_say "    borg init fehlgeschlagen; Ziel $n bleibt ausgeschaltet. Schlüssel/Host prüfen und erneut starten"
    restore_say "    (BACKUP_TARGET${n}_HOST leeren, damit die Nummer wieder frei ist)."
    return 1
  fi
  repo_id="$(printf '%s\n' "$init_output" | sed -n 's/^Repository-ID: \([0-9a-f]\{64\}\)$/\1/p' | head -n 1)"
  [ -n "$repo_id" ] || { restore_say "    Repository-ID nicht erkannt - bitte mit «--target $n info» prüfen."; return 1; }
  restore_set_env "BACKUP_TARGET${n}_REPOSITORY_ID" "$repo_id"
  write_secret_files > /dev/null || return 1

  restore_say ""
  restore_say "    Ziel $n ist eingerichtet (Repository-ID $repo_id, gepinnt)."
  restore_say "    Jetzt noch:"
  restore_say "      1. ./scripts/deploy.sh $ENVIRONMENT  (startet den backup-worker mit dem neuen Ziel; alle Owner"
  restore_say "         bekommen den Alarm «Backup-Ziele geändert»). Vorher kennt der laufende Worker Ziel $n nicht."
  restore_say "      2. Danach den Schlüssel auf Papier sichern und zur Notfallmappe legen:"
  restore_say "         docker compose -p <projekt> ... exec backup-worker python -m app.backup.cli --target $n export-key --paper"
  restore_say "      3. Adminportal › Backups: Karte von Ziel $n, «Verbindung jetzt prüfen», erstes Backup abwarten,"
  restore_say "         danach die Notfallmappe neu erstellen (sie enthält jetzt alle Ziele)."
  restore_say "    Die Zugangsdaten zum Hetzner-Konto des Ziels gehören NICHT auf diesen Server."
}
