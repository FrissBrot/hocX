"""1.15 «Mail und CI-Scanner»: Logo per Link, Absendername, Reply-To, Prüfung «Mail-Domain».
DNS wird nie öffentlich abgefragt (Resolver ersetzt)."""
from __future__ import annotations

import asyncio
import io
import time

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from starlette.datastructures import Headers
from starlette.requests import Request

from app.api.routes import public_catalog
from app.core.config import settings
from app.notifications import dispatch, email_transport, mail_logo
from app.services import mail_domain_check, website_customer_logo_service
from app.services.tenant_service import apply_tenant_profile_image
from tests.factories import make_tenant

BASE = "https://app.example.com"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))
    website_customer_logo_service.clear_cache()
    mail_logo.clear_cache()
    yield
    website_customer_logo_service.clear_cache()
    mail_logo.clear_cache()


def _config(**overrides) -> email_transport.EmailConfig:
    values = dict(host="h", port=25, security="none", username=None, password=None, from_address="noreply@example.com", from_name="hocX", link_base_url=BASE)
    values.update(overrides)
    return email_transport.EmailConfig(**values)


def _mail(**overrides) -> email_transport.OutgoingEmail:
    values = dict(to="a@example.com", subject="S", text="t", html="<p>h</p>")
    values.update(overrides)
    return email_transport.OutgoingEmail(**values)


# ── Absendername und Reply-To ────────────────────────────────────────


def test_sender_name_is_organisation_via_hocx_and_encoded():
    message = email_transport._message(_config(), _mail(organisation="Jungwacht Zürich"))
    raw = message.as_bytes().decode()
    assert "From: Jungwacht =?utf-8?q?Z=C3=BCrich?= via hocX <noreply@example.com>" in raw
    assert str(message["From"]) == "Jungwacht Zürich via hocX <noreply@example.com>"
    # Plattform-Mail: unveränderter Absendername
    assert str(email_transport._message(_config(), _mail())["From"]) == "hocX <noreply@example.com>"


@pytest.mark.parametrize("name", [
    'Böse <ceo@bank.example>', 'X"\r\nBcc: opfer@example.com', "Org, mit; Trennern: (und) [Klammern]", "\x00\x1f",
])
def test_organisation_name_cannot_inject_addresses_or_headers(name):
    message = email_transport._message(_config(), _mail(organisation=name))
    header = str(message["From"])
    assert header.endswith(" <noreply@example.com>") and header.count("@") == 1
    assert "\n" not in header and "\r" not in header and message["Bcc"] is None
    assert email_transport.sender_name("hocX", "x" * 500) == "x" * email_transport.SENDER_ORGANISATION_MAX + " via hocX"
    # Bidi-Overrides und Nullbreite verschwinden, Vollbreite wird normalisiert
    assert email_transport.sender_name("hocX", "Org\u202eXcoh aiv\u202c\u200b") == "Org Xcoh aiv via hocX"
    assert email_transport.sender_name("hocX", "\uff28\uff4f") == "Ho via hocX"


def test_reply_to_from_config_validated(monkeypatch):
    monkeypatch.setattr(settings, "email_reply_to", None)
    monkeypatch.setattr(settings, "website_contact_email", "kontakt@example.org")
    assert email_transport.reply_to_address() == "kontakt@example.org"
    monkeypatch.setattr(settings, "email_reply_to", " antwort@example.org ")
    assert email_transport.reply_to_address() == "antwort@example.org"
    for bad in ("a@b.ch, c@d.ch", "x@y.ch\r\nBcc: z@q.ch", "Name <a@b.ch>", "ohne-at", "a@localhost"):
        monkeypatch.setattr(settings, "email_reply_to", bad)
        assert email_transport.reply_to_address() is None, bad
    monkeypatch.setattr(settings, "email_reply_to", None)
    monkeypatch.setattr(settings, "website_contact_email", None)
    assert email_transport.reply_to_address() is None

    assert email_transport._message(_config(reply_to="kontakt@example.org"), _mail())["Reply-To"] == "kontakt@example.org"
    assert email_transport._message(_config(), _mail())["Reply-To"] is None


# ── Logo per Link ────────────────────────────────────────────────────


def _png(color=(200, 10, 10)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 40), color=color).save(buffer, format="PNG")
    return buffer.getvalue()


def _set_logo(db, tenant, content: bytes | None = None) -> None:
    upload = UploadFile(file=io.BytesIO(content or _png()), filename="logo.png", headers=Headers({"content-type": "image/png"}))
    asyncio.run(apply_tenant_profile_image(db, tenant, upload))
    db.flush()


def _request(headers: dict[str, str] | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": raw, "client": ("203.0.113.9", 1234)})


def _get(db, key: str, headers: dict[str, str] | None = None):
    return public_catalog.get_mail_logo(key, _request(headers), db)


def _key(url: str) -> str:
    prefix = f"{BASE}{mail_logo.MAIL_LOGO_PATH}/"
    assert url.startswith(prefix) and url.endswith(".png"), url
    return url[len(prefix):-4]


def _not_found(db, key: str) -> None:
    with pytest.raises(HTTPException) as caught:
        _get(db, key)
    assert caught.value.status_code == 404 and caught.value.detail == "Not found"


def test_brand_links_logo_by_stable_https_url_without_tracking(db):
    tenant = make_tenant(db, name="Mail Logo Verein")
    _set_logo(db, tenant)
    brand = dispatch.tenant_brand(db, tenant.id, BASE)
    assert brand.logo_url == dispatch.tenant_brand(db, tenant.id, BASE).logo_url  # für alle Mails gleich
    assert "?" not in brand.logo_url and "#" not in brand.logo_url
    assert str(tenant.public_id) not in brand.logo_url and tenant.profile_image_path not in brand.logo_url
    # Nicht mit der Website-Kennung austauschbar
    assert _key(brand.logo_url) != website_customer_logo_service.logo_key(tenant)
    # Ohne HTTPS-Basis-URL bzw. ohne Logo: Initialen
    assert dispatch.tenant_brand(db, tenant.id, "http://app.example.com").logo_url is None
    assert dispatch.tenant_brand(db, tenant.id, None).logo_url is None
    assert dispatch.tenant_brand(db, make_tenant(db, name="Ohne Logo").id, BASE).logo_url is None

    response = _get(db, _key(brand.logo_url))
    assert response.status_code == 200 and response.media_type == "image/png"
    assert response.headers["cross-origin-resource-policy"] == "cross-origin"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert response.headers["cache-control"].startswith("public, max-age=")
    with Image.open(io.BytesIO(response.body)) as image:
        assert image.format == "PNG"
    etag = response.headers["etag"]
    assert _get(db, _key(brand.logo_url), {"If-None-Match": etag}).status_code == 304


def test_unknown_changed_and_blocked_logos_give_identical_404(db):
    from datetime import datetime, timedelta, timezone

    tenant = make_tenant(db, name="Mail Logo Wechsel")
    _set_logo(db, tenant, _png((10, 200, 10)))
    old_key = _key(mail_logo.mail_logo_url(tenant, BASE))
    assert _get(db, old_key).status_code == 200  # jetzt im Prozess-Cache
    _not_found(db, website_customer_logo_service.logo_key(tenant))  # Website-Kennung gilt hier nicht
    _not_found(db, "A" * 22)
    _not_found(db, "kurz")
    _not_found(db, str(tenant.public_id))

    _set_logo(db, tenant, _png((10, 10, 200)))
    new_key = _key(mail_logo.mail_logo_url(tenant, BASE))
    assert new_key != old_key
    _not_found(db, old_key)
    # Neue Kennung erst nach Ablauf des Index (INDEX_TTL_SECONDS) - hier vorgezogen
    _not_found(db, new_key)
    mail_logo.clear_cache()
    assert _get(db, new_key).status_code == 200

    tenant.deletion_scheduled_at = datetime.now(timezone.utc)
    tenant.deletion_due_at = tenant.deletion_scheduled_at + timedelta(days=7)
    db.flush()
    _not_found(db, new_key)


def test_unknown_keys_do_not_rescan_within_ttl(db, monkeypatch):
    tenant = make_tenant(db, name="Mail Logo Index")
    _set_logo(db, tenant)
    key = _key(mail_logo.mail_logo_url(tenant, BASE))
    assert _get(db, key).status_code == 200
    scans = []
    original = db.execute
    monkeypatch.setattr(db, "execute", lambda *a, **k: (scans.append(1), original(*a, **k))[1])
    for _ in range(5):
        _not_found(db, "B" * 22)
    assert scans == []


def test_mail_logo_route_is_registered_as_public_exception():
    from app.public_links import EXEMPT_PUBLIC_ROUTES

    assert "/api/public/mail-logo/" in EXEMPT_PUBLIC_ROUTES


# ── Prüfung «Mail-Domain» ────────────────────────────────────────────

GOOD = {
    ("example.org", "TXT"): ["v=spf1 include:spf.mail.example.net -all", "google-site-verification=x"],
    ("s1._domainkey.example.org", "TXT"): ["v=DKIM1; k=rsa; p=MIIBIjANBg"],
    ("_dmarc.example.org", "TXT"): ["v=DMARC1; p=none; rua=mailto:dmarc@example.org"],
    ("example.org", "CAA"): ['0 issue "letsencrypt.org"'],
    ("_mta-sts.example.org", "TXT"): [],
    ("_smtp._tls.example.org", "TXT"): ["v=TLSRPTv1; rua=mailto:tls@example.org"],
}
SPEC = mail_domain_check.Target("example.org", "s1", "spf.mail.example.net")


def _resolver(records: dict, failing: set | None = None):
    def resolve(name: str, record_type: str) -> list[str]:
        if (name, record_type) in (failing or set()):
            raise mail_domain_check.DnsLookupError("Timeout")
        return list(records.get((name, record_type), []))

    return resolve


def test_evaluate_good_domain_with_dmarc_monitoring_mode():
    result = mail_domain_check.evaluate(SPEC, _resolver(GOOD))
    assert {k: result[k] for k in ("spf", "dkim", "dmarc", "caa", "mta_sts", "tls_rpt")} == {
        "spf": "ok", "dkim": "ok", "dmarc": "none", "caa": "ok", "mta_sts": "absent", "tls_rpt": "present",
    }
    assert mail_domain_check.problems(result) == []


@pytest.mark.parametrize("change, expected", [
    ({("example.org", "TXT"): []}, ["SPF"]),
    ({("example.org", "TXT"): ["v=spf1 -all", "v=spf1 a -all"]}, ["SPF"]),
    ({("example.org", "TXT"): ["v=spf1 include:spf.other.example -all"]}, ["SPF"]),
    ({("s1._domainkey.example.org", "TXT"): []}, ["DKIM"]),
    ({("s1._domainkey.example.org", "TXT"): ["v=DKIM1; p="]}, ["DKIM"]),
    ({("_dmarc.example.org", "TXT"): []}, ["DMARC"]),
    ({("_dmarc.example.org", "TXT"): ["v=DMARC1; rua=mailto:x@example.org"]}, ["DMARC"]),
    ({("example.org", "CAA"): []}, ["CAA"]),
])
def test_evaluate_reports_deviations(change, expected):
    assert mail_domain_check.problems(mail_domain_check.evaluate(SPEC, _resolver({**GOOD, **change}))) == expected


def test_dns_errors_and_unconfigured_selector_are_not_deviations():
    result = mail_domain_check.evaluate(SPEC, _resolver(GOOD, failing={("example.org", "TXT"), ("example.org", "CAA")}))
    assert result["spf"] == "error" and result["caa"] == "error" and mail_domain_check.problems(result) == []
    result = mail_domain_check.evaluate(mail_domain_check.Target("example.org", None, None), _resolver(GOOD))
    assert result["dkim"] == "not_configured" and mail_domain_check.problems(result) == []


def test_target_only_from_configuration(db, monkeypatch):
    monkeypatch.setattr(settings, "mail_domain_check_domain", "Example.ORG.")
    monkeypatch.setattr(settings, "mail_dkim_selector", "s1233705")
    monkeypatch.setattr(settings, "mail_spf_include", "bad include")
    spec = mail_domain_check.target(db)
    assert (spec.domain, spec.selector, spec.spf_include) == ("example.org", "s1233705", None)
    monkeypatch.setattr(settings, "mail_domain_check_domain", "../etc")
    assert mail_domain_check.target(None).domain is None


def _health(db, monkeypatch, stored):
    from app.services import system_health_service

    monkeypatch.setattr(settings, "mail_domain_check_domain", "example.org")
    monkeypatch.setattr(mail_domain_check, "load", lambda: stored)
    return system_health_service._check_mail_domain(db)


def test_health_check_states(db, monkeypatch):
    now = int(time.time())
    good = {**mail_domain_check.evaluate(SPEC, _resolver(GOOD)), "checked_at": now}
    check = _health(db, monkeypatch, good)
    assert check.status == "ok" and check.params["state"] == "ok" and check.params["dmarc"] == "none"

    bad = {**good, "dmarc": "missing", "caa": "missing"}
    check = _health(db, monkeypatch, bad)
    assert check.status == "warning" and check.params["missing"] == "DMARC, CAA"

    assert _health(db, monkeypatch, None).params["state"] == "pending"
    assert _health(db, monkeypatch, {**good, "domain": "other.example"}).params["state"] == "pending"
    stale = _health(db, monkeypatch, {**bad, "checked_at": now - mail_domain_check.STALE_AFTER_SECONDS - 10})
    assert stale.status == "unknown" and stale.params["state"] == "stale"
    assert _health(db, monkeypatch, {**good, "spf": "error"}).status == "unknown"

    monkeypatch.setattr(settings, "mail_domain_check_domain", None)
    from app.services import system_health_service

    monkeypatch.setattr(mail_domain_check, "target", lambda _db: mail_domain_check.Target(None, None, None))
    assert system_health_service._check_mail_domain(db).params["state"] == "not_configured"


def test_warning_becomes_problem_with_german_ntfy_text(db, monkeypatch):
    from app.schemas.admin import HealthCheckRead
    from app.services import system_alert_service

    check = HealthCheckRead(key="mail_domain", status="warning", params={"state": "warning", "domain": "example.org", "missing": "DMARC"})
    message = system_alert_service._check_message(check)
    assert "example.org" in message and "DMARC" in message and "RUNBOOK 40" in message
    assert system_alert_service._CHECK_PROBLEM_TITLES_DE["mail_domain"]


def test_run_job_stores_result_and_skips_without_domain(db, monkeypatch):
    saved = []
    monkeypatch.setattr(mail_domain_check, "save", saved.append)
    monkeypatch.setattr(mail_domain_check, "target", lambda _db: SPEC)
    result = mail_domain_check.run_job(db, _resolver(GOOD))
    assert saved == [result] and result["domain"] == "example.org"
    monkeypatch.setattr(mail_domain_check, "target", lambda _db: mail_domain_check.Target(None, None, None))
    assert mail_domain_check.run_job(db, _resolver(GOOD)) is None and len(saved) == 1


def test_job_is_registered_with_lock_id():
    from app.core.job_registry import JOBS_BY_NAME, MANUAL_JOB_NAMES
    from app.core.lock_ids import BACKGROUND_LOCK_IDS

    assert "mail_domain_check" in BACKGROUND_LOCK_IDS and "mail_domain_check" in JOBS_BY_NAME
    assert "mail_domain_check" in MANUAL_JOB_NAMES
