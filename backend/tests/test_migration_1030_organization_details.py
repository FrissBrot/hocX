"""Deploy-naher Migrationstest für 1030_organization_details.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (0850_font_license_confirm),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "0850_font_license_confirm"
REVISION = "1030_organization_details"


def _brand(conn, tenant_id: int, name: str, tokens: dict, *, default: bool) -> int:
    brand_id = conn.execute(
        text("INSERT INTO document_brand (tenant_id, name, is_default, current_revision) VALUES (:t, :n, :d, 1) RETURNING id"),
        {"t": tenant_id, "n": name, "d": default},
    ).scalar_one()
    conn.execute(
        text("INSERT INTO document_brand_revision (brand_id, revision, tokens_json, tokens_hash) VALUES (:b, 1, CAST(:j AS jsonb), 'x')"),
        {"b": brand_id, "j": json.dumps(tokens)},
    )
    return brand_id


def _seed(engine) -> dict:
    """Zwei Organisationen mit A4-Fusszeile im Erscheinungsbild (Standardprofil und abweichendes
    Zweitprofil), eine ohne Angaben, dazu ein Bibliotheksbild (neue Spalte tenant_logo_source)."""
    footer = {
        "organization": {
            "address": "Sagengässli 4A, 6072 Sachseln",
            "phone": "041 000 00 00",
            "email": "info@verein.example",
            "website": "www.verein.example",
            "iban": "Raiffeisen CH93 0076 2011 6238 5295 7",
            "uid": "CHE-123.456.788",
        },
        "layout": {"header_footer": {"footer_contact": True, "footer_text": "Gemeinnützig"}},
    }
    other = json.loads(json.dumps(footer))
    other["organization"].update(email="kasse@verein.example", address="Postweg 1\nFL-9490 Vaduz", iban="ungültig 123")
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration Org 1030') RETURNING id")).scalar_one()
        empty = conn.execute(text("INSERT INTO tenant (name) VALUES ('Migration leer 1030') RETURNING id")).scalar_one()
        ids = {
            "tenant": tenant,
            "empty": empty,
            "main": _brand(conn, tenant, "Standard", footer, default=True),
            "second": _brand(conn, tenant, "Kasse", other, default=False),
            "plain": _brand(conn, empty, "Leer", {}, default=True),
            # Nur E-Mail erfasst: IBAN, Adresse usw. dürfen nach dem Update nicht neu erscheinen
            "sparse": _brand(conn, tenant, "Knapp", {"organization": {"email": "info@verein.example"}, "layout": {"header_footer": {"footer_contact": True}}}, default=False),
        }
        ids["asset"] = conn.execute(
            text("INSERT INTO document_asset (tenant_id, kind, category, name, storage_path) VALUES (:t, 'image', 'logo', 'Logo', 'document_assets/x.png') RETURNING id"),
            {"t": tenant},
        ).scalar_one()
    return ids


def _tokens(conn, brand_id: int) -> tuple[int, dict]:
    row = conn.execute(
        text("SELECT b.current_revision, r.tokens_json FROM document_brand b JOIN document_brand_revision r ON r.brand_id = b.id AND r.revision = b.current_revision WHERE b.id = :b"),
        {"b": brand_id},
    ).one()
    return row[0], row[1]


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.connect() as conn:
        details = conn.execute(text("SELECT * FROM tenant_organization_details WHERE tenant_id = :t"), {"t": ids["tenant"]}).mappings().one()
        assert (details["street"], details["house_number"], details["postal_code"], details["city"], details["country"]) == ("Sagengässli", "4A", "6072", "Sachseln", "CH")
        assert details["iban"] == "CH9300762011623852957" and details["bank_name"] == "Raiffeisen"
        assert details["email"] == "info@verein.example" and details["uid"] == "CHE-123.456.788" and details["footer_note"] == "Gemeinnützig"
        assert conn.execute(text("SELECT count(*) FROM tenant_organization_details WHERE tenant_id = :t"), {"t": ids["empty"]}).scalar_one() == 0

        # Standardprofil folgt jetzt der Organisation (neue Revision, alte bleibt)
        revision, main = _tokens(conn, ids["main"])
        assert revision == 2
        assert all(main["organization"][key] == "" for key in ("address", "phone", "email", "website", "iban", "uid"))
        assert main["layout"]["header_footer"]["footer_text"] == ""
        assert conn.execute(text("SELECT count(*) FROM document_brand_revision WHERE brand_id = :b"), {"b": ids["main"]}).scalar_one() == 2
        # Zweitprofil: Abweichungen bleiben als Übersteuerung, die Adresse in Teilen
        _revision, second = _tokens(conn, ids["second"])
        assert second["organization"]["email"] == "kasse@verein.example" and second["organization"]["iban"] == "ungültig 123"
        assert second["organization"]["phone"] == ""
        assert (second["organization"]["street"], second["organization"]["postal_code"], second["organization"]["country"]) == ("Postweg", "9490", "LI")
        assert second["organization"]["address"] == ""
        _revision, sparse = _tokens(conn, ids["sparse"])
        assert sparse["organization"]["email"] == ""
        assert sparse["layout"]["header_footer"]["footer_fields"] == ["email"]
        assert "footer_fields" not in main["layout"]["header_footer"]
        # Profil ohne Angaben unverändert
        assert _tokens(conn, ids["plain"])[0] == 1
        assert conn.execute(text("SELECT tenant_logo_source FROM document_asset WHERE id = :a"), {"a": ids["asset"]}).scalar_one() is None


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1030") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
