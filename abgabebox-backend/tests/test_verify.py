"""Öffentliche Echtheitsprüfung (POST /api/public/verify).

Die Semantik der Freigaben (Name/Logo/Abzeichen/neuere Version) prüft backend/tests/
test_document_verification.py direkt gegen die View/Funktion. Hier: Eingabeprüfung, Antwortform
(kein ID-Leak bei found=false), Vergleich der Dokument-ID und - gegen die echte Test-DB mit der
restricted Rolle - dass nur die Funktion erreichbar ist.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import repository
from app.db import SessionLocal
from app.main import app

client = TestClient(app)
ORIGINAL = b"%PDF-1.7 hocX original"
SHA = hashlib.sha256(ORIGINAL).hexdigest()
DOC_ID = uuid.uuid4()
TENANT_ID = uuid.uuid4()


def _row(**overrides):
    row = {
        "document_id": DOC_ID, "document_type": "protocol", "title": "Vorstandssitzung", "status_code": "abgeschlossen",
        "version_label": "v1.2", "created_at": datetime(2026, 5, 1, tzinfo=UTC), "is_superseded": True,
        "latest_version_label": "v1.3", "tenant_name": "Musterverein", "tenant_public_id": TENANT_ID,
        "tenant_has_logo": True, "organization_verified": True,
    }
    row.update(overrides)
    return row


@pytest.fixture
def registry(monkeypatch):
    rows = {SHA: _row()}
    monkeypatch.setattr(repository, "verify_document", lambda db, *, sha256: rows.get(sha256))
    return rows


def test_original_is_found_with_released_fields(registry):
    response = client.post("/api/public/verify", json={"sha256": SHA})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers
    body = response.json()
    assert body["found"] is True and body["document_id"] == str(DOC_ID)
    assert body["is_superseded"] is True and body["latest_version_label"] == "v1.3"
    assert body["tenant_name"] == "Musterverein" and body["organization_verified"] is True
    assert "document_id_matches" not in body


def test_confidential_document_is_confirmed_without_details(registry):
    """K8: die Datenbankfunktion liefert bei vertraulichen Dokumenten nur Zuordnung und Aussteller;
    die Antwort trägt den Hinweis «confidential» und keine Angaben (Migration 1240)."""
    registry[SHA] = _row(
        title=None, status_code=None, version_label=None, created_at=None, is_superseded=None, latest_version_label=None,
        confidential=True,
    )
    body = client.post("/api/public/verify", json={"sha256": SHA}).json()
    assert body["found"] is True and body["confidential"] is True
    assert not {"title", "status_code", "version_label", "created_at"} & set(body)


def test_one_changed_byte_is_not_found(registry):
    changed = bytearray(ORIGINAL)
    changed[-1] ^= 0x01
    response = client.post("/api/public/verify", json={"sha256": hashlib.sha256(bytes(changed)).hexdigest(), "document_id": str(DOC_ID)})
    # Kein Hinweis, ob die mitgeschickte (existierende) Dokument-ID bekannt ist
    assert response.json() == {"found": False}


def test_document_id_from_another_qr_code(registry):
    assert client.post("/api/public/verify", json={"sha256": SHA, "document_id": str(DOC_ID)}).json()["document_id_matches"] is True
    other = client.post("/api/public/verify", json={"sha256": SHA, "document_id": str(uuid.uuid4())}).json()
    assert other["found"] is True and other["document_id_matches"] is False


def test_fields_not_released_by_the_tenant_are_absent(registry):
    registry[SHA] = _row(tenant_name=None, tenant_public_id=None, tenant_has_logo=None, organization_verified=False, is_superseded=None, latest_version_label=None)
    body = client.post("/api/public/verify", json={"sha256": SHA}).json()
    assert "tenant_name" not in body and "tenant_public_id" not in body and "is_superseded" not in body
    assert body["organization_verified"] is False


@pytest.mark.parametrize("payload", [
    {"sha256": SHA.upper()},
    {"sha256": SHA[:-1]},
    {"sha256": SHA + "0"},
    {"sha256": "g" * 64},
    {"sha256": SHA, "document_id": "kein-uuid"},
    {"sha256": SHA, "extra": 1},
    {},
])
def test_invalid_input_is_rejected_before_any_lookup(monkeypatch, payload):
    monkeypatch.setattr(repository, "verify_document", lambda *a, **k: pytest.fail("darf nicht abgefragt werden"))
    assert client.post("/api/public/verify", json=payload).status_code == 422


def test_restricted_role_reaches_only_the_function():
    """Gegen die echte Test-DB als hocx_abgabebox: unbekannter Hash ergibt keine Zeile, das
    Register und die View sind nicht lesbar."""
    db = SessionLocal()
    try:
        assert repository.verify_document(db, sha256="0" * 64) is None
        for statement in ("SELECT 1 FROM document_registry LIMIT 1", "SELECT 1 FROM document_verification_public LIMIT 1"):
            with pytest.raises(Exception, match="permission denied"):
                db.execute(text(statement))
            db.rollback()
    finally:
        db.close()


def test_verify_domain_of_the_issuer_is_passed_on(registry):
    registry[SHA] = _row(verify_domain="verify.musterverein.ch")
    assert client.post("/api/public/verify", json={"sha256": SHA}).json()["verify_domain"] == "verify.musterverein.ch"
    registry[SHA] = _row(verify_domain=None)
    assert "verify_domain" not in client.post("/api/public/verify", json={"sha256": SHA}).json()


def test_verify_site_for_a_tenant_verify_domain(monkeypatch):
    seen = {}

    def fake_site(db, *, domain):
        seen["domain"] = domain
        return {"domain": domain, "tenant_name": "Musterverein", "tenant_public_id": TENANT_ID, "tenant_has_logo": False, "organization_verified": True}

    monkeypatch.setattr(repository, "verify_site", fake_site)
    response = client.get("/api/public/verify/site", params={"domain": "Verify.Musterverein.ch:443"})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    # Port und Grossschreibung des Host-Headers spielen keine Rolle
    assert seen["domain"] == "verify.musterverein.ch"
    assert body["tenant_name"] == "Musterverein" and body["organization_verified"] is True
    assert body["central_verify_url"].endswith("/verify")


def test_verify_site_on_the_central_page_has_only_the_central_url(monkeypatch):
    monkeypatch.setattr(repository, "verify_site", lambda db, *, domain: None)
    body = client.get("/api/public/verify/site", params={"domain": "abgabe.example.com"}).json()
    assert set(body) == {"central_verify_url"}


@pytest.mark.parametrize("domain", ["", "a b", "x" * 254, "evil.ch/path", "evil.ch?x=1"])
def test_verify_site_rejects_malformed_hosts(monkeypatch, domain):
    monkeypatch.setattr(repository, "verify_site", lambda *a, **k: pytest.fail("darf nicht abgefragt werden"))
    assert client.get("/api/public/verify/site", params={"domain": domain}).status_code == 422


def test_restricted_role_can_call_verify_site():
    db = SessionLocal()
    try:
        assert repository.verify_site(db, domain="unknown.example.ch") is None
    finally:
        db.close()


# ── Veränderte Datei: Zuordnung über die Dokument-ID (Migration 0185) ──────────────────────

CHANGED_SHA = hashlib.sha256(b"%PDF-1.7 neu gespeichert").hexdigest()


@pytest.fixture(autouse=True)
def _reset_page_check_limit():
    from app.routes import verify as verify_route

    verify_route._page_checks.clear()
    yield
    verify_route._page_checks.clear()


@pytest.fixture
def pages(monkeypatch, registry):
    calls: list[tuple[str, list[str]]] = []

    def lookup(db, *, document_id, fingerprints):
        calls.append((document_id, fingerprints))
        if document_id != str(DOC_ID):
            return None
        stored = ["a" * 16, "b" * 16, "c" * 16]
        matches = [index < len(fingerprints) and fingerprints[index] == value for index, value in enumerate(stored)]
        return {**_row(), "page_count": 3, "page_matches": matches}

    monkeypatch.setattr(repository, "verify_document_pages", lookup)
    return calls


def test_changed_file_is_matched_by_id_with_page_comparison(pages):
    body = client.post(
        "/api/public/verify", json={"sha256": CHANGED_SHA, "document_id": str(DOC_ID), "page_fingerprints": ["a" * 16, "f" * 16, "c" * 16]}
    ).json()
    # Nie «Original»: found bleibt false, die Angaben ordnen nur zu
    assert body["found"] is False and body["modified"] is True and body["document_id"] == str(DOC_ID)
    assert body["page_count"] == 3 and body["changed_pages"] == [2]
    # Keine gespeicherten Fingerabdrücke in der Antwort
    assert "page_matches" not in body and "a" * 16 not in str(body)


def test_resaved_file_with_unchanged_text_has_no_changed_pages(pages):
    body = client.post(
        "/api/public/verify", json={"sha256": CHANGED_SHA, "document_id": str(DOC_ID), "page_fingerprints": ["a" * 16, "b" * 16, "c" * 16]}
    ).json()
    assert body["modified"] is True and body["changed_pages"] == []


def test_unknown_id_looks_like_an_unknown_hash(pages):
    body = client.post("/api/public/verify", json={"sha256": CHANGED_SHA, "document_id": str(uuid.uuid4()), "page_fingerprints": []}).json()
    assert body == {"found": False}


def test_original_hash_never_takes_the_id_path(pages):
    body = client.post("/api/public/verify", json={"sha256": SHA, "document_id": str(DOC_ID), "page_fingerprints": ["a" * 16]}).json()
    assert body["found"] is True and "modified" not in body and pages == []


def test_pdf_without_stored_fingerprints_is_only_assigned(monkeypatch, registry):
    monkeypatch.setattr(repository, "verify_document_pages", lambda db, **kwargs: {**_row(), "page_count": None, "page_matches": None})
    body = client.post("/api/public/verify", json={"sha256": CHANGED_SHA, "document_id": str(DOC_ID), "page_fingerprints": ["a" * 16]}).json()
    assert body["modified"] is True and "changed_pages" not in body and "page_count" not in body


@pytest.mark.parametrize("fingerprints", [["A" * 16], ["a" * 15], ["a" * 64], ["a" * 16] * 151])
def test_invalid_fingerprints_are_rejected(monkeypatch, fingerprints):
    monkeypatch.setattr(repository, "verify_document", lambda *a, **k: pytest.fail("darf nicht abgefragt werden"))
    payload = {"sha256": CHANGED_SHA, "document_id": str(DOC_ID), "page_fingerprints": fingerprints}
    assert client.post("/api/public/verify", json=payload).status_code == 422


def test_restricted_role_can_call_verify_document_pages():
    db = SessionLocal()
    try:
        assert repository.verify_document_pages(db, document_id=str(uuid.uuid4()), fingerprints=["a" * 16]) is None
    finally:
        db.close()


def test_page_checks_are_limited_per_document_id(pages):
    payload = {"sha256": CHANGED_SHA, "document_id": str(DOC_ID), "page_fingerprints": ["a" * 16]}
    for _ in range(20):
        assert client.post("/api/public/verify", json=payload).status_code == 200
    # Gleiche Dokument-ID, anderer Hash: trotzdem begrenzt (kein Durchprobieren von Seitentexten)
    assert client.post("/api/public/verify", json={**payload, "page_fingerprints": ["b" * 16]}).status_code == 429
    # Andere Dokumente und die reine Hash-Prüfung bleiben unberührt
    assert client.post("/api/public/verify", json={**payload, "document_id": str(uuid.uuid4())}).status_code == 200
    assert client.post("/api/public/verify", json={"sha256": SHA}).json()["found"] is True


def test_page_check_limit_counts_per_source_so_others_still_can_check(pages, monkeypatch):
    """Nachtlauf 2026-11-26: das Limit galt für alle Besucher zusammen - wer die ID kannte, sperrte den
    Seitenvergleich für alle. Jetzt 20 je Quelle (IPv6 je /64) und 200 je Dokument insgesamt."""
    from app.routes import verify as verify_route

    source = {"value": "203.0.113.7"}
    monkeypatch.setattr(verify_route, "rate_limit_source", lambda request: source["value"])
    payload = {"sha256": CHANGED_SHA, "document_id": str(DOC_ID), "page_fingerprints": ["a" * 16]}
    for _ in range(20):
        assert client.post("/api/public/verify", json=payload).status_code == 200
    assert client.post("/api/public/verify", json=payload).status_code == 429
    source["value"] = "198.51.100.9"  # andere Quelle: weiterhin möglich
    assert client.post("/api/public/verify", json=payload).status_code == 200


def test_page_check_limit_has_a_global_cap_per_document(pages, monkeypatch):
    from app.routes import verify as verify_route

    counter = iter(range(10_000))
    monkeypatch.setattr(verify_route, "rate_limit_source", lambda request: f"192.0.2.{next(counter) % 250}")
    payload = {"sha256": CHANGED_SHA, "document_id": str(DOC_ID), "page_fingerprints": ["a" * 16]}
    statuses = [client.post("/api/public/verify", json=payload).status_code for _ in range(201)]
    assert statuses[:200] == [200] * 200
    assert statuses[200] == 429


@pytest.mark.parametrize(("address", "expected"), [
    ("203.0.113.7", "203.0.113.7"),
    ("::ffff:203.0.113.7", "203.0.113.7"),
    ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
    ("2001:db8:1:2:bbbb::9", "2001:db8:1:2::/64"),  # gleiches /64 = gleiche Quelle
    ("kaputt", "x:kaputt"),
])
def test_source_key_groups_ipv6_per_64(address, expected):
    from app.client_source import source_key

    assert source_key(address) == expected


def test_forwarded_for_only_from_trusted_proxy():
    from starlette.requests import Request

    from app.client_source import client_ip

    def request(peer: str, forwarded: str) -> Request:
        return Request({"type": "http", "headers": [(b"x-forwarded-for", forwarded.encode())], "client": (peer, 1234)})

    # Traefik im Compose-Netz: rechtester fremder Eintrag zählt (vorne gefälschte Einträge nicht)
    assert client_ip(request("172.18.0.5", "198.51.100.1, 203.0.113.7")) == "203.0.113.7"
    # Direkt von aussen: X-Forwarded-For wird ignoriert
    assert client_ip(request("203.0.113.9", "198.51.100.1")) == "203.0.113.9"


def test_forwarded_for_only_from_named_proxy(monkeypatch):
    """TRUSTED_PROXY_HOSTS=traefik (Release, M16/E-03): nur Traefiks Adresse zählt als Proxy,
    nicht jeder Container im privaten Netz."""
    import socket

    from starlette.requests import Request

    from app import client_source
    from app.config import settings

    def request(peer: str, forwarded: str) -> Request:
        return Request({"type": "http", "headers": [(b"x-forwarded-for", forwarded.encode())], "client": (peer, 1234)})

    def resolve(name, *_args, **_kwargs):
        if name != "traefik":
            raise socket.gaierror(socket.EAI_NONAME, "unknown")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("172.18.0.5", 0))]

    monkeypatch.setattr(settings, "trusted_proxy_hosts", "traefik")
    monkeypatch.setattr(client_source, "_hosts_cache", {})
    monkeypatch.setattr(client_source.socket, "getaddrinfo", resolve)
    assert client_source.client_ip(request("172.18.0.5", "203.0.113.7")) == "203.0.113.7"
    # Anderer Container im selben Netz (z. B. abgabebox-frontend) mit gefälschtem Header
    assert client_source.client_ip(request("172.18.0.9", "203.0.113.7")) == "172.18.0.9"


def test_validation_errors_never_echo_the_input(monkeypatch):
    # 1.9.1: 422 ohne «input»/«ctx» (wie im Backend) - die Eingabe kommt nicht in die Antwort zurück
    monkeypatch.setattr(repository, "verify_document", lambda *a, **k: pytest.fail("darf nicht abgefragt werden"))
    marker = "eingabe-" + "z" * 20
    response = client.post("/api/public/verify", json={"sha256": marker})
    assert response.status_code == 422
    assert marker not in response.text
    assert all(set(error) == {"type", "loc", "msg"} for error in response.json()["detail"])
