"""Bestätigungsdialog wählt die Standardmethode des Kontos vor (ohne Datenbank)."""
from __future__ import annotations

from types import SimpleNamespace

from app.services.step_up_service import StepUpService


class _Db:
    def __init__(self, account):
        self.account = account

    def get(self, _model, _user_id):
        return self.account


def _service(preferred_type: str | None) -> StepUpService:
    service = StepUpService()
    service.mfa = SimpleNamespace(
        _list_factors=lambda db, user_id, factor_type=None: [object()],
        _resolve_preferred_factor_type=lambda account, factors: preferred_type,
    )
    return service


def test_default_passkey_is_preselected():
    assert _service("webauthn")._preferred(_Db(SimpleNamespace()), 1, ["totp", "passkey"]) == "passkey"


def test_default_totp_is_preselected():
    assert _service("totp")._preferred(_Db(SimpleNamespace()), 1, ["totp", "passkey"]) == "totp"


def test_default_not_usable_here_gives_no_preference():
    # Passkey ist Standard, auf dieser Domain aber nicht nutzbar: der Dialog nimmt die erste Methode
    assert _service("webauthn")._preferred(_Db(SimpleNamespace()), 1, ["totp"]) is None


def test_unknown_account_gives_no_preference():
    assert _service("webauthn")._preferred(_Db(None), 1, ["passkey"]) is None
