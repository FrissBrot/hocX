#!/usr/bin/env bash
# Security-Audit M22/G-06: deploy.sh prüft neben der Image-Signatur die signierte CycloneDX-SBOM.
# Pflicht ab v1.9.1; ältere Releases (Rollback) und Testkandidaten kommen ohne SBOM nur mit Hinweis
# durch. Cosign wird durch ein Stub-Skript ersetzt (Ergebnis über FAKE_COSIGN_RESULT).
set -euo pipefail
cd "$(dirname "$0")/../.."
REPO="$PWD"
fail() { echo "FEHLER: $*" >&2; exit 1; }

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cat > "$work/cosign" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_COSIGN_LOG"
exit "${FAKE_COSIGN_RESULT:-0}"
STUB
chmod +x "$work/cosign"
export FAKE_COSIGN_LOG="$work/calls"

run() {
  local version="$1" result="$2"
  FAKE_COSIGN_RESULT="$result" bash -c "
    set -euo pipefail
    source '$REPO/scripts/lib/cosign.sh'
    COSIGN_BIN='$work/cosign'
    verify_sbom_attestation 'ghcr.io/x/hocx-backend@sha256:abc' '(?i)^https://github.com/x/hocx/.+@refs/heads/main\$' '$version' backend
  " > "$work/out" 2>&1
}

run v1.9.1 0 || fail "gültige SBOM in v1.9.1 abgelehnt"
grep -q -- "verify-attestation ghcr.io/x/hocx-backend@sha256:abc --type cyclonedx" "$work/calls" || fail "cosign verify-attestation nicht mit Digest und Typ cyclonedx aufgerufen"
grep -q -- "--certificate-oidc-issuer https://token.actions.githubusercontent.com" "$work/calls" || fail "OIDC-Issuer fehlt"
run v1.9.1 1 && fail "fehlende SBOM in v1.9.1 akzeptiert"
run v1.10.0 1 && fail "fehlende SBOM in v1.10.0 akzeptiert"
run v2.0.0 1 && fail "fehlende SBOM in v2.0.0 akzeptiert"
run v1.9.0 1 || fail "Rollback auf v1.9.0 ohne SBOM abgelehnt"
grep -q "nur Signatur geprueft" "$work/out" || fail "kein Hinweis bei fehlender SBOM vor v1.9.1"
run v1.2.4 1 || fail "Rollback auf v1.2.4 ohne SBOM abgelehnt"
run test-20261201-abc1234-r120 1 || fail "Testkandidat ohne SBOM abgelehnt"
grep -qF "verify_sbom_attestation \"\$digest_ref\"" scripts/deploy.sh || fail "deploy.sh ruft verify_sbom_attestation nicht auf"
echo "sbom attestation: ok"
