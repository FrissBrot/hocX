"""1.14 (E2E dauerhaft stabilisieren): Ein Datenbankfehler beim Anlegen einer Busse darf nicht
spurlos verschwinden. Die Route antwortet mit der kuratierten Meldung, behält die Ursache aber als
``__cause__`` - der globale HTTPException-Handler (main.py) schreibt sie dann ins Fehlerprotokoll
(CLAUDE.md, Zentrale Fehlererfassung)."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.api.routes import fines as fines_routes


def test_database_error_keeps_its_cause_for_the_error_log(monkeypatch):
    original = SQLAlchemyError("insert failed")

    def failing_create(*_args, **_kwargs):
        raise original

    monkeypatch.setattr(fines_routes, "require_permission", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(fines_routes, "_readable_protocol_id", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr(fines_routes.repo, "create_fine", failing_create)
    db = MagicMock()
    payload = SimpleNamespace(use_tariff=False, protocol_id="p")
    user = SimpleNamespace(current_tenant_id=1)

    with pytest.raises(HTTPException) as caught:
        fines_routes.create_fine(payload, db=db, user=user)

    assert caught.value.status_code == 400
    assert caught.value.detail == "Fine could not be created"
    assert caught.value.__cause__ is original
    db.rollback.assert_called_once()
