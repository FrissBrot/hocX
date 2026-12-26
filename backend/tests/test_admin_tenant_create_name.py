"""Plattform-Admin «Mandant anlegen»: Name nicht leer, nicht überlang; Leerraum wird entfernt."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.admin import AdminTenantCreate


@pytest.mark.parametrize("bad", ["", "   ", "x" * 201])
def test_invalid_names_are_rejected(bad):
    with pytest.raises(ValidationError):
        AdminTenantCreate(name=bad)


def test_name_is_trimmed():
    assert AdminTenantCreate(name="  Verein Muster ").name == "Verein Muster"
