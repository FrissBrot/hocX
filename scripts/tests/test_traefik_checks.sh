#!/usr/bin/env bash
# scripts/lib/traefik_checks.sh: Auswertung des Checks «Admin: Konsole ohne Anmeldung leitet zur
# Anmeldung» (1.10.2) mit nachgebildetem curl. Den echten Ablauf gegen Traefik, Admin-Frontend und
# Backend prüft scripts/e2e.sh admin-live (CI-Job admin-console-live).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=scripts/lib/traefik_checks.sh
source "$REPO_DIR/scripts/lib/traefik_checks.sh"

CURL_RESULT=""
CURL_EXIT=0
# Nachgebildetes curl: gibt das --write-out-Ergebnis aus
curl() {
  printf '%s' "$CURL_RESULT"
  return "$CURL_EXIT"
}

expect() {
  local want="$1" description="$2" got=0
  probe_admin_console_redirect "https://admin.example.test:8443/admin" 2> /dev/null || got=1
  if [ "$got" != "$want" ]; then
    echo "FEHLER: $description (Ergebnis $got, erwartet $want)" >&2
    exit 1
  fi
  echo "ok: $description"
}

CURL_RESULT="307 https://admin.example.test:8443/admin/login"; expect 0 "307 auf /admin/login"
CURL_RESULT="308 https://admin.example.test/admin/login?next=%2Fadmin"; expect 0 "308 auf /admin/login mit Query"
CURL_RESULT="200 "; expect 1 "200 (Fehlerseite statt Weiterleitung, Prod-Fehler 1.10.0)"
CURL_RESULT="500 "; expect 1 "500"
CURL_RESULT="404 "; expect 1 "404 (Admin-Router fehlt)"
CURL_RESULT="307 https://admin.example.test:8443/login"; expect 1 "Weiterleitung auf die Mandanten-Anmeldung"
CURL_RESULT="307 https://admin.example.test:8443/admin/login-evil"; expect 1 "anderer Pfad"
CURL_RESULT="503 "; expect 1 "503 Wartungsseite"
CURL_RESULT="000 "; CURL_EXIT=7; expect 1 "nicht erreichbar"
CURL_EXIT=0

# Der Check hängt in traefik_route_checks direkt nach «Admin: API»
# shellcheck disable=SC2016  # literales $admin im gesuchten Text
grep -q '_traefik_check "Admin: Konsole ohne Anmeldung leitet zur Anmeldung" probe_admin_console_redirect "\$admin/admin"' \
  "$REPO_DIR/scripts/lib/traefik_checks.sh"
echo "test_traefik_checks: ok"
