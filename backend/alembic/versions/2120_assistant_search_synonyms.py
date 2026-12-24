"""KI-Assistent und Connector: Synonyme der Organisation in der Suche (hocX 1.19, QW8)

``protocol_search``, ``file_text_search`` und ``lists_search`` erweitern Suchwörter um Wortstamm und
Synonyme - aus dem Grundstock (im Code) und der eigenen Liste der Organisation (Einstellungen › Suche,
``search_synonym_group``, Migration 0217). Die Werkzeug-Rollen ``hocx_connector`` und ``hocx_assistant``
lesen dafür diese Tabelle (nur SELECT). Die Policy ``tenant_isolation`` (ohne Rollenliste) gilt
unverändert: nur Gruppen des gebundenen Mandanten. Keine Datenänderung.

Revision ID: 2120_assistant_search_synonyms
Revises: 2110_assistant_import_switch
Create Date: 2026-12-24
"""

from alembic import op

revision = "2120_assistant_search_synonyms"
down_revision = "2110_assistant_import_switch"
branch_labels = None
depends_on = None

ROLES = ("hocx_connector", "hocx_assistant")


def _if_role(role: str, statement: str) -> str:
    return f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN {statement}; END IF; END $$"  # sql-ok: feste Bezeichner


def upgrade() -> None:
    for role in ROLES:
        op.execute(_if_role(role, f"GRANT SELECT ON TABLE public.search_synonym_group TO {role}"))  # sql-ok: feste Bezeichner


def downgrade() -> None:
    for role in ROLES:
        op.execute(_if_role(role, f"REVOKE SELECT ON TABLE public.search_synonym_group FROM {role}"))  # sql-ok: feste Bezeichner
