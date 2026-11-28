"""Eigenes Recht «Aktivitäten verwalten» (time_markers.manage, Entscheid 28.11.2026, hocX 1.7).

Aktivitäten (Zeitmarker) anlegen, ändern, per CSV einlesen und Foto-Zuordnungen bestätigen oder
entfernen verlangte bisher ``photos.manage``. Jetzt ein eigenes Recht:

- Jede bestehende Rolle mit ``photos.manage`` (auch selbst erstellte) bekommt ``time_markers.manage``;
  niemand verliert dadurch eine Fähigkeit. ``admin`` hat ohnehin alle Rechte (keine Zeilen).
- Standardrollen neuer Mandanten: ``writer`` bekommt das Recht wie ``photos.manage``
  (``hocx_seed_tenant_roles`` neu, sonst unverändert gegenüber 0190; wie permissions/catalog.json).

Reversibel: downgrade entfernt das Recht samt Zuordnungen und stellt die Seed-Funktion von 0190
wieder her.

Revision ID: 0301_time_markers_manage
Revises: 0300_connections_time_markers
Create Date: 2026-11-28
"""

from alembic import op

revision = "0301_time_markers_manage"
down_revision = "0300_connections_time_markers"
branch_labels = None
depends_on = None

KEY = "time_markers.manage"

# Rechte der Standardrollen VOR dieser Migration (Stand 0190; 0207, 0230 und 0300 liessen die
# Seed-Funktion unverändert). Feste Kopie: eine Migration ändert sich nie mehr.
OLD_SYSTEM_ROLES = {
    "writer": [
        "files.manage", "files.read", "finances.read", "meetings.approve", "meetings.edit", "meetings.read", "meetings.read_drafts",
        "participants.contacts", "participants.manage", "participants.read", "photos.manage", "photos.read", "reports.personal",
        "sharing.public", "submissions.manage", "submissions.read", "submissions.review", "templates.edit", "todos.complete_own",
    ],
    "kassier": [
        "finances.manage", "finances.read", "fines.manage", "meetings.read", "meetings.read_drafts", "reports.personal",
        "submissions.read", "todos.complete_own",
    ],
    "reader": ["finances.read", "meetings.read", "submissions.read", "todos.complete_own"],
}


def _quote(value: str) -> str:
    assert all(ch.isalnum() or ch in "._" for ch in value), value
    return "'" + value + "'"


def _seed_function(system_roles: dict[str, list[str]]) -> str:
    pairs = ", ".join(f"({_quote(role)}, {_quote(key)})" for role, keys in system_roles.items() for key in keys)
    return f"""
        CREATE OR REPLACE FUNCTION public.hocx_seed_tenant_roles(p_tenant_id bigint) RETURNS void
            LANGUAGE plpgsql
            SET search_path = public
        AS $$
        BEGIN
            INSERT INTO tenant_role (tenant_id, system_key)
            SELECT p_tenant_id, k FROM unnest(ARRAY['admin', 'writer', 'kassier', 'reader']) AS k
            ON CONFLICT DO NOTHING;
            INSERT INTO tenant_role_permission (role_id, permission_key)
            SELECT r.id, v.permission_key
              FROM tenant_role r
              JOIN (VALUES {pairs}) AS v(system_key, permission_key) ON v.system_key = r.system_key
             WHERE r.tenant_id = p_tenant_id
            ON CONFLICT DO NOTHING;
        END
        $$
    """  # sql-ok: feste Literale aus dieser Migration


def _new_system_roles() -> dict[str, list[str]]:
    return {role: sorted([*keys, KEY]) if "photos.manage" in keys else keys for role, keys in OLD_SYSTEM_ROLES.items()}


def upgrade() -> None:
    op.execute(f"INSERT INTO permission (key) VALUES ({_quote(KEY)}) ON CONFLICT DO NOTHING")  # sql-ok: festes Literal
    op.execute(
        "INSERT INTO tenant_role_permission (role_id, permission_key) "
        f"SELECT DISTINCT p.role_id, {_quote(KEY)} FROM tenant_role_permission p "  # sql-ok: festes Literal
        "WHERE p.permission_key = 'photos.manage' ON CONFLICT DO NOTHING"
    )
    op.execute(_seed_function(_new_system_roles()))


def downgrade() -> None:
    op.execute(f"DELETE FROM tenant_role_permission WHERE permission_key = {_quote(KEY)}")  # sql-ok: festes Literal
    op.execute(f"DELETE FROM permission WHERE key = {_quote(KEY)}")  # sql-ok: festes Literal
    op.execute(_seed_function(OLD_SYSTEM_ROLES))
