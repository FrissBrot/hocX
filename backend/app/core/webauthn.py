from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

from app.core.base64url import b64url_decode, b64url_encode
from app.core.cbor import CborDecodeError, decode_cbor, decode_cbor_prefix


FLAG_USER_PRESENT = 0x01
FLAG_USER_VERIFIED = 0x04
# Backup-Flags (WebAuthn L3, B-04): BE = der Schlüssel darf synchronisiert werden (fest je Schlüssel),
# BS = er ist gerade synchronisiert/gesichert (kann sich ändern)
FLAG_BACKUP_ELIGIBLE = 0x08
FLAG_BACKUP_STATE = 0x10
FLAG_ATTESTED_CREDENTIAL_DATA = 0x40


class WebauthnError(ValueError):
    pass


class SignCountError(WebauthnError):
    """Zähler des Authenticators ist nicht gestiegen - Hinweis auf einen geklonten Schlüssel."""


@dataclass
class RegisteredCredential:
    credential_id: str
    public_key_pem: str
    sign_count: int
    aaguid: str | None
    transports: list[str]
    backup_eligible: bool = False
    backup_state: bool = False


@dataclass
class AssertionResult:
    credential_id: str
    sign_count: int
    backup_eligible: bool = False
    backup_state: bool = False


@dataclass
class ParsedAuthenticatorData:
    rp_id_hash: bytes
    flags: int
    sign_count: int
    credential_id: bytes | None = None
    credential_public_key: bytes | None = None
    aaguid: str | None = None


def generate_challenge() -> str:
    return b64url_encode(secrets.token_bytes(32))


def build_registration_options(
    *,
    rp_id: str,
    rp_name: str,
    user_id: int,
    user_name: str,
    display_name: str,
    challenge: str,
    exclude_credentials: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "challenge": challenge,
        "rp": {"name": rp_name, "id": rp_id},
        "user": {
            "id": b64url_encode(str(user_id).encode("utf-8")),
            "name": user_name,
            "displayName": display_name,
        },
        "pubKeyCredParams": [
            {"type": "public-key", "alg": -7},
            {"type": "public-key", "alg": -257},
        ],
        "timeout": 60_000,
        "attestation": "none",
        "authenticatorSelection": {
            "residentKey": "preferred",
            "userVerification": "required",
        },
        "excludeCredentials": exclude_credentials or [],
    }


def build_assertion_options(
    *,
    challenge: str,
    rp_id: str,
    allow_credentials: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "challenge": challenge,
        "rpId": rp_id,
        "timeout": 60_000,
        "userVerification": "required",
        "allowCredentials": allow_credentials,
    }


def parse_authenticator_data(data: bytes) -> ParsedAuthenticatorData:
    if len(data) < 37:
        raise WebauthnError("Authenticator data is too short")

    rp_id_hash = data[:32]
    flags = data[32]
    sign_count = int.from_bytes(data[33:37], "big")
    parsed = ParsedAuthenticatorData(rp_id_hash=rp_id_hash, flags=flags, sign_count=sign_count)

    if flags & FLAG_ATTESTED_CREDENTIAL_DATA:
        if len(data) < 55:
            raise WebauthnError("Authenticator data is missing attested credential data")
        cursor = 37
        aaguid = data[cursor : cursor + 16]
        cursor += 16
        credential_id_length = int.from_bytes(data[cursor : cursor + 2], "big")
        cursor += 2
        credential_id = data[cursor : cursor + credential_id_length]
        cursor += credential_id_length
        try:
            credential_public_key, consumed = decode_cbor_prefix(data[cursor:])
        except CborDecodeError as exc:
            # A malformed/attacker-crafted CBOR payload here must reach the caller as the
            # same clean 400 every other malformed-input case in this module produces, not
            # as an unclassified 500 (audit finding, 2026-08-25).
            raise WebauthnError("Credential public key is malformed") from exc
        if not isinstance(credential_public_key, dict):
            raise WebauthnError("Credential public key is malformed")
        parsed.credential_id = credential_id
        parsed.credential_public_key = data[cursor : cursor + consumed]
        parsed.aaguid = aaguid.hex()
    return parsed


def _verify_flags(flags: int) -> tuple[bool, bool]:
    """Anwesenheit und Verifizierung verlangen, Backup-Flags prüfen (B-04). Liefert (BE, BS).
    BS ohne BE widerspricht der Spezifikation (WebAuthn L3 6.1.3) und wird abgelehnt."""
    if not (flags & FLAG_USER_PRESENT):
        raise WebauthnError("Authenticator did not confirm user presence")
    if not (flags & FLAG_USER_VERIFIED):
        raise WebauthnError("Authenticator did not confirm user verification")
    backup_eligible = bool(flags & FLAG_BACKUP_ELIGIBLE)
    backup_state = bool(flags & FLAG_BACKUP_STATE)
    if backup_state and not backup_eligible:
        raise WebauthnError("Authenticator reports a backup without backup eligibility")
    return backup_eligible, backup_state


def register_credential(
    payload: dict[str, Any],
    *,
    expected_challenge: str,
    expected_origin: str,
    expected_rp_id: str,
) -> RegisteredCredential:
    response = payload.get("response") or {}
    client_data_raw = _require_b64(response, "clientDataJSON")
    attestation_object = _require_b64(response, "attestationObject")
    client_data = _parse_client_data(client_data_raw, expected_type="webauthn.create")
    _verify_client_data(client_data, expected_challenge=expected_challenge, expected_origin=expected_origin)

    try:
        attestation = decode_cbor(attestation_object)
    except CborDecodeError as exc:
        raise WebauthnError("Attestation object is malformed") from exc
    if not isinstance(attestation, dict):
        raise WebauthnError("Attestation object is malformed")
    auth_data = attestation.get("authData")
    if not isinstance(auth_data, bytes):
        raise WebauthnError("Attestation object is missing authenticator data")

    parsed = parse_authenticator_data(auth_data)
    _verify_rp_id_hash(parsed.rp_id_hash, expected_rp_id)
    backup_eligible, backup_state = _verify_flags(parsed.flags)
    if parsed.credential_id is None or parsed.credential_public_key is None:
        raise WebauthnError("Attestation is missing credential data")

    raw_id = payload.get("rawId") or payload.get("id")
    if raw_id and b64url_encode(parsed.credential_id) != raw_id:
        raise WebauthnError("Credential id does not match authenticator data")

    public_key = _cose_public_key_to_pem(parsed.credential_public_key)
    raw_transports = response.get("transports") or []
    transports = [str(item) for item in raw_transports if isinstance(item, str)] if isinstance(raw_transports, list) else []
    return RegisteredCredential(
        credential_id=b64url_encode(parsed.credential_id),
        public_key_pem=public_key,
        sign_count=parsed.sign_count,
        aaguid=parsed.aaguid,
        transports=transports,
        backup_eligible=backup_eligible,
        backup_state=backup_state,
    )


def verify_assertion(
    payload: dict[str, Any],
    *,
    expected_challenge: str,
    expected_origin: str,
    expected_rp_id: str,
    public_key_pem: str,
    stored_sign_count: int,
    expected_credential_id: str,
    stored_backup_eligible: bool | None = None,
) -> AssertionResult:
    """Prüft eine Passkey-Anmeldung. ``stored_backup_eligible``: beim Einrichten gespeichertes
    BE-Flag (None = unbekannt, Faktor von vor 1.15) - BE ist je Schlüssel fest, eine Abweichung
    ist ein anderer bzw. manipulierter Authenticator (B-04)."""
    response = payload.get("response") or {}
    client_data_raw = _require_b64(response, "clientDataJSON")
    auth_data = _require_b64(response, "authenticatorData")
    signature = _require_b64(response, "signature")

    client_data = _parse_client_data(client_data_raw, expected_type="webauthn.get")
    _verify_client_data(client_data, expected_challenge=expected_challenge, expected_origin=expected_origin)

    parsed = parse_authenticator_data(auth_data)
    _verify_rp_id_hash(parsed.rp_id_hash, expected_rp_id)
    backup_eligible, backup_state = _verify_flags(parsed.flags)
    if stored_backup_eligible is not None and stored_backup_eligible != backup_eligible:
        raise WebauthnError("Backup eligibility of the credential changed")

    raw_id = payload.get("rawId") or payload.get("id")
    if raw_id != expected_credential_id:
        raise WebauthnError("Unexpected credential id")

    signed_data = auth_data + hashlib.sha256(client_data_raw).digest()
    public_key = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
    try:
        if isinstance(public_key, ec.EllipticCurvePublicKey):
            public_key.verify(signature, signed_data, ec.ECDSA(hashes.SHA256()))
        elif isinstance(public_key, rsa.RSAPublicKey):
            public_key.verify(signature, signed_data, padding.PKCS1v15(), hashes.SHA256())
        else:
            raise WebauthnError("Unsupported public key type")
    except InvalidSignature as exc:
        raise WebauthnError("Passkey signature verification failed") from exc

    # WebAuthn L3 7.2 (B-04): sobald einer der beiden Zähler nicht 0 ist, muss der neue grösser
    # sein. Bisher wurde nur geprüft, wenn beide > 0 waren - ein Klon, der 0 meldet, fiel durch.
    # Synchronisierte Passkeys melden immer 0 (beide 0: keine Aussage, zulässig).
    if (stored_sign_count > 0 or parsed.sign_count > 0) and parsed.sign_count <= stored_sign_count:
        raise SignCountError("Passkey sign counter did not increase")

    return AssertionResult(
        credential_id=expected_credential_id, sign_count=parsed.sign_count,
        backup_eligible=backup_eligible, backup_state=backup_state,
    )


def _require_text(data: Any, key: str) -> str:
    # data stammt aus dem Request-Body: kein Objekt (z. B. "response": "x") ist ein Eingabefehler
    value = data.get(key) if isinstance(data, dict) else None
    if not isinstance(value, str) or not value:
        raise WebauthnError(f"Missing WebAuthn field '{key}'")
    return value


def _require_b64(data: Any, key: str) -> bytes:
    """Base64url-Feld der Passkey-Antwort; ungültiges Base64 (binascii.Error, nicht-ASCII) ist
    ein Eingabefehler wie jeder andere (WebauthnError -> 400/401 statt 500)."""
    try:
        return b64url_decode(_require_text(data, key))
    except WebauthnError:
        raise
    except ValueError as exc:
        raise WebauthnError(f"WebAuthn field '{key}' is not valid base64url") from exc


# clientDataJSON echter Authenticatoren ist wenige hundert Bytes gross
_CLIENT_DATA_MAX_BYTES = 8192


def _parse_client_data(raw: bytes, *, expected_type: str) -> dict[str, Any]:
    if len(raw) > _CLIENT_DATA_MAX_BYTES:
        raise WebauthnError("Client data is too large")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        # ValueError deckt JSONDecodeError, UnicodeDecodeError und zu lange Ganzzahlen ab;
        # RecursionError tief verschachtelte Listen - beides Eingabefehler, kein 500.
        raise WebauthnError("Client data is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise WebauthnError("Client data is not a JSON object")
    if parsed.get("type") != expected_type:
        raise WebauthnError(f"Unexpected WebAuthn ceremony type '{parsed.get('type')}'")
    return parsed


def _verify_client_data(client_data: dict[str, Any], *, expected_challenge: str, expected_origin: str) -> None:
    if client_data.get("challenge") != expected_challenge:
        raise WebauthnError("WebAuthn challenge does not match")
    if client_data.get("origin") != expected_origin:
        raise WebauthnError("WebAuthn origin does not match")
    # B-04: Zeremonie aus einem fremden iframe (crossOrigin) bzw. mit topOrigin nie annehmen -
    # hocX bettet die Anmeldung nirgends ein
    if client_data.get("crossOrigin") not in (None, False) or "topOrigin" in client_data:
        raise WebauthnError("WebAuthn cross-origin ceremony is not allowed")


def _verify_rp_id_hash(rp_id_hash: bytes, expected_rp_id: str) -> None:
    expected = hashlib.sha256(expected_rp_id.encode("utf-8")).digest()
    if rp_id_hash != expected:
        raise WebauthnError("WebAuthn rpId hash does not match")


def _cose_public_key_to_pem(cose_raw: bytes) -> str:
    try:
        cose = decode_cbor(cose_raw)
    except CborDecodeError as exc:
        raise WebauthnError("Credential public key CBOR is malformed") from exc
    if not isinstance(cose, dict):
        raise WebauthnError("Credential public key CBOR is malformed")

    kty = cose.get(1)
    alg = cose.get(3)
    # Nur die angebotenen Verfahren (pubKeyCredParams: ES256 = -7, RS256 = -257) und Kurve P-256;
    # RSA-Schlüssel 2048-4096 Bit (Auth-Audit 2026-11-20, SEC-AUTH-020).
    if kty == 2 and (alg != -7 or cose.get(-1) != 1):
        raise WebauthnError("Unsupported elliptic-curve credential (only ES256 / P-256)")
    if kty == 3 and alg != -257:
        raise WebauthnError("Unsupported RSA credential (only RS256)")
    if kty == 2:
        x = cose.get(-2)
        y = cose.get(-3)
        if not isinstance(x, bytes) or not isinstance(y, bytes):
            raise WebauthnError("Elliptic-curve credential key is malformed")
        curve = ec.SECP256R1()
        numbers = ec.EllipticCurvePublicNumbers(int.from_bytes(x, "big"), int.from_bytes(y, "big"), curve)
        try:
            public_key = numbers.public_key()
        except ValueError as exc:  # Punkt nicht auf der Kurve
            raise WebauthnError("Credential public key is invalid") from exc
    elif kty == 3:
        n = cose.get(-1)
        e = cose.get(-2)
        if not isinstance(n, bytes) or not isinstance(e, bytes):
            raise WebauthnError("RSA credential key is malformed")
        if not 2048 <= len(n) * 8 <= 4096:
            raise WebauthnError("RSA credential key size not allowed")
        numbers = rsa.RSAPublicNumbers(int.from_bytes(e, "big"), int.from_bytes(n, "big"))
        try:
            public_key = numbers.public_key()
        except ValueError as exc:  # z. B. Exponent < 3
            raise WebauthnError("Credential public key is invalid") from exc
    else:
        raise WebauthnError(f"Unsupported COSE key type {kty}")

    return public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")


def passkey_factor_fields(registered: RegisteredCredential, *, rp_id: str) -> dict[str, Any]:
    """The RegisteredCredential -> UserMfaFactor column mapping shared by every place that
    creates a passkey MFA factor - tenant-user self-service enrollment (mfa_service.py) and
    platform-admin self-service enrollment (admin_mfa_service.py) used to each hand-write
    this same 7-field mapping independently (audit fix, 2026-09-17: a future field added
    here, e.g. for passkey-sync/backup-eligibility detection, could easily land in one
    service's copy and be silently missing for the other's - platform admins are the
    highest-privilege accounts in this system, so that's not a safe gap to leave).

    Returns a plain field dict rather than constructing UserMfaFactor itself - this module
    is deliberately model/ORM-agnostic (pure WebAuthn protocol/crypto logic, no
    app.models or database import anywhere in it) - so callers spread this into their own
    UserMfaFactor(...) call alongside whichever owner-specific fields differ between them
    (user_id vs. platform_admin_id, the label)."""
    return {
        "factor_type": "webauthn",
        "webauthn_credential_id": registered.credential_id,
        "webauthn_public_key_pem": registered.public_key_pem,
        "webauthn_sign_count": registered.sign_count,
        "webauthn_aaguid": registered.aaguid,
        "webauthn_rp_id": rp_id,
        "webauthn_transports_json": registered.transports,
        "webauthn_backup_eligible": registered.backup_eligible,
        "webauthn_backup_state": registered.backup_state,
        "last_used_at": datetime.now(UTC),
    }
