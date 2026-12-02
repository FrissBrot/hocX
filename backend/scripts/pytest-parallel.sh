#!/usr/bin/env bash
# Backend-Suite parallel mit pytest-xdist, in zwei Durchgängen:
#   1. alles ausser Marker `serial` auf HOCX_TEST_WORKERS Workern (Standard: auto = Anzahl Kerne),
#      --dist loadfile (eine Datei bleibt auf einem Worker, Modul-Fixtures wie bisher). Jeder Worker
#      arbeitet auf einem eigenen Klon der migrierten Test-Datenbank (tests/_xdist_isolation.py).
#   2. Marker `serial` ohne xdist direkt auf der Vorlage-Datenbank (Tests, die Rollen anlegen oder
#      die Datenbank austauschen) - mit --cov-append, falls Coverage gemessen wird.
# Exit-Code 5 («keine Tests gesammelt») eines Durchgangs ist kein Fehler (z. B. ein CI-Shard ohne
# serielle Tests); nur wenn beide Durchgänge nichts finden, bleibt es bei 5.
#
# Aufruf aus backend/ (bzw. /app im Testcontainer), weitere Argumente gehen an beide Durchgänge:
#   scripts/pytest-parallel.sh                          # ganze Suite (tests/)
#   scripts/pytest-parallel.sh tests/ -q --cov=app       # mit Coverage
#   HOCX_TEST_WORKERS=4 scripts/pytest-parallel.sh tests/test_x.py tests/test_y.py
#   HOCX_TEST_SHARD=2/6 scripts/pytest-parallel.sh tests/ # CI-Shard (tests/_sharding.py)
# --junitxml=<datei>: der serielle Durchgang schreibt nach <datei ohne .xml>.serial.xml.
# Eigene -m/-n-Angaben sind nicht vorgesehen (die Durchgänge setzen sie selbst); für gezielte
# Läufe einzelner Tests einfach python3 -m pytest direkt aufrufen (seriell, wie bisher).
set -uo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 2

workers="${HOCX_TEST_WORKERS:-auto}"
args=("$@")
has_path=0
for arg in "${args[@]}"; do
  [[ "$arg" == tests* || "$arg" == ./tests* ]] && has_path=1
done
[[ $has_path -eq 1 ]] || args=(tests/ "${args[@]}")

serial_args=()
has_cov=0
for arg in "${args[@]}"; do
  case "$arg" in
    --junitxml=*)
      path="${arg#--junitxml=}"
      serial_args+=("--junitxml=${path%.xml}.serial.xml")
      ;;
    --cov|--cov=*) has_cov=1; serial_args+=("$arg") ;;
    *) serial_args+=("$arg") ;;
  esac
done
[[ $has_cov -eq 1 ]] && serial_args+=(--cov-append)

echo "== pytest-parallel: Durchgang 1/2 (parallel, -n ${workers}, ohne Marker serial)"
python3 -m pytest -n "$workers" --dist loadfile -m "not serial" "${args[@]}"
rc_parallel=$?

echo "== pytest-parallel: Durchgang 2/2 (seriell, Marker serial)"
python3 -m pytest -p no:xdist -m serial "${serial_args[@]}"
rc_serial=$?

if [[ $rc_parallel -eq 5 && $rc_serial -eq 5 ]]; then
  exit 5
fi
[[ $rc_parallel -eq 5 ]] && rc_parallel=0
[[ $rc_serial -eq 5 ]] && rc_serial=0
echo "== pytest-parallel: parallel exit=${rc_parallel}, seriell exit=${rc_serial}"
if [[ $rc_parallel -ne 0 ]]; then exit "$rc_parallel"; fi
exit "$rc_serial"
