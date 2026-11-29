"""Standardfrist neuer öffentlicher Links (PBD-003 / ABG-002) - ohne Datenbank.

Die Wirkung in der Datenbank (abgelaufener Abgabe-Link = unbekannter Link für hocx_abgabebox,
Standardfrist beim Anlegen über die Routen) prüft test_public_link_expiry_db.py."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.public_links.defaults import DEFAULT_LINK_VALIDITY_DAYS, default_link_expiry, resolve_new_link_expiry
from app.schemas.files import ShareLinkCreate
from app.schemas.submission import SubmissionLinkCreate, SubmissionLinkUpdate

ZURICH = ZoneInfo("Europe/Zurich")
NOW = datetime(2026, 11, 28, 14, 0, tzinfo=UTC)


def test_default_is_ninety_days_until_end_of_swiss_day():
    assert DEFAULT_LINK_VALIDITY_DAYS == 90
    expiry = default_link_expiry(NOW).astimezone(ZURICH)
    assert expiry.date() == (NOW.astimezone(ZURICH).date() + timedelta(days=90))
    assert (expiry.hour, expiry.minute, expiry.second) == (23, 59, 59)


def test_default_counts_from_the_swiss_calendar_day_not_utc():
    # 23:30 UTC ist in der Schweiz bereits der Folgetag
    late = datetime(2026, 11, 28, 23, 30, tzinfo=UTC)
    assert default_link_expiry(late).astimezone(ZURICH).date() == datetime(2026, 11, 29).date() + timedelta(days=90)


def test_new_link_without_choice_gets_the_default():
    assert resolve_new_link_expiry(None, unlimited=False, now=NOW) == default_link_expiry(NOW)


def test_unlimited_is_only_reached_by_explicit_choice():
    assert resolve_new_link_expiry(None, unlimited=True, now=NOW) is None


def test_a_chosen_date_wins_over_the_default():
    chosen = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
    assert resolve_new_link_expiry(chosen, unlimited=False, now=NOW) == chosen


@pytest.mark.parametrize("schema, extra", [(ShareLinkCreate, {"file_ids": []}), (SubmissionLinkCreate, {})])
def test_create_schemas_default_to_limited(schema, extra):
    payload = schema(name="Eltern", **extra)
    assert payload.unlimited is False and payload.expires_at is None
    assert resolve_new_link_expiry(payload.expires_at, unlimited=payload.unlimited, now=NOW) is not None


@pytest.mark.parametrize("schema", [ShareLinkCreate, SubmissionLinkCreate])
def test_unlimited_and_a_date_together_are_rejected(schema):
    with pytest.raises(ValidationError):
        schema(name="Eltern", unlimited=True, expires_at="2030-01-01")


def test_submission_link_date_means_end_of_swiss_day():
    payload = SubmissionLinkCreate.model_validate_json('{"name": "Lager", "expires_at": "2030-06-30"}')
    local = payload.expires_at.astimezone(ZURICH)
    assert (local.year, local.month, local.day, local.hour, local.minute) == (2030, 6, 30, 23, 59)


def test_update_distinguishes_untouched_from_cleared_expiry():
    assert "expires_at" not in SubmissionLinkUpdate(name="Neu").model_fields_set
    cleared = SubmissionLinkUpdate.model_validate_json('{"expires_at": null}')
    assert "expires_at" in cleared.model_fields_set and cleared.expires_at is None


# ── Security-Review 1.7 (M1): was zählt als «länger oder wieder öffentlich»? ─────────────


def test_widens_exposure_distinguishes_shortening_from_extending():
    from types import SimpleNamespace

    from app.api.routes.share_links import _widens_exposure

    now = datetime.now(UTC)
    past, soon, later = now - timedelta(days=1), now + timedelta(days=5), now + timedelta(days=60)
    link = lambda expires_at: SimpleNamespace(expires_at=expires_at)  # noqa: E731

    # entfristen, verlängern, reaktivieren
    assert _widens_exposure(link(soon), None) is True
    assert _widens_exposure(link(past), None) is True
    assert _widens_exposure(link(soon), later) is True
    assert _widens_exposure(link(past), soon) is True
    # verkürzen, erstmals befristen, unverändert, sofort ablaufen lassen
    assert _widens_exposure(link(later), soon) is False
    assert _widens_exposure(link(None), soon) is False
    assert _widens_exposure(link(None), None) is False
    assert _widens_exposure(link(soon), soon) is False
    assert _widens_exposure(link(soon), past) is False
    assert _widens_exposure(link(past), past - timedelta(days=1)) is False
