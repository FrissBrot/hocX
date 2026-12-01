"""Migration 0492: das Feature «finance» verspricht keine Mitgliederbeiträge mehr."""
from sqlalchemy import text


def test_finance_feature_description_has_no_contributions(db):
    description = db.execute(text("SELECT description FROM feature WHERE code = 'finance'")).scalar()
    assert description == "Kassenbuch und Bussen"
