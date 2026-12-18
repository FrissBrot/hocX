"""Deploy-naher Migrationstest für 1830_finance_account_book_fixed.

1830 ändert keine Bestandsdaten (nur Funktionen/Trigger, idempotent). Geprüft wird daher strukturell
der Rundlauf: Stand nach ``upgrade head`` -> ``downgrade 1820`` (Guard/SET weg) -> ``upgrade head``
(wieder da). Die fachliche Wirkung des Guards (HX003 beim Buchwechsel eines Geldkontos, legitime
Updates bleiben erlaubt) prüft ``test_finance_haertung.py`` gegen die normale Test-DB mit RLS/Mandant.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, ok, version

pytestmark = pytest.mark.serial

PREV_REVISION = "1820_hitobito_person_fields"
REVISION = "1830_finance_account_book_fixed"


def _has_trigger(engine) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM pg_trigger WHERE tgname = 'trg_finance_account_book_immutable' AND NOT tgisinternal"
        )).first())


def _mirror_updates_book_tenant(engine) -> bool:
    with engine.connect() as conn:
        body = conn.execute(text(
            "SELECT pg_get_functiondef('public.hocx_ledger_post_transaction(bigint)'::regprocedure)"
        )).scalar_one()
    return "book_id = EXCLUDED.book_id" in body and "tenant_id = EXCLUDED.tenant_id" in body


def test_deploy_upgrade_from_prev_downgrade_and_upgrade_again():
    with deploy_db("m1830") as (url, engine):
        head = version(engine)
        # 1830 ist nach spaeteren Migrationen (z.B. 1840) nicht mehr globaler Head;
        # exakt auf 1830 downgraden, um dessen Deploy-Zustand zu pruefen.
        ok(alembic(url, "downgrade", REVISION))
        assert version(engine) == REVISION
        # Guard-Trigger vorhanden, Spiegel frischt book_id/tenant_id auf.
        assert _has_trigger(engine)
        assert _mirror_updates_book_tenant(engine)

        # downgrade 1830 -> 1820: beide Effekte wieder weg (sauberes down()).
        ok(alembic(url, "downgrade", PREV_REVISION))
        assert version(engine) == PREV_REVISION
        assert not _has_trigger(engine)
        assert not _mirror_updates_book_tenant(engine)

        # upgrade zurück auf head: Guard + Spiegel-SET wieder da (idempotentes up()).
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        assert _has_trigger(engine)
        assert _mirror_updates_book_tenant(engine)
