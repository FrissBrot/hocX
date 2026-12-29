#!/usr/bin/env bash

# Bringt eine bestehende .env auf das Schema des aktuellen Release-Stands, damit ein
# Update ohne manuelles Nachpflegen durchlaeuft. Wird von deploy.sh vor dem Laden der .env
# aufgerufen; ohne noetige Aenderung passiert nichts (idempotent).
#
# Ablauf pro Release, das neue Pflichtvariablen einfuehrt oder alte entfernt:
#   1. Eintrag in ENV_RETIRED_KEYS bzw. in migrate_env_file() ergaenzen.
#   2. scripts/tests/test_env_migrate.sh (Fixture: scripts/tests/fixtures/) erweitern.
# Die .env wird nie ueber `source` gelesen (siehe lib/env.sh), sondern nur als Daten.

# ENV_RETIRED_KEYS und is_retired_env_key stehen in lib/env.sh (das auch verify_release.sh
# nutzt); dieses File setzt voraus, dass env.sh bereits geladen ist.

env_file_has_key() {
  grep -Eq "^[[:space:]]*(export[[:space:]]+)?$2=" "$1"
}

# Gibt den (geparsten) Wert einer Variable aus; leer, wenn sie fehlt.
env_file_value() {
  local env_file="$1" key="$2"
  (
    load_env_file "$env_file" > /dev/null || exit 1
    printf '%s' "${!key-}"
  )
}

# Setzt KEY auf VALUE: steht KEY leer in der Datei (z. B. "KEY=" aus .env.example), wird diese
# Zeile ersetzt - weitere leere Zeilen desselben Schluessels entfallen -, sonst wird KEY
# angehaengt. Frueher stand der Schluessel danach doppelt in der .env (leer und gesetzt).
set_empty_env_placeholder() {
  local env_file="$1" key="$2" value="$3"
  awk -v key="$key" -v line="$key='$value'" '
    BEGIN { pattern = "^[[:space:]]*(export[[:space:]]+)?" key "=[[:space:]]*(\x27\x27|\"\")?[[:space:]]*$" }
    $0 ~ pattern { if (!done) { print line; done = 1 } next }
    { print }
    END { if (!done) print line }
  ' "$env_file" > "$env_file.next"
  mv "$env_file.next" "$env_file"
}

migrate_env_file() {
  local env_file="$1"
  local tmp_file backup_file key password photo_url geo_password geo_url
  local changed=false
  local -a notes=()

  if [ ! -f "$env_file" ] || [ -L "$env_file" ]; then
    echo "Env-Datei $env_file muss eine regulaere Datei und darf kein Symlink sein." >&2
    return 1
  fi
  # Rechte und erlaubte Schluessel prueft load_env_file; scheitert es hier, bricht der
  # Deploy mit derselben Meldung ab wie sonst auch - vor jeder Aenderung.
  env_file_value "$env_file" HOCX_VERSION > /dev/null || {
    echo "Env-Datei $env_file konnte nicht gelesen werden (siehe Meldung oben)." >&2
    return 1
  }

  local umask_before
  umask_before="$(umask)"
  umask 077
  tmp_file="$(mktemp "$env_file.tmp.XXXXXX")"

  cp -p "$env_file" "$tmp_file"

  for key in "${ENV_RETIRED_KEYS[@]}"; do
    if env_file_has_key "$tmp_file" "$key"; then
      grep -Ev "^[[:space:]]*(export[[:space:]]+)?$key=" "$tmp_file" > "$tmp_file.next" || true
      mv "$tmp_file.next" "$tmp_file"
      notes+=("entfernt: $key (existiert nicht mehr)")
      changed=true
    fi
  done

  # 1.1.0: eigene DB-Rolle fuer den photo-analysis-worker (Migration 0067).
  password="$(env_file_value "$env_file" PHOTO_WORKER_DB_PASSWORD)"
  if [ -z "$password" ]; then
    command -v openssl > /dev/null 2>&1 || {
      rm -f "$tmp_file"
      umask "$umask_before"
      echo "openssl wird zum sicheren Erzeugen der Secrets benoetigt." >&2
      return 1
    }
    password="$(openssl rand -hex 32)"
    grep -Ev "^[[:space:]]*(export[[:space:]]+)?PHOTO_WORKER_DB_PASSWORD=" "$tmp_file" > "$tmp_file.next" || true
    mv "$tmp_file.next" "$tmp_file"
    printf "PHOTO_WORKER_DB_PASSWORD='%s'\n" "$password" >> "$tmp_file"
    notes+=("ergaenzt: PHOTO_WORKER_DB_PASSWORD (neu erzeugt)")
    changed=true
  fi
  photo_url="$(env_file_value "$env_file" PHOTO_WORKER_DATABASE_URL)"
  if [ -z "$photo_url" ]; then
    grep -Ev "^[[:space:]]*(export[[:space:]]+)?PHOTO_WORKER_DATABASE_URL=" "$tmp_file" > "$tmp_file.next" || true
    mv "$tmp_file.next" "$tmp_file"
    printf "PHOTO_WORKER_DATABASE_URL='postgresql+psycopg://hocx_photo_worker:%s@db:5432/%s'\n" \
      "$password" "$(env_file_value "$env_file" POSTGRES_DB)" >> "$tmp_file"
    notes+=("ergaenzt: PHOTO_WORKER_DATABASE_URL")
    changed=true
  fi

  # 1.6.0: eigene DB-Rolle hocx_geo nur fuer den Import der Ortsdaten (Migration 0260).
  geo_password="$(env_file_value "$env_file" GEO_DB_PASSWORD)"
  if [ -z "$geo_password" ]; then
    command -v openssl > /dev/null 2>&1 || {
      rm -f "$tmp_file"
      umask "$umask_before"
      echo "openssl wird zum sicheren Erzeugen der Secrets benoetigt." >&2
      return 1
    }
    geo_password="$(openssl rand -hex 32)"
    grep -Ev "^[[:space:]]*(export[[:space:]]+)?GEO_DB_PASSWORD=" "$tmp_file" > "$tmp_file.next" || true
    mv "$tmp_file.next" "$tmp_file"
    printf "GEO_DB_PASSWORD='%s'\n" "$geo_password" >> "$tmp_file"
    notes+=("ergaenzt: GEO_DB_PASSWORD (neu erzeugt)")
    changed=true
  fi
  geo_url="$(env_file_value "$env_file" GEO_DATABASE_URL)"
  if [ -z "$geo_url" ]; then
    grep -Ev "^[[:space:]]*(export[[:space:]]+)?GEO_DATABASE_URL=" "$tmp_file" > "$tmp_file.next" || true
    mv "$tmp_file.next" "$tmp_file"
    printf "GEO_DATABASE_URL='postgresql+psycopg://hocx_geo:%s@db:5432/%s'\n" \
      "$geo_password" "$(env_file_value "$env_file" POSTGRES_DB)" >> "$tmp_file"
    notes+=("ergaenzt: GEO_DATABASE_URL")
    changed=true
  fi

  # 1.9.1: eigene DB-Rolle hocx_connector fuer den Claude-Connector (Migration 0371).
  local connector_password connector_url
  connector_password="$(env_file_value "$env_file" CONNECTOR_DB_PASSWORD)"
  if [ -z "$connector_password" ]; then
    command -v openssl > /dev/null 2>&1 || {
      rm -f "$tmp_file"
      umask "$umask_before"
      echo "openssl wird zum sicheren Erzeugen der Secrets benoetigt." >&2
      return 1
    }
    connector_password="$(openssl rand -hex 32)"
    grep -Ev "^[[:space:]]*(export[[:space:]]+)?CONNECTOR_DB_PASSWORD=" "$tmp_file" > "$tmp_file.next" || true
    mv "$tmp_file.next" "$tmp_file"
    printf "CONNECTOR_DB_PASSWORD='%s'\n" "$connector_password" >> "$tmp_file"
    notes+=("ergaenzt: CONNECTOR_DB_PASSWORD (neu erzeugt)")
    changed=true
  fi
  connector_url="$(env_file_value "$env_file" CONNECTOR_DATABASE_URL)"
  if [ -z "$connector_url" ]; then
    grep -Ev "^[[:space:]]*(export[[:space:]]+)?CONNECTOR_DATABASE_URL=" "$tmp_file" > "$tmp_file.next" || true
    mv "$tmp_file.next" "$tmp_file"
    printf "CONNECTOR_DATABASE_URL='postgresql+psycopg://hocx_connector:%s@db:5432/%s'\n" \
      "$connector_password" "$(env_file_value "$env_file" POSTGRES_DB)" >> "$tmp_file"
    notes+=("ergaenzt: CONNECTOR_DATABASE_URL")
    changed=true
  fi

  # 1.20: eigene DB-Rolle hocx_platform_admin fuer die Plattform-Konsole (Migration 3080, A-10).
  local platform_admin_password platform_admin_url
  platform_admin_password="$(env_file_value "$env_file" PLATFORM_ADMIN_DB_PASSWORD)"
  if [ -z "$platform_admin_password" ]; then
    command -v openssl > /dev/null 2>&1 || {
      rm -f "$tmp_file"
      umask "$umask_before"
      echo "openssl wird zum sicheren Erzeugen der Secrets benoetigt." >&2
      return 1
    }
    platform_admin_password="$(openssl rand -hex 32)"
    grep -Ev "^[[:space:]]*(export[[:space:]]+)?PLATFORM_ADMIN_DB_PASSWORD=" "$tmp_file" > "$tmp_file.next" || true
    mv "$tmp_file.next" "$tmp_file"
    printf "PLATFORM_ADMIN_DB_PASSWORD='%s'\n" "$platform_admin_password" >> "$tmp_file"
    notes+=("ergaenzt: PLATFORM_ADMIN_DB_PASSWORD (neu erzeugt)")
    changed=true
  fi
  platform_admin_url="$(env_file_value "$env_file" PLATFORM_ADMIN_DATABASE_URL)"
  if [ -z "$platform_admin_url" ]; then
    grep -Ev "^[[:space:]]*(export[[:space:]]+)?PLATFORM_ADMIN_DATABASE_URL=" "$tmp_file" > "$tmp_file.next" || true
    mv "$tmp_file.next" "$tmp_file"
    printf "PLATFORM_ADMIN_DATABASE_URL='postgresql+psycopg://hocx_platform_admin:%s@db:5432/%s'\n" \
      "$platform_admin_password" "$(env_file_value "$env_file" POSTGRES_DB)" >> "$tmp_file"
    notes+=("ergaenzt: PLATFORM_ADMIN_DATABASE_URL")
    changed=true
  fi

  # 1.2.0: Objektspeicher (lokales Garage-S3, verschluesselte Profil-Zugangsdaten). Fehlende
  # Werte werden einmalig erzeugt; vorhandene bleiben unveraendert (sonst waeren gespeicherte
  # Zugangsdaten nicht mehr entschluesselbar bzw. das lokale S3 nicht mehr erreichbar).
  local storage_key storage_value
  # EXPORT_ENCRYPTION_KEY (Security-Audit release/1.2.0): X25519-Schlüssel der Mandanten-Exporte,
  # 64 Hex-Zeichen; ein Neuerzeugen machte ohne Passwort erstellte Exporte unlesbar.
  # ADMIN_GATE_SECRET (Auth-Audit SEC-AUTH-001): Nachweis, dass ein /api/admin-Request über Traefiks
  # Admin-Entrypoint kam (deploy.sh schreibt daraus infra/traefik/dynamic/admin-gate.yml).
  # CLOUD_IMPORT_TOKEN_KEY (Datei-Import 1.6): verschlüsselt die OAuth-Tokens der Cloud-Verbindungen;
  # ein Neuerzeugen macht nur laufende Verbindungen ungültig (Personen melden sich neu an).
  # CONNECTIONS_SECRET_KEY (Externe Quellen 1.7): verschlüsselt gespeicherte eCamp-Passwörter; ein
  # Neuerzeugen pausiert diese Verbindungen (Passwort neu eingeben).
  # CLIENT_IP_SIGNING_SECRET (1.13, RUNBOOK §38): signiert die Client-Adresse, die das Frontend bei
  # serverseitigen Aufrufen weiterreicht; ein Neuerzeugen ist folgenlos.
  # LOG_SIGNING_KEY (1.20, Register TM-06): Ed25519-Seed (64 Hex), signiert die Offsite-Kopie der
  # Siegel; den öffentlichen Teil notiert der Betreiber (log_offsite_cli public-key).
  for storage_key in STORAGE_CREDENTIALS_KEY EXPORT_ENCRYPTION_KEY ADMIN_GATE_SECRET CLOUD_IMPORT_TOKEN_KEY CONNECTIONS_SECRET_KEY CLIENT_IP_SIGNING_SECRET LOG_SIGNING_KEY GARAGE_RPC_SECRET GARAGE_ADMIN_TOKEN \
    LOCAL_S3_ACCESS_KEY LOCAL_S3_SECRET_KEY LOCAL_S3_ABGABEBOX_ACCESS_KEY LOCAL_S3_ABGABEBOX_SECRET_KEY \
    LOCAL_S3_PHOTO_WORKER_ACCESS_KEY LOCAL_S3_PHOTO_WORKER_SECRET_KEY; do
    if [ -n "$(env_file_value "$tmp_file" "$storage_key")" ]; then
      continue
    fi
    command -v openssl > /dev/null 2>&1 || {
      rm -f "$tmp_file"
      umask "$umask_before"
      echo "openssl wird zum sicheren Erzeugen der Secrets benoetigt." >&2
      return 1
    }
    case "$storage_key" in
      # Garage erwartet Access Keys im Format GK + 24 Hex-Zeichen, Secrets mit 64 Hex-Zeichen.
      *_ACCESS_KEY) storage_value="GK$(openssl rand -hex 12)" ;;
      *) storage_value="$(openssl rand -hex 32)" ;;
    esac
    set_empty_env_placeholder "$tmp_file" "$storage_key" "$storage_value"
    notes+=("ergaenzt: $storage_key (neu erzeugt)")
    changed=true
  done

  # 1.9.1 (Security-Audit 2026-11-28, M5/F-03): eigener Datenschlüssel und Schlüssel der Kamera-Kürzel
  # statt ADMIN_AUTH_SECRET. Für bestehende Installationen genau die bisher abgeleiteten Werte
  # (backend/app/core/data_keys.py: base64url(sha256(ADMIN_AUTH_SECRET)) bzw. HMAC-SHA256 mit dem
  # Salt der Kamera-Kürzel): nichts muss umgeschlüsselt werden, Kürzel bleiben gleich, ein
  # Zurückgehen auf 1.9.0 liest weiter alles. Danach sind sie unabhängig von ADMIN_AUTH_SECRET.
  # Ohne ADMIN_AUTH_SECRET (neue .env) zufällig.
  local admin_secret data_key camera_key
  admin_secret="$(env_file_value "$tmp_file" ADMIN_AUTH_SECRET)"
  # Nie aus einem Platzhalter ableiten (öffentlich bekannt; deploy.sh lehnt ihn ohnehin ab)
  case "$admin_secret" in
    change-me*|changeme*|ChangeMe*|hocx-local-dev*|*keep-local-only*|secret) admin_secret="" ;;
  esac
  [ "${#admin_secret}" -ge 32 ] || admin_secret=""
  if [ -z "$(env_file_value "$tmp_file" DATA_ENCRYPTION_KEY)" ] || [ -z "$(env_file_value "$tmp_file" CAMERA_SERIAL_KEY)" ]; then
    command -v openssl > /dev/null 2>&1 || {
      rm -f "$tmp_file"
      umask "$umask_before"
      echo "openssl wird zum sicheren Erzeugen der Secrets benoetigt." >&2
      return 1
    }
  fi
  if [ -z "$(env_file_value "$tmp_file" DATA_ENCRYPTION_KEY)" ]; then
    if [ -n "$admin_secret" ]; then
      data_key="$(printf '%s' "$admin_secret" | openssl dgst -sha256 -binary | openssl base64 -A | tr '+/' '-_')"
      notes+=("ergaenzt: DATA_ENCRYPTION_KEY (bisheriger Schlüssel, aus ADMIN_AUTH_SECRET abgeleitet)")
    else
      data_key="$(openssl rand 32 | openssl base64 -A | tr '+/' '-_')"
      notes+=("ergaenzt: DATA_ENCRYPTION_KEY (neu erzeugt)")
    fi
    set_empty_env_placeholder "$tmp_file" DATA_ENCRYPTION_KEY "$data_key"
    changed=true
  fi
  if [ -z "$(env_file_value "$tmp_file" CAMERA_SERIAL_KEY)" ]; then
    if [ -n "$admin_secret" ]; then
      camera_key="$(printf '%s' "$admin_secret" | openssl dgst -sha256 -mac HMAC -macopt key:hocx-camera-serial-v1 -r | cut -d' ' -f1)"
      notes+=("ergaenzt: CAMERA_SERIAL_KEY (bisheriger Schlüssel, aus ADMIN_AUTH_SECRET abgeleitet)")
    else
      camera_key="$(openssl rand -hex 32)"
      notes+=("ergaenzt: CAMERA_SERIAL_KEY (neu erzeugt)")
    fi
    set_empty_env_placeholder "$tmp_file" CAMERA_SERIAL_KEY "$camera_key"
    changed=true
  fi

  # Review L2 (SEC-AUTH-001): Der Next.js-Server reicht bei Admin-Aufrufen den Gate-Header an
  # INTERNAL_API_URL weiter - das Ziel muss intern sein. Ältere Hosts hatten die öffentliche Domain
  # eingetragen (Umgehung eines Login-Loops); deploy.sh bricht damit ab. Einmalig umstellen.
  local internal_api_url
  internal_api_url="$(env_file_value "$tmp_file" INTERNAL_API_URL)"
  if [ -n "$internal_api_url" ] && ! [[ "$internal_api_url" =~ ^http://(backend|localhost|127\.0\.0\.1)(:[0-9]+)?/?$ ]]; then
    grep -Ev "^[[:space:]]*(export[[:space:]]+)?INTERNAL_API_URL=" "$tmp_file" > "$tmp_file.next" || true
    mv "$tmp_file.next" "$tmp_file"
    printf "INTERNAL_API_URL='http://backend:8000'\n" >> "$tmp_file"
    notes+=("umgestellt: INTERNAL_API_URL ($internal_api_url -> http://backend:8000, muss intern sein)")
    changed=true
  fi

  # MAIN-OPS-005: Redis verlangt im Release-Stack ein Passwort (requirepass).
  if [ -z "$(env_file_value "$env_file" REDIS_PASSWORD)" ]; then
    command -v openssl > /dev/null 2>&1 || {
      rm -f "$tmp_file"
      umask "$umask_before"
      echo "openssl wird zum sicheren Erzeugen der Secrets benoetigt." >&2
      return 1
    }
    grep -Ev "^[[:space:]]*(export[[:space:]]+)?REDIS_PASSWORD=" "$tmp_file" > "$tmp_file.next" || true
    mv "$tmp_file.next" "$tmp_file"
    printf "REDIS_PASSWORD='%s'\n" "$(openssl rand -hex 32)" >> "$tmp_file"
    notes+=("ergaenzt: REDIS_PASSWORD (neu erzeugt)")
    changed=true
  fi

  # Nur Testumgebung: fester TOTP-Seed fuer die Demo-Konten und die Plattform-Admins
  # (backend/scripts/seed_test_tenant.py). Einmal erzeugt bleibt er, damit derselbe
  # Authenticator-Eintrag nach jedem Test-Deploy weiter funktioniert.
  if [ "$(env_file_value "$env_file" HOCX_ENVIRONMENT)" = test ] && [ -z "$(env_file_value "$tmp_file" DEMO_TOTP_SEED)" ]; then
    if ! command -v openssl > /dev/null 2>&1 || ! command -v base32 > /dev/null 2>&1; then
      rm -f "$tmp_file"
      umask "$umask_before"
      echo "openssl und base32 werden zum Erzeugen von DEMO_TOTP_SEED benoetigt." >&2
      return 1
    fi
    set_empty_env_placeholder "$tmp_file" DEMO_TOTP_SEED "$(openssl rand 20 | base32 | tr -d '=\n')"
    notes+=("ergaenzt: DEMO_TOTP_SEED (neu erzeugt, nur Testumgebung)")
    changed=true
  fi

  # MAIN-OPS-001: deploy.sh hat frueher HOCX_ENVIRONMENT='prod' (Host-Name) geschrieben. Die
  # Anwendung erkennt den Produktionsmodus am kanonischen Wert 'production' (Backend und Frontend
  # akzeptieren 'prod' zwar als Alias, die .env wird aber auf den kanonischen Wert gebracht).
  if [ "$(env_file_value "$env_file" HOCX_ENVIRONMENT)" = prod ]; then
    grep -Ev "^[[:space:]]*(export[[:space:]]+)?HOCX_ENVIRONMENT=" "$tmp_file" > "$tmp_file.next" || true
    mv "$tmp_file.next" "$tmp_file"
    printf "HOCX_ENVIRONMENT='production'\n" >> "$tmp_file"
    notes+=("geaendert: HOCX_ENVIRONMENT prod -> production")
    changed=true
  fi

  if [ "$changed" = true ]; then
    backup_file="$env_file.bak-$(date +%Y%m%d-%H%M%S)"
    cp -p "$env_file" "$backup_file"
    chmod 600 "$tmp_file" "$backup_file"
    mv "$tmp_file" "$env_file"
    echo "    .env auf aktuelles Schema migriert (Sicherung: $backup_file):"
    printf '      - %s\n' "${notes[@]}"
  else
    rm -f "$tmp_file"
  fi
  umask "$umask_before"
}
