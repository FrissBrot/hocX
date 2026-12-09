#!/usr/bin/env bash
# Weitere Backup-Ziele (1.14, H-08): Prüfung der .env (validate_backup_targets), freie Zielnummer und
# Variablennamen des geführten Restores je Ziel (restore_backup_var). Meldungen nennen nie Werte.
# shellcheck disable=SC2034  # Variablen werden von den geladenen Funktionen gelesen
set -euo pipefail
cd "$(dirname "$0")/../.."
fail() { echo "FEHLER: $*" >&2; exit 1; }

# shellcheck source=scripts/lib/backup_targets.sh
source scripts/lib/backup_targets.sh
# shellcheck source=scripts/lib/restore_from_backup.sh
source scripts/lib/restore_from_backup.sh

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

reset() {
  BACKUP_ENABLED=true
  BACKUP_STORAGEBOX_HOST=u1.your-storagebox.de
  BACKUP_STORAGEBOX_USER=u1
  for n in 2 3; do
    for key in ENABLED HOST USER PORT PASSPHRASE SSH_KEY_PATH KNOWN_HOSTS_PATH SSH_HOST_FINGERPRINT REPOSITORY_ID; do
      unset "BACKUP_TARGET${n}_${key}"
    done
  done
}
target2() {
  BACKUP_TARGET2_ENABLED=true
  BACKUP_TARGET2_HOST=u2.your-storagebox.de
  BACKUP_TARGET2_USER=u2
  BACKUP_TARGET2_PASSPHRASE="geheim-$RANDOM-passphrase"
  BACKUP_TARGET2_SSH_KEY_PATH=/home/deploy/.hocx-backup/target2/id_backup
  BACKUP_TARGET2_KNOWN_HOSTS_PATH=/home/deploy/.hocx-backup/target2/known_hosts
}

reset; validate_backup_targets || fail "ohne weitere Ziele abgelehnt"
reset; target2; validate_backup_targets || fail "vollständiges Ziel 2 abgelehnt"
[ "$(backup_target_next_free)" = 3 ] || fail "nächste freie Nummer sollte 3 sein"

reset; target2; BACKUP_TARGET2_PASSPHRASE=""
validate_backup_targets 2> "$work/err" && fail "Ziel 2 ohne Passphrase akzeptiert"
grep -q "BACKUP_TARGET2_PASSPHRASE fehlt" "$work/err" || fail "Meldung nennt die Variable nicht"

reset; target2; BACKUP_TARGET2_KNOWN_HOSTS_PATH=""
validate_backup_targets 2> /dev/null && fail "Ziel 2 ohne gepinnten Host-Key akzeptiert"
BACKUP_TARGET2_SSH_HOST_FINGERPRINT="SHA256:abc"; validate_backup_targets || fail "Fingerabdruck statt known_hosts abgelehnt"

reset; target2; BACKUP_TARGET2_HOST="$BACKUP_STORAGEBOX_HOST"; BACKUP_TARGET2_USER="$BACKUP_STORAGEBOX_USER"
validate_backup_targets 2> /dev/null && fail "Ziel 2 = Ziel 1 akzeptiert (kein zweiter Ort)"

reset; target2; BACKUP_TARGET2_REPOSITORY_ID="kurz"
validate_backup_targets 2> "$work/err" && fail "ungültige Repository-ID akzeptiert"
reset; target2; BACKUP_TARGET2_HOST='host;rm -rf /'
validate_backup_targets 2> "$work/err" && fail "ungültiger Host akzeptiert"
grep -q 'rm -rf' "$work/err" && fail "Meldung enthält den Wert"

reset; target2; BACKUP_TARGET2_PASSPHRASE=""; BACKUP_TARGET2_ENABLED=false
validate_backup_targets || fail "ausgeschaltetes Ziel geprüft"

# Variablennamen des geführten Restores
RESTORE_BACKUP_TARGET=1
[ "$(restore_backup_var HOST)" = BACKUP_STORAGEBOX_HOST ] || fail "Ziel 1 HOST"
[ "$(restore_backup_var PASSPHRASE)" = BACKUP_PASSPHRASE ] || fail "Ziel 1 PASSPHRASE"
RESTORE_BACKUP_TARGET=2
[ "$(restore_backup_var HOST)" = BACKUP_TARGET2_HOST ] || fail "Ziel 2 HOST"
[ "$(restore_backup_var KNOWN_HOSTS_PATH)" = BACKUP_TARGET2_KNOWN_HOSTS_PATH ] || fail "Ziel 2 KNOWN_HOSTS_PATH"
echo "backup targets: ok"
