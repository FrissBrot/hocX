"""Standard-Erscheinungsbild folgt dem Namen der Organisation (1.13).

``ensure_default_brand`` benannte das Standardprofil mit dem Organisationsnamen bei der Anlage;
eine spätere Umbenennung der Organisation kam dort nie an. ``document_brand.name_follows_tenant``:
solange gesetzt, zeigen API und Oberfläche ``tenant.name`` statt ``name``. Eine manuelle
Umbenennung des Profils löscht die Markierung.

Bestand: Standardprofile, deren Name dem aktuellen oder einem früheren Organisationsnamen
entspricht (Audit ``tenant.renamed``/``admin.tenant_renamed``, ``old_name``), folgen ab jetzt
der Organisation. Andere Namen gelten als bewusst gesetzt und bleiben.

Revision ID: 0841_brand_name_follows_tenant
Revises: 0810_tenant_deletion_pending
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0841_brand_name_follows_tenant"
down_revision = "0810_tenant_deletion_pending"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.document_brand ADD COLUMN name_follows_tenant boolean NOT NULL DEFAULT false")
    backfill(op.get_bind())


def backfill(bind) -> None:
    """Bestand umstellen (eigene Funktion, damit der Test sie ohne ALTER aufrufen kann)."""
    bind.execute(
        sa.text(
            """
        UPDATE public.document_brand b
           SET name_follows_tenant = true
          FROM public.tenant t
         WHERE t.id = b.tenant_id
           AND b.is_default
           AND (
                b.name = left(t.name, 120)
                OR EXISTS (
                    SELECT 1
                      FROM public.audit_log a
                     WHERE a.tenant_id = t.id
                       AND a.action IN ('tenant.renamed', 'admin.tenant_renamed')
                       AND left(a.details_json ->> 'old_name', 120) = b.name
                )
           )
            """
        )
    )


def downgrade() -> None:
    op.execute("ALTER TABLE public.document_brand DROP COLUMN IF EXISTS name_follows_tenant")
