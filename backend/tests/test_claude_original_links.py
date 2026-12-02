"""Claude 1.11: Originaldatei per Download-Link (``photo_get_original_file``, ``GET /download/{token}``).

- Gestreamtes, verlustfreies Entfernen der Metadaten liefert dieselben Bytes wie ``sanitize_image``
  (JPEG/PNG/WebP, beliebige Stückgrössen), Pixel unverändert, ohne die Datei ganz zu lesen.
- Link: einmalig, abgelaufen, widerrufene Verbindung, Foto nicht (mehr) freigegeben, Originale
  ausgeschaltet, unbekanntes/fremdes Token → dieselbe 404 ohne Orakel; Protokoll (Ausgabe,
  Download, Ablehnung, Verfall); Tageslimit inkl. Rückbuchung; Format/Grösse; RLS; Zugangslinks;
  Rolle hocx_connector.
"""
from __future__ import annotations

import io
import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
from PIL import Image
from sqlalchemy import select, text

from app.claude_access import original_links
from app.core.config import settings
from app.models import ClaudeAccessLog, ClaudeOriginalLink
from app.services.photo_metadata_privacy import MetadataPolicy, sanitize_image
from app.services.photo_metadata_stream import UnsupportedFormat, iter_sanitized
from tests.test_claude_access import (  # noqa: F401 - Fixtures club, connector_settings
    _call,
    _connection,
    _payload,
    club,
    connector_settings,
)

POLICY = MetadataPolicy(location=False, capture_date=True, camera=False)


# ── Testbilder ─────────────────────────────────────────────────────────────


def _exif() -> bytes:
    exif = Image.Exif()
    exif[0x010F] = "Kamerahersteller"
    exif[0x0110] = "Modell X"
    exif[0x013B] = "Besitzerin"
    exif[0x0112] = 6
    exif[0x8769] = {0xA431: "SERIAL-12345", 0x9003: "2026:05:01 10:00:00"}
    exif[0x8825] = {1: "N", 2: (47.0, 22.0, 0.0), 3: "E", 4: (8.0, 32.0, 0.0)}
    return exif.tobytes()


def _noise(size=(640, 480)) -> Image.Image:
    import random

    rng = random.Random(4)
    return Image.frombytes("RGB", size, bytes(rng.getrandbits(8) for _ in range(size[0] * size[1] * 3)))


def _jpeg(*, progressive: bool = False, size=(640, 480)) -> bytes:
    import struct

    buffer = io.BytesIO()
    _noise(size).save(buffer, format="JPEG", exif=_exif(), quality=92, progressive=progressive, icc_profile=b"\x00" * 300)
    data = buffer.getvalue()
    xmp = b"http://ns.adobe.com/xap/1.0/\x00<x:xmpmeta><exif:GPSLatitude>47,22N</exif:GPSLatitude></x:xmpmeta>"
    comment = b"Kamera von Besitzerin"
    extra = b"\xff\xe1" + struct.pack(">H", len(xmp) + 2) + xmp + b"\xff\xfe" + struct.pack(">H", len(comment) + 2) + comment
    # Nach SOI einfügen, Trailer (wie MPF-Zusatzbild) hinter EOI
    return data[:2] + extra + data[2:] + b"TRAILER-SECRET-GPS"


def _png() -> bytes:
    from PIL import PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "Besitzerin")
    info.add_itxt("XML:com.adobe.xmp", "<x:xmpmeta>GPS 47,22N</x:xmpmeta>")
    buffer = io.BytesIO()
    _noise((300, 200)).save(buffer, format="PNG", pnginfo=info, exif=_exif())
    return buffer.getvalue()


def _webp() -> bytes:
    buffer = io.BytesIO()
    _noise((300, 200)).save(buffer, format="WEBP", exif=_exif(), xmp=b"<x:xmpmeta>GPS 47,22N</x:xmpmeta>", quality=90)
    return buffer.getvalue()


def _chunks(data: bytes, size: int):
    def opener():
        return (data[i : i + size] for i in range(0, len(data), size))

    return opener


# ── Gestreamtes Entfernen der Metadaten ─────────────────────────────────────


@pytest.mark.parametrize("make,mime", [(_jpeg, "image/jpeg"), (lambda: _jpeg(progressive=True), "image/jpeg"), (_png, "image/png"),
                                       (_webp, "image/webp")])
@pytest.mark.parametrize("chunk", [1, 7, 4096, 1 << 20])
def test_stream_equals_lossless_sanitizer(make, mime, chunk):
    data = make()
    if chunk == 1 and len(data) > 300_000:
        chunk = 3
    streamed = b"".join(iter_sanitized(_chunks(data, chunk), mime, POLICY))
    assert streamed == sanitize_image(data, mime, POLICY)
    for secret in (b"SERIAL-12345", b"Kamerahersteller", b"Besitzerin", b"47,22N", b"TRAILER-SECRET-GPS", b"xmpmeta"):
        assert secret not in streamed
    with Image.open(io.BytesIO(data)) as original, Image.open(io.BytesIO(streamed)) as cleaned:
        assert cleaned.size == original.size
        assert cleaned.tobytes() == original.tobytes()  # Pixel identisch, nichts neu kodiert
        exif = cleaned.getexif()
        assert 0x8825 not in exif and 0x010F not in exif and 0x013B not in exif and exif.get(0x0112) == 6
        assert exif.get_ifd(0x8769).get(0x9003) == "2026:05:01 10:00:00"


def test_jpeg_scan_bytes_are_untouched():
    data = _jpeg()
    streamed = b"".join(iter_sanitized(_chunks(data, 999), "image/jpeg", POLICY))
    scan = data[data.index(b"\xff\xda") : data.rindex(b"\xff\xd9") + 2]
    assert scan in streamed and streamed.endswith(scan)


def test_stream_does_not_read_whole_file_before_output():
    buffer = io.BytesIO()
    _noise((800, 600)).save(buffer, format="PNG")
    big = buffer.getvalue()
    assert len(big) > 1_000_000
    consumed = []

    def opener():
        for i in range(0, len(big), 1024):
            consumed.append(i)
            yield big[i : i + 1024]

    stream = iter_sanitized(opener, "image/png", POLICY)
    total = len(range(0, len(big), 1024))
    first = next(stream)
    assert first.startswith(b"\x89PNG") and len(consumed) < total


def test_unsupported_formats_are_rejected():
    with pytest.raises(UnsupportedFormat):
        iter_sanitized(_chunks(b"x", 1), "image/heic", POLICY)
    with pytest.raises(UnsupportedFormat):
        iter_sanitized(_chunks(b"x", 1), "image/tiff", POLICY)


def test_truncated_jpeg_is_closed_without_metadata():
    data = _jpeg()
    cut = data[: data.index(b"\xff\xda") + 5000]
    streamed = b"".join(iter_sanitized(_chunks(cut, 333), "image/jpeg", POLICY))
    assert streamed == sanitize_image(cut, "image/jpeg", POLICY) and streamed.endswith(b"\xff\xd9")


# ── Werkzeug und Download ────────────────────────────────────────────────


class FakeStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def iter_bytes(self, namespace, key, *, start=0, end=None):
        from app.core.objstore_client import ObjectNotFound

        if key not in self.objects:
            raise ObjectNotFound(key)
        data = self.objects[key]
        return (data[i : i + 8192] for i in range(0, len(data), 8192))


@pytest.fixture
def originals(db, club, monkeypatch):
    """Verein und Verbindung mit Originalen, Foto im Objektspeicher, Connector-App mit der
    Test-Session."""
    from starlette.testclient import TestClient

    from app.claude_access import connector_app
    from app.core.tenant_scope import bind_tenant_scope

    data = _jpeg()
    store = FakeStore()
    photo = club["in_album"]
    photo.file_size_bytes, photo.width, photo.height = len(data), 640, 480
    store.objects[photo.storage_path] = data
    monkeypatch.setattr("app.core.storage.get_object_store", lambda: store)
    monkeypatch.setattr("app.core.rate_limit.enforce_rate_limit", lambda *a, **k: None)
    monkeypatch.setattr("app.claude_access.downloads.enforce_rate_limit", lambda *a, **k: None)

    @contextmanager
    def shared_session(_reason):
        try:
            yield db
        finally:
            bind_tenant_scope(db, None)

    monkeypatch.setattr("app.core.db.system_session", shared_session)
    db.execute(text("UPDATE claude_access_tenant SET allow_photo_originals = true WHERE tenant_id = :t"), {"t": club["tenant"].id})
    row, access, _ = _connection(db, club["anna"], {"photos": {"allow_originals": True}})
    client = TestClient(connector_app.app, base_url="https://connect.example.test")
    return {"data": data, "store": store, "photo": photo, "photo_id": str(photo.public_id), "row": row, "access": access,
            "client": client, "connection_id": row.id, "tenant_id": club["tenant"].id}


def _link(db, originals) -> str:
    result = _call(db, originals["access"], "photo_get_original_file", {"photo_id": originals["photo_id"]})
    assert not result.is_error, result.text
    assert not result.images
    return _payload(result)["download_url"]


def _get(originals, url: str):
    return originals["client"].get(urlsplit(url).path)


def _log(db, connection_id) -> list[tuple[str, str, str | None]]:
    db.expire_all()
    return [(row.tool, row.outcome, row.deny_reason) for row in db.scalars(
        select(ClaudeAccessLog).where(ClaudeAccessLog.connection_id == connection_id).order_by(ClaudeAccessLog.id))]


def test_link_downloads_unchanged_file_once(db, club, originals):
    result = _call(db, originals["access"], "photo_get_original_file", {"photo_id": originals["photo_id"]})
    payload = _payload(result)
    assert payload["format"] == "image/jpeg" and payload["groesse_bytes"] == len(originals["data"])
    assert (payload["breite"], payload["hoehe"]) == (640, 480) and payload["einmalig"] is True and payload["gueltig_minuten"] == 10
    url = payload["download_url"]
    assert url.startswith("https://connect.example.test/download/hcxd_") and len(urlsplit(url).path.rsplit("/", 1)[1]) == 48
    token = urlsplit(url).path.rsplit("/", 1)[1]
    # Nur der Hash liegt in der Datenbank
    stored = db.scalar(select(ClaudeOriginalLink.token_hash).where(ClaudeOriginalLink.connection_id == originals["connection_id"]))
    assert stored != token and len(stored) == 64 and token not in json.dumps(_log(db, originals["connection_id"]))

    response = _get(originals, url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["content-disposition"].startswith("attachment;") and "lager.jpg" in response.headers["content-disposition"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in response.headers["cache-control"] and response.headers["referrer-policy"] == "no-referrer"
    body = response.content
    assert body == sanitize_image(originals["data"], "image/jpeg", POLICY) and body != originals["data"]
    assert b"SERIAL-12345" not in body and b"TRAILER-SECRET-GPS" not in body
    with Image.open(io.BytesIO(body)) as cleaned, Image.open(io.BytesIO(originals["data"])) as original:
        assert cleaned.tobytes() == original.tobytes()

    again = _get(originals, url)
    assert again.status_code == 404 and again.json() == {"error": "not_found"}
    assert _log(db, originals["connection_id"]) == [
        ("photo_get_original_file", "ok", None), ("photo_original_download", "ok", None), ("photo_original_download", "denied", "link_used"),
    ]


def test_unknown_and_malformed_tokens_are_the_same_404(db, club, originals):
    url = _link(db, originals)
    unknown = originals["client"].get("/download/hcxd_" + "A" * 43)
    malformed = originals["client"].get("/download/nicht-ein-token")
    revoked_like = originals["client"].get(urlsplit(url).path + "x")
    for response in (unknown, malformed, revoked_like):
        assert response.status_code == 404 and response.json() == {"error": "not_found"}
        assert "no-store" in response.headers["cache-control"]


@pytest.mark.parametrize("case", ["expired", "revoked", "not_released", "originals_off", "connection_off", "user_blocked", "infected"])
def test_link_checks_rights_again_and_answers_404(db, club, originals, case):
    url = _link(db, originals)
    if case == "expired":
        db.execute(text("UPDATE claude_original_link SET expires_at = now() - interval '1 second'"))
    elif case == "revoked":
        db.execute(text("UPDATE claude_connection SET status = 'revoked', revoked_at = now(), ended_at = now() WHERE id = :c"),
                   {"c": originals["connection_id"]})
    elif case == "not_released":
        # Default-Deny: die Verbindung gibt nur noch ein anderes Foto frei
        config = dict(originals["row"].config)
        config["photos"] = {**config["photos"], "all_photos": False, "album_ids": [], "file_ids": [str(club["outside"].public_id)]}
        db.execute(text("UPDATE claude_connection SET config = CAST(:c AS jsonb) WHERE id = :id"),
                   {"c": json.dumps(config), "id": originals["connection_id"]})
    elif case == "originals_off":
        db.execute(text("UPDATE claude_access_tenant SET allow_photo_originals = false WHERE tenant_id = :t"), {"t": originals["tenant_id"]})
    elif case == "connection_off":
        db.execute(text("UPDATE claude_access_tenant SET enabled = false WHERE tenant_id = :t"), {"t": originals["tenant_id"]})
    elif case == "user_blocked":
        db.execute(text("UPDATE claude_access_user SET state = 'blocked' WHERE user_id = :u"), {"u": club["anna"].id})
    elif case == "infected":
        db.execute(text("UPDATE stored_file SET scan_status = 'infected' WHERE id = :f"), {"f": originals["photo"].id})
    db.flush()
    db.expire_all()
    response = _get(originals, url)
    assert response.status_code == 404 and response.json() == {"error": "not_found"}
    outcome = _log(db, originals["connection_id"])[-1]
    assert outcome[:2] == ("photo_original_download", "denied")
    # Der Link bleibt uneingelöst (verfällt später mit Rückbuchung)
    assert db.scalar(select(ClaudeOriginalLink.used_at).where(ClaudeOriginalLink.connection_id == originals["connection_id"])) is None


def test_missing_object_is_404_and_link_stays_open(db, club, originals):
    url = _link(db, originals)
    originals["store"].objects.clear()
    assert _get(originals, url).status_code == 404
    db.expire_all()
    assert db.scalar(select(ClaudeOriginalLink.used_at).where(ClaudeOriginalLink.connection_id == originals["connection_id"])) is None


def test_tool_rights_like_other_originals(db, club, originals):
    # Ohne Originale-Schalter der Verbindung
    _r, plain, _ = _connection(db, club["admin"], {"photos": {}})
    assert _call(db, plain, "photo_get_original_file", {"photo_id": originals["photo_id"]}).reason == "originals_not_allowed"
    # Fremdes Foto und unbekannte ID: dieselbe Antwort
    foreign = _call(db, originals["access"], "photo_get_original_file", {"photo_id": str(club["foreign_photo"].public_id)})
    unknown = _call(db, originals["access"], "photo_get_original_file", {"photo_id": "00000000-0000-4000-8000-000000000000"})
    assert foreign.reason == unknown.reason == "not_found" and foreign.text == unknown.text
    # Vereins-Obergrenze
    db.execute(text("UPDATE claude_access_tenant SET allow_photo_originals = false WHERE tenant_id = :t"), {"t": originals["tenant_id"]})
    db.flush()
    assert _call(db, originals["access"], "photo_get_original_file", {"photo_id": originals["photo_id"]}).reason == "originals_not_allowed"


def test_format_and_size_limits(db, club, originals, monkeypatch):
    photo = originals["photo"]
    photo.mime_type = "image/heic"
    db.flush()
    assert _call(db, originals["access"], "photo_get_original_file", {"photo_id": originals["photo_id"]}).reason == "original_format_unsupported"
    photo.mime_type = "image/jpeg"
    photo.file_size_bytes = 101 * 1024 * 1024
    db.flush()
    assert _call(db, originals["access"], "photo_get_original_file", {"photo_id": originals["photo_id"]}).reason == "file_too_large"
    monkeypatch.setattr(settings, "claude_original_file_max_mb", 200)
    assert not _call(db, originals["access"], "photo_get_original_file", {"photo_id": originals["photo_id"]}).is_error


def test_daily_limit_counts_links_and_refunds_expired(db, club, originals, monkeypatch):
    monkeypatch.setattr(settings, "claude_limit_originals_per_day", 1)
    _link(db, originals)
    limited = _call(db, originals["access"], "photo_get_original_file", {"photo_id": originals["photo_id"]})
    assert limited.reason == "originals_per_day"
    # Ungenutzt abgelaufen: beim nächsten Aufruf verfallen, zurückgebucht und protokolliert
    db.execute(text("UPDATE claude_original_link SET expires_at = now() - interval '1 second'"))
    db.flush()
    url = _link(db, originals)
    assert _get(originals, url).status_code == 200
    entries = _log(db, originals["connection_id"])
    assert ("photo_original_link", "expired", None) in entries
    states = db.execute(select(ClaudeOriginalLink.used_at.is_not(None), ClaudeOriginalLink.expired_at.is_not(None))
                        .where(ClaudeOriginalLink.connection_id == originals["connection_id"]).order_by(ClaudeOriginalLink.id)).all()
    assert [tuple(state) for state in states] == [(False, True), (True, False)]


def test_cleanup_expires_links_and_purges_old(db, club, originals):
    from app.claude_access import cleanup

    _link(db, originals)
    db.execute(text("UPDATE claude_original_link SET expires_at = now() - interval '2 days', created_at = now() - interval '2 days'"))
    db.flush()
    result = cleanup.run(db)
    # Verfallen (protokolliert) und - da länger als einen Tag abgelaufen - im selben Lauf gelöscht
    assert result["links_expired"] >= 1 and result["links_purged"] >= 1
    assert ("photo_original_link", "expired", None) in _log(db, originals["connection_id"])
    assert db.scalar(select(ClaudeOriginalLink.id).where(ClaudeOriginalLink.connection_id == originals["connection_id"])) is None


def test_expire_is_atomic_and_never_twice(db, club, originals):
    _link(db, originals)
    db.execute(text("UPDATE claude_original_link SET expires_at = now() - interval '1 second'"))
    db.flush()
    assert original_links.expire_due(db, connection_id=originals["connection_id"]) == 1
    assert original_links.expire_due(db, connection_id=originals["connection_id"]) == 0


def test_public_link_overview_lists_open_links(db, club, originals):
    from app.public_links import collect_all

    _link(db, originals)
    links = [link for link in collect_all(db, originals["tenant_id"]) if link.kind == "claude_original_link"]
    assert len(links) == 1 and links[0].label == "lager.jpg" and links[0].expiry == "single_use"
    assert links[0].params["person"] == "Anna Muster"
    assert not [link for link in collect_all(db, club["other"].id) if link.kind == "claude_original_link"]


def test_rls_original_links(db, club, originals):
    from tests.test_tenant_rls import as_app

    _link(db, originals)
    with as_app(db, club["other"].id):
        assert not list(db.scalars(select(ClaudeOriginalLink.id)))
    with as_app(db, originals["tenant_id"]):
        assert len(list(db.scalars(select(ClaudeOriginalLink.id)))) == 1


def test_restore_invalidates_open_links(db, club, originals):
    from app.services.erasure_journal import invalidate_claude_tokens

    url = _link(db, originals)
    invalidate_claude_tokens(db, tenant_id=originals["tenant_id"])
    db.flush()
    assert _get(originals, url).status_code == 404


def test_link_expiry_never_outlives_connection(db, club, originals):
    db.execute(text("UPDATE claude_connection SET expires_at = now() + interval '2 minutes' WHERE id = :c"), {"c": originals["connection_id"]})
    db.flush()
    db.expire_all()
    payload = _payload(_call(db, originals["access"], "photo_get_original_file", {"photo_id": originals["photo_id"]}))
    assert datetime.fromisoformat(payload["gueltig_bis"]) <= datetime.now(UTC) + timedelta(minutes=3)


@pytest.mark.owner_setup(reason="wechselt per SET ROLE auf hocx_connector (nur als Eigentümerin möglich)")
def test_issue_download_and_expire_under_the_connector_role(db, club, originals):
    """Werkzeug, Abruf und Verfall laufen im Connector unter hocx_connector (0371 + 0555)."""
    from tests.test_connector_db_role import as_connector

    with as_connector(db):
        url = _link(db, originals)
        assert _get(originals, url).status_code == 200
        second = _link(db, originals)
        db.execute(text("RESET ROLE"))
        db.execute(text("UPDATE claude_original_link SET expires_at = now() - interval '1 second' WHERE used_at IS NULL"))
        db.execute(text("SET ROLE hocx_connector"))
        assert original_links.expire_due(db, connection_id=originals["connection_id"]) == 1
        assert _get(originals, second).status_code == 404
    from sqlalchemy import text as sql

    has = lambda privilege: db.execute(sql("SELECT has_table_privilege('hocx_connector', 'claude_original_link', :p)"),  # noqa: E731
                                       {"p": privilege}).scalar()
    assert has("SELECT") and has("INSERT") and not has("DELETE")
    assert not db.execute(sql("SELECT has_column_privilege('hocx_connector', 'claude_original_link', 'token_hash', 'UPDATE')")).scalar()


def test_download_token_never_in_error_log_path():
    from app.core.error_log import redact_path

    assert redact_path("/download/hcxd_" + "A" * 43) == "/download/<token>"


def test_malformed_webp_is_a_value_error():
    import struct as st

    broken = b"RIFF" + st.pack("<I", 20) + b"WEBP" + b"VP8X" + st.pack("<I", 0)
    with pytest.raises(ValueError):
        b"".join(iter_sanitized(_chunks(broken, 5), "image/webp", POLICY))


def _mark_imported(db, club, stored_file, source: str) -> None:
    from app.models.import_entities import ImportItem, ImportJob

    job = ImportJob(tenant_id=club["tenant"].id, source=source, status="done")
    db.add(job)
    db.flush()
    db.add(ImportItem(tenant_id=club["tenant"].id, job_id=job.id, path=f"{source}/1.jpg", kind="image", status="imported",
                      stored_file_id=stored_file.id))
    db.flush()


def _set_photo_config(db, originals, **changes) -> None:
    config = dict(originals["row"].config)
    config["photos"] = {**config["photos"], **changes}
    db.execute(text("UPDATE claude_connection SET config = CAST(:c AS jsonb) WHERE id = :id"),
               {"c": json.dumps(config), "id": originals["connection_id"]})
    db.flush()
    db.expire_all()


def test_cloud_import_block_applies_to_original_file(db, club, originals):
    """Merge 1.10.2/1.11: Cloud-Sperre (Standard) und Google nie gelten auch für den Download-Link -
    bei der Ausgabe und beim Abruf; ausdrücklich freigegebene Anbieter gehen."""
    _mark_imported(db, club, originals["photo"], "dropbox")
    unknown = _call(db, originals["access"], "photo_get_original_file", {"photo_id": "00000000-0000-4000-8000-000000000000"})
    blocked = _call(db, originals["access"], "photo_get_original_file", {"photo_id": originals["photo_id"]})
    assert blocked.is_error and blocked.text == unknown.text
    # Freigegeben: Link geht; wird die Freigabe zurückgenommen, liefert der Abruf 404
    _set_photo_config(db, originals, exclude_cloud_imports=False)
    url = _link(db, originals)
    _set_photo_config(db, originals, exclude_cloud_imports=True)
    assert _get(originals, url).status_code == 404
    assert _log(db, originals["connection_id"])[-1][:2] == ("photo_original_download", "denied")


def test_google_import_never_as_original_file(db, club, originals):
    _mark_imported(db, club, originals["photo"], "google_photos")
    _set_photo_config(db, originals, exclude_cloud_imports=False)
    for tool in ("photo_get_original_file", "photo_get_original", "photo_get_image"):
        result = _call(db, originals["access"], tool, {"photo_id": originals["photo_id"]})
        assert result.is_error and result.reason == "not_found", (tool, result.text)
