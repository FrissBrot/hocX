"""Bussen ein-/ausschaltbar: Feature fines und Organisationsschalter (1.15).

- Neues buchbares Feature ``fines`` (Modul Finanzen, braucht ``finance``): das ganze Bussen-System
  (Anwesenheits- und Protokollbussen, Tarife, Bussenliste, Pendenzen-Bussen). ``todo_fines`` bleibt
  das Zusatzmodul für Pendenzen-Bussen und braucht jetzt zusätzlich ``fines``.
  Bestandsschutz: jeder Plan mit ``finance`` bekommt ``fines`` (plan_feature), jeder Mandant mit
  ``finance`` bekommt ``fines`` mit demselben Zugang und derselben Quelle wie ``finance``
  (bisher steckte das Bussen-System in ``finance``; niemand verliert etwas).
- ``tenant.fines_enabled``: Organisationsschalter (Einstellungen › Finanzen, settings.manage).
  Standard aus für neue Organisationen. Bestand: an, sobald die Organisation schon Bussen,
  Tarife oder Bussen-Regeln hat (Anwesenheitsbussen, Pendenzen-Bussen, Tarifgruppen, Regeln,
  ein Vereinstarif mit Betrag oder Konto, eine Vorlage mit eigenem Tarif, ein Bussenliste-Block
  oder ein Anwesenheitsblock mit «Bussen aktiv»). Daten werden nie verändert.

Revision ID: 1030_fines_switch
Revises: 1020_classification_foundation
Create Date: 2026-12-11
"""

import sqlalchemy as sa  # noqa: F401
from alembic import op  # noqa: F401

revision = "1030_fines_switch"
down_revision = "1020_classification_foundation"
branch_labels = None
depends_on = None

# element-types/registry.json: 9 attendance, 14 fine_list
_ATTENDANCE_TYPE = 9
_FINE_LIST_TYPE = 14

# Hat die Organisation das Bussen-System schon benutzt? (nur lesend; feste Bezeichner)
_HAS_FINES = f"""
    EXISTS (SELECT 1 FROM public.attendance_fine af JOIN public.protocol p ON p.id = af.protocol_id WHERE p.tenant_id = t.id)
    OR EXISTS (SELECT 1 FROM public.todo_fine tf WHERE tf.tenant_id = t.id)
    OR EXISTS (SELECT 1 FROM public.fine_tariff_group g WHERE g.tenant_id = t.id)
    OR EXISTS (SELECT 1 FROM public.todo_fine_rule r WHERE r.tenant_id = t.id)
    OR EXISTS (
        SELECT 1 FROM public.fine_tariff ft
        WHERE ft.tenant_id = t.id AND (ft.amount_late > 0 OR ft.amount_absent > 0 OR ft.account_id IS NOT NULL)
    )
    OR EXISTS (SELECT 1 FROM public.template tp WHERE tp.tenant_id = t.id AND tp.fine_tariff_override)
    OR EXISTS (
        SELECT 1 FROM public.element_definition ed
        WHERE ed.tenant_id = t.id AND (
            ed.element_type_id = {_FINE_LIST_TYPE}
            OR (ed.element_type_id = {_ATTENDANCE_TYPE} AND COALESCE(ed.configuration_json ->> 'fines_enabled', 'false') = 'true')
        )
    )
"""


def upgrade() -> None:
    op.execute(
        "INSERT INTO feature (code, name, description) VALUES ('fines', 'Bussen', "
        "'Bussen für Anwesenheit und Pendenzen mit Tarifen, Bussenliste und Einkassieren') ON CONFLICT (code) DO NOTHING"
    )
    # Bestandsschutz: wo finance gebucht ist, war das Bussen-System bisher enthalten
    op.execute(
        "INSERT INTO plan_feature (plan_code, feature_code) "
        "SELECT plan_code, 'fines' FROM plan_feature WHERE feature_code = 'finance' ON CONFLICT DO NOTHING"
    )
    op.execute(
        "INSERT INTO tenant_feature (tenant_id, feature_code, access, source) "
        "SELECT tenant_id, 'fines', access, source FROM tenant_feature WHERE feature_code = 'finance' ON CONFLICT DO NOTHING"
    )
    op.execute("ALTER TABLE public.tenant ADD COLUMN fines_enabled boolean NOT NULL DEFAULT false")
    op.execute(f"UPDATE public.tenant t SET fines_enabled = true WHERE {_HAS_FINES}")  # sql-ok: feste Bezeichner und Typ-IDs


def downgrade() -> None:
    op.execute("ALTER TABLE public.tenant DROP COLUMN fines_enabled")
    op.execute("DELETE FROM tenant_feature WHERE feature_code = 'fines'")
    op.execute("DELETE FROM plan_feature WHERE feature_code = 'fines'")
    op.execute("DELETE FROM feature WHERE code = 'fines'")
