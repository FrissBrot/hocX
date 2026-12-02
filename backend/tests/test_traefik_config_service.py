"""Regression tests for traefik_config_service (previously zero coverage) - generates the
Traefik dynamic file-provider config (tenant-domains.yml) straight from tenant_domain rows.
Audit flagged this as injection-relevant: `domain` is user-supplied (a tenant admin types it
in when registering a custom domain) and gets interpolated directly into a Traefik routing
rule string (`Host(`{domain}`)`). Since the whole document is built as a Python dict and only
serialized to YAML at the very end via yaml.safe_dump, a malicious domain value can't break out
of the YAML structure or inject new routers/keys - it can at most end up as a syntactically odd
but still single, contained string value. These tests pin exactly that: the output is always
valid YAML with the expected router shape, and no domain string (however adversarial) produces
extra top-level keys, extra routers, or invalid YAML.

IMPORTANT: settings.traefik_dynamic_config_dir (`app/core/config.py`) is, in the real running
stack, bind-mounted straight into the live Traefik container (docker-compose.yml ->
./infra/traefik/dynamic:/app/traefik_dynamic) and already contains real production routing for
at least one real tenant custom domain. Every test here MUST monkeypatch that path to an
isolated tmp directory before calling regenerate() - never let a test run against the real
path, which would rewrite live production routing.
"""
from __future__ import annotations

import os

import pytest
import yaml

from app.models import TenantDomain
from app.services import traefik_config_service
from app.services.admin_tenant_service import AdminTenantService
from tests.factories import grant_tenant_feature, make_tenant

NOT_ADMIN = " && !PathPrefix(`/api/admin`) && !PathPrefix(`/admin`)"


def _make_domain(db, tenant_id: int, domain: str, purpose: str = "app", status: str = "active") -> TenantDomain:
    row = TenantDomain(
        tenant_id=tenant_id,
        purpose=purpose,
        domain=domain,
        verification_token="tok-" + os.urandom(4).hex(),
        status=status,
    )
    db.add(row)
    db.flush()
    return row


def _regenerate_into_tmp(monkeypatch, tmp_path, db) -> dict:
    monkeypatch.setattr(traefik_config_service.settings, "traefik_dynamic_config_dir", str(tmp_path))
    traefik_config_service.regenerate(db)
    path = tmp_path / "tenant-domains.yml"
    with open(path, "r") as fh:
        return yaml.safe_load(fh) or {}


def test_regenerate_writes_valid_config_for_active_app_domain(db, monkeypatch, tmp_path):
    tenant = make_tenant(db, "Traefik Test Verein")
    grant_tenant_feature(db, tenant.id)
    domain_row = _make_domain(db, tenant.id, "verein.example.com", purpose="app", status="active")

    config = _regenerate_into_tmp(monkeypatch, tmp_path, db)

    routers = config["http"]["routers"]
    frontend_key = f"tenant-app-{domain_row.id}-frontend"
    assert frontend_key in routers
    assert routers[frontend_key]["rule"] == "Host(`verein.example.com`)" + NOT_ADMIN
    assert routers[frontend_key]["service"] == "hocx-frontend@docker"


def test_regenerate_writes_file_group_readable_not_world_readable(db, monkeypatch, tmp_path):
    """deploy.sh hardens infra/traefik/dynamic to mode 0660/group-5001-only before every
    deploy and refuses to proceed otherwise ("... muss fuer die Container-Gruppe 5001
    vorbereitet werden"). open()'s default mode is umask-dependent (typically 0644,
    world-readable) - without an explicit chmod, every regenerate() call would silently
    re-break that hardening and fail the next deploy's permission check."""
    tenant = make_tenant(db, "Permissions Test Verein")
    grant_tenant_feature(db, tenant.id)
    _make_domain(db, tenant.id, "perms.example.com", purpose="app", status="active")

    monkeypatch.setattr(traefik_config_service.settings, "traefik_dynamic_config_dir", str(tmp_path))
    traefik_config_service.regenerate(db)

    mode = os.stat(tmp_path / "tenant-domains.yml").st_mode & 0o777
    assert mode == 0o660


def test_regenerate_ignores_pending_domains(db, monkeypatch, tmp_path):
    tenant = make_tenant(db, "Pending Domain Verein")
    grant_tenant_feature(db, tenant.id)
    _make_domain(db, tenant.id, "pending.example.com", purpose="app", status="pending")

    config = _regenerate_into_tmp(monkeypatch, tmp_path, db)

    routers = (config.get("http") or {}).get("routers") or {}
    assert not any("pending.example.com" in str(r) for r in routers.values())


def test_regenerate_with_no_active_domains_writes_empty_document(db, monkeypatch, tmp_path):
    """Traefik's file provider errors on an explicit-but-empty `http.routers: {}` map, so when
    there is nothing to route, regenerate() must write an entirely empty YAML document (`{}` /
    None) rather than `{"http": {"routers": {}}}`. Any pre-existing active tenant_domain rows
    (there are real ones in this shared dev DB) are hidden for the duration of this test by
    flipping them to 'pending' within the test's own rolled-back transaction."""
    db.execute(
        TenantDomain.__table__.update().where(TenantDomain.status == "active").values(status="pending")
    )

    config = _regenerate_into_tmp(monkeypatch, tmp_path, db)

    assert not config


def test_regenerate_abgabebox_purpose_produces_abgabebox_routers(db, monkeypatch, tmp_path):
    tenant = make_tenant(db, "Abgabebox Verein")
    grant_tenant_feature(db, tenant.id)
    domain_row = _make_domain(db, tenant.id, "box.example.com", purpose="abgabebox", status="active")

    config = _regenerate_into_tmp(monkeypatch, tmp_path, db)

    routers = config["http"]["routers"]
    frontend_key = f"tenant-abgabebox-{domain_row.id}-frontend"
    assert routers[frontend_key]["rule"] == "Host(`box.example.com`)" + NOT_ADMIN
    assert routers[frontend_key]["service"] == "hocx-abgabebox-frontend@docker"
    # Echtheitsprüfung: eigener Router vor dem Upload-Router (sonst 151-MiB-Body, In-Flight 2)
    verify = routers[f"tenant-abgabebox-{domain_row.id}-verify"]
    assert verify["rule"] == "Host(`box.example.com`) && Path(`/api/public/verify`) && Method(`POST`)"
    assert verify["priority"] > routers[f"tenant-abgabebox-{domain_row.id}-upload"]["priority"]
    assert verify["middlewares"] == ["abgabebox-verify-ratelimit@docker", "abgabebox-verify-body-limit@docker"]


def test_regenerate_malicious_domain_string_stays_a_single_contained_value(db, monkeypatch, tmp_path):
    """A domain value crafted to look like it could break out of the YAML/rule structure
    (backticks matching Traefik's Host() quoting, embedded newlines, YAML-special characters)
    must still round-trip as a single opaque string - never additional YAML keys, never a
    second router, never invalid YAML that fails to parse."""
    tenant = make_tenant(db, "Injection Test Verein")
    grant_tenant_feature(db, tenant.id)
    malicious = "evil.example.com`) || Host(`attacker.example.com"
    domain_row = _make_domain(db, tenant.id, malicious, purpose="app", status="active")

    config = _regenerate_into_tmp(monkeypatch, tmp_path, db)

    routers = config["http"]["routers"]
    frontend_key = f"tenant-app-{domain_row.id}-frontend"
    assert frontend_key in routers
    # Exactly the routers this one active domain should produce - no extras injected.
    assert {name for name in routers if name.startswith(f"tenant-app-{domain_row.id}-")} == {
        frontend_key,
        f"tenant-app-{domain_row.id}-backend",
        f"tenant-app-{domain_row.id}-auth",
        f"tenant-app-{domain_row.id}-word-import",
        f"tenant-app-{domain_row.id}-gallery-upload",
        f"tenant-app-{domain_row.id}-mfa-totp-verify",
        f"tenant-app-{domain_row.id}-tenant-by-domain",
    }
    # The malicious string is preserved verbatim as one opaque value inside the rule -
    # it did not fragment into separate YAML structure.
    assert routers[frontend_key]["rule"] == f"Host(`{malicious}`)" + NOT_ADMIN


def test_regenerate_newline_in_domain_does_not_produce_extra_yaml_keys(db, monkeypatch, tmp_path):
    """A domain containing an embedded newline is the classic YAML-injection vector (a naive
    f-string dump could let it terminate the current mapping entry and start a new top-level
    key). yaml.safe_dump must block-quote/escape it so the parsed structure still contains
    exactly one router set for this domain."""
    tenant = make_tenant(db, "Newline Verein")
    grant_tenant_feature(db, tenant.id)
    malicious = "evil.example.com\nfake-key: fake-value"
    domain_row = _make_domain(db, tenant.id, malicious, purpose="app", status="active")

    config = _regenerate_into_tmp(monkeypatch, tmp_path, db)

    routers = config["http"]["routers"]
    frontend_key = f"tenant-app-{domain_row.id}-frontend"
    assert routers[frontend_key]["rule"] == f"Host(`{malicious}`)" + NOT_ADMIN
    # No stray "fake-key" ever appears as a real top-level router or config key.
    assert "fake-key" not in config
    assert "fake-key" not in config.get("http", {})


def test_regenerate_excludes_active_domain_whose_tenant_lost_the_feature(db, monkeypatch, tmp_path):
    """security-audit FEAT-01: require_feature("custom_domain") only gates create_domain/
    verify_domain - once a domain is 'active', regenerate() used to serve it forever, even
    after the feature was revoked (manual downgrade, or a tenant import that never assigns the
    feature at all, see FEAT-02). No `grant_tenant_feature` call here on purpose."""
    tenant = make_tenant(db, "Downgraded Verein")
    _make_domain(db, tenant.id, "downgraded.example.com", purpose="app", status="active")

    config = _regenerate_into_tmp(monkeypatch, tmp_path, db)

    routers = (config.get("http") or {}).get("routers") or {}
    assert not any("downgraded.example.com" in str(r) for r in routers.values())


def test_regenerate_reincludes_domain_once_feature_is_granted(db, monkeypatch, tmp_path):
    tenant = make_tenant(db, "Regranted Verein")
    domain_row = _make_domain(db, tenant.id, "regranted.example.com", purpose="app", status="active")

    before = _regenerate_into_tmp(monkeypatch, tmp_path, db)
    assert not any("regranted.example.com" in str(r) for r in (before.get("http") or {}).get("routers", {}).values())

    grant_tenant_feature(db, tenant.id)
    after = _regenerate_into_tmp(monkeypatch, tmp_path, db)
    routers = after["http"]["routers"]
    assert routers[f"tenant-app-{domain_row.id}-frontend"]["rule"] == "Host(`regranted.example.com`)" + NOT_ADMIN


def test_revoking_custom_domain_feature_immediately_drops_the_domain_from_traefik_config(db, monkeypatch, tmp_path):
    """security-audit FEAT-01: regenerate() only runs at startup and after domain
    create/verify/delete - without AdminTenantService.update_tenant_features() also triggering
    it, a revoked feature would leave the domain routed until one of those unrelated events
    happens to fire next."""
    tenant = make_tenant(db, "Live Downgrade Verein")
    grant_tenant_feature(db, tenant.id)
    _make_domain(db, tenant.id, "live-downgrade.example.com", purpose="app", status="active")
    monkeypatch.setattr(traefik_config_service.settings, "traefik_dynamic_config_dir", str(tmp_path))

    # Sanity check: the domain is actually being served before the revoke.
    traefik_config_service.regenerate(db)
    before_path = tmp_path / "tenant-domains.yml"
    with open(before_path) as fh:
        before = yaml.safe_load(fh) or {}
    assert any("live-downgrade.example.com" in str(r) for r in (before.get("http") or {}).get("routers", {}).values())

    AdminTenantService().update_tenant_features(db, tenant.id, [], admin_id=1)

    with open(before_path) as fh:
        after = yaml.safe_load(fh) or {}
    routers = (after.get("http") or {}).get("routers") or {}
    assert not any("live-downgrade.example.com" in str(r) for r in routers.values())


def test_custom_domains_use_release_upload_middlewares_and_prefix(monkeypatch):
    monkeypatch.setattr(traefik_config_service.settings, 'router_prefix', 'release-test')
    monkeypatch.setattr(traefik_config_service.settings, 'traefik_middleware_prefix', 'release-test-')
    gallery = traefik_config_service._app_routers('photos.example.com', 1)['tenant-app-1-gallery-upload']
    box = traefik_config_service._abgabebox_routers('box.example.com', 2)['tenant-abgabebox-2-upload']
    assert gallery['service'] == 'release-test-gallery-upload@docker'
    assert gallery['middlewares'] == ['release-test-gallery-upload-inflight@docker']
    assert box['service'] == 'release-test-abgabebox-backend@docker'
    assert 'release-test-abgabebox-upload-body-limit@docker' in box['middlewares']


def test_public_routers_limit_concurrent_requests_per_ip(db, monkeypatch, tmp_path):
    """MAIN-OPS-013: Custom-Domains bekommen dieselben Inflight-Grenzen pro IP wie die
    Hauptdomain (Middlewares aus den Compose-Labels)."""
    tenant = make_tenant(db, "Inflight Verein")
    grant_tenant_feature(db, tenant.id)
    app_row = _make_domain(db, tenant.id, "inflight.example.com", purpose="app")
    box_row = _make_domain(db, tenant.id, "abgabe.inflight.example.com", purpose="abgabebox")

    routers = _regenerate_into_tmp(monkeypatch, tmp_path, db)["http"]["routers"]
    prefix = traefik_config_service.settings.traefik_middleware_prefix

    assert f"{prefix}web-inflight@docker" in routers[f"tenant-app-{app_row.id}-frontend"]["middlewares"]
    assert f"{prefix}api-inflight@docker" in routers[f"tenant-app-{app_row.id}-backend"]["middlewares"]
    assert f"{prefix}api-inflight@docker" in routers[f"tenant-abgabebox-{box_row.id}-backend"]["middlewares"]
    assert f"{prefix}api-inflight@docker" in routers[f"tenant-abgabebox-{box_row.id}-public-get"]["middlewares"]



# --- Wartungsseite (RUNBOOK Abschnitt 20) ------------------------------------------------------


def _with_maintenance_file(tmp_path):
    (tmp_path / "maintenance.yml").write_text("http: {}\n")


def test_without_maintenance_file_no_maintenance_references(db, monkeypatch, tmp_path):
    """Fehlt maintenance.yml im Verzeichnis, darf kein Router auf ihre Middlewares zeigen -
    Traefik schaltete sonst jeden Router der Mandanten-Domains ab."""
    tenant = make_tenant(db, "Ohne Wartungsseite Verein")
    grant_tenant_feature(db, tenant.id)
    _make_domain(db, tenant.id, "ohne.example.com", purpose="app")

    config = _regenerate_into_tmp(monkeypatch, tmp_path, db)

    assert "maintenance" not in yaml.safe_dump(config)


def test_maintenance_errors_and_fallbacks_for_every_domain_kind(db, monkeypatch, tmp_path):
    tenant = make_tenant(db, "Wartungsseite Verein")
    grant_tenant_feature(db, tenant.id)
    grant_tenant_feature(db, tenant.id, "verify_domain")
    app_row = _make_domain(db, tenant.id, "app.wartung.example.com", purpose="app")
    box_row = _make_domain(db, tenant.id, "box.wartung.example.com", purpose="abgabebox")
    verify_row = _make_domain(db, tenant.id, "verify.wartung.example.com", purpose="verify")
    _with_maintenance_file(tmp_path)

    routers = _regenerate_into_tmp(monkeypatch, tmp_path, db)["http"]["routers"]

    expected_html = {
        f"tenant-app-{app_row.id}": "maintenance-errors@file",
        f"tenant-abgabebox-{box_row.id}": "maintenance-errors-abgabebox@file",
        f"tenant-verify-{verify_row.id}": "maintenance-errors-abgabebox@file",
    }
    for base, html_errors in expected_html.items():
        own = {name: router for name, router in routers.items() if name.startswith(base + "-")}
        fallback, fallback_api = own.pop(f"{base}-fallback"), own.pop(f"{base}-fallback-api")
        # errors-Middleware zuerst an jedem App-Router, HTML für Frontends, JSON für APIs
        for name, router in own.items():
            first = router["middlewares"][0]
            is_html = router["service"].endswith("frontend@docker")
            assert first == (html_errors if is_html else "maintenance-errors-api@file"), (name, first)
            assert router["priority"] > fallback["priority"]
            if not is_html:
                assert router["priority"] > fallback_api["priority"], name
        # Ausweich-Router: Dienst und Middlewares aus dem Dateiprovider, niedrigste Priorität
        assert fallback["service"] == fallback_api["service"] == "maintenance-page@file"
        assert fallback["priority"] == 1 and fallback_api["priority"] == 50
        assert fallback_api["middlewares"] == ["maintenance-path-api@file"]
        frontend_priorities = [r["priority"] for r in own.values() if r["service"].endswith("frontend@docker")]
        assert max(frontend_priorities) < fallback_api["priority"]

    assert routers[f"tenant-app-{app_row.id}-fallback"]["rule"] == (
        "Host(`app.wartung.example.com`) && !PathPrefix(`/api/admin`) && !PathPrefix(`/admin`)"
    )
    assert routers[f"tenant-app-{app_row.id}-fallback"]["middlewares"] == ["maintenance-path-hocx@file"]
    assert routers[f"tenant-abgabebox-{box_row.id}-fallback"]["middlewares"] == ["maintenance-path-abgabebox@file"]
    # Prüf-Domain: nur die Pfade ihrer Router - andere Pfade bleiben im Normalbetrieb 404.
    verify_fallback = routers[f"tenant-verify-{verify_row.id}-fallback"]["rule"]
    assert verify_fallback.startswith("Host(`verify.wartung.example.com`) && (Path(`/`)")
    assert "PathPrefix(`/verify`)" in verify_fallback
    assert "/api/public/verify" in routers[f"tenant-verify-{verify_row.id}-fallback-api"]["rule"]
    # Bestehende Middlewares bleiben erhalten (hinter der errors-Middleware)
    prefix = traefik_config_service.settings.traefik_middleware_prefix
    assert routers[f"tenant-app-{app_row.id}-frontend"]["middlewares"] == ["maintenance-errors@file", f"{prefix}web-inflight@docker"]


# ── SEC-AUTH-001: Plattform-Admin nie über Mandanten-Domains ───────────────────────────────


def _admin_matching_rule(rule: str) -> bool:
    """Grobe Auswertung: matcht eine Regel einen Pfad unter /api/admin oder /admin? Jede Regel,
    die eine Mandanten-Domain auf das Frontend oder ein /api-Backend leitet, muss die Admin-Pfade
    ausdrücklich ausschliessen (oder auf einen anderen, festen Pfad beschränkt sein)."""
    narrow = ("Path(`/", "PathPrefix(`/api/public", "PathPrefix(`/api/tools", "PathPrefix(`/verify")
    if any(marker in rule for marker in narrow) and "PathPrefix(`/api`)" not in rule:
        return False
    return not ("!PathPrefix(`/api/admin`)" in rule and "!PathPrefix(`/admin`)" in rule)


@pytest.mark.parametrize("with_maintenance", [False, True])
def test_no_tenant_router_matches_admin_paths(db, monkeypatch, tmp_path, with_maintenance):
    # Mit Wartungsseite (maintenance.yml vorhanden) kommen die Ausweich-Router dazu - auch sie
    # dürfen Admin-Pfade auf Mandanten-Domains nicht abdecken.
    if with_maintenance:
        _with_maintenance_file(tmp_path)
    tenant = make_tenant(db, "Admin-Isolation Verein")
    grant_tenant_feature(db, tenant.id)
    grant_tenant_feature(db, tenant.id, "verify_domain")
    _make_domain(db, tenant.id, "app.isolation.example", purpose="app")
    _make_domain(db, tenant.id, "box.isolation.example", purpose="abgabebox")
    _make_domain(db, tenant.id, "verify.isolation.example", purpose="verify")

    routers = _regenerate_into_tmp(monkeypatch, tmp_path, db)["http"]["routers"]

    ours = {name: r for name, r in routers.items() if "isolation.example" in r["rule"]}
    assert len(ours) >= 10
    leaking = sorted(name for name, r in ours.items() if _admin_matching_rule(r["rule"]))
    assert leaking == []
    for router in ours.values():
        assert router["entryPoints"] == ["websecure"]


def test_reserved_system_domains(monkeypatch):
    for key, value in {
        "traefik_domain": "app.hocx.example",
        "traefik_abgabebox_domain": "upload.hocx.example",
        "traefik_admin_domain": "admin.hocx.example",
        "traefik_docs_domain": "docs.hocx.example",
        "traefik_website_domain": "www.hocx.example",
    }.items():
        monkeypatch.setattr(traefik_config_service.settings, key, value)

    for domain in (
        "app.hocx.example", "UPLOAD.hocx.example", "admin.hocx.example.", "docs.hocx.example",
        "www.hocx.example", "x.admin.hocx.example", "a.b.admin.hocx.example",
    ):
        assert traefik_config_service.is_reserved_domain(domain), domain
    for domain in ("verein.example", "admin.verein.example", "badadmin.hocx.example", "hocx.example", ""):
        assert not traefik_config_service.is_reserved_domain(domain), domain


def test_regenerate_skips_reserved_domains_from_old_data(db, monkeypatch, tmp_path):
    """Vor SEC-AUTH-001 angelegte oder importierte Zeilen: nie neben den Systemroutern routen."""
    monkeypatch.setattr(traefik_config_service.settings, "traefik_admin_domain", "admin.hocx.example")
    tenant = make_tenant(db, "Reserviert Verein")
    grant_tenant_feature(db, tenant.id)
    _make_domain(db, tenant.id, "admin.hocx.example", purpose="app")
    _make_domain(db, tenant.id, "panel.admin.hocx.example", purpose="abgabebox")

    config = _regenerate_into_tmp(monkeypatch, tmp_path, db)

    rules = " ".join(r["rule"] for r in (config.get("http") or {}).get("routers", {}).values())
    assert "admin.hocx.example" not in rules


def test_custom_app_domain_has_auth_ratelimit_routers(db, monkeypatch, tmp_path):
    """SEC-AUTH-007: TOTP-Prüfung und tenant-by-domain auf Mandanten-Domains mit denselben
    Ratelimits wie auf der Hauptdomain (vorher nur das allgemeine api-inflight)."""
    tenant = make_tenant(db, "Ratelimit Verein")
    grant_tenant_feature(db, tenant.id)
    row = _make_domain(db, tenant.id, "app.ratelimit.example", purpose="app")

    routers = _regenerate_into_tmp(monkeypatch, tmp_path, db)["http"]["routers"]

    prefix = traefik_config_service.settings.traefik_middleware_prefix
    service_prefix = traefik_config_service.settings.router_prefix
    for name, path, method in (("mfa-totp-verify", "/api/auth/mfa/totp/verify", "POST"), ("tenant-by-domain", "/api/auth/tenant-by-domain", "GET")):
        router = routers[f"tenant-app-{row.id}-{name}"]
        assert router["rule"] == f"Host(`app.ratelimit.example`) && Path(`{path}`) && Method(`{method}`)"
        assert router["middlewares"] == [f"{prefix}{name}-ratelimit@docker"]
        assert router["service"] == f"{service_prefix}-{name}@docker"
        # über dem allgemeinen Backend-Router der Domain
        assert router["priority"] > routers[f"tenant-app-{row.id}-backend"]["priority"]


# --- 1.10.2: tenant-domains.yml nicht ersetzbar (Besitzer falsch, Sticky-Verzeichnis) ----------------
def test_failed_replace_leaves_no_tmp_file_and_keeps_existing_file(db, monkeypatch, tmp_path):
    monkeypatch.setattr(traefik_config_service.settings, "traefik_dynamic_config_dir", str(tmp_path))
    existing = tmp_path / "tenant-domains.yml"
    existing.write_text("# letzter gültiger Stand\n")

    def denied(_src, _dst):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(traefik_config_service.os, "replace", denied)
    monkeypatch.setattr(traefik_config_service, "_last_write_error", None)
    with pytest.raises(PermissionError):
        traefik_config_service.regenerate(db)
    assert traefik_config_service.last_write_error() is not None
    assert sorted(p.name for p in tmp_path.iterdir()) == ["tenant-domains.yml"]
    assert existing.read_text() == "# letzter gültiger Stand\n"


def test_startup_continues_when_traefik_file_is_not_writable(monkeypatch):
    from app import main
    from app.core import error_log

    recorded = []

    def denied(_db):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(main.traefik_config_service, "regenerate", denied)
    monkeypatch.setattr(
        main.traefik_config_service,
        "routing_file_info",
        lambda *_a: {"exists": True, "owner": 0, "own_uid": 5000, "age_minutes": 42, "symlink": False, "path": "x"},
    )
    monkeypatch.setattr(error_log, "record_system_error", lambda _db, *, exc, **_kw: recorded.append(str(exc)))
    main.ensure_traefik_dynamic_config()
    assert len(recorded) == 1 and "scripts/deploy.sh" in recorded[0]
    # Besitzer und Alter stehen in der Meldung
    assert "uid 0" in recorded[0] and "42 Minuten" in recorded[0]


def test_startup_still_fails_on_other_errors(monkeypatch):
    from app import main

    def broken(_db):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(main.traefik_config_service, "regenerate", broken)
    with pytest.raises(RuntimeError):
        main.ensure_traefik_dynamic_config()
