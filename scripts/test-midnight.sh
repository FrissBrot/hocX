#!/usr/bin/env bash
# Mitternachts-Prüflauf (1.19): Backend-Tests so laufen lassen, als wäre gerade 00:00-01:00/02:00 Zürich, wenn UTC
# noch den Vortag zeigt - zu jeder Tageszeit, unabhängig von der CI.
#
# Prozess (TZ) und alle DB-Sitzungen (PGTZ, libpq) laufen in einer Zone, deren Kalendertag gerade nicht der
# Schweizer ist: vor 12:00 Zürich Etc/GMT+12 (Vortag, wie UTC nach Mitternacht), sonst Etc/GMT-14 (Folgetag).
# Damit liefern date.today(), naive datetime.now(), current_date, now()::date und timestamptz::date in Tests UND
# Produktcode den falschen Tag; nur swiss_today() bzw. (now() AT TIME ZONE 'Europe/Zurich')::date bleibt richtig.
# Uhrzeit und Abstände bleiben echt (Tokens, Fristen, S3-Signaturen). Explizites UTC (datetime.now(UTC).date())
# deckt der Quelltext-Wächter in tests/test_midnight_timezone.py ab. conftest.py bricht ab, wenn das Fenster
# nicht greift.
#
# Aufruf aus dem Repo:
#   scripts/test-midnight.sh                     # Bereiche Finanzen/Partner/MWST/Rechnung/Zeit/Projekte/Termine/Todos
#   scripts/test-midnight.sh --all               # ganze Backend-Suite
#   scripts/test-midnight.sh tests/test_x.py ... # gezielt
#   MIDNIGHT_ZONE=Etc/GMT+12 scripts/test-midnight.sh   # Zone fest (muss gerade einen anderen Tag haben)
# Eigener Compose-Projektname, danach down -v. HOCX_TEST_WORKERS wie scripts/test.sh.
set -uo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT="${MIDNIGHT_PROJECT:-hocx-midnight-$$}"
DC=(docker compose -p "$PROJECT" -f "$REPO_DIR/docker-compose.tests.yml" --project-directory "$REPO_DIR" --profile tests)
AREAS='financ|invoice|vat|partner|payer|supplier|bank|dunning|credit|ledger|journal|accounting|budget|project|time|fine|fiscal|cash|dues|todo|event|calendar|caldav|dashboard|report|receipt|write_off|followup|handover|retention|expense|transfer|closed_year|payment|debit|swiss|midnight'

zone="${MIDNIGHT_ZONE:-}"
if [[ -z "$zone" ]]; then
  hour=$(TZ=Europe/Zurich date +%H)
  if (( 10#$hour < 12 )); then zone="Etc/GMT+12"; else zone="Etc/GMT-14"; fi
fi
if [[ "$(TZ="$zone" date +%F)" == "$(TZ=Europe/Zurich date +%F)" ]]; then
  echo "Zone $zone hat gerade denselben Tag wie Zürich - andere Zone wählen." >&2
  exit 2
fi

if [[ "${1:-}" == "--all" ]]; then
  files=(tests/)
elif (( $# > 0 )); then
  files=("$@")
else
  mapfile -t files < <(cd "$REPO_DIR/backend" && printf "%s\n" tests/test_*.py | grep -E "^tests/test_.*($AREAS)" | grep -v '^tests/test_migration')
fi

# Gleitende Aufnahmezeiten (Konvention 0083: exif_taken_at/capture_corrected_at halten die Kamerazeit als UTC-Wert,
# gelesen mit cast(.., Date) bzw. .replace(tzinfo=None) in der UTC-Sitzung der App): mit verschobener DB-Sitzungszone
# zeigen sie eine andere Uhrzeit - ein Artefakt dieses Laufs, kein Mitternachtsfehler. Diese Dateien laufen in einem
# zweiten Durchgang nur mit verschobener Prozesszone (date.today(), naive Zeiten), die DB-Sitzung bleibt UTC.
FLOATING_RE='tests/test_(capture_date_file|photo_capture_correction|capture_shift_autoalbums|files_overview|gallery_videos|submission_display_date|upload_history_channels|upload_precheck|cloud_import_jobs)\.py'
if [[ "${1:-}" == "--all" ]]; then
  mapfile -t floating < <(cd "$REPO_DIR/backend" && printf "%s\n" tests/test_*.py | grep -E "^($FLOATING_RE)$")
  files=(tests/)
  for f in "${floating[@]}"; do files+=("--ignore=$f"); done
else
  mapfile -t floating < <(printf '%s\n' "${files[@]}" | grep -E "^($FLOATING_RE)$")
  mapfile -t files < <(printf '%s\n' "${files[@]}" | grep -Ev "^($FLOATING_RE)$")
fi

echo "Mitternachtsfenster: Zone $zone ($(TZ="$zone" date '+%F %H:%M')) gegen Zürich ($(TZ=Europe/Zurich date '+%F %H:%M')), ${#files[@]} Pfad(e)"
# shellcheck disable=SC2329 # über trap EXIT aufgerufen
cleanup() { "${DC[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT

status=0
if (( ${#files[@]} > 0 )); then
  "${DC[@]}" run --rm --build \
    -e TZ="$zone" -e PGTZ="$zone" -e HOCX_TEST_MIDNIGHT_ZONE="$zone" \
    backend-test scripts/pytest-parallel.sh "${files[@]}" -q -rfE -p no:cacheprovider || status=$?
fi
if (( ${#floating[@]} > 0 )); then
  echo "Gleitzeit-Dateien (${#floating[@]}): nur Prozesszone verschoben"
  "${DC[@]}" run --rm \
    -e TZ="$zone" -e HOCX_TEST_MIDNIGHT_ZONE="$zone" -e HOCX_TEST_MIDNIGHT_DB=0 \
    backend-test scripts/pytest-parallel.sh "${floating[@]}" -q -rfE -p no:cacheprovider || status=$?
fi
exit "$status"
