"""Deploy-naher Migrationstest für 1650_remove_word_import.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1350_document_language_merge),
Daten in ALLEN von der Migration berührten Tabellen (Warteschlange mit importiertem und offenem Dokument,
Lernprofil, Lernsignal, zuletzt gewählte Vorlage, Dokument mit erzeugter PDF-Fassung, Claude-Verbindungen),
dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.16.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1350_document_language_merge"
REVISION = "1650_remove_word_import"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _seed(engine) -> dict:
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).scalar()

        tenant = q("INSERT INTO tenant (name) VALUES ('Migration Org 1650') RETURNING id")
        user = q(
            "INSERT INTO app_user (tenant_id, first_name, last_name, display_name, email, password_hash) "
            "VALUES (:t, 'Lea', 'Muster', 'Lea Muster', 'lea-1650@example.com', 'x') RETURNING id",
            t=tenant,
        )
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Hock') RETURNING id", t=tenant)
        q("UPDATE tenant SET last_word_import_template_id = :tpl WHERE id = :t RETURNING id", t=tenant, tpl=template)
        protocol = q(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, title, protocol_date, status) "
            "VALUES (:t, :tpl, 1, 'H-1', 'Hock März', DATE '2025-03-01', 'abgeschlossen') RETURNING id",
            t=tenant, tpl=template,
        )

        def stored(name: str, *, tags: str = "[]", mime: str = DOCX) -> int:
            return q(
                "INSERT INTO stored_file (tenant_id, original_name, storage_path, mime_type, tags, created_by) "
                "VALUES (:t, :n, :p, :m, CAST(:tags AS jsonb), :u) RETURNING id",
                t=tenant, n=name, p=f"m1650/{name}", m=mime, tags=tags, u=user,
            )

        imported = stored("hock-maerz.docx", tags='["Altbestand"]')
        queued = stored("hock-april.docx")
        pdf_view = stored("hock-maerz.pdf", mime="application/pdf")
        for file_id, status, protocol_id in ((imported, "importiert", protocol), (queued, "eingelesen", None)):
            q(
                "INSERT INTO word_import_document (tenant_id, template_id, stored_file_id, original_filename, display_name, "
                "protocol_date, status, analysis_snapshot_json, review_draft_json, protocol_id, created_by) "
                "VALUES (:t, :tpl, :f, 'x.docx', 'Hock', DATE '2025-03-01', :s, '{\"tables\": []}', '{\"a\": 1}', :p, :u) RETURNING id",
                t=tenant, tpl=template, f=file_id, s=status, p=protocol_id, u=user,
            )
        q(
            "INSERT INTO word_import_profile (tenant_id, template_id, mapping_config_json) VALUES (:t, :tpl, '{\"x\": 1}') RETURNING id",
            t=tenant, tpl=template,
        )
        q(
            "INSERT INTO word_import_suggestion_outcome (tenant_id, template_id, signal_type, suggested_score, was_accepted) "
            "VALUES (:t, :tpl, 'event', 0.8, true) RETURNING id",
            t=tenant, tpl=template,
        )
        # Dokument des importierten Originals mit erzeugter PDF-Fassung (bekommt dieselbe Stufe)
        document = q("INSERT INTO document (tenant_id, source_kind, display_name) VALUES (:t, 'upload', 'hock-maerz.docx') RETURNING id", t=tenant)
        doc_version = q("INSERT INTO document_version (document_id, version_number) VALUES (:d, 1) RETURNING id", d=document)
        q("INSERT INTO document_file (document_version_id, stored_file_id, role, is_generated) VALUES (:v, :f, 'original', false) RETURNING id",
          v=doc_version, f=imported)
        q("INSERT INTO document_file (document_version_id, stored_file_id, role, is_generated) VALUES (:v, :f, 'pdf', true) RETURNING id",
          v=doc_version, f=pdf_view)

        def connection(name: str, files: dict) -> int:
            config = {"schema_version": 1, "files": files}
            return q(
                "INSERT INTO claude_connection (tenant_id, user_id, name, config, expires_at) "
                "VALUES (:t, :u, :n, CAST(:c AS jsonb), now() + interval '30 days') RETURNING id",
                t=tenant, u=user, n=name, c=json.dumps(config),
            )

        only_word = connection("nur Word", {"all_files": True, "sources": ["word_import"]})
        mixed = connection("gemischt", {"all_files": True, "sources": ["gallery_upload", "word_import"]})
        untouched = connection("ohne", {"all_files": True, "sources": ["protocol_image"]})
    return {
        "tenant": tenant, "user": user, "imported": imported, "queued": queued, "pdf_view": pdf_view,
        "only_word": only_word, "mixed": mixed, "untouched": untouched,
    }


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        def q(sql: str, **params):
            return conn.execute(text(sql), params).all()

        tables = {row[0] for row in q("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE 'word_import%'")}
        assert tables == set()
        assert not q("SELECT 1 FROM information_schema.columns WHERE table_name = 'tenant' AND column_name = 'last_word_import_template_id'")
        functions = ("hocx_file_context", "hocx_photo_search_refresh", "hocx_photo_search_touch_protocol")
        assert not q("SELECT proname FROM pg_proc WHERE proname = ANY(:names) AND prosrc LIKE '%word_import%'", names=list(functions))
        assert not q("SELECT 1 FROM pg_proc WHERE proname = 'hocx_photo_search_touch_word_import_document'")

        # Originale bleiben als Ablage-Dokumente: genau eine gallery_image-Zeile, Tag, «vertraulich»
        for key in ("imported", "queued"):
            rows = q("SELECT tenant_id, created_by FROM gallery_image WHERE stored_file_id = :f", f=ids[key])
            assert rows == [(ids["tenant"], ids["user"])]
            tags, level, context = q("SELECT tags, classification, context_type FROM stored_file WHERE id = :f", f=ids[key])[0]
            assert "Word-Import" in tags and level == 2 and context == "album"
        assert q("SELECT tags FROM stored_file WHERE id = :f", f=ids["imported"])[0][0] == ["Altbestand", "Word-Import"]
        # Erzeugte Fassung desselben Dokuments: gleiche Stufe, kein eigener Ablage-Eintrag
        assert q("SELECT classification FROM stored_file WHERE id = :f", f=ids["pdf_view"])[0][0] == 2
        assert not q("SELECT 1 FROM gallery_image WHERE stored_file_id = :f", f=ids["pdf_view"])
        # Suchtext ohne «Word-Import: …»-Herkunft, aber mit Tag
        haystack = q("SELECT lower(haystack) FROM photo_search_doc WHERE stored_file_id = :f", f=ids["queued"])[0][0]
        assert "word-import:" not in haystack and "word" in haystack

        configs = dict(q("SELECT id, config FROM claude_connection WHERE tenant_id = :t", t=ids["tenant"]))
        assert "files" not in configs[ids["only_word"]]
        assert configs[ids["mixed"]]["files"]["sources"] == ["gallery_upload"]
        assert configs[ids["untouched"]]["files"]["sources"] == ["protocol_image"]


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1650") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.begin() as conn:
            tables = conn.execute(text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE 'word_import%'")).scalar()
            assert tables == 3
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
