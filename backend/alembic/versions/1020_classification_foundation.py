"""Klassifizierung – Fundament (hocX 1.15, Paket K1)

Stufen je Objekt: 0 öffentlich, 1 intern (Standard), 2 vertraulich; 3 streng vertraulich ist dem
Vault vorbehalten und in diesen Tabellen per CHECK ausgeschlossen. Quelle der Stufen, Kanal-
Obergrenzen und Rollen-Höchststufen: ``permissions/catalog.json`` (Abschnitt ``classification``,
``system_roles[].max_classification``); Wirkung: ``app/services/content_access.py``. Plan und
Entscheide: Design-Check «Klassifizierung + Lesekreise» vom 10.12.2026.

Schema (nur Spalten mit konstantem Default - in Postgres eine reine Katalogänderung, kein Rewrite):

- ``classification`` (gewählt, Standard 1) und ``classification_min`` (automatisch aus dem Inhalt,
  Standard 0) auf protocol, template, stored_file, document_export, event, photo_album,
  submission_assignment; wirksam = GREATEST(beide). CHECK 0..2.
- ``tenant_role.max_classification`` (Standard 1, CHECK 0..2). Ab 2 verlangt die Rolle MFA
  (``core/mfa_policy.py``) - mit der bestehenden 3-Tage-Frist für bestehende Konten.
- Neue Standardrolle ``president`` (Präsident, Höchststufe vertraulich) für jeden bestehenden
  Mandanten; ``hocx_seed_tenant_roles`` legt sie für neue Mandanten an und setzt die Höchststufen.
- ``tenant.classification_sensitive_internal_allowed`` und ``template.sensitive_content_internal``:
  Ausnahme «Protokolle dürfen trotz Bussen / Personal- / Gesundheitsdaten intern bleiben» (global
  erlauben, dann je Vorlage). Beide aus.

Bestand (keine Sichtänderung in K1 - die Durchsetzung in den Ausgängen folgt mit K2-K4):

- Alles ist «intern» (Spalten-Default), ``classification_min`` 0.
- Rollen: admin, president, kassier -> 2 (vertraulich); writer, reader und eigene Rollen -> 1.
  Eigene Rollen bleiben bewusst «intern» wie writer (Entscheid: Schreiber/Leser bis intern) - so
  wird beim Update niemand unerwartet MFA-pflichtig, ein Admin kann die Stufe je Rolle heben.
  Folge: Konten mit der Standardrolle kassier werden MFA-pflichtig (Frist 3 Tage); admin war es
  schon (Administrationsrechte).
- Heute schon besonders geschützte Finanz- und Personendaten -> ``classification_min = 2``:
  gespeicherte Dokument-Exporte OHNE Protokollbezug, deren Inhalt Finanzen, Bussen über alle
  Personen, Kontaktdaten, Rollen oder mandantenweite Personendaten enthält (Datenmarken
  ``options_json.access``: finance, fines_all, contacts, roles, people_all; vor Version 2 schloss
  «writer» die Kontaktdaten ein) - und Altbestand ganz ohne Marken (zählte schon bisher als
  writer/contacts/finance, ``documents/permissions.EXPORT_ACCESS_TAGS``). Das sind Kassenbuch,
  Bussenlisten, Mitglieder-/Adresslisten; lesbar waren sie bisher nur mit genau diesen Rechten. Die
  Datei des Exports (``stored_file``) erbt die Mindeststufe.
- Protokolle und ihre PDFs bleiben «intern»: Bussen/Anwesenheit eines Protokolls sehen seit 1.12.2
  bewusst alle Leser; die automatische Mindeststufe aus dem Inhalt gilt erst für neue Protokolle
  (K3). Dateien, Fotos, Alben, Termine, Abgabe-Aufträge, Vorlagen: «intern» (heute ohne eigenen
  Schutz über die Modulrechte hinaus). Konto-/Vereinsexporte werden nicht gespeichert.

Revision ID: 1020_classification_foundation
Revises: 1010_log_chain_verify_batches
Create Date: 2026-12-10
"""

from __future__ import annotations

from alembic import op

revision = "1020_classification_foundation"
down_revision = "1010_log_chain_verify_batches"
branch_labels = None
depends_on = None

CLASSIFIED_TABLES = (
    "protocol", "template", "stored_file", "document_export", "event", "photo_album", "submission_assignment",
)
CONFIDENTIAL = 2

# Höchststufe je Standardrolle wie permissions/catalog.json (system_roles[].max_classification);
# tests/test_classification_foundation.py vergleicht beides.
SYSTEM_ROLE_MAX: dict[str, int] = {"admin": 2, "president": 2, "writer": 1, "kassier": 2, "reader": 1}

# Standardrollen wie permissions/catalog.json (system_roles); admin hat keine Zeilen = alle Rechte.
# writer/kassier/reader unverändert gegenüber 0330_reader_role_defaults.
SYSTEM_ROLES: dict[str, tuple[str, ...]] = {
    "president": (
        "meetings.read", "meetings.read_drafts", "meetings.approve", "todos.complete_own", "todos.read_all",
        "participants.read", "participants.contacts", "finances.read", "reports.personal", "files.read", "photos.read",
        "submissions.read",
    ),
    "writer": (
        "meetings.read", "meetings.read_drafts", "meetings.edit", "meetings.approve", "todos.complete_own",
        "templates.edit", "participants.read", "participants.contacts", "participants.manage", "finances.read",
        "reports.personal", "files.read", "files.manage", "photos.read", "photos.manage", "time_markers.manage",
        "sharing.public", "submissions.read", "submissions.review", "submissions.manage",
    ),
    "kassier": (
        "meetings.read", "meetings.read_drafts", "todos.complete_own", "finances.read", "finances.manage",
        "fines.manage", "reports.personal", "submissions.read",
    ),
    "reader": ("meetings.read", "todos.complete_own"),
}
PREVIOUS_SYSTEM_ROLES = {key: value for key, value in SYSTEM_ROLES.items() if key != "president"}

# Datenmarken eines Exports, die heute schon besonders geschützte Daten bedeuten
CONFIDENTIAL_EXPORT_TAGS = ("finance", "fines_all", "contacts", "roles", "people_all")


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _seed_function(system_roles: dict[str, tuple[str, ...]], *, with_classification: bool) -> str:
    """Gleiche Signatur und Eigenschaften wie 0190/0330 (plpgsql, kein SECURITY DEFINER, fester search_path)."""
    pairs = ", ".join(f"({_quote(role)}, {_quote(key)})" for role, keys in system_roles.items() for key in keys)
    if with_classification:
        roles = ", ".join(f"({_quote(role)}, {level})" for role, level in SYSTEM_ROLE_MAX.items())
        insert_roles = f"""
            INSERT INTO tenant_role (tenant_id, system_key, max_classification)
            SELECT p_tenant_id, v.k, v.m FROM (VALUES {roles}) AS v(k, m)
            ON CONFLICT DO NOTHING;"""
    else:
        insert_roles = """
            INSERT INTO tenant_role (tenant_id, system_key)
            SELECT p_tenant_id, k FROM unnest(ARRAY['admin', 'writer', 'kassier', 'reader']) AS k
            ON CONFLICT DO NOTHING;"""
    return f"""
        CREATE OR REPLACE FUNCTION public.hocx_seed_tenant_roles(p_tenant_id bigint) RETURNS void
            LANGUAGE plpgsql
            SET search_path = public
        AS $$
        BEGIN{insert_roles}
            INSERT INTO tenant_role_permission (role_id, permission_key)
            SELECT r.id, v.permission_key
              FROM tenant_role r
              JOIN (VALUES {pairs}) AS v(system_key, permission_key) ON v.system_key = r.system_key
             WHERE r.tenant_id = p_tenant_id
            ON CONFLICT DO NOTHING;
        END
        $$
    """  # sql-ok: feste Literale aus dieser Migration


def upgrade() -> None:
    # 1. Schema zuerst (Daten danach: kein ALTER TABLE nach UPDATE derselben Tabelle in der
    #    Deploy-Transaktion)
    for table in CLASSIFIED_TABLES:
        op.execute(
            f"ALTER TABLE public.{table} "  # sql-ok: feste Tabellennamen
            "ADD COLUMN classification smallint NOT NULL DEFAULT 1, "
            "ADD COLUMN classification_min smallint NOT NULL DEFAULT 0, "
            f"ADD CONSTRAINT ck_{table}_classification CHECK (classification BETWEEN 0 AND 2), "
            f"ADD CONSTRAINT ck_{table}_classification_min CHECK (classification_min BETWEEN 0 AND 2)"
        )
    op.execute(
        "ALTER TABLE public.tenant_role ADD COLUMN max_classification smallint NOT NULL DEFAULT 1, "
        "ADD CONSTRAINT ck_tenant_role_max_classification CHECK (max_classification BETWEEN 0 AND 2), "
        "DROP CONSTRAINT ck_tenant_role_system_key, "
        "ADD CONSTRAINT ck_tenant_role_system_key CHECK (system_key IN ('admin', 'president', 'writer', 'kassier', 'reader'))"
    )
    op.execute("ALTER TABLE public.tenant ADD COLUMN classification_sensitive_internal_allowed boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE public.template ADD COLUMN sensitive_content_internal boolean NOT NULL DEFAULT false")

    # 2. Standardrollen: Höchststufen, neue Rolle «Präsident» je Mandant, Seed-Funktion
    for role, level in SYSTEM_ROLE_MAX.items():
        if level != 1 and role != "president":
            op.execute(f"UPDATE public.tenant_role SET max_classification = {level} WHERE system_key = {_quote(role)}")  # sql-ok: Literale aus dieser Migration
    op.execute(
        f"INSERT INTO public.tenant_role (tenant_id, system_key, max_classification) "  # sql-ok: Literal aus dieser Migration
        f"SELECT t.id, 'president', {SYSTEM_ROLE_MAX['president']} FROM public.tenant t "
        "WHERE NOT EXISTS (SELECT 1 FROM public.tenant_role r WHERE r.tenant_id = t.id AND r.system_key = 'president')"
    )
    president = ", ".join(_quote(key) for key in SYSTEM_ROLES["president"])
    op.execute(
        "INSERT INTO public.tenant_role_permission (role_id, permission_key) "  # sql-ok: Literale aus dieser Migration
        f"SELECT r.id, k FROM public.tenant_role r CROSS JOIN unnest(ARRAY[{president}]) AS k "
        "WHERE r.system_key = 'president' ON CONFLICT DO NOTHING"
    )
    op.execute(_seed_function(SYSTEM_ROLES, with_classification=True))

    # 3. Bestand: heute schon besonders geschützte Exporte ohne Protokollbezug -> vertraulich
    tags = ", ".join(_quote(tag) for tag in CONFIDENTIAL_EXPORT_TAGS)
    op.execute(
        f"UPDATE public.document_export SET classification_min = {CONFIDENTIAL} "  # sql-ok: Literale aus dieser Migration
        "WHERE protocol_id IS NULL AND classification_min < 2 AND ("
        "  jsonb_typeof(options_json -> 'access') IS DISTINCT FROM 'array'"
        f"  OR (options_json -> 'access') ?| ARRAY[{tags}]"
        "  OR ((options_json -> 'access') ? 'writer' AND coalesce(options_json ->> 'access_version', '') NOT IN ('2', '3'))"
        ")"
    )
    op.execute(
        f"UPDATE public.stored_file f SET classification_min = {CONFIDENTIAL} "  # sql-ok: Literal aus dieser Migration
        "FROM public.document_export e "
        "WHERE e.stored_file_id = f.id AND e.tenant_id = f.tenant_id AND e.classification_min = 2 AND f.classification_min < 2"
    )


def downgrade() -> None:
    op.execute(_seed_function(PREVIOUS_SYSTEM_ROLES, with_classification=False))
    # Konten, die nur noch die Präsidenten-Rolle hätten, behalten die Standardrolle reader
    op.execute(
        "INSERT INTO public.user_role (tenant_id, user_id, role_id) "
        "SELECT ur.tenant_id, ur.user_id, reader.id FROM public.user_role ur "
        "JOIN public.tenant_role p ON p.id = ur.role_id AND p.system_key = 'president' "
        "JOIN public.tenant_role reader ON reader.tenant_id = ur.tenant_id AND reader.system_key = 'reader' "
        "WHERE NOT EXISTS (SELECT 1 FROM public.user_role other JOIN public.tenant_role o ON o.id = other.role_id "
        "                  WHERE other.user_id = ur.user_id AND o.system_key IS DISTINCT FROM 'president') "
        "ON CONFLICT DO NOTHING"
    )
    op.execute(
        "DELETE FROM public.user_role ur USING public.tenant_role r WHERE r.id = ur.role_id AND r.system_key = 'president'"
    )
    op.execute("DELETE FROM public.tenant_role WHERE system_key = 'president'")
    op.execute(
        "ALTER TABLE public.tenant_role DROP CONSTRAINT ck_tenant_role_system_key, "
        "ADD CONSTRAINT ck_tenant_role_system_key CHECK (system_key IN ('admin', 'writer', 'kassier', 'reader')), "
        "DROP CONSTRAINT ck_tenant_role_max_classification, DROP COLUMN max_classification"
    )
    op.execute("ALTER TABLE public.template DROP COLUMN sensitive_content_internal")
    op.execute("ALTER TABLE public.tenant DROP COLUMN classification_sensitive_internal_allowed")
    for table in CLASSIFIED_TABLES:
        op.execute(
            f"ALTER TABLE public.{table} "  # sql-ok: feste Tabellennamen
            f"DROP CONSTRAINT ck_{table}_classification_min, DROP CONSTRAINT ck_{table}_classification, "
            "DROP COLUMN classification_min, DROP COLUMN classification"
        )
