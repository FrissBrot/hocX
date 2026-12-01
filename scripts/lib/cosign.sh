#!/usr/bin/env bash

# Installs the repository-pinned Cosign binary below .tools after verifying its
# published binary checksum. Callers set PROJECT_DIR and receive COSIGN_BIN.
COSIGN_VERSION="v3.0.2"
COSIGN_BIN=""

ensure_cosign() {
  local architecture asset checksum tools_dir temp_file

  case "$(uname -m)" in
    x86_64|amd64)
      architecture=amd64
      checksum=46dbdcb5467a3dfec2526923d0b3365e40c8d9dc00ec23d5aca3437449e8cbfd
      ;;
    aarch64|arm64)
      architecture=arm64
      checksum=17fd784737ca54d7d8a343c82da6c5d6dbdee971e66644d923d1b057fb97d7ed
      ;;
    *)
      echo "Keine gepinnte Cosign-Version fuer Architektur $(uname -m) hinterlegt." >&2
      return 1
      ;;
  esac

  tools_dir="$PROJECT_DIR/.tools"
  COSIGN_BIN="$tools_dir/cosign-${COSIGN_VERSION}-linux-${architecture}"
  if [ -x "$COSIGN_BIN" ] && printf '%s  %s\n' "$checksum" "$COSIGN_BIN" | sha256sum --check --status; then
    return
  fi

  for command in curl sha256sum install; do
    command -v "$command" > /dev/null 2>&1 || {
      echo "$command wird fuer die verifizierte Cosign-Installation benoetigt." >&2
      return 1
    }
  done
  mkdir -p "$tools_dir"
  chmod 700 "$tools_dir"
  asset="cosign-linux-${architecture}"
  temp_file="$(mktemp "$tools_dir/.cosign.tmp.XXXXXX")"
  trap 'rm -f "$temp_file"' RETURN
  echo "==> Installiere Cosign $COSIGN_VERSION lokal"
  curl --fail --silent --show-error --location \
    --proto '=https' --tlsv1.2 --retry 3 --connect-timeout 15 --max-time 300 \
    "https://github.com/sigstore/cosign/releases/download/${COSIGN_VERSION}/${asset}" \
    --output "$temp_file"
  printf '%s  %s\n' "$checksum" "$temp_file" | sha256sum --check --status || {
    echo "Pruefsumme des heruntergeladenen Cosign-Binaries stimmt nicht." >&2
    return 1
  }
  install -m 755 "$temp_file" "$COSIGN_BIN"
  rm -f "$temp_file"
  trap - RETURN
}

# Security-Audit M22/G-06: Ab v1.9.1 trägt jedes Release-Image eine signierte CycloneDX-SBOM
# (cosign attest in build-test-images.yml, gleiche Identität wie die Image-Signatur). Für diese
# Versionen ist sie Pflicht; ältere Releases (Rollback) und Testkandidaten (test-*) haben sie evtl.
# nicht - dort genügt die Signatur, fehlt die SBOM, gibt es nur einen Hinweis.
SBOM_REQUIRED_FROM="v1.9.1"

sbom_attestation_required() {
  local version="$1"
  [[ "$version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 1
  [ "$(printf '%s\n%s\n' "$SBOM_REQUIRED_FROM" "$version" | sort -V | head -n 1)" = "$SBOM_REQUIRED_FROM" ]
}

# verify_sbom_attestation <digest_ref> <identity_regexp> <version> <service>
verify_sbom_attestation() {
  local digest_ref="$1" identity_regexp="$2" version="$3" service="$4"
  if "$COSIGN_BIN" verify-attestation "$digest_ref" --type cyclonedx \
    --certificate-identity-regexp "$identity_regexp" \
    --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
    > /dev/null 2>&1; then
    echo "    $service: SBOM-Attestierung ok"
    return 0
  fi
  if sbom_attestation_required "$version"; then
    echo "Keine gueltige SBOM-Attestierung fuer $digest_ref (ab $SBOM_REQUIRED_FROM Pflicht)." >&2
    return 1
  fi
  echo "    $service: keine SBOM-Attestierung ($version vor $SBOM_REQUIRED_FROM oder Testkandidat) - nur Signatur geprueft"
}
