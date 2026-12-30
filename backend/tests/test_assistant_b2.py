"""KI-Assistent B2 (1.17): Pakete «Fragen je Monat» im Kontingent, Paket-Anfragen (Assistent und
Speicher) mit Buchen/Ablehnen durch den Plattform-Admin, Mandantentrennung, Konsole (Erlös, Marge,
Aufteilung, CSV ohne Inhalte), Abgleich mit dem Anbieter über einen Fake-Server (/consumptions,
/models), Grenze gleichzeitiger Datenfragen über alle Prozesse."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import admin_assistant as admin_routes
from app.api.routes import admin_package_requests as admin_request_routes
from app.api.routes import assistant as assistant_routes
from app.api.routes import package_requests as request_routes
from app.assistant import credits, infomaniak, metrics, packages, reconcile, settings_service
from app.core.admin_security import CurrentAdmin
from app.core.config import settings
from app.core.features_generated import F
from app.core.security import build_current_user
from app.models import (
    AssistantCheck, AssistantQuestion, InboxItem, PackageRequest, Plan, PlatformAdmin, StoragePackage, Tenant, TenantAssistantCreditPackage,
    TenantStoragePackage,
)
from app.services import admin_overview_service, package_request_service
from tests.factories import grant_tenant_feature, make_app_user, make_tenant

BASE_URL = "https://api.infomaniak.com/2/ai/4242/openai/v1"


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    monkeypatch.setattr(request_routes, "enforce_rate_limit", lambda *args, **kwargs: None)
    monkeypatch.setattr(admin_routes, "enforce_rate_limit", lambda *args, **kwargs: None)
    monkeypatch.setattr(admin_overview_service, "invalidate_nav_counts", lambda: None)


@pytest.fixture
def fake_api():
    fake = infomaniak.FakeInfomaniak(responses={}, calls=[])
    infomaniak.set_fetcher_override(fake)
    yield fake
    infomaniak.set_fetcher_override(None)


def _user(db, app_user):
    user = build_current_user(db, app_user)
    user.auth_time = datetime.now(UTC)
    return user


def _admin(db, role: str = "owner") -> CurrentAdmin:
    admin = PlatformAdmin(email=f"b2-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name=f"Admin {role}", role=role)
    db.add(admin)
    db.flush()
    return CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=role)


def _org(db, *, quota: int | None = 100, role: str = "admin", feature: bool = True, name: str = "Paket Org"):
    code = f"b2_{uuid.uuid4().hex[:10]}"
    db.add(Plan(code=code, name=f"Plan {code}", included_assistant_credits=quota))
    db.flush()
    tenant = make_tenant(db, name)
    tenant.plan_code = code
    if feature:
        grant_tenant_feature(db, tenant.id, F.ASSISTANT.value)
    person = make_app_user(db, f"b2-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code=role)
    db.flush()
    return tenant, person


def _package(db, code: str | None = None, *, credits_: int = 200, price: int | None = 1500, bookable: bool = True) -> str:
    code = code or f"q{uuid.uuid4().hex[:8]}"
    packages.upsert(db, code, name=f"Paket {code}", credits=credits_, price_monthly_rp=price, price_yearly_rp=None, sort_order=0,
                    is_bookable=bookable)
    return code


def _storage_package(db, *, gb: int = 10) -> str:
    code = f"s{uuid.uuid4().hex[:8]}"
    db.add(StoragePackage(code=code, name=f"{gb} GB", bytes=gb * 1024**3, price_monthly_rp=500, sort_order=0, is_bookable=True))
    db.flush()
    return code


# ── Kontingent mit Paketen ───────────────────────────────────────────────────────────────────

def test_quota_is_plan_plus_packages_and_usage_shows_composition(db):
    tenant, person = _org(db, quota=100)
    code = _package(db, credits_=200)
    assert credits.quota(db, tenant.id) == 100
    packages.set_quantity(db, tenant.id, code, 2, admin_id=None)
    assert credits.quota(db, tenant.id) == 500
    usage = credits.tenant_usage(db, tenant.id)
    assert usage["quota"] == 500
    assert usage["composition"]["plan"] == 100
    assert usage["composition"]["packages"] == [{"code": code, "name": f"Paket {code}", "credits": 200, "quantity": 2}]
    # «Letzte Monate» zeigt je Monat das Kontingent; mangels historischem Snapshot das aktuelle Kontingent.
    assert usage["history"] and all(row["quota"] == 500 for row in usage["history"])
    # Keine Einkaufs- oder Preisangaben in der Anzeige der Organisation
    assert "price_monthly_rp" not in json.dumps(usage, default=str)
    packages.set_quantity(db, tenant.id, code, 0, admin_id=None)
    assert credits.quota(db, tenant.id) == 100


def test_package_in_use_cannot_be_deleted(db):
    tenant, _ = _org(db)
    code = _package(db)
    packages.set_quantity(db, tenant.id, code, 1, admin_id=None)
    with pytest.raises(packages.PackageInUse):
        packages.delete(db, code)
    packages.set_quantity(db, tenant.id, code, 0, admin_id=None)
    assert packages.delete(db, code) is True


# ── Paket-Anfrage der Organisation ───────────────────────────────────────────────────────────

def test_request_assistant_package_book_and_notify(db):
    tenant, person = _org(db, quota=50)
    user = _user(db, person)
    code = _package(db, credits_=100)
    state = request_routes.post_package_request(request_routes.RequestCreate(kind="assistant", package_code=code, quantity=2), db=db, user=user)
    assert state["items"][0]["status"] == "open" and state["items"][0]["quantity"] == 2
    assert any(item["code"] == code for item in state["options"]["assistant"])
    # Höchstens eine offene Anfrage je Art
    with pytest.raises(HTTPException) as exc:
        request_routes.post_package_request(request_routes.RequestCreate(kind="assistant", package_code=code), db=db, user=user)
    assert exc.value.status_code == 409
    assert package_request_service.open_count(db) >= 1

    admin = _admin(db)
    request_id = uuid.UUID(state["items"][0]["id"])
    result = admin_request_routes.book_package_request(request_id, db=db, admin=admin)
    assert any(item["id"] == str(request_id) and item["status"] == "booked" for item in result["items"])
    assert credits.quota(db, tenant.id) == 250
    # Zweites Buchen ist kein zweites Paket
    with pytest.raises(HTTPException) as exc:
        admin_request_routes.book_package_request(request_id, db=db, admin=admin)
    assert exc.value.status_code == 409
    assert credits.quota(db, tenant.id) == 250
    notes = db.scalars(select(InboxItem).where(InboxItem.tenant_id == tenant.id, InboxItem.kind == "platform.package_booked")).all()
    assert [note.user_id for note in notes] == [person.id]
    assert notes[0].subject_type == "package_request" and notes[0].subject_ref == "assistant"


def test_request_storage_package_book_recomputes_quota_and_reject_notifies(db):
    tenant, person = _org(db, quota=None, feature=False)
    user = _user(db, person)
    code = _storage_package(db, gb=10)
    # Assistent-Paket ohne gebuchten Assistenten: abgelehnt
    assistant_code = _package(db)
    with pytest.raises(HTTPException) as exc:
        request_routes.post_package_request(request_routes.RequestCreate(kind="assistant", package_code=assistant_code), db=db, user=user)
    assert exc.value.status_code == 403
    state = request_routes.post_package_request(request_routes.RequestCreate(kind="storage", package_code=code, quantity=3), db=db, user=user)
    admin = _admin(db)
    admin_request_routes.book_package_request(uuid.UUID(state["items"][0]["id"]), db=db, admin=admin)
    db.expire_all()
    row = db.scalar(select(TenantStoragePackage).where(TenantStoragePackage.tenant_id == tenant.id, TenantStoragePackage.package_code == code))
    assert row.quantity == 3
    assert db.get(Tenant, tenant.id).storage_quota_bytes == 30 * 1024**3
    # Zweite Anfrage, abgelehnt: nichts gebucht, Mitteilung
    state = request_routes.post_package_request(request_routes.RequestCreate(kind="storage", package_code=code), db=db, user=user)
    admin_request_routes.reject_package_request(uuid.UUID(state["items"][0]["id"]), db=db, admin=admin)
    db.expire_all()
    assert db.scalar(select(TenantStoragePackage.quantity).where(TenantStoragePackage.tenant_id == tenant.id)) == 3
    assert db.scalar(select(InboxItem.id).where(InboxItem.tenant_id == tenant.id, InboxItem.kind == "platform.package_rejected")) is not None


def test_request_only_bookable_packages_and_settings_manage(db):
    tenant, person = _org(db)
    user = _user(db, person)
    hidden = _package(db, bookable=False)
    with pytest.raises(HTTPException) as exc:
        request_routes.post_package_request(request_routes.RequestCreate(kind="assistant", package_code=hidden), db=db, user=user)
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        request_routes.post_package_request(request_routes.RequestCreate(kind="storage", package_code="gibt-es-nicht"), db=db, user=user)
    assert exc.value.status_code == 422
    reader = make_app_user(db, f"b2-reader-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id, role_code="reader")
    with pytest.raises(HTTPException) as exc:
        request_routes.get_package_requests(db=db, user=_user(db, reader))
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        request_routes.post_package_request(request_routes.RequestCreate(kind="assistant", package_code=_package(db)), db=db,
                                            user=_user(db, reader))
    assert exc.value.status_code == 403


def test_foreign_tenant_cannot_see_or_withdraw_request(db):
    tenant, person = _org(db, name="Org A")
    _, other_person = _org(db, name="Org B")
    code = _package(db)
    state = request_routes.post_package_request(request_routes.RequestCreate(kind="assistant", package_code=code), db=db,
                                                user=_user(db, person))
    request_id = uuid.UUID(state["items"][0]["id"])
    other_user = _user(db, other_person)
    assert request_routes.get_package_requests(db=db, user=other_user)["items"] == []
    with pytest.raises(HTTPException) as exc:
        request_routes.withdraw_package_request(request_id, db=db, user=other_user)
    assert exc.value.status_code == 404
    state = request_routes.withdraw_package_request(request_id, db=db, user=_user(db, person))
    assert state["items"][0]["status"] == "withdrawn"
    # Zurückgezogen: neue Anfrage wieder möglich, Admin kann die alte nicht mehr buchen
    with pytest.raises(HTTPException) as exc:
        admin_request_routes.book_package_request(request_id, db=db, admin=_admin(db))
    assert exc.value.status_code == 409


def test_support_admin_cannot_book(db):
    from tests.platform_admin_support import check_route

    with pytest.raises(HTTPException) as exc:
        check_route(_admin(db, role="support"), "PUT /api/admin/assistant/tenant-packages")
    assert exc.value.status_code == 403


# ── Konsole: Erlös, Marge, Aufteilung, CSV ───────────────────────────────────────────────────

def test_console_revenue_margin_breakdown_and_csv_without_content(db):
    tenant, person = _org(db, quota=100, name="=Formel Org")
    code = _package(db, credits_=300, price=2000)
    packages.set_quantity(db, tenant.id, code, 1, admin_id=None)
    credits.record_usage(db, tenant.id, kind="data", free=False, measured=credits.Measured(tokens_in=1000, tokens_out=200, credits=3,
                                                                                         cost_uchf=5_000_000))
    db.add(AssistantQuestion(tenant_id=tenant.id, user_id=person.id, path="data", outcome="answered", stage="M", tool_calls=3,
                             tokens_in=1000, tokens_out=200, placeholders={"person": 4, "amount": 1}))
    db.flush()
    rows = {row["id"]: row for row in metrics.usage_month(db, month=credits.month_of())}
    row = rows[str(tenant.public_id)]
    assert (row["quota"], row["plan_quota"], row["package_quota"]) == (400, 100, 300)
    assert row["revenue_chf"] == 20.0 and row["cost_chf"] == 5.0 and row["margin_chf"] == 15.0
    breakdown = metrics.breakdown(db, since=datetime.now(UTC) - timedelta(days=1))
    stage_m = next(item for item in breakdown["stages"] if item["stage"] == "M")
    assert stage_m["questions"] >= 1 and stage_m["tool_calls"] >= 3
    assert {"type": "person", "count": 4}.items() <= {item["type"]: item for item in breakdown["placeholders"]}["person"].items()
    response = admin_routes.export_assistant_csv(month=None, db=db, admin=_admin(db))
    body = response.body.decode("utf-8-sig")
    assert body.splitlines()[0].startswith("month;tenant_id;name;quota")
    assert "'=Formel Org" in body
    overview = admin_routes._read(db)
    assert {"breakdown_30d", "packages", "requests_open", "checks"} <= set(overview)


def test_admin_tenant_package_assignment(db):
    tenant, _ = _org(db, quota=10)
    admin = _admin(db)
    admin_routes.put_assistant_package("extra-100", admin_routes.PackageWrite(name="100 Fragen", credits=100, price_monthly_rp=900),
                                       db=db, admin=admin)
    admin_routes.put_assistant_tenant_package(admin_routes.TenantPackageUpdate(tenant_id=tenant.public_id, package_code="extra-100",
                                                                               quantity=3), db=db, admin=admin)
    assert credits.quota(db, tenant.id) == 310
    rows = admin_routes.get_assistant_tenant_packages(db=db, admin=admin)
    assert any(row["tenant_id"] == str(tenant.public_id) and row["quantity"] == 3 for row in rows)
    with pytest.raises(HTTPException) as exc:
        admin_routes.put_assistant_tenant_package(admin_routes.TenantPackageUpdate(tenant_id=uuid.uuid4(), package_code="extra-100",
                                                                                   quantity=1), db=db, admin=admin)
    assert exc.value.status_code == 404


def test_tenant_view_contains_composition(db):
    tenant, person = _org(db, quota=20)
    code = _package(db, credits_=50)
    packages.set_quantity(db, tenant.id, code, 1, admin_id=None)
    view = assistant_routes.get_assistant_tenant(db=db, user=_user(db, person))
    assert view["usage"]["quota"] == 70 and view["usage"]["composition"]["plan"] == 20


# ── Abgleich mit dem Anbieter (Fake-Server) ──────────────────────────────────────────────────

def _now() -> datetime:
    return datetime(2026, 12, 15, 6, 0, tzinfo=UTC)


def _seed_tokens(db, tenant_id: int, tokens: int) -> None:
    db.add(AssistantQuestion(tenant_id=tenant_id, path="help", outcome="answered", stage="S", tokens_in=tokens, tokens_out=0,
                             at=datetime(2026, 12, 10, 12, 0, tzinfo=UTC)))
    db.flush()


def test_reconcile_not_configured_runs_quietly(db, monkeypatch):
    monkeypatch.setattr(settings, "assistant_provider", "")
    assert reconcile.run_consumptions(db, now=_now()) == {"status": "not_configured"}
    assert reconcile.run_models(db, now=_now()) == {"status": "not_configured"}
    assert reconcile.open_count(db) == 0


def test_reconcile_deviation_creates_attention_ack_and_reopen(db, fake_api, monkeypatch):
    monkeypatch.setattr(settings, "assistant_provider", "infomaniak")
    monkeypatch.setattr(settings, "assistant_base_url", BASE_URL)
    db.execute(text("DELETE FROM assistant_question WHERE at >= '2026-12-01' AND at < '2026-12-15'"))
    tenant, _ = _org(db)
    _seed_tokens(db, tenant.id, 100_000)
    path = "/1/ai/4242/consumptions"
    # Innerhalb von 10 %: ok (Hülle data, Felder unter usage, Datum als Text; heute zählt nicht)
    fake_api.responses[path] = {"result": "success", "data": [
        {"date": "2026-12-10", "usage": {"prompt_tokens": 95_000, "completion_tokens": 0}},
        {"date": "2026-12-15", "input_tokens": 999_999},
        {"date": "2026-11-30", "total_tokens": 999_999},
    ]}
    assert reconcile.run_consumptions(db, now=_now())["status"] == "ok"
    assert reconcile.open_count(db) == 0
    # Mehr als 10 % Abweichung: Punkt unter «Braucht Aufmerksamkeit»
    fake_api.responses[path] = {"data": [{"day": "2026-12-10", "input_tokens": 150_000, "output_tokens": 0}]}
    result = reconcile.run_consumptions(db, now=_now())
    assert result["status"] == "attention" and result["provider_tokens"] == 150_000 and result["own_tokens"] == 100_000
    assert reconcile.open_count(db) == 1
    assert fake_api.calls[-1] == path
    admin = _admin(db)
    admin_routes.post_assistant_check_acknowledge("consumptions", db=db, admin=admin)
    assert reconcile.open_count(db) == 0
    # Gleicher Fund: bleibt quittiert; anderer Fund: wieder offen
    reconcile.run_consumptions(db, now=_now())
    assert reconcile.open_count(db) == 0
    fake_api.responses[path] = {"data": [{"day": "2026-12-10", "input_tokens": 200_000}]}
    reconcile.run_consumptions(db, now=_now())
    assert reconcile.open_count(db) == 1
    # Keine Inhalte, nur Zahlen
    row = db.get(AssistantCheck, "consumptions")
    assert set(row.numbers) <= {"from", "to", "own_tokens", "provider_tokens", "deviation_percent"}


def test_reconcile_robust_against_unknown_format_and_errors(db, fake_api, monkeypatch):
    monkeypatch.setattr(settings, "assistant_provider", "infomaniak")
    monkeypatch.setattr(settings, "assistant_base_url", BASE_URL)
    path = "/1/ai/4242/consumptions"
    for response, status in (
        ({"data": [{"foo": "bar"}]}, "format_unknown"),           # keine Token-Zahl
        ({"data": [{"total_tokens": 10}]}, "format_unknown"),     # kein Datum: kein Vergleich
        ("kein json-objekt", "format_unknown"),
        ({"result": "error", "error": {"code": "x"}}, "error"),
        (infomaniak.InfomaniakError("unauthorized"), "error"),
        ({"data": [{"day": "2026-12-10", "input_tokens": float("inf")}]}, "format_unknown"),
    ):
        fake_api.responses[path] = response
        assert reconcile.run_consumptions(db, now=_now())["status"] == status
    assert db.get(AssistantCheck, "consumptions").attention is False


def test_models_check_finds_missing_beta_and_price(db, fake_api, monkeypatch):
    monkeypatch.setattr(settings, "assistant_provider", "infomaniak")
    monkeypatch.setattr(settings, "assistant_base_url", BASE_URL)
    # Seit 1.19 laufen alle Stufen auf Gemma; für den Beta-/Preis-Fund ein eigenes Modell auf Stufe M (angepasste Tabelle)
    default = settings_service.DEFAULT_MODELS
    gemma, ministral, mistral = default.S.model, default.S.fallback, "mistralai/Mistral-Small-4-119B-2603"
    models = default.model_copy(update={"M": default.M.model_copy(update={"model": mistral, "price_out": 0.75})})
    settings_service.update_platform(db, admin_id=None, availability="none", paused=False, user_per_minute=6, max_question_chars=2000,
                                     models=models)
    fake_api.responses["/1/ai/models"] = {"result": "success", "data": [
        {"name": gemma, "meta": {"is_beta": False}, "pricing": {"input": 0.20, "output": 0.40}},
        {"name": mistral, "meta": {"is_beta": True}, "pricing": {"input": 0.20, "output": 0.95}},
    ]}
    result = reconcile.run_models(db, now=_now())
    assert result["status"] == "attention"
    findings = db.get(AssistantCheck, "models").findings
    kinds = {(item["type"], item["model"]) for item in findings}
    assert ("missing", ministral) in kinds and ("beta", mistral) in kinds and ("price", mistral) in kinds
    assert ("price", gemma) not in kinds
    assert reconcile.open_count(db) >= 1
    fake_api.responses["/1/ai/models"] = {"data": [{"id": None}]}
    assert reconcile.run_models(db, now=_now())["status"] == "format_unknown"


def test_parsers_tolerate_shapes():
    assert [c.tokens for c in infomaniak.parse_consumptions([{"date": 1765800000, "tokens": 7}])] == [7]
    assert infomaniak.parse_consumptions({"data": {"items": [{"period": "2026-12-01T00:00:00Z", "input": "5", "output": 2}]}})[0].tokens == 7
    single = infomaniak.parse_consumptions({"data": {"total_tokens": 42}})
    assert single[0].tokens == 42 and single[0].day is None
    models = infomaniak.parse_models({"data": [{"model": "a/b", "is_beta": True, "price_in": 1, "price_out": "2"}]})
    assert models["a/b"].beta is True and models["a/b"].price_out == 2.0
    with pytest.raises(infomaniak.FormatUnknown):
        infomaniak.parse_models([])


def test_product_id_only_from_allowed_host(monkeypatch):
    monkeypatch.setattr(settings, "assistant_provider", "infomaniak")
    monkeypatch.setattr(settings, "assistant_base_url", BASE_URL)
    assert infomaniak.product_id() == "4242"
    monkeypatch.setattr(settings, "assistant_base_url", "https://evil.example.com/2/ai/4242/openai/v1")
    assert infomaniak.product_id() is None
    monkeypatch.setattr(settings, "assistant_base_url", "http://api.infomaniak.com/2/ai/4242/openai/v1")
    assert infomaniak.product_id() is None


class _Raw:
    def __init__(self, status: int, body: bytes) -> None:
        self.status, self.headers, self._body = status, {"Content-Type": "application/json"}, body

    def read(self, amount: int) -> bytes:
        chunk, self._body = self._body[:amount], self._body[amount:]
        return chunk

    def close(self) -> None:
        pass


class FakeServer:
    """Fake-Server auf Transport-Ebene: prüft Host, Pfad und Bearer wie der echte Anbieter."""

    def __init__(self, routes: dict[str, tuple[int, object]]) -> None:
        self.routes, self.seen = routes, []

    def open(self, method, host, target, headers, body):
        self.seen.append((method, host, target, headers.get("Authorization")))
        status, payload = self.routes.get(target, (404, {"result": "error"}))
        return _Raw(status, json.dumps(payload).encode())


def test_http_fetcher_against_fake_server(monkeypatch):
    monkeypatch.setattr(settings, "assistant_api_key", "test-key-not-secret")
    server = FakeServer({"/1/ai/models": (200, {"result": "success", "data": [{"name": "m/x"}]}), "/1/ai/9/consumptions": (401, {})})
    fetcher = infomaniak.HttpFetcher(transport_factory=lambda: server)
    assert infomaniak.parse_models(fetcher.get_json("/1/ai/models"))["m/x"].name == "m/x"
    assert server.seen[0][:3] == ("GET", "api.infomaniak.com", "/1/ai/models")
    assert server.seen[0][3] == "Bearer test-key-not-secret"
    with pytest.raises(infomaniak.InfomaniakError) as exc:
        fetcher.get_json("/1/ai/9/consumptions")
    assert exc.value.code == "unauthorized"


# ── Grenze gleichzeitiger Datenfragen über alle Prozesse ─────────────────────────────────────

def test_global_lease_limits_concurrency():
    from app.core.rate_limit import acquire_lease, release_lease

    scope = f"test_{uuid.uuid4().hex[:8]}"
    assert acquire_lease(scope, "a", limit=2, ttl_seconds=30)
    assert acquire_lease(scope, "b", limit=2, ttl_seconds=30)
    assert not acquire_lease(scope, "c", limit=2, ttl_seconds=30)
    release_lease(scope, "a")
    assert acquire_lease(scope, "c", limit=2, ttl_seconds=30)
    release_lease(scope, "b")
    release_lease(scope, "c")


def test_data_question_busy_when_global_limit_reached(db, monkeypatch):
    from app.assistant import data_service

    monkeypatch.setattr(data_service, "acquire_lease", lambda *args, **kwargs: False)
    user = type("U", (), {"current_tenant_id": 1})()
    with pytest.raises(HTTPException) as exc:
        data_service.run(db, user, question="", sent_question="", area="other", lang="de", group=None, platform=None, access=None,
                         anon=None, usage=None, account=None, confidential=False)
    assert exc.value.status_code == 429
    # Der Platz je Prozess wurde wieder freigegeben
    assert data_service._SLOTS.acquire(blocking=False)
    data_service._SLOTS.release()


def test_one_tenant_takes_at_most_half_of_global_data_slots(db, monkeypatch):
    from app.assistant import data_service

    calls: list[str] = []
    released: list[str] = []

    def fake_acquire(scope, token, *, limit, ttl_seconds):
        calls.append(scope)
        return not scope.startswith("assistant_data_tenant:")

    monkeypatch.setattr(data_service, "acquire_lease", fake_acquire)
    monkeypatch.setattr(data_service, "release_lease", lambda scope, token: released.append(scope))
    user = type("U", (), {"current_tenant_id": 7})()
    with pytest.raises(HTTPException) as exc:
        data_service.run(db, user, question="", sent_question="", area="other", lang="de", group=None, platform=None, access=None,
                         anon=None, usage=None, account=None, confidential=False)
    assert exc.value.status_code == 429
    assert calls == ["assistant_data", "assistant_data_tenant:7"]
    # Der gemeinsame Platz wird wieder freigegeben
    assert released == ["assistant_data"]


def test_storage_booking_adds_to_existing_assignment(db):
    tenant, person = _org(db, quota=None, feature=False)
    code = _storage_package(db, gb=5)
    db.add(TenantStoragePackage(tenant_id=tenant.id, package_code=code, quantity=1))
    db.flush()
    state = request_routes.post_package_request(request_routes.RequestCreate(kind="storage", package_code=code, quantity=2), db=db,
                                                user=_user(db, person))
    admin_request_routes.book_package_request(uuid.UUID(state["items"][0]["id"]), db=db, admin=_admin(db))
    db.expire_all()
    assert db.scalar(select(TenantStoragePackage.quantity).where(TenantStoragePackage.tenant_id == tenant.id)) == 3
