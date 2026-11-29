"""Zähler im Plattform-Admin (ohne Datenbank): «Speicher fast voll» der Mandantenliste und die
Zähler an den Filtern der Prüfungen."""

from __future__ import annotations

from app.api.routes.admin_identity_verification import summarize_verification_counts
from app.services.admin_tenant_service import count_storage_full


def test_storage_full_counts_only_tenants_with_quota_at_threshold():
    quotas = [(1, 1000), (2, 1000), (3, None), (4, 0), (5, 1000)]
    totals = {1: 850, 2: 849, 3: 10_000, 4: 5, 5: 2000}
    # 1 genau an der Schwelle, 5 über dem Kontingent; 2 knapp darunter; 3/4 ohne Kontingent.
    assert count_storage_full(quotas, totals) == 2
    assert count_storage_full(quotas, {}) == 0


def test_verification_counts_include_every_status_and_all():
    counts = summarize_verification_counts([("pending", 2), ("approved", 5), ("unknown", 9)])
    assert counts == {"pending": 2, "approved": 5, "rejected": 0, "withdrawn": 0, "all": 7}
    assert summarize_verification_counts([])["all"] == 0
