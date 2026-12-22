"""Vorfallssuche: Eingaben mit Nicht-ASCII-Ziffern («²», «٣») dürfen die Suche nicht abbrechen."""
import pytest

from app.auth_security.incidents import IncidentFilter, _filter_sql


@pytest.mark.parametrize("term", ["²", "inc-²", "#٣", "١٢٣"])
def test_search_term_with_non_ascii_digits_does_not_raise(term):
    conditions, params = _filter_sql(IncidentFilter(q=term), admin_id=1)
    assert conditions
    assert "q_id" not in params


def test_ascii_number_still_matches_incident_id():
    _, params = _filter_sql(IncidentFilter(q="INC-0042"), admin_id=1)
    assert params["q_id"] == 42
