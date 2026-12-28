"""Die Upload-Annahme (admission_precheck) protokolliert eine abgelehnte Captcha-Sitzung vor jeder
Grenze und ohne Captcha-Lösung. Mit beliebiger element_ref im Pfad (bis URL-Länge) liess sich der
Upload-Verlauf damit kostenlos füllen: nur für tatsächlich offene Elemente wird protokolliert."""
from __future__ import annotations

from app import element_resolver
from app.routes import public


class _Db:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _scope(element_ref: str) -> dict:
    return {
        "type": "http", "method": "POST", "headers": [], "client": ("203.0.113.9", 1234),
        "path": f"/api/public/{'A' * 32}/assignments/a/elements/{element_ref}/upload",
    }


def _prepare(monkeypatch, open_refs: set[str]) -> list[str]:
    logged: list[str] = []
    monkeypatch.setattr(public, "SessionLocal", lambda: _Db())
    monkeypatch.setattr(public, "_get_tenant_or_404", lambda db, token: {"id": 1, "link_id": 2})
    monkeypatch.setattr(public, "_get_assignment_or_404", lambda db, tenant, slug: {"id": 5})
    monkeypatch.setattr(public, "verify_captcha_session_token", lambda *a, **k: False)
    monkeypatch.setattr(
        element_resolver, "resolve_single_element",
        lambda db, assignment, ref: {"element_ref": ref} if ref in open_refs else None,
    )
    monkeypatch.setattr(
        public.repository, "insert_upload_log",
        lambda db, *, assignment_id, element_ref, status, error_message=None: logged.append(element_ref),
    )
    return logged


def test_unknown_element_ref_is_rejected_without_log_row(monkeypatch):
    logged = _prepare(monkeypatch, {"real"})
    error = public._admission_precheck_sync(_scope("x" * 4000))
    assert error is not None and error.status_code == 401
    assert logged == []


def test_open_element_still_logs_captcha_failure(monkeypatch):
    logged = _prepare(monkeypatch, {"real"})
    error = public._admission_precheck_sync(_scope("real"))
    assert error is not None and error.status_code == 401
    assert logged == ["real"]
