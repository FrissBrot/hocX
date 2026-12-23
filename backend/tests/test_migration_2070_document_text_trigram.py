"""Deploy-naher Migrationstest für 2070_document_text_trigram.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1660_connector_extraction_level),
Extraktionen mit und ohne Text, dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade.
Geprüft: Index, IMMUTABLE-Faltung und DEFINER-Funktion (Rechte) vorhanden, Faltung gleich ``hocx_search_fold``, Daten unverändert, der Index
trägt die Teilwortsuche (EXPLAIN), Rückbau entfernt beides.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.17.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1660_connector_extraction_level"
REVISION = "2070_document_text_trigram"
INDEX = "idx_document_extraction_text_trgm"

_SEED = SeedColumns()
_ROWS = "SELECT * FROM document_extraction WHERE id = ANY(CAST(:ids AS bigint[]))"


def _seed(engine) -> dict:
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 2070') RETURNING id")
        ids = []
        for number, body in enumerate(["Protokoll Arbeitsweekend: Jürg Müller", None, "Ämtliplan Sommerlager"], start=1):
            doc = q("INSERT INTO document (tenant_id, source_kind, display_name) VALUES (:t, 'upload', :n) RETURNING id",
                    t=tenant, n=f"datei-{number}.md")
            version_id = q("INSERT INTO document_version (document_id, version_number) VALUES (:d, 1) RETURNING id", d=doc)
            ids.append(q("INSERT INTO document_extraction (document_version_id, status, plain_text) VALUES (:v, :s, :b) RETURNING id",
                         v=version_id, s="ready" if body else "ocr_required", b=body))
        fingerprint = _SEED.row_hash(conn, "document_extraction", _ROWS, {"ids": ids})
    return {"ids": ids, "fingerprint": fingerprint}


def _assert_upgraded(engine, seeded: dict) -> None:
    with engine.begin() as conn:
        assert _SEED.row_hash(conn, "document_extraction", _ROWS, {"ids": seeded["ids"]}) == seeded["fingerprint"]
        assert conn.execute(text("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:i)"), {"i": f"public.{INDEX}"}).scalar() is True
        assert conn.execute(text("SELECT provolatile FROM pg_proc WHERE proname = 'hocx_search_fold_imm'")).scalar() == "i"
        same = conn.execute(text(
            "SELECT bool_and(public.hocx_search_fold_imm(plain_text) = public.hocx_search_fold(plain_text)) "
            "FROM document_extraction WHERE id = ANY(CAST(:ids AS bigint[]))"), {"ids": seeded["ids"]}).scalar()
        assert same is True
        found = conn.execute(text(
            "SELECT count(*) FROM document_extraction WHERE plain_text IS NOT NULL "
            "AND public.hocx_search_fold_imm(plain_text) LIKE '%weekend%' AND id = ANY(CAST(:ids AS bigint[]))"),
            {"ids": seeded["ids"]}).scalar()
        assert found == 1
        # Stufe 1 der Suche als SECURITY DEFINER: nur für die Laufzeitrollen, nie PUBLIC
        signature = "public.hocx_document_text_hits(bigint, tsquery, text[], integer[], integer)"
        assert conn.execute(text("SELECT prosecdef FROM pg_proc WHERE proname = 'hocx_document_text_hits'")).scalar() is True
        for role in ("hocx_app", "hocx_connector", "hocx_assistant"):
            if conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar():
                assert conn.execute(text("SELECT has_function_privilege(:r, :f, 'EXECUTE')"), {"r": role, "f": signature}).scalar()
        public_grant = conn.execute(text(
            "SELECT count(*) FROM pg_proc p, aclexplode(p.proacl) a WHERE p.proname = 'hocx_document_text_hits' AND a.grantee = 0")).scalar()
        assert public_grant == 0
        conn.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join(conn.execute(text(
            "EXPLAIN SELECT id FROM document_extraction WHERE plain_text IS NOT NULL "
            "AND public.hocx_search_fold_imm(plain_text) LIKE '%weekend%'")).scalars())
        assert INDEX in plan, plan


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2070") as (url, engine):
        head = version(engine)
        seeded = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, seeded)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass(:i)"), {"i": f"public.{INDEX}"}).scalar() is None
            assert conn.execute(text("SELECT count(*) FROM pg_proc WHERE proname IN ('hocx_document_text_hits', 'hocx_search_fold_imm')")).scalar() == 0
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, seeded)
