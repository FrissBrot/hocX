"""Deploy-naher Migrationstest für 1020_classification_foundation.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (0850_font_license_confirm),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Prüft Bestandsmigration der Klassifizierung (alles
intern, geschützte Exporte vertraulich), Rollen-Höchststufen und die neue Standardrolle «Präsident».
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.13.1 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "0850_font_license_confirm"
REVISION = "1020_classification_foundation"


def _seed(engine) -> dict:
    """Schema-Stand 1.13.1: Mandant mit Standardrollen (Trigger), eigene Rolle, Konten, Vorlage,
    Protokoll, Album und gespeicherte Exporte in allen Formen (mit/ohne Protokoll, mit/ohne Marken)."""
    with engine.begin() as conn:
        q = lambda sql, **params: conn.execute(text(sql), params)  # noqa: E731
        tenant = q("INSERT INTO tenant (name) VALUES ('Klassifizierung Bestand') RETURNING id").scalar_one()
        roles = dict(q("SELECT system_key, id FROM tenant_role WHERE tenant_id = :t AND system_key IS NOT NULL", t=tenant).all())
        custom = q("INSERT INTO tenant_role (tenant_id, name) VALUES (:t, 'Revisor') RETURNING id", t=tenant).scalar_one()
        q("INSERT INTO tenant_role_permission (role_id, permission_key) VALUES (:r, 'finances.read')", r=custom)
        users = {}
        for key, role in (("kassier", roles["kassier"]), ("writer", roles["writer"]), ("custom", custom)):
            user = q("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, :n, :e) RETURNING id",
                     t=tenant, n=f"Konto {key}", e=f"m1020-{key}@example.com").scalar_one()
            q("INSERT INTO user_role (tenant_id, user_id, role_id) VALUES (:t, :u, :r)", t=tenant, u=user, r=role)
            users[key] = user
        template = q("INSERT INTO template (tenant_id, name) VALUES (:t, 'Vorstand') RETURNING id", t=tenant).scalar_one()
        protocol = q(
            "INSERT INTO protocol (tenant_id, template_id, template_version, protocol_number, protocol_date) "
            "VALUES (:t, :tpl, 1, 'P-1', (now() AT TIME ZONE 'Europe/Zurich')::date) RETURNING id", t=tenant, tpl=template,
        ).scalar_one()
        q("INSERT INTO photo_album (id, tenant_id, name) VALUES (gen_random_uuid(), :t, 'Lager')", t=tenant)

        def export(name: str, options: str, *, with_protocol: bool = False) -> tuple[int, int]:
            file_id = q("INSERT INTO stored_file (tenant_id, original_name, storage_path) VALUES (:t, :n, :p) RETURNING id",
                        t=tenant, n=f"{name}.pdf", p=f"m1020/{name}.pdf").scalar_one()
            export_id = q(
                "INSERT INTO document_export (tenant_id, protocol_id, document_type, options_json, stored_file_id) "
                "VALUES (:t, :p, 'table', CAST(:o AS jsonb), :f) RETURNING id",
                t=tenant, p=protocol if with_protocol else None, o=options, f=file_id,
            ).scalar_one()
            return export_id, file_id

        exports = {
            "ledger": export("kassenbuch", '{"access": ["finance"], "access_version": 3}'),
            "members": export("adressliste", '{"access": ["writer", "contacts"], "access_version": 3}'),
            "old_writer": export("alt-mitglieder", '{"access": ["writer"]}'),
            "plain": export("anwesenheit", '{"access": ["writer"], "access_version": 3}'),
            "photos": export("fotobuch", '{"access": ["photos"], "access_version": 3}'),
            "legacy": export("altbestand", "{}"),
            "protocol": export("protokoll", '{"access": ["finance"], "access_version": 3}', with_protocol=True),
        }
        plain_file = q("INSERT INTO stored_file (tenant_id, original_name, storage_path) VALUES (:t, 'bild.jpg', 'm1020/bild.jpg') RETURNING id",
                       t=tenant).scalar_one()
    return {"tenant": tenant, "custom": custom, "users": users, "template": template, "protocol": protocol,
            "exports": exports, "plain_file": plain_file}


CONFIDENTIAL_EXPORTS = {"ledger", "members", "old_writer", "legacy"}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        q = lambda sql, **params: conn.execute(text(sql), params)  # noqa: E731
        levels = dict(q("SELECT coalesce(system_key, name), max_classification FROM tenant_role WHERE tenant_id = :t", t=ids["tenant"]).all())
        assert levels == {"admin": 2, "president": 2, "kassier": 2, "writer": 1, "reader": 1, "Revisor": 1}
        president = q("SELECT id FROM tenant_role WHERE tenant_id = :t AND system_key = 'president'", t=ids["tenant"]).scalar_one()
        rights = set(q("SELECT permission_key FROM tenant_role_permission WHERE role_id = :r", r=president).scalars())
        assert {"meetings.read", "meetings.approve", "finances.read"} <= rights and "access.manage" not in rights
        # Zuweisungen unverändert, niemand bekommt die neue Rolle automatisch
        assert q("SELECT count(*) FROM user_role WHERE role_id = :r", r=president).scalar_one() == 0
        assert q("SELECT count(*) FROM user_role WHERE tenant_id = :t", t=ids["tenant"]).scalar_one() == 3
        # Bestand: alles intern; besonders geschützte Exporte ohne Protokoll vertraulich (Mindeststufe)
        for key, (export_id, file_id) in ids["exports"].items():
            expected = 2 if key in CONFIDENTIAL_EXPORTS else 0
            row = q("SELECT classification, classification_min FROM document_export WHERE id = :i", i=export_id).one()
            assert tuple(row) == (1, expected), key
            file_row = q("SELECT classification, classification_min FROM stored_file WHERE id = :i", i=file_id).one()
            assert tuple(file_row) == (1, expected), key
        for table, column, value in (("protocol", "id", ids["protocol"]), ("template", "id", ids["template"]),
                                     ("stored_file", "id", ids["plain_file"]), ("photo_album", "tenant_id", ids["tenant"])):
            row = q(f"SELECT classification, classification_min FROM {table} WHERE {column} = :v", v=value).one()  # sql-ok: feste Namen
            assert tuple(row) == (1, 0), table
        assert q("SELECT sensitive_content_internal FROM template WHERE id = :i", i=ids["template"]).scalar_one() is False
        assert q("SELECT classification_sensitive_internal_allowed FROM tenant WHERE id = :t", t=ids["tenant"]).scalar_one() is False
        # Neuer Mandant nach dem Update: fünf Standardrollen mit Höchststufen (Seed-Funktion)
        fresh = q("INSERT INTO tenant (name) VALUES ('Neu nach 1020') RETURNING id").scalar_one()
        fresh_levels = dict(q("SELECT system_key, max_classification FROM tenant_role WHERE tenant_id = :t", t=fresh).all())
        assert fresh_levels == {"admin": 2, "president": 2, "writer": 1, "kassier": 2, "reader": 1}
        q("DELETE FROM tenant WHERE id = :t", t=fresh)


def _assign_president(engine, ids: dict) -> None:
    """Vor dem Rückbau: ein Konto hat NUR die Präsidenten-Rolle - der Rückbau lässt es als Leser zurück."""
    with engine.begin() as conn:
        president = conn.execute(text("SELECT id FROM tenant_role WHERE tenant_id = :t AND system_key = 'president'"), {"t": ids["tenant"]}).scalar_one()
        user = conn.execute(text("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Präsidentin', 'm1020-p@example.com') RETURNING id"),
                            {"t": ids["tenant"]}).scalar_one()
        conn.execute(text("INSERT INTO user_role (tenant_id, user_id, role_id) VALUES (:t, :u, :r)"), {"t": ids["tenant"], "u": user, "r": president})
    ids["president_user"] = user


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1020") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)
        _assign_president(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        with engine.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM tenant_role WHERE system_key = 'president'")).scalar_one() == 0
            keys = conn.execute(text(
                "SELECT r.system_key FROM user_role ur JOIN tenant_role r ON r.id = ur.role_id WHERE ur.user_id = :u"
            ), {"u": ids["president_user"]}).scalars().all()
            assert keys == ["reader"]
            conn.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": ids["president_user"]})
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
