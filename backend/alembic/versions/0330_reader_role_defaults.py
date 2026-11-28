"""Standardrolle «Leser» für NEUE Vereine enger (Privacy-Audit 2026-11-28, PBD-001)

Bisher bekam jedes einfache Mitgliedskonto standardmässig ``finances.read`` (ganzes Kassenbuch)
und ``submissions.read`` mit Reichweite «alle» (alle über die Abgabebox eingereichten Dateien).
Entscheid: neue Vereine starten ohne diese beiden Rechte in der Rolle «Leser»; wer Kassentransparenz
will, schaltet sie in den Rollen-Einstellungen ein.

- ``hocx_seed_tenant_roles`` wird neu geschrieben (Standardrollen wie ``permissions/catalog.json``,
  ``system_roles``). Die Funktion läuft nur beim Anlegen eines Mandanten (Trigger), wirkt also
  ausschliesslich auf künftig angelegte Vereine.
- **Bestehende Vereine bleiben unverändert:** diese Migration fasst ``tenant_role_permission``
  nicht an. In den Rollen-Einstellungen erscheint bei der Leser-Rolle ein Hinweis, solange sie
  die beiden Rechte noch hat (kein Zwang).
- Schreiber und Kassier bleiben, wie sie sind. Die Funktion baut auf dem Stand von
  ``0301_time_markers_manage`` auf (läuft in 1.7 vorher): ``writer`` behält ``time_markers.manage``.

Revision ID: 0330_reader_role_defaults
Revises: 0320_backup_protected_until
Create Date: 2026-11-28
"""

from __future__ import annotations

from alembic import op

revision = "0330_reader_role_defaults"
down_revision = "0320_backup_protected_until"
branch_labels = None
depends_on = None

# Rechte, die der Leser neuer Vereine nicht mehr bekommt (PBD-001)
REMOVED_FROM_READER = ("finances.read", "submissions.read")

# Standardrollen wie permissions/catalog.json (system_roles); admin hat keine Zeilen = alle Rechte.
# tests/test_reader_role_defaults.py vergleicht diese Liste mit dem Katalog.
# Stand nach 0301_time_markers_manage (writer mit time_markers.manage) - downgrade stellt genau
# diesen Stand mit dem bisherigen Leser wieder her.
SYSTEM_ROLES: dict[str, tuple[str, ...]] = {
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


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _seed_function(system_roles: dict[str, tuple[str, ...]]) -> str:
    """Gleiche Signatur und Eigenschaften wie in 0190 (plpgsql, kein SECURITY DEFINER, fester search_path)."""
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


def upgrade() -> None:
    op.execute(_seed_function(SYSTEM_ROLES))


def downgrade() -> None:
    previous = dict(SYSTEM_ROLES)
    previous["reader"] = SYSTEM_ROLES["reader"] + REMOVED_FROM_READER
    op.execute(_seed_function(previous))
