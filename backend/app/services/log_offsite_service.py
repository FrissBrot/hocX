"""Laufende, signierte Kopie der Siegel ausserhalb des Servers (1.20, Register TM-06).

Die Hash-Kette (``log_chain_service``, Migration 0950) macht Änderungen an Audit-Log,
Anmeldeereignissen und Vorfall-Zeitleisten sichtbar - solange niemand die ganze Kette mit
Eigentümerrechten neu berechnet. Dagegen helfen nur Anker ausserhalb des Servers. Bisher: Kopf-Hash
im Backup-Manifest und täglich per Mail. Neu: **jedes Siegel** geht wenige Minuten nach dem
Versiegeln an ein S3-kompatibles Ziel des Betreibers, **signiert** mit einem Ed25519-Schlüssel.

- Job ``log_offsite_export`` (job-worker, alle ``log_offsite_interval_minutes``): je Tabelle die noch
  nicht kopierten Siegel (``log_seal`` mit ``seq`` > ``log_offsite_state.exported_seq``) als ein
  Objekt ``<prefix>/<tabelle>/<bis:012d>-<von:012d>-<hash16>.json``. Inhalt: Siegel-Felder (Bereich,
  Anzahl, Digest, Vorgänger-Hash, Siegel-Hash, Zeitpunkte) - **keine Protokollinhalte und keine
  Personendaten** (Datenminimierung: eine Löschung oder Anonymisierung in hocX müsste sonst auch im
  Fremdziel nachgezogen werden; die Inhalte liegen verschlüsselt in den Backups). Der Objektname
  enthält den Hash des letzten Siegels: weil jeder Siegel-Hash seinen Vorgänger einschliesst, steht er
  für die ganze Kette bis dahin. Vorhandene Objekte werden nie überschrieben (nach einem Restore
  entstehen Objekte mit anderem Hash daneben; das Restore-Siegel erklärt den Zweig).
- Signatur: Ed25519 über die kanonische JSON-Form des Objekts ohne ``signature``
  (``json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)``, UTF-8). ``key_id`` =
  erste 16 Hex-Zeichen von SHA-256 über den öffentlichen Schlüssel. Den öffentlichen Schlüssel notiert
  der Betreiber getrennt (``python -m app.log_offsite_cli public-key``, Notfallmappe).
- Anschluss vor jedem Export (Security-Review 1.20): das zuletzt kopierte Objekt wird aus dem Ziel
  gelesen und geprüft (Signatur, gleiche Siegelnummer); die Datenbank muss dieses Siegel unverändert
  haben und die neuen Siegel müssen daran anschliessen. Sonst wird nichts kopiert, sondern gemeldet
  (Vorfall und Meldung an die Owner, Systemstatus ``log_offsite`` rot). Eine neu berechnete Kette fällt
  so beim nächsten Lauf auf. Ein Restore-Siegel dazwischen gilt als ``branch`` (gelb, nie still ok).
- Abgleich zusätzlich einmal je ``log_offsite_compare_hours`` auch ohne neue Siegel.
- Prüfung mit dem notierten öffentlichen Schlüssel: ``python -m app.log_offsite_cli verify --public-key
  <hex>`` (alle Objekte, Signaturen, Verkettung, Lücken, überschriebene Versionen, Datenbank).

Grenzen: der Signaturschlüssel liegt auf dem Server. Wer den Server übernimmt, kann ab dann falsch
signieren und den Job samt Zustand (``log_offsite_state``) und Meldungen unterdrücken; Objekte legt
hocX nur an (``If-None-Match``), ob sie danach unveränderlich bleiben, hängt an der Einrichtung des
Ziels (Object Lock, Versionierung, Zugang ohne Löschen/Überschreiben - Betreiberschritt). Darum ist der
Abgleich mit dem notierten Schlüssel (``verify``) der eigentliche Anker. Siegel der letzten Minuten
fehlen bis zum nächsten Lauf im Ziel.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings

_logger = logging.getLogger(__name__)

FORMAT = "hocx-log-seals-v1"
TABLES = ("audit_log", "auth_event", "security_incident_activity")
# Höchstens so viele Siegel je Objekt (Altbestand nach dem Update in grösseren Stücken)
BATCH_SEALS = 1000
# Höchstens so viele Objekte je Tabelle und Lauf (der nächste Lauf macht weiter)
MAX_OBJECTS_PER_TICK = 20
_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
_SEAL_FIELDS = (
    "seq", "kind", "row_count", "min_row_id", "max_row_id", "first_at", "last_at", "digest", "prev_hash", "seal_hash",
    "created_at", "info",
)


class OffsiteError(RuntimeError):
    """Ziel nicht erreichbar, Objekt unlesbar o. Ä. - ``code`` landet im Zustand (keine Details)."""

    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(message or code)
        self.code = code


# ── Schlüssel ─────────────────────────────────────────────────────────────────────────────────


def valid_signing_key(value: str) -> bool:
    return bool(_HEX64.match(value or ""))


def _private_key(raw: str | None = None):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    value = (raw if raw is not None else settings.log_signing_key).strip()
    if not valid_signing_key(value):
        raise OffsiteError("signing_key_invalid", "LOG_SIGNING_KEY fehlt oder ist keine 64 Hex-Zeichen lang")
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(value))


def _public_raw(private) -> bytes:
    from cryptography.hazmat.primitives import serialization

    return private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def key_id_for(public_raw: bytes) -> str:
    return hashlib.sha256(public_raw).hexdigest()[:16]


def public_key_hex(raw: str | None = None) -> str:
    return _public_raw(_private_key(raw)).hex()


def canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign_envelope(payload: dict[str, Any], *, raw_key: str | None = None) -> dict[str, Any]:
    private = _private_key(raw_key)
    body = dict(payload)
    body["key_id"] = key_id_for(_public_raw(private))
    body.pop("signature", None)
    body["signature"] = base64.b64encode(private.sign(canonical(body))).decode("ascii")
    return body


def verify_envelope(envelope: dict[str, Any], public_hex: str) -> bool:
    """Signatur mit dem angegebenen öffentlichen Schlüssel (64 Hex) prüfen."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not isinstance(envelope, dict) or not _HEX64.match(public_hex or ""):
        return False
    signature = envelope.get("signature")
    if not isinstance(signature, str):
        return False
    body = {k: v for k, v in envelope.items() if k != "signature"}
    public_raw = bytes.fromhex(public_hex)
    if body.get("key_id") != key_id_for(public_raw):
        return False
    try:
        Ed25519PublicKey.from_public_bytes(public_raw).verify(base64.b64decode(signature, validate=True), canonical(body))
    except (InvalidSignature, ValueError):
        return False
    return True


# ── Ziel ──────────────────────────────────────────────────────────────────────────────────────


def configured() -> bool:
    return bool(
        settings.log_offsite_endpoint.strip() and settings.log_offsite_bucket.strip()
        and settings.log_offsite_access_key and settings.log_offsite_secret_key
    )


def target_named() -> bool:
    """Ziel eingetragen (nicht geheime Werte) - für den Systemstatus im Backend, das den Zugang nicht hat."""
    return bool(settings.log_offsite_endpoint.strip() and settings.log_offsite_bucket.strip())


def _prefix() -> str:
    return settings.log_offsite_prefix.strip().strip("/") or "hocx-log-seals"


def object_key(table: str, from_seq: int, to_seq: int, last_hash: str) -> str:
    return f"{_prefix()}/{table}/{to_seq:012d}-{from_seq:012d}-{last_hash[:16]}.json"


@dataclass
class Target:
    client: Any
    bucket: str

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            status = (exc.response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
            if status == 404 or (exc.response.get("Error") or {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise
        return True

    def put(self, key: str, body: bytes) -> bool:
        """Nur anlegen, nie überschreiben (Security-Review 1.20). False, wenn der Schlüssel schon existiert.
        Zuerst HEAD (manche S3-kompatiblen Ziele, z. B. Garage, ignorieren ``If-None-Match`` still), dann
        ``If-None-Match: *`` für Ziele, die bedingtes Schreiben können (dort atomar). Ob kopierte Objekte
        unveränderlich bleiben, hängt an der Einrichtung des Ziels (Object Lock, Bucket-Policy)."""
        from botocore.exceptions import ClientError

        if self.exists(key):
            return False
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType="application/json", IfNoneMatch="*")
            return True
        except ClientError as exc:
            code = str((exc.response.get("Error") or {}).get("Code") or "")
            status = (exc.response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
            if code in ("PreconditionFailed", "ConditionalRequestConflict") or status in (409, 412):
                return False
            if code not in ("NotImplemented", "InvalidArgument") and status != 501:
                raise
        self.client.put_object(Bucket=self.bucket, Key=key, Body=body, ContentType="application/json")
        return True

    def versions(self, key: str) -> int | None:
        """Anzahl Versionen eines Objekts (None, wenn das Ziel keine Versionierung kennt)."""
        try:
            response = self.client.list_object_versions(Bucket=self.bucket, Prefix=key)
        except Exception:  # noqa: BLE001 - Ziel ohne Versionierung: Prüfung entfällt (in verify ausgewiesen)
            return None
        return sum(1 for item in response.get("Versions") or [] if item.get("Key") == key)

    def get(self, key: str) -> bytes | None:
        from botocore.exceptions import ClientError

        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if (exc.response.get("Error") or {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return response["Body"].read()

    def keys(self, prefix: str) -> list[str]:
        found: list[str] = []
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            found.extend(item["Key"] for item in page.get("Contents") or [])
        return sorted(found)


def target() -> Target:
    """S3-Client für das Ziel aus .env (Betreiber, nicht Adminportal: eine übernommene Admin-Sitzung
    soll die Kopie nicht umleiten können - wie bei den Backup-Zielen)."""
    import boto3
    from botocore.config import Config

    if not configured():
        raise OffsiteError("not_configured")
    addressing = settings.log_offsite_addressing_style
    client = boto3.session.Session().client(
        "s3",
        endpoint_url=settings.log_offsite_endpoint.strip(),
        region_name=settings.log_offsite_region.strip() or "us-east-1",
        aws_access_key_id=settings.log_offsite_access_key,
        aws_secret_access_key=settings.log_offsite_secret_key,
        config=Config(
            connect_timeout=10, read_timeout=30, retries={"mode": "standard", "max_attempts": 3},
            s3={"addressing_style": addressing}, signature_version="s3v4",
            request_checksum_calculation="when_required", response_checksum_validation="when_required",
        ),
    )
    return Target(client=client, bucket=settings.log_offsite_bucket.strip())


# ── Export ────────────────────────────────────────────────────────────────────────────────────


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def _seal_rows(db: Session, table: str, after_seq: int, limit: int) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT seq, kind, row_count, min_row_id, max_row_id, first_at, last_at, digest, prev_hash, seal_hash, created_at, info "
            "FROM log_seal WHERE table_name = :t AND seq > :after ORDER BY seq LIMIT :limit"
        ),
        {"t": table, "after": after_seq, "limit": limit},
    ).mappings().all()
    return [{field: _iso(row[field]) for field in _SEAL_FIELDS} for row in rows]


def build_envelope(table: str, seals: list[dict[str, Any]], *, now: datetime, raw_key: str | None = None) -> dict[str, Any]:
    payload = {
        "format": FORMAT, "table": table, "from_seq": seals[0]["seq"], "to_seq": seals[-1]["seq"],
        "exported_at": now.isoformat(), "seals": seals,
    }
    return sign_envelope(payload, raw_key=raw_key)


def _state(db: Session) -> dict[str, dict[str, Any]]:
    rows = db.execute(text("SELECT * FROM log_offsite_state")).mappings().all()
    return {row["table_name"]: dict(row) for row in rows}


def _set_error(db: Session, table: str, code: str) -> None:
    db.execute(
        text("UPDATE log_offsite_state SET error_code = :code, error_at = now(), updated_at = now() WHERE table_name = :t"),
        {"code": code[:60], "t": table},
    )
    db.commit()


def _load_anchor(store: Target, key: str, *, recorded_key_id: str | None) -> tuple[str, dict[str, Any] | None]:
    """Zuletzt kopiertes Objekt aus dem Ziel (der Anker liegt dort, nicht in der Datenbank).
    Ergebnis: (Zustand, Objekt). ``skipped`` nur für eine echte Rotation des Signaturschlüssels: das
    Objekt trägt den beim Export notierten key_id, der sich vom aktuellen unterscheidet."""
    body = store.get(key)
    if body is None:
        return "missing", None
    try:
        envelope = json.loads(body)
    except ValueError:
        return "bad_signature", None
    if not isinstance(envelope, dict):
        return "bad_signature", None
    current_public = public_key_hex()
    current_kid = key_id_for(bytes.fromhex(current_public))
    if envelope.get("key_id") != current_kid:
        rotated = recorded_key_id is not None and envelope.get("key_id") == recorded_key_id and recorded_key_id != current_kid
        return ("skipped" if rotated else "bad_signature"), None
    if not verify_envelope(envelope, current_public) or not envelope.get("seals"):
        return "bad_signature", None
    return "ok", envelope


def _restore_after(db: Session, table: str, seq: int) -> bool:
    return bool(db.scalar(text("SELECT EXISTS (SELECT 1 FROM log_seal WHERE table_name = :t AND kind = 'restore' AND seq > :seq)"),
                          {"t": table, "seq": seq}))


def _check_against_db(db: Session, table: str, anchor_seal: dict[str, Any]) -> str:
    """Letztes kopiertes Siegel gegen die Datenbank: ``ok``, ``mismatch`` oder ``branch`` (Restore
    nach dem kopierten Stand - die Kette wurde auf einen älteren Punkt gesetzt; nie still ok)."""
    seq, expected = int(anchor_seal.get("seq") or 0), anchor_seal.get("seal_hash")
    actual = db.scalar(text("SELECT seal_hash FROM log_seal WHERE table_name = :t AND seq = :seq"), {"t": table, "seq": seq})
    if actual is not None and actual == expected:
        return "ok"
    restore_before = db.scalar(text(
        "SELECT EXISTS (SELECT 1 FROM log_seal WHERE table_name = :t AND kind = 'restore' AND seq <= :seq)"
    ), {"t": table, "seq": seq}) if actual is not None else _restore_after(db, table, 0)
    return "branch" if restore_before else "mismatch"


def _mark(db: Session, table: str, state: str, *, now: datetime) -> None:
    db.execute(
        text("UPDATE log_offsite_state SET compared_at = :now, compare_state = :state, updated_at = now() WHERE table_name = :t"),
        {"now": now, "state": state, "t": table},
    )
    db.commit()


def _alarm(db: Session, table: str, seq: int | None, problem: str) -> None:
    """Abweichung zur Offsite-Kopie: Vorfall und sofortige Meldung an die Owner (wie die Hash-Kette).
    Bewusst ohne Eintrag in log_chain_state (das darf hocx_app nicht) und ohne Unterdrückung über
    bekannte Funde: jeder Wechsel auf eine Abweichung meldet."""
    from app.services import log_chain_service

    log_chain_service.raise_alarm(db, [{"table": table, "seq": seq, "problem": problem}], source="offsite")


def _set_compare(db: Session, table: str, state: str, *, now: datetime, seq: int | None = None) -> str:
    previous = (_state(db).get(table) or {}).get("compare_state")
    _mark(db, table, state, now=now)
    if state in ("mismatch", "bad_signature", "missing") and previous != state:
        _alarm(db, table, seq, "anchor_missing" if state == "missing" else "anchor_mismatch")
    return state


def export_table(db: Session, store: Target, table: str, *, now: datetime) -> int:
    """Noch nicht kopierte Siegel einer Tabelle hochladen. Vorher prüfen, dass sie an das zuletzt im
    Ziel liegende (signierte) Siegel anschliessen und dass die Datenbank dieses Siegel unverändert hat
    (Security-Review 1.20: sonst würde eine neu berechnete Kette einfach weiterkopiert). Bei einer
    Abweichung wird nichts kopiert, sondern gemeldet. Gibt die Zahl der Objekte zurück."""
    objects = 0
    while objects < MAX_OBJECTS_PER_TICK:
        state = _state(db).get(table) or {"exported_seq": 0}
        exported_seq = int(state.get("exported_seq") or 0)
        anchor_hash = None
        if exported_seq and state.get("last_key"):
            verdict, envelope = _load_anchor(store, str(state["last_key"]), recorded_key_id=state.get("key_id"))
            if verdict in ("missing", "bad_signature"):
                _set_compare(db, table, verdict, now=now, seq=exported_seq)
                return objects
            if envelope is not None:
                anchor = envelope["seals"][-1]
                if int(anchor.get("seq") or 0) != exported_seq:
                    _set_compare(db, table, "mismatch", now=now, seq=exported_seq)
                    return objects
                checked = _check_against_db(db, table, anchor)
                if checked == "mismatch":
                    _set_compare(db, table, "mismatch", now=now, seq=exported_seq)
                    return objects
                if checked == "branch":
                    _set_compare(db, table, "branch", now=now, seq=exported_seq)
                anchor_hash = anchor.get("seal_hash")
        seals = _seal_rows(db, table, exported_seq, BATCH_SEALS)
        if not seals:
            break
        if anchor_hash is not None and seals[0].get("prev_hash") != anchor_hash and seals[0].get("kind") != "restore":
            _set_compare(db, table, "mismatch", now=now, seq=int(seals[0]["seq"]))
            return objects
        envelope = build_envelope(table, seals, now=now)
        last = seals[-1]
        key = object_key(table, int(seals[0]["seq"]), int(last["seq"]), str(last["seal_hash"]))
        # Gleicher Name = gleiche Kette bis zu diesem Siegel (der Hash schliesst alle Vorgänger ein):
        # schon vorhanden zählt als kopiert, überschrieben wird nie.
        store.put(key, canonical(envelope))
        db.execute(
            text(
                "UPDATE log_offsite_state SET exported_seq = :seq, exported_hash = :hash, last_key = :key, exported_at = :now, "
                "key_id = :kid, error_code = NULL, error_at = NULL, updated_at = now() WHERE table_name = :t"
            ),
            {"seq": int(last["seq"]), "hash": last["seal_hash"], "key": key, "now": now, "kid": envelope["key_id"], "t": table},
        )
        db.commit()
        objects += 1
    return objects


def compare_table(db: Session, store: Target, table: str, *, now: datetime) -> str:
    """Zuletzt kopiertes Objekt aus dem Ziel lesen, Signatur prüfen und mit der Datenbank abgleichen."""
    state = _state(db).get(table) or {}
    key = state.get("last_key")
    if not key:
        return _set_compare(db, table, "skipped", now=now)
    verdict, envelope = _load_anchor(store, str(key), recorded_key_id=state.get("key_id"))
    if envelope is None:
        return _set_compare(db, table, verdict, now=now, seq=state.get("exported_seq"))
    anchor = envelope["seals"][-1]
    if envelope.get("table") != table:
        return _set_compare(db, table, "bad_signature", now=now, seq=anchor.get("seq"))
    return _set_compare(db, table, _check_against_db(db, table, anchor), now=now, seq=anchor.get("seq"))


def compare_due(state: dict[str, dict[str, Any]], now: datetime) -> bool:
    times = [item.get("compared_at") for item in state.values() if item.get("last_key")]
    if not times:
        return False
    return any(value is None for value in times) or now - min(times) >= timedelta(hours=settings.log_offsite_compare_hours)


def run_tick(db: Session, *, now: datetime | None = None, store: Target | None = None) -> dict[str, Any]:
    """Ein Lauf des Jobs log_offsite_export. Ohne Ziel: nichts tun. Fehler je Tabelle stehen im
    Zustand (Code) und im Fehlerprotokoll; der erste wird am Ende weitergereicht (Lauf «fehlgeschlagen»)."""
    from app.core.error_log import record_system_error

    if not configured():
        return {"configured": False}
    now = now or datetime.now(UTC)
    errors: list[Exception] = []
    exported: dict[str, int] = {}
    try:
        store = store or target()
        _private_key()
    except OffsiteError as exc:
        for table in TABLES:
            _set_error(db, table, exc.code)
        raise
    for table in TABLES:
        try:
            exported[table] = export_table(db, store, table, now=now)
        except Exception as exc:  # noqa: BLE001 - übrige Tabellen weiter, Fehler unten gemeldet
            db.rollback()
            _set_error(db, table, str(getattr(exc, "code", None) or type(exc).__name__))
            if errors:
                record_system_error(db, exc=exc)
            errors.append(exc)
    compared: dict[str, str] = {}
    if not errors and compare_due(_state(db), now):
        for table in TABLES:
            try:
                compared[table] = compare_table(db, store, table, now=now)
            except Exception as exc:  # noqa: BLE001 - wie oben
                db.rollback()
                _set_error(db, table, str(getattr(exc, "code", None) or type(exc).__name__))
                if errors:
                    record_system_error(db, exc=exc)
                errors.append(exc)
    if errors:
        raise errors[0]
    return {"configured": True, "exported": exported, "compared": compared}


def status(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """Für den Systemstatus: eingerichtet, Rückstand (ältestes nicht kopiertes Siegel), Fehler, Abgleich."""
    now = now or datetime.now(UTC)
    state = _state(db)
    if not target_named():
        return {"state": "not_configured", "behindMinutes": 0, "error": "-", "seals": 0}
    oldest_pending = db.scalar(text(
        "SELECT min(s.created_at) FROM log_seal s JOIN log_offsite_state o ON o.table_name = s.table_name WHERE s.seq > o.exported_seq"
    ))
    behind_minutes = int((now - oldest_pending).total_seconds() // 60) if oldest_pending is not None else 0
    errors = sorted({item["error_code"] for item in state.values() if item.get("error_code")})
    compare = [item.get("compare_state") for item in state.values() if item.get("compare_state")]
    exported = [item["exported_at"] for item in state.values() if item.get("exported_at")]
    if any(value in ("mismatch", "bad_signature") for value in compare):
        label = "mismatch"
    elif "missing" in compare:
        label = "missing"
    elif "branch" in compare:
        label = "branch"
    elif errors:
        label = "error"
    elif behind_minutes >= settings.log_offsite_warning_minutes:
        label = "behind"
    else:
        label = "ok"
    if not exported and label == "ok":
        label = "pending"
    return {
        "state": label, "behindMinutes": behind_minutes, "error": errors[0] if errors else "-",
        "seals": sum(int(item.get("exported_seq") or 0) for item in state.values()),
    }
