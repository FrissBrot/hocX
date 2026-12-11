"""Nachtlauf 2026-11-29, Verdacht 2 (hocX 1.9.1): doppelte Passkey-Credential-ID ergibt 409.

Die Credential-ID ist plattformweit eindeutig. Die Vorprüfung lief als normales SELECT; in einer an
den Mandanten gebundenen Session (RLS) sah sie Faktoren fremder Mandanten nicht, der INSERT
scheiterte dann am Unique-Constraint → IntegrityError/500 im Fehlerprotokoll. Jetzt prüft die
Vorprüfung ohne Bindung (nur Ja/Nein), und ein Konflikt beim Speichern ergibt ebenfalls 409.
"""
import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.core.tenant_scope import bind_tenant_scope
from app.core.webauthn import RegisteredCredential
from app.models import UserMfaFactor
from app.services import mfa_service as mfa_module
from app.services.mfa_service import MfaService
from tests.factories import make_app_user, make_current_user

CREDENTIAL_ID = "dup-credential-id-1"


def _registered() -> RegisteredCredential:
    return RegisteredCredential(
        credential_id=CREDENTIAL_ID,
        public_key_pem="-----BEGIN PUBLIC KEY-----\nTEST\n-----END PUBLIC KEY-----\n",
        sign_count=0,
        aaguid=None,
        transports=[],
    )


@pytest.fixture
def foreign_factor(db):
    foreign_user = make_app_user(db, email="fremd-passkey@example.com")
    factor = UserMfaFactor(
        user_id=foreign_user.id,
        label="Fremd",
        factor_type="webauthn",
        webauthn_credential_id=CREDENTIAL_ID,
        webauthn_public_key_pem=_registered().public_key_pem,
        webauthn_sign_count=0,
        webauthn_rp_id="verein.example.test",
    )
    db.add(factor)
    db.flush()
    return factor


def _service_with_fake_flow(monkeypatch, user_id: int) -> MfaService:
    service = MfaService()
    flow = {"user_id": user_id, "challenge": "c", "origin": "https://verein.example.test", "rp_id": "verein.example.test"}
    monkeypatch.setattr(service, "_load_flow", lambda token, expected_kind: flow)
    monkeypatch.setattr(service, "_take_flow", lambda token, expected_kind: flow)  # B-03: Vorgang wird verbraucht
    monkeypatch.setattr(service, "_delete_flow", lambda token: None)
    monkeypatch.setattr(mfa_module, "register_credential", lambda credential, **kwargs: _registered())
    return service


def test_duplicate_credential_of_foreign_tenant_is_409_even_with_bound_scope(db, monkeypatch, foreign_factor):
    user = make_app_user(db, email="eigen-passkey@example.com")
    service = _service_with_fake_flow(monkeypatch, user.id)
    actor = make_current_user(user.tenant_id, user_id=user.id)
    bind_tenant_scope(db, user.tenant_id)
    try:
        with pytest.raises(HTTPException) as exc:
            service.complete_self_passkey_registration(db, actor, flow_token="t", label=None, credential={})
    finally:
        bind_tenant_scope(db, None)
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "passkey_already_registered"
    assert db.query(UserMfaFactor).filter(UserMfaFactor.user_id == user.id).count() == 0


def _fail_commit(monkeypatch, db, constraint: str) -> list[str]:
    """Die Test-Session schachtelt Savepoints; ein echtes Rollback nach dem IntegrityError
    verwürfe den ganzen Testzustand. Darum Commit/Rollback hier nachstellen."""
    calls: list[str] = []

    def commit():
        calls.append("commit")
        raise IntegrityError("INSERT INTO user_mfa_factor", {}, Exception(f'duplicate key value violates unique constraint "{constraint}"'))

    monkeypatch.setattr(db, "commit", commit)
    monkeypatch.setattr(db, "rollback", lambda: calls.append("rollback"))
    return calls


def test_unique_violation_on_insert_is_409_not_500(db, monkeypatch):
    """Gleichzeitige Registrierung: die Vorprüfung sah die Zeile noch nicht, der Index entscheidet."""
    user = make_app_user(db, email="eigen-passkey2@example.com")
    calls = _fail_commit(monkeypatch, db, "uq_user_mfa_factor_webauthn_credential_id")
    with pytest.raises(HTTPException) as exc:
        MfaService()._create_passkey_factor(db, user, _registered(), rp_id="verein.example.test", label=None)
    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == "passkey_already_registered"
    assert exc.value.__cause__ is None  # erwarteter Konflikt, kein Eintrag im Fehlerprotokoll
    assert calls == ["commit", "rollback"]


def test_other_integrity_errors_stay_unexpected(db, monkeypatch):
    user = make_app_user(db, email="eigen-passkey3@example.com")
    _fail_commit(monkeypatch, db, "some_other_constraint")
    with pytest.raises(IntegrityError):
        MfaService()._create_passkey_factor(db, user, _registered(), rp_id="verein.example.test", label=None)


def test_fresh_credential_is_still_registered(db, monkeypatch):
    user = make_app_user(db, email="neu-passkey@example.com")
    service = _service_with_fake_flow(monkeypatch, user.id)
    actor = make_current_user(user.tenant_id, user_id=user.id)
    factor = service.complete_self_passkey_registration(db, actor, flow_token="t", label=None, credential={})
    assert factor.webauthn_credential_id == CREDENTIAL_ID
